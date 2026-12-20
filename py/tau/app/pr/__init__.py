"""Resource-oriented PR actions (`pr.ready`, `pr.merge`) over GitHub's own verdicts."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from tau.adapters.gh_pr import SubprocessGh
from tau.contracts.git import Git, GitError
from tau.contracts.pr import Forge, NewPR, PRCreator, PullRequest, Pulls, Review, WipCapError
from tau.domain.pr_gate import (
    PROTECTED_BASE,
    approved_commits,
    carried_review_body,
    carry_candidate,
    evaluate_pr,
    merge_state_error,
    pr_body_errors,
)
from tau.domain.pr_provenance import (
    PrProvenanceError,
    PrSnapshot,
    render_pr_history_markdown,
    snapshot_from_github_payload,
)
from tau.domain.pr_state import DEFAULT_WIP_CAP, wip_status
from tau.domain.spine_gate import evaluate_gate_c

FAILED = 1
"""`pr sync` could not decide a layer: git or GitHub failed. Nothing about that layer is known."""
NEEDS_REVIEW = 2
"""`pr sync` found a layer whose own change differs from what was approved: review its head."""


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


class _Undecided(Exception):
    """A layer's change could not be compared, so whether its approval carries is unknown."""


def _layer_change_ids(pr: PullRequest, git: Git, review: Review) -> tuple[str, str]:
    """Patch-ids of the layer's change as approved and at its head."""
    if not pr.head_ref_oid or pr.commit_count is None:
        raise _Undecided(f"could not compare {review.url}: GitHub sent no head or commits.")
    try:
        return _change_ids(
            git,
            base=pr.base_ref_oid,
            head=pr.head_ref_oid,
            reviewed=review.commit,
            commits=pr.commit_count,
        )
    except GitError as err:
        raise _Undecided(
            f"could not compare {review.commit} with {pr.head_ref_oid}: {err}"
        ) from err


def _carry(pr_number: int, gh: Forge, git: Git) -> int:
    """Re-approve an unchanged layer at its head, so GitHub itself sees a current approval."""
    pr = gh.view_pr(pr_number)
    head = pr.head_ref_oid
    review = carry_candidate(gh.reviews(pr_number), author=pr.author_login, head=head)
    if review is None:
        return 0
    try:
        reviewed_id, head_id = _layer_change_ids(pr, git, review)
    except _Undecided as err:
        _report(pr_number, [str(err)])
        return FAILED
    if not head_id or head_id != reviewed_id:
        print(
            f"PR #{pr_number}: needs review at {head}: its change differs from {review.commit}, "
            f"approved in {review.url} (reviewed patch-id: {reviewed_id or 'none'}, "
            f"head patch-id: {head_id or 'none'}).",
            file=sys.stderr,
        )
        return NEEDS_REVIEW
    body = carried_review_body(review, head=head, reviewed_id=reviewed_id, head_id=head_id)
    rc = gh.approve(pr_number, head_sha=head, body=body)
    if rc != 0:
        _report(pr_number, [f"carrying approval {review.url} failed (exit {rc})."])
    return FAILED if rc != 0 else 0


def sync(pr_number: int, *, gh: Forge | None = None, git: Git) -> int:
    """Carry the review App's approval to each layer whose change a restack left unchanged.

    Exit 0 when every layer was carried or had nothing to carry, `NEEDS_REVIEW` when a layer's
    change differs from what was approved, and `FAILED` when a layer could not be decided.
    """
    port = gh or SubprocessGh()
    codes = {_carry(num, port, git) for num in port.stack_prs(pr_number)}
    return FAILED if FAILED in codes else NEEDS_REVIEW if NEEDS_REVIEW in codes else 0


def _evaluate(pr: PullRequest, git: Git, *, allow_draft: bool) -> list[str]:
    return evaluate_pr(pr, allow_draft=allow_draft, same_change=_same_change(pr, git))


def check(
    pr_number: int | None = None,
    *,
    body: str | None = None,
    gh: Forge | None = None,
) -> int:
    """Validate a PR body from an explicit string or by fetching `pr_number` from the forge."""
    changed_files: tuple[str, ...] = ()
    if body is None:
        if pr_number is None:
            raise ValueError("pass either pr_number or body")
        port = gh or SubprocessGh()
        pr = port.view_pr(pr_number)
        body = pr.body
        changed_files = tuple(
            str(entry.get("path") or "") for entry in pr.files if entry.get("path")
        )
    errors = pr_body_errors(body, changed_files=changed_files)
    if errors:
        if pr_number is not None:
            _report(pr_number, errors)
        else:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


