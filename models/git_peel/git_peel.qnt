module git_peel {
  type Tree = Set[(int, int)]
  pure val original = Set((0, 1), (1, 1), (2, 1))
  pure val diverged = Set((0, 0))

  var base: Tree
  var peel: Tree
  var trunk: Tree
  var previousPeel: Tree
  var selected: Tree
  var operation: str

  pure def pathNames(tree: Tree): Set[int] = tree.map(entry => entry._1)

  action init = all {
    base' = Set(), peel' = diverged, trunk' = original,
    previousPeel' = diverged, selected' = Set(), operation' = "init",
  }

  action record(op: str, paths: Tree, nextBase: Tree, nextPeel: Tree, nextTrunk: Tree): bool = all {
    operation' = op, selected' = paths, previousPeel' = peel,
    base' = nextBase, peel' = nextPeel, trunk' = nextTrunk,
  }

  action stepNew = {
    nondet paths = trunk.filter(entry => not(pathNames(peel).contains(entry._1))).powerset().oneOf()
    all {
      paths.size() > 0,
      record("new", paths, base, peel.union(paths), trunk),
    }
  }

  action stepFix = {
    nondet names = pathNames(peel).powerset().oneOf()
    val paths = peel.union(trunk).filter(entry => names.contains(entry._1))
    record("fix", paths, base, (peel.exclude(paths)).union(trunk.intersect(paths)), trunk)
  }

  action stepSync = record("sync", Set(), peel, peel, trunk)
  action step = any { stepNew, stepFix, stepSync }

  action step_defect_outside_trunk = record("new", Set((3, 1)), base, peel.union(Set((3, 1))), trunk)
  action step_defect_mutate_trunk = record("sync", Set(), peel, peel, trunk.exclude(Set((2, 1))))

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
  val inv_all = inv_trunk_preserved and inv_containment and inv_progress and inv_fix and inv_sync
}
