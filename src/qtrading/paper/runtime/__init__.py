"""Paper runtime. Live observations and synthetic financial events are isolated."""
from enum import Enum


class Mode(str, Enum):
    DIAGNOSTIC = "DIAGNOSTIC"
    DRY_RUN = "DRY_RUN"
    PAPER_INACTIVE = "PAPER_INACTIVE"
    PAPER_ACTIVE = "PAPER_ACTIVE"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"


def gate(mode):
    mode = Mode(mode)
    if mode == Mode.PAPER_ACTIVE:
        raise PermissionError("3F readiness and explicit operator authorization unavailable")
    return mode
