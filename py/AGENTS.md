# AGENTS.md — Python Workspace (`py/`)

Managed by `mise` → `uv` → Python. Add/remove deps via `uv --directory py add ...` (never hand-edit `uv.lock`).

## Layout & Boundaries

- Packages live at `py/packages/<kebab-name>/src/<snake_name>/` with hexagonal layers: `domain/`, `contracts/`, `adapters/`, `entrypoints/` (create only layers a package uses).
- `import-linter` enforces that `domain/` never imports `adapters/` or `entrypoints/` (and never reads `os.environ` or performs raw IO).
- Tests live at `py/packages/<kebab-name>/tests/` and test behavior at deep module seams (Red→Green, ≥90% `domain/` branch coverage).

## Modeling & Style Conventions

- **Data models:** Default to `@dataclass(frozen=True, slots=True)` with `tuple[...]` (not `list[...]`) for collections in `domain/` and `contracts/`. Use `pydantic` only at `adapters/`/`contracts/` boundaries when validating complex untrusted external payloads where manual narrowing becomes boilerplate; use `TypedDict` only for shallow structural dicts.
- **Seams & closed sets:** Prefer `typing.Protocol` over `abc.ABC` for adapter seams so tests pass plain fakes. Use `Literal[...]` or `StrEnum` for closed state sets instead of bare `str`.
- **Errors, paths, time & CLI:** Raise typed exceptions and map to exit codes only in `entrypoints/`. Always use `pathlib.Path` (never `os.path`) and timezone-aware `datetime.now(tz=UTC)`. Default to stdlib `argparse` for CLIs, and standalone `templates/*.tmpl` files loaded via `importlib.resources` in `adapters/` (see [docs/standards/formats.md](../docs/standards/formats.md)).

## Commands (from repo root)

- Format: `mise run fmt`
- Lint: `mise run lint`
- Typecheck (`basedpyright` strict): `mise run typecheck`
- Boundary check (`import-linter`): `mise run boundaries`
- Tests (`pytest` + `hypothesis`): `mise run test`
