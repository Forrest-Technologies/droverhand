"""Validate deployment presets and operator rules before accepting traffic."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict

_ROOT = Path(__file__).with_name("catalog")
_MAX = 2147483647


class Rule(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True)
    name: str
    type: str
    isLocked: bool
    isLimit: bool
    selfHostedMayLoosen: bool
    choices: list[str]

    def parse(self, text: str) -> tuple[str, int]:
        value = text.strip()
        if self.type in {"Permission", "Requirement"}:
            if value.lower() not in {"true", "false"}:
                raise ValueError(self.name)
            return value.lower(), int((value.lower() == "true") == (self.type == "Permission"))
        if self.isLimit:
            limit = _MAX if value == "No limit" else int(value)
            if not 1 <= limit <= _MAX:
                raise ValueError(self.name)
            return ("No limit" if limit == _MAX else str(limit)), (
                -limit if self.type == "Floor" else limit
            )
        if self.type == "Names":
            return value or "None", 0
        for i, name in enumerate(self.choices):
            if name.lower() == value.lower():
                return name, i
        raise ValueError(self.name)


_RULES = {
    r.name: r for r in map(Rule.model_validate, json.loads((_ROOT / "policy.json").read_bytes()))
}
_ACTIVE = {
    "AllowBotMessaging",
    "AllowBotsBuildingBots",
    "AllowCallRoutines",
    "AllowConversationSummaries",
    "AllowDesktopSandboxes",
    "AllowImageGeneration",
    "AllowInitiative",
    "AllowJudgedRules",
    "AllowLiveAvatars",
    "AllowLocalConnectors",
    "AllowLocalScreen",
    "AllowMemoryService",
    "AllowOpenSandboxNetwork",
    "AllowPhoneCalls",
    "AllowPrivateAddresses",
    "AllowScreenPilot",
    "AllowToolConnections",
    "AllowWebTools",
    "AllowWrittenRulePatterns",
    "AllowedDecisionModelKinds",
    "AllowedModelProviderKinds",
    "DecisionModelKinds",
    "GitTokens",
    "InitiativeCheckMinutes",
    "InitiativePassMinutes",
    "LoosestApprovalLevel",
    "MaxBotsPerSpace",
    "MaxBrokerConnectionsPerSandbox",
    "MaxBrokerMegabytesPerSandboxPerHour",
    "MaxCallBodyBytes",
    "MaxCallDeliveriesPerRoutinePerDay",
    "MaxCallMinutes",
    "MaxCallsPerRoutinePerHour",
    "MaxCardBoardFigures",
    "MaxCardBoardRows",
    "MaxCardBoardStates",
    "MaxCardBytes",
    "MaxCardChecklistItems",
    "MaxCardChoices",
    "MaxCardFormFields",
    "MaxCardReplies",
    "MaxCardTableColumns",
    "MaxCardTableRows",
    "MaxCardsPerReply",
    "MaxConversationSummarySeconds",
    "MaxDelegationDepth",
    "MaxDelegationTreeCostCents",
    "MaxDocumentPages",
    "MaxFileBytes",
    "MaxFilesPerMessage",
    "MaxGeneratedLookOptions",
    "MaxGitAccountsPerSpace",
    "MaxJudgedChecksPerRun",
    "MaxJudgedRuleSeconds",
    "MaxMemoryCharactersPerPerson",
    "MaxMemoryNoteCharacters",
    "MaxModelListBytes",
    "MaxModelsPerConnection",
    "MaxPhoneCallMinutes",
    "MaxPilotActions",
    "MaxPilotSeconds",
    "MaxPushTestsPerMinute",
    "MaxReadAloudCharacters",
    "MaxRulesPerBot",
    "MaxRunsPerDelegationTree",
    "MaxSandboxCommandSeconds",
    "MaxSandboxCpu",
    "MaxSandboxFileBytes",
    "MaxSandboxIdleMinutes",
    "MaxSandboxMemoryMb",
    "MaxSandboxRetentionDays",
    "MaxSandboxSecretsPerSpace",
    "MaxSchedulesPerBot",
    "MaxSchedulesPerSpace",
    "MaxSpaceFileMegabytes",
    "MaxStepsPerRun",
    "MaxTokensPerRun",
    "MaxToolResponseBytes",
    "MaxToolSignInRenewalLeadMinutes",
    "MaxToolSignInRenewalPassesPerHour",
    "MaxToolSignInRenewalsPerPass",
    "MaxToolsPerConnection",
    "MaxUnmeteredModelCallsPerRun",
    "MaxVoiceRecordingBytes",
    "MaxWebPageBytes",
    "MaxWebRequestSeconds",
    "MinScheduleIntervalMinutes",
    "ModelProviders",
    "OpenRegistration",
    "RequireEmailVerification",
    "RequireSetupCode",
    "RequireTermsAcceptance",
    "RoutineDeliveryLogDays",
    "SpaceAdminsSeeServerStatus",
    "SubscriptionSignIn",
}


@dataclass(frozen=True, slots=True)
class Policy:
    preset: str
    values: Mapping[str, str]
    terms: str | None

    @classmethod
    def resolve(
        cls,
        preset: str = "self_hosted",
        overrides: Mapping[str, str] | None = None,
        *,
        terms: str | None = None,
        protected_keys: bool = False,
    ) -> "Policy":
        if preset not in {"self_hosted", "hosted"}:
            raise ValueError("Invalid deployment preset")
        items = json.loads((_ROOT / f"{preset}.json").read_bytes())["rules"]
        values = {r["rule"]: r["setting"] for r in items}
        if values.keys() != _RULES.keys():
            raise ValueError("Incomplete deployment rules")
        for name, value in (overrides or {}).items():
            rule = _RULES.get(name)
            if not rule:
                raise ValueError("Unknown policy rule")
            text, rank = rule.parse(value)
            if (
                rule.isLocked
                and not (preset == "self_hosted" and (rule.isLimit or rule.selfHostedMayLoosen))
                and rank > rule.parse(values[name])[1]
            ):
                raise ValueError(f"Cannot loosen {name}")
            values[name] = text
        policy = cls(preset, MappingProxyType(values), terms)
        if values["KeyRingProtection"] != "FilePermissions" and not protected_keys:
            raise ValueError("Protected key service required")
        if policy.enabled("OpenRegistration"):
            if policy.enabled("AllowPrivateAddresses"):
                raise ValueError("Open registration requires public addresses only")
            if policy.enabled("RequireTermsAcceptance") and (
                not terms or not terms.strip() or len(terms) > 64
            ):
                raise ValueError("A current terms version is required")
        return policy

    @classmethod
    def load(cls, env: Mapping[str, str]) -> "Policy":
        names = {n.lower(): n for n in _RULES}
        overrides = {}
        preset = terms = None
        for key, value in env.items():
            if not key.lower().startswith("drover__policy__"):
                continue
            suffix = key.lower().removeprefix("drover__policy__")
            if suffix == "preset":
                preset = value
            elif suffix == "termsversion":
                terms = value
            elif (
                suffix.startswith("rules__")
                and (name := names.get(suffix[7:]))
                and name in _ACTIVE
                and name not in overrides
            ):
                overrides[name] = value
            else:
                raise ValueError("Unknown, duplicate or unsupported deployment override")
        return cls.resolve(
            env.get("DROVER_POLICY", preset or "self_hosted"), overrides, terms=terms
        )

    def limit(self, name: str) -> int:
        if not _RULES[name].isLimit:
            raise ValueError(name)
        value = self.values[name]
        return _MAX if value == "No limit" else int(value)

    def enabled(self, name: str) -> bool:
        value = self.values[name]
        if value not in {"true", "false"}:
            raise ValueError(name)
        return value == "true"

    def offers(self, kind: str) -> bool:
        return self.values["ModelProviders"] == "All" or kind in self.values[
            "AllowedModelProviderKinds"
        ].split(", ")

    def status(self) -> dict[str, object]:
        rules = json.loads((_ROOT / f"{self.preset}.json").read_bytes())["rules"]
        for row in rules:
            row["setting"] = self.values[row["rule"]]
        return {"preset": self.preset, "rules": rules}


DEFAULT = Policy.resolve()
