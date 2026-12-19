namespace Drover.Domain.Policy;

/// <summary>
/// Everything that differs between a server for one household and a service for strangers, as one typed value
/// per rule. Feature code asks one rule a specific question and never asks which preset is selected. A property
/// without an entry in <see cref="Rules"/> and a row in the matrix test fails the build.
/// </summary>
public sealed record DeploymentPolicy
{
    #region Constants

    public const string SelfHostedName = "self_hosted";

    public const string HostedName = "hosted";

    public const int SelfHostedMaxModelListBytes = 8 * 1024 * 1024;

    public const int HostedMaxModelListBytes = 2 * 1024 * 1024;

    public const int SelfHostedMaxModelsPerConnection = 5000;

    public const int HostedMaxModelsPerConnection = 1000;

    public const int SelfHostedMaxToolResponseBytes = 8 * 1024 * 1024;

    public const int HostedMaxToolResponseBytes = 2 * 1024 * 1024;

    public const int SelfHostedMaxToolsPerConnection = 500;

    public const int HostedMaxToolsPerConnection = 200;

    public const int SelfHostedMaxToolSignInRenewalsPerPass = 50;

    public const int HostedMaxToolSignInRenewalsPerPass = 20;

    public const int ToolSignInRenewalPassesEachHour = 12;

    public const int ToolSignInRenewalLeadMinutes = 15;

    public const int SelfHostedMaxSandboxCommandSeconds = 3600;

    public const int HostedMaxSandboxCommandSeconds = 600;

    public const int SelfHostedMaxSandboxFileBytes = 50 * 1024 * 1024;

    public const int HostedMaxSandboxFileBytes = 10 * 1024 * 1024;

    public const int SelfHostedMaxSandboxIdleMinutes = 60;

    public const int HostedMaxSandboxIdleMinutes = 15;

    /// <summary>No limit on the cores of a bot's sandbox on a self-hosted server; the hosted preset allows two.</summary>
    public const int SelfHostedMaxSandboxCpu = int.MaxValue;

    public const int HostedMaxSandboxCpu = 2;

    /// <summary>No limit on the memory of a bot's sandbox on a self-hosted server; the hosted preset allows 2 GB.</summary>
    public const int SelfHostedMaxSandboxMemoryMb = int.MaxValue;

    public const int HostedMaxSandboxMemoryMb = 2048;

    /// <summary>
    /// No limit on how long a retired sandbox may be kept on a self-hosted server; the hosted preset keeps it short.
    /// </summary>
    public const int SelfHostedMaxSandboxRetentionDays = int.MaxValue;

    public const int HostedMaxSandboxRetentionDays = 14;

    public const int SelfHostedMaxConversationSummarySeconds = 120;

    public const int HostedMaxConversationSummarySeconds = 60;

    public const int SelfHostedMaxJudgedRuleSeconds = 5;

    public const int HostedMaxJudgedRuleSeconds = 3;

    public const int SelfHostedMaxJudgedChecksPerRun = int.MaxValue;

    public const int HostedMaxJudgedChecksPerRun = 200;

    public const int SelfHostedMaxPilotActions = 60;

    public const int HostedMaxPilotActions = 30;

    public const int SelfHostedMaxPilotSeconds = 120;

    public const int HostedMaxPilotSeconds = 60;

    public const int SelfHostedMaxBotsPerSpace = 1000;

    public const int HostedMaxBotsPerSpace = 100;

    public const int SelfHostedMaxRulesPerBot = 50;

    public const int HostedMaxRulesPerBot = 50;

    public const int SelfHostedMinScheduleIntervalMinutes = 1;

    public const int HostedMinScheduleIntervalMinutes = 15;

    public const int SelfHostedInitiativeCheckMinutes = 15;

    public const int HostedInitiativeCheckMinutes = 15;

    public const int SelfHostedInitiativePassMinutes = 30;

    public const int HostedInitiativePassMinutes = 30;

    public const int SelfHostedMaxSchedulesPerSpace = 1000;

    public const int HostedMaxSchedulesPerSpace = 100;

    public const int SelfHostedMaxSchedulesPerBot = 20;

    public const int HostedMaxSchedulesPerBot = 20;

    public const int SelfHostedMaxCallBodyBytes = 1_048_576;

    public const int HostedMaxCallBodyBytes = 262_144;

    public const int SelfHostedMaxCallsPerRoutinePerHour = 60;

    public const int HostedMaxCallsPerRoutinePerHour = 60;

    public const int SelfHostedMaxCallDeliveriesPerRoutinePerDay = 500;

    public const int HostedMaxCallDeliveriesPerRoutinePerDay = 100;

    public const int DefaultRoutineDeliveryLogDays = 7;

    public const int SelfHostedMaxSandboxSecretsPerSpace = 100;

    public const int HostedMaxSandboxSecretsPerSpace = 50;

    public const int SelfHostedMaxBrokerConnectionsPerSandbox = 64;

    public const int HostedMaxBrokerConnectionsPerSandbox = 64;

    public const int SelfHostedMaxBrokerMegabytesPerSandboxPerHour = int.MaxValue;

    public const int HostedMaxBrokerMegabytesPerSandboxPerHour = 500;

    public const int SelfHostedMaxGitAccountsPerSpace = 50;

    public const int HostedMaxGitAccountsPerSpace = 10;

    public const int SelfHostedMaxFileBytes = 25 * 1024 * 1024;

    public const int HostedMaxFileBytes = 10 * 1024 * 1024;

    public const int SelfHostedMaxFilesPerMessage = 10;

    public const int HostedMaxFilesPerMessage = 5;

    public const int SelfHostedMaxSpaceFileMegabytes = 10 * 1024;

    public const int HostedMaxSpaceFileMegabytes = 1024;

    public const int SelfHostedMaxDocumentPages = 500;

    public const int HostedMaxDocumentPages = 100;

    public const int SelfHostedMaxGeneratedLookOptions = 4;

    public const int HostedMaxGeneratedLookOptions = 4;

    public const int SelfHostedMaxLookFramesPerState = 24;

    public const int HostedMaxLookFramesPerState = 12;

    public const int SelfHostedMaxLookFrameEdgePixels = 512;

    public const int HostedMaxLookFrameEdgePixels = 256;

    public const int DelegationDepth = 5;

    /// <summary>No limit on the runs of one tree: a self-hosted tree is bounded by its cost and its depth.</summary>
    public const int SelfHostedMaxRunsPerDelegationTree = int.MaxValue;

    public const int HostedMaxRunsPerDelegationTree = 50;

    public const int SelfHostedMaxDelegationTreeCostCents = 10_000;

    public const int HostedMaxDelegationTreeCostCents = 1_000;

    /// <summary>
    /// No limit on model calls: every run is bounded by its tokens.
    /// Every limit narrows by taking the lower, so the largest number stands for none.
    /// </summary>
    public const int SelfHostedMaxStepsPerRun = int.MaxValue;

    public const int HostedMaxStepsPerRun = 50;

    /// <summary>
    /// The most model calls of one run whose usage was missing or zero before the run stops. A server that reports
    /// no tokens would otherwise keep a run going for ever when no other limit is set.
    /// </summary>
    public const int SelfHostedMaxUnmeteredModelCallsPerRun = 200;

    public const int HostedMaxUnmeteredModelCallsPerRun = 50;

    /// <summary>No limit on tokens: a person pays their own model, so the server sets no ceiling of its own.</summary>
    public const int SelfHostedMaxTokensPerRun = int.MaxValue;

    /// <summary>A recording is held in memory while it is sent on, so even a self-hosted server starts with a bound.</summary>
    public const int SelfHostedMaxVoiceRecordingBytes = 25 * 1024 * 1024;

    public const int HostedMaxVoiceRecordingBytes = 10 * 1024 * 1024;

    /// <summary>No limit on how much text is read aloud: the space pays its own speech model.</summary>
    public const int SelfHostedMaxReadAloudCharacters = int.MaxValue;

    public const int HostedMaxReadAloudCharacters = 8000;

    /// <summary>No limit on how long a live call lasts.</summary>
    public const int SelfHostedMaxCallMinutes = int.MaxValue;

    public const int HostedMaxCallMinutes = 30;

    /// <summary>
    /// The default minutes one outbound phone call may run on a self-hosted server; the operator may raise it,
    /// to <see cref="int.MaxValue"/> for no limit.
    /// </summary>
    public const int SelfHostedMaxPhoneCallMinutes = 15;

    public const int HostedMaxPhoneCallMinutes = 10;

