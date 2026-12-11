namespace Drover.Data.Repositories;

/// <summary>
/// A person whose held outreach has come due, as <c>sys.claim_due_outreach</c> returns it: ids only, never a setting
/// and never what was held.
/// </summary>
public sealed record DueOutreach(Guid SpaceId, Guid BotId, Guid AudienceUserId);


/// <summary>What the person said about the outreach they got, by kind, for the next pass to be told.</summary>
public sealed record OutreachFeedbackCount(OutreachKind Kind, int Useful, int LessOfThis);


/// <summary>What a person has been told on their own, and what is still held for them, inside the caller's tenant scope.</summary>
public sealed class OutreachRepository(DroverDbContext db)
{
    #region Public Methods

    /// <summary>
    /// Claims the people, in every space, whose held outreach was due at <paramref name="now"/>, and moves the time to
    /// <paramref name="claimUntil"/> in the same statement. This crosses spaces, so it goes through
    /// <c>sys.claim_due_outreach</c>, which returns ids only: the caller then reads the rows in each person's own scope.
    /// </summary>
    public Task<List<DueOutreach>> ClaimDue(
        DateTimeOffset now,
        DateTimeOffset claimUntil,
        int limit,
        CancellationToken cancellationToken) =>
        db.Database
            .SqlQuery<DueOutreach>(
                $"""
                SELECT space_id, bot_id, audience_user_id
                FROM sys.claim_due_outreach({now}, {claimUntil}, {limit})
                """)
            .ToListAsync(cancellationToken);

    public void Add(OutreachItem item) => db.Outreach.Add(item);

    public Task<OutreachItem?> Find(Guid id, CancellationToken cancellationToken) =>
        db.Outreach.SingleOrDefaultAsync(item => item.Id == id, cancellationToken);

    public Task<OutreachItem?> FindForMessage(Guid messageId, CancellationToken cancellationToken) =>
        db.Outreach.SingleOrDefaultAsync(item => item.MessageId == messageId, cancellationToken);

    /// <summary>The outreach behind each message of a list, by message id.</summary>
    public async Task<Dictionary<Guid, OutreachItem>> ListForMessages(IReadOnlyCollection<Guid> messageIds, CancellationToken cancellationToken)
    {
        var ids = messageIds.ToArray();
        return await db.Outreach.AsNoTracking()
            .Where(item => item.MessageId != null && ids.Contains(item.MessageId.Value))
            .ToDictionaryAsync(item => item.MessageId!.Value, cancellationToken);
    }

    /// <summary>
    /// What the person still has waiting for a bot, tracked so it can be settled: outreach held for its time, and posted
    /// outreach whose push is owed. Oldest first.
    /// </summary>
    public Task<List<OutreachItem>> ListOpen(Guid botId, Guid audienceUserId, CancellationToken cancellationToken) =>
        db.Outreach
            .Where(item => item.BotId == botId
                && item.AudienceUserId == audienceUserId
                && (item.State == OutreachState.Held || item.State == OutreachState.Sent && item.PushAt != null))
            .OrderBy(item => item.CreatedAt)
            .ToListAsync(cancellationToken);

    /// <summary>The outreach the bot posted for the person since a moment, of one kind: what it did while they were away.</summary>
    public Task<List<OutreachItem>> ListSentSince(
        Guid botId,
        Guid audienceUserId,
        OutreachKind kind,
        DateTimeOffset since,
        CancellationToken cancellationToken) =>
        db.Outreach.AsNoTracking()
            .Where(item => item.BotId == botId
                && item.AudienceUserId == audienceUserId
                && item.Kind == kind
                && item.State != OutreachState.Held
                && item.CreatedAt >= since)
            .OrderBy(item => item.CreatedAt)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Whether the same thing was already said, or is held to be, or was put down, since <paramref name="since"/>. A
    /// dismissed item blocks for good: the loop it was about is not raised again until its words change.
    /// </summary>
    public Task<bool> HasSaid(Guid botId, Guid audienceUserId, string fingerprint, DateTimeOffset since, CancellationToken cancellationToken) =>
        db.Outreach.AsNoTracking().AnyAsync(
            item => item.BotId == botId
                && item.AudienceUserId == audienceUserId
                && item.Fingerprint == fingerprint
                && (item.State == OutreachState.Dismissed || item.CreatedAt >= since),
            cancellationToken);

    public Task<List<LoopReference>> RecentLoopReferences(
        Guid botId,
        Guid userId,
        DateTimeOffset since,
        CancellationToken cancellationToken) =>
        db.Outreach.AsNoTracking()
            .Where(item => item.BotId == botId && item.AudienceUserId == userId
                && item.Kind == OutreachKind.OpenLoop && item.Ref != null && item.SentAt >= since)
            .Select(item => new LoopReference(item.Ref!, item.SentAt!.Value))
            .ToListAsync(cancellationToken);

    /// <summary>How the person answered each kind of outreach they got from the bot.</summary>
    public async Task<IReadOnlyList<OutreachFeedbackCount>> CountFeedback(Guid botId, Guid audienceUserId, CancellationToken cancellationToken)
    {
        var rows = await db.Outreach.AsNoTracking()
            .Where(item => item.BotId == botId && item.AudienceUserId == audienceUserId && item.Feedback != null)
            .GroupBy(item => new { item.Kind, item.Feedback })
            .Select(group => new { group.Key.Kind, group.Key.Feedback, Count = group.Count() })
            .ToListAsync(cancellationToken);
        return
        [
            .. rows.GroupBy(row => row.Kind).Select(group => new OutreachFeedbackCount(
                group.Key,
                group.Where(row => row.Feedback == OutreachFeedback.Useful).Sum(row => row.Count),
                group.Where(row => row.Feedback == OutreachFeedback.LessOfThis).Sum(row => row.Count))),
        ];
    }

    #endregion
}


public sealed record LoopReference(string Reference, DateTimeOffset SentAt);
