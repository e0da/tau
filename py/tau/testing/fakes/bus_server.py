"""A bus server whose config file is its plan, one field per line (TEP-0004)."""

from __future__ import annotations

from dataclasses import astuple

from tau.contracts.bus_server import ServerPlan


class FakeBusServer:
    def config(self, plan: ServerPlan) -> str:
        return "".join(f"{field}\n" for field in astuple(plan))
