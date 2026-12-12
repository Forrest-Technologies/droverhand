namespace Drover.Data.Repositories;

/// <summary>Stores and reads the messages of a thread. Runs inside the caller's tenant scope.</summary>
public sealed class MessageRepository(DroverDbContext db)
{
    #region Public Methods

    public async Task<ChatThread?> GetThread(Guid threadId, CancellationToken cancellationToken) =>
        await db.Threads.AsNoTracking().SingleOrDefaultAsync(thread => thread.Id == threadId, cancellationToken);

    /// <summary>
    /// The conversation: every message that has a position and is in the version shown, in order. Pending messages
    /// are not part of it yet, and the messages of a version a person moved away from are not part of it now.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListMessages(Guid threadId, CancellationToken cancellationToken) =>
        await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Position != null && message.ShelvedAt == null)
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);

    /// <summary>Placed messages in the current version beyond a summary's reach.</summary>
    public async Task<IReadOnlyList<Message>> ListMessages(
        Guid threadId,
        int afterPosition,
        CancellationToken cancellationToken) =>
        await db.Messages.AsNoTracking()
            .Where(message => message.ThreadId == threadId
                && message.Position > afterPosition
                && message.ShelvedAt == null)
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);

    /// <summary>The positions, ids, and edit times shown in a placed range, in order.</summary>
    public async Task<IReadOnlyList<(int Position, Guid Id, DateTimeOffset? EditedAt)>> ListShownState(
        Guid threadId,
        int afterPosition,
        int throughPosition,
        CancellationToken cancellationToken)
    {
        var shown = await db.Messages.AsNoTracking()
            .Where(message => message.ThreadId == threadId
                && message.Position > afterPosition
                && message.Position <= throughPosition
                && message.ShelvedAt == null)
            .OrderBy(message => message.Position)
            .Select(message => new { Position = message.Position!.Value, message.Id, message.EditedAt })
            .ToListAsync(cancellationToken);
        return [.. shown.Select(message => (message.Position, message.Id, message.EditedAt))];
    }

    /// <summary>
    /// One page of person and bot messages from the conversation shown, oldest first. Pending, withheld, and shelved
    /// messages are never included. <paramref name="before"/> is an exclusive position, or the end when null.
    /// </summary>
    public async Task<MessagePage> ListConversationMessages(
        Guid threadId,
        int? before,
        int count,
        bool includeToolResults,
        CancellationToken cancellationToken)
    {
        var end = before ?? int.MaxValue;
        var query = db.Messages.AsNoTracking()
            .Where(message => message.ThreadId == threadId
                && message.Position != null
                && message.Position < end
                && message.ShelvedAt == null
                && !message.Withheld
                && (message.Role == MessageRole.User
                    || message.Role == MessageRole.Assistant
                    || (includeToolResults && message.Role == MessageRole.Tool)));
        var page = await query.OrderByDescending(message => message.Position)
            .Take(count)
            .ToListAsync(cancellationToken);
        page.Reverse();
        var hasEarlier = page is [{ Position: { } first }, ..]
            && await query.AnyAsync(message => message.Position < first, cancellationToken);
        return new(page, hasEarlier);
    }

    /// <summary>Only local titles are stable. Connected tools use their recorded call names.</summary>
    public async Task<IReadOnlyDictionary<Guid, string>> ListBuiltinToolTitles(
        IReadOnlyCollection<Guid> toolCallIds,
        CancellationToken cancellationToken)
    {
        if (toolCallIds.Count == 0)
        {
            return new Dictionary<Guid, string>();
        }

        return await db.ToolCalls.AsNoTracking()
            .Where(call => toolCallIds.Contains(call.Id))
            .Join(
                db.Tools.AsNoTracking().Where(tool => tool.SourceKind == ToolSourceKind.Builtin),
                call => call.ToolId,
                tool => tool.Id,
                (call, tool) => new { call.Id, Title = tool.Title ?? tool.Name })
            .ToDictionaryAsync(entry => entry.Id, entry => entry.Title, cancellationToken);
    }

    /// <summary>
    /// Searches one shown conversation for every word, case-insensitively and literally, inside a bounded window.
    /// The result carries the oldest position examined so the caller can continue. Call inside a tenant transaction.
    /// </summary>
    public async Task<ConversationMessageSearch> SearchConversationMessages(
        Guid threadId,
        IReadOnlyCollection<string> words,
        bool includeToolResults,
        int? before,
        int limit,
        int window,
        CancellationToken cancellationToken)
    {
        if (db.Database.CurrentTransaction is null)
        {
            throw new InvalidOperationException("Conversation search requires a tenant transaction.");
        }

        await db.Database.ExecuteSqlRawAsync(SearchStatementTimeoutSql, cancellationToken);
        var end = before ?? int.MaxValue;
        window = Math.Clamp(window, 1, int.MaxValue - 1);
        limit = Math.Clamp(limit, 1, int.MaxValue - 1);
        var extraWindow = window + 1;
        var extraResult = limit + 1;
        var searched = words.ToArray();
        var rows = await db.Database.SqlQuery<ConversationMessageSearchRow>(
            $"""
            WITH pool AS MATERIALIZED (
                SELECT m.position, m.role, m.created_at, m.parts,
                       row_number() OVER (ORDER BY m.position DESC) AS rn
                FROM messages m
                WHERE m.thread_id = {threadId}
                  AND m.position IS NOT NULL
                  AND m.position < {end}
                  AND m.shelved_at IS NULL
                  AND NOT m.withheld
                  AND (m.role IN ('user', 'assistant') OR ({includeToolResults} AND m.role = 'tool'))
                ORDER BY m.position DESC
                LIMIT {extraWindow}
            ),
            said AS MATERIALIZED (
                SELECT p.position, p.role, p.created_at,
                       string_agg(
                           CASE
                               WHEN part->>'type' = 'text' THEN part->>'text'
                               WHEN {includeToolResults} AND part->>'type' = 'tool_result' THEN part->>'result'
                           END,
                           E'\n' ORDER BY part_index) AS text
                FROM pool p
                CROSS JOIN LATERAL jsonb_array_elements(p.parts) WITH ORDINALITY AS item(part, part_index)
                WHERE p.rn <= {window}
                  AND (part->>'type' = 'text' OR ({includeToolResults} AND part->>'type' = 'tool_result'))
                GROUP BY p.position, p.role, p.created_at
            ),
            found AS (
                SELECT s.position, s.role, s.created_at, s.text,
                       row_number() OVER (ORDER BY s.position DESC) AS place
                FROM said s
                WHERE NOT EXISTS (
                    SELECT 1
                    FROM unnest({searched}) AS word
                    WHERE s.text NOT ILIKE '%'
                        || replace(replace(replace(word, E'\\', E'\\\\'), '%', E'\\%'), '_', E'\\_') || '%' ESCAPE E'\\'
                )
                ORDER BY s.position DESC
                LIMIT {extraResult}
            ),
            edge AS (
                SELECT min(position)::integer AS searched_back_to,
                       EXISTS (SELECT 1 FROM pool WHERE rn = {extraWindow}) AS has_older
                FROM pool
                WHERE rn <= {window}
            )
            SELECT f.position, f.role, f.created_at, f.text,
                   NULL::integer AS searched_back_to, NULL::boolean AS has_older, f.place::bigint AS place
            FROM found f
            UNION ALL
            SELECT NULL, NULL, NULL, NULL, e.searched_back_to, e.has_older, 9223372036854775807
            FROM edge e
            ORDER BY place
            """).ToListAsync(cancellationToken);

        var edge = rows.Single(row => row.Position is null);
        var matches = rows.Where(row => row.Position is not null).Take(limit)
            .Select(row => new ConversationMessageMatch(
                row.Position!.Value,
                row.Role switch
                {
                    "assistant" => MessageRole.Assistant,
                    "tool" => MessageRole.Tool,
                    _ => MessageRole.User,
                },
                row.CreatedAt!.Value,
                row.Text ?? string.Empty))
            .ToList();
        var foundExtra = rows.Count(row => row.Position is not null) > limit;
        var searchedBackTo = foundExtra && matches.Count > 0 ? matches[^1].Position : edge.SearchedBackTo;
        return new(matches, searchedBackTo, foundExtra || edge.HasOlder is true);
    }

    /// <summary>The messages with these ids, as stored, including one that is no longer in the shown version.</summary>
    public async Task<List<Message>> ListMessagesById(IReadOnlyCollection<Guid> ids, CancellationToken cancellationToken)
    {
        if (ids.Count == 0)
        {
            return [];
        }

        return await db.Messages.AsNoTracking().Where(message => ids.Contains(message.Id)).ToListAsync(cancellationToken);
    }

    /// <summary>
    /// One page of the conversation, oldest first: at least the last <paramref name="count"/> messages before the
    /// message <paramref name="before"/> (before the end when null), widened back to the person's message that opens
    /// the turn the page would start inside, or to the first message, so a turn is not cut. It never reaches more than
    /// <paramref name="reach"/> messages back: a turn longer than that is cut. Pending messages are not in it. Null when
    /// <paramref name="before"/> is not a message of the conversation shown.
    /// </summary>
    public async Task<MessagePage?> ListPage(Guid threadId, Guid? before, int count, int reach, CancellationToken cancellationToken)
    {
        int? end = null;
        if (before is { } beforeId)
        {
            if (await PositionOf(threadId, beforeId, cancellationToken) is not { } position)
            {
                return null;
            }

            end = position;
        }

        var shown = Shown(threadId).Where(message => end == null || message.Position < end);
        var start = await NthBack(shown, count, cancellationToken) is { } reached
            ? await TurnStart(shown, reached, await NthBack(shown, reach, cancellationToken), cancellationToken)
            : 0;
        return await PageFrom(threadId, shown, start, cancellationToken);
    }

    /// <summary>
    /// The conversation from the message <paramref name="from"/> on, oldest first, and whether messages come before
    /// it. Pending messages are not in it. Null when <paramref name="from"/> is not a message of the conversation
    /// shown.
    /// </summary>
    public async Task<MessagePage?> ListFrom(Guid threadId, Guid from, CancellationToken cancellationToken) =>
        await PositionOf(threadId, from, cancellationToken) is { } position
            ? await PageFrom(threadId, Shown(threadId), position, cancellationToken)
            : null;

    /// <summary>
    /// The conversation from the turn the message <paramref name="around"/> stands in on, oldest first: from the
    /// person's message that opens that turn, but never more than <paramref name="reach"/> messages back from it.
    /// Pending messages are not in it. Null when <paramref name="around"/> is not a message of the conversation shown.
    /// </summary>
    public async Task<MessagePage?> ListAround(Guid threadId, Guid around, int reach, CancellationToken cancellationToken)
    {
        if (await PositionOf(threadId, around, cancellationToken) is not { } position)
        {
            return null;
        }

        var shown = Shown(threadId);
        var upTo = shown.Where(message => message.Position <= position);
        var start = await TurnStart(shown, position, await NthBack(upTo, reach, cancellationToken), cancellationToken);
        return await PageFrom(threadId, shown, start, cancellationToken);
    }

    /// <summary>
    /// The last <paramref name="count"/> messages of the conversation that is shown, oldest first.
    /// When requested, only include user and assistant messages that a model may read.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListLatestMessages(
        Guid threadId,
        int count,
        CancellationToken cancellationToken,
        bool conversationOnly = false)
    {
        var messages = db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Position != null && message.ShelvedAt == null);

        if (conversationOnly)
        {
            messages = messages.Where(message =>
                !message.Withheld && (message.Role == MessageRole.User || message.Role == MessageRole.Assistant));
        }

        var latest = await messages
            .OrderByDescending(message => message.Position)
            .Take(count)
            .ToListAsync(cancellationToken);
        latest.Reverse();
        return latest;
    }

    /// <summary>
    /// The user and assistant messages before <paramref name="before"/>, oldest first. A pending message follows all
    /// placed messages and is ordered against other pending messages by the same keys as
    /// <see cref="ListPendingMessages"/>.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListMessagesBefore(
        Guid threadId,
        Message before,
        int count,
        CancellationToken cancellationToken)
    {
        var placed = db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId
                && message.Position != null
                && message.ShelvedAt == null
                && !message.Withheld
                && (message.Role == MessageRole.User || message.Role == MessageRole.Assistant));

        if (before.Position is { } position)
        {
            var latest = await placed
                .Where(message => message.Position < position)
                .OrderByDescending(message => message.Position)
                .Take(count)
                .ToListAsync(cancellationToken);
            latest.Reverse();
            return latest;
        }

        var priorPlaced = await placed
            .OrderByDescending(message => message.Position)
            .Take(count)
            .ToListAsync(cancellationToken);
        priorPlaced.Reverse();
        var pendingCandidates = await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId
                && message.Position == null
                && message.ShelvedAt == null
                && !message.Withheld
                && (message.Role == MessageRole.User || message.Role == MessageRole.Assistant)
                && message.CreatedAt <= before.CreatedAt
                && message.Id != before.Id)
            .OrderByDescending(message => message.CreatedAt)
            .ThenByDescending(message => message.Id)
            .Take(count + 1)
            .ToListAsync(cancellationToken);
        var priorPending = pendingCandidates
            .Where(message =>
                message.CreatedAt < before.CreatedAt
                || message.CreatedAt == before.CreatedAt && message.Id.CompareTo(before.Id) < 0)
            .OrderBy(message => message.CreatedAt)
            .ThenBy(message => message.Id);
        return [.. priorPlaced.Concat(priorPending).TakeLast(count)];
    }

    /// <summary>Recent private conversation text for a scheduled review, excluding routine messages and replies.</summary>
    public async Task<IReadOnlyList<ReviewMessage>> ListLatestReviewMessages(
        Guid threadId,
        Guid userId,
        DateTimeOffset since,
        int count,
        CancellationToken cancellationToken)
    {
        var messages = await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.AudienceUserId == userId
                && message.CreatedAt >= since && message.Position != null && message.ShelvedAt == null
                && !message.Withheld && message.ScheduleId == null
                && (message.Role == MessageRole.Assistant
                    || (message.Role == MessageRole.User && message.AuthorUserId == userId))
                && !db.Runs.Any(run => run.Id == message.RunId && run.Trigger == RunTrigger.Schedule))
            .OrderByDescending(message => message.Position)
            .Take(count)
            .Select(message => new ReviewMessage(
                message,
                message.Tainted || db.Runs.Any(run => run.Id == message.RunId && run.Tainted)))
            .ToListAsync(cancellationToken);

        messages.Reverse();
        return messages;
    }

    /// <summary>The latest bot reply in the conversation version the person sees.</summary>
    public Task<Message?> FindLatestReply(Guid threadId, CancellationToken cancellationToken) =>
        db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Role == MessageRole.Assistant
                && message.Position != null && message.ShelvedAt == null && !message.Withheld)
            .OrderByDescending(message => message.Position)
            .ThenByDescending(message => message.CreatedAt)
            .ThenByDescending(message => message.Id)
            .FirstOrDefaultAsync(cancellationToken);

    /// <summary>The bot's final reply stored for <paramref name="runId"/> in the shown conversation.</summary>
    public Task<Message?> FindFinalReplyForRun(Guid threadId, Guid runId, CancellationToken cancellationToken) =>
        db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.RunId == runId
                && message.Role == MessageRole.Assistant
                && message.Position != null && message.ShelvedAt == null && !message.Withheld)
            .OrderByDescending(message => message.Position)
            .ThenByDescending(message => message.CreatedAt)
            .ThenByDescending(message => message.Id)
            .FirstOrDefaultAsync(cancellationToken);

    /// <summary>The latest non-withheld message from a person in the shown conversation.</summary>
    public Task<Message?> FindLatestPersonMessage(Guid threadId, CancellationToken cancellationToken) =>
        db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Role == MessageRole.User
                && message.ScheduleId == null
                && message.Position != null && message.ShelvedAt == null && !message.Withheld)
            .OrderByDescending(message => message.Position)
            .ThenByDescending(message => message.CreatedAt)
            .ThenByDescending(message => message.Id)
            .FirstOrDefaultAsync(cancellationToken);

    /// <summary>
    /// The versions of each place in the conversation that has more than one, by the id of every version: the ids of
    /// the messages that share its parent, oldest first. A place with one version is left out.
    /// </summary>
    public Task<IReadOnlyDictionary<Guid, IReadOnlyList<Guid>>> ListVersions(Guid threadId, CancellationToken cancellationToken) =>
        Versions(
            db.Messages.Where(message => message.ThreadId == threadId && message.Position != null && message.DeletedAt == null),
            cancellationToken);

    /// <summary>
    /// <see cref="ListVersions(Guid, CancellationToken)"/> for the places of <paramref name="messages"/> alone: the
    /// versions of each place one of them stands in.
    /// </summary>
    public Task<IReadOnlyDictionary<Guid, IReadOnlyList<Guid>>> ListVersions(
        Guid threadId,
        IReadOnlyCollection<Message> messages,
        CancellationToken cancellationToken)
    {
        List<Guid> parents = [.. messages.Select(message => message.ParentId).OfType<Guid>().Distinct()];
        var first = messages.Any(message => message.ParentId is null);
        return Versions(
            db.Messages.Where(message => message.ThreadId == threadId && message.Position != null && message.DeletedAt == null
                && ((message.ParentId == null && first) || (message.ParentId != null && parents.Contains(message.ParentId.Value)))),
            cancellationToken);
    }

    /// <summary>
    /// Takes every message at <paramref name="position"/> and after it out of the version shown. They are kept, and
    /// come back when their version is chosen again. Pending messages have no position and stay pending.
    /// </summary>
    public Task Shelve(Guid threadId, int position, DateTimeOffset now, CancellationToken cancellationToken) =>
        db.Messages
            .Where(message => message.ThreadId == threadId && message.ShelvedAt == null && message.Position >= position)
            .ExecuteUpdateAsync(set => set.SetProperty(message => message.ShelvedAt, now), cancellationToken);

    /// <summary>
    /// Brings a version back into the conversation shown, with what followed it: from each message, the message that
    /// was shown after it when its version was left, which is the one shelved last. The place must be free: the
    /// caller shelves the version shown there first.
    /// </summary>
    public async Task Restore(Guid threadId, Guid messageId, CancellationToken cancellationToken)
    {
        var shelved = await db.Messages
            .Where(message => message.ThreadId == threadId && message.ShelvedAt != null && message.Position != null)
            .ToListAsync(cancellationToken);
        var next = shelved.SingleOrDefault(message => message.Id == messageId && message.DeletedAt == null);

        while (next is not null)
        {
            var parent = next;
            parent.ShelvedAt = null;
            next = FindShelvedChild(shelved, parent.Id);
        }
    }

    /// <summary>
    /// A message the person deleted stays a link in the chain, so the child of a deleted message is found through
    /// it: the deleted message is passed over and never brought back by a version change.
    /// </summary>
    private static Message? FindShelvedChild(List<Message> shelved, Guid parentId)
    {
        var children = shelved.Where(message => message.ParentId == parentId).ToList();

        for (var index = 0; index < children.Count; index++)
        {
            if (children[index].DeletedAt is not null)
            {
                children.AddRange(shelved.Where(message => message.ParentId == children[index].Id));
            }
        }

        return children
            .Where(message => message.DeletedAt is null && message.ShelvedAt != null)
            .OrderByDescending(message => message.ShelvedAt)
            .ThenByDescending(message => message.Id)
            .FirstOrDefault();
    }

    /// <summary>
    /// Takes the messages out of the conversation, all at <paramref name="now"/>, and closes the gap they leave:
    /// every message that follows them, in any version, moves up by the number of deleted messages before it, so
    /// the positions of the messages shown still run from one without a gap. Rows are kept, and
    /// <see cref="Unsplice"/> puts them back. Positions are moved through negative values so the unique position
    /// index never sees two shown messages in one place.
    /// </summary>
    public async Task Splice(Guid threadId, IReadOnlyCollection<Guid> ids, DateTimeOffset now, CancellationToken cancellationToken)
    {
        await MarkDeleted(threadId, ids, now, cancellationToken);
        await MoveFollowing(threadId, [.. ids], -1, cancellationToken);
    }

    /// <summary>Marks messages deleted, all at <paramref name="now"/>. The caller shelves them and shows another version.</summary>
    public Task MarkDeleted(Guid threadId, IReadOnlyCollection<Guid> ids, DateTimeOffset now, CancellationToken cancellationToken)
    {
        var array = ids.ToArray();
        return db.Messages
            .Where(message => message.ThreadId == threadId && array.Contains(message.Id))
            .ExecuteUpdateAsync(set => set.SetProperty(message => message.DeletedAt, now).SetProperty(message => message.ShelvedAt, now), cancellationToken);
    }

    /// <summary>Unsends a pending message. False when a run took it first, so it has a position now.</summary>
    public async Task<bool> DeletePending(Guid id, DateTimeOffset now, CancellationToken cancellationToken) =>
        await db.Messages
            .Where(message => message.Id == id && message.Position == null && message.DeletedAt == null)
            .ExecuteUpdateAsync(set => set.SetProperty(message => message.DeletedAt, now).SetProperty(message => message.ShelvedAt, now), cancellationToken) > 0;

    /// <summary>Makes the messages deleted at <paramref name="deletedAt"/> not deleted, and still shelved.</summary>
    public Task ClearDeleted(Guid threadId, DateTimeOffset deletedAt, CancellationToken cancellationToken) =>
        db.Messages
            .Where(message => message.ThreadId == threadId && message.DeletedAt == deletedAt)
            .ExecuteUpdateAsync(set => set.SetProperty(message => message.DeletedAt, (DateTimeOffset?)null), cancellationToken);

    /// <summary>
    /// Puts back what <see cref="Splice"/> took out at <paramref name="deletedAt"/>: the rows come back where they
    /// were, and the messages that followed them move down again. The place must be free: the caller checks that
    /// nothing new was placed since.
    /// </summary>
    public async Task<IReadOnlyList<Guid>> Unsplice(Guid threadId, DateTimeOffset deletedAt, CancellationToken cancellationToken)
    {
        var ids = await db.Messages
            .Where(message => message.ThreadId == threadId && message.DeletedAt == deletedAt)
            .Select(message => message.Id)
            .ToArrayAsync(cancellationToken);
        await MoveFollowing(threadId, ids, 1, cancellationToken);
        await db.Messages
            .Where(message => message.ThreadId == threadId && message.DeletedAt == deletedAt)
            .ExecuteUpdateAsync(
                set => set.SetProperty(message => message.DeletedAt, (DateTimeOffset?)null).SetProperty(message => message.ShelvedAt, (DateTimeOffset?)null),
                cancellationToken);
        return ids;
    }

    /// <summary>The messages deleted at the same moment, which are one deletion.</summary>
    public async Task<IReadOnlyList<Message>> ListDeletedTogether(Guid threadId, DateTimeOffset deletedAt, CancellationToken cancellationToken) =>
        await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.DeletedAt == deletedAt)
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);

    /// <summary>The routine a message was sent for, or null when it was not a routine's message or is gone.</summary>
    public Task<Guid?> FindScheduleId(Guid id, CancellationToken cancellationToken) =>
        db.Messages.AsNoTracking()
            .Where(message => message.Id == id)
            .Select(message => message.ScheduleId)
            .SingleOrDefaultAsync(cancellationToken);

    /// <summary>
    /// A message, tracked, so a change to it is saved when the scope commits.
    /// </summary>
    public Task<Message?> GetMessageForUpdate(Guid id, CancellationToken cancellationToken) =>
        db.Messages.SingleOrDefaultAsync(message => message.Id == id, cancellationToken);

    /// <summary>
    /// Every shown message of one run that a bot wrote or a tool answered: a reply as a person sees it, however many
    /// model calls and tools it took. In order.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListRunReply(Guid threadId, Guid runId, CancellationToken cancellationToken) =>
        await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.RunId == runId && message.Position != null
                && message.ShelvedAt == null && (message.Role == MessageRole.Assistant || message.Role == MessageRole.Tool))
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Moves by one place per message of <paramref name="ids"/> that comes before them in the chain: every message
    /// that follows one, through the parent links, in any version. <paramref name="direction"/> is -1 to close a gap
    /// and 1 to open it again.
    /// </summary>
    private async Task MoveFollowing(Guid threadId, Guid[] ids, int direction, CancellationToken cancellationToken)
    {
        if (ids.Length == 0)
        {
            return;
        }

        await db.Database.ExecuteSqlAsync(
            $"""
            WITH RECURSIVE chain AS (
                SELECT m.id, 1 AS places
                FROM messages m
                WHERE m.thread_id = {threadId} AND m.id = ANY({ids})
                  AND (m.parent_id IS NULL OR NOT (m.parent_id = ANY({ids})))
                UNION ALL
                SELECT c.id, chain.places + CASE WHEN c.id = ANY({ids}) THEN 1 ELSE 0 END
                FROM messages c
                JOIN chain ON c.parent_id = chain.id
                WHERE c.thread_id = {threadId}
            )
            UPDATE messages m
            SET position = -(m.position + {direction} * chain.places)
            FROM chain
            WHERE m.id = chain.id AND NOT (m.id = ANY({ids})) AND m.position IS NOT NULL
            """,
            cancellationToken);
        await db.Database.ExecuteSqlAsync(
            $"UPDATE messages SET position = -position WHERE thread_id = {threadId} AND position < 0",
            cancellationToken);
    }

    /// <summary>
    /// Stores <paramref name="message"/> as another version of <paramref name="of"/>: in its place, after the same
    /// message. The caller shelves <paramref name="of"/> and what follows it first.
    /// </summary>
    public void AddVersion(ChatThread thread, Message of, Message message)
    {
        message.ThreadId = thread.Id;
        message.AudienceUserId = thread.AudienceUserId;
        message.Position = of.Position;
        message.ParentId = of.ParentId;
        message.Steers = false;
        db.Messages.Add(message);
    }

    /// <summary>
    /// The messages sent while the bot was working that no run has taken yet, in the order they were sent. Tracked,
    /// so the caller can place them with <see cref="AppendMessages"/>.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListPendingMessages(Guid threadId, CancellationToken cancellationToken) =>
        await db.Messages
            .Where(message => message.ThreadId == threadId && message.Position == null && message.ShelvedAt == null)
            .OrderBy(message => message.CreatedAt)
            .ThenBy(message => message.Id)
            .ToListAsync(cancellationToken);

    /// <summary>True when the conversation already holds a pending message sent by this schedule, which no run has taken yet.</summary>
    public Task<bool> HasPendingFromSchedule(Guid threadId, Guid scheduleId, CancellationToken cancellationToken) =>
        db.Messages.AnyAsync(
            message => message.ThreadId == threadId && message.ScheduleId == scheduleId && message.Position == null && message.ShelvedAt == null,
            cancellationToken);

    /// <summary>
    /// The messages a run took after they had waited as pending: a person's messages that carry the run's id and
    /// have a position, in order.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListDeliveredMessages(Guid threadId, Guid runId, CancellationToken cancellationToken) =>
        await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.RunId == runId
                && message.Role == MessageRole.User && message.Position != null)
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);

    /// <summary>Finds a placed card in the current version of the conversation.</summary>
    public Task<Message?> FindCardMessage(Guid threadId, Guid runId, Guid callId, CancellationToken cancellationToken) =>
        db.Messages.FromSql($"""
            SELECT * FROM messages
            WHERE thread_id = {threadId}
              AND run_id = {runId}
              AND role = 'assistant'
              AND position IS NOT NULL
              AND shelved_at IS NULL
              AND parts @> jsonb_build_array(jsonb_build_object('type', 'tool_call', 'tool_call_id', {callId}))
            ORDER BY position
            LIMIT 1
            """).AsNoTracking().FirstOrDefaultAsync(cancellationToken);

    /// <summary>
    /// True once someone posted after the card or an answer to that same card already exists. An answer to another
    /// card of the same run does not count: only the card's own answer, or a message that is more than an answer to
    /// that run's cards, closes it.
    /// </summary>
    public Task<bool> HasMessageAfterCard(Message card, Guid callId, CancellationToken cancellationToken) =>
        db.Messages.FromSql($"""
            SELECT * FROM messages
            WHERE thread_id = {card.ThreadId}
              AND role = 'user'
              AND (parts @> jsonb_build_array(jsonb_build_object('type', 'answer', 'tool_call_id', {callId}))
                   OR (shelved_at IS NULL
                       AND (position > {card.Position} OR (position IS NULL AND created_at >= {card.CreatedAt}))
                       AND NOT (EXISTS (
                                SELECT 1 FROM jsonb_array_elements(parts) AS part
                                WHERE part ->> 'type' = 'answer')
                            AND NOT EXISTS (
                                SELECT 1 FROM jsonb_array_elements(parts) AS part
                                WHERE part ->> 'type' NOT IN ('answer', 'text')
                                   OR (part ->> 'type' = 'answer' AND NOT EXISTS (
                                           SELECT 1 FROM tool_calls AS entry
                                           WHERE entry.id::text = part ->> 'tool_call_id'
                                             AND entry.run_id = {card.RunId}))))))
            """).AnyAsync(cancellationToken);

    /// <summary>Answers to these calls in any placed version, including a version since shelved.</summary>
    public Task<HashSet<Guid>> ListAnsweredCalls(
        Guid threadId,
        IReadOnlyCollection<Guid> toolCallIds,
        CancellationToken cancellationToken)
    {
        if (toolCallIds.Count == 0)
        {
            return Task.FromResult<HashSet<Guid>>([]);
        }

        var ids = toolCallIds.ToArray();
        return db.Database.SqlQuery<Guid>($"""
            SELECT DISTINCT (part->>'tool_call_id')::uuid AS "Value"
            FROM messages, LATERAL jsonb_array_elements(parts) AS part
            WHERE thread_id = {threadId}
              AND role = 'tool'
              AND position IS NOT NULL
              AND part->>'type' = 'tool_result'
              AND (part->>'tool_call_id')::uuid = ANY ({ids})
            """).ToHashSetAsync(cancellationToken);
    }

    /// <summary>Marks a message as kept from the bot by a rule. No model is given a message marked so.</summary>
    public Task MarkWithheld(Guid id, CancellationToken cancellationToken) =>
        db.Messages.Where(message => message.Id == id).ExecuteUpdateAsync(set => set.SetProperty(message => message.Withheld, true), cancellationToken);

    /// <summary>
    /// The run's reply in the thread that asked for the tool call, or null when it is not the run's latest stored reply.
    /// A tool runs before the next model call is stored, so the reply that asked for it is the latest one; only that
    /// one row is read.
    /// </summary>
    public Task<Message?> FindReplyWithCall(Guid threadId, Guid runId, Guid toolCallId, CancellationToken cancellationToken) =>
        FindReply(db.Messages.AsNoTracking(), threadId, runId, toolCallId, cancellationToken);

    /// <summary>
    /// As <see cref="FindReplyWithCall"/>, locked until the scope ends and tracked, so a part added to it is saved
    /// when the scope commits. Its parts are read under the lock, so two calls that add to one reply at once each see
    /// the other's part.
    /// </summary>
    public async Task<Message?> GetReplyWithCallForUpdate(Guid threadId, Guid runId, Guid toolCallId, CancellationToken cancellationToken) =>
        await FindReply(db.Messages.AsNoTracking(), threadId, runId, toolCallId, cancellationToken) is { } reply
            ? (await db.Messages.FromSql($"SELECT * FROM messages WHERE id = {reply.Id} FOR UPDATE").ToListAsync(cancellationToken)).SingleOrDefault()
            : null;

    /// <summary>The last placed message, tracked. The caller holds the thread lock.</summary>
    public Task<Message?> GetLastPlacedMessage(Guid threadId, CancellationToken cancellationToken) =>
        db.Messages
            .Where(message => message.ThreadId == threadId && message.Position != null && message.ShelvedAt == null)
            .OrderByDescending(message => message.Position)
            .FirstOrDefaultAsync(cancellationToken);

    public void Remove(Message message) => db.Messages.Remove(message);

    public Task<Message?> FindMessage(Guid id, CancellationToken cancellationToken) =>
        db.Messages.AsNoTracking().SingleOrDefaultAsync(message => message.Id == id, cancellationToken);

    /// <summary>
    /// The note a conversation shows for one terminal child run, or null. A note added earlier in this scope is found
    /// before the stored one, so a second append for the same child leaves one row. The stored lookup uses the handoff
    /// child run index.
    /// </summary>
    public async Task<Message?> FindHandoffMessage(Guid childRunId, CancellationToken cancellationToken)
    {
        if (db.Messages.Local.FirstOrDefault(message =>
                message.ShelvedAt is null && HandoffChildRunOf(message) == childRunId) is { } added)
        {
            return added;
        }

        return await db.Messages.FromSql(
                $"""
                SELECT * FROM messages
                WHERE parts -> 0 ->> 'type' = 'handoff'
                  AND (parts -> 0 ->> 'child_run_id')::uuid = {childRunId}
                  AND shelved_at IS NULL
                """)
            .AsNoTracking()
            .FirstOrDefaultAsync(cancellationToken);
    }

    /// <summary>
    /// The handoff notes in a thread between the person's message before a trigger and the trigger itself. A note is
    /// sent to memory once, with the first run that follows it, not with every later run in the conversation.
    /// </summary>
    public async Task<IReadOnlyList<Message>> ListHandoffNotesBeforeTrigger(
        Guid threadId,
        int triggerPosition,
        CancellationToken cancellationToken) =>
        await db.Messages.FromSql(
                $"""
                SELECT * FROM messages
                WHERE thread_id = {threadId}
                  AND position < {triggerPosition}
                  AND shelved_at IS NULL
                  AND parts -> 0 ->> 'type' = 'handoff'
                  AND position > COALESCE((
                      SELECT max(earlier.position) FROM messages AS earlier
                      WHERE earlier.thread_id = {threadId}
                        AND earlier.role = 'user'
                        AND earlier.shelved_at IS NULL
                        AND earlier.position < {triggerPosition}), 0)
                ORDER BY position
                """)
            .AsNoTracking()
            .ToListAsync(cancellationToken);

    /// <summary>
    /// Puts the messages after the thread's last one, in order: new ones are added, pending ones get their position.
    /// A thread has one run working on it at a time, and the unique position index rejects a second writer that
    /// slips past that rule.
    /// </summary>
    public async Task AppendMessages(
        ChatThread thread,
        IReadOnlyList<Message> messages,
        CancellationToken cancellationToken)
    {
        var (last, parentId) = await FindLastShown(thread.Id, cancellationToken);

        foreach (var message in messages)
        {
            message.ThreadId = thread.Id;
            message.AudienceUserId = thread.AudienceUserId;
            message.Position = ++last;
            message.ParentId = parentId;
            message.Steers = false;
            parentId = message.Id;

            if (db.Entry(message).State is EntityState.Detached)
            {
                db.Messages.Add(message);
            }
        }
    }

    /// <summary>
    /// The messages of the conversations the caller may read whose words match <paramref name="words"/>, best match
    /// first, at most <paramref name="limit"/> within a window of <paramref name="candidateLimit"/> placed messages: the
    /// newest ones, or the newest sent before <paramref name="before"/>. Only what a person or a bot said is searched:
    /// the text parts of placed messages in threads that are not archived, of bots that are not removed (a hit in a
    /// conversation with a removed bot could not be opened). Row-level security keeps this to the caller's space and to
    /// the threads whose audience includes them: their own, and the ones shared with everyone. With
    /// <paramref name="mineOnly"/> an owner test narrows it further to the threads that belong to the caller; the
    /// policies apply in both modes, and the owner test only ever narrows. A partial descending index over the space's
    /// recent placed messages bounds the window so text extraction, tokenization, and ranking never scan unbounded
    /// history, and a statement timeout caps execution time. The hits and the place where the window ended come from one
    /// statement, so they describe the same set of messages even while threads are archived or messages shelved: the
    /// next page starts at the last message this one looked at. Each snippet marks a matched word with
    /// <see cref="MatchStart"/> and <see cref="MatchEnd"/>, which are taken out of the text before it is marked. Call it
    /// inside a tenant transaction: it throws without one, because the timeout is set for the transaction.
    /// </summary>
    public async Task<MessageSearch> SearchMessages(
        string words,
        int limit,
        MessageKey? before,
        bool mineOnly,
        CancellationToken cancellationToken,
        int candidateLimit = SearchCandidateLimit)
    {
        if (db.Database.CurrentTransaction is null)
        {
            throw new InvalidOperationException("A conversation search runs inside a tenant transaction so its time limit applies.");
        }

        await db.Database.ExecuteSqlRawAsync(SearchStatementTimeoutSql, cancellationToken);

        // Without a cursor the window starts at the newest message: nothing is sent after the end of time.
        var after = before ?? new MessageKey(DateTimeOffset.MaxValue, Guid.Parse("ffffffff-ffff-ffff-ffff-ffffffffffff"));
        var extra = candidateLimit + 1;

        // One more message than the window is read, only to know whether older messages remain. The window is the
        // first candidateLimit of them, and the message that ends it is where the next page starts.
        var rows = await db.Database
            .SqlQuery<MessageSearchRow>(
                $"""
                WITH ranked AS MATERIALIZED (
                    SELECT pool.*, row_number() OVER (ORDER BY pool.created_at DESC, pool.id DESC) AS rn
                    FROM (
                        SELECT m.id, m.space_id, m.thread_id, m.role, m.created_at, m.parts,
                               t.bot_id, b.name AS bot_name, t.title AS thread_title,
                               (t.is_main AND t.owner_user_id = sys.current_user_id()) AS in_main_conversation
                        FROM messages m
                        JOIN threads t ON t.space_id = m.space_id AND t.id = m.thread_id
                        JOIN bots b ON b.space_id = t.space_id AND b.id = t.bot_id
                        WHERE m.position IS NOT NULL
                          AND m.shelved_at IS NULL
                          AND m.role IN ('user', 'assistant')
                          AND t.archived_at IS NULL
                          AND b.status <> 'removed'
                          AND (NOT {mineOnly} OR t.owner_user_id = sys.current_user_id())
                          AND (m.created_at, m.id) < ({after.SentAt}, {after.Id})
                        ORDER BY m.created_at DESC, m.id DESC
                        LIMIT {extra}
                    ) AS pool
                ),
                found AS (
                    SELECT c.id AS message_id, c.thread_id, c.bot_id, c.bot_name, c.thread_title,
                           c.in_main_conversation,
                           c.role = 'assistant' AS from_bot, c.created_at,
                           ts_headline('english', said.text, q.query, said.marks) AS snippet,
                           row_number() OVER (ORDER BY ts_rank(doc.document, q.query) DESC, c.created_at DESC, c.id DESC) AS place
                    FROM ranked c
                    CROSS JOIN websearch_to_tsquery('english', {words}) AS q(query)
                    CROSS JOIN LATERAL (
                        SELECT string_agg(translate(part.text, E'\u0001\u0002', ''), E'\n') AS text,
                               'StartSel=' || E'\u0001' || ', StopSel=' || E'\u0002' || ', MaxFragments=1, MaxWords=24, MinWords=10' AS marks
                        FROM jsonb_array_elements_text(jsonb_path_query_array(c.parts, '$[*] ? (@.type == "text").text')) AS part(text)
                    ) AS said
                    CROSS JOIN LATERAL (
                        SELECT to_tsvector('english', said.text) AS document
                    ) AS doc
                    WHERE c.rn <= {candidateLimit}
                      AND said.text IS NOT NULL
                      AND doc.document @@ q.query
                    ORDER BY place
                    LIMIT {limit}
                ),
                edge AS (
                    SELECT last.created_at AS edge_sent_at, last.id AS edge_id
                    FROM ranked last
                    WHERE last.rn = {candidateLimit}
                      AND EXISTS (SELECT 1 FROM ranked next WHERE next.rn = {extra})
                )
                SELECT f.message_id, f.thread_id, f.bot_id, f.bot_name, f.thread_title, f.in_main_conversation,
                       f.from_bot, f.created_at, f.snippet, NULL::timestamptz AS edge_sent_at, NULL::uuid AS edge_id, f.place::bigint AS place
                FROM found f
                UNION ALL
                SELECT NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, e.edge_sent_at, e.edge_id, 9223372036854775807
                FROM edge e
                ORDER BY place
                """)
            .ToListAsync(cancellationToken);

        var older = rows.FirstOrDefault(row => row.MessageId is null) is { EdgeId: { } id, EdgeSentAt: { } sentAt }
            ? new MessageKey(sentAt, id)
            : null;

        return new([.. rows.Where(row => row.MessageId is not null).Select(row => row.ToMatch())], older);
    }

    /// <summary>Stores a message without a position: it waits for a run to take it.</summary>
    public void AddPending(ChatThread thread, Message message)
    {
        message.ThreadId = thread.Id;
        message.AudienceUserId = thread.AudienceUserId;
        message.Position = null;
        db.Messages.Add(message);
    }

    /// <summary>
    /// One page of placed conversation messages for export: only shown roles and only the part fields an export keeps,
    /// projected in SQL so reasoning and tool arguments/results never cross the wire.
    /// </summary>
    public Task<List<ExportMessageRow>> ListExportPlacedMessages(
        Guid threadId,
        int? afterPosition,
        int limit,
        CancellationToken cancellationToken) =>
        afterPosition is { } cursor
            ? db.Database.SqlQuery<ExportMessageRow>($"""
                SELECT id,
                       position,
                       role,
                       created_at,
                       withheld,
                       schedule_id,
                       (SELECT COALESCE(jsonb_agg(
                           CASE item.p->>'type'
                             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
                             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
                             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
                           END
                           ORDER BY item.ord), '[]'::jsonb)
                        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
                        WHERE item.p->>'type' IN ('text', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
                FROM messages
                WHERE thread_id = {threadId}
                  AND position IS NOT NULL
                  AND shelved_at IS NULL
                  AND role IN ('user', 'assistant')
                  AND position > {cursor}
                ORDER BY position
                LIMIT {limit}
                """).ToListAsync(cancellationToken)
            : db.Database.SqlQuery<ExportMessageRow>($"""
                SELECT id,
                       position,
                       role,
                       created_at,
                       withheld,
                       schedule_id,
                       (SELECT COALESCE(jsonb_agg(
                           CASE item.p->>'type'
                             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
                             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
                             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
                           END
                           ORDER BY item.ord), '[]'::jsonb)
                        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
                        WHERE item.p->>'type' IN ('text', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
                FROM messages
                WHERE thread_id = {threadId}
                  AND position IS NOT NULL
                  AND shelved_at IS NULL
                  AND role IN ('user', 'assistant')
                ORDER BY position
                LIMIT {limit}
                """).ToListAsync(cancellationToken);

    /// <summary>One page of pending conversation messages for export, using the same slim SQL projection.</summary>
    public Task<List<ExportMessageRow>> ListExportPendingMessages(
        Guid threadId,
        DateTimeOffset? afterCreatedAt,
        Guid? afterId,
        int limit,
        CancellationToken cancellationToken) =>
        afterCreatedAt is { } createdCursor && afterId is { } idCursor
            ? db.Database.SqlQuery<ExportMessageRow>($"""
                SELECT id,
                       position,
                       role,
                       created_at,
                       withheld,
                       schedule_id,
                       (SELECT COALESCE(jsonb_agg(
                           CASE item.p->>'type'
                             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
                             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
                             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
                           END
                           ORDER BY item.ord), '[]'::jsonb)
                        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
                        WHERE item.p->>'type' IN ('text', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
                FROM messages
                WHERE thread_id = {threadId}
                  AND position IS NULL
                  AND shelved_at IS NULL
                  AND role IN ('user', 'assistant')
                  AND (created_at, id) > ({createdCursor}, {idCursor})
                ORDER BY created_at, id
                LIMIT {limit}
                """).ToListAsync(cancellationToken)
            : db.Database.SqlQuery<ExportMessageRow>($"""
                SELECT id,
                       position,
                       role,
                       created_at,
                       withheld,
                       schedule_id,
                       (SELECT COALESCE(jsonb_agg(
                           CASE item.p->>'type'
                             WHEN 'text' THEN jsonb_build_object('type', 'text', 'text', item.p->'text')
                             WHEN 'quote' THEN jsonb_build_object('type', 'quote', 'author_label', item.p->'author_label', 'excerpt', item.p->'excerpt')
                             WHEN 'image' THEN jsonb_build_object('type', 'image', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'file' THEN jsonb_build_object('type', 'file', 'name', item.p->'name', 'media_type', item.p->'media_type', 'size', item.p->'size')
                             WHEN 'tool_call' THEN jsonb_build_object('type', 'tool_call', 'tool_call_id', item.p->'tool_call_id', 'tool_name', item.p->'tool_name')
                           END
                           ORDER BY item.ord), '[]'::jsonb)
                        FROM jsonb_array_elements(parts) WITH ORDINALITY AS item(p, ord)
                        WHERE item.p->>'type' IN ('text', 'quote', 'image', 'file', 'tool_call'))::text AS parts_json
                FROM messages
                WHERE thread_id = {threadId}
                  AND position IS NULL
                  AND shelved_at IS NULL
                  AND role IN ('user', 'assistant')
                ORDER BY created_at, id
                LIMIT {limit}
                """).ToListAsync(cancellationToken);

    /// <summary>Fallback outcome lookup from stored tool result parts when a tool call row is missing.</summary>
    public async Task<Dictionary<Guid, bool>> ListToolResultErrors(
        Guid threadId,
        IReadOnlyCollection<Guid> toolCallIds,
        CancellationToken cancellationToken)
    {
        if (toolCallIds.Count == 0)
        {
            return [];
        }

        var idArray = toolCallIds.ToArray();
        var rows = await db.Database.SqlQuery<ExportToolResultRow>($"""
            SELECT (item.p->>'tool_call_id')::uuid AS tool_call_id,
                   COALESCE((item.p->>'is_error')::boolean, false) AS is_error
            FROM messages,
                 LATERAL jsonb_array_elements(parts) AS item(p)
            WHERE thread_id = {threadId}
              AND position IS NOT NULL
              AND shelved_at IS NULL
              AND role = 'tool'
              AND item.p->>'type' = 'tool_result'
              AND (item.p->>'tool_call_id')::uuid = ANY ({idArray})
            ORDER BY position
            """).ToListAsync(cancellationToken);

        Dictionary<Guid, bool> results = [];

        foreach (var row in rows)
        {
            results[row.ToolCallId] = row.IsError;
        }

        return results;
    }

    #endregion

    #region Private Methods

    // The versions of each place among the candidates that has more than one, by the id of every version.
    private static async Task<IReadOnlyDictionary<Guid, IReadOnlyList<Guid>>> Versions(
        IQueryable<Message> candidates,
        CancellationToken cancellationToken)
    {
        var placed = await candidates
            .AsNoTracking()
            .Select(message => new { message.Id, message.ParentId, message.CreatedAt })
            .ToListAsync(cancellationToken);
        Dictionary<Guid, IReadOnlyList<Guid>> versions = [];

        foreach (var place in placed.GroupBy(message => message.ParentId).Where(place => place.Count() > 1))
        {
            List<Guid> ids = [.. place.OrderBy(message => message.CreatedAt).ThenBy(message => message.Id).Select(message => message.Id)];

            foreach (var id in ids)
            {
                versions[id] = ids;
            }
        }

        return versions;
    }

    // Where a message stands in the conversation shown; null when it is not in it, or not yet placed.
    private Task<int?> PositionOf(Guid threadId, Guid id, CancellationToken cancellationToken) =>
        Shown(threadId).Where(message => message.Id == id).Select(message => message.Position).FirstOrDefaultAsync(cancellationToken);

    // The position of the n-th message counting back from the last of these; null when there are fewer.
    private static Task<int?> NthBack(IQueryable<Message> messages, int n, CancellationToken cancellationToken) =>
        messages
            .OrderByDescending(message => message.Position)
            .Skip(n - 1)
            .Select(message => message.Position)
            .FirstOrDefaultAsync(cancellationToken);

    // Where the turn that holds the position starts: the person's message that opens it, not before the floor. With
    // none there, the turn is cut at the floor, or starts with the conversation when there is no floor.
    private static async Task<int> TurnStart(IQueryable<Message> shown, int reached, int? floor, CancellationToken cancellationToken) =>
        await shown
            .Where(message => message.Role == MessageRole.User && message.Position <= reached && (floor == null || message.Position >= floor))
            .MaxAsync(message => message.Position, cancellationToken) ?? floor ?? 0;

    // These messages from the position on, and whether the conversation holds messages before the first of them.
    private async Task<MessagePage> PageFrom(Guid threadId, IQueryable<Message> messages, int start, CancellationToken cancellationToken)
    {
        var page = await messages
            .Where(message => message.Position >= start)
            .OrderBy(message => message.Position)
            .ToListAsync(cancellationToken);
        var hasEarlier = page is [{ Position: { } first }, ..]
            && await Shown(threadId).AnyAsync(message => message.Position < first, cancellationToken);
        return new(page, hasEarlier);
    }

    // The messages of the version shown that have a place in the conversation.
    private IQueryable<Message> Shown(Guid threadId) =>
        db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Position != null && message.ShelvedAt == null);

    /// <summary>
    /// The position and id of the last message of the version shown, counting messages placed in this unit of work
    /// and not yet saved; (0, null) for an empty conversation.
    /// </summary>
    private async Task<(int Position, Guid? Id)> FindLastShown(Guid threadId, CancellationToken cancellationToken)
    {
        var stored = await db.Messages
            .AsNoTracking()
            .Where(message => message.ThreadId == threadId && message.Position != null && message.ShelvedAt == null)
            .OrderByDescending(message => message.Position)
            .Select(message => new { message.Id, message.Position })
            .FirstOrDefaultAsync(cancellationToken);
        var placed = db.ChangeTracker.Entries<Message>()
            .Where(entry => entry.State is EntityState.Added or EntityState.Modified)
            .Select(entry => entry.Entity)
            .Where(message => message.ThreadId == threadId && message.Position is not null && message.ShelvedAt is null)
            .MaxBy(message => message.Position);

        return placed is not null && placed.Position > (stored?.Position ?? 0)
            ? (placed.Position!.Value, placed.Id)
            : (stored?.Position ?? 0, stored?.Id);
    }

    private static async Task<Message?> FindReply(
        IQueryable<Message> messages,
        Guid threadId,
        Guid runId,
        Guid toolCallId,
        CancellationToken cancellationToken) =>
        await messages
            .Where(message => message.ThreadId == threadId && message.RunId == runId && message.Role == MessageRole.Assistant && message.Position != null)
            .OrderByDescending(message => message.Position)
            .FirstOrDefaultAsync(cancellationToken) is { } latest
            && latest.Parts.OfType<ToolCallPart>().Any(call => call.ToolCallId == toolCallId)
            ? latest
            : null;

    private static Guid? HandoffChildRunOf(Message message) =>
        message.Parts.OfType<HandoffPart>().Select(part => (Guid?)part.ChildRunId).FirstOrDefault();

    #endregion

    #region Search Bounds And Marks

    /// <summary>The most recent readable placed messages scanned per search so growing history stays bounded.</summary>
    public const int SearchCandidateLimit = 2000;

    /// <summary>The longest a search statement may run on the database, in milliseconds.</summary>
    public const int SearchTimeoutMilliseconds = 5000;

    private const string SearchStatementTimeoutSql = "SET LOCAL statement_timeout = '5000'";

    /// <summary>Marks where a matched word starts in a search snippet.</summary>
    public const char MatchStart = '\u0001';

    /// <summary>Marks where a matched word ends in a search snippet.</summary>
    public const char MatchEnd = '\u0002';

    #endregion
}


