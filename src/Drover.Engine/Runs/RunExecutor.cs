namespace Drover.Engine.Runs;

/// <summary>
/// Executes one claimed run to the point where it ends or waits. It reads what the run needs in one short
/// transaction, as the run's own person in the run's own space, so row-level security applies to a worker exactly as
/// it does to a request; then it runs the agent with no transaction open, writing events, usage, and status in short
/// transactions of their own. Nothing here is needed after a restart: a run taken over from a dead worker starts
/// from the rows the dead one left.
/// </summary>
public sealed partial class RunExecutor(
    RunScopes scopes,
    IAgentRuntime runtime,
    ModelProviderCatalog catalog,
    IEnumerable<BuiltinTool> builtins,
    IEnumerable<IToolSource> toolSources,
    RunEventHub hub,
    RunSignal signal,
    UserSignalHub signals,
    PushNotifier push,
    ConversationSummarizer summarizer,
    MemoryFeed memoryFeed,
    ModelCredentials credentials,
    IFileStore fileStore,
    IEnumerable<SandboxBroker> sandboxBrokers,
    SandboxAvailability sandboxAvailability,
    ConnectorHub connectorHub,
    ScreenPreviews previews,
    IOptions<RunOptions> options,
    IOptions<DeploymentPolicyOptions> deployment,
    FindDecisionModel findDecisionModel,
    RuleSuggestions suggestions,
    TimeProvider time,
    ILoggerFactory loggers)
{
    #region Private Fields

    private const string HumanHandoffGuidance =
        "Proceed with the information and permissions you have. Ask for human intervention only through the private secret input, screen takeover, or new bot confirmation tools.";

    private static readonly string[] stepEventTypes =
        [RunEventTypes.StepStarted, RunEventTypes.StepDiscarded, RunEventTypes.MessageCompleted];

    /// <summary>How long <c>sys.claim_runs</c> and a renewal lease a run for.</summary>
    private static readonly TimeSpan leaseDuration = TimeSpan.FromSeconds(45);

    /// <summary>The most recently used tools read for a run; more than any run lists past its limit.</summary>
    private const int MaxRecentTools = 50;

    /// <summary>How much of the person's message picks likely tools. The start of a message says what it is about.</summary>
    private const int MaxToolQueryCharacters = 1_000;

    private static readonly string[] toolEventTypes = [RunEventTypes.ToolRequested, RunEventTypes.ToolCompleted];

    private static readonly string[] approvalEventTypes = [RunEventTypes.ToolApprovalRequested, RunEventTypes.RunWaiting];

    private readonly ILogger logger = loggers.CreateLogger<RunExecutor>();

    #endregion

    #region Public Methods

    /// <summary>
    /// Runs the claimed run as <paramref name="workerId"/>. <paramref name="stopping"/> is the server shutting down:
    /// the run is left as it is and its lease released, so the next server takes it over at once. A completed run is
    /// followed by a bounded post-run memory feed call (when a memory service is active) and, on a main thread, the
    /// thread's summary, once the run has ended and its person has been told.
    /// </summary>
    public async Task Execute(ClaimedRun claimed, string workerId, CancellationToken stopping)
    {
        var tenant = scopes.For(claimed.SpaceId, claimed.PrincipalUserId);
        var loaded = await LoadOrGiveUp(tenant, claimed.RunId, workerId, stopping);

        if (loaded is null)
        {
            // Row-level security shows a run only inside its own space, so a worker handed an id from elsewhere finds nothing.
            logger.LogWarning("Run {RunId} is not this worker's to execute in space {SpaceId}", claimed.RunId, claimed.SpaceId);
            return;
        }

        if (await ExecuteLoaded(loaded, tenant, workerId, stopping))
        {
            var remember = memoryFeed.Remember(tenant, loaded.Run, stopping);
            var summarize = loaded.Thread is { IsMain: true }
                ? summarizer.Summarize(tenant, loaded.Run, stopping)
                : Task.CompletedTask;
            await Task.WhenAll(remember, summarize);
        }
    }

    #endregion

    #region Executing

    /// <summary>Executes a loaded run until it ends or waits. True when it completed.</summary>
    private async Task<bool> ExecuteLoaded(LoadedRun loaded, RunTenant tenant, string workerId, CancellationToken stopping)
    {
        loaded = await WithReadyCredential(loaded, stopping);
        await using var session = NewSession(loaded, tenant, workerId);

        try
        {
            return await ExecuteSession(session, loaded, stopping, stopping) is RunStatus.Completed;
        }
        catch (LeaseLostException)
        {
            logger.LogWarning("Run {RunId} was taken over by another worker; this one stops without writing", loaded.Run.Id);
            return false;
        }
    }

    /// <summary>
    /// Executes a run whose session is open, watching its row while it works. Returns the status it ended or waits
    /// with, or null when it was left as it is for another execution to take up.
    /// </summary>
    private async Task<RunStatus?> ExecuteSession(RunSession session, LoadedRun loaded, CancellationToken stopping, CancellationToken serverStopping)
    {
        // What the log already says about a call is not said again: a call an earlier execution saw through keeps
        // one tool.requested and one tool.completed, however the runtime reports it this time.
        foreach (var callId in loaded.RequestedCalls)
        {
            session.MarkRequested(callId);

            if (!loaded.UnsettledCalls.Contains(callId))
            {
                session.MarkSettled(callId);
            }
        }

        session.Writer.LeaseLost = session.LoseLease;
        using var executing = signal.Executing(loaded.Run.Id, session.CancelByUser);
        using var watchStop = new CancellationTokenSource();
        var watching = Watch(session, watchStop.Token);

        try
        {
            return await Run(session, loaded, stopping, serverStopping);
        }
        finally
        {
            await watchStop.CancelAsync();
            await watching;
        }
    }

    #endregion

    #region Loading

    /// <summary>
    /// Loads the run, or deals with a run that cannot be loaded. A load that throws would otherwise leave the run
    /// leased, be claimed again when the lease lapses, and throw again, for ever, with its thread refusing every new
    /// message. So a failed load still honours a cancel request, and fails the run once it is out of attempts.
    /// </summary>
    private async Task<LoadedRun?> LoadOrGiveUp(RunTenant tenant, Guid runId, string workerId, CancellationToken stopping)
    {
        try
        {
            return await tenant.Transact(services => Load(services, runId, workerId, stopping), stopping);
        }
        catch (Exception failure) when (failure is not OperationCanceledException)
        {
            logger.LogError(failure, "Run {RunId} could not be loaded", runId);
            await EndAfterLoadFailure(tenant, runId, workerId);
            throw;
        }
    }

    private async Task EndAfterLoadFailure(RunTenant tenant, Guid runId, string workerId)
    {
        var run = await tenant.Transact(
            services => services.GetRequiredService<RunRepository>().FindRun(runId, CancellationToken.None),
            CancellationToken.None);
        if (run is not { Status: RunStatus.Running } || run.LeaseOwner != workerId)
        {
            return;
        }

        var fence = new RunFence(workerId, run.Attempt);
        var ended = await tenant.Transact(
            services => GiveUpIfDue(services, runId, fence), CancellationToken.None);
        if (ended is { } over)
        {
            AnnounceRunEnd(over.Run);
            ScreenStarted(over.Next);
        }
    }

    private async Task<(Run Run, QueuedRun? Next)?> GiveUpIfDue(IServiceProvider services, Guid runId, RunFence fence)
    {
        var run = await services.GetRequiredService<RunRepository>().GetRunForUpdate(runId, CancellationToken.None);

        if (run is null || !IsHeld(run, fence))
        {
            return null;
        }

        if (run.CancelRequestedAt is not null)
        {
            return (run, await End(services, run, RunStatus.Cancelled, RunReasons.CancelledByUser, null));
        }

        if (run.Attempt + 1 >= options.Value.MaxAttempts)
        {
            var error = new RunError("internal", "The run could not be started. The server log has the details.");
            return (run, await End(services, run, RunStatus.Failed, null, error));
        }

        return null;
    }

    /// <summary>
    /// Ends a run from its bare row, for the cases where no session could be built. The event that reports it is
    /// written when the run's person can still see the thread; the status is set either way.
    /// </summary>
    private async Task<QueuedRun?> End(IServiceProvider services, Run run, RunStatus status, string? reason, RunError? error)
    {
        var threads = services.GetRequiredService<ThreadRepository>();
        SetEndedRow(run, status, reason, error);
        await services.GetRequiredService<RunRepository>().AddToSubtreeUsage(run.Id, run.Usage, CancellationToken.None);

        QueuedRun? next = null;

        if (await threads.GetThreadForUpdate(run.ThreadId, CancellationToken.None) is { } thread)
        {
            if (run.Trigger is RunTrigger.Schedule && thread.Origin is ThreadOrigin.RoutineCheck or ThreadOrigin.DailyReview)
            {
                await FinishQuietRoutine(services.GetRequiredService<MessageRepository>(), run, thread);
            }

            var changed = new RunStatusChanged(status.ToWireName(), reason, error is null ? null : new RunProblem(error.Code, error.Message), run.Attempt, run.Usage.ToTotals());
            var stored = await services.GetRequiredService<RunEventRepository>()
                .Append(run.RootRunId, thread, [RunEventWriter.Event(run.Id, EventTypeFor(status), changed)], CancellationToken.None);
            hub.Publish(run.RootRunId, stored);
            hub.Publish(run.RootRunId, await services.GetRequiredService<ThreadLine>().EndOpenDescendants(run, CancellationToken.None));

            if (await services.GetRequiredService<ThreadLine>().RunEnded(run, thread, CancellationToken.None) is { } queued)
            {
                hub.Publish(queued.Run.RootRunId, queued.Events);
                next = queued;
            }
        }

        logger.LogWarning("Run {RunId} ended as {Status} before it could start", run.Id, status);
        return next;
    }

    /// <summary>
    /// Screens the message that started <paramref name="next"/>, once the transaction that queued it has committed.
    /// </summary>
    private void ScreenStarted(QueuedRun? next)
    {
        if (next is { Trigger: { } trigger })
        {
            suggestions.ScreenLater(trigger, next.Run);
        }
    }

    private async Task<LoadedRun?> Load(IServiceProvider services, Guid runId, string workerId, CancellationToken cancellationToken)
    {
        var run = await services.GetRequiredService<RunRepository>().FindRun(runId, cancellationToken);

        if (run is not { Status: RunStatus.Running } || run.LeaseOwner != workerId)
        {
            return null;
        }

        return await LoadRun(services, run, cancellationToken);
    }

    /// <summary>Everything a run needs to execute, read in the caller's transaction as the run's own person.</summary>
    private async Task<LoadedRun> LoadRun(IServiceProvider services, Run run, CancellationToken cancellationToken)
    {
        var runId = run.Id;
        var thread = await services.GetRequiredService<ThreadRepository>().FindThread(run.ThreadId, cancellationToken);
        var bot = await AnsweringBot(services, thread, run, cancellationToken);
        var connections = services.GetRequiredService<ModelConnectionRepository>();
        var connection = bot is null ? null : await connections.FindConnection(bot.ModelConnectionId, cancellationToken);
        var entry = bot is null ? null : await connections.FindCatalogEntry(bot.ModelConnectionId, bot.Model, cancellationToken);
        var credential = connection is null ? ModelCredential.None : await credentials.Read(services, connection, cancellationToken);
        var policies = services.GetRequiredService<PolicyService>();
        var policy = await policies.GetEffective(run.SpaceId, cancellationToken);
        var approvalLevel = bot is null ? ApprovalLevel.AskBeforeWrites : await policies.GetApprovalLevel(bot, cancellationToken);
        var limits = (await policies.GetRuns(run.SpaceId, cancellationToken)).NarrowedBy(bot?.RunLimits ?? new RunLimits());
        var reviewsConversation = run.Trigger is RunTrigger.Schedule && thread?.Origin is ThreadOrigin.DailyReview;
        if (bot is not null && !reviewsConversation)
        {
            await services.GetRequiredService<ToolCatalog>().SyncBuiltinsIfChanged(cancellationToken);
        }

        var granted = bot is null || reviewsConversation
            ? []
            : await services.GetRequiredService<ToolRepository>().ListGrantedTools(bot.Id, cancellationToken);

        if (run.IsBotRequest)
        {
            granted = [.. granted.Where(tool => tool.Tool is { SourceKind: ToolSourceKind.Builtin, Name: DelegateTool.MessageBotName })];
        }
        var toolConnectionRows = services.GetRequiredService<ToolConnectionRepository>();
        var toolConnections = await toolConnectionRows
            .ListConnections([.. granted.Select(tool => tool.Tool.ToolConnectionId).OfType<Guid>().Distinct()], cancellationToken);

        // A server's tool whose changed definition nobody has reviewed is left out of the run altogether: its new
        // name, description, and schema are a stranger's text, and offering the tool would put them in front of the model.
        var unreviewed = await toolConnectionRows.ListToolsNeedingReview(
            [.. granted.Where(tool => tool.Tool.SourceKind is ToolSourceKind.Mcp).Select(tool => tool.Tool.Id)],
            cancellationToken);
        granted = [.. granted.Where(tool => !unreviewed.Contains(tool.Tool.Id))];

        // Every tool of a connection a granted tool belongs to counts, not just the granted ones: a name must stay
        // the same when a tool goes away and comes back, and when grants are read in another order.
        List<Guid> connectionIds = [.. granted
            .Where(tool => tool.Tool.SourceKind is ToolSourceKind.Mcp)
            .Select(tool => tool.Tool.ToolConnectionId)
            .OfType<Guid>()
            .Distinct()];
        var listedNames = await toolConnectionRows.ListToolNames(connectionIds, cancellationToken);
        var toolModelNames = new Dictionary<Guid, string>();

        foreach (var group in listedNames.GroupBy(tool => tool.ToolConnectionId))
        {
            if (toolConnections.FirstOrDefault(found => found.Id == group.Key) is not { } toolConnection)
            {
                continue;
            }

            foreach (var (toolId, name) in ToolNames.ForConnection(toolConnection.Slug, [.. group]))
            {
                toolModelNames[toolId] = name;
            }
        }

        var events = services.GetRequiredService<RunEventRepository>();
        var steps = ReadSteps(await events.ListEventsOfRun(runId, stepEventTypes, cancellationToken));
        var unmetered = await services.GetRequiredService<RunRepository>().CountUnmeteredCalls(runId, cancellationToken);
        var openMessage = steps.Open is { } open
            ? await services.GetRequiredService<MessageRepository>().FindMessage(open.MessageId, cancellationToken)
            : null;
        var toolEvents = await events.ListEventsOfRun(runId, toolEventTypes, cancellationToken);
        var unsettled = ReadUnsettledCalls(toolEvents);
        List<Guid> requested = [.. toolEvents.Where(stored => stored.Type == RunEventTypes.ToolRequested).Select(stored => RunEventTypes.Read<ToolRequested>(stored.Data.GetRawText()).ToolCallId)];
        var toolCalls = services.GetRequiredService<ToolCallRepository>();
        var rows = await toolCalls.ListToolCalls(unsettled, cancellationToken);
        var approvalEvents = await events.ListEventsOfRun(runId, approvalEventTypes, cancellationToken);
        var asked = ReadLastApprovalRequests(approvalEvents);
        var askedIds = asked.Select(request => request.ToolCallId).ToArray();
        var answered = await services.GetRequiredService<MessageRepository>()
            .ListAnsweredCalls(run.ThreadId, askedIds, cancellationToken);
        var answers = ToAnswers(
            [.. asked.Where(request => !answered.Contains(request.ToolCallId))],
            await toolCalls.ListToolCalls(askedIds, cancellationToken));
        var askedCalls = ReadAskedCalls(approvalEvents);
        answers.AddRange(AutoRefusedSecretOffers(rows, askedCalls));
        answers.AddRange(HeldWithoutAPerson(
            await toolCalls.ListHeldWithoutAPerson(runId, cancellationToken),
            askedCalls));
        var delivered = await services.GetRequiredService<MessageRepository>().ListDeliveredMessages(run.ThreadId, runId, cancellationToken);

        var bots = services.GetRequiredService<BotRepository>();
        var sandbox = await WorkingSandbox(bots, bot, granted, cancellationToken);
        granted = [.. granted.Where(tool => !LocalScreenTools.IsPilot(tool.Tool))];
        var localReach = await LocalReachOf(services, run, granted, cancellationToken);
        var localScreenPlatforms = LocalScreenPlatformsOf(localReach);
        var fastComputerUse = (localScreenPlatforms.Count > 0 || localReach?.Browsers.Count > 0)
            && await LocalPilot.FastUseReady(services, run.SpaceId, deployment.Value.Rules, cancellationToken);

        if (fastComputerUse && localScreenPlatforms.Count > 0
            && await FindPilotFor(services, granted, cancellationToken) is { } pilot)
        {
            granted.Add(pilot);
        }

        var canMessage = deployment.Value.Rules.AllowBotMessaging && HasHandoffGrant(granted, DelegateTool.MessageBotName);
        var canDelegate = HasHandoffGrant(granted, DelegateTool.Name);
        var chain = run.ParentRunId is not null && (canMessage || canDelegate)
            ? await services.GetRequiredService<RunRepository>().ListSelfAndAncestors(runId, cancellationToken)
            : [];

        if (run.IsBotRequest)
        {
            // One second opinion per request. A second opinion answers directly, even after a restart.
            var remaining = chain.Any(link => link.Id == run.ParentRunId && link.IsBotRequest) ? 0 : 1;
            limits = limits with { MaxDelegations = Math.Min(limits.MaxDelegations, remaining) };
        }

        bool Accepts(Bot target) => target.Id != run.BotId && target.AcceptsBotRequests && !chain.Any(link => link.BotId == target.Id);

        var children = bot is not null && canDelegate
            ? (await bots.ListChildren(bot.Id, cancellationToken)).FindAll(Accepts)
            : [];
        var recipients = bot is not null && canMessage && limits.MaxDelegations > 0
            ? (await bots.ListBots(cancellationToken)).FindAll(Accepts)
            : [];

        // The notes the bot keeps about the run's person, read in this transaction, as that person. Whether the run is
        // given them is decided once its tools are known: only a run offered a memory tool is.
        var memory = bot is null || thread is null || run.IsBotRequest || reviewsConversation
            ? null
            : await services.GetRequiredService<MemoryService>().Recall(bot, thread, run.PrincipalUserId, cancellationToken);
        var plan = bot is null || thread is null || run.IsBotRequest || reviewsConversation
            ? null
            : await services.GetRequiredService<InitiativeService>().Recall(
                bot,
                thread,
                run.PrincipalUserId,
                services.GetRequiredService<MemoryService>(),
                cancellationToken);
        var passGate = bot is not null && run.Trigger is RunTrigger.Initiative && thread?.Origin is ThreadOrigin.Initiative
            ? await services.GetRequiredService<InitiativeService>().FindGate(bot, run.PrincipalUserId, cancellationToken)
            : null;
        var passFeedback = passGate is not null && bot is not null
            ? await services.GetRequiredService<OutreachService>().FeedbackWords(bot.Id, run.PrincipalUserId, cancellationToken)
            : null;

        if (passGate is { } gate && !gate.Sources.Contains(InitiativeSource.Notes))
        {
            memory = null;
        }

        var memoryUnavailableNoted = (await events.ListEventsOfRun(runId, [RunEventTypes.MemoryServiceUnavailable], cancellationToken)).Count > 0;
        var phoneCapabilities = granted.Any(grantedTool => PhoneTools.IsPhoneTool(grantedTool.Tool.Name))
            ? await services.GetRequiredService<PhoneConnectionService>().ReadyCapabilities(
                thread?.AudienceUserId == run.PrincipalUserId,
                cancellationToken)
            : PhoneCapabilities.None;
        var latestPersonMessage = bot is { MemorySettings.Enabled: true }
            && thread is { Origin: not ThreadOrigin.Delegation }
            && thread.AudienceUserId == run.PrincipalUserId
            && run.ParentRunId is null
            ? await ReadLatestPersonMessage(services, thread.Id, run.TriggerMessageId, cancellationToken)
            : null;

        // Past the run's direct limit, the tools the bot used lately and the person's own words pick which tool
        // servers' tools stay listed, so the model seldom has to look one up.
        var splits = options.Value.DirectToolLimit > 0 && granted.Count > options.Value.DirectToolLimit && bot is not null;
        var recentToolIds = splits && options.Value.RecentToolDays > 0
            ? await services.GetRequiredService<ToolCallRepository>().ListRecentToolIds(
                run.SpaceId, bot!.Id, time.GetUtcNow().AddDays(-options.Value.RecentToolDays), MaxRecentTools, cancellationToken)
            : (IReadOnlyList<Guid>)[];
        var toolQuery = splits && run.TriggerMessageId is { } triggerId
            && await services.GetRequiredService<MessageRepository>().FindMessage(triggerId, cancellationToken) is { } trigger
            ? Cut(MemoryFeed.SpokenText(trigger), MaxToolQueryCharacters)
            : null;

        Project? project = null;

        if (!run.IsBotRequest && thread?.ProjectId is { } projectId)
        {
            project = await services.GetRequiredService<ProjectRepository>().FindProject(projectId, cancellationToken);
        }

        var added = bot is null || run.IsBotRequest || reviewsConversation
            ? AddedInstructions.None
            : await ReadAddedInstructions(services, bot, run, events, cancellationToken);

        var readsMainChat = passGate is not null && thread?.AudienceUserId == run.PrincipalUserId
            && passGate.Sources.Contains(InitiativeSource.Conversations);
        var excerpt = reviewsConversation || readsMainChat
            ? await DailyReview.ReadContext(services, run, time.GetUtcNow(), cancellationToken)
            : null;

        return new LoadedRun(
            run,
            thread,
            bot,
            connection,
            credential,
            policy,
            limits,
            entry?.EffectivePricing ?? new ModelPricing(),
            granted,
            steps,
            unmetered,
            openMessage,
            unsettled,
            rows,
            answers,
            [.. delivered.Select(message => message.Id)],
            requested,
            toolConnections,
            toolModelNames,
            entry?.EffectiveCapabilities,
            phoneCapabilities,
            thread?.AudienceUserId == run.PrincipalUserId
                && services.GetRequiredService<CellularCalls>().HasHistory(run.SpaceId, run.PrincipalUserId),
            memory,
            plan,
            memoryUnavailableNoted,
            latestPersonMessage,
            recentToolIds,
            string.IsNullOrWhiteSpace(toolQuery) ? null : toolQuery,
            children,
            recipients,
            project,
            reviewsConversation ? excerpt?.Json : null,
            readsMainChat && excerpt is { Json: not "[]" } ? excerpt : null,
            passGate,
            passFeedback,
            added,
            approvalLevel,
            sandbox,
            localReach is { Usable.Count: > 0 },
            localReach?.Usable.Any(computer => computer.Connector.Agents.Count > 0) ?? false,
            localScreenPlatforms,
            deployment.Value.Rules.AllowLocalScreen && localReach is not null
                ? [.. localReach.Browsers.Select(browser => browser.Name)]
                : [],
            fastComputerUse && localReach?.Browsers.Count > 0
                ? builtins.Single(builtin => builtin.Name == LocalScreenTools.PilotName).InputSchema
                : null);
    }

    private static async Task<GrantedTool?> FindPilotFor(
        IServiceProvider services, IReadOnlyList<GrantedTool> granted, CancellationToken cancellationToken)
    {
        var look = granted.FirstOrDefault(tool => tool.Effect is not GrantEffect.Deny
            && tool.Tool is { SourceKind: ToolSourceKind.Builtin, Name: LocalScreenTools.LookName }
            && tool.Tool.State is AvailabilityState.Available);

        if (look is null)
        {
            return null;
        }

        var pilot = await services.GetRequiredService<ToolRepository>()
            .FindBuiltinTool(LocalScreenTools.PilotName, cancellationToken);
        return pilot is null ? null : new GrantedTool(pilot, look.Effect);
    }

    /// <summary>In a shared sandbox the owner's desktop and network settings apply to everyone using it.</summary>
    private static async Task<SandboxSettings?> WorkingSandbox(
        BotRepository bots, Bot? bot, IReadOnlyList<GrantedTool> granted, CancellationToken cancellationToken)
    {
        if (bot is null or { SandboxPolicy: SandboxPolicy.None }
            || !granted.Any(tool => tool.Tool.SourceKind is ToolSourceKind.Builtin
                && (ComputerTools.IsComputerTool(tool.Tool.Name) || SandboxTools.IsSandboxTool(tool.Tool.Name))))
        {
            return null;
        }

        var ownerId = SandboxGroups.OwnerOf(bot.Id, await bots.ListSandboxPath(bot.Id, cancellationToken));
        var owner = ownerId == bot.Id ? bot : await bots.FindBot(ownerId, cancellationToken);
        return owner?.SandboxSettings;
    }

    /// <summary>
    /// Which of its person's own computers the run's tree may use: none unless the server allows it and a local tool
    /// or a screen tool is granted, then what <see cref="LocalReach"/> finds for how the root run started and who
    /// reads its conversation. Read only when one of those tools is granted.
    /// </summary>
    private async Task<LocalReach?> LocalReachOf(
        IServiceProvider services, Run run, IReadOnlyList<GrantedTool> granted, CancellationToken cancellationToken) =>
        deployment.Value.Rules.AllowLocalConnectors
        && granted.Any(tool => tool.Tool.SourceKind is ToolSourceKind.Builtin
            && (LocalTools.IsLocalTool(tool.Tool.Name) || LocalScreenTools.IsScreenTool(tool.Tool.Name)
                || LocalBrowser.IsBrowserTool(tool.Tool.Name)))
            ? await LocalReach.Read(services, run.Id, connectorHub.HasOpenClaim, time.GetUtcNow(), cancellationToken)
            : null;

    /// <summary>
    /// The system of each computer whose screen the run's tree may use: none unless the server allows the screen, the
    /// root run was started by its person's own message, and one of that person's computers is connected and
    /// reported a screen. Another member's computer is never read: the reach is read as the run's person.
    /// </summary>
    private IReadOnlyList<string> LocalScreenPlatformsOf(LocalReach? reach) =>
        reach is not null && deployment.Value.Rules.AllowLocalScreen
            ? [.. LocalScreens.Offered(reach).Select(computer => computer.Connector.Screen!.Platform)]
            : [];

    private static async Task<string?> ReadLatestPersonMessage(
        IServiceProvider services,
        Guid threadId,
        Guid? triggerMessageId,
        CancellationToken cancellationToken)
    {
        var messages = services.GetRequiredService<MessageRepository>();

        if (await messages.FindLatestPersonMessage(threadId, cancellationToken) is { } latest)
        {
            var text = MemoryFeed.SpokenText(latest);

            if (text.Length > 0)
            {
                return text;
            }
        }

        if (triggerMessageId is { } triggerId
            && await messages.FindMessage(triggerId, cancellationToken) is { Role: MessageRole.User, ScheduleId: null, Withheld: false, ShelvedAt: null } trigger)
        {
            var text = MemoryFeed.SpokenText(trigger);

            if (text.Length > 0)
            {
                return text;
            }
        }

        return null;
    }

    private static string Cut(string text, int length) => text.Length <= length ? text : text[..length];

    private static bool HasHandoffGrant(IReadOnlyList<GrantedTool> grants, string name) =>
        grants.Any(grant => grant.Effect is GrantEffect.Allow or GrantEffect.Ask
            && grant.Tool.SourceKind is ToolSourceKind.Builtin && grant.Tool.Name == name);

    /// <summary>
    /// The run's bot, answering with the model its conversation chose when the bot may still use that model. The
    /// choice is checked again here, because the space's limits may have narrowed since it was made.
    /// </summary>
    private static async Task<Bot?> AnsweringBot(IServiceProvider services, ChatThread? thread, Run run, CancellationToken cancellationToken)
    {
        if (await services.GetRequiredService<BotRepository>().FindBot(run.BotId, cancellationToken) is not { } bot)
        {
            return null;
        }

        var models = services.GetRequiredService<ConversationModels>();
        var selected = await models.SelectionFor(thread, bot, cancellationToken);
        if (selected.ConnectionId == bot.ModelConnectionId && selected.Model == bot.Model
            && !ConversationModels.HasOptions(thread))
        {
            return bot;
        }

        // A model this bot could not honor the bot's settings with answers either way: the settings it cannot honor
        // are dropped for this run, the rest still stand. The conversation's own effort and web search apply to the
        // bot's model too, on this copy only.
        var answering = bot.AnsweringWith(selected.ConnectionId, selected.Model);
        answering.ModelSettings = await models.EffectiveSettings(bot, selected.ConnectionId, selected.Model, thread, cancellationToken);
        return answering;
    }

    /// <summary>
    /// The run with the credential it sends, renewed first when it is a sign-in that runs out soon. Called after the
    /// load's transaction has closed: a renewal waits on the provider. A credential that cannot be had is not an
    /// error here; the run is refused with its reason before any model call.
    /// </summary>
    private async Task<LoadedRun> WithReadyCredential(LoadedRun loaded, CancellationToken cancellationToken) =>
        loaded with { Credential = await credentials.Ready(loaded.Credential, cancellationToken) };

    private static StepState ReadSteps(IReadOnlyList<RunEvent> events)
    {
        var count = 0;
        StepChanged? open = null;

        foreach (var stored in events)
        {
            switch (stored.Type)
            {
                case RunEventTypes.StepStarted:
                    open = RunEventTypes.Read<StepChanged>(stored.Data.GetRawText());
                    count = Math.Max(count, open.Step);
                    break;
                case RunEventTypes.StepDiscarded when open is not null
                    && RunEventTypes.Read<StepChanged>(stored.Data.GetRawText()).Step == open.Step:
                    open = null;
                    break;
                case RunEventTypes.MessageCompleted when open is not null
                    && RunEventTypes.Read<MessageCompleted>(stored.Data.GetRawText()).Message.Id == open.MessageId:
                    open = null;
                    break;
                default:
                    break;
            }
        }

        return new StepState(count, open);
    }

    /// <summary>The calls the log says were requested and never says finished.</summary>
    private static List<Guid> ReadUnsettledCalls(IReadOnlyList<RunEvent> events)
    {
        List<Guid> requested = [];

        foreach (var stored in events)
        {
            if (stored.Type == RunEventTypes.ToolRequested)
            {
                requested.Add(RunEventTypes.Read<ToolRequested>(stored.Data.GetRawText()).ToolCallId);
            }
            else
            {
                requested.Remove(RunEventTypes.Read<ToolCompleted>(stored.Data.GetRawText()).ToolCallId);
            }
        }

        return requested;
    }

    /// <summary>
    /// The approval requests the run last went to wait on. A run that waits saves its session with those requests in
    /// it, and the session is saved again only when the run next stops, so until then an execution hands the answers
    /// over: the first one after the answers arrive, and one that takes over from it after a crash. An answer is
    /// handed over only while its call has no result in the conversation. Once it has, the call is done, and
    /// answering it again would put a second result after later messages.
    /// </summary>
    private static List<ToolApprovalRequested> ReadLastApprovalRequests(IReadOnlyList<RunEvent> events)
    {
        List<ToolApprovalRequested> beforeLastWait = [];
        List<ToolApprovalRequested> since = [];

        foreach (var stored in events)
        {
            if (stored.Type == RunEventTypes.ToolApprovalRequested)
            {
                since.Add(RunEventTypes.Read<ToolApprovalRequested>(stored.Data.GetRawText()));
            }
            else
            {
                beforeLastWait = since;
                since = [];
            }
        }

        return beforeLastWait;
    }

    /// <summary>A request is answered "no" when its row says denied, and "yes" when the row is anything a yes leads to.</summary>
    private static List<PendingResponse> ToAnswers(IReadOnlyList<ToolApprovalRequested> asked, IReadOnlyList<ToolCall> rows) =>
    [
        .. asked
            .Select(request => (Request: request, Row: rows.FirstOrDefault(row => row.Id == request.ToolCallId)))
            .Where(pair => pair.Row is { Status: not (ToolCallStatus.PendingApproval or ToolCallStatus.Claimed) })
            .Select(pair => new ToolApproval(pair.Request.RequestId, pair.Request.CallId, pair.Row!.Status is not ToolCallStatus.Denied)),
    ];

    /// <summary>
    /// The held calls no person is asked about: those a rule check cleared, and those a restart cut off before they
    /// were checked. Each is handed over as a yes, and the gate decides about it at call time as about any call, so
    /// the check is made again: a yes here runs nothing the grant and the rules would not let run with no person.
    /// </summary>
    private static IEnumerable<PendingResponse> HeldWithoutAPerson(IReadOnlyList<ToolCall> held, HashSet<Guid> asked) =>
        held
            .Where(row => row is { ApprovalRequestId: not null, ModelCallId: not null } && !asked.Contains(row.Id))
            .Select(row => new ToolApproval(row.ApprovalRequestId!, row.ModelCallId!, true));

    private static IEnumerable<PendingResponse> AutoRefusedSecretOffers(
        IReadOnlyList<ToolCall> rows,
        HashSet<Guid> asked) =>
        rows
            .Where(row =>
                !asked.Contains(row.Id)
                && row is
                {
                    Status: ToolCallStatus.Denied,
                    ApprovalRequestId: not null,
                    ModelCallId: not null,
                    StartedAt: null,
                }
                && ComputerTools.IsAskSecret(row.ToolName))
            .Select(row => new ToolApproval(row.ApprovalRequestId!, row.ModelCallId!, false));

    /// <summary>Every call a person was ever asked about in this run. None of them is handed over without its person's answer.</summary>
    private static HashSet<Guid> ReadAskedCalls(IReadOnlyList<RunEvent> events) =>
    [
        .. events
            .Where(stored => stored.Type == RunEventTypes.ToolApprovalRequested)
            .Select(stored => RunEventTypes.Read<ToolApprovalRequested>(stored.Data.GetRawText()).ToolCallId),
    ];

    private RunSession NewSession(LoadedRun loaded, RunTenant tenant, string workerId, RunSession? parent = null)
    {
        // A run whose thread its person can no longer see fails before it writes an event, so the writer is never used then.
        var thread = loaded.Thread ?? new ChatThread { Id = loaded.Run.ThreadId, SpaceId = loaded.Run.SpaceId };
        var writer = new RunEventWriter(
            tenant,
            loaded.Run.RootRunId,
            thread,
            hub,
            options.Value,
            time,
            loggers.CreateLogger<RunEventWriter>(),
            parent?.Fence ?? new RunFence(workerId, loaded.Run.Attempt));
        // Two tools never share the name the model sees. Naming at load should have made that impossible, so a drop
        // here is a bug: say which two tool ids collided, and on which connection, without saying their names.
        List<RunTool> tools = [];
        HashSet<string> offered = [];

        foreach (var candidate in loaded.Granted
            .Where(granted => granted.Effect is not GrantEffect.Deny
                && granted.Tool.State is AvailabilityState.Available)
            .Select(granted => ToRunTool(granted, loaded))
            .OfType<RunTool>()
            .Where(candidate => loaded.PassGate?.Offers(candidate) ?? true))
        {
            if (offered.Add(candidate.ModelName))
            {
                tools.Add(candidate);
                continue;
            }

            var kept = tools.First(tool => tool.ModelName == candidate.ModelName);
            logger.LogWarning(
                "Run {RunId} drops tool {DroppedToolId} of {ConnectionId}: {KeptToolId} holds its name",
                loaded.Run.Id,
                candidate.Tool.Id,
                candidate.Connection?.Id,
                kept.Tool.Id);
        }
        return new RunSession(
            loaded.Run,
            thread,
            workerId,
            tenant,
            writer,
            tools,
            new Redactor([loaded.Credential.Value]),
            options.Value,
            time,
            loaded.Limits,
            loaded.Steps.Count,
            loaded.Delivered,
            parent,
            loaded.UnmeteredCalls,
            loaded.PassGate,
            loaded.ApprovalLevel);
    }

    /// <summary>
    /// A granted tool as this run uses it. A built-in tool needs its code on this server; a sandbox tool also needs a
    /// bot with a sandbox, and a computer tool a sandbox with a screen and a model that sees images or a model set to
    /// read the screen for the bot, a screen tool of a person's own computer every rule of <see cref="LocalScreens"/>, a crew tool a server that lets bots build bots, a web tool a server that offers the
    /// web tools, and a memory tool a bot with memory on in a conversation private to the run's person. A server's tool needs tool connections allowed on this server and its own connection switched on, and is named for the model
    /// with the connection's own prefix, so no server can take another's names or a built-in's.
    /// </summary>
    private RunTool? ToRunTool(GrantedTool granted, LoadedRun loaded)
    {
        var (bot, toolConnections, modelSeesImages) = (loaded.Bot, loaded.ToolConnections, loaded.Capabilities?.Vision ?? false);

        if (granted.Tool.SourceKind is ToolSourceKind.Builtin)
        {
            if (granted.Tool.Name == ConversationReply.Name
                && (loaded.Run.ParentRunId is not null || loaded.Run.Trigger is not RunTrigger.Message))
            {
                return null;
            }

            if (granted.Tool.Name == DelegateTool.MessageBotName && loaded.Recipients.Count == 0)
            {
                return null;
            }

            var builtin = builtins.FirstOrDefault(found => found.Name == granted.Tool.Name);
            var hasSandbox = builtin is not null && bot?.SandboxPolicy is not null and not SandboxPolicy.None;

            // A sandbox tool needs a sandbox provider on this server (its code is registered only then) and a bot whose
            // sandbox policy gives it a sandbox. Without both the model is not offered it, whatever the grant says.
            if (SandboxTools.IsSandboxTool(granted.Tool.Name) && !hasSandbox)
            {
                return null;
            }

            // A computer tool also needs a screen the deployment allows and the provider has, and something that can
            // read a screenshot: the bot's own model, or a model set to read the screen for it. Without either the bot
            // would click blind.
            if (ComputerTools.IsComputerTool(granted.Tool.Name)
                && !(hasSandbox
                    && loaded.Sandbox?.Desktop is true
                    && deployment.Value.Rules.AllowDesktopSandboxes
                    && sandboxAvailability.OffersDesktop
                    && (modelSeesImages || bot!.SandboxSettings.ScreenReader is not null)))
            {
                return null;
            }

            if (LocalBrowser.IsBrowserTool(granted.Tool.Name) && loaded.BrowserNames.Count == 0)
            {
                return null;
            }

            // A local tool needs a computer of the run's person that this run may use: never another member's, never
            // for a run nobody asked for, and in a shared conversation only where that computer allows it.
            if (LocalTools.IsLocalTool(granted.Tool.Name) && !loaded.LocalUsable)
            {
                return null;
            }

            // The agent tool also needs one of those computers to report an agent program its person named there.
            if (granted.Tool.Name == LocalTools.AgentName && !loaded.LocalAgentUsable)
            {
                return null;
            }

            // A screen tool needs a server that allows the screen, a root run its person started with their own
            // message (a routine or an initiative never, because nobody may be at the computer), and a computer of
            // that person that is connected and reported a screen. A picture call checks image support when it runs;
            // listing windows, reading a tree and acting on its elements do not need it.
            if (LocalScreenTools.IsScreenTool(granted.Tool.Name)
                && loaded.LocalScreenPlatforms.Count == 0)
            {
                return null;
            }

            // Where the server does not let bots build bots, the crew tools are not offered, whatever the grant says.
            if (CrewTools.IsCrewTool(granted.Tool.Name) && !deployment.Value.Rules.AllowBotsBuildingBots)
            {
                return null;
            }

            // Where the server does not offer the web tools, they are not offered, whatever the grant says.
            if (WebTools.IsWebTool(granted.Tool.Name) && !deployment.Value.Rules.AllowWebTools)
            {
                return null;
            }

            // Where the server does not offer image generation, its tool is not offered, whatever the grant says.
            if (ImageTools.IsImageTool(granted.Tool.Name) && !deployment.Value.Rules.AllowImageGeneration)
            {
                return null;
            }

            if (PhoneTools.IsPhoneTool(granted.Tool.Name)
                && (!deployment.Value.Rules.AllowPhoneCalls
                    || (!loaded.PhoneCapabilities.HasFlag(PhoneCapabilities.Calls)
                        && (!loaded.HasCellularHistory || granted.Tool.Name == PhoneTools.CallName))))
            {
                return null;
            }

            // A memory tool needs memory on for the bot and a conversation private to the run's person: a note is
            // that person's own, so it is never kept from a conversation other people read.
            if (MemoryTools.IsMemoryTool(granted.Tool.Name)
                && !(bot is { MemorySettings.Enabled: true } && loaded.Thread?.AudienceUserId == loaded.Run.PrincipalUserId))
            {
                return null;
            }

            if (PlanTools.IsPlanTool(granted.Tool.Name) && loaded.Plan is null)
            {
                return null;
            }

            return new RunTool(granted.Tool, granted.Effect, BuiltinTool.ModelName(granted.Tool.Name), builtin);
        }

        // With tool connections turned off on this server, a tool of one cannot be called, so the model is not offered it.
        return deployment.Value.Rules.AllowToolConnections
            && toolConnections.FirstOrDefault(found => found.Id == granted.Tool.ToolConnectionId) is { Status: not ConnectionStatus.Disabled } connection
            ? new RunTool(granted.Tool, granted.Effect, loaded.ToolModelNames[granted.Tool.Id], null, connection)
            : null;
    }

    /// <summary>The rule checks of this run. The space's decision model is found before each check, outside any tenant scope.</summary>
    private JudgedChecks NewJudgedChecks(RunSession session) =>
        new(
            deployment.Value.Rules.MaxJudgedRuleSeconds,
            time,
            session.Redactor.Redact,
            loggers.CreateLogger<JudgedChecks>());

    /// <summary>
    /// The files people attached, as this run gives them to its model: by whether the model reads pictures and
    /// whether the run was given a sandbox tool, which takes a sandbox on this server, on the bot, and in its grants.
    /// </summary>
    private RunFiles NewRunFiles(RunSession session, LoadedRun loaded)
    {
        var hasSandbox = loaded.Granted.Any(granted => SandboxTools.IsSandboxTool(granted.Tool.Name)
            && session.FindTool(granted.Tool.Id) is not null);
        return new RunFiles(
            session.Tenant,
            loaded.Bot!.Id,
            loaded.Capabilities?.Vision ?? false,
            hasSandbox,
            deployment.Value.Rules.MaxDocumentPages,
            fileStore,
            sandboxBrokers.FirstOrDefault(),
            loggers.CreateLogger<RunFiles>(),
            PdfReading.For(loaded.Capabilities, deployment.Value.Rules.MaxDocumentPages, deployment.Value.Rules.MaxFileBytes));
    }

    #endregion

    #region Running

    private static async Task<(IReadOnlyList<Message> Placed, DateTimeOffset? CancelRequestedAt)> PlaceStartingMessages(
        RunSession session, Run loaded, ChatThread thread)
    {
        if (loaded.ParentRunId is not null)
        {
            return ([], loaded.CancelRequestedAt);
        }

        return await session.Tenant.Transact(
            async services =>
            {
                var threads = services.GetRequiredService<ThreadRepository>();
                var run = await LockHeldRun(services.GetRequiredService<RunRepository>(), session);
                var locked = await threads.GetThreadForUpdate(thread.Id, CancellationToken.None);
                var placed = locked is null
                    ? []
                    : await services.GetRequiredService<ThreadLine>().PlaceMessagesOf(run, locked, CancellationToken.None);
                return (placed, run.CancelRequestedAt);
            },
            CancellationToken.None);
    }

    /// <summary>
    /// Runs the agent and ends the run. Returns the status it ended or waits with, or null when it was left for
    /// another execution. <paramref name="stopping"/> stops the agent; <paramref name="serverStopping"/> is the server
    /// shutting down, which leaves the run as it is. For a root they are the same token; a child also stops with its
    /// parent.
    /// </summary>
    private async Task<RunStatus?> Run(RunSession session, LoadedRun loaded, CancellationToken stopping, CancellationToken serverStopping)
    {
        if (loaded.Thread is null)
        {
            await session.Tenant.Transact(
                services => SetStatus(services, session, RunStatus.Failed, null,
                    new RunError("thread_not_visible", "The run's thread is no longer visible to the person it acts for.")),
                CancellationToken.None);
            logger.LogWarning("Run {RunId} failed: its thread is not visible to its person", session.RunId);
            return RunStatus.Failed;
        }

        var thread = loaded.Thread;
        var (placed, cancelRequestedAt) = await PlaceStartingMessages(session, loaded.Run, thread);
        loaded.Run.CancelRequestedAt = cancelRequestedAt;
        if (placed.Any(message => message.Parts.Any(part => part is CallBodyPart)))
        {
            session.MarkCallInputs();
        }

        IReadOnlyDictionary<Guid, ToolCall>? recovered = null;
        await session.Writer.Write(
            async (services, produced) =>
            {
                recovered = await ExpireClaimedSecrets(services, loaded, CancellationToken.None);
                if (recovered is null)
                {
                    return false;
                }

                foreach (var stored in RecoveryEvents(session, loaded, recovered))
                {
                    produced.Add(stored);
                }

                foreach (var stored in session.Delivered(placed))
                {
                    produced.Add(stored);
                }

                return true;
            });

        if (recovered is null)
        {
            await Finish(session, RunStatus.Waiting, RunReasons.AwaitingTakeover, null);
            return RunStatus.Waiting;
        }

        if (recovered.Count > 0)
        {
            // The row was claimed when LoadRun read the approval answers. Recovery has now answered it, so the
            // runtime must receive that answer in this execution rather than wait with a stale empty answer list.
            loaded = await session.Tenant.Transact(
                services => LoadRun(services, loaded.Run, stopping), stopping);
        }

        if (FindReasonNotToStart(loaded) is { } refusal)
        {
            await Finish(session, refusal.Status, refusal.Reason, refusal.Error);
            return refusal.Status;
        }

        var bot = loaded.Bot!;
        var connection = loaded.Connection!;
        var provider = catalog.Resolve(connection.Kind).Provider!;
        var endpoint = new ModelEndpoint(connection.Kind, provider.FixedAddress ?? new Uri(connection.BaseUrl!))
        {
            Limits = new DiscoveryLimits(deployment.Value.Rules.MaxModelListBytes, deployment.Value.Rules.MaxModelsPerConnection),
        };
        var rules = new RunRules(session, NewJudgedChecks(session), findDecisionModel, loggers.CreateLogger<RunRules>());
        var governor = new RunGovernor(
            session,
            bot,
            loaded.Pricing,
            toolSources.FirstOrDefault(source => source.Kind is ToolSourceKind.Mcp),
            rules,
            loggers.CreateLogger<RunGovernor>(),
            loaded.Capabilities?.Vision ?? false,
            NewRunFiles(session, loaded),
            new ChildRuns(this, session, serverStopping),
            previews);
        using var model = new MeteredModelClient(
            ChatClient(provider, endpoint, bot, loaded.Credential, session.Redactor, loaded.Run.IsBotRequest),
            session,
            connection.Id,
            loggers.CreateLogger<MeteredModelClient>(),
            loaded.Capabilities,
            bot.Model,
            bot.ModelSettings.MaxOutputTokens,
            bot.MemorySettings.KeepRecentMessages ?? CompactionThreshold.DefaultKeepRecentMessages);
        using var cancellation = CancellationTokenSource.CreateLinkedTokenSource(stopping, session.Stopped);

        // Every outbound request the model adapter makes from here carries the space's rule on private addresses.
        using var outbound = OutboundAttempt.Begin(loaded.Policy);

        try
        {
            // The messages that started this run are checked before the model is given anything.
            var arrived = await Arrived(session, loaded, placed);

            if (await rules.CheckArrivals(arrived, cancellation.Token) is not null)
            {
                return await FinishAfterFailure(session, new OperationCanceledException(), serverStopping);
            }

            if (loaded.PlanningContext is { Tainted: true }
                || loaded.PassGate is not null && loaded.Plan is { Tainted: true })
            {
                await session.Taint();
            }

            var serviceMemory = await RecallServiceMemory(session, loaded, arrived, cancellation.Token);
            await RecordAddedInstructions(session, loaded);
            var outcome = await DriveToAStop(session, loaded, model, governor, rules, serviceMemory, cancellation.Token);

            // A rule can end the run while its last model call still returns normally.
            if (session.EndedByRule is not null)
            {
                return await FinishAfterFailure(session, new OperationCanceledException(), serverStopping);
            }

            var status = outcome is RunOutcome.Waiting ? RunStatus.Waiting : RunStatus.Completed;
            await Finish(session, status, status is RunStatus.Waiting ? WaitingReason(session) : null, null);
            return status;
        }
        catch (Exception exception) when (exception is not LeaseLostException)
        {
            logger.LogDebug(exception, "Run {RunId} stopped before the agent finished", session.RunId);
            return await FinishAfterFailure(session, exception, serverStopping);
        }
    }

    /// <summary>
    /// Runs the agent until it ends or waits. The answers a waiting run came back with are handed over to the agent.
    /// </summary>
    private async Task<RunOutcome> DriveToAStop(
        RunSession session,
        LoadedRun loaded,
        IModelChatClient model,
        RunGovernor governor,
        RunRules rules,
        RecalledServiceMemory? serviceMemory,
        CancellationToken cancellationToken)
    {
        session.RulesAtBuild = await rules.Load(cancellationToken);
        return await Drive(session, BuildExecution(session, loaded, model, serviceMemory) with { Responses = loaded.Answers }, governor, cancellationToken);
    }

    private async Task<RecalledServiceMemory?> RecallServiceMemory(
        RunSession session,
        LoadedRun loaded,
        IReadOnlyList<Message> arrived,
        CancellationToken cancellationToken)
    {
        if (!memoryFeed.IsActive
            || loaded.Run.Trigger is RunTrigger.Schedule && loaded.Thread?.Origin is ThreadOrigin.DailyReview
            || loaded.Run.ParentRunId is not null
            || loaded.PassGate is { } gate && !gate.Sources.Contains(InitiativeSource.Conversations)
            || loaded.Thread is not { Origin: not ThreadOrigin.Delegation } thread
            || thread.AudienceUserId != loaded.Run.PrincipalUserId
            || loaded.Bot is not { MemorySettings.Enabled: true } bot)
        {
            return null;
        }

        var latestFromArrived = arrived
            .Where(message => message.Role is MessageRole.User && message.ScheduleId is null && !message.Withheld && message.ShelvedAt is null)
            .Select(MemoryFeed.SpokenText)
            .LastOrDefault(text => text.Length > 0);
        var latestMessage = latestFromArrived ?? loaded.LatestPersonMessage;
        var scope = new MemoryScope(loaded.Run.SpaceId, bot.Id, loaded.Run.PrincipalUserId, thread.Id);
        var (recalled, unavailable) = await memoryFeed.Recall(scope, loaded.Policy, latestMessage, loaded.Run.Id, cancellationToken);

        if (unavailable is not null && !loaded.MemoryUnavailableNoted)
        {
            await session.Writer.Append(session.RunId, RunEventTypes.MemoryServiceUnavailable, unavailable);
        }

        return recalled;
    }

    private async Task<RunOutcome> Drive(RunSession session, RunExecution execution, RunGovernor governor, CancellationToken cancellationToken)
    {
        var outcome = RunOutcome.Completed;

        await foreach (var happened in runtime.Execute(execution, governor, cancellationToken))
        {
            switch (happened)
            {
                case TextDelta delta:
                    await session.Delta("text", delta.Text);
                    break;
                case ReasoningDelta delta:
                    await session.Delta("reasoning", delta.Text);
                    break;
                case ToolCallRequested requested:
                    await session.RequestTool(requested.CallId, requested.ToolName, requested.Arguments, requested.Via);
                    break;
                // A result the framework made from a stale session for a call that is to be asked again is not the
                // call's end: the call runs again, and its own result ends it.
                case ToolCallFinished finished when !session.AwaitsRerun(finished.CallId):
                    await session.CompleteTool(finished.CallId, new ToolOutcome(finished.Result, finished.IsError));
                    break;
                case ApprovalRequested approval:
                    await session.RequestTool(approval.CallId, approval.ToolName, approval.Arguments, approval.Via);
                    await governor.RuleOnApprovalRequest(approval.CallId, approval.ToolName, approval.Arguments, cancellationToken);
                    if (await session.SecretOfferProblem(approval.ToolName, approval.CallId) is { } secretProblem)
                    {
                        await RefuseSecretOffer(session, approval, secretProblem);
                        continue;
                    }

                    // A call the rules will refuse holds nothing: only one that can run waits for a person at the screen.
                    var rulesRefuse = await governor.RulesRefuse(
                        approval.CallId,
                        approval.ToolName,
                        approval.Arguments,
                        cancellationToken);
                    var details = await governor.DescribeForApproval(
                        approval.CallId,
                        approval.ToolName,
                        approval.Arguments,
                        cancellationToken);
                    if (ComputerTools.IsAskSecret(approval.ToolName)
                        && details?.Any(
                            detail => detail.Name == ToolApprovalRequested.SecretWindowTitleDetail) is not true)
                    {
                        await RefuseSecretOffer(
                            session,
                            approval,
                            "The active screen could not be identified, so the secret request was not shown.");
                        continue;
                    }

                    if (!rulesRefuse)
                    {
                        session.NoteWaitFor(approval.ToolName);
                    }

                    await session.Writer.Append(
                        session.RunId,
                        RunEventTypes.ToolApprovalRequested,
                        new ToolApprovalRequested(ToolCallIds.For(session.RunId, approval.CallId), approval.RequestId, approval.CallId, details));
                    break;
                case RunFinished ended:
                    outcome = ended.Outcome;
                    break;
                default:
                    break;
            }
        }

        return outcome;
    }

    private async Task RefuseSecretOffer(
        RunSession session,
        ApprovalRequested approval,
        string reason)
    {
        await session.RefuseSecret(approval.CallId, reason);
    }

    /// <summary>
    /// What arrived for this execution. Until the run's first step that is every message of its person it holds: the
    /// one that started it, those placed on the thread just now, and those an execution that was cut off placed
    /// before it could check them. After the first step only what was placed just now is new.
    /// </summary>
    private static async Task<IReadOnlyList<Message>> Arrived(RunSession session, LoadedRun loaded, IReadOnlyList<Message> placed)
    {
        if (loaded.Steps.Count > 0)
        {
            return placed;
        }

        var held = await session.Tenant.Transact(
            async services =>
            {
                var messages = services.GetRequiredService<MessageRepository>();
                List<Message> found = [.. await messages.ListDeliveredMessages(loaded.Run.ThreadId, loaded.Run.Id, CancellationToken.None)];

                if (loaded.Run.TriggerMessageId is { } triggerId
                    && found.All(message => message.Id != triggerId)
                    && await messages.FindMessage(triggerId, CancellationToken.None) is { } trigger)
                {
                    found.Insert(0, trigger);
                }

                return found;
            },
            CancellationToken.None);
        return [.. held, .. placed.Where(message => held.All(known => known.Id != message.Id))];
    }

    private static RunExecution BuildExecution(
        RunSession session,
        LoadedRun loaded,
        IModelChatClient model,
        RecalledServiceMemory? serviceMemory)
    {
        List<ToolDefinition> tools =
        [
            .. loaded.Granted
                .Select(granted => session.FindTool(granted.Tool.Id))
                .OfType<RunTool>()
                .OrderBy(tool => tool.ModelName, StringComparer.Ordinal)
                .Select(tool => ToDefinition(session, loaded, tool)),
        ];
        return new()
        {
            RunId = loaded.Run.Id,
            SpaceId = loaded.Run.SpaceId,
            ThreadId = loaded.Run.ThreadId,
            TriggerMessageId = loaded.Run.TriggerMessageId,
            PrincipalUserId = loaded.Run.PrincipalUserId,
            LeaseWorker = session.Fence.Worker,
            LeaseAttempt = session.Fence.Attempt,
            Bot = new BotDefinition
            {
                BotId = loaded.Bot!.Id,
                Name = loaded.Bot.Name,
                Instructions = BuildInstructions(session, loaded, tools),
                ModelConnectionId = loaded.Bot.ModelConnectionId,
                Model = loaded.Bot.Model,
                Compaction = loaded.Bot.MemorySettings.Compaction,
                CompactAtTokens = CompactionThreshold.Tokens(
                    loaded.Bot.MemorySettings.CompactAtTokens,
                    loaded.Bot.MemorySettings.CompactAtPercent,
                    loaded.Capabilities?.ContextTokens,
                    loaded.Bot.ModelSettings.MaxOutputTokens ?? loaded.Capabilities?.MaxOutputTokens),
                KeepRecentMessages = loaded.Bot.MemorySettings.KeepRecentMessages,
            },
            Tools = tools,
            DirectToolLimit = session.Options.DirectToolLimit,
            ToolFindLimit = session.Options.ToolFindLimit,
            LikelyToolCount = session.Options.LikelyToolCount,
            RecentToolIds = loaded.RecentToolIds,
            ToolQuery = loaded.ToolQuery,
            EarlierToolResultCharacters = session.Options.EarlierToolResultCharacters,
            ToolResultSpillCharacters = session.Options.ToolResultSpillCharacters,
            Model = model,
            Memory = OfferedMemoryTools(session, loaded) is { Count: > 0 } offered && loaded.Memory is { } memory
                ? memory with { CanList = offered.Contains("memory.list") }
                : null,
            Plan = loaded.Plan,
            PlanningContext = loaded.PlanningContext?.Json,
            ServiceMemory = serviceMemory,
            Project = loaded.Project is null
                ? null
                : new ProjectBrief(loaded.Project.Id, loaded.Project.Name, string.IsNullOrWhiteSpace(loaded.Project.Description)
                    ? loaded.Project.Instructions
                    : $"Project description: {loaded.Project.Description}\n\n{loaded.Project.Instructions}"),
            SpaceInstructions = loaded.Added.Blocks,
            OutputStyle = loaded.Added.Style,
        };
    }

    /// <summary>
    /// The space's enabled, non-empty blocks unless the bot ignores them, and the style of the person the run acts
    /// for, or the space's default when they have none. Read in the run's load transaction, as that person, so a
    /// handed-off run takes the style of the person its tree works for and a routine its owner's.
    /// </summary>
    private static async Task<AddedInstructions> ReadAddedInstructions(
        IServiceProvider services,
        Bot bot,
        Run run,
        RunEventRepository events,
        CancellationToken cancellationToken)
    {
        var instructions = services.GetRequiredService<InstructionRepository>();
        List<InstructionBlock> blocks = bot.IgnoresSpaceInstructions
            ? []
            : [.. (await instructions.ListEnabledSpaceInstructions(cancellationToken))
                .Where(block => block.Text.Length > 0)
                .Select(block => new InstructionBlock(block.Name, block.Text))];
        var (style, source) = await instructions.FindOutputStyle(run.PrincipalUserId, cancellationToken) is { Text.Length: > 0 } own
            ? (own.Text, InstructionsApplied.PersonStyle)
            : await services.GetRequiredService<AccountRepository>().GetSpace(run.SpaceId, cancellationToken) is { Settings.DefaultOutputStyle.Length: > 0 } space
                ? (space.Settings.DefaultOutputStyle, InstructionsApplied.SpaceStyle)
                : ((string?)null, (string?)null);
        var recorded = await events.ListEventsOfRun(run.Id, [RunEventTypes.InstructionsApplied], cancellationToken);
        var last = recorded.Count == 0 ? null : RunEventTypes.Read<InstructionsApplied>(recorded[^1].Data.GetRawText());
        return new(blocks, style, source, last);
    }

    /// <summary>
    /// Records in the run's activity which blocks and whose style this execution was given, by name only, when that
    /// differs from what the run last recorded.
    /// </summary>
    private static async Task RecordAddedInstructions(RunSession session, LoadedRun loaded)
    {
        if (loaded.Added.Applied is not { } applied)
        {
            return;
        }

        if (loaded.Added.LastRecorded is { } last && last.Style == applied.Style && last.Blocks.SequenceEqual(applied.Blocks))
        {
            return;
        }

        await session.Writer.Append(session.RunId, RunEventTypes.InstructionsApplied, applied);
    }

    private static string BuildInstructions(RunSession session, LoadedRun loaded, IReadOnlyList<ToolDefinition> tools)
    {
        if (loaded.ReviewContext is { } context)
        {
            return DailyReview.Instructions(context, session.Thread.ArchivedAt is not null);
        }

        var instructions = session.IsQuietRoutine
            ? JoinInstructions(loaded.Bot!.Instructions, QuietRoutine.Instructions)
            : loaded.Bot!.Instructions;
        if (loaded.Run.IsBotRequest)
        {
            var advice = session.OffersBuiltin(DelegateTool.MessageBotName)
                ? "You may ask for one second opinion on a distinct question if essential."
                : "Reply directly.";
            return JoinInstructions(instructions,
                $"Another bot is waiting for advice only. {advice} Answer briefly from the request and your knowledge. No bot in this exchange can browse, use a computer or take actions. If tools are needed, say what is missing and return immediately. Never forward the task or poll bots for access.");
        }

        instructions = JoinInstructions(instructions, HumanHandoffGuidance);

        if (session.OffersBuiltin(DelegateTool.MessageBotName))
        {
            instructions = JoinInstructions(instructions,
                "Use your own tools for live information and actions. message_bot is advice only. Never relay a tool request or ask around for access. If blocked, tell the person what you tried and what would unblock it.");
        }

        if (ComputerTools.Names.Any(session.OffersBuiltin) || SandboxTools.Names.Any(session.OffersBuiltin))
        {
            if (loaded.Sandbox?.Network is NetworkAccess.Off)
            {
                instructions = JoinInstructions(instructions, "Sandbox network is off. Websites cannot load there. Use a separate web tool if available and appropriate, or explain the network setting.");
            }
            else if (loaded.Sandbox?.Network is NetworkAccess.Allowlist)
            {
                instructions = JoinInstructions(instructions, "The sandbox network allows only named hosts. A blocked site does not mean the desktop is offline.");
            }
        }

        if (session.OffersBuiltin(LocalScreenTools.PilotName))
        {
            instructions = JoinInstructions(instructions, LocalScreenTools.PilotRunGuidance);
        }

        if (session.OffersBuiltin(LocalBrowser.Name))
        {
            instructions = JoinInstructions(instructions, LocalBrowser.Guidance(loaded.BrowserPilotSchema is not null));
        }
        else if (loaded.Run.Trigger is RunTrigger.Message
            && (ComputerTools.Names.Any(session.OffersBuiltin) || SandboxTools.Names.Any(session.OffersBuiltin)
                || LocalScreenTools.Names.Any(session.OffersBuiltin) || WebTools.Names.Any(session.OffersBuiltin)))
        {
            instructions = JoinInstructions(instructions, LocalBrowser.UnavailableGuidance);
        }

        if (loaded.PassGate is { } gate)
        {
            instructions = JoinInstructions(instructions, InitiativePass.Instructions(gate.Level, loaded.PassFeedback));
        }
        var cardToolName = BuiltinTool.ModelName(ConversationCards.ShowName);

        return tools.Any(tool => !tool.DefinedByServer && tool.Name == cardToolName)
            ? JoinInstructions(instructions, ConversationCards.RunGuidance)
            : instructions;
    }

    private static string JoinInstructions(string existing, string addition) =>
        string.IsNullOrWhiteSpace(existing) ? addition : $"{existing}\n\n{addition}";

    /// <summary>The memory tools the run is offered. A bot that cannot keep notes is given no notes.</summary>
    private static List<string> OfferedMemoryTools(RunSession session, LoadedRun loaded) =>
    [
        .. loaded.Granted
            .Select(granted => session.FindTool(granted.Tool.Id))
            .OfType<RunTool>()
            .Where(tool => tool.Builtin is not null && MemoryTools.IsMemoryTool(tool.Tool.Name))
            .Select(tool => tool.Tool.Name),
    ];

    private static ToolDefinition ToDefinition(RunSession session, LoadedRun loaded, RunTool tool) => new()
    {
        ToolId = tool.Tool.Id,
        Name = tool.ModelName,
        Description = tool.Builtin?.Name switch
        {
            DelegateTool.MessageBotName => DelegateTool.DescribeMessages(loaded.Recipients),
            DelegateTool.Name => DelegateTool.DescribeFor(loaded.Children),
            { } name when LocalScreenTools.IsScreenTool(name) => LocalScreenTools.DescribeFor(
                tool.Builtin!.Description, loaded.LocalScreenPlatforms, name, session.OffersBuiltin),
            _ => tool.Builtin?.Description ?? tool.Tool.Description,
        },
        IsDelegation = tool.IsDelegation,
        IsIdempotent = tool.Builtin is { IsIdempotent: true },
        InputSchema = tool.Builtin?.Name is LocalBrowser.Name
            ? LocalBrowser.SchemaFor(loaded.BrowserNames, loaded.BrowserPilotSchema)
            : tool.Builtin?.InputSchema ?? tool.Tool.InputSchema,
        DefinitionHash = tool.Tool.DefinitionHash,
        Sensitivity = tool.Sensitivity,
        RequiresApproval = session.EffectNow(tool, tool.Effect, session.LoadedApprovalLevel) is GrantEffect.Ask
            || tool.Builtin is { RequiresApprovalForCall: not null }
            || session.RuleAsks(tool)
            || session.JudgedRuleReaches(tool)
            || session.MayAskLater(tool),
        DefinedByServer = tool.Builtin is null,
        Group = tool.Builtin is null ? tool.Connection?.Name : null,
    };

    #endregion

    #region Recovery

    /// <summary>
    /// Answers a secret call a dead worker left claimed, so the run never waits on a value that may already have been
    /// typed. The call is never retried, and only its result and the screen it held change.
    /// </summary>
    private async Task<IReadOnlyDictionary<Guid, ToolCall>?> ExpireClaimedSecrets(
        IServiceProvider services,
        LoadedRun loaded,
        CancellationToken cancellationToken)
    {
        Dictionary<Guid, ToolCall> expired = [];
        var calls = services.GetRequiredService<ToolCallRepository>();

        // The run is locked before its calls, as every answer to a call does, so a claim and a recovery take turns.
        await services.GetRequiredService<RunRepository>().GetRunForUpdate(loaded.Run.RootRunId, cancellationToken);

        var claimed = loaded.UnsettledRows
            .Where(row => row.Status is ToolCallStatus.Claimed && ComputerTools.IsAskSecret(row.ToolName))
            .ToList();
        foreach (var row in claimed)
        {
            if (!await calls.TryRecoverSecret(row.RunId, cancellationToken))
            {
                return null;
            }
        }

        foreach (var row in claimed)
        {
            if (await calls.GetToolCallForUpdate(row.Id, cancellationToken) is { Status: ToolCallStatus.Claimed } call
                && ComputerTools.IsAskSecret(call.ToolName))
            {
                ToolDecisions.Expire(call, "The value was not confirmed typed.", time.GetUtcNow());
                expired[call.Id] = call;
            }
        }

        return expired;
    }

    /// <summary>
    /// What the log needs before the run goes on: that it started (again), and the end of anything an earlier worker
    /// left open. A step whose model call was cut off is discarded, or completed if its message did reach the
    /// thread. A tool call the log never saw finish is closed with what its row says, or as interrupted; a read-only
    /// one that was running is left open, because the runtime runs it again.
    /// </summary>
    private IEnumerable<NewRunEvent> RecoveryEvents(
        RunSession session,
        LoadedRun loaded,
        IReadOnlyDictionary<Guid, ToolCall> recovered)
    {
        var run = loaded.Run;
        yield return RunEventWriter.Event(
            run.Id,
            RunEventTypes.RunStarted,
            new RunStatusChanged(RunStatus.Running.ToWireName(), null, null, run.Attempt, null));

        if (loaded.Steps.Open is { } open)
        {
            yield return loaded.OpenStepMessage is { } stored && !(session.IsQuietRoutine && QuietRoutine.IsSilentReply(stored))
                ? RunEventWriter.Event(run.Id, RunEventTypes.MessageCompleted, new MessageCompleted(stored.ToResponse(runPrincipalUserId: run.PrincipalUserId)))
                : RunEventWriter.Event(run.Id, RunEventTypes.StepDiscarded, open);
        }

        foreach (var callId in loaded.UnsettledCalls)
        {
            var row = recovered.TryGetValue(callId, out var recoveredRow)
                ? recoveredRow
                : loaded.UnsettledRows.FirstOrDefault(call => call.Id == callId);

            if (row?.Status is ToolCallStatus.PendingApproval or ToolCallStatus.Claimed or ToolCallStatus.Approved)
            {
                continue;
            }

            if (row?.ToolName == BotMentionCall.Name)
            {
                continue;
            }

            // A read-only or idempotent call runs again. A delegation is asked again, and resolves to the same child run.
            if (row is { Status: ToolCallStatus.Running } && session.FindTool(row.ToolId) is { MayRunAgain: true })
            {
                logger.LogInformation("Tool call {ToolCallId} of run {RunId} was cut off and will be asked again", callId, run.Id);
                session.ExpectRerun(callId);
                continue;
            }

            // The runtime may report this call's result once more as it goes on; the log has its end from here.
            session.MarkSettled(callId);
            yield return RunEventWriter.Event(run.Id, RunEventTypes.ToolCompleted, Settled(session, callId, row));
        }
    }

    private static ToolCompleted Settled(RunSession session, Guid callId, ToolCall? row) =>
        row is { Result: { } result, Status: not ToolCallStatus.Running }
            ? new ToolCompleted(
                callId,
                row.Status.ToString().ToLowerInvariant(),
                row.IsError,
                session.Preview(result, session.FindTool(row.ToolId)?.ModelName),
                Duration(row))
            : new ToolCompleted(callId, "interrupted", true, "interrupted, outcome unknown", 0);

    private static long Duration(ToolCall row) =>
        row is { StartedAt: { } started, FinishedAt: { } finished } ? (long)(finished - started).TotalMilliseconds : 0;

    private Refusal? FindReasonNotToStart(LoadedRun loaded)
    {
        if (loaded.Run.CancelRequestedAt is not null)
        {
            return new Refusal(RunStatus.Cancelled, RunReasons.CancelledByUser, null);
        }

        if (loaded.Run.Attempt >= options.Value.MaxAttempts)
        {
            return new Refusal(
                RunStatus.Failed,
                RunReasons.LeaseLost,
                new RunError(RunReasons.LeaseLost, $"The run was interrupted {loaded.Run.Attempt} times and was not started again."));
        }

        if (loaded.Bot is not { Status: BotStatus.Active })
        {
            return Failed("bot_unavailable", "This bot is paused or removed, so it cannot answer.");
        }

        if (loaded.Run.Trigger is RunTrigger.Initiative && loaded.PassGate is null)
        {
            return Failed("initiative_off", "Initiative is off or paused for this person, so the planning pass did not run.");
        }

        if (loaded.Connection is not { } connection)
        {
            return Failed("model_unavailable", "The bot's model connection is missing or this server has no adapter for it.");
        }

        var resolution = catalog.Resolve(connection.Kind);

        if (resolution.Provider is not { } provider
            || (provider.FixedAddress is null && !Uri.TryCreate(connection.BaseUrl, UriKind.Absolute, out _)))
        {
            return Failed("model_unavailable", resolution.Refusal ?? "The bot's model connection is missing or this server has no adapter for it.");
        }

        return loaded.Credential.Problem is { } problem ? RefusedCredential(loaded, problem) : null;
    }

    /// <summary>
    /// The run's credential cannot be had. A sign-in is the run's own person's, so the sentence speaks to them: no
    /// other person's sign-in, and no key, is used in its place.
    /// </summary>
    private static Refusal RefusedCredential(LoadedRun loaded, ModelCredentialProblem problem)
    {
        var bot = loaded.Bot!.Name;
        var connection = loaded.Connection!.Name;
        return problem switch
        {
            ModelCredentialProblem.SignInMissing => Failed(
                RunReasons.SignInRequired,
                $"{bot} answers with {connection}, which each person signs in to with their own account. Sign in with yours to talk to it."),
            ModelCredentialProblem.SignInEnded => Failed(RunReasons.SignInEnded, $"Your {connection} sign-in has ended. Sign in again to talk to {bot}."),
            ModelCredentialProblem.Unreachable => Failed(ModelFailure.Unreachable.ToWireName(), loaded.Credential.Message ?? string.Empty),
            ModelCredentialProblem.NotAvailable => Failed("model_unavailable", loaded.Credential.Message ?? string.Empty),
            _ when loaded.Connection.SecretId is not null =>
                Failed("model_unavailable", "The key of the bot's model connection could not be read. Save the key on the connection again."),
            _ => Failed("model_unavailable", loaded.Credential.Message ?? string.Empty),
        };
    }

    /// <summary>
    /// The run's model client. On a sign-in connection each call gets the person's credential first, renewed when it
    /// runs out soon, and the run scrubs every token it is handed; a key connection's client holds its key.
    /// </summary>
    private IModelChatClient ChatClient(
        IModelClientProvider provider,
        ModelEndpoint endpoint,
        Bot bot,
        ModelCredential credential,
        Redactor redactor,
        bool isBotRequest)
    {
        var settings = isBotRequest ? bot.ModelSettings with { WebSearch = WebSearchMode.Off } : bot.ModelSettings;
        return credential.SignIn is null
            ? provider.CreateChatClient(endpoint, credential.Value, bot.Model, settings)
            : new RenewingChatClient(provider, endpoint, bot.Model, settings, credentials, credential, redactor.Remember);
    }

    private static string CodeFor(ModelCredentialProblem? problem) =>
        problem switch
        {
            ModelCredentialProblem.SignInMissing => RunReasons.SignInRequired,
            ModelCredentialProblem.SignInEnded => RunReasons.SignInEnded,
            ModelCredentialProblem.Unreachable => ModelFailure.Unreachable.ToWireName(),
            _ => "model_unavailable",
        };

    private static string WaitingReason(RunSession session) =>
        session.WaitsForAPersonAtTheScreen ? RunReasons.AwaitingTakeover : RunReasons.AwaitingApproval;

    private static Refusal Failed(string code, string message) => new(RunStatus.Failed, null, new RunError(code, message));

    #endregion

    #region Finishing

    private void SetEndedRow(Run run, RunStatus status, string? reason, RunError? error)
    {
        run.Status = status;
        run.StatusReason = reason;
        run.Error = error;
        run.LeaseOwner = null;
        run.LeaseExpiresAt = null;
        run.FinishedAt = time.GetUtcNow();
    }

    private void AnnounceRunEnd(Run run)
    {
        signals.Publish(run.SpaceId, run.PrincipalUserId,
            new UserSignal(UserSignalKinds.RunFinished, run.ThreadId, run.Id));
        push.RunEnded(run.SpaceId, run.PrincipalUserId, run.BotId, run.ThreadId, run.Status);
    }

    /// <summary>
    /// Ends a run the agent did not finish, with the status the reason calls for, and returns it. Null when the run
    /// is left as it is for another execution: the server is stopping. A run whose lease another claim holds now
    /// writes nothing at all.
    /// </summary>
    private async Task<RunStatus?> FinishAfterFailure(RunSession session, Exception failure, CancellationToken stopping)
    {
        if (session.LeaseLost || IsLeaseLostAbove(session) || Find<LeaseLostException>(failure) is not null)
        {
            throw new LeaseLostException(session.RunId);
        }

        var (status, reason, error) = WhyItStopped(session, failure, stopping);

        if (status is null)
        {
            await LeaveForAnotherExecution(session);
            return null;
        }

        await Finish(session, status.Value, reason, error);
        return status;
    }

    private (RunStatus? Status, string? Reason, RunError? Error) WhyItStopped(RunSession session, Exception failure, CancellationToken stopping)
    {
        if (session.CancelledByUser || Find<RunStopRequestedException>(failure) is not null)
        {
            return (RunStatus.Cancelled, IsCancelledAbove(session) ? RunReasons.CancelledByParent : RunReasons.CancelledByUser, null);
        }

        // A child stops with the run that delegated to it, when that run was cancelled or a rule ended it.
        if (IsCancelledAbove(session))
        {
            return (RunStatus.Cancelled, RunReasons.CancelledByParent, null);
        }

        if (session.EndedByRule is { } rule)
        {
            return (RunStatus.Failed, rule.Reason, new RunError(rule.Reason, rule.Message));
        }

        // A run beneath this one waits for a person, so this one waits with it.
        if (session.PausedForChild)
        {
            return (RunStatus.Waiting, WaitingReason(session), null);
        }

        if (stopping.IsCancellationRequested && failure is OperationCanceledException)
        {
            return (null, null, null);
        }

        if (Find<RunLimitException>(failure) is { } limit)
        {
            return (
                RunStatus.Failed,
                limit.Reason,
                new RunError(limit.Reason, limit.Message, new RunErrorLimit(limit.Kind, limit.Used, limit.Cap)));
        }

        if (Find<ModelCredentialException>(failure) is { } refused)
        {
            logger.LogWarning("Run {RunId} lost its credential: {Problem}", session.RunId, refused.Credential.Problem);
            return (RunStatus.Failed, null, new RunError(CodeFor(refused.Credential.Problem), refused.Credential.Message ?? string.Empty));
        }

        if (Find<ModelProviderException>(failure) is { } provider)
        {
            // The reason is the adapter's sanitized reading of the error body: a code and the fields refused, never the input.
            logger.LogWarning(
                "Run {RunId} failed at the model provider: {Failure} (HTTP {Status}) {Reason}",
                session.RunId,
                provider.Failure,
                provider.HttpStatus,
                provider.ProviderReason);
            return (RunStatus.Failed, null, new RunError(provider.Failure is ModelFailure.TooLong ? "context_too_long" : provider.Failure.ToWireName(), provider.Message));
        }

        logger.LogError(failure, "Run {RunId} failed", session.RunId);
        return (RunStatus.Failed, null, new RunError("internal", "The run failed unexpectedly. The server log has the details."));
    }

    /// <summary>The server is stopping. A root's lease is released for the next server; a child is left to its root.</summary>
    private Task LeaveForAnotherExecution(RunSession session) =>
        session.Parent is null ? ReleaseLease(session) : Task.CompletedTask;

    private static bool IsCancelledAbove(RunSession session) =>
        session.Parent is { } parent && (parent.CancelledByUser || parent.EndedByRule is not null || IsCancelledAbove(parent));

    private static bool IsLeaseLostAbove(RunSession session) =>
        session.Parent is { } parent && (parent.LeaseLost || IsLeaseLostAbove(parent));

    /// <summary>
    /// Sets the run's status and appends the event that reports it, in one transaction, after closing whatever the
    /// run left open. If another worker holds the run by now, nothing is written.
    /// </summary>
    private async Task Finish(RunSession session, RunStatus status, string? reason, RunError? error)
    {
        var closing = session.CloseOpenWork();

        if (closing.Count == 0)
        {
            await session.AnnounceStoredMessage();
        }

        var changed = new RunStatusChanged(status.ToWireName(), reason, error is null ? null : new RunProblem(error.Code, error.Message), session.Attempt, session.Usage.ToTotals());
        (Run Run, ChatThread Thread, Message? Handoff, OutreachDelivery? Outreach)? ended = null;
        QueuedRun? next = null;
        IReadOnlyList<RunEvent> swept = [];
        await session.Writer.Write(
            async (services, produced) =>
            {
                ended = await SetStatus(services, session, status, reason, error);
                produced.AddRange(closing);

                if (status is RunStatus.Completed && ended is { } over
                    && await ApplyReplyQuote(services, session, over.Run, over.Thread) is { } quoted)
                {
                    produced.Add(RunEventWriter.Event(session.RunId, RunEventTypes.MessageCompleted,
                        new MessageCompleted(quoted.ToResponse(runPrincipalUserId: session.Tenant.UserId))));
                }

                produced.Add(RunEventWriter.Event(session.RunId, EventTypeFor(status), changed));
                return ended;
            },
            async services =>
            {
                if (ended is not { } over || status is RunStatus.Waiting)
                {
                    return;
                }

                var line = services.GetRequiredService<ThreadLine>();
                swept = await line.EndOpenDescendants(over.Run, CancellationToken.None);
                next = await line.RunEnded(over.Run, over.Thread, CancellationToken.None);
            });
        logger.LogInformation("Run {RunId} is {Status} ({Reason})", session.RunId, status, reason);
        hub.Publish(session.RootRunId, swept);

        if (ended?.Outreach is { } outreach)
        {
            Announce(outreach, session.Thread.Id);
        }

        if (ended?.Handoff is { } handoff)
        {
            signals.Publish(
                session.Tenant.SpaceId,
                session.Tenant.UserId,
                new UserSignal(UserSignalKinds.ThreadChanged, handoff.ThreadId, null));
        }

        if (next is not null)
        {
            hub.Publish(next.Run.RootRunId, next.Events);
            signals.Publish(next.Run.SpaceId, next.Run.PrincipalUserId, new UserSignal(UserSignalKinds.ThreadChanged, next.Run.ThreadId, next.Run.Id));
            ScreenStarted(next);
        }

        // A slot is free and the thread can take its next message.
        signal.Wake();

        // A child's thread is not one its person watches: what they need to know surfaces on the root.
        if (session.Parent is not null
            || session.IsQuietRoutine && ended is { Thread.ArchivedAt: not null }
            || session.IsInitiativePass)
        {
            return;
        }

        signals.Publish(
            session.Tenant.SpaceId,
            session.Tenant.UserId,
            new UserSignal(
                status is RunStatus.Waiting ? UserSignalKinds.ApprovalWaiting : UserSignalKinds.RunFinished,
                session.Thread.Id,
                session.RunId));

        // Only the worker whose status change was written wakes the person, so one end is one push.
        if (ended is not null)
        {
            push.RunEnded(session.Tenant.SpaceId, session.Tenant.UserId, session.BotId, session.Thread.Id, status);
        }
    }

    /// <summary>
    /// The fenced status change. Returns the run and its thread, both locked, or null when the run's person cannot
    /// see the thread any more. The run row is locked first and the thread second, as everywhere a run is ended.
    /// </summary>
    private async Task<(Run Run, ChatThread Thread, Message? Handoff, OutreachDelivery? Outreach)?> SetStatus(
        IServiceProvider services,
        RunSession session,
        RunStatus status,
        string? reason,
        RunError? error)
    {
        var threads = services.GetRequiredService<ThreadRepository>();
        var runs = services.GetRequiredService<RunRepository>();
        var run = await LockHeldRun(runs, session);
        var now = time.GetUtcNow();
        run.Status = status;
        run.StatusReason = reason;
        run.Error = error;
        run.LeaseOwner = null;
        run.LeaseExpiresAt = null;
        run.Usage = session.Usage;

        if (status is RunStatus.Waiting)
        {
            run.WaitingSince = now;
        }
        else
        {
            run.FinishedAt = now;

            // A run that has ended adds what it used to its own subtree and to every run above it, once.
            await runs.AddToSubtreeUsage(run.Id, run.Usage, CancellationToken.None);
        }

        if (await threads.GetThreadForUpdate(run.ThreadId, CancellationToken.None) is not { } thread)
        {
            return null;
        }

        if (session.IsQuietRoutine)
        {
            await FinishQuietRoutine(services.GetRequiredService<MessageRepository>(), run, thread);
        }

        OutreachDelivery? outreach = null;

        if (session.IsInitiativePass)
        {
            await services.GetRequiredService<InitiativeService>().AcceptPlan(run.BotId, run.PrincipalUserId, CancellationToken.None);
            outreach = await services.GetRequiredService<OutreachService>().PassEnded(run, thread, session.Tainted, CancellationToken.None);
        }

        thread.LastActivityAt = now;
        var handoff = await services.GetRequiredService<HandoffNotes>().Append(run, CancellationToken.None);
        return (run, thread, handoff, outreach);
    }

    private static async Task<Message?> ApplyReplyQuote(
        IServiceProvider services, RunSession session, Run run, ChatThread thread)
    {
        var cancellationToken = CancellationToken.None;
        if (session.Parent is not null || run.Trigger is not RunTrigger.Message)
        {
            return null;
        }

        var calls = services.GetRequiredService<ToolCallRepository>();
        var choices = await calls.ListSuccessfulCalls(run.Id, ConversationReply.Name,
            BuiltinTool.ModelName(ConversationReply.Name), cancellationToken);
        var selected = choices.FirstOrDefault(call =>
            call.Result is { } result && ConversationReply.SelectedMessage(result) is not null);

        if (selected?.Result is not { } selection || ConversationReply.SelectedMessage(selection) is not { } id)
        {
            return null;
        }

        var messages = services.GetRequiredService<MessageRepository>();
        var source = await messages.FindMessage(id, cancellationToken);
        if (source is null || !ConversationQuotes.CanQuote(thread, source)
            || source.Role is MessageRole.Assistant && source.RunId == run.Id)
        {
            return null;
        }

        var replies = await messages.ListRunReply(thread.Id, run.Id, cancellationToken);
        var answer = replies.LastOrDefault(message =>
            message.Role is MessageRole.Assistant && message.AuthorBotId == run.BotId
            && message.DeletedAt is null && !message.Withheld && message.Position > source.Position
            && message.Parts.OfType<TextPart>().Any(part => !string.IsNullOrWhiteSpace(part.Text)));

        if (answer is null || await messages.GetMessageForUpdate(answer.Id, cancellationToken) is not { } stored)
        {
            return null;
        }

        var quote = await ConversationQuotes.Snapshot(thread, source, services.GetRequiredService<BotRepository>(),
            services.GetRequiredService<AccountRepository>(), cancellationToken, session.Redactor.Redact);
        stored.Parts = [quote, .. stored.Parts];
        return stored;
    }

    private static async Task FinishQuietRoutine(MessageRepository messages, Run run, ChatThread thread)
    {
        if (await messages.GetLastPlacedMessage(thread.Id, CancellationToken.None) is { } reply
            && reply.RunId == run.Id
            && QuietRoutine.IsSilentReply(reply))
        {
            messages.Remove(reply);
            if (run.Status is RunStatus.Completed)
            {
                return;
            }
        }

        thread.ArchivedAt = null;
    }

    /// <summary>
    /// Tells the person's open views that what a pass posted is there, and wakes their devices when a push is due. Run after
    /// the transaction that posted it has committed, so the push is never ahead of the message it is about.
    /// </summary>
    private void Announce(OutreachDelivery outreach, Guid passThreadId)
    {
        signals.Publish(outreach.SpaceId, outreach.UserId, new UserSignal(UserSignalKinds.ThreadChanged, passThreadId, null));

        if (outreach.ThreadId is { } main)
        {
            signals.Publish(outreach.SpaceId, outreach.UserId, new UserSignal(UserSignalKinds.ThreadChanged, main, null));

            if (outreach.Push)
            {
                push.Outreach(outreach.SpaceId, outreach.UserId, outreach.BotId, main);
            }
        }
    }

    /// <summary>
    /// The run row, locked, after checking this execution still holds the lease that covers it. A root holds its own;
    /// a child is covered by its root's, which is locked first, the order every writer of a tree takes its rows in.
    /// </summary>
    private static async Task<Run> LockHeldRun(RunRepository runs, RunSession session)
    {
        if (session.Parent is not null && !IsHeld(await runs.GetRunForUpdate(session.LeaseRunId, CancellationToken.None), session.Fence))
        {
            throw new LeaseLostException(session.RunId);
        }

        var run = await runs.GetRunForUpdate(session.RunId, CancellationToken.None);
        var held = session.Parent is null ? IsHeld(run, session.Fence) : run is { Status: RunStatus.Running };
        return held ? run! : throw new LeaseLostException(session.RunId);
    }

    private static bool IsHeld(Run? run, RunFence fence) =>
        run is { Status: RunStatus.Running } && run.LeaseOwner == fence.Worker && run.Attempt == fence.Attempt;

    private Task ReleaseLease(RunSession session)
    {
        logger.LogInformation("The server is stopping; run {RunId} is released for another worker", session.RunId);
        return session.Tenant.Transact(
            services => services.GetRequiredService<RunRepository>().ReleaseLease(session.RunId, session.Fence, CancellationToken.None),
            CancellationToken.None);
    }

    private static string EventTypeFor(RunStatus status) => status switch
    {
        RunStatus.Waiting => RunEventTypes.RunWaiting,
        RunStatus.Completed => RunEventTypes.RunCompleted,
        RunStatus.Cancelled => RunEventTypes.RunCancelled,
        _ => RunEventTypes.RunFailed,
    };

    private static T? Find<T>(Exception? failure)
        where T : Exception =>
        failure switch
        {
            null => null,
            T found => found,
            AggregateException many => many.InnerExceptions.Select(Find<T>).FirstOrDefault(found => found is not null),
            _ => Find<T>(failure.InnerException),
        };

    #endregion

    #region Watching

    /// <summary>
    /// Looks at the run row while the run executes: renews the lease, and stops the run when a person asked for that
    /// or when another worker has taken it. This is how a cancel reaches a run on another server.
    /// </summary>
    private async Task Watch(RunSession session, CancellationToken stop)
    {
        var renewedAt = time.GetTimestamp();
        var lastRead = time.GetTimestamp();

        while (!stop.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(options.Value.WatchInterval, time, stop);
                var renew = time.GetElapsedTime(renewedAt) >= options.Value.LeaseRenewInterval;
                var lease = await ReadLease(session, renew, stop);
                renewedAt = renew ? time.GetTimestamp() : renewedAt;
                lastRead = time.GetTimestamp();

                if (!lease.Held)
                {
                    session.LoseLease();
                    return;
                }

                if (lease.CancelRequested)
                {
                    session.CancelByUser();
                }
            }
            catch (OperationCanceledException)
            {
                logger.LogTrace("Run {RunId} is no longer watched", session.RunId);
                return;
            }
            catch (ObjectDisposedException)
            {
                // The host is gone. Nothing of this run may touch the database again.
                logger.LogTrace("Run {RunId} outlived its host", session.RunId);
                return;
            }
            catch (Exception exception)
            {
                logger.LogWarning(exception, "Could not read the lease of run {RunId}; trying again", session.RunId);

                // A lease nobody could renew for this long has lapsed, and another claim may hold the run. Stop.
                if (time.GetElapsedTime(lastRead) >= leaseDuration)
                {
                    session.LoseLease();
                    return;
                }
            }
        }
    }

    private static Task<LeaseState> ReadLease(RunSession session, bool renew, CancellationToken cancellationToken) =>
        session.Tenant.Transact(
            async services =>
            {
                var runs = services.GetRequiredService<RunRepository>();

                // A child's lease is its root's, which the root's own watch renews.
                if (renew && session.Parent is null && !await runs.RenewLease(session.RunId, session.Fence, cancellationToken))
                {
                    return new LeaseState(false, false);
                }

                return await runs.ReadLease(session.LeaseRunId, session.RunId, session.Fence, cancellationToken);
            },
            cancellationToken);

    #endregion

    #region Nested Types

    private sealed record StepState(int Count, StepChanged? Open);

    private sealed record Refusal(RunStatus Status, string? Reason, RunError? Error);

    private sealed record LoadedRun(
        Run Run,
        ChatThread? Thread,
        Bot? Bot,
        ModelConnection? Connection,
        ModelCredential Credential,
        EffectivePolicy Policy,
        RunCeilings Limits,
        ModelPricing Pricing,
        IReadOnlyList<GrantedTool> Granted,
        StepState Steps,
        int UnmeteredCalls,
        Message? OpenStepMessage,
        IReadOnlyList<Guid> UnsettledCalls,
        IReadOnlyList<ToolCall> UnsettledRows,
        IReadOnlyList<PendingResponse> Answers,
        IReadOnlyList<Guid> Delivered,
        IReadOnlyList<Guid> RequestedCalls,
        IReadOnlyList<ToolConnection> ToolConnections,
        IReadOnlyDictionary<Guid, string> ToolModelNames,
        ModelCapabilities? Capabilities,
        PhoneCapabilities PhoneCapabilities,
        bool HasCellularHistory,
        RecalledMemory? Memory,
        RecalledPlan? Plan,
        bool MemoryUnavailableNoted,
        string? LatestPersonMessage,
        IReadOnlyList<Guid> RecentToolIds,
        string? ToolQuery,
        IReadOnlyList<Bot> Children,
        IReadOnlyList<Bot> Recipients,
        Project? Project,
        string? ReviewContext,
        ConversationExcerpt? PlanningContext,
        InitiativeGate? PassGate,
        string? PassFeedback,
        AddedInstructions Added,
        ApprovalLevel ApprovalLevel,
        SandboxSettings? Sandbox,
        bool LocalUsable,
        bool LocalAgentUsable,
        IReadOnlyList<string> LocalScreenPlatforms,
        IReadOnlyList<string> BrowserNames,
        JsonElement? BrowserPilotSchema);

    /// <summary>
    /// What is added after the bot's and the project's instructions: the space's enabled blocks and the style of the
    /// run's person, or the space's default, with what the run's activity last recorded about them.
    /// </summary>
    private sealed record AddedInstructions(
        IReadOnlyList<InstructionBlock> Blocks,
        string? Style,
        string? StyleSource,
        InstructionsApplied? LastRecorded)
    {
        public static AddedInstructions None { get; } = new([], null, null, null);

        public InstructionsApplied? Applied =>
            Blocks.Count == 0 && Style is null ? null : new([.. Blocks.Select(block => block.Name)], StyleSource);
    }

    #endregion
}
