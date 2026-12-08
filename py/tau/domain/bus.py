"""Pure bus rules: endpoints, direct topics, the envelope, take-once and hop limits (model-0007)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime

ENVELOPE_VERSION = 1
MAX_HOPS = 4

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def parse_endpoint(endpoint: str) -> str:
    """An endpoint is a lowercase UUID its pane host supplies (contracts.pane.PaneHost)."""
    if not _UUID_RE.match(endpoint):
        raise ValueError(f"not an endpoint (a lowercase UUID): {endpoint!r}")
    return endpoint


def direct_topic(target: str) -> str:
    """The topic a direct message to a block UUID or a label is published on."""
    if _UUID_RE.match(target):
        return f"block.{target}"
    if not _LABEL_RE.match(target):
        raise ValueError(f"not a label (lowercase letters, digits, hyphens): {target!r}")
    return f"label.{target}"


@dataclass(frozen=True, slots=True)
class Envelope:
    """One message as it travels: id, topic, publisher endpoint, time, hops, body."""

    id: str
    topic: str
    publisher: str
    sent_at: datetime
    hops: int
    body: str

    def encode(self) -> bytes:
        return json.dumps(
            {
                "v": ENVELOPE_VERSION,
                "id": self.id,
                "topic": self.topic,
                "publisher": self.publisher,
                "sent_at": self.sent_at.isoformat(),
                "hops": self.hops,
                "body": self.body,
            }
        ).encode()

    @classmethod
    def decode(cls, raw: bytes) -> Envelope:
        data = json.loads(raw)
        if data.get("v") != ENVELOPE_VERSION:
            raise ValueError(f"unsupported envelope version: {data.get('v')!r}")
        return cls(
            id=str(data["id"]),
            topic=str(data["topic"]),
            publisher=str(data["publisher"]),
            sent_at=datetime.fromisoformat(str(data["sent_at"])),
            hops=int(data["hops"]),
            body=str(data["body"]),
        )


def take_once(seen: frozenset[str], message_id: str) -> tuple[bool, frozenset[str]]:
    """Take a message unless its id was taken before (model-0007 invariant 1)."""
    if message_id in seen:
        return False, seen
    return True, seen | {message_id}


def reply_hops(hops: int) -> int | None:
    """Hops for a message a trigger publishes in response; None once the limit is spent."""
    return hops + 1 if hops < MAX_HOPS else None


def state_changed(current: bytes | None, new: bytes) -> bool:
    """A state write publishes a change only when the value differs."""
    return current != new


def subject_matches(pattern: str, subject: str) -> bool:
    """NATS subject matching: `*` matches one token, a trailing `>` one or more."""
    pat, sub = pattern.split("."), subject.split(".")
    for i, part in enumerate(pat):
        if part == ">":
            return len(sub) > i
        if i >= len(sub) or (part not in ("*", sub[i])):
            return False
    return len(pat) == len(sub)


type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


def merge_patch(target: Json, patch: Json) -> Json:
    """Apply a JSON Merge Patch (RFC 7396): objects merge, null removes, other values replace."""
    if not isinstance(patch, dict):
        return patch
    result: dict[str, Json] = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def canonical_json(value: Json) -> str:
    """The one stored form of a value: sorted keys, no spaces, so equal values compare equal."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