def ready(pr_number: int, *, gh: Forge | None = None, git: Git) -> int:
    """Mark a PR ready once target passes checks/approval/CLEAN and downstack PRs are CLEAN."""
    port = gh or SubprocessGh()
    try:
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing ready."])
        return 1
    _carry(pr_number, port, git)
    target = port.view_pr(pr_number)
    gate_c = evaluate_gate_c(target.body)
    if gate_c.warning is not None:
        print(f"WARNING: PR #{pr_number}: {gate_c.warning}", file=sys.stderr)
    errors = _evaluate(target, git, allow_draft=True)
    if gate_c.blocked and gate_c.warning is not None:
        errors.append(gate_c.warning)
    if (err := merge_state_error(target, allow_draft_state=True)) is not None:
        errors.append(err)
    for num in prs[: prs.index(pr_number)]:
        if (err := merge_state_error(port.view_pr(num))) is not None:
            errors.append(f"Downstack PR #{num}: {err}")
    if errors:
        _report(pr_number, errors)
        return 1
    return port.mark_ready(pr_number)


def create(
    spec: NewPR,
    *,
    cap: int = DEFAULT_WIP_CAP,
    pulls: Pulls | None = None,
    creator: PRCreator | None = None,
) -> int:
    """Open a PR through tau unless units waiting on human review are at or above `cap`."""
    status = wip_status((pulls or SubprocessGh()).open_prs(), cap=cap)
    if status.capped:
        raise WipCapError(status.message("opening a PR"))
    gate_c = evaluate_gate_c(spec.body)
    if gate_c.warning is not None:
        print(f"WARNING: {gate_c.warning}", file=sys.stderr)
    return (creator or SubprocessGh()).create_pr(
        title=spec.title, body=spec.body, base=spec.base, draft=spec.draft
    )


def merge(pr_number: int, *, gh: Forge | None = None, git: Git) -> int:
    """Check every layer of the stack, then squash-merge each from the bottom, pinned to its head.

    GitHub re-checks the ruleset at each merge, and `--match-head-commit` refuses a moved head.
    """
    port = gh or SubprocessGh()
    try:
        prs = port.stack_prs(pr_number)
    except (RuntimeError, json.JSONDecodeError) as err:
        _report(pr_number, [f"stack lookup failed ({err}); refusing merge."])
        return 1
    pinned: list[tuple[int, str]] = []
    failed = False
    for num in prs:
        _carry(num, port, git)
        pr = port.view_pr(num)
        errors = _evaluate(pr, git, allow_draft=False)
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


def _load_github_bundle(
    path: Path,
    *,
    repo: str | None = None,
    pr_number: int | None = None,
    captured_at: str | None = None,
) -> PrSnapshot:
    raw_bundle: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw_bundle, dict) or "pr" not in raw_bundle:
        raise PrProvenanceError("GitHub bundle JSON must be an object containing a 'pr' field.")
    bundle = cast(dict[str, Any], raw_bundle)
    pr_obj: Any = bundle["pr"]
    bundle_repo: Any = bundle.get("repo")
    if not bundle_repo and isinstance(pr_obj, dict):
        pr_map = cast(dict[str, Any], pr_obj)
        base: Any = pr_map.get("base")
        if isinstance(base, dict):
            base_repo: Any = cast(dict[str, Any], base).get("repo")
            if isinstance(base_repo, dict):
                bundle_repo = cast(dict[str, Any], base_repo).get("full_name")
    effective_repo = repo or (str(bundle_repo) if bundle_repo else "")
    if not effective_repo:
        raise PrProvenanceError(
            "Repository could not be determined from GitHub bundle; pass REPO on the CLI."
        )
    if repo is not None and bundle_repo and str(bundle_repo) != repo:
        raise PrProvenanceError(
            f"GitHub bundle repo {bundle_repo!r} does not match requested repo {repo!r}."
        )
    pr_payload: dict[str, Any] = cast(dict[str, Any], pr_obj)
    snap = snapshot_from_github_payload(
        repo=effective_repo,
        pr=pr_payload,
        reviews=bundle.get("reviews") or (),
        check_runs=bundle.get("check_runs") or (),
        commits=bundle.get("commits") or (),
        comments=bundle.get("comments") or (),
        captured_at=captured_at,
    )
    if pr_number is not None and snap.pr_number != pr_number:
        raise PrProvenanceError(
            f"GitHub bundle pr_number {snap.pr_number!r} does not match requested PR #{pr_number}."
        )
    return snap


