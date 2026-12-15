namespace Drover.Domain.Policy;

public static class DeploymentPolicyExtensions
{
    #region Public Methods

    /// <summary>
    /// The hosted preset: every rule at its strict value, except the permissions the owner decided stay on because
    /// other rules bound them (<see cref="PolicyRule.IsAllowedWhenHosted"/>). Registration stays off until the
    /// operator turns it on.
    /// </summary>
    public static DeploymentPolicy AsHosted(this DeploymentPolicy policy) =>
        policy
            .WithoutPrivateAddresses()
            .WithBoundedModelDiscovery()
            .WithBoundedToolServers()
            .WithoutToolConnections()
            .WithBoundedSandboxes()
            .WithBoundedSandboxSecrets()
            .WithBoundedBroker()
            .WithBoundedGitAccounts()
            .WithPersonalGitTokens()
            .WithBoundedBotsPerSpace()
            .WithBoundedRules()
            .WithAskKeptAsking()
            .WithBoundedSchedules()
            .WithoutCallRoutines()
            .WithPacedInitiative()
            .WithBoundedFiles()
            .WithBoundedDelegation()
            .WithBoundedRuns()
            .WithOperatorApprovedProviders()
            .WithVerifiedRegistrationOnly()
            .WithQuotasFromTheOperator()
            .WithSpacesUnableToLoosen()
            .WithProtectedKeyRing()
            .WithoutMigrationCredential()
            .WithEnforcedAuditRetention()
            .WithGuaranteedDataRights()
            .WithServerStatusForTheOperatorOnly()
            .WithoutWrittenRulePatterns()
            .WithBoundedConversationSummaries()
            .WithoutJudgedRules()
            .WithoutScreenPilot()
            .WithBoundedMemory()
            .WithoutWebTools()
            .WithoutImageGeneration()
            .WithBoundedLookGeneration()
            .WithBoundedPushTests()
            .WithBoundedVoice()
            .WithoutPhoneCalls();

    public static DeploymentPolicy WithBoundedVoice(this DeploymentPolicy policy) =>
        policy with
        {
            MaxVoiceRecordingBytes = DeploymentPolicy.HostedMaxVoiceRecordingBytes,
            MaxReadAloudCharacters = DeploymentPolicy.HostedMaxReadAloudCharacters,
            MaxCallMinutes = DeploymentPolicy.HostedMaxCallMinutes,
        };

    public static DeploymentPolicy WithoutPhoneCalls(this DeploymentPolicy policy) =>
        policy with
        {
            AllowPhoneCalls = false,
            AllowLiveAvatars = false,
            MaxPhoneCallMinutes = DeploymentPolicy.HostedMaxPhoneCallMinutes,
        };

    public static DeploymentPolicy WithBoundedPushTests(this DeploymentPolicy policy) =>
        policy with { MaxPushTestsPerMinute = DeploymentPolicy.HostedMaxPushTestsPerMinute };

    public static DeploymentPolicy WithoutPrivateAddresses(this DeploymentPolicy policy) =>
        policy with { AllowPrivateAddresses = false };

    public static DeploymentPolicy WithoutToolConnections(this DeploymentPolicy policy) =>
        policy with { AllowToolConnections = false };

    public static DeploymentPolicy WithBoundedToolServers(this DeploymentPolicy policy) =>
        policy with
        {
            MaxToolResponseBytes = DeploymentPolicy.HostedMaxToolResponseBytes,
            MaxToolsPerConnection = DeploymentPolicy.HostedMaxToolsPerConnection,
            MaxToolSignInRenewalsPerPass = DeploymentPolicy.HostedMaxToolSignInRenewalsPerPass,
        };

    public static DeploymentPolicy WithBoundedModelDiscovery(this DeploymentPolicy policy) =>
        policy with
        {
            MaxModelListBytes = DeploymentPolicy.HostedMaxModelListBytes,
            MaxModelsPerConnection = DeploymentPolicy.HostedMaxModelsPerConnection,
        };

    public static DeploymentPolicy WithBoundedSandboxes(this DeploymentPolicy policy) =>
        policy with
        {
            SandboxAdapters = SandboxAdapterSet.HardBoundaryOnly,
            MaxSandboxCommandSeconds = DeploymentPolicy.HostedMaxSandboxCommandSeconds,
            MaxSandboxFileBytes = DeploymentPolicy.HostedMaxSandboxFileBytes,
            MaxSandboxIdleMinutes = DeploymentPolicy.HostedMaxSandboxIdleMinutes,
            MaxSandboxCpu = DeploymentPolicy.HostedMaxSandboxCpu,
            MaxSandboxMemoryMb = DeploymentPolicy.HostedMaxSandboxMemoryMb,
            MaxSandboxRetentionDays = DeploymentPolicy.HostedMaxSandboxRetentionDays,
            AllowOpenSandboxNetwork = false,
            AllowDesktopSandboxes = false,
        };

