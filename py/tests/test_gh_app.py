from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tau.adapters.config import reload_config
from tau.adapters.gh_app import app_token


def _token_argv(tmp_path: Path, command: str) -> list[list[str]]:
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(f"[pr]\nreview_token_command = {command!r}\n", encoding="utf-8")
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="tok\n", stderr="")

    reload_config(config_file=toml_file)
    try:
        app_token(run)
    finally:
        reload_config()
    return calls


@pytest.mark.parametrize(
    ("command", "argv"),
    [
        ("./mint-token", ["./mint-token"]),
        ("mint --url https://example.com/token", ["mint", "--url", "https://example.com/token"]),
        ("ssh host ~/bin/token", ["ssh", "host", "~/bin/token"]),
    ],
)
def test_the_token_command_runs_its_arguments_verbatim(
    tmp_path: Path, command: str, argv: list[str]
) -> None:
    assert _token_argv(tmp_path, command) == [argv]


def test_a_home_relative_program_expands_to_the_local_home(tmp_path: Path) -> None:
    assert _token_argv(tmp_path, "~/bin/token --app review") == [
        [str(Path.home() / "bin/token"), "--app", "review"]
    ]


def test_a_whitespace_only_command_runs_nothing(tmp_path: Path) -> None:
    assert _token_argv(tmp_path, "   ") == []


def test_review_token_uses_review_bearer_token_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[tuple[str, str, str, str]] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            self._base_url = base_url
            self._bearer_token = bearer_token

        def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential:
            seen.append((self._base_url, self._bearer_token, principal, repo))
            return MintedGitCredential("x-access-token", "ghs_review_tok", "2026-12-24T18:00:00Z")

    monkeypatch.setattr(gh_app, "HttpCredentialBroker", _FakeBroker)

    with config.scope(
        {
            "broker": {
                "url": "http://127.0.0.1:4080",
                "bearer_token": "integrator-bearer",
                "review_bearer_token": "review-bearer",
            }
        }
    ):
        assert gh_app.review_token("e0da/tau") == "ghs_review_tok"

    assert seen == [("http://127.0.0.1:4080", "review-bearer", "principal.review_app", "e0da/tau")]


def test_review_token_falls_back_to_broker_bearer_token_when_review_token_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[tuple[str, str, str, str]] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            self._base_url = base_url
            self._bearer_token = bearer_token

        def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential:
            seen.append((self._base_url, self._bearer_token, principal, repo))
            return MintedGitCredential("x-access-token", "ghs_fallback_tok", "2026-12-24T18:00:00Z")

    monkeypatch.setattr(gh_app, "HttpCredentialBroker", _FakeBroker)

    for blank_val in ("", "   "):
        seen.clear()
        with config.scope(
            {
                "broker": {
                    "url": "http://127.0.0.1:4080",
                    "bearer_token": "integrator-bearer",
                    "review_bearer_token": blank_val,
                }
            }
        ):
            assert gh_app.review_token("e0da/tau") == "ghs_fallback_tok"

        assert seen == [
            ("http://127.0.0.1:4080", "integrator-bearer", "principal.review_app", "e0da/tau")
        ]


def test_broker_review_token_env_var_maps_to_config_key() -> None:
    from tau.adapters import env
    from tau.adapters.config import load_config

    assert load_config().get("broker.review_bearer_token") == ""
    with env.scope({"TAU_BROKER_REVIEW_TOKEN": "env-review-secret"}):
        assert load_config().get("broker.review_bearer_token") == "env-review-secret"


def test_broker_token_prefers_explicit_bearer_token_over_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[str] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            _ = base_url
            seen.append(bearer_token)

        def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential:
            _ = (principal, repo)
            return MintedGitCredential("x-access-token", "ghs_tok", "2026-12-24T18:00:00Z")

    monkeypatch.setattr(gh_app, "HttpCredentialBroker", _FakeBroker)

    with config.scope(
        {
            "broker": {
                "url": "http://127.0.0.1:4080",
                "bearer_token": "default-bearer",
            }
        }
    ):
        explicit = "explicit-bearer"
        assert (
            gh_app.broker_token("principal.review_app", "e0da/tau", bearer_token=explicit)
            == "ghs_tok"
        )
        assert gh_app.broker_token("principal.integrator_app", "e0da/tau") == "ghs_tok"

    assert seen == ["explicit-bearer", "default-bearer"]
