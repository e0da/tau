"""Declarative CLI control surface for tau."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from tau.app import bus, ci, docs, mail, overlay, pr, release, repo
from tau.app.docs import index as docs_index
from tau.app.mail import hook as mail_hook
from tau.app.release import formula as release_formula
from tau.app.repo import git_hook
from tau.contracts.bus import BusError
from tau.domain.bus import Envelope
from tau.domain.ci_stats import render_summary_table

_PR_ACTIONS = {
    "merge": "Merge a stack whose every layer is approved, green and ready",
    "ready": "Mark a PR ready once it is approved and green",
    "sync": "Carry the review App's approval to every layer a restack left unchanged",
}


def _add_pr_parser(pr_parser: argparse.ArgumentParser) -> None:
    pr_sub = pr_parser.add_subparsers(dest="pr_action", required=True)
    for action, help_text in _PR_ACTIONS.items():
        pr_sub.add_parser(action, help=help_text).add_argument("pr_number", type=int)


def _add_repo_parser(repo_parser: argparse.ArgumentParser) -> None:
    repo_sub = repo_parser.add_subparsers(dest="repo_resource", required=True)
    git_hook_parser = repo_sub.add_parser("git-hook", help="Commands git hooks run")
    git_hook_sub = git_hook_parser.add_subparsers(dest="git_hook_action", required=True)
    git_hook_run = git_hook_sub.add_parser(
        "run",
        help="Run one git hook command; on failure keep its output in <git common dir>/hook-logs/",
    )
    git_hook_run.add_argument("name")
    git_hook_run.add_argument("argv", nargs=argparse.REMAINDER, help="-- then the command")


def _add_overlay_parser(overlay_parser: argparse.ArgumentParser) -> None:
    sync_parser = overlay_parser.add_subparsers(dest="overlay_action", required=True).add_parser(
        "sync", help="Write tau's user-level config from the chain"
    )
    mode = sync_parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Exit 1 on drift; write nothing")
    mode.add_argument("--validate", action="store_true", help="Refuse a conflict; write nothing")


def _cmd_overlay(args: argparse.Namespace) -> int:
    return overlay.sync(check=bool(args.check), validate=bool(args.validate))


_BUS_CLI: dict[str, tuple[str, dict[str, tuple[str, tuple[str, ...]]]]] = {
    "member": (
        "This pane as a bus member",
        {
            "get": ("Print this pane's member id", ()),
            "join": ("Make this pane a member", ()),
            "leave": ("Remove every subscription of this pane", ()),
        },
    ),
    "subscription": (
        "This pane's topic patterns",
        {
            "create": ("Subscribe to a topic", ("topic",)),
            "delete": ("Unsubscribe from a topic", ("topic",)),
            "list": ("List this pane's topics", ()),
        },
    ),
    "message": (
        "Messages on topics",
        {
            "publish": ("Publish stdin to a topic", ("topic",)),
            "send": ("Send stdin to a label or member", ("target",)),
        },
    ),
    "inbox": (
        "Messages waiting for this pane",
        {
            "drain": ("Print and take every message waiting", ()),
            "watch": ("Exit 0 when messages wait, 3 on timeout", ()),
        },
    ),
    "state": (
        "Tracked values",
        {
            "get": ("Print a tracked value", ("key",)),
            "update": ("Apply a JSON Merge Patch; publishes only on change", ("key", "patch")),
        },
    ),
}


def _add_bus_parser(bus_parser: argparse.ArgumentParser) -> None:
    """`tau bus <resource> <verb>` (C4)."""
    resources = bus_parser.add_subparsers(dest="bus_resource", required=True)
    made: dict[tuple[str, str], argparse.ArgumentParser] = {}
    for resource, (resource_help, verbs) in _BUS_CLI.items():
        verb_parsers = resources.add_parser(resource, help=resource_help).add_subparsers(
            dest="bus_action", required=True
        )
        for verb, (verb_help, positionals) in verbs.items():
            made[resource, verb] = verb_parser = verb_parsers.add_parser(verb, help=verb_help)
            for positional in positionals:
                verb_parser.add_argument(positional)
    made["member", "join"].add_argument("--label", default=None)
    made["inbox", "watch"].add_argument("--timeout", type=float, default=600.0)


def _add_docs_parser(docs_parser: argparse.ArgumentParser) -> None:
    docs_sub = docs_parser.add_subparsers(dest="action", required=True)
    docs_sub.add_parser("check", help="Validate governed docs; fail on a stale generated doc")
    index_parser = docs_sub.add_parser("index", help="docs/INDEX.md, from doc front matter")
    index_sub = index_parser.add_subparsers(dest="index_action", required=True)
    index_sub.add_parser("render", help="Render docs/INDEX.md")
    glossary_parser = docs_sub.add_parser("glossary", help="GLOSSARY.md, from the registry")
    glossary_sub = glossary_parser.add_subparsers(dest="glossary_action", required=True)
    glossary_sub.add_parser("render", help="Render GLOSSARY.md from schemas/vocabulary.cue")


def _add_ci_parser(ci_parser: argparse.ArgumentParser) -> None:
    ci_sub = ci_parser.add_subparsers(dest="ci_resource", required=True)
    ci_sub.add_parser("run", help="Run this repo's CI: tau's checks, or an overlay's")
    telemetry = ci_sub.add_parser("telemetry", help="The JSONL events CI runs emit").add_subparsers(
        dest="ci_action", required=True
    )
    list_parser = telemetry.add_parser("list", help="Summarize recent CI telemetry artifacts")
    list_parser.add_argument("--repo", default="e0da/tau")
    list_parser.add_argument("--limit", type=int, default=30)
    create_parser = telemetry.add_parser("create", help="Emit and validate a telemetry event")
    create_parser.add_argument("--start-ms", type=int, required=True)
    create_parser.add_argument("--output", default=".tau-cache/ci-telemetry.jsonl")
    check_run = ci_sub.add_parser(
        "check-run", help="GitHub check runs, posted and read as the review App"
    ).add_subparsers(dest="ci_action", required=True)
    post = check_run.add_parser("create", help="Post a completed check run on a commit")
    post.add_argument("--repo", required=True)
    post.add_argument("--sha", required=True)
    post.add_argument("--name", required=True)
    post.add_argument("--conclusion", required=True, choices=("success", "failure"))
    post.add_argument("--summary-file", type=Path, default=None)
    fresh = check_run.add_parser("check", help="Fail unless the latest check run is fresh")
    fresh.add_argument("--repo", required=True)
    fresh.add_argument("--ref", default="main")
    fresh.add_argument("--name", required=True)
    fresh.add_argument("--max-age-hours", type=float, required=True)


def _cmd_ci(args: argparse.Namespace) -> int:
    if args.ci_resource == "run":
        return ci.run()
    if args.ci_resource == "check-run":
        return _cmd_check_run(args)
    return _cmd_telemetry(args)


def _cmd_check_run(args: argparse.Namespace) -> int:
    if args.ci_action == "create":
        return ci.check_run.create(
            repo=str(args.repo),
            sha=str(args.sha),
            name=str(args.name),
            conclusion=str(args.conclusion),
            summary_file=args.summary_file,
        )
    return ci.check_run.check(
        repo=str(args.repo),
        ref=str(args.ref),
        name=str(args.name),
        max_age_hours=float(args.max_age_hours),
    )


def _cmd_telemetry(args: argparse.Namespace) -> int:
    if args.ci_action == "list":
        print(
            render_summary_table(
                list(ci.telemetry.list(repo=str(args.repo), limit=int(args.limit)))
            )
        )
        return 0
    root = repo.get()
    out = ci.telemetry.create(root, start_ms=int(args.start_ms), output=str(args.output))
    print(f"emitted {out.relative_to(root)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tau", description="tau monorepo control surface")
    sub = parser.add_subparsers(dest="command", required=True)
    _add_docs_parser(sub.add_parser("docs", help="Validate governed docs or render generated ones"))
    _add_ci_parser(sub.add_parser("ci", help="Run CI, and read or post its results"))
    _add_pr_parser(sub.add_parser("pr", help="Guarded pull request operations"))
    _add_repo_parser(sub.add_parser("repo", help="Operate on this repository"))
    _add_overlay_parser(sub.add_parser("overlay", help="Generate the chain's user-level files"))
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
    hook_run = (
        mail_sub.add_parser("hook", help="Harness hook calls")
        .add_subparsers(dest="hook_action", required=True)
        .add_parser("run", help="Answer a harness hook (stdin JSON to stdout JSON)")
    )
    hook_run.add_argument("--agent", required=True)
    hook_run.add_argument("--harness", required=True, choices=sorted(mail.CODECS))
    _add_bus_parser(
        sub.add_parser("bus", help="Publish, subscribe and track state across machines")
    )
    rel_parser = sub.add_parser("release", help="Plan SemVer releases and changelog rollups")
    rel_sub = rel_parser.add_subparsers(dest="rel_action", required=True)
    plan_parser = rel_sub.add_parser("plan", help="Compute next SemVer and release notes")
    plan_parser.add_argument("package")
    plan_parser.add_argument("--path", default=".")
    plan_parser.add_argument("--for-tag", default=None)
    formula_parser = (
        rel_sub.add_parser("formula", help="The release's Homebrew formula")
        .add_subparsers(dest="formula_action", required=True)
        .add_parser("render", help="Render a Homebrew Python formula from uv.lock and sdist")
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
    if action == "glossary":
        print(f"wrote {docs.glossary.render(root).relative_to(root)}")
        return 0
    result = docs_index.render(root) if action == "index" else docs.check(root)
    problems = list(result.errors)
    if result.stale:
        problems.append("docs/INDEX.md is missing or stale. Run `mise run docs:index`.")
    if result.glossary_stale:
        problems.append("GLOSSARY.md is missing or stale. Run `mise run docs:glossary`.")
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if problems:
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
        rendered = release_formula.render(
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
        print(mail_hook.run(str(args.agent), str(args.harness), sys.stdin.read(), root=root))
        return 0
    result = mail.watch(str(args.agent), timeout_s=float(args.timeout), root=root)
    for peer in result.silent_peers:
        print(f"ALARM {peer} is silent with unread mail")
    return 0 if result.mail_waiting else 3


def _bus_print(text: str) -> int:
    print(text)
    return 0


def _bus_drain(me: str) -> int:
    def _emit(envelopes: tuple[Envelope, ...]) -> None:
        print(
            "\n".join(
                f"=== {e.topic} from {e.publisher} at {e.sent_at.isoformat()}\n{e.body}"
                for e in envelopes
            )
        )

    bus.inbox.drain(me, on_messages=_emit)
    return 0


_BUS_COMMANDS: dict[tuple[str, str], Callable[[str, argparse.Namespace], int]] = {
    ("member", "get"): lambda me, _a: _bus_print(me),
    ("member", "join"): lambda me, a: bus.member.join(me, a.label) or 0,
    ("member", "leave"): lambda me, _a: bus.member.leave(me) or 0,
    ("subscription", "create"): lambda me, a: bus.subscription.create(me, str(a.topic)) or 0,
    ("subscription", "delete"): lambda me, a: bus.subscription.delete(me, str(a.topic)) or 0,
    ("subscription", "list"): lambda me, _a: _bus_print("\n".join(bus.subscription.list(me))),
    ("message", "publish"): lambda me, a: _bus_print(
        bus.message.publish(me, str(a.topic), sys.stdin.read()).id
    ),
    ("message", "send"): lambda me, a: _bus_print(
        bus.message.send(me, str(a.target), sys.stdin.read()).id
    ),
    ("inbox", "drain"): lambda me, _a: _bus_drain(me),
    ("inbox", "watch"): lambda me, a: 0 if bus.inbox.watch(me, timeout_s=float(a.timeout)) else 3,
    ("state", "update"): lambda me, a: bus.state.update(me, str(a.key), str(a.patch)) and 0,
}


def _cmd_bus(args: argparse.Namespace) -> int:
    """Run one bus command; a BusError prints and exits 1."""
    command = (str(args.bus_resource), str(args.bus_action))
    try:
        if command == ("state", "get"):
            value = bus.state.get(str(args.key))
            return 1 if value is None else _bus_print(value)
        return _BUS_COMMANDS[command](bus.member.get(), args)
    except BusError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _cmd_git_hook_run(args: argparse.Namespace) -> int:
    name = str(args.name)
    result = git_hook.run(name, list(args.argv))
    if result.kept is not None:
        print(
            f"git-hook: {name} failed (exit {result.status}); output kept in {result.kept}",
            file=sys.stderr,
        )
    return result.status


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command == "docs":
        raise SystemExit(_cmd_docs(str(args.action), repo.get()))
    if args.command == "ci":
        raise SystemExit(_cmd_ci(args))
    if args.command == "pr":
        action = {"merge": pr.merge, "ready": pr.ready, "sync": pr.sync}[str(args.pr_action)]
        raise SystemExit(action(int(args.pr_number)))
    if args.command in ("mail", "bus", "repo", "overlay"):
        handlers = {
            "mail": _cmd_mail,
            "bus": _cmd_bus,
            "repo": _cmd_git_hook_run,
            "overlay": _cmd_overlay,
        }
        raise SystemExit(handlers[args.command](args))
    if args.command == "release":
        raise SystemExit(_cmd_release(repo.get(), args))


if __name__ == "__main__":
    main()
