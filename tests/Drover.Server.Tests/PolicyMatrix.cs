namespace Drover.Server.Tests;

/// <summary>One row per rule of <see cref="DeploymentPolicy"/>: its setting under each preset.</summary>
public sealed record PolicyMatrixRow(string Rule, string SelfHosted, string Hosted)
{
    public string For(string preset) => preset == DeploymentPolicy.HostedName ? Hosted : SelfHosted;
}

/// <summary>
/// Settings the server refuses to start with together, though each is allowed alone. <see cref="Names"/> are the
/// settings the refusal must name, so the operator knows what to change.
/// </summary>
public sealed record PolicyRefusalRow(string Preset, IReadOnlyDictionary<string, string> Rules, IReadOnlyList<string> Names);

/// <summary>
/// The table the matrix tests run from. Adding a property to <see cref="DeploymentPolicy"/> without a row here
/// fails <c>Every_rule_of_the_policy_has_a_row_in_the_matrix</c>, so no rule ships without a stated value for
/// both presets and a test that starts the server under each.
/// </summary>
public static class PolicyMatrix
{
    #region Properties

    public static IReadOnlyList<PolicyMatrixRow> Rows { get; } =
    [
        new(nameof(DeploymentPolicy.AllowPrivateAddresses), "true", "false"),
        new(nameof(DeploymentPolicy.MaxModelListBytes), "8388608", "2097152"),
        new(nameof(DeploymentPolicy.MaxModelsPerConnection), "5000", "1000"),
        new(nameof(DeploymentPolicy.AllowToolConnections), "true", "false"),
        new(nameof(DeploymentPolicy.MaxToolResponseBytes), "8388608", "2097152"),
        new(nameof(DeploymentPolicy.MaxToolsPerConnection), "500", "200"),
        new(nameof(DeploymentPolicy.MaxToolSignInRenewalsPerPass), "50", "20"),
        new(nameof(DeploymentPolicy.MaxToolSignInRenewalPassesPerHour), "12", "12"),
        new(nameof(DeploymentPolicy.MaxToolSignInRenewalLeadMinutes), "15", "15"),
        new(nameof(DeploymentPolicy.SandboxAdapters), "All", "HardBoundaryOnly"),
        new(nameof(DeploymentPolicy.MaxSandboxCommandSeconds), "3600", "600"),
        new(nameof(DeploymentPolicy.MaxSandboxFileBytes), "52428800", "10485760"),
        new(nameof(DeploymentPolicy.MaxSandboxIdleMinutes), "60", "15"),
        new(nameof(DeploymentPolicy.MaxSandboxCpu), "No limit", "2"),
        new(nameof(DeploymentPolicy.MaxSandboxMemoryMb), "No limit", "2048"),
        new(nameof(DeploymentPolicy.MaxSandboxRetentionDays), "No limit", "14"),
        new(nameof(DeploymentPolicy.AllowOpenSandboxNetwork), "true", "false"),
        new(nameof(DeploymentPolicy.AllowDesktopSandboxes), "true", "false"),
        new(nameof(DeploymentPolicy.AllowLocalConnectors), "true", "true"),
        new(nameof(DeploymentPolicy.AllowLocalScreen), "true", "true"),
        new(nameof(DeploymentPolicy.AllowBotsBuildingBots), "true", "true"),
        new(nameof(DeploymentPolicy.AllowBotMessaging), "true", "true"),
        new(nameof(DeploymentPolicy.MaxBotsPerSpace), "1000", "100"),
        new(nameof(DeploymentPolicy.MaxRulesPerBot), "50", "50"),
        new(nameof(DeploymentPolicy.LoosestApprovalLevel), "NeverAsk", "AskBeforeWrites"),
        new(nameof(DeploymentPolicy.MinScheduleIntervalMinutes), "1", "15"),
        new(nameof(DeploymentPolicy.InitiativeCheckMinutes), "15", "15"),
        new(nameof(DeploymentPolicy.InitiativePassMinutes), "30", "30"),
        new(nameof(DeploymentPolicy.MaxSchedulesPerSpace), "1000", "100"),
        new(nameof(DeploymentPolicy.MaxSchedulesPerBot), "20", "20"),
        new(nameof(DeploymentPolicy.AllowCallRoutines), "true", "false"),
        new(nameof(DeploymentPolicy.MaxCallBodyBytes), "1048576", "262144"),
        new(nameof(DeploymentPolicy.MaxCallsPerRoutinePerHour), "60", "60"),
        new(nameof(DeploymentPolicy.MaxCallDeliveriesPerRoutinePerDay), "500", "100"),
        new(nameof(DeploymentPolicy.RoutineDeliveryLogDays), "7", "7"),
        new(nameof(DeploymentPolicy.MaxSandboxSecretsPerSpace), "100", "50"),
        new(nameof(DeploymentPolicy.MaxBrokerConnectionsPerSandbox), "64", "64"),
        new(nameof(DeploymentPolicy.MaxBrokerMegabytesPerSandboxPerHour), "No limit", "500"),
        new(nameof(DeploymentPolicy.MaxGitAccountsPerSpace), "50", "10"),
        new(nameof(DeploymentPolicy.GitTokens), "Space", "Person"),
        new(nameof(DeploymentPolicy.MaxFileBytes), "26214400", "10485760"),
        new(nameof(DeploymentPolicy.MaxFilesPerMessage), "10", "5"),
        new(nameof(DeploymentPolicy.MaxSpaceFileMegabytes), "10240", "1024"),
        new(nameof(DeploymentPolicy.MaxDocumentPages), "500", "100"),
        new(nameof(DeploymentPolicy.MaxDelegationDepth), "5", "5"),
        new(nameof(DeploymentPolicy.MaxRunsPerDelegationTree), "No limit", "50"),
        new(nameof(DeploymentPolicy.MaxDelegationTreeCostCents), "10000", "1000"),
        new(nameof(DeploymentPolicy.MaxCardsPerReply), "3", "3"),
        new(nameof(DeploymentPolicy.MaxCardBytes), "16384", "16384"),
        new(nameof(DeploymentPolicy.MaxCardReplies), "4", "4"),
        new(nameof(DeploymentPolicy.MaxCardChoices), "8", "8"),
        new(nameof(DeploymentPolicy.MaxCardFormFields), "6", "6"),
        new(nameof(DeploymentPolicy.MaxCardChecklistItems), "20", "20"),
        new(nameof(DeploymentPolicy.MaxCardTableColumns), "8", "8"),
        new(nameof(DeploymentPolicy.MaxCardTableRows), "50", "50"),
        new(nameof(DeploymentPolicy.MaxCardBoardFigures), "4", "4"),
        new(nameof(DeploymentPolicy.MaxCardBoardStates), "6", "6"),
        new(nameof(DeploymentPolicy.MaxCardBoardRows), "8", "8"),
        new(nameof(DeploymentPolicy.MaxStepsPerRun), "No limit", "50"),
        new(nameof(DeploymentPolicy.MaxUnmeteredModelCallsPerRun), "200", "50"),
        new(nameof(DeploymentPolicy.MaxTokensPerRun), "No limit", "2000000"),
        new(nameof(DeploymentPolicy.AllowHostStdioMcp), "false", "false"),
        new(nameof(DeploymentPolicy.SubscriptionSignIn), "Available", "OnlyWithOperatorApproval"),
        new(nameof(DeploymentPolicy.AgentRuntimes), "All", "OperatorList"),
        new(nameof(DeploymentPolicy.AllowedAgentRuntimeKinds), "None", "None"),
        new(nameof(DeploymentPolicy.ModelProviders), "All", "OperatorList"),
        new(nameof(DeploymentPolicy.AllowedModelProviderKinds), "None", "None"),
        new(nameof(DeploymentPolicy.DecisionModelKinds), "All", "OperatorList"),
        new(nameof(DeploymentPolicy.AllowedDecisionModelKinds), "None", "None"),
        new(nameof(DeploymentPolicy.OpenRegistration), "false", "false"),
        new(nameof(DeploymentPolicy.RequireEmailVerification), "false", "true"),
        new(nameof(DeploymentPolicy.RequireTermsAcceptance), "false", "true"),
        new(nameof(DeploymentPolicy.RequireSetupCode), "true", "true"),
        new(nameof(DeploymentPolicy.SpaceQuotas), "Unlimited", "SetByOperator"),
        new(nameof(DeploymentPolicy.SpaceMayAutoLoadRemoteImages), "true", "false"),
        new(nameof(DeploymentPolicy.KeyRingProtection), "FilePermissions", "CertificateOrKeyService"),
        new(nameof(DeploymentPolicy.AllowMigrationCredentialInServer), "true", "false"),
        new(nameof(DeploymentPolicy.AuditRetention), "OperatorChoice", "MinimumEnforced"),
        new(nameof(DeploymentPolicy.AllowDisablingDataRights), "true", "false"),
        new(nameof(DeploymentPolicy.AllowTelemetryContent), "false", "false"),
        new(nameof(DeploymentPolicy.AllowOperatorContentAccess), "false", "false"),
        new(nameof(DeploymentPolicy.SpaceAdminsSeeServerStatus), "true", "false"),
        new(nameof(DeploymentPolicy.AllowWrittenRulePatterns), "false", "false"),
        new(nameof(DeploymentPolicy.AllowConversationSummaries), "true", "true"),
        new(nameof(DeploymentPolicy.MaxConversationSummarySeconds), "120", "60"),
        new(nameof(DeploymentPolicy.AllowJudgedRules), "true", "false"),
        new(nameof(DeploymentPolicy.MaxJudgedRuleSeconds), "5", "3"),
        new(nameof(DeploymentPolicy.MaxJudgedChecksPerRun), "No limit", "200"),
        new(nameof(DeploymentPolicy.AllowScreenPilot), "true", "false"),
        new(nameof(DeploymentPolicy.MaxPilotActions), "60", "30"),
        new(nameof(DeploymentPolicy.MaxPilotSeconds), "120", "60"),
        new(nameof(DeploymentPolicy.MaxMemoryNoteCharacters), "1000", "500"),
        new(nameof(DeploymentPolicy.MaxMemoryCharactersPerPerson), "20000", "8000"),
        new(nameof(DeploymentPolicy.AllowMemoryService), "true", "false"),
        new(nameof(DeploymentPolicy.AllowInitiative), "true", "true"),
        new(nameof(DeploymentPolicy.AllowWebTools), "true", "false"),
        new(nameof(DeploymentPolicy.MaxWebPageBytes), "4194304", "1048576"),
        new(nameof(DeploymentPolicy.MaxWebRequestSeconds), "30", "15"),
        new(nameof(DeploymentPolicy.AllowImageGeneration), "true", "false"),
        new(nameof(DeploymentPolicy.MaxGeneratedLookOptions), "4", "4"),
        new(nameof(DeploymentPolicy.MaxLookFramesPerState), "24", "12"),
        new(nameof(DeploymentPolicy.MaxLookFrameEdgePixels), "512", "256"),
        new(nameof(DeploymentPolicy.MaxPushTestsPerMinute), "5", "3"),
        new(nameof(DeploymentPolicy.MaxVoiceRecordingBytes), "26214400", "10485760"),
        new(nameof(DeploymentPolicy.MaxReadAloudCharacters), "No limit", "8000"),
        new(nameof(DeploymentPolicy.MaxCallMinutes), "No limit", "30"),
        new(nameof(DeploymentPolicy.AllowLiveAvatars), "true", "false"),
        new(nameof(DeploymentPolicy.AllowPhoneCalls), "true", "false"),
        new(nameof(DeploymentPolicy.AllowExpoPush), "false", "false"),
        new(nameof(DeploymentPolicy.MaxPhoneCallMinutes), "15", "10"),
    ];

    /// <summary>
    /// Combinations a server refuses at start. <c>PolicyStartupTests</c> starts the server with each and checks the
    /// refusal names every setting in the row.
    /// </summary>
    public static IReadOnlyList<PolicyRefusalRow> Refusals { get; } =
    [
        new(
            DeploymentPolicy.SelfHostedName,
            new Dictionary<string, string> { [nameof(DeploymentPolicy.OpenRegistration)] = "true" },
            [
                $"Drover:Policy:Rules:{nameof(DeploymentPolicy.OpenRegistration)}",
                $"Drover:Policy:Rules:{nameof(DeploymentPolicy.AllowPrivateAddresses)}",
            ]),
    ];

    #endregion

    #region Public Methods

    public static string Setting(string rule, string preset) =>
        Rows.Single(row => row.Rule == rule).For(preset);

    #endregion
}
