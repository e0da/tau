"""Repo maintenance tasks invoked by mise.toml without inline shell scripts (#415)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PY_TESTS_DIR = _REPO_ROOT / "py" / "tests"

_HEAVY_TEST_FILES: tuple[str, ...] = (
    "test_pr_bookkeeping.py",
    "test_bus_conformance_model.py",
    "test_readme_doctest.py",
    "test_capability_lifecycle_model.py",
    "test_pr_provenance_model.py",
    "test_quint_runner.py",
    "test_live_dashboard_model.py",
    "test_bus_state_crash_model.py",
    "test_bus_reliability.py",
    "test_causal_graph_model.py",
    "test_durable_resolver_model.py",
)

_REQUIRED_FILES = (
    "LICENSE",
    "README.md",
    "AGENTS.md",
    "GLOSSARY.md",
    ".editorconfig",
    ".gitignore",
)

_SCHEMA_EXPORTS: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
    (
        ("schemas/doc-frontmatter.cue",),
        "#DocFrontMatter",
        "jsonschema",
        "schemas/generated/doc-frontmatter.schema.json",
    ),
    (
        ("schemas/ci-telemetry.cue",),
        "#CITelemetryEvent",
        "jsonschema",
        "schemas/generated/ci-telemetry.schema.json",
    ),
    (
        ("schemas/channels.cue",),
        "#ChannelRegistry",
        "jsonschema",
        "schemas/generated/channels.schema.json",
    ),
    (
        ("schemas/vocabulary.cue",),
        "#Vocabulary",
        "jsonschema",
        "schemas/generated/vocabulary.schema.json",
    ),
    (
        ("schemas/architecture.cue", "schemas/vocabulary.cue"),
        "architecture",
        "json",
        "schemas/generated/architecture.json",
    ),
)


def export_schemas(root: Path = _REPO_ROOT) -> int:
    """Export canonical CUE schemas into `schemas/generated/`."""
    (root / "schemas" / "generated").mkdir(parents=True, exist_ok=True)
    for sources, expr, fmt, out_rel in _SCHEMA_EXPORTS:
        proc = subprocess.run(
            ["cue", "export", *sources, "-e", expr, "--out", fmt],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if proc.returncode != 0:
            print(proc.stderr.strip(), file=sys.stderr)
            return proc.returncode
        (root / out_rel).write_text(proc.stdout, encoding="utf-8")
    return 0


def check_files(root: Path = _REPO_ROOT) -> int:
    """Verify required top-level repo files and CLAUDE.md symlink."""
    for name in _REQUIRED_FILES:
        if not (root / name).is_file():
            print(f"missing required file: {name}", file=sys.stderr)
            return 1
    if not (root / "CLAUDE.md").is_symlink():
        print("CLAUDE.md must be a symlink to AGENTS.md", file=sys.stderr)
        return 1
    print("tau checks passed")
    return 0


def parse_shard(spec: str) -> tuple[int, int]:
    """Parse an 'I/N' shard spec (1-based index, positive count)."""
    raw_index, sep, raw_count = spec.strip().partition("/")
    if not sep or "/" in raw_count:
        raise ValueError(f"invalid shard spec {spec!r}; expected I/N (e.g. 1/2)")
    try:
        index, count = int(raw_index), int(raw_count)
    except ValueError as exc:
        raise ValueError(f"invalid shard spec {spec!r}; expected integer I/N") from exc
    if count < 1 or index < 1 or index > count:
        raise ValueError(f"invalid shard spec {spec!r}; require 1 <= index <= count")
    return index, count


def discover_py_test_files(tests_dir: Path = _PY_TESTS_DIR) -> list[str]:
    """Return all `tests/test_*.py` paths ordered heaviest/model-first for LPT sharding."""
    priority = {name: i for i, name in enumerate(_HEAVY_TEST_FILES)}
    files = sorted(p.name for p in tests_dir.glob("test_*.py") if p.is_file())

    def sort_key(name: str) -> tuple[int, int, str]:
        if name in priority:
            return (0, priority[name], name)
        if name.endswith("_model.py"):
            return (1, 0, name)
        return (2, 0, name)

    return [f"tests/{name}" for name in sorted(files, key=sort_key)]


def select_py_test_shard(
    test_files: Sequence[str], shard_index: int, shard_count: int
) -> list[str]:
    """Partition LPT-ordered pytest files via deterministic snake-draft sharding."""
    if shard_count < 1 or shard_index < 1 or shard_index > shard_count:
        raise ValueError(
            f"invalid shard ({shard_index}/{shard_count}); require 1 <= index <= count"
        )
    if shard_count == 1:
        return list(test_files)
    target = shard_index - 1
    selected: list[str] = []
    for pos, path in enumerate(test_files):
        band, offset = divmod(pos, shard_count)
        bucket = offset if band % 2 == 0 else shard_count - 1 - offset
        if bucket == target:
            selected.append(path)
    return selected


def run_py_test_shard(
    shard_spec: str,
    pytest_args: Sequence[str],
    *,
    root: Path = _REPO_ROOT,
) -> int:
    """Run pytest on one deterministic shard of `py/tests/test_*.py`."""
    try:
        index, count = parse_shard(shard_spec)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    files = select_py_test_shard(discover_py_test_files(root / "py" / "tests"), index, count)
    if not files:
        print(f"error: empty shard {index}/{count}", file=sys.stderr)
        return 1
    print(f"py-test-shard {index}/{count}: {len(files)} test files", flush=True)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *pytest_args, *files],
        cwd=root / "py",
        check=False,
    )
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw:
        split_at = raw.index("--")
        head, extra = raw[:split_at], raw[split_at + 1 :]
    else:
        head, extra = raw, []
    parser = argparse.ArgumentParser(prog="tau_dev.repo_tasks")
    parser.add_argument("task", choices=("schemas-export", "check-files", "py-test-shard"))
    parser.add_argument("--shard", default=None, help="Shard spec I/N for py-test-shard")
    args = parser.parse_args(head)
    if args.task == "schemas-export":
        return export_schemas()
    if args.task == "check-files":
        return check_files()
    if not args.shard:
        print("error: --shard I/N is required for py-test-shard", file=sys.stderr)
        return 2
    return run_py_test_shard(args.shard, extra)


if __name__ == "__main__":
    raise SystemExit(main())
