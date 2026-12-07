# AGENTS.md — Python Workspace (`py/`)

Managed by `mise` → `uv` → Python. Add/remove deps via `uv --directory py add ...` (never hand-edit `uv.lock`).

## Layout & Boundaries

- Flat Python monorepo at `py/tau/{domain,contracts,adapters,app,entrypoints}/` with tests at `py/tests/` (`tau` is the monolithic platform/governance CLI; standalone programs like `chatgpt-export` are thin declarative files under `py/tau/entrypoints/` exposed in `[project.scripts]`). No `py/packages/` directory.
- `import-linter` enforces vertical hexagonal layers (`entrypoints → app → adapters → domain → contracts`), forbids `entrypoints` from importing `adapters` directly, forbids raw IO in `domain/`, enforces the two-wall env boundary (`os` fenced exclusively to `tau.adapters.env`; `tau.adapters.env` fenced exclusively to `tau.adapters.config`), fences third-party network libs (`httpx`, `websockets`) to `tau.adapters.cdp` (all with `unmatched_ignore_imports_alerting = "error"`), and enforces `independence` between `tau.entrypoints.*`.
- Tests target deep module seams (Red→Green, ≥90% `domain/` branch coverage).

## Modeling & Style Conventions

- **Data models:** Default to `@dataclass(frozen=True, slots=True)` with `tuple[...]` (not `list[...]`) in `domain/` and `contracts/`. Parse untrusted external payloads once at the trust boundary (`adapters/`); use `pydantic` there only when manual narrowing becomes boilerplate.
- **Seams & closed sets:** Prefer `typing.Protocol` over `abc.ABC` for adapter seams (placed in `contracts/`). Use `Literal[...]` or `StrEnum` for closed state sets.
- **Sync vs. Async (Sans-IO):** Keep `domain/`, `contracts/`, and `config.get(...)` reads strictly synchronous. Use `async`/`asyncio` only in IO `adapters/` and `entrypoints/` for concurrent-IO tools or `service` apps (`ContextVar` isolates `scope(...)` per `asyncio.Task`).
- **Errors, paths, time & CLI:** Place domain/port error types in `contracts/` and map to exit codes only in `entrypoints/`. Always use `pathlib.Path`, timezone-aware `datetime.now(tz=UTC)`, `tau` platform primitives (`tau.adapters.config`, `tau.domain.config`, `tau.domain.channels`—never import `tau.adapters.env` directly outside `tau.adapters.config`) for `Config`/`Context`, stdlib `argparse` by default, and standalone `templates/*.tmpl` files loaded via `importlib.resources` in `adapters/`.

## Commands (from repo root)

- Format: `mise run fmt`
- Lint: `mise run lint`
- Typecheck (`basedpyright` strict): `mise run typecheck`
- Boundary check (`import-linter`): `mise run boundaries`
- Tests (`pytest` + `hypothesis`): `mise run test`
