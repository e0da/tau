"""Pure zero-IO domain logic for the tau decision deck."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import cast

from tau.contracts.deck import (
    VALID_CARD_ANSWERS,
    VALID_CARD_STATES,
    Card,
    CardAnswer,
    CardState,
    DeckError,
    DeckPolicy,
    ListStateFilter,
    PolicyRule,
    ValidationIssue,
)

_REQUIRED_STR_FIELDS: tuple[str, ...] = ("id", "kind", "concern", "ask", "state")


def card_to_dict(card: Card) -> dict[str, object]:
    data: dict[str, object] = {
        "id": card.id,
        "kind": card.kind,
        "concern": card.concern,
        "ask": card.ask,
        "state": card.state,
    }
    optional: tuple[tuple[str, object], ...] = (
        ("blocked_on", card.blocked_on),
        ("links", list(card.links) if card.links else None),
        (
            "evidence",
            list(card.evidence)
            if isinstance(card.evidence, tuple)
            else dict(card.evidence)
            if card.evidence is not None
            else None,
        ),
        ("outbound", card.outbound),
        ("answer", card.answer),
        ("answered_at", card.answered_at),
        ("answer_note", card.answer_note),
    )
    for key, val in optional:
        if val is not None:
            data[key] = val
    return data


def serialize_card(card: Card) -> str:
    return json.dumps(card_to_dict(card), separators=(",", ":"))


def _required_evidence_map(policy: DeckPolicy) -> dict[str, tuple[str, ...]]:
    return dict(policy.required_evidence)


def match_policy_rule(
    *, kind: str, concern: str, ask: str, policy: DeckPolicy
) -> PolicyRule | None:
    for rule in policy.policy_rules:
        if rule.kind is not None and rule.kind != kind:
            continue
        if rule.concern is not None and rule.concern != concern:
            continue
        if rule.ask_contains is not None and rule.ask_contains not in ask:
            continue
        return rule
    return None


def _non_empty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _str_or_empty(value: object) -> str:
    return value if isinstance(value, str) else ""


def _check_required_and_id(
    raw: Mapping[str, object],
    *,
    line_no: int,
    card_id: str | None,
    seen_ids: set[str],
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    for field_name in _REQUIRED_STR_FIELDS:
        if not _non_empty_str(raw.get(field_name)):
            issues.append(
                ValidationIssue(
                    line=line_no,
                    card_id=card_id,
                    message=f"missing or empty required field '{field_name}'",
                )
            )
    if card_id is not None:
        if card_id in seen_ids:
            issues.append(
                ValidationIssue(
                    line=line_no,
                    card_id=card_id,
                    message=f"duplicate card id '{card_id}'",
                )
            )
        seen_ids.add(card_id)
    state = _str_or_empty(raw.get("state"))
    if state.strip() and state not in VALID_CARD_STATES:
        issues.append(
            ValidationIssue(
                line=line_no,
                card_id=card_id,
                message=f"invalid state '{state}' (expected open, preparing, or answered)",
            )
        )
    return issues


def _check_required_evidence(
    raw: Mapping[str, object],
    *,
    line_no: int,
    card_id: str | None,
    kind: str,
    policy: DeckPolicy,
) -> list[ValidationIssue]:
    req_map = _required_evidence_map(policy)
    if kind not in req_map:
        return []
    required_keys = req_map[kind]
    evidence = raw.get("evidence")
    if not isinstance(evidence, Mapping):
        return [
            ValidationIssue(
                line=line_no,
                card_id=card_id,
                message=f"kind '{kind}' requires evidence object with keys {list(required_keys)}",
            )
        ]
    ev_map = cast(Mapping[str, object], evidence)
    missing = [
        key
        for key in required_keys
        if key not in ev_map
        or ev_map[key] is None
        or (isinstance(ev_map[key], str) and not str(ev_map[key]).strip())
    ]
    if not missing:
        return []
    return [
        ValidationIssue(
            line=line_no,
            card_id=card_id,
            message=f"kind '{kind}' missing required evidence keys: {missing}",
        )
    ]


def validate_card_dict(
    raw: Mapping[str, object],
    *,
    line_no: int,
    seen_ids: set[str],
    policy: DeckPolicy,
) -> tuple[ValidationIssue, ...]:
    raw_id = raw.get("id")
    card_id = raw_id if isinstance(raw_id, str) and raw_id.strip() else None
    issues = _check_required_and_id(raw, line_no=line_no, card_id=card_id, seen_ids=seen_ids)

    kind = _str_or_empty(raw.get("kind"))
    concern = _str_or_empty(raw.get("concern"))
    ask = _str_or_empty(raw.get("ask"))

    if raw.get("outbound") is True and kind != "draft-yes":
        issues.append(
            ValidationIssue(
                line=line_no,
                card_id=card_id,
                message=f"outbound card must have kind 'draft-yes', got '{kind}'",
            )
        )
    if kind and kind in policy.forbidden_kinds:
        issues.append(
            ValidationIssue(
                line=line_no,
                card_id=card_id,
                message=f"kind '{kind}' is in forbidden_kinds",
            )
        )
    if kind and concern and ask:
        matched = match_policy_rule(kind=kind, concern=concern, ask=ask, policy=policy)
        if matched is not None:
            issues.append(
                ValidationIssue(
                    line=line_no,
                    card_id=card_id,
                    message=f"card matched policy rule '{matched.name}' ({matched.action})",
                )
            )
    issues.extend(
        _check_required_evidence(raw, line_no=line_no, card_id=card_id, kind=kind, policy=policy)
    )
    answer = raw.get("answer")
    if answer is not None and (not isinstance(answer, str) or answer not in VALID_CARD_ANSWERS):
        issues.append(
            ValidationIssue(
                line=line_no,
                card_id=card_id,
                message=f"invalid answer '{answer}' (expected y, n, or edit)",
            )
        )
    return tuple(issues)


def validate_deck_lines(lines: Sequence[str], policy: DeckPolicy) -> tuple[ValidationIssue, ...]:
    issues: list[ValidationIssue] = []
    seen_ids: set[str] = set()
    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed: object = json.loads(stripped)
        except json.JSONDecodeError as exc:
            issues.append(
                ValidationIssue(
                    line=line_no,
                    card_id=None,
                    message=f"malformed JSONL: {exc.msg}",
                )
            )
            continue
        if not isinstance(parsed, dict):
            issues.append(
                ValidationIssue(
                    line=line_no,
                    card_id=None,
                    message="malformed JSONL: expected JSON object",
                )
            )
            continue
        issues.extend(
            validate_card_dict(
                cast(Mapping[str, object], parsed),
                line_no=line_no,
                seen_ids=seen_ids,
                policy=policy,
            )
        )
    return tuple(issues)


def parse_card_dict(raw: Mapping[str, object], *, line_no: int = 0) -> Card:
    for field_name in _REQUIRED_STR_FIELDS:
        if not _non_empty_str(raw.get(field_name)):
            raise DeckError(f"Line {line_no}: missing or empty required field '{field_name}'")
    state_raw = str(raw["state"])
    if state_raw not in VALID_CARD_STATES:
        raise DeckError(f"Line {line_no}: invalid state '{state_raw}'")
    state = cast(CardState, state_raw)

    links_raw = raw.get("links")
    links: tuple[str, ...] = ()
    if isinstance(links_raw, list):
        links = tuple(str(item) for item in cast(list[object], links_raw))

    evidence_raw = raw.get("evidence")
    evidence: Mapping[str, object] | tuple[str, ...] | None = None
    if isinstance(evidence_raw, dict):
        evidence = dict(cast(dict[str, object], evidence_raw))
    elif isinstance(evidence_raw, list):
        evidence = tuple(str(item) for item in cast(list[object], evidence_raw))

    outbound_raw = raw.get("outbound")
    outbound = outbound_raw if isinstance(outbound_raw, bool) else None

    answer_raw = raw.get("answer")
    answer: CardAnswer | None = None
    if isinstance(answer_raw, str) and answer_raw in VALID_CARD_ANSWERS:
        answer = cast(CardAnswer, answer_raw)

    blocked_raw = raw.get("blocked_on")
    blocked_on = blocked_raw if isinstance(blocked_raw, str) else None

    answered_at_raw = raw.get("answered_at")
    answered_at = answered_at_raw if isinstance(answered_at_raw, str) else None

    answer_note_raw = raw.get("answer_note")
    answer_note = answer_note_raw if isinstance(answer_note_raw, str) else None

    return Card(
        id=str(raw["id"]),
        kind=str(raw["kind"]),
        concern=str(raw["concern"]),
        ask=str(raw["ask"]),
        state=state,
        blocked_on=blocked_on,
        links=links,
        evidence=evidence,
        outbound=outbound,
        answer=answer,
        answered_at=answered_at,
        answer_note=answer_note,
    )


def parse_deck_lines(lines: Sequence[str]) -> tuple[Card, ...]:
    cards: list[Card] = []
    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            parsed: object = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise DeckError(f"Line {line_no}: malformed JSONL: {exc.msg}") from exc
        if not isinstance(parsed, dict):
            raise DeckError(f"Line {line_no}: expected JSON object")
        cards.append(parse_card_dict(cast(Mapping[str, object], parsed), line_no=line_no))
    return tuple(cards)


def answer_card(
    cards: tuple[Card, ...],
    *,
    card_id: str,
    answer: CardAnswer,
    answered_at: str,
    note: str | None = None,
) -> tuple[tuple[Card, ...], Card]:
    updated: list[Card] = []
    target: Card | None = None
    for card in cards:
        if card.id == card_id:
            if card.state == "answered":
                raise DeckError(f"Card '{card_id}' is already answered")
            target = Card(
                id=card.id,
                kind=card.kind,
                concern=card.concern,
                ask=card.ask,
                state="answered",
                blocked_on=card.blocked_on,
                links=card.links,
                evidence=card.evidence,
                outbound=card.outbound,
                answer=answer,
                answered_at=answered_at,
                answer_note=note,
            )
            updated.append(target)
        else:
            updated.append(card)
    if target is None:
        raise DeckError(f"Card '{card_id}' not found")
    return tuple(updated), target


def filter_cards(
    cards: tuple[Card, ...],
    *,
    state: ListStateFilter = "active",
    concern: str | None = None,
) -> tuple[Card, ...]:
    result: list[Card] = []
    for card in cards:
        if state == "active":
            if card.state not in ("open", "preparing"):
                continue
        elif state not in {"all", card.state}:
            continue
        if concern is not None and card.concern != concern:
            continue
        result.append(card)
    return tuple(result)


def render_table(cards: tuple[Card, ...]) -> str:
    if not cards:
        return "No cards."
    headers = ("ID", "STATE", "KIND", "CONCERN", "ASK")
    rows = [(c.id, c.state, c.kind, c.concern, c.ask) for c in cards]
    widths = [
        max(len(headers[idx]), *(len(row[idx]) for row in rows)) for idx in range(len(headers))
    ]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    lines = [
        fmt.format(*headers),
        "  ".join("-" * w for w in widths),
        *(fmt.format(*row) for row in rows),
    ]
    return "\n".join(lines)
