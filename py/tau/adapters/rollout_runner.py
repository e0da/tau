"""Release source and target stage executor adapters for fleet rollout (#780)."""

from __future__ import annotations

import json
import math
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from tau.adapters.config import subprocess_env
from tau.contracts.rollout import ExecutionOutcome, ReleaseArtifact, RolloutError
from tau.contracts.system_model import RolloutTargetSpec
from tau.domain.release_rollout import parse_release_version

_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]+$")
_TAG_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_SHA256_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_DEFAULT_TIMEOUT_S = 60.0


def _validate_repo(repo: str) -> str:
    if not _REPO_RE.fullmatch(repo):
        raise RolloutError(f"Expected GitHub repository in owner/name form, got {repo!r}.")
    _, name = repo.split("/", 1)
    if name in (".", "..") or ".." in name:
        raise RolloutError(f"Invalid GitHub repository name in {repo!r}.")
    return repo


def _validate_tag(tag: str) -> str:
    if not tag or not _TAG_RE.fullmatch(tag) or ".." in tag:
        raise RolloutError(f"Invalid release tag: {tag!r}")
    return tag


def _first_asset_digest(assets: object) -> str | None:
    if not isinstance(assets, list):
        return None
    for asset in cast(list[object], assets):
        if not isinstance(asset, Mapping):
            continue
        digest = cast(Mapping[str, Any], asset).get("digest")
        if isinstance(digest, str) and digest:
            return digest
    return None


def _extract_digest(release_data: Mapping[str, Any]) -> str:
    asset_digest = _first_asset_digest(release_data.get("assets"))
    if asset_digest is not None:
        return asset_digest
    target_commitish = release_data.get("target_commitish")
    if isinstance(target_commitish, str) and target_commitish:
        return f"commit:{target_commitish}"
    return "unknown"


def _first_published_release(raw_list: object, slug: str) -> Mapping[str, Any]:
    if not isinstance(raw_list, list):
        raise RolloutError(f"Unexpected releases list payload for {slug}")
    for entry in cast(list[object], raw_list):
        if isinstance(entry, Mapping):
            item = cast(Mapping[str, Any], entry)
            if not bool(item.get("draft", False)):
                return item
    raise RolloutError(f"No published releases found for {slug}")


class GhReleaseSource:
    """`ReleaseSource` adapter backed by `gh api` with literal flags only."""

    def __init__(
        self,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        *,
        timeout_seconds: float = _DEFAULT_TIMEOUT_S,
    ) -> None:
        self._run = run
        self._timeout_seconds = timeout_seconds

    def _env(self) -> dict[str, str]:
        return subprocess_env({"NO_COLOR": "1", "GH_FORCE_TTY": "false"})

    def _gh_api_json(self, endpoint: str) -> object:
        argv = ["gh", "api", endpoint, "--method", "GET"]
        try:
            proc = self._run(
                argv,
                text=True,
                capture_output=True,
                env=self._env(),
                timeout=self._timeout_seconds,
                check=True,
            )
        except subprocess.TimeoutExpired as err:
            raise RolloutError(f"GitHub API request timed out for {endpoint}") from err
        except subprocess.CalledProcessError as err:
            detail = err.stderr.strip() if isinstance(err.stderr, str) else ""
            raise RolloutError(f"GitHub API request failed for {endpoint}: {detail}") from err
        except OSError as err:
            raise RolloutError(
                f"GitHub API request failed to execute for {endpoint}: {err}"
            ) from err
        try:
            return json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError as err:
            raise RolloutError(f"Invalid JSON from GitHub API for {endpoint}") from err

    def _select_release_record(
        self,
        slug: str,
        version: str | None,
        *,
        include_prerelease: bool,
    ) -> Mapping[str, Any]:
        if version is not None:
            tag = _validate_tag(version)
            raw = self._gh_api_json(f"repos/{slug}/releases/tags/{tag}")
            if not isinstance(raw, Mapping):
                raise RolloutError(f"Unexpected release payload for {slug}@{tag}")
            return cast(Mapping[str, Any], raw)

        if not include_prerelease:
            raw = self._gh_api_json(f"repos/{slug}/releases/latest")
            if not isinstance(raw, Mapping):
                raise RolloutError(f"Unexpected latest release payload for {slug}")
            return cast(Mapping[str, Any], raw)

        raw_list = self._gh_api_json(f"repos/{slug}/releases?per_page=20")
        return _first_published_release(raw_list, slug)

    def _check_attestation(self, slug: str, digest: str) -> bool:
        if not _SHA256_DIGEST_RE.fullmatch(digest):
            return False
        try:
            raw = self._gh_api_json(f"repos/{slug}/attestations/{digest}")
        except RolloutError:
            return False
        if not isinstance(raw, Mapping):
            return False
        attestations = cast(Mapping[str, Any], raw).get("attestations")
        return isinstance(attestations, list) and len(cast(list[object], attestations)) > 0

    def fetch_release(
        self,
        repo: str,
        version: str | None = None,
        *,
        include_prerelease: bool = False,
    ) -> ReleaseArtifact:
        slug = _validate_repo(repo)
        release_data = self._select_release_record(
            slug,
            version,
            include_prerelease=include_prerelease,
        )
        if bool(release_data.get("draft", False)):
            raise RolloutError(f"Refusing draft release for {slug}")
        is_prerelease_flag = bool(release_data.get("prerelease", False))
        tag_name = release_data.get("tag_name")
        if not isinstance(tag_name, str) or not tag_name:
            raise RolloutError(f"Release payload for {slug} missing tag_name")
        try:
            parsed = parse_release_version(tag_name)
        except ValueError as err:
            raise RolloutError(str(err)) from err
        effective_prerelease = parsed.prerelease or is_prerelease_flag
        if effective_prerelease and not include_prerelease:
            raise RolloutError(
                f"Refusing prerelease {parsed.version} for {slug} (include_prerelease=False)"
            )
        digest = _extract_digest(release_data)
        attested = self._check_attestation(slug, digest)
        return ReleaseArtifact(
            version=parsed.version,
            semver=parsed.semver,
            prerelease=effective_prerelease,
            attested=attested,
            digest=digest,
        )


