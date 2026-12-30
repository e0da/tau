"""Pure PR readiness table model and Markdown/JSON formatter (#725)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast

from tau.contracts.pr import PullRequest, RequiredCheck

ReadinessState = Literal["pass", "fail", "pending"]

ICONS: dict[ReadinessState, str] = {
    "pass": "✅",
    "fail": "❌",
    "pending": "⏳",
}

_PASS_CONCLUSIONS = frozenset({"SUCCESS", "SKIPPED", "NEUTRAL"})
_PENDING_STATUS_CONTEXT_STATES = frozenset({"", "PENDING", "EXPECTED"})

TABLE_HEADER = "| PR | A) required CI | B) mergeable | C) approved | Ready = ALL(A,B,C) |"
TABLE_SEPARATOR = "| --- | --- | --- | --- | --- |"


@dataclass(frozen=True, slots=True)
class PRReadinessRow:
    """Computed A/B/C/Ready readiness row for a single pull request."""

    pr_number: int
    head_ref_name: str
    base_ref_name: str
    is_draft: bool
    required_ci: ReadinessState
    mergeable: ReadinessState
    approved: ReadinessState
    ready: ReadinessState
    needs_restack: bool = False
    failed_checks: tuple[str, ...] = ()
    pending_checks: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "pr_number": self.pr_number,
            "head_ref_name": self.head_ref_name,
            "base_ref_name": self.base_ref_name,
            "is_draft": self.is_draft,
            "required_ci": self.required_ci,
            "mergeable": self.mergeable,
            "approved": self.approved,
            "ready": self.ready,
            "icons": {
                "required_ci": ICONS[self.required_ci],
                "mergeable": ICONS[self.mergeable],
                "approved": ICONS[self.approved],
                "ready": ICONS[self.ready],
            },
            "needs_restack": self.needs_restack,
            "failed_checks": list(self.failed_checks),
            "pending_checks": list(self.pending_checks),
        }


@dataclass(frozen=True, slots=True)
class PRReadinessTable:
    """Deterministic read-only PR readiness table across one or more PRs."""

    repo: str
    default_branch: str
    required_checks: tuple[str, ...]
    rows: tuple[PRReadinessRow, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "repo": self.repo,
            "default_branch": self.default_branch,
            "required_checks": list(self.required_checks),
            "rows": [row.to_dict() for row in self.rows],
        }


def _valid_integration_id(raw: object) -> int | None:
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else None


def _extract_specs_from_rule(rule: Mapping[str, Any]) -> list[RequiredCheck]:
    if rule.get("type") != "required_status_checks":
        return []
    params = rule.get("parameters")
    if not isinstance(params, Mapping):
        return []
    raw_checks = cast(Mapping[str, Any], params).get("required_status_checks")
    if not isinstance(raw_checks, list):
        return []
    specs: list[RequiredCheck] = []
    for entry in cast(list[object], raw_checks):
        if isinstance(entry, Mapping):
            entry_map = cast(Mapping[str, Any], entry)
            ctx = entry_map.get("context")
            if isinstance(ctx, str) and ctx.strip():
                specs.append(
                    RequiredCheck(
                        context=ctx.strip(),
                        integration_id=_valid_integration_id(entry_map.get("integration_id")),
                    )
                )
    return specs


def _dedupe_required_checks(specs: Sequence[RequiredCheck]) -> tuple[RequiredCheck, ...]:
    seen: set[tuple[str, int | None]] = set()
    ordered: list[RequiredCheck] = []
    for spec in specs:
        ctx = spec.context.strip()
        if not ctx:
            continue
        key = (ctx.casefold(), spec.integration_id)
        if key not in seen:
            seen.add(key)
            ordered.append(RequiredCheck(context=ctx, integration_id=spec.integration_id))
    return tuple(ordered)


def extract_required_checks(
    rules_or_rulesets: Sequence[Mapping[str, Any]],
) -> tuple[RequiredCheck, ...]:
    """Extract required status checks (preserving pinned integration_id) from rules or rulesets."""
    specs: list[RequiredCheck] = []
    for item in rules_or_rulesets:
        if "rules" in item and isinstance(item.get("rules"), list):
            enforcement = item.get("enforcement")
            if isinstance(enforcement, str) and enforcement.lower() != "active":
                continue
            target = item.get("target")
            if isinstance(target, str) and target.lower() not in ("", "branch"):
                continue
            sub_rules = [
                cast(Mapping[str, Any], r)
                for r in cast(list[object], item["rules"])
                if isinstance(r, Mapping)
            ]
            specs.extend(spec for r in sub_rules for spec in _extract_specs_from_rule(r))
        else:
            specs.extend(_extract_specs_from_rule(item))
    return _dedupe_required_checks(specs)


def extract_required_check_names(
    rules_or_rulesets: Sequence[Mapping[str, Any]],
) -> tuple[str, ...]:
    """Extract unique required status check context names from branch rules or full rulesets."""
    return _dedupe_casefold([spec.context for spec in extract_required_checks(rules_or_rulesets)])


def _parse_classic_check_entry(entry: object) -> RequiredCheck | None:
    if not isinstance(entry, Mapping):
        return None
    entry_map = cast(Mapping[str, Any], entry)
    ctx = entry_map.get("context")
    if not isinstance(ctx, str) or not ctx.strip():
        return None
    return RequiredCheck(
        context=ctx.strip(),
        integration_id=_valid_integration_id(entry_map.get("app_id")),
    )


def extract_classic_required_checks(payload: Mapping[str, Any]) -> tuple[RequiredCheck, ...]:
    """Extract required checks (preserving pinned app_id) from classic branch protection JSON."""
    raw_checks = payload.get("checks")
    parsed_checks = (
        [
            spec
            for entry in cast(list[object], raw_checks)
            if (spec := _parse_classic_check_entry(entry)) is not None
        ]
        if isinstance(raw_checks, list)
        else []
    )
    pinned_names = {
        spec.context.casefold() for spec in parsed_checks if spec.integration_id is not None
    }
    specs = list(parsed_checks)
    raw_contexts = payload.get("contexts")
    if isinstance(raw_contexts, list):
        for entry in cast(list[object], raw_contexts):
            if (
                isinstance(entry, str)
                and (ctx := entry.strip())
                and ctx.casefold() not in pinned_names
            ):
                specs.append(RequiredCheck(context=ctx, integration_id=None))
    return _dedupe_required_checks(specs)


def extract_classic_required_check_names(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Extract required check names from classic branch protection required_status_checks JSON."""
    names: list[str] = []
    raw_contexts = payload.get("contexts")
    if isinstance(raw_contexts, list):
        names.extend(entry for entry in cast(list[object], raw_contexts) if isinstance(entry, str))
    raw_checks = payload.get("checks")
    if isinstance(raw_checks, list):
        names.extend(
            ctx
            for entry in cast(list[object], raw_checks)
            if isinstance(entry, Mapping)
            and isinstance(ctx := cast(Mapping[str, Any], entry).get("context"), str)
        )
    return _dedupe_casefold(names)


