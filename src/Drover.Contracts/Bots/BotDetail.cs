namespace Drover.Contracts.Bots;

/// <summary>
/// Everything that defines a bot, as the editor reads it. Enumerations travel as lower-case words.
/// <paramref name="ApprovalLevel"/> is the bot's own approval level, or <c>space</c> when it follows its space's.
/// </summary>
public sealed record BotDetail(
    Guid Id,
    string Name,
    string Handle,
    BotAvatarBody Avatar,
    string DescriptionForBots,
    string Instructions,
    Guid ModelConnectionId,
    string Model,
    ModelSettingsBody ModelSettings,
    MemorySettingsBody MemorySettings,
    string SandboxPolicy,
    SandboxSettingsBody SandboxSettings,
    IReadOnlyList<Guid> SandboxSharedWith,
    string Status,
    Guid? ParentBotId,
    int Depth,
    BuildLimitsBody BuildLimits,
    RunLimitsBody RunLimits,
    Guid? CreatedByUserId,
    Guid? CreatedByBotId,
    bool HandleChosen = false,
    bool AcceptsBotRequests = true,
    bool SuggestRules = true,
    bool InitiativeAllowed = true,
    BotVoiceBody? Voice = null,
    bool IgnoresSpaceInstructions = false,
    string ApprovalLevel = "space")
{
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public Guid? SimliFaceId { get; init; }

    public string? TalkingAvatarId { get; init; }
}

/// <summary>
/// The model and voice that read a bot's replies aloud and that hold a live call with it. A slot left null follows
/// the space's voice settings.
/// </summary>
public sealed record BotVoiceBody(VoiceChoiceBody? Speak, VoiceChoiceBody? Live);

/// <summary>
/// A bot's picture and animated sheet: a file, a short symbol, or neither. With neither, the bot's drawn character is
/// shown. <see cref="LiveFace"/> says the bot has a live video face to call with; the server sets it and ignores it in a request.
/// </summary>
public sealed record BotAvatarBody(
    string? Emoji,
    Guid? FileId,
    Guid? SheetFileId = null,
    SpriteSheetBody? Sheet = null,
    bool LiveFace = false);

/// <summary>Model options in provider-neutral names. A null leaves the choice to the model.</summary>
public sealed record ModelSettingsBody(
    double? Temperature,
    int? MaxOutputTokens,
    string? ReasoningEffort,
    string WebSearch,
    bool StructuredOutput,
    IReadOnlyList<ModelFallbackBody>? Fallbacks = null,
    bool UseSpaceFallbacks = true);

/// <summary>A model on one connection of the space.</summary>
public sealed record ModelFallbackBody(Guid ConnectionId, string Model);

/// <summary>The fallback models set for a space.</summary>
public sealed record SpaceModelFallbacks(IReadOnlyList<ModelFallbackBody> Fallbacks);

/// <summary>Capabilities shown for one model in an effective chain.</summary>
public sealed record ModelChainCapabilities(bool Tools, bool Vision, int? ContextTokens, bool StructuredOutput);

/// <summary>Catalog prices per million tokens for one model in an effective chain.</summary>
public sealed record ModelChainPrices(decimal? Input, decimal? Output, string Currency);

/// <summary>One usable entry in a bot's effective model chain.</summary>
public sealed record ModelChainEntry(
    Guid ConnectionId,
    string ConnectionName,
    string ConnectionStatus,
    string Model,
    string DisplayName,
    ModelChainCapabilities Capabilities,
    ModelChainPrices Prices,
    string? PrivacyMode,
    IReadOnlyList<string> Mismatches);

/// <summary>The primary model followed by the bot or space fallback list.</summary>
public sealed record BotModelChain(IReadOnlyList<ModelChainEntry> Models);

/// <summary>
/// Whether the bot keeps notes about the person it works for, how long a note and all of them together may be (a null
/// leaves the server's limit), and how it keeps a long thread inside the model's context: the strategy, where it starts
/// (a token count, which wins, or a percent of the model's usable input), and how many newest messages it leaves alone.
/// </summary>
public sealed record MemorySettingsBody(
    bool Enabled,
    string Compaction,
    int? CompactAtTokens,
    int? KeepRecentMessages,
    int? MaxNoteCharacters = null,
    int? MaxNotesCharacters = null,
    int? CompactAtPercent = null);

