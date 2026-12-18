"""Wire formatting for .NET DateTimeOffset fields."""

from datetime import datetime


def format_offset(value: datetime) -> str:
    # System.Text.Json trims fractional zeros but preserves DateTimeOffset's UTC offset.
    seconds = value.replace(microsecond=0).isoformat()
    if not value.microsecond:
        return seconds
    fraction = f"{value.microsecond:06d}".rstrip("0")
    return f"{seconds[:19]}.{fraction}{seconds[19:]}"
