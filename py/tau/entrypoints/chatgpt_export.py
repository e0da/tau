"""Declarative CLI entrypoint for chatgpt-export."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from tau import __version__
from tau.app.chatgpt import auth, conversation
from tau.compose import bundle_store, chatgpt_client
from tau.contracts.chatgpt import (
    AmbiguousMatchError,
    AuthRequiredError,
    ConversationSummary,
    ExportRequest,
    ExportResult,
    SessionConfig,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_AMBIGUOUS = 2
EXIT_AUTH_REQUIRED = 3


def _add_browser_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cdp-url", default=None, help="Attach to existing Chrome CDP URL")
    parser.add_argument("--chrome-path", default=None, help="Path to system Chrome/Chromium binary")
    parser.add_argument("--profile-dir", default=None, help="Persistent Chrome profile directory")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON/JSONL output")
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Fail fast instead of pausing for sign-in or interactive selection",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chatgpt-export",
        description="Loss-aware standalone ChatGPT conversation exporter over CDP",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    _add_browser_args(sub.add_parser("login", help="Open Chrome profile and sign in to ChatGPT"))

    list_p = sub.add_parser("list", help="List ChatGPT conversations")
    _add_browser_args(list_p)
    list_p.add_argument("--archived", action="store_true", help="Include archived conversations")
    list_p.add_argument("--search", default=None, help="Filter titles by case-insensitive query")
    list_p.add_argument("--limit", type=int, default=50, help="Page size per API request")

    exp_p = sub.add_parser("export", help="Export one or more ChatGPT conversations")
    _add_browser_args(exp_p)
    exp_p.add_argument("targets", nargs="*", help="Conversation URLs or IDs to export")
    exp_p.add_argument("--search", default=None, help="Search conversation title to export")
    exp_p.add_argument("--archived", action="store_true", help="Include archived chats in search")
    exp_p.add_argument("--out", default=None, help="Output root directory")
    exp_p.add_argument("--force", action="store_true", help="Overwrite existing bundle directory")

    bundle_p = sub.add_parser("bundle", help="Offline re-bundle a saved capture.json")
    bundle_p.add_argument("capture_json", help="Path to saved capture.json")
    bundle_p.add_argument("--out", default=None, help="Output root directory")
    bundle_p.add_argument(
        "--force", action="store_true", help="Overwrite existing bundle directory"
    )
    bundle_p.add_argument("--json", action="store_true", help="Emit structured JSON output")
    return parser


def _session_from_args(args: argparse.Namespace) -> SessionConfig:
    profile = Path(args.profile_dir).expanduser() if args.profile_dir else None
    interactive = (not bool(args.non_interactive)) and sys.stdin.isatty()
    return SessionConfig(
        cdp_url=args.cdp_url,
        chrome_path=args.chrome_path,
        profile_dir=profile,
        interactive=interactive,
    )


def _prompt_select(matches: tuple[ConversationSummary, ...]) -> list[str]:
    for idx, item in enumerate(matches, start=1):
        arch = " [archived]" if item.is_archived else ""
        print(f"{idx}. {item.title}{arch} ({item.id})", file=sys.stderr)
    choice = input("Select number to export (or 'all'): ").strip().lower()
    if choice == "all":
        return [item.id for item in matches]
    selected = int(choice)
    if selected < 1 or selected > len(matches):
        raise ValueError(f"Selection out of range: {selected}")
    return [matches[selected - 1].id]


def _render_result(result: ExportResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_dict()))
        return
    m = result.manifest
    print(
        f"Exported {result.bundle_path} "
        f"({m.active_branch_messages} messages, "
        f"status={m.completeness_status}, "
        f"resources={m.resource_coverage})"
    )


def _render_conversations(items: tuple[ConversationSummary, ...], *, as_json: bool) -> None:
    for item in items:
        if as_json:
            print(json.dumps(item.to_dict()))
        else:
            arch = " [archived]" if item.is_archived else ""
            print(f"{item.id}\t{item.title}{arch}")


def _dispatch(args: argparse.Namespace) -> int:
    store = bundle_store()
    if args.command == "bundle":
        out_dir = Path(args.out) if args.out else None
        result = conversation.bundle(
            Path(args.capture_json), store=store, out_dir=out_dir, force=bool(args.force)
        )
        _render_result(result, as_json=bool(args.json))
        return EXIT_OK

    client = chatgpt_client()
    session = _session_from_args(args)
    if args.command == "login":
        auth.login(session, client=client)
        out = json.dumps({"authenticated": True}) if args.json else "Authenticated to ChatGPT."
        print(out)
        return EXIT_OK
    if args.command == "list":
        items = conversation.list(
            session,
            client=client,
            archived=bool(args.archived),
            query=args.search,
            limit=int(args.limit),
        )
        _render_conversations(items, as_json=bool(args.json))
        return EXIT_OK

    request = ExportRequest(
        targets=tuple(args.targets),
        out_dir=Path(args.out) if args.out else None,
        force=bool(args.force),
        query=args.search,
        archived=bool(args.archived),
    )
    results = conversation.export(
        request,
        client=client,
        store=store,
        session=session,
        selector=_prompt_select if session.interactive else None,
    )
    for result in results:
        _render_result(result, as_json=bool(args.json))
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _dispatch(args)
    except AuthRequiredError as exc:
        print(f"AUTH ERROR: {exc}", file=sys.stderr)
        return EXIT_AUTH_REQUIRED
    except LookupError as exc:
        if isinstance(exc, AmbiguousMatchError):
            for idx, item in enumerate(exc.matches, start=1):
                arch = " [archived]" if item.is_archived else ""
                print(f"{idx}. {item.title}{arch} ({item.id})", file=sys.stderr)
        print(f"SELECTION ERROR: {exc}", file=sys.stderr)
        return EXIT_AMBIGUOUS
    except (ValueError, FileExistsError, FileNotFoundError, RuntimeError, TimeoutError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
