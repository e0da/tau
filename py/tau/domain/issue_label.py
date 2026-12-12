"""Compute a repository label catalog diff from a declaration and an observation."""

from tau.contracts.forge import IssueLabel, IssueLabelError, IssueLabelPlan, IssueLabelUpdate


def _by_name(labels: tuple[IssueLabel, ...]) -> dict[str, IssueLabel]:
    indexed: dict[str, IssueLabel] = {}
    for label in labels:
        key = label.name.casefold()
        if key in indexed:
            raise IssueLabelError(f"Duplicate issue label name: {label.name}")
        indexed[key] = label
    return indexed


def plan_catalog(
    repository: str, declared: tuple[IssueLabel, ...], observed: tuple[IssueLabel, ...]
) -> IssueLabelPlan:
    desired = _by_name(declared)
    existing = _by_name(observed)
    shared = sorted(desired.keys() & existing.keys())
    return IssueLabelPlan(
        repository=repository,
        create=tuple(desired[key] for key in sorted(desired.keys() - existing.keys())),
        update=tuple(
            IssueLabelUpdate(existing[key], desired[key])
            for key in shared
            if existing[key] != desired[key]
        ),
        unchanged=tuple(desired[key] for key in shared if existing[key] == desired[key]),
        unmanaged=tuple(existing[key] for key in sorted(existing.keys() - desired.keys())),
    )
