from typing import Protocol

from tau.contracts.usage import Reading


class UsageStore(Protocol):
    def append(self, readings: tuple[Reading, ...]) -> None: ...
    def read(self) -> tuple[Reading, ...]: ...
