"""Hermetic test isolation for the shared contextual tau config surface, and one NATS cluster."""
# pyright: reportUnknownMemberType=false

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from collections.abc import Callable, Generator, Iterator, Mapping
from pathlib import Path

import nats
import pytest
from nats.aio.client import Client as NatsClient

from tau.adapters import env
from tau.adapters.config import MANAGED_ENV_KEYS, reload_config

GIT_TEST_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def clean_git_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return env for git in a test repo: no inherited GIT_* and no user config, a fixed identity.

    A git hook exports GIT_DIR and GIT_INDEX_FILE, and GIT_CONFIG_* can carry core.worktree;
    either one points a test's git commands at the caller's repository.
    """
    source = env.snapshot() if base is None else base
    return {k: v for k, v in source.items() if not k.startswith("GIT_")} | GIT_TEST_ENV


@pytest.fixture
def git_env() -> dict[str, str]:
    return clean_git_env()


@pytest.fixture(autouse=True)
def _isolate_shared_config(tmp_path: Path) -> Iterator[None]:
    """Isolate shared config from host ~/.config/tau/config.toml and all managed env vars."""
    missing = tmp_path / "absent.toml"
    overrides: dict[str, str | None] = dict.fromkeys(MANAGED_ENV_KEYS, None)
    overrides["XDG_CONFIG_HOME"] = str(tmp_path)
    with env.scope(overrides):
        reload_config(config_file=missing)
        yield


_RELEASE_BUILD_STATE: dict[str, int] = {"count": 0}


@pytest.fixture(scope="session")
def built_chatgpt_release(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, Path, Path, int]:
    """Build chatgpt-export/v0.1.0 once per session and share artifacts across release tests."""
    from tau.app import release
    from tau.testing.fakes.git import Committed, FakeGit

    _RELEASE_BUILD_STATE["count"] += 1
    repo_root = Path(__file__).resolve().parents[2]
    base = tmp_path_factory.mktemp("release-build")
    out_dir = base / "dist"
    notes_out = base / "release-notes.md"
    formula_path, _ = release.build(
        repo_root,
        tag="chatgpt-export/v0.1.0",
        out_dir=out_dir,
        notes_out=notes_out,
        repo="e0da/tau",
        git=FakeGit((Committed("build: start"),)),
    )
    return out_dir, notes_out, formula_path, _RELEASE_BUILD_STATE["count"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(conf: Path, port: int) -> subprocess.Popen[bytes]:
    log = conf.with_suffix(".log")
    proc = subprocess.Popen([str(shutil.which("nats-server")), "-c", str(conf), "-l", str(log)])
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"nats-server on {port} exited with code {proc.returncode}")
        if log.exists() and "Server is ready" in log.read_text(errors="replace"):
            return proc
        time.sleep(0.05)
    proc.kill()
    raise RuntimeError(f"nats-server on {port} did not start")


def start_cluster(
    tmp_path: Path, *, port_fn: Callable[[], int] = free_port, max_attempts: int = 5
) -> tuple[subprocess.Popen[bytes], subprocess.Popen[bytes], int]:
    last_err: RuntimeError | None = None
    for attempt in range(max_attempts):
        attempt_dir = tmp_path / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        hub_port, leaf_link, leaf_port = port_fn(), port_fn(), port_fn()
        hub_conf, leaf_conf = attempt_dir / "hub.conf", attempt_dir / "leaf.conf"
        hub_conf.write_text(
            f"listen: 127.0.0.1:{hub_port}\nserver_name: hub\n"
            f'jetstream {{ store_dir: "{attempt_dir}/hub", domain: hub }}\n'
            f"leafnodes {{ listen: 127.0.0.1:{leaf_link} }}\n"
        )
        leaf_conf.write_text(
            f"listen: 127.0.0.1:{leaf_port}\nserver_name: t1\n"
            f'jetstream {{ store_dir: "{attempt_dir}/leaf", domain: t1 }}\n'
            f'leafnodes {{ remotes = [ {{ url: "nats-leaf://127.0.0.1:{leaf_link}" }} ] }}\n'
        )
        hub: subprocess.Popen[bytes] | None = None
        try:
            hub = _serve(hub_conf, hub_port)
            node = _serve(leaf_conf, leaf_port)
            return hub, node, leaf_port
        except RuntimeError as err:
            last_err = err
            if hub is not None:
                hub.terminate()
                hub.wait(timeout=10)
    assert last_err is not None
    raise last_err


nats_starts: dict[str, int] = {"starts": 0}


async def _wait_for_leaf_ready(url: str, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            nc = await nats.connect(url, connect_timeout=0.2)
            try:
                await nc.jetstream(domain="hub").streams_info()
                return
            finally:
                await nc.close()
        except Exception:
            await asyncio.sleep(0.05)
    raise RuntimeError(f"NATS leaf link on {url} did not become ready")


async def _delete_domain_streams(nc: NatsClient, domain: str) -> None:
    js = nc.jetstream(domain=domain)
    for info in await js.streams_info():
        if info.config.name:
            await js.delete_stream(info.config.name)


async def _reset_jetstream(url: str) -> None:
    nc = await nats.connect(url)
    try:
        for domain in ("t1", "hub"):
            await _delete_domain_streams(nc, domain)
    finally:
        await nc.close()


@pytest.fixture(scope="session")
def nats_cluster(tmp_path_factory: pytest.TempPathFactory) -> Generator[str]:
    """One shared hub (domain `hub`) + leaf (domain `t1`) per test session."""
    nats_starts["starts"] += 1
    tmp_path = tmp_path_factory.mktemp("nats-cluster")
    hub, node, leaf_port = start_cluster(tmp_path)
    leaf_url = f"nats://127.0.0.1:{leaf_port}"
    asyncio.run(_wait_for_leaf_ready(leaf_url))
    try:
        yield leaf_url
    finally:
        for proc in (node, hub):
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture
def leaf(nats_cluster: str) -> Generator[str]:
    """Per-test clean JetStream state on the shared session NATS cluster."""
    asyncio.run(_reset_jetstream(nats_cluster))
    with env.scope({"TAU_BUS_URL": nats_cluster, "TAU_BUS_DOMAIN": "t1"}):
        yield nats_cluster
