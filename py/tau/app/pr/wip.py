"""`pr.wip.check`: count open PR units per repo (each stack counts once) against the WIP cap."""

from __future__ import annotations

from tau.contracts.pr import Pulls
from tau.domain.pr_state import DEFAULT_WIP_CAP, WipStatus, wip_status


def check(*, pulls: Pulls, cap: int = DEFAULT_WIP_CAP) -> WipStatus:
    """Count open PR units for the repo and check waiting units against `cap`."""
    return wip_status(pulls.open_prs(), cap=cap)
