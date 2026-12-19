# pyright: reportUntypedFunctionDecorator=false, reportUnknownMemberType=false

from __future__ import annotations

import json
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.entrypoints.cli import main

scenarios(str(Path(__file__).resolve().parents[2] / "docs/specs/deck.feature"))

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "deck"


@dataclass
class DeckCtx:
    work_dir: Path
    deck_path: Path
    ledger_path: Path
    policy_path: Path | None = None
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    extra_ledger_path: Path | None = field(default=None)


@pytest.fixture
def ctx(tmp_path: Path) -> DeckCtx:
    return DeckCtx(
        work_dir=tmp_path,
        deck_path=tmp_path / "deck.jsonl",
        ledger_path=tmp_path / "ledger.jsonl",
    )


def _run_cli(
    ctx: DeckCtx,
    cmd_str: str,
    capsys: pytest.CaptureFixture[str],
    *,
    with_policy: bool = False,
) -> None:
    parts = shlex.split(cmd_str.replace('\\"', '"'))
    assert parts[0] == "tau"
    argv = parts[1:]
    if "--deck" not in argv:
        argv.extend(["--deck", str(ctx.deck_path)])
    if ctx.extra_ledger_path is not None and "--ledger" not in argv:
        argv.extend(["--ledger", str(ctx.extra_ledger_path)])
    if with_policy and ctx.policy_path is not None and "--policy" not in argv:
        argv.extend(["--policy", str(ctx.policy_path)])
    try:
        main(argv)
        ctx.exit_code = 0
    except SystemExit as exc:
        ctx.exit_code = int(exc.code) if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    ctx.stdout = captured.out
    ctx.stderr = captured.err


@given("a deck file with the scrubbed fixture cards")
def given_fixture_deck(ctx: DeckCtx) -> None:
    shutil.copyfile(FIXTURES_DIR / "deck.jsonl", ctx.deck_path)
    shutil.copyfile(FIXTURES_DIR / "ledger.jsonl", ctx.ledger_path)


@given("an empty deck file")
def given_empty_deck(ctx: DeckCtx) -> None:
    ctx.deck_path.write_text("", encoding="utf-8")
    ctx.ledger_path.write_text("", encoding="utf-8")


@given(parsers.parse('card "{card_id}" is already answered'))
def given_card_answered(ctx: DeckCtx, card_id: str) -> None:
    lines = ctx.deck_path.read_text(encoding="utf-8").splitlines()
    updated: list[str] = []
    for line in lines:
        obj = json.loads(line)
        if obj.get("id") == card_id:
            obj["state"] = "answered"
            obj["answer"] = "y"
            obj["answered_at"] = "2026-12-19T02:30:00Z"
        updated.append(json.dumps(obj))
    ctx.deck_path.write_text("\n".join(updated) + "\n", encoding="utf-8")


@given("the ledger path is unwritable")
def given_unwritable_ledger(ctx: DeckCtx) -> None:
    bad_dir = ctx.work_dir / "ledger-is-a-dir"
    bad_dir.mkdir()
    ctx.extra_ledger_path = bad_dir


@given("a deck file with multiple invalid lines and policy violations")
def given_invalid_deck(ctx: DeckCtx) -> None:
    rows = [
        "{not-json",
        json.dumps({"id": "d1", "kind": "merge", "concern": "core", "ask": "Ok", "state": "open"}),
        json.dumps({"id": "d1", "kind": "merge", "concern": "core", "ask": "Dup", "state": "open"}),
        json.dumps({"id": "d2", "kind": "merge", "concern": "", "ask": "Empty", "state": "open"}),
        json.dumps(
            {"id": "d3", "kind": "merge", "concern": "core", "ask": "Bad", "state": "bogus"}
        ),
        json.dumps(
            {"id": "d4", "kind": "status-ping", "concern": "core", "ask": "Ping", "state": "open"}
        ),
        json.dumps(
            {
                "id": "d5",
                "kind": "merge",
                "concern": "core",
                "ask": "Auto-merge green dependabot PR",
                "state": "open",
            }
        ),
        json.dumps(
            {"id": "d6", "kind": "estimate", "concern": "core", "ask": "Size it", "state": "open"}
        ),
        json.dumps(
            {
                "id": "d7",
                "kind": "merge",
                "concern": "core",
                "ask": "Outbound non-draft",
                "state": "open",
                "outbound": True,
            }
        ),
    ]
    ctx.deck_path.write_text("\n".join(rows) + "\n", encoding="utf-8")


