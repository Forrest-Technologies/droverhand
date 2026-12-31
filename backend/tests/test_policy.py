import json
import secrets
from collections.abc import Callable
from functools import partial
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
import pytest
from cryptography.fernet import Fernet

from drover.accounts.credentials import Tickets
from drover.accounts.service import Accounts
from drover.app import create_app
from drover.data import DatabasePool
from drover.policy import DEFAULT, UNLIMITED, Policy, PolicyError, held_migration_settings
from drover.threads.search_limits import SearchLimits


@pytest.mark.parametrize("preset", ["self_hosted", "hosted"])
def test_preset_round_trip(preset: str) -> None:
    source = Path(__file__).parents[1] / "drover" / "catalog" / f"{preset}.json"
    reference = json.loads(source.read_bytes())
    overrides = {r["rule"]: r["setting"] for r in reference["rules"]}
    assert len(overrides) == 151
    assert Policy.resolve(preset, overrides, protected_keys=True, terms="1").status() == reference


# One row per rule: its setting under each preset. From tests/Drover.Server.Tests/PolicyMatrix.cs.
MATRIX = (
    ("AllowGitHostEvents", "false", "false"),
    ("MaxBoardRepositories", "25", "5"),
    ("MaxBoardEvents", "25000", "2500"),
    ("AllowProjectBoards", "false", "false"),
    ("MaxBoardCardsPerProject", "500", "100"),
    ("AllowPrivateAddresses", "true", "false"),
    ("MaxModelListBytes", "8388608", "2097152"),
    ("MaxModelsPerConnection", "5000", "1000"),
    ("MaxModelStreamMinutes", "30", "30"),
    ("AllowToolConnections", "true", "false"),
    ("MaxToolResponseBytes", "8388608", "2097152"),
    ("MaxToolsPerConnection", "500", "200"),
    ("MaxApiDocumentBytes", "16777216", "2097152"),
    ("MaxToolSignInRenewalsPerPass", "50", "20"),
    ("MaxToolSignInRenewalPassesPerHour", "12", "12"),
    ("MaxToolSignInRenewalLeadMinutes", "15", "15"),
    ("SandboxAdapters", "All", "HardBoundaryOnly"),
    ("MaxSandboxCommandSeconds", "3600", "600"),
    ("MaxSandboxFileBytes", "52428800", "10485760"),
    ("MaxSandboxIdleMinutes", "60", "15"),
    ("MaxSandboxCpu", "No limit", "2"),
    ("MaxSandboxMemoryMb", "No limit", "2048"),
    ("MaxSandboxRetentionDays", "No limit", "14"),
    ("MaxSandboxTerminalsPerSandbox", "16", "16"),
    ("AllowOpenSandboxNetwork", "true", "false"),
    ("AllowDesktopSandboxes", "true", "false"),
    ("MaxSandboxWatchMinutes", "240", "10"),
    ("MaxSandboxScreenViewers", "8", "8"),
    ("MaxSandboxScreenUpdatesPerSecond", "15", "15"),
    ("AllowLocalConnectors", "true", "true"),
    ("AllowLocalScreen", "true", "true"),
    ("AllowBotsBuildingBots", "true", "true"),
    ("AllowBotMessaging", "true", "true"),
    ("MaxBotsPerSpace", "1000", "100"),
    ("MaxRulesPerBot", "50", "50"),
    ("MaxSkillCharacters", "20000", "10000"),
    ("MaxSkillsPerBot", "No limit", "20"),
    ("MaxSkillsPerSpace", "No limit", "200"),
    ("MaxSkillImportBytes", "No limit", "10485760"),
    ("MaxSkillFiles", "No limit", "200"),
    ("AllowBotsProposingSkills", "true", "false"),
    ("LoosestApprovalLevel", "NeverAsk", "AskBeforeWrites"),
    ("MinScheduleIntervalMinutes", "1", "15"),
    ("InitiativeCheckMinutes", "15", "15"),
    ("InitiativePassMinutes", "30", "30"),
    ("InitiativeDailyCostCents", "500", "500"),
    ("MaxInitiativeDailyCostCents", "No limit", "No limit"),
    ("MaxAwarenessEventDays", "30", "30"),
    ("MaxAwarenessLogDays", "30", "30"),
    ("LookAgainGapMinutes", "60", "60"),
    ("MaxLooksPerDay", "20", "20"),
    ("MaxSchedulesPerSpace", "1000", "100"),
    ("MaxSchedulesPerBot", "20", "20"),
    ("AllowCallRoutines", "true", "false"),
    ("MaxCallBodyBytes", "1048576", "262144"),
    ("MaxCallsPerRoutinePerHour", "60", "60"),
    ("MaxCallDeliveriesPerRoutinePerDay", "500", "100"),
    ("RoutineDeliveryLogDays", "7", "7"),
    ("MaxSandboxSecretsPerSpace", "100", "50"),
    ("MaxBrokerConnectionsPerSandbox", "64", "64"),
    ("MaxBrokerMegabytesPerSandboxPerHour", "No limit", "500"),
    ("MaxGitAccountsPerSpace", "50", "10"),
    ("GitTokens", "Space", "Person"),
    ("MaxFileBytes", "26214400", "10485760"),
    ("MaxFilesPerMessage", "10", "5"),
    ("MaxSpaceFileMegabytes", "10240", "1024"),
    ("MaxDocumentPages", "500", "100"),
    ("MaxDelegationDepth", "5", "5"),
    ("MaxRunsPerDelegationTree", "No limit", "50"),
    ("MaxDelegationTreeCostCents", "10000", "1000"),
    ("MaxCardsPerReply", "3", "3"),
    ("MaxCardBytes", "16384", "16384"),
    ("MaxCardReplies", "4", "4"),
    ("MaxCardChoices", "8", "8"),
    ("MaxCardFormFields", "6", "6"),
    ("MaxCardChecklistItems", "20", "20"),
    ("MaxCardTableColumns", "8", "8"),
    ("MaxCardTableRows", "50", "50"),
    ("MaxCardBoardFigures", "4", "4"),
    ("MaxCardBoardStates", "6", "6"),
    ("MaxCardBoardRows", "8", "8"),
    ("MaxStepsPerRun", "No limit", "50"),
    ("MaxUnmeteredModelCallsPerRun", "200", "50"),
    ("MaxTokensPerRun", "No limit", "2000000"),
    ("AllowHostStdioMcp", "false", "false"),
    ("SubscriptionSignIn", "Available", "OnlyWithOperatorApproval"),
    ("AgentRuntimes", "All", "OperatorList"),
    ("AllowedAgentRuntimeKinds", "None", "None"),
    ("ModelProviders", "All", "OperatorList"),
    ("AllowedModelProviderKinds", "None", "None"),
    ("DecisionModelKinds", "All", "OperatorList"),
    ("AllowedDecisionModelKinds", "None", "None"),
    ("OpenRegistration", "false", "false"),
    ("MaxAccountEmailsPerRecipientPerHour", "6", "6"),
    ("MaxAccountEmailsPerHour", "500", "500"),
    ("RequireEmailVerification", "false", "true"),
    ("RequireTermsAcceptance", "false", "true"),
    ("RequireSetupCode", "true", "true"),
    ("SpaceQuotas", "Unlimited", "SetByOperator"),
    ("SpaceMayAutoLoadRemoteImages", "true", "false"),
    ("KeyRingProtection", "FilePermissions", "CertificateOrKeyService"),
    ("AllowMigrationCredentialInServer", "true", "false"),
    ("AuditRetention", "OperatorChoice", "MinimumEnforced"),
    ("AllowDisablingDataRights", "true", "false"),
    ("AllowTelemetryContent", "false", "false"),
    ("AllowOperatorContentAccess", "false", "false"),
    ("SpaceAdminsSeeServerStatus", "true", "false"),
    ("AllowWrittenRulePatterns", "false", "false"),
    ("AllowConversationSummaries", "true", "true"),
    ("MaxConversationSummarySeconds", "120", "60"),
    ("AllowJudgedRules", "true", "false"),
    ("MaxJudgedRuleSeconds", "5", "3"),
    ("MaxJudgedChecksPerRun", "No limit", "200"),
    ("AllowScreenPilot", "true", "false"),
    ("MaxPilotActions", "60", "30"),
    ("MaxPilotSeconds", "120", "60"),
    ("MaxMemoryNoteCharacters", "1000", "500"),
    ("MaxMemoryCharactersPerPerson", "20000", "8000"),
    ("MaxSharedMemoryCharactersPerPerson", "8000", "2000"),
    ("MaxMemoryImportCharacters", "200000", "200000"),
    ("AllowMemoryService", "true", "false"),
    ("AllowMemorySearch", "true", "false"),
    ("MaxMemorySearchResults", "10", "10"),
    ("MaxMemorySearchCharacters", "20000", "8000"),
    ("MaxIndexedMessagesPerSpace", "No limit", "100000"),
    ("MaxKnowledgePageCharacters", "No limit", "50000"),
    ("MaxKnowledgePagesPerSpace", "No limit", "2000"),
    ("AllowInitiative", "true", "true"),
    ("AllowWebTools", "true", "false"),
    ("MaxWebPageBytes", "4194304", "1048576"),
    ("MaxWebRequestSeconds", "30", "15"),
    ("AllowImageGeneration", "true", "false"),
    ("MaxGeneratedLookOptions", "4", "4"),
    ("MaxLookFramesPerState", "24", "12"),
    ("MaxLookFrameEdgePixels", "512", "256"),
    ("MaxNativeRefreshesPerMinute", "120", "120"),
    ("MaxSearchCandidates", "2000", "2000"),
    ("MaxSearchSeconds", "5", "5"),
    ("MaxSearchQueryLength", "200", "200"),
    ("MaxConcurrentSearchesPerUser", "2", "2"),
    ("MaxConcurrentSearchesPerSpace", "4", "4"),
    ("MaxConcurrentSearches", "16", "16"),
    ("MaxRecentSearchesPerPerson", "20", "20"),
    ("MaxPushTestsPerMinute", "5", "3"),
    ("MaxVoiceRecordingBytes", "26214400", "10485760"),
    ("MaxReadAloudCharacters", "No limit", "8000"),
    ("MaxCallMinutes", "No limit", "30"),
    ("AllowLiveAvatars", "true", "false"),
    ("AllowPhoneCalls", "true", "false"),
    ("AllowExpoPush", "false", "false"),
    ("MaxPhoneCallMinutes", "15", "10"),
)


