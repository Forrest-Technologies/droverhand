namespace Drover.Domain.Voice;

/// <summary>How a live call starts: which model and voice, what the bot is told, and what was said before.</summary>
public sealed record RealtimeVoiceOptions(string Model, string Voice, string Instructions)
{
    #region Properties

    /// <summary>A live session opening line spoken before listening, with no backend delegation.</summary>
    public string? OpeningLine { get; init; }

    /// <summary>Hold <see cref="OpeningLine"/> until the participant has answered and the caller starts it.</summary>
    public bool DeferOpeningLine { get; init; }

    /// <summary>A fixed voice sample to speak when this session opens.</summary>
    public string? SampleText { get; init; }

    /// <summary>The earlier conversation, oldest first, so the call carries on from it.</summary>
    public IReadOnlyList<RealtimeTurn> History { get; init; } = [];

    /// <summary>The model that writes down what the person says, for the transcript. Null uses the provider's default.</summary>
    public string? TranscriptionModel { get; init; }

    /// <summary>Tools offered to a direct live call (for example, showing an inline card in the conversation).</summary>
    public IReadOnlyList<RealtimeVoiceTool> Tools { get; init; } = [];

    #endregion
}


/// <summary>One earlier message given to a live call as context.</summary>
public sealed record RealtimeTurn(bool FromBot, string Text);


/// <summary>One tool a direct live call may invoke.</summary>
public sealed record RealtimeVoiceTool(string Name, string Description, JsonElement InputSchema);
