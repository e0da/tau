"""Repo maintenance tasks invoked by mise.toml without inline shell scripts (#415)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tau_dev.repo_tasks")
    parser.add_argument("task", choices=("schemas-export", "check-files"))
    args = parser.parse_args(argv)
    if args.task == "schemas-export":
        return export_schemas()
    return check_files()


if __name__ == "__main__":
    raise SystemExit(main())
