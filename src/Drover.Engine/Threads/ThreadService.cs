namespace Drover.Engine.Threads;

/// <summary>A thread, the run still working on it, if any, and what it has for the person who asked.</summary>
public sealed record ThreadView(ChatThread Thread, Guid? ActiveRunId, ThreadAttention? Attention = null)
{
    public ThreadRunTiming? LastRunTiming { get; init; }
}

/// <summary>One page of side chats and the stable position of the next older page.</summary>
public sealed record SideChatPageView(IReadOnlyList<ThreadView> Chats, DateTimeOffset? OlderActivityAt, Guid? OlderId);

/// <summary>What choosing a conversation's model came to: the models now, or why the choice was refused. Neither when the thread is not found.</summary>
public sealed record ModelChoice(ConversationModelChoice? Choice, string? Problem = null);

public enum ThreadDeletionOutcome
{
    Deleted,
    NotFound,
    Forbidden,
    Protected,
    Busy,
}

public enum ProjectMembershipOutcome
{
    Updated,
    NotFound,
    Forbidden,
}

/// <summary>What moving a conversation into or out of a project came to.</summary>
public sealed record ProjectMembershipChange(ProjectMembershipOutcome Outcome, ThreadView? Thread = null);

/// <summary>
/// Threads and their messages, as the caller may see them: row-level security shows a person their own threads and
/// the shared ones, so a thread that is not theirs simply is not found. Runs in the tenant scope the endpoint filter
/// opened, except marking a thread seen, which opens its own so the person's other screens are told after the commit.
/// </summary>
public sealed class ThreadService(
    ThreadRepository threads,
    ProjectRepository projects,
    MessageRepository messages,
    MessageReactionRepository reactions,
    BotRepository bots,
    RunRepository runs,
    RunEventRepository events,
    BotScheduleRepository schedules,
    MemoryForgetRepository forgets,
    PolicyService policies,
    TenantScope scope,
    RunScopes runScopes,
    MemoryFeed memoryFeed,
    UserSignalHub signals,
    ConversationModels models,
    SandboxRepository sandboxes,
    FileRepository files,
    UploadCleanup uploadCleanup,
    AuditLog audit,
    ILogger<ThreadService> logger,
    TimeProvider time,
    IOptions<DeploymentPolicyOptions> deployment,
    RuleSuggestionRepository suggestions)
{
    #region Private Fields

    private static readonly string[] toolEventTypes =
    [
        RunEventTypes.ToolRequested,
        RunEventTypes.ToolApprovalRequested,
        RunEventTypes.ToolApproved,
        RunEventTypes.ToolDenied,
        RunEventTypes.ToolStarted,
        RunEventTypes.ToolOutput,
        RunEventTypes.ToolCompleted,
        RunEventTypes.DelegationStarted,
        RunEventTypes.DelegationCompleted,
    ];

    // A delegated bot's work is shown inside the call that handed it over, so its words and how its run went come
    // with its calls. The root's own words are the thread's messages.
    private static readonly string[] delegatedEventTypes =
    [
        .. toolEventTypes,
        RunEventTypes.MessageCompleted,
        RunEventTypes.RunQueued,
        RunEventTypes.RunStarted,
        RunEventTypes.RunWaiting,
        RunEventTypes.RunCompleted,
        RunEventTypes.RunFailed,
        RunEventTypes.RunCancelled,
    ];

    // The per-list bound until the conversation list is paged (#1216); rows past the newest of these are not
    // reachable yet. Not a deployment rule and not removed here because the paging change owns this call site.
    private const int ListLimit = 200;

    private const int SideChatPageSize = 30;

    private const int MaxTitleLength = 500;

    #endregion

    #region Public Methods

    /// <summary>The caller's own unarchived conversations across bots in the space, newest activity first.</summary>
    public async Task<List<ThreadView>> ListOwnedThreads(Guid userId, CancellationToken cancellationToken)
    {
        var found = await threads.ListOwnedThreads(userId, ListLimit, cancellationToken);
        var active = await runs.ListActiveRunIds([.. found.Select(thread => thread.Id)], cancellationToken);
        return await WithAttention(
            [.. found.Select(thread => new ThreadView(thread, active.TryGetValue(thread.Id, out var runId) ? runId : null))],
            userId,
            cancellationToken);
    }

    /// <summary>
    /// The caller's threads with one bot, newest activity first, each with what it has for them. Null when the bot
    /// does not exist here.
    /// </summary>
    public async Task<List<ThreadView>?> ListThreads(Guid botId, Guid userId, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is null)
        {
            return null;
        }

        var found = await threads.ListThreadsForBot(botId, ListLimit, cancellationToken);
        var active = await runs.ListActiveRunIds([.. found.Select(thread => thread.Id)], cancellationToken);
        return await WithAttention(
            [.. found.Select(thread => new ThreadView(thread, active.TryGetValue(thread.Id, out var runId) ? runId : null))],
            userId,
            cancellationToken);
    }

    /// <summary>
    /// One newest-first page of the caller's side chats with one bot. Null when the bot does not exist here.
    /// </summary>
    public async Task<SideChatPageView?> ListSideChats(
        Guid botId,
        Guid userId,
        DateTimeOffset? beforeActivityAt,
        Guid? beforeId,
        CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is null)
        {
            return null;
        }

        var found = await threads.ListSideChatsForBot(
            botId,
            beforeActivityAt,
            beforeId,
            SideChatPageSize + 1,
            cancellationToken);
        var hasOlder = found.Count > SideChatPageSize;
        var page = hasOlder ? found[..SideChatPageSize] : found;
        var active = await runs.ListActiveRunIds([.. page.Select(thread => thread.Id)], cancellationToken);
        var views = await WithAttention(
            [.. page.Select(thread => new ThreadView(thread, active.TryGetValue(thread.Id, out var runId) ? runId : null))],
            userId,
            cancellationToken);
        var older = hasOlder ? page[^1] : null;
        return new(views, older?.LastActivityAt, older?.Id);
    }

    /// <summary>
    /// The caller's visible threads in one project, newest activity first, each with what it has for them. Null when
    /// the project does not exist here.
    /// </summary>
    public async Task<List<ThreadView>?> ListThreadsForProject(Guid projectId, Guid userId, CancellationToken cancellationToken)
    {
        if (await projects.FindProject(projectId, cancellationToken) is null)
        {
            return null;
        }

        var found = await threads.ListThreadsForProject(projectId, ListLimit, cancellationToken);
        var active = await runs.ListActiveRunIds([.. found.Select(thread => thread.Id)], cancellationToken);
        return await WithAttention(
            [.. found.Select(thread => new ThreadView(thread, active.TryGetValue(thread.Id, out var runId) ? runId : null))],
            userId,
            cancellationToken);
    }

    private async Task<bool> AcceptsBot(Guid projectId, Guid botId, CancellationToken cancellationToken)
    {
        var project = await projects.LockProjectForShare(projectId, cancellationToken);
        return project is not null && (project.BotIds.Count == 0 || project.BotIds.Contains(botId));
    }

    /// <summary>A new private thread with the bot, owned by the caller. Null when the bot or project cannot be used.</summary>
    public async Task<ChatThread?> Create(
        Guid botId,
        string? title,
        Guid ownerUserId,
        CancellationToken cancellationToken,
        Guid? projectId = null)
    {
        if (await bots.FindMessageableBot(botId, cancellationToken) is null)
        {
            return null;
        }

        if (projectId is { } targetProjectId && !await AcceptsBot(targetProjectId, botId, cancellationToken))
        {
            return null;
        }

        var thread = new ChatThread
        {
            BotId = botId,
            ProjectId = projectId,
            OwnerUserId = ownerUserId,
            AudienceUserId = ownerUserId,
            Title = Shorten(title),
            LastActivityAt = time.GetUtcNow(),
        };
        threads.Add(thread);
        return thread;
    }

    /// <summary>
    /// Moves a conversation into a project of the same space, or out of its project when
    /// <paramref name="projectId"/> is null. Only the conversation's owner may move it; another member gets forbidden
    /// on a shared conversation, and row-level security hides private conversations of other people as not found.
    /// </summary>
    public async Task<ProjectMembershipChange> SetProject(
        Guid threadId,
        Guid? projectId,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (await threads.FindThread(threadId, cancellationToken) is not { } existing)
        {
            return new(ProjectMembershipOutcome.NotFound);
        }

        if (existing.OwnerUserId != userId)
        {
            return new(ProjectMembershipOutcome.Forbidden);
        }

        if (projectId is { } targetProjectId && !await AcceptsBot(targetProjectId, existing.BotId, cancellationToken))
        {
            return new(ProjectMembershipOutcome.NotFound);
        }

        if (await threads.GetThreadForUpdate(threadId, cancellationToken) is not { } thread)
        {
            return new(ProjectMembershipOutcome.NotFound);
        }

        thread.ProjectId = projectId;
        return new(ProjectMembershipOutcome.Updated, await WithAttention(thread, userId, cancellationToken));
    }

    /// <summary>
    /// Makes a shared thread private to its owner. Every live sandbox is retired in this same transaction, before
    /// the audience narrows: a copy was allowed because the whole space could see the conversation, and that is no
    /// longer true. Nothing on the sandbox says which conversation wrote it, so every live sandbox of the space is
    /// retired. The retirement holds the space's copy fence, so a copy still in flight re-checks the audience before
    /// it writes. False when the caller is not the owner, or the thread is not there. A thread that is already
    /// private is left as it is.
    /// </summary>
    public async Task<bool> MakePrivate(Guid threadId, Guid userId, CancellationToken cancellationToken)
    {
        await using var work = await scope.Begin(cancellationToken);
        var thread = await threads.FindThread(threadId, cancellationToken);

        if (thread is null || thread.OwnerUserId != userId)
        {
            return false;
        }

        if (thread.AudienceUserId == Audience.Everyone)
        {
            await sandboxes.RetireLive(time.GetUtcNow(), cancellationToken);

            if (!await threads.MakePrivate(threadId, userId, cancellationToken))
            {
                return false;
            }
        }

        await work.Commit(cancellationToken);
        return true;
    }

    /// <summary>
    /// Deletes a private conversation owned by <paramref name="userId"/> when no run is active on it, records a
    /// durable forget request in the same transaction whenever the deployment policy permits a memory service, and
    /// tells the active memory provider after the commit with no tenant transaction open. False when the conversation
    /// is missing, shared, delegated, not owned by the caller, or busy.
    /// </summary>
    public async Task<bool> Delete(Guid threadId, Guid userId, CancellationToken cancellationToken) =>
        await DeleteConversation(threadId, userId, sideChatOnly: false, cancellationToken)
            is ThreadDeletionOutcome.Deleted;

    /// <summary>Deletes an owned private side chat and its history while retaining usage records.</summary>
    public Task<ThreadDeletionOutcome> DeleteSideChat(Guid threadId, Guid userId, CancellationToken cancellationToken) =>
        DeleteConversation(threadId, userId, sideChatOnly: true, cancellationToken);

    /// <summary>
    /// The caller's main thread with the bot, made now when they have none: private to them, with no title. Null
    /// when the bot does not exist here, or when there is no main thread yet and the bot cannot be talked to.
    /// </summary>
    public async Task<ThreadView?> OpenMainThread(Guid botId, Guid ownerUserId, CancellationToken cancellationToken)
    {
        if (await bots.FindBot(botId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var main = await threads.FindMainThread(botId, ownerUserId, cancellationToken);

        if (main is null)
        {
            if (bot.Status is not BotStatus.Active)
            {
                return null;
            }

            // Whether this request stored it or a racing one did, the row is there to read now.
            await threads.AddMainThread(botId, ownerUserId, time.GetUtcNow(), cancellationToken);
            main = await threads.FindMainThread(botId, ownerUserId, cancellationToken);
        }

        return main is null ? null : await WithAttention(main, ownerUserId, cancellationToken);
    }

    public async Task<ThreadView?> FindThread(Guid threadId, Guid userId, CancellationToken cancellationToken)
    {
        var thread = await threads.FindThread(threadId, cancellationToken);
        return thread is null ? null : await WithAttention(thread, userId, cancellationToken);
    }

    /// <summary>
    /// Marks the thread seen by the caller as far as its newest message, then tells their other screens. False when
    /// the caller may not see the thread.
    /// </summary>
    public async Task<bool> MarkSeen(Guid threadId, Guid userId, CancellationToken cancellationToken)
    {
        ChatThread? thread;

        await using (var work = await scope.Begin(cancellationToken))
        {
            thread = await threads.FindThread(threadId, cancellationToken);

            if (thread is null)
            {
                return false;
            }

            await threads.MarkSeen(thread, userId, time.GetUtcNow(), cancellationToken);
            await work.Commit(cancellationToken);
        }

        signals.Publish(thread.SpaceId, userId, new UserSignal(UserSignalKinds.ThreadSeen, thread.Id, null));
        return true;
    }

    /// <summary>
    /// The thread's messages, or null when the caller may not see the thread: the conversation in order, then the
    /// messages still pending in the order they were sent.
    /// </summary>
    public async Task<IReadOnlyList<Message>?> ListMessages(Guid threadId, CancellationToken cancellationToken) =>
        await threads.FindThread(threadId, cancellationToken) is null
            ? null
            : [.. await messages.ListMessages(threadId, cancellationToken), .. await messages.ListPendingMessages(threadId, cancellationToken)];

    /// <summary>
    /// One page of the thread's messages, or null when the caller may not see the thread or the message a cursor names
    /// is not in the conversation shown. The cursors are message ids, never positions: a deletion renumbers every
    /// message after it, and an id still names the same message. With <paramref name="from"/>, the conversation from
    /// that message on; with <paramref name="around"/>, from the turn that message stands in on; otherwise at least
    /// <paramref name="limit"/> messages before <paramref name="before"/>, from the person's message that opens the
    /// first turn among them. A page reaches back at most <see cref="ConversationPages.MostMessages"/> messages for its
    /// turn. Every page that reaches the end of the conversation ends with the messages still pending.
    /// </summary>
    public async Task<MessagePage?> ListMessagePage(
        Guid threadId,
        Guid? before,
        Guid? from,
        Guid? around,
        int limit,
        CancellationToken cancellationToken)
    {
        if (await threads.FindThread(threadId, cancellationToken) is null)
        {
            return null;
        }

        var page = (from, around) switch
        {
            ({ } fromId, _) => await messages.ListFrom(threadId, fromId, cancellationToken),
            (_, { } aroundId) => await messages.ListAround(threadId, aroundId, ConversationPages.MostMessages, cancellationToken),
            _ => await messages.ListPage(
                threadId,
                before,
                Math.Clamp(limit, 1, ConversationPages.MostMessages),
                ConversationPages.MostMessages,
                cancellationToken),
        };
        return page is null || before is not null
            ? page
            : page with { Messages = [.. page.Messages, .. await messages.ListPendingMessages(threadId, cancellationToken)] };
    }

    /// <summary>
    /// The people a thread can reach: its owner for a private thread, every member of the space for a shared one.
    /// Runs in the tenant scope the caller opened.
    /// </summary>
    public async Task<IReadOnlyList<Guid>> Readers(Guid threadId, CancellationToken cancellationToken) =>
        await threads.FindThread(threadId, cancellationToken) switch
        {
            null => [],
            { AudienceUserId: var audience } when audience != Audience.Everyone => [audience],
            { SpaceId: var spaceId } => await threads.ListMemberUserIds(spaceId, cancellationToken),
        };

    /// <summary>
    /// How each reaction key stands on these messages, for the person reading them, in one query for all of them.
    /// Runs in the tenant scope the caller opened.
    /// </summary>
    public async Task<IReadOnlyDictionary<Guid, IReadOnlyList<ReactionSummary>>> ListReactions(
        IReadOnlyList<Message> sent,
        Guid readerId,
        CancellationToken cancellationToken) =>
        MessageReactionService.SummarizeByMessage(
            await reactions.ListForMessages([.. sent.Select(message => message.Id)], cancellationToken),
            readerId);

    /// <summary>
    /// The suggestions these messages carry for <paramref name="userId"/>, read in the tenant scope the caller already
    /// opened. Nobody else's are returned. Callers outside that scope use <see cref="RuleSuggestions.Briefs"/>.
    /// </summary>
    public async Task<IReadOnlyDictionary<Guid, RuleSuggestionResponse>> SuggestionBriefs(
        IReadOnlyList<Message> sent,
        Guid userId,
        CancellationToken cancellationToken)
    {
        if (sent.Count == 0)
        {
            return new Dictionary<Guid, RuleSuggestionResponse>();
        }

        var found = await suggestions.ListForMessages([.. sent.Select(message => message.Id)], userId, cancellationToken);
        return RuleSuggestions.ToBriefs(found);
    }

    /// <summary>The versions of each place in the thread that has more than one, by the id of every version.</summary>
    public Task<IReadOnlyDictionary<Guid, IReadOnlyList<Guid>>> ListVersions(Guid threadId, CancellationToken cancellationToken) =>
        messages.ListVersions(threadId, cancellationToken);

    /// <summary>The versions of each place one of <paramref name="shown"/> stands in that has more than one.</summary>
    public Task<IReadOnlyDictionary<Guid, IReadOnlyList<Guid>>> ListVersions(
        Guid threadId,
        IReadOnlyList<Message> shown,
        CancellationToken cancellationToken) =>
        messages.ListVersions(threadId, [.. shown.Where(message => message.Position is not null)], cancellationToken);

    /// <summary>Only the principal can promote a queued message into the current run.</summary>
    public async Task<Guid?> SteerableRun(IReadOnlyList<Message> shown, Guid userId, CancellationToken cancellationToken)

    {
        var pending = shown.FirstOrDefault(message => MayPromote(message, userId));
        return pending is not null && await runs.FindActiveRun(pending.ThreadId, cancellationToken) is { CancelRequestedAt: null } active
            && active.PrincipalUserId == userId ? active.Id : null;
    }


    public static bool MayPromote(Message message, Guid userId) =>
        message.AuthorUserId == userId && message is
        {
            Role: MessageRole.User,
            Position: null,
            RunId: null,
            ScheduleId: null,
            Mark: null,
            Withheld: false,
            ShelvedAt: null,
            DeletedAt: null,
            Steers: false,
        };

    /// <summary>The person each run that wrote one of the messages acts for, by run.</summary>
    public async Task<Dictionary<Guid, Guid>> ListRunPrincipals(IReadOnlyList<Message> sent, CancellationToken cancellationToken) =>
        sent.Any(message => message.RunId is not null)
            ? await runs.ListPrincipals([.. sent.Select(message => message.RunId).OfType<Guid>().Distinct()], cancellationToken)
            : [];

    /// <summary>
    /// The time of each schedule that sent one of these messages and still exists, by schedule id, so the conversation
    /// can say which schedule sent it.
    /// </summary>
    public async Task<Dictionary<Guid, string>> ListScheduleCrons(IReadOnlyList<Message> sent, CancellationToken cancellationToken) =>
        sent.Any(message => message.ScheduleId is not null)
            ? await schedules.ListCrons([.. sent.Select(message => message.ScheduleId).OfType<Guid>().Distinct()], cancellationToken)
            : [];

    /// <summary>
    /// What the thread's runs did with their tools, as their logs hold it, or null when the caller may not see the
    /// thread: each run's tool and delegation events oldest first, the runs oldest first. With them come the events of
    /// the runs those delegations started, at any depth: their tool and delegation events, their messages, and their
    /// status, so the work handed over reads as it did live. Arguments, output, and results in them were redacted
    /// before they were stored. A delegated run's thread has the root thread's audience, so row-level security lets
    /// exactly the same people read both. A thread a delegation made has no root run: its runs are children, and what
    /// they did and handed further down is listed the same way, from them.
    /// </summary>
    /// <param name="threadId">The thread.</param>
    /// <param name="rootRunIds">
    /// Only these root runs and what they handed down; ids that are not the thread's root runs are passed over. Null
    /// for every run. A thread a delegation made has no root run and is always listed whole.
    /// </param>
    /// <param name="cancellationToken">Stops the read.</param>
    public async Task<IReadOnlyList<RunEvent>?> ListToolEvents(
        Guid threadId,
        IReadOnlyCollection<Guid>? rootRunIds,
        CancellationToken cancellationToken) =>
        await threads.FindThread(threadId, cancellationToken) switch
        {
            null => null,
            { Origin: ThreadOrigin.Delegation } => await events.ListEventsBelowThread(threadId, toolEventTypes, delegatedEventTypes, cancellationToken),
            _ => await events.ListEventsOfTrees(
                rootRunIds is null
                    ? await runs.ListRootRunIds(threadId, cancellationToken)
                    : await runs.ListRootRunIds(threadId, rootRunIds, cancellationToken),
                toolEventTypes,
                delegatedEventTypes,
                cancellationToken),
        };

    /// <summary>Every run's tool events, as <see cref="ListToolEvents(Guid, IReadOnlyCollection{Guid}?, CancellationToken)"/> lists them.</summary>
    public Task<IReadOnlyList<RunEvent>?> ListToolEvents(Guid threadId, CancellationToken cancellationToken) =>
        ListToolEvents(threadId, null, cancellationToken);

    /// <summary>
    /// The thread's running summary, or null when the caller may not see the thread. A side chat has none, and a main
    /// thread has none until the first one is written.
    /// </summary>
    public async Task<ConversationSummary?> GetSummary(Guid threadId, CancellationToken cancellationToken) =>
        await threads.FindThread(threadId, cancellationToken) switch
        {
            null => null,
            { IsMain: true, Summary: { } text } thread =>
                new ConversationSummary(text, thread.SummaryThroughPosition ?? 0, thread.SummaryUpdatedAt, ServerWrites),
            _ => new ConversationSummary(null, 0, null, ServerWrites),
        };

    private bool ServerWrites => deployment.Value.Rules.AllowConversationSummaries;

    /// <summary>The models the conversation may answer with, or null when the caller may not see the thread.</summary>
    public async Task<ConversationModelChoice?> GetModels(
        Guid threadId,
        bool allConnections,
        CancellationToken cancellationToken) =>
        await threads.FindThread(threadId, cancellationToken) is { } thread && await bots.FindBot(thread.BotId, cancellationToken) is { } bot
            ? await DescribeModels(thread, bot, allConnections, cancellationToken)
            : null;

    /// <summary>
    /// Makes the conversation answer with <paramref name="model"/> from its next run, for anyone who may write in it.
    /// The bot's own model, or none, keeps the bot's. A model the bot may not use is refused with the reason. The
    /// request is the whole wanted state: the effort and web search replace whatever the conversation had, null
    /// following the bot, and a model, effort and web search that are all null go back to the bot's own. An effort or
    /// web search the model that will answer does not have is refused.
    /// </summary>
    public async Task<ModelChoice> ChooseModel(
        Guid threadId,
        string? model,
        Guid? modelConnectionId,
        string? reasoningEffort,
        string? webSearch,
        bool allConnections,
        CancellationToken cancellationToken)
    {
        if (await threads.GetThreadForUpdate(threadId, cancellationToken) is not { } thread
            || await bots.FindBot(thread.BotId, cancellationToken) is not { } bot)
        {
            return new ModelChoice(null);
        }

        var connectionId = modelConnectionId ?? bot.ModelConnectionId;
        var chosen = string.IsNullOrWhiteSpace(model)
            || model.Trim() == bot.Model && connectionId == bot.ModelConnectionId
                ? null
                : model.Trim();
        var storedCrossProvider = thread.ModelConnectionId is { } storedConnectionId
            && storedConnectionId != bot.ModelConnectionId;
        var requestedCrossProvider = chosen is not null && connectionId != bot.ModelConnectionId;

        if ((storedCrossProvider || requestedCrossProvider)
            && await runs.FindActiveRun(threadId, cancellationToken) is not null)
        {
            return new ModelChoice(null, "Wait for this reply to finish before changing its model provider.");
        }

        if (chosen is { Length: > BotService.MaxModelLength })
        {
            return new ModelChoice(null, $"A model's name is at most {BotService.MaxModelLength} characters.");
        }

        if (chosen is not null
            && await models.FindProblem(bot, connectionId, chosen, allConnections, cancellationToken) is { } problem)
        {
            return new ModelChoice(null, problem);
        }

        var effort = reasoningEffort?.Trim();

        var (optionsProblem, written) = await models.CheckOptions(
            chosen is null ? bot.ModelConnectionId : connectionId,
            chosen ?? bot.Model,
            effort,
            webSearch,
            cancellationToken);
        if (optionsProblem is not null)
        {
            return new ModelChoice(null, optionsProblem);
        }

        thread.Model = chosen;
        thread.ModelConnectionId = chosen is not null && allConnections && modelConnectionId is not null
            ? connectionId
            : null;
        thread.ReasoningEffort = written;
        thread.WebSearch = webSearch;
        return new ModelChoice(await DescribeModels(thread, bot, allConnections, cancellationToken));
    }

    public static string? Shorten(string? title) =>
        string.IsNullOrWhiteSpace(title) ? null : title.Trim()[..Math.Min(title.Trim().Length, MaxTitleLength)];

    #endregion

    #region Private Methods

    private async Task<ThreadDeletionOutcome> DeleteConversation(
        Guid threadId,
        Guid userId,
        bool sideChatOnly,
        CancellationToken cancellationToken)
    {
        MemoryForgetRequest? forget = null;
        EffectivePolicy? policy = null;
        Guid spaceId;
        IReadOnlyList<StoredFile> removedFiles = [];

        await using (var work = await scope.Begin(cancellationToken))
        {
            var thread = await threads.GetThreadForUpdate(threadId, cancellationToken);

            if (thread is null)
            {
                return ThreadDeletionOutcome.NotFound;
            }

            if (thread.OwnerUserId != userId || thread.AudienceUserId != userId)
            {
                return ThreadDeletionOutcome.Forbidden;
            }

            if (thread.Origin is ThreadOrigin.Delegation || (sideChatOnly && thread.IsMain))
            {
                return ThreadDeletionOutcome.Protected;
            }

            if (await runs.FindActiveRun(threadId, cancellationToken) is not null)
            {
                return ThreadDeletionOutcome.Busy;
            }

            spaceId = thread.SpaceId;

            if (memoryFeed.IsAllowed)
            {
                forget = new MemoryForgetRequest
                {
                    Kind = MemoryForgetKind.Conversation,
                    PersonId = thread.OwnerUserId,
                    BotId = thread.BotId,
                    ThreadId = thread.Id,
                    CreatedAt = time.GetUtcNow(),
                };
                forgets.Add(forget);
                policy = await policies.GetEffective(thread.SpaceId, cancellationToken);
            }

            removedFiles = await threads.Delete(threadId, keepUsage: sideChatOnly, cancellationToken);
            if (sideChatOnly)
            {
                if (removedFiles.Count > 0)
                {
                    await files.ReleaseBytes(spaceId, removedFiles.Sum(file => file.Size), cancellationToken);
                }

                audit.Record(userId, "thread.deleted", AuditTargets.Thread, thread.Id, null, null,
                    AuditLog.Snapshot(new { thread.BotId, Files = removedFiles.Count }));
            }

            await work.Commit(cancellationToken);
        }

        if (sideChatOnly)
        {
            signals.Publish(spaceId, userId, new UserSignal(UserSignalKinds.ThreadChanged, threadId, null));
            await RemoveStoredSideChatFiles(spaceId, removedFiles);
        }

        if (forget is not null && memoryFeed.IsActive)
        {
            await memoryFeed.TryForget(runScopes, forget, policy!, cancellationToken);
        }

        return ThreadDeletionOutcome.Deleted;
    }

    private async Task RemoveStoredSideChatFiles(Guid spaceId, IReadOnlyList<StoredFile> removedFiles)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        foreach (var file in removedFiles)
        {
            if (timeout.IsCancellationRequested)
            {
                break;
            }

            try
            {
                await uploadCleanup.Finish(spaceId, file.AudienceUserId, file.Id, timeout.Token);
            }
            catch (Exception exception)
            {
                logger.LogWarning(exception, "Stored bytes for file {FileId} remain queued for deletion",
                    file.Id);
            }
        }
    }

    // A choice the bot may no longer use is not shown as chosen: its runs answer with the bot's own model.
    private async Task<ConversationModelChoice> DescribeModels(
        ChatThread thread,
        Bot bot,
        bool allConnections,
        CancellationToken cancellationToken)
    {
        var own = await models.ListAllowed(bot, cancellationToken);
        var answering = await models.SelectionFor(thread, bot, cancellationToken);
        var botModelName = own.FirstOrDefault(entry => entry.Model == bot.Model)?.DisplayName ?? bot.Model;
        var chosen = answering == new ConversationModelSelection(bot.ModelConnectionId, bot.Model) ? null : answering.Model;

        if (!allConnections)
        {
            var options = own.Select(entry => new ConversationModelOption(entry.Model, entry.DisplayName)).ToList();

            if (chosen is not null && answering.ConnectionId != bot.ModelConnectionId)
            {
                var current = (await models.ListAllowedAcrossConnections(bot, cancellationToken))
                    .FirstOrDefault(candidate => candidate.Entry.ModelConnectionId == answering.ConnectionId
                        && candidate.Entry.Model == answering.Model);

                if (current is null)
                {
                    chosen = null;
                }
                else
                {
                    options.RemoveAll(option => option.Model == answering.Model);
                    chosen = answering.Model == bot.Model
                        ? UniqueLegacyValue(answering.ConnectionId, options)
                        : answering.Model;
                    options.Add(new(chosen, $"{current.Entry.DisplayName} ({current.Provider})"));
                }
            }

            return new ConversationModelChoice(
                bot.Model,
                botModelName,
                chosen,
                options);
        }

        var allowed = await models.ListAllowedAcrossConnections(bot, cancellationToken);
        var starred = await models.ListFavorites(cancellationToken);
        var unavailable = await models.ListUnavailable(cancellationToken);
        return new ConversationModelChoice(
            bot.Model,
            botModelName,
            chosen,
            [.. allowed.Select(candidate => ConversationModels.ToOption(candidate, starred))],
            bot.ModelConnectionId,
            chosen is null ? null : answering.ConnectionId,
            thread.ReasoningEffort,
            thread.WebSearch,
            bot.ModelSettings.ReasoningEffort,
            Words.Of(bot.ModelSettings.WebSearch))
        {
            Unavailable = [.. unavailable.Select(connection => connection.ToResponse())],
        };
    }

    private static string UniqueLegacyValue(Guid connectionId, IReadOnlyCollection<ConversationModelOption> options)
    {
        var value = $"connection-{connectionId:N}";

        while (options.Any(option => option.Model == value))
        {
            value = $"_{value}";
        }

        return value;
    }

    private async Task<ThreadView> WithAttention(ChatThread thread, Guid userId, CancellationToken cancellationToken)
    {
        var active = await runs.FindActiveRun(thread.Id, cancellationToken);
        var finished = active is null
            ? await runs.FindLastFinishedRun(thread.Id, thread.BotId, cancellationToken)
            : null;
        var view = new ThreadView(thread, active?.Id)
        {
            LastRunTiming = finished is { FinishedAt: { } at }
                ? new(finished.Id, finished.Status.ToWireName(), finished.StartedAt, at)
                : null,
        };
        return (await WithAttention([view], userId, cancellationToken))[0];
    }

    private async Task<List<ThreadView>> WithAttention(List<ThreadView> views, Guid userId, CancellationToken cancellationToken)
    {
        var facts = await threads.ListFacts([.. views.Select(view => view.Thread.Id)], userId, cancellationToken);
        return [.. views.Select(view => view with { Attention = facts[view.Thread.Id].ToAttention() })];
    }

    #endregion
}
