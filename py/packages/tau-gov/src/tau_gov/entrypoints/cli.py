"""CLI control surface for tau-gov."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tau_gov.adapters.docs_fs import load_governed_docs
from tau_gov.adapters.gh_pr import merge_stack_guarded
from tau_gov.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau_gov.domain.ci_stats import render_summary_table, summarize_events
from tau_gov.domain.docs import render_index, validate_graph


def find_repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "mise.toml").is_file() and (candidate / "schemas").is_dir():
            return candidate
    raise FileNotFoundError(f"Could not locate tau repo root from {start}")


def run_docs(action: str, root: Path) -> int:
    schema_file = root / "schemas" / "doc-frontmatter.cue"
    index_file = root / "docs" / "INDEX.md"

    docs, errors = load_governed_docs(root, schema_file)
    errors.extend(validate_graph(docs))
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    rendered = render_index(docs)
    if action == "index":
        index_file.write_text(rendered, encoding="utf-8")
        print(f"wrote {index_file.relative_to(root)} ({len(docs)} docs)")
        return 0

    if not index_file.is_file() or index_file.read_text(encoding="utf-8") != rendered:
        print(
            "ERROR: docs/INDEX.md is missing or stale. Run `mise run docs:index`.",
            file=sys.stderr,
        )
        return 1

    print(f"docs:check passed ({len(docs)} governed docs validated)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tau-gov", description="tau governance control surface")
    sub = parser.add_subparsers(dest="command", required=True)
    docs_parser = sub.add_parser("docs", help="Validate governed docs or generate docs/INDEX.md")
    docs_parser.add_argument("action", choices=("check", "index"))
    ci_parser = sub.add_parser("ci", help="Inspect CI telemetry")
    ci_sub = ci_parser.add_subparsers(dest="ci_action", required=True)
    stats_parser = ci_sub.add_parser("stats", help="Summarize recent CI telemetry artifacts")
    stats_parser.add_argument("--repo", default="e0da/tau")
    stats_parser.add_argument("--limit", type=int, default=30)
    emit_parser = ci_sub.add_parser("emit", help="Emit and validate CI telemetry JSONL event")
    emit_parser.add_argument("--start-ms", type=int, required=True)
    emit_parser.add_argument("--output", default=".tau-cache/ci-telemetry.jsonl")
    pr_parser = sub.add_parser("pr", help="Guarded pull request operations")
    pr_sub = pr_parser.add_subparsers(dest="pr_action", required=True)
    merge_parser = pr_sub.add_parser(
        "merge", help="Verify independent Review Receipt, then squash-merge stack"
    )
    merge_parser.add_argument("pr_number", type=int)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "docs":
        root = find_repo_root(Path.cwd())
        raise SystemExit(run_docs(args.action, root))
    if args.command == "ci" and args.ci_action == "stats":
        events = fetch_recent_telemetry(args.repo, args.limit)
        print(render_summary_table(summarize_events(events)))
        raise SystemExit(0)
    if args.command == "ci" and args.ci_action == "emit":
        root = find_repo_root(Path.cwd())
        out = emit_telemetry_event(root, args.start_ms, root / args.output)
        print(f"emitted {out.relative_to(root)}")
        raise SystemExit(0)
    if args.command == "pr" and args.pr_action == "merge":
        raise SystemExit(merge_stack_guarded(args.pr_number))


if __name__ == "__main__":
    main()
