"""In-memory fake for the `system_model` port."""

from __future__ import annotations

from pathlib import Path

from tau.contracts.system_model import ExtractedFact, SystemModel


class FakeSystemModelPort:
    """In-memory `SystemModelPort` for unit tests and conformance."""

    def __init__(
        self,
        *,
        model: SystemModel | None = None,
        facts: tuple[ExtractedFact, ...] = (),
    ) -> None:
        self._model = model or SystemModel()
        self._facts = facts

    def load_model(self, repo_root: Path | None = None) -> SystemModel:
        return self._model

    def extract_facts(
        self,
        model: SystemModel,
        repo_root: Path | None = None,
    ) -> tuple[ExtractedFact, ...]:
        return self._facts
