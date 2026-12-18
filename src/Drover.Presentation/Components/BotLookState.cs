namespace Drover.Ui.Components;

/// <summary>Names and state colors shared by a bot's character, picture and animation.</summary>
public static class BotLookState
{
    #region Constants

    /// <summary>How long after the last word of a conversation its bot sits before its head shows Idle.</summary>
    public static readonly TimeSpan IdleAfter = TimeSpan.FromMinutes(10);

    #endregion

    #region Public Methods

    /// <summary>
    /// The head of one message: Waiting while a call of its waits for a person's answer or for them to take over the
    /// screen, a tool while one runs, then what the message is doing. A message that is done is at Rest.
    /// </summary>
    public static AvatarState Of(ChatMessage message) =>
        message.Tools.Any(tool => tool.Phase is ToolPhase.WaitingForYou || tool.Takeover is { Waits: true }) ? AvatarState.Waiting
        : message.Tools.Any(tool => tool.IsLive) ? AvatarState.Tool
        : message switch
        {
            { Thinking: true } => AvatarState.Thinking,
            { Streaming: true } => AvatarState.Writing,
            _ => AvatarState.Rest,
        };

    /// <summary>The head of one lane of a run's timeline, from the events that are live or waiting in the lane.</summary>
    public static AvatarState Of(IReadOnlyCollection<TimelineEvent> lane) => lane switch
    {
        _ when lane.Any(item => item.State is TimelineState.Waiting) => AvatarState.Waiting,
        _ when lane.Any(item => item is { State: TimelineState.Live, Kind: TimelineKind.Tool }) => AvatarState.Tool,
        _ when lane.Any(item => item is { State: TimelineState.Live, Kind: TimelineKind.Step, Writing: true }) => AvatarState.Writing,
        _ when lane.Any(item => item is { State: TimelineState.Live, Kind: TimelineKind.Step }) => AvatarState.Thinking,
        _ => AvatarState.Rest,
    };

    /// <summary>The head of a bot in a list of bots: Waiting when it waits for the person, thinking while it works.</summary>
    public static AvatarState Of(bool working, Attention attention) =>
        attention is Attention.WaitingForYou ? AvatarState.Waiting
        : working ? AvatarState.Thinking
        : AvatarState.Rest;

    /// <summary>
    /// How long until a bot at rest shows Idle, from the last word of its conversation: zero once
    /// <see cref="IdleAfter"/> has passed. A conversation with no word yet never idles, so this is null.
    /// </summary>
    public static TimeSpan? UntilIdle(DateTimeOffset? lastWord, DateTimeOffset now) =>
        lastWord is { } last ? TimeSpan.FromTicks(Math.Max(0, (last + IdleAfter - now).Ticks)) : null;

    public static string PictureName(string botName, AvatarState state) =>
        $"{botName}'s picture{StateWords(state)}";

    public static bool CanShowPicture(string? address, string? failedAddress) =>
        address is not null && address != failedAddress;

    public static bool CanShowSheet(string? address, string? failedAddress) =>
        address is not null && address != failedAddress;

    public static string SheetName(string botName, AvatarState state) =>
        $"{botName}'s animated look{StateWords(state)}";

    public static string FramesName(int count) => count == 1 ? "1 frame" : $"{count} frames";

    public static string CharacterName(string botName, AvatarState state) =>
        $"{botName}{StateWords(state)}";

    public static string? RingToken(AvatarState state) => state switch
    {
        AvatarState.Thinking or AvatarState.Writing or AvatarState.Talking => "DvIon",
        AvatarState.Tool => "DvEmber",
        AvatarState.Waiting => "DvWarn",
        AvatarState.Failed => "DvDanger",
        _ => null,
    };

    #endregion

    #region Private Methods

    private static string StateWords(AvatarState state) => state switch
    {
        AvatarState.Thinking => ", thinking",
        AvatarState.Writing => ", writing",
        AvatarState.Tool => ", running a tool",
        AvatarState.Waiting => ", waiting",
        AvatarState.Idle => ", idle",
        AvatarState.Failed => ", failed",
        AvatarState.Listening => ", listening",
        AvatarState.Talking => ", talking",
        AvatarState.Yes => ", nodding",
        AvatarState.No => ", shaking its head",
        AvatarState.Excited => ", excited",
        AvatarState.Curious => ", curious",
        AvatarState.Sorry => ", sorry",
        _ => string.Empty,
    };

    #endregion
}
