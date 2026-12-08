"""Typed contract for the bus: its errors."""

from __future__ import annotations


class BusError(Exception):
    """A bus action that cannot be done as asked; its message names what and why."""
