"""Declarative CLI control surface for tau."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tau.app import ci, docs, mail, pr, release, repo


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
    mail_parser = sub.add_parser("mail", help="Message other agents through a file mailbox")
    mail_parser.add_argument("--root", type=Path, default=None, help="Mailbox root directory")
    mail_sub = mail_parser.add_subparsers(dest="mail_action", required=True)
    send_parser = mail_sub.add_parser("send", help="Send stdin as one message")
    send_parser.add_argument("--from", dest="sender", required=True)
    send_parser.add_argument("--to", dest="recipient", required=True)
    drain_parser = mail_sub.add_parser("drain", help="Print and file every unread message")
    drain_parser.add_argument("--agent", required=True)
    watch_parser = mail_sub.add_parser("watch", help="Wait for mail; exit 0 on mail, 3 on timeout")
    watch_parser.add_argument("--agent", required=True)
    watch_parser.add_argument("--timeout", type=float, default=600.0, help="Seconds")
    hook_parser = mail_sub.add_parser(
        "hook", help="Answer a harness hook (stdin JSON to stdout JSON)"
    )
    hook_parser.add_argument("--agent", required=True)
    hook_parser.add_argument("--harness", required=True, choices=sorted(mail.CODECS))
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


def _cmd_docs(action: str, root: Path) -> int:
    result = docs.index(root) if action == "index" else docs.check(root)
    if result.errors:
        for err in result.errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    if result.stale:
        print(
            "ERROR: docs/INDEX.md is missing or stale. Run `mise run docs:index`.",
            file=sys.stderr,
        )
        return 1
    if action == "index":
        print(f"wrote {result.index_path.relative_to(root)} ({result.doc_count} docs)")
    else:
        print(f"docs:check passed ({result.doc_count} governed docs validated)")
    return 0


def _cmd_release(root: Path, args: argparse.Namespace) -> int:
    if args.rel_action == "plan":
        notes = release.plan(root, str(args.package), path=str(args.path), for_tag=args.for_tag)
        print(notes, end="")
        return 0
    if args.rel_action == "formula":
        rendered = release.formula(
            root,
            str(args.package),
            tag=str(args.tag),
            sdist=str(args.sdist),
            repo=str(args.repo),
        )
        print(rendered, end="")
        return 0
    formula_path, notes_path = release.build(
        root,
        tag=str(args.tag),
        out_dir=Path(str(args.out_dir)),
        notes_out=Path(str(args.notes_out)),
        repo=str(args.repo),
    )
    print(f"built {formula_path} and {notes_path}")
    return 0


def _cmd_mail(args: argparse.Namespace) -> int:
    root: Path | None = args.root
    if args.mail_action == "send":
        print(mail.send(str(args.sender), str(args.recipient), sys.stdin.read(), root=root))
        return 0
    if args.mail_action == "drain":
        for message in mail.drain(str(args.agent), root=root):
            print(f"=== {message.name} from {message.sender}\n{message.body}")
        return 0
    if args.mail_action == "hook":
        print(mail.hook(str(args.agent), str(args.harness), sys.stdin.read(), root=root))
        return 0
    result = mail.watch(str(args.agent), timeout_s=float(args.timeout), root=root)
    for peer in result.silent_peers:
        print(f"ALARM {peer} is silent with unread mail")
    return 0 if result.mail_waiting else 3


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "docs":
        raise SystemExit(_cmd_docs(str(args.action), repo.find_root()))
    if args.command == "ci" and args.ci_action == "stats":
        print(ci.stats(repo=str(args.repo), limit=int(args.limit)))
        raise SystemExit(0)
    if args.command == "ci" and args.ci_action == "emit":
        root = repo.find_root()
        out = ci.emit(root, start_ms=int(args.start_ms), output=str(args.output))
        print(f"emitted {out.relative_to(root)}")
        raise SystemExit(0)
    if args.command == "pr" and args.pr_action == "merge":
        raise SystemExit(pr.merge(int(args.pr_number)))
    if args.command == "pr" and args.pr_action == "ready":
        raise SystemExit(pr.ready(int(args.pr_number)))
    if args.command == "mail":
        raise SystemExit(_cmd_mail(args))
    if args.command == "release":
        raise SystemExit(_cmd_release(repo.find_root(), args))


if __name__ == "__main__":
    main()
