"""RFC 9562 time-ordered identifiers for Python 3.13."""

import secrets
import time
from uuid import UUID


def uuid7() -> UUID:
    milliseconds = (time.time_ns() // 1_000_000) & ((1 << 48) - 1)
    value = milliseconds << 80
    value |= 7 << 76
    value |= secrets.randbits(12) << 64
    value |= 2 << 62
    value |= secrets.randbits(62)
    return UUID(int=value)
