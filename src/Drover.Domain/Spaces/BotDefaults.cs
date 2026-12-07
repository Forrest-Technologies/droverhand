namespace Drover.Domain.Spaces;

/// <summary>
/// What a new bot of the space starts with, whether a person or a bot makes it. Changing a default changes no bot
/// that is already there; a person pushes it to them with "Apply to all bots". A default never loosens a deployment
/// rule: it is checked against the deployment when it is saved and again when a bot is made from it. Where a default
/// is not changeable, a bot may set something stricter and nothing looser. Stored with the space's settings.
/// </summary>
public sealed record BotDefaults
{
    #region Private Fields

    private readonly int? maxSteps;

    private readonly int? maxTokens;

    private readonly int? maxDelegations;

    #endregion

    #region Properties

    /// <summary>The connection a new bot talks to, or null to let the person or bot making it choose as before.</summary>
    public Guid? ModelConnectionId { get; init; }

    /// <summary>The model on <see cref="ModelConnectionId"/>. Set together with it, or not at all.</summary>
    public string? Model { get; init; }

    /// <summary>Whether a new bot keeps notes about the person it works for.</summary>
    public bool MemoryEnabled { get; init; }

    /// <summary>False keeps a bot from turning memory on when <see cref="MemoryEnabled"/> is off. Turning it off is always allowed.</summary>
    public bool MemoryChangeable { get; init; } = true;

    /// <summary>The voice a new bot speaks in, or null to speak as the space's voice settings say.</summary>
    public BotVoice? Voice { get; init; }

    /// <summary>Who shares a new bot's sandbox. Never named sharing: that needs bots to name.</summary>
    public SandboxPolicy SandboxPolicy { get; init; } = SandboxPolicy.None;

    /// <summary>What a new bot's sandbox may reach. Off or open: a list of hosts is set on one bot.</summary>
    public NetworkAccess SandboxNetwork { get; init; } = NetworkAccess.Off;

    /// <summary>Whether a new bot's sandbox has a screen, the larger machine.</summary>
    public bool SandboxDesktop { get; init; }

    /// <summary>False keeps a bot from sharing its sandbox more widely, reaching more of the network, or adding a screen.</summary>
    public bool SandboxChangeable { get; init; } = true;

    /// <summary>The most model calls one run of a new bot makes. Null leaves the space's limit.</summary>
    public int? MaxSteps { get => maxSteps; init => maxSteps = Positive(value); }

    /// <summary>The most tokens one run of a new bot uses. Null leaves the space's limit.</summary>
    public int? MaxTokens { get => maxTokens; init => maxTokens = Positive(value); }

    /// <summary>
    /// The most times one run of a new bot hands work to a bot beneath it. Zero keeps it from handing work over. Null
    /// leaves the space's limit.
    /// </summary>
    public int? MaxDelegations { get => maxDelegations; init => maxDelegations = value < 0 ? null : value; }

    /// <summary>False makes each limit set here a ceiling for every bot of the space, read at every run.</summary>
    public bool LimitsChangeable { get; init; } = true;

    #endregion

    #region Public Methods

    /// <summary>How widely a sandbox policy shares the sandbox: the higher, the looser.</summary>
    public static int Reach(SandboxPolicy policy) => policy switch
    {
        SandboxPolicy.None => 0,
        SandboxPolicy.Private => 1,
        SandboxPolicy.Subtree => 2,
        _ => 3,
    };

    /// <summary>How much of the network a sandbox reaches: the higher, the looser. Not the enumeration's order.</summary>
    public static int Reach(NetworkAccess network) => network switch
    {
        NetworkAccess.Off => 0,
        NetworkAccess.Allowlist => 1,
        _ => 2,
    };

    /// <summary>The stricter of two sandbox policies.</summary>
    public static SandboxPolicy Stricter(SandboxPolicy first, SandboxPolicy second) => Reach(first) <= Reach(second) ? first : second;

    /// <summary>The stricter of two networks.</summary>
    public static NetworkAccess Stricter(NetworkAccess first, NetworkAccess second) => Reach(first) <= Reach(second) ? first : second;

    /// <summary>The lower of two limits, where null is no limit of its own.</summary>
    public static int? Lower(int? first, int? second) => first is { } one && second is { } two ? Math.Min(one, two) : first ?? second;

    /// <summary>
    /// Memory as the space lets a bot keep it: off when the space keeps memory off and does not let bots turn it on,
    /// otherwise as it is.
    /// </summary>
    public bool MemoryCeiling(bool enabled) => enabled && FindLooserMemory(enabled) is null;

    /// <summary>
    /// A sandbox brought down to what the space lets a bot have: no wider share, no more network, and no screen the
    /// default does not have, when the space does not let bots loosen its sandbox. Otherwise as it is. Without a
    /// sandbox, its network is off and it has no screen.
    /// </summary>
    public (SandboxPolicy Policy, NetworkAccess Network, bool Desktop) SandboxCeiling(SandboxPolicy policy, NetworkAccess network, bool desktop)
    {
        if (!SandboxChangeable)
        {
            policy = Reach(policy) > Reach(SandboxPolicy) ? SandboxPolicy : policy;
            network = Reach(network) > Reach(SandboxNetwork) ? SandboxNetwork : network;
            desktop = desktop && SandboxDesktop;
        }

        return policy is SandboxPolicy.None ? (policy, NetworkAccess.Off, false) : (policy, network, desktop);
    }

    /// <summary>The run limits a new bot starts with.</summary>
    public RunLimits StartingLimits() => new() { MaxSteps = MaxSteps, MaxTokens = MaxTokens, MaxDelegations = MaxDelegations };

    /// <summary>The sandbox settings a new bot starts with.</summary>
    public SandboxSettings StartingSandbox() =>
        SandboxPolicy is SandboxPolicy.None ? new() : new() { Network = SandboxNetwork, Desktop = SandboxDesktop };

    /// <summary>
    /// Why <paramref name="policy"/> and <paramref name="settings"/> are looser than these defaults allow, or null when
    /// they are not or the defaults are changeable.
    /// </summary>
    public string? FindLooserSandbox(SandboxPolicy policy, SandboxSettings settings)
    {
        if (SandboxChangeable)
        {
            return null;
        }

        if (Reach(policy) > Reach(SandboxPolicy))
        {
            return SandboxPolicy is SandboxPolicy.None
                ? "This space keeps bots without a sandbox. An owner or admin can change that under Bot defaults."
                : "This space keeps bots' sandboxes shared no more widely than its default. An owner or admin can change that under Bot defaults.";
        }

        // Without a sandbox, its network and screen are never used.
        if (policy is SandboxPolicy.None)
        {
            return null;
        }

        if (Reach(settings.Network) > Reach(SandboxNetwork))
        {
            return "This space keeps bots' sandboxes to the network its default allows. An owner or admin can change that under Bot defaults.";
        }

        return settings.Desktop && !SandboxDesktop
            ? "This space keeps bots' sandboxes without a screen. An owner or admin can change that under Bot defaults."
            : null;
    }

    /// <summary>Why turning memory on is refused, or null when it is allowed.</summary>
    public string? FindLooserMemory(bool enabled) =>
        enabled && !MemoryEnabled && !MemoryChangeable
            ? "This space keeps bots' memory off. An owner or admin can change that under Bot defaults."
            : null;

    #endregion

    #region Private Methods

    // A call or token limit stored as zero or less is read as no limit of the default's own: it was never a value a
    // save accepts. A handoff limit may be zero, so only a negative one is dropped.
    private static int? Positive(int? value) => value > 0 ? value : null;

    #endregion
}
