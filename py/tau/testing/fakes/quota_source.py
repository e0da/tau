from dataclasses import dataclass
from datetime import datetime

from tau.contracts.usage import Reading


@dataclass(frozen=True, slots=True)
class FakeQuotaSource:
    readings: tuple[Reading, ...]

    def read(self, as_of: datetime) -> tuple[Reading, ...]:
        return self.readings
