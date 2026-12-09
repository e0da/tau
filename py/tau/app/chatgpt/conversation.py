"""Resource-oriented ChatGPT conversation actions (`conversation.*`)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from tau.contracts.chatgpt import (
    AmbiguousMatchError,
    BundleStore,
    ChatGptClient,
    ConversationSummary,
    ExportRequest,
    ExportResult,
    SessionConfig,
)
from tau.domain.chatgpt import parse_conversation_id

MatchSelector = Callable[[tuple[ConversationSummary, ...]], Sequence[str]]


def _filter_by_query(
    items: Sequence[ConversationSummary], query: str | None
) -> tuple[ConversationSummary, ...]:
    if not query:
        return tuple(items)
    needle = query.lower()
    return tuple(item for item in items if needle in item.title.lower())


def list(
    session: SessionConfig | None = None,
    *,
    client: ChatGptClient,
    archived: bool = False,
    query: str | None = None,
    limit: int = 50,
) -> tuple[ConversationSummary, ...]:
    """List ChatGPT conversations, optionally including archived chats and filtering by title."""
    items = client.list_conversations(session or SessionConfig(), archived=archived, limit=limit)
    return _filter_by_query(items, query)


def search(
    session: SessionConfig | None,
    query: str,
    *,
    client: ChatGptClient,
    archived: bool = False,
    limit: int = 50,
) -> tuple[ConversationSummary, ...]:
    """Search ChatGPT conversations by case-insensitive title substring."""
    return list(session, client=client, archived=archived, query=query, limit=limit)


def export(
    request: ExportRequest,
    *,
    client: ChatGptClient,
    store: BundleStore,
    session: SessionConfig | None = None,
    selector: MatchSelector | None = None,
) -> tuple[ExportResult, ...]:
    """Export one or more ChatGPT conversations by URL/ID and/or title query."""
    prevalidated_ids = [parse_conversation_id(t) for t in request.targets]
    if not prevalidated_ids and not request.query:
        raise ValueError("Provide at least one conversation URL/ID or --search <query>.")

    resolved_out = (
        request.out_dir.expanduser() if request.out_dir is not None else store.default_output_dir()
    )
    cfg = session or SessionConfig()
    export_ids = [*prevalidated_ids]
    if request.query:
        matches = list(cfg, client=client, archived=request.archived, query=request.query)
        if not matches:
            raise LookupError(f"No conversations matched search query: {request.query!r}")
        if len(matches) == 1:
            export_ids.append(matches[0].id)
        elif selector is not None:
            export_ids.extend(selector(matches))
        else:
            raise AmbiguousMatchError(matches)
    return client.export_conversations(
        cfg, tuple(export_ids), resolved_out, store, force=request.force
    )


def bundle(
    capture_json: Path,
    *,
    store: BundleStore,
    out_dir: Path | None = None,
    force: bool = False,
) -> ExportResult:
    """Offline re-bundle a saved capture.json into an immutable bundle directory."""
    resolved_out = out_dir.expanduser() if out_dir is not None else store.default_output_dir()
    return store.bundle_from_capture(capture_json.expanduser(), resolved_out, force=force)