    public const int HostedMaxTokensPerRun = 2_000_000;

    public const int SelfHostedMaxMemoryNoteCharacters = 1000;

    public const int HostedMaxMemoryNoteCharacters = 500;

    public const int SelfHostedMaxMemoryCharactersPerPerson = 20_000;

    public const int HostedMaxMemoryCharactersPerPerson = 8000;

    public const int SelfHostedMaxWebPageBytes = 4 * 1024 * 1024;

    public const int HostedMaxWebPageBytes = 1024 * 1024;

    public const int SelfHostedMaxWebRequestSeconds = 30;

    public const int HostedMaxWebRequestSeconds = 15;

    public const int SelfHostedMaxPushTestsPerMinute = 5;

    public const int HostedMaxPushTestsPerMinute = 3;

    #endregion

    #region Public Methods

    /// <summary>
    /// The rules whose value is looser than the preset allows. A rule the operator may set freely never counts, and
    /// with <paramref name="limitsAreDefaults"/>, as on a self-hosted server, neither does a limit (there a limit is
    /// a safe starting value the operator may raise, never a ceiling on what they can do with their own server) or a
    /// rule the self-hosted preset lets its operator loosen.
    /// </summary>
    public IReadOnlyList<string> FindLoosenedRules(DeploymentPolicy preset, bool limitsAreDefaults = false) =>
    [
        .. Rules
            .Where(rule => rule.IsLocked && !(limitsAreDefaults && (rule.IsLimit || rule.SelfHostedMayLoosen)) && rule.Looseness(this) > rule.Looseness(preset))
            .Select(rule => rule.Name),
    ];

    /// <summary>
    /// Every reason this policy cannot run on this server, each naming its rule. Empty means the server may start.
    /// </summary>
    public IReadOnlyList<string> FindProblems(
        string presetName,
        DeploymentPolicy preset,
        string? termsVersion,
        ServerFacts facts)
    {
        List<string> problems =
        [
            .. Rules
                .Where(rule => !rule.HasDefinedValue(this))
                .Select(rule => $"{rule.Name} is not one of the values this rule has."),
            .. FindLoosenedRules(preset, limitsAreDefaults: presetName == SelfHostedName).Select(name => $"{name} is set looser than the '{presetName}' preset allows."),
        ];

        // Each requirement is checked when either the preset or the policy asks for the strict value, so no
        // configured value, however odd, switches a check off.
        if ((preset.KeyRingProtection is KeyRingProtection.CertificateOrKeyService
            || KeyRingProtection != KeyRingProtection.FilePermissions)
            && !facts.KeyRingProtectedByCertificate)
        {
            problems.Add(
                $"{nameof(KeyRingProtection)} requires a certificate: set DataProtection:CertificatePath and DataProtection:CertificateKeyPath.");
        }

        if ((!preset.AllowMigrationCredentialInServer || !AllowMigrationCredentialInServer) && facts.HoldsMigrationCredential)
        {
            problems.Add(
                $"{nameof(AllowMigrationCredentialInServer)} is off, so the serving process must not be given ConnectionStrings:DroverOwner, Database:Password, Database:PasswordFile, Database:OwnerPassword or Database:OwnerPasswordFile. Give them only to the one-off --initialize-database run.");
        }

        if (OpenRegistration && (preset.RequireTermsAcceptance || RequireTermsAcceptance) && string.IsNullOrWhiteSpace(termsVersion))
        {
            problems.Add(
                $"{nameof(RequireTermsAcceptance)} is on with open registration, so Drover:Policy:TermsVersion must name the version people accept.");
        }

        // Strangers who register get a space of their own and can add connections, so they must not be able to aim the
        // server at its private network. A self-hoster who opens registration keeps local models by naming them
        // elsewhere or by giving up open registration; the server does not guess which.
        if (OpenRegistration && AllowPrivateAddresses)
        {
            problems.Add(
                $"{nameof(OpenRegistration)} is on while {nameof(AllowPrivateAddresses)} is on, so anyone who registers could aim a connection at this server's private network. Set Drover:Policy:Rules:{nameof(AllowPrivateAddresses)} to false, or set Drover:Policy:Rules:{nameof(OpenRegistration)} to false.");
        }

        return problems;
    }

    public bool OffersAgentRuntime(string kind) =>
        kind == AgentRuntimeDescriptor.DefaultKind || AgentRuntimes is AgentRuntimeSet.All
        || AllowedAgentRuntimeKinds.Contains(kind, StringComparer.Ordinal);

    /// <summary>Whether this deployment offers a kind of decision model: every kind under All, the listed ones otherwise.</summary>
    public bool OffersDecisionModel(string kind) =>
        DecisionModelKinds is ModelProviderSet.All || AllowedDecisionModelKinds.Contains(kind, StringComparer.Ordinal);

    /// <summary>Whether this deployment offers a kind of model provider: every kind under All, the listed ones otherwise.</summary>
    public bool OffersModelProvider(string kind) =>
        ModelProviders is ModelProviderSet.All || AllowedModelProviderKinds.Contains(kind, StringComparer.Ordinal);

    #endregion

    #region Presets

    public static DeploymentPolicy SelfHosted { get; } = new();

    public static DeploymentPolicy Hosted { get; } = SelfHosted.AsHosted();

    /// <summary>The preset with that name. False, with the self-hosted preset, when there is no such preset.</summary>
    public static bool TryGetPreset(string? name, out DeploymentPolicy preset)
    {
        preset = name == HostedName ? Hosted : SelfHosted;
        return name is SelfHostedName or HostedName;
    }

    #endregion

    #region Rules

    /// <summary>
    /// Outbound requests to private and link-local addresses that a space, a person, or a bot supplies (model base
    /// URLs, MCP URLs, OAuth discovery). A service the operator names in the server's own configuration is reached
    /// whatever this says.
    /// </summary>
    public bool AllowPrivateAddresses { get; init; } = true;

    /// <summary>Which sandbox providers the server registers. A provider without a hard isolation boundary is left out when strict.</summary>
    public SandboxAdapterSet SandboxAdapters { get; init; } = SandboxAdapterSet.All;

    /// <summary>The most seconds one sandbox command runs before it is stopped, whatever the bot asks for.</summary>
    public int MaxSandboxCommandSeconds { get; init; } = SelfHostedMaxSandboxCommandSeconds;

    /// <summary>The most bytes of one file a bot reads from or writes to a sandbox.</summary>
    public int MaxSandboxFileBytes { get; init; } = SelfHostedMaxSandboxFileBytes;

    /// <summary>
    /// The most minutes a sandbox keeps running after its last use before the provider pauses it. It caps the bot's
    /// own setting: a running sandbox costs the operator money whether it is used or not.
    /// </summary>
    public int MaxSandboxIdleMinutes { get; init; } = SelfHostedMaxSandboxIdleMinutes;

    /// <summary>
    /// The most cores a bot's sandbox may have. A size above it is not offered and cannot be saved, and a custom size above
    /// it is refused. A larger machine is what the operator pays for, so the hosted preset allows two. On a self-hosted
    /// server it is <see cref="int.MaxValue"/>, no limit, until the operator sets a number.
    /// </summary>
    public int MaxSandboxCpu { get; init; } = SelfHostedMaxSandboxCpu;

    /// <summary>The most memory in MB a bot's sandbox may have, on the same terms as <see cref="MaxSandboxCpu"/>.</summary>
    public int MaxSandboxMemoryMb { get; init; } = SelfHostedMaxSandboxMemoryMb;

    /// <summary>
    /// The most days a retired sandbox is kept before the sweep destroys it. Counted from the day the sandbox was
    /// retired; the default a retired sandbox is kept is seven days, and never more than this. On a self-hosted
    /// server there is no cap; on the hosted service a sandbox is never kept longer than fourteen days.
    /// </summary>
    public int MaxSandboxRetentionDays { get; init; } = SelfHostedMaxSandboxRetentionDays;

    /// <summary>
    /// A bot's sandbox may reach the whole internet (private ranges are always denied). Off in the hosted preset: under
    /// the operator's provider account, what a stranger's sandbox does on the open internet is the operator's liability.
    /// </summary>
    public bool AllowOpenSandboxNetwork { get; init; } = true;

    /// <summary>
    /// A bot's sandbox may have a screen it sees and drives (computer use). Off in the hosted preset: a sandbox with a
    /// screen needs a far larger machine, and there are no per-space quotas to bound what that costs the operator.
    /// </summary>
    public bool AllowDesktopSandboxes { get; init; } = true;

