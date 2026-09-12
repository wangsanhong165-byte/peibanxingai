"""Grade an embedding engine for the memory vector channel — repeatably.

Why this exists: this project twice decided an embedding question by feel (the
bge→Qwen3 swap, and the "is the reranker worth it" call). Both times the metric
was recall-only, which cannot see ranking; and both times the verdict had to be
revisited. This tool fixes the protocol instead:

  * one input snapshot, copied per candidate (a candidate MUST be judged on its
    own vectors — comparing a new engine's query vector against another engine's
    stored blobs measures nothing);
  * one metric set: band separation, the project's own suite (with its documented
    abstention gaps), paraphrase retrieval (recall/rank1/MRR/leak), real-turn
    replay, and CPU latency;
  * an explicit operating point, because the renormalization floor/span moves the
    suite result by two cases on its own (0.40/0.60 ships; the calibration
    script's own suggestion scored 15/17).

Usage:
  python scripts/eval_embedding_candidates.py build-queries <db> [--limit 400]
  python scripts/eval_embedding_candidates.py score current <db> <queries.json>
  python scripts/eval_embedding_candidates.py score onnx:<model>:<tokenizer> <db> <queries.json>
  python scripts/eval_embedding_candidates.py score torch:<model_dir> <db> <queries.json>
Add --floor=0.40 --span=0.60 to pin the operating point (default: shipped values).

Result of the 2026-09-11 run (live DB, 96 queries, matched operating point 0.40/0.60):
  engine             bands GAP  suite  gaps  recall_id  rank1  MRR    query ms
  Qwen3-0.6B int8    -0.049     17/17  2/3   96%        81%    0.869  37  (4 threads)
  Qwen3-0.6B fp32    -0.019     17/17  2/3   93%        81%    0.859  152
  bge-small-zh int8  -0.112     17/17  2/3   92%        79%    0.844  3
  bge-large-zh fp32  -0.182     16/17  2/3   92%        79%    0.849  187
=> nothing beat the shipped engine on outcomes, so no swap was made; the only
   shipped change was the embedder's ONNX thread count (1 -> 4, 2.4x on the turn
   path, quality identical). Two findings worth keeping:
   (a) every engine's abstention gaps are 2/3 — that failure is NOT model capacity
       at this size class;
   (b) the band GAP is a trap: fp32 improved it (-0.049 -> -0.019) while recall and
       MRR got WORSE. Judge on downstream outcomes, never on band separation.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import random
import re
import shutil
import sqlite3
import statistics
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

URGENT_PREFIX = "为这个句子生成表示以用于检索相关文章："


def _store():
    from app.memory.store import MemoryStore

    return MemoryStore()


class TorchEmbedder:
    """transformers-backed embedder with per-family pooling (bge: CLS)."""

    def __init__(self, path: str):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.path = str(path)
        self._torch = torch
        self.tok = AutoTokenizer.from_pretrained(self.path)
        self.model = AutoModel.from_pretrained(self.path, dtype=torch.float32)
        self.model.eval()
        self.is_bge = "bge" in self.path.lower()
        self._dim: int | None = None

    def available(self) -> bool:
        return True

    def _encode(self, text: str, query: bool = False) -> list[float]:
        torch = self._torch
        prefix = ""
        if query:
            prefix = (URGENT_PREFIX if self.is_bge
                      else "Instruct: Given a user chat message, retrieve the most "
                           "relevant stored memories about the user\nQuery:")
        enc = self.tok(prefix + (text or "").strip(), return_tensors="pt",
                       truncation=True, max_length=512)
        with torch.no_grad():
            out = self.model(**enc)
        hidden = out.last_hidden_state
        vec = hidden[:, 0] if self.is_bge else hidden[:, -1]
        vec = torch.nn.functional.normalize(vec, p=2, dim=1)[0]
        self._dim = int(vec.shape[0])
        return vec.tolist()

    def embed_query(self, text: str) -> list[float]:
        return self._encode(text, query=True)

    def embed_document(self, text: str) -> list[float]:
        return self._encode(text, query=False)

    def expected_dim(self) -> int:
        if self._dim is None:
            self._encode("dimension probe")
        return int(self._dim or 0)


def _script(name: str):
    spec = importlib.util.spec_from_file_location(
        name, str(BASE / "scripts" / f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _capture(fn) -> str:
    buf = io.StringIO()
    saved = sys.argv
    sys.argv = [sys.argv[0]]
    try:
        with contextlib.redirect_stdout(buf):
            fn()
    finally:
        sys.argv = saved
    return buf.getvalue()


# ── build-queries ─────────────────────────────────────────────────────────

def build_queries(db: Path, out: Path, limit: int) -> int:
    """One paraphrase per active row, as the query that should find it back.

    Labels are taken from the row's own retrieval keys, so this measures "does a
    differently-worded question reach the right memory" — the property the vector
    channel exists for.
    """
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    rng = random.Random(7)
    cases = []
    for row in con.execute(
        "SELECT id, character_id, memory_type, content, paraphrases FROM memories "
        "WHERE active = 1 AND paraphrases NOT IN ('', '[]') LIMIT ?", (limit,)
    ):
        try:
            paras = [p for p in json.loads(row["paraphrases"])
                     if isinstance(p, str) and len(p) >= 2]
        except (json.JSONDecodeError, TypeError):
            continue
        if paras:
            cases.append({
                "target": row["id"],
                "character_id": row["character_id"],
                "type": row["memory_type"],
                "content": str(row["content"])[:44],
                "query": rng.choice(paras),
            })
    con.close()
    out.write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"queries: {len(cases)} -> {out}")
    return 0


# ── score ─────────────────────────────────────────────────────────────────

def score(candidate: str, db: Path, queries_path: Path, floor: str, span: str) -> int:
    from app.memory import embedder as E

    if candidate == "current":
        engine, label = E.get_embedder(), "current (env-selected)"
    elif candidate.startswith("onnx:"):
        _, model, tokenizer = candidate.split(":", 2)
        os.environ["MEMORY_EMBEDDING_MODEL"] = model
        os.environ["MEMORY_EMBEDDING_TOKENIZER"] = tokenizer
        engine, label = E.LocalEmbedder(), f"onnx {model}"
    elif candidate.startswith("torch:"):
        path = candidate.split(":", 1)[1]
        engine, label = TorchEmbedder(path), f"torch {Path(path).name}"
    else:
        raise SystemExit(f"unknown candidate: {candidate}")
    if engine is None:
        print(f"[{label}] embedder unavailable")
        return 1
    E.set_embedder(engine)
    print(f"=== {label} (dim={engine.expected_dim()}) ===")

    work = BASE / ".tmp" / "audit-eval" / f"judge_{re.sub(r'[^a-z0-9]+', '_', candidate.lower())[:40]}.db"
    work.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(db, work)
    os.environ["MEMORY_DB_PATH"] = str(work)
    sys.modules.pop("app.memory.store", None)
    store = _store()
    # Force a full re-embed: a wrapper engine has no _model_path, so the store's
    # fingerprint comes back None and would silently skip the re-embed.
    store._get_conn().execute("UPDATE memories SET embedding = NULL")
    store._get_conn().execute("DELETE FROM embedding_meta")
    store._get_conn().commit()
    store.backfill_embeddings(limit=10000)
    missing = store._get_conn().execute(
        "SELECT COUNT(*) AS n FROM memories WHERE active = 1 AND embedding IS NULL"
    ).fetchone()["n"]
    if missing:
        print(f"  !! {missing} active rows have no vector — numbers would be invalid")

    # band separation (threshold-free; the calibrate script re-embeds everything)
    cal = _script("calibrate_embedding_thresholds")
    out = _capture(cal.main)
    related = re.search(r"related qd min excl occupation=([\d.]+)", out)
    umax = re.search(r"q-doc unrelated p99=([\d.]+), max=([\d.]+)", out)
    if related and umax:
        print(f"  bands      related_min={float(related.group(1)):.3f} "
              f"unrelated_p99={float(umax.group(1)):.3f} "
              f"max={float(umax.group(2)):.3f} "
              f"GAP={float(related.group(1)) - float(umax.group(2)):+.3f}")
    os.environ["MEMORY_COSINE_FLOOR"] = floor
    os.environ["MEMORY_COSINE_SPAN"] = span
    print(f"  operating  floor={floor} span={span}")

    suite = _script("run_memory_eval")
    suite_out = _capture(suite.main)
    total = re.search(r"TOTAL \(excluding known gaps\): (\d+/\d+)", suite_out)
    gaps = re.search(r"known_gap: (\d+/\d+)", suite_out)
    failing = re.findall(r"\[GAP!\] (\S+)", suite_out) + re.findall(r"\[FAIL\] (\S+)", suite_out)
    print(f"  suite      TOTAL={total.group(1) if total else '?'} "
          f"gaps={gaps.group(1) if gaps else '?'} failing={failing}")

    queries = json.loads(queries_path.read_text(encoding="utf-8"))
    hits = rank1 = 0
    rr = []
    for case in queries:
        rows = store.search_memories(case["query"], character_id=case["character_id"], limit=5)
        ids = [r.get("id") for r in rows]
        pos = ids.index(case["target"]) + 1 if case["target"] in ids else None
        hits += bool(pos)
        rank1 += pos == 1
        rr.append(1.0 / pos if pos else 0.0)
    n = max(1, len(queries))
    print(f"  retrieval  recall_id@5={hits}/{n}={hits / n:.0%}  rank1={rank1 / n:.0%}  "
          f"MRR={statistics.mean(rr):.3f}")

    con = sqlite3.connect(f"file:{work}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    turns = [(r["content"], r["character_id"]) for r in con.execute(
        "SELECT content, character_id FROM logs WHERE role='user' "
        "ORDER BY id DESC LIMIT 400")
        if r["content"] and len(str(r["content"]).strip()) >= 4]
    rows_total = 0
    for text, cid in turns:
        rows_total += len(store.search_memories(str(text), character_id=cid or "", limit=6))
    print(f"  real turns {len(turns)} turns -> {rows_total} rows "
          f"({rows_total / max(1, len(turns)):.2f}/turn)")
    con.close()

    started = time.time()
    for _ in range(5):
        engine.embed_query("我最近老是失眠，几点睡都睡不着")
    q_ms = (time.time() - started) / 5 * 1000
    started = time.time()
    for _ in range(5):
        engine.embed_document("用户习惯深夜活跃，凌晨三点还在聊天")
    d_ms = (time.time() - started) / 5 * 1000
    print(f"  latency    query {q_ms:.0f} ms | document {d_ms:.0f} ms (CPU, "
          f"threads={os.environ.get('MEMORY_EMBEDDING_THREADS', 'default')})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    bq = sub.add_parser("build-queries")
    bq.add_argument("db")
    bq.add_argument("--out", default=str(BASE / ".tmp" / "audit-eval" / "queries.json"))
    bq.add_argument("--limit", type=int, default=400)
    sc = sub.add_parser("score")
    sc.add_argument("candidate")
    sc.add_argument("db")
    sc.add_argument("queries")
    sc.add_argument("--floor", default="0.40")
    sc.add_argument("--span", default="0.60")
    args = parser.parse_args()

    if args.command == "build-queries":
        return build_queries(Path(args.db), Path(args.out), args.limit)
    return score(args.candidate, Path(args.db), Path(args.queries), args.floor, args.span)


if __name__ == "__main__":
    raise SystemExit(main())
