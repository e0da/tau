from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tau.adapters.deck_fs import load_policy
from tau.adapters.env import scope as env_scope
from tau.contracts.deck import DeckPolicy, PolicyRule
from tau.domain.deck import filter_cards, parse_deck_lines, render_table, validate_deck_lines
from tau.entrypoints.cli import main

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "deck"


def test_scrubbed_fixtures_validate_cleanly() -> None:
    deck_lines = (FIXTURES_DIR / "deck.jsonl").read_text(encoding="utf-8").splitlines()
    issues = validate_deck_lines(deck_lines, DeckPolicy())
    assert issues == ()
    cards = parse_deck_lines(deck_lines)
    assert len(cards) == 6
    assert [c.id for c in cards] == ["c1", "c2", "c3", "c4", "c5", "c6"]

    ledger_lines = (FIXTURES_DIR / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    event_types = [json.loads(line)["type"] for line in ledger_lines if line.strip()]
    assert event_types == [
        "budget.set",
        "slot.start",
        "slot.reconstructed",
        "reconcile.proposed",
    ]


def _invoke_cli(argv: list[str]) -> int:
    try:
        main(argv)
        return 0
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1


def test_env_tau_deck_file_default(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    deck_path = tmp_path / "deck.jsonl"
    shutil.copyfile(FIXTURES_DIR / "deck.jsonl", deck_path)
    with env_scope({"TAU_DECK_FILE": str(deck_path)}):
        code = _invoke_cli(["deck", "list", "--format", "json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data) == 6


def test_toml_policy_loading(tmp_path: Path) -> None:
    policy_path = tmp_path / "policy.toml"
    policy_path.write_text(
        """
forbidden_kinds = ["noop"]

[[policy_rules]]
name = "auto-core"
kind = "merge"
concern = "core"
action = "merge automatically"

[required_evidence]
estimate = ["find_out", "places", "prove"]
""".strip()
        + "\n",
        encoding="utf-8",
    )
    policy = load_policy(policy_path)
    assert policy == DeckPolicy(
        forbidden_kinds=("noop",),
        policy_rules=(
            PolicyRule(
                name="auto-core",
                action="merge automatically",
                kind="merge",
                concern="core",
            ),
        ),
        required_evidence=(("estimate", ("find_out", "places", "prove")),),
    )


def test_add_duplicate_id_and_invalid_evidence_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deck_path = tmp_path / "deck.jsonl"
    shutil.copyfile(FIXTURES_DIR / "deck.jsonl", deck_path)

    code_dup = _invoke_cli(
        [
            "deck",
            "add",
            "--id",
            "c1",
            "--kind",
            "merge",
            "--concern",
            "core",
            "--ask",
            "Dup",
            "--deck",
            str(deck_path),
        ]
    )
    assert code_dup != 0
    assert "duplicate" in capsys.readouterr().err.lower()

    code_bad_json = _invoke_cli(
        [
            "deck",
            "add",
            "--id",
            "c99",
            "--kind",
            "estimate",
            "--concern",
            "core",
            "--ask",
            "Bad json",
            "--evidence-json",
            "{bad",
            "--deck",
            str(deck_path),
        ]
    )
    assert code_bad_json != 0
    assert "evidence" in capsys.readouterr().err.lower()


def test_filter_and_render_table() -> None:
    cards = parse_deck_lines((FIXTURES_DIR / "deck.jsonl").read_text(encoding="utf-8").splitlines())
    open_cards = filter_cards(cards, state="open")
    assert [c.id for c in open_cards] == ["c1", "c2", "c3"]
    all_cards = filter_cards(cards, state="all")
    assert len(all_cards) == 6
    table = render_table(open_cards)
    assert "ID" in table
    assert "c1" in table
    assert render_table(()) == "No cards."
