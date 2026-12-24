"""Regression tests for .github/workflows/release.yml."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, cast

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW = _ROOT / ".github" / "workflows" / "release.yml"
_SHA_PIN_RE = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


def _load_workflow() -> dict[str, Any]:
    output = subprocess.run(
        ["cue", "export", "yaml:", str(_WORKFLOW), "--out", "json"],
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    data: Any = json.loads(output.stdout)
    assert isinstance(data, dict)
    return cast(dict[str, Any], data)


def _step_by_id(job: dict[str, Any], step_id: str) -> dict[str, Any]:
    matches = [step for step in job["steps"] if step.get("id") == step_id]
    assert len(matches) == 1, f"expected 1 step with id={step_id!r}, got {len(matches)}"
    return matches[0]


def test_release_workflow_uses_least_privilege_per_job_permissions() -> None:
    workflow = _load_workflow()
    assert workflow["permissions"] == {}

    jobs = workflow["jobs"]
    assert jobs["release"]["permissions"] == {
        "contents": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert jobs["publish-homebrew"]["permissions"] == {
        "contents": "read",
    }
    assert jobs["publish-container"]["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert "contents" in jobs["publish-container"]["permissions"]
    assert jobs["publish-container"]["permissions"]["contents"] != "write"


def test_release_workflow_pins_every_action_to_full_commit_sha() -> None:
    workflow = _load_workflow()
    uses_values = [
        step["uses"] for job in workflow["jobs"].values() for step in job["steps"] if "uses" in step
    ]
    assert uses_values
    for uses in uses_values:
        assert _SHA_PIN_RE.fullmatch(uses), f"unpinned action reference: {uses!r}"


def test_release_workflow_never_interpolates_expressions_in_run_scripts() -> None:
    workflow = _load_workflow()
    for job_name, job in workflow["jobs"].items():
        for step in job["steps"]:
            run_script = step.get("run")
            if isinstance(run_script, str):
                assert "${{" not in run_script, (
                    f"unsafe expression interpolation in {job_name} / {step.get('name')}"
                )


def test_publish_container_job_structure_and_build_settings() -> None:
    workflow = _load_workflow()
    job = workflow["jobs"]["publish-container"]

    assert job["name"] == "Publish tau-journal Container Image"
    assert "release" in job["needs"]
    assert job["if"] == "${{ startsWith(github.event.release.tag_name, 'tau/v') }}"
    assert job["runs-on"] == "ubuntu-latest"

    checkout = job["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {
        "ref": "refs/tags/${{ github.event.release.tag_name }}",
        "persist-credentials": False,
    }

    build_step = _step_by_id(job, "build-push")
    assert build_step["uses"].startswith("docker/build-push-action@")
    build_with = build_step["with"]
    assert build_with["context"] == "ex"
    assert build_with["file"] == "ex/Dockerfile"
    assert build_with["target"] == "ship"
    assert build_with["platforms"] == "linux/amd64"
    assert build_with["push"] is True
    assert build_with["tags"] == "${{ steps.meta.outputs.tags }}"
    assert build_with["cache-from"] == "type=gha"
    assert build_with["cache-to"] == "type=gha,mode=max"
    assert build_with["provenance"] is False
    labels = build_with["labels"]
    assert "org.opencontainers.image.source=${{ steps.meta.outputs.source }}" in labels
    assert "org.opencontainers.image.revision=${{ steps.meta.outputs.revision }}" in labels
    assert "org.opencontainers.image.version=${{ steps.meta.outputs.version }}" in labels

    attest_steps = [
        step
        for step in job["steps"]
        if str(step.get("uses", "")).startswith("actions/attest-build-provenance@")
    ]
    assert len(attest_steps) == 1
    assert attest_steps[0]["with"] == {
        "subject-name": "ghcr.io/${{ steps.meta.outputs.owner }}/tau-journal",
        "subject-digest": "${{ steps.build-push.outputs.digest }}",
        "push-to-registry": True,
    }


def _run_meta_step(tmp_path: Path, tag: str, prerelease: str, owner: str) -> dict[str, str]:
    workflow = _load_workflow()
    meta_step = _step_by_id(workflow["jobs"]["publish-container"], "meta")
    assert meta_step["env"] == {
        "TAG": "${{ github.event.release.tag_name }}",
        "IS_PRERELEASE": "${{ github.event.release.prerelease }}",
        "REPO_OWNER": "${{ github.repository_owner }}",
        "REPO_URL": "${{ github.server_url }}/${{ github.repository }}",
    }

    out_file = tmp_path / "github_output"
    out_file.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "GITHUB_OUTPUT": str(out_file),
        "TAG": tag,
        "IS_PRERELEASE": prerelease,
        "REPO_OWNER": owner,
        "REPO_URL": f"https://github.com/{owner}/tau",
    }
    subprocess.run(
        ["bash", "-c", meta_step["run"]],
        cwd=_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )

    outputs: dict[str, str] = {}
    lines = out_file.read_text(encoding="utf-8").splitlines()
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if "<<" in line:
            key, delim = line.split("<<", 1)
            idx += 1
            block: list[str] = []
            while idx < len(lines) and lines[idx] != delim:
                block.append(lines[idx])
                idx += 1
            outputs[key] = "\n".join(block)
        elif "=" in line:
            key, value = line.split("=", 1)
            outputs[key] = value
        idx += 1
    return outputs


def test_publish_container_meta_gates_latest_on_stable_non_rc_releases(tmp_path: Path) -> None:
    stable = _run_meta_step(tmp_path, tag="tau/v0.5.0", prerelease="false", owner="E0da")
    assert stable["owner"] == "e0da"
    assert stable["version"] == "v0.5.0"
    stable_tags = stable["tags"].splitlines()
    assert stable_tags[0] == "ghcr.io/e0da/tau-journal:v0.5.0"
    assert re.fullmatch(r"ghcr\.io/e0da/tau-journal:sha-[0-9a-f]{12}", stable_tags[1])
    assert stable_tags[2] == "ghcr.io/e0da/tau-journal:latest"

    rc = _run_meta_step(tmp_path, tag="tau/v0.5.0-rc.1", prerelease="false", owner="e0da")
    rc_tags = rc["tags"].splitlines()
    assert rc_tags[0] == "ghcr.io/e0da/tau-journal:v0.5.0-rc.1"
    assert len(rc_tags) == 2
    assert all(not t.endswith(":latest") for t in rc_tags)

    prerelease = _run_meta_step(tmp_path, tag="tau/v0.5.0", prerelease="true", owner="e0da")
    prerelease_tags = prerelease["tags"].splitlines()
    assert prerelease_tags[0] == "ghcr.io/e0da/tau-journal:v0.5.0"
    assert len(prerelease_tags) == 2
    assert all(not t.endswith(":latest") for t in prerelease_tags)


def test_publish_container_meta_uses_randomized_delimiter_and_rejects_malformed_tags(
    tmp_path: Path,
) -> None:
    workflow = _load_workflow()
    meta_step = _step_by_id(workflow["jobs"]["publish-container"], "meta")
    assert "tags<<EOF\n" not in meta_step["run"]
    assert "openssl rand -hex" in meta_step["run"]

    for bad_tag in ("tau/v0.5.0-alpha.1", "tau/v0.5.0\nEOF\ninjected=1"):
        out_file = tmp_path / "github_output_bad"
        out_file.write_text("", encoding="utf-8")
        env = {
            **os.environ,
            "GITHUB_OUTPUT": str(out_file),
            "TAG": bad_tag,
            "IS_PRERELEASE": "false",
            "REPO_OWNER": "e0da",
            "REPO_URL": "https://github.com/e0da/tau",
        }
        proc = subprocess.run(
            ["bash", "-c", meta_step["run"]],
            cwd=_ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert proc.returncode != 0, f"expected failure for {bad_tag!r}"
        assert out_file.read_text(encoding="utf-8") == ""
