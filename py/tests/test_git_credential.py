"""Unit tests for `tau.domain.git_credential`, `tau.app.git.credential`, and HTTP broker."""

from __future__ import annotations

import pytest

from tau.adapters.broker_http import BrokerHttpError, HttpCredentialBroker
from tau.app.git.credential import erase, get, store
from tau.contracts.broker import MintedGitCredential
from tau.domain.git_credential import (
    GitCredentialError,
    GitCredentialRequest,
    format_git_credential,
    parse_git_credential_request,
)


class _FakeBroker:
    def __init__(self, minted: MintedGitCredential) -> None:
        self.minted = minted
        self.calls: list[tuple[str, str]] = []

    def mint_git_credential(self, *, principal: str, repo: str) -> MintedGitCredential:
        self.calls.append((principal, repo))
        return self.minted


def test_parse_valid_github_https_request() -> None:
    raw = "protocol=https\nhost=github.com\npath=example/repo.git\n\n"
    req = parse_git_credential_request(raw)
    assert req == GitCredentialRequest(protocol="https", host="github.com", repo="example/repo")


def test_parse_valid_github_https_request_without_dot_git() -> None:
    raw = "protocol=https\nhost=github.com\npath=/example/repo/\n"
    req = parse_git_credential_request(raw)
    assert req.repo == "example/repo"


@pytest.mark.parametrize(
    "raw",
    [
        "protocol=http\nhost=github.com\npath=example/repo.git\n",
        "protocol=ssh\nhost=github.com\npath=example/repo.git\n",
        "protocol=https\nhost=evil.example\npath=example/repo.git\n",
        "protocol=https\nhost=github.com.evil.example\npath=example/repo.git\n",
        "protocol=https\nhost=github.com\npath=../secret/repo\n",
        "protocol=https\nhost=github.com\npath=example/repo/extra\n",
        "protocol=https\nhost=github.com\npath=onlyowner\n",
        "protocol=https\nhost=github.com\npath=example/repo\nprotocol=https\n",
        "malformed-line\n",
        "protocol=https\nhost=github.com\npath=example/re\x00po\n",
    ],
)
def test_parse_rejects_hostile_or_non_github_requests(raw: str) -> None:
    with pytest.raises(GitCredentialError):
        parse_git_credential_request(raw)


def test_format_git_credential_rejects_control_chars_and_empty() -> None:
    assert format_git_credential("x-access-token", "test-token-abc") == (
        "username=x-access-token\npassword=test-token-abc\n"
    )
    with pytest.raises(GitCredentialError):
        format_git_credential("", "test-token-abc")
    with pytest.raises(GitCredentialError):
        format_git_credential("x-access-token", "test-token-abc\nhost=evil.example")
    with pytest.raises(GitCredentialError):
        format_git_credential("user\r\n", "test-token-abc")


def test_app_get_store_erase_credential() -> None:
    broker = _FakeBroker(
        MintedGitCredential(
            username="x-access-token",
            password="test-ephemeral-token",  # noqa: S106
            expires_at="2026-12-20T18:00:00Z",
        )
    )
    out = get(
        "protocol=https\nhost=github.com\npath=example/repo.git\n\n",
        broker=broker,
        principal="principal.integrator_app",
    )
    assert out == "username=x-access-token\npassword=test-ephemeral-token\n"
    assert broker.calls == [("principal.integrator_app", "example/repo")]
    store()
    erase()


def test_http_broker_fails_closed_when_unconfigured() -> None:
    with pytest.raises(BrokerHttpError, match="URL"):
        HttpCredentialBroker(base_url=None, bearer_token="tok").mint_git_credential(  # noqa: S106
            principal="principal.integrator_app", repo="example/repo"
        )
    with pytest.raises(BrokerHttpError, match="token"):
        HttpCredentialBroker(
            base_url="http://127.0.0.1:4000", bearer_token=None
        ).mint_git_credential(principal="principal.integrator_app", repo="example/repo")
