"""The overlay chain's config merge (TEP-0002, config and flags).

Keys form a registry: a repo adds keys, and setting a key that a repo beneath it already
holds, tau's included, is a default override it must declare with a reason. tau's own
values stay in tau; the merge returns only what the chain contributes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from tau.contracts.overlay import ConfigContribution, OverlayConflict


def _check_declarations(layer: ConfigContribution) -> None:
    for kind, declared in (("an override", layer.overrides), ("a guarantee", layer.guarantees)):
        for key, reason in declared.items():
            if not reason.strip():
                raise OverlayConflict(f"{layer.repo} declares {kind} of {key} without a reason")
    for key in layer.overrides:
        if key not in layer.values:
            raise OverlayConflict(f"{layer.repo} declares an override of {key} but sets none")


def merge_config(
    base_keys: frozenset[str],
    chain: Iterable[ConfigContribution],
    *,
    base_guarantees: Mapping[str, str],
) -> dict[str, object]:
    """Merge contributions in chain order, outermost first; refuse anything undeclared.

    A key is a policy unless a ring has guaranteed it; a guaranteed key refuses every ring
    inside the one that guaranteed it, declared override or not.
    """
    owner = dict.fromkeys(base_keys, "tau")
    frozen = dict.fromkeys(base_guarantees, "tau")
    merged: dict[str, object] = {}
    for layer in chain:
        _check_declarations(layer)
        for key, value in layer.values.items():
            if key in frozen:
                raise OverlayConflict(
                    f"{layer.repo} sets {key}, which is guaranteed by {frozen[key]}"
                )
            beneath = owner.get(key)
            if beneath is not None and key not in layer.overrides:
                raise OverlayConflict(
                    f"{layer.repo} sets {key}, which {beneath} holds, without declaring an override"
                )
            if beneath is None and key in layer.overrides:
                raise OverlayConflict(f"{layer.repo} declares an override of {key}, which is new")
            owner.setdefault(key, layer.repo)
            merged[key] = value
        for key in layer.guarantees:
            if key not in owner:
                raise OverlayConflict(f"{layer.repo} guarantees {key}, which no ring defines")
            frozen.setdefault(key, layer.repo)
    return merged