def _check_name(check: Mapping[str, object]) -> str:
    return str(check.get("name") or check.get("context") or "").strip()


def _is_status_context(check: Mapping[str, object]) -> bool:
    return str(check.get("__typename") or "") == "StatusContext" or (
        "state" in check and "status" not in check
    )


def _is_cancelled_run(check: Mapping[str, object]) -> bool:
    if _is_status_context(check):
        return False
    return (
        str(check.get("status") or "").upper() == "COMPLETED"
        and str(check.get("conclusion") or "").upper() == "CANCELLED"
    )


def _is_stale_run(check: Mapping[str, object]) -> bool:
    if _is_status_context(check):
        return False
    return (
        str(check.get("status") or "").upper() == "COMPLETED"
        and str(check.get("conclusion") or "").upper() == "STALE"
    )


def _run_recency_key(index: int, check: Mapping[str, object]) -> tuple[str, int]:
    if not _is_status_context(check) and str(check.get("status") or "").upper() != "COMPLETED":
        ts = str(check.get("startedAt") or check.get("createdAt") or "") or "~"
        return ts, index
    ts = str(check.get("completedAt") or check.get("startedAt") or check.get("createdAt") or "")
    return ts, index


def _classify_status_context(state: str) -> ReadinessState:
    upper = state.upper()
    if upper == "SUCCESS":
        return "pass"
    return "pending" if upper in _PENDING_STATUS_CONTEXT_STATES else "fail"


def _classify_check_run(check: Mapping[str, object]) -> ReadinessState:
    if _is_status_context(check):
        return _classify_status_context(str(check.get("state") or ""))
    if str(check.get("status") or "").upper() != "COMPLETED":
        return "pending"
    conclusion = str(check.get("conclusion") or "").upper()
    return "pass" if conclusion in _PASS_CONCLUSIONS else "fail"


