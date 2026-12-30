"""`pr.review`: post a PR review or `tau / review` check run as the review App (#420, #665)."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from tau.adapters.gh_pr import origin_repo_slug
from tau.contracts.ci import CheckRuns
from tau.contracts.pr import PullRequest
from tau.contracts.pr_review import ReviewPoster
from tau.contracts.system_model import (
    SystemModel,
    SystemModelNotFoundError,
    SystemModelPort,
)
from tau.domain.attack_lenses import select_attack_lenses
from tau.domain.pr_gate import (
    REVIEW_CHECK_NAME,
    check_review_authority,
    optional_system_model_checkout_error,
)
from tau.domain.verdict_record import validate_verdict_record

AUTH_REQUIRED_EXIT = 6
VALID_EVENTS = frozenset({"APPROVE", "REQUEST_CHANGES", "COMMENT"})


@dataclass(frozen=True, slots=True)
class ReviewPorts:
    """What a PR review action touches; wired at composition and faked in tests."""

    reviews: ReviewPoster
    token: Callable[[], str | None]
    checks: CheckRuns | None = None
    pr_reader: Callable[[int, str], PullRequest] | None = None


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


def _load_review_system_model(
    system_model: SystemModelPort | None,
    *,
    authority_mode: str,
    target_repo: str | None = None,
) -> SystemModel | None:
    if system_model is None:
        return None
    if authority_mode == "review_quorum":
        return system_model.load_model()
    try:
        return system_model.load_model()
    except SystemModelNotFoundError as exc:
        err = optional_system_model_checkout_error(
            local_repo_slug=origin_repo_slug(),
            target_repo=target_repo,
            detail=str(exc),
        )
        if err is not None:
            raise RuntimeError(err) from exc
        return None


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
    authority_mode: str = "three_principal",
    repo: str | None = None,
) -> tuple[str, ...]:
    required_lenses = ()
    requires_red_team = False
    if touched_paths is not None:
        try:
            loaded = _load_review_system_model(
                system_model,
                authority_mode=authority_mode,
                target_repo=repo,
            )
        except RuntimeError as exc:
            return (str(exc),)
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


def _resolve_pr_metadata(
    *,
    pr_number: int,
    secret: str,
    pr_author: str | None,
    pr_body: str | None,
    touched_paths: Sequence[str] | None,
    pr_reader: Callable[[int, str], PullRequest] | None,
) -> tuple[tuple[str | None, str | None, Sequence[str] | None] | None, str | None]:
    if pr_reader is None or (
        pr_author is not None and pr_body is not None and touched_paths is not None
    ):
        return (pr_author, pr_body, touched_paths), None
    try:
        pr = pr_reader(pr_number, secret)
    except Exception as exc:
        return (
            None,
            f"PR #{pr_number}: failed to fetch PR metadata for APPROVE verdict validation: {exc}",
        )
    paths = tuple(str(e.get("path") or "") for e in pr.files if e.get("path"))
    return (
        pr_author if pr_author is not None else pr.author_login,
        pr_body if pr_body is not None else pr.body,
        touched_paths if touched_paths is not None else paths,
    ), None


def _check_approve_verdict_record(  # noqa: PLR0913
    *,
    repo: str,
    pr_number: int,
    commit_id: str,
    body: str,
    secret: str,
    pr_author: str | None,
    expected_reviewer: str | None,
    pr_body: str | None,
    touched_paths: Sequence[str] | None,
    system_model: SystemModelPort | None,
    pr_reader: Callable[[int, str], PullRequest] | None,
    authority_mode: str = "three_principal",
) -> int:
    resolved, fetch_err = _resolve_pr_metadata(
        pr_number=pr_number,
        secret=secret,
        pr_author=pr_author,
        pr_body=pr_body,
        touched_paths=touched_paths,
        pr_reader=pr_reader,
    )
    if fetch_err is not None or resolved is None:
        print(f"ERROR: {fetch_err}", file=sys.stderr)
        return 1
    eff_author, eff_body, eff_paths = resolved
    record_errors = _validate_approve_verdict_record(
        body=body,
        pr_number=pr_number,
        commit_id=commit_id,
        pr_author=eff_author,
        expected_reviewer=expected_reviewer,
        pr_body=eff_body,
        touched_paths=eff_paths,
        system_model=system_model,
        authority_mode=authority_mode,
        repo=repo,
    )
    if record_errors:
        for err in record_errors:
            print(f"ERROR: verdict record rejected: {err}", file=sys.stderr)
        return 1
    return 0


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
    secret = ports.token()
    if secret is None:
        return _no_token()
    if event == "APPROVE" and (as_check_run or authority_mode == "review_quorum"):
        rc = _check_approve_verdict_record(
            repo=repo,
            pr_number=pr_number,
            commit_id=commit_id,
            body=body,
            secret=secret,
            pr_author=pr_author,
            expected_reviewer=expected_reviewer,
            pr_body=pr_body,
            touched_paths=touched_paths,
            system_model=system_model,
            pr_reader=ports.pr_reader,
            authority_mode=authority_mode,
        )
        if rc != 0:
            return rc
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
