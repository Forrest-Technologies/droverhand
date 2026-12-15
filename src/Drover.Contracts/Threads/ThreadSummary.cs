namespace Drover.Contracts.Threads;

/// <summary>
/// A conversation with one bot. <see cref="ActiveRunId"/> is the run still working on it, if any: a client opens
/// that run's event stream to follow it, and sending another message waits until it ends. <see cref="IsMain"/> marks
/// the caller's one main conversation with the bot; other chats can be standalone or filed in a project. <see cref="Attention"/>
/// is what the thread has for the caller. <see cref="ContextFromPosition"/> is set while the conversation's context is
/// cleared: no model is given a message at or before that position, and the messages themselves stay.
/// </summary>
public sealed record ThreadSummary(
    Guid Id,
    Guid BotId,
    string? Title,
    bool IsShared,
    DateTimeOffset LastActivityAt,
    Guid? ActiveRunId,
    bool IsMain = false,
    ThreadAttention? Attention = null,
    Guid? ProjectId = null,
    int? ContextFromPosition = null)
{
    public ThreadRunTiming? LastRunTiming { get; init; }
}

/// <summary>The most recent finished root run on a conversation the caller can read.</summary>
public sealed record ThreadRunTiming(Guid RunId, string Status, DateTimeOffset? StartedAt, DateTimeOffset FinishedAt);

/// <summary>The stable position immediately after one page of a bot's side chats.</summary>
public sealed record SideChatCursor(DateTimeOffset LastActivityAt, Guid Id);

/// <summary>One newest-first page of a bot's side chats, and where to ask for the older page.</summary>
public sealed record SideChatPage(IReadOnlyList<ThreadSummary> Chats, SideChatCursor? Older);
