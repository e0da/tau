"""Sole adapter allowed to consume tau.adapters.env to build the semantic TauConfig surface."""

from __future__ import annotations

import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import cast

from tau.adapters.env import get_env, snapshot
from tau.contracts.config import ConfigMap, TauConfig
from tau.domain.config import ConfigLayer, ConfigStore

_CI_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("event_name", "GITHUB_EVENT_NAME"),
    ("id", "GITHUB_RUN_ID"),
    ("repo", "GITHUB_REPOSITORY"),
    ("workflow", "GITHUB_WORKFLOW"),
    ("job", "GITHUB_JOB"),
    ("commit_sha", "GITHUB_SHA"),
    ("outcome", "JOB_STATUS"),
)

_BUS_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("url", "TAU_BUS_URL"),
    ("user", "TAU_BUS_USER"),
    ("password", "TAU_BUS_PASSWORD"),
    ("domain", "TAU_BUS_DOMAIN"),
    ("hub_domain", "TAU_BUS_HUB_DOMAIN"),
    ("hub_url", "TAU_BUS_HUB_URL"),
    ("hub_leaf_listen", "TAU_BUS_HUB_LEAF_LISTEN"),
    ("store_dir", "TAU_BUS_STORE_DIR"),
    ("max_bytes", "TAU_BUS_MAX_BYTES"),
    ("max_msgs", "TAU_BUS_MAX_MSGS"),
)

_BROKER_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("url", "TAU_BROKER_URL"),
    ("bearer_token", "TAU_BROKER_BEARER_TOKEN"),
    ("review_bearer_token", "TAU_BROKER_REVIEW_BEARER_TOKEN"),
)
_REX_ENV_KEYS: tuple[tuple[str, str], ...] = (("block", "REX_BLOCK"),)
_PR_ENV_KEYS: tuple[tuple[str, str], ...] = (
    ("wip_cap", "TAU_PR_WIP_CAP"),
    ("authority_mode", "TAU_PR_AUTHORITY_MODE"),
    ("body_profile", "TAU_PR_BODY_PROFILE"),
    ("integrator_principal", "TAU_PR_INTEGRATOR_PRINCIPAL"),
    ("review_principal", "TAU_PR_REVIEW_PRINCIPAL"),
    ("principal_map", "TAU_PR_PRINCIPAL_MAP"),
)
_DECK_ENV_KEYS: tuple[tuple[str, str], ...] = (("file", "TAU_DECK_FILE"),)

MANAGED_ENV_KEYS: tuple[str, ...] = (
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "CHATGPT_EXPORT_OUT",
    *(env_key for _, env_key in _CI_ENV_KEYS),
    *(env_key for _, env_key in _BUS_ENV_KEYS),
    *(env_key for _, env_key in _BROKER_ENV_KEYS),
    *(env_key for _, env_key in _REX_ENV_KEYS),
    *(env_key for _, env_key in _PR_ENV_KEYS),
    *(env_key for _, env_key in _DECK_ENV_KEYS),
)


def _default_config_file() -> Path:
    xdg_cfg = get_env("XDG_CONFIG_HOME")
    base = Path(xdg_cfg).expanduser() if xdg_cfg else Path.home() / ".config"
    return base / "tau" / "config.toml"


def _default_local_config_file() -> Path:
    return _default_config_file().with_name("local.toml")


def _resolve_local_config_file(config_file: Path | None) -> Path:
    if config_file is not None:
        return config_file.with_name("local.toml")
    return _default_local_config_file()


def _load_toml_layer(config_file: Path) -> ConfigMap:
    """Load optional TOML config file; skip if absent, fail loud if malformed."""
    if not config_file.is_file():
        return {}
    return cast(ConfigMap, tomllib.loads(config_file.read_text(encoding="utf-8")))


def _collect_env_section(keys: tuple[tuple[str, str], ...]) -> dict[str, str]:
    found: dict[str, str] = {}
    for field, key in keys:
        val = get_env(key)
        if val is not None and (val.strip() != "" or field not in found):
            found[field] = val
    return found


def _env_layer() -> ConfigMap:
    """Map known process environment variables into the semantic hierarchical config tree."""
    layer: dict[str, object] = {}

    chatgpt_out = get_env("CHATGPT_EXPORT_OUT")
    if chatgpt_out:
        layer["chatgpt"] = {"out_dir": chatgpt_out}

    xdg_data_home = get_env("XDG_DATA_HOME")
    if xdg_data_home:
        layer["paths"] = {"data_dir": xdg_data_home}

    ci_run: dict[str, object] = {}
    for field, env_key in _CI_ENV_KEYS:
        val = get_env(env_key)
        if val is not None:
            ci_run[field] = val
    if ci_run:
        layer["ci"] = {"run": ci_run}

    for section, keys in (
        ("bus", _BUS_ENV_KEYS),
        ("broker", _BROKER_ENV_KEYS),
        ("rex", _REX_ENV_KEYS),
        ("pr", _PR_ENV_KEYS),
        ("deck", _DECK_ENV_KEYS),
    ):
        found = _collect_env_section(keys)
        if found:
            layer[section] = found

    return layer


def _derive_profile_dir(store: ConfigStore) -> Path:
    data_dir = Path(str(store.get("paths.data_dir"))).expanduser()
    return data_dir / "chatgpt-export" / "chrome-profile"


