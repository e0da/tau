"""CLI control surface for chatgpt-export."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx
from websockets.exceptions import WebSocketException

from chatgpt_export import __version__
from chatgpt_export.adapters.browser import BrowserSession, default_output_dir
from chatgpt_export.adapters.bundler import bundle_from_capture_file, write_bundle_atomic
from chatgpt_export.adapters.cdp import CdpClient, resolve_page_ws_url
from chatgpt_export.adapters.chatgpt_client import (
    AuthRequiredError,
    PageEvaluator,
    download_resources,
    ensure_authenticated,
    fetch_conversation,
    list_conversations,
)
from chatgpt_export.contracts.models import ConversationSummary, ResourceRecord, ResourceRef
from chatgpt_export.domain.identifiers import parse_conversation_id

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_AMBIGUOUS = 2
EXIT_AUTH_REQUIRED = 3


def _add_browser_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cdp-url", default=None, help="Attach to existing Chrome CDP URL")
    parser.add_argument("--chrome-path", default=None, help="Path to system Chrome/Chromium binary")
    parser.add_argument("--profile-dir", default=None, help="Persistent Chrome profile directory")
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

    login_p = sub.add_parser("login", help="Open Chrome profile and sign in to ChatGPT")
    _add_browser_args(login_p)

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

    return parser


def _is_interactive(non_interactive: bool) -> bool:
    return (not non_interactive) and sys.stdin.isatty()


def _filter_by_query(
    items: list[ConversationSummary],
    query: str | None,
) -> list[ConversationSummary]:
    if not query:
        return items
    needle = query.lower()
    return [item for item in items if needle in item.title.lower()]


def _collect_conversations(
    cdp: PageEvaluator,
    token: str,
    *,
    include_archived: bool,
    limit: int = 50,
) -> list[ConversationSummary]:
    items = list_conversations(cdp, token, archived=False, limit=limit)
    if include_archived:
        items.extend(list_conversations(cdp, token, archived=True, limit=limit))
    return items


def _select_from_matches(
    matches: list[ConversationSummary],
    *,
    interactive: bool,
) -> list[str]:
    if len(matches) == 1:
        return [matches[0].id]
    for idx, item in enumerate(matches, start=1):
        arch = " [archived]" if item.is_archived else ""
        print(f"{idx}. {item.title}{arch} ({item.id})", file=sys.stderr)
    if not interactive:
        raise LookupError("Multiple conversations matched; pass an explicit ID or run on a TTY.")
    choice = input("Select number to export (or 'all'): ").strip().lower()
    if choice == "all":
        return [item.id for item in matches]
    selected = int(choice)
    if selected < 1 or selected > len(matches):
        raise ValueError(f"Selection out of range: {selected}")
    return [matches[selected - 1].id]


def _export_single(
    cdp: PageEvaluator,
    token: str,
    conversation_id: str,
    out_dir: Path,
    *,
    force: bool,
) -> None:
    payload = fetch_conversation(cdp, token, conversation_id)

    def _fetch_res(refs: tuple[ResourceRef, ...], res_dir: Path) -> tuple[ResourceRecord, ...]:
        return download_resources(cdp, token, conversation_id, refs, res_dir)

    bundle_path, manifest = write_bundle_atomic(
        payload=payload,
        out_dir=out_dir,
        force=force,
        resource_fetcher=_fetch_res,
    )
    print(
        f"Exported {bundle_path} "
        f"({manifest.active_branch_messages} messages, "
        f"status={manifest.completeness_status}, "
        f"resources={manifest.resource_coverage})"
    )


def _validate_export_args(args: argparse.Namespace) -> list[str]:
    ids = [parse_conversation_id(t) for t in args.targets]
    if not ids and not args.search:
        raise ValueError("Provide at least one conversation URL/ID or --search <query>.")
    return ids


def _run_browser_command(args: argparse.Namespace) -> int:
    prevalidated_ids = _validate_export_args(args) if args.command == "export" else []
    profile = Path(args.profile_dir).expanduser() if args.profile_dir else None
    interactive = _is_interactive(bool(args.non_interactive))
    with (
        BrowserSession(
            cdp_url=args.cdp_url,
            chrome_path=args.chrome_path,
            profile_dir=profile,
        ) as browser,
        CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
    ):
        token = ensure_authenticated(cdp, interactive=interactive)
        if args.command == "login":
            print("Authenticated to ChatGPT. Profile session is ready.")
            return EXIT_OK
        if args.command == "list":
            items = _collect_conversations(
                cdp, token, include_archived=bool(args.archived), limit=int(args.limit)
            )
            for item in _filter_by_query(items, args.search):
                arch = " [archived]" if item.is_archived else ""
                print(f"{item.id}\t{item.title}{arch}")
            return EXIT_OK
        out_dir = Path(args.out).expanduser() if args.out else default_output_dir()
        export_ids = list(prevalidated_ids)
        if args.search:
            all_items = _collect_conversations(cdp, token, include_archived=bool(args.archived))
            matches = _filter_by_query(all_items, str(args.search))
            if not matches:
                raise LookupError(f"No conversations matched search query: {args.search!r}")
            export_ids.extend(_select_from_matches(matches, interactive=interactive))
        for cid in export_ids:
            _export_single(cdp, token, cid, out_dir, force=bool(args.force))
        return EXIT_OK


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "bundle":
        out_dir = Path(args.out).expanduser() if args.out else default_output_dir()
        bundle_path, manifest = bundle_from_capture_file(
            Path(args.capture_json).expanduser(),
            out_dir,
            force=bool(args.force),
        )
        print(
            f"Bundled {bundle_path} "
            f"({manifest.active_branch_messages} messages, "
            f"status={manifest.completeness_status})"
        )
        return EXIT_OK
    return _run_browser_command(args)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _dispatch(args)
    except AuthRequiredError as exc:
        print(f"AUTH ERROR: {exc}", file=sys.stderr)
        return EXIT_AUTH_REQUIRED
    except LookupError as exc:
        print(f"SELECTION ERROR: {exc}", file=sys.stderr)
        return EXIT_AMBIGUOUS
    except (
        ValueError,
        FileExistsError,
        FileNotFoundError,
        RuntimeError,
        TimeoutError,
        httpx.HTTPError,
        WebSocketException,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
