"""Pure domain filtering and payload formatting for SSE event watch reactors (#786)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import cast

from tau.contracts.journal import GithubWakeEvent

WATCH_TIMEOUT_EXIT = 3
MAX_WATCH_TIMEOUT_MS = 300_000
MAX_WATCH_EVENTS = 1_000

PR_WATCH_EVENT_TYPES: tuple[str, ...] = (
    "pull_request",
    "pull_request_review",
    "pull_request_review_comment",
    "check_suite",
)
PR_POLICY_RECHECK_WAKES: frozenset[str] = frozenset({"check_ready", "wake_fixup"})
ROLLOUT_WATCH_EVENT_TYPES: tuple[str, ...] = ("release", "workflow_run")

_PR_EXTERNAL_ID_RE = re.compile(r"^pr:[^#]+#([1-9][0-9]*)$")
_RELEASE_EXTERNAL_ID_RE = re.compile(r"^release:[^:]+:(.+)$")


def _positive_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _record_body(event: GithubWakeEvent) -> Mapping[str, object] | None:
    payload = event.record.get("payload")
    if not isinstance(payload, Mapping):
        return None
    body = cast(Mapping[str, object], payload).get("body")
    if not isinstance(body, Mapping):
        return None
    return cast(Mapping[str, object], body)


def _pr_number_from_check_suite(check_suite: object) -> int | None:
    if not isinstance(check_suite, Mapping):
        return None
    raw_prs = cast(Mapping[str, object], check_suite).get("pull_requests")
    if not isinstance(raw_prs, list):
        return None
    pull_requests = cast(list[object], raw_prs)
    if len(pull_requests) != 1 or not isinstance(pull_requests[0], Mapping):
        return None
    return _positive_int(cast(Mapping[str, object], pull_requests[0]).get("number"))


def _pr_number_from_body(body: Mapping[str, object] | None) -> int | None:
    if body is None:
        return None
    direct = _positive_int(body.get("number"))
    if direct is not None:
        return direct
    pr_obj = body.get("pull_request")
    if isinstance(pr_obj, Mapping):
        nested = _positive_int(cast(Mapping[str, object], pr_obj).get("number"))
        if nested is not None:
            return nested
    return _pr_number_from_check_suite(body.get("check_suite"))


def extract_pr_number(event: GithubWakeEvent) -> int | None:
    """Extract a positive PR number from `external_id` or `record["payload"]["body"]`."""
    match = _PR_EXTERNAL_ID_RE.fullmatch(event.external_id)
    if match is not None:
        return int(match.group(1))
    return _pr_number_from_body(_record_body(event))


def _release_tag_from_body(body: Mapping[str, object] | None) -> str | None:
    if body is None:
        return None
    release = body.get("release")
    if not isinstance(release, Mapping):
        return None
    raw_tag = cast(Mapping[str, object], release).get("tag_name")
    return raw_tag.strip() if isinstance(raw_tag, str) and raw_tag.strip() else None


def extract_release_tag(event: GithubWakeEvent) -> str | None:
    """Extract a release tag from `external_id` or `record["payload"]["body"]["release"]`."""
    match = _RELEASE_EXTERNAL_ID_RE.fullmatch(event.external_id)
    if match is not None and (tag := match.group(1).strip()):
        return tag
    return _release_tag_from_body(_record_body(event))


def matches_watch_filter(
    event: GithubWakeEvent,
    *,
    wakes: frozenset[str] | None = None,
    pr_number: int | None = None,
) -> bool:
    """Return True when `event` satisfies optional wake-name and PR-number filters."""
    if wakes is not None and event.wake not in wakes:
        return False
    return not (pr_number is not None and extract_pr_number(event) != pr_number)


def should_recheck_pr_policy(event: GithubWakeEvent) -> bool:
    """Return True when a PR wake event must re-evaluate `tau / policy` (#772, #845)."""
    if event.wake in PR_POLICY_RECHECK_WAKES:
        return True
    if event.wake == "advance_auto_merge_pointer" and event.event_type == "pull_request":
        body = _record_body(event)
        return body is not None and body.get("action") == "edited"
    return False


def format_watch_event_payload(
    event: GithubWakeEvent,
    *,
    reaction: dict[str, object] | None = None,
) -> dict[str, object]:
    """Build a typed JSON-serializable event payload for stdout / agent steering hooks."""
    payload: dict[str, object] = {
        "seq": event.seq,
        "wake": event.wake,
        "event_type": event.event_type,
        "repo": event.repo,
        "external_id": event.external_id,
    }
    pr_number = extract_pr_number(event)
    if pr_number is not None:
        payload["pr_number"] = pr_number
    release_tag = extract_release_tag(event)
    if release_tag is not None:
        payload["release_tag"] = release_tag
    if reaction is not None:
        payload["reaction"] = dict(reaction)
    return payload


def format_watch_event_line(
    event: GithubWakeEvent,
    *,
    reaction: dict[str, object] | None = None,
) -> str:
    """Format one human-readable watch output line for an event and optional reaction."""
    parts = [
        f"seq={event.seq}",
        f"wake={event.wake}",
        f"event={event.event_type}",
        f"subject={event.external_id}",
    ]
    if reaction is not None:
        reaction_str = ",".join(f"{k}={v}" for k, v in reaction.items())
        parts.append(f"reaction=({reaction_str})")
    return " ".join(parts)


def normalize_watch_wakes(wakes: Sequence[str] | None) -> frozenset[str] | None:
    """Normalize optional wake names into a frozenset, rejecting blank entries."""
    if not wakes:
        return None
    if any(not w.strip() for w in wakes):
        raise ValueError("wake filter values must be non-empty strings")
    return frozenset(w.strip() for w in wakes)


def validate_watch_args(
    *,
    repo: str,
    pr_number: int | None,
    since_seq: int | None,
    timeout_ms: int,
    max_events: int | None,
) -> str:
    """Validate common SSE watch arguments and return the stripped repo slug."""
    cleaned_repo = repo.strip()
    if not cleaned_repo:
        raise ValueError("repo must be a non-empty string")
    if pr_number is not None and (isinstance(pr_number, bool) or pr_number < 1):
        raise ValueError("pr_number must be a positive integer")
    if since_seq is not None and (isinstance(since_seq, bool) or since_seq < 0):
        raise ValueError("since_seq must be a non-negative integer")
    if isinstance(timeout_ms, bool) or not (1 <= timeout_ms <= MAX_WATCH_TIMEOUT_MS):
        raise ValueError(f"timeout_ms must be between 1 and {MAX_WATCH_TIMEOUT_MS}")
    if max_events is not None and (
        isinstance(max_events, bool) or not (1 <= max_events <= MAX_WATCH_EVENTS)
    ):
        raise ValueError(f"max_events must be between 1 and {MAX_WATCH_EVENTS}")
    return cleaned_repo
