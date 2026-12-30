"""Resource-oriented PR actions (`pr.ready`, `pr.merge`) over GitHub's own verdicts."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.system_model.repo_extractor import load_optional_system_model
from tau.contracts.broker import AutoMergeChecker
from tau.contracts.ci import CheckRuns
from tau.contracts.git import Git, GitError
from tau.contracts.journal import EventStreamFn, GithubWakeEvent, JournalError
from tau.contracts.pr import (
    DraftRequiredError,
    Forge,
    NewPR,
    PrBodyReader,
    PRCreator,
    PullRequest,
    Pulls,
    RequiredCheck,
    StackMembership,
    WipCapError,
)
from tau.contracts.system_model import (
    SystemModel,
    SystemModelPort,
)
from tau.domain.attack_lenses import (
    DEFAULT_TRUST_BOUNDARY,
    AttackLensBrief,
    attack_lens_brief_payload,
    format_attack_lens_brief,
    select_attack_lenses,
    select_cross_model_reviewers,
)
from tau.domain.decision_scorecard import (
    DecisionScorecardError,
    detect_scorecard_format,
    evaluate_decision_scorecard,
    parse_decision_scorecard,
    render_decision_scorecard_json,
    render_decision_scorecard_text,
)
from tau.domain.event_watch import (
    PR_WATCH_EVENT_TYPES,
    WATCH_TIMEOUT_EXIT,
    extract_pr_number,
    format_watch_event_line,
    format_watch_event_payload,
    matches_watch_filter,
    normalize_watch_wakes,
    should_recheck_pr_policy,
    validate_watch_args,
)
from tau.domain.pr_gate import (
    DEFAULT_PR_BODY_PROFILE,
    DEFAULT_REVIEW_POLICY_ID,
    POLICY_CHECK_NAME,
    PROTECTED_BASE,
    VALID_AUTHORITY_MODES,
    approved_commits,
    evaluate_pr,
    evaluate_ready_guard,
    evaluate_review_packet,
    merge_state_error,
    policy_verdict_principals,
    pr_body_errors,
    pr_to_review_snapshot,
    ready_mergeability_error,
    require_draft_pr,
    validate_pr_verdict_record,
    verify_fix_claim,
)
from tau.domain.pr_readiness import evaluate_readiness_table, format_readiness_table
from tau.domain.pr_state import DEFAULT_WIP_CAP, wip_status
from tau.domain.review_policy import (
    PolicyEvaluation,
    evaluate_draft_to_ready,
    evaluate_ready_to_merge,
    render_policy_summary,
)
from tau.domain.spine_gate import evaluate_gate_c
from tau.domain.stack import (
    check_single_stack,
    plan_auto_merge_pointer,
    pr_stack_membership_error,
)

_AUTH_REQUIRED_EXIT = 6
_VALID_POLICY_TRANSITIONS = frozenset({"draft_to_ready", "ready_to_merge"})


def _forge_for_authority(gh: Forge | None, authority_mode: str) -> Forge:
    if gh is None:
        raise RuntimeError(f"The integrator forge is required in {authority_mode} mode.")
    return gh


def _report(pr_number: int, errors: list[str]) -> None:
    for err in errors:
        print(f"ERROR: PR #{pr_number}: {err}", file=sys.stderr)


def _change_ids(git: Git, *, base: str, head: str, reviewed: str, commits: int) -> tuple[str, str]:
    """Patch-ids of the PR's own change at `reviewed` (its last `commits` commits) and at head."""
    for revision in (base, head, reviewed):
        if not git.has_commit(revision):
            git.fetch(revision)
    head_id = git.patch_id(git.merge_base(base, head), head)
    return git.patch_id(f"{reviewed}~{commits}", reviewed), head_id


def _same_patch(git: Git, *, base: str, head: str, reviewed: str, commits: int) -> bool:
    """True when the PR's change at `reviewed` equals head's.

    An empty change is never the same change: it would match any other empty change.
    """
    reviewed_id, head_id = _change_ids(
        git, base=base, head=head, reviewed=reviewed, commits=commits
    )
    return bool(head_id) and head_id == reviewed_id


def _same_change(pr: PullRequest, git: Git) -> frozenset[str]:
    """Approved commits of a stacked layer whose change equals the head's, so a restack keeps
    its approval. On main, GitHub's own stale-review dismissal already decides this."""
    if pr.base_ref_name == PROTECTED_BASE or not pr.base_ref_oid or pr.commit_count is None:
        return frozenset()
    same: set[str] = set()
    for reviewed in [c for c in dict.fromkeys(approved_commits(pr)) if c != pr.head_ref_oid]:
        try:
            if _same_patch(
                git,
                base=pr.base_ref_oid,
                head=pr.head_ref_oid,
                reviewed=reviewed,
                commits=pr.commit_count,
            ):
                same.add(reviewed)
        except GitError:
            continue
    return frozenset(same)


def sync(
    pr_number: int,
    *,
    gh: Forge | None = None,
    git: Git,
    authority_mode: str = "three_principal",
) -> int:
    """No-op under brokered authority modes; legacy approval carrying is removed."""
    _ = (pr_number, gh, git)
    if authority_mode not in VALID_AUTHORITY_MODES:
        raise ValueError(
            f"Unsupported authority_mode {authority_mode!r}; "
            f"expected one of {sorted(VALID_AUTHORITY_MODES)}"
        )
    return 0


def _load_optional_or_error(
    system_model: SystemModelPort | None,
    *,
    target_repo: str | None = None,
) -> tuple[SystemModel | None, str | None]:
    try:
        return load_optional_system_model(system_model, target_repo=target_repo), None
    except RuntimeError as exc:
        return None, str(exc)


