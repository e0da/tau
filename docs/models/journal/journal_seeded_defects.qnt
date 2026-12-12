// Seeded defects for docs/models/journal/journal.qnt — one deliberate violation per invariant

module journal_seeded_defects {
  import journal.* from "./journal"

  action step_defect_duplicate_capture = any {
    step,
    nondet d = deliveries.oneOf()
    val rec = { seq: next_seq, visibility: d.visibility, subject_id: d.subject_id, content_hash: d.content_hash }
    all {
      has_record(journal, d.visibility, d.subject_id, d.content_hash),
      journal' = journal.union(Set(rec)),
      next_seq' = next_seq + 1,
      checkpoint' = next_seq,
      outbox' = outbox.put(next_seq, "pending"),
      source' = source,
      deliveries' = deliveries,
      relay_up' = relay_up,
      bus_wire_log' = bus_wire_log,
      bus_logical' = bus_logical,
      verdicts' = verdicts,
      reader_visibilities' = reader_visibilities,
      crashed_once' = crashed_once,
    },
  }

  action step_defect_checkpoint_outruns = any {
    step,
    all {
      checkpoint' = checkpoint + 1,
      source' = source,
      deliveries' = deliveries,
      journal' = journal,
      next_seq' = next_seq,
      outbox' = outbox,
      relay_up' = relay_up,
      bus_wire_log' = bus_wire_log,
      bus_logical' = bus_logical,
      verdicts' = verdicts,
      reader_visibilities' = reader_visibilities,
      crashed_once' = crashed_once,
    },
  }

  action step_defect_missing_outbox = any {
    step,
    nondet d = deliveries.oneOf()
    val rec = { seq: next_seq, visibility: d.visibility, subject_id: d.subject_id, content_hash: d.content_hash }
    all {
      not(has_record(journal, d.visibility, d.subject_id, d.content_hash)),
      journal' = journal.union(Set(rec)),
      next_seq' = next_seq + 1,
      checkpoint' = next_seq,
      outbox' = outbox,
      source' = source,
      deliveries' = deliveries,
      relay_up' = relay_up,
      bus_wire_log' = bus_wire_log,
      bus_logical' = bus_logical,
      verdicts' = verdicts,
      reader_visibilities' = reader_visibilities,
      crashed_once' = crashed_once,
    },
  }

  action step_defect_overwrite_record = any {
    step,
    nondet r = journal.oneOf()
    all {
      verdicts.exists(v => v.subject_id == r.subject_id and v.pinned_hash == r.content_hash),
      journal' = journal.exclude(Set(r)),
      source' = source,
      deliveries' = deliveries,
      next_seq' = next_seq,
      checkpoint' = checkpoint,
      outbox' = outbox,
      relay_up' = relay_up,
      bus_wire_log' = bus_wire_log,
      bus_logical' = bus_logical,
      verdicts' = verdicts,
      reader_visibilities' = reader_visibilities,
      crashed_once' = crashed_once,
    },
  }

  val inv_visibility_buggy_filter: bool =
    not(reader_visibilities.contains("private")) implies
      journal.forall(r => r.visibility != "private")
}
