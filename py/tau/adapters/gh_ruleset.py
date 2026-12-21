"""GitHub CLI adapter for repository branch rulesets (#665)."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping
from typing import Any, cast

from tau.adapters.config import subprocess_env

_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]+$")


class RulesetAdapterError(RuntimeError):
    """Raised when a GitHub ruleset API call fails or receives an invalid repo slug."""


def _validate_repo(repo: str) -> str:
    if not _REPO_RE.fullmatch(repo):
        raise RulesetAdapterError(f"Expected GitHub repository in owner/name form, got {repo!r}.")
    _, name = repo.split("/", 1)
    if name in (".", "..") or ".." in name:
        raise RulesetAdapterError(f"Invalid GitHub repository name in {repo!r}.")
    return repo


def _validate_ruleset_id(ruleset_id: object) -> int:
    if isinstance(ruleset_id, bool) or not isinstance(ruleset_id, int) or ruleset_id <= 0:
        raise RulesetAdapterError(f"ruleset_id must be a positive integer, got {ruleset_id!r}.")
    return ruleset_id


class GhRulesets:
    """`Rulesets` adapter backed by `gh api repos/{owner}/{repo}/rulesets`."""

    def __init__(
        self,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self._run = run

    def _env(self) -> dict[str, str]:
        return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})

    def _api(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: Mapping[str, Any] | None = None,
    ) -> object:
        argv = ["gh", "api", path, "--method", method]
        stdin_text: str | None = None
        if payload is not None:
            argv.extend(["--input", "-"])
            stdin_text = json.dumps(dict(payload))
        try:
            res = self._run(
                argv,
                input=stdin_text,
                text=True,
                capture_output=True,
                env=self._env(),
                check=True,
            )
            return json.loads(res.stdout) if res.stdout.strip() else {}
        except subprocess.CalledProcessError as err:
            raise RulesetAdapterError(
                f"GitHub rulesets API {method} {path} failed: {err.stderr.strip()}"
            ) from err
        except json.JSONDecodeError as err:
            raise RulesetAdapterError(
                f"Invalid JSON response from GitHub rulesets API {method} {path}."
            ) from err

    def list_rulesets(self, repo: str) -> list[dict[str, Any]]:
        slug = _validate_repo(repo)
        raw = self._api(f"repos/{slug}/rulesets")
        if not isinstance(raw, list):
            raise RulesetAdapterError(f"Expected list of rulesets for {slug}.")
        return [
            cast(dict[str, Any], item) for item in cast(list[object], raw) if isinstance(item, dict)
        ]

    def get_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]:
        slug = _validate_repo(repo)
        rid = _validate_ruleset_id(ruleset_id)
        raw = self._api(f"repos/{slug}/rulesets/{rid}")
        if not isinstance(raw, dict):
            raise RulesetAdapterError(f"Expected ruleset object for {slug}#{rid}.")
        return cast(dict[str, Any], raw)

    def create_ruleset(self, repo: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        slug = _validate_repo(repo)
        raw = self._api(f"repos/{slug}/rulesets", method="POST", payload=payload)
        if not isinstance(raw, dict):
            raise RulesetAdapterError(f"Expected created ruleset object for {slug}.")
        return cast(dict[str, Any], raw)

    def update_ruleset(
        self, repo: str, ruleset_id: int, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        slug = _validate_repo(repo)
        rid = _validate_ruleset_id(ruleset_id)
        raw = self._api(f"repos/{slug}/rulesets/{rid}", method="PUT", payload=payload)
        if not isinstance(raw, dict):
            raise RulesetAdapterError(f"Expected updated ruleset object for {slug}#{rid}.")
        return cast(dict[str, Any], raw)