def _evaluate(  # noqa: PLR0913
    pr: PullRequest,
    git: Git,
    *,
    allow_draft: bool,
    pr_number: int,
    authority_mode: str = "three_principal",
    system_model: SystemModelPort | None = None,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    principal_map: Mapping[str, str] | None = None,
    required_checks: Sequence[str | RequiredCheck] = (),
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    repo: str | None = None,
) -> list[str]:
    same_change = _same_change(pr, git)
    if authority_mode != "review_quorum":
        loaded_model, load_err = _load_optional_or_error(system_model, target_repo=repo)
        return (
            [load_err]
            if load_err is not None
            else evaluate_pr(
                pr,
                allow_draft=allow_draft,
                same_change=same_change,
                authority_mode=authority_mode,
                required_checks=required_checks,
                pr_number=pr_number,
                system_model=loaded_model,
                body_profile=body_profile,
            )
        )
    if system_model is None:
        return ["Model 0026 (review_quorum): system_model port is required."]
    model, load_err = _load_review_policy_from_model(system_model, policy_id)
    if load_err is not None or model is None:
        return [load_err or "failed to load review policy"]
    return evaluate_pr(
        pr,
        allow_draft=allow_draft,
        same_change=same_change,
        authority_mode=authority_mode,
        review_policy=model.review_policies[policy_id],
        review_groups=model.review_groups,
        principals=model.principals,
        principal_map=principal_map,
        required_checks=required_checks,
        pr_number=pr_number,
        system_model=model,
        body_profile=body_profile,
    )


def _check_fix_claim(fix_claim: str, *, commit: str | None, git: Git | None) -> int:
    if not commit:
        raise ValueError("pass commit when checking a fix claim")
    if git is None:
        raise ValueError("git port is required when checking a fix claim")
    changed_files = git.commit_files(commit)
    errors = verify_fix_claim(fix_claim, commit_sha=commit, changed_files=changed_files)
    for err in errors:
        print(f"ERROR: {err}", file=sys.stderr)
    return 1 if errors else 0


def _format_stack_check_error(exc: Exception) -> str:
    if isinstance(exc, subprocess.CalledProcessError):
        raw_stderr: object = exc.stderr
        if isinstance(raw_stderr, bytes):
            stderr = raw_stderr.decode("utf-8", errors="replace").strip()
        elif isinstance(raw_stderr, str):
            stderr = raw_stderr.strip()
        else:
            stderr = ""
        if stderr:
            return f"{exc}: {stderr}"
    return str(exc)


def _resolve_base_branch(
    pr_number: int | None,
    *,
    base_branch: str | None,
    repo: str | None,
    gh: Forge | None,
) -> tuple[str | None, str | None]:
    if base_branch is not None:
        return base_branch.strip(), None
    if pr_number is None:
        raise ValueError("pass pr_number or base_branch when checking stack membership")
    port = gh or SubprocessGh(repo=repo)
    try:
        return port.view_pr(pr_number).base_ref_name.strip(), None
    except Exception as exc:
        detail = _format_stack_check_error(exc)
        return None, f"PR #{pr_number}: failed to resolve PR base branch: {detail}"


def _check_stack_membership(
    pr_number: int | None,
    *,
    base_branch: str | None,
    default_branch: str = PROTECTED_BASE,
    repo: str | None = None,
    gh: Forge | None = None,
    stack_checker: StackMembership | None = None,
) -> int:
    effective_default = default_branch.strip() or PROTECTED_BASE
    effective_base, resolve_err = _resolve_base_branch(
        pr_number, base_branch=base_branch, repo=repo, gh=gh
    )
    if resolve_err is not None or effective_base is None:
        print(f"ERROR: {resolve_err}", file=sys.stderr)
        return 1
    if effective_base == effective_default:
        return 0
    in_stack = False
    if effective_base:
        if pr_number is None:
            raise ValueError("pass pr_number when checking stack membership for a non-default base")
        checker: StackMembership = stack_checker or SubprocessGh(repo=repo)
        try:
            in_stack = bool(checker.pr_stack_id(pr_number, repo=repo))
        except Exception as exc:
            detail = _format_stack_check_error(exc)
            print(
                f"ERROR: PR #{pr_number}: failed to verify GitHub Stack membership: {detail}",
                file=sys.stderr,
            )
            return 1
    err = pr_stack_membership_error(
        base_branch=effective_base,
        in_stack=in_stack,
        default_branch=effective_default,
        pr_number=pr_number,
    )
    if err is not None:
        print(f"ERROR: {err}", file=sys.stderr)
    return 1 if err is not None else 0


def _load_review_policy_from_model(
    system_model: SystemModelPort,
    policy_id: str,
) -> tuple[SystemModel | None, str | None]:
    try:
        model = system_model.load_model()
    except Exception as exc:
        return None, f"failed to load system model: {exc}"
    if policy_id not in model.review_policies:
        available = ", ".join(sorted(model.review_policies)) or "none"
        return None, f"unknown review policy {policy_id!r} (available: {available})"
    return model, None


def _ready_guard_errors(  # noqa: PLR0913
    pr: PullRequest,
    *,
    pr_number: int | None = None,
    same_change: frozenset[str],
    authority_mode: str,
    system_model: SystemModelPort | None,
    policy_id: str,
    principal_map: Mapping[str, str] | None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    repo: str | None = None,
) -> list[str]:
    if authority_mode != "review_quorum":
        loaded_model, load_err = _load_optional_or_error(system_model, target_repo=repo)
        return (
            [load_err]
            if load_err is not None
            else evaluate_ready_guard(
                pr,
                same_change=same_change,
                authority_mode=authority_mode,
                pr_number=pr_number,
                system_model=loaded_model,
                body_profile=body_profile,
            )
        )
    if system_model is None:
        return ["Model 0026 (review_quorum): system_model port is required for --ready-guard."]
    model, load_err = _load_review_policy_from_model(system_model, policy_id)
    if load_err is not None or model is None:
        return [load_err or "failed to load review policy"]
    return evaluate_ready_guard(
        pr,
        same_change=same_change,
        authority_mode=authority_mode,
        review_policy=model.review_policies[policy_id],
        review_groups=model.review_groups,
        principals=model.principals,
        principal_map=principal_map,
        pr_number=pr_number,
        system_model=model,
        body_profile=body_profile,
    )


