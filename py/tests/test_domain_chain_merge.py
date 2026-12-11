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


def test_an_undeclared_clash_is_refused_in_every_order() -> None:
    """OI2 and OI3: a clash with no declared override is refused, naming both repos."""
    overlay = Contribution("ov", {"ports": {"git": {}}})
    with pytest.raises(ChainConflict, match=r"ports\.git is contributed by tau and ov"):
        merge([BASE, overlay])
    with pytest.raises(ChainConflict, match=r"ports\.git is contributed by ov and tau"):
        merge([overlay, BASE])


def test_a_declared_override_replaces_an_unlocked_entry() -> None:
    base = Contribution("tau", {"ports": {"bus": {"default": "nats"}}})
    overlay = Contribution("ov", {"ports": {"bus": {"default": "mine"}}}, {"ports.bus": "local"})
    assert merge([base, overlay])["ports"]["bus"] == {"default": "mine"}


def test_a_locked_entry_cannot_be_overridden() -> None:
    overlay = Contribution("ov", {"ports": {"git": {}}}, {"ports.git": "want my own"})
    later = Contribution("up", {}, locks=frozenset({"ports.git"}))
    with pytest.raises(ChainConflict, match=r"ov overrides ports\.git, locked by tau"):
        merge([BASE, later, overlay])


def test_an_override_of_nothing_is_refused_even_with_an_entry() -> None:
    overlay = Contribution("ov", {"ports": {"ghost": {}}}, {"ports.ghost": "why"})
    with pytest.raises(ChainConflict, match=r"overrides ports\.ghost, which nothing beneath has"):
        merge([BASE, overlay])


def test_an_override_without_a_reason_is_refused() -> None:
    base = Contribution("tau", {"ports": {"bus": {}}})
    overlay = Contribution("ov", {"ports": {"bus": {"default": "x"}}}, {"ports.bus": "  "})
    with pytest.raises(ChainConflict, match=r"overrides ports\.bus without a reason"):
        merge([base, overlay])


def test_an_override_with_no_entry_is_refused() -> None:
    base = Contribution("tau", {"ports": {"bus": {}}})
    with pytest.raises(ChainConflict, match=r"overrides ports\.bus but gives no entry"):
        merge([base, Contribution("ov", {}, {"ports.bus": "why"})])


def test_every_part_merges_the_same_way_paths_included() -> None:
    """No part is taken silently from the first repo: paths and languages are registries too."""
    with pytest.raises(ChainConflict, match=r"paths\.port is contributed by tau and ov"):
        merge([BASE, Contribution("ov", {"paths": {"port": "ports/{port}.py"}})])
    moved = Contribution("ov", {"paths": {"port": "ports/{port}.py"}}, {"paths.port": "ours"})
    assert merge([BASE, moved])["paths"]["port"] == "ports/{port}.py"
    a, b = (
        Contribution("a", {"languages": {"py": {}}}),
        Contribution("b", {"languages": {"ex": {}}}),
    )
    assert merge([a, b]) == merge([b, a])


def test_disjoint_contributions_merge_the_same_in_any_order() -> None:
    """OI2: registries are order-free when no two repos share an entry."""
    repos = [
        Contribution("a", {"ports": {"x": {}}}),
        Contribution("b", {"ports": {"y": {}}, "programs": {"p": {}}}),
        Contribution("c", {"roots": {"r": {}}}),
    ]
    assert len({repr(merge(list(order))) for order in permutations(repos)}) == 1
