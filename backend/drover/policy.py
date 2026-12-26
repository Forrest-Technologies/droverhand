"""Validate deployment presets and operator rules before accepting traffic."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from pydantic import BaseModel, ConfigDict

_ROOT = Path(__file__).with_name("catalog")
UNLIMITED = 2147483647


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
            limit = UNLIMITED if value == "No limit" else int(value)
            if not 1 <= limit <= UNLIMITED:
                raise ValueError(self.name)
            return ("No limit" if limit == UNLIMITED else str(limit)), (
                -limit if self.type == "Floor" else limit
            )
        if self.type == "Names":
            return value or "None", 0
        for i, name in enumerate(self.choices):
            if name.lower() == value.lower():
                return name, i
        raise ValueError(self.name)


def _shown(name: str) -> str:
    # A key of another shape may be a secret pasted into the wrong place, so it is not repeated.
    if len(name) <= 64 and name.isascii() and name.replace("_", "").isalnum():
        return name
    return "A key that is not a rule name"


_RULES = {
    r.name: r for r in map(Rule.model_validate, json.loads((_ROOT / "policy.json").read_bytes()))
}
# Every rule may be set by the operator, as on the reference server. These have no reader here
# because nothing they would bound exists in this server yet. Read the rule where the feature is
# added: do not add the feature and leave the rule unread.
#   AllowHostStdioMcp, SpaceQuotas, SpaceMayAutoLoadRemoteImages, AuditRetention,
#   AllowDisablingDataRights, AllowTelemetryContent, AllowOperatorContentAccess: unenforced on the
#     reference server too (the status page says so through isEnforced).
#   AgentRuntimes, AllowedAgentRuntimeKinds: only the built-in runtime exists, which every
#     setting offers.
#   MaxLookFramesPerState, MaxLookFrameEdgePixels: a sprite sheet is never saved or generated.
_MIGRATION_SETTINGS = (
    "ConnectionStrings__DroverOwner",
    "Database__Password",
    "Database__PasswordFile",
    "Database__OwnerPassword",
    "Database__OwnerPasswordFile",
    "Database__Mem0Password",
    "Database__Mem0PasswordFile",
)
_PREFIX = "drover__policy__"


class PolicyError(ValueError):
    """Every reason the policy cannot run on this server. Each names its rule, never a secret."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = tuple(problems)
        super().__init__(" ".join(problems))