def _resolve_check_runs(entries: Sequence[tuple[int, Mapping[str, object]]]) -> ReadinessState:
    """Resolve all runs for one check name.

    A ``CANCELLED`` run is sticky ``fail`` even if another run passed (#725).
    Otherwise, ``STALE`` runs are ignored when a newer non-stale run exists,
    and failed-then-passed reruns resolve to the latest run by timestamp
    (falling back to the last entry).
    """
    if any(_is_cancelled_run(entry) for _, entry in entries):
        return "fail"
    keyed = [(_run_recency_key(idx, entry), entry) for idx, entry in entries]
    non_stale_keys = [key for key, entry in keyed if not _is_stale_run(entry)]
    max_non_stale = max(non_stale_keys) if non_stale_keys else None
    candidates = [
        (key, entry)
        for key, entry in keyed
        if not (_is_stale_run(entry) and max_non_stale is not None and max_non_stale > key)
    ]
    latest_entry = max(candidates, key=lambda pair: pair[0])[1]
    return _classify_check_run(latest_entry)


def _summarize_check_states(
    resolved: Mapping[str, ReadinessState],
) -> tuple[ReadinessState, tuple[str, ...], tuple[str, ...]]:
    failed = tuple(name for name, state in resolved.items() if state == "fail")
    pending = tuple(name for name, state in resolved.items() if state == "pending")
    overall: ReadinessState = "fail" if failed else "pending" if pending else "pass"
    return overall, failed, pending