@given("a policy file with forbidden kinds, policy rules, and required evidence")
def given_policy_file(ctx: DeckCtx) -> None:
    policy = {
        "forbidden_kinds": ["status-ping"],
        "policy_rules": [
            {
                "name": "auto-dependabot",
                "kind": "merge",
                "ask_contains": "dependabot",
                "action": "auto-merge without card",
            }
        ],
        "required_evidence": {
            "estimate": ["find_out", "places", "prove"],
        },
    }
    policy_path = ctx.work_dir / "policy.json"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")
    ctx.policy_path = policy_path


@when(parsers.parse('I run "{cmd_str}" with that policy'))
def when_run_with_policy(ctx: DeckCtx, cmd_str: str, capsys: pytest.CaptureFixture[str]) -> None:
    _run_cli(ctx, cmd_str, capsys, with_policy=True)


@when(parsers.parse('I run "{cmd_str}"'))
def when_run(ctx: DeckCtx, cmd_str: str, capsys: pytest.CaptureFixture[str]) -> None:
    _run_cli(ctx, cmd_str, capsys, with_policy=False)


@then("the command succeeds")
def then_succeeds(ctx: DeckCtx) -> None:
    assert ctx.exit_code == 0, f"expected 0, got {ctx.exit_code}; stderr={ctx.stderr!r}"


@then("the command fails")
def then_fails(ctx: DeckCtx) -> None:
    assert ctx.exit_code != 0, f"expected non-zero, got 0; stdout={ctx.stdout!r}"


@then(parsers.parse('the stdout contains "{a}" and "{b}" and "{c}"'))
def then_stdout_three(ctx: DeckCtx, a: str, b: str, c: str) -> None:
    assert a in ctx.stdout
    assert b in ctx.stdout
    assert c in ctx.stdout


@then(parsers.parse('stdout contains "{needle}"'))
def then_stdout_contains(ctx: DeckCtx, needle: str) -> None:
    assert needle.lower() in ctx.stdout.lower()


@then(parsers.parse('stderr contains "{needle}"'))
def then_stderr_contains(ctx: DeckCtx, needle: str) -> None:
    assert needle.lower() in ctx.stderr.lower()


@then(parsers.parse('the JSON output contains card ids "{ids_csv}"'))
def then_json_ids(ctx: DeckCtx, ids_csv: str) -> None:
    data = json.loads(ctx.stdout)
    assert [item["id"] for item in data] == ids_csv.split(",")


@then(
    parsers.parse(
        'card "{card_id}" in the deck has state "{state}" and answer "{answer}" and note "{note}"'
    )
)
def then_card_answered(ctx: DeckCtx, card_id: str, state: str, answer: str, note: str) -> None:
    cards = [
        json.loads(line)
        for line in ctx.deck_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    match = next(c for c in cards if c["id"] == card_id)
    assert match["state"] == state
    assert match["answer"] == answer
    assert match["answer_note"] == note
    assert match.get("answered_at")


@then(parsers.parse('card "{card_id}" in the deck still has state "{state}"'))
def then_card_state(ctx: DeckCtx, card_id: str, state: str) -> None:
    cards = [
        json.loads(line)
        for line in ctx.deck_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    match = next(c for c in cards if c["id"] == card_id)
    assert match["state"] == state


@then(
    parsers.parse(
        'the ledger contains a "{event_type}" event for card "{card_id}" with answer "{answer}"'
    )
)
def then_ledger_answer(ctx: DeckCtx, event_type: str, card_id: str, answer: str) -> None:
    events = [
        json.loads(line)
        for line in ctx.ledger_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        e.get("type") == event_type and e.get("card_id") == card_id and e.get("answer") == answer
        for e in events
    )


@then(parsers.parse('the ledger contains a "{event_type}" event for card "{card_id}"'))
def then_ledger_event(ctx: DeckCtx, event_type: str, card_id: str) -> None:
    events = [
        json.loads(line)
        for line in ctx.ledger_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(e.get("type") == event_type and e.get("card_id") == card_id for e in events)


@then(
    "stderr reports malformed JSONL, duplicate id, missing required field, invalid state, "
    "forbidden kind, policy rule match, missing required evidence, and outbound kind mismatch"
)
def then_stderr_all_errors(ctx: DeckCtx) -> None:
    lower = ctx.stderr.lower()
    for expected in (
        "malformed json",
        "duplicate",
        "concern",
        "state",
        "forbidden",
        "policy",
        "evidence",
        "outbound",
    ):
        assert expected in lower, f"missing {expected!r} in stderr:\n{ctx.stderr}"


@then(parsers.parse("the deck has {count:d} cards"))
def then_deck_count(ctx: DeckCtx, count: int) -> None:
    lines = [
        line for line in ctx.deck_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(lines) == count


@then(parsers.parse('the deck has 1 card with id "{card_id}"'))
def then_deck_one_card(ctx: DeckCtx, card_id: str) -> None:
    cards = [
        json.loads(line)
        for line in ctx.deck_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cards) == 1
    assert cards[0]["id"] == card_id
