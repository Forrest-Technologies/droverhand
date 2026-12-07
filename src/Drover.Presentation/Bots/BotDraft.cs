namespace Drover.Ui.Bots;

/// <summary>
/// A bot as its editor holds it while a person types: every editable part, with numbers kept as the text in the
/// field so that a half-typed one is not lost. It becomes a request when it is saved.
/// </summary>
public sealed class BotDraft
{
    #region Private Fields

    private string handle = string.Empty;

    private string savedSimliFaceId = string.Empty;

    private string savedTalkingAvatarId = string.Empty;

    #endregion

    #region Properties

    public string Name { get; set; } = string.Empty;

    /// <summary>
    /// The bot's handle. Setting it is a choice: it is how a person types one, so the handle stops following the name.
    /// The editor sets the handle a name makes through <see cref="Rename"/>, which is not a choice.
    /// </summary>
    public string Handle
    {
        get => handle;
        set
        {
            handle = value;
            HandleChosen = true;
        }
    }

    /// <summary>
    /// True when a person set the handle, here or in an earlier session (the server stores it), so a rename never changes
    /// it, whatever it is spelled like. False for a handle the name made, and for a bot from before this was stored,
    /// where the spelling is all there is to go on.
    /// </summary>
    public bool HandleChosen { get; set; }

    public BotAvatarBody Avatar { get; set; } = new(null, null);

    public string SimliFaceId { get; set; } = string.Empty;

    public string TalkingAvatarId { get; set; } = string.Empty;

    public bool UsesTalkingAvatar { get; set; }

    public string DescriptionForBots { get; set; } = string.Empty;

    public string Instructions { get; set; } = string.Empty;

    public Guid ModelConnectionId { get; set; }

    public string Model { get; set; } = string.Empty;

    public string Temperature { get; set; } = string.Empty;

    public string MaxOutputTokens { get; set; } = string.Empty;

    /// <summary>Empty leaves the effort to the model.</summary>
    public string ReasoningEffort { get; set; } = string.Empty;

    public string WebSearch { get; set; } = "off";

    public bool StructuredOutput { get; set; }

    public bool MemoryEnabled { get; set; }

    public string Compaction { get; set; } = "summarization";

    /// <summary>True when the start point is a count of tokens a person gave; false when it is a percent of the model's context.</summary>
    public bool CompactByTokens { get; set; }

    /// <summary>The share of the model's context, empty for the default, which is <see cref="CompactionThreshold.DefaultPercent"/>.</summary>
    public string CompactAtPercent { get; set; } = string.Empty;

    public string CompactAtTokens { get; set; } = string.Empty;

    public string KeepRecentMessages { get; set; } = string.Empty;

    /// <summary>The bot's limits on its notes. Not edited here; carried back unchanged so saving keeps them.</summary>
    public int? MaxNoteCharacters { get; set; }

    public int? MaxNotesCharacters { get; set; }

    public string SandboxPolicy { get; set; } = "none";

    public string Network { get; set; } = "off";

    /// <summary>One host name to a line.</summary>
    public string AllowedHosts { get; set; } = string.Empty;

    public string IdleTimeoutMinutes { get; set; } = string.Empty;

    /// <summary>Whether the sandbox has a screen the bot sees and drives.</summary>
    public bool Desktop { get; set; }

    /// <summary>The model that reads the screen for the bot, or null for the bot's own model.</summary>
    public ScreenReaderBody? ScreenReader { get; set; }

    public IReadOnlyList<Guid> SandboxSharedWith { get; set; } = [];

    public string MaxChildren { get; set; } = string.Empty;

    public string MaxDepthBelow { get; set; } = string.Empty;

    /// <summary>The bot's own limits on one piece of its work. Empty leaves the space's limit.</summary>
    public string MaxSteps { get; set; } = string.Empty;

    public string MaxTokens { get; set; } = string.Empty;

    public bool UnlimitedTokens { get; set; }

    public bool UncappedUsageAcknowledged { get; set; }

    /// <summary>The bot's limit on rule checks, kept as it was read: the editor does not change it yet.</summary>
    public int? MaxJudgedChecks { get; set; }

