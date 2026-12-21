"""Container build, Bake, and Compose topology policy checks (#683)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = REPO_ROOT / "ex" / "Dockerfile"
DOCKERIGNORE_PATH = REPO_ROOT / "ex" / ".dockerignore"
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


def _extract_hcl_block(text: str, block_type: str, name: str) -> str:
    pattern = rf'{block_type}\s+"{re.escape(name)}"\s*\{{(.*?)\}}'
    match = re.search(pattern, text, re.DOTALL)
    assert match is not None, f'docker-bake.hcl missing {block_type} "{name}"'
    return match.group(1)


def test_ex_dockerfile_buildkit_stages_and_cache() -> None:
    text = DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert text.startswith("# syntax=docker/dockerfile:1."), "Dockerfile must pin BuildKit syntax"

    stages = _parse_dockerfile_stages(text)
    for required in ("base", "deps", "test", "dev", "builder", "ship"):
        assert required in stages, f"ex/Dockerfile missing required stage: {required}"

    deps_stage = stages["deps"]
    assert "COPY mix.exs mix.lock" in deps_stage, "deps stage must copy lockfiles only"
    assert "--mount=type=cache,id=hex-${TARGETARCH},target=/root/.hex,sharing=locked" in deps_stage
    assert "target=/root/.mix" not in text, "must not mount cache over /root/.mix"
    assert "COPY lib" not in deps_stage, "deps stage must not copy application source"

    assert "mix compile --warnings-as-errors" in stages["builder"]

    lockfile_pos = text.index("COPY mix.exs mix.lock")
    lib_pos = text.index("COPY lib ./lib")
    assert lockfile_pos < lib_pos, "lockfiles must be copied before lib/ for layer caching"

    dockerignore = DOCKERIGNORE_PATH.read_text(encoding="utf-8")
    assert "_build/" in dockerignore and "deps/" in dockerignore


def test_ex_dockerfile_ship_stage_hardening() -> None:
    stages = _parse_dockerfile_stages(DOCKERFILE_PATH.read_text(encoding="utf-8"))
    ship = stages["ship"]

    user_matches = re.findall(r"^\s*USER\s+(\S+)\s*$", ship, re.MULTILINE)
    assert user_matches, "ship stage must declare a USER"
    final_user = user_matches[-1]
    numeric_match = re.fullmatch(r"(\d+)(?::(\d+))?", final_user)
    assert numeric_match is not None, (
        f"ship final USER must be numeric UID[:GID], got {final_user!r}"
    )
    uid = int(numeric_match.group(1))
    gid = int(numeric_match.group(2)) if numeric_match.group(2) is not None else uid
    assert uid > 0 and gid > 0, f"ship final USER must be non-zero, got {final_user!r}"

    assert "/sbin/apk" in ship and "rm -rf" in ship, "ship stage must remove /sbin/apk"
    assert "/usr/bin/wget" in ship, "ship stage must remove /usr/bin/wget"
    apk_add_lines = re.findall(r"apk add[^\n]*", ship)
    for line in apk_add_lines:
        assert "wget" not in line.lower(), "ship stage must not install wget"
        assert "curl" not in line.lower(), "ship stage must not install curl"
    assert "curl" not in ship.lower(), "ship stage must not install or invoke curl"
    assert "HEALTHCHECK" in ship, "ship stage must declare a HEALTHCHECK"


def test_docker_bake_defines_groups_targets_and_attestations() -> None:
    text = BAKE_PATH.read_text(encoding="utf-8")

    for group in ("default", "ci", "ship"):
        assert f'group "{group}"' in text, f"docker-bake.hcl missing group {group}"

    for target in ("ex-deps", "ex-test", "ex-dev", "ex-ship"):
        assert f'target "{target}"' in text, f"docker-bake.hcl missing target {target}"

    for var_name in ("CACHE_FROM", "CACHE_TO"):
        var_block = _extract_hcl_block(text, "variable", var_name)
        assert 'default = ""' in var_block, f'{var_name} must default to "" (string), not []'

    ex_ship = _extract_hcl_block(text, "target", "ex-ship")
    assert '"linux/amd64"' in ex_ship and '"linux/arm64"' in ex_ship
    assert "type=sbom" in ex_ship
    assert "type=provenance,mode=max" in ex_ship


def test_compose_defines_ephemeral_profiled_services_with_healthchecks() -> None:
    services = _parse_compose_services(COMPOSE_PATH.read_text(encoding="utf-8"))

    for name in ("postgres", "nats"):
        assert name in services, f"compose.yaml missing service {name}"
        block = services[name]
        for profile in ("ci", "integration", "dev-services"):
            assert f"- {profile}" in block, f"{name} must include profile {profile}"
        assert "healthcheck:" in block, f"{name} must declare a healthcheck"

        port_lines = re.findall(r'^\s+-\s+"?([^"\n]+:\d+)"?\s*$', block, re.MULTILINE)
        assert port_lines, f"{name} must publish ports"
        for port_spec in port_lines:
            assert port_spec.startswith("127.0.0.1:"), (
                f"{name} port {port_spec!r} must bind to 127.0.0.1"
            )

    pg_block = services["postgres"]
    assert re.search(r"^\s+-\s+/var/lib/postgresql\s*$", pg_block, re.MULTILINE), (
        "postgres 18 must mount tmpfs at /var/lib/postgresql"
    )
    assert "/var/lib/postgresql/data" not in pg_block
    pw_match = re.search(r"POSTGRES_PASSWORD:\s*(.+)$", pg_block, re.MULTILINE)
    assert pw_match is not None, "postgres must configure POSTGRES_PASSWORD"
    assert "${" in pw_match.group(1), (
        "POSTGRES_PASSWORD must be parameterized, not a hardcoded secret"
    )

    nats_block = services["nats"]
    assert "/healthz" in nats_block, "nats healthcheck must probe /healthz"
    assert "--version" not in nats_block, "nats healthcheck must not use --version"