def _dedupe_casefold(names: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in names:
        name = raw.strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            ordered.append(name)
    return tuple(ordered)


def evaluate_required_ci(
    pr: PullRequest,
    *,
    required_checks: Sequence[str] = (),
) -> tuple[ReadinessState, tuple[str, ...], tuple[str, ...]]:
    """Evaluate A) required CI for a PR head commit."""
    rollup = list(pr.status_check_rollup)
    req_list = _dedupe_casefold(required_checks)
    if req_list:
        by_key: dict[str, list[tuple[int, Mapping[str, object]]]] = {
            name.casefold(): [] for name in req_list
        }
        for idx, entry in enumerate(rollup):
            key = _check_name(entry).casefold()
            if key in by_key:
                by_key[key].append((idx, entry))
        resolved: dict[str, ReadinessState] = {
            name: _resolve_check_runs(by_key[name.casefold()])
            if by_key[name.casefold()]
            else "pending"
            for name in req_list
        }
        return _summarize_check_states(resolved)
    if not rollup:
        return "pending", (), ()
    by_any: dict[str, list[tuple[int, Mapping[str, object]]]] = {}
    display_by_key: dict[str, str] = {}
    for idx, entry in enumerate(rollup):
        name = _check_name(entry) or "unnamed check"
        key = name.casefold()
        display_by_key.setdefault(key, name)
        by_any.setdefault(key, []).append((idx, entry))
    resolved_any: dict[str, ReadinessState] = {
        display_by_key[key]: _resolve_check_runs(entries) for key, entries in by_any.items()
    }
    return _summarize_check_states(resolved_any)


def is_stacked_behind(pr: PullRequest, *, default_branch: str = "main") -> bool:
    """Return True when a stacked PR (base != default_branch) is BEHIND its base."""
    return (
        bool(pr.base_ref_name)
        and pr.base_ref_name != default_branch
        and pr.merge_state_status.strip().upper() == "BEHIND"
    )


def evaluate_mergeable(
    pr: PullRequest,
    *,
    needs_restack: bool = False,
    default_branch: str = "main",
) -> ReadinessState:
    """Evaluate B) mergeable for a PR."""
    if needs_restack or is_stacked_behind(pr, default_branch=default_branch):
        return "fail"
    if pr.merge_state_status.strip().upper() == "DIRTY":
        return "fail"
    mergeable = pr.mergeable.strip().upper()
    if mergeable == "MERGEABLE":
        return "pass"
    return "pending" if mergeable in ("", "UNKNOWN") else "fail"


def evaluate_approved(pr: PullRequest) -> ReadinessState:
    """Evaluate C) approved for a PR."""
    decision = pr.review_decision.strip().upper()
    if decision == "APPROVED":
        return "pass"
    return "fail" if decision == "CHANGES_REQUESTED" else "pending"


def evaluate_ready(
    *,
    required_ci: ReadinessState,
    mergeable: ReadinessState,
    approved: ReadinessState,
    is_draft: bool,
) -> ReadinessState:
    """Evaluate Ready = ALL(A,B,C); pass only when A, B, C all pass and not draft."""
    if "fail" in (required_ci, mergeable, approved):
        return "fail"
    if required_ci == "pass" and mergeable == "pass" and approved == "pass":
        return "fail" if is_draft else "pass"
    return "pending"


def _effective_required_checks(
    pr: PullRequest,
    *,
    required_checks_by_branch: Mapping[str, Sequence[str]] | None,
    required_checks: Sequence[str],
    default_branch: str,
) -> tuple[str, ...]:
    if required_checks_by_branch is None:
        return _dedupe_casefold(required_checks)
    default_req = tuple(required_checks_by_branch.get(default_branch, ()))
    if pr.base_ref_name and pr.base_ref_name != default_branch:
        base_req = tuple(required_checks_by_branch.get(pr.base_ref_name, ()))
        return _dedupe_casefold((*default_req, *base_req))
    target = pr.base_ref_name or default_branch
    return _dedupe_casefold(required_checks_by_branch.get(target, default_req))


def evaluate_pr_readiness(
    pr_number: int,
    pr: PullRequest,
    *,
    required_checks_by_branch: Mapping[str, Sequence[str]] | None = None,
    required_checks: Sequence[str] = (),
    default_branch: str = "main",
    needs_restack: bool = False,
) -> PRReadinessRow:
    """Compute a single PR readiness row."""
    effective_req = _effective_required_checks(
        pr,
        required_checks_by_branch=required_checks_by_branch,
        required_checks=required_checks,
        default_branch=default_branch,
    )
    ci_state, failed_checks, pending_checks = evaluate_required_ci(
        pr, required_checks=effective_req
    )
    effective_restack = bool(needs_restack or is_stacked_behind(pr, default_branch=default_branch))
    mergeable_state = evaluate_mergeable(
        pr, needs_restack=effective_restack, default_branch=default_branch
    )
    approved_state = evaluate_approved(pr)
    ready_state = evaluate_ready(
        required_ci=ci_state,
        mergeable=mergeable_state,
        approved=approved_state,
        is_draft=pr.is_draft,
    )
    return PRReadinessRow(
        pr_number=pr_number,
        head_ref_name=pr.head_ref_name,
        base_ref_name=pr.base_ref_name,
        is_draft=pr.is_draft,
        required_ci=ci_state,
        mergeable=mergeable_state,
        approved=approved_state,
        ready=ready_state,
        needs_restack=effective_restack,
        failed_checks=failed_checks,
        pending_checks=pending_checks,
    )


def evaluate_readiness_table(
    prs: Sequence[tuple[int, PullRequest]],
    *,
    repo: str = "",
    default_branch: str = "main",
    required_checks_by_branch: Mapping[str, Sequence[str]] | None = None,
    required_checks: Sequence[str] = (),
    stack_behind: Mapping[int, bool] | None = None,
) -> PRReadinessTable:
    """Compute a deterministic PR readiness table across all given PRs."""
    sorted_prs = sorted(prs, key=lambda item: item[0])
    rows = tuple(
        evaluate_pr_readiness(
            number,
            pr,
            required_checks_by_branch=required_checks_by_branch,
            required_checks=required_checks,
            default_branch=default_branch,
            needs_restack=bool(
                stack_behind.get(number, False) if stack_behind is not None else False
            ),
        )
        for number, pr in sorted_prs
    )
    default_req = (
        _dedupe_casefold(required_checks_by_branch.get(default_branch, ()))
        if required_checks_by_branch is not None
        else _dedupe_casefold(required_checks)
    )
    return PRReadinessTable(
        repo=repo,
        default_branch=default_branch,
        required_checks=default_req,
        rows=rows,
    )


def format_readiness_table(table: PRReadinessTable) -> str:
    """Render the PR readiness table as deterministic GitHub-flavored Markdown."""
    lines = [TABLE_HEADER, TABLE_SEPARATOR]
    for row in table.rows:
        pr_label = f"#{row.pr_number} (draft)" if row.is_draft else f"#{row.pr_number}"
        lines.append(
            f"| {pr_label} | {ICONS[row.required_ci]} | {ICONS[row.mergeable]} "
            f"| {ICONS[row.approved]} | {ICONS[row.ready]} |"
        )
    return "\n".join(lines)
