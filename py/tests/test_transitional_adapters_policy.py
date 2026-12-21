"""AST and filesystem ratchet for transitional local-file store adapters (#715).

Scans `py/tau/adapters/` for local-file JSONL/NDJSON (`*_jsonl.py`, `jsonl.py`,
`*_ndjson.py`, `ndjson.py`), `fcntl.flock` / `fcntl.lockf`, and append-mode file
open (`open(..., "a"...)` / `.open("a"...)`) store modules and fails CI if:
1. Any local-file store adapter is unregistered in `schemas/system_model.cue`
   (unless bound to a sanctioned non-owner local outbox/cache store).
2. Any registered transitional adapter lacks `reason_kind: "migration_in_flight"`,
   `tracking_issue`, or `sunset_trigger`.
3. Any registered transitional adapter exemption is stale (the file was removed
   or migrated away from local JSONL/NDJSON, `fcntl` locking, and append-mode
   file writes).
"""

from __future__ import annotations

import ast
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from tau.adapters.system_model.repo_extractor import RepoSystemModelExtractor
from tau.app import model as model_app
from tau.composition import process as build_process
from tau.contracts.system_model import (
    StoreSpec,
    SystemModel,
    TransitionalStoreAdapterSpec,
)
from tau.domain.system_model import trace_target

REPO_ROOT = Path(__file__).resolve().parents[2]
ADAPTERS_ROOT = REPO_ROOT / "py" / "tau" / "adapters"
POLICY_SCHEMA = REPO_ROOT / "schemas" / "policy_algebra.cue"
SYSTEM_MODEL_DEFS = REPO_ROOT / "schemas" / "system_model_defs.cue"
SYSTEM_MODEL_DATA = REPO_ROOT / "schemas" / "system_model.cue"

_SANCTIONED_LOCAL_ROLES = frozenset({"outbox", "cache"})
_SANCTIONED_LOCAL_SCOPES = frozenset({"process", "machine"})
_FCNTL_LOCK_NAMES = frozenset({"flock", "lockf"})


def _is_jsonl_or_ndjson_filename(path: Path) -> bool:
    return path.name in ("jsonl.py", "ndjson.py") or path.name.endswith(("_jsonl.py", "_ndjson.py"))


def _collect_fcntl_imports(tree: ast.AST) -> tuple[set[str], bool]:
    aliases: set[str] = set()
    direct_lock = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update(a.asname or "fcntl" for a in node.names if a.name == "fcntl")
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module == "fcntl"
            and any(a.name in (*_FCNTL_LOCK_NAMES, "*") for a in node.names)
        ):
            direct_lock = True
    return aliases, direct_lock


def _node_references_fcntl_lock(node: ast.AST, fcntl_aliases: set[str]) -> bool:
    is_attr = (
        isinstance(node, ast.Attribute)
        and node.attr in _FCNTL_LOCK_NAMES
        and isinstance(node.value, ast.Name)
        and node.value.id in fcntl_aliases
    )
    is_getattr = (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id in fcntl_aliases
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value in _FCNTL_LOCK_NAMES
    )
    return is_attr or is_getattr


def _uses_fcntl_lock(tree: ast.AST) -> bool:
    """Return True if AST imports or invokes `fcntl.flock` or `fcntl.lockf`."""
    fcntl_aliases, direct_lock = _collect_fcntl_imports(tree)
    if direct_lock:
        return True
    if not fcntl_aliases:
        return False
    return any(_node_references_fcntl_lock(node, fcntl_aliases) for node in ast.walk(tree))


def _open_mode_arg(call: ast.Call, *, positional_index: int) -> ast.expr | None:
    if len(call.args) > positional_index:
        return call.args[positional_index]
    for kw in call.keywords:
        if kw.arg == "mode":
            return kw.value
    return None


