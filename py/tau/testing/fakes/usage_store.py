from dataclasses import dataclass

from tau.contracts.usage import Reading


@dataclass(slots=True)
class FakeUsageStore:
    readings: tuple[Reading, ...] = ()

    def append(self, readings: tuple[Reading, ...]) -> None:
        self.readings += readings

    def read(self) -> tuple[Reading, ...]:
        return self.readings
