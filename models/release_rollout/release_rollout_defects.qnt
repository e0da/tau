// -*- mode: Bluespec; -*-
// Model 0027 Seeded Defects & Fault-Containment Proofs (#780).
//
// Each seeded defect demonstrates an unguarded failure breaking its target invariant,
// paired with the guarded (mitigated) step and an anti-deadlock progress witness.

module release_rollout_defects {
  import release_rollout.* from "./release_rollout"

  // Defect 1: Stable target switches to an attested prerelease artifact.
  action defect_prerelease_advances_stable_target(ver: int): bool = {
    val t = targets.get(TARGET_CP)
    all {
      releases.keys().contains(ver),
      ver > t.lkg_version,
      releases.get(ver).channel == "prerelease",
      releases.get(ver).attested,
      t.pending_version == 0,
      targets' = targets.put(TARGET_CP, {
        ...t,
        active_version: ver,
        pending_version: ver,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Defect 2: Stage-2 fleet host advances to ver before Stage-1 control plane has committed ver.
  action defect_stage2_advances_before_stage1_healthy(ver: int): bool = {
    val t_cp = targets.get(TARGET_CP)
    val t_fl = targets.get(TARGET_FLEET)
    all {
      releases.keys().contains(ver),
      releases.get(ver).channel == "stable",
      releases.get(ver).attested,
      ver > t_fl.lkg_version,
      t_cp.lkg_version < ver,
      t_fl.pending_version == 0,
      targets' = targets.put(TARGET_FLEET, {
        ...t_fl,
        active_version: ver,
        pending_version: ver,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Defect 3: Stable target deploys an unattested release artifact.
  action defect_unattested_artifact_deployed(ver: int): bool = {
    val t = targets.get(TARGET_CP)
    all {
      releases.keys().contains(ver),
      ver > t.lkg_version,
      releases.get(ver).channel == "stable",
      not(releases.get(ver).attested),
      t.pending_version == 0,
      targets' = targets.put(TARGET_CP, {
        ...t,
        active_version: ver,
        pending_version: ver,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Defect 4: Health probe fails and clears pending_version without restoring LKG.
  action defect_failed_probe_leaves_host_broken(tid: str): bool = {
    val t = targets.get(tid)
    all {
      ALL_TARGETS.contains(tid),
      t.pending_version > 0,
      targets' = targets.put(tid, {
        ...t,
        pending_version: 0,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Defect 5: Pull reconciler retries a release version that is already quarantined on the target.
  action defect_quarantined_release_thrash_retry(ver: int): bool = {
    val t = targets.get(TARGET_CP)
    all {
      releases.keys().contains(ver),
      t.quarantined.contains(ver),
      t.pending_version == 0,
      targets' = targets.put(TARGET_CP, {
        ...t,
        active_version: ver,
        pending_version: ver,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Defect 6: Target silently downgrades its committed LKG below max_lkg_seen.
  action defect_silent_lkg_downgrade: bool = {
    val t = targets.get(TARGET_CP)
    all {
      t.pending_version == 0,
      t.lkg_version >= 2,
      targets' = targets.put(TARGET_CP, {
        ...t,
        active_version: t.lkg_version - 1,
        lkg_version: t.lkg_version - 1,
        healthy: true,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // --- Fault-containment step pairs ---

  action step_defect_prerelease_advances_stable_target = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("prerelease", true),
      defect_prerelease_advances_stable_target(ver),
      stutter,
    }
  }

  action step_mitigated_prerelease_advances_stable_target = step

  action step_defect_stage2_advances_before_stage1_healthy = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("stable", true),
      defect_stage2_advances_before_stage1_healthy(ver),
      stutter,
    }
  }

  action step_mitigated_stage2_advances_before_stage1_healthy = step

  action step_defect_unattested_artifact_deployed = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("stable", false),
      defect_unattested_artifact_deployed(ver),
      stutter,
    }
  }

  action step_mitigated_unattested_artifact_deployed = step

  action step_defect_failed_probe_leaves_host_broken = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("stable", true),
      pull_switch_candidate(TARGET_CP, ver),
      defect_failed_probe_leaves_host_broken(TARGET_CP),
      stutter,
    }
  }

  action step_mitigated_failed_probe_leaves_host_broken = step

  action step_defect_quarantined_release_thrash_retry = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("stable", true),
      pull_switch_candidate(TARGET_CP, ver),
      probe_fail_rollback(TARGET_CP),
      defect_quarantined_release_thrash_retry(ver),
      stutter,
    }
  }

  action step_mitigated_quarantined_release_thrash_retry = step

  action step_defect_silent_lkg_downgrade = {
    nondet ver = oneOf(Set(2, 3, 4))
    any {
      publish_release("stable", true),
      pull_switch_candidate(TARGET_CP, ver),
      probe_pass_commit(TARGET_CP),
      defect_silent_lkg_downgrade,
      stutter,
    }
  }

  action step_mitigated_silent_lkg_downgrade = step

  // --- Anti-deadlock progress witnesses (negated: violated when the guarded system makes progress) ---

  // Witness 1: Guarded system publishes a prerelease AND still advances stable stage 1 on a stable release.
  val inv_progress_prerelease_advances_stable_target: bool =
    not(
      releases.keys().exists(v => releases.get(v).channel == "prerelease")
      and targets.get(TARGET_CP).lkg_version >= 2
      and releases.get(targets.get(TARGET_CP).lkg_version).channel == "stable"
    )

  // Witness 2: Guarded system advances stage 1, stage 2, and stage 3 in order to version >= 2.
  val inv_progress_stage2_advances_before_stage1_healthy: bool =
    not(
      targets.get(TARGET_CP).lkg_version >= 2
      and targets.get(TARGET_FLEET).lkg_version >= 2
      and targets.get(TARGET_OVERLAY).lkg_version >= 2
    )

  // Witness 3: Guarded system skips an unattested release and commits a subsequent attested stable release.
  val inv_progress_unattested_artifact_deployed: bool =
    not(
      releases.keys().exists(v => not(releases.get(v).attested))
      and targets.get(TARGET_CP).lkg_version >= 2
      and releases.get(targets.get(TARGET_CP).lkg_version).attested
    )

  // Witness 4: Guarded system rolls back cleanly to LKG and stays healthy after a failed probe.
  val inv_progress_failed_probe_restores_lkg: bool =
    not(
      targets.get(TARGET_CP).quarantined.size() >= 1
      and targets.get(TARGET_CP).healthy
      and targets.get(TARGET_CP).active_version == targets.get(TARGET_CP).lkg_version
    )

  // Witness 5: After quarantining a failed release, guarded system advances past it to a newer release.
  val inv_progress_quarantined_release_no_thrash: bool =
    not(
      targets.get(TARGET_CP).quarantined.size() >= 1
      and targets.get(TARGET_CP).lkg_version >= 3
      and not(targets.get(TARGET_CP).quarantined.contains(targets.get(TARGET_CP).lkg_version))
    )

  // Witness 6: Guarded system monotonically commits multiple releases (lkg_version >= 3).
  val inv_progress_monotonic_lkg: bool =
    not(
      targets.get(TARGET_CP).lkg_version >= 3
      and targets.get(TARGET_CP).lkg_version == targets.get(TARGET_CP).max_lkg_seen
    )
}
