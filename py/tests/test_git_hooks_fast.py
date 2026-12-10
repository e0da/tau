"""Git hooks stay fast: mutation runs on demand and nightly, never inside a commit or push."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MUTATION = re.compile(r"\btau\s+(gate|mut)\b")


def _hook_sources() -> dict[str, str]:
    sources = {"lefthook.yml": (REPO / "lefthook.yml").read_text(encoding="utf-8")}
    hook_dir = REPO / ".lefthook"
    if hook_dir.is_dir():
        for path in sorted(hook_dir.rglob("*")):
            if path.is_file():
                sources[str(path.relative_to(REPO))] = path.read_text(encoding="utf-8")
    return sources


def test_no_hook_runs_mutation() -> None:
    offenders = [name for name, text in _hook_sources().items() if MUTATION.search(text)]
    assert offenders == []


def test_no_hook_runs_after_each_commit() -> None:
    lefthook = (REPO / "lefthook.yml").read_text(encoding="utf-8")
    assert re.search(r"^post-commit:", lefthook, re.MULTILINE) is None
