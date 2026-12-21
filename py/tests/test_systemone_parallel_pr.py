"""Unit and local-HTTP tests for /v1/systemone, parallel ladder, and PR review."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tau.adapters.cache.content_hash_fs import FsContentHashCache
from tau.adapters.classifier.cue_loader import load_task_bundle
from tau.adapters.classifier.onejev import OneJevClassifierAdapter
from tau.app import classify as classify_app
from tau.app.gate import ladder as ladder_app
from tau.composition import process
from tau.contracts.classification import (
    ClassificationResult,
    ClassifierUnavailableError,
    CompositionConfig,
    GateRuleSpec,
)
from tau.domain.classification import (
    choice_confidence,
    decide_choice,
    decide_noul,
    decide_score,
    noul_confidence,
    score_confidence,
)
from tau.domain.pr_classify import (
    format_pr_review_table,
    is_test_path,
    route_file_review,
    split_unified_diff,
)
from tau.entrypoints.cli import main as cli_main

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PR_REVIEW_BUNDLE_PATH = _REPO_ROOT / "config" / "classifiers" / "pr_file_review.cue"

pytestmark = pytest.mark.integration


def _load_pr_review_tasks():
    return load_task_bundle(_PR_REVIEW_BUNDLE_PATH, process=process())


_SCORE_LEGEND = {"0": "low", "1": "moderate", "2": "high", "3": "critical"}


def _build_mock_answer(qspec: dict[str, Any], req_state: str) -> dict[str, Any]:
    qtype = qspec.get("type")
    if qtype == "noul":
        return {"noul": 0.88 if "runtime" in req_state else 0.12}
    if qtype == "score":
        if "high_risk" in req_state:
            return {
                "probabilities": {"0": 0.02, "1": 0.03, "2": 0.85, "3": 0.10},
                "score": 2.03,
                "legend": _SCORE_LEGEND,
            }
        return {
            "probabilities": {"0": 0.90, "1": 0.07, "2": 0.02, "3": 0.01},
            "score": 0.14,
            "legend": _SCORE_LEGEND,
        }
    criteria = list(qspec.get("criteria", {}).keys())
    probs = {name: 0.05 for name in criteria}
    if criteria:
        probs[criteria[0]] = 1.0 - 0.05 * (len(criteria) - 1)
    return {"probabilities": probs}


@contextmanager
def mock_systemone_server(
    *,
    models_payload: dict[str, Any] | None = None,
    sleep_by_state: dict[str, float] | None = None,
    omit_question: str | None = None,
) -> Generator[tuple[str, dict[str, Any]]]:
    lock = threading.Lock()
    state: dict[str, Any] = {"requests": [], "in_flight": 0, "peak_in_flight": 0}
    models_body = models_payload or {"models": [{"name": "OneJev1.6-4B"}]}
    delays = sleep_by_state or {}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path != "/v1/models":
                self.send_response(404)
                self.end_headers()
                return
            self._send_json(200, models_body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            with lock:
                state["requests"].append(body)
                state["in_flight"] += 1
                state["peak_in_flight"] = max(state["peak_in_flight"], state["in_flight"])
            try:
                req_state = str(body.get("state", ""))
                for key, delay in delays.items():
                    if key in req_state:
                        time.sleep(delay)
                        break
                answers = {
                    qid: _build_mock_answer(qspec, req_state)
                    for qid, qspec in body.get("questions", {}).items()
                    if qid != omit_question
                }
                self._send_json(200, {"model": "OneJev1.6-4B", "answers": answers})
            finally:
                with lock:
                    state["in_flight"] -= 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()


def test_domain_confidence_formulas_and_decisions() -> None:
    assert choice_confidence({"a": 1.0}) == 1.0
    assert choice_confidence({"a": 0.5, "b": 0.5}) == pytest.approx(0.0)
    assert choice_confidence({"a": 0.9, "b": 0.1}) == pytest.approx(0.8)
    with pytest.raises(ValueError, match="empty"):
        choice_confidence({})

    assert score_confidence({"0": 1.0}) == 1.0
    assert score_confidence({"0": 0.25, "1": 0.25, "2": 0.25, "3": 0.25}) == pytest.approx(0.0)
    assert score_confidence({"0": 0.0, "1": 0.0, "2": 1.0, "3": 0.0}) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="empty"):
        score_confidence({})

    assert noul_confidence(0.9) == pytest.approx(0.9)
    assert noul_confidence(0.1) == pytest.approx(0.9)
    with pytest.raises(ValueError, match="p_yes"):
        noul_confidence(1.5)

    comp = CompositionConfig(min_confidence=0.75, abstain_label="abstain", route_threshold=0.85)
    c_res = decide_choice("t", {"a": 0.6, "b": 0.4}, comp)
    assert c_res.abstained and c_res.predicted_label == "abstain"
    with pytest.raises(ValueError, match="empty"):
        decide_choice("t", {}, comp)

    n_res = decide_noul("n", 0.85, comp)
    assert not n_res.abstained and n_res.predicted_label == "yes" and n_res.p_yes == 0.85

    s_res = decide_score("s", {"0": 0.9, "1": 0.1}, comp, legend={"0": "low", "1": "high"})
    assert not s_res.abstained and s_res.predicted_label == "low"
    assert s_res.expected_score == pytest.approx(0.1)
    with pytest.raises(ValueError, match="empty"):
        decide_score("s", {}, comp)


def test_pr_classify_domain_split_route_and_format() -> None:
    assert split_unified_diff("") == ()
    diff = (
        "diff --git a/py/tau/app/foo.py b/py/tau/app/foo.py\n"
        "--- a/py/tau/app/foo.py\n"
        "+++ b/py/tau/app/foo.py\n"
        "+def runtime():\n"
        "+    return 1\n"
        "-old\n"
        "diff --git a/py/tests/test_foo.py b/py/tests/test_foo.py\n"
        "--- a/py/tests/test_foo.py\n"
        "+++ b/py/tests/test_foo.py\n"
        "+def test_runtime():\n"
        "+    assert True\n"
    )
    patches = split_unified_diff(diff)
    assert [p.path for p in patches] == ["py/tau/app/foo.py", "py/tests/test_foo.py"]
    assert patches[0].additions == 2 and patches[0].deletions == 1 and not patches[0].is_test_file
    assert patches[1].is_test_file
    assert (
        is_test_path("foo_test.py") and is_test_path("a/b/c.spec.ts") and not is_test_path("a.py")
    )

    auto_results = (
        ClassificationResult("change_kind", "docs", 0.95, False),
        ClassificationResult("needs_test", "no", 0.95, False, p_yes=0.05),
        ClassificationResult("risk", "low", 0.95, False, expected_score=0.2),
    )
    auto_dec = route_file_review(patches[0], auto_results, has_test_changes_in_pr=True)
    assert auto_dec.route == "auto" and auto_dec.reasons == ()

    flagged_results = (
        ClassificationResult("change_kind", "abstain", 0.40, True),
        ClassificationResult("needs_test", "yes", 0.55, False, p_yes=0.80),
        ClassificationResult("risk", "high", 0.90, False, expected_score=2.5),
    )
    flagged_dec = route_file_review(patches[0], flagged_results, has_test_changes_in_pr=False)
    assert flagged_dec.route == "human_review"
    assert any("abstained" in r for r in flagged_dec.reasons)
    assert any("low_confidence" in r for r in flagged_dec.reasons)
    assert any("risk:high" in r for r in flagged_dec.reasons)
    assert "needs_test:missing_pr_tests" in flagged_dec.reasons

    table = format_pr_review_table(
        (auto_dec, flagged_dec), model="OneJev1.6-4B", elapsed_ms=12.5, concurrency=2
    )
    assert "| File | Change Kind |" in table
    assert "low (E=0.20/3, c=0.95)" in table
    assert "high (E=2.50/3, c=0.90)" in table
    assert "1 routed to human_review" in table


def test_http_systemone_bundle_media_and_model_identity(tmp_path: Path) -> None:
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    tasks = _load_pr_review_tasks()

    with mock_systemone_server() as (url, state):
        adapter = OneJevClassifierAdapter(url)
        assert adapter.check_model_identity("OneJev1.6-4B") == "OneJev1.6-4B"
        with pytest.raises(ClassifierUnavailableError) as exc_info:
            adapter.check_model_identity("OneJev1.6-9B")
        assert exc_info.value.reason_code == "wrong_model"

        results = adapter.classify_bundle(
            "runtime high_risk patch",
            tasks,
            image_paths=(png,),
            expected_model="OneJev1.6-4B",
        )
        assert len(state["requests"]) == 1
        req = state["requests"][0]
        assert req["state"].startswith("<image:1>\n")
        assert req["media"][0]["data"].startswith("data:image/png;base64,")
        assert [r.task_name for r in results] == ["change_kind", "needs_test", "risk"]
        assert results[1].kind == "noul" and results[1].p_yes == pytest.approx(0.88)
        assert results[2].kind == "score" and results[2].expected_score == pytest.approx(2.03)

    with mock_systemone_server(models_payload={"data": [{"id": "llama-onejev"}]}) as (url, _):
        assert OneJevClassifierAdapter(url).check_model_identity("llama-onejev") == "llama-onejev"

    with (
        mock_systemone_server(omit_question="risk") as (url, _),
        pytest.raises(ClassifierUnavailableError, match="omitted answer"),
    ):
        OneJevClassifierAdapter(url).classify_bundle("patch", tasks)


def test_ladder_bundle_cache_wrong_model_and_bounded_parallel_batch(tmp_path: Path) -> None:
    tasks = _load_pr_review_tasks()
    rules = tuple(GateRuleSpec(name=t.name, task=t, expected_model="OneJev1.6-4B") for t in tasks)

    with mock_systemone_server() as (url, state):
        adapter = OneJevClassifierAdapter(url)
        cache = FsContentHashCache(tmp_path / "cache")
        cfg = ladder_app.LadderRunConfig(classifier_rules=rules)
        report = ladder_app.run(
            "sha1", "runtime patch", config=cfg, classifier=adapter, cache=cache
        )
        assert [r.name for r in report.rungs] == ["change_kind", "needs_test", "risk"]
        assert len(state["requests"]) == 1

        report2 = ladder_app.run(
            "sha1", "runtime patch", config=cfg, classifier=adapter, cache=cache
        )
        assert len(state["requests"]) == 1
        assert all(r.cache_hit for r in report2.rungs)

        wrong_rules = (GateRuleSpec(name="ck", task=tasks[0], expected_model="OneJev1.6-9B"),)
        wrong_rep = ladder_app.run(
            "sha2",
            "patch",
            config=ladder_app.LadderRunConfig(classifier_rules=wrong_rules),
            classifier=adapter,
        )
        assert wrong_rep.rungs[0].status == "wrong_model"
        assert not wrong_rep.passed

    delays = {f"item-{i}": (6 - i) * 0.03 for i in range(6)}
    with mock_systemone_server(sleep_by_state=delays) as (url, state):
        adapter = OneJevClassifierAdapter(url)
        items = [(f"sha-{i}", f"item-{i} runtime") for i in range(6)]
        reports = ladder_app.batch(
            items,
            config=ladder_app.LadderRunConfig(classifier_rules=rules[:1], max_concurrency=2),
            classifier=adapter,
            max_concurrency=2,
        )
        assert 1 < state["peak_in_flight"] <= 2
        assert [r.head_sha for r in reports] == [f"sha-{i}" for i in range(6)]


def test_cli_classify_pr_end_to_end_and_cue_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    loaded_tasks = load_task_bundle(
        repo_root / "config" / "classifiers" / "pr_file_review.cue",
        process=process(),
    )
    assert [t.name for t in loaded_tasks] == ["change_kind", "needs_test", "risk"]

    diff_file = tmp_path / "pr.diff"
    diff_file.write_text(
        "diff --git a/py/a.py b/py/a.py\n+runtime high_risk\n"
        "diff --git a/docs/b.md b/docs/b.md\n+docs update\n",
        encoding="utf-8",
    )
    with mock_systemone_server() as (url, _):
        with pytest.raises(SystemExit) as exc1:
            cli_main(
                [
                    "classify",
                    "pr",
                    "--diff-file",
                    str(diff_file),
                    "--backend-url",
                    url,
                    "--concurrency",
                    "2",
                ]
            )
        assert exc1.value.code == 0
        out = capsys.readouterr().out
        assert "py/a.py" in out and "docs/b.md" in out and "human_review" in out

        with pytest.raises(SystemExit) as exc2:
            cli_main(
                [
                    "classify",
                    "pr",
                    "--diff-file",
                    str(diff_file),
                    "--backend-url",
                    url,
                    "--expected-model",
                    "OneJev1.6-4B",
                    "--json",
                ]
            )
        assert exc2.value.code == 0
        payload = json.loads(capsys.readouterr().out)
        assert [d["path"] for d in payload["decisions"]] == ["py/a.py", "docs/b.md"]

        report = classify_app.pr(
            "", pr_ref="#0", classifier=OneJevClassifierAdapter(url), tasks=loaded_tasks
        )
        assert report.decisions == ()


def test_editing_cue_declaration_changes_wire_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Editing a copy of pr_file_review.cue changes the exact /v1/systemone wire payload (#591)."""
    custom_cue = tmp_path / "custom_pr_review.cue"
    original = _PR_REVIEW_BUNDLE_PATH.read_text(encoding="utf-8")
    edited_instructions = "CUSTOM_INSTRUCTIONS: classify this diff including schema migrations."
    edited = original.replace(
        'instructions: "Classify the primary kind of change in this unified diff file patch."',
        f'instructions: "{edited_instructions}"',
        1,
    )
    config_label_block = (
        '\t\t\t{\n\t\t\t\tname:        "config"\n'
        '\t\t\t\tdescription: "Updates structured configuration, CUE schemas or manifests, '
        'YAML/TOML/JSON, build files, or tooling."\n'
        "\t\t\t},"
    )
    edited = edited.replace(
        config_label_block,
        (
            f"{config_label_block}\n"
            '\t\t\t{\n\t\t\t\tname:        "migration"\n'
            '\t\t\t\tdescription: "Adds or modifies a database or schema migration."\n\t\t\t},'
        ),
        1,
    )
    fourth_task = """\t{
\t\tname:         "has_migration"
\t\tdescription:  "Detect whether the patch includes a migration."
\t\tkind:         "noul"
\t\tinstructions: "This patch adds or modifies a schema or database migration."
\t\tnoul_criteria: {
\t\t\ttrue:  "The patch alters a migration file or schema upgrade path."
\t\t\tfalse: "The patch does not touch migrations."
\t\t}
\t\tcomposition: {
\t\t\ttemperature:     1.0
\t\t\tmin_confidence:  0.60
\t\t\tabstain_label:   "abstain"
\t\t\troute_threshold: 0.75
\t\t}
\t\teval_cases: [
\t\t\t{
\t\t\t\tid:             "mig-01"
\t\t\t\tinput_text:     "diff --git a/m/001.sql b/m/001.sql\\n+ALTER TABLE u ADD role;"
\t\t\t\texpected_label: "yes"
\t\t\t},
\t\t\t{
\t\t\t\tid:             "mig-02"
\t\t\t\tinput_text:     "diff --git a/README.md b/README.md\\n+Updated docs"
\t\t\t\texpected_label: "no"
\t\t\t},
\t\t]
\t},
]"""
    assert edited.rstrip().endswith("]")
    edited = edited.rstrip()[:-1] + fourth_task
    custom_cue.write_text(edited, encoding="utf-8")

    diff_file = tmp_path / "sample.diff"
    diff_file.write_text(
        "diff --git a/migrations/001.sql b/migrations/001.sql\n+ALTER TABLE t ADD COLUMN x INT;\n",
        encoding="utf-8",
    )

    with mock_systemone_server() as (url, state):
        with pytest.raises(SystemExit) as exc:
            cli_main(
                [
                    "classify",
                    "pr",
                    "--diff-file",
                    str(diff_file),
                    "--bundle-path",
                    str(custom_cue),
                    "--backend-url",
                    url,
                ]
            )
        assert exc.value.code == 0
        capsys.readouterr()
        assert len(state["requests"]) == 1
        sent_state = state["requests"][0]["state"]
        assert isinstance(sent_state, dict)
        assert sent_state["file_path"] == "migrations/001.sql"
        assert sent_state["additions"] == 1
        assert sent_state["deletions"] == 0
        assert "ALTER TABLE" in sent_state["diff"]
        questions = state["requests"][0]["questions"]
        assert set(questions.keys()) == {"change_kind", "needs_test", "risk", "has_migration"}
        assert questions["change_kind"]["instructions"] == edited_instructions
        assert "migration" in questions["change_kind"]["criteria"]
        assert questions["has_migration"]["type"] == "noul"