def history(
    repo: str | None = None,
    pr_number: int | None = None,
    *,
    from_snapshot: Path | None = None,
    from_github_json: Path | None = None,
    summary_file: Path | None = None,
) -> str:
    """Render a PR provenance timeline summary as Markdown."""
    if from_snapshot is not None and from_github_json is not None:
        raise PrProvenanceError("Pass either --from-snapshot or --from-github-json, not both.")
    if from_github_json is not None:
        snap = _load_github_bundle(from_github_json, repo=repo, pr_number=pr_number)
    elif from_snapshot is not None:
        raw = json.loads(from_snapshot.read_text(encoding="utf-8"))
        snap = PrSnapshot.from_dict(raw)
        if repo is not None and snap.repo != repo:
            raise PrProvenanceError(
                f"Snapshot repo {snap.repo!r} does not match requested repo {repo!r}."
            )
        if pr_number is not None and snap.pr_number != pr_number:
            raise PrProvenanceError(
                f"Snapshot pr_number {snap.pr_number!r} does not match requested PR #{pr_number}."
            )
    else:
        raise PrProvenanceError(
            "Live forge provenance fetch is not yet wired; "
            "pass --from-snapshot <path> or --from-github-json <path>."
        )
    rendered = render_pr_history_markdown(snap)
    if summary_file is not None:
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        with summary_file.open("a", encoding="utf-8") as fh:
            fh.write(rendered if rendered.endswith("\n") else rendered + "\n")
    return rendered


def _load_snapshot_json(
    from_json: Path,
    *,
    repo: str,
    pr_number: int,
    captured_at: str | None,
) -> PrSnapshot:
    raw_obj: object = json.loads(from_json.read_text(encoding="utf-8"))
    if not isinstance(raw_obj, dict):
        raise PrProvenanceError(
            f"Expected JSON object in {from_json}, got {type(raw_obj).__name__}."
        )
    raw = cast(dict[str, Any], raw_obj)
    if "repo" in raw and str(raw["repo"]) != repo:
        raise PrProvenanceError(
            f"Snapshot JSON repo {raw['repo']!r} does not match CLI argument {repo!r}."
        )
    if "pr_number" in raw and int(raw["pr_number"]) != pr_number:
        raise PrProvenanceError(
            f"Snapshot JSON pr_number {raw['pr_number']!r} "
            f"does not match CLI argument {pr_number!r}."
        )
    raw.setdefault("repo", repo)
    raw.setdefault("pr_number", pr_number)
    if captured_at is not None or not raw.get("captured_at"):
        raw["captured_at"] = captured_at or datetime.now(UTC).isoformat()
    return PrSnapshot.from_dict(raw)


def snapshot(
    repo: str,
    pr_number: int,
    *,
    out: Path,
    from_json: Path | None = None,
    from_github_json: Path | None = None,
    captured_at: str | None = None,
) -> PrSnapshot:
    """Freeze a validated PR provenance snapshot JSON record to disk."""
    if from_json is not None and from_github_json is not None:
        raise PrProvenanceError("Pass either --from-json or --from-github-json, not both.")
    if from_github_json is not None:
        snap = _load_github_bundle(
            from_github_json,
            repo=repo,
            pr_number=pr_number,
            captured_at=captured_at or datetime.now(UTC).isoformat(),
        )
    elif from_json is not None:
        snap = _load_snapshot_json(
            from_json, repo=repo, pr_number=pr_number, captured_at=captured_at
        )
    else:
        raise PrProvenanceError(
            "Live forge provenance capture is not yet wired; "
            "pass --from-json <path> or --from-github-json <path>."
        )
    serialized = json.dumps(snap.to_dict(), indent=2) + "\n"
    if out.exists():
        existing = out.read_text(encoding="utf-8")
        if existing == serialized:
            return snap
        raise PrProvenanceError(
            f"Immutable snapshot already exists at {out} with different content; "
            "refusing to overwrite."
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(serialized, encoding="utf-8")
    return snap
