namespace Drover.Engine.Threads;

public enum ForkOutcome
{
    Forked,
    NotFound,
    Busy,
    ReadOnly,
    BotUnavailable,
    Empty,
}

/// <summary>What forking a conversation came to: the new side chat, or why none was made.</summary>
public sealed record ConversationFork(ForkOutcome Outcome, ChatThread? Thread = null);

/// <summary>
/// Forks a conversation at a message into a new side chat with the same bot, private to the person who asked. The
/// side chat starts with what was said up to and including that message: each person's words and files, and each
/// reply's words, sources and files. The work behind a reply stays in the conversation it was done in: tool calls
/// and their results, reasoning, and the runs that made them belong to that conversation's runs, and a tool result is
/// untrusted text that is never rewritten as a bot's own words. The conversation forked from is not changed.
/// </summary>
public sealed class ConversationForks(
    ThreadRepository threads,
    MessageRepository messages,
    BotRepository bots,
    RunRepository runs,
    TenantScope scope,
    UserSignalHub signals,
    AuditLog audit,
    ILogger<ConversationForks> logger,
    TimeProvider time)
{
    #region Private Fields

    private const int TitleLength = 80;

    #endregion

    #region Public Methods

    /// <summary>
    /// Forks <paramref name="threadId"/> at <paramref name="messageId"/> for <paramref name="userId"/>. Anyone who can
    /// read the conversation may fork it, since the fork is theirs alone and holds nothing they could not already
    /// read; row-level security hides every other conversation as not found. A reply is taken whole, to its last
    /// words, and not while the run writing it still works.
    /// </summary>
    public async Task<ConversationFork> Fork(Guid threadId, Guid messageId, Guid userId, CancellationToken cancellationToken)
    {
        ChatThread fork;
        int copied;

        await using (var work = await scope.Begin(cancellationToken))
        {
            var source = await threads.FindThread(threadId, cancellationToken);
            var at = source is null ? null : await messages.FindMessage(messageId, cancellationToken);

            if (source is null
                || at is not { Position: not null, ShelvedAt: null, Role: MessageRole.User or MessageRole.Assistant }
                || at.ThreadId != source.Id)
            {
                return new(ForkOutcome.NotFound);
            }

            if (source.Origin is ThreadOrigin.Delegation or ThreadOrigin.Initiative)
            {
                return new(ForkOutcome.ReadOnly);
            }

            if (await bots.FindMessageableBot(source.BotId, cancellationToken) is null)
            {
                return new(ForkOutcome.BotUnavailable);
            }

            if (at.RunId is { } writing && (await runs.FindActiveRun(source.Id, cancellationToken))?.Id == writing)
            {
                return new(ForkOutcome.Busy);
            }

            var shown = await messages.ListMessages(source.Id, cancellationToken);
            var end = shown.Where(message => SameReply(message, at)).Max(message => message.Position!.Value);
            var carried = Carry([.. shown.Where(message => message.Position <= end)]);

            if (carried.Count == 0)
            {
                return new(ForkOutcome.Empty);
            }

            var now = time.GetUtcNow();
            fork = new ChatThread
            {
                BotId = source.BotId,
                OwnerUserId = userId,
                AudienceUserId = userId,
                Title = Title(source, carried),
                Model = source.Model,
                ModelConnectionId = source.ModelConnectionId,
                ReasoningEffort = source.ReasoningEffort,
                LastActivityAt = now,
            };
            threads.Add(fork);
            await messages.AppendMessages(fork, carried, cancellationToken);
            copied = carried.Count;
            audit.Record(userId, "thread.forked", AuditTargets.Thread, fork.Id, null, null,
                AuditLog.Snapshot(new { fork.BotId, From = source.Id, At = at.Id, Messages = copied }));
            await work.Commit(cancellationToken);
        }

        signals.Publish(fork.SpaceId, userId, new UserSignal(UserSignalKinds.ThreadChanged, fork.Id, null));
        logger.LogInformation("Thread {ThreadId} was forked at message {MessageId} into {ForkId} with {Count} messages", threadId, messageId, fork.Id, copied);
        return new(ForkOutcome.Forked, fork);
    }

    #endregion

    #region Private Methods

    /// <summary>A reply is every message its run wrote; any other message is itself alone.</summary>
    private static bool SameReply(Message message, Message at) =>
        message.Id == at.Id || (at is { Role: MessageRole.Assistant, RunId: { } runId } && message.RunId == runId);

    /// <summary>
    /// The messages as the fork holds them, in order. A person's message keeps its parts. The assistant messages of
    /// one run become one reply. A message with nothing left to carry is left out.
    /// </summary>
    private static List<Message> Carry(IReadOnlyList<Message> shown)
    {
        List<Message> carried = [];
        Guid? lastRun = null;

        foreach (var message in shown)
        {
            if (message.Role is MessageRole.User)
            {
                lastRun = null;
                List<MessagePart> parts = [.. message.Parts.Where(part => part is not AnswerPart)];

                if (parts.Count > 0)
                {
                    carried.Add(Copy(message, parts));
                }
            }
            else if (message.Role is MessageRole.Assistant)
            {
                List<MessagePart> parts = [.. message.Parts.Where(part => part is TextPart or SourcePart or ImagePart or FilePart or QuotePart)];

                if (parts.Count == 0)
                {
                    continue;
                }

                if (message.RunId is { } runId && runId == lastRun && carried is [.., { Role: MessageRole.Assistant } reply])
                {
                    reply.Parts = [.. reply.Parts, .. parts];
                    reply.Model = message.Model ?? reply.Model;
                    reply.Tainted |= message.Tainted;
                    reply.CreatedAt = message.CreatedAt;
                    reply.EditedAt = message.EditedAt ?? reply.EditedAt;
                }
                else
                {
                    carried.Add(Copy(message, parts));
                }

                lastRun = message.RunId;
            }
        }

        return carried;
    }

    /// <summary>
    /// A copy that belongs to no run: who wrote it, when, and what a rule decided about it stay as they were. A
    /// message a rule kept from the bot is still kept from it.
    /// </summary>
    private static Message Copy(Message message, List<MessagePart> parts) =>
        new()
        {
            Role = message.Role,
            AuthorUserId = message.AuthorUserId,
            AuthorBotId = message.AuthorBotId,
            ScheduleId = message.ScheduleId,
            Withheld = message.Withheld,
            Tainted = message.Tainted,
            Parts = parts,
            Model = message.Model,
            CreatedAt = message.CreatedAt,
            EditedAt = message.EditedAt,
        };

    /// <summary>Named for what it was forked from: that conversation's title, or the first words a person said in it.</summary>
    private static string? Title(ChatThread source, List<Message> carried)
    {
        var named = source.Title
            ?? carried.Where(message => message.Role is MessageRole.User)
                .SelectMany(message => message.Parts.OfType<TextPart>())
                .Select(part => part.Text.Trim())
                .FirstOrDefault(text => text.Length > 0);
        return named is null ? null : ThreadService.Shorten($"Fork of {named[..Math.Min(named.Length, TitleLength)]}");
    }

    #endregion
}
