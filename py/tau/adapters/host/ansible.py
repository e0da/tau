"""Ansible host driver adapter (TEP-8)."""

from __future__ import annotations

import re
from pathlib import Path

from tau.contracts.host import (
    CheckOutcome,
    DiffEntry,
    FailureCause,
    HostApplyResult,
    HostCheckResult,
    HostPlan,
)
from tau.contracts.process import Process
from tau.domain.host import allow_privileged_apply, classify_failure

_CHANGED_RE = re.compile(r"\bchanged=(\d+)\b")
_DIFF_BEFORE_RE = re.compile(r"^---\s+before:\s*(.+)$")
_DIFF_MINUS_RE = re.compile(r"^-(?!-)(.*)$")
_DIFF_PLUS_RE = re.compile(r"^\+(?!\+)(.*)$")


def _parse_changed_count(stdout: str) -> int:
    total = 0
    for match in _CHANGED_RE.finditer(stdout):
        total += int(match.group(1))
    return total


def _parse_diffs(stdout: str) -> tuple[DiffEntry, ...]:
    entries: list[DiffEntry] = []
    current_key: str | None = None
    before_lines: list[str] = []
    after_lines: list[str] = []

    def _flush() -> None:
        if current_key is not None:
            entries.append(
                DiffEntry(
                    key=current_key,
                    before="\n".join(before_lines).strip(),
                    after="\n".join(after_lines).strip(),
                )
            )

    for line in stdout.splitlines():
        header = _DIFF_BEFORE_RE.match(line)
        if header:
            _flush()
            current_key = header.group(1).strip()
            before_lines = []
            after_lines = []
            continue
        if current_key is None:
            continue
        minus = _DIFF_MINUS_RE.match(line)
        if minus:
            before_lines.append(minus.group(1))
            continue
        plus = _DIFF_PLUS_RE.match(line)
        if plus:
            after_lines.append(plus.group(1))
    _flush()
    return tuple(entries)


def _base_argv(
    host: str,
    *,
    playbook: Path | None,
    inventory: Path | None,
) -> list[str]:
    argv = ["ansible-playbook"]
    if inventory is not None:
        argv.extend(["-i", str(inventory)])
    argv.extend(["--limit", host])
    argv.append(str(playbook) if playbook is not None else "hosts/site.yml")
    return argv


class AnsibleHostDriver:
    """Runs `ansible-playbook` via the Process port with zero retries and no password piping."""

    def __init__(self, process: Process) -> None:
        self._process = process

    def plan(
        self,
        host: str,
        *,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostPlan:
        argv = _base_argv(host, playbook=playbook, inventory=inventory)
        argv[1:1] = ["--check", "--diff"]
        exit_result = self._process.run(argv, stdin=b"")
        if exit_result.status != 0:
            cause = classify_failure(exit_result.err, exit_result.out)
            return HostPlan(
                host=host,
                outcome=CheckOutcome.PROBE_FAILED,
                used_become=False,
                password_stored_or_piped=False,
                retries=0,
                cause=cause,
                message=exit_result.err.strip() or exit_result.out.strip(),
            )
        diffs = _parse_diffs(exit_result.out)
        changed = _parse_changed_count(exit_result.out)
        outcome = CheckOutcome.DRIFT if (diffs or changed > 0) else CheckOutcome.CLEAN
        return HostPlan(
            host=host,
            outcome=outcome,
            changes=diffs,
            used_become=False,
            password_stored_or_piped=False,
            retries=0,
            message=exit_result.out.strip(),
        )

    def check(
        self,
        host: str,
        *,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostCheckResult:
        argv = _base_argv(host, playbook=playbook, inventory=inventory)
        argv[1:1] = ["--check", "--diff"]
        exit_result = self._process.run(argv, stdin=b"")
        if exit_result.status != 0:
            cause = classify_failure(exit_result.err, exit_result.out)
            return HostCheckResult(
                host=host,
                outcome=CheckOutcome.PROBE_FAILED,
                changed_count=0,
                used_become=False,
                retries=0,
                cause=cause,
                message=exit_result.err.strip() or exit_result.out.strip(),
            )
        changed = _parse_changed_count(exit_result.out)
        outcome = CheckOutcome.DRIFT if changed > 0 else CheckOutcome.CLEAN
        return HostCheckResult(
            host=host,
            outcome=outcome,
            changed_count=changed,
            used_become=False,
            retries=0,
            message=exit_result.out.strip(),
        )

    def apply(
        self,
        host: str,
        *,
        interactive: bool,
        needs_privilege: bool,
        playbook: Path | None = None,
        inventory: Path | None = None,
    ) -> HostApplyResult:
        if not allow_privileged_apply(interactive=interactive, needs_privilege=needs_privilege):
            return HostApplyResult(
                host=host,
                outcome=CheckOutcome.PROBE_FAILED,
                changed_count=0,
                used_become=False,
                used_ask_become_pass=False,
                password_stored_or_piped=False,
                retries=0,
                cause=FailureCause.PRIVILEGE_REQUIRED,
                message="privileged apply requires an interactive human session",
            )
        argv = _base_argv(host, playbook=playbook, inventory=inventory)
        flags = ["--diff"]
        if needs_privilege:
            flags.append("--ask-become-pass")
        argv[1:1] = flags
        exit_result = self._process.run(argv, stdin=b"")
        if exit_result.status != 0:
            cause = classify_failure(exit_result.err, exit_result.out)
            return HostApplyResult(
                host=host,
                outcome=CheckOutcome.PROBE_FAILED,
                changed_count=0,
                used_become=needs_privilege,
                used_ask_become_pass=needs_privilege,
                password_stored_or_piped=False,
                retries=0,
                cause=cause,
                message=exit_result.err.strip() or exit_result.out.strip(),
            )
        changed = _parse_changed_count(exit_result.out)
        return HostApplyResult(
            host=host,
            outcome=CheckOutcome.CLEAN,
            changed_count=changed,
            used_become=needs_privilege,
            used_ask_become_pass=needs_privilege,
            password_stored_or_piped=False,
            retries=0,
            message=exit_result.out.strip(),
        )