def test_review_regressions_blockers_and_nits(tmp_path: Path) -> None:
    # Blocker 2: classifier without check_model_identity fails closed on pinned expected_model.
    tasks = _load_pr_review_tasks()

    class _SimpleClassifier:
        def classify(self, task: Any, text: str) -> ClassificationResult:
            return ClassificationResult(task.name, "docs", 0.95, False, model="simple")

    pinned_rule = GateRuleSpec(name="pinned", task=tasks[0], expected_model="OneJev1.6-4B")
    unpinned_rule = GateRuleSpec(name="unpinned", task=tasks[0], expected_model=None)
    rep = ladder_app.run(
        "sha-no-id",
        "patch",
        config=ladder_app.LadderRunConfig(classifier_rules=(pinned_rule, unpinned_rule)),
        classifier=_SimpleClassifier(),
    )
    assert rep.rungs[0].status == "unavailable"
    assert "does not support model identity verification" in rep.rungs[0].reason
    assert not rep.passed
    assert rep.rungs[1].status != "unavailable"

    # Nit 1: out-of-order numeric keys in score_confidence and decide_score fallback expected_score.
    ordered_probs = {"0": 0.1, "1": 0.2, "2": 0.7}
    shuffled_probs = {"2": 0.7, "0": 0.1, "1": 0.2}
    assert score_confidence(shuffled_probs) == pytest.approx(score_confidence(ordered_probs))
    comp = CompositionConfig(min_confidence=0.1, abstain_label="abstain", route_threshold=0.9)
    res_ordered = decide_score("s", ordered_probs, comp)
    res_shuffled = decide_score("s", shuffled_probs, comp)
    assert res_shuffled.expected_score == pytest.approx(res_ordered.expected_score)
    assert score_confidence({"10": 0.1, "2": 0.8, "0": 0.1}) == pytest.approx(
        score_confidence({"0": 0.1, "2": 0.8, "10": 0.1})
    )

    # Nit 2: 2 images where <image:1> is already in state must not drop <image:2>.
    img1 = tmp_path / "a.png"
    img2 = tmp_path / "b.png"
    img1.write_bytes(b"\x89PNG\r\n\x1a\n1")
    img2.write_bytes(b"\x89PNG\r\n\x1a\n2")
    with mock_systemone_server() as (url, state):
        OneJevClassifierAdapter(url).classify_bundle(
            "Compare <image:1> with the second image",
            (tasks[0],),
            image_paths=(img1, img2),
        )
        sent_state = state["requests"][0]["state"]
        assert "<image:1>" in sent_state and "<image:2>" in sent_state

    # Nit 4: risk_label == "high" with expected_score < 2.0 still routes to human_review.
    patch = split_unified_diff("diff --git a/py/a.py b/py/a.py\n+x = 1\n")[0]
    low_score_high_label = (
        ClassificationResult("change_kind", "feature", 0.95, False),
        ClassificationResult("needs_test", "no", 0.95, False, p_yes=0.05),
        ClassificationResult("risk", "high", 0.95, False, expected_score=1.75),
    )
    dec = route_file_review(patch, low_score_high_label, has_test_changes_in_pr=True)
    assert dec.route == "human_review"
    assert any("risk:high" in r for r in dec.reasons)

    # Nit 5: classify_app.run fallback preserves kind, p_yes, expected_score, legend, question_id.
    class _LowConfNoul:
        def classify(self, task: Any, text: str) -> ClassificationResult:
            return ClassificationResult(
                task_name=task.name,
                predicted_label="yes",
                confidence=0.60,
                abstained=False,
                probabilities={"yes": 0.60, "no": 0.40},
                kind="noul",
                p_yes=0.60,
                question_id="q-noul",
            )

    class _FallbackNoul:
        def classify(self, task: Any, text: str) -> ClassificationResult:
            return ClassificationResult(
                task_name=task.name,
                predicted_label="yes",
                confidence=0.92,
                abstained=False,
                probabilities={"yes": 0.92, "no": 0.08},
                kind="noul",
                p_yes=0.92,
                question_id="q-noul-fb",
            )

    no_fb = classify_app.run(tasks[1], "text", classifier=_LowConfNoul())
    assert no_fb.fallback_delegated and no_fb.kind == "noul"
    assert no_fb.p_yes == pytest.approx(0.60) and no_fb.question_id == "q-noul"
    with_fb = classify_app.run(
        tasks[1], "text", classifier=_LowConfNoul(), fallback=_FallbackNoul()
    )
    assert with_fb.fallback_delegated and with_fb.kind == "noul"
    assert with_fb.p_yes == pytest.approx(0.92) and with_fb.question_id == "q-noul-fb"

    # Nit 7: unreachable GET /v1/models returns reason_code="unavailable".
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]
    with pytest.raises(ClassifierUnavailableError) as exc_info:
        OneJevClassifierAdapter(
            f"http://127.0.0.1:{unused_port}", timeout_seconds=1.0
        ).check_model_identity("OneJev1.6-4B")
    assert exc_info.value.reason_code == "unavailable"
