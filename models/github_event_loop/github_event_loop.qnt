module github_event_loop {
  type Delivery = { id: int, ring: str }
  type Dispatch = { id: int, ring: str, subscriber: str }
  var journal: Set[int]
  var dispatches: List[Dispatch]
  var pointer: { merged: bool, retargeted: bool, armed: Set[int] }

  pure val deliveries = Set({ id: 1, ring: "public" }, { id: 2, ring: "private:a" })

  action init = all {
    journal' = Set(),
    dispatches' = [],
    pointer' = { merged: false, retargeted: false, armed: Set(1) },
  }

  action deliver(event: Delivery): bool = all {
    journal' = journal.union(Set(event.id)),
    dispatches' = if (journal.contains(event.id)) dispatches else
      dispatches.append({ id: event.id, ring: event.ring, subscriber: event.ring }),
    pointer' = pointer,
  }

  action movePointer = all {
    journal' = journal,
    dispatches' = dispatches,
    pointer' =
      if (not(pointer.merged)) { merged: true, retargeted: false, armed: Set() }
      else { merged: true, retargeted: true, armed: Set(2) },
  }

  action step = any {
    { nondet event = deliveries.oneOf(); deliver(event) },
    movePointer,
  }

  val inv_idempotent_delivery = deliveries.forall(event =>
    dispatches.indices().filter(i => dispatches[i].id == event.id).size() ==
      (if (journal.contains(event.id)) 1 else 0))
  val inv_boundary_scoped_dispatch = dispatches.indices().forall(i =>
    dispatches[i].ring == "public" or dispatches[i].subscriber == dispatches[i].ring)
  val inv_pointer_advances_safely = all {
    pointer.armed.size() <= 1,
    pointer.armed.contains(1) implies not(pointer.merged),
    pointer.armed.contains(2) implies (pointer.merged and pointer.retargeted),
  }
  val inv_all = inv_idempotent_delivery and inv_boundary_scoped_dispatch and inv_pointer_advances_safely

  action step_defect_duplicate_dispatch = all {
    journal' = Set(1),
    dispatches' = [
      { id: 1, ring: "public", subscriber: "public" },
      { id: 1, ring: "public", subscriber: "public" },
    ],
    pointer' = pointer,
  }

  action step_defect_cross_boundary_leak = all {
    journal' = Set(2),
    dispatches' = [{ id: 2, ring: "private:a", subscriber: "public" }],
    pointer' = pointer,
  }

  action step_defect_premature_pointer_arm = all {
    journal' = journal,
    dispatches' = dispatches,
    pointer' = { merged: true, retargeted: false, armed: Set(2) },
  }
}
