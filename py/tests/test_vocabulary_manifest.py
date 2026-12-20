"""Unit, CLI, and Hypothesis property tests for derived SKOS LSC rename manifests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.domain.vocabulary import (
    ConceptChange,
    ConceptRename,
    RetiredLabelChange,
    derive_rename_manifest,
)
from tau.entrypoints.cli import main

_CONCEPT_ID = st.from_regex(r"[a-z][a-z0-9_]{1,12}", fullmatch=True)
_LABEL = st.text(min_size=1, max_size=24).filter(lambda s: s.strip() != "")


def _vocab_strategy() -> st.SearchStrategy[dict[str, dict[str, dict[str, Any]]]]:
    entry = st.fixed_dictionaries(
        {"pref_label": _LABEL},
        optional={
            "hidden_labels": st.lists(_LABEL, max_size=3, unique=True),
            "history_note": st.lists(_LABEL, max_size=2),
        },
    )
    return st.fixed_dictionaries(
        {
            "primitives": st.dictionaries(_CONCEPT_ID, entry, max_size=4),
            "terms": st.dictionaries(_CONCEPT_ID, entry, max_size=6),
        }
    )


def test_derive_rename_manifest_captures_renames_retirements_additions_and_removals() -> None:
    old_vocab = {
        "primitives": {"log": {"pref_label": "log"}},
        "terms": {
            "composition_root": {
                "pref_label": "Composition root",
                "hidden_labels": ["legacy wiring"],
            },
            "old_term": {"pref_label": "Old term"},
        },
    }
    new_vocab = {
        "primitives": {"log": {"pref_label": "log"}},
        "terms": {
            "composition_root": {
                "pref_label": "Wiring root",
                "hidden_labels": ["legacy wiring", "Composition root"],
                "history_note": ["Renamed in v2 for clarity."],
            },
            "new_term": {"pref_label": "New term", "hidden_labels": ["legacy new"]},
        },
    }

    manifest = derive_rename_manifest(old_vocab, new_vocab)

    assert manifest.renames == (
        ConceptRename(
            concept_id="composition_root",
            kind="term",
            old_label="Composition root",
            new_label="Wiring root",
            history_note=("Renamed in v2 for clarity.",),
        ),
    )
    assert manifest.newly_retired_labels == (
        RetiredLabelChange("composition_root", "term", "Composition root", "Wiring root"),
        RetiredLabelChange("new_term", "term", "legacy new", "New term"),
    )
    assert manifest.added_concepts == (ConceptChange("new_term", "term", "New term"),)
    assert manifest.removed_concepts == (ConceptChange("old_term", "term", "Old term"),)


def test_cli_docs_glossary_plan_outputs_deterministic_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    old_file = tmp_path / "old.json"
    new_file = tmp_path / "new.json"
    old_file.write_text(
        json.dumps({"primitives": {}, "terms": {"layer": {"pref_label": "Layer"}}}),
        encoding="utf-8",
    )
    new_file.write_text(
        json.dumps(
            {
                "primitives": {},
                "terms": {
                    "layer": {
                        "pref_label": "Architecture layer",
                        "hidden_labels": ["Layer"],
                        "history_note": ["Clarified against stacked branches."],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as exited:
        main(["docs", "glossary", "plan", "--from", str(old_file), "--to", str(new_file)])
    assert exited.value.code == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == 1
    assert payload["renames"] == [
        {
            "concept_id": "layer",
            "history_note": ["Clarified against stacked branches."],
            "kind": "term",
            "new_label": "Architecture layer",
            "old_label": "Layer",
        }
    ]
    assert payload["newly_retired_labels"] == [
        {
            "concept_id": "layer",
            "kind": "term",
            "label": "Layer",
            "pref_label": "Architecture layer",
        }
    ]


@given(vocab=_vocab_strategy())
def test_identity_diff_produces_empty_manifest(vocab: dict[str, dict[str, dict[str, Any]]]) -> None:
    manifest = derive_rename_manifest(vocab, vocab)
    assert manifest.renames == ()
    assert manifest.newly_retired_labels == ()
    assert manifest.added_concepts == ()
    assert manifest.removed_concepts == ()


@given(old_vocab=_vocab_strategy(), new_vocab=_vocab_strategy())
def test_added_and_removed_concepts_are_disjoint_and_symmetric(
    old_vocab: dict[str, dict[str, dict[str, Any]]],
    new_vocab: dict[str, dict[str, dict[str, Any]]],
) -> None:
    forward = derive_rename_manifest(old_vocab, new_vocab)
    reverse = derive_rename_manifest(new_vocab, old_vocab)

    assert forward.added_concepts == reverse.removed_concepts
    assert forward.removed_concepts == reverse.added_concepts
    assert {(r.kind, r.concept_id, r.old_label, r.new_label) for r in forward.renames} == {
        (r.kind, r.concept_id, r.new_label, r.old_label) for r in reverse.renames
    }
