namespace Drover.Engine.Runs;

public enum MessageChangeOutcome
{
    Done,
    NotFound,
    Forbidden,
    Busy,
    Invalid,
    ReadOnly,
    Changed,
    Expired,
}

/// <summary>
/// What deleting, putting back, or rewriting messages came to. <see cref="Ids"/> are the messages that were taken out
/// or put back; <see cref="UndoUntil"/> is when a deletion can no longer be undone, null when it cannot be undone at
/// all; <see cref="Message"/> is the message that was rewritten.
/// </summary>
public sealed record MessageChange(
    MessageChangeOutcome Outcome,
    IReadOnlyList<Guid>? Ids = null,
    DateTimeOffset? UndoUntil = null,
    Message? Message = null,
    string? Detail = null);

/// <summary>
/// Deleting, putting back, and rewriting messages. A person owns what they wrote and what a bot wrote for them, so
/// they may delete either, and rewrite a bot's words, while nothing works on the thread. A deleted message is kept
/// out of the conversation, the model's history, search, and exports, and may be put back for a short while.
/// </summary>
public sealed partial class RunService
{
    #region Private Fields

    /// <summary>How long a deletion can be undone.</summary>
    public static readonly TimeSpan UndoWindow = TimeSpan.FromMinutes(10);

    private const string SentMessageIsFixed = "A message that was sent cannot be changed in place. Edit it and send it again, or write a new one.";

    private const string NothingToRewrite = "This reply has no text to change.";

    #endregion

    #region Public Methods

    /// <summary>
    /// Deletes a message: the person's own, or a reply written for them (with every message of the run that wrote it,
    /// so no tool call is left without its result). A message that has other versions makes the newest of them the
    /// one shown. Any other is taken out and the messages after it move up, so the positions stay without a gap.
    /// A delivered message is deleted only while nothing works on the thread. A pending message may be deleted any
    /// time: that unsends it, and it cannot be put back.
    /// </summary>
    public async Task<MessageChange> DeleteMessage(Guid threadId, Guid messageId, Guid userId, CancellationToken cancellationToken)
    {
        MessageChange change;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);
            var message = thread is null ? null : await messages.FindMessage(messageId, cancellationToken);

            if (thread is null || message is not { DeletedAt: null } || message.ThreadId != thread.Id || message.Role is MessageRole.System)
            {
                return new MessageChange(MessageChangeOutcome.NotFound);
            }

            if (IsHandoff(thread))
            {
                return new MessageChange(MessageChangeOutcome.ReadOnly);
            }

            if (await FindOwnershipProblem(message, userId, cancellationToken) is { } problem)
            {
                return problem;
            }

            var now = Moment();

            if (message.Position is null)
            {
                if (!await messages.DeletePending(message.Id, now, cancellationToken))
                {
                    return new MessageChange(MessageChangeOutcome.Busy, Detail: "A run took this message already. Wait for it to finish, then delete it.");
                }

                thread.LastActivityAt = now;
                change = new MessageChange(MessageChangeOutcome.Done, [message.Id]);
            }
            else
            {
                if (message.ShelvedAt is not null)
                {
                    return new MessageChange(MessageChangeOutcome.NotFound);
                }

                if (await runs.FindActiveRun(thread.Id, cancellationToken) is not null)
                {
                    return new MessageChange(MessageChangeOutcome.Busy);
                }

                var taken = await FindMessagesOfOne(thread, message, cancellationToken);
                var first = taken[0];
                var position = first.Position!.Value;
                var others = (await messages.ListVersions(thread.Id, cancellationToken)).GetValueOrDefault(first.Id)?.Where(id => id != first.Id).ToList();

                if (others is { Count: > 0 })
                {
                    await messages.Shelve(thread.Id, position, now, cancellationToken);
                    await messages.MarkDeleted(thread.Id, [.. taken.Select(taken => taken.Id)], now, cancellationToken);
                    await messages.Restore(thread.Id, others[^1], cancellationToken);
                }
                else
                {
                    await messages.Splice(thread.Id, [.. taken.Select(taken => taken.Id)], now, cancellationToken);
                    ShiftContext(thread, position, -taken.Count(taken => taken.Position <= thread.ContextFromPosition));
                }

                await ForgetDerivedState(thread, position, cancellationToken);
                thread.LastActivityAt = now;
                change = new MessageChange(MessageChangeOutcome.Done, [.. taken.Select(taken => taken.Id)], now + UndoWindow);
            }

