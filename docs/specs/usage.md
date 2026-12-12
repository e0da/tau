---
id: spec-usage
kind: spec
status: active
title: Local Plan Utilization
applies_to: repo
depends_on:
  - standard-api-and-entrypoints
  - tep-0004
  - model-0008-usage
evidence:
  - docs/specs/usage.feature
---

# Local plan utilization

`tau usage sample` reads the available harness quota windows and appends one
JSON line per active reading to `usage/samples.jsonl` under Tau's configured
data directory. `tau usage status` reports the latest recorded active reading
per harness and window. `tau usage project` adds estimates using that history.
Both history commands are read-only. By default, commands print concise
human-readable lines; `--json` emits JSON keyed by harness. A harness without
a qualifying reading in the command's input is `"unavailable"`.

## Sources

- **Claude Code** reads the statusline cache at
  `~/.claude/state/rate-limits.json`. It uses `updated_at` and each window's
  `used_percentage` and `resets_at`.
- **Codex** reads the latest usable `codex` plan snapshot from local
  `token_count` rollout events. Tau searches session and archive files modified
  in the last seven days, under `CODEX_HOME` or `~/.codex`. It records the
  primary and secondary windows furnished by the snapshot.
- **Gemini / Antigravity** reads an explicitly supplied local export at
  `~/.gemini/quota.json`. Tau expects a top-level `updated_at` and a `windows`
  object keyed by quota window name. Each window has `used_percent` and
  `resets_at`. For example:

  ```json
  {
    "updated_at": "2026-01-01T12:00:00Z",
    "windows": {
      "pro": {"used_percent": 42, "resets_at": "2026-01-01T18:00:00Z"}
    }
  }
  ```

Source timestamps may be Unix seconds or offset-aware ISO 8601. Tau preserves
the source observation time. A missing or unreadable source or invalid
window contributes no reading. Tau stores quota percentages and timestamps
with harness and window identifiers.

## Estimates

The [usage model](../models/0008-usage.md) defines how Tau computes burn,
reset utilization and time to exhaustion. JSON represents unknown estimates
as `null`. The observation timestamp lets callers judge the age of the reading.
