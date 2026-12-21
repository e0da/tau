"""Outbound port for GitHub repository branch rulesets (#665)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol


class Rulesets(Protocol):
    """Port for reading and reconciling GitHub repository branch rulesets."""

    def list_rulesets(self, repo: str) -> list[dict[str, Any]]: ...

    def get_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]: ...

    def create_ruleset(self, repo: str, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    def update_ruleset(
        self, repo: str, ruleset_id: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]: ...
