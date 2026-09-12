"""Sandbox compatibility shim so pytest can run while files are write-restricted.

PROMOTED from `.tmp/audit_pytest_plugin.py` on 2026-09-12. It lived only in
`.tmp/` (ignored by `ai/.gitignore:17`) with **no reference anywhere in the repo**
for a full day — one `git clean` from being lost, and the handoff document never
mentioned it. That is the "knowledge dies between rounds" pattern this project
keeps re-learning, so it now lives in the repo with this header.

Problem (Windows + Python 3.13, verified 2026-09-11):
    `tempfile.mkdtemp()` creates its directory with `mode=0o700`. Under a
    write-restricted sandbox token the resulting DACL cannot be passed, so the
    *creating process itself* gets WinError 5 on that directory afterwards.
    `tests/conftest.py:15` calls `tempfile.TemporaryDirectory()` at
    `pytest_configure` time, so collection dies with INTERNALERROR before a
    single test runs; pytest's own `--basetemp` (`Path.mkdir(mode=0o700)`) has
    the same problem, and the directories it leaves behind cannot be deleted.

Fix: create directories with the inherited ACL instead of a 0o700 one.

Usage (only needed under a restricted sandbox; a full-access shell needs nothing):

    $env:PYTHONPATH = "$PWD\scripts"
    python -m pytest tests/ -q -p sandbox_pytest_plugin -p no:cacheprovider --basetemp=.tmp/bt-x

Always pass an explicit fresh `--basetemp`: a stale one created by a restricted
token is unreadable and poisons every later run's setup.
"""
from __future__ import annotations

import os
import pathlib
import tempfile

_real_mkdtemp = tempfile.mkdtemp


def _inherit_acl_mkdtemp(suffix=None, prefix=None, dir=None):  # noqa: A002
    directory = dir or tempfile.gettempdir()
    suffix = suffix or ""
    prefix = prefix or "tmp"
    for _ in range(1000):
        name = prefix + next(tempfile._get_candidate_names()) + suffix
        path = os.path.join(directory, name)
        try:
            os.mkdir(path)  # no explicit mode → inherit the parent ACL
        except FileExistsError:
            continue
        return path
    raise FileExistsError("no usable temporary directory name found")


tempfile.mkdtemp = _inherit_acl_mkdtemp

# pytest's tmp_path_factory calls Path.mkdir(mode=0o700); that directory is
# unusable for the sandbox token (it cannot create children inside it), so drop
# the restrictive mode and inherit instead.
_real_mkdir = pathlib.Path.mkdir


def _inherit_acl_mkdir(self, mode=0o777, parents=False, exist_ok=False):
    return _real_mkdir(self, parents=parents, exist_ok=exist_ok)


pathlib.Path.mkdir = _inherit_acl_mkdir
