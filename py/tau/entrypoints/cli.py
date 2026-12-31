"""Declarative CLI control surface for tau."""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import cast

from tau.app.host import HostRunOptions
from tau.app.lane import LifecycleReport, ObserveReport, ProvisionRequest, TidyReport
from tau.app.mail import CODECS
from tau.composition import (
    actions,
    assurance_ledger,
    deck_store,
    default_deck_path,
    host_driver,
    issue_body,
    issue_label_declarations,
    issue_label_read_plan,
    peel_git,
)
from tau.composition import (
    harness as resolve_harness,
)
from tau.contracts.assurance import AssuranceLedgerError
from tau.contracts.bus import BusError, Envelope
from tau.contracts.deck import AddCardRequest, CardAnswer, CardState, DeckError, ListStateFilter
from tau.contracts.forge import IssueLabelError
from tau.contracts.harness import SessionBinding
from tau.contracts.peel_git import InvalidPeelInputError, PeelError, PeelStatus
from tau.contracts.pr import DraftRequiredError, NewPR, PRContextError, WipCapError
from tau.contracts.rollout import ReleaseArtifact, RolloutError
from tau.contracts.stack import SingleStackViolation, StackError
from tau.contracts.system_model import SystemModelPort, TraceReport
from tau.contracts.usage import Harness, Reading
from tau.domain.ci_stats import render_summary_table
from tau.domain.decision_graph import PrFileChange
from tau.domain.deck import card_to_dict, render_table
from tau.domain.host import exit_code_for_outcome
from tau.domain.issue_views import (
    DeltaViewOptions,
    IssueViewError,
    parse_baseline_snapshot,
    parse_issue_records,
    parse_proposal_alias_policies,
    render_json,
    render_markdown,
)
from tau.domain.maturity import render_report_json, render_report_table


def _add_usage_parser(usage_parser: argparse.ArgumentParser) -> None:
    usage_sub = usage_parser.add_subparsers(dest="usage_action", required=True)
    for action_name, action_help in (
        ("sample", "Read local harness quotas and append active readings"),
        ("project", "Project burn and exhaustion from recorded readings"),
        ("status", "Show the latest active recorded readings"),
    ):
        usage_cmd = usage_sub.add_parser(action_name, help=action_help)
        usage_cmd.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")


def _add_harness_hook_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="harness_hook_action", required=True)
    run_parser = sub.add_parser("run", help="Run lefthook for an agent harness hook event")
    run_parser.add_argument("event", help="Hook event name (e.g. pre-tool-use)")
    run_parser.add_argument(
        "--harness",
        required=True,
        help="Harness name (e.g. antigravity, claude, codex)",
    )
    check_parser = sub.add_parser("check", help="Run one named harness hook gate check")
    check_parser.add_argument(
        "gate",
        help=(
            "Gate name (ready, main-push, outbound-deny, session-start, "
            "agent-repo, hooks-on, mise-shims)"
        ),
    )


def _add_issue_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="issue_action", required=True)
    create = actions.add_parser("create", help="File an issue with a declared kind")
    create.add_argument("repository", help="Owning GitHub repository in owner/name form")
    create.add_argument("--kind", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--body-file", type=Path, required=True)
    create.add_argument(
        "--proposal-prefix",
        default=None,
        help="Optional project display prefix for --kind tep (ASCII alphanumeric, default: TEP)",
    )

    list_cmd = actions.add_parser(
        "list",
        help="Compute an outcome-driven baseline delta view over scoped issues",
    )
    list_cmd.add_argument("repository", help="Scoped GitHub repository in owner/name form")
    list_cmd.add_argument(
        "--baseline", type=Path, required=True, help="Baseline snapshot JSON file"
    )
    list_cmd.add_argument(
        "--records", type=Path, help="Recorded issue records JSON file for replay"
    )
    list_cmd.add_argument("--policy", type=Path, help="Proposal alias policy JSON file (#735)")
    list_cmd.add_argument("--kind", help="Filter delta items by canonical kind (e.g. proposal)")
    list_cmd.add_argument(
        "--allowed-repo",
        action="append",
        dest="allowed_repos",
        help="Authorized repository scope (repeatable; defaults to repository)",
    )
    list_cmd.add_argument("--limit", type=int, help="Maximum number of delta items to return")
    list_cmd.add_argument("--as-of", help="Pinned ISO-8601 timestamp or cursor for stable replay")
    list_cmd.add_argument(
        "--fresh",
        action="store_true",
        help="Require fresh data; forbid stale or recorded inputs",
    )
    list_cmd.add_argument(
        "--stale",
        action="store_true",
        help="Mark input as stale (surfaces completeness=stale)",
    )
    list_cmd.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")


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

    issue_label_parser = repo_sub.add_parser("issue-label", help="Manage repository issue labels")
    issue_label_plan = issue_label_parser.add_subparsers(dest="issue_label_action", required=True)
    issue_label_plan.add_parser(
        "plan", help="Preview catalog changes without writing"
    ).add_argument("repository", help="GitHub repository in owner/name form")
    issue_label_plan.add_parser(
        "apply", help="Apply a saved catalog plan if it still matches"
    ).add_argument("plan_file", type=Path, help="JSON output from issue-label plan")
    sync = issue_label_plan.add_parser(
        "sync", help="Reconcile the repository catalog against the declared definitions"
    )
    sync.add_argument("repository", help="Owning GitHub repository in owner/name form")
    sync.add_argument("--check", action="store_true", help="Report drift without writing")

    repo_sync = repo_sub.add_parser(
        "sync", help="Plan or apply declarative branch ruleset protection (dry-run by default)"
    )
    repo_sync.add_argument("--repo", required=True, help="GitHub repository in owner/name form")
    repo_sync.add_argument(
        "--review-app-id",
        type=int,
        required=True,
        help="GitHub App integration_id for `tau / review`",
    )
    repo_sync.add_argument(
        "--check",
        dest="checks",
        action="append",
        default=None,
        help="Additional required status check context (repeatable)",
    )
    repo_sync.add_argument(
        "--authority-mode",
        choices=("three_principal", "review_quorum"),
        default="three_principal",
        help="Ruleset authority mode (three_principal or review_quorum)",
    )
    repo_sync.add_argument(
        "--required-approvals",
        type=int,
        default=None,
        help=(
            "Minimum required approving review count "
            "(default: 1 for three_principal, 2 for review_quorum)"
        ),
    )
    repo_sync.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="Apply changes to GitHub (defaults to dry-run)",
    )
    repo_sync.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Emit structured JSON output",
    )


def _add_host_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="host_action", required=True)
    for action_name, action_help in (
        ("plan", "Plan desired-state changes for a host without privilege"),
        ("apply", "Converge a host to its desired state"),
        ("check", "Check a host for drift without privilege"),
    ):
        cmd = sub.add_parser(action_name, help=action_help)
        cmd.add_argument("host", help="Target host name from overlay inventory")
        cmd.add_argument("--playbook", type=Path, default=None, help="Ansible playbook path")
        cmd.add_argument("--inventory", type=Path, default=None, help="Ansible inventory path")
        cmd.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")
        if action_name == "apply":
            cmd.add_argument(
                "--privileged",
                action="store_true",
                help="Allow interactive privileged tasks via --ask-become-pass",
            )


def _cmd_host(args: argparse.Namespace) -> int:
    driver = host_driver()
    options = HostRunOptions(playbook=args.playbook, inventory=args.inventory)
    if args.host_action == "plan":
        result = actions.host_plan(args.host, host_driver=driver, options=options)
    elif args.host_action == "check":
        result = actions.host_check(args.host, host_driver=driver, options=options)
    else:
        interactive = sys.stdin.isatty()
        result = actions.host_apply(
            args.host,
            host_driver=driver,
            interactive=interactive,
            needs_privilege=bool(args.privileged),
            options=options,
        )
    if args.as_json:
        print(json.dumps(asdict(result), default=str))
    else:
        print(f"{result.host}: {result.outcome.value}")
        if result.message:
            print(result.message)
    return exit_code_for_outcome(result.outcome)


def _add_maturity_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="maturity_action", required=True)
    for action_name, action_help in (
        ("check", "Validate maturity manifests and verify component completeness"),
        ("report", "Compute and print component maturity sorted by lowest confidence"),
    ):
        cmd = sub.add_parser(action_name, help=action_help)
        cmd.add_argument("--root", type=Path, default=None, help="Repository root")
        cmd.add_argument("--system", default=None, help="Filter to a single system id")
        cmd.add_argument("--manifest", type=Path, default=None, help="Explicit manifest CUE file")
        cmd.add_argument("--schema", type=Path, default=None, help="Explicit schema CUE file")
        if action_name == "report":
            cmd.add_argument(
                "--format",
                dest="output_format",
                choices=("table", "json"),
                default="table",
                help="Output format (table or json)",
            )


def _cmd_maturity(args: argparse.Namespace) -> int:
    root = args.root if args.root is not None else actions.repo_get()
    if args.maturity_action == "check":
        result = actions.maturity_check(
            root,
            system=args.system,
            manifest_path=args.manifest,
            schema_path=args.schema,
        )
        for err in result.errors:
            print(f"error: {err}", file=sys.stderr)
        if not result.ok:
            return 1
        print(f"maturity check passed ({len(result.components)} component(s) verified).")
        return 0
    items, errors = actions.maturity_report(
        root,
        system=args.system,
        manifest_path=args.manifest,
        schema_path=args.schema,
    )
    for err in errors:
        print(f"error: {err}", file=sys.stderr)
    if errors:
        return 1
    if args.output_format == "json":
        print(render_report_json(items))
    else:
        print(render_report_table(items))
    return 0


def _add_overlay_parser(overlay_parser: argparse.ArgumentParser) -> None:
    overlay_sub = overlay_parser.add_subparsers(dest="overlay_action", required=True)
    sync_parser = overlay_sub.add_parser(
        "sync", help="Write tau's user-level config from the chain"
    )
    mode = sync_parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Exit 1 on drift; write nothing")
    mode.add_argument("--validate", action="store_true", help="Refuse a conflict; write nothing")

    pin_parser = overlay_sub.add_parser("pin", help="Check and atomically sync e0da/tau pins")
    pin_sub = pin_parser.add_subparsers(dest="pin_action", required=True)
    pin_check = pin_sub.add_parser(
        "check", help="Verify e0da/tau pins match across workflows and pyproject.toml"
    )
    pin_check.add_argument("--root", type=Path, default=None, help="Overlay root directory")
    pin_sync = pin_sub.add_parser(
        "sync", help="Atomically rewrite e0da/tau pins across workflows and pyproject.toml"
    )
    pin_sync.add_argument("--tag", default=None, help="Release tag (e.g. tau/v0.1.0)")
    pin_sync.add_argument("--sha", default=None, help="40-char lowercase hex commit SHA")
    pin_sync.add_argument("--root", type=Path, default=None, help="Overlay root directory")
    pin_sync.add_argument(
        "--dry-run", action="store_true", help="Report changes without writing files"
    )


def _cmd_overlay(args: argparse.Namespace) -> int:
    if args.overlay_action == "pin":
        if args.pin_action == "check":
            return actions.overlay_pin_check(root=args.root)
        return actions.overlay_pin_sync(
            sha=args.sha,
            tag=args.tag,
            root=args.root,
            dry_run=bool(args.dry_run),
        )
    return actions.overlay_sync(check=bool(args.check), validate=bool(args.validate))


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
    "server": (
        "This host's bus servers: its leaf, and the hub on the always-on host",
        {
            "render": ("Print the server config file for this host's hub or leaf", ("role",)),
        },
    ),
    "state": (
        "Tracked values",
        {
            "get": ("Print a tracked value", ("key",)),
            "update": ("Apply a JSON Merge Patch; publishes only on change", ("key", "patch")),
        },
    ),
    "wake": (
        "Native harness wake/steer bridge for this member",
        {
            "link": ("Bind a bus member to a harness session and owning control endpoint", ()),
            "get": ("Show a member's persisted session binding", ()),
            "status": ("Show a member's session binding and correlated wake/drain ACKs", ()),
        },
    ),
}


def _add_bus_wake_flags(made: dict[tuple[str, str], argparse.ArgumentParser]) -> None:
    for verb in ("link", "get", "status"):
        made["wake", verb].add_argument(
            "--member", default=None, help="Bus member ID (defaults to current terminal member)"
        )
    link_p = made["wake", "link"]
    link_p.add_argument("--harness", required=True, help="Harness kind (e.g. codex)")
    link_p.add_argument("--session-id", required=True, help="Harness thread/session ID")
    link_p.add_argument("--owning-endpoint", required=True, help="Owning control socket path")
    link_p.add_argument("--generation", type=int, default=None, help="Explicit binding generation")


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
    _add_bus_wake_flags(made)


def _add_docs_parser(docs_parser: argparse.ArgumentParser) -> None:
    docs_sub = docs_parser.add_subparsers(dest="action", required=True)
    docs_sub.add_parser("check", help="Validate governed docs; fail on a stale generated doc")
    docs_sub.add_parser(
        "render", help="Regenerate docs/INDEX.md, GLOSSARY.md, and README.md sections"
    )
    index_parser = docs_sub.add_parser("index", help="docs/INDEX.md, from doc front matter")
    index_sub = index_parser.add_subparsers(dest="index_action", required=True)
    index_sub.add_parser("render", help="Render docs/INDEX.md")
    glossary_parser = docs_sub.add_parser("glossary", help="GLOSSARY.md, from the registry")
    glossary_sub = glossary_parser.add_subparsers(dest="glossary_action", required=True)
    glossary_sub.add_parser("render", help="Render GLOSSARY.md from schemas/vocabulary.cue")
    glossary_plan = glossary_sub.add_parser(
        "plan", help="Derive a deterministic LSC rename manifest between two SKOS vocabularies"
    )
    glossary_plan.add_argument(
        "--from", dest="from_path", required=True, help="Old vocabulary JSON or CUE file"
    )
    glossary_plan.add_argument(
        "--to", dest="to_path", required=True, help="New vocabulary JSON or CUE file"
    )
    glossary_lint = glossary_sub.add_parser(
        "lint", help="Validate schemas/vocabulary.cue and lint prose files for retired terms"
    )
    glossary_lint.add_argument("--root", type=Path, default=None, help="Target repo root path")
    glossary_lint.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Path prefix or glob pattern to exclude (repeatable)",
    )
    glossary_lint.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Emit structured JSON output",
    )
    migration_parser = docs_sub.add_parser(
        "migration", help="Migrate prose docs to GitHub issues (two-pass, idempotent)"
    )
    migration_sub = migration_parser.add_subparsers(dest="migration_action", required=True)
    migration_run = migration_sub.add_parser(
        "run", help="Inventory docs and migrate non-core prose docs to GitHub issues"
    )
    migration_run.add_argument("--repo", required=True, help="Target GitHub repo (OWNER/REPO)")
    migration_run.add_argument("--root", type=Path, default=None, help="Target repo root path")
    migration_run.add_argument(
        "--dry-run", action="store_true", help="Print inventory and planned actions only"
    )
    prose_parser = docs_sub.add_parser("prose", help="Enforce no-prose-docs policy under docs/")
    prose_sub = prose_parser.add_subparsers(dest="prose_action", required=True)
    prose_check = prose_sub.add_parser(
        "check", help="Fail if any non-core file under docs/ is not a one-line pointer"
    )
    prose_check.add_argument("--root", type=Path, default=None, help="Target repo root path")


def _add_architecture_parser(parser: argparse.ArgumentParser) -> None:
    architecture = parser.add_subparsers(dest="architecture_action", required=True).add_parser(
        "check", help="Count contract breaks and layout problems; fail on any"
    )
    architecture.add_argument("--base", type=Path, help="a checkout to compare against")
    architecture.add_argument(
        "--report", action="store_true", help="print the counts and never fail on them"
    )
    architecture.add_argument("--measure", type=Path, help=argparse.SUPPRESS)


def _add_ci_parser(ci_parser: argparse.ArgumentParser) -> None:
    ci_sub = ci_parser.add_subparsers(dest="ci_resource", required=True)
    ci_sub.add_parser("run", help="Run this repo's CI: tau's checks, or an overlay's")
    telemetry = ci_sub.add_parser("telemetry", help="The JSONL events CI runs emit").add_subparsers(
        dest="ci_action", required=True
    )
    list_parser = telemetry.add_parser("list", help="Summarize recent CI telemetry")
    list_parser.add_argument("--repo", default="e0da/tau")
    list_parser.add_argument("--limit", type=int, default=30)
    list_parser.add_argument("--journal-url", default=None)
    create_parser = telemetry.add_parser("create", help="Emit and validate a telemetry event")
    create_parser.add_argument("--start-ms", type=int, required=True)
    create_parser.add_argument("--output", default=".tau-cache/ci-telemetry.jsonl")
    create_parser.add_argument("--journal-url", default=None)
    create_parser.add_argument(
        "--visibility",
        default=None,
        help="Journal visibility ('public' or 'private:<scope>')",
    )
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
        return actions.ci_run()
    if args.ci_resource == "check-run":
        return _cmd_check_run(args)
    return _cmd_telemetry(args)


