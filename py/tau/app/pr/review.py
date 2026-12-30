"""`pr.review`: post a PR review or `tau / review` check run as the review App (#420, #665)."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from tau.contracts.ci import CheckRuns
from tau.contracts.pr_review import ReviewPoster
from tau.contracts.system_model import SystemModelPort
from tau.domain.attack_lenses import select_attack_lenses
from tau.domain.pr_gate import REVIEW_CHECK_NAME, check_review_authority
from tau.domain.verdict_record import validate_verdict_record

AUTH_REQUIRED_EXIT = 6
VALID_EVENTS = frozenset({"APPROVE", "REQUEST_CHANGES", "COMMENT"})


@dataclass(frozen=True, slots=True)
class ReviewPorts:
    """What a PR review action touches; wired at composition and faked in tests."""

    reviews: ReviewPoster
    token: Callable[[], str | None]
    checks: CheckRuns | None = None


def _no_token() -> int:
    print(
        "ERROR: review App token is unavailable (broker unset or blank token); "
        "refusing to fall back to personal credentials.",
        file=sys.stderr,
    )
    return AUTH_REQUIRED_EXIT


def _post_review_check_run(
    *,
    checks: CheckRuns,
    repo: str,
    commit_id: str,
    token: str,
    conclusion: str,
    body: str,
) -> int:
    fields = {
        "head_sha": commit_id,
        "name": REVIEW_CHECK_NAME,
        "status": "completed",
        "conclusion": conclusion,
        "output[title]": f"{REVIEW_CHECK_NAME}: {conclusion}",
        "output[summary]": body,
    }
    rc = checks.create(repo, token=token, fields=fields)
    if rc == 0:
        print(
            f"Posted check-run '{REVIEW_CHECK_NAME}' (conclusion={conclusion}) "
            f"on {repo}@{commit_id[:12]}"
        )
    return rc


def _post_pr_review(  # noqa: PLR0913
    *,
    reviews: ReviewPoster,
    repo: str,
    pr_number: int,
    commit_id: str,
    token: str,
    event: str,
    body: str,
) -> int:
    rc = reviews.create(repo, pr_number, token=token, commit_id=commit_id, event=event, body=body)
    if rc == 0:
        print(f"Posted PR review ({event}) on {repo}#{pr_number}@{commit_id[:12]}")
    return rc


def _create_as_check_run(  # noqa: PLR0913
    *,
    repo: str,
    pr_number: int,
    commit_id: str,
    event: str,
    body: str,
    secret: str,
    ports: ReviewPorts,
) -> int:
    if event == "COMMENT":
        return _post_pr_review(
            reviews=ports.reviews,
            repo=repo,
            pr_number=pr_number,
            commit_id=commit_id,
            token=secret,
            event=event,
            body=body,
        )
    if ports.checks is None:
        print("ERROR: CheckRuns port is not configured for --check-run.", file=sys.stderr)
        return 1
    if event == "APPROVE":
        return _post_review_check_run(
            checks=ports.checks,
            repo=repo,
            commit_id=commit_id,
            token=secret,
            conclusion="success",
            body=body,
        )
    review_rc = _post_pr_review(
        reviews=ports.reviews,
        repo=repo,
        pr_number=pr_number,
        commit_id=commit_id,
        token=secret,
        event=event,
        body=body,
    )
    check_rc = _post_review_check_run(
        checks=ports.checks,
        repo=repo,
        commit_id=commit_id,
        token=secret,
        conclusion="failure",
        body=body,
    )
    return review_rc if review_rc != 0 else check_rc


def _validate_approve_verdict_record(  # noqa: PLR0913
    *,
    body: str,
    pr_number: int,
    commit_id: str,
    pr_author: str | None,
    expected_reviewer: str | None,
    pr_body: str | None,
    touched_paths: Sequence[str] | None,
    system_model: SystemModelPort | None,
) -> tuple[str, ...]:
    required_lenses = ()
    requires_red_team = False
    if touched_paths is not None:
        loaded = system_model.load_model() if system_model is not None else None
        selection = select_attack_lenses(touched_paths, model=loaded)
        required_lenses = selection.lens_ids
        requires_red_team = selection.requires_red_team
    return validate_verdict_record(
        body,
        pr_number=pr_number,
        head_sha=commit_id,
        pr_author=pr_author,
        expected_reviewer=expected_reviewer,
        pr_body=pr_body,
        required_lenses=required_lenses,
        requires_red_team=requires_red_team,
        require_approve=True,
    )


def create(  # noqa: PLR0911, PLR0913
    *,
    repo: str,
    pr_number: int,
    commit_id: str,
    event: str,
    body: str = "",
    as_check_run: bool = False,
    authority_mode: str = "three_principal",
    pr_author: str | None = None,
    expected_reviewer: str | None = None,
    pr_body: str | None = None,
    touched_paths: Sequence[str] | None = None,
    system_model: SystemModelPort | None = None,
    ports: ReviewPorts,
) -> int:
    """Post a PR review or `tau / review` Check Run on `commit_id` as the review App."""
    if event not in VALID_EVENTS:
        raise ValueError(
            f"Unsupported review event {event!r}; expected one of {sorted(VALID_EVENTS)}"
        )
    authority_err = check_review_authority(
        event=event,
        authority_mode=authority_mode,
        as_check_run=as_check_run,
    )
    if authority_err is not None:
        print(f"ERROR: {authority_err}", file=sys.stderr)
        return 1
    if event == "APPROVE" and (as_check_run or authority_mode == "review_quorum"):
        record_errors = _validate_approve_verdict_record(
            body=body,
            pr_number=pr_number,
            commit_id=commit_id,
            pr_author=pr_author,
            expected_reviewer=expected_reviewer,
            pr_body=pr_body,
            touched_paths=touched_paths,
            system_model=system_model,
        )
        if record_errors:
            for err in record_errors:
                print(f"ERROR: verdict record rejected: {err}", file=sys.stderr)
            return 1
    secret = ports.token()
    if secret is None:
        return _no_token()
    if as_check_run:
        return _create_as_check_run(
            repo=repo,
            pr_number=pr_number,
            commit_id=commit_id,
            event=event,
            body=body,
            secret=secret,
            ports=ports,
        )
    return _post_pr_review(
        reviews=ports.reviews,
        repo=repo,
        pr_number=pr_number,
        commit_id=commit_id,
        token=secret,
        event=event,
        body=body,
    )
