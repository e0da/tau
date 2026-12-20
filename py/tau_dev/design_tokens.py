"""Deterministic CSS custom-property generator from `schemas/design_tokens.cue` (#638)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

_REPO_ROOT = Path(__file__).resolve().parents[2]


def load_design_tokens(root: Path = _REPO_ROOT) -> dict[str, Any]:
    """Export `design_tokens` from `schemas/design_tokens.cue` via CUE."""
    proc = subprocess.run(
        ["cue", "export", "./schemas", "-e", "design_tokens", "--out", "json"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    data: object = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise ValueError("Expected `design_tokens` export to be a JSON object")
    return cast(dict[str, Any], data)


def _css_name(part: str) -> str:
    return part.replace("_", "-")


def render_tokens_css(tokens: Mapping[str, Any]) -> str:
    """Render deterministic `:root` CSS custom properties from semantic design tokens."""
    semantic_raw: object = tokens.get("semantic")
    if not isinstance(semantic_raw, Mapping):
        raise ValueError("Expected `semantic` mapping in design tokens")
    semantic = cast(Mapping[str, object], semantic_raw)

    lines = [
        "/* Generated from schemas/design_tokens.cue. Do not edit by hand. */",
        ":root {",
    ]
    for category in sorted(semantic):
        group_raw = semantic[category]
        if not isinstance(group_raw, Mapping):
            raise ValueError(f"Expected mapping for semantic token group {category!r}")
        group = cast(Mapping[str, object], group_raw)
        cat_css = _css_name(category)
        for key in sorted(group):
            value = group[key]
            if not isinstance(value, str):
                raise ValueError(f"Expected string for semantic token {category}.{key!r}")
            lines.append(f"  --{cat_css}-{_css_name(key)}: {value};")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def _resolve_output_path(path: Path) -> Path:
    if path.is_absolute() or path.exists():
        return path
    repo_candidate = _REPO_ROOT / path
    if repo_candidate.exists() or repo_candidate.parent.exists():
        return repo_candidate
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tau_dev.design_tokens")
    parser.add_argument(
        "--output",
        type=Path,
        help="Target CSS file to write or check (defaults to stdout when not checking)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail if --output is missing or out of sync with schemas/design_tokens.cue",
    )
    parser.add_argument(
        "target",
        nargs="?",
        type=Path,
        default=None,
        help="Optional positional target CSS path (alternative to --output)",
    )
    args = parser.parse_args(argv)
    raw_output = args.output or args.target
    output = _resolve_output_path(raw_output) if raw_output is not None else None

    rendered = render_tokens_css(load_design_tokens())

    if args.check:
        if output is None:
            print("--check requires --output <path> or positional <path>", file=sys.stderr)
            return 2
        if not output.is_file() or output.read_text(encoding="utf-8") != rendered:
            print(f"{output} is out of date with schemas/design_tokens.cue.", file=sys.stderr)
            return 1
        return 0

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
