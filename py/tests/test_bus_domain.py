"""Unit tests for the bus's pure rules (tau.domain.bus)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from tau.domain.bus import (
    MAX_HOPS,
    Envelope,
    canonical_json,
    direct_topic,
    merge_patch,
    new_message_id,
    parse_member,
    reply_hops,
    state_changed,
    take_once,
)

UUID = "01a253ed-aa52-7e25-bc07-1cfcc564b4a1"
MEMBER = "member_01m99yvajjfrjvr1rwzk2p9d51"  # the TypeID over UUID


def test_a_member_is_a_member_typeid() -> None:
    assert parse_member(MEMBER) == MEMBER
    for bad in (
        "member_",
        "",
        UUID,
        f"block:{UUID}",
        MEMBER.upper(),
        "message_01m99yvajjfrjvr1rwzk2p9d51",
        "reviewer",
    ):
        with pytest.raises(ValueError, match="member"):
            parse_member(bad)


def test_a_direct_message_goes_to_a_member_or_a_label_topic() -> None:
    assert direct_topic(MEMBER) == f"member.{MEMBER}"
    assert direct_topic("reviewer") == "label.reviewer"
    for bad in ("", "Two Words", "a.b", "*", ">", "under_score", UUID):
        with pytest.raises(ValueError, match="label"):
            direct_topic(bad)


def test_message_ids_are_message_typeids_ordered_by_creation() -> None:
    ids = [new_message_id() for _ in range(50)]
    assert all(re.fullmatch(r"message_[0-9a-hjkmnp-tv-z]{26}", i) for i in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


def test_an_envelope_round_trips_and_rejects_another_version() -> None:
    sent = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
    env = Envelope("01JF0000000000000000000000", "room.tau", UUID, sent, 0, "hello")
    assert Envelope.decode(env.encode()) == env
    with pytest.raises(ValueError, match="version"):
        Envelope.decode(env.encode().replace(b'"v": 1', b'"v": 2'))


def test_a_message_is_taken_once_by_id() -> None:
    taken, seen = take_once(frozenset(), "id-1")
    assert taken and seen == {"id-1"}
    again, same = take_once(seen, "id-1")
    assert not again and same == seen


def test_a_triggered_publish_carries_one_more_hop_and_stops_at_the_limit() -> None:
    assert reply_hops(0) == 1
    assert reply_hops(MAX_HOPS - 1) == MAX_HOPS
    assert reply_hops(MAX_HOPS) is None


def test_state_changes_only_when_the_value_differs() -> None:
    assert state_changed(None, b"open")
    assert not state_changed(b"open", b"open")
    assert state_changed(b"open", b"merged")


def test_subjects_match_like_nats() -> None:
    from tau.domain.bus import subject_matches

    assert subject_matches("bus.room.tau", "bus.room.tau")
    assert subject_matches("bus.room.*", "bus.room.tau")
    assert subject_matches("bus.>", "bus.room.tau")
    assert not subject_matches("bus.room.*", "bus.room.tau.x")
    assert not subject_matches("bus.room.tau", "bus.room")
    assert not subject_matches("bus.>", "bus")


def test_a_merge_patch_follows_rfc_7396() -> None:
    # Cases from RFC 7396 appendix A.
    assert merge_patch({"a": "b"}, {"a": "c"}) == {"a": "c"}
    assert merge_patch({"a": "b"}, {"b": "c"}) == {"a": "b", "b": "c"}
    assert merge_patch({"a": "b"}, {"a": None}) == {}
    assert merge_patch({"a": "b", "b": "c"}, {"a": None}) == {"b": "c"}
    assert merge_patch({"a": ["b"]}, {"a": "c"}) == {"a": "c"}
    assert merge_patch({"a": "c"}, {"a": ["b"]}) == {"a": ["b"]}
    assert merge_patch({"a": {"b": "c"}}, {"a": {"b": "d", "c": None}}) == {"a": {"b": "d"}}
    assert merge_patch({"a": [{"b": "c"}]}, {"a": [1]}) == {"a": [1]}
    assert merge_patch(["a", "b"], ["c", "d"]) == ["c", "d"]
    assert merge_patch({"a": "b"}, ["c"]) == ["c"]
    assert merge_patch({"a": "foo"}, None) is None
    assert merge_patch({"a": "foo"}, "bar") == "bar"
    assert merge_patch({"e": None}, {"a": 1}) == {"e": None, "a": 1}
    assert merge_patch([1, 2], {"a": "b", "c": None}) == {"a": "b"}
    assert merge_patch({}, {"a": {"bb": {"ccc": None}}}) == {"a": {"bb": {}}}


def test_canonical_json_sorts_keys_without_spaces() -> None:
    assert canonical_json({"b": 1, "a": [True, None, "é"]}) == '{"a":[true,null,"é"],"b":1}'
