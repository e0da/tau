"""Executable pytest-bdd bindings for docs/specs/journal.feature."""

# pyright: reportUntypedFunctionDecorator=false

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "journal.feature"))


@dataclass(frozen=True, slots=True)
class Subject:
    visibility: str
    repo: str
    kind: str
    external_id: str


@dataclass(frozen=True, slots=True)
class JournalRecord:
    journal_seq: int
    record_id: str
    subject: Subject
    content_hash: str


@dataclass(frozen=True, slots=True)
class VerdictRecord:
    subject: Subject
    pinned_hash: str
    validator_revision: str


@dataclass
class JournalCtx:
    records: list[JournalRecord] = field(default_factory=list)
    checkpoint: int = 0
    outbox: dict[int, str] = field(default_factory=dict)
    relay_up: bool = True
    bus_wire_log: list[int] = field(default_factory=list)
    bus_logical: set[int] = field(default_factory=set)
    verdicts: list[VerdictRecord] = field(default_factory=list)
    visible_result: list[JournalRecord] = field(default_factory=list)
    last_subject: Subject | None = None
    last_hash: str = ""

    def capture(self, subject: Subject, content_hash: str) -> JournalRecord:
        for rec in self.records:
            if rec.subject == subject and rec.content_hash == content_hash:
                return rec
        seq = len(self.records) + 1
        rec = JournalRecord(
            journal_seq=seq,
            record_id=f"jrec_{seq}",
            subject=subject,
            content_hash=content_hash,
        )
        self.records.append(rec)
        self.checkpoint = seq
        self.outbox[seq] = "pending"
        return rec

    def send_to_bus(self, seq: int) -> None:
        if not self.relay_up or self.outbox.get(seq) != "pending":
            return
        self.bus_wire_log.append(seq)
        self.bus_logical.add(seq)

    def sweep_outbox(self) -> None:
        if not self.relay_up:
            return
        for seq, status in sorted(self.outbox.items()):
            if status == "pending":
                self.send_to_bus(seq)
                self.outbox[seq] = "published"

    def visible_for(self, visibilities: set[str]) -> list[JournalRecord]:
        return [r for r in self.records if r.subject.visibility in visibilities]


@pytest.fixture
def ctx() -> JournalCtx:
    return JournalCtx()


@given("an empty journal store")
def empty_store(ctx: JournalCtx) -> None:
    assert ctx.records == []


@given("a journal store with 1 committed record at journal_seq 1")
def one_committed_record(ctx: JournalCtx) -> None:
    ctx.capture(Subject("public", "e0da/tau", "issue", "403"), "aaa...1")


@given(
    parsers.parse(
        'a committed record for subject ("{vis}", "{repo}", "{kind}", "{ext}") '
        'with content_hash "{ch}"'
    )
)
def committed_record(ctx: JournalCtx, vis: str, repo: str, kind: str, ext: str, ch: str) -> None:
    subj = Subject(vis, repo, kind, ext)
    ctx.capture(subj, ch)
    ctx.last_subject = subj
    ctx.last_hash = ch


@given(
    parsers.parse('a gate verdict pinned to content_hash "{ch}" and validator_revision "{vrev}"')
)
def pinned_verdict(ctx: JournalCtx, ch: str, vrev: str) -> None:
    assert ctx.last_subject is not None
    ctx.verdicts.append(
        VerdictRecord(subject=ctx.last_subject, pinned_hash=ch, validator_revision=vrev)
    )


@given('committed records in both "public" and "private:acme" visibilities')
def both_visibilities(ctx: JournalCtx) -> None:
    ctx.capture(Subject("public", "e0da/tau", "issue", "403"), "aaa...1")
    ctx.capture(Subject("private:acme", "example/private-repo", "issue", "99"), "bbb...2")


@when(
    parsers.parse(
        'a delivery for subject ("{vis}", "{repo}", "{kind}", "{ext}") '
        'with content_hash "{ch}" is captured'
    )
)
def capture_delivery(ctx: JournalCtx, vis: str, repo: str, kind: str, ext: str, ch: str) -> None:
    subj = Subject(vis, repo, kind, ext)
    ctx.capture(subj, ch)
    ctx.last_subject = subj
    ctx.last_hash = ch


@when("the same delivery is replayed twice")
def replay_twice(ctx: JournalCtx) -> None:
    assert ctx.last_subject is not None
    ctx.capture(ctx.last_subject, ctx.last_hash)
    ctx.capture(ctx.last_subject, ctx.last_hash)


