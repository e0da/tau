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
from nats.errors import NoRespondersError, NoServersError
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.errors import ServiceUnavailableError

from tau.adapters import env
from tau.adapters.bus_server.nats import NatsBusServer
from tau.adapters.config import MANAGED_ENV_KEYS, reload_config
from tau.contracts.bus_server import ServerSettings
from tau.domain.bus import plan_server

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


def serve(conf: Path) -> subprocess.Popen[bytes]:
    """Start `nats-server -c conf` and return once its log says it is ready."""
    log = conf.with_suffix(".log")
    log.unlink(missing_ok=True)  # a restart must not read the previous run's ready line
    proc = subprocess.Popen([str(shutil.which("nats-server")), "-c", str(conf), "-l", str(log)])
    deadline = time.monotonic() + 10
    delay = 0.005
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"nats-server -c {conf} exited with code {proc.returncode}")
        if log.exists() and "Server is ready" in log.read_text(errors="replace"):
            return proc
        time.sleep(delay)
        delay = min(2 * delay, 0.025)
    proc.kill()
    raise RuntimeError(f"nats-server -c {conf} did not start")


def write_server_configs(directory: Path, *, leaf_port: int, link_port: int) -> tuple[Path, Path]:
    """A hub (`hub`) and a leaf (`t1`) on localhost, rendered as `tau bus server render` does."""
    settings = ServerSettings(
        domain="t1",
        hub_domain="hub",
        url=f"nats://127.0.0.1:{leaf_port}",
        hub_url=f"nats-leaf://127.0.0.1:{link_port}",
        hub_leaf_listen=f"127.0.0.1:{link_port}",
        store_dir=directory,
    )
    hub_conf, leaf_conf = directory / "hub.conf", directory / "leaf.conf"
    hub_conf.write_text(NatsBusServer().config(plan_server("hub", settings)))
    leaf_conf.write_text(NatsBusServer().config(plan_server("leaf", settings)))
    return hub_conf, leaf_conf


def start_cluster(
    tmp_path: Path, *, port_fn: Callable[[], int] = free_port, max_attempts: int = 5
) -> tuple[subprocess.Popen[bytes], subprocess.Popen[bytes], int]:
    last_err: RuntimeError | None = None
    for attempt in range(max_attempts):
        attempt_dir = tmp_path / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        leaf_link, leaf_port = port_fn(), port_fn()
        hub_conf, leaf_conf = write_server_configs(
            attempt_dir, leaf_port=leaf_port, link_port=leaf_link
        )
        hub: subprocess.Popen[bytes] | None = None
        try:
            hub = serve(hub_conf)
            node = serve(leaf_conf)
            return hub, node, leaf_port
        except RuntimeError as err:
            last_err = err
            if hub is not None:
                hub.terminate()
                hub.wait(timeout=10)
    assert last_err is not None
    raise last_err


nats_starts: dict[str, int] = {"starts": 0}


async def wait_for_leaf_ready(url: str, timeout_s: float = 5.0) -> None:
    delay = 0.005
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            nc = await nats.connect(
                url, connect_timeout=1.0, max_reconnect_attempts=1, reconnect_time_wait=0.025
            )
            try:
                await nc.jetstream(domain="hub", timeout=0.5).account_info()
                return
            finally:
                await nc.close()
        except (NoServersError, NatsTimeoutError, NoRespondersError, ServiceUnavailableError):
            await asyncio.sleep(delay)
            delay = min(2 * delay, 0.025)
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
    asyncio.run(wait_for_leaf_ready(leaf_url))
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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Warm up the per-worker persistent Quint session for specs declared by collected tests."""
    if config.pluginmanager.hasplugin("dsession"):
        return
    specs: list[Path] = []
    seen: set[Path] = set()
    for item in items:
        mod = getattr(item, "module", None)
        for raw in getattr(mod, "QUINT_WARMUP_SPECS", ()):
            path = Path(raw)
            if path.is_file() and path not in seen:
                seen.add(path)
                specs.append(path)
    if specs:
        from tau.testing.quint import warmup_quint_specs

        warmup_quint_specs(specs)
