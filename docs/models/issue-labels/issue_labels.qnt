module issue_labels {
  type Snapshot = { kind: str, labels: Set[str], catalog: Set[str], authorized: bool }
  type Result = { catalog: Set[str], labels: Set[str], disposition: str }

  val kinds = Set("tep", "adr", "bug", "enhancement")
  var input: Snapshot
  var result: Result
  var applied: bool

  pure def reconcile(s: Snapshot): Result = {
    val expected = Set(s.kind)
    val conflicting = s.labels.intersect(kinds).exclude(expected)
    val disposition =
      if (not(s.authorized)) "denied"
      else if (not(kinds.contains(s.kind)) or conflicting != Set()) "triage"
      else "classified"
    {
      disposition: disposition,
      catalog: if (disposition == "classified") s.catalog.union(expected) else s.catalog,
      labels: if (disposition == "classified") s.labels.union(expected) else s.labels,
    }
  }

  action init = {
    nondet kind = kinds.union(Set("unknown")).oneOf()
    nondet existing = Set(Set(), Set("tep"), Set("adr"), Set("nit"), Set("tep", "nit")).oneOf()
    nondet catalog = Set(Set("nit"), kinds.union(Set("nit"))).oneOf()
    nondet authorized = Set(true, false).oneOf()
    all {
      input' = { kind: kind, labels: existing.intersect(catalog), catalog: catalog, authorized: authorized },
      result' = { labels: existing.intersect(catalog), catalog: catalog, disposition: "pending" },
      applied' = false,
    }
  }

  action record(outcome: Result): bool = all {
    input' = input,
    result' = outcome,
    applied' = true,
  }

  action step = record(reconcile({ ...input, catalog: result.catalog, labels: result.labels }))

  val inv_authority = (applied and not(input.authorized)) implies
    (result.disposition == "denied" and result.catalog == input.catalog and result.labels == input.labels)
  val inv_triage = (applied and input.authorized and
    (not(kinds.contains(input.kind)) or input.labels.intersect(kinds).exclude(Set(input.kind)) != Set())) implies
    (result.disposition == "triage" and result.catalog == input.catalog and result.labels == input.labels)
  val inv_projection = (applied and input.authorized and kinds.contains(input.kind) and
    input.labels.intersect(kinds).exclude(Set(input.kind)) == Set()) implies
    (result.disposition == "classified" and result.labels.intersect(kinds) == Set(input.kind) and
      result.catalog.contains(input.kind))
  val inv_preservation = applied implies
    (input.labels.exclude(kinds).subseteq(result.labels) and input.catalog.subseteq(result.catalog))
  val inv_idempotence = applied implies
    (reconcile({ ...input, catalog: result.catalog, labels: result.labels }) == result)

  val repaired_tep = applied and input.kind == "tep" and input.labels == Set("nit") and
    not(input.catalog.contains("tep")) and result.disposition == "classified" and
    result.labels == Set("tep", "nit") and result.catalog.contains("tep")

  val denied_adr = applied and input.kind == "adr" and not(input.authorized) and
    input.labels == Set() and result.disposition == "denied" and
    result.labels == input.labels and result.catalog == input.catalog
  val conflicting_kind = applied and input.kind == "tep" and input.authorized and
    input.labels == Set("adr") and result.disposition == "triage" and
    result.labels == input.labels and result.catalog == input.catalog
  val unknown_kind = applied and input.kind == "unknown" and input.authorized and
    result.disposition == "triage" and result.labels == input.labels and result.catalog == input.catalog
  val preserved_nit = applied and input.kind == "bug" and input.labels == Set("nit") and
    result.disposition == "classified" and result.labels == Set("bug", "nit") and
    input.catalog.subseteq(result.catalog)
  val repeat_repair = repaired_tep and
    reconcile({ ...input, catalog: result.catalog, labels: result.labels }) == result
}