def _cmd_check_run(args: argparse.Namespace) -> int:
    try:
        if args.ci_action == "create":
            return actions.ci_check_run_create(
                repo=str(args.repo),
                sha=str(args.sha),
                name=str(args.name),
                conclusion=str(args.conclusion),
                summary_file=args.summary_file,
            )
        return actions.ci_check_run_check(
            repo=str(args.repo),
            ref=str(args.ref),
            name=str(args.name),
            max_age_hours=float(args.max_age_hours),
        )
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _cmd_telemetry(args: argparse.Namespace) -> int:
    if args.ci_action == "list":
        print(
            render_summary_table(
                list(
                    actions.ci_telemetry_list(
                        repo=str(args.repo),
                        limit=int(args.limit),
                        journal_url=args.journal_url,
                    )
                )
            )
        )
        return 0
    root = actions.repo_get()
    out = actions.ci_telemetry_create(
        root,
        start_ms=int(args.start_ms),
        output=str(args.output),
        journal_url=args.journal_url,
        visibility=args.visibility,
    )
    print(f"emitted {out.relative_to(root)}")
    return 0


def _add_mail_parser(mail_parser: argparse.ArgumentParser) -> None:
    mail_parser.add_argument("--root", type=Path, default=None, help="Mailbox root directory")
    mail_sub = mail_parser.add_subparsers(dest="mail_action", required=True)
    send_parser = mail_sub.add_parser("send", help="Send stdin as one message")
    send_parser.add_argument("--from", dest="sender", required=True)
    send_parser.add_argument("--to", dest="recipient", required=True)
    send_parser.add_argument("--kind", default=None, help="Message kind (e.g. task)")
    send_parser.add_argument("--repo", default=None, help="Repo to check WIP cap against")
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
    hook_run.add_argument("--harness", required=True, choices=sorted(CODECS))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tau", description="tau monorepo control surface")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('tau')}")
    sub = parser.add_subparsers(dest="command", required=True)
    _add_docs_parser(sub.add_parser("docs", help="Validate governed docs or render generated ones"))
    _add_architecture_parser(
        sub.add_parser("architecture", help="Judge a checkout against the grammar (TEP-10)")
    )
    _add_usage_parser(sub.add_parser("usage", help="Read and project local plan utilization"))
    _add_ci_parser(sub.add_parser("ci", help="Run CI, and read or post its results"))
    _add_gate_parser(sub.add_parser("gate", help="Assurance gates (TEP-1)"))
    _add_classify_parser(sub.add_parser("classify", help="Declarative classification (#507)"))
    _add_git_parser(sub.add_parser("git", help="Git workflow commands (e.g. spike-trunk peel)"))
    _add_harness_hook_parser(
        sub.add_parser("harness-hook", help="Bridge an agent harness hook event to lefthook")
    )
    _add_lane_parser(sub.add_parser("lane", help="Agent lanes and reconciliation (TEP-346)"))
    _add_pr_parser(sub.add_parser("pr", help="Guarded pull request operations"))
    _add_stack_parser(sub.add_parser("stack", help="Stacked PR operations and single-stack guard"))
    _add_model_parser(
        sub.add_parser("model", help="Whole-system Model Room spine and Reflexion drift (#648)")
    )
    _add_repo_parser(sub.add_parser("repo", help="Operate on this repository"))
    _add_issue_parser(sub.add_parser("issue", help="File GitHub issues"))
    _add_overlay_parser(sub.add_parser("overlay", help="Generate the chain's user-level files"))
    _add_maturity_parser(sub.add_parser("maturity", help="Check and report component maturity"))
    _add_spine_parser(sub.add_parser("spine", help="Model-to-ship spine substance checks (#584)"))
    _add_assurance_parser(
        sub.add_parser("assurance", help="TEP-12 v0 K_3 assurance verdict explanation")
    )
    _add_host_parser(sub.add_parser("host", help="Plan, apply, and check host desired state"))
    _add_mail_parser(sub.add_parser("mail", help="Message other agents through a file mailbox"))
    _add_bus_parser(
        sub.add_parser("bus", help="Publish, subscribe and track state across machines")
    )
    rel_parser = sub.add_parser("release", help="Plan SemVer releases and changelog rollups")
    rel_sub = rel_parser.add_subparsers(dest="rel_action", required=True)
    plan_parser = rel_sub.add_parser("plan", help="Compute next SemVer and release notes")
    plan_parser.add_argument("package")
    plan_parser.add_argument("--path", default=".")
    plan_parser.add_argument("--for-tag", default=None)
    plan_parser.add_argument(
        "--json", action="store_true", dest="as_json", help="Emit structured JSON release plan"
    )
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
    _add_deck_parser(sub.add_parser("deck", help="Inspect, validate, add, and answer deck cards"))
    _add_rollout_parser(
        sub.add_parser("rollout", help="Staged pull-reconciled fleet rollout (#780)")
    )
    return parser


def _cmd_docs_migrate(root: Path, repo: str, *, dry_run: bool) -> int:
    report = actions.docs_migration_run(root, repo, dry_run=dry_run)
    inv = report.inventory
    mode = "DRY-RUN" if dry_run else "MIGRATED"
    print(
        f"[{mode}] {repo}: {len(inv.core)} core, {len(inv.to_migrate)} migrate, "
        f"{len(inv.pointers)} pointers"
    )
    for entry in inv.core:
        refs = f" (refs: {', '.join(entry.referenced_by)})" if entry.referenced_by else ""
        print(f"  core    {entry.path} [{entry.reason}]{refs}")
    for entry in inv.to_migrate:
        num = report.path_to_issue.get(entry.path)
        issue = f" -> #{num}" if num is not None else ""
        print(f"  migrate {entry.path} [{entry.issue_kind}]{issue}")
    for entry in inv.pointers:
        print(f"  pointer {entry.path} [#{entry.pointer_issue}]")
    if not dry_run:
        print(
            f"index=#{report.index_issue} created={report.created_count} "
            f"updated_files={len(report.updated_files)}"
        )
    return 0


def _cmd_docs_no_prose(root: Path) -> int:
    result = actions.docs_prose_check(root)
    for violation in result.violations:
        print(f"ERROR: {violation.path}: {violation.reason}", file=sys.stderr)
    if not result.ok:
        return 1
    print("docs:no-prose passed")
    return 0


def cli_command_summary() -> tuple[tuple[str, str], ...]:
    parser = build_parser()
    for action in parser._actions:
        choices_actions = getattr(action, "_choices_actions", None)
        if choices_actions is not None:
            return tuple((str(choice.dest), str(choice.help or "")) for choice in choices_actions)
    return ()


def _cmd_docs_render(root: Path) -> int:
    result = actions.docs_render(root, cli_commands=cli_command_summary())
    for problem in result.errors:
        print(f"ERROR: {problem}", file=sys.stderr)
    if result.errors:
        return 1
    print(f"generated docs/INDEX.md, GLOSSARY.md, and README.md ({result.doc_count} docs)")
    return 0


def _cmd_docs_glossary_lint(root: Path, args: argparse.Namespace) -> int:
    result = actions.docs_glossary_lint(root, excludes=tuple(args.exclude))
    if getattr(args, "as_json", False):
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
        return 0 if result.ok else 1
    for err in result.errors:
        print(f"ERROR: {err}", file=sys.stderr)
    for hit in result.hits:
        print(hit, file=sys.stderr)
    if not result.ok:
        return 1
    print(f"glossary lint passed ({result.files_checked} file(s) checked)")
    return 0


def _cmd_docs_glossary(root: Path, args: argparse.Namespace) -> int:
    if args.glossary_action == "plan":
        manifest = actions.docs_glossary_plan(Path(args.from_path), Path(args.to_path))
        print(json.dumps(manifest.to_dict(), indent=2, sort_keys=True))
        return 0
    if args.glossary_action == "lint":
        return _cmd_docs_glossary_lint(root, args)
    print(f"wrote {actions.docs_glossary_render(root).relative_to(root)}")
    return 0


def _cmd_docs_governed(action: str, root: Path, args: argparse.Namespace) -> int:
    if action == "glossary":
        return _cmd_docs_glossary(root, args)
    result = (
        actions.docs_index_render(root)
        if action == "index"
        else actions.docs_check(root, cli_commands=cli_command_summary())
    )
    problems = list(result.errors)
    if result.stale:
        problems.append("docs/INDEX.md is missing or stale. Run `mise run docs:index`.")
    problems.extend(result.glossary_errors)
    problems.extend(result.readme_errors)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if problems:
        return 1
    if action == "index":
        print(f"wrote {result.index_path.relative_to(root)} ({result.doc_count} docs)")
    else:
        print(f"docs:check passed ({result.doc_count} governed docs validated)")
    return 0


def _cmd_docs(args: argparse.Namespace) -> int:
    action = str(args.action)
    root = args.root.resolve() if getattr(args, "root", None) else actions.repo_get()
    if action == "migration":
        return _cmd_docs_migrate(root, str(args.repo), dry_run=bool(args.dry_run))
    if action == "prose":
        return _cmd_docs_no_prose(root)
    if action == "render":
        return _cmd_docs_render(root)
    return _cmd_docs_governed(action, root, args)


def _cmd_release(root: Path, args: argparse.Namespace) -> int:
    if args.rel_action == "plan":
        if getattr(args, "as_json", False):
            details = actions.release_get(
                str(args.package), path=str(args.path), for_tag=args.for_tag
            )
            print(json.dumps(details.to_dict(), indent=2))
            return 0
        notes = actions.release_plan(str(args.package), path=str(args.path), for_tag=args.for_tag)
        print(notes, end="")
        return 0
    if args.rel_action == "formula":
        rendered = actions.release_formula_render(
            root,
            str(args.package),
            tag=str(args.tag),
            sdist=str(args.sdist),
            repo=str(args.repo),
        )
        print(rendered, end="")
        return 0
    formula_path, notes_path = actions.release_build(
        root,
        tag=str(args.tag),
        out_dir=Path(str(args.out_dir)),
        notes_out=Path(str(args.notes_out)),
        repo=str(args.repo),
    )
    print(f"built {formula_path} and {notes_path}")
    return 0


def _cmd_mail_send(args: argparse.Namespace, root: Path | None) -> int:
    from tau import composition

    pulls = composition.pulls(repo=args.repo) if args.kind == "task" else None
    try:
        name = actions.mail_send(
            str(args.sender),
            str(args.recipient),
            sys.stdin.read(),
            root=root,
            kind=args.kind,
            pulls=pulls,
        )
    except WipCapError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(name)
    return 0


def _cmd_mail(args: argparse.Namespace) -> int:
    root: Path | None = args.root
    if args.mail_action == "send":
        return _cmd_mail_send(args, root)
    if args.mail_action == "drain":
        for message in actions.mail_drain(str(args.agent), root=root):
            print(f"=== {message.name} from {message.sender}\n{message.body}")
        return 0
    if args.mail_action == "hook":
        print(
            actions.mail_hook_run(str(args.agent), str(args.harness), sys.stdin.read(), root=root)
        )
        return 0
    result = actions.mail_watch(str(args.agent), timeout_s=float(args.timeout), root=root)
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

    actions.bus_inbox_drain(me, on_messages=_emit)
    return 0


_BUS_COMMANDS: dict[tuple[str, str], Callable[[str, argparse.Namespace], int]] = {
    ("member", "get"): lambda me, _a: _bus_print(me),
    ("member", "join"): lambda me, a: actions.bus_member_join(me, a.label) or 0,
    ("member", "leave"): lambda me, _a: actions.bus_member_leave(me) or 0,
    ("subscription", "create"): lambda me, a: (
        actions.bus_subscription_create(me, str(a.topic)) or 0
    ),
    ("subscription", "delete"): lambda me, a: (
        actions.bus_subscription_delete(me, str(a.topic)) or 0
    ),
    ("subscription", "list"): lambda me, _a: _bus_print(
        "\n".join(actions.bus_subscription_list(me))
    ),
    ("message", "publish"): lambda me, a: _bus_print(
        actions.bus_message_publish(me, str(a.topic), sys.stdin.read()).id
    ),
    ("message", "send"): lambda me, a: _bus_print(
        actions.bus_message_send(me, str(a.target), sys.stdin.read()).id
    ),
    ("inbox", "drain"): lambda me, _a: _bus_drain(me),
    ("inbox", "watch"): lambda me, a: (
        0 if actions.bus_inbox_watch(me, timeout_s=float(a.timeout)) else 3
    ),
    ("state", "update"): lambda me, a: actions.bus_state_update(me, str(a.key), str(a.patch)) and 0,
}


def _bus_server_render(role: str) -> int:
    from tau import composition

    try:
        config = actions.bus_server_render(role, composition.bus_server_settings())
    except ValueError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2
    print(config, end="")
    return 0


def _bus_wake_link(member: str, args: argparse.Namespace) -> int:
    explicit = args.generation is not None
    saved = actions.bus_wake_link(
        SessionBinding(
            member_id=member,
            harness=str(args.harness),
            session_id=str(args.session_id),
            owning_endpoint=str(args.owning_endpoint),
            generation=int(args.generation) if explicit else 1,
        ),
        explicit_generation=explicit,
    )
    return _bus_print(json.dumps(saved.to_dict()))


def _bus_wake_get(member: str, _args: argparse.Namespace) -> int:
    found = actions.bus_wake_get(member)
    return 1 if found is None else _bus_print(json.dumps(found.to_dict()))


_BUS_WAKE_VERBS: dict[str, Callable[[str, argparse.Namespace], int]] = {
    "link": _bus_wake_link,
    "get": _bus_wake_get,
    "status": lambda member, _a: _bus_print(json.dumps(actions.bus_wake_status(member))),
}


def _bus_wake_command(verb: str, args: argparse.Namespace) -> int:
    member = str(args.member) if args.member else actions.bus_member_get()
    return _BUS_WAKE_VERBS[verb](member, args)


def _bus_state_get(key: str) -> int:
    value = actions.bus_state_get(key)
    return 1 if value is None else _bus_print(value)


