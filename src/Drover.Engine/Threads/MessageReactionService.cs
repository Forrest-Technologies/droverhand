namespace Drover.Engine.Threads;

/// <summary>What adding, removing, or reading a message's reactions came to.</summary>
public enum ReactionOutcome
{
    Done,
    NotFound,
    Refused,
}

/// <summary>The message's reactions now, or why the request was refused.</summary>
public sealed record ReactionChange(ReactionOutcome Outcome, IReadOnlyList<ReactionSummary> Reactions);

/// <summary>
/// The reactions on one message. A reaction reaches exactly the people the message reaches, and a change is told to
/// them after it is committed, as ids only. Sets the reactor to the caller, removes the opposite of good or bad in the
/// same transaction, and removes only the caller's own row. Opens its own tenant scope, so the endpoints that change a
/// reaction sit outside the scope filter.
/// </summary>
public sealed class MessageReactionService(
    MessageReactionRepository reactions,
    MessageRepository messages,
    ThreadService threads,
    UserSignalHub signals,
    TenantScope scope,
    TimeProvider time)
{
    #region Public Methods

    /// <summary>Adds the caller's reaction. Asking again with the same key changes nothing.</summary>
    public async Task<ReactionChange> Add(Guid threadId, Guid messageId, string key, Guid userId, CancellationToken cancellationToken)
    {
        var change = new ReactionChange(ReactionOutcome.NotFound, []);
        IReadOnlyList<Guid> readers = [];
        var spaceId = Guid.Empty;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var message = await messages.FindMessage(messageId, cancellationToken);

            if (message is null || message.ThreadId != threadId)
            {
                return new(ReactionOutcome.NotFound, []);
            }

            if (!TakesReactions(message))
            {
                return new(ReactionOutcome.Refused, []);
            }

            if (ReactionKey.Opposite(key) is { } opposite)
            {
                await reactions.Remove(messageId, userId, opposite, cancellationToken);
            }

            await reactions.AddOnce(
                new MessageReaction
                {
                    SpaceId = message.SpaceId,
                    AudienceUserId = message.AudienceUserId,
                    ThreadId = threadId,
                    MessageId = messageId,
                    ReactorUserId = userId,
                    Key = key,
                    CreatedAt = time.GetUtcNow(),
                },
                cancellationToken);

            var found = await reactions.ListForMessage(messageId, cancellationToken);
            change = new(ReactionOutcome.Done, Summarize(found, userId));
            readers = await threads.Readers(threadId, cancellationToken);
            spaceId = message.SpaceId;
            await work.Commit(cancellationToken);
        }

        Publish(spaceId, threadId, messageId, readers);
        return change;
    }

    /// <summary>Removes the caller's reaction. Asking again when it is gone changes nothing.</summary>
    public async Task<ReactionChange> Remove(Guid threadId, Guid messageId, string key, Guid userId, CancellationToken cancellationToken)
    {
        var change = new ReactionChange(ReactionOutcome.NotFound, []);
        IReadOnlyList<Guid> readers = [];
        var spaceId = Guid.Empty;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var message = await messages.FindMessage(messageId, cancellationToken);

            if (message is null || message.ThreadId != threadId)
            {
                return new(ReactionOutcome.NotFound, []);
            }

            if (!TakesReactions(message))
            {
                return new(ReactionOutcome.Refused, []);
            }

            await reactions.Remove(messageId, userId, key, cancellationToken);
            var found = await reactions.ListForMessage(messageId, cancellationToken);
            change = new(ReactionOutcome.Done, Summarize(found, userId));
            readers = await threads.Readers(threadId, cancellationToken);
            spaceId = message.SpaceId;
            await work.Commit(cancellationToken);
        }

        Publish(spaceId, threadId, messageId, readers);
        return change;
    }

    /// <summary>The message's reactions, or null when the caller cannot see it.</summary>
    public async Task<IReadOnlyList<ReactionSummary>?> List(Guid threadId, Guid messageId, Guid userId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var message = await messages.FindMessage(messageId, cancellationToken);

        if (message is null || message.ThreadId != threadId)
        {
            return null;
        }

        return Summarize(await reactions.ListForMessage(messageId, cancellationToken), userId);
    }

    /// <summary>How each key stands on one message, in reaction key order, for the person reading it.</summary>
    public static IReadOnlyList<ReactionSummary> Summarize(IReadOnlyList<MessageReaction> found, Guid readerId) =>
    [
        .. ReactionKey.All
            .Select(key => (Key: key, Rows: found.Where(reaction => reaction.Key == key).ToList()))
            .Where(group => group.Rows.Count > 0)
            .Select(group => new ReactionSummary(group.Key, group.Rows.Count, group.Rows.Any(reaction => reaction.ReactorUserId == readerId))),
    ];

    /// <summary>How each key stands on each message, by message id, in reaction key order.</summary>
    public static IReadOnlyDictionary<Guid, IReadOnlyList<ReactionSummary>> SummarizeByMessage(
        IReadOnlyList<MessageReaction> found,
        Guid readerId) =>
        found
            .GroupBy(reaction => reaction.MessageId)
            .ToDictionary(group => group.Key, group => Summarize([.. group], readerId));

    #endregion

    #region Private Methods

    private static bool TakesReactions(Message message) =>
        message is { Position: not null, ShelvedAt: null, DeletedAt: null, Withheld: false };

    private void Publish(Guid spaceId, Guid threadId, Guid messageId, IReadOnlyList<Guid> readers)
    {
        var signal = new UserSignal(UserSignalKinds.MessageChanged, threadId, null, messageId);

        foreach (var reader in readers)
        {
            signals.Publish(spaceId, reader, signal);
        }
    }

    #endregion
}
