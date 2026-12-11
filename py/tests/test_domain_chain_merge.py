"""The merged model across an overlay chain (TEP-0010 rollout step 3, TEP-0002 OI1-OI4)."""

from itertools import permutations

import pytest

from tau.domain.architecture import ChainConflict, Contribution, merge

BASE = Contribution(
    "tau",
    {"ports": {"git": {"default": "cli"}}, "paths": {"port": "contracts/{port}.py"}},
    locks=frozenset({"ports.git"}),
)


def test_an_overlay_adds_entries_to_the_open_registries() -> None:
    overlay = Contribution(
        "ov", {"ports": {"kb": {}}, "layers": {"jobs": {}}, "roots": {"plan": {}}}
    )
    merged = merge([BASE, overlay])
    assert set(merged["ports"]) == {"git", "kb"}
    assert (set(merged["layers"]), set(merged["roots"])) == ({"jobs"}, {"plan"})
    assert merged["paths"] == {"port": "contracts/{port}.py"}


def test_the_base_alone_is_unchanged_by_merging() -> None:
    """OI4: the base's model doesn't depend on any overlay."""
    assert merge([BASE])["ports"] == {"git": {"default": "cli"}}


def test_an_undeclared_clash_names_both_repos() -> None:
    with pytest.raises(ChainConflict, match=r"ports\.git is contributed by tau and ov"):
        merge([BASE, Contribution("ov", {"ports": {"git": {}}})])


def test_a_declared_override_replaces_an_unlocked_entry() -> None:
    base = Contribution("tau", {"ports": {"bus": {"default": "nats"}}})
    overlay = Contribution("ov", {"ports": {"bus": {"default": "mine"}}}, {"ports.bus": "local"})
    assert merge([base, overlay])["ports"]["bus"] == {"default": "mine"}


def test_a_locked_entry_cannot_be_overridden() -> None:
    overlay = Contribution("ov", {"ports": {"git": {}}}, {"ports.git": "want my own"})
    with pytest.raises(ChainConflict, match=r"ov overrides ports\.git, locked by tau"):
        merge([BASE, overlay])


def test_an_override_of_nothing_is_refused() -> None:
    with pytest.raises(ChainConflict, match=r"overrides ports\.ghost, which nothing beneath has"):
        merge([BASE, Contribution("ov", {}, {"ports.ghost": "why"})])


def test_disjoint_contributions_merge_the_same_in_any_order() -> None:
    """OI2: registries are order-free when no two repos share an entry."""
    repos = [
        Contribution("a", {"ports": {"x": {}}}),
        Contribution("b", {"ports": {"y": {}}, "programs": {"p": {}}}),
        Contribution("c", {"roots": {"r": {}}}),
    ]
    assert len({repr(merge(list(order))) for order in permutations(repos)}) == 1
