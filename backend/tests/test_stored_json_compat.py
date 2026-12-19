"""Regression tests for reading legacy .NET JSONB payloads into Pydantic models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from drover.bots.contracts import (
    BotAvatarBody,
    BotVoiceBody,
    BuildLimitsBody,
    MemorySettingsBody,
    ModelSettingsBody,
    RunLimitsBody,
    SandboxSettingsBody,
)
from drover.bots.defaults import Defaults
from drover.connectors.contracts import ConnectorFolder, ConnectorScreen
from drover.rules.types import RuleCondition, parse_stored_condition
from drover.schedules.contracts import (
    DailyBudgetBody,
    InitiativeKindsBody,
    QuietHoursBody,
    RoutineCallAuth,
    RoutineEventFilter,
)


def test_parse_stored_condition_tolerates_dotnet_computed_properties() -> None:
    dotnet_payload: dict[str, object] = {
        "kind": "judged",
        "tools": [],
        "tool_kinds": [],
        "argument": None,
        "entries": [],
        "pattern": None,
        "builtin": None,
        "from": None,
        "to": None,
        "weekdays": [],
        "time_zone": None,
        "counter": None,
        "limit": None,
        "statement": "Never leak internal credentials.",
        "min_confidence": 0.75,
        "confidence": 0.75,
        "is_judged": True,
        "is_pattern": False,
    }

    parsed = parse_stored_condition(dotnet_payload)
    assert parsed.kind == "judged"
    assert parsed.statement == "Never leak internal credentials."
    assert parsed.minConfidence == 0.75
    dumped = parsed.model_dump(by_alias=True, exclude_none=True)
    assert "confidence" not in dumped
    assert "is_judged" not in dumped
    assert "is_pattern" not in dumped

    # HTTP request validation stays strict and still forbids unknown fields.
    with pytest.raises(ValidationError):
        RuleCondition.model_validate(dotnet_payload)


def test_stored_bot_and_schedule_models_ignore_legacy_dotnet_fields() -> None:
    limits = RunLimitsBody.model_validate(
        {
            "maxSteps": 40,
            "maxTokens": None,
            "maxDelegations": 5,
            "maxJudgedChecks": 10,
            "uncappedUsageAcknowledged": True,
        },
        strict=False,
        extra="ignore",
    )
    assert limits.maxSteps == 40
    assert limits.maxDelegations == 5

    # HTTP request validation still rejects legacy/unknown fields.
    with pytest.raises(ValidationError):
        RunLimitsBody.model_validate({"maxSteps": 40, "uncappedUsageAcknowledged": True})

    defaults = Defaults.from_storage(
        '{"sandbox_policy": 1, "sandbox_network": 0, "uncapped_usage_acknowledged": true}'
    )
    assert defaults.sandboxPolicy == "private"
    assert defaults.sandboxNetwork == "off"

    assert (
        BotAvatarBody.model_validate(
            {"emoji": "🤖", "legacyField": True}, strict=False, extra="ignore"
        ).emoji
        == "🤖"
    )
    assert (
        ModelSettingsBody.model_validate(
            {"temperature": 0.7, "legacyField": 1}, strict=False, extra="ignore"
        ).temperature
        == 0.7
    )
    assert (
        MemorySettingsBody.model_validate(
            {"enabled": True, "legacyField": "x"}, strict=False, extra="ignore"
        ).enabled
        is True
    )
    assert (
        SandboxSettingsBody.model_validate(
            {"network": "off", "legacyField": False}, strict=False, extra="ignore"
        ).network
        == "off"
    )
    assert (
        BuildLimitsBody.model_validate(
            {"maxChildren": 3, "legacyField": 9}, strict=False, extra="ignore"
        ).maxChildren
        == 3
    )
    assert (
        BotVoiceBody.model_validate({"legacyField": "ok"}, strict=False, extra="ignore").speak
        is None
    )
    assert (
        ConnectorFolder.model_validate(
            {"name": "docs", "path": "/docs", "legacyField": True},
            strict=False,
            extra="ignore",
        ).name
        == "docs"
    )
    assert (
        ConnectorScreen.model_validate(
            {"width": 1920, "height": 1080, "platform": "linux", "legacyField": 1},
            strict=False,
            extra="ignore",
        ).width
        == 1920
    )
    assert (
        RoutineCallAuth.model_validate(
            {"scheme": "hmac-sha256", "legacyField": True}, strict=False, extra="ignore"
        ).scheme
        == "hmac-sha256"
    )
    assert (
        RoutineEventFilter.model_validate({"legacyField": True}, strict=False, extra="ignore")
        is not None
    )
    assert (
        QuietHoursBody.model_validate(
            {"start": "21:00", "end": "07:00", "timeZone": "UTC", "legacyField": 1},
            strict=False,
            extra="ignore",
        ).timeZone
        == "UTC"
    )
    assert (
        DailyBudgetBody.model_validate({"legacyField": True}, strict=False, extra="ignore")
        is not None
    )
    assert (
        InitiativeKindsBody.model_validate(
            {"morningBrief": True, "headsUp": True, "readyDraft": True, "legacyField": 1},
            strict=False,
            extra="ignore",
        ).morningBrief
        is True
    )