    /// <summary>
    /// A person may pair their own computer with a space through a local connector. On in both presets, by the
    /// owner's decision: the work runs on the person's own machine and each job is capped by
    /// <see cref="MaxSandboxCommandSeconds"/>. An operator may still turn it off; off, pairing is refused and no
    /// local tool is offered.
    /// </summary>
    public bool AllowLocalConnectors { get; init; } = true;

    /// <summary>
    /// A bot may see and use the screen of a person's own paired computer. On in both presets: the work and the
    /// screen are on the person's own machine, so it cannot harm another tenant. It is the operator's off switch for
    /// the screen tools; off, no screen tool is offered and no screen job is sent.
    /// </summary>
    public bool AllowLocalScreen { get; init; } = true;

    /// <summary>
    /// A bot granted the crew tools may make, change, pause, and remove bots beneath itself, inside the space's caps and
    /// its own build limits, acting with the authority of the person its run is for. On in both presets, by the
    /// owner's decision: what it could cost is bounded by <see cref="MaxBotsPerSpace"/> on every path that makes a bot,
    /// and by <c>crew.add</c> always waiting for a person, whatever its grant. An operator may still turn it off; off,
    /// no crew tool is granted to a new bot or offered to a model, and a call of one is refused in words naming this rule.
    /// </summary>
    public bool AllowBotsBuildingBots { get; init; } = true;

    /// <summary>Allow bots to send requests and receive replies within their space.</summary>
    public bool AllowBotMessaging { get; init; } = true;

    /// <summary>
    /// The most bots a space may hold that have not been removed, however they are made: by a person at the top or
    /// beneath a parent, by duplicating, or by a bot. A space's own <c>max_bots</c> may only lower it. Each is a row on
    /// the operator's database and a bot that can be run, so a shared server bounds it more tightly.
    /// </summary>
    public int MaxBotsPerSpace { get; init; } = SelfHostedMaxBotsPerSpace;

    /// <summary>
    /// The most rules one bot may hold of its own. Inherited rules do not count. The default is what a server has
    /// had since rules shipped; a self-hosted operator may raise it, or set it to the largest number for no limit.
    /// </summary>
    public int MaxRulesPerBot { get; init; } = SelfHostedMaxRulesPerBot;

    /// <summary>
    /// The loosest approval level a space or a bot may use: which calls on a tool granted Ask may run without a person.
    /// A space or bot that chose a looser level is held to this one. Self-hosted, a space may choose never to ask; the
    /// hosted preset keeps every grant of Ask asking.
    /// </summary>
    public ApprovalLevel LoosestApprovalLevel { get; init; } = ApprovalLevel.NeverAsk;

    /// <summary>
    /// The fewest minutes allowed between two scheduled runs of one bot, counting all of the bot's routines that are on.
    /// Every time a schedule fires is a run on the operator's server that nobody is watching, so a shared server spaces
    /// them out. A routine that would run closer than this to itself or to another of the bot's is refused when it is
    /// saved on.
    /// </summary>
    public int MinScheduleIntervalMinutes { get; init; } = SelfHostedMinScheduleIntervalMinutes;

    /// <summary>
    /// The minutes between two change checks of one person's initiative. A check reads the person's inputs in code with
    /// no model, so it is cheap, and a shared server still keeps them apart. A shorter time than the preset is looser.
    /// </summary>
    public int InitiativeCheckMinutes { get; init; } = SelfHostedInitiativeCheckMinutes;

    /// <summary>
    /// The fewest minutes between two planning passes started by a change, for one person and bot. A pass is a model run
    /// nobody asked for, so changes that come close together are answered by one. The person's brief time is not held
    /// back by it. A shorter time than the preset is looser.
    /// </summary>
    public int InitiativePassMinutes { get; init; } = SelfHostedInitiativePassMinutes;

    /// <summary>The most schedules a space may hold, across all of its bots. Each is unattended work on the operator's server.</summary>
    public int MaxSchedulesPerSpace { get; init; } = SelfHostedMaxSchedulesPerSpace;

    /// <summary>
    /// The most schedules one bot may hold. The default is what a server has had since schedules shipped; a self-hosted
    /// operator may raise it, or set it to the largest number for no limit. <see cref="MaxSchedulesPerSpace"/> still
    /// applies above it.
    /// </summary>
    public int MaxSchedulesPerBot { get; init; } = SelfHostedMaxSchedulesPerBot;

    /// <summary>
    /// A routine may be started by a call to its own address from another system, with its secret. Off in the hosted
    /// preset until it has been reviewed: it is a way into a space from outside that nobody is watching.
    /// </summary>
    public bool AllowCallRoutines { get; init; } = true;

    /// <summary>
    /// The most bytes the body of one call to a routine may hold. A larger body is refused, not cut. A space's own
    /// <c>MaxCallBodyBytes</c> may only lower it.
    /// </summary>
    public int MaxCallBodyBytes { get; init; } = SelfHostedMaxCallBodyBytes;

    /// <summary>
    /// The most calls that may start one routine in an hour. Each is a run nobody is watching, on the operator's server
    /// and the space's model credit. A space's own <c>MaxCallsPerRoutinePerHour</c> may only lower it.
    /// </summary>
    public int MaxCallsPerRoutinePerHour { get; init; } = SelfHostedMaxCallsPerRoutinePerHour;

    public int MaxCallDeliveriesPerRoutinePerDay { get; init; } = SelfHostedMaxCallDeliveriesPerRoutinePerDay;

    public int RoutineDeliveryLogDays { get; init; } = DefaultRoutineDeliveryLogDays;

    /// <summary>
    /// The most connections one sandbox may hold open through the egress proxy at once. A connection past it is refused
    /// with a status and a log line. <c>2147483647</c> is no limit.
    /// </summary>
    public int MaxBrokerConnectionsPerSandbox { get; init; } = SelfHostedMaxBrokerConnectionsPerSandbox;

    /// <summary>
    /// The most megabytes, both directions together, one sandbox may move through the egress proxy in an hour. A
    /// connection past it is refused with a status and a log line. <c>2147483647</c> is no limit.
    /// </summary>
    public int MaxBrokerMegabytesPerSandboxPerHour { get; init; } = SelfHostedMaxBrokerMegabytesPerSandboxPerHour;

    /// <summary>The most sandbox secrets a space may hold. Each is a credential the operator's server keeps and hands out.</summary>
    public int MaxSandboxSecretsPerSpace { get; init; } = SelfHostedMaxSandboxSecretsPerSpace;

    /// <summary>
    /// The most git host accounts a space may connect. On a shared server every space's bots use the operator's one
    /// registration with each host, so each account adds load the host counts against all of them.
    /// </summary>
    public int MaxGitAccountsPerSpace { get; init; } = SelfHostedMaxGitAccountsPerSpace;

    /// <summary>
    /// Whose a personal access token for a git host is. A token a space shares gives every bot that may use it, in
    /// anyone's run, the access of the person who pasted it. On a shared server each token stays its person's.
    /// </summary>
    public GitTokenOwner GitTokens { get; init; } = GitTokenOwner.Space;

    /// <summary>The most bytes of one file a person attaches to a message. A larger one is refused, not cut.</summary>
    public int MaxFileBytes { get; init; } = SelfHostedMaxFileBytes;

    /// <summary>The most files one message carries.</summary>
    public int MaxFilesPerMessage { get; init; } = SelfHostedMaxFilesPerMessage;

    /// <summary>
    /// The most megabytes of files one space keeps on the operator's disk, counted across every member's files,
    /// private ones included. A file that would take the space past it is refused when it is uploaded.
    /// </summary>
    public int MaxSpaceFileMegabytes { get; init; } = SelfHostedMaxSpaceFileMegabytes;

    /// <summary>
    /// The most pages of a PDF document, slides of a presentation, or sheets of a workbook the server reads for a bot.
    /// The server reads an attached document itself, on its own processor, so this bounds what one file costs it.
    /// </summary>
    public int MaxDocumentPages { get; init; } = SelfHostedMaxDocumentPages;

    /// <summary>
    /// How many levels below the run a person started a chain of delegations may reach. A space may only lower it.
    /// Each level is another bot working, and a chain is where a runaway loop spends money.
    /// </summary>
    public int MaxDelegationDepth { get; init; } = DelegationDepth;

    /// <summary>The most runs one run tree may hold, the run a person started included. A space may only lower it.</summary>
    public int MaxRunsPerDelegationTree { get; init; } = SelfHostedMaxRunsPerDelegationTree;

