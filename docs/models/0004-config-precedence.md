---
id: model-0004-config-precedence
kind: model
status: active
title: Formal Model of Semantic Config Precedence, Derived Coherence, and Task Isolation
applies_to: repo
depends_on:
  - adr-0003
  - workflow-model-to-ship
evidence:
  - py/tests/test_config_model.py
---

# Formal Model: Semantic Config Precedence & Context Isolation

Verified by executable Z3 proofs (`UNSAT` invariants + seeded-bug `SAT` counterexamples) in `py/tests/test_config_model.py` (`mise run model:check`).

## State Space

- Five ordered configuration tiers: `Context (4) > Override (3) > Env (2) > File (1) > Default (0)`.
- For any semantic key $k$, each tier $t \in \{0..4\}$ has presence bit $p_t \in \mathbb{B}$ and value $v_t \in \mathbb{Z}$.
- Derived keys (e.g., `chatgpt.profile_dir` derived from `paths.data_dir`) evaluate a pure function $f(\text{resolve}(\text{base}))$ at the Default tier when not explicitly overridden at a higher tier.

## Invariants

1. **Strict 5-Tier Precedence:** For every key $k$, resolution returns the value of the highest-ranked present tier; no lower tier can shadow a higher present tier.
2. **Derived-Value Coherence:** When `paths.data_dir` is overridden in `Context` (and `chatgpt.profile_dir` is not explicitly overridden above `Default`), `resolve("chatgpt.profile_dir") == f(resolve("paths.data_dir"))`. If `chatgpt.profile_dir` IS explicitly overridden in a higher tier, that explicit override wins.
3. **Concurrent Task Isolation:** Two concurrent tasks $A$ and $B$ with independent `ContextVar` scopes never bleed `Context` overrides into each other.
