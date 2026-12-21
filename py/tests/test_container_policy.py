"""Container build, Bake, and Compose topology policy checks (#683)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = REPO_ROOT / "ex" / "Dockerfile"
BAKE_PATH = REPO_ROOT / "docker-bake.hcl"
COMPOSE_PATH = REPO_ROOT / "compose.yaml"


def _parse_dockerfile_stages(text: str) -> dict[str, str]:
    stages: dict[str, list[str]] = {}
    current_stage: str | None = None
    for line in text.splitlines():
        match = re.match(r"^\s*FROM\s+.+\s+AS\s+([A-Za-z0-9_-]+)\s*$", line, re.IGNORECASE)
        if match:
            stage_name = match.group(1)
            current_stage = stage_name
            stages[stage_name] = [line]
        elif current_stage is not None:
            stages[current_stage].append(line)
    return {name: "\n".join(lines) for name, lines in stages.items()}


def _parse_compose_services(text: str) -> dict[str, str]:
    services: dict[str, list[str]] = {}
    in_services = False
    current_service: str | None = None
    for line in text.splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line) and not line.startswith("#"):
            break
        if not in_services:
            continue
        svc_match = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if svc_match:
            svc_name = svc_match.group(1)
            current_service = svc_name
            services[svc_name] = [line]
        elif current_service is not None:
            services[current_service].append(line)
    return {name: "\n".join(lines) for name, lines in services.items()}


def test_ex_dockerfile_buildkit_stages_and_cache() -> None:
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert text.startswith("# syntax=docker/dockerfile:1."), "Dockerfile must pin BuildKit syntax"

    stages = _parse_dockerfile_stages(text)
    for required in ("base", "deps", "test", "dev", "builder", "ship"):
        assert required in stages, f"ex/Dockerfile missing required stage: {required}"

    deps_stage = stages["deps"]
    assert "COPY mix.exs mix.lock" in deps_stage, "deps stage must copy lockfiles only"
    assert "--mount=type=cache,target=/root/.hex" in deps_stage
    assert "--mount=type=cache,target=/root/.mix" in deps_stage
    assert "COPY lib" not in deps_stage, "deps stage must not copy application source"

    lockfile_pos = text.index("COPY mix.exs mix.lock")
    lib_pos = text.index("COPY lib ./lib")
    assert lockfile_pos < lib_pos, "lockfiles must be copied before lib/ for layer caching"


def test_ex_dockerfile_ship_stage_hardening() -> None:
    stages = _parse_dockerfile_stages(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    ship = stages["ship"]

    assert re.search(r"^\s*USER\s+(?!root\b)\S+", ship, re.MULTILINE), (
        "ship stage must run as a non-root USER"
    )
    assert "wget" not in ship.lower(), "ship stage must not install or invoke wget"
    assert "curl" not in ship.lower(), "ship stage must not install or invoke curl"
    assert "HEALTHCHECK" in ship, "ship stage must declare a HEALTHCHECK"


def test_docker_bake_defines_groups_targets_and_attestations() -> None:
    text = BAKE_PATH.read_text(encoding="utf-8")

    for group in ("default", "ci", "ship"):
        assert f'group "{group}"' in text, f"docker-bake.hcl missing group {group}"

    for target in ("ex-deps", "ex-test", "ex-dev", "ex-ship"):
        assert f'target "{target}"' in text, f"docker-bake.hcl missing target {target}"

    assert '"linux/amd64"' in text and '"linux/arm64"' in text
    assert "type=sbom" in text
    assert "type=provenance,mode=max" in text


def test_compose_defines_ephemeral_profiled_services_with_healthchecks() -> None:
    services = _parse_compose_services(COMPOSE_PATH.read_text(encoding="utf-8"))

    for name in ("postgres", "nats"):
        assert name in services, f"compose.yaml missing service {name}"
        block = services[name]
        for profile in ("ci", "integration", "dev-services"):
            assert f"- {profile}" in block, f"{name} must include profile {profile}"
        assert "healthcheck:" in block, f"{name} must declare a healthcheck"

    pg_block = services["postgres"]
    pw_match = re.search(r"POSTGRES_PASSWORD:\s*(.+)$", pg_block, re.MULTILINE)
    assert pw_match is not None, "postgres must configure POSTGRES_PASSWORD"
    assert "${" in pw_match.group(1), (
        "POSTGRES_PASSWORD must be parameterized, not a hardcoded secret"
    )