    /// <summary>
    /// What a run tree may have cost, in hundredths of the price list's currency, before no further delegation is
    /// begun in it. A space may only lower it. It bounds what a chain of bots spends of a person's model credit
    /// without a person seeing each step.
    /// </summary>
    public int MaxDelegationTreeCostCents { get; init; } = SelfHostedMaxDelegationTreeCostCents;

    /// <summary>
    /// The most model calls one run makes before it is stopped with <c>step_limit</c>. The hosted preset defaults to
    /// 50. Self-hosted has no default ceiling; an operator may set one, which a space may lower and a bot may lower again.
    /// </summary>
    public int MaxStepsPerRun { get; init; } = SelfHostedMaxStepsPerRun;

    public int MaxCardsPerReply { get; init; } = CardLimits.DefaultMaxCardsPerReply;

    public int MaxCardBytes { get; init; } = CardLimits.DefaultMaxCardBytes;

    public int MaxCardReplies { get; init; } = CardLimits.DefaultMaxReplies;

    public int MaxCardChoices { get; init; } = CardLimits.DefaultMaxChoices;

    public int MaxCardFormFields { get; init; } = CardLimits.DefaultMaxFields;

    public int MaxCardChecklistItems { get; init; } = CardLimits.DefaultMaxChecklistItems;

    public int MaxCardTableColumns { get; init; } = CardLimits.DefaultMaxTableColumns;

    public int MaxCardTableRows { get; init; } = CardLimits.DefaultMaxTableRows;

    public int MaxCardBoardFigures { get; init; } = CardLimits.DefaultMaxBoardFigures;

    public int MaxCardBoardStates { get; init; } = CardLimits.DefaultMaxBoardStates;

    public int MaxCardBoardRows { get; init; } = CardLimits.DefaultMaxBoardRows;

    /// <summary>
    /// The most model calls of one run, calls made by tools included, whose recorded usage is missing or is zero
    /// input and zero output tokens, before it is stopped with <c>unmetered_call_limit</c>. It counts all of them
    /// in the run, not only ones in a row: a server that never reports usage is the case to bound. On self-hosted
    /// it is a default the operator may raise, to <see cref="int.MaxValue"/> for no limit; a space may only lower it.
    /// There is no bot setting, because a bot already has its own model-call limit.
    /// </summary>
    public int MaxUnmeteredModelCallsPerRun { get; init; } = SelfHostedMaxUnmeteredModelCallsPerRun;

    /// <summary>
    /// The most tokens, read and written together, one run uses before it is stopped with <c>token_limit</c>. A space
    /// may only lower it, and a bot may lower it again. On self-hosted it is <see cref="int.MaxValue"/>, no limit, until
    /// the operator, the space or the bot sets one; the hosted preset bounds what one run spends on a shared server.
    /// </summary>
    public int MaxTokensPerRun { get; init; } = SelfHostedMaxTokensPerRun;

    /// <summary>
    /// The most bytes of one recording the server takes to write down. The recording is held in memory, never on
    /// disk, while it is sent to the speech model, so this bounds what one person's recording costs the server.
    /// </summary>
    public int MaxVoiceRecordingBytes { get; init; } = SelfHostedMaxVoiceRecordingBytes;

    /// <summary>The most characters of one message, or one sample, the server reads aloud in one request.</summary>
    public int MaxReadAloudCharacters { get; init; } = SelfHostedMaxReadAloudCharacters;

    /// <summary>How many minutes one live call lasts before the server ends it. A call holds a connection open on both sides.</summary>
    public int MaxCallMinutes { get; init; } = SelfHostedMaxCallMinutes;

    /// <summary>
    /// Whether a bot may place outbound phone calls. A call reaches a real person and is billed by the minute, so on
    /// the hosted service it is off until each space can say yes to it; a self-hosted operator decides for their own
    /// server.
    /// </summary>
    public bool AllowPhoneCalls { get; init; } = true;

    public bool AllowLiveAvatars { get; init; } = true;

    /// <summary>
    /// Whether this server may send Expo push wake-ups. Off until the operator opts in: a wake-up then leaves this
    /// server for Expo, which holds the publisher's Apple and Google credentials. Off in both presets. A self-hosted
    /// operator may turn it on; the hosted preset keeps it off.
    /// </summary>
    public bool AllowExpoPush { get; init; }

    /// <summary>
    /// The most minutes one outbound phone call may run before the server ends it. A call holds a connection open on
    /// both sides and is billed by the minute. On a self-hosted server this is a default the operator may raise, to
    /// <see cref="int.MaxValue"/> for no limit; the hosted preset keeps the cap.
    /// </summary>
    public int MaxPhoneCallMinutes { get; init; } = SelfHostedMaxPhoneCallMinutes;

    /// <summary>Local-process (stdio) MCP servers on the host itself. Never allowed, in any preset.</summary>
    public bool AllowHostStdioMcp { get; init; }

    /// <summary>The most bytes of a provider's model list Drover reads.</summary>
    public int MaxModelListBytes { get; init; } = SelfHostedMaxModelListBytes;

    /// <summary>The most models Drover accepts from one provider connection.</summary>
    public int MaxModelsPerConnection { get; init; } = SelfHostedMaxModelsPerConnection;

    /// <summary>
    /// Connections to remote tool servers. Off, none can be added, and none that exists is listed, signed in to,
    /// renewed, or called: a switch an operator can pull without removing anything. Off in the hosted preset until
    /// the work a shared server needs is done (renewal fairness, sign-ins across instances, revoking at the
    /// provider); a self-hoster decides for their own server.
    /// </summary>
    public bool AllowToolConnections { get; init; } = true;

    /// <summary>The most bytes of one answer from a tool server Drover reads: a tool list page, or a tool's result.</summary>
    public int MaxToolResponseBytes { get; init; } = SelfHostedMaxToolResponseBytes;

    /// <summary>The most tools Drover accepts from one tool connection.</summary>
    public int MaxToolsPerConnection { get; init; } = SelfHostedMaxToolsPerConnection;

    /// <summary>
    /// The most tool server sign-ins one background pass tries to renew. Each is a request to somebody else's
    /// server made on this server's own initiative, so the number is bounded.
    /// </summary>
    public int MaxToolSignInRenewalsPerPass { get; init; } = SelfHostedMaxToolSignInRenewalsPerPass;

    /// <summary>How many times an hour the server looks for tool server sign-ins that are running out.</summary>
    public int MaxToolSignInRenewalPassesPerHour { get; init; } = ToolSignInRenewalPassesEachHour;

    /// <summary>How many minutes before an access token runs out it is renewed in the background. More means renewing more often.</summary>
    public int MaxToolSignInRenewalLeadMinutes { get; init; } = ToolSignInRenewalLeadMinutes;

    /// <summary>
    /// Whether a person may sign in to a model provider with their own paid plan. Under <c>Available</c> every
    /// sign-in kind is on; under <c>OnlyWithOperatorApproval</c> a personal plan kind is refused, and a sign-in the
    /// provider offers to any app stays on.
    /// </summary>
    public SubscriptionSignInMode SubscriptionSignIn { get; init; } = SubscriptionSignInMode.Available;

    public AgentRuntimeSet AgentRuntimes { get; init; } = AgentRuntimeSet.All;

    /// <summary>Additional runtime kinds offered when the deployment uses an operator list.</summary>
    public IReadOnlyList<string> AllowedAgentRuntimeKinds { get; init; } = [];

    public ModelProviderSet ModelProviders { get; init; } = ModelProviderSet.All;

    /// <summary>
    /// The kinds of model provider this server offers when <see cref="ModelProviders"/> is
    /// <see cref="ModelProviderSet.OperatorList"/>. Empty offers none. Ignored under <see cref="ModelProviderSet.All"/>.
    /// The operator names them; no preset does.
    /// </summary>
    public IReadOnlyList<string> AllowedModelProviderKinds { get; init; } = [];

    /// <summary>
    /// Which kinds of decision model a space may connect, to check rules written as a sentence. Every kind on a
    /// self-hosted server; on the hosted service only the kinds the operator lists in
    /// <see cref="AllowedDecisionModelKinds"/>, after reading each provider's terms.
    /// </summary>
    public ModelProviderSet DecisionModelKinds { get; init; } = ModelProviderSet.All;

    /// <summary>
    /// The kinds of decision model this server offers when <see cref="DecisionModelKinds"/> is
    /// <see cref="ModelProviderSet.OperatorList"/>. Empty offers none. The operator names them; no preset does.
    /// </summary>
    public IReadOnlyList<string> AllowedDecisionModelKinds { get; init; } = [];

