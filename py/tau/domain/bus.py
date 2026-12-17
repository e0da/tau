"""Pure bus rules: members, direct topics, the envelope, at-most-once processing, hop limits."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from typeid import TypeID
from typeid.codecs import base32
from typeid.errors import TypeIDException

from tau.contracts.bus import Envelope
from tau.contracts.bus_server import ServerPlan, ServerSettings

MAX_HOPS = 4

MEMBER_PREFIX = "member"
MESSAGE_PREFIX = "message"
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# typeid annotates from_string with a bare TypeID; the prefix it parses is a str.
_parse_type_id = cast("Callable[[str], TypeID[str]]", TypeID.from_string)


def parse_member(member: str) -> str:
    """A member id is a `member_` TypeID (a UUID with its type prefix, glossary: Id)."""
    try:
        typeid = _parse_type_id(member)
    except TypeIDException as err:
        raise ValueError(f"not a member id (member_<base32>): {member!r}") from err
    if typeid.prefix != MEMBER_PREFIX or str(typeid) != member:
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


_HOST_PORT_RE = re.compile(r"^(?P<host>[^/:]+):(?P<port>[0-9]+)$")
HUB_CLIENT_LISTEN = "127.0.0.1:-1"


def plan_server(role: str, settings: ServerSettings) -> ServerPlan:
    """The server `role` runs on this host, from its bus settings; refuses one no server could run.

    Each server's name is its JetStream domain, so a host running both keeps their stores apart.
    No client connects to the hub (each talks to its own leaf), so its client port is loopback-only.
    """
    hub_domain = _require_name("bus.hub_domain", settings.hub_domain)
    if role == "hub":
        leaf_listen = _require_host_port("bus.hub_leaf_listen", settings.hub_leaf_listen)
        store_dir = settings.store_dir / hub_domain
        return ServerPlan("hub", hub_domain, HUB_CLIENT_LISTEN, store_dir, leaf_listen, None)
    if role != "leaf":
        raise ValueError(f"role must be hub or leaf, not {role!r}")
    domain = _require_name("bus.domain", settings.domain)
    if domain == hub_domain:
        raise ValueError(f"bus.domain and bus.hub_domain must differ, both are {domain!r}")
    listen = _require_url("bus.url", settings.url, "nats://")
    _require_url("bus.hub_url", settings.hub_url, "nats-leaf://")
    return ServerPlan("leaf", domain, listen, settings.store_dir / domain, None, settings.hub_url)


def _require_name(setting: str, name: str) -> str:
    if not name:
        raise ValueError(f"{setting} is not set")
    if not _LABEL_RE.match(name):
        raise ValueError(f"{setting} must be lowercase letters, digits and hyphens, not {name!r}")
    return name


def _require_host_port(setting: str, host_port: str) -> str:
    if not _HOST_PORT_RE.match(host_port):
        raise ValueError(f"{setting} must be <host>:<port>, not {host_port!r}")
    return host_port


def _require_url(setting: str, url: str, scheme: str) -> str:
    """The `<host>:<port>` of a `<scheme><host>:<port>` URL."""
    if not url.startswith(scheme) or not _HOST_PORT_RE.match(url.removeprefix(scheme)):
        raise ValueError(f"{setting} must be {scheme}<host>:<port>, not {url!r}")
    return url.removeprefix(scheme)