    public static DeploymentPolicy WithBoundedDelegation(this DeploymentPolicy policy) =>
        policy with
        {
            MaxRunsPerDelegationTree = DeploymentPolicy.HostedMaxRunsPerDelegationTree,
            MaxDelegationTreeCostCents = DeploymentPolicy.HostedMaxDelegationTreeCostCents,
        };

    public static DeploymentPolicy WithBoundedRuns(this DeploymentPolicy policy) =>
        policy with
        {
            MaxStepsPerRun = DeploymentPolicy.HostedMaxStepsPerRun,
            MaxUnmeteredModelCallsPerRun = DeploymentPolicy.HostedMaxUnmeteredModelCallsPerRun,
            MaxTokensPerRun = DeploymentPolicy.HostedMaxTokensPerRun,
        };

    public static DeploymentPolicy WithBoundedBotsPerSpace(this DeploymentPolicy policy) =>
        policy with { MaxBotsPerSpace = DeploymentPolicy.HostedMaxBotsPerSpace };

    public static DeploymentPolicy WithBoundedRules(this DeploymentPolicy policy) =>
        policy with { MaxRulesPerBot = DeploymentPolicy.HostedMaxRulesPerBot };

    public static DeploymentPolicy WithAskKeptAsking(this DeploymentPolicy policy) =>
        policy with { LoosestApprovalLevel = ApprovalLevel.AskBeforeWrites };

    public static DeploymentPolicy WithBoundedSandboxSecrets(this DeploymentPolicy policy) =>
        policy with { MaxSandboxSecretsPerSpace = DeploymentPolicy.HostedMaxSandboxSecretsPerSpace };

    public static DeploymentPolicy WithBoundedBroker(this DeploymentPolicy policy) =>
        policy with
        {
            MaxBrokerConnectionsPerSandbox = DeploymentPolicy.HostedMaxBrokerConnectionsPerSandbox,
            MaxBrokerMegabytesPerSandboxPerHour = DeploymentPolicy.HostedMaxBrokerMegabytesPerSandboxPerHour,
        };

    public static DeploymentPolicy WithBoundedGitAccounts(this DeploymentPolicy policy) =>
        policy with { MaxGitAccountsPerSpace = DeploymentPolicy.HostedMaxGitAccountsPerSpace };

    public static DeploymentPolicy WithPersonalGitTokens(this DeploymentPolicy policy) =>
        policy with { GitTokens = GitTokenOwner.Person };

    public static DeploymentPolicy WithBoundedSchedules(this DeploymentPolicy policy) =>
        policy with
        {
            MinScheduleIntervalMinutes = DeploymentPolicy.HostedMinScheduleIntervalMinutes,
            MaxSchedulesPerSpace = DeploymentPolicy.HostedMaxSchedulesPerSpace,
            MaxSchedulesPerBot = DeploymentPolicy.HostedMaxSchedulesPerBot,
        };

    public static DeploymentPolicy WithoutCallRoutines(this DeploymentPolicy policy) =>
        policy with
        {
            AllowCallRoutines = false,
            MaxCallBodyBytes = DeploymentPolicy.HostedMaxCallBodyBytes,
            MaxCallsPerRoutinePerHour = DeploymentPolicy.HostedMaxCallsPerRoutinePerHour,
            MaxCallDeliveriesPerRoutinePerDay = DeploymentPolicy.HostedMaxCallDeliveriesPerRoutinePerDay,
            RoutineDeliveryLogDays = DeploymentPolicy.DefaultRoutineDeliveryLogDays,
        };

    public static DeploymentPolicy WithPacedInitiative(this DeploymentPolicy policy) =>
        policy with
        {
            InitiativeCheckMinutes = DeploymentPolicy.HostedInitiativeCheckMinutes,
            InitiativePassMinutes = DeploymentPolicy.HostedInitiativePassMinutes,
        };

    public static DeploymentPolicy WithBoundedFiles(this DeploymentPolicy policy) =>
        policy with
        {
            MaxFileBytes = DeploymentPolicy.HostedMaxFileBytes,
            MaxFilesPerMessage = DeploymentPolicy.HostedMaxFilesPerMessage,
            MaxSpaceFileMegabytes = DeploymentPolicy.HostedMaxSpaceFileMegabytes,
            MaxDocumentPages = DeploymentPolicy.HostedMaxDocumentPages,
        };