    /// <summary>Anyone may register. Off in both presets; the operator of a hosted service may turn it on.</summary>
    public bool OpenRegistration { get; init; }

    public bool RequireEmailVerification { get; init; }

    public bool RequireTermsAcceptance { get; init; }

    /// <summary>First-run setup needs the one-time code from the server log, from every address. On in both presets.</summary>
    public bool RequireSetupCode { get; init; } = true;

    public QuotaMode SpaceQuotas { get; init; } = QuotaMode.Unlimited;

    /// <summary>A space may turn on loading remote images in bot output. It is off unless a space does.</summary>
    public bool SpaceMayAutoLoadRemoteImages { get; init; } = true;

    public KeyRingProtection KeyRingProtection { get; init; } = KeyRingProtection.FilePermissions;

    /// <summary>The credential that can bypass row-level security is present in the process that serves requests.</summary>
    public bool AllowMigrationCredentialInServer { get; init; } = true;

    public AuditRetentionMode AuditRetention { get; init; } = AuditRetentionMode.OperatorChoice;

    /// <summary>Data export and account deletion may be switched off.</summary>
    public bool AllowDisablingDataRights { get; init; } = true;

    /// <summary>Message content may be part of telemetry. Never, in any preset.</summary>
    public bool AllowTelemetryContent { get; init; }

    /// <summary>The operator may read tenant content through the product. Never, in any preset.</summary>
    public bool AllowOperatorContentAccess { get; init; }

    /// <summary>
    /// The owners and admins of a space see the server's own rows on the status page: database role, migrations,
    /// key ring, public address, and the run queue of every space as counts. On a server for one household they are
    /// the operator; on a shared service they are strangers, and those rows are the operator's alone.
    /// </summary>
    public bool SpaceAdminsSeeServerStatus { get; init; } = true;

    /// <summary>
    /// Whether a bot rule may look for text with a pattern a person wrote. A written pattern is not bounded in what
    /// it costs the engine to build its states: the match timeout only stops a match after the states exist, so a
    /// pattern under the save-time caps can still be expensive and no timeout will say so. Off in both presets by
    /// decision; a self-hosted operator may turn it on, and the hosted preset keeps it off. Off, a rule with such a
    /// condition is refused when it is saved, and one saved earlier is never built or run: it counts as not checked
    /// and takes its effect. "Contains" and the built-in kinds stay.
    /// </summary>
    public bool AllowWrittenRulePatterns { get; init; }

    /// <summary>
    /// The server keeps a running summary of each person's main conversation with a bot, written by the bot's own
    /// model on the space's own connection after a run ends. On in both presets, by the owner's decision: a summary is
    /// due only once enough new messages lie beyond the last one, so there are never more summaries than the runs
    /// people start, each is bounded in what it reads and writes, and each call is cut off at
    /// <see cref="MaxConversationSummarySeconds"/>. An operator may still turn it off.
    /// </summary>
    public bool AllowConversationSummaries { get; init; } = true;

    /// <summary>
    /// The most seconds one summary's model call may take. The call holds one of the server's run workers after the
    /// run it follows has ended, so on a shared server it is bounded more tightly: a slow model must not keep other
    /// people's runs waiting.
    /// </summary>
    public int MaxConversationSummarySeconds { get; init; } = SelfHostedMaxConversationSummarySeconds;

    /// <summary>
    /// Whether a bot rule may be written as a sentence that a decision model judges. The model is the space's own,
    /// and a judged rule only narrows, but a check sends what a bot is about to do and the person's recent messages
    /// to that provider. On for a self-hosted server; off on the hosted service until the owner has reviewed it. Off,
    /// such a rule is refused when it is saved, and one saved earlier is never sent: it counts as unsure, so a person
    /// is asked or the reply is held back.
    /// </summary>
    public bool AllowJudgedRules { get; init; } = true;

    /// <summary>
    /// The most seconds one rule check may take. The check stands between a bot and its next action, so past this it
    /// counts as unsure and goes to a person.
    /// </summary>
    public int MaxJudgedRuleSeconds { get; init; } = SelfHostedMaxJudgedRuleSeconds;

    /// <summary>
    /// The most rule checks one run may make. A space's settings and a bot's limits may lower it. Past it, every
    /// judged rule counts as unsure.
    /// </summary>
    public int MaxJudgedChecksPerRun { get; init; } = SelfHostedMaxJudgedChecksPerRun;

    /// <summary>
    /// Whether a bot may hand a plan for a person's own screen to the space's decision model, which then picks each
    /// small action without a turn of the bot's own model. Every action still passes the tool gate, and the computer
    /// checks each one, but the reads of the screen go to that provider, redacted and bounded, many times a minute.
    /// On for a self-hosted server; off on the hosted service until the owner has reviewed it. Off, the tool is
    /// offered to no run and refuses a call.
    /// </summary>
    public bool AllowScreenPilot { get; init; } = true;

    /// <summary>The most actions one plan may take on a screen before the bot's own model looks again.</summary>
    public int MaxPilotActions { get; init; } = SelfHostedMaxPilotActions;

    /// <summary>The most seconds one plan may run before the bot's own model looks again.</summary>
    public int MaxPilotSeconds { get; init; } = SelfHostedMaxPilotSeconds;

    /// <summary>
    /// The most characters one note a bot keeps about a person may hold. A bot's own setting may only lower it. Notes
    /// are short on purpose: one fact each, few enough to read in full and to give to every run.
    /// </summary>
    public int MaxMemoryNoteCharacters { get; init; } = SelfHostedMaxMemoryNoteCharacters;

    /// <summary>
    /// The most characters a bot's notes about one person may hold together. A bot's own setting may only lower it.
    /// Every run of the bot for that person is given all of them, so this bounds what memory adds to each model call;
    /// on a shared server it also bounds the rows one person's bot can make.
    /// </summary>
    public int MaxMemoryCharactersPerPerson { get; init; } = SelfHostedMaxMemoryCharactersPerPerson;

    /// <summary>
    /// Whether this server may send private conversations to a configured memory service and recall what it knows.
    /// Off in the hosted preset: a stranger's conversations would go to a service that reasons over them under the
    /// operator's account. Off, no provider is registered and nothing is sent, whatever configuration says.
    /// </summary>
    public bool AllowMemoryService { get; init; } = true;

    /// <summary>Whether bots on this server may keep and use initiative plans for their people.</summary>
    public bool AllowInitiative { get; init; } = true;

    /// <summary>
    /// A bot granted the web tools may search the web and read a page by its address. Off in the hosted preset: every
    /// search and every page is a request from the operator's server, on the operator's address, made for a stranger.
    /// Off, neither tool is offered to a model and a call of one is refused in words naming this rule.
    /// </summary>
    public bool AllowWebTools { get; init; } = true;

    /// <summary>
    /// The most bytes Drover reads of one web page a bot asks for, or of one answer from the search service. A larger
    /// answer is refused for a search and cut for a page, and the bot is told which.
    /// </summary>
    public int MaxWebPageBytes { get; init; } = SelfHostedMaxWebPageBytes;

    /// <summary>The most seconds one search or one page read may take, redirects included, before it is given up.</summary>
    public int MaxWebRequestSeconds { get; init; } = SelfHostedMaxWebRequestSeconds;

    /// <summary>
    /// A bot granted the image tool may create an image through its model connection. Off in the hosted preset until
    /// the operator can set a per-space spending limit. Off, the tool is not offered and a call is refused.
    /// </summary>
    public bool AllowImageGeneration { get; init; } = true;

    /// <summary>The most picture options one request may ask the bot look generator to make.</summary>
    public int MaxGeneratedLookOptions { get; init; } = SelfHostedMaxGeneratedLookOptions;

    /// <summary>The most frames one state of an animated bot look may hold.</summary>
    public int MaxLookFramesPerState { get; init; } = SelfHostedMaxLookFramesPerState;

    /// <summary>The largest edge in pixels one frame of an animated bot look may have.</summary>
    public int MaxLookFrameEdgePixels { get; init; } = SelfHostedMaxLookFrameEdgePixels;

    /// <summary>
    /// How many test notifications one signed-in person may ask for in a minute. Each is a signed request the server
    /// makes to an address the person registered, so a shared server bounds how many strangers can have it make.
    /// </summary>
    public int MaxPushTestsPerMinute { get; init; } = SelfHostedMaxPushTestsPerMinute;

    #endregion

    #region Rule Table

