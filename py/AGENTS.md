# AGENTS.md — Python Workspace (`py/`)

Managed by `mise` → `uv` → Python. Add/remove deps via `uv --directory py add ...` (never hand-edit `uv.lock`).

## Layout & Boundaries

- Flat Python monorepo at `py/tau/{domain,contracts,adapters,entrypoints}/` with tests at `py/tests/` (`tau` is the monolithic platform/governance CLI; standalone programs like `chatgpt-export` are thin files under `py/tau/entrypoints/` exposed in `[project.scripts]`). No `py/packages/` directory.
- `import-linter` enforces `entrypoints → adapters → domain → contracts` and forbids raw IO (`os`, `subprocess`, `urllib`, `http`, `socket`, `httpx`, `websockets`) in `domain/`.
- Tests target deep module seams (Red→Green, ≥90% `domain/` branch coverage).

## Modeling & Style Conventions

- **Data models:** Default to `@dataclass(frozen=True, slots=True)` with `tuple[...]` (not `list[...]`) in `domain/` and `contracts/`. Parse untrusted external payloads once at the trust boundary (`adapters/`); use `pydantic` there only when manual narrowing becomes boilerplate.
- **Seams & closed sets:** Prefer `typing.Protocol` over `abc.ABC` for adapter seams (placed in `contracts/`). Use `Literal[...]` or `StrEnum` for closed state sets.
- **Errors, paths, time & CLI:** Place domain/port error types in `contracts/` and map to exit codes only in `entrypoints/`. Always use `pathlib.Path`, timezone-aware `datetime.now(tz=UTC)`, `tau_core` for `Env`/`Config`/`Context`, stdlib `argparse` by default, and standalone `templates/*.tmpl` files loaded via `importlib.resources` in `adapters/`.

## Commands (from repo root)

- Format: `mise run fmt`
- Lint: `mise run lint`
- Typecheck (`basedpyright` strict): `mise run typecheck`
- Boundary check (`import-linter`): `mise run boundaries`
- Tests (`pytest` + `hypothesis`): `mise run test`