def held_migration_settings(env: Mapping[str, str]) -> list[str]:
    """The settings only database initialization needs that this process was given, by name."""
    present = {key.lower() for key, value in env.items() if value.strip()}
    return [name for name in _MIGRATION_SETTINGS if name.lower() in present]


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
        holds_migration_credential: bool = False,
    ) -> "Policy":
        """The preset with the operator's rules, or every reason the server may not start.

        ``protected_keys`` and ``holds_migration_credential`` are facts about this server: whether
        its key files are protected by a certificate it loaded (``drover.startup.load_policy``
        passes ``KeyProtection.protected``), and whether the serving process was given a
        credential only database initialization needs.
        """
        if preset not in {"self_hosted", "hosted"}:
            # The preset decides what every other message would mean, so this one stands alone.
            raise PolicyError(
                [f"DROVER_POLICY is '{preset}'. It must be 'self_hosted' or 'hosted'."]
            )
        items = json.loads((_ROOT / f"{preset}.json").read_bytes())["rules"]
        defaults = {r["rule"]: r["setting"] for r in items}
        if defaults.keys() != _RULES.keys():
            raise ValueError("Incomplete deployment rules")
        values = dict(defaults)
        problems = []
        for name, value in (overrides or {}).items():
            rule = _RULES.get(name)
            if not rule:
                problems.append(f"{_shown(name)} is not a rule of the deployment policy.")
                continue
            try:
                text, rank = rule.parse(value)
            except ValueError:
                problems.append(f"{name} is not one of the values this rule has.")
                continue
            if (
                rule.isLocked
                and not (preset == "self_hosted" and (rule.isLimit or rule.selfHostedMayLoosen))
                and rank > rule.parse(defaults[name])[1]
            ):
                problems.append(f"{name} is set looser than the '{preset}' preset allows.")
            values[name] = text
        # Each requirement is checked when either the preset or the policy asks for the strict
        # value, so no configured value, however odd, switches a check off.
        if (
            defaults["KeyRingProtection"] != "FilePermissions"
            or values["KeyRingProtection"] != "FilePermissions"
        ) and not protected_keys:
            # The reference server's sentence, with the settings as environment variables.
            problems.append(
                "KeyRingProtection requires a certificate: set DataProtection__CertificatePath "
                "and DataProtection__CertificateKeyPath."
            )
        if (
            defaults["AllowMigrationCredentialInServer"] != "true"
            or values["AllowMigrationCredentialInServer"] != "true"
        ) and holds_migration_credential:
            problems.append(
                "AllowMigrationCredentialInServer is off, so the serving process must not be "
                f"given {', '.join(_MIGRATION_SETTINGS[:-1])} or {_MIGRATION_SETTINGS[-1]}. Give "
                "them only to the one-off --initialize-database run."
            )
        open_registration = values["OpenRegistration"] == "true"
        if (
            open_registration
            and "true" in {defaults["RequireTermsAcceptance"], values["RequireTermsAcceptance"]}
            and (not terms or not terms.strip() or len(terms) > 64)
        ):
            problems.append(
                "RequireTermsAcceptance is on with open registration, so "
                "Drover__Policy__TermsVersion must name the version people accept, in at most 64 "
                "characters."
            )
        # Strangers who register get a space of their own and can add connections, so they must
        # not be able to aim the server at its private network.
        if open_registration and values["AllowPrivateAddresses"] == "true":
            problems.append(
                "OpenRegistration is on while AllowPrivateAddresses is on, so anyone who registers "
                "could aim a connection at this server's private network. Set "
                "Drover__Policy__Rules__AllowPrivateAddresses to false, or set "
                "Drover__Policy__Rules__OpenRegistration to false."
            )
        if problems:
            raise PolicyError(problems)
        return cls(preset, MappingProxyType(values), terms)

    @classmethod
    def load(cls, env: Mapping[str, str], *, protected_keys: bool = False) -> "Policy":
        """Reads DROVER_POLICY and Drover__Policy__*, whatever their letter case.

        A rule that holds a list is given whole (``a, b``) or one entry to a key
        (``Drover__Policy__Rules__AllowedModelProviderKinds__0`` and so on, kept in that order).
        """
        names = {n.lower(): n for n in _RULES}
        overrides: dict[str, str] = {}
        entries: dict[str, dict[int, str]] = {}
        problems = []
        preset = terms = None
        for key, value in env.items():
            if not key.lower().startswith(_PREFIX):
                continue
            suffix = key.lower().removeprefix(_PREFIX)
            if suffix == "preset":
                preset = value
            elif suffix == "termsversion":
                terms = value
            elif suffix.startswith("rules__"):
                head, _, index = suffix[7:].partition("__")
                name = names.get(head)
                if name is None:
                    problems.append(
                        f"{_shown(key[len(_PREFIX) + 7 :])} is not a rule of the deployment policy."
                    )
                elif index:
                    listed = entries.setdefault(name, {})
                    if (
                        _RULES[name].type != "Names"
                        or not index.isascii()
                        or not index.isdecimal()
                        or int(index) in listed
                        or name in overrides
                        or not value.strip()
                        or "," in value
                    ):
                        problems.append(f"{name} is not one of the values this rule has.")
                    else:
                        listed[int(index)] = value.strip()
                elif name in overrides or name in entries:
                    problems.append(f"{name} is set more than once.")
                else:
                    overrides[name] = value
            else:
                problems.append(
                    f"{_shown(key[len(_PREFIX) :])} is not a setting of the deployment policy."
                )
        if problems:
            raise PolicyError(problems)
        for name, listed in entries.items():
            overrides[name] = ", ".join(listed[index] for index in sorted(listed))
        return cls.resolve(
            env.get("DROVER_POLICY", preset or "self_hosted"),
            overrides,
            terms=terms,
            protected_keys=protected_keys,
            holds_migration_credential=bool(held_migration_settings(env)),
        )

    def limit(self, name: str) -> int:
        if not _RULES[name].isLimit:
            raise ValueError(name)
        value = self.values[name]
        return UNLIMITED if value == "No limit" else int(value)

    def enabled(self, name: str) -> bool:
        value = self.values[name]
        if value not in {"true", "false"}:
            raise ValueError(name)
        return value == "true"

    def allows_sandbox_adapter(self, *, hard_boundary: bool) -> bool:
        """Whether a sandbox adapter may be registered: one without a hard boundary only under All."""
        return hard_boundary or self.values["SandboxAdapters"] == "All"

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
