namespace Drover.Contracts.Bots;

/// <summary>
/// What a new bot of a space starts with. <paramref name="ModelConnectionId"/> and <paramref name="Model"/> are set
/// together or both null, which leaves the model to whoever makes the bot. <paramref name="SandboxPolicy"/> is
/// <c>none</c>, <c>private</c> or <c>subtree</c>; <paramref name="SandboxNetwork"/> is <c>off</c> or <c>open</c>. Each
/// <c>Changeable</c> false keeps a bot from loosening that default; it may always tighten it. A null limit leaves the
/// space's limit.
/// </summary>
public sealed record BotDefaultsBody(
    Guid? ModelConnectionId,
    string? Model,
    bool MemoryEnabled,
    bool MemoryChangeable,
    BotVoiceBody? Voice,
    string SandboxPolicy,
    string SandboxNetwork,
    bool SandboxDesktop,
    bool SandboxChangeable,
    int? MaxSteps,
    int? MaxTokens,
    int? MaxDelegations,
    bool LimitsChangeable);

/// <summary>
/// A space's bot defaults, with what this server lets a default be: whether a sandbox may reach the open internet and
/// whether it may have a screen.
/// </summary>
public sealed record SpaceBotDefaultsResponse(BotDefaultsBody Defaults, bool OpenNetworkAllowed, bool DesktopAllowed);

/// <summary>One bot whose setting "Apply to all bots" changes: what it is now and what it becomes, in words.</summary>
public sealed record BotDefaultsChange(Guid BotId, string BotName, string Now, string After);

/// <summary>
/// Every change "Apply to all bots" would make for one setting (<c>model</c>, <c>memory</c>, <c>voice</c>,
/// <c>sandbox</c> or <c>limits</c>), or every bot a save brings down to a locked default (<c>lock</c>). <paramref name="Fingerprint"/> names exactly this list: applying with it changes
/// exactly these bots, or nothing when the list has changed since.
/// </summary>
public sealed record BotDefaultsPreview(string Setting, IReadOnlyList<BotDefaultsChange> Changes, string Fingerprint);

/// <summary>
/// Saves a space's bot defaults. A default the space does not let bots loosen brings every bot above it down to it;
/// <paramref name="Fingerprint"/> names the list of those bots the person saw (setting <c>lock</c>), and is needed only
/// when that list is not empty.
/// </summary>
public sealed record SetBotDefaultsRequest(BotDefaultsBody Defaults, string? Fingerprint = null);

/// <summary>Applies one setting's default to every bot the preview with <paramref name="Fingerprint"/> listed.</summary>
public sealed record ApplyBotDefaultsRequest(string Setting, string Fingerprint);
