"""Application use cases for the tau decision deck."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from tau.contracts.deck import (
    AddCardRequest,
    AddOutcome,
    AnswerOutcome,
    Card,
    CardAnswer,
    DeckError,
    DeckStore,
    ListStateFilter,
    ValidationIssue,
)
from tau.domain.deck import (
    answer_card,
    card_to_dict,
    filter_cards,
    match_policy_rule,
    parse_deck_lines,
    serialize_card,
    validate_card_dict,
    validate_deck_lines,
)


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def list(
    store: DeckStore,
    *,
    deck_path: Path,
    state: ListStateFilter = "active",
    concern: str | None = None,
) -> tuple[Card, ...]:
    lines = store.read_raw_lines(deck_path)
    cards = parse_deck_lines(lines)
    return filter_cards(cards, state=state, concern=concern)


def answer(
    store: DeckStore,
    *,
    deck_path: Path,
    ledger_path: Path,
    card_id: str,
    choice: CardAnswer,
    note: str | None = None,
) -> AnswerOutcome:
    lines = store.read_raw_lines(deck_path)
    cards = parse_deck_lines(lines)
    answered_at = _utc_now_iso()
    updated_cards, answered = answer_card(
        cards,
        card_id=card_id,
        answer=choice,
        answered_at=answered_at,
        note=note,
    )
    event: dict[str, object] = {
        "type": "card.answered",
        "at": answered_at,
        "card_id": answered.id,
        "kind": answered.kind,
        "concern": answered.concern,
        "answer": choice,
    }
    if note is not None:
        event["note"] = note
    # Ledger-first durability: if ledger append fails, deck snapshot MUST NOT be updated.
    store.append_ledger(ledger_path, event)
    store.write_lines_atomic(deck_path, tuple(serialize_card(c) for c in updated_cards))
    return AnswerOutcome(card=answered, ledger_event=event)


def validate(
    store: DeckStore,
    *,
    deck_path: Path,
    policy_path: Path | None = None,
) -> tuple[ValidationIssue, ...]:
    lines = store.read_raw_lines(deck_path)
    policy = store.load_policy(policy_path)
    return validate_deck_lines(lines, policy)


def add(store: DeckStore, request: AddCardRequest) -> AddOutcome:
    policy = store.load_policy(request.policy_path)
    now = _utc_now_iso()

    if request.kind in policy.forbidden_kinds:
        store.append_ledger(
            request.ledger_path,
            {
                "type": "card.refused",
                "at": now,
                "card_id": request.card_id,
                "kind": request.kind,
                "concern": request.concern,
                "reason": f"kind '{request.kind}' is forbidden by policy",
            },
        )
        return AddOutcome(
            status="refused",
            card_id=request.card_id,
            message=(
                f"Refused card '{request.card_id}': kind '{request.kind}' is in forbidden_kinds"
            ),
        )

    matched_rule = match_policy_rule(
        kind=request.kind, concern=request.concern, ask=request.ask, policy=policy
    )
    if matched_rule is not None:
        store.append_ledger(
            request.ledger_path,
            {
                "type": "policy.settled",
                "at": now,
                "card_id": request.card_id,
                "kind": request.kind,
                "concern": request.concern,
                "rule": matched_rule.name,
                "action": matched_rule.action,
            },
        )
        return AddOutcome(
            status="settled",
            card_id=request.card_id,
            message=(
                f"Policy settled '{request.card_id}' via rule '{matched_rule.name}': "
                f"{matched_rule.action}"
            ),
        )

    existing_lines = store.read_raw_lines(request.deck_path, allow_missing=True)
    existing_cards = parse_deck_lines(existing_lines)
    seen_ids = {card.id for card in existing_cards}

    candidate = Card(
        id=request.card_id,
        kind=request.kind,
        concern=request.concern,
        ask=request.ask,
        state=request.state,
        blocked_on=request.blocked_on,
        links=request.links,
        evidence=request.evidence,
        outbound=request.outbound,
    )
    issues = validate_card_dict(
        card_to_dict(candidate),
        line_no=len(existing_cards) + 1,
        seen_ids=seen_ids,
        policy=policy,
    )
    if issues:
        reasons = "; ".join(issue.message for issue in issues)
        raise DeckError(f"Cannot add card '{request.card_id}': {reasons}")

    all_cards = (*existing_cards, candidate)
    store.write_lines_atomic(request.deck_path, tuple(serialize_card(c) for c in all_cards))
    store.append_ledger(
        request.ledger_path,
        {
            "type": "card.sent",
            "at": now,
            "card_id": candidate.id,
            "kind": candidate.kind,
            "concern": candidate.concern,
            "state": candidate.state,
        },
    )
    return AddOutcome(status="added", card_id=candidate.id, message=f"Added card '{candidate.id}'")