def test_every_rule_of_the_policy_has_a_row_in_the_matrix() -> None:
    from drover.policy import _RULES

    assert sorted(row[0] for row in MATRIX) == sorted(_RULES)
    assert len({row[0] for row in MATRIX}) == len(MATRIX)


def test_the_matrix_states_what_the_two_presets_really_set() -> None:
    assert dict(DEFAULT.values) == {rule: setting for rule, setting, _ in MATRIX}
    assert dict(_hosted().values) == {rule: setting for rule, _, setting in MATRIX}


def _hosted(rules: dict[str, str] | None = None, *, protected_keys: bool = True) -> Policy:
    """The hosted preset as if this server could protect its keys with a certificate."""
    env = {"DROVER_POLICY": "hosted"}
    env.update({f"Drover__Policy__Rules__{rule}": value for rule, value in (rules or {}).items()})
    return Policy.load(env, protected_keys=protected_keys)


def _self_hosted(rules: dict[str, str] | None = None, **settings: str) -> Policy:
    env = {"DROVER_POLICY": "self_hosted", **settings}
    env.update({f"Drover__Policy__Rules__{rule}": value for rule, value in (rules or {}).items()})
    return Policy.load(env)


def _failure(start: Callable[[], Policy]) -> str:
    with pytest.raises(PolicyError) as failure:
        start()
    return str(failure.value)


