"""Outbound adapter to fetch recent CI telemetry JSONL artifacts via GitHub CLI."""

from __future__ import annotations

import io
import json
import subprocess
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from tau.adapters.config import load_config, subprocess_env
from tau.domain.ci_stats import CITelemetryEvent


def emit_telemetry_event(root: Path, start_ms: int, output_path: Path) -> Path:
    duration_ms = max(0, int(time.time() * 1000) - start_ms)
    cfg = load_config()
    event_name = str(cfg.get("ci.github.event_name"))
    tier = "main" if event_name == "push" else "pr"
    payload = {
        "schema_version": "1.0.0",
        "run_id": str(cfg.get("ci.github.run_id")),
        "repo": str(cfg.get("ci.github.repository")),
        "workflow": str(cfg.get("ci.github.workflow")),
        "job": str(cfg.get("ci.github.job")),
        "tier": tier,
        "commit_sha": str(cfg.get("ci.github.sha")),
        "outcome": str(cfg.get("ci.github.job_status")),
        "duration_ms": duration_ms,
        "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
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
            str(output_path),
        ],
        check=True,
    )
    return output_path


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
    events: list[CITelemetryEvent] = []
    for url in urls:
        raw = subprocess.run(["gh", "api", url], capture_output=True, check=True)
        with zipfile.ZipFile(io.BytesIO(raw.stdout)) as zf:
            for name in zf.namelist():
                if not name.endswith(".jsonl"):
                    continue
                for line in zf.read(name).decode("utf-8").splitlines():
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    events.append(
                        CITelemetryEvent(
                            run_id=str(d["run_id"]),
                            workflow=str(d["workflow"]),
                            job=str(d["job"]),
                            tier=str(d["tier"]),
                            outcome=str(d["outcome"]),
                            duration_ms=int(d["duration_ms"]),
                            timestamp=str(d["timestamp"]),
                        )
                    )
    return events
