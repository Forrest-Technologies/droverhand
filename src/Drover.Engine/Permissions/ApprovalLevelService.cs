namespace Drover.Engine.Permissions;

/// <summary>The outcome of saving a space's approval level: what is stored now, or why the save was refused. Neither when the space is gone.</summary>
public sealed record SpaceApprovalsChange(SpaceApprovalsResponse? Approvals, string? Problem = null);

/// <summary>
/// A space's approval level: which calls on a tool granted Ask still need a person, for every bot that has not chosen
/// a level of its own. Every member reads it; owners and admins change it, and the endpoint checks the role. A level
/// never grants a tool and never changes a rule: the tool gate reads it with the grant, at every call
/// (<see cref="RunSession.EffectNow"/>). Every change is recorded in the audit log. Runs in the caller's tenant scope.
/// </summary>
public sealed class ApprovalLevelService(AccountRepository accounts, PolicyService policies, AuditLog audit, ILogger<ApprovalLevelService> logger)
{
    #region Constants

    public const string ChangedAction = "space.approval_level_changed";

    public const string UnknownLevel = "Choose ask before anything that writes, ask before risky actions, or never ask.";

    public const string UnknownBotLevel = "Choose the space's level, ask before anything that writes, ask before risky actions, or never ask.";

    #endregion

    #region Public Methods

    /// <summary>The level as a person reads it, as the Approvals page names it.</summary>
    public static string Title(ApprovalLevel level) => level switch
    {
        ApprovalLevel.AskBeforeRisky => "Ask before risky actions",
        ApprovalLevel.NeverAsk => "Never ask",
        _ => "Ask before anything that writes",
    };

    public static string LooserThanServer(ApprovalLevel loosest) =>
        $"This server does not let bots ask less than \"{Title(loosest)}\".";

    public static string LooserThanBotAbove(ApprovalLevel above) =>
        $"A bot is never less careful than the bots above it, and one of them is at \"{Title(above)}\".";

    public static string LooserThanLockedSpace(ApprovalLevel space) =>
        $"This space keeps every bot at \"{Title(space)}\" or stricter. An owner or admin can change that on the Approvals page.";

    public async Task<SpaceApprovalsResponse?> Get(Guid spaceId, CancellationToken cancellationToken) =>
        await accounts.GetSpace(spaceId, cancellationToken) is { } space ? ToResponse(space.Settings) : null;

    /// <summary>
    /// Sets the space's level and its lock. Refuses a level the deployment does not allow, so the stored level is never
    /// one the gate would silently hold stricter. The caller is an owner or admin.
    /// </summary>
    public async Task<SpaceApprovalsChange> Set(Guid spaceId, SetSpaceApprovalsRequest request, AuditActor actor, CancellationToken cancellationToken)
    {
        if (ApprovalLevels.Parse(request.Level) is not { } level)
        {
            return new(null, UnknownLevel);
        }

        var loosest = policies.Deployment.LoosestApprovalLevel;
        if (level > loosest)
        {
            return new(null, LooserThanServer(loosest));
        }

        if (await accounts.GetSpaceForUpdate(spaceId, cancellationToken) is not { } space)
        {
            return new(null);
        }

        var before = Snapshot(space.Settings);
        space.Settings = space.Settings with { ApprovalLevel = level, ApprovalLevelLocked = request.Locked };

        if (audit.Record(actor, ChangedAction, AuditTargets.Space, space.Id, before, Snapshot(space.Settings)))
        {
            logger.LogInformation("Approval level of space {SpaceId} is now {Level}, locked {Locked}", space.Id, level, request.Locked);
        }

        return new(ToResponse(space.Settings));
    }

    #endregion

    #region Private Methods

    private SpaceApprovalsResponse ToResponse(SpaceSettings settings) =>
        new(
            ApprovalLevels.Name(settings.ApprovalLevel),
            settings.ApprovalLevelLocked,
            [.. ApprovalLevels.All.Where(level => level <= policies.Deployment.LoosestApprovalLevel).Select(ApprovalLevels.Name)],
            ApprovalLevels.Name(policies.ApprovalLevelFor(settings, null)));

    private static JsonObject Snapshot(SpaceSettings settings) =>
        new()
        {
            ["approval_level"] = ApprovalLevels.Name(settings.ApprovalLevel),
            ["approval_level_locked"] = settings.ApprovalLevelLocked,
        };

    #endregion
}