# Ports of tests/Drover.Server.Tests/PolicyStartupTests.cs: what the server does at start when the
# policy it is given cannot run. It does not start, and the message names the rule.


@pytest.mark.parametrize("rule", ["MaxAccountEmailsPerRecipientPerHour", "MaxAccountEmailsPerHour"])
def test_account_mail_limits_can_be_lowered_on_hosted_or_removed_on_self_hosted(rule: str) -> None:
    assert _hosted({rule: "2"}).limit(rule) == 2
    assert _self_hosted({rule: str(UNLIMITED)}).values[rule] == "No limit"


def test_hosted_without_key_ring_protection_does_not_start_and_names_the_rule() -> None:
    message = _failure(lambda: Policy.load({"DROVER_POLICY": "hosted"}))

    assert message == (
        "KeyRingProtection requires a certificate: set DataProtection__CertificatePath and "
        "DataProtection__CertificateKeyPath."
    )
    assert _failure(lambda: Policy.load({"Drover__Policy__Preset": "hosted"})) == message
    # The fact comes from the certificate the server loaded (drover.startup.load_policy, ported in
    # test_key_protection.py), never from a setting read here: naming a path is not protection.
    for setting in ("DataProtection__CertificatePath", "DROVER_PROTECTED_KEYS"):
        with pytest.raises(PolicyError, match="KeyRingProtection"):
            Policy.load({"DROVER_POLICY": "hosted", setting: "/x"})


