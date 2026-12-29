"""Unit tests for tau.domain.host, tau.adapters.host.ansible, tau.app.host, and CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tau.adapters.host.ansible import AnsibleHostDriver
from tau.app.host import apply as host_apply
from tau.app.host import check as host_check
from tau.app.host import plan as host_plan
from tau.contracts.host import (
    CheckOutcome,
    FailureCause,
    HostCheckResult,
    HostPlan,
    RoleOverride,
    RoleSpec,
)
from tau.contracts.process import Exit
from tau.domain.host import (
    DEFAULT_WORKER_COLOR_PALETTE,
    allow_privileged_apply,
    classify_failure,
    evaluate_git_push_credentials,
    exit_code_for_outcome,
    merge_roles,
    missing_read_only_probes,
    plan_unpushed_work_detection,
    record_failure_and_should_open_issue,
    resolve_worker_color_palette,
    validate_host_name,
)
from tau.entrypoints import cli


class StubProcess:
    def __init__(self, exit_result: Exit) -> None:
        self.exit_result = exit_result
        self.calls: list[tuple[tuple[str, ...], bytes]] = []

    def run(
        self,
        argv: Any,
        *,
        cwd: Path | None = None,
        env: Any = None,
        stdin: bytes = b"",
        timeout: float | None = None,
    ) -> Exit:
        del timeout
        self.calls.append((tuple(argv), stdin))
        return self.exit_result

    def tee(self, argv: Any) -> Exit:
        return self.run(argv)

    def start(self, argv: Any) -> Any:
        raise NotImplementedError


def test_exit_codes_and_host_name_validation() -> None:
    assert exit_code_for_outcome(CheckOutcome.CLEAN) == 0
    assert exit_code_for_outcome(CheckOutcome.PROBE_FAILED) == 1
    assert exit_code_for_outcome(CheckOutcome.INVALID_INPUT) == 2
    assert exit_code_for_outcome(CheckOutcome.DRIFT) == 4
    assert validate_host_name("ci-worker") is None
    assert validate_host_name("   ") is not None
    assert validate_host_name("bad host") is not None


def test_merge_roles_rejects_empty_override_reason_and_handles_overrides() -> None:
    bad = merge_roles(
        [
            RoleSpec(name="base", settings={"k": 1}),
            RoleSpec(name="custom", overrides={"k": RoleOverride(value=2, reason="  ")}),
        ]
    )
    assert bad.outcome is CheckOutcome.INVALID_INPUT

    good = merge_roles(
        [
            RoleSpec(name="base", settings={"k": 1}, packages=("git",)),
            RoleSpec(
                name="custom",
                settings={"k": 999},
                overrides={"k": RoleOverride(value=2, reason="custom profile")},
                packages=("git", "jq"),
            ),
        ]
    )
    assert good.outcome is CheckOutcome.CLEAN
    assert good.settings["k"] == 2
    assert good.packages == frozenset({"git", "jq"})


def test_classify_failure_all_branches() -> None:
    assert classify_failure("ssh connection refused") is FailureCause.SSH_UNREACHABLE
    assert classify_failure("authentication failed for remote") is FailureCause.CREDENTIAL_ERROR
    assert classify_failure("sudo password required") is FailureCause.PRIVILEGE_REQUIRED
    assert classify_failure("syntax error in playbook") is FailureCause.ANSIBLE_ERROR
    assert classify_failure("") is FailureCause.UNKNOWN


def test_domain_helpers_full_coverage() -> None:
    assert missing_read_only_probes(frozenset({"k_sleep"}), {"k_sleep": "probe"}) == ()
    assert missing_read_only_probes(frozenset({"k_sleep"}), {}) == ("k_sleep",)
    assert allow_privileged_apply(interactive=False, needs_privilege=False)
    assert not allow_privileged_apply(interactive=False, needs_privilege=True)
    assert allow_privileged_apply(interactive=True, needs_privilege=True)

    counts, open1 = record_failure_and_should_open_issue({}, FailureCause.SSH_UNREACHABLE)
    assert counts[FailureCause.SSH_UNREACHABLE] == 1
    assert not open1
    counts2, open2 = record_failure_and_should_open_issue(counts, FailureCause.SSH_UNREACHABLE)
    assert counts2[FailureCause.SSH_UNREACHABLE] == 2
    assert open2

    assert plan_unpushed_work_detection(["SessionEnd"]).mode == "event_first"
    assert plan_unpushed_work_detection([]).mode == "backstop"
    assert evaluate_git_push_credentials(has_credentials=True, remote="origin").ok
    assert not evaluate_git_push_credentials(has_credentials=False, remote="origin").ok
    assert resolve_worker_color_palette(["#111", " "]) == ("#111",)
    assert resolve_worker_color_palette(["  "]) == DEFAULT_WORKER_COLOR_PALETTE
    assert resolve_worker_color_palette(None) == DEFAULT_WORKER_COLOR_PALETTE


def test_ansible_driver_plan_check_apply_errors() -> None:
    fail_proc = StubProcess(
        Exit(argv=("ansible-playbook",), status=2, stdout=b"", stderr=b"ssh timed out")
    )
    driver = AnsibleHostDriver(fail_proc)
    assert driver.plan("ci-worker").outcome is CheckOutcome.PROBE_FAILED
    assert driver.check("ci-worker").outcome is CheckOutcome.PROBE_FAILED
    assert (
        driver.apply("ci-worker", interactive=True, needs_privilege=True).outcome
        is CheckOutcome.PROBE_FAILED
    )


def test_app_actions_invalid_host_and_role_conflicts() -> None:
    driver = AnsibleHostDriver(
        StubProcess(Exit(argv=("ansible-playbook",), status=0, stdout=b"changed=0", stderr=b""))
    )
    assert host_plan(" ", host_driver=driver).outcome is CheckOutcome.INVALID_INPUT
    assert host_check(" ", host_driver=driver).outcome is CheckOutcome.INVALID_INPUT
    assert host_apply(" ", host_driver=driver).outcome is CheckOutcome.INVALID_INPUT

    conflict = [
        RoleSpec(name="a", settings={"k": 1}),
        RoleSpec(name="b", settings={"k": 1}),
    ]
    assert (
        host_plan("ci-worker", host_driver=driver, roles=conflict).outcome
        is CheckOutcome.INVALID_INPUT
    )
    assert (
        host_check("ci-worker", host_driver=driver, roles=conflict).outcome
        is CheckOutcome.INVALID_INPUT
    )
    assert (
        host_apply("ci-worker", host_driver=driver, roles=conflict).outcome
        is CheckOutcome.INVALID_INPUT
    )

    missing_probe = [RoleSpec(name="a", privileged_keys=frozenset({"k_sleep"}))]
    assert (
        host_plan("ci-worker", host_driver=driver, roles=missing_probe).outcome
        is CheckOutcome.PROBE_FAILED
    )


def test_cli_host_plan_check_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class FakeDriver:
        def plan(self, host: str, **_: Any) -> HostPlan:
            return HostPlan(host=host, outcome=CheckOutcome.CLEAN, message="ok")

        def check(self, host: str, **_: Any) -> HostCheckResult:
            return HostCheckResult(host=host, outcome=CheckOutcome.DRIFT, changed_count=1)

        def apply(self, host: str, **_: Any) -> Any:
            return HostCheckResult(host=host, outcome=CheckOutcome.CLEAN, changed_count=0)

    monkeypatch.setattr(cli, "host_driver", lambda: FakeDriver())
    with pytest.raises(SystemExit) as exc:
        cli.main(["host", "plan", "ci-worker", "--json"])
    assert exc.value.code == 0
    assert '"ci-worker"' in capsys.readouterr().out

    with pytest.raises(SystemExit) as exc:
        cli.main(["host", "check", "ci-worker"])
    assert exc.value.code == 4
    assert "ci-worker: Drift" in capsys.readouterr().out
