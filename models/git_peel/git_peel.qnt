module git_peel {
  type Tree = Set[(int, int)]
  pure val original = Set((0, 1), (1, 1), (2, 1))
  pure val diverged = Set((0, 0))

  var base: Tree
  var peel: Tree
  var trunk: Tree
  var previousPeel: Tree
  var peelHistory: List[Tree]
  var previousPeelHistory: List[Tree]
  var selected: Tree
  var operation: str

  pure def pathNames(tree: Tree): Set[int] = tree.map(entry => entry._1)

  action init = all {
    base' = Set(), peel' = diverged, trunk' = original,
    previousPeel' = diverged, selected' = Set(), operation' = "init",
    peelHistory' = List(diverged), previousPeelHistory' = List(diverged),
  }

  action record(
    op: str, paths: Tree, nextBase: Tree, nextPeel: Tree, nextTrunk: Tree, history: List[Tree]
  ): bool = all {
    operation' = op, selected' = paths, previousPeel' = peel,
    base' = nextBase, peel' = nextPeel, trunk' = nextTrunk,
    peelHistory' = history, previousPeelHistory' = peelHistory,
  }

  action stepNew = {
    nondet paths = trunk.filter(entry => not(pathNames(peel).contains(entry._1))).powerset().oneOf()
    all {
      paths.size() > 0,
      record("new", paths, base, peel.union(paths), trunk, peelHistory.append(peel.union(paths))),
    }
  }

  action stepFix = {
    nondet names = pathNames(peel).powerset().oneOf()
    val paths = peel.union(trunk).filter(entry => names.contains(entry._1))
    val fixed = (peel.exclude(paths)).union(trunk.intersect(paths))
    val history = if (fixed == peel) peelHistory else peelHistory.append(fixed)
    record("fix", paths, base, fixed, trunk, history)
  }

  action stepSync = record("sync", Set(), peel, peel, trunk, peelHistory)
  action step = any { stepNew, stepFix, stepSync }

  action step_defect_outside_trunk =
    record("new", Set((3, 1)), base, peel.union(Set((3, 1))), trunk, peelHistory)
  action step_defect_mutate_trunk =
    record("sync", Set(), peel, peel, trunk.exclude(Set((2, 1))), peelHistory)
  action step_defect_amend_fix =
    record("fix", Set((0, 0), (0, 1)), base, Set((0, 1)), trunk, List(Set((0, 1))))

  val inv_trunk_preserved = trunk == original
  val inv_containment = pathNames(base).subseteq(pathNames(peel)) and
    pathNames(peel).subseteq(pathNames(trunk))
  val inv_progress = (operation == "new") implies
    (previousPeel.subseteq(peel) and previousPeel != peel)
  val inv_fix = (operation == "fix") implies
    (peel.intersect(selected) == trunk.intersect(selected) and
      peel.exclude(selected) == previousPeel.exclude(selected))
  val inv_sync = (operation == "sync") implies
    (base == previousPeel and trunk.exclude(base) == original.exclude(previousPeel))
  val inv_fix_history = (operation == "fix") implies (
    peelHistory == (if (peel == previousPeel) previousPeelHistory else previousPeelHistory.append(peel))
  )
  val inv_all = inv_trunk_preserved and inv_containment and inv_progress and inv_fix and inv_sync and inv_fix_history
}
