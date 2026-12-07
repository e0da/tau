"""Resource-oriented ChatGPT conversation actions (`conversation.*`)."""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from pathlib import Path

from tau.adapters.cdp import BrowserSession, CdpClient, default_output_dir, resolve_page_ws_url
from tau.adapters.chatgpt_bundle import bundle_from_capture_file, write_bundle_atomic
from tau.adapters.chatgpt_cdp import (
    download_resources,
    ensure_authenticated,
    fetch_conversation_raw,
    list_conversations,
)
from tau.contracts.chatgpt import (
    AmbiguousMatchError,
    ConversationSummary,
    ExportRequest,
    ExportResult,
    PageEvaluator,
    ResourceRecord,
    ResourceRef,
    SessionConfig,
)
from tau.domain.chatgpt import parse_conversation_id

MatchSelector = Callable[[tuple[ConversationSummary, ...]], Sequence[str]]


@contextmanager
def _authenticated_cdp(session: SessionConfig) -> Generator[tuple[PageEvaluator, str]]:
    with (
        BrowserSession(
            cdp_url=session.cdp_url,
            chrome_path=session.chrome_path,
            profile_dir=session.profile_dir,
        ) as browser,
        CdpClient(resolve_page_ws_url(browser.cdp_url)) as cdp,
    ):
        token = ensure_authenticated(cdp, interactive=session.interactive)
        yield cdp, token


def _collect_filtered(
    cdp: PageEvaluator,
    token: str,
    *,
    archived: bool,
    query: str | None,
    limit: int = 50,
) -> tuple[ConversationSummary, ...]:
    items = list_conversations(cdp, token, archived=False, limit=limit)
    if archived:
        items.extend(list_conversations(cdp, token, archived=True, limit=limit))
    if not query:
        return tuple(items)
    needle = query.lower()
    return tuple(item for item in items if needle in item.title.lower())


def list(
    session: SessionConfig | None = None,
    *,
    archived: bool = False,
    query: str | None = None,
    limit: int = 50,
) -> tuple[ConversationSummary, ...]:
    """List ChatGPT conversations, optionally including archived chats and filtering by title."""
    cfg = session or SessionConfig()
    with _authenticated_cdp(cfg) as (cdp, token):
        return _collect_filtered(cdp, token, archived=archived, query=query, limit=limit)


def search(
    session: SessionConfig | None,
    query: str,
    *,
    archived: bool = False,
    limit: int = 50,
) -> tuple[ConversationSummary, ...]:
    """Search ChatGPT conversations by case-insensitive title substring."""
    return list(session, archived=archived, query=query, limit=limit)


def export_with_evaluator(
    cdp: PageEvaluator,
    token: str,
    conversation_id: str,
    out_dir: Path,
    *,
    force: bool = False,
) -> ExportResult:
    """Fetch a single conversation + resources via an existing evaluator and write a bundle."""
    payload = fetch_conversation_raw(cdp, token, conversation_id)

    def _fetch_res(refs: tuple[ResourceRef, ...], res_dir: Path) -> tuple[ResourceRecord, ...]:
        return download_resources(cdp, token, conversation_id, refs, res_dir)

    bundle_path, manifest = write_bundle_atomic(
        payload=payload, out_dir=out_dir, force=force, resource_fetcher=_fetch_res
    )
    return ExportResult(bundle_path=bundle_path, manifest=manifest)


def export(
    request: ExportRequest,
    *,
    session: SessionConfig | None = None,
    selector: MatchSelector | None = None,
) -> tuple[ExportResult, ...]:
    """Export one or more ChatGPT conversations by URL/ID and/or title query."""
    prevalidated_ids = [parse_conversation_id(t) for t in request.targets]
    if not prevalidated_ids and not request.query:
        raise ValueError("Provide at least one conversation URL/ID or --search <query>.")

    resolved_out = (
        request.out_dir.expanduser() if request.out_dir is not None else default_output_dir()
    )
    cfg = session or SessionConfig()
    with _authenticated_cdp(cfg) as (cdp, token):
        export_ids = [*prevalidated_ids]
        if request.query:
            matches = _collect_filtered(cdp, token, archived=request.archived, query=request.query)
            if not matches:
                raise LookupError(f"No conversations matched search query: {request.query!r}")
            if len(matches) == 1:
                export_ids.append(matches[0].id)
            elif selector is not None:
                export_ids.extend(selector(matches))
            else:
                raise AmbiguousMatchError(matches)
        return tuple(
            export_with_evaluator(cdp, token, cid, resolved_out, force=request.force)
            for cid in export_ids
        )


def bundle(
    capture_json: Path,
    *,
    out_dir: Path | None = None,
    force: bool = False,
) -> ExportResult:
    """Offline re-bundle a saved capture.json into an immutable bundle directory."""
    resolved_out = out_dir.expanduser() if out_dir is not None else default_output_dir()
    bundle_path, manifest = bundle_from_capture_file(
        capture_json.expanduser(), resolved_out, force=force
    )
    return ExportResult(bundle_path=bundle_path, manifest=manifest)
