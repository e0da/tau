"""Unit tests for pure domain logic in `tau.domain.git_peel`."""

from __future__ import annotations

import pytest

from tau.contracts.peel_git import InvalidPeelInputError
from tau.domain.git_peel import (
    resolve_trunk_and_base,
    summarize_peel_status,
    validate_branch_name,
    validate_commit_message,
    validate_paths,
)


def test_validate_branch_name_trims_and_rejects_blank_or_whitespace() -> None:
    assert validate_branch_name(" peel-1 ", role="peel") == "peel-1"
    with pytest.raises(InvalidPeelInputError):
        validate_branch_name("   ", role="peel")
    with pytest.raises(InvalidPeelInputError):
        validate_branch_name("peel 1", role="peel")


def test_validate_paths_deduplicates_and_rejects_empty() -> None:
    assert validate_paths(("a.txt", " b.txt ", "a.txt", "")) == ("a.txt", "b.txt")
    with pytest.raises(InvalidPeelInputError):
        validate_paths(("", "   "))


def test_validate_commit_message_rejects_empty() -> None:
    assert validate_commit_message(" feat: peel ") == "feat: peel"
    with pytest.raises(InvalidPeelInputError):
        validate_commit_message("   ")


def test_resolve_trunk_and_base_uses_defaults_and_rejects_same_branch() -> None:
    assert resolve_trunk_and_base(None, None, current_branch="spike", default_branch="main") == (
        "spike",
        "main",
    )
    assert resolve_trunk_and_base(
        "feat/x", "develop", current_branch="spike", default_branch="main"
    ) == ("feat/x", "develop")
    with pytest.raises(InvalidPeelInputError):
        resolve_trunk_and_base(None, None, current_branch="main", default_branch="main")


def test_summarize_peel_status_sets_top_peel() -> None:
    empty = summarize_peel_status(trunk="spike", base="main", peels=(), remaining_paths=("a.txt",))
    assert empty.top_peel is None
    assert empty.remaining_paths == ("a.txt",)

    stacked = summarize_peel_status(
        trunk="spike", base="main", peels=("peel-1", "peel-2"), remaining_paths=()
    )
    assert stacked.top_peel == "peel-2"
