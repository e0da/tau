from __future__ import annotations

import pytest


def test_review_token_uses_review_bearer_token_when_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[tuple[str, str, str, str, str]] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            self._base_url = base_url
            self._bearer_token = bearer_token

        def mint_git_credential(
            self, *, principal: str, repo: str, capability: str
        ) -> MintedGitCredential:
            seen.append((self._base_url, self._bearer_token, principal, repo, capability))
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

    assert seen == [
        (
            "http://127.0.0.1:4080",
            "review-bearer",
            "principal.review_app",
            "e0da/tau",
            "post_review_check",
        )
    ]


def test_review_token_refuses_blank_review_bearer_token_without_falling_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.broker_http import BrokerHttpError
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[tuple[str, str, str, str, str]] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            self._base_url = base_url
            self._bearer_token = bearer_token

        def mint_git_credential(
            self, *, principal: str, repo: str, capability: str
        ) -> MintedGitCredential:
            seen.append((self._base_url, self._bearer_token, principal, repo, capability))
            return MintedGitCredential("x-access-token", "ghs_fallback_tok", "2026-12-24T18:00:00Z")

    monkeypatch.setattr(gh_app, "HttpCredentialBroker", _FakeBroker)

    for blank_val in ("", "   "):
        seen.clear()
        with (
            config.scope(
                {
                    "broker": {
                        "url": "http://127.0.0.1:4080",
                        "bearer_token": "integrator-bearer",
                        "review_bearer_token": blank_val,
                    }
                }
            ),
            pytest.raises(BrokerHttpError, match="review broker bearer token"),
        ):
            gh_app.review_token("e0da/tau")

        assert seen == []


def test_review_token_ignores_journal_env_and_rejects_blank_principal_or_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import env, gh_app
    from tau.adapters.broker_http import BrokerHttpError
    from tau.adapters.config import config, load_config

    with (
        env.scope(
            {
                "TAU_BROKER_URL": "",
                "TAU_JOURNAL_URL": "http://127.0.0.1:4099",
                "TAU_JOURNAL_TOKEN": "journal-secret",
                "TAU_BROKER_REVIEW_BEARER_TOKEN": "review-secret",
            }
        ),
        monkeypatch.context() as mp,
    ):
        mp.setattr(gh_app, "config", load_config())
        assert gh_app.review_token("e0da/tau") is None

    with (
        config.scope(
            {
                "broker": {
                    "url": "http://127.0.0.1:4080",
                    "review_bearer_token": "review-secret",
                },
                "pr": {"review_principal": "   "},
            }
        ),
        pytest.raises(ValueError, match=r"pr\.review_principal"),
    ):
        gh_app.review_token("e0da/tau")

    with (
        config.scope(
            {
                "broker": {
                    "url": "http://127.0.0.1:4080",
                    "review_bearer_token": "review-secret",
                }
            }
        ),
        pytest.raises(BrokerHttpError, match="repository slug is missing"),
    ):
        gh_app.review_token("")


def test_broker_review_token_env_var_maps_to_config_key() -> None:
    from tau.adapters import env
    from tau.adapters.config import load_config

    assert load_config().get("broker.review_bearer_token") == ""
    with env.scope({"TAU_BROKER_REVIEW_BEARER_TOKEN": "env-review-secret"}):
        assert load_config().get("broker.review_bearer_token") == "env-review-secret"
    with env.scope(
        {
            "TAU_BROKER_TOKEN": "legacy-tok",
            "TAU_BROKER_REVIEW_TOKEN": "legacy-review-tok",
            "TAU_BROKER_BEARER_TOKEN": None,
            "TAU_BROKER_REVIEW_BEARER_TOKEN": None,
        }
    ):
        cfg = load_config()
        assert cfg.get("broker.bearer_token") == ""
        assert cfg.get("broker.review_bearer_token") == ""


def test_broker_token_prefers_explicit_bearer_token_and_never_falls_back_on_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import gh_app
    from tau.adapters.config import config
    from tau.contracts.broker import MintedGitCredential

    seen: list[tuple[str, str]] = []

    class _FakeBroker:
        def __init__(self, *, base_url: str, bearer_token: str) -> None:
            _ = base_url
            self._bearer_token = bearer_token

        def mint_git_credential(
            self, *, principal: str, repo: str, capability: str
        ) -> MintedGitCredential:
            _ = (principal, repo)
            seen.append((self._bearer_token, capability))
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
            gh_app.broker_token(
                "principal.review_app",
                "e0da/tau",
                capability="post_review_check",
                bearer_token=explicit,
            )
            == "ghs_tok"
        )
        assert (
            gh_app.broker_token(
                "principal.integrator_app",
                "e0da/tau",
                capability="push_branch",
            )
            == "ghs_tok"
        )
        assert (
            gh_app.broker_token(
                "principal.review_app",
                "e0da/tau",
                capability="post_review_check",
                bearer_token="",
            )
            == "ghs_tok"
        )

    assert seen == [
        ("explicit-bearer", "post_review_check"),
        ("default-bearer", "push_branch"),
        ("", "post_review_check"),
    ]
