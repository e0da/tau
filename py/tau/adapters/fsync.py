"""Dedicated import-fenced adapter for durable file descriptor synchronization."""

from __future__ import annotations

import os


def fsync(fd: int) -> None:
    """Flush a file descriptor to durable storage."""
    os.fsync(fd)
