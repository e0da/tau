from datetime import datetime
from typing import Protocol

from tau.contracts.usage import Reading


class QuotaSource(Protocol):
    def read(self, as_of: datetime) -> tuple[Reading, ...]: ...
