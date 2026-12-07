"""CLI control surface for tau."""

from __future__ import annotations

import argparse
import hashlib
import sys
import tomllib
from pathlib import Path
from typing import cast

from tau.adapters.docs_fs import load_governed_docs
from tau.adapters.gh_pr import merge_stack_guarded, ready_pr_guarded
from tau.adapters.gh_telemetry import emit_telemetry_event, fetch_recent_telemetry
from tau.adapters.git_release import commits_since, latest_package_tag
from tau.adapters.release_build import build_python_release, load_pyproject_scripts
from tau.adapters.templates import load_template
from tau.domain.ci_stats import render_summary_table, summarize_events
from tau.domain.docs import render_index, validate_graph
from tau.domain.homebrew import FormulaSpec, collect_lock_resources, render_python_formula
from tau.domain.release import SemVer, compute_next_version, render_release_notes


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
    parser = argparse.ArgumentParser(prog="tau", description="tau monorepo control surface")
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
    ready_parser = pr_sub.add_parser(
        "ready", help="Verify PR body, fresh PASS Review Receipt, and green CI, then mark Ready"
    )
    ready_parser.add_argument("pr_number", type=int)
    rel_parser = sub.add_parser("release", help="Plan SemVer releases and changelog rollups")
    rel_sub = rel_parser.add_subparsers(dest="rel_action", required=True)
    plan_parser = rel_sub.add_parser("plan", help="Compute next SemVer and release notes")
    plan_parser.add_argument("package")
    plan_parser.add_argument("--path", default=".")
    plan_parser.add_argument("--for-tag", default=None)
    formula_parser = rel_sub.add_parser(
        "formula", help="Render a Homebrew Python formula from uv.lock and sdist"
    )
    formula_parser.add_argument("package")
    formula_parser.add_argument("--tag", required=True)
    formula_parser.add_argument("--sdist", required=True)
    formula_parser.add_argument("--repo", default="e0da/tau")
    build_parser = rel_sub.add_parser(
        "build", help="Build wheel/sdist, Homebrew formula, and release notes for a tag"
    )
    build_parser.add_argument("tag")
    build_parser.add_argument("--out-dir", default="dist")
    build_parser.add_argument("--notes-out", default="release-notes.md")
    build_parser.add_argument("--repo", default="e0da/tau")
    return parser


def _run_release_formula(root: Path, args: argparse.Namespace) -> int:
    raw_sdist = Path(str(args.sdist))
    sdist_path = raw_sdist if raw_sdist.is_absolute() else root / raw_sdist
    sdist_sha = hashlib.sha256(sdist_path.read_bytes()).hexdigest()
    lock_data = cast(
        dict[str, object], tomllib.loads((root / "py" / "uv.lock").read_text(encoding="utf-8"))
    )
    description, _ = load_pyproject_scripts(root)
    spec = FormulaSpec(
        package=str(args.package),
        description=description,
        homepage=f"https://github.com/{args.repo}",
        license_id="MIT",
        sdist_url=(
            f"https://github.com/{args.repo}/releases/download/{args.tag}/{sdist_path.name}"
        ),
        sdist_sha256=sdist_sha,
    )
    resources = collect_lock_resources(lock_data, "tau")
    rendered = render_python_formula(
        spec,
        resources,
        formula_template=load_template("homebrew_formula.rb.tmpl"),
        resource_template=load_template("homebrew_resource.rb.tmpl"),
    )
    print(rendered, end="")
    return 0


def _run_release(root: Path, args: argparse.Namespace) -> int:
    if args.rel_action == "plan":
        latest = latest_package_tag(root, args.package, exclude_tag=args.for_tag)
        since_tag, current_ver = (latest[0], latest[1]) if latest else (None, None)
        commits = commits_since(root, since_tag, args.path)
        if args.for_tag is not None:
            ver_str = str(args.for_tag).removeprefix(f"{args.package}/")
            next_ver = SemVer.parse(ver_str)
            _, bump = compute_next_version(current_ver, commits)
        else:
            next_ver, bump = compute_next_version(current_ver, commits)
        print(render_release_notes(args.package, next_ver, bump, commits), end="")
        return 0
    if args.rel_action == "formula":
        return _run_release_formula(root, args)
    formula_path, notes_path = build_python_release(
        root,
        tag=str(args.tag),
        out_dir=Path(str(args.out_dir)),
        notes_out=Path(str(args.notes_out)),
        repo=str(args.repo),
    )
    print(f"built {formula_path} and {notes_path}")
    return 0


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
    if args.command == "pr" and args.pr_action == "ready":
        raise SystemExit(ready_pr_guarded(args.pr_number))
    if args.command == "release":
        root = find_repo_root(Path.cwd())
        raise SystemExit(_run_release(root, args))


if __name__ == "__main__":
    main()
