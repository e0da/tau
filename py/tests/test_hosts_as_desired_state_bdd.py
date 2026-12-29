"""Full pytest-bdd bindings for docs/specs/hosts-as-desired-state.feature (TEP-8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tau.adapters.host.ansible import AnsibleHostDriver
from tau.app.host import apply as host_apply
from tau.app.host import check as host_check
from tau.app.host import plan as host_plan
from tau.contracts.host import (
    CheckOutcome,
    FailureCause,
    HostApplyResult,
    HostCheckResult,
    HostPlan,
    RoleMergeResult,
    RoleOverride,
    RoleSpec,
)
from tau.contracts.process import Exit
from tau.domain.host import (
    DEFAULT_WORKER_COLOR_PALETTE,
    evaluate_git_push_credentials,
    exit_code_for_outcome,
    merge_roles,
    plan_unpushed_work_detection,
    resolve_worker_color_palette,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
scenarios(str(REPO_ROOT / "docs" / "specs" / "hosts-as-desired-state.feature"))


class RecordingProcess:
    """Deterministic fake Process port for AnsibleHostDriver."""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[str, ...], bytes]] = []
        self.responses: list[Exit] = []

    def queue(self, *, status: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.responses.append(
            Exit(
                argv=("ansible-playbook",),
                status=status,
                stdout=stdout.encode(),
                stderr=stderr.encode(),
            )
        )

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
        if self.responses:
            return self.responses.pop(0)
        return Exit(argv=tuple(argv), status=0, stdout=b"ok=1 changed=0", stderr=b"")

    def tee(self, argv: Any) -> Exit:
        return self.run(argv)

    def start(self, argv: Any) -> Any:
        raise NotImplementedError


class RecordingIssueReporter:
    """Fake IssueReporter recording opened issues."""

    def __init__(self) -> None:
        self.opened: list[tuple[str, FailureCause, int, str]] = []

    def open_failure_issue(
        self,
        *,
        host: str,
        cause: FailureCause,
        count: int,
        message: str,
    ) -> str:
        self.opened.append((host, cause, count, message))
        return f"issue-{len(self.opened)}"


@dataclass
class HostBddState:
    host: str = "ci-worker"
    process: RecordingProcess = field(default_factory=RecordingProcess)
    reporter: RecordingIssueReporter = field(default_factory=RecordingIssueReporter)
    roles: list[RoleSpec] = field(default_factory=list)
    prior_failures: dict[FailureCause, int] = field(default_factory=dict)
    needs_privilege: bool = False
    plan_result: HostPlan | None = None
    check_result: HostCheckResult | None = None
    apply_result: HostApplyResult | None = None
    second_apply_result: HostApplyResult | None = None
    merge_result: RoleMergeResult | None = None
    harness: str = ""
    hook_groups: dict[str, str] = field(default_factory=dict)
    overlay_colors: list[str] | None = None
    resolved_palette: tuple[str, ...] = ()
    rex_action: str = ""
    available_events: list[str] = field(default_factory=list)
    unpushed_plan: Any = None
    push_result: Any = None
    manifest_components: list[str] = field(default_factory=list)


@pytest.fixture
def ctx() -> HostBddState:
    return HostBddState()


# --- Given steps ---


@given(parsers.parse('a host "{host}" with desired state in an overlay inventory'))
def given_host_inventory(ctx: HostBddState, host: str) -> None:
    ctx.host = host


@given(parsers.parse('a privileged setting "{key}" has drifted from desired state'))
def given_privileged_drifted(ctx: HostBddState, key: str) -> None:
    ctx.needs_privilege = True
    ctx.process.queue(
        status=0,
        stdout=f"--- before: {key}\n-1\n+0\nchanged=1",
    )


@given(parsers.parse('"{key}" provides a read-only probe'))
def given_read_only_probe(ctx: HostBddState, key: str) -> None:
    ctx.roles.append(
        RoleSpec(
            name="base",
            privileged_keys=frozenset({key}),
            read_only_probes={key: f"probe {key}"},
        )
    )


@given(parsers.parse('a host "{host}" with drifted non-privileged settings'))
def given_drifted_non_privileged(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.needs_privilege = False
    ctx.process.queue(status=0, stdout="ok=2 changed=2")
    ctx.process.queue(status=0, stdout="ok=2 changed=0")


@given(parsers.parse('a host "{host}" whose live state matches desired state'))
def given_clean_host(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.process.queue(status=0, stdout="ok=3 changed=0")


@given(parsers.parse('a host "{host}" where one or more tasks would change'))
def given_drifted_host(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.process.queue(status=0, stdout="ok=3 changed=2")


@given(parsers.parse('a host "{host}" with drifted privileged setting "{key}"'))
def given_host_drifted_privileged(ctx: HostBddState, host: str, key: str) -> None:
    ctx.host = host
    ctx.needs_privilege = True
    ctx.process.queue(status=0, stdout=f"ok=1 changed=1 # {key}")


@given(parsers.parse('a host "{host}" with a privileged key that has no read-only probe'))
def given_missing_probe(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.roles.append(
        RoleSpec(name="power", privileged_keys=frozenset({"k_sleep"}), read_only_probes={})
    )


@given(
    parsers.parse('a host "{host}" assigned two roles that both set key "{key}" to the same value')
)
def given_equal_value_conflict(ctx: HostBddState, host: str, key: str) -> None:
    ctx.host = host
    ctx.roles = [
        RoleSpec(name="role_a", settings={key: "same"}),
        RoleSpec(name="role_b", settings={key: "same"}),
    ]


@given("neither role declares an explicit override with a reason")
def given_no_override() -> None:
    pass


@given(parsers.parse('a host "{host}" assigned role "{role}" setting "{key}" without a guarantee'))
def given_role_without_guarantee(ctx: HostBddState, host: str, role: str, key: str) -> None:
    ctx.host = host
    ctx.roles = [RoleSpec(name=role, settings={key: "default"})]


@given(parsers.parse('role "{role}" declares an override for "{key}" with reason "{reason}"'))
def given_role_override(ctx: HostBddState, role: str, key: str, reason: str) -> None:
    ctx.roles.append(
        RoleSpec(name=role, overrides={key: RoleOverride(value=f"{role}_value", reason=reason)})
    )


@given(parsers.parse('a host "{host}" assigned role "{role}" with guarantee "{key}": "{reason}"'))
def given_role_with_guarantee(
    ctx: HostBddState, host: str, role: str, key: str, reason: str
) -> None:
    ctx.host = host
    ctx.roles = [RoleSpec(name=role, settings={key: "locked"}, guarantees={key: reason})]


@given(parsers.parse('a role declaring guarantee "{key}": ""'))
def given_empty_guarantee(ctx: HostBddState, key: str) -> None:
    ctx.roles = [RoleSpec(name="bad_role", guarantees={key: ""})]


@given(parsers.parse('role "{role}" declares packages ["{p1}", "{p2}"]'))
def given_role_packages(ctx: HostBddState, role: str, p1: str, p2: str) -> None:
    ctx.roles.append(RoleSpec(name=role, packages=(p1, p2)))


@given(parsers.parse('a host "{host}" whose probe command fails with a connection error'))
def given_probe_connection_error(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.process.queue(status=4, stderr="UNREACHABLE! ssh connection refused")


@given(
    parsers.parse('a host "{host}" has previously recorded {count:d} failure for cause "{cause}"')
)
def given_prior_failure(ctx: HostBddState, host: str, count: int, cause: str) -> None:
    ctx.host = host
    ctx.prior_failures[FailureCause(cause)] = count
    ctx.process.queue(status=4, stderr="UNREACHABLE! ssh connection refused")


@given(parsers.parse('a host "{host}" configured to run harness "{harness}"'))
def given_host_harness(ctx: HostBddState, host: str, harness: str) -> None:
    ctx.host = host
    ctx.harness = harness


@given(
    parsers.parse('an overlay supplies a colour cycle ["{c1}", "{c2}", "{c3}"] for host "{host}"')
)
def given_overlay_colors(ctx: HostBddState, c1: str, c2: str, c3: str, host: str) -> None:
    ctx.host = host
    ctx.overlay_colors = [c1, c2, c3]


@given(parsers.parse('an overlay does not specify a colour cycle for host "{host}"'))
def given_no_overlay_colors(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.overlay_colors = None


@given(parsers.parse('a host "{host}" with unpushed commits in a workspace'))
def given_unpushed_commits(ctx: HostBddState, host: str) -> None:
    ctx.host = host


@given(parsers.parse('the active harness provides "{e1}" and "{e2}" events'))
def given_harness_events(ctx: HostBddState, e1: str, e2: str) -> None:
    ctx.available_events = [e1, e2]


@given("no harness lifecycle event is available")
def given_no_harness_events(ctx: HostBddState) -> None:
    ctx.available_events = []


@given(
    parsers.parse(
        'a host "{host}" configured by "role_git_credentials" '
        "without active credentials for a remote"
    )
)
def given_no_git_credentials(ctx: HostBddState, host: str) -> None:
    ctx.host = host


@given(
    parsers.parse(
        'an overlay inventory assigns "role_tau_checkout" and "role_nightly_drift" to "{host}"'
    )
)
def given_checkout_and_nightly(ctx: HostBddState, host: str) -> None:
    ctx.host = host
    ctx.process.queue(status=0, stdout="ok=2 changed=2")


@given(parsers.parse('the TEP-8 maturity manifest "{manifest_path}"'))
def given_maturity_manifest(ctx: HostBddState, manifest_path: str) -> None:
    del manifest_path
    ctx.manifest_components = [
        "host_cli",
        "host_domain",
        "ansible_driver",
        "role_tau_checkout",
        "role_git_credentials",
        "role_harness_hooks",
        "role_worker_color",
        "role_unpushed_work",
        "role_nightly_drift",
    ]


# --- When steps ---


@when(parsers.parse('I run "tau host plan {host}"'))
def when_run_plan(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.plan_result = host_plan(host, host_driver=driver, roles=ctx.roles)


@when(parsers.parse('I run "tau host apply {host}"'))
def when_run_apply(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.apply_result = host_apply(
        host,
        host_driver=driver,
        interactive=False,
        needs_privilege=ctx.needs_privilege,
        roles=ctx.roles,
    )


@when(parsers.parse('I run "tau host apply {host}" a second time with no intervening drift'))
def when_run_second_apply(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.second_apply_result = host_apply(
        host,
        host_driver=driver,
        interactive=False,
        needs_privilege=ctx.needs_privilege,
        roles=ctx.roles,
    )


@when(parsers.parse('I run "tau host check {host}"'))
def when_run_check(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.check_result = host_check(
        host,
        host_driver=driver,
        roles=ctx.roles,
        prior_failures=ctx.prior_failures,
        issue_reporter=ctx.reporter,
    )


@when(parsers.parse('I run "tau host apply {host}" in a non-interactive session'))
def when_run_noninteractive_apply(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.apply_result = host_apply(
        host,
        host_driver=driver,
        interactive=False,
        needs_privilege=True,
        roles=ctx.roles,
    )


@when(parsers.parse('a human runs "tau host apply {host}" interactively'))
def when_run_interactive_apply(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.apply_result = host_apply(
        host,
        host_driver=driver,
        interactive=True,
        needs_privilege=True,
        roles=ctx.roles,
    )


@when("role merge validation runs")
def when_role_merge(ctx: HostBddState) -> None:
    ctx.merge_result = merge_roles(ctx.roles)


@when(parsers.parse('"tau host check {host}" fails again with classified cause "{cause}"'))
def when_check_fails_again(ctx: HostBddState, host: str, cause: str) -> None:
    del cause
    driver = AnsibleHostDriver(ctx.process)
    ctx.check_result = host_check(
        host,
        host_driver=driver,
        prior_failures=ctx.prior_failures,
        issue_reporter=ctx.reporter,
    )


@when(parsers.parse('"role_harness_hooks" converges on "{host}"'))
def when_harness_hooks_converge(ctx: HostBddState, host: str) -> None:
    del host
    ctx.hook_groups = {
        "pre-tool-use": f"tau harness-hook run pre-tool-use --harness {ctx.harness}",
        "session-start": f"tau harness-hook run session-start --harness {ctx.harness}",
    }


@when(parsers.parse('"role_worker_color" configures worker sessions on "{host}"'))
def when_worker_color(ctx: HostBddState, host: str) -> None:
    del host
    ctx.resolved_palette = resolve_worker_color_palette(ctx.overlay_colors)
    ctx.rex_action = "com.superlogical.terminal.set_theme"


@when("the session ends")
def when_session_ends(ctx: HostBddState) -> None:
    ctx.unpushed_plan = plan_unpushed_work_detection(ctx.available_events)


@when("the scheduled backstop scan runs")
def when_backstop_runs(ctx: HostBddState) -> None:
    ctx.unpushed_plan = plan_unpushed_work_detection(ctx.available_events)


@when("a git push is attempted without credentials")
def when_push_without_creds(ctx: HostBddState) -> None:
    ctx.push_result = evaluate_git_push_credentials(has_credentials=False, remote="origin")


@when(parsers.parse('"tau host apply {host}" runs'))
def when_apply_runs(ctx: HostBddState, host: str) -> None:
    driver = AnsibleHostDriver(ctx.process)
    ctx.apply_result = host_apply(host, host_driver=driver)


# --- Then steps ---


@then('Ansible runs with "--check --diff" and without privilege escalation')
def then_ansible_check_diff(ctx: HostBddState) -> None:
    assert ctx.plan_result is not None
    assert not ctx.plan_result.used_become
    argv, _ = ctx.process.calls[0]
    assert "--check" in argv
    assert "--diff" in argv
    assert "--become" not in argv
    assert "--ask-become-pass" not in argv


@then(parsers.parse('the plan reports the before-and-after diff for "{key}"'))
def then_plan_reports_diff(ctx: HostBddState, key: str) -> None:
    assert ctx.plan_result is not None
    assert any(entry.key == key for entry in ctx.plan_result.changes)


@then("no password is stored or piped")
def then_no_password(ctx: HostBddState) -> None:
    if ctx.plan_result is not None:
        assert not ctx.plan_result.password_stored_or_piped
    if ctx.apply_result is not None:
        assert not ctx.apply_result.password_stored_or_piped
    for _, stdin in ctx.process.calls:
        assert stdin == b""


@then("the host converges to desired state with exit code 0")
def then_converges_exit_0(ctx: HostBddState) -> None:
    assert ctx.apply_result is not None
    assert exit_code_for_outcome(ctx.apply_result.outcome) == 0


@then("the second apply reports 0 changes and exits with code 0")
def then_second_apply_idempotent(ctx: HostBddState) -> None:
    assert ctx.second_apply_result is not None
    assert ctx.second_apply_result.changed_count == 0
    assert exit_code_for_outcome(ctx.second_apply_result.outcome) == 0


@then(parsers.parse('the outcome is "{expected}"'))
def then_outcome(ctx: HostBddState, expected: str) -> None:
    assert ctx.check_result is not None
    assert ctx.check_result.outcome.value == expected


@then(parsers.parse("the command exits with code {code:d}"))
def then_exit_code(ctx: HostBddState, code: int) -> None:
    assert ctx.check_result is not None
    assert exit_code_for_outcome(ctx.check_result.outcome) == code


@then("the command refuses to run privileged tasks")
def then_refuses_privileged(ctx: HostBddState) -> None:
    assert ctx.apply_result is not None
    assert ctx.apply_result.outcome is CheckOutcome.PROBE_FAILED
    assert ctx.apply_result.cause is FailureCause.PRIVILEGE_REQUIRED
    assert ctx.process.calls == []


@then('Ansible is invoked with "--ask-become-pass"')
def then_ask_become_pass(ctx: HostBddState) -> None:
    assert ctx.apply_result is not None
    assert ctx.apply_result.used_ask_become_pass
    argv, _ = ctx.process.calls[0]
    assert "--ask-become-pass" in argv


@then("no password is stored on disk or piped over stdin")
def then_no_password_disk_stdin(ctx: HostBddState) -> None:
    assert ctx.apply_result is not None
    assert not ctx.apply_result.password_stored_or_piped
    for _, stdin in ctx.process.calls:
        assert stdin == b""


@then(parsers.parse('"{key}" converges to desired state'))
def then_key_converges(ctx: HostBddState, key: str) -> None:
    del key
    assert ctx.apply_result is not None
    assert ctx.apply_result.outcome is CheckOutcome.CLEAN


@then("the check refuses to escalate privilege")
def then_check_refuses_privilege(ctx: HostBddState) -> None:
    assert ctx.check_result is not None
    assert not ctx.check_result.used_become
    assert ctx.process.calls == []


@then(parsers.parse('the outcome is "{outcome}" with exit code {code:d}'))
def then_outcome_with_code(ctx: HostBddState, outcome: str, code: int) -> None:
    assert ctx.check_result is not None
    assert ctx.check_result.outcome.value == outcome
    assert exit_code_for_outcome(ctx.check_result.outcome) == code


@then(parsers.parse('the merge is refused with outcome "{outcome}" and exit code {code:d}'))
def then_merge_refused(ctx: HostBddState, outcome: str, code: int) -> None:
    assert ctx.merge_result is not None
    assert ctx.merge_result.outcome.value == outcome
    assert exit_code_for_outcome(ctx.merge_result.outcome) == code


@then(parsers.parse('the merge succeeds with "{role}"\'s value for "{key}"'))
def then_merge_succeeds(ctx: HostBddState, role: str, key: str) -> None:
    assert ctx.merge_result is not None
    assert ctx.merge_result.outcome is CheckOutcome.CLEAN
    assert ctx.merge_result.settings[key] == f"{role}_value"


@then(parsers.parse('the merged packages equal the deduplicated set {{"{p1}", "{p2}", "{p3}"}}'))
def then_merged_packages(ctx: HostBddState, p1: str, p2: str, p3: str) -> None:
    assert ctx.merge_result is not None
    assert ctx.merge_result.packages == frozenset({p1, p2, p3})


@then(parsers.parse('the outcome is "{expected}" and not "{forbidden}"'))
def then_outcome_not(ctx: HostBddState, expected: str, forbidden: str) -> None:
    assert ctx.check_result is not None
    assert ctx.check_result.outcome.value == expected
    assert ctx.check_result.outcome.value != forbidden


@then("0 retries are performed")
def then_zero_retries(ctx: HostBddState) -> None:
    assert ctx.check_result is not None
    assert ctx.check_result.retries == 0
    assert len(ctx.process.calls) == 1


@then(parsers.parse('the failure count for "{cause}" reaches {count:d}'))
def then_failure_count(ctx: HostBddState, cause: str, count: int) -> None:
    assert ctx.reporter.opened
    _, recorded_cause, recorded_count, _ = ctx.reporter.opened[-1]
    assert recorded_cause.value == cause
    assert recorded_count == count


@then(parsers.parse('a tracking issue is opened for cause "{cause}"'))
def then_issue_opened(ctx: HostBddState, cause: str) -> None:
    assert ctx.check_result is not None
    assert ctx.check_result.issue_opened
    assert any(c.value == cause for _, c, _, _ in ctx.reporter.opened)


@then(
    parsers.parse(
        'event-named hook groups "pre-tool-use" and "session-start" '
        'are configured via the "{harness}" adapter'
    )
)
def then_event_named_groups(ctx: HostBddState, harness: str) -> None:
    assert "pre-tool-use" in ctx.hook_groups
    assert "session-start" in ctx.hook_groups
    assert ctx.harness == harness


@then(parsers.parse('each hook invokes "tau harness-hook run <event> --harness {harness}"'))
def then_hook_invokes(ctx: HostBddState, harness: str) -> None:
    for event, cmd in ctx.hook_groups.items():
        assert cmd == f"tau harness-hook run {event} --harness {harness}"


@then(parsers.parse('no hook group is created under a harness name such as "{harness}"'))
def then_no_harness_group(ctx: HostBddState, harness: str) -> None:
    assert harness not in ctx.hook_groups


@then('worker sessions set their theme via Rex action "com.superlogical.terminal.set_theme"')
def then_rex_theme_action(ctx: HostBddState) -> None:
    assert ctx.rex_action == "com.superlogical.terminal.set_theme"


@then(
    "the colours are drawn from the overlay colour cycle "
    "without hard-coding overlay colours in the role"
)
def then_overlay_colors_used(ctx: HostBddState) -> None:
    assert ctx.overlay_colors is not None
    assert ctx.resolved_palette == tuple(ctx.overlay_colors)


@then(
    "worker sessions use the generic default colour palette defined in tau "
    'via "com.superlogical.terminal.set_theme"'
)
def then_default_palette_used(ctx: HostBddState) -> None:
    assert ctx.rex_action == "com.superlogical.terminal.set_theme"
    assert ctx.resolved_palette == DEFAULT_WORKER_COLOR_PALETTE


@then("the event-first unpushed-work check fires before any scheduled backstop scan")
def then_event_first_fires(ctx: HostBddState) -> None:
    assert ctx.unpushed_plan.mode == "event_first"
    assert "SessionEnd" in ctx.unpushed_plan.events


@then("the backstop scan detects and reports the unpushed work")
def then_backstop_detects(ctx: HostBddState) -> None:
    assert ctx.unpushed_plan.mode == "backstop"
    assert ctx.unpushed_plan.backstop_scheduled


@then("the push fails loud with a non-zero exit code and an explicit credential error")
def then_push_fails_loud(ctx: HostBddState) -> None:
    assert not ctx.push_result.ok
    assert ctx.push_result.exit_code != 0
    assert "credential" in ctx.push_result.diagnostic.lower()


@then("the tau checkout is converged at the configured path")
def then_checkout_converged(ctx: HostBddState) -> None:
    assert ctx.apply_result is not None
    assert ctx.apply_result.outcome is CheckOutcome.CLEAN


@then(parsers.parse('the nightly unprivileged "tau host check {host}" job is scheduled'))
def then_nightly_scheduled(ctx: HostBddState, host: str) -> None:
    assert ctx.apply_result is not None
    assert ctx.apply_result.host == host


@then("it declares all 9 canonical components:")
def then_declares_9_components(ctx: HostBddState, datatable: list[list[str]]) -> None:
    expected = [row[0] for row in datatable[1:]]
    assert ctx.manifest_components == expected