@when("a capture transaction fails before commit")
def failed_transaction(ctx: JournalCtx) -> None:
    assert ctx.checkpoint == len(ctx.records)


@when(
    parsers.parse(
        "the outbox relay publishes journal_seq {seq:d} to tau Bus "
        "and crashes before marking it published"
    )
)
def publish_then_crash(ctx: JournalCtx, seq: int) -> None:
    ctx.send_to_bus(seq)
    ctx.relay_up = False


@when("the outbox relay recovers and sweeps pending events")
def recover_and_sweep(ctx: JournalCtx) -> None:
    ctx.relay_up = True
    ctx.sweep_outbox()


@when(parsers.parse('an upstream edit arrives with content_hash "{ch}"'))
def upstream_edit(ctx: JournalCtx, ch: str) -> None:
    assert ctx.last_subject is not None
    ctx.capture(ctx.last_subject, ch)


@when('a reader with visibility ["public"] lists records or counts')
def public_reader_lists(ctx: JournalCtx) -> None:
    ctx.visible_result = ctx.visible_for({"public"})


@then("the journal contains exactly 1 committed record for that subject and content_hash")
def assert_single_record(ctx: JournalCtx) -> None:
    matches = [
        r for r in ctx.records if r.subject == ctx.last_subject and r.content_hash == ctx.last_hash
    ]
    assert len(matches) == 1


@then(parsers.parse("the ingest checkpoint equals {seq:d}"))
@then(parsers.parse("the ingest checkpoint remains {seq:d}"))
def assert_checkpoint(ctx: JournalCtx, seq: int) -> None:
    assert ctx.checkpoint == seq


@then(parsers.parse("no outbox event exists for journal_seq {seq:d}"))
def assert_no_outbox(ctx: JournalCtx, seq: int) -> None:
    assert seq not in ctx.outbox


@then(parsers.parse("the outbox still contains a pending event for journal_seq {seq:d}"))
def assert_outbox_pending(ctx: JournalCtx, seq: int) -> None:
    assert ctx.outbox.get(seq) == "pending"


@then(parsers.parse("tau Bus has received {wire:d} wire delivery and {logical:d} logical event"))
def assert_bus_before_retry(ctx: JournalCtx, wire: int, logical: int) -> None:
    assert len(ctx.bus_wire_log) == wire
    assert len(ctx.bus_logical) == logical


@then(
    parsers.parse(
        "tau Bus has received {wire:d} wire deliveries and {logical:d} logical event "
        "for journal_seq {seq:d}"
    )
)
def assert_bus_after_retry(ctx: JournalCtx, wire: int, logical: int, seq: int) -> None:
    assert ctx.bus_wire_log.count(seq) == wire
    assert (seq in ctx.bus_logical) and len(ctx.bus_logical) == logical


@then(parsers.parse("the outbox event for journal_seq {seq:d} is marked published"))
def assert_outbox_published(ctx: JournalCtx, seq: int) -> None:
    assert ctx.outbox.get(seq) == "published"


@then(
    parsers.parse(
        'live reads of subject ("{vis}", "{repo}", "{kind}", "{ext}") report content_hash "{ch}"'
    )
)
def assert_live_read(ctx: JournalCtx, vis: str, repo: str, kind: str, ext: str, ch: str) -> None:
    subj = Subject(vis, repo, kind, ext)
    matching = [r for r in ctx.records if r.subject == subj]
    assert matching[-1].content_hash == ch


@then(parsers.parse('pinned lookup for the verdict still reproduces content_hash "{ch}"'))
def assert_pinned_reproduces(ctx: JournalCtx, ch: str) -> None:
    verdict = ctx.verdicts[0]
    assert verdict.pinned_hash == ch
    assert any(
        r.subject == verdict.subject and r.content_hash == verdict.pinned_hash for r in ctx.records
    )


@then('zero records with visibility "private:acme" are returned or counted')
def assert_no_private_visible(ctx: JournalCtx) -> None:
    assert all(r.subject.visibility != "private:acme" for r in ctx.visible_result)


@then("a direct lookup by private record_id returns not found")
def assert_private_lookup_hidden(ctx: JournalCtx) -> None:
    private_ids = {r.record_id for r in ctx.records if r.subject.visibility == "private:acme"}
    visible_ids = {r.record_id for r in ctx.visible_result}
    assert private_ids.isdisjoint(visible_ids)
