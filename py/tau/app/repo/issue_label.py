"""Read-only repository issue label planning."""

from tau.contracts.forge import Forge, IssueLabel, IssueLabelPlan
from tau.domain.issue_label import plan_catalog


def plan(repository: str, declared: tuple[IssueLabel, ...], *, forge: Forge) -> IssueLabelPlan:
    return plan_catalog(repository, declared, forge.list_issue_labels(repository))
