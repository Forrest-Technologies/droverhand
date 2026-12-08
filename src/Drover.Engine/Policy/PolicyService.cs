namespace Drover.Engine.Policy;

/// <summary>
/// The one place that computes an effective rule. The deployment policy comes first and a space can only narrow
/// it: where the deployment forbids something, no space setting turns it back on. Feature code asks this service a
/// specific question and never asks which preset is selected.
/// </summary>
public sealed class PolicyService(IOptions<DeploymentPolicyOptions> options, AccountRepository accounts, BotRepository bots)
{
    #region Constants

    /// <summary>The most days a retired sandbox is kept by default, before the sweep destroys it.</summary>
    public const int DefaultSandboxRetentionDays = 7;

    #endregion

    #region Properties

    public string Preset => options.Value.Preset;

    public DeploymentPolicy Deployment => options.Value.Rules;

    public string? TermsVersion => options.Value.TermsVersion;

    #endregion

    #region Public Methods

    /// <summary>The rules for a space, read from its settings. Runs in the tenant scope the caller opened.</summary>
    public async Task<EffectivePolicy> GetEffective(Guid spaceId, CancellationToken cancellationToken)
    {
        var space = await accounts.GetSpace(spaceId, cancellationToken);
        return Narrow(space?.Settings ?? new SpaceSettings());
    }

    public EffectivePolicy Narrow(SpaceSettings space) =>
        new(
            AllowPrivateAddresses: Deployment.AllowPrivateAddresses && space.AllowPrivateAddresses != false,
            AutoLoadRemoteImages: Deployment.SpaceMayAutoLoadRemoteImages && space.AutoLoadRemoteImages == true);

    /// <summary>
    /// The approval level that decides for <paramref name="bot"/>, or for a bot at the top that follows its space when
    /// null: the deployment's floor, then the space's level and its lock, then each bot above it, then the bot's own.
    /// </summary>
    public ApprovalLevel ApprovalLevelFor(SpaceSettings space, Bot? bot, IEnumerable<ApprovalLevel?>? ancestors = null) =>
        ApprovalLevels.Effective(space.ApprovalLevel, space.ApprovalLevelLocked, bot?.ApprovalLevel, ancestors ?? [], Deployment.LoosestApprovalLevel);

    /// <summary>The approval level that decides for the bot now. Runs in the tenant scope the caller opened.</summary>
    public async Task<ApprovalLevel> GetApprovalLevel(Bot bot, CancellationToken cancellationToken) =>
        ApprovalLevelFor(
            (await accounts.GetSpace(bot.SpaceId, cancellationToken))?.Settings ?? new SpaceSettings(),
            bot,
            await bots.ListAncestorApprovalLevels(bot.Id, cancellationToken));

    /// <summary>The most bots the space may hold that have not been removed: the deployment's cap, or the space's own if lower.</summary>
    public int MaxBots(SpaceSettings space) =>
        space.MaxBots is { } own ? Math.Min(own, Deployment.MaxBotsPerSpace) : Deployment.MaxBotsPerSpace;

    /// <summary>The most generated pictures one look request in the space may ask for.</summary>
    public int MaxGeneratedLookOptions(SpaceSettings space) =>
        Lower(space.MaxGeneratedLookOptions, Deployment.MaxGeneratedLookOptions);

