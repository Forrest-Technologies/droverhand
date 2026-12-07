namespace Drover.Domain.Voice;

/// <summary>Something that happened on a live call, in Drover's own shape.</summary>
public abstract record RealtimeVoiceEvent;

/// <summary>A piece of the bot's spoken answer, as <see cref="RealtimeAudio"/> samples.</summary>
public sealed record RealtimeAudioOut(ReadOnlyMemory<byte> Samples) : RealtimeVoiceEvent;

/// <summary>The person started speaking. Audio still playing should stop: they are talking over the bot.</summary>
public sealed record RealtimePersonStartedSpeaking : RealtimeVoiceEvent;

/// <summary>The words of what the person just said.</summary>
public sealed record RealtimePersonSaid(string Text) : RealtimeVoiceEvent;

/// <summary>The next words of the answer being spoken.</summary>
public sealed record RealtimeBotSaying(string Text) : RealtimeVoiceEvent;

/// <summary>The whole answer, once the bot finished speaking it or was cut off.</summary>
public sealed record RealtimeBotSaid(string Text) : RealtimeVoiceEvent;

/// <summary>What one answer used, as the provider reported it.</summary>
public sealed record RealtimeTurnUsage(long InputTokens, long OutputTokens) : RealtimeVoiceEvent;

/// <summary>
/// The provider reported a failure. The message is one of Drover's own sentences, never the provider's text.
/// <see cref="Code"/> holds the sanitized provider error code when one was present, for server logs.
/// </summary>
public sealed record RealtimeFailed(ModelFailure Failure, string Message, string? Code = null) : RealtimeVoiceEvent;

/// <summary>
/// The model handed a piece of work over: it holds the conversation and something else is to answer what the person
/// just asked. It carries no words; what was asked is what the person said. The answer goes back through
/// <see cref="IRealtimeVoiceSession.Report"/> with the same id.
/// </summary>
public sealed record RealtimeWorkHandedOver(string WorkId) : RealtimeVoiceEvent;

/// <summary>
/// The model invoked a tool during a direct live call. The result goes back through
/// <see cref="IRealtimeVoiceSession.SendToolResult"/> with the same call id.
/// </summary>
public sealed record RealtimeToolRequested(string CallId, string Name, string Arguments) : RealtimeVoiceEvent;