def test_self_hosted_asking_for_key_ring_protection_does_not_start_either() -> None:
    message = _failure(lambda: _self_hosted({"KeyRingProtection": "CertificateOrKeyService"}))

    assert "KeyRingProtection" in message
    assert (
        Policy.resolve(
            overrides={"KeyRingProtection": "CertificateOrKeyService"}, protected_keys=True
        ).values["KeyRingProtection"]
        == "CertificateOrKeyService"
    )


def test_hosted_with_key_ring_protection_starts() -> None:
    hosted = _hosted()

    assert hosted.preset == "hosted"
    assert hosted.values["KeyRingProtection"] == "CertificateOrKeyService"


def test_hosted_with_a_list_of_model_provider_kinds_starts_and_keeps_the_list_in_order() -> None:
    env = {
        "DROVER_POLICY": "hosted",
        "Drover__Policy__Rules__AllowedModelProviderKinds__1": "openai_compatible",
        "Drover__Policy__Rules__AllowedModelProviderKinds__0": "venice",
    }

    hosted = Policy.load(env, protected_keys=True)

    assert hosted.values["ModelProviders"] == "OperatorList"
    assert hosted.values["AllowedModelProviderKinds"] == "venice, openai_compatible"
    assert hosted.offers("venice")
    assert hosted.offers("openai_compatible")
    assert not hosted.offers("openai")
    whole = _hosted({"AllowedModelProviderKinds": "venice, openai_compatible"})
    assert whole.values == hosted.values


def test_a_list_given_both_ways_or_twice_at_one_place_does_not_start() -> None:
    key = "Drover__Policy__Rules__AllowedModelProviderKinds"
    for env in (
        {key: "venice", key + "__0": "openai"},
        {key + "__0": "venice", key: "openai"},
        {key + "__0": "venice", key.lower() + "__0": "openai"},
        {key + "__0": "venice, openai"},
        {key + "__one": "venice"},
        {key + "__0": " "},
    ):
        with pytest.raises(PolicyError, match="AllowedModelProviderKinds"):
            Policy.load(env)
    # Only a rule that holds a list is given entry by entry.
    with pytest.raises(PolicyError, match="AllowWebTools"):
        Policy.load({"Drover__Policy__Rules__AllowWebTools__0": "false"})


def test_hosted_without_a_list_offers_no_kind_of_model_provider() -> None:
    hosted = _hosted()

    assert not any(hosted.offers(kind) for kind in ("venice", "openai", "openai_compatible", ""))


@pytest.mark.parametrize(
    ("rule", "setting"),
    [
        ("AllowPrivateAddresses", "true"),
        ("RequireSetupCode", "false"),
        ("KeyRingProtection", "FilePermissions"),
        ("RequireEmailVerification", "false"),
        ("MaxAccountEmailsPerRecipientPerHour", "7"),
        ("MaxAccountEmailsPerHour", "501"),
        ("SpaceQuotas", "Unlimited"),
        ("ModelProviders", "All"),
        ("LoosestApprovalLevel", "NeverAsk"),
        ("SandboxAdapters", "All"),
        ("AllowProjectBoards", "true"),
        ("AllowGitHostEvents", "true"),
        ("AllowWrittenRulePatterns", "true"),
        # Raised card limits.
        ("MaxCardsPerReply", "4"),
        ("MaxCardBytes", "16385"),
        ("MaxCardReplies", "5"),
        ("MaxCardChoices", "9"),
        ("MaxCardFormFields", "7"),
        ("MaxCardChecklistItems", "21"),
        ("MaxCardTableColumns", "9"),
        ("MaxCardTableRows", "51"),
        ("MaxCardBoardFigures", "5"),
        ("MaxCardBoardStates", "7"),
        ("MaxCardBoardRows", "9"),
        # A limit raised past the preset.
        ("MaxRulesPerBot", "51"),
        ("MaxSchedulesPerBot", "21"),
        ("MaxSandboxRetentionDays", "15"),
        ("MaxModelsPerConnection", "1001"),
        ("MaxModelStreamMinutes", "31"),
        ("MinScheduleIntervalMinutes", "1"),
        ("MaxLookFramesPerState", "13"),
        ("MaxLookFrameEdgePixels", "257"),
    ],
)
def test_hosted_with_a_rule_set_looser_than_the_preset_does_not_start_and_names_the_rule(
    rule: str, setting: str
) -> None:
    message = _failure(lambda: _hosted({rule: setting}))

    assert f"{rule} is set looser than the 'hosted' preset allows" in message


