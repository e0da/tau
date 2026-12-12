"""The composition root (TEP-0004): one provider per port, named for it, with its default driver.

`actions.py` is generated from `app/`: each action, bound to these providers. A provider that
returns an async context manager is entered with `async with` around the action.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from pathlib import Path

from tau.adapters.bus.nats import BusSettings, connect
from tau.adapters.config import codex_home, config, subprocess_env
from tau.adapters.gh_pr import SubprocessGh
from tau.adapters.git.cli import CliGit
from tau.adapters.import_graph.grimp import GrimpImportGraph
from tau.adapters.process.subprocess import SubprocessProcess
from tau.adapters.quota_source.local import LocalQuotaSource
from tau.adapters.source_tree.fs import FsSourceTree
from tau.adapters.terminal.rex import RexTerminal
from tau.adapters.usage_store.jsonl import JsonlUsageStore
from tau.contracts.bus import Bus, BusError
from tau.contracts.git import Git
from tau.contracts.import_graph import ImportGraph
from tau.contracts.pr import PRCreator, Pulls, ReviewContext, Thread
from tau.contracts.process import Process
from tau.contracts.quota_source import QuotaSource
from tau.contracts.source_tree import SourceTree
from tau.contracts.terminal import Terminal
from tau.contracts.usage_store import UsageStore
from tau.domain.bus import validate_retention


def bus_settings() -> BusSettings:
    """This machine's way onto the bus (URL, user, leaf domain), from config."""
    domain = config.get("bus.domain")
    if not domain:
        raise BusError("bus.domain is not set (TAU_BUS_DOMAIN): this machine's NATS leaf domain")
    max_bytes, max_msgs = int(config.get("bus.max_bytes")), int(config.get("bus.max_msgs"))
    validate_retention(max_bytes=max_bytes, max_msgs=max_msgs)
    return BusSettings(
        url=config.get("bus.url"),
        user=config.get("bus.user"),
        password=config.get("bus.password"),
        domain=domain,
        hub_domain=config.get("bus.hub_domain"),
        max_bytes=max_bytes,
        max_msgs=max_msgs,
    )


def bus() -> AbstractAsyncContextManager[Bus]:
    return connect(bus_settings())


def process() -> Process:
    return SubprocessProcess(subprocess_env)


def pulls(*, repo: str | None = None) -> Pulls:
    return SubprocessGh(repo=repo)


def pr_creator(*, repo: str | None = None) -> PRCreator:
    return SubprocessGh(repo=repo)


def pr_wip_cap() -> int:
    return config.get("pr.wip_cap")


def thread() -> Thread:
    return SubprocessGh()


def review_context() -> ReviewContext:
    return SubprocessGh()


def source_tree() -> SourceTree:
    return FsSourceTree()


def import_graph() -> ImportGraph:
    return GrimpImportGraph()


def git() -> Git:
    return CliGit(process(), Path.cwd())


def terminal() -> Terminal:
    return RexTerminal(config.get("rex.block"), process())


def quota_source() -> QuotaSource:
    return LocalQuotaSource(Path.home(), codex_home())


def usage_store() -> UsageStore:
    return JsonlUsageStore(config.get("paths.data_dir") / "usage/samples.jsonl")
