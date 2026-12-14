namespace Drover.Domain.Sandboxes;

/// <summary>A bot on the path from one bot to the top of its tree: itself at distance 0, its parent at 1, and so on.</summary>
public sealed record SandboxPathEntry(Guid BotId, int Distance, SandboxPolicy Policy);


/// <summary>
/// Which sandbox a bot works in, and who else may. A sharing group is named by the bot that owns its sandbox, so the
/// group id is that bot's id. Pure: the caller loads the path and the shares.
/// </summary>
public static class SandboxGroups
{
    #region Public Methods

    /// <summary>
    /// Only bots set to share with their subtree join the highest subtree owner. Private and named bots
    /// keep their own sandbox, even when a parent shares. Named access is checked separately by MayEnter.
    /// </summary>
    public static Guid OwnerOf(Guid botId, IReadOnlyList<SandboxPathEntry> path)
    {
        if (!path.Any(entry => entry.BotId == botId && entry.Policy is SandboxPolicy.Subtree))
        {
            return botId;
        }

        return path.Where(entry => entry.Policy is SandboxPolicy.Subtree)
            .MaxBy(entry => entry.Distance)!.BotId;
    }

    /// <summary>
    /// A bot owns its sandbox unless it has disabled it or joined an ancestor's share.
    /// Retire a live sandbox when its owner would no longer find it.
    /// </summary>
    public static bool StillOwns(Guid botId, SandboxPolicy ownPolicy, IReadOnlyList<SandboxPathEntry> path) =>
        ownPolicy is not SandboxPolicy.None && OwnerOf(botId, path) == botId;

    /// <summary>
    /// Whether a bot may work in the sandbox <paramref name="ownerBotId"/> owns: it is in that group, or the owner shares
    /// by name and lists it. Siblings and parents get nothing else.
    /// </summary>
    public static bool MayEnter(
        Guid callerBotId,
        Guid callerOwnerBotId,
        Guid ownerBotId,
        SandboxPolicy ownerPolicy,
        IReadOnlyCollection<Guid> ownerShares) =>
        ownerPolicy is not SandboxPolicy.None
        && (callerOwnerBotId == ownerBotId || (ownerPolicy is SandboxPolicy.Named && ownerShares.Contains(callerBotId)));

    /// <summary>The outbound network a bot's sandbox settings ask for.</summary>
    public static NetworkPolicy ToNetworkPolicy(this SandboxSettings settings) =>
        new(settings.Network, settings.Network is NetworkAccess.Allowlist ? settings.AllowedHosts : []);

    #endregion
}
