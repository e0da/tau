"""File GitHub issues with their selected label."""

import sys

from tau.contracts.forge import Forge, IssueLabelError, IssueSnapshot
from tau.domain.issue import ISSUE_KINDS
from tau.domain.pr_provenance import validate_modality_shift
from tau.domain.spine_gate import evaluate_gate_c


def _provisioned(repository: str, kind: str, forge: Forge) -> bool:
    return any(label.name == kind for label in forge.list_issue_labels(repository))


def create(
    repository: str,
    kind: str,
    title: str,
    body: str,
    *,
    forge: Forge,
    modality_shift: tuple[str, str] | None = None,
) -> IssueSnapshot:
    if kind not in ISSUE_KINDS:
        raise IssueLabelError(f"Unknown issue kind: {kind!r}.")
    if not _provisioned(repository, kind, forge):
        raise IssueLabelError(
            f"The label catalog for {repository} lacks {kind!r}; reconcile the catalog first."
        )
    if modality_shift is not None:
        validated = validate_modality_shift(kind, modality_shift[0], modality_shift[1])
        if validated is not None:
            failed_modality, target_modality = validated
            body = f"{body.rstrip()}\n\nModality shift: {failed_modality} -> {target_modality}\n"
    gate_c = evaluate_gate_c(body)
    if gate_c.warning is not None:
        print(f"WARNING: {gate_c.warning}", file=sys.stderr)
    result = forge.create_issue(repository, title, body, kind)
    if kind not in result.labels:
        raise IssueLabelError(
            f"Issue created at {result.url} without {kind!r}; add the label on GitHub."
        )
    return result
