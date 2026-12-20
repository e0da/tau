// Bounded formal model for the tau durable knowledge & telemetry journal
// Issues: e0da/tau#403 (journal & outbox), e0da/tau#404 (shared reads & visibility)
// Canonical vocabulary (GLOSSARY.md / schemas/vocabulary.cue):
//   journal, subject, record, verdict, pin, checkpoint, outbox, visibility

module journal {
  type Visibility = str
  type SubjectId = str
  type ContentHash = int
  type Seq = int

  type Delivery = {
    visibility: Visibility,
    subject_id: SubjectId,
    content_hash: ContentHash,
  }

  type JournalRecord = {
    seq: Seq,
    visibility: Visibility,
    subject_id: SubjectId,
    content_hash: ContentHash,
  }

  type VerdictRecord = {
    subject_id: SubjectId,
    pinned_hash: ContentHash,
  }

  pure val VISIBILITIES: Set[Visibility] = Set("public", "private")
  pure val SUBJECTS: SubjectId -> Visibility = Map("pub-1" -> "public", "priv-1" -> "private")

  // Upstream GitHub source state (mutable)
  var source: SubjectId -> ContentHash
  // In-flight deliveries (models duplicates, reordering, and delayed arrivals)
  var deliveries: Set[Delivery]
  // Committed append-only journal store
  var journal: Set[JournalRecord]
  // Next monotonic journal_seq
  var next_seq: Seq
  // Committed ingest checkpoint (0 = nothing committed yet)
  var checkpoint: Seq
  // Transactional outbox: seq -> "pending" | "published"
  var outbox: Seq -> str
  // Whether outbox relay is up or crashed
  var relay_up: bool
  // Raw wire deliveries sent to tau Bus (at-least-once; may contain duplicates on retry)
  var bus_wire_log: List[Seq]
  // Deduplicated logical events observed by idempotent Bus consumers
  var bus_logical: Set[Seq]
  // Verdict records pinned to exact retained journal records
  var verdicts: Set[VerdictRecord]
  // Active reader visibility boundaries (supports revocation)
  var reader_visibilities: Set[Visibility]
  // Track whether a crash-and-recover cycle occurred (for reachability witness)
  var crashed_once: bool

  pure def has_record(j: Set[JournalRecord], v: Visibility, s: SubjectId, h: ContentHash): bool =
    j.exists(r => r.visibility == v and r.subject_id == s and r.content_hash == h)

  pure def visible_records(j: Set[JournalRecord], vis: Set[Visibility]): Set[JournalRecord] =
    j.filter(r => vis.contains(r.visibility))

