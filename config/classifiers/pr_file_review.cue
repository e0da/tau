// Declarative multi-question PR file review bundle (#583, REQ-11).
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
				description: "Adds new user-facing or system functionality."
			},
			{
				name:        "bugfix"
				description: "Fixes a defect, regression, or incorrect behavior."
			},
			{
				name:        "refactor"
				description: "Restructures existing code without changing external behavior."
			},
			{
				name:        "test"
				description: "Adds or updates automated tests or test fixtures."
			},
			{
				name:        "docs"
				description: "Updates documentation, specs, models, or comments."
			},
			{
				name:        "config"
				description: "Updates configuration, schemas, build files, or tooling."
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
				input_text:     "diff --git a/docs/maturity/classifier-ladder.cue b/docs/maturity/classifier-ladder.cue\n+production_instances: [\n+    \"config/classifiers/scope_hedging.cue\",\n+    \"config/classifiers/pr_file_review.cue\",\n+]"
				expected_label: "docs"
				notes:          "Updates maturity manifest documentation."
			},
			{
				id:             "change-kind-config-01"
				input_text:     "diff --git a/config/classifiers/scope_hedging.cue b/config/classifiers/scope_hedging.cue\n+composition: {\n+    min_confidence: 0.75\n+    route_threshold: 0.85\n+}"
				expected_label: "config"
				notes:          "Updates declarative CUE classifier configuration."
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
		]
	},
	{
		name:         "risk"
		description:  "Assess the review risk level of this file patch."
		kind:         "score"
		instructions: "Rate the review risk of this file patch from low to critical."
		score_levels: [
			"low",
			"moderate",
			"high",
			"critical",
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
		]
	},
]