def _derive_bus_store_dir(store: ConfigStore) -> Path:
    return Path(str(store.get("paths.data_dir"))).expanduser() / "tau" / "bus"


def _derive_ci_tier(store: ConfigStore) -> str:
    return "main" if str(store.get("ci.run.event_name")) == "push" else "pr"


def _derive_config_file(_store: ConfigStore) -> Path:
    return _default_config_file()


def _derive_local_config_file(store: ConfigStore) -> Path:
    return Path(str(store.get("paths.config_file"))).expanduser().with_name("local.toml")


class _LazyTomlLayer:
    """Defer TOML file disk IO until first read and cache thereafter until reload."""

    def __init__(
        self,
        config_file: Path | None = None,
        *,
        resolve_default: Callable[[], Path],
    ) -> None:
        self._config_file = config_file
        self._resolve_default = resolve_default
        self._cached: ConfigMap | None = None

    def __call__(self) -> ConfigMap:
        if self._cached is None:
            toml_path = (
                self._config_file if self._config_file is not None else self._resolve_default()
            )
            self._cached = _load_toml_layer(toml_path)
        return self._cached


def _default_layer(config_file: Path | None = None) -> ConfigMap:
    return {
        "paths": {
            "data_dir": Path.home() / ".local" / "share",
            "config_file": config_file if config_file is not None else _derive_config_file,
            "local_config_file": _derive_local_config_file,
        },
        "chatgpt": {
            "out_dir": Path.home() / "Documents" / "ChatGPT Exports",
            "profile_dir": _derive_profile_dir,
        },
        "ci": {
            "run": {
                "tier": _derive_ci_tier,
            },
        },
        "bus": {
            "url": "nats://127.0.0.1:4222",
            "user": "",
            "password": "",
            "domain": "",
            "hub_domain": "hub",
            "hub_url": "nats-leaf://127.0.0.1:7422",
            "hub_leaf_listen": "127.0.0.1:7422",
            "store_dir": _derive_bus_store_dir,
            "max_bytes": 64 * 1024 * 1024,
            "max_msgs": 100_000,
        },
        "broker": {"url": "", "bearer_token": "", "review_bearer_token": ""},
        "rex": {"block": ""},
        "pr": {
            "wip_cap": 4,
            "authority_mode": "three_principal",
            "body_profile": "software_pr",
            "integrator_principal": "principal.integrator_app",
            "review_principal": "principal.review_app",
            "principal_map": "",
        },
        "deck": {"file": ""},
    }


def _build_layers(
    *overrides: ConfigMap,
    config_file: Path | None = None,
    lazy_file: bool = False,
) -> tuple[ConfigLayer, ...]:
    local_path = config_file.with_name("local.toml") if config_file is not None else None
    file_layers: list[ConfigLayer] = []
    if lazy_file:
        if config_file is None or local_path != config_file:
            file_layers.append(
                _LazyTomlLayer(local_path, resolve_default=_default_local_config_file)
            )
        file_layers.append(_LazyTomlLayer(config_file, resolve_default=_default_config_file))
    else:
        if config_file is None or local_path != config_file:
            file_layers.append(_load_toml_layer(_resolve_local_config_file(config_file)))
        toml_path = config_file if config_file is not None else _default_config_file()
        file_layers.append(_load_toml_layer(toml_path))
    return (
        *overrides,
        _env_layer,
        *file_layers,
        _default_layer(config_file=config_file),
    )


def load_config(*overrides: ConfigMap, config_file: Path | None = None) -> TauConfig:
    """Assemble a TauConfig: overrides > env > local.toml > config.toml > defaults."""
    return TauConfig(ConfigStore(*_build_layers(*overrides, config_file=config_file)))


GUARANTEES: dict[str, str] = {}
"""Config keys tau guarantees, each with its reason: no overlay may set them. None yet."""


def default_keys() -> frozenset[str]:
    """Every dotted key tau defines, the registry an overlay's contribution is checked against."""

    def walk(table: ConfigMap, prefix: str) -> set[str]:
        keys: set[str] = set()
        for key, value in table.items():
            if isinstance(value, Mapping):
                keys |= walk(cast(ConfigMap, value), f"{prefix}{key}.")
            else:
                keys.add(f"{prefix}{key}")
        return keys

    return frozenset(walk(_default_layer(), ""))


def subprocess_env(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build a child-process env dict from parent env plus explicit overrides."""
    base = snapshot()
    if overrides:
        base.update(overrides)
    return base


_SHARED_STORE = ConfigStore(*_build_layers(lazy_file=True))
config: TauConfig = TauConfig(_SHARED_STORE)


def reload_config(*, config_file: Path | None = None) -> None:
    """Reload backing layers of the shared contextual config and notify subscribers."""
    _SHARED_STORE.replace_layers(*_build_layers(config_file=config_file))


def codex_home() -> Path:
    configured = get_env("CODEX_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".codex"


def journal_url() -> str | None:
    """Return the base URL for the durable journal from `TAU_JOURNAL_URL`."""
    return (get_env("TAU_JOURNAL_URL") or "").strip() or None


def journal_token() -> str | None:
    """Return the bearer token for the durable journal from `TAU_JOURNAL_TOKEN`."""
    return (get_env("TAU_JOURNAL_TOKEN") or "").strip() or None


def gh_repo() -> str | None:
    """Return the ambient GitHub repository slug from `GH_REPO`, if set."""
    return (get_env("GH_REPO") or "").strip() or None
