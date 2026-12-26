// -*- mode: Bluespec; -*-
// Model 0027: Push-Release to Pull-Reconciled Fleet Rollout with Health-Gated Rollback (#780).
//
// Models:
//   - Push-published releases (stable vs prerelease, attested vs unattested, monotonic SemVer integers)
//   - Pull-reconciled multi-stage fleet rollout:
//       stage 1: target.control_plane_journal (control_plane)
//       stage 2: target.fleet_workstation_cli (fleet_host)
//       stage 3: target.downstream_overlay_pin (overlay_pin)
//   - Atomic switch + post-switch health probe -> commit to last_known_good (LKG)
//     or automatic health-gated rollback to LKG + per-target quarantine of failed release.

module release_rollout {
  type ReleaseArtifact = {
    version: int,
    channel: str,
    attested: bool,
  }

  type TargetState = {
    stage: int,
    channel: str,
    require_attestation: bool,
    active_version: int,
    lkg_version: int,
    max_lkg_seen: int,
    pending_version: int,
    healthy: bool,
    quarantined: Set[int],
  }

  pure val TARGET_CP: str = "target.control_plane_journal"
  pure val TARGET_FLEET: str = "target.fleet_workstation_cli"
  pure val TARGET_OVERLAY: str = "target.downstream_overlay_pin"
  pure val ALL_TARGETS: Set[str] = Set(TARGET_CP, TARGET_FLEET, TARGET_OVERLAY)

  pure val CHANNELS: Set[str] = Set("stable", "prerelease")
  pure val MAX_VERSION: int = 4

  var releases: int -> ReleaseArtifact
  var next_version: int
  var targets: str -> TargetState

  // --- Pure policy predicates ---

  pure def prior_stages_healthy_for(
    ts: str -> TargetState,
    tid: str,
    ver: int
  ): bool = {
    val my_stage = ts.get(tid).stage
    ALL_TARGETS.forall(other =>
      ts.get(other).stage < my_stage implies (
        ts.get(other).lkg_version >= ver
        and not(ts.get(other).quarantined.contains(ver))
      )
    )
  }

  pure def release_eligible_for_target(
    rels: int -> ReleaseArtifact,
    ts: str -> TargetState,
    tid: str,
    ver: int
  ): bool = {
    val t = ts.get(tid)
    all {
      rels.keys().contains(ver),
      ver > t.lkg_version,
      not(t.quarantined.contains(ver)),
      (t.channel == "stable") implies (rels.get(ver).channel == "stable"),
      t.require_attestation implies rels.get(ver).attested,
      prior_stages_healthy_for(ts, tid, ver),
    }
  }

  // --- Initial state ---

