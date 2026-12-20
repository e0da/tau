"""Tests for the packaged persistent per-worker Quint test runner (`tau.testing.quint`)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tau.testing.quint import (
    QuintSession,
    quint_backend,
    resolve_quint_cli_commands,
    spec_dir_content_hash,
)
from tau_dev.models_coverage import load_models_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = REPO_ROOT / "models" / "capability_lifecycle"
MODEL_FILE = MODEL_DIR / "capability_lifecycle.qnt"
DEFECTS_FILE = MODEL_DIR / "capability_lifecycle_defects.qnt"


def _cli_quint(*args: str) -> subprocess.CompletedProcess[str]:
    quint = shutil.which("quint")
    cmd = [quint, *args] if quint else ["mise", "exec", "--", "quint", *args]
    return subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)


def test_quint_backend_auto_selects_rust_when_cached(tmp_path: Path) -> None:
    evaluator = tmp_path / ".quint" / "rust-evaluator-v0.8.0" / "quint_evaluator"
    evaluator.parent.mkdir(parents=True)
    evaluator.write_bytes(b"bin")
    assert quint_backend(env={}, home=tmp_path) == "rust"


def test_quint_backend_respects_override(tmp_path: Path) -> None:
    assert quint_backend(env={"TAU_QUINT_BACKEND": "typescript"}, home=tmp_path) == "typescript"
    assert quint_backend(env={"TAU_QUINT_BACKEND": "rust"}, home=tmp_path) == "rust"
    with pytest.raises(ValueError, match="Invalid TAU_QUINT_BACKEND"):
        quint_backend(env={"TAU_QUINT_BACKEND": "bogus"}, home=tmp_path)


def test_quint_backend_fails_loudly_in_ci_when_rust_cache_missing(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="Quint Rust evaluator cache is missing in CI"):
        quint_backend(env={"CI": "true"}, home=tmp_path)


def test_quint_backend_falls_back_to_typescript_locally_when_cache_missing(tmp_path: Path) -> None:
    assert quint_backend(env={}, home=tmp_path) == "typescript"


def test_resolve_quint_cli_commands_handles_linux_non_symlink_wrapper(tmp_path: Path) -> None:
    cli_commands = (
        tmp_path
        / "project"
        / "node_modules"
        / "@informalsystems"
        / "quint"
        / "dist"
        / "src"
        / "cliCommands.js"
    )
    cli_commands.parent.mkdir(parents=True)
    cli_commands.write_text("module.exports = {};\n", encoding="utf-8")

    wrapper = tmp_path / "project" / "node_modules" / ".bin" / "quint"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_text('#!/bin/sh\nexec node ../@informalsystems/quint/dist/src/cli.js "$@"\n')

    assert not wrapper.is_symlink()
    assert resolve_quint_cli_commands(wrapper) == cli_commands


def test_session_warmup_caches_specs_and_hits_on_subsequent_calls() -> None:
    with QuintSession() as session:
        warm = session.warmup([MODEL_FILE])
        assert warm["ok"] is True
        assert warm["warmed"] == 1
        assert warm["cached"] == 1

        tc = session.typecheck(MODEL_FILE)
        assert tc.ok is True
        assert tc.cache_hit is True


def test_session_invalidates_cache_when_qnt_file_changes_on_disk(tmp_path: Path) -> None:
    spec = tmp_path / "counter.qnt"
    spec.write_text(
        """module counter {
  var x: int
  action init = x' = 0
  action step = x' = x + 1
  val inv_nonneg = x >= 0
}
""",
        encoding="utf-8",
    )
    hash_before = spec_dir_content_hash(spec)

    with QuintSession() as session:
        first = session.run_invariant(
            spec, invariant="inv_nonneg", max_samples=5, max_steps=5, seed="0x1"
        )
        assert first.ok is True
        assert first.status == "ok"
        assert first.cache_hit is False

        second = session.run_invariant(
            spec, invariant="inv_nonneg", max_samples=5, max_steps=5, seed="0x1"
        )
        assert second.ok is True
        assert second.cache_hit is True

        # Mutate the spec so the invariant now fails.
        spec.write_text(
            """module counter {
  var x: int
  action init = x' = -1
  action step = x' = x - 1
  val inv_nonneg = x >= 0
}
""",
            encoding="utf-8",
        )
        assert spec_dir_content_hash(spec) != hash_before

        third = session.run_invariant(
            spec, invariant="inv_nonneg", max_samples=5, max_steps=5, seed="0x1"
        )
        assert third.ok is False
        assert third.status == "violation"
        assert third.cache_hit is False


def test_cli_vs_session_parity_across_pass_violation_and_test_witness(tmp_path: Path) -> None:
    backend = quint_backend()
    witness_spec = tmp_path / "witness.qnt"
    witness_spec.write_text(
        """module witness {
  var n: int
  action init = n' = 0
  action step = n' = n + 1
  run okTest = init.then(step).expect(n == 1)
}
""",
        encoding="utf-8",
    )

    with QuintSession() as session:
        # Case 1: passing invariant
        cli_ok = _cli_quint(
            "run",
            f"--backend={backend}",
            "--seed=0x21",
            "--max-samples=20",
            "--max-steps=10",
            "--invariant=inv_all",
            str(MODEL_FILE),
        )
        sess_ok = session.run_invariant(
            MODEL_FILE,
            invariant="inv_all",
            max_samples=20,
            max_steps=10,
            seed="0x21",
            backend=backend,
        )
        assert (cli_ok.returncode == 0) == sess_ok.ok is True
        assert sess_ok.status == "ok"

        # Case 2: seeded defect violation
        fm0 = load_models_registry()["0021"]["failure_modes"][0]
        defect_action = str(fm0["defect_action"])
        broken_invariant = str(fm0["broken_invariant"])
        cli_viol = _cli_quint(
            "run",
            f"--backend={backend}",
            "--seed=0x21",
            "--max-samples=2000",
            "--max-steps=40",
            "--main=capability_lifecycle_defects",
            f"--step={defect_action}",
            f"--invariant={broken_invariant}",
            str(DEFECTS_FILE),
        )
        sess_viol = session.run_invariant(
            DEFECTS_FILE,
            main="capability_lifecycle_defects",
            step=defect_action,
            invariant=broken_invariant,
            max_samples=2000,
            max_steps=40,
            seed="0x21",
            backend=backend,
        )
        assert cli_viol.returncode != 0
        assert "[violation]" in (cli_viol.stdout + cli_viol.stderr)
        assert sess_viol.ok is False
        assert sess_viol.status == "violation"

        # Case 3: quint test witness
        cli_test = _cli_quint(
            "test",
            f"--backend={backend}",
            "--seed=0x1",
            "--max-samples=5",
            str(witness_spec),
        )
        sess_test = session.run_test(
            witness_spec,
            max_samples=5,
            seed="0x1",
            backend=backend,
        )
        assert (cli_test.returncode == 0) == sess_test.ok is True
        assert sess_test.status == "ok"
        assert "okTest" in sess_test.passed
        assert sess_test.failed == ()