/// <summary>
/// A message that matched a search, with what is needed to show it and to open its conversation at it: the bot and
/// the thread it was said in, whether that is the caller's main conversation with the bot, who said it, when, and a
/// snippet of its words around the match.
/// </summary>
public sealed record MessageMatch(
    Guid MessageId,
    Guid ThreadId,
    Guid BotId,
    string BotName,
    string? ThreadTitle,
    bool InMainConversation,
    bool FromBot,
    DateTimeOffset CreatedAt,
    string Snippet);


/// <summary>
/// One run of a conversation's messages, oldest first, and whether the conversation has messages before it.
/// </summary>
public sealed record MessagePage(IReadOnlyList<Message> Messages, bool HasEarlier);

/// <summary>One literal word-search match from the active conversation.</summary>
public sealed record ConversationMessageMatch(int Position, MessageRole Role, DateTimeOffset CreatedAt, string Text);

/// <summary>A bounded search page and its continuation position.</summary>
public sealed record ConversationMessageSearch(
    IReadOnlyList<ConversationMessageMatch> Matches,
    int? SearchedBackTo,
    bool More);

/// <summary>A search match or the edge row describing the bounded window.</summary>
internal sealed record ConversationMessageSearchRow(
    int? Position,
    string? Role,
    DateTimeOffset? CreatedAt,
    string? Text,
    int? SearchedBackTo,
    bool? HasOlder,
    long Place);