    /// <summary>The effective generated-look option limit, read from the space settings.</summary>
    public async Task<int> GetMaxGeneratedLookOptions(Guid spaceId, CancellationToken cancellationToken) =>
        MaxGeneratedLookOptions((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>The most frames one state of an animated look may hold in the space.</summary>
    public int MaxLookFramesPerState(SpaceSettings space) =>
        Lower(space.MaxLookFramesPerState, Deployment.MaxLookFramesPerState);

    /// <summary>The effective animated-look frame limit, read from the space settings.</summary>
    public async Task<int> GetMaxLookFramesPerState(Guid spaceId, CancellationToken cancellationToken) =>
        MaxLookFramesPerState((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>The largest edge one animated-look frame may have in the space.</summary>
    public int MaxLookFrameEdgePixels(SpaceSettings space) =>
        Lower(space.MaxLookFrameEdgePixels, Deployment.MaxLookFrameEdgePixels);

    /// <summary>The effective animated-look frame edge, read from the space settings.</summary>
    public async Task<int> GetMaxLookFrameEdgePixels(Guid spaceId, CancellationToken cancellationToken) =>
        MaxLookFrameEdgePixels((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>The budget of a run tree in the space: each deployment ceiling, or the space's own value if lower.</summary>
    public DelegationLimits Delegation(SpaceSettings space) =>
        new(
            Lower(space.MaxDelegationDepth, Deployment.MaxDelegationDepth),
            Lower(space.MaxRunsPerDelegationTree, Deployment.MaxRunsPerDelegationTree),
            Lower(space.MaxDelegationTreeCostCents, Deployment.MaxDelegationTreeCostCents));

    /// <summary>The space's budget of a run tree, read from its settings. Runs in the tenant scope the caller opened.</summary>
    public async Task<DelegationLimits> GetDelegation(Guid spaceId, CancellationToken cancellationToken) =>
        Delegation((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>
    /// What one run in the space may use: each deployment ceiling, or the space's own value if lower. A run hands
    /// work over at most as often as its tree may hold runs beside its root.
    /// </summary>
    public RunCeilings Runs(SpaceSettings space)
    {
        var spaceOnly = RunsBeforeBotDefaults(space);

        // Bot defaults the space marks as not changeable are a ceiling for every bot, read at every run, so a bot made
        // before they were set is held to them too. They only lower what the deployment and the space allow.
        if (space.BotDefaults is not { LimitsChangeable: false } defaults)
        {
            return spaceOnly;
        }

        return spaceOnly with
        {
            MaxSteps = Lower(defaults.MaxSteps, spaceOnly.MaxSteps),
            MaxTokens = Lower(defaults.MaxTokens, spaceOnly.MaxTokens),
            MaxDelegations = Lower(defaults.MaxDelegations, spaceOnly.MaxDelegations),
        };
    }

    /// <summary>
    /// What one run in the space may use before the space's bot defaults narrow it: the ceiling a bot default is
    /// checked against when it is saved.
    /// </summary>
    public RunCeilings RunsBeforeBotDefaults(SpaceSettings space) =>
        new(
            Lower(space.MaxStepsPerRun, Deployment.MaxStepsPerRun),
            Lower(space.MaxTokensPerRun, Deployment.MaxTokensPerRun),
            Delegation(space).MaxHandoffs,
            Lower(space.MaxUnmeteredModelCallsPerRun, Deployment.MaxUnmeteredModelCallsPerRun))
        {
            MaxJudgedChecks = Lower(space.MaxJudgedChecksPerRun, Deployment.MaxJudgedChecksPerRun),
        };

    /// <summary>The deployment limits on the cards a bot can store in a reply.</summary>
    public static CardCeilings Cards(DeploymentPolicy deployment) =>
        new(
            deployment.MaxCardsPerReply,
            deployment.MaxCardBytes,
            deployment.MaxCardReplies,
            deployment.MaxCardChoices,
            deployment.MaxCardFormFields,
            deployment.MaxCardChecklistItems,
            deployment.MaxCardTableColumns,
            deployment.MaxCardTableRows,
            deployment.MaxCardBoardFigures,
            deployment.MaxCardBoardStates,
            deployment.MaxCardBoardRows);

    /// <summary>
    /// The limits on calls to the space's call routines: the largest body, and the most calls that start one routine
    /// in an hour. Each is the deployment's, or the space's own if lower. <see cref="int.MaxValue"/> is no limit.
    /// </summary>
    public CallLimits Calls(SpaceSettings space) =>
        new(
            Lower(space.MaxCallBodyBytes, Deployment.MaxCallBodyBytes),
            Lower(space.MaxCallsPerRoutinePerHour, Deployment.MaxCallsPerRoutinePerHour),
            Lower(space.MaxCallDeliveriesPerRoutinePerDay, Deployment.MaxCallDeliveriesPerRoutinePerDay));

    /// <summary>The limits on email that starts the space's routines: the largest message, the most attachments, and the daily cap.</summary>
    public MailLimits Mail(SpaceSettings space) =>
        new(
            Lower(space.MaxCallBodyBytes, Deployment.MaxInboundMailBytes),
            Deployment.MaxInboundAttachments,
            Lower(space.MaxCallDeliveriesPerRoutinePerDay, Deployment.MaxCallDeliveriesPerRoutinePerDay));

    /// <summary>The space's limits on email to its routines, read from its settings. Runs in the tenant scope the caller opened.</summary>
    public async Task<MailLimits> GetMail(Guid spaceId, CancellationToken cancellationToken) =>
        Mail((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    public DateTimeOffset RoutineDeliveryCutoff(DateTimeOffset now) =>
        now.AddDays(-Math.Min(Deployment.RoutineDeliveryLogDays, (now - DateTimeOffset.MinValue).Days));

    /// <summary>The space's limits on calls to its routines, read from its settings. Runs in the tenant scope the caller opened.</summary>
    public async Task<CallLimits> GetCalls(Guid spaceId, CancellationToken cancellationToken) =>
        Calls((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>The space's limits on one run, read from its settings. Runs in the tenant scope the caller opened.</summary>
    public async Task<RunCeilings> GetRuns(Guid spaceId, CancellationToken cancellationToken) =>
        Runs((await accounts.GetSpace(spaceId, cancellationToken))?.Settings ?? new SpaceSettings());

    /// <summary>
    /// How long a retired sandbox is kept, paused, so a person can still recover its files, before the sweep
    /// destroys it. The default is <see cref="DefaultSandboxRetentionDays"/> days, never more than the deployment
    /// rule <c>MaxSandboxRetentionDays</c> allows; a per-space setting replaces the default when it lands (#415).
    /// </summary>
    public TimeSpan SandboxRetention() =>
        Deployment.MaxSandboxRetentionDays >= int.MaxValue
            ? TimeSpan.FromDays(DefaultSandboxRetentionDays)
            : TimeSpan.FromDays(Math.Clamp(Deployment.MaxSandboxRetentionDays, 1, DefaultSandboxRetentionDays));

    #endregion

    #region Private Methods

    private static int Lower(int? space, int deployment) => space is { } own ? Math.Min(own, deployment) : deployment;

    #endregion
}
