// Declarative multi-question PR file review bundle (#583, #596).
// Validated against schemas/classification.cue (#TaskBundle).

name:        "pr_file_review"
description: "Per-file PR patch classification bundle (change_kind, needs_test, risk) over native POST /v1/systemone."
tasks: [
	{
		name:         "change_kind"
		description:  "Classify the primary kind of change in this file patch."
		kind:         "choice"
		instructions: "Classify the primary kind of change in this unified diff file patch."
		labels: [
			{
				name:        "feature"
				description: "Adds new user-facing or system functionality in executable code."
			},
			{
				name:        "bugfix"
				description: "Fixes a defect, regression, or incorrect behavior in executable code."
			},
			{
				name:        "refactor"
				description: "Restructures or renames existing executable code without changing external behavior."
			},
			{
				name:        "test"
				description: "Adds or updates automated tests, test helpers, or test fixtures."
			},
			{
				name:        "docs"
				description: "Updates Markdown prose, specs, ADRs, formal models, or inline comments without changing executable code or structured config."
			},
			{
				name:        "config"
				description: "Updates structured configuration, CUE schemas or manifests, YAML/TOML/JSON, build files, or tooling."
			},
			{
				name:        "other"
				description: "Changes that do not fit feature, bugfix, refactor, test, docs, or config (such as generated indexes, binary assets, or lockfiles)."
			},
		]
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
		eval_cases: [
			{
				id:             "change-kind-feature-01"
				input_text:     "diff --git a/py/tau/adapters/classifier/cue_loader.py b/py/tau/adapters/classifier/cue_loader.py\n+def load_task_bundle(path: Path, *, process: Process) -> tuple[TaskSpec, ...]:\n+    payload = _export_and_vet(path, definition=\"#TaskBundle\", process=process)\n+    return tuple(_parse_task_spec(item) for item in payload.get(\"tasks\", []))"
				expected_label: "feature"
				notes:          "Adds new CUE TaskBundle loader capability."
			},
			{
				id:             "change-kind-bugfix-01"
				input_text:     "diff --git a/py/tau/domain/classification.py b/py/tau/domain/classification.py\n-    keys = list(probabilities.keys())\n+    keys = sorted(probabilities.keys(), key=int)"
				expected_label: "bugfix"
				notes:          "Fixes out-of-order numeric key handling in score confidence."
			},
			{
				id:             "change-kind-refactor-01"
				input_text:     "diff --git a/py/tau/domain/maturity.py b/py/tau/domain/maturity.py\n-def _is_test(p: str) -> bool:\n+def _is_test_path(path: str) -> bool:\n     normalized = path.lstrip(\"./\")"
				expected_label: "refactor"
				notes:          "Renames internal helper without altering behavior."
			},
			{
				id:             "change-kind-test-01"
				input_text:     "diff --git a/py/tests/test_maturity.py b/py/tests/test_maturity.py\n+def test_schema_component_missing_production_instances_fails(tmp_path: Path) -> None:\n+    result = actions.maturity_check(tmp_path, manifest_path=manifest, schema_path=SCHEMA)\n+    assert not result.ok"
				expected_label: "test"
				notes:          "Adds unit test for maturity gate."
			},
			{
				id:             "change-kind-docs-01"
				input_text:     "diff --git a/docs/guides/stacks.md b/docs/guides/stacks.md\n+## Peel Workflow\n+Run `tau git peel new` to extract a ready slice into a stacked PR."
				expected_label: "docs"
				notes:          "Updates Markdown guide documentation."
			},
			{
				id:             "change-kind-config-01"
				input_text:     "diff --git a/config/classifiers/scope_hedging.cue b/config/classifiers/scope_hedging.cue\n+composition: {\n+    min_confidence: 0.75\n+    route_threshold: 0.85\n+}"
				expected_label: "config"
				notes:          "Updates declarative CUE classifier configuration."
			},
			{
				id:             "change-kind-feature-02"
				input_text:     "diff --git a/py/tau/app/classify/__init__.py b/py/tau/app/classify/__init__.py\n+def pr(diff_text: str, *, pr_ref: str, classifier: BundleClassifierPort, tasks: tuple[TaskSpec, ...]) -> PRReviewReport:\n+    patches = split_unified_diff(diff_text)\n+    return PRReviewReport(pr_ref=pr_ref, model=\"\", concurrency=4, elapsed_ms=0.0, decisions=())"
				expected_label: "feature"
				notes:          "[held-out] Adds new PR classification action."
			},
			{
				id:             "change-kind-bugfix-02"
				input_text:     "diff --git a/py/tau/domain/classification.py b/py/tau/domain/classification.py\n-    uniform_mad = sum((1.0 / k) * abs(idx - mode) for idx in range(k))\n+    center = (k - 1) / 2.0\n+    uniform_mad = sum(abs(idx - center) for idx in range(k)) / k"
				expected_label: "bugfix"
				notes:          "[held-out] Fixes asymmetric mode-centered MAD denominator."
			},
			{
				id:             "change-kind-test-02"
				input_text:     "diff --git a/py/tests/test_classification.py b/py/tests/test_classification.py\n+def test_score_confidence_symmetry() -> None:\n+    assert score_confidence({\"0\": 0.8, \"1\": 0.2, \"2\": 0.0, \"3\": 0.0}) == pytest.approx(0.80)"
				expected_label: "test"
				notes:          "[held-out] Adds unit test for score confidence symmetry."
			},
			{
				id:             "change-kind-docs-02"
				input_text:     "diff --git a/docs/specs/classification-telemetry.md b/docs/specs/classification-telemetry.md\n+## Precedent\n+Cites OmniJev/Flide flide/formats/answers.py for center-MAD confidence."
				expected_label: "docs"
				notes:          "[held-out] Adds Markdown specification section."
			},
			{
				id:             "change-kind-config-02"
				input_text:     "diff --git a/mise.toml b/mise.toml\n+[tasks.\"classify:demo\"]\n+description = \"Run parallel PR classification demo\"\n+run = \"uv --directory py run tau classify pr\""
				expected_label: "config"
				notes:          "[held-out] Adds mise task configuration."
			},
			{
				id:             "change-kind-refactor-02"
				input_text:     "diff --git a/py/tau/domain/pr_classify.py b/py/tau/domain/pr_classify.py\n-def _fmt_row(d: FileReviewDecision) -> str:\n+def _format_decision_row(decision: FileReviewDecision) -> str:\n     return f\"| {decision.path} |\""
				expected_label: "refactor"
				notes:          "[held-out] Renames private formatting helper without changing output."
			},
		]
	},
	{
		name:         "needs_test"
		description:  "Determine whether this file patch requires automated tests."
		kind:         "noul"
		instructions: "This file change introduces or alters runtime behavior that requires automated tests."
		noul_criteria: {
			true:  "The patch adds or modifies executable runtime logic, edge cases, or error handling that should be covered by automated tests."
			false: "The patch only touches documentation, comments, static config, or tests themselves."
		}
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
		eval_cases: [
			{
				id:             "needs-test-yes-01"
				input_text:     "diff --git a/py/tau/adapters/classifier/cue_loader.py b/py/tau/adapters/classifier/cue_loader.py\n+if not resolved_file.is_file():\n+    raise CueValidationError(f\"CUE file not found: {resolved_file}\")"
				expected_label: "yes"
				notes:          "Adds runtime error handling in CUE loader adapter."
			},
			{
				id:             "needs-test-yes-02"
				input_text:     "diff --git a/py/tau/domain/maturity.py b/py/tau/domain/maturity.py\n+if not entry.production_instances:\n+    return [f\"Schema component {entry.id!r} must declare production_instances.\"]"
				expected_label: "yes"
				notes:          "Adds pure domain gate invariant."
			},
			{
				id:             "needs-test-no-01"
				input_text:     "diff --git a/py/tests/test_maturity.py b/py/tests/test_maturity.py\n+def test_repo_canonical_maturity_manifest_passes_check() -> None:\n+    assert exc.value.code == 0"
				expected_label: "no"
				notes:          "Patch is itself an automated test."
			},
			{
				id:             "needs-test-no-02"
				input_text:     "diff --git a/docs/maturity/classifier-ladder.cue b/docs/maturity/classifier-ladder.cue\n+has_traces: true\n+evidence_fresh: true"
				expected_label: "no"
				notes:          "Declarative maturity manifest update."
			},
			{
				id:             "needs-test-no-03"
				input_text:     "diff --git a/README.md b/README.md\n+Run `mise run check` before opening a pull request."
				expected_label: "no"
				notes:          "Documentation-only change."
			},
			{
				id:             "needs-test-yes-03"
				input_text:     "diff --git a/py/tau/domain/classification.py b/py/tau/domain/classification.py\n+def _concise_score_label(raw: str) -> str:\n+    head = raw.split(\":\", 1)[0].strip()\n+    return head or raw"
				expected_label: "yes"
				notes:          "[held-out] Adds runtime label parsing logic."
			},
			{
				id:             "needs-test-yes-04"
				input_text:     "diff --git a/py/tau/domain/pr_classify.py b/py/tau/domain/pr_classify.py\n+if risk_score >= HIGH_RISK_SCORE_THRESHOLD or risk_label in (\"high\", \"critical\"):\n+    reasons.append(f\"risk:high({risk_score:.2f})\")"
				expected_label: "yes"
				notes:          "[held-out] Modifies PR human-review routing condition."
			},
			{
				id:             "needs-test-yes-05"
				input_text:     "diff --git a/py/tau/adapters/classifier/onejev.py b/py/tau/adapters/classifier/onejev.py\n+if expected_model is not None and expected_model not in served:\n+    raise ClassifierUnavailableError(\"wrong_model\", reason_code=\"wrong_model\")"
				expected_label: "yes"
				notes:          "[held-out] Adds fail-closed model identity check."
			},
			{
				id:             "needs-test-no-04"
				input_text:     "diff --git a/docs/models/0015-multimodal-parallel-ladder.md b/docs/models/0015-multimodal-parallel-ladder.md\n+- **Result:** `The outcome is: NoError`"
				expected_label: "no"
				notes:          "[held-out] Model verification documentation update."
			},
			{
				id:             "needs-test-no-05"
				input_text:     "diff --git a/py/tests/test_classification.py b/py/tests/test_classification.py\n+def test_decide_score_parses_concise_label() -> None:\n+    assert res.predicted_label == \"low\""
				expected_label: "no"
				notes:          "[held-out] Automated test file addition."
			},
			{
				id:             "needs-test-no-06"
				input_text:     "diff --git a/schemas/vocabulary.cue b/schemas/vocabulary.cue\n+\"Noul\": {\n+    definition: \"TypeSafe binary question primitive.\"\n+}"
				expected_label: "no"
				notes:          "[held-out] Static glossary schema entry."
			},
		]
	},
	{
		name:         "risk"
		description:  "Assess the review risk level of this file patch."
		kind:         "score"
		instructions: "Rate the review risk of this file patch from low to critical based on blast radius, invariant impact, and security sensitivity."
		score_levels: [
			"low: documentation, prose, comments, formatting, or test-only additions with no runtime or gate behavior change",
			"moderate: localized runtime logic, CLI plumbing, config/schema updates, or non-critical refactors with bounded blast radius",
			"high: core domain invariants, gate or ladder policy checks, concurrency, state persistence, or data-migration logic",
			"critical: authentication, secrets or credential handling, shell/subprocess execution, network/trust boundaries, or destructive operations",
		]
		composition: {
			temperature:     1.0
			min_confidence:  0.60
			abstain_label:   "abstain"
			route_threshold: 0.75
		}
		eval_cases: [
			{
				id:             "risk-low-01"
				input_text:     "diff --git a/docs/maturity/classifier-ladder.cue b/docs/maturity/classifier-ladder.cue\n+ci_green_runs: 2"
				expected_label: "low"
				notes:          "Metadata-only manifest update."
			},
			{
				id:             "risk-low-02"
				input_text:     "diff --git a/py/tests/test_maturity.py b/py/tests/test_maturity.py\n+assert result.ok"
				expected_label: "low"
				notes:          "Unit test assertion addition."
			},
			{
				id:             "risk-moderate-01"
				input_text:     "diff --git a/py/tau/adapters/classifier/cue_loader.py b/py/tau/adapters/classifier/cue_loader.py\n+exported = process.run((\"cue\", \"export\", str(resolved_file), \"--out\", \"json\"), cwd=work_root)"
				expected_label: "moderate"
				notes:          "Subprocess adapter logic change."
			},
			{
				id:             "risk-high-01"
				input_text:     "diff --git a/py/tau/domain/maturity.py b/py/tau/domain/maturity.py\n-if not entry.production_instances:\n-    return [\"missing production_instances\"]"
				expected_label: "high"
				notes:          "Removes a fail-closed maturity gate check."
			},
			{
				id:             "risk-critical-01"
				input_text:     "diff --git a/py/tau/adapters/gh_app.py b/py/tau/adapters/gh_app.py\n+subprocess.run(cmd, shell=True, env=dict(os.environ, TOKEN=secret))"
				expected_label: "critical"
				notes:          "Introduces shell injection and secret exposure risk."
			},
			{
				id:             "risk-low-03"
				input_text:     "diff --git a/README.md b/README.md\n+See docs/guides/model-to-ship.md for the full workflow."
				expected_label: "low"
				notes:          "[held-out] Documentation link addition."
			},
			{
				id:             "risk-low-04"
				input_text:     "diff --git a/py/tests/test_classification.py b/py/tests/test_classification.py\n+def test_hash_text_deterministic() -> None:\n+    assert hash_text(\"a\") == hash_text(\"a\")"
				expected_label: "low"
				notes:          "[held-out] Unit test addition."
			},
			{
				id:             "risk-moderate-02"
				input_text:     "diff --git a/py/tau/domain/pr_classify.py b/py/tau/domain/pr_classify.py\n-risk_str = f\"{dec.risk_label} ({dec.risk_score:.2f})\"\n+risk_str = f\"{dec.risk_label} (E={dec.risk_score:.2f}/{dec.risk_max_level}, c={dec.risk_confidence:.2f})\""
				expected_label: "moderate"
				notes:          "[held-out] Localized Markdown table formatting update."
			},
			{
				id:             "risk-high-02"
				input_text:     "diff --git a/py/tau/domain/classification.py b/py/tau/domain/classification.py\n-    abstained = conf < composition.min_confidence\n+    abstained = conf <= composition.min_confidence * 0.5"
				expected_label: "high"
				notes:          "[held-out] Weakens core abstention soundness invariant."
			},
			{
				id:             "risk-critical-02"
				input_text:     "diff --git a/py/tau/adapters/bus/nats.py b/py/tau/adapters/bus/nats.py\n+tls_verify = False\n+os.system(f\"nats pub {topic} {payload}\")"
				expected_label: "critical"
				notes:          "[held-out] Disables TLS verification and introduces shell injection."
			},
		]
	},
]
