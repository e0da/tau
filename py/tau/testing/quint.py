"""Persistent per-worker Quint test runner for tau and overlays."""

from __future__ import annotations

import atexit
import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

_VALID_BACKENDS = frozenset({"rust", "typescript"})
_CI_TRUTHY = frozenset({"1", "true", "yes"})
_CLI_COMMANDS_REL = Path("node_modules/@informalsystems/quint/dist/src/cliCommands.js")
_WORKER_SCRIPT = Path(__file__).resolve().parent / "_quint_session.cjs"


@dataclass(frozen=True, slots=True)
class QuintResult:
    """Outcome of a single Quint typecheck, simulation, or test invocation."""

    ok: bool
    status: str
    stdout: str
    stderr: str
    error: str | None = None
    passed: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    ignored: tuple[str, ...] = ()
    cache_hit: bool = False


def _process_environ() -> Mapping[str, str]:
    os_mod = sys.modules.get("os")
    if os_mod is None:
        return {}
    return cast(Mapping[str, str], getattr(os_mod, "environ", {}))


def _has_cached_rust_evaluator(home: Path) -> bool:
    quint_dir = home / ".quint"
    if not quint_dir.is_dir():
        return False
    return any(quint_dir.glob("rust-evaluator-*/quint_evaluator*"))