def _cmd_bus(args: argparse.Namespace) -> int:
    """Run one bus command; a BusError prints and exits 1."""
    command = (str(args.bus_resource), str(args.bus_action))
    try:
        if command == ("server", "render"):
            code = _bus_server_render(str(args.role))
        elif command == ("state", "get"):
            code = _bus_state_get(str(args.key))
        elif command[0] == "wake":
            code = _bus_wake_command(command[1], args)
        else:
            code = _BUS_COMMANDS[command](actions.bus_member_get(), args)
        return code
    except (BusError, ValueError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _read_issue_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        raise IssueViewError(f"Could not read JSON file {path}: {err}") from err


def _read_issue_json_list(path: Path, label: str) -> list[dict[str, object]]:
    raw = _read_issue_json(path)
    if not isinstance(raw, list):
        raise IssueViewError(f"{label} JSON must be a list.")
    items = cast(list[object], raw)
    if not all(isinstance(item, dict) for item in items):
        raise IssueViewError(f"{label} JSON entries must be objects.")
    return [cast(dict[str, object], item) for item in items]


def _cmd_issue_list(args: argparse.Namespace) -> int:
    try:
        baseline_raw = _read_issue_json(args.baseline)
        if not isinstance(baseline_raw, dict):
            raise IssueViewError("Baseline JSON must be an object.")
        baseline = parse_baseline_snapshot(cast(dict[str, object], baseline_raw))
        recorded = (
            parse_issue_records(_read_issue_json_list(args.records, "Records"))
            if args.records is not None
            else None
        )
        policies = (
            parse_proposal_alias_policies(_read_issue_json_list(args.policy, "Policy"))
            if args.policy is not None
            else ()
        )
        allowed = tuple(args.allowed_repos) if args.allowed_repos else (args.repository,)
        options = DeltaViewOptions(
            allowed_repos=allowed,
            policies=policies,
            kind_filter=args.kind,
            limit=args.limit,
            require_fresh=bool(args.fresh),
            stale=bool(args.stale),
        )
        view = actions.issue_list(
            args.repository,
            baseline=baseline,
            options=options,
            as_of=args.as_of,
            recorded_records=recorded,
        )
    except (IssueLabelError, IssueViewError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if args.as_json:
        print(render_json(view))
    else:
        print(render_markdown(view), end="")
    return 0


def _cmd_issue(args: argparse.Namespace) -> int:
    if args.issue_action == "list":
        return _cmd_issue_list(args)
    try:
        result = actions.issue_create(
            args.repository,
            args.kind,
            args.title,
            issue_body(args.body_file),
            proposal_prefix=args.proposal_prefix,
        )
    except (IssueLabelError, ValueError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(result.url)
    return 0


def _cmd_repo(args: argparse.Namespace) -> int:
    if args.repo_resource == "git-hook":
        return _cmd_git_hook_run(args)
    if args.repo_resource == "sync":
        return _cmd_repo_sync(args)
    checking = args.issue_label_action == "sync" and args.check
    try:
        declared = issue_label_declarations()
        if args.issue_label_action == "apply":
            result = actions.repo_issue_label_apply(issue_label_read_plan(args.plan_file), declared)
        elif args.issue_label_action == "sync":
            result = actions.repo_issue_label_sync(args.repository, declared, check=checking)
        else:
            result = actions.repo_issue_label_plan(str(args.repository), declared)
    except IssueLabelError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(json.dumps(asdict(result), indent=2))
    return 1 if checking and (result.create or result.update) else 0


def _cmd_repo_sync(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.ruleset import DEFAULT_REQUIRED_CHECKS

    checks = (*DEFAULT_REQUIRED_CHECKS, *args.checks) if args.checks else DEFAULT_REQUIRED_CHECKS
    result = actions.repo_sync(
        str(args.repo),
        review_app_id=int(args.review_app_id),
        required_checks=checks,
        authority_mode=str(args.authority_mode),
        required_approvals=args.required_approvals,
        apply=bool(args.apply),
        rulesets=composition.rulesets(),
    )
    if args.as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        mode = "applied" if result["applied"] else "dry-run"
        changed = ", ".join(result["changed_keys"]) or "none"
        print(
            f"repo sync ({mode}): {result['repo']} ruleset={result['name']} "
            f"action={result['action']} changed=[{changed}]"
        )
    return 0


def _cmd_git_hook_run(args: argparse.Namespace) -> int:
    name = str(args.name)
    result = actions.repo_git_hook_run(name, list(args.argv))
    if result.kept is not None:
        print(
            f"git-hook: {name} failed (exit {result.status}); output kept in {result.kept}",
            file=sys.stderr,
        )
    return result.status


def _cmd_architecture(args: argparse.Namespace) -> int:
    root = (args.measure or actions.repo_get()).resolve()
    base = (args.base.resolve(), sys.executable) if args.base else None
    found = actions.architecture_check(root, "tau", base=base)
    if found is None:
        raise SystemExit(f"{root} has no architecture registry")
    if args.measure is not None:
        print(json.dumps({"contract": found.head.contract, "layout": found.head.layout}))
        return 0
    print(found.table, *found.warnings, sep="\n")
    return 0 if args.report or found.head.clean else 1


def _add_gate_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="gate_action", required=True)
    plan_p = sub.add_parser("plan", help="Plan deterministic checks for changed files")
    plan_p.add_argument("--tier", choices=("T1", "T2"), default="T1")
    plan_p.add_argument("--json", dest="as_json", action="store_true")
    plan_p.add_argument("files", nargs="*", metavar="FILE", help="Changed file paths")

    gate_run_p = sub.add_parser(
        "run",
        help="Run affected-scope checks with content-addressed caching (#791)",
    )
    gate_run_p.add_argument(
        "--hook",
        choices=("pre-commit", "pre-push"),
        default="pre-commit",
        help="Git hook lifecycle stage (default: pre-commit)",
    )
    gate_run_p.add_argument("--json", dest="as_json", action="store_true")
    gate_run_p.add_argument("files", nargs="*", metavar="FILE", help="Optional changed file paths")

    check_p = sub.add_parser(
        "check",
        help="Plan CI-derived pre-push checks and verify a clean detached worktree",
    )
    check_p.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Declarative pre-push check config (TOML or JSON)",
    )
    check_p.add_argument(
        "--mise-toml",
        type=Path,
        default=None,
        help="Derive CI-enforced checks from a mise.toml [tasks.check] graph",
    )
    check_p.add_argument(
        "--worktree",
        type=Path,
        default=None,
        help="Git worktree path to verify (requires --pinned-sha)",
    )
    check_p.add_argument(
        "--pinned-sha",
        default=None,
        help="Required pinned 40-char commit SHA for detached worktree verification",
    )
    check_p.add_argument(
        "--freshness-url",
        default=None,
        help="Local dev-server URL of a served module to verify against disk (#728)",
    )
    check_p.add_argument(
        "--freshness-file",
        type=Path,
        default=None,
        help="On-disk source file corresponding to --freshness-url (#728)",
    )
    check_p.add_argument(
        "--freshness-marker",
        default=None,
        help="Optional canary/marker substring to verify instead of exact SHA-256 hash (#728)",
    )
    check_p.add_argument(
        "--freshness-timeout",
        type=float,
        default=5.0,
        help="HTTP timeout in seconds for dev-server freshness check (default: 5.0)",
    )
    check_p.add_argument("--json", dest="as_json", action="store_true")
    check_p.add_argument("files", nargs="*", metavar="FILE", help="Changed file paths")

    ladder_p = sub.add_parser("ladder", help="Self-review classifier ladder (#554)")
    ladder_sub = ladder_p.add_subparsers(dest="ladder_action", required=True)
    run_p = ladder_sub.add_parser("run", help="Run deterministic-first classifier ladder")
    run_p.add_argument(
        "config",
        nargs="?",
        type=Path,
        default=Path("config/ladder/default.cue"),
        help="Path to CUE LadderConfig file",
    )
    run_p.add_argument("--head-sha", default="HEAD", help="Current PR head SHA")
    run_p.add_argument("--diff-text", default="", help="Diff text to evaluate")
    run_p.add_argument("--cache-scope", default=None)
    run_p.add_argument("--status-file", type=Path, default=Path(".tau/ladder-status.json"))

    status_p = ladder_sub.add_parser("status", help="Show latest persisted ladder status")
    status_p.add_argument("--status-file", type=Path, default=Path(".tau/ladder-status.json"))


def _cmd_gate_check(args: argparse.Namespace) -> int:
    from tau.composition import (
        PrePushConfigError,
        format_prepush_gate_report,
        prepush_gate_report_payload,
    )
    from tau.contracts.git import GitError

    try:
        report = actions.gate_check(
            [str(f) for f in args.files],
            config_path=args.config,
            mise_toml_path=args.mise_toml,
            worktree=args.worktree,
            pinned_sha=args.pinned_sha,
            freshness_url=args.freshness_url,
            freshness_file=args.freshness_file,
            freshness_marker=args.freshness_marker,
            freshness_timeout=args.freshness_timeout,
        )
    except (PrePushConfigError, GitError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(prepush_gate_report_payload(report), indent=2, sort_keys=True))
    else:
        print(format_prepush_gate_report(report))
    return 0 if report.accepted else 1


def _cmd_gate_run(args: argparse.Namespace) -> int:
    from tau.composition import format_gate_run_report, gate_run_report_payload
    from tau.contracts.git import GitError

    hook = "pre-push" if str(args.hook) == "pre-push" else "pre-commit"
    files = [str(f) for f in args.files] if args.files else None
    try:
        report = actions.gate_run(files, hook=hook)
    except GitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(gate_run_report_payload(report), indent=2, sort_keys=True))
    else:
        print(format_gate_run_report(report))
    return 0 if report.passed else 1


def _cmd_gate_plan(args: argparse.Namespace) -> int:
    tier = "T2" if str(args.tier) == "T2" else "T1"
    result = actions.gate_plan([str(f) for f in args.files], tier=tier)
    if args.as_json:
        print(
            json.dumps(
                {
                    "tier": result.tier,
                    "changed_files": list(result.changed_files),
                    "checks": [
                        {"name": c.name, "argv": list(c.argv), "scope": c.scope}
                        for c in result.checks
                    ],
                    "skipped": [{"name": n, "reason": r} for n, r in result.skipped],
                }
            )
        )
        return 0
    for check in result.checks:
        print(f"run  {check.name:<12} ({check.scope}): {' '.join(check.argv)}")
    for name, reason in result.skipped:
        print(f"skip {name:<12} ({reason})")
    return 0


def _cmd_gate(args: argparse.Namespace) -> int:
    handlers = {
        "ladder": _cmd_gate_ladder,
        "check": _cmd_gate_check,
        "run": _cmd_gate_run,
        "plan": _cmd_gate_plan,
    }
    return handlers[str(args.gate_action)](args)


def _cmd_gate_ladder(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from tau.app.gate import ladder as ladder_app
    from tau.composition import CueValidationError, load_ladder_config
    from tau.domain.classification import validate_cache_scope

    if args.ladder_action == "status":
        report = ladder_app.status(args.status_file)
        if report is None:
            print(json.dumps({"status": "missing"}))
            return 1
        print(json.dumps(asdict(report), indent=2, sort_keys=True))
        return 0 if report.passed else 1
    classifier_rules = ()
    default_scope = "public"
    if args.config is not None:
        try:
            loaded = load_ladder_config(args.config)
        except CueValidationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        classifier_rules = loaded.classifier_rungs
        default_scope = loaded.cache_scope.value
    scope = validate_cache_scope(str(args.cache_scope or default_scope))
    report = ladder_app.run(
        str(args.head_sha),
        str(args.diff_text),
        config=ladder_app.LadderRunConfig(
            classifier_rules=classifier_rules,
            cache_scope=scope,
            status_path=args.status_file,
        ),
    )
    print(json.dumps(asdict(report), indent=2, sort_keys=True))
    return 0 if report.passed else 1


def _add_lane_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="lane_action", required=True)
    obs = sub.add_parser("observe", help="Observe lanes, resources, and drift (read-only)")
    obs.add_argument("--json", dest="as_json", action="store_true")
    obs.add_argument("--adopt", action="store_true", help="Adopt unambiguous in-root lanes once")
    obs.add_argument(
        "--host",
        action="append",
        dest="hosts",
        help="Rex host to observe (repeatable; defaults to local)",
    )
    obs.add_argument("--agent-root", default="~/src/agents", help="Configured agent root path")
    tidy_p = sub.add_parser("tidy", help="Plan or apply safe cleanup (dry-run by default)")
    tidy_p.add_argument("--apply", action="store_true", help="Execute the printed cleanup plan")
    tidy_p.add_argument("--json", dest="as_json", action="store_true")
    tidy_p.add_argument(
        "--host",
        action="append",
        dest="hosts",
        help="Rex host to tidy (repeatable; defaults to local)",
    )
    tidy_p.add_argument("--agent-root", default="~/src/agents", help="Configured agent root path")
    prov_p = sub.add_parser("provision", help="Plan or provision a new lane (dry-run by default)")
    prov_p.add_argument("--task", required=True)
    prov_p.add_argument("--repo", required=True)
    prov_p.add_argument("--harness", required=True, choices=("claude", "codex", "antigravity"))
    prov_p.add_argument("--name", default=None)
    prov_p.add_argument(
        "--non-review", action="store_true", help="Allow work when review WIP cap is reached"
    )
    prov_p.add_argument("--apply", action="store_true")
    prov_p.add_argument("--json", dest="as_json", action="store_true")
    prov_p.add_argument("--host", action="append", dest="hosts")
    prov_p.add_argument("--agent-root", default="~/src/agents")

    ret_p = sub.add_parser("retire", help="Plan or execute handoff-first lane retirement")
    ret_p.add_argument("lane_id")
    ret_p.add_argument("--hand-off-to", default=None)
    ret_p.add_argument("--apply", action="store_true")
    ret_p.add_argument("--json", dest="as_json", action="store_true")
    ret_p.add_argument("--host", action="append", dest="hosts")
    ret_p.add_argument("--agent-root", default="~/src/agents")

    rec_p = sub.add_parser("recycle", help="Retire a lane with handoff and provision a fresh pane")
    rec_p.add_argument("lane_id")
    rec_p.add_argument("--apply", action="store_true")
    rec_p.add_argument("--json", dest="as_json", action="store_true")
    rec_p.add_argument("--host", action="append", dest="hosts")
    rec_p.add_argument("--agent-root", default="~/src/agents")

    ctl_p = sub.add_parser("control", help="Send pause, prompt answer, or text to a lane's pane")
    ctl_p.add_argument("lane_id")
    ctl_mode = ctl_p.add_mutually_exclusive_group(required=True)
    ctl_mode.add_argument("--pause", action="store_true")
    ctl_mode.add_argument("--answer", action="store_true")
    ctl_mode.add_argument("--send", dest="send_text", default=None)
    ctl_p.add_argument("--apply", action="store_true")
    ctl_p.add_argument("--json", dest="as_json", action="store_true")
    ctl_p.add_argument("--host", action="append", dest="hosts")
    ctl_p.add_argument("--agent-root", default="~/src/agents")


def format_observe_text(report: ObserveReport) -> str:
    lines = [
        f"Lanes: {len(report.lanes)} | Drifts: {len(report.reconcile.drifts)} | "
        f"Review queue: {report.reconcile.awaiting_human_review}/{report.reconcile.wip_cap}"
    ]
    if report.adopted:
        lines.append(f"Adopted: {', '.join(r.lane_id for r in report.adopted)}")
    for lane in report.lanes:
        res_list = ", ".join(f"{r.kind}:{r.id}" for r in lane.resources) or "none"
        lines.append(
            f"  lane {lane.lane_id} [{lane.state}] host={lane.host} repo={lane.repo} "
            f"resources=[{res_list}]"
        )
    for drift in report.reconcile.drifts:
        snippet = f" | {drift.screen_snippet}" if drift.screen_snippet else ""
        lines.append(f"  drift {drift.kind}: {drift.target} — {drift.detail}{snippet}")
    return "\n".join(lines)


def format_observe_json(report: ObserveReport) -> str:
    payload = {
        "lanes": [
            {
                "lane_id": lane.lane_id,
                "task": lane.task,
                "repo": lane.repo,
                "harness": lane.harness,
                "host": lane.host,
                "state": str(lane.state),
                "resources": [{"kind": r.kind, "id": r.id, "host": r.host} for r in lane.resources],
            }
            for lane in report.lanes
        ],
        "adopted": [lane.lane_id for lane in report.adopted],
        "awaiting_human_review": report.reconcile.awaiting_human_review,
        "wip_cap": report.reconcile.wip_cap,
        "drifts": [
            {
                "kind": str(d.kind),
                "target": d.target,
                "detail": d.detail,
                "lane_id": d.lane_id,
                "unpushed_count": d.unpushed_count,
                "clean": d.clean,
                "screen_snippet": d.screen_snippet,
            }
            for d in report.reconcile.drifts
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def format_tidy_text(report: TidyReport, *, applied: bool) -> str:
    shown = report.applied if applied else report.actions
    skipped = len(report.actions) - len(report.applied) if applied else 0
    mode = "Applied" if applied else "Dry-run plan"
    suffix = f" ({skipped} skipped)" if skipped else ""
    lines = [f"{mode}: {len(shown)} action(s){suffix}"]
    for action in shown:
        lines.append(f"  {action.kind}: {action.target} ({action.reason})")
    return "\n".join(lines)


def format_tidy_json(report: TidyReport, *, applied: bool) -> str:
    shown = report.applied if applied else report.actions
    payload = {
        "applied": applied,
        "skipped": len(report.actions) - len(report.applied) if applied else 0,
        "actions": [
            {
                "kind": str(a.kind),
                "target": a.target,
                "reason": a.reason,
                "lane_id": a.lane_id,
                "host": a.host,
            }
            for a in shown
        ],
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def format_lifecycle_text(report: LifecycleReport) -> str:
    mode = "Applied" if report.applied else "Dry-run plan"
    lines = [f"{report.verb} {report.lane_id} ({mode}): {len(report.steps)} step(s)"]
    for step in report.steps:
        lines.append(f"  {step}")
    return "\n".join(lines)


def format_lifecycle_json(report: LifecycleReport) -> str:
    payload = {
        "verb": report.verb,
        "lane_id": report.lane_id,
        "applied": report.applied,
        "steps": list(report.steps),
    }
    return json.dumps(payload, indent=2, sort_keys=True)


def _cmd_lane_lifecycle(args: argparse.Namespace, hosts: tuple[str, ...]) -> LifecycleReport:
    from tau import composition

    root = str(args.agent_root)
    do_apply = bool(args.apply)
    if args.lane_action == "provision":
        return composition.lane_provision(
            ProvisionRequest(
                task=str(args.task),
                repo=str(args.repo),
                harness=str(args.harness),
                name=str(args.name) if args.name else None,
                non_review=bool(args.non_review),
            ),
            hosts=hosts,
            agent_root=root,
            apply=do_apply,
        )
    if args.lane_action == "retire":
        return composition.lane_retire(
            lane_id=str(args.lane_id),
            hand_off_to=str(args.hand_off_to) if args.hand_off_to else None,
            hosts=hosts,
            agent_root=root,
            apply=do_apply,
        )
    if args.lane_action == "recycle":
        return composition.lane_recycle(
            lane_id=str(args.lane_id), hosts=hosts, agent_root=root, apply=do_apply
        )
    mode = "pause" if args.pause else ("answer" if args.answer else "send")
    return composition.lane_control(
        lane_id=str(args.lane_id),
        mode=mode,
        text=str(args.send_text) if args.send_text is not None else None,
        hosts=hosts,
        agent_root=root,
        apply=do_apply,
    )


def _cmd_lane(args: argparse.Namespace) -> int:
    from tau import composition

    hosts = tuple(args.hosts) if args.hosts else ("local",)
    if args.lane_action == "tidy":
        do_apply = bool(args.apply)
        tidy_report = composition.lane_tidy(
            hosts=hosts,
            agent_root=str(args.agent_root),
            apply=do_apply,
        )
        print(
            format_tidy_json(tidy_report, applied=do_apply)
            if args.as_json
            else format_tidy_text(tidy_report, applied=do_apply)
        )
        return 0
    if args.lane_action in {"provision", "retire", "recycle", "control"}:
        lc_report = _cmd_lane_lifecycle(args, hosts)
        print(
            format_lifecycle_json(lc_report) if args.as_json else format_lifecycle_text(lc_report)
        )
        return 0
    report = composition.lane_observe(
        hosts=hosts,
        agent_root=str(args.agent_root),
        adopt=bool(args.adopt),
    )
    print(format_observe_json(report) if args.as_json else format_observe_text(report))
    return 0


def _add_git_parser(git_parser: argparse.ArgumentParser) -> None:
    git_sub = git_parser.add_subparsers(dest="git_resource", required=True)
    peel_parser = git_sub.add_parser("peel", help="Spike-trunk peel workflow")
    peel_sub = peel_parser.add_subparsers(dest="peel_action", required=True)

    peel_new = peel_sub.add_parser("new", help="Extract a peel branch from trunk and re-base trunk")
    peel_new.add_argument("branch", help="New peel branch name")
    peel_new.add_argument("-m", "--message", required=True, help="Commit message for the peel")
    peel_new.add_argument("--trunk", default=None, help="Spike trunk branch (default: current)")
    peel_new.add_argument("--base", default=None, help="Base branch (default: repo default)")
    peel_new.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")
    peel_new.add_argument("paths", nargs="+", help="Paths to restore from trunk")

    peel_fix = peel_sub.add_parser("fix", help="Append a review fix from trunk onto a peel")
    peel_fix.add_argument("branch", help="Existing peel branch name")
    peel_fix.add_argument("--trunk", default=None, help="Spike trunk branch (default: current)")
    peel_fix.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")
    peel_fix.add_argument("paths", nargs="+", help="Paths to restore from trunk")

    peel_sync = peel_sub.add_parser(
        "sync", help="Rebase trunk onto base after a peel or stack merges"
    )
    peel_sync.add_argument("top_merged_peel", help="Top merged peel branch or commit")
    peel_sync.add_argument("--trunk", default=None, help="Spike trunk branch (default: current)")
    peel_sync.add_argument("--base", default=None, help="Base branch (default: repo default)")
    peel_sync.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    peel_status = peel_sub.add_parser("status", help="Show peel chain and remaining unpeeled paths")
    peel_status.add_argument("--trunk", default=None, help="Spike trunk branch (default: current)")
    peel_status.add_argument("--base", default=None, help="Base branch (default: repo default)")
    peel_status.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    cred_parser = git_sub.add_parser("credential", help="Control-plane Git credential helper")
    cred_sub = cred_parser.add_subparsers(dest="credential_action", required=True)
    cred_get = cred_sub.add_parser("get", help="Request a short-lived GitHub installation token")
    cred_get.add_argument(
        "--principal",
        default="principal.integrator_app",
        help="Principal ID requesting push_branch authority",
    )
    cred_run = cred_sub.add_parser(
        "run", help="Git credential helper entrypoint (dispatches get/store/erase)"
    )
    cred_run.add_argument(
        "operation",
        choices=("get", "store", "erase"),
        metavar="OPERATION",
        help="Git credential helper operation (get, store, or erase)",
    )
    cred_run.add_argument(
        "--principal",
        default="principal.integrator_app",
        help="Principal ID requesting push_branch authority",
    )


def _render_peel_status(status: PeelStatus, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(asdict(status), indent=2))
        return
    chain = " -> ".join((status.base, *status.peels, status.trunk))
    print(f"chain: {chain}")
    if status.remaining_paths:
        print("remaining:")
        for path in status.remaining_paths:
            print(f"  {path}")
    else:
        print("remaining: (none)")


def _run_git_peel(args: argparse.Namespace) -> None:
    port = peel_git()
    if args.peel_action == "new":
        res = actions.git_peel_new(
            peel_git=port,
            branch=args.branch,
            paths=tuple(args.paths),
            message=args.message,
            trunk=args.trunk,
            base=args.base,
        )
        msg = f"peeled {res.branch} ({res.peel_sha[:8]}) from {res.trunk} onto {res.base}"
        print(json.dumps(asdict(res), indent=2) if args.as_json else msg)
        return
    if args.peel_action == "fix":
        res_fix = actions.git_peel_fix(
            peel_git=port,
            branch=args.branch,
            paths=tuple(args.paths),
            trunk=args.trunk,
        )
        msg = (
            f"fixed {res_fix.branch} ({res_fix.peel_sha[:8]}) from {res_fix.trunk}"
            if res_fix.changed
            else f"no selected differences between {res_fix.branch} and {res_fix.trunk}"
        )
        print(json.dumps(asdict(res_fix), indent=2) if args.as_json else msg)
        return
    if args.peel_action == "sync":
        res_sync = actions.git_peel_sync(
            peel_git=port, top_merged_peel=args.top_merged_peel, trunk=args.trunk, base=args.base
        )
        msg = f"synced {res_sync.trunk} ({res_sync.trunk_sha[:8]}) onto {res_sync.base}"
        print(json.dumps(asdict(res_sync), indent=2) if args.as_json else msg)
        return
    status = actions.git_peel_status(peel_git=port, trunk=args.trunk, base=args.base)
    _render_peel_status(status, as_json=bool(args.as_json))


def _run_git_credential(args: argparse.Namespace) -> None:
    from tau.composition import credential_broker

    if args.credential_action == "run":
        actions.git_credential_run(
            str(args.operation),
            sys.stdin.read() if args.operation == "get" else "",
            broker=credential_broker(),
            principal=str(args.principal),
            out_stream=sys.stdout,
        )
        return
    actions.git_credential_get(
        sys.stdin.read(),
        broker=credential_broker(),
        principal=str(args.principal),
        out_stream=sys.stdout,
    )


def _cmd_git(args: argparse.Namespace) -> int:
    try:
        if args.git_resource == "credential":
            _run_git_credential(args)
            return 0
        _run_git_peel(args)
        return 0
    except (InvalidPeelInputError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except (PeelError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _cmd_harness_hook(args: argparse.Namespace) -> int:
    if args.harness_hook_action == "check":
        result = actions.harness_hook_check(str(args.gate), sys.stdin.read())
    else:
        try:
            result = actions.harness_hook_run(
                str(args.event),
                sys.stdin.buffer.read(),
                resolve_harness(str(args.harness)),
            )
        except ValueError as err:
            sys.stderr.write(f"{err}\n")
            return 2
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    return result.exit_code


def _add_classify_outcome_parser(sub: object) -> None:
    from typing import Any, cast

    outcome_cmd = cast(Any, sub).add_parser(
        "outcome", help="Harvest or record classification outcomes"
    )
    outcome_sub = outcome_cmd.add_subparsers(dest="outcome_action", required=True)
    harvest_cmd = outcome_sub.add_parser("harvest", help="Harvest automatic GitHub PR outcomes")
    harvest_cmd.add_argument("--repo", required=True, help="GitHub repo in owner/repo form")
    harvest_cmd.add_argument("--pr", dest="pr_number", type=int, required=True, help="PR number")
    harvest_cmd.add_argument("--cache-scope", default=None)
    harvest_cmd.add_argument("--state-dir", type=Path, default=None)
    harvest_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    harvest_cmd.add_argument("--json", dest="as_json", action="store_true")

    record_cmd = outcome_sub.add_parser("record", help="Record a manual ground-truth correction")
    record_cmd.add_argument("--content-hash", required=True)
    record_cmd.add_argument("--task", required=True)
    record_cmd.add_argument("--observed-label", required=True)
    record_cmd.add_argument("--provenance", required=True)
    record_cmd.add_argument("--artifact-ref", default="")
    record_cmd.add_argument("--cache-scope", default=None)
    record_cmd.add_argument("--state-dir", type=Path, default=None)
    record_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    record_cmd.add_argument("--json", dest="as_json", action="store_true")


def _add_classify_telemetry_parser(sub: object) -> None:
    from typing import Any, cast

    tel_cmd = cast(Any, sub).add_parser(
        "telemetry", help="Join, promote, calibrate, and check drift"
    )
    tel_sub = tel_cmd.add_subparsers(dest="telemetry_action", required=True)

    join_cmd = tel_sub.add_parser("join", help="Join classifications and outcomes within scope")
    join_cmd.add_argument("--task", default=None)
    join_cmd.add_argument("--cache-scope", default=None)
    join_cmd.add_argument("--state-dir", type=Path, default=None)
    join_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    join_cmd.add_argument("--json", dest="as_json", action="store_true")

    promote_cmd = tel_sub.add_parser("promote-cases", help="Promote confirmed outcomes to CUE")
    promote_cmd.add_argument("--task", required=True)
    promote_cmd.add_argument("--existing-cue", type=Path, default=None)
    promote_cmd.add_argument("--cache-scope", default=None)
    promote_cmd.add_argument("--state-dir", type=Path, default=None)
    promote_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    promote_cmd.add_argument("--json", dest="as_json", action="store_true")

    cal_cmd = tel_sub.add_parser("calibrate", help="Calibrate min_confidence from joined outcomes")
    cal_cmd.add_argument("--task", required=True)
    cal_cmd.add_argument("--min-samples", type=int, default=None)
    cal_cmd.add_argument("--precision-bar", type=float, default=0.95)
    cal_cmd.add_argument("--recall-bar", type=float, default=0.95)
    cal_cmd.add_argument("--current-min-confidence", type=float, default=0.60)
    cal_cmd.add_argument("--cache-scope", default=None)
    cal_cmd.add_argument("--state-dir", type=Path, default=None)
    cal_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    cal_cmd.add_argument("--json", dest="as_json", action="store_true")

    drift_cmd = tel_sub.add_parser("drift", help="Evaluate model drift over shared artifacts")
    drift_cmd.add_argument("--task", required=True)
    drift_cmd.add_argument("--baseline-model", required=True)
    drift_cmd.add_argument("--candidate-model", required=True)
    drift_cmd.add_argument("--min-samples", type=int, default=None)
    drift_cmd.add_argument("--cache-scope", default=None)
    drift_cmd.add_argument("--state-dir", type=Path, default=None)
    drift_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    drift_cmd.add_argument("--json", dest="as_json", action="store_true")


def _add_classify_parser(classify_parser: argparse.ArgumentParser) -> None:
    sub = classify_parser.add_subparsers(dest="classify_action", required=True)
    run_cmd = sub.add_parser("run", help="Classify input text against a declarative task")
    run_cmd.add_argument("task_pos", nargs="?", type=Path, help="Path to CUE TaskSpec file")
    run_cmd.add_argument("--task", type=Path, default=None, help="Path to CUE TaskSpec file")
    run_cmd.add_argument("--text", required=True, help="Input text to classify")
    run_cmd.add_argument("--backend-url", default="http://127.0.0.1:8000")
    run_cmd.add_argument("--model", default="onejev-local")
    run_cmd.add_argument("--cache-scope", default=None)
    run_cmd.add_argument("--state-dir", type=Path, default=None)
    run_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )

    eval_cmd = sub.add_parser("eval", help="Evaluate precision/recall against labeled fixtures")
    eval_cmd.add_argument("task_pos", nargs="?", type=Path, help="Path to CUE TaskSpec file")
    eval_cmd.add_argument("--task", type=Path, default=None, help="Path to CUE TaskSpec file")
    eval_cmd.add_argument("--positive-label", default="violation")
    eval_cmd.add_argument("--precision-bar", type=float, default=0.95)
    eval_cmd.add_argument("--recall-bar", type=float, default=0.95)
    eval_cmd.add_argument("--backend-url", default="http://127.0.0.1:8000")
    eval_cmd.add_argument("--model", default="onejev-local")

    pr_cmd = sub.add_parser(
        "pr",
        help="Classify each file patch of a PR in parallel via /v1/systemone and route to review",
    )
    pr_cmd.add_argument("pr_number", nargs="?", default="", help="GitHub PR number (e.g. 582)")
    pr_cmd.add_argument("--repo", default="", help="GitHub repository in owner/repo form")
    pr_cmd.add_argument(
        "--diff-file",
        type=Path,
        default=None,
        help="Read unified diff from a local file instead of calling gh pr diff",
    )
    pr_cmd.add_argument(
        "--bundle-path",
        type=Path,
        default=None,
        help="Path to CUE TaskBundle file (default: config/classifiers/pr_file_review.cue)",
    )
    pr_cmd.add_argument("--backend-url", default="http://127.0.0.1:8000")
    pr_cmd.add_argument("--expected-model", default=None, help="Pin expected /v1/models identity")
    pr_cmd.add_argument("--concurrency", type=int, default=4, help="Max concurrent requests")
    pr_cmd.add_argument("--cache-scope", default=None, help="Telemetry cache scope")
    pr_cmd.add_argument("--state-dir", type=Path, default=None, help="Telemetry state directory")
    pr_cmd.add_argument(
        "--telemetry-config", type=Path, default=Path("config/telemetry/default.cue")
    )
    pr_cmd.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    _add_classify_outcome_parser(sub)
    _add_classify_telemetry_parser(sub)


def _read_pr_diff_for_classify(args: argparse.Namespace) -> tuple[str, str] | None:
    from tau.composition import process as build_process

    result: tuple[str, str] | None = None
    if args.diff_file is not None:
        if args.diff_file.is_file():
            result = (
                args.diff_file.read_text(encoding="utf-8"),
                args.pr_number or str(args.diff_file),
            )
        else:
            print(f"error: diff file not found: {args.diff_file}", file=sys.stderr)
    elif not args.pr_number:
        print("error: provide a PR number or --diff-file", file=sys.stderr)
    else:
        cmd = ["gh", "pr", "diff", "--color=never", str(args.pr_number)]
        if args.repo:
            cmd.extend(["-R", args.repo])
        proc = build_process().run(tuple(cmd))
        if proc.status == 0:
            pr_ref = f"{args.repo}#{args.pr_number}" if args.repo else f"#{args.pr_number}"
            result = (proc.out, pr_ref)
        else:
            detail = proc.err.strip() or proc.out.strip()
            print(f"error: failed to fetch PR diff: {detail}", file=sys.stderr)
    return result


def _load_telemetry_runtime(
    args: argparse.Namespace,
) -> tuple[object, object, object]:
    from tau.composition import load_telemetry_config
    from tau.composition import telemetry as build_telemetry
    from tau.contracts.classification import CacheScope

    cfg = load_telemetry_config(args.telemetry_config)
    scope = CacheScope(args.cache_scope) if args.cache_scope else cfg.default_cache_scope
    store = build_telemetry(state_dir=args.state_dir) if cfg.enabled else None
    return cfg, store, scope


def _fetch_pr_head_sha(pr_number: str, repo: str) -> str | None:
    import re
    from typing import cast

    from tau.composition import process as build_process

    if not pr_number:
        return None
    cmd = ["gh", "pr", "view", str(pr_number), "--json", "headRefOid"]
    if repo:
        cmd.extend(["-R", repo])
    proc = build_process().run(tuple(cmd))
    if proc.status != 0:
        return None
    try:
        data: object = json.loads(re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", proc.out))
    except ValueError:
        return None
    val = cast(dict[str, object], data).get("headRefOid") if isinstance(data, dict) else None
    return val if isinstance(val, str) and val else None


def _cmd_classify_pr(args: argparse.Namespace) -> int:
    from dataclasses import asdict
    from typing import cast

    from tau.composition import CueValidationError, load_task_bundle
    from tau.composition import classifier as build_classifier
    from tau.contracts.classification import CacheScope, ClassifierUnavailableError
    from tau.contracts.classification_telemetry import ClassificationTelemetryPort

    loaded = _read_pr_diff_for_classify(args)
    if loaded is None:
        return 2
    diff_text, pr_ref = loaded
    port = build_classifier(base_url=args.backend_url, model=args.expected_model or "onejev-local")
    bundle_path = args.bundle_path or Path("config/classifiers/pr_file_review.cue")
    pr_head_sha = (
        None if args.diff_file is not None else _fetch_pr_head_sha(args.pr_number, args.repo)
    )
    try:
        _, store, scope = _load_telemetry_runtime(args)
        tasks = load_task_bundle(bundle_path)
        report = actions.classify_pr(
            diff_text,
            pr_ref=pr_ref,
            classifier=port,
            tasks=tasks,
            concurrency=args.concurrency,
            expected_model=args.expected_model,
            telemetry=cast(ClassificationTelemetryPort | None, store),
            cache_scope=cast(CacheScope, scope),
            pr_head_sha=pr_head_sha,
        )
    except (ClassifierUnavailableError, CueValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(asdict(report), indent=2, sort_keys=True))
    else:
        print(report.format_table())
    return 0


def _cmd_classify_outcome(args: argparse.Namespace) -> int:
    from dataclasses import asdict
    from typing import cast

    from tau.composition import CueValidationError
    from tau.composition import telemetry as build_telemetry
    from tau.contracts.classification import CacheScope

    try:
        _, _, scope = _load_telemetry_runtime(args)
        store = build_telemetry(state_dir=args.state_dir)
        if args.outcome_action == "harvest":
            outcomes = actions.classify_telemetry_harvest(
                args.repo,
                args.pr_number,
                telemetry=store,
                cache_scope=cast(CacheScope, scope),
            )
            if args.as_json:
                print(json.dumps([asdict(o) for o in outcomes], indent=2, sort_keys=True))
            else:
                print(f"Harvested {len(outcomes)} outcome(s) for {args.repo}#{args.pr_number}")
            return 0
        record = actions.classify_telemetry_record(
            args.content_hash,
            args.task,
            args.observed_label,
            args.provenance,
            telemetry=store,
            artifact_ref=args.artifact_ref,
            cache_scope=cast(CacheScope, scope),
        )
        if args.as_json:
            print(json.dumps(asdict(record), indent=2, sort_keys=True))
        else:
            print(
                f"Recorded manual outcome {record.outcome_id} "
                f"({record.task_name}={record.observed_label})"
            )
        return 0
    except (CueValidationError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _render_telemetry_calibrate_or_drift(
    args: argparse.Namespace, cfg: object, scope: object, store: object
) -> None:
    from dataclasses import asdict
    from typing import Any, cast

    cfg_a = cast(Any, cfg)
    scope_a = cast(Any, scope)
    store_a = cast(Any, store)
    min_samples = (
        args.min_samples if args.min_samples is not None else cfg_a.min_calibration_samples
    )
    if args.telemetry_action == "calibrate":
        rec = actions.classify_telemetry_calibrate(
            telemetry=store_a,
            task_name=args.task,
            current_min_confidence=args.current_min_confidence,
            precision_bar=args.precision_bar,
            recall_bar=args.recall_bar,
            min_samples=min_samples,
            cache_scope=scope_a,
        )
        if args.as_json:
            print(json.dumps(asdict(rec), indent=2, sort_keys=True))
        else:
            print(
                f"task={rec.task_name} n={rec.sample_count}/{rec.min_samples} "
                f"sufficient={rec.sufficient_data} "
                f"selective_precision={rec.selective_precision:.3f} "
                f"ece={rec.ece:.3f} brier={rec.brier_score:.3f} | {rec.reason}"
            )
        return
    report = actions.classify_telemetry_drift(
        telemetry=store_a,
        task_name=args.task,
        baseline_model=args.baseline_model,
        candidate_model=args.candidate_model,
        min_samples=min_samples,
        agreement_floor=cfg_a.drift_agreement_floor,
        max_abstention_delta=cfg_a.drift_abstention_delta_max,
        cache_scope=scope_a,
    )
    if args.as_json:
        print(json.dumps(asdict(report), indent=2, sort_keys=True))
    else:
        warning_suffix = f" | WARNING: {report.power_warning}" if report.power_warning else ""
        print(
            f"task={report.task_name} shared={report.shared_count}/{report.min_samples} "
            f"agreement={report.agreement_rate:.3f} "
            f"abstention_delta={report.abstention_delta:+.3f} "
            f"drifted={report.drifted} reasons={list(report.reasons)}{warning_suffix}"
        )


def _render_telemetry_action(
    args: argparse.Namespace, cfg: object, scope: object, store: object
) -> None:
    from dataclasses import asdict
    from typing import Any, cast

    scope_a = cast(Any, scope)
    store_a = cast(Any, store)
    if args.telemetry_action == "join":
        joined = actions.classify_telemetry_join(
            telemetry=store_a, task_name=args.task, cache_scope=scope_a
        )
        if args.as_json:
            print(json.dumps([asdict(j) for j in joined], indent=2, sort_keys=True))
        else:
            print(f"Joined {len(joined)} record(s) in scope={scope_a.value}")
        return
    if args.telemetry_action == "promote-cases":
        promoted = actions.classify_telemetry_promote_cases(
            telemetry=store_a,
            task_name=args.task,
            existing_cue=args.existing_cue,
            cache_scope=scope_a,
        )
        if args.as_json:
            print(json.dumps([asdict(p) for p in promoted], indent=2, sort_keys=True))
        else:
            for case in promoted:
                print(case.cue_snippet)
        return
    _render_telemetry_calibrate_or_drift(args, cfg, scope, store)


def _cmd_classify_telemetry(args: argparse.Namespace) -> int:
    from typing import cast

    from tau.composition import CueValidationError
    from tau.composition import telemetry as build_telemetry
    from tau.contracts.classification import CacheScope
    from tau.contracts.classification_telemetry import ClassificationTelemetryConfig

    try:
        cfg_obj, _, scope_obj = _load_telemetry_runtime(args)
        cfg = cast(ClassificationTelemetryConfig, cfg_obj)
        scope = cast(CacheScope, scope_obj)
        store = build_telemetry(state_dir=args.state_dir)
        _render_telemetry_action(args, cfg, scope, store)
    except (CueValidationError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


def _cmd_classify(args: argparse.Namespace) -> int:
    sub_handlers = {
        "pr": _cmd_classify_pr,
        "outcome": _cmd_classify_outcome,
        "telemetry": _cmd_classify_telemetry,
    }
    if args.classify_action in sub_handlers:
        return sub_handlers[args.classify_action](args)

    from dataclasses import asdict
    from typing import cast

    from tau.composition import CueValidationError, load_task_spec
    from tau.composition import classifier as build_classifier
    from tau.contracts.classification import CacheScope, ClassifierUnavailableError
    from tau.contracts.classification_telemetry import ClassificationTelemetryPort

    task_path = args.task or args.task_pos
    try:
        if task_path is None:
            raise CueValidationError("a CUE TaskSpec path is required")
        task = load_task_spec(task_path)
    except CueValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    port = build_classifier(base_url=args.backend_url, model=args.model)
    try:
        if args.classify_action == "run":
            _, store, scope = _load_telemetry_runtime(args)
            result = actions.classify_run(
                task,
                args.text,
                classifier=port,
                telemetry=cast(ClassificationTelemetryPort | None, store),
                cache_scope=cast(CacheScope, scope),
            )
            print(json.dumps(asdict(result), indent=2, sort_keys=True))
            exit_code = 0
        else:
            report = actions.classify_eval(
                task,
                classifier=port,
                positive_label=args.positive_label,
                precision_bar=args.precision_bar,
                recall_bar=args.recall_bar,
            )
            print(json.dumps(asdict(report), indent=2, sort_keys=True))
            exit_code = 0 if report.calibrated else 1
    except (ClassifierUnavailableError, CueValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return exit_code


def _add_deck_parser(deck_parser: argparse.ArgumentParser) -> None:
    deck_sub = deck_parser.add_subparsers(dest="deck_action", required=True)

    list_cmd = deck_sub.add_parser("list", help="List decision deck cards")
    list_cmd.add_argument("--deck", type=Path, default=None, help="Path to deck.jsonl")
    list_cmd.add_argument(
        "--state",
        choices=("active", "open", "preparing", "answered", "all"),
        default="active",
        help="Filter by state (default: active = open + preparing)",
    )
    list_cmd.add_argument("--concern", default=None, help="Filter by concern")
    list_cmd.add_argument(
        "--format",
        dest="output_format",
        choices=("table", "json"),
        default="table",
        help="Output format",
    )

    answer_cmd = deck_sub.add_parser("answer", help="Answer an open or preparing card")
    answer_cmd.add_argument("card_id", help="Card id to answer")
    answer_cmd.add_argument(
        "choice",
        choices=("y", "n", "edit"),
        metavar="y|n|edit",
        help="Decision answer (y, n, or edit)",
    )
    answer_cmd.add_argument("--note", default=None, help="Optional answer note")
    answer_cmd.add_argument("--deck", type=Path, default=None, help="Path to deck.jsonl")
    answer_cmd.add_argument("--ledger", type=Path, default=None, help="Path to ledger.jsonl")

    validate_cmd = deck_sub.add_parser("validate", help="Validate every card in one pass")
    validate_cmd.add_argument("--deck", type=Path, default=None, help="Path to deck.jsonl")
    validate_cmd.add_argument("--policy", type=Path, default=None, help="Path to policy file")

    add_cmd = deck_sub.add_parser("add", help="Add a card through pre-card policy gates")
    add_cmd.add_argument("--id", dest="card_id", required=True, help="Unique card id")
    add_cmd.add_argument("--kind", required=True, help="Card kind")
    add_cmd.add_argument("--concern", required=True, help="Card concern")
    add_cmd.add_argument("--ask", required=True, help="Decision ask text")
    add_cmd.add_argument(
        "--state",
        choices=("open", "preparing"),
        default="open",
        help="Initial card state (default: open)",
    )
    add_cmd.add_argument("--blocked-on", dest="blocked_on", default=None, help="Blocker note")
    add_cmd.add_argument(
        "--link",
        dest="links",
        action="append",
        default=[],
        help="Related URL (repeatable)",
    )
    add_cmd.add_argument(
        "--evidence-json",
        dest="evidence_json",
        default=None,
        help="JSON object or list for card evidence",
    )
    add_cmd.add_argument("--outbound", action="store_true", help="Mark card as outbound")
    add_cmd.add_argument("--deck", type=Path, default=None, help="Path to deck.jsonl")
    add_cmd.add_argument("--ledger", type=Path, default=None, help="Path to ledger.jsonl")
    add_cmd.add_argument("--policy", type=Path, default=None, help="Path to policy file")


def _resolve_deck_path(raw: Path | None) -> Path:
    return raw if raw is not None else default_deck_path()


def _resolve_ledger_path(deck_path: Path, raw: Path | None) -> Path:
    return raw if raw is not None else deck_path.parent / "ledger.jsonl"


def _parse_evidence_json(raw: str | None) -> dict[str, object] | tuple[str, ...] | None:
    if raw is None:
        return None
    try:
        parsed_ev: object = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DeckError(f"invalid --evidence-json: {exc.msg}") from exc
    if isinstance(parsed_ev, dict):
        return dict(cast(dict[str, object], parsed_ev))
    if isinstance(parsed_ev, list):
        return tuple(str(item) for item in cast(list[object], parsed_ev))
    raise DeckError("--evidence-json must be a JSON object or list")


def _cmd_deck_list(args: argparse.Namespace, deck_path: Path) -> int:
    from tau.app import deck as deck_app

    cards = deck_app.list(
        deck_store(),
        deck_path=deck_path,
        state=cast(ListStateFilter, str(args.state)),
        concern=args.concern,
    )
    if args.output_format == "json":
        print(json.dumps([card_to_dict(c) for c in cards], indent=2))
    else:
        print(render_table(cards))
    return 0


def _cmd_deck_answer(args: argparse.Namespace, deck_path: Path) -> int:
    from tau.app import deck as deck_app

    outcome = deck_app.answer(
        deck_store(),
        deck_path=deck_path,
        ledger_path=_resolve_ledger_path(deck_path, args.ledger),
        card_id=str(args.card_id),
        choice=cast(CardAnswer, str(args.choice)),
        note=args.note,
    )
    print(f"Answered {outcome.card.id}: {outcome.card.answer}")
    return 0


def _cmd_deck_validate(args: argparse.Namespace, deck_path: Path) -> int:
    from tau.app import deck as deck_app

    issues = deck_app.validate(deck_store(), deck_path=deck_path, policy_path=args.policy)
    if issues:
        for issue in issues:
            prefix = f"line {issue.line}" + (f" ({issue.card_id})" if issue.card_id else "")
            print(f"ERROR: {prefix}: {issue.message}", file=sys.stderr)
        return 1
    print("deck validate passed")
    return 0


def _cmd_deck_add(args: argparse.Namespace, deck_path: Path) -> int:
    from tau.app import deck as deck_app

    evidence = _parse_evidence_json(args.evidence_json)
    request = AddCardRequest(
        deck_path=deck_path,
        ledger_path=_resolve_ledger_path(deck_path, args.ledger),
        card_id=str(args.card_id),
        kind=str(args.kind),
        concern=str(args.concern),
        ask=str(args.ask),
        state=cast(CardState, str(args.state)),
        blocked_on=args.blocked_on,
        links=tuple(str(link) for link in args.links),
        evidence=evidence,
        outbound=True if args.outbound else None,
        policy_path=args.policy,
    )
    outcome = deck_app.add(deck_store(), request)
    if outcome.status == "refused":
        print(f"ERROR: {outcome.message}", file=sys.stderr)
        return 1
    print(outcome.message)
    return 0


_DECK_HANDLERS: dict[str, Callable[[argparse.Namespace, Path], int]] = {
    "list": _cmd_deck_list,
    "answer": _cmd_deck_answer,
    "validate": _cmd_deck_validate,
    "add": _cmd_deck_add,
}


def _cmd_deck(args: argparse.Namespace) -> int:
    deck_path = _resolve_deck_path(args.deck)
    handler = _DECK_HANDLERS[str(args.deck_action)]
    try:
        return handler(args, deck_path)
    except DeckError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


_COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "architecture": _cmd_architecture,
    "classify": _cmd_classify,
    "deck": _cmd_deck,
    "docs": _cmd_docs,
    "gate": _cmd_gate,
    "git": _cmd_git,
    "harness-hook": _cmd_harness_hook,
    "issue": _cmd_issue,
    "lane": _cmd_lane,
}


def _add_review_quorum_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--policy-id",
        default=None,
        help="Review policy ID in SystemModel for review_quorum mode",
    )
    parser.add_argument(
        "--principal-map",
        action="append",
        default=None,
        metavar="LOGIN=PRINCIPAL_ID",
        help="Map a GitHub login to a SystemModel principal ID (repeatable)",
    )


def _add_pr_parser(pr_parser: argparse.ArgumentParser) -> None:
    pr_sub = pr_parser.add_subparsers(dest="pr_action", required=True)
    merge_parser = pr_sub.add_parser(
        "merge",
        help="Merge a stack whose every layer is approved, green and ready",
    )
    merge_parser.add_argument("pr_number", type=int)
    merge_parser.add_argument(
        "--repo",
        default=None,
        help="GitHub owner/repo (defaults to current repository)",
    )
    _add_review_quorum_args(merge_parser)
    check_parser = pr_sub.add_parser(
        "check",
        help="Validate a PR body against the user-story opener and required template sections",
    )
    check_parser.add_argument("pr_number", type=int, nargs="?", default=None)
    check_parser.add_argument("--body", default=None)
    check_parser.add_argument("--body-file", type=Path, default=None)
    check_parser.add_argument(
        "--body-profile",
        default=None,
        help="Override pr.body_profile (software_pr or research_paper)",
    )
    check_parser.add_argument(
        "--packet", action="store_true", help="Check the current PR packet without CI or review"
    )
    check_parser.add_argument("--fix-claim-file", type=Path, default=None)
    check_parser.add_argument("--commit", default=None)
    check_parser.add_argument(
        "--stack-membership",
        action="store_true",
        default=False,
        help="Verify non-default-branch PRs belong to a real GitHub Stack",
    )
    check_parser.add_argument(
        "--ready-guard",
        action="store_true",
        default=False,
        help="Fail closed if a non-draft PR lacks review approval or has failing CI (#594)",
    )
    check_parser.add_argument(
        "--authority-mode",
        choices=("three_principal", "review_quorum"),
        default=None,
        help="Override pr.authority_mode for --ready-guard",
    )
    check_parser.add_argument(
        "--review-policy",
        action="store_true",
        default=False,
        help="Evaluate declarative PR review quorum policy from schemas/system_model.cue (#772)",
    )
    check_parser.add_argument(
        "--policy-id",
        default=None,
        help="Review policy ID in SystemModel (default: review_policy.default_managed)",
    )
    check_parser.add_argument(
        "--transition",
        choices=("draft_to_ready", "ready_to_merge"),
        default=None,
        help="Policy transition to evaluate with --review-policy (default: ready_to_merge)",
    )
    check_parser.add_argument(
        "--post-check",
        action="store_true",
        default=False,
        help="Post pinned `tau / policy` Check Run via review App token (requires --review-policy)",
    )
    check_parser.add_argument(
        "--principal-map",
        action="append",
        default=None,
        metavar="LOGIN=PRINCIPAL_ID",
        help="Map a GitHub login to a SystemModel principal ID (repeatable)",
    )
    check_parser.add_argument(
        "--attack-lenses",
        action="store_true",
        default=False,
        help="Route PR diff to Axis 3 Attack Lenses and review tier (#668)",
    )
    check_parser.add_argument(
        "--readiness-table",
        action="store_true",
        default=False,
        help="Print read-only A/B/C/Ready PR status table across any --repo (#725)",
    )
    check_parser.add_argument(
        "--decision-scorecard",
        action="store_true",
        default=False,
        help="Evaluate a span-level decision scorecard for PR readiness (#730)",
    )
    check_parser.add_argument(
        "--scorecard-file",
        type=Path,
        default=None,
        help="Path to a JSON or TOML decision scorecard file for --decision-scorecard",
    )
    check_parser.add_argument(
        "--author",
        default=None,
        help="Filter open PRs by author for --readiness-table (default: @me; pass '' for all)",
    )
    check_parser.add_argument(
        "--paths",
        nargs="+",
        action="extend",
        default=None,
        help="Changed repository paths for --attack-lenses (offline/local use)",
    )
    check_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Emit structured JSON output (for --attack-lenses or --readiness-table)",
    )
    check_parser.add_argument(
        "--author-harness",
        default=None,
        help="Authoring harness name for cross-model reviewer selection",
    )
    check_parser.add_argument(
        "--boundary",
        default=None,
        help="Trust boundary ID in SystemModel for cross-model reviewer selection",
    )
    check_parser.add_argument("--base-branch", default=None)
    check_parser.add_argument("--default-branch", default="main")
    check_parser.add_argument("--repo", default=None)
    ready_p = pr_sub.add_parser("ready", help="Mark a PR ready once it is approved and green")
    ready_p.add_argument("pr_number", type=int)
    ready_p.add_argument("--repo", help="GitHub repository as owner/repo")
    ready_p.add_argument(
        "--request-reviewer", default=None, help="GitHub login to request review from"
    )
    ready_p.add_argument(
        "--arm-auto-merge",
        action="store_true",
        default=False,
        help="Arm GitHub auto-merge (base=main only, enforced by Model 0023)",
    )
    _add_review_quorum_args(ready_p)
    pr_sub.add_parser(
        "sync", help="Carry the review App's approval to every layer a restack left unchanged"
    ).add_argument("pr_number", type=int)
    _add_pr_create_parser(
        pr_sub.add_parser("create", help="Open a draft PR if open WIP units are below cap")
    )
    wip_check = (
        pr_sub.add_parser("wip", help="Open PR units waiting on human review")
        .add_subparsers(dest="wip_action", required=True)
        .add_parser("check", help="Count open PR units (each stack counts once) against the cap")
    )
    wip_check.add_argument("--repo", default=None)
    wip_check.add_argument("--cap", type=int, default=None)
    _add_bookkeeping_parser(pr_sub.add_parser("bookkeeping", help="The PR's bookkeeping comment"))
    _add_context_parser(pr_sub.add_parser("context", help="Unfiltered pull request review context"))
    _add_pr_review_parser(
        pr_sub.add_parser("review", help="Post a PR review as the configured review App")
    )
    _add_pr_watch_parser(
        pr_sub.add_parser(
            "watch",
            help="Watch PR SSE wake events; exit 0 on event, 3 on timeout (#786)",
        )
    )


def _add_pr_create_parser(create_p: argparse.ArgumentParser) -> None:
    create_p.add_argument("--title", required=True)
    create_p.add_argument("--body", default="")
    create_p.add_argument("--base", default="")
    create_p.add_argument(
        "--draft",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Open as draft (required; --no-draft is refused by #594)",
    )
    create_p.add_argument("--repo", default=None)
    create_p.add_argument(
        "--allow-parallel-reason",
        default=None,
        help="Explicit reason to bypass the single-stack guard for a parallel base=main PR",
    )


def _add_common_watch_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", required=True, help="GitHub repository slug (owner/repo)")
    parser.add_argument(
        "--wake",
        action="append",
        default=None,
        dest="wakes",
        help="Filter to a wake event name (repeatable)",
    )
    parser.add_argument(
        "--since-seq",
        type=int,
        default=None,
        help="Replay events strictly after this journal sequence",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=30_000,
        help="SSE stream deadline in milliseconds (1..300000)",
    )
    limit_group = parser.add_mutually_exclusive_group()
    limit_group.add_argument(
        "--max-events",
        type=int,
        default=None,
        help="Stop after receiving N matching events",
    )
    limit_group.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="Stop immediately after the first matching event",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        default=False,
        help="Emit NDJSON event objects",
    )


def _add_pr_watch_parser(parser: argparse.ArgumentParser) -> None:
    _add_common_watch_args(parser)
    parser.add_argument(
        "--pr",
        dest="pr_number",
        type=int,
        default=None,
        help="Filter events to a single PR number",
    )
    parser.add_argument(
        "--post-check",
        action="store_true",
        default=False,
        help="Run `tau pr check --review-policy --post-check` on policy-relevant PR wakes",
    )
    parser.add_argument(
        "--policy",
        default=None,
        help="Review policy ID for --post-check (default: review_policy.default_managed)",
    )
    parser.add_argument(
        "--principal-map",
        action="append",
        default=None,
        metavar="LOGIN=PRINCIPAL_ID",
        help="Override or extend configured pr.principal_map for --post-check (repeatable)",
    )


def _add_pr_review_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="review_action", required=True)
    create = sub.add_parser("create", help="Post a review verdict on a PR commit as the review App")
    create.add_argument("--repo", required=True)
    create.add_argument("--pr", dest="pr_number", type=int, required=True)
    create.add_argument("--commit-id", required=True)
    create.add_argument("--event", choices=("APPROVE", "REQUEST_CHANGES", "COMMENT"), required=True)
    create.add_argument("--body", default="")
    create.add_argument("--body-file", type=Path, default=None)
    create.add_argument(
        "--check-run",
        action="store_true",
        default=False,
        help="Post the `tau / review` Check Run (required for APPROVE in three_principal mode)",
    )
    create.add_argument(
        "--authority-mode",
        choices=("three_principal", "review_quorum"),
        default=None,
        help="Override pr.authority_mode (three_principal or review_quorum)",
    )


def _add_bookkeeping_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="bookkeeping_action", required=True)
    update = sub.add_parser("update", help="Rebuild the PR's bookkeeping comment")
    update.add_argument("pr_number", type=int)
    update.add_argument(
        "--section",
        action="append",
        default=[],
        metavar="NAME=FILE",
        help="A section another job measured, read from FILE",
    )
    render = sub.add_parser("render", help="Render one measured bookkeeping section")
    render.add_argument("--coverage", type=Path, default=None)
    render.add_argument("--diff", type=Path, default=None)
    render.add_argument("--mutation", type=Path, default=None)
    render.add_argument("--base", type=Path, default=None)
    render.add_argument("--run-url", default="")
    run_p = sub.add_parser("run", help="Run mutation testing on changed domain modules")
    run_p.add_argument("--diff", type=Path, required=True)
    run_p.add_argument("--out", type=Path, default=None)


def _cmd_bookkeeping_run(args: argparse.Namespace) -> int:
    report = actions.pr_bookkeeping_run(actions.repo_get(), args.diff, python=sys.executable)
    payload = json.dumps(
        {
            "modules": list(report.modules),
            "killed": report.killed,
            "total": report.total,
            "survivors": [
                {"module": s.module, "line": s.line, "mutant": s.mutant} for s in report.survivors
            ],
        }
    )
    if args.out is not None:
        args.out.write_text(payload)
    else:
        print(payload)
    return 0


def _cmd_bookkeeping_render(args: argparse.Namespace) -> int:
    try:
        print(
            actions.pr_bookkeeping_render(
                coverage_file=args.coverage,
                diff_file=args.diff,
                mutation_file=args.mutation,
                base_file=args.base,
                run_url=str(args.run_url),
            )
        )
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    return 0


def _add_context_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="context_action", required=True)
    get_parser = sub.add_parser("get", help="Print a PR's whole review state, unfiltered")
    get_parser.add_argument(
        "target",
        nargs="*",
        metavar="OWNER/REPO NUMBER",
        help="Repository and pull request number",
    )
    get_parser.add_argument(
        "--from-json",
        type=Path,
        default=None,
        metavar="FILE",
        help="Render a saved GraphQL response without calling GitHub",
    )


def _load_context_json(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise ValueError(f"--from-json file not found: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("--from-json file must contain a JSON object")
    return cast(dict[str, object], payload)


def _parse_pr_target(target: list[str]) -> tuple[str, int]:
    match target:
        case [repo, raw_number]:
            try:
                return repo, int(raw_number)
            except ValueError as err:
                raise ValueError(f"PR number must be an integer, got {raw_number!r}") from err
        case _:
            raise ValueError("expected OWNER/REPO NUMBER or --from-json FILE")


def _cmd_pr_context(args: argparse.Namespace) -> int:
    from tau import composition

    target = [str(item) for item in args.target]
    from_json: Path | None = args.from_json
    try:
        if from_json is not None:
            if target:
                raise ValueError("pass either OWNER/REPO NUMBER or --from-json FILE, not both")
            out = actions.pr_context_render(_load_context_json(from_json))
        else:
            repo, pr_number = _parse_pr_target(target)
            out = actions.pr_context_get(
                repo, pr_number, review_context=composition.review_context()
            )
    except (ValueError, json.JSONDecodeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    except PRContextError as err:
        print(str(err), file=sys.stderr)
        return 1
    sys.stdout.write(out)
    return 0


def _cmd_bookkeeping(args: argparse.Namespace) -> int:
    if args.bookkeeping_action == "render":
        return _cmd_bookkeeping_render(args)
    if args.bookkeeping_action == "run":
        return _cmd_bookkeeping_run(args)
    from tau import composition

    given: dict[str, str] = {}
    for item in args.section:
        name, _, file = str(item).partition("=")
        if not name or not file or not Path(file).is_file():
            print(
                f"error: --section {item!r} must be NAME=FILE with a readable file", file=sys.stderr
            )
            return 2
        given[name] = Path(file).read_text()
    actions.pr_bookkeeping_update(
        int(args.pr_number), given, pulls=composition.pulls(), thread=composition.thread()
    )
    return 0


def _cmd_pr_wip(args: argparse.Namespace) -> int:
    from tau import composition

    cap = int(args.cap) if args.cap is not None else composition.pr_wip_cap()
    status = actions.pr_wip_check(pulls=composition.pulls(repo=args.repo), cap=cap)
    state = "CAPPED" if status.capped else "OK"
    print(
        f"WIP: {status.waiting}/{status.cap} waiting on human review "
        f"({status.draft_only} draft-only) — {state}"
    )
    for unit in status.units:
        chain = " → ".join(f"#{n}" for n in unit.prs)
        print(f"- {chain} ({'waiting' if unit.waiting else 'draft'})")
    return 1 if status.capped else 0


def _add_stack_parser(stack_parser: argparse.ArgumentParser) -> None:
    stack_sub = stack_parser.add_subparsers(dest="stack_action", required=True)
    status_p = stack_sub.add_parser("status", help="Show active stack topology and merge point")
    status_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    onto_p = stack_sub.add_parser("onto", help="Plan or rebase a branch onto a new target base")
    onto_p.add_argument("target_base", help="Target base branch")
    onto_p.add_argument("--branch", default=None, help="Branch to rebase (defaults to current)")
    onto_p.add_argument("--apply", action="store_true", help="Execute the rebase")
    onto_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    after_p = stack_sub.add_parser(
        "after-merge",
        aliases=["after_merge"],
        help="Plan or run local-only retarget sync after a downstack PR merges",
    )
    after_p.add_argument("merged_branch", help="Downstack branch that merged into main")
    after_p.add_argument("--apply", action="store_true", help="Execute local sync")
    after_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    mp_p = stack_sub.add_parser(
        "merge-point",
        aliases=["merge_point"],
        help="Select the highest PR whose entire downstack is green, approved, and ready",
    )
    mp_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    link_p = stack_sub.add_parser("link", help="Link a branch onto its parent in the stack")
    link_p.add_argument("branch", help="Child branch")
    link_p.add_argument("parent", help="Parent branch")
    link_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    submit_p = stack_sub.add_parser(
        "submit", help="Submit a stack branch as a PR through the single-stack guard"
    )
    submit_p.add_argument("--title", required=True)
    submit_p.add_argument("--body", default="")
    submit_p.add_argument("--base", default="main")
    submit_p.add_argument("--branch", default=None)
    submit_p.add_argument(
        "--draft",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Open as draft (required; --no-draft is refused by #594)",
    )
    submit_p.add_argument("--allow-parallel-reason", default=None)

    check_p = stack_sub.add_parser(
        "check", help="Verify post-restack stack-linkage integrity across open PRs"
    )
    check_p.add_argument(
        "--default-base", default="main", help="Default base branch (default: main)"
    )
    check_p.add_argument(
        "--require-graphite",
        action="store_true",
        help="Fail closed if Graphite tracking metadata is missing",
    )
    check_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")


def _emit_stack_plan(plan: object, *, as_json: bool) -> int:
    if as_json:
        print(json.dumps(asdict(plan), indent=2))  # type: ignore[call-overload]
        return 0
    reason = getattr(plan, "reason", "")
    commands = getattr(plan, "commands", ())
    if reason:
        print(reason)
    for cmd in commands:
        print(f"  {cmd}")
    return 0


def _cmd_stack_status(args: argparse.Namespace) -> int:
    from tau import composition

    report = actions.stack_status(tool=composition.stack())
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
        return 0
    print(f"active_top: {report.active_top or 'none'}")
    print(f"merge_point: {report.merge_point or 'none'}")
    for b in report.branches:
        print(f"  {b.name} -> {b.base} (PR #{b.pr_number or '?'})")
    return 0


def _cmd_stack_merge_point(args: argparse.Namespace) -> int:
    from tau import composition

    mp = actions.stack_merge_point(tool=composition.stack())
    if args.as_json:
        print(json.dumps({"merge_point": mp}))
    else:
        print(mp if mp is not None else "none")
    return 0


def _cmd_stack_submit(args: argparse.Namespace) -> int:
    from tau import composition

    return actions.stack_submit(
        NewPR(
            title=str(args.title),
            body=str(args.body),
            base=str(args.base),
            draft=bool(args.draft),
        ),
        branch=args.branch,
        allow_parallel_reason=args.allow_parallel_reason,
        tool=composition.stack(),
    )


def _cmd_stack_check(args: argparse.Namespace) -> int:
    from tau import composition

    report = actions.stack_check(
        default_base=str(args.default_base),
        require_graphite=bool(args.require_graphite),
        tool=composition.stack(),
    )
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
    else:
        status = "OK" if report.ok else "FAILED"
        print(
            f"stack verify: {status} "
            f"(checked_prs={report.checked_prs}, violations={len(report.violations)}, "
            f"graphite_checked={report.graphite_checked})"
        )
        for v in report.violations:
            loc = f"PR #{v.pr_number}" if v.pr_number is not None else v.branch or "stack"
            print(f"  [{v.code}] {loc}: {v.message}")
    return 0 if report.ok else 1


def _cmd_stack(args: argparse.Namespace) -> int:
    from tau import composition

    action = str(args.stack_action).replace("-", "_")
    try:
        tool = composition.stack()
        handlers: dict[str, Callable[[argparse.Namespace], int]] = {
            "status": _cmd_stack_status,
            "onto": lambda a: _emit_stack_plan(
                actions.stack_onto(
                    str(a.target_base), branch=a.branch, apply=bool(a.apply), tool=tool
                ),
                as_json=bool(a.as_json),
            ),
            "after_merge": lambda a: _emit_stack_plan(
                actions.stack_after_merge(str(a.merged_branch), apply=bool(a.apply), tool=tool),
                as_json=bool(a.as_json),
            ),
            "merge_point": _cmd_stack_merge_point,
            "link": lambda a: _emit_stack_plan(
                actions.stack_link(str(a.branch), str(a.parent), tool=tool),
                as_json=bool(a.as_json),
            ),
            "submit": _cmd_stack_submit,
            "check": _cmd_stack_check,
        }
        return handlers[action](args)
    except (StackError, DraftRequiredError, RuntimeError, ValueError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _cmd_pr_create(args: argparse.Namespace) -> int:
    from tau import composition

    try:
        return actions.pr_create(
            NewPR(
                title=str(args.title),
                body=str(args.body),
                base=str(args.base),
                draft=bool(args.draft),
            ),
            cap=composition.pr_wip_cap(),
            allow_parallel_reason=args.allow_parallel_reason,
            pulls=composition.pulls(repo=args.repo),
            creator=composition.pr_creator(repo=args.repo),
        )
    except (WipCapError, SingleStackViolation, DraftRequiredError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _cmd_pr_review(args: argparse.Namespace) -> int:
    from tau import composition

    body = (
        args.body_file.read_text(encoding="utf-8") if args.body_file is not None else str(args.body)
    )
    authority_mode = (
        str(args.authority_mode)
        if args.authority_mode is not None
        else composition.pr_authority_mode()
    )
    repo_slug = str(args.repo)
    return actions.pr_review_create(
        repo=repo_slug,
        pr_number=int(args.pr_number),
        commit_id=str(args.commit_id),
        event=str(args.event),
        body=body,
        as_check_run=bool(args.check_run),
        authority_mode=authority_mode,
        system_model=composition.system_model(),
        ports=composition.pr_review_ports(repo=repo_slug),
    )


def _cmd_pr_check_fix_claim(args: argparse.Namespace) -> int:
    if not args.fix_claim_file.is_file():
        print(f"error: --fix-claim-file not found: {args.fix_claim_file}", file=sys.stderr)
        return 2
    if not args.commit:
        print("error: --commit is required with --fix-claim-file", file=sys.stderr)
        return 2
    claim_text = args.fix_claim_file.read_text(encoding="utf-8")
    return actions.pr_check(fix_claim=claim_text, commit=str(args.commit))


def _cmd_pr_check_stack_membership(args: argparse.Namespace) -> int:
    pr_number = int(args.pr_number) if args.pr_number is not None else None
    base_branch = str(args.base_branch) if args.base_branch is not None else None
    default_branch = str(args.default_branch)
    effective_base = (base_branch or "").strip()
    effective_default = default_branch.strip() or "main"
    if pr_number is None and (not effective_base or effective_base != effective_default):
        print(
            "error: PR_NUMBER is required with --stack-membership for non-default base branches",
            file=sys.stderr,
        )
        return 2
    return actions.pr_check(
        pr_number,
        stack_membership=True,
        base_branch=base_branch,
        default_branch=default_branch,
        repo=args.repo,
    )


def _resolve_body_profile(args: argparse.Namespace | None = None) -> str:
    from tau import composition

    override = getattr(args, "body_profile", None) if args is not None else None
    return str(override) if override is not None else composition.pr_body_profile()


def _cmd_pr_check_packet(args: argparse.Namespace) -> int:
    if args.pr_number is None or args.body is not None or args.body_file is not None:
        print("error: --packet requires PR_NUMBER without --body or --body-file", file=sys.stderr)
        return 2
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return actions.pr_check(args.pr_number, packet=True, repo=args.repo, body_profile=body_profile)


def _cmd_pr_check_body(args: argparse.Namespace) -> int:
    sources = sum(1 for item in (args.pr_number, args.body, args.body_file) if item is not None)
    if sources != 1:
        print(
            "error: pass exactly one of PR_NUMBER, --body, --body-file, or --fix-claim-file",
            file=sys.stderr,
        )
        return 2
    if args.body_file is not None and not args.body_file.is_file():
        print(f"error: --body-file not found: {args.body_file}", file=sys.stderr)
        return 2
    body = (
        args.body_file.read_text(encoding="utf-8")
        if args.body_file is not None
        else str(args.body)
        if args.body is not None
        else None
    )
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    pr_number = int(args.pr_number) if args.pr_number is not None else None
    return actions.pr_check(pr_number, body=body, repo=args.repo, body_profile=body_profile)


def _cmd_pr_check_ready_guard(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.pr_gate import DEFAULT_REVIEW_POLICY_ID

    if args.pr_number is None:
        print("error: PR_NUMBER is required with --ready-guard", file=sys.stderr)
        return 2
    authority_mode = (
        str(args.authority_mode)
        if args.authority_mode is not None
        else composition.pr_authority_mode()
    )
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if authority_mode == "review_quorum":
        try:
            principal_map = composition.pr_principal_map(args.principal_map)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        policy_id = str(args.policy_id) if args.policy_id is not None else DEFAULT_REVIEW_POLICY_ID
        code = actions.pr_check(
            int(args.pr_number),
            ready_guard=True,
            authority_mode=authority_mode,
            body_profile=body_profile,
            repo=args.repo,
            system_model=composition.system_model(),
            policy_id=policy_id,
            principal_map=principal_map,
        )
    else:
        code = actions.pr_check(
            int(args.pr_number),
            ready_guard=True,
            authority_mode=authority_mode,
            body_profile=body_profile,
            repo=args.repo,
            system_model=composition.system_model(),
        )
    return code


def _cmd_pr_check_review_policy(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.pr_gate import DEFAULT_REVIEW_POLICY_ID

    if args.pr_number is None:
        print("error: PR_NUMBER is required with --review-policy", file=sys.stderr)
        return 2
    try:
        principal_map = composition.pr_principal_map(args.principal_map)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    policy_id = str(args.policy_id) if args.policy_id is not None else DEFAULT_REVIEW_POLICY_ID
    transition = str(args.transition) if args.transition is not None else "ready_to_merge"
    checks_port = None
    token_provider = None
    if args.post_check:
        review_ports = composition.pr_review_ports(repo=args.repo)
        checks_port = review_ports.checks
        token_provider = review_ports.token
    return actions.pr_check(
        int(args.pr_number),
        review_policy=True,
        policy_id=policy_id,
        transition=transition,
        post_check=bool(args.post_check),
        principal_map=principal_map,
        body_profile=body_profile,
        as_json=bool(args.as_json),
        repo=args.repo,
        system_model=composition.system_model(),
        checks=checks_port,
        token=token_provider,
    )


def _cmd_pr_check_attack_lenses(args: argparse.Namespace) -> int:
    from tau import composition

    pr_number = int(args.pr_number) if args.pr_number is not None else None
    paths = tuple(str(p) for p in args.paths) if args.paths else None
    if pr_number is None and paths is None:
        print("error: pass either PR_NUMBER or --paths with --attack-lenses", file=sys.stderr)
        return 2
    if pr_number is not None and paths is not None:
        print(
            "error: pass either PR_NUMBER or --paths with --attack-lenses, not both",
            file=sys.stderr,
        )
        return 2
    if args.boundary is not None and args.author_harness is None:
        print("error: --author-harness is required with --boundary", file=sys.stderr)
        return 2
    return actions.pr_check(
        pr_number,
        attack_lenses=True,
        paths=paths,
        as_json=bool(args.as_json),
        author_harness=args.author_harness,
        boundary=args.boundary,
        repo=args.repo,
        system_model=composition.system_model(),
    )


def _cmd_pr_check_readiness_table(args: argparse.Namespace) -> int:
    pr_number = int(args.pr_number) if args.pr_number is not None else None
    if pr_number is not None:
        author = None
    elif args.author is None:
        author = "@me"
    else:
        author = str(args.author) or None
    return actions.pr_check(
        pr_number,
        readiness_table=True,
        author=author,
        as_json=bool(args.as_json),
        default_branch=str(args.default_branch),
        repo=args.repo,
    )


def _pr_check_readiness_flag_error(args: argparse.Namespace) -> str | None:
    if args.author is not None and not args.readiness_table:
        return "--author requires --readiness-table"
    if args.readiness_table and args.author is not None and args.pr_number is not None:
        return "--author cannot be used with PR_NUMBER"
    if args.readiness_table and any(
        (
            args.body is not None,
            args.body_file is not None,
            args.commit is not None,
            args.authority_mode is not None,
            args.base_branch is not None,
        )
    ):
        return (
            "--readiness-table cannot be combined with --body, --body-file, "
            "--commit, --authority-mode, or --base-branch"
        )
    return None


def _pr_check_scorecard_flag_error(args: argparse.Namespace) -> str | None:
    if args.scorecard_file is not None and not args.decision_scorecard:
        return "--scorecard-file requires --decision-scorecard"
    if args.decision_scorecard and args.scorecard_file is None:
        return "--scorecard-file is required with --decision-scorecard"
    if args.decision_scorecard and any(
        (
            args.pr_number is not None,
            args.body is not None,
            args.body_file is not None,
            args.commit is not None,
            args.authority_mode is not None,
            args.base_branch is not None,
        )
    ):
        return (
            "--decision-scorecard cannot be combined with PR_NUMBER, --body, --body-file, "
            "--commit, --authority-mode, or --base-branch"
        )
    return None


def _cmd_pr_check_decision_scorecard(args: argparse.Namespace) -> int:
    paths = tuple(str(p) for p in args.paths) if args.paths else None
    return actions.pr_check(
        decision_scorecard=True,
        scorecard_file=args.scorecard_file,
        paths=paths,
        as_json=bool(args.as_json),
    )


def _pr_check_review_policy_flag_error(args: argparse.Namespace) -> str | None:
    err: str | None = None
    if args.post_check and not args.review_policy:
        err = "--post-check requires --review-policy"
    elif args.transition is not None and not args.review_policy:
        err = "--transition requires --review-policy"
    elif args.policy_id is not None and not (args.review_policy or args.ready_guard):
        err = "--policy-id requires --review-policy or --ready-guard"
    elif args.principal_map is not None and not (args.review_policy or args.ready_guard):
        err = "--principal-map requires --review-policy or --ready-guard"
    return err


def _pr_check_mode_error(args: argparse.Namespace) -> str | None:
    active_modes = sum(
        1
        for active in (
            args.fix_claim_file is not None,
            args.stack_membership,
            args.ready_guard,
            args.packet,
            args.attack_lenses,
            args.readiness_table,
            args.decision_scorecard,
            args.review_policy,
        )
        if active
    )
    err: str | None = None
    if active_modes > 1:
        err = (
            "pass at most one mode flag among --fix-claim-file, --stack-membership, "
            "--ready-guard, --packet, --attack-lenses, --readiness-table, --decision-scorecard, "
            "and --review-policy"
        )
    elif args.paths is not None and not (args.attack_lenses or args.decision_scorecard):
        err = "--paths options require --attack-lenses or --decision-scorecard"
    elif not args.attack_lenses and (args.author_harness is not None or args.boundary is not None):
        err = "--author-harness and --boundary require --attack-lenses"
    elif args.as_json and not (
        args.attack_lenses or args.readiness_table or args.decision_scorecard or args.review_policy
    ):
        err = (
            "--json options require --attack-lenses, --readiness-table, "
            "--decision-scorecard, or --review-policy"
        )
    else:
        err = (
            _pr_check_readiness_flag_error(args)
            or _pr_check_scorecard_flag_error(args)
            or _pr_check_review_policy_flag_error(args)
        )
    return err


def _cmd_pr_check(args: argparse.Namespace) -> int:
    if (mode_err := _pr_check_mode_error(args)) is not None:
        print(f"error: {mode_err}", file=sys.stderr)
        return 2
    mode_handlers: tuple[tuple[bool, Callable[[argparse.Namespace], int]], ...] = (
        (args.fix_claim_file is not None, _cmd_pr_check_fix_claim),
        (bool(args.stack_membership), _cmd_pr_check_stack_membership),
        (bool(args.ready_guard), _cmd_pr_check_ready_guard),
        (bool(args.packet), _cmd_pr_check_packet),
        (bool(args.attack_lenses), _cmd_pr_check_attack_lenses),
        (bool(args.readiness_table), _cmd_pr_check_readiness_table),
        (bool(args.decision_scorecard), _cmd_pr_check_decision_scorecard),
        (bool(args.review_policy), _cmd_pr_check_review_policy),
    )
    for active, handler in mode_handlers:
        if active:
            return handler(args)
    return _cmd_pr_check_body(args)


def _cmd_pr_ready(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.pr_gate import DEFAULT_REVIEW_POLICY_ID

    mode = composition.pr_authority_mode()
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    gh_port = composition.pr_forge(repo=args.repo, authority_mode=mode)
    checker = composition.auto_merge_checker() if args.arm_auto_merge else None
    if mode == "review_quorum":
        try:
            principal_map = composition.pr_principal_map(args.principal_map)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        policy_id = str(args.policy_id) if args.policy_id is not None else DEFAULT_REVIEW_POLICY_ID
        return actions.pr_ready(
            int(args.pr_number),
            gh=gh_port,
            repo=args.repo,
            request_reviewer=args.request_reviewer,
            arm_auto_merge=bool(args.arm_auto_merge),
            principal=composition.pr_integrator_principal(),
            auto_merge_checker=checker,
            authority_mode=mode,
            body_profile=body_profile,
            system_model=composition.system_model(),
            policy_id=policy_id,
            principal_map=principal_map,
        )
    return actions.pr_ready(
        int(args.pr_number),
        gh=gh_port,
        repo=args.repo,
        request_reviewer=args.request_reviewer,
        arm_auto_merge=bool(args.arm_auto_merge),
        principal=composition.pr_integrator_principal(),
        auto_merge_checker=checker,
        authority_mode=mode,
        body_profile=body_profile,
        system_model=composition.system_model(),
    )


def _cmd_pr_merge(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.pr_gate import DEFAULT_REVIEW_POLICY_ID

    mode = composition.pr_authority_mode()
    try:
        body_profile = _resolve_body_profile(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    forge = composition.pr_forge(repo=args.repo, authority_mode=mode)
    if mode == "review_quorum":
        try:
            principal_map = composition.pr_principal_map(args.principal_map)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        policy_id = str(args.policy_id) if args.policy_id is not None else DEFAULT_REVIEW_POLICY_ID
        return actions.pr_merge(
            int(args.pr_number),
            gh=forge,
            repo=args.repo,
            authority_mode=mode,
            body_profile=body_profile,
            system_model=composition.system_model(),
            policy_id=policy_id,
            principal_map=principal_map,
        )
    return actions.pr_merge(
        int(args.pr_number),
        gh=forge,
        repo=args.repo,
        authority_mode=mode,
        body_profile=body_profile,
        system_model=composition.system_model(),
    )


def _cmd_pr_watch(args: argparse.Namespace) -> int:
    from tau import composition
    from tau.domain.pr_gate import DEFAULT_REVIEW_POLICY_ID

    try:
        stream_fn = composition.github_event_stream()
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    check_fn: Callable[[int], int] | None = None
    if args.post_check:
        try:
            principal_map = composition.pr_principal_map(args.principal_map)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        try:
            body_profile = composition.pr_body_profile()
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        policy_id = str(args.policy) if args.policy is not None else DEFAULT_REVIEW_POLICY_ID
        repo_slug = str(args.repo)
        as_json = bool(args.as_json)

        def _check_pr(pr_num: int) -> int:
            review_ports = composition.pr_review_ports(repo=repo_slug)
            with contextlib.redirect_stdout(sys.stderr) if as_json else contextlib.nullcontext():
                return actions.pr_check(
                    pr_num,
                    review_policy=True,
                    policy_id=policy_id,
                    transition="ready_to_merge",
                    post_check=True,
                    principal_map=principal_map,
                    body_profile=body_profile,
                    as_json=as_json,
                    repo=repo_slug,
                    system_model=composition.system_model(),
                    checks=review_ports.checks,
                    token=review_ports.token,
                )

        check_fn = _check_pr

    return actions.pr_watch(
        repo=str(args.repo),
        pr_number=args.pr_number,
        wakes=args.wakes,
        since_seq=args.since_seq,
        timeout_ms=int(args.timeout_ms),
        max_events=args.max_events,
        once=bool(args.once),
        post_check=bool(args.post_check),
        as_json=bool(args.as_json),
        stream_fn=stream_fn,
        check_fn=check_fn,
    )


def _cmd_pr(args: argparse.Namespace) -> int:
    from tau import composition

    handlers: dict[str, Callable[[argparse.Namespace], int]] = {
        "check": _cmd_pr_check,
        "merge": _cmd_pr_merge,
        "ready": _cmd_pr_ready,
        "sync": lambda a: actions.pr_sync(
            int(a.pr_number), authority_mode=composition.pr_authority_mode()
        ),
        "context": _cmd_pr_context,
        "create": _cmd_pr_create,
        "wip": _cmd_pr_wip,
        "bookkeeping": _cmd_bookkeeping,
        "review": _cmd_pr_review,
        "watch": _cmd_pr_watch,
    }
    try:
        return handlers[str(args.pr_action)](args)
    except (RuntimeError, ValueError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1


def _usage_fields(reading: Reading) -> dict[str, object]:
    return {
        "window": reading.window,
        "observed_at": reading.observed_at.isoformat(),
        "resets_at": reading.resets_at.isoformat(),
        "used_percent": reading.used_percent,
    }


def _print_usage_text(report: dict[Harness, list[dict[str, object]]]) -> None:
    for harness, readings in report.items():
        if not readings:
            print(f"{harness}: unavailable")
            continue
        for item in readings:
            parts = [f"{harness} {item['window']}: {item['used_percent']}%"]
            burn = item.get("burn_percent_per_hour")
            projected = item.get("projected_percent_at_reset")
            exhaustion = item.get("hours_to_exhaustion")
            if isinstance(burn, (int, float)):
                parts.append(f"burn {burn:.1f}%/h")
            if isinstance(projected, (int, float)):
                parts.append(f"projected {projected:.1f}%")
            if isinstance(exhaustion, (int, float)):
                parts.append(f"exhaustion {exhaustion:.2f}h")
            print(", ".join(parts))


def _cmd_usage(args: argparse.Namespace) -> int:
    as_of = datetime.now(tz=UTC)
    report: dict[Harness, list[dict[str, object]]] = {harness: [] for harness in Harness}
    if args.usage_action == "project":
        for item in actions.usage_project(as_of):
            report[item.reading.harness].append(
                {
                    **_usage_fields(item.reading),
                    "burn_percent_per_hour": item.burn_percent_per_hour,
                    "projected_percent_at_reset": item.projected_percent_at_reset,
                    "hours_to_exhaustion": item.hours_to_exhaustion,
                }
            )
    else:
        read = actions.usage_sample if args.usage_action == "sample" else actions.usage_status
        for reading in read(as_of):
            report[reading.harness].append(_usage_fields(reading))
    if args.as_json:
        print(
            json.dumps(
                {harness: readings or "unavailable" for harness, readings in report.items()},
                indent=2,
            )
        )
    else:
        _print_usage_text(report)
    return 0


def _add_spine_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="spine_action", required=True)
    check = sub.add_parser(
        "check",
        help="Verify Stage 1/3 substance (sourced requirements, precedent, real-system scenarios)",
    )
    check.add_argument("--spec", type=Path, required=True, help="Path to spec markdown file")
    check.add_argument("--feature", type=Path, required=True, help="Path to Gherkin .feature file")
    check.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")


def _cmd_spine(args: argparse.Namespace) -> int:
    if args.spine_action == "check":
        if not args.spec.is_file():
            print(f"error: --spec not found: {args.spec}", file=sys.stderr)
            return 2
        if not args.feature.is_file():
            print(f"error: --feature not found: {args.feature}", file=sys.stderr)
            return 2
        result = actions.spine_check(
            args.spec.read_text(encoding="utf-8"),
            args.feature.read_text(encoding="utf-8"),
        )
        if args.as_json:
            print(json.dumps(asdict(result), indent=2))
        else:
            print(result.format_report())
        return 0 if result.ok else 1
    return 2


def _parse_file_change(spec: str) -> PrFileChange:
    file_spec_parts = 3
    parts = spec.rsplit(":", 2)
    if len(parts) != file_spec_parts:
        raise ValueError(f"Expected --file in 'path:additions:deletions' form, got {spec!r}")
    path, additions_raw, deletions_raw = parts
    return PrFileChange(path=path, additions=int(additions_raw), deletions=int(deletions_raw))


def _add_assurance_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="assurance_action", required=True)
    explain = sub.add_parser(
        "explain",
        help="Explain the TEP-12 v0 K_3 assurance verdict and audit roll for a PR",
    )
    explain.add_argument(
        "--pr", dest="pr_id", required=True, help="PR identifier (e.g. e0da/tau#1)"
    )
    explain.add_argument(
        "--file",
        dest="files",
        action="append",
        default=[],
        help="Changed file in 'path:additions:deletions' form (repeatable)",
    )
    explain.add_argument(
        "--base",
        default=None,
        help="Git base ref for live 'git diff --numstat <base>..<head>'",
    )
    explain.add_argument(
        "--head",
        default="HEAD",
        help="Git head ref when --base is provided (default: HEAD)",
    )
    explain.add_argument(
        "--config-hash",
        default=None,
        help="Pre-registered config SHA-256 hash (defaults to hash of current flags)",
    )
    explain.add_argument(
        "--audit-pass-rate",
        type=float,
        default=0.10,
        help="Deterministic audit sampling rate for pass verdicts (default: 0.10)",
    )
    explain.add_argument(
        "--mode",
        choices=("advisory", "enforcing"),
        default="advisory",
        help="Assurance operating mode (default: advisory)",
    )
    explain.add_argument(
        "--n-min-positive-prs",
        type=int,
        default=25,
        help="Minimum positive PR floor for graduation (default: 25, min: 9)",
    )
    explain.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")

    status = sub.add_parser(
        "status",
        help="Report calibration metrics and graduation status from the assurance ledger",
    )
    status.add_argument(
        "--ledger",
        type=Path,
        default=None,
        help="Path to assurance JSONL ledger (default: ~/.local/state/tau/assurance_ledger.jsonl)",
    )
    status.add_argument(
        "--config-hash",
        default="",
        help="Pre-registered config SHA-256 hash for graduation evaluation",
    )
    status.add_argument(
        "--out-of-time-verified",
        action="store_true",
        default=False,
        help="Mark out-of-time holdout verification as completed",
    )
    status.add_argument(
        "--min-positive-samples",
        type=int,
        default=25,
        help="Minimum positive sample floor for graduation (default: 25, min: 9)",
    )
    status.add_argument(
        "--max-false-negative-rate",
        type=float,
        default=0.10,
        help="Maximum allowed false negative rate (default: 0.10)",
    )
    status.add_argument(
        "--max-abstain-rate",
        type=float,
        default=0.20,
        help="Maximum allowed abstain rate (default: 0.20)",
    )
    status.add_argument(
        "--min-precision",
        type=float,
        default=0.50,
        help="Minimum required precision (default: 0.50)",
    )
    status.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON")


def _cmd_assurance_status(args: argparse.Namespace) -> int:
    try:
        report = actions.assurance_status(
            ledger=assurance_ledger(args.ledger),
            config_hash=str(args.config_hash),
            out_of_time_verified=bool(args.out_of_time_verified),
            min_positive_samples=int(args.min_positive_samples),
            max_false_negative_rate=float(args.max_false_negative_rate),
            max_abstain_rate=float(args.max_abstain_rate),
            min_precision=float(args.min_precision),
        )
    except (AssuranceLedgerError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
    else:
        metrics = report.metrics
        decision = report.decision
        kinds = ", ".join(report.truth_label_kinds) or "none"
        reasons = ", ".join(decision.blocking_reasons) or "none"
        print(f"mode={decision.recommended_mode.value} graduated={str(decision.graduated).lower()}")
        print(
            f"truth_labels={report.truth_label_count} "
            f"(raw={report.raw_truth_label_count}, "
            f"duplicates={report.duplicate_truth_label_count}, kinds={kinds})"
        )
        print(
            f"evaluations={report.evaluation_count} "
            f"positives={metrics.positive_count} "
            f"fnr={metrics.false_negative_rate:.4f} "
            f"abstain_rate={metrics.abstain_rate:.4f} "
            f"precision={metrics.precision:.4f} "
            f"recall={metrics.recall:.4f}"
        )
        print(f"blocking_reasons={reasons}")
    return 0


def _cmd_assurance(args: argparse.Namespace) -> int:
    if args.assurance_action == "explain":
        try:
            files = tuple(_parse_file_change(spec) for spec in args.files)
            result = actions.assurance_explain(
                str(args.pr_id),
                files,
                base=args.base,
                head=str(args.head),
                config_hash=args.config_hash,
                audit_pass_rate=float(args.audit_pass_rate),
                mode=str(args.mode),
                n_min_positive_prs=int(args.n_min_positive_prs),
            )
        except ValueError as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        if args.as_json:
            print(json.dumps(asdict(result), indent=2))
        else:
            print(result.review_brief)
            print(f"n_min_positive_prs: {result.n_min_positive_prs} (default: 25)")
        return 1 if result.verdict == "fail" and result.mode == "enforcing" else 0
    if args.assurance_action == "status":
        return _cmd_assurance_status(args)
    return 2


def _add_model_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="model_cmd", required=True)
    for verb, help_text in (
        ("check", "Validate the system model and report Reflexion drift"),
        ("drift", "Compute Reflexion convergences, divergences, absences, and claim audits"),
        ("status", "Summarize spine entity counts, drift, and open defeaters"),
    ):
        p = sub.add_parser(verb, help=help_text)
        p.add_argument("--json", action="store_true", help="Emit JSON output")
    get_p = sub.add_parser(
        "get", help="Query a spine element, path binding, store owner, or impact"
    )
    get_p.add_argument("element_id", nargs="?", default=None, help="Spine element ID to view")
    get_p.add_argument("--where", default=None, help="Find spine elements bound to a repo path")
    get_p.add_argument(
        "--owner", default=None, help="Look up owner_process and hosted_by for a store"
    )
    get_p.add_argument(
        "--impact", default=None, help="Show downstream stores, claims, and processes"
    )
    get_p.add_argument(
        "--slice",
        dest="slice_target",
        default=None,
        help="Return a compact token-budgeted neighborhood slice for a file path or spine ID",
    )
    get_p.add_argument(
        "--trace",
        dest="trace_target",
        default=None,
        help="Return Blast-Radius & Blind-Spots trace for a repo path or spine ID",
    )
    get_p.add_argument(
        "--budget",
        type=int,
        default=2000,
        help="Maximum estimated token budget for --slice output",
    )
    get_p.add_argument("--depth", type=int, default=1, help="Neighborhood depth for element view")
    get_p.add_argument("--json", action="store_true", help="Emit JSON output")
    list_p = sub.add_parser("list", help="List spine elements, assumptions, or GSN claims")
    list_p.add_argument("--assumptions", action="store_true", help="List explicit assumptions")
    list_p.add_argument("--claims", action="store_true", help="List audited GSN claims")
    list_p.add_argument("--json", action="store_true", help="Emit JSON output")
    explain_p = sub.add_parser(
        "explain",
        help="Show Blast-Radius & Blind-Spots trace for a repo path or spine ID",
    )
    explain_p.add_argument("target", help="Repository path or spine element ID to trace")
    explain_p.add_argument("--json", action="store_true", help="Emit JSON output")


def _print_model_trace(report: TraceReport, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(asdict(report), indent=2))
        return
    print(f"Target: {report.target}")
    print(f"Blind Spots ({len(report.blind_spots)}):")
    if report.blind_spots:
        for spot in report.blind_spots:
            print(f"  - {spot}")
    else:
        print("  none")
    print("Blast Radius:")
    for label, items in (
        ("behaviors", report.behaviors),
        ("processes", report.processes),
        ("stores", report.stores),
        ("surfaces", report.surfaces),
        ("claims", report.claims),
    ):
        joined = ", ".join(items) if items else "none"
        print(f"  {label}: {joined}")


def _cmd_model_check_or_drift(args: argparse.Namespace, *, port: SystemModelPort, sub: str) -> int:
    report = (actions.model_check if sub == "check" else actions.model_drift)(system_model=port)
    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(
            f"convergences={len(report.convergences)} "
            f"divergences={len(report.divergences)} "
            f"absences={len(report.absences)} "
            f"open_defeaters={report.open_defeater_count}"
        )
        for finding in (*report.divergences, *report.absences):
            print(f"[{finding.kind}] {finding.category} {finding.subject_id}: {finding.message}")
    return 1 if sub == "check" and report.drift_count > 0 else 0


def _cmd_model_query(args: argparse.Namespace, *, port: SystemModelPort, sub: str) -> int:
    rc = 2
    if sub == "get":
        try:
            payload = actions.model_get(
                args.element_id,
                where=args.where,
                owner=args.owner,
                impact=args.impact,
                slice_target=args.slice_target,
                trace_target_id=args.trace_target,
                budget=args.budget,
                system_model=port,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(payload, indent=2))
        rc = 0
    elif sub == "list":
        payload = actions.model_list(
            assumptions=args.assumptions,
            claims=args.claims,
            system_model=port,
        )
        print(json.dumps(payload, indent=2))
        rc = 0
    elif sub == "explain":
        report = actions.model_explain(str(args.target), system_model=port)
        _print_model_trace(report, as_json=bool(args.json))
        rc = 0
    return rc


_DEFAULT_ROLLOUT_POLICY = "rollout_policy.default_managed"
_ROLLOUT_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}\Z")


def _add_rollout_release_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--policy",
        default=_DEFAULT_ROLLOUT_POLICY,
        help="Rollout policy ID in schemas/system_model.cue",
    )
    parser.add_argument("--repo", default="e0da/tau", help="GitHub repository slug (owner/name)")
    parser.add_argument("--version", default=None, help="Release tag or SemVer version")
    parser.add_argument(
        "--include-prerelease",
        action="store_true",
        help="Allow prerelease artifacts when resolving from GitHub",
    )
    parser.add_argument(
        "--digest",
        default=None,
        help="Explicit artifact digest (skips GitHub fetch when combined with --version)",
    )
    parser.add_argument(
        "--attested",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="Attestation status when using explicit --version + --digest (default: False)",
    )
    parser.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")


def _add_rollout_parser(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="rollout_cmd", required=True)

    status_p = sub.add_parser("status", help="Show current rollout state for all targets")
    status_p.add_argument("--policy", default=_DEFAULT_ROLLOUT_POLICY)
    status_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")

    plan_p = sub.add_parser("plan", help="Preview staged rollout decisions without mutating state")
    _add_rollout_release_args(plan_p)

    create_p = sub.add_parser("create", help="Seed initial healthy rollout state for a target")
    create_p.add_argument("--policy", default=_DEFAULT_ROLLOUT_POLICY)
    create_p.add_argument(
        "--target", required=True, help="Target ID declared in the rollout policy"
    )
    create_p.add_argument("--version", required=True, help="Initial healthy SemVer version")
    create_p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")

    sync_p = sub.add_parser(
        "sync", help="Reconcile staged fleet rollout with health-gated rollback"
    )
    _add_rollout_release_args(sync_p)
    sync_p.add_argument(
        "--dry-run",
        action="store_true",
        help="Evaluate stages without invoking target executors or mutating store.rollout_state",
    )

    watch_p = sub.add_parser(
        "watch",
        help="Watch release/workflow SSE wake events; exit 0 on event, 3 on timeout (#786)",
    )
    _add_common_watch_args(watch_p)
    watch_p.add_argument("--policy", default=_DEFAULT_ROLLOUT_POLICY)
    watch_p.add_argument(
        "--plan",
        action="store_true",
        default=False,
        help="Invoke rollout planning on matching reconcile_release_rollout events",
    )


def _resolve_rollout_release(args: argparse.Namespace) -> ReleaseArtifact:
    from tau.composition import release_source as build_release_source
    from tau.domain.release_rollout import build_release_artifact

    if args.digest is not None:
        if not args.version:
            raise RolloutError("--digest requires --version")
        digest = str(args.digest)
        if not _ROLLOUT_DIGEST_RE.fullmatch(digest):
            raise RolloutError(
                f"Invalid --digest {digest!r}: expected 'sha256:<64 lowercase hex chars>'"
            )
        return build_release_artifact(
            str(args.version),
            attested=bool(args.attested),
            digest=digest,
        )
    return build_release_source().fetch_release(
        str(args.repo),
        version=str(args.version) if args.version else None,
        include_prerelease=bool(args.include_prerelease),
    )


def _cmd_rollout_watch(args: argparse.Namespace) -> int:
    from tau import composition

    try:
        stream_fn = composition.github_event_stream()
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    plan_fn: Callable[[str], int] | None = None
    if args.plan:
        policy_id = str(args.policy)
        repo_slug = str(args.repo)
        as_json = bool(args.as_json)
        model_port = composition.system_model()
        store = composition.rollout_store()

        def _plan_release(version: str) -> int:
            try:
                release = composition.release_source().fetch_release(repo_slug, version=version)
                with (
                    contextlib.redirect_stdout(sys.stderr) if as_json else contextlib.nullcontext()
                ):
                    return actions.rollout_plan(
                        policy_id,
                        release,
                        system_model=model_port,
                        store=store,
                        as_json=as_json,
                    )
            except (RolloutError, ValueError) as err:
                print(f"error: {err}", file=sys.stderr)
                return 1

        plan_fn = _plan_release

    return actions.rollout_watch(
        repo=str(args.repo),
        wakes=args.wakes,
        since_seq=args.since_seq,
        timeout_ms=int(args.timeout_ms),
        max_events=args.max_events,
        once=bool(args.once),
        plan=bool(args.plan),
        as_json=bool(args.as_json),
        stream_fn=stream_fn,
        plan_fn=plan_fn,
    )


def _cmd_rollout(args: argparse.Namespace) -> int:
    from tau.composition import (
        rollout_executor as build_rollout_executor,
    )
    from tau.composition import (
        rollout_store as build_rollout_store,
    )
    from tau.composition import (
        system_model as build_system_model,
    )

    sub = str(args.rollout_cmd)
    if sub == "watch":
        return _cmd_rollout_watch(args)
    model_port = build_system_model()
    store = build_rollout_store()
    if sub in ("status", "create"):
        return (
            actions.rollout_status(
                str(args.policy),
                system_model=model_port,
                store=store,
                as_json=bool(args.as_json),
            )
            if sub == "status"
            else actions.rollout_create(
                str(args.policy),
                str(args.target),
                str(args.version),
                system_model=model_port,
                store=store,
                as_json=bool(args.as_json),
            )
        )
    try:
        release = _resolve_rollout_release(args)
    except (RolloutError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if sub == "plan":
        rc = actions.rollout_plan(
            str(args.policy),
            release,
            system_model=model_port,
            store=store,
            as_json=bool(args.as_json),
        )
    else:
        rc = actions.rollout_sync(
            str(args.policy),
            release,
            system_model=model_port,
            store=store,
            executor=build_rollout_executor(dry_run=bool(args.dry_run)),
            dry_run=bool(args.dry_run),
            as_json=bool(args.as_json),
        )
    return rc


def _cmd_model(args: argparse.Namespace) -> int:
    from tau.composition import system_model as build_system_model

    port = build_system_model()
    sub = str(args.model_cmd)
    if sub in ("check", "drift"):
        return _cmd_model_check_or_drift(args, port=port, sub=sub)
    if sub == "status":
        summary = actions.model_status(system_model=port)
        print(
            json.dumps(summary, indent=2)
            if args.json
            else (
                f"processes={summary['processes']} stores={summary['stores']} "
                f"claims={summary['claims']} drift={summary['drift_count']} "
                f"open_defeaters={summary['open_defeater_count']}"
            )
        )
        return 0
    return _cmd_model_query(args, port=port, sub=sub)


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if (command := _COMMANDS.get(str(args.command))) is not None:
        raise SystemExit(command(args))
    if args.command == "ci":
        raise SystemExit(_cmd_ci(args))
    if args.command == "usage":
        raise SystemExit(_cmd_usage(args))
    if args.command == "pr":
        raise SystemExit(_cmd_pr(args))
    if args.command == "stack":
        raise SystemExit(_cmd_stack(args))
    if args.command in (
        "mail",
        "bus",
        "repo",
        "overlay",
        "maturity",
        "host",
        "spine",
        "assurance",
        "model",
        "rollout",
    ):
        handlers = {
            "mail": _cmd_mail,
            "bus": _cmd_bus,
            "repo": _cmd_repo,
            "overlay": _cmd_overlay,
            "maturity": _cmd_maturity,
            "host": _cmd_host,
            "spine": _cmd_spine,
            "assurance": _cmd_assurance,
            "model": _cmd_model,
            "rollout": _cmd_rollout,
        }
        raise SystemExit(handlers[args.command](args))
    if args.command == "release":
        raise SystemExit(_cmd_release(actions.repo_get(), args))


if __name__ == "__main__":
    main()
