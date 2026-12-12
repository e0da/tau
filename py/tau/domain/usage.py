from collections import defaultdict
from datetime import datetime, timedelta

from tau.contracts.usage import Harness, Projection, Reading

HOUR = timedelta(hours=1)
LIMIT = 100


def active(reading: Reading, as_of: datetime) -> bool:
    return reading.observed_at <= as_of < reading.resets_at


def project(readings: tuple[Reading, ...], as_of: datetime) -> tuple[Projection, ...]:
    windows: dict[tuple[Harness, str], list[Reading]] = defaultdict(list)
    for reading in readings:
        if active(reading, as_of):
            windows[reading.harness, reading.window].append(reading)
    return tuple(_project_window(windows[key], as_of) for key in sorted(windows))


def _project_window(readings: list[Reading], as_of: datetime) -> Projection:
    latest = max(reversed(readings), key=lambda reading: reading.observed_at)
    baseline = min(
        (
            reading
            for reading in readings
            if reading.resets_at == latest.resets_at
            and latest.observed_at - HOUR <= reading.observed_at < latest.observed_at
        ),
        key=lambda reading: reading.observed_at,
        default=None,
    )
    if baseline is None:
        exhausted = 0.0 if latest.used_percent >= LIMIT else None
        return Projection(latest, None, None, exhausted)

    elapsed = (latest.observed_at - baseline.observed_at) / HOUR
    burn = max(0.0, (latest.used_percent - baseline.used_percent) / elapsed)
    hours_left = (latest.resets_at - latest.observed_at) / HOUR
    projected = latest.used_percent + burn * hours_left
    until_exhaustion = None
    if latest.used_percent >= LIMIT:
        until_exhaustion = 0.0
    elif burn > 0 and projected >= LIMIT:
        hours_to_limit = (LIMIT - latest.used_percent) / burn
        until_exhaustion = max(0.0, hours_to_limit - (as_of - latest.observed_at) / HOUR)
    return Projection(latest, burn, projected, until_exhaustion)
