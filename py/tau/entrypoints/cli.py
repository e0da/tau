"""Declarative CLI control surface for tau."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tau import compose
from tau.app import bus, ci, docs, mail, pr, release, repo
from tau.contracts.bus import BusError


def _add_bus_parser(bus_parser: argparse.ArgumentParser) -> None:
    bus_sub = bus_parser.add_subparsers(dest="bus_action", required=True)
    join_parser = bus_sub.add_parser("join", help="Make this pane a member")
    join_parser.add_argument("--label", default=None)
    bus_sub.add_parser("leave", help="Remove every subscription of this pane")
    for verb in ("subscribe", "unsubscribe"):
        bus_sub.add_parser(verb, help=f"{verb.title()} this pane to a topic").add_argument("topic")
    bus_sub.add_parser("subscriptions", help="List this pane's topics")
    bus_sub.add_parser("publish", help="Publish stdin to a topic").add_argument("topic")
    bus_sub.add_parser("send", help="Send stdin to a label or block").add_argument("target")
    bus_sub.add_parser("drain", help="Print and take every message delivered here")
    bus_watch = bus_sub.add_parser(
        "watch", help="Wait for messages: exit 0 on messages, 3 on timeout"
    )
    bus_watch.add_argument("--timeout", type=float, default=600.0)
    bus_sub.add_parser("get", help="Print a tracked value").add_argument("key")
    set_parser = bus_sub.add_parser(
        "set", help="Apply a JSON Merge Patch to a tracked value; publishes only on change"
    )
    set_parser.add_argument("key")
    set_parser.add_argument("value", metavar="patch")


def _add_mut_parser(mut_parser: argparse.ArgumentParser) -> None:
    mut_parser.add_argument(
        "action", nargs="?", choices=("run", "show", "check-pragmas"), default="run"
    )
    mut_parser.add_argument("mutant", nargs="?", default=None)
    mut_parser.add_argument("--tests", default="py/tests")
    mut_parser.add_argument("--target", default="py/tau/domain")
    mut_parser.add_argument("--prefix", default="tau.domain.")
    mut_parser.add_argument("--cache", default=".tau-cache/mut-cache.json")
    mut_parser.add_argument("--diff", default=None, help="Only mutate files changed vs git ref")
    mut_parser.add_argument(
        "--kill-matrix", default=None, help="Write full JSONL kill matrix (no stop on first kill)"
    )
    mut_parser.add_argument(
        "--survivors-out", default=None, help="Write survivors as D-094 JSONL miss records"
    )
    mut_parser.add_argument(
        "--operators", choices=("core", "full"), default="full", help="Operator set (default: full)"
    )
    mut_parser.add_argument(
        "--slowest", type=int, default=0, help="Print top N slowest tests and fixture scope hints"
    )
    mut_parser.add_argument("--fast-only", action="store_true")
    mut_parser.add_argument("--json", action="store_true", dest="as_json")


def _add_gate_parser(gate_parser: argparse.ArgumentParser) -> None:
    gate_sub = gate_parser.add_subparsers(dest="gate_action", required=True)
    for name, help_text in (
        ("start", "Start background gate for current HEAD tree (post-commit)"),
        ("run", "Run gate synchronously under machine lock for a tree SHA"),
        ("check", "Verify verdict for HEAD tree, waiting if in progress (pre-push)"),
    ):
        gp = gate_sub.add_parser(name, help=help_text)
        gp.add_argument("--gate-dir", default=None)
        if name in ("run", "check"):
            gp.add_argument("--tree", default=None)
        if name == "run":
            gp.add_argument("--force", action="store_true")


def _add_mut_and_gate_parsers(sub: Any) -> None:
    _add_mut_parser(sub.add_parser("mut", help="Fast in-memory mutation testing"))
    _add_gate_parser(sub.add_parser("gate", help="Machine-locked background mutation gate"))


def _add_ci_and_pr_parsers(sub: Any) -> None:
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
        "merge",
        help="Verify a PASS receipt (independence enforced by signed receipts, PR 91), then merge",
    )
    merge_parser.add_argument("pr_number", type=int)
    ready_parser = pr_sub.add_parser(
        "ready", help="Verify PR body, fresh PASS Review Receipt, and green CI, then mark Ready"
    )
    ready_parser.add_argument("pr_number", type=int)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tau", description="tau monorepo control surface")
    sub = parser.add_subparsers(dest="command", required=True)
    docs_parser = sub.add_parser("docs", help="Validate governed docs or generate docs/INDEX.md")
    docs_parser.add_argument("action", choices=("check", "index"))
    _add_mut_and_gate_parsers(sub)
    _add_ci_and_pr_parsers(sub)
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
    hook_parser.add_argument("--harness", required=True, choices=sorted(compose.MAIL_CODECS))
    _add_bus_parser(
        sub.add_parser("bus", help="Publish, subscribe and track state across machines")
    )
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
    store = compose.docs_store()
    result = docs.index(store, root) if action == "index" else docs.check(store, root)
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
        notes = release.plan(
            compose.release_git(),
            root,
            str(args.package),
            path=str(args.path),
            for_tag=args.for_tag,
        )
        print(notes, end="")
        return 0
    builder = compose.release_builder()
    if args.rel_action == "formula":
        rendered = release.formula(
            builder,
            root,
            str(args.package),
            tag=str(args.tag),
            sdist=str(args.sdist),
            repo=str(args.repo),
        )
        print(rendered, end="")
        return 0
    formula_path, notes_path = release.build(
        builder,
        root,
        tag=str(args.tag),
        out_dir=Path(str(args.out_dir)),
        notes_out=Path(str(args.notes_out)),
        repo=str(args.repo),
    )
    print(f"built {formula_path} and {notes_path}")
    return 0


def _cmd_mut_show(root: Path, cache_path: Path | None, mutant: str) -> int:
    from tau.app import mutation

    results_path = (
        cache_path.with_name("mut-last-run.json")
        if cache_path is not None
        else root / ".tau-cache" / "mut-last-run.json"
    )
    rec = mutation.show_recorded_mutant(results_path, mutant)
    if rec is None:
        print(f"ERROR: mutant not found in {results_path}: {mutant}", file=sys.stderr)
        return 1
    print(rec["diff"])
    killers = set(rec["killing_tests"])
    passed = set(rec.get("passed_tests", ()))
    for tid in rec["covering_tests"]:
        if tid in killers:
            outcome = "FAILED (killed)"
        elif tid in passed:
            outcome = "PASSED"
        else:
            outcome = "NOT RUN"
        print(f"  {outcome:15s} {tid}")
    print(f"status: {rec['status']}")
    return 0


def _cmd_mut(root: Path, args: argparse.Namespace) -> int:
    from tau.app import mutation
    from tau.contracts.mutation import MutationOptions

    if args.action == "check-pragmas":
        errors = mutation.check_pragmas(root / str(args.target))
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1 if errors else 0

    cache_path = None if str(args.cache) == "none" else root / str(args.cache)
    if args.action == "show" and args.mutant:
        return _cmd_mut_show(root, cache_path, str(args.mutant))

    km_path = Path(str(args.kill_matrix)) if args.kill_matrix else None
    surv_path = Path(str(args.survivors_out)) if args.survivors_out else None
    options = MutationOptions(
        cache_path=cache_path,
        fast_only=bool(args.fast_only),
        diff_base=args.diff,
        repo_root=root,
        kill_matrix_path=km_path,
        survivors_out_path=surv_path,
        operators=args.operators,
    )
    report = mutation.run_mutation_suite(
        test_path=root / str(args.tests),
        target_dir=root / str(args.target),
        module_prefix=str(args.prefix),
        options=options,
    )
    if args.as_json:
        payload = {
            "total": report.total,
            "killed": report.killed,
            "survived": report.survived,
            "no_coverage": report.no_coverage,
            "cached": report.cached,
            "kill_rate_pct": report.kill_rate_pct,
            "duration_ms": report.duration_ms,
            "survivors": [
                {
                    "module": s.spec.module_name,
                    "qualname": s.spec.qualname,
                    "lineno": s.spec.lineno,
                    "description": s.spec.description,
                }
                for s in report.survivors
            ],
            "uncovered": [
                {
                    "module": u.spec.module_name,
                    "qualname": u.spec.qualname,
                    "lineno": u.spec.lineno,
                    "description": u.spec.description,
                }
                for u in report.uncovered
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"mut: {report.killed}/{report.killed + report.survived} killed "
            f"({report.kill_rate_pct}%), {report.survived} survived, "
            f"{report.no_coverage} uncovered, {report.cached} cached "
            f"in {report.duration_ms:.0f}ms"
        )
        for s in report.survivors:
            loc = f"{s.spec.module_name}:{s.spec.lineno} {s.spec.qualname}"
            print(f"  SURVIVED {loc} ({s.spec.description})")
        if int(args.slowest) > 0:
            print(f"\nTop {int(args.slowest)} slowest tests:")
            for st in report.slow_tests[: int(args.slowest)]:
                fx = ", ".join(st.fixtures) or "none"
                print(
                    f"  {st.duration_ms:7.1f}ms | {st.nodeid} "
                    f"| fixtures=[{fx}] -> {st.suggested_scope}"
                )
    return 0


def _cmd_mail(args: argparse.Namespace) -> int:
    box = compose.mail_box(args.root)
    if args.mail_action == "send":
        print(mail.send(box, str(args.sender), str(args.recipient), sys.stdin.read()))
        return 0
    if args.mail_action == "drain":
        for message in mail.drain(box, str(args.agent)):
            print(f"=== {message.name} from {message.sender}\n{message.body}")
        return 0
    if args.mail_action == "hook":
        codec = compose.mail_codec(str(args.harness))
        print(mail.hook(box, codec, str(args.agent), sys.stdin.read()))
        return 0
    result = mail.watch(box, str(args.agent), timeout_s=float(args.timeout))
    for peer in result.silent_peers:
        print(f"ALARM {peer} is silent with unread mail")
    return 0 if result.mail_waiting else 3


def _bus_print(text: str) -> int:
    print(text)
    return 0


def _bus_drain(me: str) -> int:
    def _emit(envelopes: tuple[bus.Envelope, ...]) -> None:
        print(
            "\n".join(
                f"=== {e.topic} from {e.publisher} at {e.sent_at.isoformat()}\n{e.body}"
                for e in envelopes
            )
        )

    bus.drain(me, port=compose.bus_port(), on_messages=_emit)
    return 0


_BUS_VERBS: dict[str, Callable[[str, argparse.Namespace], int]] = {
    "join": lambda me, a: (
        bus.join(me, a.label, port=compose.bus_port(), host=compose.terminal()) or 0
    ),
    "leave": lambda me, _a: bus.leave(me, port=compose.bus_port()) or 0,
    "subscribe": lambda me, a: bus.subscribe(me, str(a.topic), port=compose.bus_port()) or 0,
    "unsubscribe": lambda me, a: bus.unsubscribe(me, str(a.topic), port=compose.bus_port()) or 0,
    "subscriptions": lambda me, _a: _bus_print(
        "\n".join(bus.subscriptions(me, port=compose.bus_port()))
    ),
    "publish": lambda me, a: _bus_print(
        bus.publish(me, str(a.topic), sys.stdin.read(), port=compose.bus_port()).id
    ),
    "send": lambda me, a: _bus_print(
        bus.send(me, str(a.target), sys.stdin.read(), port=compose.bus_port()).id
    ),
    "drain": lambda me, _a: _bus_drain(me),
    "watch": lambda me, a: (
        0 if bus.watch(me, port=compose.bus_port(), timeout_s=float(a.timeout)) else 3
    ),
    "set": lambda me, a: bus.set_state(me, str(a.key), str(a.value), port=compose.bus_port()) and 0,
}


def _cmd_bus(args: argparse.Namespace) -> int:
    """Run one bus verb; a BusError prints and exits 1."""
    try:
        if args.bus_action == "get":
            value = bus.get(str(args.key), port=compose.bus_port())
            return 1 if value is None else _bus_print(value)
        return _BUS_VERBS[str(args.bus_action)](bus.me(compose.terminal()), args)
    except BusError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _cmd_ci(args: argparse.Namespace) -> int:
    telemetry = compose.ci_telemetry()
    if args.ci_action == "stats":
        print(ci.stats(telemetry, repo=str(args.repo), limit=int(args.limit)))
        return 0
    root = repo.find_root()
    out = ci.emit(telemetry, root, start_ms=int(args.start_ms), output=str(args.output))
    print(f"emitted {out.relative_to(root)}")
    return 0


def _cmd_pr(args: argparse.Namespace) -> int:
    if args.pr_action == "merge":
        return pr.merge(int(args.pr_number))
    return pr.ready(int(args.pr_number))


def _cmd_gate(root: Path, args: argparse.Namespace) -> int:
    from tau.app import gate

    gate_dir = Path(str(args.gate_dir)) if args.gate_dir else None
    if args.gate_action == "start":
        tree, pid = gate.start_gate_background(root, gate_dir=gate_dir)
        print(f"gate started pid={pid} tree={tree[:12]}")
        return 0
    if args.gate_action == "run":
        tree = str(args.tree) if args.tree else None
        verdict = gate.run_gate_for_tree(
            root, tree_sha=tree, gate_dir=gate_dir, force=bool(args.force)
        )
        print(
            f"gate {verdict.status} tree={verdict.tree_sha[:12]} "
            f"killed={verdict.killed} survived={verdict.survived}"
        )
        for surv in verdict.survivors:
            print(f"  SURVIVED {surv}", file=sys.stderr)
        return 0 if verdict.status == "passed" else 1
    tree = str(args.tree) if args.tree else None
    stdin_text = None if sys.stdin.isatty() else sys.stdin.read()
    allowed, verdict = gate.check_gate_for_push(
        root, gate_dir=gate_dir, tree_sha=tree, stdin_text=stdin_text
    )
    if allowed and verdict is not None:
        print(f"gate passed tree={verdict.tree_sha[:12]} run={verdict.run.id}")
        return 0
    ref_label = verdict.tree_sha[:12] if verdict is not None else (tree[:12] if tree else "HEAD")
    print(f"ERROR: no passing gate verdict for ref={ref_label}.", file=sys.stderr)
    if verdict is not None:
        for surv in verdict.survivors:
            print(f"  SURVIVED {surv}", file=sys.stderr)
    return 1


_COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "docs": lambda args: _cmd_docs(str(args.action), repo.find_root()),
    "ci": lambda args: _cmd_ci(args),
    "pr": lambda args: _cmd_pr(args),
    "mail": lambda args: _cmd_mail(args),
    "bus": lambda args: _cmd_bus(args),
    "release": lambda args: _cmd_release(repo.find_root(), args),
    "mut": lambda args: _cmd_mut(repo.find_root(), args),
    "gate": lambda args: _cmd_gate(repo.find_root(), args),
}


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    raise SystemExit(_COMMANDS[str(args.command)](args))


if __name__ == "__main__":
    main()
