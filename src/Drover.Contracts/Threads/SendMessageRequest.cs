namespace Drover.Contracts.Threads;

/// <summary>
/// A message for the thread's bot. <see cref="WhenBusy"/> says what happens if the bot is still working on an
/// earlier one: <c>steer</c> (the default) hands it to that run at its next step, <c>queue</c> holds it until the
/// run has ended. Either way the message is stored at once and never refused for arriving early.
/// <see cref="FileIds"/> are files the sender uploaded to this thread and has not sent yet, in the order they go
/// with the message; a message with files may have no text. <see cref="Answer"/> answers a card, and the server
/// writes its words from the stored card. <see cref="References"/> are the bots and conversations the sender chose
/// as chips; each names its span in <see cref="Text"/>, and the server resolves the id, checks access, and stores the
/// structured part. <see cref="Quote"/> names an earlier message whose author and preview the server snapshots.
/// </summary>
public sealed record SendMessageRequest(
    string? Text,
    string? WhenBusy = null,
    IReadOnlyList<Guid>? FileIds = null,
    CardAnswer? Answer = null,
    IReadOnlyList<MessageReferenceRequest>? References = null,
    QuoteRequest? Quote = null);

/// <summary>The source of a reply, resolved by the server in the same conversation.</summary>
public sealed record QuoteRequest(Guid ThreadId, Guid MessageId);

/// <summary>
/// A bot or conversation a person chose in the composer. <see cref="Start"/> and <see cref="Length"/> locate the chip
/// in the text; the server checks the span, resolves <see cref="Id"/> in the sender's space, and never trusts a name
/// or excerpt from the client.
/// </summary>
public sealed record MessageReferenceRequest(string Kind, Guid Id, int Start, int Length);

/// <summary>The values of <see cref="MessageReferenceRequest.Kind"/>.</summary>
public static class MessageReferenceKinds
{
    #region Kinds

    public const string Bot = "bot";

    public const string Conversation = "conversation";

    #endregion
}

/// <summary>The values of <see cref="SendMessageRequest.WhenBusy"/>.</summary>
public static class BusyModes
{
    #region Modes

    public const string Steer = "steer";

    public const string Queue = "queue";

    #endregion
}

/// <summary>
/// The stored message and the run that answers it. For a message sent while the bot was working, that is the run
/// already under way: the message is pending (it has no position yet) and the run's events say when it is delivered.
/// </summary>
public sealed record SendMessageResponse(MessageResponse Message, RunSummary Run);

/// <summary>
/// A new version of a person's message: <see cref="Text"/> replaces its words, and any files sent with it go with it.
/// The message and everything after it are kept as the earlier version, and a new run answers the edit.
/// </summary>
public sealed record EditMessageRequest(string? Text);

/// <summary>
/// Rewrites the words of a reply in place, with no new version and no new run. <see cref="Was"/> is the text the
/// caller saw; when it is no longer the text, nothing changes (409), so two screens cannot overwrite each other.
/// </summary>
public sealed record ChangeMessageRequest(string? Text, string? Was = null);

/// <summary>
/// The messages a deletion took out of the conversation, and until when it can be undone. <see cref="UndoUntil"/> is
/// null when it cannot: an unsent message that was still pending.
/// </summary>
public sealed record DeletedMessagesResponse(IReadOnlyList<Guid> Ids, DateTimeOffset? UndoUntil);
