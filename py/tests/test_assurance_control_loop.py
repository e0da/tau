"""Unit tests for TEP-12 v0 pure-domain assurance explain, baselines, and PR-cluster harness."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path
from typing import cast

import pytest

from tau.domain.decision_graph import (
    ABSTAIN,
    FAIL,
    PASS,
    AssuranceCostWeights,
    PrEvalObservation,
    PrFileChange,
    Verdict,
    baseline_lines_changed_score,
    baseline_path_rule_verdict,
    evaluate_graduation_gate,
    explain_pr_assurance,
    parse_git_numstat,
    pr_cluster_bootstrap_cost,
    pre_registration_hash,
)
from tau.entrypoints.cli import main as cli_main


def test_pr_file_change_validation() -> None:
    fc = PrFileChange(path="py/tau/domain/x.py", additions=10, deletions=2)
    assert fc.path == "py/tau/domain/x.py"
    with pytest.raises(ValueError, match="path must be non-empty"):
        PrFileChange(path="   ", additions=1, deletions=0)
    with pytest.raises(ValueError, match="additions and deletions"):
        PrFileChange(path="a.py", additions=-1, deletions=0)
    with pytest.raises(ValueError, match="additions and deletions"):
        PrFileChange(path="a.py", additions=0, deletions=-2)


def test_baseline_lines_changed_score() -> None:
    assert baseline_lines_changed_score([]) == 0.0
    files = [
        PrFileChange("py/tau/app/a.py", additions=60, deletions=40),
        PrFileChange("py/tests/test_a.py", additions=50, deletions=0),
    ]
    assert baseline_lines_changed_score(files, scale=200) == pytest.approx(0.75)
    assert baseline_lines_changed_score(files, scale=100) == 1.0
    with pytest.raises(ValueError, match="scale must be > 0"):
        baseline_lines_changed_score(files, scale=0)


def test_baseline_path_rule_verdict() -> None:
    # Fixture auto-pass
    verdict, rule = baseline_path_rule_verdict(
        [PrFileChange("schemas/conformance/gate/reject/bad.json", 5, 0)]
    )
    assert verdict == PASS
    assert rule == "docs_fixtures_or_tests_only"

    # Docs and tests auto-pass
    verdict, rule = baseline_path_rule_verdict(
        [
            PrFileChange("docs/guide.md", 10, 2),
            PrFileChange("py/tests/test_guide.py", 20, 0),
        ]
    )
    assert verdict == PASS
    assert rule == "docs_fixtures_or_tests_only"

    # Unmodeled domain / schema / workflow without sibling test -> fail
    for high_risk in (
        "py/tau/domain/new_logic.py",
        "schemas/assurance.cue",
        ".github/workflows/ci.yml",
    ):
        verdict, rule = baseline_path_rule_verdict([PrFileChange(high_risk, 12, 3)])
        assert verdict == FAIL
        assert rule == "high_risk_path_without_sibling_test"

    # Domain WITH sibling test -> abstain
    verdict, rule = baseline_path_rule_verdict(
        [
            PrFileChange("py/tau/domain/new_logic.py", 12, 3),
            PrFileChange("py/tests/test_new_logic.py", 30, 0),
        ]
    )
    assert verdict == ABSTAIN
    assert rule == "unclassified_code_change"

    # Regular app code without high-risk path -> abstain
    verdict, rule = baseline_path_rule_verdict([PrFileChange("py/tau/app/foo.py", 5, 1)])
    assert verdict == ABSTAIN
    assert rule == "unclassified_code_change"


def test_pre_registration_hash_determinism() -> None:
    h1 = pre_registration_hash({"mode": "advisory", "audit_pass_rate": 0.1, "weights": [1, 2]})
    h2 = pre_registration_hash({"weights": [1, 2], "audit_pass_rate": 0.1, "mode": "advisory"})
    h3 = pre_registration_hash({"mode": "enforcing", "audit_pass_rate": 0.1, "weights": [1, 2]})
    assert h1 == h2
    assert len(h1) == 64
    assert h1 != h3


def test_eval_observation_and_cost_weight_validation() -> None:
    obs = PrEvalObservation("pr#1", PASS, False, "rework")
    assert obs.pr_id == "pr#1"
    with pytest.raises(ValueError, match="pr_id must be non-empty"):
        PrEvalObservation(" ", PASS, False, "rework")
    with pytest.raises(ValueError, match="Invalid predicted_verdict"):
        PrEvalObservation("pr#1", cast("Verdict", "maybe"), False, "rework")
    with pytest.raises(ValueError, match="label_source must be non-empty"):
        PrEvalObservation("pr#1", PASS, False, "")

    with pytest.raises(ValueError, match="c_fn must be finite and >= 0"):
        AssuranceCostWeights(c_fn=-1.0)
    with pytest.raises(ValueError, match="c_human must be finite and >= 0"):
        AssuranceCostWeights(c_human=math.nan)
    with pytest.raises(ValueError, match="c_s2 must be finite and >= 0"):
        AssuranceCostWeights(c_s2=math.inf)


def test_pr_cluster_bootstrap_cost_determinism_and_ci() -> None:
    observations = [
        PrEvalObservation("pr#1", PASS, False, "rework"),  # 0
        PrEvalObservation("pr#1", FAIL, False, "rework"),  # 1
        PrEvalObservation("pr#2", PASS, True, "rework"),  # 10
        PrEvalObservation("pr#3", FAIL, True, "rework"),  # 0
        PrEvalObservation("pr#4", ABSTAIN, False, "audit"),  # 7
    ]
    m1, lo1, hi1 = pr_cluster_bootstrap_cost(observations, n_resamples=200, seed=42)
    m2, lo2, hi2 = pr_cluster_bootstrap_cost(observations, n_resamples=200, seed=42)
    assert (m1, lo1, hi1) == (m2, lo2, hi2)
    assert m1 == pytest.approx((0.0 + 1.0 + 10.0 + 0.0 + 7.0) / 5)
    assert lo1 <= m1 <= hi1

    with pytest.raises(ValueError, match="observations must be non-empty"):
        pr_cluster_bootstrap_cost([])
    with pytest.raises(ValueError, match="n_resamples must be >= 1"):
        pr_cluster_bootstrap_cost(observations, n_resamples=0)


def _make_obs(
    n_pos: int,
    n_neg: int,
    *,
    pos_verdict: Verdict,
    neg_verdict: Verdict,
) -> list[PrEvalObservation]:
    out: list[PrEvalObservation] = []
    for i in range(n_pos):
        out.append(PrEvalObservation(f"pos#{i}", pos_verdict, True, "rework"))
    for i in range(n_neg):
        out.append(PrEvalObservation(f"neg#{i}", neg_verdict, False, "rework"))
    return out


def test_evaluate_graduation_gate() -> None:
    # Passes when beating both baselines with sufficient positive PRs and low escalation
    candidate = _make_obs(25, 75, pos_verdict=FAIL, neg_verdict=PASS)
    lines_base = _make_obs(25, 75, pos_verdict=PASS, neg_verdict=PASS)
    path_base = _make_obs(25, 75, pos_verdict=FAIL, neg_verdict=FAIL)
    res = evaluate_graduation_gate(candidate, lines_base, path_base)
    assert res.graduated is True
    assert res.reasons == ()
    assert res.n_pos_prs == 25
    assert res.candidate_cost < res.lines_cost
    assert res.candidate_cost < res.path_cost
    assert res.escalation_rate == 0.0

    # Fails below n_min_prs
    small_cand = _make_obs(5, 20, pos_verdict=FAIL, neg_verdict=PASS)
    res_small = evaluate_graduation_gate(small_cand, lines_base, path_base, n_min_prs=25)
    assert res_small.graduated is False
    assert any("n_pos_prs" in r for r in res_small.reasons)

    # Fails when exceeding max_human_queue_rate
    high_esc = _make_obs(25, 75, pos_verdict=ABSTAIN, neg_verdict=PASS)
    res_esc = evaluate_graduation_gate(high_esc, lines_base, path_base, max_human_queue_rate=0.20)
    assert res_esc.graduated is False
    assert any("escalation_rate" in r for r in res_esc.reasons)

    # Fails when worse than either baseline
    worse_cand = _make_obs(25, 75, pos_verdict=PASS, neg_verdict=FAIL)
    res_worse = evaluate_graduation_gate(worse_cand, lines_base, path_base)
    assert res_worse.graduated is False
    assert any("lines_cost" in r for r in res_worse.reasons)
    assert any("path_cost" in r for r in res_worse.reasons)

    # Validation errors
    with pytest.raises(ValueError, match="must be non-empty"):
        evaluate_graduation_gate([], lines_base, path_base)
    with pytest.raises(ValueError, match="n_min_prs must be >= 1"):
        evaluate_graduation_gate(candidate, lines_base, path_base, n_min_prs=0)

    # n_min_positive_prs alias overrides n_min_prs
    small_pass = _make_obs(9, 30, pos_verdict=FAIL, neg_verdict=PASS)
    res_alias = evaluate_graduation_gate(small_pass, lines_base, path_base, n_min_positive_prs=9)
    assert res_alias.graduated is True
    assert res_alias.n_pos_prs == 9


def test_explain_pr_assurance_and_audit_roll() -> None:
    cfg_hash = pre_registration_hash({"v": 0})
    docs_files = [PrFileChange("docs/readme.md", 10, 0)]

    # Pass without audit when audit_pass_rate=0.0
    exp_pass = explain_pr_assurance(
        "e0da/tau#100", docs_files, config_hash=cfg_hash, audit_pass_rate=0.0
    )
    assert exp_pass.verdict == PASS
    assert exp_pass.audit_selected is False
    assert exp_pass.audit_propensity == 0.0
    assert "verdict=pass" in exp_pass.review_brief

    # Pass WITH audit when audit_pass_rate=1.0 -> escalates to abstain
    exp_audit = explain_pr_assurance(
        "e0da/tau#100", docs_files, config_hash=cfg_hash, audit_pass_rate=1.0
    )
    assert exp_audit.verdict == ABSTAIN
    assert exp_audit.deciding_leaf == "audit_roll:pass_sampled"
    assert exp_audit.audit_selected is True
    assert exp_audit.audit_propensity == 1.0

    # Fail on high-risk path without sibling test
    exp_fail = explain_pr_assurance(
        "e0da/tau#101",
        [PrFileChange("py/tau/domain/foo.py", 20, 5)],
        config_hash=cfg_hash,
        mode="enforcing",
    )
    assert exp_fail.verdict == FAIL
    assert exp_fail.audit_selected is False
    assert exp_fail.audit_propensity == 0.0
    assert exp_fail.mode == "enforcing"

    # Abstain on domain with sibling test
    exp_abstain = explain_pr_assurance(
        "e0da/tau#102",
        [
            PrFileChange("py/tau/domain/foo.py", 20, 5),
            PrFileChange("py/tests/test_foo.py", 40, 0),
        ],
        config_hash=cfg_hash,
    )
    assert exp_abstain.verdict == ABSTAIN
    assert exp_abstain.deciding_leaf == "path_rule:unclassified_code_change"

    # Validation errors
    with pytest.raises(ValueError, match="pr_id must be non-empty"):
        explain_pr_assurance("", docs_files, config_hash=cfg_hash)
    with pytest.raises(ValueError, match="config_hash must be non-empty"):
        explain_pr_assurance("pr#1", docs_files, config_hash="")
    with pytest.raises(ValueError, match="mode must be"):
        explain_pr_assurance("pr#1", docs_files, config_hash=cfg_hash, mode="shadow")
    with pytest.raises(ValueError, match="n_min_positive_prs must be >= 9"):
        explain_pr_assurance("pr#1", docs_files, config_hash=cfg_hash, n_min_positive_prs=8)

    # n_min_positive_prs default (25) and lowered (9) visibility in review_brief
    assert exp_pass.n_min_positive_prs == 25
    assert "n_min_positive_prs=25 [default: 25]" in exp_pass.review_brief
    exp_low = explain_pr_assurance(
        "e0da/tau#103", docs_files, config_hash=cfg_hash, audit_pass_rate=0.0, n_min_positive_prs=9
    )
    assert exp_low.n_min_positive_prs == 9
    assert "n_min_positive_prs=9 [default: 25]" in exp_low.review_brief


def test_parse_git_numstat() -> None:
    raw = (
        "\n"
        "10\t2\tpy/tau/app/a.py\n"
        "-\t-\tassets/logo.png\n"
        "   \n"
        "4\t1\tdocs/my guide.md\n"
        "3\t3\told.py => new.py\n"
        "1\t0\tpy/tau/{a.py => b.py}\n"
    )
    parsed = parse_git_numstat(raw)
    assert parsed == (
        PrFileChange("py/tau/app/a.py", 10, 2),
        PrFileChange("assets/logo.png", 0, 0),
        PrFileChange("docs/my guide.md", 4, 1),
        PrFileChange("old.py => new.py", 3, 3),
        PrFileChange("py/tau/{a.py => b.py}", 1, 0),
    )
    assert parse_git_numstat("") == ()
    with pytest.raises(ValueError, match="Malformed git numstat line"):
        parse_git_numstat("not-a-numstat-line\n")


def test_cli_assurance_explain_smoke(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "assurance",
                "explain",
                "--pr",
                "e0da/tau#630",
                "--file",
                "docs/teps/12.md:20:0",
                "--audit-pass-rate",
                "0.0",
                "--json",
            ]
        )
    assert exc.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pr_id"] == "e0da/tau#630"
    assert payload["verdict"] == "pass"

    # Text output + enforcing fail returns exit code 1
    with pytest.raises(SystemExit) as exc_fail:
        cli_main(
            [
                "assurance",
                "explain",
                "--pr",
                "e0da/tau#631",
                "--file",
                "py/tau/domain/x.py:10:0",
                "--mode",
                "enforcing",
            ]
        )
    assert exc_fail.value.code == 1
    out_fail = capsys.readouterr().out
    assert "verdict=fail" in out_fail
    assert "n_min_positive_prs: 25 (default: 25)" in out_fail

    # Malformed --file returns exit code 2
    with pytest.raises(SystemExit) as exc_bad:
        cli_main(["assurance", "explain", "--pr", "e0da/tau#632", "--file", "badspec"])
    assert exc_bad.value.code == 2

    # Missing both --file and --base returns exit code 2
    with pytest.raises(SystemExit) as exc_missing:
        cli_main(["assurance", "explain", "--pr", "e0da/tau#633"])
    assert exc_missing.value.code == 2


def test_cli_assurance_explain_live_git_diff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for var in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_PREFIX",
    ):
        monkeypatch.delenv(var, raising=False)

    def _git(*args: str) -> None:
        subprocess.run(
            ["git", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    _git("init")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "Test User")

    docs_file = tmp_path / "docs" / "note.md"
    docs_file.parent.mkdir(parents=True)
    docs_file.write_text("initial\n", encoding="utf-8")
    _git("add", "docs/note.md")
    _git("commit", "-m", "init")

    domain_file = tmp_path / "py" / "tau" / "domain" / "feature.py"
    domain_file.parent.mkdir(parents=True)
    domain_file.write_text("x = 1\ny = 2\n", encoding="utf-8")
    _git("add", "py/tau/domain/feature.py")
    _git("commit", "-m", "add domain file")

    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as exc:
        cli_main(
            [
                "assurance",
                "explain",
                "--pr",
                "e0da/tau#634",
                "--base",
                "HEAD~1",
                "--head",
                "HEAD",
                "--n-min-positive-prs",
                "9",
            ]
        )
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "verdict=fail" in out
    assert "n_min_positive_prs: 9 (default: 25)" in out

    with pytest.raises(SystemExit) as exc_json:
        cli_main(
            [
                "assurance",
                "explain",
                "--pr",
                "e0da/tau#634",
                "--base",
                "HEAD~1",
                "--n-min-positive-prs",
                "9",
                "--json",
            ]
        )
    assert exc_json.value.code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "fail"
    assert payload["n_min_positive_prs"] == 9

    with pytest.raises(SystemExit) as exc_bad_ref:
        cli_main(
            [
                "assurance",
                "explain",
                "--pr",
                "e0da/tau#635",
                "--base",
                "nonexistent-ref",
            ]
        )
    assert exc_bad_ref.value.code == 2