def _check_ready_guard(  # noqa: PLR0913
    pr_number: int | None,
    *,
    repo: str | None = None,
    gh: Forge | None = None,
    git: Git | None = None,
    authority_mode: str = "three_principal",
    system_model: SystemModelPort | None = None,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    principal_map: Mapping[str, str] | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> int:
    if pr_number is None:
        raise ValueError("pass pr_number when checking PR ready guard")
    port = gh or SubprocessGh(repo=repo)
    try:
        pr = port.view_pr(pr_number)
    except Exception as exc:
        detail = _format_stack_check_error(exc)
        _report(pr_number, [f"failed to inspect PR readiness state: {detail}"])
        return 1
    same_change: frozenset[str] = _same_change(pr, git) if git is not None else frozenset()
    errors = _ready_guard_errors(
        pr,
        pr_number=pr_number,
        same_change=same_change,
        authority_mode=authority_mode,
        system_model=system_model,
        policy_id=policy_id,
        principal_map=principal_map,
        body_profile=body_profile,
        repo=repo,
    )
    if errors:
        _report(pr_number, errors)
        return 1
    return 0


def _policy_eval_payload(  # noqa: PLR0913
    *,
    pr_number: int,
    policy_id: str,
    head_sha: str,
    evaluation: PolicyEvaluation,
    summary: str,
    check_posted: bool | None = None,
    check_conclusion: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "pr_number": pr_number,
        "policy_id": policy_id,
        "transition": evaluation.transition,
        "head_sha": head_sha,
        "passed": evaluation.passed,
        "slots": [
            {
                "stage": slot.stage,
                "group": slot.group,
                "min_approvals": slot.min_approvals,
                "active": slot.active,
                "allow_overlap": slot.allow_overlap,
                "eligible_approvers": list(slot.eligible_approvers),
                "assigned_approvers": list(slot.assigned_approvers),
                "satisfied": slot.satisfied,
                "reason": slot.reason,
            }
            for slot in evaluation.slots
        ],
        "errors": list(evaluation.errors),
        "summary": summary,
    }
    if check_posted is not None:
        payload["check_posted"] = check_posted
    if check_conclusion is not None:
        payload["check_conclusion"] = check_conclusion
    return payload


def _validate_post_check_inputs(
    *,
    checks: CheckRuns | None,
    token: Callable[[], str | None] | None,
    repo: str,
    head_sha: str,
) -> tuple[str | None, int]:
    error: str | None = None
    code = 1
    secret: str | None = None
    if checks is None:
        error = "CheckRuns port is not configured for --post-check."
    elif not repo.strip():
        error = "repository slug is required for --post-check."
    elif not head_sha.strip():
        error = "PR head SHA is missing; cannot post policy check run."
    else:
        secret = token() if token is not None else None
        if not secret:
            error = (
                "review App token is unavailable (broker unset or denied request); "
                "refusing to fall back to personal credentials."
            )
            code = _AUTH_REQUIRED_EXIT
    if error is not None:
        print(f"ERROR: {error}", file=sys.stderr)
        return None, code
    return secret, 0


def _post_policy_check_run(  # noqa: PLR0913
    *,
    checks: CheckRuns | None,
    token: Callable[[], str | None] | None,
    repo: str,
    head_sha: str,
    evaluation: PolicyEvaluation,
    summary: str,
    as_json: bool,
) -> tuple[int, str]:
    secret, err_rc = _validate_post_check_inputs(
        checks=checks, token=token, repo=repo, head_sha=head_sha
    )
    if secret is None or checks is None:
        return err_rc, ""
    conclusion = "success" if evaluation.passed else "failure"
    fields = {
        "head_sha": head_sha,
        "name": POLICY_CHECK_NAME,
        "status": "completed",
        "conclusion": conclusion,
        "output[title]": f"{POLICY_CHECK_NAME}: {conclusion}",
        "output[summary]": summary,
    }
    rc = checks.create(repo, token=secret, fields=fields)
    if rc == 0 and not as_json:
        print(
            f"Posted check-run '{POLICY_CHECK_NAME}' (conclusion={conclusion}) "
            f"on {repo}@{head_sha[:12]}"
        )
    return rc, conclusion


def _evaluate_model_policy(
    model: SystemModel,
    *,
    policy_id: str,
    transition: str,
    pr: PullRequest,
    same_change: frozenset[str],
    principal_map: Mapping[str, str] | None,
) -> PolicyEvaluation:
    snapshot = pr_to_review_snapshot(
        pr,
        principal_map=principal_map,
        same_change_heads=same_change,
        ignore_in_progress=False,
    )
    policy = model.review_policies[policy_id]
    if transition == "draft_to_ready":
        return evaluate_draft_to_ready(
            policy, model.review_groups, snapshot, principals=model.principals
        )
    return evaluate_ready_to_merge(
        policy, model.review_groups, snapshot, principals=model.principals
    )


def _evaluate_policy_freshness(  # noqa: PLR0913
    pr: PullRequest,
    *,
    pr_number: int,
    model: SystemModel,
    policy_id: str,
    same_change: frozenset[str],
    body_profile: str,
    principal_map: Mapping[str, str] | None,
) -> list[str]:
    files = tuple(str(entry.get("path") or "") for entry in pr.files if entry.get("path"))
    allowed_principals = policy_verdict_principals(
        model.review_policies[policy_id], model.review_groups
    )
    errors = pr_body_errors(pr.body, changed_files=files, body_profile=body_profile)
    errors.extend(
        validate_pr_verdict_record(
            pr,
            pr_number=pr_number,
            system_model=model,
            changed_files=files,
            same_change=same_change,
            authority_mode="review_quorum",
            allowed_principals=allowed_principals,
            principal_map=principal_map,
        )
    )
    return errors


def _emit_policy_output(  # noqa: PLR0913
    *,
    pr_number: int,
    policy_id: str,
    head_sha: str,
    evaluation: PolicyEvaluation,
    summary: str,
    as_json: bool,
    check_posted: bool | None,
    check_conclusion: str | None,
) -> None:
    if as_json:
        payload = _policy_eval_payload(
            pr_number=pr_number,
            policy_id=policy_id,
            head_sha=head_sha,
            evaluation=evaluation,
            summary=summary,
            check_posted=check_posted,
            check_conclusion=check_conclusion,
        )
        print(json.dumps(payload, indent=2))
    else:
        print(summary)


def _maybe_post_policy_check(  # noqa: PLR0913
    *,
    pr_number: int,
    post_check: bool,
    head_sha: str,
    checks: CheckRuns | None,
    token: Callable[[], str | None] | None,
    port: Forge,
    repo: str | None,
    evaluation: PolicyEvaluation,
    summary: str,
    as_json: bool,
) -> tuple[int, bool | None, str | None]:
    if not post_check:
        return 0, None, None
    if not head_sha:
        _report(pr_number, ["PR head SHA is missing; cannot post policy check run."])
        return 1, None, None
    post_rc, conclusion = _post_policy_check_run(
        checks=checks,
        token=token,
        repo=_resolve_repo_slug(port, repo),
        head_sha=head_sha,
        evaluation=evaluation,
        summary=summary,
        as_json=as_json,
    )
    if post_rc != 0:
        return post_rc, None, None
    return 0, True, conclusion or None


def _check_review_policy(  # noqa: PLR0913
    pr_number: int | None,
    *,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    transition: str = "ready_to_merge",
    post_check: bool = False,
    principal_map: Mapping[str, str] | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    as_json: bool = False,
    repo: str | None = None,
    gh: Forge | None = None,
    git: Git | None = None,
    system_model: SystemModelPort | None = None,
    checks: CheckRuns | None = None,
    token: Callable[[], str | None] | None = None,
) -> int:
    if pr_number is None:
        raise ValueError("pass pr_number when checking review policy")
    if transition not in _VALID_POLICY_TRANSITIONS:
        raise ValueError(
            f"Unsupported policy transition {transition!r}; "
            f"expected one of {sorted(_VALID_POLICY_TRANSITIONS)}"
        )
    if system_model is None:
        raise ValueError("pass system_model when checking review policy")

    port = gh or SubprocessGh(repo=repo)
    try:
        pr = port.view_pr(pr_number)
    except Exception as exc:
        detail = _format_stack_check_error(exc)
        _report(pr_number, [f"failed to inspect PR state for review policy: {detail}"])
        return 1

    model, load_err = _load_review_policy_from_model(system_model, policy_id)
    if load_err is not None or model is None:
        print(f"ERROR: {load_err}", file=sys.stderr)
        return 1

    same_change: frozenset[str] = _same_change(pr, git) if git is not None else frozenset()
    quorum_eval = _evaluate_model_policy(
        model,
        policy_id=policy_id,
        transition=transition,
        pr=pr,
        same_change=same_change,
        principal_map=principal_map,
    )
    freshness_errors = _evaluate_policy_freshness(
        pr,
        pr_number=pr_number,
        model=model,
        policy_id=policy_id,
        same_change=same_change,
        body_profile=body_profile,
        principal_map=principal_map,
    )
    evaluation = (
        PolicyEvaluation(
            transition=quorum_eval.transition,
            passed=False,
            slots=quorum_eval.slots,
            errors=(*quorum_eval.errors, *freshness_errors),
        )
        if freshness_errors
        else quorum_eval
    )
    summary = render_policy_summary(evaluation)
    head_sha = pr.head_ref_oid.strip()

    post_rc, check_posted, check_conclusion = _maybe_post_policy_check(
        pr_number=pr_number,
        post_check=post_check,
        head_sha=head_sha,
        checks=checks,
        token=token,
        port=port,
        repo=repo,
        evaluation=evaluation,
        summary=summary,
        as_json=as_json,
    )
    if post_rc != 0:
        return post_rc

    _emit_policy_output(
        pr_number=pr_number,
        policy_id=policy_id,
        head_sha=head_sha,
        evaluation=evaluation,
        summary=summary,
        as_json=as_json,
        check_posted=check_posted,
        check_conclusion=check_conclusion,
    )
    return 0 if evaluation.passed else 1


def _resolve_attack_lens_paths(
    pr_number: int | None,
    *,
    paths: Sequence[str] | None,
    repo: str | None,
    gh: Forge | None,
) -> tuple[tuple[str, ...] | None, int]:
    if paths is not None:
        return tuple(paths), 0
    if pr_number is None:
        raise ValueError("pass either pr_number or paths when checking attack lenses")
    port = gh or SubprocessGh(repo=repo)
    try:
        pr = port.view_pr(pr_number)
    except Exception as exc:
        detail = _format_stack_check_error(exc)
        _report(pr_number, [f"failed to inspect PR files for attack lenses: {detail}"])
        return None, 1
    changed = tuple(str(entry.get("path") or "") for entry in pr.files if entry.get("path"))
    return changed, 0


def _resolve_cross_model(
    model: SystemModel,
    *,
    author_harness: str | None,
    boundary: str | None,
) -> tuple[str | None, tuple[str, ...] | None, str | None]:
    if author_harness is None:
        return None, None, None
    boundary_id = DEFAULT_TRUST_BOUNDARY if boundary is None else boundary.strip()
    boundary_spec = model.trust_boundaries.get(boundary_id)
    if boundary_spec is None:
        available = ", ".join(sorted(model.trust_boundaries)) or "none"
        return None, None, f"unknown trust boundary {boundary_id!r} (available: {available})"
    try:
        reviewers = select_cross_model_reviewers(author_harness, boundary_spec)
    except ValueError as exc:
        return None, None, str(exc)
    return boundary_id, reviewers, None


def _check_attack_lenses(  # noqa: PLR0913
    pr_number: int | None,
    *,
    paths: Sequence[str] | None = None,
    as_json: bool = False,
    author_harness: str | None = None,
    boundary: str | None = None,
    repo: str | None = None,
    gh: Forge | None = None,
    system_model: SystemModelPort | None = None,
) -> int:
    if pr_number is not None and paths is not None:
        raise ValueError("pass either pr_number or paths, not both")
    if boundary is not None and author_harness is None:
        raise ValueError("pass author_harness when specifying boundary")
    if system_model is None:
        raise ValueError("pass system_model when checking attack lenses")

    touched_paths, rc = _resolve_attack_lens_paths(pr_number, paths=paths, repo=repo, gh=gh)
    if touched_paths is None:
        return rc

    try:
        model = system_model.load_model()
    except Exception as exc:
        print(f"ERROR: failed to load system model: {exc}", file=sys.stderr)
        return 1

    boundary_id, reviewers, cross_err = _resolve_cross_model(
        model, author_harness=author_harness, boundary=boundary
    )
    if cross_err is not None:
        print(f"ERROR: {cross_err}", file=sys.stderr)
        return 1

    selection = select_attack_lenses(touched_paths, model=model)
    brief = AttackLensBrief(
        selection=selection,
        pr_number=pr_number,
        author_harness=author_harness,
        boundary_id=boundary_id,
        cross_model_reviewers=reviewers,
    )
    if as_json:
        print(json.dumps(attack_lens_brief_payload(brief), indent=2))
    else:
        print(format_attack_lens_brief(brief))
    return 0


def _fetch_readiness_prs(
    port: Forge,
    *,
    pr_number: int | None,
    author: str | None,
) -> list[tuple[int, PullRequest]]:
    if pr_number is not None:
        return [(pr_number, port.view_pr(pr_number))]
    list_open = getattr(port, "list_open_prs", None)
    if list_open is not None:
        return list(list_open(author=author))
    open_prs_fn = getattr(port, "open_prs", None)
    if open_prs_fn is not None:
        return [(ref.number, port.view_pr(ref.number)) for ref in open_prs_fn()]
    raise RuntimeError("Configured forge port does not support listing open PRs.")


def _check_readiness_table(
    pr_number: int | None,
    *,
    repo: str | None,
    default_branch: str,
    author: str | None,
    as_json: bool,
    gh: Forge | None,
) -> int:
    """Render the strictly read-only A/B/C/Ready PR status table (#725)."""
    port = gh or SubprocessGh(repo=repo)
    effective_default = default_branch.strip() or PROTECTED_BASE
    try:
        prs = _fetch_readiness_prs(port, pr_number=pr_number, author=author)
        branch_checks_fn = getattr(port, "branch_required_checks", None)
        required_checks_by_branch: dict[str, tuple[str, ...]] | None = None
        if branch_checks_fn is not None:
            branches = {effective_default} | {
                pr_obj.base_ref_name for _, pr_obj in prs if pr_obj.base_ref_name
            }
            required_checks_by_branch = {
                branch: tuple(branch_checks_fn(branch)) for branch in sorted(branches)
            }
        repo_slug = _resolve_repo_slug(port, repo)
    except (subprocess.CalledProcessError, RuntimeError, ValueError, OSError) as exc:
        detail = (
            exc.stderr.strip()
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr
            else str(exc)
        )
        print(f"ERROR: readiness table failed: {detail}", file=sys.stderr)
        return 1
    table = evaluate_readiness_table(
        prs,
        repo=repo_slug,
        default_branch=effective_default,
        required_checks_by_branch=required_checks_by_branch,
    )
    if as_json:
        print(json.dumps(table.to_dict(), indent=2))
    else:
        print(format_readiness_table(table))
    return 0


def _validate_check_mode(  # noqa: PLR0913
    *,
    fix_claim: str | None,
    stack_membership: bool,
    ready_guard: bool,
    packet: bool,
    attack_lenses: bool,
    readiness_table: bool,
    decision_scorecard: bool,
    review_policy: bool,
    post_check: bool,
    scorecard_file: Path | None,
    paths: Sequence[str] | None,
    as_json: bool,
    author_harness: str | None,
    boundary: str | None,
) -> None:
    active_modes = sum(
        1
        for active in (
            fix_claim is not None,
            stack_membership,
            ready_guard,
            packet,
            attack_lenses,
            readiness_table,
            decision_scorecard,
            review_policy,
        )
        if active
    )
    if active_modes > 1:
        raise ValueError(
            "pass at most one check mode "
            "(fix_claim, stack_membership, ready_guard, packet, attack_lenses, "
            "readiness_table, decision_scorecard, review_policy)"
        )
    if scorecard_file is not None and not decision_scorecard:
        raise ValueError("scorecard_file requires decision_scorecard=True")
    if post_check and not review_policy:
        raise ValueError("post_check requires review_policy=True")
    if paths is not None and not (attack_lenses or decision_scorecard):
        raise ValueError("paths options require attack_lenses=True or decision_scorecard=True")
    if not attack_lenses and any((author_harness is not None, boundary is not None)):
        raise ValueError("author_harness and boundary require attack_lenses=True")
    if as_json and not (attack_lenses or readiness_table or decision_scorecard or review_policy):
        raise ValueError(
            "as_json options require attack_lenses=True, readiness_table=True, "
            "decision_scorecard=True, or review_policy=True"
        )


def check(  # noqa: PLR0913
    pr_number: int | None = None,
    *,
    body: str | None = None,
    fix_claim: str | None = None,
    commit: str | None = None,
    stack_membership: bool = False,
    ready_guard: bool = False,
    packet: bool = False,
    attack_lenses: bool = False,
    readiness_table: bool = False,
    decision_scorecard: bool = False,
    review_policy: bool = False,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    transition: str = "ready_to_merge",
    post_check: bool = False,
    principal_map: Mapping[str, str] | None = None,
    scorecard_file: Path | None = None,
    author: str | None = "@me",
    paths: Sequence[str] | None = None,
    as_json: bool = False,
    author_harness: str | None = None,
    boundary: str | None = None,
    authority_mode: str = "three_principal",
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    base_branch: str | None = None,
    default_branch: str = PROTECTED_BASE,
    repo: str | None = None,
    gh: Forge | None = None,
    git: Git | None = None,
    stack_checker: StackMembership | None = None,
    body_reader: PrBodyReader | None = None,
    system_model: SystemModelPort | None = None,
    checks: CheckRuns | None = None,
    token: Callable[[], str | None] | None = None,
) -> int:
    """Run a PR check mode (body, fix claim, stack, ready guard, lenses, table, or policy)."""
    _validate_check_mode(
        fix_claim=fix_claim,
        stack_membership=stack_membership,
        ready_guard=ready_guard,
        packet=packet,
        attack_lenses=attack_lenses,
        readiness_table=readiness_table,
        decision_scorecard=decision_scorecard,
        review_policy=review_policy,
        post_check=post_check,
        scorecard_file=scorecard_file,
        paths=paths,
        as_json=as_json,
        author_harness=author_harness,
        boundary=boundary,
    )
    if fix_claim is not None:
        rc = _check_fix_claim(fix_claim, commit=commit, git=git)
    elif stack_membership:
        rc = _check_stack_membership(
            pr_number,
            base_branch=base_branch,
            default_branch=default_branch,
            repo=repo,
            gh=gh,
            stack_checker=stack_checker,
        )
    elif ready_guard:
        rc = _check_ready_guard(
            pr_number,
            repo=repo,
            gh=gh,
            git=git,
            authority_mode=authority_mode,
            system_model=system_model,
            policy_id=policy_id,
            principal_map=principal_map,
            body_profile=body_profile,
        )
    elif attack_lenses:
        rc = _check_attack_lenses(
            pr_number,
            paths=paths,
            as_json=as_json,
            author_harness=author_harness,
            boundary=boundary,
            repo=repo,
            gh=gh,
            system_model=system_model,
        )
    elif readiness_table:
        rc = _check_readiness_table(
            pr_number,
            repo=repo,
            default_branch=default_branch,
            author=author,
            as_json=as_json,
            gh=gh,
        )
    elif decision_scorecard:
        rc = _check_decision_scorecard(
            scorecard_file,
            paths=paths,
            as_json=as_json,
        )
    elif review_policy:
        rc = _check_review_policy(
            pr_number,
            policy_id=policy_id,
            transition=transition,
            post_check=post_check,
            principal_map=principal_map,
            body_profile=body_profile,
            as_json=as_json,
            repo=repo,
            gh=gh,
            git=git,
            system_model=system_model,
            checks=checks,
            token=token,
        )
    else:
        rc = _check_body(
            pr_number,
            body=body,
            repo=repo,
            body_reader=body_reader,
            body_profile=body_profile,
            packet=packet,
        )
    return rc


def _check_packet(
    pr_number: int, *, repo: str | None = None, body_profile: str = DEFAULT_PR_BODY_PROFILE
) -> int:
    """Inspect the current PR's review packet with no CI or review access."""
    try:
        pr = SubprocessGh(repo=repo).view_pr_packet(pr_number)
    except (subprocess.CalledProcessError, RuntimeError, json.JSONDecodeError) as exc:
        _report(pr_number, [f"Unable to retrieve review packet: {exc}"])
        return 1
    errors = evaluate_review_packet(pr, body_profile=body_profile)
    _report(pr_number, errors)
    return int(bool(errors))


def _check_body(
    pr_number: int | None,
    *,
    body: str | None,
    repo: str | None = None,
    body_reader: PrBodyReader | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    packet: bool = False,
) -> int:
    if packet:
        if pr_number is None or body is not None:
            raise ValueError("packet check requires a PR number without a body override")
        return _check_packet(pr_number, repo=repo, body_profile=body_profile)
    changed_files: tuple[str, ...] = ()
    if body is None:
        if pr_number is None:
            raise ValueError("pass either pr_number or body")
        reader: PrBodyReader = body_reader or SubprocessGh(repo=repo)
        body, changed_files = reader.view_pr_body_and_files(pr_number)
    errors = pr_body_errors(body, changed_files=changed_files, body_profile=body_profile)
    if errors:
        if pr_number is not None:
            _report(pr_number, errors)
        else:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def _branch_required_checks(
    port: Forge,
    branch: str,
    *,
    cache: dict[str, tuple[RequiredCheck, ...]],
) -> tuple[RequiredCheck, ...]:
    branch_name = branch.strip()
    if not branch_name:
        return ()
    if branch_name in cache:
        return cache[branch_name]
    specs_fn = getattr(port, "branch_required_check_specs", None)
    if specs_fn is not None:
        specs = tuple(specs_fn(branch_name))
    else:
        names_fn = getattr(port, "branch_required_checks", None)
        specs = (
            tuple(RequiredCheck(context=str(name)) for name in names_fn(branch_name))
            if names_fn is not None
            else ()
        )
    cache[branch_name] = specs
    return specs


def _stack_required_checks(
    port: Forge,
    *,
    branches: Sequence[str],
    cache: dict[str, tuple[RequiredCheck, ...]],
) -> tuple[RequiredCheck, ...]:
    seen: set[tuple[str, int | None]] = set()
    combined: list[RequiredCheck] = []
    for branch in branches:
        for spec in _branch_required_checks(port, branch, cache=cache):
            key = (spec.context.casefold(), spec.integration_id)
            if key not in seen:
                seen.add(key)
                combined.append(spec)
    return tuple(combined)


def _downstack_ready_errors(  # noqa: PLR0913
    downstack_snapshots: Sequence[tuple[int, PullRequest]],
    *,
    trunk_base: str,
    port: Forge,
    git: Git,
    required_cache: dict[str, tuple[RequiredCheck, ...]],
    authority_mode: str,
    system_model: SystemModelPort | None,
    policy_id: str,
    principal_map: Mapping[str, str] | None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    repo: str | None = None,
) -> list[str]:
    errors: list[str] = []
    for num, downstack in downstack_snapshots:
        if downstack.is_draft:
            errors.append(f"Downstack PR #{num}: PR is still a draft; mark it ready first.")
        if (err := ready_mergeability_error(downstack)) is not None:
            errors.append(f"Downstack PR #{num}: {err}")
        required = _stack_required_checks(
            port,
            branches=(trunk_base, downstack.base_ref_name),
            cache=required_cache,
        )
        for err in _evaluate(
            downstack,
            git,
            allow_draft=True,
            pr_number=num,
            authority_mode=authority_mode,
            system_model=system_model,
            policy_id=policy_id,
            principal_map=principal_map,
            required_checks=required,
            body_profile=body_profile,
            repo=repo,
        ):
            errors.append(f"Downstack PR #{num}: {err}")
    return errors


def _ready_errors(  # noqa: PLR0913
    pr_number: int,
    *,
    prs: list[int],
    target: PullRequest,
    port: Forge,
    git: Git,
    arm_auto_merge: bool,
    armed_prs: tuple[int, ...],
    authority_mode: str = "three_principal",
    system_model: SystemModelPort | None = None,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    principal_map: Mapping[str, str] | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
    repo: str | None = None,
) -> list[str]:
    gate_c = evaluate_gate_c(target.body)
    if gate_c.warning is not None:
        print(f"WARNING: PR #{pr_number}: {gate_c.warning}", file=sys.stderr)
    downstack_snapshots = [(num, port.view_pr(num)) for num in prs[: prs.index(pr_number)]]
    trunk_base = (
        downstack_snapshots[0][1].base_ref_name if downstack_snapshots else target.base_ref_name
    )
    required_cache: dict[str, tuple[RequiredCheck, ...]] = {}
    target_required = _stack_required_checks(
        port,
        branches=(trunk_base, target.base_ref_name),
        cache=required_cache,
    )
    errors = _evaluate(
        target,
        git,
        allow_draft=True,
        pr_number=pr_number,
        authority_mode=authority_mode,
        system_model=system_model,
        policy_id=policy_id,
        principal_map=principal_map,
        required_checks=target_required,
        body_profile=body_profile,
        repo=repo,
    )
    if gate_c.blocked and gate_c.warning is not None:
        errors.append(gate_c.warning)
    if (err := ready_mergeability_error(target)) is not None:
        errors.append(err)
    errors.extend(
        _downstack_ready_errors(
            downstack_snapshots,
            trunk_base=trunk_base,
            port=port,
            git=git,
            required_cache=required_cache,
            authority_mode=authority_mode,
            system_model=system_model,
            policy_id=policy_id,
            principal_map=principal_map,
            body_profile=body_profile,
            repo=repo,
        )
    )
    if arm_auto_merge:
        pointer_err = plan_auto_merge_pointer(
            pr_number=pr_number,
            base_branch=target.base_ref_name,
            armed_prs=armed_prs,
        )
        if pointer_err is not None:
            errors.append(pointer_err)
    return errors


def _apply_ready_post_actions(  # noqa: PLR0911
    pr_number: int,
    *,
    port: Forge,
    request_reviewer: str | None,
    arm_auto_merge: bool,
) -> int:
    if request_reviewer:
        req_fn = getattr(port, "request_reviewer", None)
        if req_fn is None:
            _report(pr_number, ["forge port does not support request_reviewer."])
            return 1
        rc = int(req_fn(pr_number, request_reviewer))
        if rc != 0:
            return rc
    if arm_auto_merge:
        arm_fn = getattr(port, "enable_auto_merge", None)
        if arm_fn is None:
            _report(pr_number, ["forge port does not support enable_auto_merge."])
            return 1
        return int(arm_fn(pr_number))
    return 0


def _resolve_armed_prs(port: Forge, armed_prs: tuple[int, ...] | None) -> tuple[int, ...]:
    if armed_prs is not None:
        return armed_prs
    open_prs_fn = getattr(port, "open_prs", None)
    if open_prs_fn is None:
        return ()
    return tuple(p.number for p in open_prs_fn() if getattr(p, "auto_merge_enabled", False))


def _resolve_repo_slug(port: Forge, repo: str | None) -> str:
    if repo:
        return repo
    slug_fn = getattr(port, "repo_slug", None)
    return str(slug_fn() or "") if slug_fn is not None else ""


def ready(  # noqa: PLR0911, PLR0913
    pr_number: int,
    *,
    gh: Forge | None = None,
    git: Git,
    request_reviewer: str | None = None,
    arm_auto_merge: bool = False,
    armed_prs: tuple[int, ...] | None = None,
    repo: str | None = None,
    principal: str | None = None,
    auto_merge_checker: AutoMergeChecker | None = None,
    authority_mode: str = "three_principal",
    system_model: SystemModelPort | None = None,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    principal_map: Mapping[str, str] | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> int:
    """Mark a PR ready once target and downstack pass checks, tier-1 review, and mergeability."""
    try:
        port = _forge_for_authority(gh, authority_mode)
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing ready."])
        return 1
    try:
        target = port.view_pr(pr_number)
        effective_armed = _resolve_armed_prs(port, armed_prs) if arm_auto_merge else ()
        errors = _ready_errors(
            pr_number,
            prs=prs,
            target=target,
            port=port,
            git=git,
            arm_auto_merge=arm_auto_merge,
            armed_prs=effective_armed,
            authority_mode=authority_mode,
            system_model=system_model,
            policy_id=policy_id,
            principal_map=principal_map,
            body_profile=body_profile,
            repo=repo,
        )
        if errors:
            _report(pr_number, errors)
            return 1
        if arm_auto_merge and auto_merge_checker is not None:
            if not principal or not principal.strip():
                raise ValueError("principal is required when checking auto-merge with the broker")
            resolved_repo = _resolve_repo_slug(port, repo)
            check_result = auto_merge_checker.check_auto_merge(
                principal=principal.strip(),
                repo=resolved_repo,
                pr_number=pr_number,
                base_branch=target.base_ref_name,
                armed_prs=effective_armed,
            )
            if not check_result.allowed:
                _report(pr_number, [f"broker denied auto-merge: {check_result.reason}"])
                return 1
        rc = port.mark_ready(pr_number)
        if rc != 0:
            return rc
        return _apply_ready_post_actions(
            pr_number,
            port=port,
            request_reviewer=request_reviewer,
            arm_auto_merge=arm_auto_merge,
        )
    except RuntimeError as err:
        _report(pr_number, [str(err)])
        return 1


def create(
    spec: NewPR,
    *,
    cap: int = DEFAULT_WIP_CAP,
    allow_parallel_reason: str | None = None,
    pulls: Pulls | None = None,
    creator: PRCreator | None = None,
) -> int:
    """Open a draft PR through tau unless WIP-capped or blocked by single-stack (#594, #654)."""
    if (draft_err := require_draft_pr(spec.draft)) is not None:
        raise DraftRequiredError(draft_err)
    open_prs = (pulls or SubprocessGh()).open_prs()
    status = wip_status(open_prs, cap=cap)
    if status.capped:
        raise WipCapError(status.message("opening a PR"))
    check_single_stack(
        open_prs,
        target_base=spec.base,
        allow_parallel_reason=allow_parallel_reason,
    )
    gate_c = evaluate_gate_c(spec.body)
    if gate_c.warning is not None:
        print(f"WARNING: {gate_c.warning}", file=sys.stderr)
    return (creator or SubprocessGh()).create_pr(
        title=spec.title, body=spec.body, base=spec.base, draft=spec.draft
    )


def merge(  # noqa: PLR0913
    pr_number: int,
    *,
    gh: Forge | None = None,
    git: Git,
    repo: str | None = None,
    authority_mode: str = "three_principal",
    system_model: SystemModelPort | None = None,
    policy_id: str = DEFAULT_REVIEW_POLICY_ID,
    principal_map: Mapping[str, str] | None = None,
    body_profile: str = DEFAULT_PR_BODY_PROFILE,
) -> int:
    """Check every layer of the stack, then squash-merge each from the bottom, pinned to its head.

    GitHub re-checks the ruleset at each merge, and `--match-head-commit` refuses a moved head.
    """
    try:
        port = _forge_for_authority(gh, authority_mode)
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing merge."])
        return 1
    snapshots = [(num, port.view_pr(num)) for num in prs]
    trunk_base = snapshots[0][1].base_ref_name if snapshots else ""
    required_cache: dict[str, tuple[RequiredCheck, ...]] = {}
    pinned: list[tuple[int, str]] = []
    failed = False
    for num, pr in snapshots:
        required = _stack_required_checks(
            port,
            branches=(trunk_base, pr.base_ref_name),
            cache=required_cache,
        )
        errors = _evaluate(
            pr,
            git,
            allow_draft=False,
            pr_number=num,
            authority_mode=authority_mode,
            system_model=system_model,
            policy_id=policy_id,
            principal_map=principal_map,
            required_checks=required,
            body_profile=body_profile,
            repo=repo,
        )
        if (state_err := merge_state_error(pr)) is not None:
            errors.append(state_err)
        _report(num, errors)
        failed = failed or bool(errors)
        pinned.append((num, pr.head_ref_oid))
    if failed:
        return 1
    merged: list[int] = []
    for num, head_sha in pinned:
        rc = port.merge_pr(num, head_sha=head_sha)
        if rc != 0:
            remaining = [n for n, _ in pinned if n not in merged]
            print(
                f"ERROR: stack merge stopped at PR #{num} (exit {rc}). "
                f"Merged: {merged}; remaining: {remaining}. "
                f"Next: `gh stack rebase`, get the remaining layers approved, "
                f"then `tau pr merge {pr_number}`.",
                file=sys.stderr,
            )
            return rc
        merged.append(num)
    return 0


def _check_decision_scorecard(
    scorecard_file: Path | None,
    *,
    paths: Sequence[str] | None,
    as_json: bool,
) -> int:
    if scorecard_file is None:
        print("error: --scorecard-file is required with --decision-scorecard", file=sys.stderr)
        return 2
    if not scorecard_file.is_file():
        print(f"error: scorecard file not found: {scorecard_file}", file=sys.stderr)
        return 2
    try:
        fmt = detect_scorecard_format(scorecard_file.name)
        raw_text = scorecard_file.read_text(encoding="utf-8")
        scorecard = parse_decision_scorecard(raw_text, fmt=fmt)
        summary = evaluate_decision_scorecard(scorecard, touched_paths=paths)
    except (OSError, UnicodeDecodeError, DecisionScorecardError) as exc:
        print(f"error: invalid decision scorecard: {exc}", file=sys.stderr)
        return 2
    if as_json:
        print(render_decision_scorecard_json(summary))
    else:
        print(render_decision_scorecard_text(summary))
    return 0 if summary.ready else 1


def _emit_pr_watch_event(
    event: GithubWakeEvent,
    *,
    reaction: dict[str, object] | None,
    as_json: bool,
) -> None:
    if as_json:
        print(json.dumps(format_watch_event_payload(event, reaction=reaction)), flush=True)
    else:
        print(format_watch_event_line(event, reaction=reaction), flush=True)


def _pr_watch_reaction(
    event: GithubWakeEvent,
    *,
    wake_filter: frozenset[str] | None,
    check_fn: Callable[[int], int] | None,
) -> tuple[dict[str, object] | None, bool]:
    if check_fn is None:
        return None, True
    event_pr = extract_pr_number(event)
    if event_pr is None:
        return None, True
    if wake_filter is None and not should_recheck_pr_policy(event):
        return None, True
    rc = check_fn(event_pr)
    return {"pr_number": event_pr, "rc": rc}, rc == 0


def _consume_pr_watch_stream(  # noqa: PLR0913
    *,
    stream_fn: EventStreamFn,
    repo: str,
    pr_number: int | None,
    wake_filter: frozenset[str] | None,
    since_seq: int | None,
    timeout_ms: int,
    limit: int | None,
    as_json: bool,
    check_fn: Callable[[int], int] | None,
) -> int:
    stream_max = None if (wake_filter is not None or pr_number is not None) else limit
    matched = 0
    had_failure = False
    for event in stream_fn(
        repo=repo,
        events=PR_WATCH_EVENT_TYPES,
        since_seq=since_seq,
        timeout_ms=timeout_ms,
        max_events=stream_max,
    ):
        if not matches_watch_filter(event, wakes=wake_filter, pr_number=pr_number):
            continue
        reaction, ok = _pr_watch_reaction(event, wake_filter=wake_filter, check_fn=check_fn)
        had_failure = had_failure or not ok
        _emit_pr_watch_event(event, reaction=reaction, as_json=as_json)
        matched += 1
        if limit is not None and matched >= limit:
            break
    if matched == 0:
        return WATCH_TIMEOUT_EXIT
    return 1 if had_failure else 0


def watch(  # noqa: PLR0913
    *,
    repo: str,
    pr_number: int | None = None,
    wakes: Sequence[str] | None = None,
    since_seq: int | None = None,
    timeout_ms: int = 30_000,
    max_events: int | None = None,
    once: bool = False,
    post_check: bool = False,
    as_json: bool = False,
    stream_fn: EventStreamFn | None = None,
    check_fn: Callable[[int], int] | None = None,
) -> int:
    """Watch PR lifecycle SSE events and optionally trigger review policy checks (#786)."""
    try:
        cleaned_repo = validate_watch_args(
            repo=repo,
            pr_number=pr_number,
            since_seq=since_seq,
            timeout_ms=timeout_ms,
            max_events=max_events,
        )
        wake_filter = normalize_watch_wakes(wakes)
        if stream_fn is None:
            raise ValueError("event stream is not configured")
        if post_check and check_fn is None:
            raise ValueError("check_fn is required when post_check is enabled")
        return _consume_pr_watch_stream(
            stream_fn=stream_fn,
            repo=cleaned_repo,
            pr_number=pr_number,
            wake_filter=wake_filter,
            since_seq=since_seq,
            timeout_ms=timeout_ms,
            limit=1 if once else max_events,
            as_json=as_json,
            check_fn=check_fn if post_check else None,
        )
    except (JournalError, ValueError, RuntimeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
