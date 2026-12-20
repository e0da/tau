"""Unit tests for the calibration-gated self-review classifier ladder (#554)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.app.gate import ladder as ladder_app
from tau.contracts.classification import (
    CacheScope,
    CalibrationReport,
    ClassificationResult,
    CompositionConfig,
    GateRuleSpec,
    LabelSpec,
    LadderRungResult,
    TaskSpec,
)
from tau.domain.classification import decide_classification
from tau.domain.ladder import ladder_freshness_error, summarize_ladder


class _FixedClassifier:
    def __init__(self, probs: dict[str, float]) -> None:
        self._probs = probs
        self.calls = 0

    def classify(self, task: TaskSpec, text: str) -> ClassificationResult:
        self.calls += 1
        return decide_classification(task.name, self._probs, task.composition, model="fixed")


def _rule(name: str = "r1", *, blocking: bool = True) -> GateRuleSpec:
    return GateRuleSpec(
        name=name,
        task=TaskSpec(
            name=name,
            description="check",
            labels=(
                LabelSpec(name="violation", description="v"),
                LabelSpec(name="clean", description="c"),
            ),
            composition=CompositionConfig(min_confidence=0.80, abstain_label="abstain"),
            rule_hash=f"{name}-v1",
        ),
        precision_bar=0.95,
        recall_bar=0.95,
        blocking=blocking,
    )


@pytest.fixture(autouse=True)
def _isolate_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TAU_JOURNAL_URL", raising=False)


def test_ladder_run_status_and_cache_hit(tmp_path: Path) -> None:
    cache = FsContentHashCache(tmp_path / "cache")
    status_file = tmp_path / "ladder-status.json"
    assert ladder_app.status(status_file) is None

    clf = _FixedClassifier({"violation": 0.04, "clean": 0.96})
    rule = _rule("clean-rule")
    cal = CalibrationReport(
        task_name="clean-rule",
        positive_label="violation",
        total=20,
        true_positives=10,
        false_positives=0,
        false_negatives=0,
        abstained_count=0,
        precision=1.0,
        recall=1.0,
        calibrated=True,
    )
    cfg = ladder_app.LadderRunConfig(
        deterministic_checks=(("ruff", lambda: True),),
        classifier_rules=(rule,),
        calibrations={"clean-rule": cal},
        status_path=status_file,
    )
    first = ladder_app.run("sha-1", "diff-body", config=cfg, classifier=clf, cache=cache)
    assert first.passed is True
    assert clf.calls == 1

    second = ladder_app.run("sha-1", "diff-body", config=cfg, classifier=clf, cache=cache)
    assert second.passed is True
    assert clf.calls == 1
    assert second.rungs[1].cache_hit is True

    loaded = ladder_app.status(status_file)
    assert loaded is not None
    assert loaded.head_sha == "sha-1"
    assert loaded.passed is True


def test_ladder_freshness_error_cases() -> None:
    assert ladder_freshness_error(None, "sha-1") is not None

    unavail = summarize_ladder(
        "sha-1",
        (LadderRungResult(name="r1", kind="classifier", status="unavailable"),),
        cache_scope=CacheScope("public"),
    )
    assert "unavailable" in (ladder_freshness_error(unavail, "sha-1") or "")

    failed = summarize_ladder(
        "sha-1",
        (LadderRungResult(name="det", kind="deterministic", status="failed", blocked=True),),
        cache_scope=CacheScope("public"),
    )
    assert "did not pass" in (ladder_freshness_error(failed, "sha-1") or "")


def test_cue_loader_loads_real_default_ladder_config() -> None:
    from tau.adapters.classifier.cue_loader import load_ladder_config
    from tau.composition import process

    repo_root = Path(__file__).resolve().parents[2]
    loaded = load_ladder_config(
        repo_root / "config" / "ladder" / "default.cue",
        process=process(),
        root=repo_root,
    )
    assert loaded.name == "default"
    assert loaded.deterministic_rungs == (
        "ruff",
        "basedpyright",
        "lint-imports",
        "docs:check",
        "gitleaks",
    )
    assert len(loaded.classifier_rungs) == 2
    rung = loaded.classifier_rungs[0]
    assert rung.name == "scope_hedging"
    assert rung.blocking is False
    assert rung.precision_bar == 0.95
    assert rung.recall_bar == 0.95
    vision_rung = loaded.classifier_rungs[1]
    assert vision_rung.name == "screenshot_caption"
    assert vision_rung.blocking is False
    assert vision_rung.precision_bar == 0.95
    assert vision_rung.recall_bar == 0.95


def test_cue_loader_refuses_below_floor_ladder_config(tmp_path: Path) -> None:
    from tau.adapters.classifier.cue_loader import CueValidationError, load_ladder_config
    from tau.composition import process

    repo_root = Path(__file__).resolve().parents[2]
    bad = tmp_path / "bad_ladder.cue"
    bad.write_text(
        'name: "bad"\n'
        'deterministic_rungs: ["ruff"]\n'
        "classifier_rungs: [{\n"
        '  name: "r1"\n'
        "  task: {\n"
        '    name: "t1"\n'
        '    description: "d"\n'
        '    labels: [{name: "a", description: "b"}]\n'
        "    composition: {}\n"
        "  }\n"
        "  precision_bar: 0.50\n"
        "  recall_bar: 0.95\n"
        "  blocking: false\n"
        '  cache_scope: "public"\n'
        "}]\n"
        'cache_scope: "public"\n',
        encoding="utf-8",
    )
    with pytest.raises(CueValidationError, match="schema validation"):
        load_ladder_config(
            bad,
            process=process(),
            schema_path=repo_root / "schemas" / "classification.cue",
            root=repo_root,
        )


def test_load_ladder_config_follows_task_path_dynamically(tmp_path: Path) -> None:
    from tau.adapters.classifier.cue_loader import load_ladder_config
    from tau.composition import process

    repo_root = Path(__file__).resolve().parents[2]
    src_task = repo_root / "config" / "classifiers" / "scope_hedging.cue"
    copied_task = tmp_path / "custom_scope_hedging.cue"
    edited_text = src_task.read_text(encoding="utf-8").replace(
        "Detect scope-hedging or half-measure phrasing in PR descriptions, plans, "
        "and commit messages (#550).",
        "CUSTOM_EDITED_DESCRIPTION_FROM_TASK_PATH",
    )
    copied_task.write_text(edited_text, encoding="utf-8")

    ladder_file = tmp_path / "custom_ladder.cue"
    ladder_file.write_text(
        'name: "custom"\n'
        'deterministic_rungs: ["ruff"]\n'
        "classifier_rungs: [{\n"
        '  name: "scope_hedging"\n'
        f'  task_path: "{copied_task}"\n'
        "  precision_bar: 0.95\n"
        "  recall_bar: 0.95\n"
        "  blocking: false\n"
        '  cache_scope: "public"\n'
        "}]\n"
        'cache_scope: "public"\n',
        encoding="utf-8",
    )

    loaded = load_ladder_config(
        ladder_file,
        process=process(),
        schema_path=repo_root / "schemas" / "classification.cue",
        root=repo_root,
    )
    assert len(loaded.classifier_rungs) == 1
    assert loaded.classifier_rungs[0].task.description == "CUSTOM_EDITED_DESCRIPTION_FROM_TASK_PATH"
    assert len(loaded.classifier_rungs[0].task.eval_cases) >= 1


def test_cli_gate_ladder_run_uses_default_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tau.app.gate import ladder as ladder_app
    from tau.entrypoints.cli import main

    repo_root = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(repo_root)
    captured_rules: list[tuple[object, ...]] = []
    orig_run = ladder_app.run

    def _spy_run(*args: object, **kwargs: object) -> object:
        cfg = kwargs.get("config")
        if isinstance(cfg, ladder_app.LadderRunConfig):
            captured_rules.append(cfg.classifier_rules)
        return orig_run(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ladder_app, "run", _spy_run)
    status_file = tmp_path / "ladder-status.json"
    with pytest.raises(SystemExit) as exc:
        main(["gate", "ladder", "run", "--status-file", str(status_file)])
    assert exc.value.code == 1
    assert len(captured_rules) == 1
    assert len(captured_rules[0]) == 2
    out = capsys.readouterr().out
    assert '"name": "scope_hedging"' in out