    public string MaxDelegations { get; set; } = string.Empty;

    public bool AcceptsBotRequests { get; set; } = true;

    public bool SuggestRules { get; set; } = true;

    public bool InitiativeAllowed { get; set; } = true;

    /// <summary>True keeps the space's instructions out of this bot's runs. The person's style still applies.</summary>
    public bool IgnoresSpaceInstructions { get; set; }

    /// <summary>The bot's own approval level's word, or "space" to follow the space's level.</summary>
    public string ApprovalLevel { get; set; } = ApprovalWords.FollowSpace;

    /// <summary>The model and voice that read this bot's replies aloud, or null to speak as the space does.</summary>
    public VoiceChoiceBody? SpeaksWith { get; set; }

    /// <summary>The model and voice that hold a live call with this bot, or null to call as the space does.</summary>
    public VoiceChoiceBody? CallsWith { get; set; }

    /// <summary>
    /// Tool grants a person chose in the Sandbox section, by tool, applied through the tools API when the bot is saved
    /// and dropped when the changes are discarded.
    /// </summary>
    public IReadOnlyDictionary<Guid, string> StagedGrants { get; set; } = new Dictionary<Guid, string>();

    #endregion

    #region Public Methods

    public static BotDraft From(BotDetail bot) => new()
    {
        Name = bot.Name,
        Handle = bot.Handle,
        HandleChosen = bot.HandleChosen,
        Avatar = bot.Avatar,
        SimliFaceId = bot.SimliFaceId?.ToString() ?? string.Empty,
        savedSimliFaceId = bot.SimliFaceId?.ToString() ?? string.Empty,
        TalkingAvatarId = bot.TalkingAvatarId ?? string.Empty,
        savedTalkingAvatarId = bot.TalkingAvatarId ?? string.Empty,
        UsesTalkingAvatar = bot.TalkingAvatarId is not null,
        DescriptionForBots = bot.DescriptionForBots,
        Instructions = bot.Instructions,
        ModelConnectionId = bot.ModelConnectionId,
        Model = bot.Model,
        Temperature = Text(bot.ModelSettings.Temperature),
        MaxOutputTokens = Text(bot.ModelSettings.MaxOutputTokens),
        ReasoningEffort = bot.ModelSettings.ReasoningEffort ?? string.Empty,
        WebSearch = bot.ModelSettings.WebSearch,
        StructuredOutput = bot.ModelSettings.StructuredOutput,
        MemoryEnabled = bot.MemorySettings.Enabled,
        Compaction = bot.MemorySettings.Compaction is "sliding_window" or "truncation" ? "sliding_window" : "summarization",
        CompactByTokens = bot.MemorySettings.CompactAtTokens is not null,
        CompactAtPercent = Text(bot.MemorySettings.CompactAtPercent),
        CompactAtTokens = Text(bot.MemorySettings.CompactAtTokens),
        KeepRecentMessages = Text(bot.MemorySettings.KeepRecentMessages),
        MaxNoteCharacters = bot.MemorySettings.MaxNoteCharacters,
        MaxNotesCharacters = bot.MemorySettings.MaxNotesCharacters,
        SandboxPolicy = bot.SandboxPolicy,
        Network = bot.SandboxSettings.Network,
        AllowedHosts = string.Join('\n', bot.SandboxSettings.AllowedHosts),
        IdleTimeoutMinutes = Text(bot.SandboxSettings.IdleTimeoutMinutes),
        Desktop = bot.SandboxSettings.Desktop,
        ScreenReader = bot.SandboxSettings.ScreenReader,
        SandboxSharedWith = bot.SandboxSharedWith,
        MaxChildren = Text(bot.BuildLimits.MaxChildren),
        MaxDepthBelow = Text(bot.BuildLimits.MaxDepthBelow),
        MaxSteps = Text(bot.RunLimits.MaxSteps),
        MaxTokens = Text(bot.RunLimits.MaxTokens),
        UnlimitedTokens = bot.RunLimits.UncappedUsageAcknowledged,
        UncappedUsageAcknowledged = bot.RunLimits.UncappedUsageAcknowledged,
        MaxDelegations = Text(bot.RunLimits.MaxDelegations),
        MaxJudgedChecks = bot.RunLimits.MaxJudgedChecks,
        AcceptsBotRequests = bot.AcceptsBotRequests,
        SuggestRules = bot.SuggestRules,
        InitiativeAllowed = bot.InitiativeAllowed,
        IgnoresSpaceInstructions = bot.IgnoresSpaceInstructions,
        ApprovalLevel = bot.ApprovalLevel,
        SpeaksWith = bot.Voice?.Speak,
        CallsWith = bot.Voice?.Live,
    };

