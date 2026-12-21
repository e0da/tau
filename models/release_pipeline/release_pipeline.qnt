module release_pipeline {
  type Version = (int, int, int)
  pure def gt(a: Version, b: Version): bool =
    a._1 > b._1 or (a._1 == b._1 and
      (a._2 > b._2 or (a._2 == b._2 and a._3 > b._3)))

  pure def bumpVersion(v: Version, bump: str): Version =
    if (bump == "major") (v._1 + 1, 0, 0)
    else if (bump == "minor") (v._1, v._2 + 1, 0)
    else (v._1, v._2, v._3 + 1)

  pure def pinArtifact(current: int, previous: int, stale: bool): int =
    if (stale) previous else current

  var version: Version
  var built: int
  var pinned: int

  action init = all { version' = (0, 0, 0), built' = 0, pinned' = 0 }
  action step = {
    nondet bump = Set("major", "minor", "patch").oneOf()
    all {
      version' = bumpVersion(version, bump),
      built' = built + 1,
      pinned' = pinArtifact(built + 1, built, false),
    }
  }

  val inv_monotonic = {
    val rollback = bumpVersion(version, "patch")
    val nextMinor = bumpVersion(version, "minor")
    gt(rollback, version) and gt(nextMinor, rollback) and gt(bumpVersion(version, "major"), nextMinor)
  }
  val inv_digest = pinned == built
  val inv_defect_witnesses = pinArtifact(built + 1, built, true) != built + 1
  val inv_all = inv_monotonic and inv_digest and inv_defect_witnesses
}