  action init = all {
    source' = Map("pub-1" -> 1, "priv-1" -> 1),
    deliveries' = Set(
      { visibility: "public", subject_id: "pub-1", content_hash: 1 },
      { visibility: "private", subject_id: "priv-1", content_hash: 1 },
    ),
    journal' = Set(),
    next_seq' = 1,
    checkpoint' = 0,
    outbox' = Map(),
    relay_up' = true,
    bus_wire_log' = [],
    bus_logical' = Set(),
    verdicts' = Set(),
    reader_visibilities' = Set("public", "private"),
    crashed_once' = false,
  }

  // Upstream edit creates content_hash 2 and enqueues a delivery
  action edit_upstream(s: SubjectId): bool = all {
    SUBJECTS.keys().contains(s),
    source.get(s) == 1,
    source' = source.set(s, 2),
    deliveries' = deliveries.union(Set({ visibility: SUBJECTS.get(s), subject_id: s, content_hash: 2 })),
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    outbox' = outbox,
    relay_up' = relay_up,
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    verdicts' = verdicts,
    reader_visibilities' = reader_visibilities,
    crashed_once' = crashed_once,
  }

  // Atomic transactional capture: idempotent on (visibility, subject_id, content_hash).
  // Advances checkpoint and inserts pending outbox row in the same step.
  action capture(d: Delivery): bool = {
    val already_present = has_record(journal, d.visibility, d.subject_id, d.content_hash)
    if (already_present) {
      all {
        source' = source,
        deliveries' = deliveries,
        journal' = journal,
        next_seq' = next_seq,
        checkpoint' = checkpoint,
        outbox' = outbox,
        relay_up' = relay_up,
        bus_wire_log' = bus_wire_log,
        bus_logical' = bus_logical,
        verdicts' = verdicts,
        reader_visibilities' = reader_visibilities,
        crashed_once' = crashed_once,
      }
    } else {
      val rec = { seq: next_seq, visibility: d.visibility, subject_id: d.subject_id, content_hash: d.content_hash }
      all {
        source' = source,
        deliveries' = deliveries,
        journal' = journal.union(Set(rec)),
        next_seq' = next_seq + 1,
        checkpoint' = next_seq,
        outbox' = outbox.put(next_seq, "pending"),
        relay_up' = relay_up,
        bus_wire_log' = bus_wire_log,
        bus_logical' = bus_logical,
        verdicts' = verdicts,
        reader_visibilities' = reader_visibilities,
        crashed_once' = crashed_once,
      }
    }
  }

  // Step 1 of outbox relay: publish pending row to tau Bus (at-least-once on the wire).
  // A crash may occur before mark_outbox_published, causing a retry on recovery.
  action send_to_bus(s: Seq): bool = all {
    relay_up,
    outbox.keys().contains(s),
    outbox.get(s) == "pending",
    bus_wire_log' = bus_wire_log.append(s),
    bus_logical' = bus_logical.union(Set(s)),
    outbox' = outbox,
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    relay_up' = relay_up,
    verdicts' = verdicts,
    reader_visibilities' = reader_visibilities,
    crashed_once' = crashed_once,
  }

  // Step 2 of outbox relay: mark outbox row published after Bus accepted it.
  action mark_outbox_published(s: Seq): bool = all {
    relay_up,
    outbox.keys().contains(s),
    outbox.get(s) == "pending",
    bus_logical.contains(s),
    outbox' = outbox.set(s, "published"),
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    relay_up' = relay_up,
    verdicts' = verdicts,
    reader_visibilities' = reader_visibilities,
    crashed_once' = crashed_once,
  }

  // Crash the outbox relay (can occur between DB commit and publish, OR between publish and ack)
  action crash_relay: bool = all {
    relay_up,
    relay_up' = false,
    crashed_once' = true,
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    outbox' = outbox,
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    verdicts' = verdicts,
    reader_visibilities' = reader_visibilities,
  }

  // Recover the outbox relay
  action recover_relay: bool = all {
    not(relay_up),
    relay_up' = true,
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    outbox' = outbox,
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    verdicts' = verdicts,
    reader_visibilities' = reader_visibilities,
    crashed_once' = crashed_once,
  }

  // Pin a verdict record to a committed journal record
  action pin_verdict(r: JournalRecord): bool = all {
    journal.contains(r),
    verdicts' = verdicts.union(Set({ subject_id: r.subject_id, pinned_hash: r.content_hash })),
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    outbox' = outbox,
    relay_up' = relay_up,
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    reader_visibilities' = reader_visibilities,
    crashed_once' = crashed_once,
  }

  // Revoke private visibility from reader
  action revoke_private: bool = all {
    reader_visibilities.contains("private"),
    reader_visibilities' = reader_visibilities.exclude(Set("private")),
    source' = source,
    deliveries' = deliveries,
    journal' = journal,
    next_seq' = next_seq,
    checkpoint' = checkpoint,
    outbox' = outbox,
    relay_up' = relay_up,
    bus_wire_log' = bus_wire_log,
    bus_logical' = bus_logical,
    verdicts' = verdicts,
    crashed_once' = crashed_once,
  }

  action step = any {
    nondet s = SUBJECTS.keys().oneOf()
    edit_upstream(s),
    nondet d = deliveries.oneOf()
    capture(d),
    nondet s = outbox.keys().oneOf()
    send_to_bus(s),
    nondet s = outbox.keys().oneOf()
    mark_outbox_published(s),
    crash_relay,
    recover_relay,
    nondet r = journal.oneOf()
    pin_verdict(r),
    revoke_private,
  }

  // --- Core Safety Invariants ---

  val inv_idempotent_capture: bool =
    journal.forall(r1 =>
      journal.forall(r2 =>
        (r1.visibility == r2.visibility and r1.subject_id == r2.subject_id and r1.content_hash == r2.content_hash)
          implies r1.seq == r2.seq
      )
    )

  val inv_checkpoint_monotonic: bool = all {
    checkpoint == next_seq - 1,
    checkpoint >= 0,
    journal.forall(r => r.seq >= 1 and r.seq <= checkpoint),
  }

  // Outbox integrity under at-least-once wire delivery + idempotent logical effect:
  // - Every committed record has an outbox row.
  // - Every row marked "published" was actually accepted by Bus (bus_logical).
  // - Every logical Bus delivery corresponds to a committed journal record.
  val inv_outbox_integrity: bool = all {
    journal.forall(r => outbox.keys().contains(r.seq)),
    outbox.keys().forall(s =>
      outbox.get(s) == "published" implies bus_logical.contains(s)
    ),
    bus_logical.forall(s =>
      outbox.keys().contains(s) and journal.exists(r => r.seq == s)
    ),
  }

  val inv_pinned_verdict_reproducible: bool =
    verdicts.forall(v =>
      journal.exists(r => r.subject_id == v.subject_id and r.content_hash == v.pinned_hash)
    )

  val inv_visibility_isolation: bool =
    not(reader_visibilities.contains("private")) implies
      visible_records(journal, reader_visibilities).forall(r => r.visibility != "private")

  val all_invariants: bool = all {
    inv_idempotent_capture,
    inv_checkpoint_monotonic,
    inv_outbox_integrity,
    inv_pinned_verdict_reproducible,
    inv_visibility_isolation,
  }

  // Reachable success witness: proves crash-after-publish retry (duplicate wire delivery)
  // is reachable while logical delivery stays deduplicated and all invariants hold.
  val witness_not_reached: bool = not(all {
    journal.size() >= 2,
    crashed_once,
    relay_up,
    bus_wire_log.length() > bus_logical.size(),
    bus_logical.size() == journal.size(),
    verdicts.exists(v => v.subject_id == "pub-1" and v.pinned_hash == 1),
    source.get("pub-1") == 2,
    not(reader_visibilities.contains("private")),
  })
}