    /// <summary>
    /// Sets the name. While the handle is still one the old name made, with or without the number the server adds to
    /// keep it unique, it follows the new name, so a bot that is renamed before anyone has chosen its handle is not
    /// left answering to the old name. A handle a person typed never follows. The server keeps a followed handle unique.
    /// </summary>
    public void Rename(string name)
    {
        if (!HandleChosen && BotHandles.Follows(Handle, Name) && BotHandles.Slug(name).Length > 0)
        {
            handle = BotHandles.Stem(name);
        }

        Name = name;
    }

    /// <summary>What a number field holds that is not a number, as a sentence, or null when every one reads.</summary>
    public string? FindProblem()
    {
        if (!UsesTalkingAvatar && SimliFaceId.Trim() is { Length: > 0 } face
            && (!Guid.TryParseExact(face, "D", out var faceId) || faceId == Guid.Empty))
        {
            return "Paste the face ID from Simli, or leave it empty.";
        }

        if (UsesTalkingAvatar && !TalkingAvatarSelection.IsValid(TalkingAvatarId.Trim()))
        {
            return TalkingAvatarSelection.InvalidId;
        }

        if (UnlimitedTokens && !UncappedUsageAcknowledged)
        {
            return "Confirm that you understand the API spending risk before saving.";
        }

        if (Temperature.Trim().Length > 0 && ReadDecimal(Temperature) is null)
        {
            return "Temperature is a number, such as 0.7.";
        }

        (string Name, string Value)[] wholeNumbers =
        [
            ("The longest answer", MaxOutputTokens),
            ("The size at which a conversation is shortened", CompactByTokens ? CompactAtTokens : string.Empty),
            ("The share of the model's context at which a conversation is shortened", CompactByTokens ? string.Empty : CompactAtPercent),
            ("The number of recent messages to keep", KeepRecentMessages),
            ("The idle time", IdleTimeoutMinutes),
            ("The number of bots it may build", MaxChildren),
            ("The number of levels beneath it", MaxDepthBelow),
            ("The limit on model calls", MaxSteps),
            ("The limit on tokens", UnlimitedTokens ? string.Empty : MaxTokens),
            ("The limit on handoffs", MaxDelegations),
        ];

        foreach (var (name, value) in wholeNumbers)
        {
            if (value.Trim().Length > 0 && ReadWhole(value) is null)
            {
                return $"{name} is a whole number.";
            }
        }

        return null;
    }

