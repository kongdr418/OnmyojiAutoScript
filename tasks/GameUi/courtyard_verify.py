"""Cross-platform entry point for the courtyard verification hooks.

Only supported Windows CPython x64 environments load the protected Windows
implementation. Every other platform silently uses no-op hooks, so importing
the project never attempts to load the Windows runtime there.
"""
from __future__ import annotations

import os
import sys

__all__ = ["mark_courtyard_verify_pending", "trigger_courtyard_verify"]

_WINDOWS_RUNTIME_ABI = (3, 10)


def _runtime_supported() -> bool:
    return (
        os.name == "nt"
        and sys.implementation.name == "cpython"
        and sys.version_info[:2] == _WINDOWS_RUNTIME_ABI
        and sys.maxsize > 2**32
    )


if _runtime_supported():
    from ._courtyard_verify_win import mark_courtyard_verify_pending, trigger_courtyard_verify
else:
    def mark_courtyard_verify_pending(task=None) -> bool:
        return False

    def trigger_courtyard_verify(task) -> bool:
        return False
