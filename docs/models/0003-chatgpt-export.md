---
id: model-0003-chatgpt-export
kind: model
status: active
title: Formal Model of ChatGPT Export DAG Linearization and Atomic Bundles
applies_to: py
depends_on:
  - adr-0003
  - guide-model-to-ship
evidence:
  - py/tests/test_chatgpt_model.py
---

# Formal Model: ChatGPT Export DAG & Atomic Bundle Invariants

Executable Quint evidence lives in `models/chatgpt_export/chatgpt_export.qnt` and runs through `mise run model:check`.

## Invariants

1. **Acyclic Active Branch Linearization:** Walking parent pointers from `current_node` terminates in finite steps (cycle-safe), yielding a unique root-to-leaf path in chronological order.
2. **Loss-Aware Completeness:** Every non-text resource referenced in the active branch is either fetched into `assets/` with a recorded SHA-256 or recorded as an explicit omission in `manifest.json`—silent drops are forbidden.
3. **Atomic Bundle Immutability:** Output bundles are staged in a temporary directory and atomically renamed to the final destination; partial bundles are never left at the target path on failure.
