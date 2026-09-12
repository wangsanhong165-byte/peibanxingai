"""One-time (and repeatable) cleanup: fold duplicate memories that predate the
write-time merge.

Dry-run by default; `--apply` writes. Uses exactly the rule the write path uses
(cosine >= NEAR_DUP_COSINE AND Dice >= _WRITE_MERGE_MIN_DICE, type-compatible,
numbers agreeing), so the cleanup cannot fold anything a new write would not.

Always take a DB backup first — this is a destructive maintenance operation:

    python scripts/merge_duplicate_memories.py --db data/memory/memory.db
    python scripts/merge_duplicate_memories.py --db data/memory/memory.db --apply
"""
from __future__ import annotations

import argparse
import itertools
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))


def find_pairs(store, character_id: str) -> list[tuple[int, int, float, float]]:
    """(keep_id, drop_id, cosine, dice) for every foldable pair of this character.

    Keep = the richer row (more retrieval keys, then longer text, then older id):
    the objective is to lose nothing, and keys are what make a memory findable.
    """
    from app.memory.retrieval import NEAR_DUP_COSINE, _cosine, _dice, _ngrams, normalize
    from app.memory.store import (
        _DURABLE_TYPES, _WRITE_MERGE_MIN_DICE, _decode_vector, _json_list,
        _number_tokens,
    )

    rows = store.list_memories(character_id=character_id, active_only=True, limit=500)
    vectors = {r["id"]: _decode_vector(r.get("embedding")) for r in rows}
    grams = {r["id"]: _ngrams(normalize(str(r["content"]))) for r in rows}
    pairs: list[tuple[int, int, float, float]] = []
    for a, b in itertools.combinations(rows, 2):
        ta, tb = str(a["memory_type"]), str(b["memory_type"])
        if ta != tb and not (ta in _DURABLE_TYPES and tb in _DURABLE_TYPES):
            continue
        if not (vectors[a["id"]] and vectors[b["id"]]):
            continue
        cos = _cosine(vectors[a["id"]], vectors[b["id"]])
        if cos < NEAR_DUP_COSINE:
            continue
        if _number_tokens(a["content"]) != _number_tokens(b["content"]):
            continue
        dice = _dice(grams[a["id"]], grams[b["id"]])
        if dice < _WRITE_MERGE_MIN_DICE:
            continue
        a_keys = len(_json_list(a.get("tags"))) + len(_json_list(a.get("paraphrases")))
        b_keys = len(_json_list(b.get("tags"))) + len(_json_list(b.get("paraphrases")))
        richer, poorer = (a, b) if (a_keys, len(str(a["content"])), -a["id"]) >= (
            b_keys, len(str(b["content"])), -b["id"]) else (b, a)
        pairs.append((int(richer["id"]), int(poorer["id"]), cos, dice))
    return pairs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(BASE / "data" / "memory" / "memory.db"))
    parser.add_argument("--apply", action="store_true",
                        help="actually fold (default: dry-run)")
    parser.add_argument("--character", default="", help="limit to one character")
    args = parser.parse_args()

    db = Path(args.db)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    characters = [row[0] for row in con.execute(
        "SELECT DISTINCT character_id FROM memories WHERE active = 1 "
        "AND (? = '' OR character_id = ?)", (args.character, args.character))]
    con.close()

    import os

    os.environ["MEMORY_DB_PATH"] = str(db)
    from app.memory.store import MemoryStore

    store = MemoryStore()
    total = 0
    for character_id in characters:
        pairs = find_pairs(store, character_id)
        before = len(store.list_memories(character_id=character_id, active_only=True,
                                         limit=500))
        print(f"\n{character_id}: {len(pairs)} foldable pair(s), {before} active rows")
        by_id = {r["id"]: r for r in store.list_memories(
            character_id=character_id, active_only=True, limit=500)}
        for keep_id, drop_id, cos, dice in pairs:
            keep, drop = by_id.get(keep_id, {}), by_id.get(drop_id, {})
            print(f"  keep #{keep_id}: {str(keep.get('content'))[:44]!r}")
            print(f"  drop #{drop_id}: {str(drop.get('content'))[:44]!r}   "
                  f"cos={cos:.3f} dice={dice:.3f}")
        if not args.apply:
            total += len(pairs)
            continue
        merged = sum(1 for keep_id, drop_id, _c, _d in pairs
                     if store.merge_duplicate_rows(keep_id, drop_id) is not None)
        after = len(store.list_memories(character_id=character_id, active_only=True,
                                        limit=500))
        # Re-scan: the first fold can expose a new pair (A~B~C chains).
        repeats = 0
        while True:
            more = find_pairs(store, character_id)
            if not more:
                break
            for keep_id, drop_id, _c, _d in more:
                store.merge_duplicate_rows(keep_id, drop_id)
                merged += 1
            repeats += 1
            if repeats > 10:
                break
        final = len(store.list_memories(character_id=character_id, active_only=True,
                                       limit=500))
        print(f"  folded {merged} row(s): {before} -> {after} -> {final} active "
              f"(rescan passes: {repeats})")
        total += merged
    print(f"\n{'applied' if args.apply else 'dry-run'}: {total} row(s) "
          f"{'folded' if args.apply else 'would be folded'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
