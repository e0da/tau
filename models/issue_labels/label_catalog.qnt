module label_catalog {
  type Label = { name: str, color: str, description: str }
  type Catalog = Set[Label]

  val declared = Set(
    { name: "tep", color: "5319e7", description: "Tau Enhancement Proposal" },
    { name: "miss", color: "b60205", description: "Recorded workflow failure" },
  )
  val unmanaged = { name: "nit", color: "c5def5", description: "Review follow-up" }
  val old_tep = { name: "tep", color: "ffffff", description: "Proposal" }
  val edited_tep = { ...old_tep, color: "000000" }

  var before: Catalog
  var live: Catalog
  var prior: Catalog
  var observed: Catalog
  var authorized: bool
  var phase: str

  pure def plan(catalog: Catalog): Catalog = declared.exclude(catalog)
  pure def apply(catalog: Catalog, changes: Catalog): Catalog =
    catalog.filter(label => not(changes.exists(change => change.name == label.name))).union(changes)

  action init = {
    nondet original = Set(Set(unmanaged), Set(unmanaged, old_tep), declared.union(Set(unmanaged))).oneOf()
    nondet authority = Set(true, false).oneOf()
    all {
      before' = original,
      live' = original,
      prior' = original,
      observed' = original,
      authorized' = authority,
      phase' = "initial",
    }
  }

  action progress(catalog: Catalog, snapshot: Catalog, stage: str): bool = all {
    live' = catalog,
    prior' = live,
    observed' = snapshot,
    phase' = stage,
    before' = before,
    authorized' = authorized,
  }

  action step = any {
    all { phase == "initial", progress(live, live, "planned") },
    all { phase == "planned", progress(apply(live, Set(edited_tep)), observed, "drifted") },
    all {
      Set("planned", "drifted").contains(phase),
      if (authorized and live == observed)
        progress(apply(live, plan(observed)), observed, "applied")
      else progress(live, observed, "refused"),
    },
  }

  val inv_read_only = (phase == "planned") implies (live == prior and observed == prior)
  val inv_guard = (phase == "applied") implies (authorized and observed == prior)
  val inv_convergence = (phase == "applied") implies (plan(live) == Set() and live.contains(unmanaged))
  val inv_refusal = (phase == "refused") implies (live == prior)

  val catalog_converges = phase == "applied" and before.contains(old_tep) and
    live == declared.union(Set(unmanaged)) and plan(live) == Set()
  val stale_plan_refused = phase == "refused" and authorized and live.contains(edited_tep)
}