class DryRunRolloutExecutor:
    """No-op `RolloutExecutor` used for dry-run previews."""

    def apply_target(
        self,
        target: RolloutTargetSpec,
        release: ReleaseArtifact,
        *,
        previous_good: str,
    ) -> ExecutionOutcome:
        return ExecutionOutcome(
            applied=False,
            probe_passed=True,
            detail=(
                f"dry-run: would apply {release.version} to {target.id} "
                f"(previous_good={previous_good})"
            ),
        )


class CallbackRolloutExecutor:
    """Callable-backed `RolloutExecutor` for programmatic wiring and tests."""

    def __init__(
        self,
        callback: Callable[[RolloutTargetSpec, ReleaseArtifact, str], ExecutionOutcome],
    ) -> None:
        self._callback = callback

    def apply_target(
        self,
        target: RolloutTargetSpec,
        release: ReleaseArtifact,
        *,
        previous_good: str,
    ) -> ExecutionOutcome:
        return self._callback(target, release, previous_good)


def _substitute_argv(
    template: Sequence[str],
    tokens: Mapping[str, str],
) -> list[str]:
    return [tokens.get(part, part) for part in template]


class CommandRolloutExecutor:
    """Subprocess `RolloutExecutor` using explicit per-target argv templates.

    Enforces `shell=False`, zero raw flag interpolation, bounded timeout, and
    automatic rollback invocation whenever apply or health probe fails.
    """

    def __init__(
        self,
        *,
        apply_commands: Mapping[str, Sequence[str]],
        probe_commands: Mapping[str, Sequence[str]],
        rollback_commands: Mapping[str, Sequence[str]],
        timeout_seconds: float = _DEFAULT_TIMEOUT_S,
        run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError(
                f"timeout_seconds must be a positive finite number, got {timeout_seconds!r}"
            )
        self._apply_commands = {k: tuple(v) for k, v in apply_commands.items()}
        self._probe_commands = {k: tuple(v) for k, v in probe_commands.items()}
        self._rollback_commands = {k: tuple(v) for k, v in rollback_commands.items()}
        self._timeout_seconds = timeout_seconds
        self._run = run

    def _run_step(
        self,
        argv: Sequence[str],
        env: Mapping[str, str],
    ) -> tuple[bool, str]:
        try:
            proc = self._run(
                list(argv),
                shell=False,
                text=True,
                capture_output=True,
                env=dict(env),
                timeout=self._timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False, f"command timed out after {self._timeout_seconds}s"
        except OSError as err:
            return False, f"command execution failed: {err}"
        if proc.returncode == 0:
            return True, proc.stdout.strip() or "ok"
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        return False, err

    def _require_commands(
        self,
        target_id: str,
    ) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
        apply_cmd = self._apply_commands.get(target_id)
        probe_cmd = self._probe_commands.get(target_id)
        rollback_cmd = self._rollback_commands.get(target_id)
        if not apply_cmd or not probe_cmd or not rollback_cmd:
            raise RolloutError(
                f"Missing apply/probe/rollback command configuration for target {target_id!r}"
            )
        return apply_cmd, probe_cmd, rollback_cmd

    def apply_target(
        self,
        target: RolloutTargetSpec,
        release: ReleaseArtifact,
        *,
        previous_good: str,
    ) -> ExecutionOutcome:
        apply_tpl, probe_tpl, rollback_tpl = self._require_commands(target.id)
        tokens = {
            "{version}": release.version,
            "{previous_good}": previous_good,
            "{target_id}": target.id,
            "{digest}": release.digest,
        }
        env = subprocess_env(
            {
                "TAU_ROLLOUT_TARGET_ID": target.id,
                "TAU_ROLLOUT_VERSION": release.version,
                "TAU_ROLLOUT_PREVIOUS_GOOD": previous_good,
                "TAU_ROLLOUT_DIGEST": release.digest,
            }
        )

        apply_ok, apply_detail = self._run_step(_substitute_argv(apply_tpl, tokens), env)
        if not apply_ok:
            rb_ok, rb_detail = self._run_step(_substitute_argv(rollback_tpl, tokens), env)
            return ExecutionOutcome(
                applied=False,
                probe_passed=False,
                detail=f"apply failed ({apply_detail}); rollback_ok={rb_ok} ({rb_detail})",
                rollback_succeeded=rb_ok,
            )

        probe_ok, probe_detail = self._run_step(_substitute_argv(probe_tpl, tokens), env)
        if probe_ok:
            return ExecutionOutcome(
                applied=True,
                probe_passed=True,
                detail=f"applied {release.version}; probe passed ({probe_detail})",
            )

        rb_ok, rb_detail = self._run_step(_substitute_argv(rollback_tpl, tokens), env)
        return ExecutionOutcome(
            applied=True,
            probe_passed=False,
            detail=f"probe failed ({probe_detail}); rollback_ok={rb_ok} ({rb_detail})",
            rollback_succeeded=rb_ok,
        )
