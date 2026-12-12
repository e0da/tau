"""ResourceProvider port (TEP-0346 REQ-6): overlay-registered lane resource kinds."""

from __future__ import annotations

from typing import Protocol

from tau.contracts.lane import ResourceRef


class ResourceProvider(Protocol):
    """Implemented by overlays to register custom resource kinds (e.g. db clones, profiles)."""

    @property
    def kind(self) -> str:
        """Unique resource kind name."""
        ...

    def list_actual(self) -> tuple[ResourceRef, ...]:
        """Observe all currently existing resources of this kind."""
        ...

    def release(self, ref: ResourceRef) -> None:
        """Release a single resource of this kind."""
        ...
