namespace Drover.Domain.Spaces;

/// <summary>
/// What a new bot of the space starts with, whether a person or a bot makes it. Changing a default changes no bot
/// that is already there; a person pushes it to them with "Apply to all bots". A default never loosens a deployment
/// rule: it is checked against the deployment when it is saved and again when a bot is made from it. Where a default
/// is not changeable, a bot may set something stricter and nothing looser. Stored with the space's settings.
/// </summary>
public sealed record BotDefaults
{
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
    public int? MaxSteps { get; init; }

    /// <summary>The most tokens one run of a new bot uses. Null leaves the space's limit.</summary>
    public int? MaxTokens { get; init; }

    /// <summary>The most times one run of a new bot hands work to a bot beneath it. Null leaves the space's limit.</summary>
    public int? MaxDelegations { get; init; }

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
            return "This space keeps bots' sandboxes shared no more widely than its default. An owner or admin can change that under Bot defaults.";
        }

        if (settings.Network > SandboxNetwork)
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
}
