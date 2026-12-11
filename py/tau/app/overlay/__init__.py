"""Overlay actions (`overlay.sync`): generate the chain's user-level files (TEP-0002)."""

from __future__ import annotations

import sys
from pathlib import Path

from tau.adapters.config import GUARANTEES, default_keys
from tau.adapters.overlay_fs import FsOverlay
from tau.contracts.overlay import OverlayConflict, OverlayPort
from tau.domain.overlay import merge_config, parse_contribution, render_config

CONFLICT_EXIT = 4
NOT_FOUND_EXIT = 5


def sync(*, check: bool = False, validate: bool = False, store: OverlayPort | None = None) -> int:
    """Write tau's user-level config from the chain.

    With `check`, report drift from the written file (exit 1). With `validate`, only merge:
    refuse a conflict (exit 4) and write nothing, whatever this host's files hold (for CI).
    """
    overlay = store or FsOverlay.find(Path.cwd())
    if overlay is None:
        print("ERROR: not inside an overlay (no config/tau.toml above here).", file=sys.stderr)
        return NOT_FOUND_EXIT
    try:
        text = _render(overlay, host=not validate)
    except OverlayConflict as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return CONFLICT_EXIT
    drifted = not validate and overlay.generated() != text
    if drifted and check:
        print(
            "ERROR: the generated config differs from the chain; run `tau overlay sync`.",
            file=sys.stderr,
        )
        return 1
    if drifted:
        overlay.write_generated(text)
    return 0


def _render(overlay: OverlayPort, *, host: bool) -> str:
    chain = [parse_contribution(overlay.repo, overlay.contribution())]
    if host:
        chain.append(parse_contribution("this host", overlay.host()))
    reasons = {k: v for layer in chain for k, v in layer.overrides.items()}
    return render_config(merge_config(default_keys(), chain, base_guarantees=GUARANTEES), reasons)
