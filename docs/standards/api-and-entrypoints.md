---
id: standard-api-and-entrypoints
kind: standard
status: active
title: Resource-Oriented APIs and Declarative Entrypoints
applies_to: repo
depends_on:
  - adr-0003
  - principle-engineering
---

# Standard: Resource-Oriented APIs & Declarative Entrypoints

> Terms updated by TEP-0003 (#209): `ci.run` and `ci.stats` → `ci.telemetry`, `chatgpt.auth` → `chatgpt.session`, `app/<resource>.py` → `app/<resource>/__init__.py`, `bus.run` → `bus.trigger_run`, `hook` → `mail.hook`, run log → trigger run log.

Every `tool` and `service` in `tau` exposes a **library-first, transport-agnostic API** in `app/` and wires inbound surfaces (CLI, TUI, HTTP, MCP, control socket) as thin, declarative files in `entrypoints/`.

## 1. Layer Flow & Mechanical Boundary

```text
entrypoints/  ──►  app/  ──►  adapters/  ──►  domain/  ──►  contracts/
(UI/CLI/HTTP)    (actions)   (outbound IO)    (pure)       (types/ports/errors)
```

- **`app/` (Application / Action Layer):** Composes `adapters/` and `domain/` into named, resource-oriented actions. Owns session/resource lifecycles, adapter sequencing, and typed return values. **Zero** `argparse`, `print()`, `input()`, `sys.exit`, or ANSI formatting.
- **`entrypoints/` (Inbound Surfaces):** Strictly declarative. Enforced by `import-linter` (and equivalent runtime boundary gates): **`entrypoints/` must never import `adapters/` or raw IO libraries directly.**

## 2. Resource-Oriented Naming (`<resource>.<verb>` & `<namespace>.<resource>.<verb>`)

Organize `app/` by resource first, then use a verb from the registry, `schemas/vocabulary.cue` (rendered in [GLOSSARY.md](../../GLOSSARY.md#verbs)):

- **Prefer:** `chatgpt.conversation.list(...)`, `chatgpt.conversation.export(...)`, `release.plan(...)`
- **Avoid:** flat `list_conversations(...)`, `search_conversations(...)`, `export_conversation(...)`

Because verb semantics are uniform across namespaces, `contracts/` protocols (`Listable`, `Searchable`, `Exporter`) and CLI/HTTP/MCP mappings stay predictable and reusable.

### Namespace Grouping & Nesting Rules

- **Top-level by default (`app/<resource>/__init__.py` → `<resource>.<verb>`):** Use top-level resource packages for repo/platform-wide, unambiguous nouns (`docs.check`, `repo.get`, `pr.merge`, `release.plan`).
- **Nest one level (`app/<namespace>/<resource>.py` → `<namespace>.<resource>.<verb>`):** Nest under a namespace folder when a tool owns 2+ coupled resources sharing a session/config **or** uses generic nouns (`session`, `conversation`, `account`, `sync`) that would collide across tools (e.g., `app/chatgpt/session.py` and `app/chatgpt/conversation.py`).
- **Max depth = 2:** Never nest deeper than `<namespace>/<resource>` (no `app/integrations/providers/openai/v1/...`). Split by sibling resources instead of deeper hierarchies (*Minimize Reader Load*).

## 3. The Four Allowed Responsibilities of an Entrypoint

Every line in an entrypoint (`entrypoints/<tool>.py`) must belong to one of four buckets:

1. **Declarative command/option definition** (subcommands, flags, help text, `--json`, `--non-interactive`).
2. **Command-to-action dispatch** (parse args → call `app.<resource>.<verb>(...)`).
3. **Output & prompt rendering** (human text vs. structured `--json` / JSONL on `stdout`; prompts/progress on `stderr`).
4. **Error boundary** (translate typed `contracts/` errors to exit codes or HTTP/RPC status codes).

## 4. Interactivity & Streaming Without Coupling `app/` to a TTY

- **Disambiguation:** Expose composable primitives (`conversation.search(...)` + `conversation.export(id, ...)`) or raise a structured error (e.g., `AmbiguousMatchError(matches=...)`). The CLI catches it to prompt on a TTY (or exit `2` with `--non-interactive`); Python/HTTP/MCP callers handle it natively.
- **Interactive auth / confirmation:** Default to non-interactive fail-fast in `app/`; accept an optional UI callback/port (e.g., `on_auth_required`) that the CLI injects when running on a TTY.
- **Long-running progress:** Yield typed `ProgressEvent` values or accept a typed progress callback rather than calling `print()`.

## 5. Good vs. Bad Example (`chatgpt-export`)

**Bad — orchestration leaked into `entrypoints/`:**

```python
# py/tau/entrypoints/chatgpt_export.py (FORBIDDEN by import-linter)
from tau.adapters.cdp import BrowserSession, CdpClient
from tau.adapters.chatgpt_cdp import list_conversations

def _run_list(args):
    with BrowserSession(...) as browser, CdpClient(...) as cdp:
        items = list_conversations(cdp, token, archived=args.archived)
        for item in items:
            print(item.title)
```

**Good — `app/` owns the action; `entrypoints/` is declarative:**

```python
# py/tau/app/chatgpt/conversation.py
def list(session: SessionConfig, *, archived: bool = False, query: str | None = None) -> tuple[ConversationSummary, ...]:
    ...  # composes BrowserSession + CdpClient + chatgpt_cdp + domain filtering; returns typed tuple

# py/tau/entrypoints/chatgpt_export.py
from tau.app.chatgpt import conversation
from tau.contracts.chatgpt import AuthRequiredError, SessionConfig

def _cmd_list(args: argparse.Namespace) -> int:
    items = conversation.list(_session_from_args(args), archived=args.archived, query=args.search)
    _render_conversations(items, as_json=args.json)
    return EXIT_OK
```

## 6. The tau API Model

Every action in tau, as `<namespace>.<resource>.<verb>`. The CLI is derived from it mechanically (`tau <namespace> <resource> <verb>`, TEP-0003 C4), with no alias for any other form. Every log exports as JSONL. Every `export` of a log takes the same log query: `--since/--until` or `--after/--through` (span), `--topic <pattern>`, `--trace <id>` (everything one event set off), `--jq <expr>` (per-entry filter or projection, as in `gh --jq`), and `--follow`.

| Namespace.resource | Verbs |
| :--- | :--- |
| `repo` | `get` |
| `repo.git_hook` | `run` |
| `docs` | `check`; `docs.index` `render`; `docs.glossary` `render` |
| `ci.telemetry` | `list`, `create`, `export` (telemetry log, JSONL) |
| `pr` | `check` (gates, read-only), `ready`, `merge` |
| `release` | `plan`, `build`; `release.formula` `render` |
| `config` | `get`, `list`, `check` |
| `channel` | `get`, `list`, `update` |
| `chatgpt.session` | `login`, `check` |
| `chatgpt.conversation` | `list`, `search`, `export` (`format=json\|bundle`) |
| `chatgpt.bundle` | `create` |
| `bus.member` | `join`, `leave`, `get`, `list` |
| `bus.label` | `get` |
| `bus.subscription` | `create`, `delete`, `list` |
| `bus.message` | `publish`, `send`, `export` (message log, JSONL) |
| `bus.inbox` | `drain`, `watch` |
| `bus.state` | `get`, `update` (Merge Patch + CAS), `list`, `export` (history, JSONL) |
| `bus.trigger` | `create`, `delete`, `list`, `run` (one trigger run) |
| `bus.trigger_run` | `list`, `export` (trigger run log, JSONL) |
| `bus.server` | `render` (this host's hub or leaf server config) |
| `mail` | `get` (the mailbox) |
| `mail.hook` | `run` (harness JSON in → decision out) |
| `mail.hook_decision` | `export` (hook decision log, JSONL) |

Identity is an argument: each `bus.*` action takes the acting member, resolved once per process from the terminal (a pane) or derived from the host (the trigger runner).

### Error Kinds and Exit Codes

| Exit | Error kind (`contracts/`) | Examples |
| :---: | :--- | :--- |
| `0` | — | Success; `watch` found something waiting. |
| `1` | `Failure` | Unexpected or backing-service error (NATS down, `gh` failed). |
| `2` | `InvalidInput` | Bad arguments, topic, label, config value, patch. |
| `3` | `NotYet` | `watch` timed out with nothing waiting. |
| `4` | `Conflict` | Label taken, gate refused (no current approval), stale write after retries, hop limit reached. |
| `5` | `NotFound` | No such key, doc, conversation, or address holder. |
| `6` | `AuthRequired` | Missing or expired credentials (ChatGPT, NATS, GitHub). |

### Output

Every command that returns data prints human text by default and JSON with `--json`; streams and exported logs are JSONL. Data goes to stdout; prompts, progress and errors go to stderr.

## 7. Polyglot Mapping

- **Python (`py/`):** `tau/{contracts,domain,adapters,app,entrypoints}/` (`import-linter` forbids `entrypoints -> adapters`).
- **Rust (`rs/`):** Public library API in `src/lib.rs` (`app` module) + thin binaries in `src/bin/*.rs`.
- **Elixir (`ex/`):** Phoenix-style Context modules (`app`) + thin `Mix.Tasks` / controllers (`entrypoints`).
- **JS / Bun (`js/`):** `src/{contracts,domain,adapters,app,entrypoints}/` (`dependency-cruiser` forbids `entrypoints -> adapters`).
