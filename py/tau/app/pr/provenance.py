"""Transport-agnostic application actions for PR provenance and flow reports (#637)."""

from __future__ import annotations

from tau.adapters.journal_outbox import default_journal_client
from tau.contracts.journal import CaptureResult, JournalClient
from tau.domain.journal import query_all
from tau.domain.pr_provenance import (
    PR_PROVENANCE_KIND,
    FlowReport,
    PRProvenanceRecord,
    compute_flow_report,
    journal_records_to_pr_provenance,
    pr_provenance_to_journal_record,
)


def create(
    record: PRProvenanceRecord,
    *,
    journal_client: JournalClient | None = None,
) -> CaptureResult:
    """Capture a PR provenance record to the durable journal."""
    client = journal_client if journal_client is not None else default_journal_client()
    return client.capture(pr_provenance_to_journal_record(record))


def list(
    *,
    repo: str | None = None,
    journal_client: JournalClient | None = None,
) -> tuple[PRProvenanceRecord, ...]:
    """Query PR provenance records from the durable journal."""
    client = journal_client if journal_client is not None else default_journal_client()
    raw = query_all(client, kind=PR_PROVENANCE_KIND)
    return journal_records_to_pr_provenance(raw, repo=repo)


def report(
    *,
    repo: str,
    journal_client: JournalClient | None = None,
) -> FlowReport:
    """Compute a derived PR flow report from durable journal provenance records."""
    records = list(repo=repo, journal_client=journal_client)
    return compute_flow_report(records, repo=repo)