/// <summary>A place in a space's messages, newest first: when a message was sent, and which message it was.</summary>
public sealed record MessageKey(DateTimeOffset SentAt, Guid Id);


/// <summary>
/// The messages a search found, and where its window ended: <paramref name="Older"/> is the last message the search
/// looked at when older readable messages remain, and null when it looked at all of them.
/// </summary>
public sealed record MessageSearch(IReadOnlyList<MessageMatch> Matches, MessageKey? Older);


/// <summary>
/// One row of the search statement: a message that matched, or the single row that says where the window ended.
/// Columns that do not belong to the kind of row are null.
/// </summary>
internal sealed record MessageSearchRow(
    Guid? MessageId,
    Guid? ThreadId,
    Guid? BotId,
    string? BotName,
    string? ThreadTitle,
    bool? InMainConversation,
    bool? FromBot,
    DateTimeOffset? CreatedAt,
    string? Snippet,
    DateTimeOffset? EdgeSentAt,
    Guid? EdgeId,
    long Place)
{
    public MessageMatch ToMatch() => new(
        MessageId!.Value,
        ThreadId!.Value,
        BotId!.Value,
        BotName!,
        ThreadTitle,
        InMainConversation!.Value,
        FromBot!.Value,
        CreatedAt!.Value,
        Snippet!);
}


/// <summary>One message as projected for conversation export, holding only the parts an export shows.</summary>
public sealed record ExportMessageRow(
    Guid Id,
    int? Position,
    string Role,
    DateTimeOffset CreatedAt,
    bool Withheld,
    Guid? ScheduleId,
    string PartsJson);

internal sealed record ExportToolResultRow(Guid ToolCallId, bool IsError);


public sealed record ReviewMessage(Message Message, bool Tainted);