@pytest.mark.parametrize(
    ("rule", "setting"),
    [
        ("MaxAccountEmailsPerRecipientPerHour", "20"),
        ("MaxAccountEmailsPerHour", "1000"),
        ("MaxRulesPerBot", "500"),
        ("MaxSandboxRetentionDays", "365"),
        ("MaxRulesPerBot", "2147483647"),
        ("MaxSchedulesPerBot", "50"),
        ("MaxSchedulesPerBot", "2147483647"),
        ("MaxLookFramesPerState", "48"),
    ],
)
def test_self_hosted_starts_with_a_limit_raised_past_the_default(rule: str, setting: str) -> None:
    assert _self_hosted({rule: setting}).limit(rule) == int(setting)


@pytest.mark.parametrize(
    ("rule", "setting"),
    [
        ("KeyRingProtection", "-1"),
        ("KeyRingProtection", "7"),
        ("SandboxAdapters", "-1"),
        ("AuditRetention", "99"),
        ("ModelProviders", "-1"),
        ("AllowPrivateAddresses", "not-a-boolean"),
        ("KeyRingProtection", "not-a-protection"),
        ("MaxBotsPerSpace", "0"),
        ("MaxBotsPerSpace", "many"),
    ],
)
@pytest.mark.parametrize("preset", ["self_hosted", "hosted"])
def test_a_rule_that_is_not_one_of_its_values_does_not_start(
    preset: str, rule: str, setting: str
) -> None:
    start = (
        (lambda: _hosted({rule: setting}))
        if preset == "hosted"
        else (lambda: _self_hosted({rule: setting}))
    )

    assert f"{rule} is not one of the values this rule has" in _failure(start)


def test_hosted_with_key_ring_protection_set_to_minus_one_and_no_protection_does_not_start() -> (
    None
):
    message = _failure(lambda: _hosted({"KeyRingProtection": "-1"}, protected_keys=False))

    assert "KeyRingProtection requires" in message


@pytest.mark.parametrize(
    "key",
    [
        "Drover__Policy__Rules__SpaceMayDisableTaintedRunEscalation",
        "Drover__Policy__Rules__AllowEverything",
        "Drover__Policy__Rules__AllowPrivateAddres",
        "Drover__Policy__Colour",
    ],
)
def test_a_key_that_names_no_rule_does_not_start_and_is_named(key: str) -> None:
    message = _failure(lambda: Policy.load({key: "false"}))

    assert key.rsplit("__", 1)[1] in message
    assert _failure(lambda: Policy.resolve(overrides={"AllowEverything": "true"}))


def test_a_key_that_could_be_a_pasted_secret_is_not_repeated() -> None:
    message = _failure(lambda: Policy.load({"Drover__Policy__Rules__sk-live.4f9a/x": "true"}))

    assert "4f9a" not in message


@pytest.mark.parametrize(
    "setting",
    [
        "ConnectionStrings__DroverOwner",
        "Database__Password",
        "Database__PasswordFile",
        "Database__OwnerPassword",
        "Database__OwnerPasswordFile",
        "Database__Mem0Password",
        "Database__Mem0PasswordFile",
    ],
)
def test_the_migration_credential_in_a_server_that_forbids_it_does_not_start_and_names_the_setting(
    setting: str,
) -> None:
    given = {setting.upper(): "given-to-the-wrong-process"}
    hosted = _failure(
        lambda: Policy.load({"DROVER_POLICY": "hosted", **given}, protected_keys=True)
    )
    tightened = _failure(
        lambda: _self_hosted({"AllowMigrationCredentialInServer": "false"}, **given)
    )

    for message in (hosted, tightened):
        assert "AllowMigrationCredentialInServer" in message
        assert setting in message
        assert "given-to-the-wrong-process" not in message
    assert held_migration_settings(given) == [setting]
    assert held_migration_settings({setting: " "}) == []


def test_self_hosted_may_hold_the_migration_credential_in_the_server() -> None:
    policy = _self_hosted(Database__OwnerPassword="generated-for-this-test")

    assert policy.enabled("AllowMigrationCredentialInServer")
    assert not _self_hosted({"AllowMigrationCredentialInServer": "false"}).enabled(
        "AllowMigrationCredentialInServer"
    )