    /// <summary>Whether a set lets the server register a provider, by whether the provider is a hard isolation boundary.</summary>
    public static bool Allows(this SandboxAdapterSet set, bool hardBoundary) =>
        hardBoundary || set is SandboxAdapterSet.All;

    public static DeploymentPolicy WithOperatorApprovedProviders(this DeploymentPolicy policy) =>
        policy with
        {
            SubscriptionSignIn = SubscriptionSignInMode.OnlyWithOperatorApproval,
            AgentRuntimes = AgentRuntimeSet.OperatorList,
            ModelProviders = ModelProviderSet.OperatorList,
            DecisionModelKinds = ModelProviderSet.OperatorList,
        };

    public static DeploymentPolicy WithVerifiedRegistrationOnly(this DeploymentPolicy policy) =>
        policy with { RequireEmailVerification = true, RequireTermsAcceptance = true };

    public static DeploymentPolicy WithQuotasFromTheOperator(this DeploymentPolicy policy) =>
        policy with { SpaceQuotas = QuotaMode.SetByOperator };

    public static DeploymentPolicy WithSpacesUnableToLoosen(this DeploymentPolicy policy) =>
        policy with { SpaceMayAutoLoadRemoteImages = false };

    public static DeploymentPolicy WithProtectedKeyRing(this DeploymentPolicy policy) =>
        policy with { KeyRingProtection = KeyRingProtection.CertificateOrKeyService };

    public static DeploymentPolicy WithoutMigrationCredential(this DeploymentPolicy policy) =>
        policy with { AllowMigrationCredentialInServer = false };

    public static DeploymentPolicy WithEnforcedAuditRetention(this DeploymentPolicy policy) =>
        policy with { AuditRetention = AuditRetentionMode.MinimumEnforced };

    public static DeploymentPolicy WithGuaranteedDataRights(this DeploymentPolicy policy) =>
        policy with { AllowDisablingDataRights = false };

    public static DeploymentPolicy WithServerStatusForTheOperatorOnly(this DeploymentPolicy policy) =>
        policy with { SpaceAdminsSeeServerStatus = false };

    public static DeploymentPolicy WithoutWrittenRulePatterns(this DeploymentPolicy policy) =>
        policy with { AllowWrittenRulePatterns = false };

    public static DeploymentPolicy WithBoundedConversationSummaries(this DeploymentPolicy policy) =>
        policy with { MaxConversationSummarySeconds = DeploymentPolicy.HostedMaxConversationSummarySeconds };

    public static DeploymentPolicy WithoutJudgedRules(this DeploymentPolicy policy) =>
        policy with
        {
            AllowJudgedRules = false,
            MaxJudgedRuleSeconds = DeploymentPolicy.HostedMaxJudgedRuleSeconds,
            MaxJudgedChecksPerRun = DeploymentPolicy.HostedMaxJudgedChecksPerRun,
        };

    public static DeploymentPolicy WithoutScreenPilot(this DeploymentPolicy policy) =>
        policy with
        {
            AllowScreenPilot = false,
            MaxPilotActions = DeploymentPolicy.HostedMaxPilotActions,
            MaxPilotSeconds = DeploymentPolicy.HostedMaxPilotSeconds,
        };

    public static DeploymentPolicy WithBoundedMemory(this DeploymentPolicy policy) =>
        policy with
        {
            MaxMemoryNoteCharacters = DeploymentPolicy.HostedMaxMemoryNoteCharacters,
            MaxMemoryCharactersPerPerson = DeploymentPolicy.HostedMaxMemoryCharactersPerPerson,
            AllowMemoryService = false,
        };

    public static DeploymentPolicy WithoutWebTools(this DeploymentPolicy policy) =>
        policy with
        {
            AllowWebTools = false,
            MaxWebPageBytes = DeploymentPolicy.HostedMaxWebPageBytes,
            MaxWebRequestSeconds = DeploymentPolicy.HostedMaxWebRequestSeconds,
        };

    public static DeploymentPolicy WithoutImageGeneration(this DeploymentPolicy policy) =>
        policy with { AllowImageGeneration = false };

    public static DeploymentPolicy WithBoundedLookGeneration(this DeploymentPolicy policy) =>
        policy with
        {
            MaxGeneratedLookOptions = DeploymentPolicy.HostedMaxGeneratedLookOptions,
            MaxLookFramesPerState = DeploymentPolicy.HostedMaxLookFramesPerState,
            MaxLookFrameEdgePixels = DeploymentPolicy.HostedMaxLookFrameEdgePixels,
        };

    #endregion
}
