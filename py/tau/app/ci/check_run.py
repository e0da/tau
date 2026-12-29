"""`ci.check_run`: post a check run as the review App, and check the latest one is fresh."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tau.adapters.gh_app import review_token
from tau.adapters.gh_check_run import GhCheckRuns
from tau.contracts.ci import CheckRuns
from tau.domain.ci_check_run import freshest, staleness

STALE_EXIT = 1
NOT_FOUND_EXIT = 5
AUTH_REQUIRED_EXIT = 6


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class Ports:
    """What a check-run action touches; tests pass fakes."""

    checks: CheckRuns = field(default_factory=GhCheckRuns)
    token: Callable[[], str | None] | None = None
    now: Callable[[], datetime] = _now


def _no_token() -> int:
    print(
        "ERROR: review App token is unavailable (broker unset or denied request); "
        "refusing to fall back to personal credentials.",
        file=sys.stderr,
    )
    return AUTH_REQUIRED_EXIT


def create(
    *,
    repo: str,
    sha: str,
    name: str,
    conclusion: str,
    summary_file: Path | None = None,
    ports: Ports | None = None,
) -> int:
    """Post a completed check run on `sha` as the review App."""
    ports = ports or Ports()
    secret = ports.token() if ports.token is not None else review_token(repo)
    if secret is None:
        return _no_token()
    summary = summary_file.read_text(encoding="utf-8") if summary_file else ""
    fields = {
        "head_sha": sha,
        "name": name,
        "status": "completed",
        "conclusion": conclusion,
        "output[title]": f"{name}: {conclusion}",
        "output[summary]": summary,
    }
    return ports.checks.create(repo, token=secret, fields=fields)


def check(
    *,
    repo: str,
    ref: str,
    name: str,
    max_age_hours: float,
    ports: Ports | None = None,
) -> int:
    """Exit 0 when a check run named `name` completed within the budget on `ref`'s head or any
    commit of `ref` from inside the budget, so a merge after the run does not make it stale."""
    ports = ports or Ports()
    secret = ports.token() if ports.token is not None else review_token(repo)
    if secret is None:
        return _no_token()
    now, budget = ports.now(), timedelta(hours=max_age_hours)
    latest = freshest(ports.checks.runs(repo, ref=ref, name=name, token=secret, since=now - budget))
    reason = staleness(latest, now=now, max_age=budget, name=name)
    if reason is None:
        return 0
    print(f"{repo}@{ref} {name!r}: {reason}", file=sys.stderr)
    return NOT_FOUND_EXIT if latest is None else STALE_EXIT
