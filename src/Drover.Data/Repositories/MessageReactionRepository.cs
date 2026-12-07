namespace Drover.Data.Repositories;

/// <summary>Stores and reads reactions on messages. Runs inside the caller's tenant scope.</summary>
public sealed class MessageReactionRepository(DroverDbContext db)
{
    #region Public Methods

    /// <summary>The reactions on one message, by every reactor.</summary>
    public Task<List<MessageReaction>> ListForMessage(Guid messageId, CancellationToken cancellationToken) =>
        db.MessageReactions
            .AsNoTracking()
            .Where(reaction => reaction.MessageId == messageId)
            .ToListAsync(cancellationToken);

    /// <summary>The reactions on any of these messages, by every reactor, in one read.</summary>
    public Task<List<MessageReaction>> ListForMessages(IReadOnlyCollection<Guid> messageIds, CancellationToken cancellationToken)
    {
        if (messageIds.Count == 0)
        {
            List<MessageReaction> none = [];
            return Task.FromResult(none);
        }

        var ids = messageIds.ToArray();
        return db.MessageReactions
            .AsNoTracking()
            .Where(reaction => ids.Contains(reaction.MessageId))
            .ToListAsync(cancellationToken);
    }

    /// <summary>
    /// Adds the reaction unless the same person already reacted to that message with that key. The unique key in the
    /// database is what makes two requests in flight land as one row.
    /// </summary>
    public Task AddOnce(MessageReaction reaction, CancellationToken cancellationToken) =>
        db.Database.ExecuteSqlAsync(
            $"""
            INSERT INTO message_reactions (id, space_id, audience_user_id, thread_id, message_id, reactor_user_id, key, created_at)
            VALUES ({reaction.Id}, {reaction.SpaceId}, {reaction.AudienceUserId}, {reaction.ThreadId}, {reaction.MessageId}, {reaction.ReactorUserId}, {reaction.Key}, {reaction.CreatedAt})
            ON CONFLICT DO NOTHING
            """,
            cancellationToken);

    /// <summary>Removes the person's own reaction with that key, if it is there.</summary>
    public Task Remove(Guid messageId, Guid userId, string key, CancellationToken cancellationToken) =>
        db.MessageReactions
            .Where(reaction => reaction.MessageId == messageId && reaction.ReactorUserId == userId && reaction.Key == key)
            .ExecuteDeleteAsync(cancellationToken);

    #endregion
}
