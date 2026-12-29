"""Pure assurance gate planner and content-addressed scoped gate model (TEP-1, #791)."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

GateTier = Literal["T1", "T2"]
GateHook = Literal["pre-commit", "pre-push"]
Blobs = Mapping[str, str]

ALL_CHECKS: tuple[str, ...] = (
    "docs:check",
    "ci:lint",
    "lint",
    "typecheck",
    "boundaries",
    "test",
    "mutate",
)

_CHECK_ARGV: dict[str, tuple[str, ...]] = {
    "docs:check": ("mise", "run", "docs:check"),
    "ci:lint": ("mise", "run", "ci:lint"),
    "lint": ("mise", "run", "lint"),
    "typecheck": ("mise", "run", "typecheck"),
    "boundaries": ("mise", "run", "boundaries"),
    "test": ("mise", "run", "test"),
    "mutate": ("mise", "run", "mutate"),
}

_INFRA_FILES: frozenset[str] = frozenset({"mise.toml", "lefthook.yml", ".gitleaks.toml"})

GLOBAL_GATE_FILES: frozenset[str] = frozenset(
    {
        "mise.toml",
        "lefthook.yml",
        "lefthook-tau.yml",
        ".gitleaks.toml",
        "py/pyproject.toml",
        "py/uv.lock",
    }
)

GATE_SELF_PATHS: tuple[str, ...] = (
    "py/tau/domain/gate.py",
    "py/tau/contracts/gate_runner.py",
    "py/tau/adapters/gate_runner/",
    "py/tau/app/gate/__init__.py",
)

_REPO_REQUIRED_FILES: frozenset[str] = frozenset(
    {
        "LICENSE",
        "README.md",
        "AGENTS.md",
        "GLOSSARY.md",
        ".editorconfig",
        ".gitignore",
        "CLAUDE.md",
    }
)

_PYTHON_CHECK_NAMES: tuple[str, ...] = (
    "py:format",
    "py:lint",
    "py:typecheck",
    "py:boundaries",
    "py:test",
)

_ELIXIR_CHECK_NAMES: tuple[str, ...] = (
    "ex:compile",
    "ex:format",
    "ex:credo",
    "ex:test",
)


@dataclass(frozen=True, slots=True)
class GateCheck:
    """One check selected by `plan_gate`."""

    name: str
    argv: tuple[str, ...]
    scope: str


@dataclass(frozen=True, slots=True)
class GatePlan:
    """Deterministic, side-effect-free assurance plan for a set of changed files."""

    tier: GateTier
    changed_files: tuple[str, ...]
    checks: tuple[GateCheck, ...]
    skipped: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ScopedCheck:
    """One content-addressed check with its exact input closure and command."""

    name: str
    target: str
    argv: tuple[str, ...]
    inputs: frozenset[str]
    scope: str
    cwd_rel: str = "."


@dataclass(frozen=True, slots=True)
class ScopedGatePlan:
    """Deterministic affected-scope check plan for a hook invocation."""

    hook: GateHook
    changed_files: tuple[str, ...]
    checks: tuple[ScopedCheck, ...]
    skipped: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    """Execution or cache-hit outcome for one `ScopedCheck`."""

    name: str
    target: str
    key: str
    status: Literal["cached", "passed", "failed"]
    elapsed_s: float = 0.0


@dataclass(frozen=True, slots=True)
class GateRunReport:
    """Structured result of running a content-addressed scoped gate."""

    hook: GateHook
    passed: bool
    changed_files: tuple[str, ...]
    outcomes: tuple[CheckOutcome, ...]
    skipped: tuple[tuple[str, str], ...]
    stale_inputs: tuple[str, ...] = ()
    elapsed_s: float = 0.0


def _classify_one(path: str) -> tuple[str, ...]:
    if path in _INFRA_FILES:
        result: tuple[str, ...] = ("infra",)
    elif path.startswith(".github/workflows/"):
        result = ("workflows",)
    elif path.startswith("schemas/"):
        result = ("schemas",)
    elif path.startswith("docs/") or path.endswith(".md"):
        result = ("docs",)
    elif path.startswith("py/tau/domain/") and path.endswith(".py"):
        result = ("python", "domain")
    elif path.startswith("py/") or path in ("pyproject.toml", "uv.lock"):
        result = ("python",)
    else:
        result = ("unknown",)
    return result


def _classify(files: Sequence[str]) -> set[str]:
    buckets: set[str] = set()
    for raw in files:
        if path := raw.strip().removeprefix("./"):
            buckets.update(_classify_one(path))
    return buckets


def plan_gate(changed_files: Sequence[str], *, tier: GateTier = "T1") -> GatePlan:
    """Select the minimal sound set of checks for `changed_files` at `tier`.

    Infra (`mise.toml`, `lefthook.yml`, `.gitleaks.toml`) and unrecognized paths widen
    conservatively to all core checks (TEP-1).
    """
    normalized = tuple(f.strip().removeprefix("./") for f in changed_files if f.strip())
    buckets = _classify(normalized)
    widen = "infra" in buckets or "unknown" in buckets

    selected: list[GateCheck] = []
    skipped: list[tuple[str, str]] = []

    def decide(name: str, run: bool, scope: str, skip_reason: str) -> None:
        if run:
            selected.append(GateCheck(name=name, argv=_CHECK_ARGV[name], scope=scope))
        else:
            skipped.append((name, skip_reason))

    run_docs = widen or "docs" in buckets or "schemas" in buckets
    decide(
        "docs:check",
        run_docs,
        "widen" if widen else ("schemas" if "schemas" in buckets else "docs"),
        "no docs or schema files changed",
    )

    run_ci_lint = "workflows" in buckets or "infra" in buckets
    decide(
        "ci:lint",
        run_ci_lint,
        "infra" if "infra" in buckets else "workflows",
        "no workflow files changed",
    )

    run_python = widen or "python" in buckets or "schemas" in buckets
    py_scope = "widen" if widen else ("schemas" if "schemas" in buckets else "python")
    for name in ("lint", "typecheck", "boundaries", "test"):
        decide(name, run_python, py_scope, "no python or schema files changed")

    run_mutate = "domain" in buckets
    decide("mutate", run_mutate, "changed-domain", "no domain modules changed")

    return GatePlan(
        tier=tier,
        changed_files=normalized,
        checks=tuple(selected),
        skipped=tuple(skipped),
    )


def _is_gate_self(path: str) -> bool:
    return any(
        path == prefix or (prefix.endswith("/") and path.startswith(prefix))
        for prefix in GATE_SELF_PATHS
    )


def _is_model_test(path: str) -> bool:
    return path.startswith("py/tests/") and ("model" in path or "itf_replay" in path)


def _global_inputs(blobs: Blobs) -> frozenset[str]:
    return frozenset(p for p in blobs if p in GLOBAL_GATE_FILES or _is_gate_self(p))


def _all_scoped_checks(blobs: Blobs) -> tuple[ScopedCheck, ...]:
    own = _global_inputs(blobs)
    paths = blobs.keys()
    py_files = frozenset(p for p in paths if p.startswith("py/"))
    ex_files = frozenset(p for p in paths if p.startswith("ex/"))
    schema_files = frozenset(p for p in paths if p.startswith("schemas/"))
    model_files = frozenset(p for p in paths if p.startswith("models/"))
    docs_files = frozenset(
        p for p in paths if p.startswith("docs/") or p.endswith(".md") or p == ".markdownlint.json"
    )
    workflow_files = frozenset(p for p in paths if p.startswith(".github/workflows/"))
    model_py = frozenset(p for p in paths if p.startswith("py/tau/domain/") or _is_model_test(p))
    token_files = frozenset(
        p
        for p in paths
        if p
        in {"schemas/design_tokens.cue", "py/tau_dev/design_tokens.py", "ex/priv/static/tokens.css"}
    )
    repo_files = frozenset(
        p for p in paths if p in _REPO_REQUIRED_FILES or p == "py/tau_dev/repo_tasks.py"
    )
    py_domain_files = frozenset(
        p for p in paths if p.startswith("py/tau/domain/") and p.endswith(".py")
    )
    ex_domain_files = frozenset(
        p for p in paths if p.startswith("ex/lib/tau/domain/") and p.endswith(".ex")
    )
    models_coverage = frozenset(p for p in paths if p == "py/tau_dev/models_coverage.py")
    hygiene_test = frozenset(p for p in paths if p == "py/tests/test_test_hygiene_policy.py")
    repo_tasks = frozenset(p for p in paths if p == "py/tau_dev/repo_tasks.py")

    return (
        ScopedCheck(
            name="lock:check",
            target="mise:lock:check",
            argv=("mise", "run", "lock:check"),
            inputs=own,
            scope="root",
        ),
        ScopedCheck(
            name="schemas:export",
            target="mise:schemas:export",
            argv=("mise", "run", "schemas:export"),
            inputs=own | schema_files | repo_tasks,
            scope="schemas",
        ),
        ScopedCheck(
            name="tokens:check",
            target="mise:tokens:check",
            argv=("mise", "run", "tokens:check"),
            inputs=own | token_files,
            scope="tokens",
        ),
        ScopedCheck(
            name="docs:check",
            target="mise:docs:check",
            argv=("mise", "run", "docs:check"),
            inputs=(
                own
                | docs_files
                | schema_files
                | model_files
                | py_domain_files
                | ex_domain_files
                | models_coverage
            ),
            scope="docs",
        ),
        ScopedCheck(
            name="ci:lint",
            target="mise:ci:lint",
            argv=("mise", "run", "ci:lint"),
            inputs=own | workflow_files | hygiene_test,
            scope="workflows",
        ),
        ScopedCheck(
            name="py:format",
            target="py:ruff-format",
            argv=(
                "mise",
                "exec",
                "--",
                "uv",
                "--directory",
                "py",
                "run",
                "ruff",
                "format",
                "--check",
                ".",
            ),
            inputs=own | py_files,
            scope="py",
        ),
        ScopedCheck(
            name="py:lint",
            target="py:ruff-check",
            argv=("mise", "exec", "--", "uv", "--directory", "py", "run", "ruff", "check", "."),
            inputs=own | py_files,
            scope="py",
        ),
        ScopedCheck(
            name="py:typecheck",
            target="py:basedpyright",
            argv=("mise", "exec", "--", "uv", "--directory", "py", "run", "basedpyright"),
            inputs=own | py_files | schema_files,
            scope="py",
        ),
        ScopedCheck(
            name="py:boundaries",
            target="py:lint-imports",
            argv=("mise", "exec", "--", "uv", "--directory", "py", "run", "lint-imports"),
            inputs=own | py_files,
            scope="py",
        ),
        ScopedCheck(
            name="py:test",
            target="py:pytest-unit",
            argv=(
                "mise",
                "exec",
                "--",
                "uv",
                "--directory",
                "py",
                "run",
                "pytest",
                "-n",
                "auto",
                "-q",
                "-k",
                "not model and not itf_replay",
            ),
            inputs=own | py_files | schema_files,
            scope="py",
        ),
        ScopedCheck(
            name="model:check",
            target="py:pytest-model",
            argv=(
                "mise",
                "exec",
                "--",
                "uv",
                "--directory",
                "py",
                "run",
                "pytest",
                "-n",
                "auto",
                "-q",
                "-k",
                "model or itf_replay",
            ),
            inputs=own | model_files | schema_files | model_py,
            scope="models",
        ),
        ScopedCheck(
            name="ex:compile",
            target="mise:ex:compile",
            argv=("mise", "run", "ex:compile"),
            inputs=own | ex_files | schema_files,
            scope="ex",
        ),
        ScopedCheck(
            name="ex:format",
            target="ex:mix-format",
            argv=("mise", "exec", "--", "mix", "format", "--check-formatted"),
            inputs=own | ex_files,
            scope="ex",
            cwd_rel="ex",
        ),
        ScopedCheck(
            name="ex:credo",
            target="ex:mix-credo",
            argv=("mise", "exec", "--", "mix", "credo", "--strict"),
            inputs=own | ex_files,
            scope="ex",
            cwd_rel="ex",
        ),
        ScopedCheck(
            name="ex:test",
            target="ex:mix-test",
            argv=("mise", "exec", "--", "mix", "test"),
            inputs=own | ex_files | schema_files,
            scope="ex",
            cwd_rel="ex",
        ),
        ScopedCheck(
            name="repo:files",
            target="repo:check-files",
            argv=(
                "mise",
                "exec",
                "--",
                "uv",
                "--directory",
                "py",
                "run",
                "python",
                "-m",
                "tau_dev.repo_tasks",
                "check-files",
            ),
            inputs=own | repo_files,
            scope="repo",
        ),
    )


def _affected_for_py_path(path: str) -> set[str]:
    names = set(_PYTHON_CHECK_NAMES)
    if path == "py/tau_dev/design_tokens.py":
        names.add("tokens:check")
    if path == "py/tau_dev/repo_tasks.py":
        names.update({"schemas:export", "repo:files"})
    if path == "py/tau_dev/models_coverage.py":
        names.add("docs:check")
    if path == "py/tests/test_test_hygiene_policy.py":
        names.add("ci:lint")
    if path.startswith("py/tau/domain/") and path.endswith(".py"):
        names.update({"model:check", "docs:check"})
    if _is_model_test(path):
        names.add("model:check")
    return names


def _affected_for_ex_path(path: str) -> set[str]:
    names = set(_ELIXIR_CHECK_NAMES)
    if path == "ex/priv/static/tokens.css":
        names.add("tokens:check")
    if path.startswith("ex/lib/tau/domain/") and path.endswith(".ex"):
        names.add("docs:check")
    return names


def _affected_names_for_path(path: str, all_names: frozenset[str]) -> set[str]:
    if path in GLOBAL_GATE_FILES or _is_gate_self(path):
        return set(all_names)
    names: set[str] = set()
    if path.startswith("py/"):
        names.update(_affected_for_py_path(path))
    if path.startswith("ex/"):
        names.update(_affected_for_ex_path(path))
    names.update(_affected_non_code_path(path))
    return names or set(all_names)


def _affected_non_code_path(path: str) -> set[str]:
    names: set[str] = set()
    if path.startswith("schemas/"):
        names.update(
            {
                "schemas:export",
                "tokens:check",
                "docs:check",
                "model:check",
                *_PYTHON_CHECK_NAMES,
                *_ELIXIR_CHECK_NAMES,
            }
        )
    if path.startswith("models/"):
        names.update({"docs:check", "model:check"})
    if path.startswith("docs/") or path.endswith(".md") or path == ".markdownlint.json":
        names.add("docs:check")
    if path.startswith(".github/workflows/"):
        names.add("ci:lint")
    if path in _REPO_REQUIRED_FILES:
        names.add("repo:files")
    return names


def diff_blobs(base: Blobs, current: Blobs) -> tuple[str, ...]:
    """Return sorted repo-relative paths whose blob OID differs between `base` and `current`."""
    return tuple(
        sorted(path for path in base.keys() | current.keys() if base.get(path) != current.get(path))
    )


def compute_check_key(check: ScopedCheck, blobs: Blobs) -> str:
    """Compute sha256(name, target, sorted([(path, blob_oid)])) for one check and tree."""
    digest = hashlib.sha256(f"{check.name}\0{check.target}\0".encode())
    for path in sorted(check.inputs):
        blob = blobs.get(path, "-")
        digest.update(f"{path}\0{blob}\0".encode())
    return digest.hexdigest()


def find_stale_inputs(
    checks: Sequence[ScopedCheck],
    target_blobs: Blobs,
    worktree_blobs: Blobs,
) -> tuple[str, ...]:
    """Return sorted input paths of `checks` differing between `target_blobs` and `worktree_blobs`.

    Unions input closures derived from both `target_blobs` and `worktree_blobs` so untracked or
    unstaged files inside a pending check's scope are caught fail-closed.
    """
    pending_names = frozenset(check.name for check in checks)
    needed: set[str] = set()
    for check in checks:
        needed.update(check.inputs)
    for wt_check in _all_scoped_checks(worktree_blobs):
        if wt_check.name in pending_names:
            needed.update(wt_check.inputs)
    return tuple(sorted(p for p in needed if target_blobs.get(p) != worktree_blobs.get(p)))


def plan_scoped_gate(
    blobs: Blobs,
    changed_files: Sequence[str],
    *,
    hook: GateHook = "pre-commit",
) -> ScopedGatePlan:
    """Select affected checks and their content-addressed input closures for `hook`."""
    normalized = tuple(f.strip().removeprefix("./") for f in changed_files if f.strip())
    catalog = _all_scoped_checks(blobs)
    if hook == "pre-push":
        return ScopedGatePlan(hook=hook, changed_files=normalized, checks=catalog, skipped=())
    if not normalized:
        return ScopedGatePlan(
            hook=hook,
            changed_files=(),
            checks=(),
            skipped=tuple((c.name, "no files changed") for c in catalog),
        )
    all_names = frozenset(c.name for c in catalog)
    affected: set[str] = set()
    for path in normalized:
        affected.update(_affected_names_for_path(path, all_names))
    selected = tuple(c for c in catalog if c.name in affected)
    skipped = tuple(
        (c.name, "unaffected by changed paths") for c in catalog if c.name not in affected
    )
    return ScopedGatePlan(hook=hook, changed_files=normalized, checks=selected, skipped=skipped)


def gate_run_report_payload(report: GateRunReport) -> dict[str, object]:
    """Serialize `GateRunReport` to a deterministic JSON-compatible mapping."""
    return {
        "hook": report.hook,
        "passed": report.passed,
        "elapsed_s": round(report.elapsed_s, 3),
        "changed_files": list(report.changed_files),
        "stale_inputs": list(report.stale_inputs),
        "outcomes": [
            {
                "name": o.name,
                "target": o.target,
                "key": o.key,
                "status": o.status,
                "elapsed_s": round(o.elapsed_s, 3),
            }
            for o in report.outcomes
        ],
        "skipped": [{"name": name, "reason": reason} for name, reason in report.skipped],
    }


def format_gate_run_report(report: GateRunReport) -> str:
    """Format `GateRunReport` as concise human-readable text."""
    if report.stale_inputs:
        sample = ", ".join(report.stale_inputs[:5])
        if report.hook == "pre-commit":
            return (
                f"gate({report.hook}): working tree differs from staged index in {sample}; "
                "stage or stash before committing."
            )
        return (
            f"gate({report.hook}): working tree differs from HEAD in {sample}; "
            "commit or stash before pushing."
        )
    if not report.outcomes:
        return f"gate({report.hook}): 0 checks affected ({report.elapsed_s:.2f}s)"
    cached = sum(1 for o in report.outcomes if o.status == "cached")
    ran = len(report.outcomes) - cached
    lines = [
        f"gate({report.hook}): {'passed' if report.passed else 'failed'} "
        f"({ran} ran, {cached} cached, {len(report.skipped)} skipped, {report.elapsed_s:.2f}s)"
    ]
    for outcome in report.outcomes:
        lines.append(f"  {outcome.status:<6} {outcome.name:<14} ({outcome.elapsed_s:.2f}s)")
    return "\n".join(lines)
