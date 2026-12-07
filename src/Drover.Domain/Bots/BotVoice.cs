namespace Drover.Domain.Bots;

/// <summary>
/// The voice a bot speaks in, where it differs from its space's. A slot left null follows the space's voice
/// settings. Listening is not here: what writes down a person's words is the space's, whichever bot they talk to.
/// </summary>
public sealed record BotVoice
{
    #region Properties

    /// <summary>The model and voice that read this bot's replies aloud.</summary>
    public VoiceChoice? Speak { get; init; }

    /// <summary>The model and voice that hold a live call with this bot.</summary>
    public VoiceChoice? Live { get; init; }

    #endregion
}
