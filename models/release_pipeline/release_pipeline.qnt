module release_pipeline {
  type Version = (int, int, int)
  pure def gt(a: Version, b: Version): bool =
    a._1 > b._1 or (a._1 == b._1 and
      (a._2 > b._2 or (a._2 == b._2 and a._3 > b._3)))

  pure def bumpVersion(v: Version, bump: str): Version =
    if (bump == "major") (v._1 + 1, 0, 0)
    else if (bump == "minor") (v._1, v._2 + 1, 0)
    else (v._1, v._2, v._3 + 1)

  var version: Version
  var previousVersion: Version
  var built: int
  var pinned: int

  action init = all { version' = (0, 0, 0), previousVersion' = (0, 0, 0), built' = 0, pinned' = 0 }

  action publish(tag: Version, artifact: int): bool = all {
    version' = tag, previousVersion' = version, built' = built + 1, pinned' = artifact,
  }

  action step = {
    nondet bump = Set("major", "minor", "patch").oneOf()
    publish(bumpVersion(version, bump), built + 1)
  }

  action step_defect_duplicate_tag = publish(version, built + 1)
  action step_defect_stale_pin = publish(bumpVersion(version, "patch"), built)

  val inv_monotonic = built == 0 or gt(version, previousVersion)
  val inv_digest = pinned == built
  val inv_all = inv_monotonic and inv_digest
}
