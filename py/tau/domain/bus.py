"""Pure bus rules: members, direct topics, the envelope, at-most-once processing, hop limits."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from typeid import TypeID
from typeid.codecs import base32
from typeid.errors import TypeIDException

ENVELOPE_VERSION = 1
MAX_HOPS = 4

MEMBER_PREFIX = "member"
MESSAGE_PREFIX = "message"
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def parse_member(member: str) -> str:
    """A member id is a `member_` TypeID (a UUID with its type prefix, glossary: Id)."""
    try:
        prefix, _, suffix = member.rpartition("_")
        typeid = TypeID(prefix=prefix, suffix=suffix)
    except TypeIDException as err:
        raise ValueError(f"not a member id (member_<base32>): {member!r}") from err
    if typeid.prefix != MEMBER_PREFIX or str(typeid) != member:  # "member_" would mint a suffix
        raise ValueError(f"not a member id (member_<base32>): {member!r}")
    return member


def member_id(uuid: UUID) -> str:
    """The member id over a UUID a terminal supplies, such as a Rex block's UUIDv7."""
    return str(TypeID(prefix=MEMBER_PREFIX, suffix=base32.encode(uuid.bytes)))


def new_message_id() -> str:
    """A fresh `message_` TypeID over a UUIDv7: unique without coordination, ordered by time."""
    return str(TypeID(prefix=MESSAGE_PREFIX))


def new_envelope(topic: str, publisher: str, body: str, *, hops: int = 0) -> Envelope:
    """A message to publish now: a fresh id and the current time."""
    return Envelope(new_message_id(), topic, publisher, datetime.now(tz=UTC), hops, body)


def direct_topic(target: str) -> str:
    """The topic a direct message to a member id or a label is published on."""
    if target.startswith(f"{MEMBER_PREFIX}_"):
        return f"member.{parse_member(target)}"
    if not _LABEL_RE.match(target) or _is_uuid(target):
        raise ValueError(
            f"not a label (lowercase letters, digits, hyphens; not a bare UUID): {target!r}"
        )
    return f"label.{target}"


def _is_uuid(text: str) -> bool:
    try:
        UUID(text)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Envelope:
    """One message as it travels: id, topic, publisher member, time, hops, body."""

    id: str
    topic: str
    publisher: str
    sent_at: datetime
    hops: int
    body: str
    revision: int | None = None

    def encode(self) -> bytes:
        payload: dict[str, object] = {
            "v": ENVELOPE_VERSION,
            "id": self.id,
            "topic": self.topic,
            "publisher": self.publisher,
            "sent_at": self.sent_at.isoformat(),
            "hops": self.hops,
            "body": self.body,
        }
        if self.revision is not None:
            payload["revision"] = self.revision
        return json.dumps(payload).encode()

    @classmethod
    def decode(cls, raw: bytes) -> Envelope:
        data = json.loads(raw)
        if data.get("v") != ENVELOPE_VERSION:
            raise ValueError(f"unsupported envelope version: {data.get('v')!r}")
        raw_rev = data.get("revision")
        return cls(
            id=str(data["id"]),
            topic=str(data["topic"]),
            publisher=str(data["publisher"]),
            sent_at=datetime.fromisoformat(str(data["sent_at"])),
            hops=int(data["hops"]),
            body=str(data["body"]),
            revision=int(raw_rev) if raw_rev is not None else None,
        )


def state_event_id(key: str, revision: int) -> str:
    """Deterministic idempotent event id derived from the KV key and revision."""
    return f"state.{key}.{revision}"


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
    """Topic pattern matching: `*` matches one token, a trailing `>` one or more."""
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


def validate_retention(*, max_bytes: int, max_msgs: int) -> None:
    """Enforce positive byte/msg stream bounds (streams never age out; no silent loss)."""
    if max_bytes <= 0 or max_msgs <= 0:
        raise ValueError("bus.max_bytes and bus.max_msgs must be > 0")


def unwrap_state(raw: bytes) -> tuple[str, str]:
    """`(publisher, canonical value JSON)` from a stored `{"by", "value"}` or legacy state entry."""
    parsed: Json = json.loads(raw.decode())
    if (
        isinstance(parsed, dict)
        and set(parsed) == {"by", "value"}
        and isinstance(parsed["by"], str)
    ):
        return parsed["by"], canonical_json(parsed["value"])
    return "state", canonical_json(parsed)


def state_envelope(key: str, publisher: str, body: str, revision: int) -> Envelope:
    """The event for one state revision: its id is derived from the key and the KV revision."""
    return Envelope(
        state_event_id(key, revision),
        f"state.{key}",
        publisher,
        datetime.now(tz=UTC),
        0,
        body,
        revision=revision,
    )