def quint_backend(
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Literal["rust", "typescript"]:
    """Select the Quint evaluator backend (`rust` or `typescript`).

    Respects `TAU_QUINT_BACKEND` if set. Otherwise auto-selects `rust` when a cached
    `~/.quint/rust-evaluator-*/quint_evaluator*` binary exists, fails loudly in CI when
    the Rust evaluator cache is absent, and falls back to `typescript` locally.
    """
    environ = _process_environ() if env is None else env
    override = environ.get("TAU_QUINT_BACKEND", "").strip().lower()
    if override:
        if override not in _VALID_BACKENDS:
            raise ValueError(
                f"Invalid TAU_QUINT_BACKEND={override!r}; expected 'rust' or 'typescript'."
            )
        return cast(Literal["rust", "typescript"], override)

    resolved_home = Path.home() if home is None else home
    if _has_cached_rust_evaluator(resolved_home):
        return "rust"

    if environ.get("CI", "").strip().lower() in _CI_TRUTHY:
        raise RuntimeError(
            "Quint Rust evaluator cache is missing in CI "
            f"(expected {resolved_home / '.quint' / 'rust-evaluator-*' / 'quint_evaluator*'}). "
            "Restore ~/.quint or run `quint run --backend=rust` during CI warmup."
        )
    return "typescript"


def _find_quint_binary() -> Path:
    found = shutil.which("quint")
    if found:
        return Path(found)
    mise = shutil.which("mise")
    if mise:
        proc = subprocess.run(
            [mise, "which", "quint"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip())
    raise FileNotFoundError("Could not locate `quint` binary on PATH or via `mise which quint`.")


def _find_node_binary() -> Path:
    found = shutil.which("node")
    if found:
        return Path(found)
    mise = shutil.which("mise")
    if mise:
        proc = subprocess.run(
            [mise, "which", "node"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip())
    raise FileNotFoundError("Could not locate `node` binary on PATH or via `mise which node`.")


def resolve_quint_cli_commands(quint_bin: Path | None = None) -> Path:
    """Resolve `@informalsystems/quint/dist/src/cliCommands.js` from a `quint` binary path.

    Walks ancestors of BOTH `quint_bin` and `quint_bin.resolve()` so Linux non-symlink
    `node_modules/.bin/quint` wrappers (and mise shims) resolve reliably.
    """
    binary = _find_quint_binary() if quint_bin is None else Path(quint_bin)
    roots: list[Path] = []
    for candidate in (binary, binary.resolve()):
        for ancestor in (candidate.parent, *candidate.parent.parents):
            if ancestor not in roots:
                roots.append(ancestor)
            lib_dir = ancestor / "lib"
            if lib_dir not in roots:
                roots.append(lib_dir)

    for root in roots:
        target = root / _CLI_COMMANDS_REL
        if target.is_file():
            return target

    raise FileNotFoundError(
        f"Could not locate {_CLI_COMMANDS_REL} from quint binary {binary} "
        f"(resolved: {binary.resolve()})."
    )


def spec_dir_content_hash(spec_path: Path | str) -> str:
    """Compute a deterministic SHA-256 hash over all `.qnt` files in `spec_path`'s directory."""
    spec_dir = Path(spec_path).resolve().parent
    digest = hashlib.sha256()
    for qnt_file in sorted(spec_dir.glob("*.qnt")):
        digest.update(qnt_file.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(qnt_file.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def quint_spells_dir() -> Path:
    """Resolve the shared Quint spells directory in-repo or from packaged `tau/_quint_spells/`."""
    tau_pkg_dir = Path(__file__).resolve().parents[1]
    repo_spells = tau_pkg_dir.parents[1] / "models" / "spells"
    if repo_spells.is_dir():
        return repo_spells
    packaged_spells = tau_pkg_dir / "_quint_spells"
    if packaged_spells.is_dir():
        return packaged_spells
    raise FileNotFoundError(
        "Could not locate tau Quint spells directory "
        f"(checked {repo_spells} and {packaged_spells})."
    )


def find_vendored_spell_duplicates(repo_models_dir: Path) -> list[tuple[Path, str]]:
    """Flag any `.qnt` file under `repo_models_dir` duplicating a tau spell by content SHA-256."""
    spells_dir = quint_spells_dir().resolve()
    spell_hashes: dict[str, str] = {
        hashlib.sha256(spell_file.read_bytes()).hexdigest(): spell_file.name
        for spell_file in sorted(spells_dir.glob("*.qnt"))
    }
    if not spell_hashes or not repo_models_dir.is_dir():
        return []

    duplicates: list[tuple[Path, str]] = []
    for qnt_file in sorted(repo_models_dir.rglob("*.qnt")):
        resolved = qnt_file.resolve()
        if resolved.parent == spells_dir:
            continue
        file_hash = hashlib.sha256(resolved.read_bytes()).hexdigest()
        matched_spell = spell_hashes.get(file_hash)
        if matched_spell is not None:
            duplicates.append((qnt_file, matched_spell))
    return duplicates


class QuintSession:
    """Persistent Node.js worker talking JSON-lines to `@informalsystems/quint`."""

    def __init__(
        self,
        *,
        quint_bin: Path | None = None,
        node_bin: Path | None = None,
    ) -> None:
        self._quint_bin = quint_bin
        self._node_bin = node_bin
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        cli_commands = resolve_quint_cli_commands(self._quint_bin)
        node = _find_node_binary() if self._node_bin is None else Path(self._node_bin)
        self._proc = subprocess.Popen(
            [str(node), str(_WORKER_SCRIPT), str(cli_commands)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        return self._proc

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        proc = self._ensure_started()
        if proc.stdin is None or proc.stdout is None:
            raise RuntimeError("Quint session worker pipes are not attached.")
        self._req_id += 1
        req = {"id": self._req_id, **payload}
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        if not line:
            stderr_out = proc.stderr.read() if proc.stderr is not None else ""
            self.close()
            raise RuntimeError(
                f"Quint session worker exited unexpectedly (rc={proc.returncode}): {stderr_out}"
            )
        return cast(dict[str, Any], json.loads(line))

    def warmup(self, specs: Sequence[Path | str]) -> dict[str, Any]:
        """Parse and typecheck a batch of `.qnt` specs into the worker's in-memory cache."""
        entries = [
            {
                "path": str(Path(spec).resolve()),
                "hash": spec_dir_content_hash(spec),
            }
            for spec in specs
        ]
        return self._request({"op": "warmup", "specs": entries})

    def typecheck(self, spec_path: Path | str) -> QuintResult:
        """Parse and typecheck a `.qnt` spec (cached by directory content hash)."""
        resolved = Path(spec_path).resolve()
        resp = self._request(
            {
                "op": "typecheck",
                "path": str(resolved),
                "hash": spec_dir_content_hash(resolved),
            }
        )
        return _to_result(resp)

    def run_invariant(  # noqa: PLR0913
        self,
        spec_path: Path | str,
        *,
        invariant: str,
        main: str | None = None,
        init: str | None = None,
        step: str | None = None,
        max_samples: int = 1000,
        max_steps: int = 20,
        seed: str | int | None = None,
        backend: str | None = None,
        verbosity: int = 1,
    ) -> QuintResult:
        """Run the Quint simulator against `invariant`."""
        resolved = Path(spec_path).resolve()
        resp = self._request(
            {
                "op": "run",
                "path": str(resolved),
                "hash": spec_dir_content_hash(resolved),
                "invariant": invariant,
                "main": main,
                "init": init,
                "step": step,
                "maxSamples": max_samples,
                "maxSteps": max_steps,
                "seed": seed,
                "backend": quint_backend() if backend is None else backend,
                "verbosity": verbosity,
            }
        )
        return _to_result(resp)

    def run_test(  # noqa: PLR0913
        self,
        spec_path: Path | str,
        *,
        main: str | None = None,
        match: str | None = None,
        max_samples: int = 1000,
        seed: str | int | None = None,
        backend: str | None = None,
        verbosity: int = 1,
    ) -> QuintResult:
        """Run Quint unit tests (`quint test`) on `spec_path`."""
        resolved = Path(spec_path).resolve()
        resp = self._request(
            {
                "op": "test",
                "path": str(resolved),
                "hash": spec_dir_content_hash(resolved),
                "main": main,
                "match": match,
                "maxSamples": max_samples,
                "seed": seed,
                "backend": quint_backend() if backend is None else backend,
                "verbosity": verbosity,
            }
        )
        return _to_result(resp)

    def close(self) -> None:
        """Terminate the persistent Node.js worker if running."""
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    def __enter__(self) -> QuintSession:
        self._ensure_started()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _to_result(resp: dict[str, Any]) -> QuintResult:
    return QuintResult(
        ok=bool(resp.get("ok", False)),
        status=str(resp.get("status", "error")),
        stdout=str(resp.get("stdout", "")),
        stderr=str(resp.get("stderr", "")),
        error=str(resp["error"]) if resp.get("error") is not None else None,
        passed=tuple(str(x) for x in cast(list[Any], resp.get("passed") or [])),
        failed=tuple(str(x) for x in cast(list[Any], resp.get("failed") or [])),
        ignored=tuple(str(x) for x in cast(list[Any], resp.get("ignored") or [])),
        cache_hit=bool(resp.get("cacheHit", False)),
    )


_default_session: QuintSession | None = None


def get_quint_session() -> QuintSession:
    """Return the process-wide persistent `QuintSession` (created lazily)."""
    global _default_session
    if _default_session is None:
        _default_session = QuintSession()
        atexit.register(_default_session.close)
    return _default_session


def warmup_quint_specs(specs: Sequence[Path | str]) -> dict[str, Any]:
    """Warm up the default `QuintSession` with the given `.qnt` spec paths."""
    return get_quint_session().warmup(specs)


def typecheck_quint_spec(spec_path: Path | str) -> QuintResult:
    """Typecheck a `.qnt` spec using the default `QuintSession`."""
    return get_quint_session().typecheck(spec_path)


def run_quint_invariant(  # noqa: PLR0913
    spec_path: Path | str,
    *,
    invariant: str,
    main: str | None = None,
    init: str | None = None,
    step: str | None = None,
    max_samples: int = 1000,
    max_steps: int = 20,
    seed: str | int | None = None,
    backend: str | None = None,
    verbosity: int = 1,
) -> QuintResult:
    """Run a Quint invariant check using the default `QuintSession`."""
    return get_quint_session().run_invariant(
        spec_path,
        invariant=invariant,
        main=main,
        init=init,
        step=step,
        max_samples=max_samples,
        max_steps=max_steps,
        seed=seed,
        backend=backend,
        verbosity=verbosity,
    )


def run_quint_test(  # noqa: PLR0913
    spec_path: Path | str,
    *,
    main: str | None = None,
    match: str | None = None,
    max_samples: int = 1000,
    seed: str | int | None = None,
    backend: str | None = None,
    verbosity: int = 1,
) -> QuintResult:
    """Run Quint tests using the default `QuintSession`."""
    return get_quint_session().run_test(
        spec_path,
        main=main,
        match=match,
        max_samples=max_samples,
        seed=seed,
        backend=backend,
        verbosity=verbosity,
    )
