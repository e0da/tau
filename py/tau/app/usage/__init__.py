from datetime import datetime

from tau.contracts.quota_source import QuotaSource
from tau.contracts.usage import Projection, Reading
from tau.contracts.usage_store import UsageStore
from tau.domain import usage


def sample(
    as_of: datetime, *, quota_source: QuotaSource, usage_store: UsageStore
) -> tuple[Reading, ...]:
    readings = tuple(
        reading for reading in quota_source.read(as_of) if usage.active(reading, as_of)
    )
    usage_store.append(readings)
    return readings


def project(as_of: datetime, *, usage_store: UsageStore) -> tuple[Projection, ...]:
    return usage.project(usage_store.read(), as_of)


def status(as_of: datetime, *, usage_store: UsageStore) -> tuple[Reading, ...]:
    return tuple(result.reading for result in project(as_of, usage_store=usage_store))
