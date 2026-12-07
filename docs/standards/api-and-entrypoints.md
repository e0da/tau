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

Every `tool` and `service` in `tau` exposes a **library-first, transport-agnostic API** in `app/` and wires inbound surfaces (CLI, TUI, HTTP, MCP, control socket) as thin, declarative files in `entrypoints/`.

## 1. Layer Flow & Mechanical Boundary

```text
entrypoints/  ──►  app/  ──►  adapters/  ──►  domain/  ──►  contracts/
(UI/CLI/HTTP)    (actions)   (outbound IO)    (pure)       (types/ports/errors)
```

- **`app/` (Application / Action Layer):** Composes `adapters/` and `domain/` into named, resource-oriented actions. Owns session/resource lifecycles, adapter sequencing, and typed return values. **Zero** `argparse`, `print()`, `input()`, `sys.exit`, or ANSI formatting.
- **`entrypoints/` (Inbound Surfaces):** Strictly declarative. Enforced by `import-linter` (and equivalent runtime boundary gates): **`entrypoints/` must never import `adapters/` or raw IO libraries directly.**

## 2. Resource-Oriented Naming (`<resource>.<verb>` & `<domain>.<resource>.<verb>`)

Organize `app/` by domain noun/resource first, then use the canonical verbs from [GLOSSARY.md](../../GLOSSARY.md#standard-api-verb-vocabulary-appresourceverb) (`get`, `list`, `search`, `create`, `update`, `delete`, `check`, `plan`, `render`, `export`, `bundle`, `sync`, `login`):

- **Prefer:** `chatgpt.conversation.list(...)`, `chatgpt.conversation.export(...)`, `release.plan(...)`
- **Avoid:** flat `list_conversations(...)`, `search_conversations(...)`, `export_conversation(...)`

Because verb semantics are uniform across namespaces, `contracts/` protocols (`Listable`, `Searchable`, `Exporter`) and CLI/HTTP/MCP mappings stay predictable and reusable.

### Namespace Grouping & Nesting Rules

- **Flat by default (`app/<resource>.py` → `<resource>.<verb>`):** Use top-level resource modules for repo/platform-wide, unambiguous nouns (`docs.check`, `ci.stats`, `pr.merge`, `release.plan`).
- **Nest one level (`app/<domain>/<resource>.py` → `<domain>.<resource>.<verb>`):** Nest under a domain/provider folder when a tool owns 2+ coupled resources sharing a session/config **or** uses generic nouns (`auth`, `conversation`, `account`, `sync`) that would collide across tools (e.g., `app/chatgpt/auth.py` and `app/chatgpt/conversation.py`).
- **Max depth = 2:** Never nest deeper than `<domain>/<resource>` (no `app/integrations/providers/openai/v1/...`). Split by sibling resources instead of deeper hierarchies (*Minimize Reader Load*).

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

## 6. Candidate Use Cases Across `tau`

| Use Case | Archetype | `app/` Namespaces & Verbs |
| :--- | :--- | :--- |
| **`chatgpt-export`** | `tool` | `chatgpt.auth.login`, `chatgpt.conversation.list`, `chatgpt.conversation.search`, `chatgpt.conversation.export`, `chatgpt.conversation.bundle` |
| **`tau-gov`** | `tool` | `docs.check`, `docs.index`, `ci.stats`, `ci.emit`, `pr.merge`, `release.plan`, `release.formula` |
| **Media / batch CLI** (e.g., `vidcut`) | `tool` | `media.probe`, `media.cut`, `media.render` |
| **Daemon / control plane** | `service` | `channel.get`, `channel.set`, `<resource>.<verb>` (shared by CLI, HTTP, and control socket) |
| **Single-command utility** | `tool` | `<resource>.<verb>` (1 function in `app/` + thin entrypoint; no wrapper classes) |

## 7. Polyglot Mapping

- **Python (`py/`):** `tau/{contracts,domain,adapters,app,entrypoints}/` (`import-linter` forbids `entrypoints -> adapters`).
- **Rust (`rs/`):** Public library API in `src/lib.rs` (`app` module) + thin binaries in `src/bin/*.rs`.
- **Elixir (`ex/`):** Phoenix-style Context modules (`app`) + thin `Mix.Tasks` / controllers (`entrypoints`).
- **JS / Bun (`js/`):** `src/{contracts,domain,adapters,app,entrypoints}/` (`dependency-cruiser` forbids `entrypoints -> adapters`).
