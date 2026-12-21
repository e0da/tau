module chatgpt_export {
  pure def recordOmission(ref: bool, fetchOk: bool, dropFailed: bool): bool =
    ref and not(fetchOk) and not(dropFailed)

  pure def publish(stageOk: bool, renameOk: bool, allowPartial: bool): bool =
    (stageOk or allowPartial) and renameOk

  var referenced: bool
  var fetched: bool
  var omitted: bool
  var staged: bool
  var renamed: bool
  var published: bool
  var parents: Set[(int, int)]

  action init = all {
    referenced' = false, fetched' = false, omitted' = false,
    staged' = false, renamed' = false, published' = false, parents' = Set(),
  }
  action step = {
    nondet ref = Set(false, true).oneOf()
    nondet fetchOk = Set(false, true).oneOf()
    nondet stageOk = Set(false, true).oneOf()
    nondet renameOk = Set(false, true).oneOf()
    nondet edges = Set((1, 0), (2, 0), (2, 1)).powerset().oneOf()
    all {
      referenced' = ref, fetched' = (ref and fetchOk), omitted' = recordOmission(ref, fetchOk, false),
      staged' = stageOk, renamed' = renameOk, published' = publish(stageOk, renameOk, false),
      parents' = edges,
    }
  }

  val inv_accounting = if (referenced) fetched != omitted else not(fetched or omitted)
  val inv_atomic = published implies (staged and renamed)
  val inv_acyclic = parents.forall(edge => edge._1 > edge._2)
  val inv_defect_witnesses = and {
    not(recordOmission(true, false, true)),
    publish(false, true, true),
    Set((0, 0), (1, 1), (2, 2)).forall(depth => depth._1 <= depth._2),
  }
  val inv_all = inv_accounting and inv_atomic and inv_acyclic and inv_defect_witnesses
}
