module chatgpt_export {
  pure val nodes = 0.to(2)
  pure val possibleEdges = tuples(nodes, nodes).filter(pair => pair._1 != pair._2)

  pure def reachable(graph: Set[(int, int)]): Set[(int, int)] =
    nodes.fold(graph, (paths, via) => paths.union(tuples(nodes, nodes).filter(pair =>
      paths.contains((pair._1, via)) and paths.contains((via, pair._2)))))

  pure def acyclic(graph: Set[(int, int)]): bool =
    reachable(graph).forall(pair => pair._1 != pair._2)

  var edges: Set[(int, int)]
  var referenced: Set[int]
  var fetched: Set[int]
  var omitted: Set[int]
  var phase: str
  var verified: bool

  action collect(graph: Set[(int, int)], refs: Set[int], saved: Set[int], missing: Set[int]): bool = all {
    edges' = graph, referenced' = refs, fetched' = saved, omitted' = missing,
    phase' = "staged", verified' = false,
  }

  action advance(nextPhase: str, checked: bool): bool = all {
    edges' = edges, referenced' = referenced, fetched' = fetched, omitted' = omitted,
    phase' = nextPhase, verified' = checked,
  }

  action init = all {
    edges' = Set(), referenced' = Set(), fetched' = Set(), omitted' = Set(),
    phase' = "idle", verified' = false,
  }

  action step = any {
    {
      nondet graph = possibleEdges.powerset().oneOf()
      nondet refs = nodes.powerset().oneOf()
      nondet successes = nodes.powerset().oneOf()
      val saved = refs.intersect(successes)
      collect(if (acyclic(graph)) graph else edges, refs, saved, refs.exclude(saved))
    },
    all { phase == "staged", advance("verified", true) },
    all { phase == "verified", advance("published", verified) },
  }

  action step_defect_cycle = collect(Set((0, 1), (1, 2), (2, 0)), Set(), Set(), Set())
  action step_defect_silent_drop = collect(Set(), Set(0), Set(), Set())
  action step_defect_unverified_rename = if (phase == "idle")
    collect(Set(), Set(), Set(), Set()) else advance("published", false)

  val inv_accounting = fetched.union(omitted) == referenced and fetched.intersect(omitted) == Set()
  val inv_atomic = phase == "published" implies verified
  val inv_acyclic = acyclic(edges)
  val inv_all = inv_accounting and inv_atomic and inv_acyclic
}
