namespace Drover.Contracts.Bots;

/// <summary>
/// The editable definition of a bot. A part that is left out keeps its stored value.
/// <paramref name="HandleFollowsName"/> says the handle sent is the one the name makes, not one a person chose. True
/// says the handle was not chosen, and when the name changes and another bot holds that handle, the server adds
/// a number as it does for a new bot instead of refusing. False records that a person chose it: it never follows a
/// rename and is never renumbered, and a taken one is refused. Left out, a handle that changed is a choice and one that
/// did not keeps what is stored. A choice, once recorded, is never undone by an update.
/// <paramref name="Voice"/> with both slots null returns the bot to its space's voice.
/// <paramref name="IgnoresSpaceInstructions"/> true keeps the space's instructions out of this bot's runs; the person's
/// style still applies.
/// <paramref name="ApprovalLevel"/> sets the bot's own approval level (<c>writes</c>, <c>purchases</c> or <c>never</c>), or
/// <c>space</c> to follow the space's level; left out, the stored level is kept.
/// </summary>
public sealed record UpdateBotRequest(
    string? Name,
    string? Handle,
    BotAvatarBody? Avatar,
    string? DescriptionForBots,
    string? Instructions,
    Guid? ModelConnectionId,
    string? Model,
    ModelSettingsBody? ModelSettings,
    MemorySettingsBody? MemorySettings,
    string? SandboxPolicy,
    SandboxSettingsBody? SandboxSettings,
    IReadOnlyList<Guid>? SandboxSharedWith,
    BuildLimitsBody? BuildLimits,
    RunLimitsBody? RunLimits = null,
    bool? HandleFollowsName = null,
    bool? AcceptsBotRequests = null,
    bool? SuggestRules = null,
    bool? InitiativeAllowed = null,
    BotVoiceBody? Voice = null,
    bool? IgnoresSpaceInstructions = null,
    string? ApprovalLevel = null)
{
    /// <summary>Null leaves the saved face alone. An empty string clears it.</summary>
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? SimliFaceId { get; init; }

    public string? TalkingAvatarId { get; init; }
}