def test_hosted_with_open_registration_and_no_terms_version_does_not_start_and_names_the_rule() -> (
    None
):
    message = _failure(lambda: _hosted({"OpenRegistration": "true"}))

    assert "RequireTermsAcceptance" in message
    assert "TermsVersion" in message


def test_a_refused_combination_of_settings_does_not_start_and_names_what_to_change() -> None:
    # PolicyMatrix.Refusals: each is allowed alone and refused together.
    message = _failure(lambda: _self_hosted({"OpenRegistration": "true"}))

    assert "Drover__Policy__Rules__OpenRegistration" in message
    assert "Drover__Policy__Rules__AllowPrivateAddresses" in message


def test_self_hosted_with_open_registration_starts_once_private_addresses_are_forbidden() -> None:
    policy = _self_hosted({"OpenRegistration": "true", "AllowPrivateAddresses": "false"})

    assert policy.enabled("OpenRegistration")
    assert not policy.enabled("AllowPrivateAddresses")


def test_a_preset_that_does_not_exist_does_not_start() -> None:
    message = _failure(lambda: Policy.load({"DROVER_POLICY": "Hosted"}))

    assert "DROVER_POLICY" in message
    assert "'self_hosted' or 'hosted'" in message


def test_no_preset_means_self_hosted() -> None:
    policy = Policy.load({})

    assert policy.preset == "self_hosted"
    assert policy.values == DEFAULT.values


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(PolicyError) as failure:
        _hosted(
            {"AllowPrivateAddresses": "true", "SandboxAdapters": "-1", "OpenRegistration": "true"},
            protected_keys=False,
        )

    assert len(failure.value.problems) == 5


@pytest.mark.parametrize(
    ("rule", "tighter"),
    [
        ("SandboxAdapters", "HardBoundaryOnly"),
        ("AllowHostStdioMcp", "false"),
        ("AgentRuntimes", "OperatorList"),
        ("AllowedAgentRuntimeKinds", "claude_code"),
        ("SpaceQuotas", "SetByOperator"),
        ("SpaceMayAutoLoadRemoteImages", "false"),
        ("AllowMigrationCredentialInServer", "false"),
        ("AuditRetention", "MinimumEnforced"),
        ("AllowDisablingDataRights", "false"),
        ("AllowTelemetryContent", "false"),
        ("AllowOperatorContentAccess", "false"),
        ("MaxLookFramesPerState", "6"),
        ("MaxLookFrameEdgePixels", "128"),
    ],
)
def test_an_operator_may_tighten_every_rule_and_the_status_page_shows_it(
    rule: str, tighter: str
) -> None:
    # As on the reference server, a deployment that narrows any rule starts. These were refused.
    policy = _self_hosted({rule: tighter})

    assert policy.values[rule] == tighter
    row = next(row for row in policy.status()["rules"] if row["rule"] == rule)  # type: ignore[attr-defined]
    assert row["setting"] == tighter


@pytest.mark.parametrize(
    ("rule", "looser"),
    [
        ("AllowHostStdioMcp", "true"),
        ("AllowTelemetryContent", "true"),
        ("AllowOperatorContentAccess", "true"),
    ],
)
def test_a_rule_off_in_both_presets_cannot_be_turned_on(rule: str, looser: str) -> None:
    for start in (lambda: _self_hosted({rule: looser}), lambda: _hosted({rule: looser})):
        assert f"{rule} is set looser than" in _failure(start)


async def test_registration(database: asyncpg.Connection, app_pool: DatabasePool) -> None:
    policy = Policy.load(
        {
            "Drover__Policy__Rules__OpenRegistration": "true",
            "Drover__Policy__Rules__AllowPrivateAddresses": "false",
            "Drover__Policy__Rules__RequireTermsAcceptance": "true",
            "Drover__Policy__TermsVersion": "v2",
        }
    )
    app = create_app(app_pool, Tickets([Fernet.generate_key()]), policy=policy)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://localhost"
    ) as client:
        assert (await client.get("/api/register")).status_code == 404
        await Accounts(app_pool).create_first(
            f"{uuid4()}@example.test", "Example", secrets.token_urlsafe(20)
        )
        assert (await client.get("/api/register")).json() == {
            "termsVersion": "v2",
            "requiresEmailCode": False,
        }
        await client.get("/api/antiforgery")
        headers = {"X-XSRF-TOKEN": client.cookies["XSRF-TOKEN"]}
        body = {
            "email": f"{uuid4()}@example.test",
            "displayName": "User",
            "password": secrets.token_urlsafe(20),
        }
        assert (await client.post("/api/register", headers=headers, json=body)).status_code == 400
        body["acceptedTermsVersion"] = "v2"
        registered = await client.post("/api/register", headers=headers, json=body)
        assert registered.status_code == 201
        assert len(registered.json()["spaces"]) == 1
        assert (await client.get("/api/status")).json() == policy.status()
        assert (
            await database.fetchval(
                "SELECT count(*) FROM users WHERE terms_version='v2' AND terms_accepted_at IS NOT NULL"
            )
            == 1
        )


