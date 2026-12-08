from __future__ import annotations

import hashlib
import json

from tau.contracts.gate import D094Ref, GateStatus, GateVerdict


def canonical_sha256(payload: object) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def make_d094_ref(ref_id: str, content: object, at_utc: str) -> D094Ref:
    return D094Ref(id=ref_id, sha=canonical_sha256(content), at=at_utc)


def build_verdict(
    tree_sha: str,
    status: GateStatus,
    engine_version: str,
    run_id: str,
    at_utc: str,
    counts: tuple[int, int] = (0, 0),
) -> GateVerdict:
    killed, survived = counts
    summary = {"tree_sha": tree_sha, "status": status, "killed": killed, "survived": survived}
    return GateVerdict(
        tree_sha=tree_sha,
        status=status,
        run=make_d094_ref(run_id, summary, at_utc),
        tree=make_d094_ref(f"tree_{tree_sha}", tree_sha, at_utc),
        engine=make_d094_ref(f"tau_mut_{engine_version}", engine_version, at_utc),
        killed=killed,
        survived=survived,
    )


def verdict_allows_push(verdict: GateVerdict | None, expected_tree_sha: str) -> bool:
    """A push passes ONLY on a passed verdict for its exact tree SHA."""
    if verdict is None:
        return False
    return verdict.tree_sha == expected_tree_sha and verdict.status == "passed"
