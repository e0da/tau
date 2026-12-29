from __future__ import annotations

import pytest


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
