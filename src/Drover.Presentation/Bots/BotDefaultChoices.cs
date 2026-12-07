namespace Drover.Ui.Bots;

/// <summary>
/// Whether a bot's setting is the space's default or its own, and putting the default back. One entry per setting the
/// space gives new bots: model, memory, voice, sandbox and limits. The server checks every value again when it is saved.
/// </summary>
public static class BotDefaultChoices
{
    #region Constants

    public const string Model = "model";

    public const string Memory = "memory";

    public const string Voice = "voice";

    public const string Sandbox = "sandbox";

    public const string Limits = "limits";

    /// <summary>Not a setting: the list of bots a save brings down to a default the space locked.</summary>
    public const string Lock = "lock";

    public const string FollowsLabel = "Space default";

    public const string OwnLabel = "This bot's own";

    public const string UseDefaultLabel = "Use the space default";

    #endregion

    #region Properties

    public static IReadOnlyList<string> All { get; } = [Model, Memory, Voice, Sandbox, Limits];

    #endregion

    #region Public Methods

    /// <summary>The setting's name as a person reads it.</summary>
    public static string Title(string setting) => setting switch
    {
        Model => "Model",
        Memory => "Memory",
        Voice => "Voice",
        Sandbox => "Sandbox",
        Lock => "Locked defaults",
        _ => "Limits",
    };

    /// <summary>What one bot has now, in the list "Apply to all bots" shows.</summary>
    public static string Now(BotDefaultsChange change) => $"Now: {change.Now}";

    /// <summary>What one bot gets, in the list "Apply to all bots" shows.</summary>
    public static string After(BotDefaultsChange change) => $"Becomes: {change.After}";

    /// <summary>
    /// True when the draft holds the space's default for <paramref name="setting"/>, false when it holds its own, and
    /// null when the space sets no default for it (only the model can be left to each bot).
    /// </summary>
    public static bool? Follows(string setting, BotDraft draft, BotDefaultsBody defaults) => setting switch
    {
        Model => defaults.ModelConnectionId is { } connection
            ? draft.ModelConnectionId == connection && string.Equals(draft.Model, defaults.Model, StringComparison.Ordinal)
            : null,
        Memory => draft.MemoryEnabled == defaults.MemoryEnabled,
        Voice => Same(draft.SpeaksWith, defaults.Voice?.Speak) && Same(draft.CallsWith, defaults.Voice?.Live),
        Sandbox => draft.SandboxPolicy == defaults.SandboxPolicy
            && (draft.SandboxPolicy == "none" || (draft.Network == defaults.SandboxNetwork && draft.Desktop == defaults.SandboxDesktop)),
        _ => draft.MaxSteps == Text(defaults.MaxSteps)
            && draft.MaxTokens == Text(defaults.MaxTokens)
            && draft.MaxDelegations == Text(defaults.MaxDelegations)
            && !draft.UnlimitedTokens,
    };

    /// <summary>Puts the space's default for <paramref name="setting"/> into the draft. The rest of the draft is kept.</summary>
    public static void Use(string setting, BotDraft draft, BotDefaultsBody defaults)
    {
        switch (setting)
        {
            case Model when defaults is { ModelConnectionId: { } connection, Model: { } model }:
                draft.ModelConnectionId = connection;
                draft.Model = model;
                break;
            case Memory:
                draft.MemoryEnabled = defaults.MemoryEnabled;
                break;
            case Voice:
                draft.SpeaksWith = defaults.Voice?.Speak;
                draft.CallsWith = defaults.Voice?.Live;
                break;
            case Sandbox:
                draft.SandboxPolicy = defaults.SandboxPolicy;
                draft.Network = defaults.SandboxNetwork;
                draft.Desktop = defaults.SandboxDesktop;
                draft.ScreenReader = defaults.SandboxDesktop ? draft.ScreenReader : null;
                draft.SandboxSharedWith = [];
                break;
            case Limits:
                draft.MaxSteps = Text(defaults.MaxSteps);
                draft.MaxTokens = Text(defaults.MaxTokens);
                draft.MaxDelegations = Text(defaults.MaxDelegations);
                draft.UnlimitedTokens = false;
                draft.UncappedUsageAcknowledged = false;
                break;
        }
    }

    #endregion

    #region Private Methods

    private static bool Same(VoiceChoiceBody? draft, VoiceChoiceBody? space) =>
        draft is null || space is null
            ? draft is null && space is null
            : draft.ConnectionId == space.ConnectionId
              && string.Equals(draft.Model, space.Model, StringComparison.Ordinal)
              && string.Equals(draft.Voice ?? string.Empty, space.Voice ?? string.Empty, StringComparison.Ordinal);

    private static string Text(int? number) => number?.ToString(CultureInfo.InvariantCulture) ?? string.Empty;

    #endregion
}