def _is_append_mode_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    mode_node: ast.expr | None = None
    if isinstance(node.func, ast.Name) and node.func.id == "open":
        mode_node = _open_mode_arg(node, positional_index=1)
    elif isinstance(node.func, ast.Attribute) and node.func.attr == "open":
        mode_node = _open_mode_arg(node, positional_index=0)
    return (
        isinstance(mode_node, ast.Constant)
        and isinstance(mode_node.value, str)
        and "a" in mode_node.value
    )


def _uses_append_mode_open(tree: ast.AST) -> bool:
    """Return True if AST calls `open(..., "a"...)` or `.open("a"...)`."""
    return any(_is_append_mode_call(node) for node in ast.walk(tree))


def scan_local_file_store_adapters(
    adapters_root: Path,
    repo_root: Path,
) -> dict[str, tuple[str, ...]]:
    """Scan `adapters_root` for JSONL/NDJSON, `fcntl` lock, or append-open store modules."""
    detected: dict[str, tuple[str, ...]] = {}
    if not adapters_root.is_dir():
        return detected
    for py_file in sorted(adapters_root.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        signals: list[str] = []
        if _is_jsonl_or_ndjson_filename(py_file):
            signals.append("jsonl_or_ndjson_filename")
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        if _uses_fcntl_lock(tree):
            signals.append("fcntl_lock")
        if _uses_append_mode_open(tree):
            signals.append("append_open")
        if signals:
            rel_path = py_file.relative_to(repo_root).as_posix()
            detected[rel_path] = tuple(signals)
    return detected


def _sanctioned_local_store_paths(model: SystemModel) -> set[str]:
    paths: set[str] = set()
    for store in model.stores.values():
        if (
            store.hosted_by == "backing.local_fs"
            and store.role in _SANCTIONED_LOCAL_ROLES
            and store.scope in _SANCTIONED_LOCAL_SCOPES
        ):
            paths.update(store.bound_to)
    return paths


def _audit_registered_adapter(
    adapter_id: str,
    spec: TransitionalStoreAdapterSpec,
    detected: Mapping[str, tuple[str, ...]],
    repo_root: Path,
) -> list[str]:
    issues: list[str] = []
    if spec.reason_kind != "migration_in_flight":
        issues.append(
            f"{adapter_id} ({spec.path}) must declare reason_kind='migration_in_flight', "
            f"got {spec.reason_kind!r}"
        )
    if not spec.tracking_issue.strip():
        issues.append(f"{adapter_id} ({spec.path}) is missing a non-empty tracking_issue")
    if not spec.sunset_trigger.strip():
        issues.append(f"{adapter_id} ({spec.path}) is missing a non-empty sunset_trigger")

    full_path = repo_root / spec.path
    if not full_path.is_file():
        issues.append(
            f"stale transitional adapter registration {adapter_id}: {spec.path} "
            "no longer exists; remove it from schemas/system_model.cue"
        )
    elif spec.path not in detected:
        issues.append(
            f"stale transitional adapter registration {adapter_id}: {spec.path} "
            "is no longer a local JSONL/NDJSON, fcntl lock, or append-open store adapter; "
            "remove it from schemas/system_model.cue"
        )
    return issues


def audit_transitional_adapters(
    model: SystemModel,
    detected: Mapping[str, tuple[str, ...]],
    repo_root: Path,
) -> list[str]:
    """Return policy violation messages for unregistered, incomplete, or stale adapters."""
    violations: list[str] = []
    sanctioned = _sanctioned_local_store_paths(model)
    registered_by_path: dict[str, str] = {}

    for adapter_id in sorted(model.transitional_store_adapters):
        spec = model.transitional_store_adapters[adapter_id]
        if spec.path in registered_by_path:
            violations.append(
                f"duplicate transitional adapter registration for {spec.path}: "
                f"{registered_by_path[spec.path]} and {adapter_id}"
            )
        registered_by_path[spec.path] = adapter_id
        violations.extend(_audit_registered_adapter(adapter_id, spec, detected, repo_root))

    for rel_path in sorted(detected):
        if rel_path in registered_by_path or rel_path in sanctioned:
            continue
        signals = ", ".join(detected[rel_path])
        violations.append(
            f"unregistered local-file store adapter {rel_path} (signals={signals}); "
            "register it in schemas/system_model.cue under transitional_store_adapters "
            "with reason_kind='migration_in_flight', tracking_issue, and sunset_trigger"
        )

    return violations


def test_all_local_file_store_adapters_are_registered_and_non_stale() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(repo_root=REPO_ROOT)
    detected = scan_local_file_store_adapters(ADAPTERS_ROOT, REPO_ROOT)
    violations = audit_transitional_adapters(model, detected, REPO_ROOT)

    assert violations == [], "Transitional local-file adapter ratchet violations:\n" + "\n".join(
        violations
    )

    # Verify journal_outbox.py is detected by the scanner and sanctioned as a local outbox
    assert "py/tau/adapters/journal_outbox.py" in detected
    assert "py/tau/adapters/journal_outbox.py" in _sanctioned_local_store_paths(model)

    by_path = {spec.path: spec for spec in model.transitional_store_adapters.values()}
    assert by_path["py/tau/adapters/durable_resolver_jsonl.py"].tracking_issue == "#675"
    assert by_path["py/tau/adapters/capability_seat_jsonl.py"].tracking_issue == "#667"
    assert by_path["py/tau/adapters/assurance_ledger_jsonl.py"].tracking_issue == "#633"
    assert by_path["py/tau/adapters/usage_store/jsonl.py"].tracking_issue == "#368"
    assert (
        by_path["py/tau/adapters/classification_telemetry/fs.py"].store
        == "store.classification_telemetry"
    )
    assert by_path["py/tau/adapters/deck_fs.py"].store == "store.deck_state"


def test_policy_rejects_unregistered_local_store_adapters(tmp_path: Path) -> None:
    adapters_dir = tmp_path / "py" / "tau" / "adapters"
    adapters_dir.mkdir(parents=True)
    (adapters_dir / "rogue_jsonl.py").write_text("class Rogue: pass\n", encoding="utf-8")
    (adapters_dir / "rogue_ndjson.py").write_text("class RogueNdjson: pass\n", encoding="utf-8")
    (adapters_dir / "rogue_flock.py").write_text(
        "import fcntl\ndef lock(fd: int) -> None:\n    fcntl.flock(fd, fcntl.LOCK_EX)\n",
        encoding="utf-8",
    )
    (adapters_dir / "rogue_lockf.py").write_text(
        "from fcntl import LOCK_EX, lockf\ndef lock(fd: int) -> None:\n    lockf(fd, LOCK_EX)\n",
        encoding="utf-8",
    )
    (adapters_dir / "rogue_append_builtin.py").write_text(
        'def write(p: str) -> None:\n    open(p, "a", encoding="utf-8")\n',
        encoding="utf-8",
    )
    (adapters_dir / "rogue_append_kw.py").write_text(
        'from pathlib import Path\ndef write(p: Path) -> None:\n    p.open(mode="a+")\n',
        encoding="utf-8",
    )
    (adapters_dir / "sanctioned_outbox.py").write_text(
        "import fcntl\ndef lock(fd: int) -> None:\n    fcntl.flock(fd, fcntl.LOCK_EX)\n",
        encoding="utf-8",
    )

    model = SystemModel(
        stores={
            "store.local_outbox": StoreSpec(
                id="store.local_outbox",
                role="outbox",
                scope="machine",
                hosted_by="backing.local_fs",
                owner_process="process.tau_cli",
                bound_to=("py/tau/adapters/sanctioned_outbox.py",),
                intent_owner="maintainer",
            )
        }
    )

    detected = scan_local_file_store_adapters(adapters_dir, tmp_path)
    violations = audit_transitional_adapters(model, detected, tmp_path)

    assert len(violations) == 6
    joined = "\n".join(violations)
    assert "py/tau/adapters/rogue_jsonl.py" in joined
    assert "py/tau/adapters/rogue_ndjson.py" in joined
    assert "py/tau/adapters/rogue_flock.py" in joined
    assert "py/tau/adapters/rogue_lockf.py" in joined
    assert "py/tau/adapters/rogue_append_builtin.py" in joined
    assert "py/tau/adapters/rogue_append_kw.py" in joined
    assert "sanctioned_outbox.py" not in joined


def test_policy_rejects_missing_tracking_issue_and_sunset_trigger(tmp_path: Path) -> None:
    adapters_dir = tmp_path / "py" / "tau" / "adapters"
    adapters_dir.mkdir(parents=True)
    (adapters_dir / "temp_jsonl.py").write_text("class Temp: pass\n", encoding="utf-8")

    model = SystemModel(
        transitional_store_adapters={
            "adapter.temp_jsonl": TransitionalStoreAdapterSpec(
                id="adapter.temp_jsonl",
                path="py/tau/adapters/temp_jsonl.py",
                reason_kind="migration_in_flight",
                tracking_issue="   ",
                sunset_trigger="",
            )
        }
    )

    detected = scan_local_file_store_adapters(adapters_dir, tmp_path)
    violations = audit_transitional_adapters(model, detected, tmp_path)

    assert any("tracking_issue" in v for v in violations)
    assert any("sunset_trigger" in v for v in violations)


def test_policy_rejects_stale_exemptions_when_removed_or_migrated(tmp_path: Path) -> None:
    adapters_dir = tmp_path / "py" / "tau" / "adapters"
    adapters_dir.mkdir(parents=True)
    (adapters_dir / "migrated_store.py").write_text("class PostgresStore: pass\n", encoding="utf-8")

    model = SystemModel(
        transitional_store_adapters={
            "adapter.deleted_jsonl": TransitionalStoreAdapterSpec(
                id="adapter.deleted_jsonl",
                path="py/tau/adapters/deleted_jsonl.py",
                reason_kind="migration_in_flight",
                tracking_issue="#999",
                sunset_trigger="Retire after migration.",
            ),
            "adapter.migrated_store": TransitionalStoreAdapterSpec(
                id="adapter.migrated_store",
                path="py/tau/adapters/migrated_store.py",
                reason_kind="migration_in_flight",
                tracking_issue="#998",
                sunset_trigger="Retire after migration.",
            ),
        }
    )

    detected = scan_local_file_store_adapters(adapters_dir, tmp_path)
    violations = audit_transitional_adapters(model, detected, tmp_path)

    assert len(violations) == 2
    assert any("deleted_jsonl.py" in v and "no longer exists" in v for v in violations)
    assert any("migrated_store.py" in v and "no longer a local JSONL" in v for v in violations)


@pytest.mark.parametrize(
    ("case_name", "overlay_cue", "expected_stderr"),
    [
        (
            "missing_tracking_issue",
            """
package schemas
system_model: transitional_store_adapters: "adapter.bad_missing_issue": {
    path: "py/tau/adapters/bad_jsonl.py"
    reason_kind: "migration_in_flight"
    sunset_trigger: "Retire when Postgres lands."
}
""",
            "tracking_issue",
        ),
        (
            "whitespace_sunset_trigger",
            """
package schemas
system_model: transitional_store_adapters: "adapter.bad_ws_sunset": {
    path: "py/tau/adapters/bad_jsonl.py"
    reason_kind: "migration_in_flight"
    tracking_issue: "#715"
    sunset_trigger: "   "
}
""",
            "sunset_trigger",
        ),
        (
            "invalid_reason_kind",
            """
package schemas
system_model: transitional_store_adapters: "adapter.bad_reason": {
    path: "py/tau/adapters/bad_jsonl.py"
    reason_kind: "intentional_tradeoff"
    tracking_issue: "#715"
    sunset_trigger: "Never."
}
""",
            "reason_kind",
        ),
        (
            "unknown_store_reference",
            """
package schemas
system_model: transitional_store_adapters: "adapter.bad_store": {
    path: "py/tau/adapters/bad_jsonl.py"
    store: "store.does_not_exist"
    reason_kind: "migration_in_flight"
    tracking_issue: "#715"
    sunset_trigger: "Retire when Postgres lands."
}
""",
            "store",
        ),
        (
            "duplicate_adapter_path",
            """
package schemas
system_model: transitional_store_adapters: "adapter.dup_resolver": {
    path: "py/tau/adapters/durable_resolver_jsonl.py"
    reason_kind: "migration_in_flight"
    tracking_issue: "#675"
    sunset_trigger: "Duplicate registration for same adapter path."
}
""",
            "_transitional_adapter_paths",
        ),
        (
            "policy_algebra_migration_in_flight_missing_sunset_trigger",
            """
package schemas
system_model: {
    traits: "trait.prefer_central_store": {
        guaranteed:  false
        description: "Prefer central store."
        #constraint: {
            hosted_by!: "backing.postgres"
            ...
        }
    }
    stores: "store.bad_migration_exemption": {
        extra_traits: {"trait.prefer_central_store": true}
        role:          "cache"
        scope:         "machine"
        hosted_by:     "backing.local_fs"
        owner_process: "process.tau_cli"
        bound_to:      ["py/tau/adapters/telemetry.py"]
        intent_owner:  "maintainer"
        exemptions: [{
            trait:          "trait.prefer_central_store"
            reason:         "migration_in_flight"
            justification:  "Temporary migration exemption missing sunset_trigger."
            owner:          "maintainer"
            tracking_issue: "#715"
        }]
    }
}
""",
            "exemptions",
        ),
    ],
)
def test_cue_vet_rejects_invalid_transitional_adapter_declarations(
    tmp_path: Path,
    case_name: str,
    overlay_cue: str,
    expected_stderr: str,
) -> None:
    overlay = tmp_path / f"{case_name}.cue"
    overlay.write_text(overlay_cue, encoding="utf-8")
    proc = subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            str(POLICY_SCHEMA),
            str(SYSTEM_MODEL_DEFS),
            str(SYSTEM_MODEL_DATA),
            str(overlay),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0, f"expected cue vet failure for {case_name}"
    assert expected_stderr in proc.stderr, (
        f"expected {expected_stderr!r} in stderr for {case_name}, got:\n{proc.stderr}"
    )


def test_trace_target_and_status_surface_migration_in_flight_adapters() -> None:
    port = RepoSystemModelExtractor(process=build_process())
    model = port.load_model(repo_root=REPO_ROOT)

    # Tracing by adapter path surfaces explicit blind spot (not "unmodeled target")
    by_path = trace_target(model, "py/tau/adapters/durable_resolver_jsonl.py")
    assert any(
        "adapter.durable_resolver_jsonl" in spot
        and "migration_in_flight" in spot
        and "#675" in spot
        for spot in by_path.blind_spots
    )
    assert not any("unmodeled target" in spot for spot in by_path.blind_spots)

    # Tracing by adapter spine ID surfaces explicit blind spot
    by_id = trace_target(model, "adapter.capability_seat_jsonl")
    assert any(
        "adapter.capability_seat_jsonl" in spot and "#667" in spot for spot in by_id.blind_spots
    )

    # Tracing a linked store surfaces its migration_in_flight transitional adapter
    by_store = trace_target(model, "store.usage_metrics")
    assert "store.usage_metrics" in by_store.stores
    assert any(
        "adapter.usage_store_jsonl" in spot and "store.usage_metrics" in spot and "#368" in spot
        for spot in by_store.blind_spots
    )

    # `tau model status` surfaces open migration_in_flight adapters
    summary = model_app.status(repo_root=REPO_ROOT, system_model=port)
    assert summary["transitional_store_adapters"] == 6
    in_flight_ids = {item["id"] for item in summary["migration_in_flight_adapters"]}
    assert in_flight_ids == {
        "adapter.assurance_ledger_jsonl",
        "adapter.capability_seat_jsonl",
        "adapter.classification_telemetry_fs",
        "adapter.deck_fs",
        "adapter.durable_resolver_jsonl",
        "adapter.usage_store_jsonl",
    }
