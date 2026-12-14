namespace Drover.Engine.Runs;

/// <summary>The run stopped itself at a limit. <see cref="Reason"/> is the status reason the run ends with.</summary>
public sealed class RunLimitException(string reason, string message, string kind, long used, long cap) : Exception(message)
{
    #region Properties

    public string Reason => reason;

    public string Kind => kind;

    public long Used => used;

    public long Cap => cap;

    #endregion
}

/// <summary>A catalog tool as one run sees it: the row, the effective grant at the start, and the name the model uses.</summary>
public sealed record RunTool(Tool Tool, GrantEffect Effect, string ModelName, BuiltinTool? Builtin, ToolConnection? Connection = null)
{
    /// <summary>DroverHand knows this tool only reads: it is built in and marked so. A server's word for it is not enough.</summary>
    public ToolSensitivity Sensitivity => Tool.SensitivityOn(Connection);

    public bool IsKnownToOnlyRead => Builtin is not null && Tool.Sensitivity is ToolSensitivity.Read;

    /// <summary>The built-in <c>delegate</c> tool, whose calls run a bot beneath this one as a child run.</summary>
    public bool IsDelegation => Builtin?.Name is DelegateTool.Name or DelegateTool.MessageBotName;

    /// <summary>
    /// A call cut off by a restart is asked again: it only reads, it resolves to the same child run, or DroverHand knows
    /// running it twice does what running it once did.
    /// </summary>
    public bool MayRunAgain => IsKnownToOnlyRead || IsDelegation || Builtin is { IsIdempotent: true };

    /// <summary>
    /// Whether a call still needs a person at the middle approval level. A built-in tool states its own; a tool server's
    /// tool is contained only when it is marked read-only.
    /// </summary>
    public ToolRisk Risk => Builtin is not null
        ? Builtin.Risk
        : Sensitivity is ToolSensitivity.Read ? ToolRisk.Contained : ToolRisk.Risky;
}

