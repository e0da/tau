"""Plan and apply repository issue labels."""

import json
from dataclasses import asdict

from tau.app import issue
from tau.contracts.forge import (
    Forge,
    IssueLabel,
    IssueLabelError,
    IssueLabelPlan,
    IssueSync,
    IssueSyncBatch,
    IssueSyncFailure,
)
from tau.domain.issue import has_kind_header
from tau.domain.issue_label import plan_catalog


def plan(repository: str, declared: tuple[IssueLabel, ...], *, forge: Forge) -> IssueLabelPlan:
    return plan_catalog(repository, declared, forge.list_issue_labels(repository))


def apply(
    saved: dict[str, object], declared: tuple[IssueLabel, ...], *, forge: Forge
) -> IssueLabelPlan:
    repository = saved.get("repository")
    if not isinstance(repository, str):
        raise IssueLabelError("The saved plan must name a GitHub repository.")
    current = plan(repository, declared, forge=forge)
    if json.dumps(saved, sort_keys=True) != json.dumps(asdict(current), sort_keys=True):
        raise IssueLabelError(
            f"The saved plan for {repository} has drifted; generate a fresh plan."
        )
    try:
        for label in current.create:
            forge.create_issue_label(repository, label)
        for change in current.update:
            forge.update_issue_label(repository, change)
    except IssueLabelError as err:
        raise IssueLabelError(
            f"{err} Earlier changes may have landed; generate a fresh plan."
        ) from err
    if current.create or current.update:
        remaining = plan(repository, declared, forge=forge)
        if remaining.create or remaining.update:
            raise IssueLabelError(
                f"The label catalog for {repository} still differs; generate a fresh plan."
            )
    return current


def sync(repository: str, *, check: bool = False, forge: Forge) -> IssueSyncBatch:
    candidates = {
        snapshot.number
        for snapshot in forge.list_open_issues(repository)
        if has_kind_header(snapshot.body)
    }
    results: list[IssueSync] = []
    failures: list[IssueSyncFailure] = []
    for number in sorted(candidates):
        try:
            results.append(issue.sync(repository, number, check=check, forge=forge))
        except IssueLabelError as err:
            failures.append(IssueSyncFailure(number, str(err)))
    return IssueSyncBatch(tuple(results), tuple(failures))