            await work.Commit(cancellationToken);
        }

        TellThreadChanged(threadId, userId);
        logger.LogInformation("Message {MessageId} in thread {ThreadId} was deleted", messageId, threadId);
        return change;
    }

    /// <summary>
    /// Puts back what a deletion took out, for the person who may delete it, within <see cref="UndoWindow"/> and only
    /// while the thread is as the deletion left it: nothing new was said and nothing works on it.
    /// </summary>
    public async Task<MessageChange> RestoreMessage(Guid threadId, Guid messageId, Guid userId, CancellationToken cancellationToken)
    {
        MessageChange change;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);
            var message = thread is null ? null : await messages.FindMessage(messageId, cancellationToken);

            if (thread is null || message is not { DeletedAt: { } deletedAt, Position: not null } || message.ThreadId != thread.Id)
            {
                return new MessageChange(MessageChangeOutcome.NotFound);
            }

            if (IsHandoff(thread))
            {
                return new MessageChange(MessageChangeOutcome.ReadOnly);
            }

            if (await FindOwnershipProblem(message, userId, cancellationToken) is { } problem)
            {
                return problem;
            }

            if (deletedAt + UndoWindow < time.GetUtcNow())
            {
                return new MessageChange(MessageChangeOutcome.Expired, Detail: "It was deleted too long ago to put back.");
            }

            if (thread.LastActivityAt != deletedAt || await runs.FindActiveRun(thread.Id, cancellationToken) is not null)
            {
                return new MessageChange(MessageChangeOutcome.Changed, Detail: "The conversation moved on after the delete, so it cannot be put back.");
            }

            var position = message.Position!.Value;
            var shown = (await messages.ListMessages(thread.Id, cancellationToken)).FirstOrDefault(shown => shown.Position == position);
            var deleted = await messages.ListDeletedTogether(thread.Id, deletedAt, cancellationToken);

            if (shown is not null && shown.ParentId == deleted[0].ParentId)
            {
                await messages.Shelve(thread.Id, position, Moment(), cancellationToken);
                await messages.ClearDeleted(thread.Id, deletedAt, cancellationToken);
                await messages.Restore(thread.Id, deleted[0].Id, cancellationToken);
            }
            else
            {
                await messages.Unsplice(thread.Id, deletedAt, cancellationToken);
                ShiftContext(thread, position, deleted.Count);
            }

            await ForgetDerivedState(thread, position, cancellationToken);
            thread.LastActivityAt = Moment();
            change = new MessageChange(MessageChangeOutcome.Done, [.. deleted.Select(restored => restored.Id)]);
            await work.Commit(cancellationToken);
        }

        TellThreadChanged(threadId, userId);
        logger.LogInformation("Message {MessageId} in thread {ThreadId} was put back", messageId, threadId);
        return change;
    }

    /// <summary>
    /// Rewrites the words of a reply in place: the text of the last message the bot wrote in the run, with no new
    /// version and no new run. A person's own message that was sent cannot be rewritten this way, only one still
    /// pending, because a sent message is read again by every later run without the bot's rules looking at it a second
    /// time. When <paramref name="was"/> is given, the text must still be what it says, so two screens cannot
    /// overwrite each other.
    /// </summary>
    public async Task<MessageChange> ChangeText(Guid threadId, Guid messageId, string text, string? was, Guid userId, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(text) || text.Length > MaxMessageLength)
        {
            return new MessageChange(MessageChangeOutcome.Invalid, Detail: $"Write a message of up to {MaxMessageLength} characters.");
        }

        Message changed;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);
            var message = thread is null ? null : await messages.FindMessage(messageId, cancellationToken);

            if (thread is null || message is not { DeletedAt: null, ShelvedAt: null } || message.ThreadId != thread.Id || message.Role is MessageRole.System)
            {
                return new MessageChange(MessageChangeOutcome.NotFound);
            }

            if (IsHandoff(thread))
            {
                return new MessageChange(MessageChangeOutcome.ReadOnly);
            }

            if (await FindOwnershipProblem(message, userId, cancellationToken) is { } problem)
            {
                return problem;
            }

            if (message.Role is MessageRole.User && message.Position is not null)
            {
                return new MessageChange(MessageChangeOutcome.Invalid, Detail: SentMessageIsFixed);
            }

            if (message.Position is not null && await runs.FindActiveRun(thread.Id, cancellationToken) is not null)
            {
                return new MessageChange(MessageChangeOutcome.Busy);
            }

            var target = message.Role is MessageRole.User
                ? message
                : (await FindMessagesOfOne(thread, message, cancellationToken)).LastOrDefault(taken => taken.Role is MessageRole.Assistant && taken.Parts.Any(part => part is TextPart));

            if (target is null)
            {
                return new MessageChange(MessageChangeOutcome.Invalid, Detail: NothingToRewrite);
            }

            var tracked = await messages.GetMessageForUpdate(target.Id, cancellationToken);

            if (tracked is null)
            {
                return new MessageChange(MessageChangeOutcome.NotFound);
            }

            if (was is not null && string.Concat(tracked.Parts.OfType<TextPart>().Select(part => part.Text)) != was)
            {
                return new MessageChange(MessageChangeOutcome.Changed, Detail: "The text changed in the meantime.");
            }

            var now = Moment();
            tracked.Parts = Rewritten(tracked.Parts, text);
            tracked.EditedAt = now;
            thread.LastActivityAt = now;

            if (tracked.Position is { } position)
            {
                await ForgetDerivedState(thread, position, cancellationToken);
            }

            changed = tracked;
            await work.Commit(cancellationToken);
        }

        TellThreadChanged(threadId, userId);
        logger.LogInformation("Message {MessageId} in thread {ThreadId} was rewritten", changed.Id, threadId);
        return new MessageChange(MessageChangeOutcome.Done, [changed.Id], Message: changed);
    }

    #endregion

    #region Private Methods

    /// <summary>The person's own message is theirs to change, and a reply is the one the run acted for.</summary>
    private async Task<MessageChange?> FindOwnershipProblem(Message message, Guid userId, CancellationToken cancellationToken)
    {
        if (message.Role is MessageRole.User)
        {
            return message.AuthorUserId == userId ? null : new MessageChange(MessageChangeOutcome.Forbidden);
        }

        var principal = message.RunId is { } runId ? (await runs.FindRun(runId, cancellationToken))?.PrincipalUserId : HolderOfCopiedReply(message);
        return principal == userId ? null : new MessageChange(MessageChangeOutcome.Forbidden);
    }

    /// <summary>
    /// The person a reply that no run wrote belongs to: the one whose private conversation holds it, as a fork's copy
    /// of a reply does. Null for a reply a run wrote, a handoff note, and anything in a conversation shared with the
    /// space, where no one person holds it.
    /// </summary>
    public static Guid? HolderOfCopiedReply(Message message) =>
        message is { Role: MessageRole.Assistant, RunId: null }
        && message.AudienceUserId != Audience.Everyone
        && !message.Parts.Any(part => part is HandoffPart)
            ? message.AudienceUserId
            : null;

    /// <summary>The message, or for a reply every shown message of the run that wrote it, in order.</summary>
    private async Task<IReadOnlyList<Message>> FindMessagesOfOne(ChatThread thread, Message message, CancellationToken cancellationToken)
    {
        if (message.Role is MessageRole.User || message.RunId is not { } runId)
        {
            return [message];
        }

        var reply = await messages.ListRunReply(thread.Id, runId, cancellationToken);
        return reply.Any(found => found.Id == message.Id) ? reply : [message];
    }

    /// <summary>Reads a reply's visible source and snapshots it inside the locked thread transaction.</summary>
    private async Task<QuotePart?> ReadQuote(ChatThread thread, QuoteRequest quote, CancellationToken cancellationToken)
    {
        var source = quote.ThreadId == thread.Id
            ? await messages.FindMessage(quote.MessageId, cancellationToken)
            : null;
        return source is not null && ConversationQuotes.CanQuote(thread, source)
            ? await ConversationQuotes.Snapshot(thread, source, bots, accounts, cancellationToken)
            : null;
    }

    /// <summary>The text parts become one, where the first stood; every other part stays.</summary>
    private static List<MessagePart> Rewritten(IReadOnlyList<MessagePart> parts, string text)
    {
        List<MessagePart> rewritten = [];
        var written = false;

        foreach (var part in parts)
        {
            if (part is not TextPart)
            {
                rewritten.Add(part);
            }
            else if (!written)
            {
                rewritten.Add(new TextPart(text));
                written = true;
            }
        }

        if (!written)
        {
            rewritten.Insert(0, new TextPart(text));
        }

        return rewritten;
    }

    /// <summary>The time a change is stamped with: to the microsecond, so the database returns exactly what was written.</summary>
    private DateTimeOffset Moment()
    {
        var now = time.GetUtcNow();
        return new DateTimeOffset(now.Ticks - (now.Ticks % 10), TimeSpan.Zero);
    }

    private void TellThreadChanged(Guid threadId, Guid userId)
    {
        if (tenant.SpaceId is { } spaceId)
        {
            signals.Publish(spaceId, userId, new UserSignal(UserSignalKinds.ThreadChanged, threadId, null));
        }
    }

    #endregion
}
