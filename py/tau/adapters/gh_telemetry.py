"""Outbound adapter for CI telemetry validation and legacy artifact reading."""

from __future__ import annotations

import io
import json
import subprocess
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from tau.adapters.config import config, subprocess_env
from tau.domain.ci_stats import CITelemetryEvent


def emit_telemetry_event(root: Path, start_ms: int) -> dict[str, Any]:
    duration_ms = max(0, int(time.time() * 1000) - start_ms)
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "run_id": config.get("ci.run.id"),
        "repo": config.get("ci.run.repo"),
        "workflow": config.get("ci.run.workflow"),
        "job": config.get("ci.run.job"),
        "tier": config.get("ci.run.tier"),
        "commit_sha": config.get("ci.run.commit_sha"),
        "outcome": config.get("ci.run.outcome"),
        "duration_ms": duration_ms,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    schema_file = root / "schemas" / "ci-telemetry.cue"
    subprocess.run(
        [
            "cue",
            "vet",
            "-c",
            "-d",
            "#CITelemetryEvent",
            str(schema_file),
            "json:",
            "-",
        ],
        input=json.dumps(payload, sort_keys=True).encode("utf-8"),
        check=True,
    )
    return payload


def fetch_recent_telemetry(repo: str, limit: int) -> list[CITelemetryEvent]:
    gh_env = subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})
    listing = subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/artifacts?per_page={limit}"],
        text=True,
        capture_output=True,
        env=gh_env,
        check=True,
    )
    payload = json.loads(listing.stdout)
    urls = [
        str(a["archive_download_url"])
        for a in payload.get("artifacts", [])
        if str(a.get("name", "")).startswith("ci-telemetry-") and not a.get("expired", False)
    ]
    return [event for url in urls for event in _artifact_events(url)]


def _artifact_events(url: str) -> list[CITelemetryEvent]:
    """Every telemetry event in one downloaded artifact's JSONL files."""
    raw = subprocess.run(["gh", "api", url], capture_output=True, check=True)
    with zipfile.ZipFile(io.BytesIO(raw.stdout)) as zf:
        lines = [
            line
            for name in zf.namelist()
            if name.endswith(".jsonl")
            for line in zf.read(name).decode("utf-8").splitlines()
            if line.strip()
        ]
    events: list[CITelemetryEvent] = []
    for line in lines:
        raw_obj: object = json.loads(line)
        if not isinstance(raw_obj, dict):
            continue
        parsed = cast(dict[str, object], raw_obj)
        subj_obj = parsed.get("subject")
        if isinstance(subj_obj, dict):
            subj = cast(dict[str, object], subj_obj)
            if subj.get("kind") not in ("ci_job", "ci_telemetry"):
                continue
        raw_payload = parsed.get("payload")
        row = cast(dict[str, object], raw_payload) if isinstance(raw_payload, dict) else parsed
        if "run_id" not in row:
            continue
        events.append(_event(parsed))
    return events


def _event(d: dict[str, object]) -> CITelemetryEvent:
    raw = d.get("payload")
    row = cast(dict[str, object], raw) if isinstance(raw, dict) else d
    return CITelemetryEvent(
        run_id=str(row["run_id"]),
        workflow=str(row["workflow"]),
        job=str(row["job"]),
        tier=str(row["tier"]),
        outcome=str(row["outcome"]),
        duration_ms=int(str(row["duration_ms"])),
        timestamp=str(row["timestamp"]),
    )
