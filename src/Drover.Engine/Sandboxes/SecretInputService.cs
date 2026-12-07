namespace Drover.Engine.Sandboxes;

/// <summary>
/// A run's principal supplies one masked value for a sandbox call. The value exists only in the request and the
/// sandbox command's standard input; no other system receives it.
/// </summary>
public sealed class SecretInputService(
    SandboxControlService controls,
    SecretInputLocks submissions,
    RunScopes scopes,
    TimeProvider time,
    RunSignal signal,
    RunEventHub hub,
    UserSignalHub signals,
    ILogger<SecretInputService> logger)
{
    #region Private Fields

    private const string NotWaiting = "This secret request is no longer waiting, so nothing was typed.";

    private const string NotConfirmedTyped = "The value was not confirmed typed.";

    #endregion

    #region Properties

    /// <summary>
    /// Runs after the value is typed and before the call is finalized. A test uses it to leave the claim open, as a
    /// crash would. Not used outside tests.
    /// </summary>
    internal Func<CancellationToken, Task>? BeforeFinish { get; set; }

    #endregion

    #region Public Methods

    public async Task<SandboxControlResult<SecretInputCard>> Card(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid toolCallId,
        CancellationToken cancellationToken)
    {
        var found = await Find(spaceId, userId, botId, toolCallId, ToolCallStatus.PendingApproval, cancellationToken);
        if (found.Refusal is { } refusal)
        {
            return new(default, refusal, found.Problem);
        }

        var call = found.Call!;
        var arguments = found.Arguments!;
        if (call.SandboxId is not { } sandboxId
            || call.SecretWindowId is null
            || call.SecretWindowTitle is null)
        {
            return Invalid<SecretInputCard>("The server could not identify this secret request's screen.");
        }

        try
        {
            var shotResult = await controls.ControlSecret(
                spaceId,
                userId,
                botId,
                (broker, caller) => broker.SecretScreenshot(caller, sandboxId, cancellationToken),
                cancellationToken);
            if (shotResult.Refusal is not SandboxControlRefusal.None)
            {
                return new(default, shotResult.Refusal, shotResult.Problem);
            }

            var shot = shotResult.Value!;
            return new(new SecretInputCard(
                call.Id,
                arguments.Label,
                call.SecretWindowTitle,
                call.SecretOrigin,
                arguments.X,
                arguments.Y,
                arguments.Submit,
                shot.Width,
                shot.Height,
                shot.Png));
        }
        catch (BuiltinToolException refused)
        {
            return Refused<SecretInputCard>(refused.Message);
        }
    }

    public async Task<SandboxControlResult<bool>> Submit(
        Guid spaceId,
        Guid userId,
        Guid botId,
        SecretInputRequest request,
        CancellationToken cancellationToken)
    {
        try
        {
            _ = DesktopCommands.TypePassword(request.Value);
            DesktopCommands.CheckPoint(request.X, request.Y);
        }
        catch (BuiltinToolException refused)
        {
            return Invalid<bool>($"The field value is invalid. {refused.Message}");
        }

        var found = await Find(
            spaceId, userId, botId, request.ToolCallId, ToolCallStatus.PendingApproval, cancellationToken);
        if (found.Refusal is { } refusedClaim)
        {
            return new(default, refusedClaim, found.Problem);
        }

        await using var holding = await submissions.TryHold(found.Run!.Id, cancellationToken);
        if (holding is null)
        {
            return Refused<bool>(NotWaiting);
        }

        var claimed = await Claim(spaceId, userId, botId, request.ToolCallId, found, cancellationToken);
        if (claimed.Refusal is { } refusal)
        {
            return new(default, refusal, claimed.Problem);
        }

        var call = claimed.Call!;
        var arguments = claimed.Arguments!;
        string? note = null;

        try
        {
            var result = await controls.ControlSecret(
                spaceId,
                userId,
                botId,
                (broker, caller) => broker.TypeSecret(
                    caller,
                    call.SandboxId!.Value,
                    call.SecretWindowId!,
                    arguments with { X = request.X, Y = request.Y },
                    request.Value,
                    () => StillClaimed(spaceId, userId, botId, call, cancellationToken),
                    cancellationToken),
                cancellationToken);
            note = result.Refusal is not SandboxControlRefusal.None ? result.Problem : result.Value;
        }
        catch (BuiltinToolException refused)
        {
            logger.LogInformation(
                refused,
                "Secret input for tool call {ToolCallId} was refused before it could be confirmed",
                call.Id);
            note = refused.Message;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            logger.LogInformation(
                "The secret input request for tool call {ToolCallId} was cancelled; its outcome is unknown",
                call.Id);
            note = NotConfirmedTyped;
        }

        if (BeforeFinish is { } beforeFinish)
        {
            await beforeFinish(cancellationToken);
        }

        using var finalizing = new CancellationTokenSource(TimeSpan.FromSeconds(30), time);
        try
        {
            await Finish(
                spaceId,
                userId,
                claimed.Run!,
                call,
                note is null,
                note,
                finalizing.Token);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            logger.LogError(exception, "Secret input for tool call {ToolCallId} could not be finalized", call.Id);
            await ExpireQuietly(spaceId, userId, claimed.Run!, call);
            throw;
        }

        return new(true);
    }

    #endregion

    #region Claiming And Finishing

    private Task<Found> Claim(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid toolCallId,
        Found found,
        CancellationToken cancellationToken) =>
        scopes.For(spaceId, userId).Transact(
            async services =>
            {
                var runs = services.GetRequiredService<RunRepository>();
                var calls = services.GetRequiredService<ToolCallRepository>();
                var root = await runs.GetRunForUpdate(found.Run!.RootRunId, cancellationToken);
                var call = await calls.GetToolCallForUpdate(toolCallId, cancellationToken);
                var run = call is null
                    ? null
                    : call.RunId == root?.Id
                        ? root
                        : await runs.GetRunForUpdate(call.RunId, cancellationToken);
                if (call is not
                    {
                        Status: ToolCallStatus.PendingApproval,
                        SandboxId: not null,
                        SecretWindowId: not null,
                        SecretWindowTitle: not null,
                    }
                    || run is not
                    {
                        Status: RunStatus.Waiting,
                        StatusReason: RunReasons.AwaitingTakeover,
                        CancelRequestedAt: null,
                    }
                    || root is not { Status: RunStatus.Waiting, CancelRequestedAt: null }
                    || !ComputerTools.IsAskSecret(call.ToolName)
                    || run.BotId != botId
                    || run.SpaceId != spaceId
                    || run.PrincipalUserId != userId)
                {
                    return Found.Refused(NotWaiting);
                }

                call.Status = ToolCallStatus.Claimed;
                call.DecidedByUserId = userId;
                call.DecidedAt = time.GetUtcNow();
                return new Found(call, run, found.Thread, found.Arguments);
            },
            cancellationToken);

    private async Task<string?> StillClaimed(
        Guid spaceId,
        Guid userId,
        Guid botId,
        ToolCall initial,
        CancellationToken cancellationToken)
    {
        var found = await Find(spaceId, userId, botId, initial.Id, ToolCallStatus.Claimed, cancellationToken);
        return found.Refusal is not null ? NotWaiting : null;
    }

    /// <summary>
    /// Closes a claim whose final write failed, so the run does not wait for a value that was already typed. The value
    /// is never retyped, and a failure here is left for recovery to answer.
    /// </summary>
    private async Task ExpireQuietly(Guid spaceId, Guid userId, Run run, ToolCall initial)
    {
        using var closing = new CancellationTokenSource(TimeSpan.FromSeconds(30), time);
        try
        {
            await scopes.For(spaceId, userId).Transact(
                async services =>
                {
                    var runs = services.GetRequiredService<RunRepository>();
                    var root = await runs.GetRunForUpdate(run.RootRunId, closing.Token);
                    var call = await services.GetRequiredService<ToolCallRepository>()
                        .GetToolCallForUpdate(initial.Id, closing.Token);

                    if (root is null || call is not { Status: ToolCallStatus.Claimed })
                    {
                        return;
                    }

                    var asking = call.RunId == root.Id
                        ? root
                        : await runs.GetRunForUpdate(call.RunId, closing.Token);
                    if (asking is null)
                    {
                        return;
                    }

                    ToolDecisions.Expire(call, NotConfirmedTyped, time.GetUtcNow());
                    await ReleaseScreen(root, asking, call, services, closing.Token);
                },
                closing.Token);
        }
        catch (Exception exception)
        {
            logger.LogWarning(
                exception,
                "A claimed secret input for tool call {ToolCallId} could not be closed",
                initial.Id);
        }
    }

    private async Task Finish(
        Guid spaceId,
        Guid userId,
        Run initialRun,
        ToolCall initial,
        bool typed,
        string? note,
        CancellationToken cancellationToken)
    {
        var finished = await scopes.For(spaceId, userId).Transact(
            async services =>
            {
                var runs = services.GetRequiredService<RunRepository>();
                var calls = services.GetRequiredService<ToolCallRepository>();
                var root = await runs.GetRunForUpdate(initialRun.RootRunId, cancellationToken)
                    ?? throw new InvalidOperationException(
                        "The root run disappeared while a claimed secret was being typed.");
                var call = await calls.GetToolCallForUpdate(initial.Id, cancellationToken);
                var run = call is null
                    ? null
                    : call.RunId == root.Id
                        ? root
                        : await runs.GetRunForUpdate(call.RunId, cancellationToken);
                run ??= await runs.GetRunForUpdate(initial.RunId, cancellationToken)
                    ?? throw new InvalidOperationException(
                        "The run disappeared while a claimed secret was being typed.");

                if (call is not { Status: ToolCallStatus.Claimed })
                {
                    throw new InvalidOperationException("The claimed secret call changed before it could be finished.");
                }

                call.Status = ToolCallStatus.Completed;
                call.Result = typed
                    ? JsonSerializer.SerializeToElement(new { typed = true })
                    : JsonSerializer.SerializeToElement(new { typed = false, note });
                call.IsError = false;
                call.FinishedAt = time.GetUtcNow();
                await ReleaseScreen(root, run, call, services, cancellationToken);

                var thread = await services.GetRequiredService<ThreadRepository>()
                    .FindThread(call.ThreadId, cancellationToken)
                    ?? throw new InvalidOperationException("The secret call's conversation disappeared.");
                var done = new ToolCompleted(initial.Id, "completed", false, call.Result.Value.GetRawText(), 0);
                var appended = await services.GetRequiredService<RunEventRepository>().Append(
                    root.Id,
                    thread,
                    [
                        RunEventWriter.Event(run.Id, RunEventTypes.ToolApproved, new ToolDecided(call.Id, userId)),
                        RunEventWriter.Event(run.Id, RunEventTypes.ToolCompleted, done),
                    ],
                    cancellationToken);
                services.GetRequiredService<AuditLog>().Record(
                    userId,
                    "sandbox.secret_input",
                    AuditTargets.Bot,
                    run.BotId,
                    null,
                    null,
                    new JsonObject { ["tool_call_id"] = call.Id, ["outcome"] = typed ? "typed" : "refused" });
                await runs.SignalWorkers(cancellationToken);
                return new Finished(root, appended);
            },
            cancellationToken);

        hub.Publish(finished.Root.Id, finished.Events);
        signal.Wake();
        signals.Publish(
            finished.Root.SpaceId,
            finished.Root.PrincipalUserId,
            new UserSignal(UserSignalKinds.ThreadChanged, finished.Root.ThreadId, finished.Root.Id));
        logger.LogInformation(
            "Secret input for tool call {ToolCallId} of run {RunId} ended with outcome {Outcome}",
            initial.Id,
            initial.RunId,
            typed ? "typed" : "refused");
    }

    #endregion

    #region Reading

    private async Task<Found> Find(
        Guid spaceId,
        Guid userId,
        Guid botId,
        Guid toolCallId,
        ToolCallStatus expected,
        CancellationToken cancellationToken) =>
        await scopes.For(spaceId, userId).Transact(
            async services =>
            {
                var call = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCall(toolCallId, cancellationToken);
                if (call is null || call.Status != expected || !ComputerTools.IsAskSecret(call.ToolName))
                {
                    return Found.Refused(NotWaiting);
                }

                var run = await services.GetRequiredService<RunRepository>().FindRun(call.RunId, cancellationToken);
                var root = run is null
                    ? null
                    : await services.GetRequiredService<RunRepository>().FindRun(run.RootRunId, cancellationToken);
                var thread = await services.GetRequiredService<ThreadRepository>()
                    .FindThread(call.ThreadId, cancellationToken);
                var role = await services.GetRequiredService<AccountRepository>()
                    .FindRole(spaceId, userId, cancellationToken);
                if (role is null
                    || run is null
                    || root is not { Status: RunStatus.Waiting, CancelRequestedAt: null }
                    || run.StatusReason != RunReasons.AwaitingTakeover
                    || run.SpaceId != spaceId
                    || run.BotId != botId
                    || run.PrincipalUserId != userId
                    || thread is null)
                {
                    return Found.NotFound();
                }

                try
                {
                    return new Found(call, run, thread, ComputerTools.ReadSecret(call.Arguments));
                }
                catch (BuiltinToolException refused)
                {
                    logger.LogInformation(
                        refused,
                        "Secret request {ToolCallId} has an invalid target",
                        toolCallId);
                    return Found.Invalid("The secret request has an invalid target.");
                }
            },
            cancellationToken);

    private async Task ReleaseScreen(
        Run root,
        Run run,
        ToolCall answered,
        IServiceProvider services,
        CancellationToken cancellationToken)
    {
        var asking = run.Id == root.Id
            ? root
            : await services.GetRequiredService<RunRepository>().GetRunForUpdate(run.Id, cancellationToken);
        if (asking is not { StatusReason: RunReasons.AwaitingTakeover })
        {
            return;
        }

        var stillAsks = (await services.GetRequiredService<ToolCallRepository>()
            .ListPendingApprovals(answered.ThreadId, cancellationToken))
            .Any(other =>
                other.Id != answered.Id
                && other.RunId == run.Id
                && ComputerTools.HoldsScreen(other.ToolName));
        if (!stillAsks)
        {
            asking.StatusReason = RunReasons.AwaitingApproval;
        }
    }

    #endregion

    #region Refusals

    private static SandboxControlResult<T> Invalid<T>(string problem) =>
        new(default, SandboxControlRefusal.Invalid, problem);

    private static SandboxControlResult<T> Refused<T>(string problem) =>
        new(default, SandboxControlRefusal.Refused, problem);

    #endregion

    #region Nested Types

    private sealed record Found(
        ToolCall? Call = null,
        Run? Run = null,
        ChatThread? Thread = null,
        ComputerTools.SecretInputArguments? Arguments = null,
        SandboxControlRefusal? Refusal = null,
        string? Problem = null)
    {
        public static Found Refused(string problem) => new(Refusal: SandboxControlRefusal.Refused, Problem: problem);

        public static Found NotFound() => new(Refusal: SandboxControlRefusal.NotFound, Problem: null);

        public static Found Invalid(string problem) => new(Refusal: SandboxControlRefusal.Invalid, Problem: problem);
    }

    private sealed record Finished(Run Root, IReadOnlyList<RunEvent> Events);

    #endregion
}
