"""TEP-2's config merge: keys are a registry, tau's values are defaults an overlay overrides
only by declaring it with a reason."""

from __future__ import annotations

import itertools
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tau.contracts.overlay import ConfigContribution, OverlayConflict
from tau.domain.overlay import merge_config

BASE = frozenset({"pr.review_principal", "bus.url", "rex.block"})

names = st.text(alphabet="abcdefgh", min_size=1, max_size=4)


def contribution(
    repo: str, values: dict[str, object], overrides: dict[str, str] | None = None
) -> ConfigContribution:
    return ConfigContribution(repo=repo, values=values, overrides=overrides or {})


def test_a_declared_override_of_a_base_default_takes_effect() -> None:
    top = contribution(
        "top",
        {"pr.review_principal": "principal.custom_review"},
        {"pr.review_principal": "our App"},
    )
    assert merge_config(BASE, [top], base_guarantees={}) == {
        "pr.review_principal": "principal.custom_review"
    }


def test_an_undeclared_override_of_a_base_default_is_refused() -> None:
    top = contribution("top", {"pr.review_principal": "principal.custom_review"})
    with pytest.raises(OverlayConflict, match=re.escape("pr.review_principal")):
        merge_config(BASE, [top], base_guarantees={})


def test_an_override_needs_a_reason() -> None:
    top = contribution("top", {"bus.url": "nats://x"}, {"bus.url": "  "})
    with pytest.raises(OverlayConflict, match="reason"):
        merge_config(BASE, [top], base_guarantees={})


def test_a_declared_override_of_nothing_is_refused() -> None:
    top = contribution("top", {}, {"bus.url": "stale"})
    with pytest.raises(OverlayConflict, match=re.escape("bus.url")):
        merge_config(BASE, [top], base_guarantees={})


@given(st.lists(names, min_size=1, max_size=4, unique=True))
def test_disjoint_new_keys_merge_the_same_in_every_order(namespaces: list[str]) -> None:
    layers = [contribution(ns, {f"{ns}.key": ns}) for ns in namespaces]
    results = [
        merge_config(BASE, list(order), base_guarantees={})
        for order in itertools.permutations(layers)
    ]
    assert all(r == results[0] for r in results)
    assert results[0] == {f"{ns}.key": ns for ns in namespaces}


@given(names, names)
def test_two_overlays_adding_one_key_are_refused_in_every_order(a: str, b: str) -> None:
    first, second = contribution(a, {"shared.key": 1}), contribution(b + "_", {"shared.key": 2})
    for order in ([first, second], [second, first]):
        with pytest.raises(OverlayConflict, match=re.escape("shared.key")):
            merge_config(BASE, order, base_guarantees={})


@given(st.lists(names, max_size=3, unique=True))
def test_the_base_is_ignorant_of_overlays_that_only_add_keys(namespaces: list[str]) -> None:
    layers = [contribution(ns, {f"{ns}.key": 1}) for ns in namespaces]
    merged = merge_config(BASE, layers, base_guarantees={})
    assert not set(merged) & BASE


def guaranteed(
    repo: str,
    values: dict[str, object],
    guarantees: dict[str, str],
    overrides: dict[str, str] | None = None,
) -> ConfigContribution:
    return ConfigContribution(
        repo=repo, values=values, overrides=overrides or {}, guarantees=guarantees
    )


def test_a_guarantee_in_a_middle_ring_refuses_an_inner_override_naming_that_ring() -> None:
    middle = guaranteed("middle", {"team.size": 3}, {"team.size": "fixed by the team charter"})
    inner = contribution("inner", {"team.size": 4}, {"team.size": "bigger here"})
    with pytest.raises(OverlayConflict, match=r"team\.size.*guaranteed by middle"):
        merge_config(BASE, [middle, inner], base_guarantees={})


def test_a_ring_may_promote_an_inherited_policy_to_a_guarantee() -> None:
    middle = guaranteed(
        "middle",
        {"bus.url": "nats://hub"},
        {"bus.url": "every machine joins the hub"},
        {"bus.url": "joins the shared hub"},
    )
    assert merge_config(BASE, [middle], base_guarantees={}) == {"bus.url": "nats://hub"}
    inner = contribution("inner", {"bus.url": "nats://other"}, {"bus.url": "mine"})
    with pytest.raises(OverlayConflict, match="guaranteed by middle"):
        merge_config(BASE, [middle, inner], base_guarantees={})


def test_a_tau_guarantee_refuses_every_overlay() -> None:
    top = contribution("top", {"rex.block": "x"}, {"rex.block": "reason"})
    with pytest.raises(OverlayConflict, match="guaranteed by tau"):
        merge_config(BASE, [top], base_guarantees={"rex.block": "a pane is per process"})


def test_a_guarantee_of_an_unknown_key_is_refused() -> None:
    top = guaranteed("top", {}, {"no.such": "typo"})
    with pytest.raises(OverlayConflict, match=r"no\.such"):
        merge_config(BASE, [top], base_guarantees={})
