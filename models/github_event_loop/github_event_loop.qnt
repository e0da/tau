module github_event_loop {
  type Delivery = { id: int, ring: str, visibility: str, kind: str }
  type Subscriber = { id: str, ring: str }
  type Dispatch = { event: Delivery, subscriber: Subscriber }
  var journal: Set[Delivery]
  var dispatches: List[Dispatch]
  var pointer: { merged: bool, base: str, armed: Set[int] }

  pure val SUBSCRIBERS = Set({ id: "sub_primary", ring: "primary" }, { id: "sub_secondary", ring: "secondary" })
  pure val merged = { id: 1, ring: "primary", visibility: "public", kind: "pull_request_merged" }
  pure val retargeted = { id: 2, ring: "primary", visibility: "private", kind: "pull_request_retargeted" }
  pure val deliveries = Set(merged, retargeted)

  pure def authorized(event: Delivery, sub: Subscriber): bool =
    event.visibility == "public" or event.ring == sub.ring

  action init = all {
    journal' = Set(),
    dispatches' = [],
    pointer' = { merged: false, base: "stack", armed: Set(1) },
  }

  action deliver(event: Delivery, dedup: bool, scoped: bool): bool = all {
    journal' = journal.union(Set(event)),
    dispatches' = if (dedup and journal.exists(saved => saved.id == event.id)) dispatches else
      SUBSCRIBERS.filter(sub => not(scoped) or authorized(event, sub))
        .fold(dispatches, (log, sub) => log.append({ event: event, subscriber: sub })),
    pointer' = pointer,
  }

  def dispatched(event: Delivery): bool =
    journal.contains(event) and dispatches.indices().exists(i => dispatches[i].event == event)

  action movePointer(requireMain: bool): bool = all {
    dispatched(merged),
    journal' = journal,
    dispatches' = dispatches,
    pointer' = {
      merged: true,
      base: if (dispatched(retargeted)) "main" else pointer.base,
      armed: if (not(requireMain) or (if (dispatched(retargeted)) "main" else pointer.base) == "main") Set(2) else Set(),
    },
  }

  action step = any {
    { nondet event = deliveries.oneOf(); deliver(event, true, true) },
    movePointer(true),
  }

  val inv_idempotent_delivery = deliveries.forall(event =>
    SUBSCRIBERS.filter(sub => authorized(event, sub)).forall(sub =>
      dispatches.indices().filter(i => dispatches[i].event.id == event.id and dispatches[i].subscriber == sub).size() ==
        (if (journal.contains(event)) 1 else 0)))
  val inv_boundary_scoped_dispatch = dispatches.indices().forall(i =>
    authorized(dispatches[i].event, dispatches[i].subscriber))
  val inv_pointer_advances_safely = all {
    pointer.armed.size() <= 1,
    pointer.armed.contains(1) implies not(pointer.merged),
    pointer.armed.contains(2) implies (pointer.merged and pointer.base == "main" and dispatched(merged) and dispatched(retargeted)),
  }
  val inv_all = inv_idempotent_delivery and inv_boundary_scoped_dispatch and inv_pointer_advances_safely

  action step_defect_duplicate_dispatch = deliver(merged, false, true)
  action step_defect_cross_boundary_leak = deliver(retargeted, true, false)
  action step_defect_premature_pointer_arm =
    if (journal.contains(merged)) movePointer(false) else deliver(merged, true, true)
}
