module git_peel {
  var base: Set[int]
  var peel: Set[int]
  var trunk: Set[int]
  var original: Set[int]
  var previousBase: Set[int]
  var previousPeel: Set[int]
  var selected: Set[int]
  var operation: str

  action init = all {
    base' = Set(), peel' = Set(), trunk' = Set(0, 1, 2),
    original' = Set(0, 1, 2), previousBase' = Set(), previousPeel' = Set(),
    selected' = Set(), operation' = "init",
  }
  action step = {
    nondet op = Set("new", "fix", "sync").oneOf()
    nondet paths = (if (op == "fix") trunk else trunk.exclude(peel)).powerset().oneOf()
    val nextPeel = if (op == "new" or op == "fix") peel.union(paths) else peel
    val nextBase = if (op == "sync") peel else base
    all {
      op != "new" or paths.size() > 0,
      operation' = op, selected' = paths, previousBase' = base, previousPeel' = peel,
      base' = nextBase, peel' = nextPeel, trunk' = nextPeel.union(trunk.exclude(nextPeel)),
      original' = original,
    }
  }

  val inv_tree = trunk == original
  val inv_containment = base.subseteq(peel) and peel.subseteq(trunk)
  val inv_progress = (operation == "new") implies
    (previousPeel.subseteq(peel) and previousPeel != peel)
  val inv_fix = (operation == "fix") implies
    (peel.intersect(selected) == trunk.intersect(selected) and
      peel.exclude(selected) == previousPeel.exclude(selected))
  val inv_sync = (operation == "sync") implies
    (base == previousPeel and trunk.exclude(base) == original.exclude(previousPeel))
  val inv_all = inv_tree and inv_containment and inv_progress and inv_fix and inv_sync
}
