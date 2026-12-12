---
id: model-0008-usage
kind: model
status: active
title: Plan Usage Window Model
applies_to: py
depends_on:
  - guide-model-to-ship
evidence:
  - py/tests/test_usage_model.py
---

# Plan usage window model

A reading is a harness, a named quota window, an observation instant, a
reset instant and a used percentage from 0 to 100. For each harness and
window, use the latest observation at or before the report time whose reset
is still ahead. Match the baseline by reset instant and use the earliest
strictly older observation within the preceding hour. Repeated observations at
the same time add no rate information.

- Burn is the change in utilization in percentage points divided by elapsed
  hours, with a floor of zero.
- Projected utilization is the latest percentage plus burn times hours from
  the observation to reset. It can exceed 100% to show expected demand.
- Time to exhaustion is the hours from the report to the projected 100%
  crossing, floored at zero. It is zero when the latest reading is already
  at 100% and unknown if the reset comes before the crossing.
- Without a baseline, burn and reset projection are unknown.