    /// <summary>
    /// The request that saves this draft. It says whether the handle is the one the name makes (it was not chosen) or one
    /// a person set, so every editor that builds its save here, the native one and the web one, gives the server the same
    /// intent: it numbers a taken handle that follows the name, and records a chosen one so a rename never rewrites it.
    /// </summary>
    public UpdateBotRequest ToRequest() =>
        new(
            Name,
            Handle.Trim(),
            Avatar,
            DescriptionForBots,
            Instructions,
            ModelConnectionId,
            Model.Trim(),
            new ModelSettingsBody(ReadDecimal(Temperature), ReadWhole(MaxOutputTokens), ReasoningEffort.Length == 0 ? null : ReasoningEffort, WebSearch, StructuredOutput),
            new MemorySettingsBody(
                MemoryEnabled,
                Compaction,
                CompactByTokens ? ReadWhole(CompactAtTokens) : null,
                ReadWhole(KeepRecentMessages),
                MaxNoteCharacters,
                MaxNotesCharacters,
                CompactByTokens ? null : ReadWhole(CompactAtPercent)),
            SandboxPolicy,
            new SandboxSettingsBody(Network, Hosts, ReadWhole(IdleTimeoutMinutes), Desktop, ScreenReader),
            [.. SandboxSharedWith.Order()],
            new BuildLimitsBody(ReadWhole(MaxChildren), ReadWhole(MaxDepthBelow)),
            new RunLimitsBody(
                ReadWhole(MaxSteps),
                UnlimitedTokens ? null : ReadWhole(MaxTokens),
                ReadWhole(MaxDelegations),
                UnlimitedTokens && UncappedUsageAcknowledged,
                MaxJudgedChecks),
            HandleFollowsName: !HandleChosen,
            AcceptsBotRequests: AcceptsBotRequests,
            SuggestRules: SuggestRules,
            InitiativeAllowed: InitiativeAllowed,
            Voice: new BotVoiceBody(SpeaksWith, CallsWith),
            IgnoresSpaceInstructions: IgnoresSpaceInstructions,
            ApprovalLevel: ApprovalLevel)
        {
            SimliFaceId = ChangedAvatar(UsesTalkingAvatar ? string.Empty : SimliFaceId, savedSimliFaceId),
            TalkingAvatarId = ChangedAvatar(UsesTalkingAvatar ? TalkingAvatarId : string.Empty, savedTalkingAvatarId),
        };

    /// <summary>
    /// Clears the model settings the chosen model does not have, so a setting made for another model is not sent
    /// to one that would refuse it. A model whose abilities are unknown keeps everything.
    /// </summary>
    public void KeepWhatModelSupports(ModelCapabilitiesResponse? known)
    {
        if (known is null)
        {
            return;
        }

        if (!known.ReasoningEfforts.Contains(ReasoningEffort, StringComparer.OrdinalIgnoreCase))
        {
            ReasoningEffort = string.Empty;
        }

        if (!known.WebSearch)
        {
            WebSearch = "off";
        }

        if (!known.StructuredOutput)
        {
            StructuredOutput = false;
        }
    }

    /// <summary>Whether this draft would save anything different from the other.</summary>
    public bool DiffersFrom(BotDraft other) =>
        !string.Equals(JsonSerializer.Serialize(ToRequest()), JsonSerializer.Serialize(other.ToRequest()), StringComparison.Ordinal)
        || !StagedGrants.OrderBy(pair => pair.Key).SequenceEqual(other.StagedGrants.OrderBy(pair => pair.Key));

    #endregion

    #region Private Methods

    private static string? ChangedAvatar(string value, string saved) => value.Trim() == saved ? null : value.Trim();

    private IReadOnlyList<string> Hosts =>
        [.. AllowedHosts.Split(['\n', ',', ' '], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)];

    private static string Text(double? number) => number?.ToString(CultureInfo.InvariantCulture) ?? string.Empty;

    private static string Text(int? number) => number?.ToString(CultureInfo.InvariantCulture) ?? string.Empty;

    /// <summary>
    /// Where shortening starts for this draft on a model with the given limits, the way the server works it out, or null
    /// when it cannot be known: a share was chosen and the model's context is not.
    /// </summary>
    public int? CompactionTokens(ModelCapabilitiesResponse? model) =>
        CompactionThreshold.Tokens(
            CompactByTokens ? ReadWhole(CompactAtTokens) : null,
            CompactByTokens ? null : ReadWhole(CompactAtPercent),
            model?.ContextSize,
            ReadWhole(MaxOutputTokens) ?? model?.MaxOutputSize);

    /// <summary>Where shortening would start on this model if the default share were chosen: a starting point to type over.</summary>
    public int? DefaultCompactionTokens(ModelCapabilitiesResponse? model) =>
        CompactionThreshold.Tokens(null, null, model?.ContextSize, ReadWhole(MaxOutputTokens) ?? model?.MaxOutputSize);

    private static double? ReadDecimal(string text) =>
        double.TryParse(text.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out var number) ? number : null;

    private static int? ReadWhole(string text) =>
        int.TryParse(text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var number) ? number : null;

    #endregion
}
