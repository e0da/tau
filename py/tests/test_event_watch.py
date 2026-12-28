"""Unit and CLI tests for event-driven SSE watch reactors (`tau pr watch`, `tau rollout watch`)."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from tau import composition
from tau.adapters import env as env_adapter
from tau.app.pr import watch as pr_watch
from tau.app.rollout import watch as rollout_watch
from tau.composition import actions
from tau.contracts.journal import GithubWakeEvent, JournalError
from tau.contracts.rollout import ReleaseArtifact, RolloutError, TargetRolloutState
from tau.contracts.system_model import (
    ExtractedFact,
    RolloutPolicySpec,
    RolloutTargetSpec,
    SystemModel,
)
from tau.domain.event_watch import (
    PR_WATCH_EVENT_TYPES,
    ROLLOUT_WATCH_EVENT_TYPES,
    WATCH_TIMEOUT_EXIT,
    extract_pr_number,
    extract_release_tag,
    format_watch_event_line,
    format_watch_event_payload,
    matches_watch_filter,
    normalize_watch_wakes,
    validate_watch_args,
)
from tau.domain.release_rollout import build_release_artifact
from tau.entrypoints.cli import build_parser, main


def _make_event(  # noqa: PLR0913
    *,
    seq: int = 10,
    wake: str = "check_ready",
    event_type: str = "pull_request_review",
    repo: str = "example/repo",
    external_id: str = "pr:example/repo#42",
    body: Any = None,
    record_override: dict[str, Any] | None = None,
) -> GithubWakeEvent:
    record: dict[str, Any] = (
        record_override
        if record_override is not None
        else {
            "schema_version": "1.0.0",
            "journal_seq": seq,
            "subject": {
                "visibility": "public",
                "repo": repo,
                "kind": "github_event",
                "external_id": external_id,
            },
            "payload": {
                "event_type": event_type,
                "body": {} if body is None else body,
            },
        }
    )
    return GithubWakeEvent(
        seq=seq,
        wake=wake,
        event_type=event_type,
        repo=repo,
        external_id=external_id,
        record=record,
    )


# ---------------------------------------------------------------------------
# Pure domain tests (100% branch coverage on tau.domain.event_watch)
# ---------------------------------------------------------------------------


def test_extract_pr_number_from_external_id_and_body_variants() -> None:
    assert extract_pr_number(_make_event(external_id="pr:example/repo#123")) == 123
    assert extract_pr_number(_make_event(external_id="pr:example/repo#0", body={"number": 7})) == 7
    assert (
        extract_pr_number(
            _make_event(
                external_id="other:id", body={"number": True, "pull_request": {"number": 8}}
            )
        )
        == 8
    )
    assert (
        extract_pr_number(
            _make_event(
                external_id="other:id",
                body={
                    "pull_request": {"number": 0},
                    "check_suite": {"pull_requests": [{"number": 9}]},
                },
            )
        )
        == 9
    )


@pytest.mark.parametrize(
    "event",
    [
        _make_event(external_id="other:id", record_override={}),
        _make_event(external_id="other:id", record_override={"payload": "not-a-dict"}),
        _make_event(external_id="other:id", record_override={"payload": {"body": "not-a-dict"}}),
        _make_event(external_id="other:id", body={"number": -3}),
        _make_event(external_id="other:id", body={"pull_request": "not-a-dict"}),
        _make_event(external_id="other:id", body={"check_suite": "not-a-dict"}),
        _make_event(external_id="other:id", body={"check_suite": {"pull_requests": "not-a-list"}}),
        _make_event(external_id="other:id", body={"check_suite": {"pull_requests": []}}),
        _make_event(
            external_id="other:id",
            body={"check_suite": {"pull_requests": [{"number": 1}, {"number": 2}]}},
        ),
        _make_event(external_id="other:id", body={"check_suite": {"pull_requests": ["bad"]}}),
        _make_event(
            external_id="other:id",
            body={"check_suite": {"pull_requests": [{"number": "not-int"}]}},
        ),
    ],
)
def test_extract_pr_number_returns_none_for_non_pr_or_malformed_events(
    event: GithubWakeEvent,
) -> None:
    assert extract_pr_number(event) is None


def test_extract_release_tag_from_external_id_and_body_variants() -> None:
    assert (
        extract_release_tag(
            _make_event(
                event_type="release",
                wake="reconcile_release_rollout",
                external_id="release:example/repo:v1.2.3",
            )
        )
        == "v1.2.3"
    )
    assert (
        extract_release_tag(
            _make_event(
                event_type="release",
                wake="reconcile_release_rollout",
                external_id="release:example/repo:   ",
                body={"release": {"tag_name": " v2.0.0 "}},
            )
        )
        == "v2.0.0"
    )
    assert (
        extract_release_tag(
            _make_event(
                event_type="release",
                wake="reconcile_release_rollout",
                external_id="other:id",
                body={"release": {"tag_name": "v3.1.4"}},
            )
        )
        == "v3.1.4"
    )


@pytest.mark.parametrize(
    "event",
    [
        _make_event(external_id="pr:example/repo#1", record_override={}),
        _make_event(external_id="pr:example/repo#1", body={}),
        _make_event(external_id="pr:example/repo#1", body={"release": "not-a-dict"}),
        _make_event(external_id="pr:example/repo#1", body={"release": {"tag_name": "   "}}),
        _make_event(external_id="pr:example/repo#1", body={"release": {"tag_name": 123}}),
    ],
)
def test_extract_release_tag_returns_none_when_absent(event: GithubWakeEvent) -> None:
    assert extract_release_tag(event) is None


def test_matches_watch_filter_wakes_and_pr_number() -> None:
    ev = _make_event(wake="check_ready", external_id="pr:example/repo#55")
    assert matches_watch_filter(ev) is True
    assert matches_watch_filter(ev, wakes=frozenset({"check_ready"})) is True
    assert matches_watch_filter(ev, wakes=frozenset({"wake_fixup"})) is False
    assert matches_watch_filter(ev, pr_number=55) is True
    assert matches_watch_filter(ev, pr_number=99) is False
    assert matches_watch_filter(ev, wakes=frozenset({"check_ready"}), pr_number=55) is True


def test_format_watch_event_payload_and_line() -> None:
    pr_ev = _make_event(seq=5, wake="check_ready", external_id="pr:example/repo#77")
    payload = format_watch_event_payload(pr_ev, reaction={"pr_number": 77, "rc": 0})
    assert payload == {
        "seq": 5,
        "wake": "check_ready",
        "event_type": "pull_request_review",
        "repo": "example/repo",
        "external_id": "pr:example/repo#77",
        "pr_number": 77,
        "reaction": {"pr_number": 77, "rc": 0},
    }
    line = format_watch_event_line(pr_ev, reaction={"pr_number": 77, "rc": 0})
    assert "seq=5" in line and "reaction=(pr_number=77,rc=0)" in line

    rel_ev = _make_event(
        seq=6,
        wake="reconcile_release_rollout",
        event_type="release",
        external_id="release:example/repo:v1.0.0",
    )
    rel_payload = format_watch_event_payload(rel_ev)
    assert rel_payload["release_tag"] == "v1.0.0"
    assert "pr_number" not in rel_payload
    assert "reaction" not in rel_payload
    assert "reaction=" not in format_watch_event_line(rel_ev)

    wf_ev = _make_event(
        seq=7,
        wake="workflow_completed",
        event_type="workflow_run",
        external_id="workflow_run:example/repo#900",
    )
    wf_payload = format_watch_event_payload(wf_ev)
    assert "pr_number" not in wf_payload
    assert "release_tag" not in wf_payload


# ---------------------------------------------------------------------------
# App use-case tests (`pr_watch` & `rollout_watch`)
# ---------------------------------------------------------------------------


def _fake_stream(events: Sequence[GithubWakeEvent]) -> Any:
    captured: list[dict[str, object]] = []

    def _stream(
        *,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        captured.append(
            {
                "repo": repo,
                "events": tuple(events) if events is not None else None,
                "since_seq": since_seq,
                "timeout_ms": timeout_ms,
                "max_events": max_events,
            }
        )
        return iter(ev_list)

    ev_list = list(events)
    _stream.calls = captured  # type: ignore[attr-defined]
    return _stream


def test_pr_watch_once_emits_typed_json_and_exits_zero(
    capsys: pytest.CaptureFixture[str],
) -> None:
    stream = _fake_stream(
        [
            _make_event(seq=11, wake="check_ready", external_id="pr:example/repo#12"),
            _make_event(seq=12, wake="check_ready", external_id="pr:example/repo#13"),
        ]
    )
    rc = pr_watch(
        repo="example/repo",
        since_seq=10,
        timeout_ms=5_000,
        once=True,
        as_json=True,
        stream_fn=stream,
    )
    assert rc == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["seq"] == 11
    assert parsed["pr_number"] == 12
    assert stream.calls[0]["events"] == PR_WATCH_EVENT_TYPES
    assert stream.calls[0]["max_events"] == 1


def test_pr_watch_empty_stream_returns_not_yet_timeout() -> None:
    rc = pr_watch(repo="example/repo", once=True, stream_fn=_fake_stream([]))
    assert rc == WATCH_TIMEOUT_EXIT


def test_pr_watch_journal_error_returns_one(capsys: pytest.CaptureFixture[str]) -> None:
    def _boom(**_kwargs: object) -> Iterator[GithubWakeEvent]:
        raise JournalError(401, "unauthorized", "bad token")

    rc = pr_watch(repo="example/repo", stream_fn=_boom)
    assert rc == 1
    assert "unauthorized" in capsys.readouterr().err


def test_pr_watch_post_check_invokes_callback_for_matching_pr_and_skips_others(
    capsys: pytest.CaptureFixture[str],
) -> None:
    checked: list[int] = []
    stream = _fake_stream(
        [
            _make_event(seq=20, wake="check_ready", external_id="pr:example/repo#99"),
            _make_event(seq=21, wake="wake_fixup", external_id="pr:example/repo#42"),
            _make_event(seq=22, wake="check_ready", external_id="pr:example/repo#42"),
        ]
    )
    rc = pr_watch(
        repo="example/repo",
        pr_number=42,
        post_check=True,
        as_json=True,
        stream_fn=stream,
        check_fn=lambda pr_num: checked.append(pr_num) or 0,
    )
    assert rc == 0
    assert checked == [42]
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [line["seq"] for line in lines] == [21, 22]
    assert "reaction" not in lines[0]
    assert lines[1]["reaction"] == {"pr_number": 42, "rc": 0}


def test_pr_watch_post_check_nonzero_rc_fails_watch(capsys: pytest.CaptureFixture[str]) -> None:
    stream = _fake_stream(
        [_make_event(seq=30, wake="check_ready", external_id="pr:example/repo#7")]
    )
    rc = pr_watch(
        repo="example/repo",
        post_check=True,
        once=True,
        as_json=True,
        stream_fn=stream,
        check_fn=lambda _pr: 2,
    )
    assert rc == 1
    parsed = json.loads(capsys.readouterr().out.strip())
    assert parsed["reaction"] == {"pr_number": 7, "rc": 2}


def test_rollout_watch_plan_invokes_callback_on_reconcile_release_rollout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    planned: list[str] = []
    stream = _fake_stream(
        [
            _make_event(
                seq=40,
                wake="workflow_completed",
                event_type="workflow_run",
                external_id="workflow_run:example/repo#500",
            ),
            _make_event(
                seq=41,
                wake="reconcile_release_rollout",
                event_type="release",
                external_id="release:example/repo:v1.4.0",
            ),
        ]
    )
    rc = rollout_watch(
        repo="example/repo",
        plan=True,
        as_json=True,
        stream_fn=stream,
        plan_fn=lambda tag: planned.append(tag) or 0,
    )
    assert rc == 0
    assert planned == ["v1.4.0"]
    assert stream.calls[0]["events"] == ROLLOUT_WATCH_EVENT_TYPES
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert len(lines) == 2
    assert "reaction" not in lines[0]
    assert lines[1]["reaction"] == {"version": "v1.4.0", "rc": 0}


def test_rollout_watch_timeout_and_error_paths(capsys: pytest.CaptureFixture[str]) -> None:
    assert rollout_watch(repo="example/repo", stream_fn=_fake_stream([])) == WATCH_TIMEOUT_EXIT
    assert rollout_watch(repo="example/repo", timeout_ms=0, stream_fn=_fake_stream([])) == 1
    assert "timeout_ms" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# CLI parser, credential fail-closed, and wiring tests
# ---------------------------------------------------------------------------


def test_cli_parsers_for_pr_watch_and_rollout_watch() -> None:
    parser = build_parser()

    pr_args = parser.parse_args(
        [
            "pr",
            "watch",
            "--repo",
            "example/repo",
            "--pr",
            "42",
            "--wake",
            "check_ready",
            "--wake",
            "wake_fixup",
            "--since-seq",
            "100",
            "--timeout-ms",
            "15000",
            "--max-events",
            "5",
            "--post-check",
            "--policy",
            "review_policy.custom",
            "--json",
        ]
    )
    assert pr_args.command == "pr"
    assert pr_args.pr_action == "watch"
    assert pr_args.repo == "example/repo"
    assert pr_args.pr_number == 42
    assert pr_args.wakes == ["check_ready", "wake_fixup"]
    assert pr_args.since_seq == 100
    assert pr_args.timeout_ms == 15000
    assert pr_args.max_events == 5
    assert pr_args.once is False
    assert pr_args.post_check is True
    assert pr_args.policy == "review_policy.custom"
    assert pr_args.as_json is True

    pr_once = parser.parse_args(["pr", "watch", "--repo", "example/repo", "--once"])
    assert pr_once.once is True
    assert pr_once.max_events is None

    ro_args = parser.parse_args(
        [
            "rollout",
            "watch",
            "--repo",
            "example/repo",
            "--policy",
            "rollout_policy.default_managed",
            "--wake",
            "reconcile_release_rollout",
            "--since-seq",
            "50",
            "--timeout-ms",
            "10000",
            "--max-events",
            "2",
            "--plan",
            "--json",
        ]
    )
    assert ro_args.command == "rollout"
    assert ro_args.rollout_cmd == "watch"
    assert ro_args.repo == "example/repo"
    assert ro_args.policy == "rollout_policy.default_managed"
    assert ro_args.wakes == ["reconcile_release_rollout"]
    assert ro_args.since_seq == 50
    assert ro_args.timeout_ms == 10000
    assert ro_args.max_events == 2
    assert ro_args.once is False
    assert ro_args.plan is True
    assert ro_args.as_json is True

    ro_once = parser.parse_args(["rollout", "watch", "--repo", "example/repo", "--once"])
    assert ro_once.once is True
    assert ro_once.max_events is None


def test_cli_watch_once_and_max_events_are_mutually_exclusive() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as pr_exc:
        parser.parse_args(["pr", "watch", "--repo", "example/repo", "--once", "--max-events", "2"])
    assert pr_exc.value.code == 2

    with pytest.raises(SystemExit) as ro_exc:
        parser.parse_args(
            ["rollout", "watch", "--repo", "example/repo", "--once", "--max-events", "2"]
        )
    assert ro_exc.value.code == 2


def test_cli_missing_repo_fails_closed() -> None:
    parser = build_parser()
    with pytest.raises(SystemExit) as pr_exc:
        parser.parse_args(["pr", "watch"])
    assert pr_exc.value.code == 2

    with pytest.raises(SystemExit) as ro_exc:
        parser.parse_args(["rollout", "watch"])
    assert ro_exc.value.code == 2


def test_cli_invalid_timeout_ms_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(composition, "github_event_stream", lambda: _fake_stream([]))

    with pytest.raises(SystemExit) as pr_exc:
        main(["pr", "watch", "--repo", "example/repo", "--timeout-ms", "0"])
    assert pr_exc.value.code == 1
    assert "timeout_ms" in capsys.readouterr().err

    with pytest.raises(SystemExit) as ro_exc:
        main(["rollout", "watch", "--repo", "example/repo", "--timeout-ms", "999999"])
    assert ro_exc.value.code == 1
    assert "timeout_ms" in capsys.readouterr().err


def test_cli_missing_broker_token_fails_closed_even_when_journal_token_is_set(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with env_adapter.scope(
        {
            "TAU_JOURNAL_URL": "http://127.0.0.1:4100",
            "TAU_JOURNAL_TOKEN": "plain-journal-token-without-principal",
            "TAU_BROKER_TOKEN": None,
            "TAU_BROKER_BEARER_TOKEN": None,
        }
    ):
        with pytest.raises(SystemExit) as pr_exc:
            main(["pr", "watch", "--repo", "example/repo", "--once"])
        assert pr_exc.value.code == 1
        assert "principal-bound broker token" in capsys.readouterr().err

        with pytest.raises(SystemExit) as ro_exc:
            main(["rollout", "watch", "--repo", "example/repo", "--once"])
        assert ro_exc.value.code == 1
        assert "principal-bound broker token" in capsys.readouterr().err


def test_github_event_stream_resolves_tau_broker_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import journal_events

    seen: list[tuple[str, str, str]] = []

    def _stub_stream(  # noqa: PLR0913
        base_url: str,
        *,
        token: str,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        seen.append((base_url, token, repo))
        return iter([])

    monkeypatch.setattr(journal_events, "stream_github_events", _stub_stream)

    with env_adapter.scope(
        {
            "TAU_JOURNAL_URL": "http://127.0.0.1:4100",
            "TAU_BROKER_BEARER_TOKEN": "principal-bound-secret",
        }
    ):
        stream_fn = composition.github_event_stream()
        assert list(stream_fn(repo="example/repo")) == []
    assert seen == [("http://127.0.0.1:4100", "principal-bound-secret", "example/repo")]


def test_cli_rollout_watch_plan_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    policy_id = "rollout_policy.default_managed"
    target_id = "target.control_plane_journal"

    class _StubModelPort:
        def load_model(self, repo_root: Path | None = None) -> SystemModel:
            return SystemModel(
                rollout_policies={
                    policy_id: RolloutPolicySpec(
                        id=policy_id,
                        description="Test policy",
                        trust_boundary="boundary.primary",
                        targets={
                            target_id: RolloutTargetSpec(
                                id=target_id,
                                description="Stage 1",
                                kind="control_plane",
                                stage=1,
                                channel="stable",
                                artifact_kind="container_image",
                                trust_boundary="boundary.primary",
                                health_probe="http_ready",
                                require_attestation=True,
                            )
                        },
                    )
                }
            )

        def extract_facts(
            self,
            model: SystemModel,
            repo_root: Path | None = None,
        ) -> tuple[ExtractedFact, ...]:
            return ()

    class _StubStore:
        def load_states(self, _policy_id: str) -> dict[str, TargetRolloutState]:
            return {
                target_id: TargetRolloutState(
                    target_id=target_id,
                    current_release="1.0.0",
                    last_known_good="1.0.0",
                    healthy=True,
                )
            }

        def save_state(self, _policy_id: str, _state: TargetRolloutState) -> None:
            return None

    class _StubReleaseSource:
        def fetch_release(
            self,
            _repo: str,
            *,
            version: str | None = None,
            include_prerelease: bool = False,
        ) -> ReleaseArtifact:
            assert version == "v1.1.0"
            return build_release_artifact(
                "1.1.0",
                attested=True,
                digest="sha256:" + "a" * 64,
            )

    stream = _fake_stream(
        [
            _make_event(
                seq=88,
                wake="reconcile_release_rollout",
                event_type="release",
                external_id="release:example/repo:v1.1.0",
            )
        ]
    )
    monkeypatch.setattr(composition, "github_event_stream", lambda: stream)
    monkeypatch.setattr(composition, "system_model", lambda: _StubModelPort())
    monkeypatch.setattr(composition, "rollout_store", lambda: _StubStore())
    monkeypatch.setattr(composition, "release_source", lambda: _StubReleaseSource())

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "rollout",
                "watch",
                "--repo",
                "example/repo",
                "--once",
                "--plan",
                "--json",
            ]
        )
    assert exc.value.code == 0
    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["reaction"] == {"version": "v1.1.0", "rc": 0}
    assert '"action": "advance"' in captured.err


def test_normalize_watch_wakes_and_validate_watch_args_branches() -> None:
    assert normalize_watch_wakes(None) is None
    assert normalize_watch_wakes([]) is None
    assert normalize_watch_wakes([" check_ready ", "wake_fixup"]) == frozenset(
        {"check_ready", "wake_fixup"}
    )
    with pytest.raises(ValueError, match="non-empty"):
        normalize_watch_wakes(["check_ready", "   "])

    assert (
        validate_watch_args(
            repo=" example/repo ",
            pr_number=1,
            since_seq=0,
            timeout_ms=1000,
            max_events=10,
        )
        == "example/repo"
    )
    with pytest.raises(ValueError, match="repo"):
        validate_watch_args(
            repo="  ", pr_number=None, since_seq=None, timeout_ms=1000, max_events=None
        )
    with pytest.raises(ValueError, match="pr_number"):
        validate_watch_args(
            repo="a/b", pr_number=0, since_seq=None, timeout_ms=1000, max_events=None
        )
    with pytest.raises(ValueError, match="since_seq"):
        validate_watch_args(
            repo="a/b", pr_number=None, since_seq=-1, timeout_ms=1000, max_events=None
        )
    with pytest.raises(ValueError, match="timeout_ms"):
        validate_watch_args(
            repo="a/b", pr_number=None, since_seq=None, timeout_ms=0, max_events=None
        )
    with pytest.raises(ValueError, match="max_events"):
        validate_watch_args(
            repo="a/b", pr_number=None, since_seq=None, timeout_ms=1000, max_events=0
        )


def test_watch_filtered_once_does_not_cap_stream_max_events(
    capsys: pytest.CaptureFixture[str],
) -> None:
    pr_stream = _fake_stream(
        [
            _make_event(seq=1, wake="check_ready", external_id="pr:example/repo#99"),
            _make_event(seq=2, wake="check_ready", external_id="pr:example/repo#42"),
        ]
    )
    assert (
        pr_watch(
            repo="example/repo",
            pr_number=42,
            once=True,
            as_json=True,
            stream_fn=pr_stream,
        )
        == 0
    )
    assert pr_stream.calls[0]["max_events"] is None
    pr_lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [line["seq"] for line in pr_lines] == [2]

    wake_stream = _fake_stream(
        [
            _make_event(seq=3, wake="wake_fixup", external_id="pr:example/repo#42"),
            _make_event(seq=4, wake="check_ready", external_id="pr:example/repo#42"),
        ]
    )
    assert (
        pr_watch(
            repo="example/repo",
            wakes=["check_ready"],
            once=True,
            as_json=True,
            stream_fn=wake_stream,
        )
        == 0
    )
    assert wake_stream.calls[0]["max_events"] is None
    wake_lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [line["seq"] for line in wake_lines] == [4]

    ro_stream = _fake_stream(
        [
            _make_event(
                seq=5,
                wake="workflow_completed",
                event_type="workflow_run",
                external_id="workflow_run:example/repo#500",
            ),
            _make_event(
                seq=6,
                wake="reconcile_release_rollout",
                event_type="release",
                external_id="release:example/repo:v2.0.0",
            ),
        ]
    )
    assert (
        rollout_watch(
            repo="example/repo",
            wakes=["reconcile_release_rollout"],
            once=True,
            as_json=True,
            stream_fn=ro_stream,
        )
        == 0
    )
    assert ro_stream.calls[0]["max_events"] is None
    ro_lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [line["seq"] for line in ro_lines] == [6]


def test_cli_pr_watch_post_check_json_preserves_ndjson_stdout(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class _StubReviewPorts:
        checks = object()
        token = object()

    def _stub_pr_check(pr_num: int, **_kwargs: object) -> int:
        print(json.dumps({"pr": pr_num, "status": "ok"}, indent=2))
        return 0

    stream = _fake_stream(
        [_make_event(seq=71, wake="check_ready", external_id="pr:example/repo#42")]
    )
    monkeypatch.setattr(composition, "github_event_stream", lambda: stream)

    def _stub_review_ports(**_kwargs: object) -> _StubReviewPorts:
        return _StubReviewPorts()

    monkeypatch.setattr(composition, "pr_review_ports", _stub_review_ports)
    monkeypatch.setattr(composition, "system_model", lambda: object())
    monkeypatch.setattr(actions, "pr_check", _stub_pr_check)

    with pytest.raises(SystemExit) as exc:
        main(["pr", "watch", "--repo", "example/repo", "--once", "--post-check", "--json"])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["seq"] == 71
    assert lines[0]["reaction"] == {"pr_number": 42, "rc": 0}
    assert '"status": "ok"' in captured.err


def test_cli_rollout_watch_plan_fetch_release_rollout_error_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class _FailingReleaseSource:
        def fetch_release(
            self,
            _repo: str,
            *,
            version: str | None = None,
            include_prerelease: bool = False,
        ) -> ReleaseArtifact:
            raise RolloutError(f"release {version} not found")

    stream = _fake_stream(
        [
            _make_event(
                seq=90,
                wake="reconcile_release_rollout",
                event_type="release",
                external_id="release:example/repo:v1.1.0",
            )
        ]
    )
    monkeypatch.setattr(composition, "github_event_stream", lambda: stream)
    monkeypatch.setattr(composition, "system_model", lambda: object())
    monkeypatch.setattr(composition, "rollout_store", lambda: object())
    monkeypatch.setattr(composition, "release_source", lambda: _FailingReleaseSource())

    with pytest.raises(SystemExit) as exc:
        main(["rollout", "watch", "--repo", "example/repo", "--once", "--plan", "--json"])
    assert exc.value.code == 1
    captured = capsys.readouterr()
    lines = [json.loads(line) for line in captured.out.strip().splitlines()]
    assert len(lines) == 1
    assert lines[0]["reaction"] == {"version": "v1.1.0", "rc": 1}
    assert "error: release v1.1.0 not found" in captured.err


def test_rollout_watch_direct_rollout_error_fails_closed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _boom(_tag: str) -> int:
        raise RolloutError("fetch failed")

    stream = _fake_stream(
        [
            _make_event(
                seq=91,
                wake="reconcile_release_rollout",
                event_type="release",
                external_id="release:example/repo:v1.2.0",
            )
        ]
    )
    rc = rollout_watch(
        repo="example/repo",
        once=True,
        plan=True,
        as_json=True,
        stream_fn=stream,
        plan_fn=_boom,
    )
    assert rc == 1
    assert "error: fetch failed" in capsys.readouterr().err


def test_empty_tau_broker_bearer_token_does_not_overwrite_tau_broker_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tau.adapters import journal_events

    seen: list[tuple[str, str, str]] = []

    def _stub_stream(  # noqa: PLR0913
        base_url: str,
        *,
        token: str,
        repo: str,
        events: Sequence[str] | None = None,
        since_seq: int | None = None,
        timeout_ms: int = 30_000,
        max_events: int | None = None,
    ) -> Iterator[GithubWakeEvent]:
        seen.append((base_url, token, repo))
        return iter([])

    monkeypatch.setattr(journal_events, "stream_github_events", _stub_stream)

    for empty_val in ("", "   "):
        with env_adapter.scope(
            {
                "TAU_JOURNAL_URL": "http://127.0.0.1:4100",
                "TAU_BROKER_TOKEN": "fallback-principal-token",
                "TAU_BROKER_BEARER_TOKEN": empty_val,
            }
        ):
            stream_fn = composition.github_event_stream()
            assert list(stream_fn(repo="example/repo")) == []

    assert seen == [
        ("http://127.0.0.1:4100", "fallback-principal-token", "example/repo"),
        ("http://127.0.0.1:4100", "fallback-principal-token", "example/repo"),
    ]
