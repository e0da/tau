"""Pure conversation identifier, URL parsing, and bundle path naming."""

from __future__ import annotations

import re
from datetime import UTC, datetime

_CONVERSATION_URL_RE = re.compile(
    r"^https?://(?:chatgpt\.com|chat\.openai\.com)/(?:g/[^/]+/)?c/([A-Za-z0-9_-]{8,})(?:[/?#].*)?$"
)
_SHARE_URL_RE = re.compile(r"^https?://(?:chatgpt\.com|chat\.openai\.com)/share/")
_BARE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,}$")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def parse_conversation_id(target: str) -> str:
    """Extract a private ChatGPT conversation ID from a URL or bare ID."""
    cleaned = target.strip()
    if not cleaned:
        raise ValueError("Conversation target must not be empty.")
    if _SHARE_URL_RE.match(cleaned):
        raise ValueError(
            "Public /share/ URLs are not private conversation IDs; "
            "pass a https://chatgpt.com/c/<id> link or bare conversation ID."
        )
    url_match = _CONVERSATION_URL_RE.match(cleaned)
    if url_match:
        return url_match.group(1)
    if _BARE_ID_RE.match(cleaned):
        return cleaned
    raise ValueError(f"Unrecognized ChatGPT conversation URL or ID: {target!r}")


def conversation_url(conversation_id: str) -> str:
    """Build the canonical private ChatGPT URL for a conversation ID."""
    return f"https://chatgpt.com/c/{conversation_id}"


def slugify_title(title: str, max_len: int = 48) -> str:
    """Convert a conversation title into a safe lowercase kebab-case slug."""
    slug = _NON_SLUG_RE.sub("-", title.lower()).strip("-")
    if not slug:
        return "untitled"
    if len(slug) <= max_len:
        return slug
    trimmed = slug[:max_len].rstrip("-")
    return trimmed or "untitled"


def format_date_prefix(timestamp: float | None, fallback_date: str) -> str:
    """Format a POSIX timestamp as YYYY-MM-DD in UTC, or use fallback_date."""
    if timestamp is None:
        return fallback_date
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")


def bundle_dir_name(
    conversation_id: str,
    title: str,
    timestamp: float | None,
    fallback_date: str,
) -> str:
    """Return immutable bundle folder name `<YYYY-MM-DD>-<slug>-<short-id>`."""
    date_part = format_date_prefix(timestamp, fallback_date)
    slug = slugify_title(title)
    short_id = conversation_id[:8].lower()
    return f"{date_part}-{slug}-{short_id}"