def test_deployment_override_limits_and_disabled_capabilities() -> None:
    from drover.policy import _RULES

    # Every rule can be set. The two a self-hosted operator may not have held to their preset
    # value here are left at it by the override below.
    _ACTIVE = set(_RULES)
    settings = {
        f"Drover__Policy__Rules__{name}": "No limit"
        if _RULES[name].isLimit
        else DEFAULT.values[name]
        for name in _ACTIVE
    }
    settings.update(
        {
            "Drover__Policy__Rules__AllowLocalScreen": "false",
            "Drover__Policy__Rules__AllowLiveAvatars": "false",
            "Drover__Policy__Rules__AllowWebTools": "false",
            "Drover__Policy__Rules__MaxMemoryNoteCharacters": "37",
        }
    )
    loaded = Policy.load(settings)
    assert not any(
        loaded.enabled(name) for name in ("AllowLocalScreen", "AllowLiveAvatars", "AllowWebTools")
    )
    assert loaded.limit("MaxMemoryNoteCharacters") == 37
    for name in _ACTIVE - {"MaxMemoryNoteCharacters"}:
        if _RULES[name].isLimit:
            assert loaded.limit(name) == 2147483647
    with pytest.raises(ValueError):
        Policy.load({**settings, "drover__policy__rules__allowlocalscreen": "true"})


def _bounds_search(rule: str, setting: int, field: str, space: str | None) -> None:
    """Both presets start at one value, and only an operator of their own server may go past it."""

    def effective(policy: Policy, chosen: int | None = None) -> int:
        settings = json.dumps({} if space is None or chosen is None else {space: chosen})
        limit = getattr(SearchLimits.resolve(policy, settings), field)
        assert isinstance(limit, int)
        return limit

    assert effective(_self_hosted()) == effective(_hosted()) == setting
    raised = _self_hosted({rule: str(setting * 10)})
    assert effective(raised) == setting * 10
    unlimited = _self_hosted({rule: "No limit"})
    assert unlimited.values[rule] == "No limit"
    assert effective(unlimited) == UNLIMITED
    assert effective(_hosted({rule: "1"})) == 1
    for looser in (str(setting + 1), "No limit"):
        assert rule in _failure(partial(_hosted, {rule: looser}))
    if space:
        assert effective(_hosted(), 1) == 1
        assert effective(_hosted(), setting + 1) == setting
        assert effective(raised, setting * 11) == setting * 10


def test_search_limits_have_defaults_a_hosted_cap_and_only_narrow() -> None:
    _bounds_search("MaxSearchCandidates", 2000, "candidates", "max_search_candidates")
    _bounds_search("MaxSearchSeconds", 5, "seconds", "max_search_seconds")
    _bounds_search("MaxSearchQueryLength", 200, "characters", "max_search_query_length")


def test_hosted_preset_sets_the_concurrent_search_rules() -> None:
    person = "max_concurrent_searches_per_user"
    space = "max_concurrent_searches_per_space"
    _bounds_search("MaxConcurrentSearchesPerUser", 2, "per_user", person)
    _bounds_search("MaxConcurrentSearchesPerSpace", 4, "per_space", space)
    # The whole server's number is nothing a space has a say in.
    _bounds_search("MaxConcurrentSearches", 16, "everywhere", None)


def test_native_refresh_limit_is_independent_and_hosted_can_only_tighten() -> None:
    rule = "MaxNativeRefreshesPerMinute"
    assert _self_hosted({rule: "240"}).limit(rule) == 240
    assert _hosted({rule: "60"}).limit(rule) == 60
    with pytest.raises(PolicyError):
        _hosted({rule: "121"})
