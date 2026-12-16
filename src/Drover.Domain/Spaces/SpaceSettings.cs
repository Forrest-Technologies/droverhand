namespace Drover.Domain.Spaces;

/// <summary>
/// Limits an owner can set on a space, and a few defaults for the space's bots. A null limit means the deployment
/// policy decides. A space can only narrow what the deployment allows: <c>PolicyService</c> computes the effective
/// value.
/// </summary>
public sealed record SpaceSettings
{
    #region Properties

    public int? MaxBotDepth { get; init; }

    public int? MaxChildrenPerBot { get; init; }

    public int? MaxBots { get; init; }

    /// <summary>Lowers the deployment's <c>MaxDelegationDepth</c> for this space. It can never raise it.</summary>
    public int? MaxDelegationDepth { get; init; }

    /// <summary>Lowers the deployment's <c>MaxRunsPerDelegationTree</c> for this space. It can never raise it.</summary>
    public int? MaxRunsPerDelegationTree { get; init; }

    /// <summary>Lowers the deployment's <c>MaxDelegationTreeCostCents</c> for this space. It can never raise it.</summary>
    public int? MaxDelegationTreeCostCents { get; init; }

    /// <summary>Lowers the deployment's <c>MaxStepsPerRun</c> for this space. It can never raise it.</summary>
    public int? MaxStepsPerRun { get; init; }

    /// <summary>Lowers the deployment's <c>MaxUnmeteredModelCallsPerRun</c> for this space. It can never raise it.</summary>
    public int? MaxUnmeteredModelCallsPerRun { get; init; }

    /// <summary>Lowers the deployment's <c>MaxTokensPerRun</c> for this space. It can never raise it.</summary>
    public int? MaxTokensPerRun { get; init; }

    /// <summary>Lowers the deployment's <c>MaxJudgedChecksPerRun</c> for this space. It can never raise it.</summary>
    public int? MaxJudgedChecksPerRun { get; init; }

    /// <summary>Lowers the deployment's <c>MaxGeneratedLookOptions</c> for this space.</summary>
    public int? MaxGeneratedLookOptions { get; init; }

    /// <summary>Lowers the deployment's <c>MaxLookFramesPerState</c> for this space.</summary>
    public int? MaxLookFramesPerState { get; init; }

    /// <summary>Lowers the deployment's <c>MaxLookFrameEdgePixels</c> for this space.</summary>
    public int? MaxLookFrameEdgePixels { get; init; }

    /// <summary>Lowers the deployment's <c>MaxCallBodyBytes</c> for this space. It can never raise it.</summary>
    public int? MaxCallBodyBytes { get; init; }

    /// <summary>Lowers the deployment's <c>MaxCallsPerRoutinePerHour</c> for this space. It can never raise it.</summary>
    public int? MaxCallsPerRoutinePerHour { get; init; }

    public int? MaxCallDeliveriesPerRoutinePerDay { get; init; }

    /// <summary>False forbids requests to private addresses from this space. True, or null, changes nothing.</summary>
    public bool? AllowPrivateAddresses { get; init; }

    /// <summary>True turns remote images on where the deployment lets a space. Null leaves them off.</summary>
    public bool? AutoLoadRemoteImages { get; init; }

    /// <summary>True lets bots use the space's decision model for fast computer control.</summary>
    public bool FastComputerUse { get; init; }

    /// <summary>Ordered models used when a bot has no fallback list of its own.</summary>
    public IReadOnlyList<ModelFallback> ModelFallbacks { get; init; } = [];

    /// <summary>Which models listen, speak and hold live calls for this space. Null lets the server choose each.</summary>
    public VoiceSettings? Voice { get; init; }

    /// <summary>
    /// The style given to a member who has chosen none, added after every other instruction. Empty gives none. It is
    /// instructions to the model only and changes no limit.
    /// </summary>
    public string DefaultOutputStyle { get; init; } = string.Empty;

    /// <summary>
    /// Which calls on a tool granted Ask still need a person, for every bot that has not chosen a level of its own.
    /// Never looser than the deployment's <c>LoosestApprovalLevel</c>: <c>PolicyService</c> computes what decides.
    /// </summary>
    public ApprovalLevel ApprovalLevel { get; init; } = ApprovalLevel.AskBeforeWrites;

    /// <summary>True keeps every bot at least as careful as <see cref="ApprovalLevel"/>: a bot's own level may only be stricter.</summary>
    public bool ApprovalLevelLocked { get; init; }

    /// <summary>What a new bot of the space starts with, and which of those a bot may loosen.</summary>
    public BotDefaults BotDefaults { get; init; } = new();

    #endregion
}
