"""Read only the numeric windows a provider returns. Never retain response headers."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs
from uuid import UUID


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, str, float)):
        return None
    try:
        n = float(value)
    except (ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and n >= 0 else None


def reset_time(value: object) -> datetime | None:
    try:
        if isinstance(value, str) and not value.isdigit():
            stamp = datetime.fromisoformat(value)
            return stamp.astimezone(UTC) if stamp.tzinfo else None
        seconds = _number(value)
        if seconds is not None:
            return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None
    return None


_INTERVAL = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
_SECONDS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}


def _after(now: datetime, duration: str) -> datetime | None:
    if len(duration) > 64:
        return None
    seconds = 0.0
    end = 0
    for part in _INTERVAL.finditer(duration):
        if part.start() != end:
            return None
        seconds += float(part[1]) * _SECONDS[part[2]]
        end = part.end()
    if end and end == len(duration) and seconds <= 86400 * 31:
        return now + timedelta(seconds=seconds)
    return None


@dataclass
class Quotas:
    connection: UUID
    kind: str
    generation: UUID | None = None
    model: str | None = None
    windows: dict[str, dict[str, object]] = field(default_factory=dict)

    def _record(
        self,
        label: str,
        left: float | None,
        reset: datetime | None,
        now: datetime,
        *,
        remaining: int | None = None,
        maximum: int | None = None,
    ) -> None:
        if (left is None and reset is None) or (left is not None and not 0 <= left <= 100):
            return
        self.windows[label] = {
            "label": label,
            "remainingPercent": left,
            "checkedAt": now.isoformat(),
            "resetsAt": reset.isoformat() if reset else None,
            "remaining": remaining,
            "maximum": maximum,
        }

    def headers(self, headers: Mapping[str, str], now: datetime) -> None:
        if self.kind == "openai":
            for key, title in (
                ("requests", "Requests"),
                ("tokens", "Tokens"),
                ("project-tokens", "Project tokens"),
            ):
                limit = _number(headers.get("x-ratelimit-limit-" + key))
                left = _number(headers.get("x-ratelimit-remaining-" + key))
                if (
                    not limit
                    or left is None
                    or not left.is_integer()
                    or not limit.is_integer()
                    or not left <= limit <= 2**53 - 1
                ):
                    continue
                reset = _after(now, headers.get("x-ratelimit-reset-" + key, ""))
                self._record(
                    title, left / limit * 100, reset, now, remaining=int(left), maximum=int(limit)
                )
        elif self.kind == "openai_signin":
            for slot in ("primary", "secondary"):
                prefix = "x-codex-" + slot + "-"
                self._codex(
                    slot,
                    headers.get(prefix + "used-percent"),
                    headers.get(prefix + "window-minutes"),
                    headers.get(prefix + "reset-at"),
                    now,
                )
        elif self.kind == "copilot_signin":
            for key, label in (
                ("x-usage-ratelimit-session", "Session"),
                ("x-usage-ratelimit-weekly", "Weekly"),
                ("x-quota-snapshot-chat", "Chat"),
                ("x-quota-snapshot-premium_models", "Premium"),
                ("x-quota-snapshot-premium_interactions", "Premium"),
            ):
                raw = headers.get(key)
                if not raw or len(raw) > 2048:
                    continue
                values = parse_qs(raw)
                if values.get("ent") == ["-1"]:
                    continue
                self._record(
                    label,
                    _number(values.get("rem", [""])[0]),
                    reset_time(values.get("rst", [""])[0]),
                    now,
                )

    def _codex(
        self, slot: str, usage: object, duration: object, resets: object, now: datetime
    ) -> None:
        used = _number(usage)
        minutes = _number(duration)
        label = {300.0: "5-hour", 10080.0: "Weekly"}.get(
            minutes or 0, slot.capitalize() + " window"
        )
        self._record(label, None if used is None else 100 - used, reset_time(resets), now)

    def codex(self, details: object) -> None:
        if self.kind != "openai_signin" or not isinstance(details, dict):
            return
        now = datetime.now(UTC)
        for slot in ("primary", "secondary"):
            info = details.get(slot)
            if isinstance(info, dict):
                self._codex(
                    slot,
                    info.get("used_percent"),
                    info.get("window_minutes"),
                    info.get("reset_at"),
                    now,
                )

    def claude(self, info: Mapping[str, object]) -> None:
        label = {
            "five_hour": "5-hour",
            "seven_day": "Weekly",
            "seven_day_opus": "Weekly Opus",
            "seven_day_sonnet": "Weekly Sonnet",
            "overage": "Extra usage",
        }.get(str(info.get("rateLimitType")), "Plan limit")
        used = _number(info.get("utilization"))
        self._record(
            label,
            None if used is None else 100 - used * 100,
            reset_time(info.get("resetsAt")),
            datetime.now(UTC),
        )

    def grok(self, body: object) -> None:
        config = body.get("config") if isinstance(body, dict) else None
        if not isinstance(config, dict):
            return
        period = config.get("currentPeriod")
        if not isinstance(period, dict):
            period = {}
        label = {
            "USAGE_PERIOD_TYPE_WEEKLY": "Weekly credits",
            "USAGE_PERIOD_TYPE_MONTHLY": "Monthly credits",
        }.get(str(period.get("type")), "Plan credits")
        usage = _number(config.get("creditUsagePercent"))
        reset = reset_time(period.get("end"))
        if usage is None and not period:
            cap, used = config.get("monthlyLimit"), config.get("used")
            maximum = _number(cap.get("val")) if isinstance(cap, dict) else None
            amount = _number(used.get("val", 0)) if isinstance(used, dict) else None
            if maximum and amount is not None and amount <= maximum:
                usage = amount / maximum * 100
            reset = reset_time(config.get("billingPeriodEnd"))
        self._record(label, None if usage is None else 100 - usage, reset, datetime.now(UTC))

    def plan(self, body: object) -> None:
        """Read only the provider's allowance fields. Stream events use different units."""
        if not isinstance(body, dict):
            return
        now = datetime.now(UTC)
        if self.kind == "xai_signin":
            self.grok(body)
        elif self.kind == "openai_signin":
            limits = body.get("rate_limit")
            if not isinstance(limits, dict):
                return
            for slot in ("primary", "secondary"):
                window = limits.get(slot + "_window")
                if isinstance(window, dict):
                    seconds = _number(window.get("limit_window_seconds"))
                    self._codex(
                        slot,
                        window.get("used_percent"),
                        seconds / 60 if seconds else None,
                        window.get("reset_at"),
                        now,
                    )
        elif self.kind == "anthropic_signin":
            for key, label in (
                ("five_hour", "5-hour"),
                ("seven_day", "Weekly"),
                ("seven_day_sonnet", "Weekly Sonnet"),
                ("seven_day_opus", "Weekly Opus"),
            ):
                window = body.get(key)
                if isinstance(window, dict):
                    used = _number(window.get("usedPercent"))
                    self._record(
                        label,
                        None if used is None else 100 - used,
                        reset_time(window.get("resetsAt")),
                        now,
                    )
        elif self.kind == "copilot_signin":
            snapshots = body.get("quota_snapshots")
            if not isinstance(snapshots, dict):
                return
            for key, label in (
                ("chat", "Chat"),
                ("premium_models", "Premium"),
                ("premium_interactions", "Premium"),
            ):
                window = snapshots.get(key)
                if not isinstance(window, dict) or label in self.windows:
                    continue
                if window.get("unlimited") is True or str(window.get("entitlement")) == "-1":
                    continue
                reset = (
                    window.get("reset_date")
                    or body.get("quota_reset_date_utc")
                    or body.get("quota_reset_date")
                )
                self._record(
                    label, _number(window.get("percent_remaining")), reset_time(reset), now
                )