/// <summary>
/// What a bot's sandbox may reach, how long it keeps running after its last use, whether it has a screen, and which
/// model reads that screen for the bot (null: the bot's own model). <see cref="Size"/> is <c>small</c>, <c>standard</c>,
/// <c>large</c> or <c>custom</c>; null is the image's own size. <see cref="Cpu"/> and <see cref="MemoryMb"/> are read only
/// for <c>custom</c>. A new size applies when the sandbox is next made.
/// </summary>
public sealed record SandboxSettingsBody(
    string Network,
    IReadOnlyList<string> AllowedHosts,
    int? IdleTimeoutMinutes,
    bool Desktop = false,
    ScreenReaderBody? ScreenReader = null,
    string? Size = null,
    int? Cpu = null,
    int? MemoryMb = null);

/// <summary>A model of the space, by connection and name, that reads the sandbox's screen for the bot.</summary>
public sealed record ScreenReaderBody(Guid ModelConnectionId, string Model);

/// <summary>How many bots this bot may build, and how deep beneath itself. A null leaves the space's cap.</summary>
public sealed record BuildLimitsBody(int? MaxChildren, int? MaxDepthBelow);

/// <summary>
/// What one piece of the bot's work may use before it is stopped: model calls, tokens read and written together, and
/// times it hands work to a bot beneath it, and rule checks by a decision model. A null leaves the space's limit.
/// </summary>
public sealed record RunLimitsBody(
    int? MaxSteps,
    int? MaxTokens,
    int? MaxDelegations,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] int? MaxJudgedChecks = null);

/// <summary>
/// The limits of the bot's space on one piece of work, so the editor says what leaving a limit empty means and the
/// most a bot's own limit may be. A bot's limit only lowers these. A null model-call limit means the space sets none;
/// <see cref="NoLimit"/> is used for the other limits that need a numeric sentinel.
/// </summary>
public sealed record BotRunLimitOptions(int? MaxSteps, int MaxTokens, int MaxDelegations)
{
    /// <summary>A limit the space does not set: the largest number, since every limit narrows by taking the lower.</summary>
    public const int NoLimit = int.MaxValue;
}

/// <summary>
/// What a sandbox on this server may be, so the editor offers only that: whether the server has a sandbox provider at
/// all, whether a sandbox may reach the open internet (deployment rule AllowOpenSandboxNetwork, and a provider that can
/// enforce it), the most idle minutes before it pauses (MaxSandboxIdleMinutes), and whether a sandbox may have a
/// screen (AllowDesktopSandboxes, and a provider that has one). <see cref="Networks"/> holds the network settings that
/// may be chosen, of <c>off</c>, <c>allowlist</c> and <c>open</c> in that order, already narrowed by the rule and the
/// provider; null from an older server. <see cref="PauseKeepsProcesses"/> is whether programs running in a sandbox
/// are still running after a pause; when false only its files are kept. <see cref="Sizes"/> holds the named sizes the
/// server offers, already narrowed by the provider and by <see cref="MaxCpu"/> and <see cref="MaxMemoryMb"/> (null for
/// no limit); empty when the provider can set neither cores nor memory, and null from an older server.
/// <see cref="CustomSize"/> is whether a custom size can be typed. Never which provider, and never its key.
/// </summary>
public sealed record BotSandboxOptions(
    bool Available,
    bool OpenNetwork,
    int MaxIdleMinutes,
    bool Desktop,
    IReadOnlyList<string>? Networks = null,
    bool PauseKeepsProcesses = true,
    IReadOnlyList<SandboxSizeOption>? Sizes = null,
    int? MaxCpu = null,
    int? MaxMemoryMb = null,
    bool CustomSize = false);

/// <summary>
/// One sandbox size a person may choose. <see cref="MemoryMb"/> is null where the provider cannot set memory, and the
/// <see cref="Label"/> then names the cores only: "Small (1 core)".
/// </summary>
public sealed record SandboxSizeOption(string Name, string Label, int Cpu, int? MemoryMb);