  action init: bool = all {
    releases' = Map(1 -> { version: 1, channel: "stable", attested: true }),
    next_version' = 2,
    targets' = Map(
      TARGET_CP -> {
        stage: 1,
        channel: "stable",
        require_attestation: true,
        active_version: 1,
        lkg_version: 1,
        max_lkg_seen: 1,
        pending_version: 0,
        healthy: true,
        quarantined: Set(),
      },
      TARGET_FLEET -> {
        stage: 2,
        channel: "stable",
        require_attestation: true,
        active_version: 1,
        lkg_version: 1,
        max_lkg_seen: 1,
        pending_version: 0,
        healthy: true,
        quarantined: Set(),
      },
      TARGET_OVERLAY -> {
        stage: 3,
        channel: "stable",
        require_attestation: true,
        active_version: 1,
        lkg_version: 1,
        max_lkg_seen: 1,
        pending_version: 0,
        healthy: true,
        quarantined: Set(),
      }
    ),
  }

  // --- Guarded actions ---

  // Push-publish a new release artifact with monotonic SemVer version.
  action publish_release(ch: str, att: bool): bool = all {
    next_version <= MAX_VERSION,
    CHANNELS.contains(ch),
    releases' = releases.put(next_version, {
      version: next_version,
      channel: ch,
      attested: att,
    }),
    next_version' = next_version + 1,
    targets' = targets,
  }

  // Pull-reconciler atomically switches an idle target to an eligible higher release.
  action pull_switch_candidate(tid: str, ver: int): bool = {
    val t = targets.get(tid)
    all {
      ALL_TARGETS.contains(tid),
      t.pending_version == 0,
      t.healthy,
      release_eligible_for_target(releases, targets, tid, ver),
      targets' = targets.put(tid, {
        ...t,
        active_version: ver,
        pending_version: ver,
        healthy: false,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Post-switch health probe succeeds: commit candidate as new monotonic LKG.
  action probe_pass_commit(tid: str): bool = {
    val t = targets.get(tid)
    val ver = t.pending_version
    all {
      ALL_TARGETS.contains(tid),
      ver > 0,
      ver > t.lkg_version,
      targets' = targets.put(tid, {
        ...t,
        active_version: ver,
        lkg_version: ver,
        max_lkg_seen: ver,
        pending_version: 0,
        healthy: true,
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  // Post-switch health probe fails: automatically restore LKG and quarantine failed version.
  action probe_fail_rollback(tid: str): bool = {
    val t = targets.get(tid)
    val failed_ver = t.pending_version
    all {
      ALL_TARGETS.contains(tid),
      failed_ver > 0,
      targets' = targets.put(tid, {
        ...t,
        active_version: t.lkg_version,
        pending_version: 0,
        healthy: true,
        quarantined: t.quarantined.union(Set(failed_ver)),
      }),
      releases' = releases,
      next_version' = next_version,
    }
  }

  action stutter: bool = all {
    releases' = releases,
    next_version' = next_version,
    targets' = targets,
  }

  action step: bool = {
    nondet ch = oneOf(CHANNELS)
    nondet att = oneOf(Set(true, false))
    nondet tid = oneOf(ALL_TARGETS)
    nondet ver = oneOf(Set(1, 2, 3, 4))
    any {
      publish_release(ch, att),
      pull_switch_candidate(tid, ver),
      probe_pass_commit(tid),
      probe_fail_rollback(tid),
      stutter,
    }
  }

  // --- Core safety invariants ---

  // 1. No stage > 1 target may run or probe a version ahead of any prior stage's committed LKG.
  val inv_stage_gate_respected: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      ALL_TARGETS.forall(prior =>
        targets.get(prior).stage < t.stage implies (
          t.active_version <= targets.get(prior).lkg_version
          and (t.pending_version == 0 or t.pending_version <= targets.get(prior).lkg_version)
        )
      )
    )

  // 2. Stable-channel targets never run, probe, or commit a prerelease artifact.
  val inv_stable_channel_rejects_prerelease: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      t.channel == "stable" implies (
        releases.get(t.active_version).channel == "stable"
        and releases.get(t.lkg_version).channel == "stable"
        and (t.pending_version == 0 or releases.get(t.pending_version).channel == "stable")
      )
    )

  // 3. Targets requiring attestation never run, probe, or commit an unattested artifact.
  val inv_attestation_required: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      t.require_attestation implies (
        releases.get(t.active_version).attested
        and releases.get(t.lkg_version).attested
        and (t.pending_version == 0 or releases.get(t.pending_version).attested)
      )
    )

  // 4. Every target not actively mid-probe is healthy and running its committed LKG.
  val inv_failed_probe_restores_lkg: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      t.pending_version == 0 implies (t.healthy and t.active_version == t.lkg_version)
    )

  // 5. No target ever runs, probes, or holds a version it has quarantined.
  val inv_quarantined_release_no_thrash: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      not(t.quarantined.contains(t.active_version))
      and not(t.quarantined.contains(t.pending_version))
      and not(t.quarantined.contains(t.lkg_version))
    )

  // 6. Committed LKG never regresses below max_lkg_seen, and candidates strictly advance LKG.
  val inv_monotonic_lkg: bool =
    ALL_TARGETS.forall(tid =>
      val t = targets.get(tid)
      t.lkg_version >= 1
      and t.lkg_version >= t.max_lkg_seen
      and (t.pending_version == 0 or t.pending_version > t.lkg_version)
    )

  val all_invariants: bool = all {
    inv_stage_gate_respected,
    inv_stable_channel_rejects_prerelease,
    inv_attestation_required,
    inv_failed_probe_restores_lkg,
    inv_quarantined_release_no_thrash,
    inv_monotonic_lkg,
  }
}