    /// <summary>Every rule, in the order the status listing shows them.</summary>
    public static IReadOnlyList<PolicyRule> Rules { get; } =
    [
        PolicyRule.Permission(
            nameof(AllowPrivateAddresses),
            policy => policy.AllowPrivateAddresses,
            Enforcement.Now("OutboundHttp, on every outbound connection to an address a space, a person, or a bot supplied")),
        PolicyRule.Limit(
            nameof(MaxModelListBytes),
            policy => policy.MaxModelListBytes,
            HostedMaxModelListBytes,
            Enforcement.Now("Model discovery, in each provider adapter")),
        PolicyRule.Limit(
            nameof(MaxModelsPerConnection),
            policy => policy.MaxModelsPerConnection,
            HostedMaxModelsPerConnection,
            Enforcement.Now("Model discovery, in ModelConnectionService")),
        PolicyRule.Permission(
            nameof(AllowToolConnections),
            policy => policy.AllowToolConnections,
            Enforcement.Now("ToolConnectionService, wherever a tool server is added or reached")),

        PolicyRule.Limit(
            nameof(MaxToolResponseBytes),
            policy => policy.MaxToolResponseBytes,
            HostedMaxToolResponseBytes,
            Enforcement.Now("Every answer from a tool server, in the tool source adapter")),
        PolicyRule.Limit(
            nameof(MaxToolsPerConnection),
            policy => policy.MaxToolsPerConnection,
            HostedMaxToolsPerConnection,
            Enforcement.Now("Tool listing, in the tool source adapter and the tool catalog")),
        PolicyRule.Limit(
            nameof(MaxToolSignInRenewalsPerPass),
            policy => policy.MaxToolSignInRenewalsPerPass,
            HostedMaxToolSignInRenewalsPerPass,
            Enforcement.Now("Background renewal of tool server sign-ins, in ToolSignInRenewal")),
        PolicyRule.Limit(
            nameof(MaxToolSignInRenewalPassesPerHour),
            policy => policy.MaxToolSignInRenewalPassesPerHour,
            ToolSignInRenewalPassesEachHour,
            Enforcement.Now("Background renewal of tool server sign-ins, in ToolSignInRenewer")),
        PolicyRule.Limit(
            nameof(MaxToolSignInRenewalLeadMinutes),
            policy => policy.MaxToolSignInRenewalLeadMinutes,
            ToolSignInRenewalLeadMinutes,
            Enforcement.Now("Background renewal of tool server sign-ins, in ToolSignInRenewal")),
        PolicyRule.Choice(
            nameof(SandboxAdapters),
            policy => policy.SandboxAdapters,
            Enforcement.Now("Sandbox provider registration, at server start")),
        PolicyRule.Limit(
            nameof(MaxSandboxCommandSeconds),
            policy => policy.MaxSandboxCommandSeconds,
            HostedMaxSandboxCommandSeconds,
            Enforcement.Now("SandboxBroker, on every sandbox command")),
        PolicyRule.Limit(
            nameof(MaxSandboxFileBytes),
            policy => policy.MaxSandboxFileBytes,
            HostedMaxSandboxFileBytes,
            Enforcement.Now("SandboxBroker, on every sandbox file read and write")),
        PolicyRule.Limit(
            nameof(MaxSandboxIdleMinutes),
            policy => policy.MaxSandboxIdleMinutes,
            HostedMaxSandboxIdleMinutes,
            Enforcement.Now("SandboxBroker, on every use of a sandbox, and BotService, when a bot is saved")),
        PolicyRule.Limit(
            nameof(MaxSandboxCpu),
            policy => policy.MaxSandboxCpu,
            HostedMaxSandboxCpu,
            Enforcement.Now("SandboxBroker, when a sandbox is made, and BotService, when a bot is saved; the bot editor's sandbox options")),
        PolicyRule.Limit(
            nameof(MaxSandboxMemoryMb),
            policy => policy.MaxSandboxMemoryMb,
            HostedMaxSandboxMemoryMb,
            Enforcement.Now("SandboxBroker, when a sandbox is made, and BotService, when a bot is saved; the bot editor's sandbox options")),
        PolicyRule.Limit(
            nameof(MaxSandboxRetentionDays),
            policy => policy.MaxSandboxRetentionDays,
            HostedMaxSandboxRetentionDays,
            Enforcement.Now("BotService, when a bot is removed and its sandbox is retired")),
        PolicyRule.Permission(
            nameof(AllowOpenSandboxNetwork),
            policy => policy.AllowOpenSandboxNetwork,
            Enforcement.Now("SandboxBroker, on every use of a sandbox, and BotService, when a bot or the space's bot defaults are saved")),
        PolicyRule.Permission(
            nameof(AllowDesktopSandboxes),
            policy => policy.AllowDesktopSandboxes,
            Enforcement.Now("SandboxBroker, on every use of a sandbox; RunExecutor, which offers no computer tool; BotService, when a bot or the space's bot defaults are saved; the bot editor's sandbox options")),
        PolicyRule.Permission(
            nameof(AllowLocalConnectors),
            policy => policy.AllowLocalConnectors,
            Enforcement.Now("ConnectorService, when creating or redeeming a pairing code"),
            allowedWhenHosted: true),
        PolicyRule.Permission(
            nameof(AllowLocalScreen),
            policy => policy.AllowLocalScreen,
            Enforcement.Now("RunExecutor, which offers no screen tool of a person's own computer; LocalScreens, on every call of one, before any screen job is queued"),
            allowedWhenHosted: true),
        PolicyRule.Permission(
            nameof(AllowBotsBuildingBots),
            policy => policy.AllowBotsBuildingBots,
            Enforcement.Now("RunExecutor, which offers no crew tool; CrewService, on every crew tool call; BotService, which grants no crew tool to a new bot"),
            allowedWhenHosted: true),
        PolicyRule.Permission(
            nameof(AllowBotMessaging),
            policy => policy.AllowBotMessaging,
            Enforcement.Now("RunExecutor, when listing tools or starting a bot request"),
            allowedWhenHosted: true),
        PolicyRule.Limit(
            nameof(MaxBotsPerSpace),
            policy => policy.MaxBotsPerSpace,
            HostedMaxBotsPerSpace,
            Enforcement.Now("BotService, on every path that makes a bot: created, created beneath a parent, duplicated, or made by a bot")),
        PolicyRule.Limit(
            nameof(MaxRulesPerBot),
            policy => policy.MaxRulesPerBot,
            HostedMaxRulesPerBot,
            Enforcement.Now("RuleService, when a bot rule is saved")),
        PolicyRule.Choice(
            nameof(LoosestApprovalLevel),
            policy => policy.LoosestApprovalLevel,
            Enforcement.Now("ApprovalLevelService, when a space's or a bot's level is saved, and the tool gate, on every call")),
        PolicyRule.Floor(
            nameof(MinScheduleIntervalMinutes),
            policy => policy.MinScheduleIntervalMinutes,
            HostedMinScheduleIntervalMinutes,
            Enforcement.Now("ScheduleService, when a schedule is added, changed or turned on, against the bot's other schedules that are on")),
        PolicyRule.Floor(
            nameof(InitiativeCheckMinutes),
            policy => policy.InitiativeCheckMinutes,
            HostedInitiativeCheckMinutes,
            Enforcement.Now("InitiativeChecks, which writes a person's next change check")),
        PolicyRule.Floor(
            nameof(InitiativePassMinutes),
            policy => policy.InitiativePassMinutes,
            HostedInitiativePassMinutes,
            Enforcement.Now("InitiativeChecks, which holds back a pass started by a change")),
        PolicyRule.Limit(
            nameof(MaxSchedulesPerSpace),
            policy => policy.MaxSchedulesPerSpace,
            HostedMaxSchedulesPerSpace,
            Enforcement.Now("ScheduleService, when a schedule is added")),
        PolicyRule.Permission(
            nameof(AllowCallRoutines),
            policy => policy.AllowCallRoutines,
            Enforcement.Now("ScheduleService, when a call routine is added or its secret replaced; RoutineCalls, on every call; the bot editor's routine options")),
        PolicyRule.Limit(
            nameof(MaxCallBodyBytes),
            policy => policy.MaxCallBodyBytes,
            HostedMaxCallBodyBytes,
            Enforcement.Now("RoutineCalls, on every call, after the space's own value")),
        PolicyRule.Limit(
            nameof(MaxCallsPerRoutinePerHour),
            policy => policy.MaxCallsPerRoutinePerHour,
            HostedMaxCallsPerRoutinePerHour,
            Enforcement.Now("RoutineCalls, on every call, after the space's own value")),
        PolicyRule.Limit(
            nameof(MaxCallDeliveriesPerRoutinePerDay),
            policy => policy.MaxCallDeliveriesPerRoutinePerDay,
            HostedMaxCallDeliveriesPerRoutinePerDay,
            Enforcement.Now("ScheduleFiring, before queuing a verified call")),
        PolicyRule.Limit(
            nameof(RoutineDeliveryLogDays),
            policy => policy.RoutineDeliveryLogDays,
            DefaultRoutineDeliveryLogDays,
            Enforcement.Now("ScheduleFiring and ScheduleService, when a routine records or lists deliveries")),
        PolicyRule.Limit(
            nameof(MaxSchedulesPerBot),
            policy => policy.MaxSchedulesPerBot,
            HostedMaxSchedulesPerBot,
            Enforcement.Now("ScheduleService, when a schedule is added, counting that one bot's schedules")),
        PolicyRule.Limit(
            nameof(MaxSandboxSecretsPerSpace),
            policy => policy.MaxSandboxSecretsPerSpace,
            HostedMaxSandboxSecretsPerSpace,
            Enforcement.Now("SandboxSecretService, when a secret is added")),
        PolicyRule.Limit(
            nameof(MaxBrokerConnectionsPerSandbox),
            policy => policy.MaxBrokerConnectionsPerSandbox,
            HostedMaxBrokerConnectionsPerSandbox,
            Enforcement.Now("CredentialBrokerListener, when a sandbox opens a connection")),
        PolicyRule.Limit(
            nameof(MaxBrokerMegabytesPerSandboxPerHour),
            policy => policy.MaxBrokerMegabytesPerSandboxPerHour,
            HostedMaxBrokerMegabytesPerSandboxPerHour,
            Enforcement.Now("CredentialBrokerListener, when a sandbox opens a connection and while a connection moves bytes")),
        PolicyRule.Limit(
            nameof(MaxGitAccountsPerSpace),
            policy => policy.MaxGitAccountsPerSpace,
            HostedMaxGitAccountsPerSpace,
            Enforcement.Now("GitAccountService, when an account is connected")),
        PolicyRule.Choice(
            nameof(GitTokens),
            policy => policy.GitTokens,
            Enforcement.Now("GitAccountService, when a token account is connected, changed or disconnected, and GitHostAccess, when a command asks for its credentials")),
        PolicyRule.Limit(
            nameof(MaxFileBytes),
            policy => policy.MaxFileBytes,
            HostedMaxFileBytes,
            Enforcement.Now("FileService, on every upload, and the upload endpoint's body limit")),
        PolicyRule.Limit(
            nameof(MaxFilesPerMessage),
            policy => policy.MaxFilesPerMessage,
            HostedMaxFilesPerMessage,
            Enforcement.Now("RunService, on every message sent with files")),
        PolicyRule.Limit(
            nameof(MaxSpaceFileMegabytes),
            policy => policy.MaxSpaceFileMegabytes,
            HostedMaxSpaceFileMegabytes,
            Enforcement.Now("FileService, on every upload, against the space's stored total")),
        PolicyRule.Limit(
            nameof(MaxDocumentPages),
            policy => policy.MaxDocumentPages,
            HostedMaxDocumentPages,
            Enforcement.Now("FileService on upload and RunFiles on every run, when a document's text is read")),
        PolicyRule.Limit(
            nameof(MaxDelegationDepth),
            policy => policy.MaxDelegationDepth,
            DelegationDepth,
            Enforcement.Now("RunGovernor, when a bot delegates")),
        PolicyRule.Limit(
            nameof(MaxRunsPerDelegationTree),
            policy => policy.MaxRunsPerDelegationTree,
            HostedMaxRunsPerDelegationTree,
            Enforcement.Now("RunGovernor, when a bot delegates")),
        PolicyRule.Limit(
            nameof(MaxDelegationTreeCostCents),
            policy => policy.MaxDelegationTreeCostCents,
            HostedMaxDelegationTreeCostCents,
            Enforcement.Now("RunGovernor, when a bot delegates")),
        PolicyRule.Limit(
            nameof(MaxStepsPerRun),
            policy => policy.MaxStepsPerRun,
            HostedMaxStepsPerRun,
            Enforcement.Now("RunSession, before every model call of a run")),
        PolicyRule.Limit(
            nameof(MaxUnmeteredModelCallsPerRun),
            policy => policy.MaxUnmeteredModelCallsPerRun,
            HostedMaxUnmeteredModelCallsPerRun,
            Enforcement.Now("RunGovernor, when a model call is recorded; RunSession, before every model call")),
        PolicyRule.Limit(
            nameof(MaxTokensPerRun),
            policy => policy.MaxTokensPerRun,
            HostedMaxTokensPerRun,
            Enforcement.Now("RunSession, before every model call of a run")),
        PolicyRule.Limit(
            nameof(MaxCardsPerReply),
            policy => policy.MaxCardsPerReply,
            CardLimits.DefaultMaxCardsPerReply,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardBytes),
            policy => policy.MaxCardBytes,
            CardLimits.DefaultMaxCardBytes,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardReplies),
            policy => policy.MaxCardReplies,
            CardLimits.DefaultMaxReplies,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardChoices),
            policy => policy.MaxCardChoices,
            CardLimits.DefaultMaxChoices,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardFormFields),
            policy => policy.MaxCardFormFields,
            CardLimits.DefaultMaxFields,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardChecklistItems),
            policy => policy.MaxCardChecklistItems,
            CardLimits.DefaultMaxChecklistItems,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardTableColumns),
            policy => policy.MaxCardTableColumns,
            CardLimits.DefaultMaxTableColumns,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardTableRows),
            policy => policy.MaxCardTableRows,
            CardLimits.DefaultMaxTableRows,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardBoardFigures),
            policy => policy.MaxCardBoardFigures,
            CardLimits.DefaultMaxBoardFigures,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardBoardStates),
            policy => policy.MaxCardBoardStates,
            CardLimits.DefaultMaxBoardStates,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxCardBoardRows),
            policy => policy.MaxCardBoardRows,
            CardLimits.DefaultMaxBoardRows,
            Enforcement.Now("conversation.show, before a card is stored")),
        PolicyRule.Limit(
            nameof(MaxVoiceRecordingBytes),
            policy => policy.MaxVoiceRecordingBytes,
            HostedMaxVoiceRecordingBytes,
            Enforcement.Now("POST .../voice/transcribe: the body limit, and VoiceService while the recording is read")),
        PolicyRule.Limit(
            nameof(MaxReadAloudCharacters),
            policy => policy.MaxReadAloudCharacters,
            HostedMaxReadAloudCharacters,
            Enforcement.Now("VoiceService, on every message or sample read aloud")),
        PolicyRule.Limit(
            nameof(MaxCallMinutes),
            policy => policy.MaxCallMinutes,
            HostedMaxCallMinutes,
            Enforcement.Now("The live call endpoint, which ends a call at this many minutes")),
        PolicyRule.Permission(
            nameof(AllowLiveAvatars),
            policy => policy.AllowLiveAvatars,
            Enforcement.Now("Live avatar connections, face discovery, and live call sessions")),
        PolicyRule.Permission(
            nameof(AllowPhoneCalls),
            policy => policy.AllowPhoneCalls,
            Enforcement.Now("PhoneConnectionService, RunExecutor, and PhoneTools")),
        PolicyRule.Permission(
            nameof(AllowExpoPush),
            policy => policy.AllowExpoPush,
            Enforcement.Now("ExpoPushService, ExpoPushNotifier, and the Expo registration routes"),
            selfHostedMayLoosen: true),
        PolicyRule.Limit(
            nameof(MaxPhoneCallMinutes),
            policy => policy.MaxPhoneCallMinutes,
            HostedMaxPhoneCallMinutes,
            Enforcement.Now("PhoneTools, before a provider is asked to place a call")),
        PolicyRule.Permission(
            nameof(AllowHostStdioMcp),
            policy => policy.AllowHostStdioMcp,
            Enforcement.Later("Phase 1: MCP tool servers (06-mcp.md)")),
        PolicyRule.Choice(
            nameof(SubscriptionSignIn),
            policy => policy.SubscriptionSignIn,
            Enforcement.Now("ModelSignIns, on every sign-in route, and ModelCredentials, on every use of a sign-in")),
        PolicyRule.Choice(
            nameof(AgentRuntimes),
            policy => policy.AgentRuntimes,
            Enforcement.Now("AgentRuntimeCatalog, on runtime discovery and selection")),
        PolicyRule.Names(
            nameof(AllowedAgentRuntimeKinds),
            policy => policy.AllowedAgentRuntimeKinds,
            Enforcement.Now("AgentRuntimeCatalog, when AgentRuntimes is OperatorList")),
        PolicyRule.Choice(
            nameof(ModelProviders),
            policy => policy.ModelProviders,
            Enforcement.Now("ModelProviderCatalog, which offers a kind only where the rule and the list allow it")),
        PolicyRule.Names(
            nameof(AllowedModelProviderKinds),
            policy => policy.AllowedModelProviderKinds,
            Enforcement.Now("ModelProviderCatalog, when ModelProviders is OperatorList")),
        PolicyRule.Choice(
            nameof(DecisionModelKinds),
            policy => policy.DecisionModelKinds,
            Enforcement.Now("DecisionConnectionService, when a decision model is connected, and every check of a run")),
        PolicyRule.Names(
            nameof(AllowedDecisionModelKinds),
            policy => policy.AllowedDecisionModelKinds,
            Enforcement.Now("DecisionConnectionService, when DecisionModelKinds is OperatorList")),
        PolicyRule.Permission(
            nameof(OpenRegistration),
            policy => policy.OpenRegistration,
            Enforcement.Now("POST /api/register"),
            isLocked: false),
        PolicyRule.Requirement(
            nameof(RequireEmailVerification),
            policy => policy.RequireEmailVerification,
            Enforcement.Now("POST /api/register")),
        PolicyRule.Requirement(
            nameof(RequireTermsAcceptance),
            policy => policy.RequireTermsAcceptance,
            Enforcement.Now("POST /api/register")),
        PolicyRule.Requirement(
            nameof(RequireSetupCode),
            policy => policy.RequireSetupCode,
            Enforcement.Now("POST /api/setup")),
        PolicyRule.Choice(
            nameof(SpaceQuotas),
            policy => policy.SpaceQuotas,
            Enforcement.Later("Quotas, after Phase 0")),
        PolicyRule.Permission(
            nameof(SpaceMayAutoLoadRemoteImages),
            policy => policy.SpaceMayAutoLoadRemoteImages,
            Enforcement.Later("Chat rendering of bot output")),
        PolicyRule.Choice(
            nameof(KeyRingProtection),
            policy => policy.KeyRingProtection,
            Enforcement.Now("Server start")),
        PolicyRule.Permission(
            nameof(AllowMigrationCredentialInServer),
            policy => policy.AllowMigrationCredentialInServer,
            Enforcement.Now("Server start")),
        PolicyRule.Choice(
            nameof(AuditRetention),
            policy => policy.AuditRetention,
            Enforcement.Later("Audit log retention and export")),
        PolicyRule.Permission(
            nameof(AllowDisablingDataRights),
            policy => policy.AllowDisablingDataRights,
            Enforcement.Later("Data export and account deletion endpoints")),
        PolicyRule.Permission(
            nameof(AllowTelemetryContent),
            policy => policy.AllowTelemetryContent,
            Enforcement.Later("Telemetry export")),
        PolicyRule.Permission(
            nameof(AllowOperatorContentAccess),
            policy => policy.AllowOperatorContentAccess,
            Enforcement.Later("Support access, if it is ever added")),
        PolicyRule.Permission(
            nameof(SpaceAdminsSeeServerStatus),
            policy => policy.SpaceAdminsSeeServerStatus,
            Enforcement.Now("GET /api/spaces/{spaceId}/status")),
        PolicyRule.Permission(
            nameof(AllowWrittenRulePatterns),
            policy => policy.AllowWrittenRulePatterns,
            Enforcement.Now("RuleService, when a rule is saved, tried, or read for a run"),
            selfHostedMayLoosen: true),
        PolicyRule.Permission(
            nameof(AllowConversationSummaries),
            policy => policy.AllowConversationSummaries,
            Enforcement.Now("ConversationSummarizer, after each run on a main thread"),
            allowedWhenHosted: true),
        PolicyRule.Limit(
            nameof(MaxConversationSummarySeconds),
            policy => policy.MaxConversationSummarySeconds,
            HostedMaxConversationSummarySeconds,
            Enforcement.Now("ConversationSummarizer, on every summary's model call")),
        PolicyRule.Permission(
            nameof(AllowJudgedRules),
            policy => policy.AllowJudgedRules,
            Enforcement.Now("RuleService, when a rule is saved, tried, or read for a run")),
        PolicyRule.Limit(
            nameof(MaxJudgedRuleSeconds),
            policy => policy.MaxJudgedRuleSeconds,
            HostedMaxJudgedRuleSeconds,
            Enforcement.Now("JudgedChecks, on every rule check")),
        PolicyRule.Limit(
            nameof(MaxJudgedChecksPerRun),
            policy => policy.MaxJudgedChecksPerRun,
            HostedMaxJudgedChecksPerRun,
            Enforcement.Now("RunRules, before every rule check of a run")),
        PolicyRule.Permission(
            nameof(AllowScreenPilot),
            policy => policy.AllowScreenPilot,
            Enforcement.Now("RunExecutor, which offers the tool to no run; LocalPilot, on every call")),
        PolicyRule.Limit(
            nameof(MaxPilotActions),
            policy => policy.MaxPilotActions,
            HostedMaxPilotActions,
            Enforcement.Now("LocalPilot, on every plan, whatever budget the plan asks for")),
        PolicyRule.Limit(
            nameof(MaxPilotSeconds),
            policy => policy.MaxPilotSeconds,
            HostedMaxPilotSeconds,
            Enforcement.Now("LocalPilot, on every plan, whatever budget the plan asks for")),
        PolicyRule.Limit(
            nameof(MaxMemoryNoteCharacters),
            policy => policy.MaxMemoryNoteCharacters,
            HostedMaxMemoryNoteCharacters,
            Enforcement.Now("MemoryService, on every note saved or changed; BotService, when a bot is saved")),
        PolicyRule.Limit(
            nameof(MaxMemoryCharactersPerPerson),
            policy => policy.MaxMemoryCharactersPerPerson,
            HostedMaxMemoryCharactersPerPerson,
            Enforcement.Now("MemoryService, on every note saved or changed and on every recall; BotService, when a bot is saved")),
        PolicyRule.Permission(
            nameof(AllowMemoryService),
            policy => policy.AllowMemoryService,
            Enforcement.Now("Memory service registration at server start, MemoryFeed, and RunExecutor")),
        PolicyRule.Permission(
            nameof(AllowInitiative),
            policy => policy.AllowInitiative,
            Enforcement.Now("RunExecutor, InitiativeService, and every plan tool"),
            allowedWhenHosted: true),
        PolicyRule.Permission(
            nameof(AllowWebTools),
            policy => policy.AllowWebTools,
            Enforcement.Now("RunExecutor, which offers no web tool, and every web.search and web.fetch call")),
        PolicyRule.Limit(
            nameof(MaxWebPageBytes),
            policy => policy.MaxWebPageBytes,
            HostedMaxWebPageBytes,
            Enforcement.Now("Every web.fetch page and every web.search answer")),
        PolicyRule.Limit(
            nameof(MaxWebRequestSeconds),
            policy => policy.MaxWebRequestSeconds,
            HostedMaxWebRequestSeconds,
            Enforcement.Now("Every web.fetch and web.search call")),
        PolicyRule.Permission(
            nameof(AllowImageGeneration),
            policy => policy.AllowImageGeneration,
            Enforcement.Now("RunExecutor, which offers no image.create tool, and every image.create call")),
        PolicyRule.Limit(
            nameof(MaxGeneratedLookOptions),
            policy => policy.MaxGeneratedLookOptions,
            HostedMaxGeneratedLookOptions,
            Enforcement.Now("Bot look generation, before the first image request")),
        PolicyRule.Limit(
            nameof(MaxLookFramesPerState),
            policy => policy.MaxLookFramesPerState,
            HostedMaxLookFramesPerState,
            Enforcement.Now("Bot look sheets and animation generation, before a state is made")),
        PolicyRule.Limit(
            nameof(MaxLookFrameEdgePixels),
            policy => policy.MaxLookFrameEdgePixels,
            HostedMaxLookFrameEdgePixels,
            Enforcement.Now("Bot look sheets and animation generation, when a frame is written")),
        PolicyRule.Limit(
            nameof(MaxPushTestsPerMinute),
            policy => policy.MaxPushTestsPerMinute,
            HostedMaxPushTestsPerMinute,
            Enforcement.Now("The test notification endpoint's rate limit, kept for each signed-in person")),
    ];

    #endregion

}