/// <summary>
/// The state of one execution of one run, shared by its governor, its model client, and the executor: which step it
/// is on, which tool calls are in flight, and the one writer of its events. It lives from claim to finish; nothing
/// in it is needed to continue after a restart, because everything that matters is in the database.
/// </summary>
public sealed class RunSession(
    Run run,
    ChatThread thread,
    string workerId,
    RunTenant tenant,
    RunEventWriter writer,
    IReadOnlyList<RunTool> tools,
    Redactor redactor,
    RunOptions options,
    TimeProvider time,
    RunCeilings limits,
    int stepsSoFar,
    IReadOnlyList<Guid> alreadyDelivered,
    RunSession? parent = null,
    int unmeteredCallsSoFar = 0,
    InitiativeGate? passGate = null,
    ApprovalLevel approvalLevel = ApprovalLevel.AskBeforeWrites) : IAsyncDisposable
{
    #region Private Fields

    private const int PreviewLength = 500;

    private readonly CancellationTokenSource stop = new();

    private readonly ConcurrentDictionary<string, ToolCallState> calls = new(StringComparer.Ordinal);

    private readonly ConcurrentDictionary<Guid, bool> reruns = new();

    private readonly ConcurrentDictionary<Guid, bool> settled = new();

    private readonly ConcurrentDictionary<Guid, bool> requestedBefore = new();

    private readonly SemaphoreSlim announcing = new(1, 1);

    private readonly HashSet<Guid> delivered = [.. alreadyDelivered];

    private readonly ConcurrentDictionary<string, bool> waitingOnChildren = new(StringComparer.Ordinal);

    private int step = stepsSoFar;

    /// <summary>Model calls tools made for this execution, such as reading the screen. They count against the step limit.</summary>
    private int toolModelCalls;

    /// <summary>
    /// Model calls of the run, tools' calls included, whose usage was missing or zero. Seeded from the calls the
    /// records already hold, so a wait for a person or a restart cannot start the count again.
    /// </summary>
    private int unmeteredModelCalls = unmeteredCallsSoFar;

    private StepChanged? openStep;

    private StepChanged? lastStep;

    private StepChanged? unannounced;

    private RunUsage usage = run.Usage;

    private int warnedAboutCache;

    #endregion

    #region Properties

    public Guid RunId => run.Id;

    public Guid RootRunId => run.RootRunId;

    public Guid BotId => run.BotId;

    public int Attempt => run.Attempt;

    /// <summary>
    /// This execution's claim. Every write it makes is checked against it. A child run has no claim of its own: the
    /// root's lease covers the tree, so a child's writes are checked against the root's claim.
    /// </summary>
    public RunFence Fence { get; } = parent?.Fence ?? new(workerId, run.Attempt);

    /// <summary>The run whose lease covers this one: the run itself for a root, the tree's root for a child.</summary>
    public Guid LeaseRunId => parent is null ? run.Id : run.RootRunId;

    /// <summary>The session of the run that delegated to this one, executing in the same worker. Null for a root.</summary>
    public RunSession? Parent => parent;

    /// <summary>The session of the run at the top of this tree, executing in the same worker: this one for a root.</summary>
    public RunSession Root => parent?.Root ?? this;

    public Guid? ParentToolCallId => run.ParentToolCallId;

    public int Depth => run.Depth;

    /// <summary>A delegation beneath this run waits for a person, so this run stops here and waits with it.</summary>
    public bool PausedForChild { get; private set; }

    /// <summary>The run asked a person to take over its bot's screen in this execution, so it waits for them there.</summary>
    public bool WaitsForAPersonAtTheScreen { get; private set; }

    public ChatThread Thread => thread;

    public bool IsBotRequest => run.IsBotRequest;

    public bool IsQuietRoutine => run.Trigger is RunTrigger.Schedule
        && thread.Origin is ThreadOrigin.RoutineCheck or ThreadOrigin.DailyReview;

    /// <summary>
    /// The run is a planning pass: nobody asked for it, nobody reads its conversation, and its tool filter is the gate of
    /// the person's level.
    /// </summary>
    public bool IsInitiativePass => passGate is not null;

    public RunTenant Tenant => tenant;

    public RunEventWriter Writer => writer;

    public Redactor Redactor => redactor;

    public RunUsage Usage => usage;

    /// <summary>Cancelled when a person asked the run to stop, or when another worker took it over.</summary>
    public CancellationToken Stopped => stop.Token;

    public bool CancelledByUser { get; private set; }

    /// <summary>Set when a rule ended the run: the reason code and the sentence the run fails with.</summary>
    public (string Reason, string Message)? EndedByRule { get; private set; }

    /// <summary>The bot's rules as they were when the agent was last built, which decides the tools that must ask.</summary>
    public IReadOnlyList<ActiveRule> RulesAtBuild { get; set; } = [];

    /// <summary>
    /// How many tool calls the model has asked for in the whole run: the ones its log holds from executions before
    /// this one, a wait for a person or a restart included, and the ones made since.
    /// </summary>
    public int ToolCallCount => requestedBefore.Keys.Concat(calls.Keys.Select(callId => ToolCallIds.For(RunId, callId))).Distinct().Count();

    public DateTimeOffset Now => time.GetUtcNow();

    /// <summary>
    /// What the rules said about each tool call when the model wrote it, on the arguments as written. The gate
    /// decides from this, because by then the arguments hold only what the rules left.
    /// </summary>
    public ConcurrentDictionary<string, RuledCall> RuledCalls { get; } = new(StringComparer.Ordinal);

    public bool LeaseLost { get; private set; }

    public RunOptions Options => options;

    /// <summary>
    /// The run itself has received a result from an untrusted source. It is a record and nothing more: no tool asks
    /// or is refused because of it. It stays so until the run ends, and a note the run writes carries it.
    /// </summary>
    public bool Tainted { get; private set; } = run.Tainted;

    /// <summary>The first tool whose untrusted text tainted this execution, for provenance kept with later writes.</summary>
    public string? TaintSource { get; private set; }

    #endregion

    #region Interface Implementations

    public async ValueTask DisposeAsync()
    {
        await writer.DisposeAsync();
        announcing.Dispose();
    }

    #endregion

    #region Stopping

    /// <summary>Ends the run because a rule says so. The first rule to end it is the one the run reports.</summary>
    public void EndByRule(string reason, string message)
    {
        EndedByRule ??= (reason, message);
        stop.Cancel();
    }

    /// <summary>
    /// True when a rule decided by code asks a person before this tool is used, going by the rule's conditions about
    /// the tool alone. The framework can stop for approval only on tools marked for it when the agent is built, before
    /// any argument is known. The governor then decides whether the rule asks about each held call.
    /// </summary>
    public bool RuleAsks(RunTool tool) =>
        RulesAtBuild.Any(rule => rule is { Checkpoint: RuleCheckpoint.BeforeTool, Effect: RuleEffect.Ask, Judged: null } && Reaches(rule, tool));

    /// <summary>
    /// True when a rule written as a sentence, of this bot or one above it, is about calls of this tool, going by its
    /// conditions about the tool alone (every tool, when it has none). Such a tool is held for approval at each call, and
    /// the rule check then decides whether a person is asked: see <see cref="RunGovernor.ClearsWithoutAPerson"/>.
    /// </summary>
    public bool JudgedRuleReaches(RunTool tool) =>
        RulesAtBuild.Any(rule => rule is { Checkpoint: RuleCheckpoint.BeforeTool, Judged: not null } && Reaches(rule, tool));

    private static bool Reaches(ActiveRule rule, RunTool tool) =>
        rule.Conditions.All(condition => condition.Kind switch
        {
            RuleConditionKind.ToolIs => condition.Tools.Contains(tool.Tool.Name, StringComparer.Ordinal),
            RuleConditionKind.ToolKind => condition.ToolKinds.Contains(tool.Sensitivity),
            _ => true,
        });

    /// <summary>
    /// A child run of this one waits for a person. This run stops where it is and waits too: its call to the child
    /// stays open, and is asked again when the answer arrives, which takes it to the same child run.
    /// </summary>
    public void PauseForChild(string callId)
    {
        waitingOnChildren[callId] = true;
        PausedForChild = true;
        Stop();
    }

    /// <summary>
    /// The model asked for a call that waits for a person. When it is the call that asks a person to take over the
    /// screen, the run waits with the screen held, so no bot that shares it acts there until it is handed back.
    /// </summary>
    public void NoteWaitFor(string modelName)
    {
        if (FindToolByModelName(modelName)?.Builtin?.Name is { } name && ComputerTools.HoldsScreen(name))
        {
            WaitsForAPersonAtTheScreen = true;
        }
    }

    /// <summary>
    /// Why a secret request is refused before it is shown, when the same model response mixes screen work.
    /// </summary>
    public async Task<string?> SecretOfferProblem(string modelName, string callId)
    {
        var tool = FindToolByModelName(modelName)?.Builtin;
        if (tool?.Name is not ComputerTools.AskSecretName)
        {
            return null;
        }

        var computer = calls.Where(pair => pair.Value.Step == step && pair.Value.ModelName is { } name
            && FindToolByModelName(name)?.Builtin?.Name is { } builtin
            && ComputerTools.IsComputerTool(builtin)).ToList();
        if (computer.Count > 1)
        {
            return "A secret request cannot be made with other computer calls in the same step.";
        }

        return await tenant.Transact(
            async services =>
            {
                var another = await services.GetRequiredService<ToolCallRepository>().HasOtherPendingSecret(
                    RunId,
                    ToolCallIds.For(RunId, callId),
                    CancellationToken.None);
                return another
                    ? "A secret request is already open in this run. Finish or cancel it before asking for another."
                    : null;
            },
            CancellationToken.None);
    }

    public async Task RefuseSecret(string callId, string reason)
    {
        await tenant.Transact(
            async services =>
            {
                var calls = services.GetRequiredService<ToolCallRepository>();
                if (await calls.GetToolCallForUpdate(ToolCallIds.For(RunId, callId), CancellationToken.None) is
                    { Status: ToolCallStatus.PendingApproval } row)
                {
                    row.Status = ToolCallStatus.Denied;
                    row.Result = JsonSerializer.SerializeToElement(new { typed = false, note = reason });
                    row.IsError = false;
                    row.FinishedAt = time.GetUtcNow();
                }

                await services.GetRequiredService<RunRepository>().SignalWorkers(CancellationToken.None);
            },
            CancellationToken.None);
    }

    public void CancelByUser()
    {
        CancelledByUser = true;
        Stop();
    }

    public void LoseLease()
    {
        LeaseLost = true;
        Stop();
    }

    #endregion

    #region Steps

    /// <summary>
    /// Starts a model call. The step's message id is chosen here, before the call, so the deltas, the stored message,
    /// and <c>message.completed</c> all carry the same id.
    /// </summary>
    public async Task<Guid> BeginStep(long estimatedInputTokens, bool shortened)
    {
        await AnnounceStoredMessage();

        var callsMade = step + Volatile.Read(ref toolModelCalls);
        if (limits.MaxSteps != int.MaxValue && callsMade >= limits.MaxSteps)
        {
            throw new RunLimitException(
                RunReasons.StepLimit,
                $"This work stopped after {limits.MaxSteps} model calls, the most it may make. The limit is in the bot's settings, under Limits.",
                FailureLimits.ModelCalls,
                callsMade,
                limits.MaxSteps);
        }

        if (limits.MaxTokens != int.MaxValue && TokensUsed >= limits.MaxTokens)
        {
            throw new RunLimitException(
                RunReasons.TokenLimit,
                $"This work stopped after it used {TokensUsed:N0} tokens. It may use {limits.MaxTokens:N0}. The limit is in the bot's settings, under Limits.",
                FailureLimits.Tokens,
                TokensUsed,
                limits.MaxTokens);
        }

        var unmetered = Volatile.Read(ref unmeteredModelCalls);
        if (unmetered >= limits.MaxUnmeteredModelCalls)
        {
            throw new RunLimitException(
                RunReasons.UnmeteredCallLimit,
                $"This work stopped after {unmetered} model calls that reported no token use. Set a model-call limit for the bot, or ask the operator to raise this one.",
                FailureLimits.UnmeteredModelCalls,
                unmetered,
                limits.MaxUnmeteredModelCalls);
        }

        var started = new StepChanged(step + 1, Guid.CreateVersion7(), estimatedInputTokens, shortened);
        await writer.Write(
            services => services.GetRequiredService<RunRepository>()
                .RequireNotStopping(RunId, Fence, CancellationToken.None),
            [RunEventWriter.Event(RunId, RunEventTypes.StepStarted, started)]);
        step = started.Step;
        openStep = started;
        lastStep = started;
        return started.MessageId;
    }

    /// <summary>
    /// A tool is about to call a model for this run, as the screen reader does. The call counts against the same limit
    /// as the run's own model calls, and is refused in words once the run has made as many as it may.
    /// </summary>
    public Task BeginToolModelCall()
    {
        if (limits.MaxTokens != int.MaxValue && TokensUsed >= limits.MaxTokens)
        {
            throw new BuiltinToolException($"This run has used {TokensUsed:N0} tokens, and it may use {limits.MaxTokens:N0}, so no other model is called for it.");
        }

        if (limits.MaxSteps != int.MaxValue && step + Interlocked.Increment(ref toolModelCalls) > limits.MaxSteps)
        {
            Interlocked.Decrement(ref toolModelCalls);
            throw new BuiltinToolException($"This run has made {limits.MaxSteps} model calls, the most one run may make, so no other model is called for it.");
        }

        if (Volatile.Read(ref unmeteredModelCalls) >= limits.MaxUnmeteredModelCalls)
        {
            throw new BuiltinToolException($"This run has made {limits.MaxUnmeteredModelCalls} model calls that reported no token use, so no other model is called for it.");
        }

        return Task.CompletedTask;
    }

    /// <summary>Records a model call whose usage was missing or zero, including a call made by a tool.</summary>
    public void RecordUnmeteredModelCall() => Interlocked.Increment(ref unmeteredModelCalls);

    /// <summary>
    /// The model call finished. Its message is stored a moment later, and announced when it is. The runtime stores
    /// that message itself, so the locked run is checked first: an execution whose lease is gone, or whose run was
    /// asked to stop, stores nothing.
    /// </summary>
    public async Task EndStep()
    {
        try
        {
            await tenant.Transact(
                services => services.GetRequiredService<RunRepository>()
                    .RequireNotStopping(RunId, Fence, CancellationToken.None),
                CancellationToken.None);
        }
        catch (LeaseLostException)
        {
            LoseLease();
            throw new OperationCanceledException($"Run {RunId} was taken over during a model call.");
        }

        unannounced = openStep;
        openStep = null;
    }

    // Quiet routines publish complete replies so the control response never streams into chat.
    public Task Delta(string kind, string text) =>
        !IsQuietRoutine && !IsInitiativePass && lastStep is { } current ? writer.Delta(RunId, current.MessageId, kind, text) : Task.CompletedTask;

    /// <summary>
    /// Emits <c>message.completed</c> for the last model call's message, once it is in the thread. The runtime stores
    /// it right after the call returns and before any tool runs, so this is asked before a tool is decided, before
    /// the next step, and when the run ends.
    /// </summary>
    public async Task AnnounceStoredMessage()
    {
        await announcing.WaitAsync();

        try
        {
            if (unannounced is not { } pending)
            {
                return;
            }

            var (stored, taken) = await tenant.Transact(
                async services =>
                {
                    var messages = services.GetRequiredService<MessageRepository>();
                    return (
                        await messages.FindMessage(pending.MessageId, CancellationToken.None),
                        await messages.ListDeliveredMessages(thread.Id, RunId, CancellationToken.None));
                },
                CancellationToken.None);
            unannounced = null;

            // A model call that produced nothing to store has no message; its step is closed as discarded instead.
            // Messages that steered the call were stored just before its reply, so they are announced before it.
            var closed = stored is null || IsQuietRoutine && QuietRoutine.IsSilentReply(stored)
                ? RunEventWriter.Event(RunId, RunEventTypes.StepDiscarded, pending)
                : RunEventWriter.Event(RunId, RunEventTypes.MessageCompleted, new MessageCompleted(stored.ToResponse(runPrincipalUserId: Tenant.UserId)));
            await writer.Write(null, [.. Delivered(taken), closed]);
        }
        finally
        {
            announcing.Release();
        }
    }

    /// <summary>
    /// <c>message.completed</c> again for a reply a tool changed after it was announced, as stored now: a file the bot
    /// shared is added to the reply that asked for it. A client replaces the message it holds by id.
    /// </summary>
    public async Task AnnounceChangedMessage(Message stored)
    {
        await announcing.WaitAsync();

        try
        {
            await writer.Write(null, [RunEventWriter.Event(RunId, RunEventTypes.MessageCompleted, new MessageCompleted(stored.ToResponse(runPrincipalUserId: Tenant.UserId)))]);
        }
        finally
        {
            announcing.Release();
        }
    }

    /// <summary>
    /// <c>message.delivered</c> for each message this run took that the log has not announced yet: a pending message
    /// now has its place in the conversation.
    /// </summary>
    public IReadOnlyList<NewRunEvent> Delivered(IReadOnlyList<Message> taken) =>
    [
        .. taken
            .Where(message => delivered.Add(message.Id))
            .Select(message => RunEventWriter.Event(RunId, RunEventTypes.MessageDelivered, new MessageDelivered(message.ToResponse()))),
    ];

    #endregion

    #region Grants And Taint

    /// <summary>
    /// The approval level that decided for this run's bot when the run was loaded, for the tools offered at the start.
    /// The gate reads the level again at every call and passes it to <see cref="EffectNow"/>; nothing changes this one.
    /// </summary>
    public ApprovalLevel LoadedApprovalLevel { get; } = approvalLevel;

    public bool RequiresCallApproval { get; private set; } = run.RequiresCallApproval;

    /// <summary>
    /// What the bot may do with the tool right now: the grant, except that "allow" on a built-in tool that always asks
    /// behaves as "ask", so it never runs on allow alone. A grant of "ask" then answers to <paramref name="level"/>, the
    /// bot's approval level as the caller read it for this call (<see cref="ApprovalLevels.NeedsPerson"/>): where the
    /// level needs no person the call runs as on "allow". A tool
    /// that always asks is never loosened, and neither is a tool whose definition waits for review
    /// (<paramref name="reviewed"/> false). What the run read changes nothing here, with one exception: a planning pass
    /// also answers to its person's level (<see cref="InitiativeGate"/>), which depends on what it has read.
    /// </summary>
    public GrantEffect EffectNow(RunTool tool, GrantEffect granted, ApprovalLevel level, bool reviewed = true)
    {
        var effect = granted is GrantEffect.Allow && tool.Builtin is { AlwaysAsks: true } ? GrantEffect.Ask : granted;

        if (effect is GrantEffect.Ask
            && reviewed
            && tool.Builtin is not { AlwaysAsks: true }
            && !ApprovalLevels.NeedsPerson(level, tool.Risk))
        {
            effect = GrantEffect.Allow;
        }

        if (RequiresCallApproval && effect is GrantEffect.Allow && !tool.IsKnownToOnlyRead)
        {
            effect = GrantEffect.Ask;
        }

        return passGate?.EffectFor(tool, effect, Tainted) ?? effect;
    }

    /// <summary>
    /// True when a call of the tool in a planning pass may ask a person later in the run, although it does not now: after
    /// the pass has read untrusted text, a call that would act asks first. Such a tool is held for approval at each call,
    /// and <see cref="RunGovernor.ClearsWithoutAPerson"/> then lets it go on at once while the run has read nothing untrusted.
    /// </summary>
    public bool MayAskLater(RunTool tool) => passGate?.MayAskLater(tool) ?? false;

    public void MarkCallInputs()
    {
        RequiresCallApproval = true;
        Tainted = true;
    }


    /// <summary>
    /// Records that the run read untrusted text, on the row as well, so a later execution of the run still shows it.
    /// The first source is kept for plan entries, which name the tool whose text tainted the run.
    /// </summary>
    public async Task Taint(string? source = null)
    {
        TaintSource ??= source;
        if (Tainted)
        {
            return;
        }

        Tainted = true;
        await tenant.Transact(
            async services =>
            {
                if (await services.GetRequiredService<RunRepository>().GetRunForUpdate(RunId, CancellationToken.None) is { } row)
                {
                    row.Tainted = true;
                }
            },
            CancellationToken.None);
    }

    #endregion

    #region Tools

    public RunTool? FindTool(Guid toolId) => tools.FirstOrDefault(tool => tool.Tool.Id == toolId);

    public RunTool? FindToolByModelName(string name) =>
        tools.FirstOrDefault(tool => string.Equals(tool.ModelName, name, StringComparison.Ordinal));

    public bool OffersBuiltin(string name) =>
        FindToolByModelName(BuiltinTool.ModelName(name))?.Builtin?.Name == name;

    public void MarkRefused(string callId) => Call(callId).Refused = true;

    /// <summary>A read-only call a restart cut off, which the runtime is about to run again.</summary>
    public void ExpectRerun(Guid toolCallId) => reruns[toolCallId] = true;

    public bool IsRerun(string callId) => reruns.ContainsKey(ToolCallIds.For(RunId, callId));

    /// <summary>A cut-off call that is to be asked again and has not started again in this execution yet.</summary>
    public bool AwaitsRerun(string callId) => IsRerun(callId) && Call(callId).StartedAt is null;

    /// <summary>A call the log already holds <c>tool.requested</c> for, from an earlier execution.</summary>
    /// <summary>Counts a call the model has written, before anything else is known about it.</summary>
    public void NoteCall(string callId) => Call(callId);

    public void MarkRequested(Guid toolCallId) => requestedBefore[toolCallId] = true;

    /// <summary>A call whose end is in the log already: an earlier execution wrote it, or this one just did.</summary>
    public void MarkSettled(Guid toolCallId) => settled[toolCallId] = true;

    /// <summary>Emits <c>tool.requested</c> once for a call the model asked for, with its arguments redacted.</summary>
    public async Task RequestTool(string callId, string modelName, JsonElement arguments, string? via = null)
    {
        var call = Call(callId);
        call.ModelName = modelName;
        call.Step = step;

        if (!call.TryMarkRequested() || requestedBefore.ContainsKey(ToolCallIds.For(RunId, callId)))
        {
            return;
        }

        var tool = FindToolByModelName(modelName);
        await writer.Append(
            RunId,
            RunEventTypes.ToolRequested,
            new ToolRequested(
                ToolCallIds.For(RunId, callId),
                tool?.Tool.Name ?? modelName,
                tool?.Tool.Title ?? tool?.Tool.Name ?? modelName,
                redactor.Redact(arguments).GetRawText(),
                Effect(tool, modelName).ToString().ToLowerInvariant(),
                via));
    }

    public async Task StartTool(string callId)
    {
        Call(callId).StartedAt = time.GetTimestamp();
        await writer.Append(RunId, RunEventTypes.ToolStarted, new ToolStarted(ToolCallIds.For(RunId, callId)));
    }

    /// <summary>
    /// Streams a piece of a running tool's output into the log as <c>tool.output</c>, redacted. A call streams at most
    /// <see cref="RunOptions.MaxToolOutputCharacters"/>; past that the log says once that the rest is left out.
    /// </summary>
    public async Task ToolOutput(string callId, ToolOutputChunk chunk)
    {
        var call = Call(callId);
        var text = call.TakeOutput(redactor.Redact(chunk.Text), options.MaxToolOutputCharacters);

        if (text.Length > 0)
        {
            await writer.Output(RunId, ToolCallIds.For(RunId, callId), chunk.Stream, text);
        }
    }

    /// <summary>Emits <c>tool.completed</c> once for a call, whichever of the engine or the runtime reports it first.</summary>
    public async Task CompleteTool(string callId, ToolOutcome outcome, string? outcomeName = null)
    {
        var call = Call(callId);

        if (!call.TryMarkCompleted() || settled.ContainsKey(ToolCallIds.For(RunId, callId)))
        {
            return;
        }

        var name = outcomeName ?? (call.Refused ? "refused" : outcome.IsError ? "failed" : "completed");
        var duration = call.StartedAt is { } started ? (long)time.GetElapsedTime(started).TotalMilliseconds : 0;
        await writer.Append(
            RunId,
            RunEventTypes.ToolCompleted,
            new ToolCompleted(ToolCallIds.For(RunId, callId), name, outcome.IsError, Preview(outcome.Result, call.ModelName), duration));
    }

    /// <summary>
    /// The start of a tool's result for the live conversation. A card is sent whole: it is already validated and
    /// bounded, and a client cannot draw a card from half of its JSON.
    /// </summary>
    public string Preview(JsonElement result, string? modelName = null)
    {
        var text = redactor.Redact(result.ValueKind is JsonValueKind.String ? result.GetString() ?? string.Empty : result.GetRawText());
        var card = string.Equals(modelName, BuiltinTool.ModelName(ConversationCards.ShowName), StringComparison.Ordinal);
        return card || text.Length <= PreviewLength ? text : text[..PreviewLength];
    }

    #endregion

    #region Usage

    public void AddUsage(long inputTokens, long outputTokens, decimal cost, long cachedTokens = 0) =>
        usage = usage with
        {
            InputTokens = usage.InputTokens + Math.Max(0, inputTokens),
            OutputTokens = usage.OutputTokens + Math.Max(0, outputTokens),
            CachedTokens = usage.CachedTokens + cachedTokens,
            Cost = usage.Cost + cost,
        };

    public int CurrentStep => step;

    /// <summary>Counts one rule check by a decision model. It is stored with the run's usage when the check is recorded.</summary>
    public void CountJudgedCheck() => usage = usage with { JudgedChecks = usage.JudgedChecks + 1 };

    /// <summary>
    /// Records one model call against the run: the run's own, one a tool made for it, such as reading the screen, or
    /// a rule check. The record names the model that answered, so a call by another model is told apart from the
    /// bot's own. It is not a step.
    /// </summary>
    public async Task RecordModelUsage(ToolModelUsage reported)
    {
        var used = RunGovernor.NonNegative(reported);
        var cost = RunGovernor.Cost(used);
        var recorded = new UsageRecorded(
            CurrentStep, used.InputTokens, used.OutputTokens, used.CachedInputTokens, cost, used.Pricing.Currency);
        await writer.Write(
            async services =>
            {
                var runs = services.GetRequiredService<RunRepository>();
                if (reported.CachedInputTokens > used.InputTokens && Interlocked.Exchange(ref warnedAboutCache, 1) == 0)
                {
                    services.GetRequiredService<ILogger<RunSession>>().LogWarning(
                        "Cached input exceeded total input on connection {ConnectionId} in run {RunId}",
                        used.ModelConnectionId, RunId);
                }

                AddUsage(used.InputTokens, used.OutputTokens, cost ?? 0, used.CachedInputTokens);
                runs.Add(new UsageRecord
                {
                    RunId = RunId,
                    RootRunId = RootRunId,
                    BotId = BotId,
                    ModelConnectionId = used.ModelConnectionId,
                    Model = used.Model,
                    InputTokens = used.InputTokens,
                    OutputTokens = used.OutputTokens,
                    CachedTokens = used.CachedInputTokens,
                    Cost = cost,
                    Currency = used.Pricing.Currency,
                });

                if (await runs.GetRunForUpdate(RunId, CancellationToken.None) is { } stored)
                {
                    stored.Usage = usage;
                }
            },
            [RunEventWriter.Event(RunId, RunEventTypes.UsageRecorded, recorded)]);
    }

    /// <summary>The tokens every model call of this run has read and written so far, earlier executions included.</summary>
    public long TokensUsed => usage.InputTokens + usage.OutputTokens;

    /// <summary>What this run may use before it is stopped: the space's limits, lowered by its bot's own.</summary>
    public RunCeilings Limits => limits;

    #endregion

    #region Finishing

    /// <summary>
    /// The events that close whatever is still open when the run stops: a step whose model call never finished is
    /// discarded, and a tool that started and never returned is reported as cancelled. After them the log says what
    /// the database says, so a client that replays it shows what a reload would.
    /// </summary>
    public IReadOnlyList<NewRunEvent> CloseOpenWork()
    {
        List<NewRunEvent> closing = [];

        if (openStep is { } cut)
        {
            closing.Add(RunEventWriter.Event(RunId, RunEventTypes.StepDiscarded, cut));
            openStep = null;
        }

        foreach (var (callId, call) in calls)
        {
            // A delegation whose child waits for a person is not over: it is asked again when the answer arrives.
            if (waitingOnChildren.ContainsKey(callId))
            {
                continue;
            }

            if (call.StartedAt is not null && call.TryMarkCompleted())
            {
                closing.Add(RunEventWriter.Event(
                    RunId,
                    RunEventTypes.ToolCompleted,
                    new ToolCompleted(ToolCallIds.For(RunId, callId), "cancelled", true, string.Empty, 0)));
            }
        }

        return closing;
    }

    #endregion

    #region Private Methods

    // A lookup tool is in no catalog and needs no grant: it always runs, and what it passes on meets the gate itself.
    private GrantEffect Effect(RunTool? tool, string modelName) => tool is not null
        ? EffectNow(tool, tool.Effect, LoadedApprovalLevel)
        : LookupTools.Is(modelName) ? GrantEffect.Allow : GrantEffect.Deny;

    private ToolCallState Call(string callId) => calls.GetOrAdd(callId, _ => new ToolCallState());

    // The source is never disposed: a cancel can arrive from a request just as the run finishes, and cancelling a
    // source with no timer is always safe.
    private void Stop() => stop.Cancel();

    #endregion

    #region Nested Types

    private sealed class ToolCallState
    {
        #region Private Fields

        private int requested;

        private int completed;

        private int outputLeft = -1;

        private readonly Lock outputLock = new();

        #endregion

        #region Properties

        public bool Refused { get; set; }

        public string? ModelName { get; set; }

        public int Step { get; set; }

        public long? StartedAt { get; set; }

        #endregion

        #region Public Methods

        /// <summary>True the first time only, so the event is written once however many callers race.</summary>
        public bool TryMarkRequested() => Interlocked.Exchange(ref requested, 1) == 0;

        public bool TryMarkCompleted() => Interlocked.Exchange(ref completed, 1) == 0;

        /// <summary>The part of <paramref name="text"/> the call may still stream, with a note in place of what is cut.</summary>
        public string TakeOutput(string text, int limit)
        {
            lock (outputLock)
            {
                if (outputLeft < 0)
                {
                    outputLeft = limit;
                }

                if (outputLeft == 0)
                {
                    return string.Empty;
                }

                if (text.Length < outputLeft)
                {
                    outputLeft -= text.Length;
                    return text;
                }

                var kept = text[..outputLeft];
                outputLeft = 0;
                return $"{kept}\n[The rest of the output is not shown here: a call shows at most {limit} characters.]\n";
            }
        }

        #endregion
    }

    #endregion
}
