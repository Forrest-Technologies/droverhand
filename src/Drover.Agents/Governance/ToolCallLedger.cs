namespace Drover.Agents.Governance;

/// <summary>
/// Every decision about a <c>tool_calls</c> row in one place. The row is the record of what really happened to a
/// call, so when the row and anything else disagree (a framework-made result, a stale session) the row wins, and a
/// call the row says already started is never started again.
/// </summary>
public sealed class ToolCallLedger(RunContext run)
{
    #region Private Fields

    private const string InterruptedText = "interrupted, outcome unknown";

    #endregion

    #region Properties

    public static ToolOutcome Interrupted { get; } = new(MessageParts.ToJson(InterruptedText), true);

    #endregion

    #region Public Methods

    public static ToolOutcome Error(string message) => new(MessageParts.ToJson(new { error = message }), true);

    /// <summary>
    /// Claims a call before its tool runs. Null means run it. Otherwise the call was settled before, by this run in
    /// an earlier process: a finished call returns its stored outcome, and a call that was running when its process
    /// died is marked interrupted. Either way the tool does not run again.
    /// </summary>
    public Task<ToolOutcome?> Claim(ToolCallRequest request, ToolDefinition tool, CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                var calls = services.GetRequiredService<ToolCallRepository>();
                var id = ToolCallIds.For(request.RunId, request.CallId);
                var row = await calls.GetToolCall(id, cancellationToken);

                if (row is null)
                {
                    row = run.NewToolCallRow(id, tool.ToolId, request.ToolName, request.Arguments);
                    calls.AddToolCall(row);
                }

                return Settle(row, tool) ?? Start(row);
            },
            cancellationToken);

    /// <summary>
    /// True when the call's row records a person's approval: someone decided it, and not with a no. A row that moved
    /// on after the approval (it started, or finished) still counts, so a call a restart cut off reaches
    /// <see cref="Claim"/>, which then refuses to run it twice unless its tool may run again.
    /// </summary>
    public Task<bool> WasApprovedByAPerson(string callId, CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                var row = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCall(ToolCallIds.For(run.Execution.RunId, callId), cancellationToken);
                return row is
                {
                    DecidedByUserId: not null,
                    Status: not (ToolCallStatus.PendingApproval or ToolCallStatus.Denied),
                };
            },
            cancellationToken);

    /// <summary>The arguments stored with a person's approval, never the arguments a later call presents.</summary>
    public Task<JsonElement?> ArgumentsApprovedByAPerson(string callId, CancellationToken cancellationToken) =>
        run.Database.Transact<JsonElement?>(
            async services =>
            {
                var row = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCall(ToolCallIds.For(run.Execution.RunId, callId), cancellationToken);
                return row is
                {
                    DecidedByUserId: not null,
                    Status: not (ToolCallStatus.PendingApproval or ToolCallStatus.Denied),
                }
                    ? row.Arguments
                    : null;
            },
            cancellationToken);

    public Task Finish(
        ToolCallRequest request,
        Guid toolId,
        ToolCallStatus status,
        ToolOutcome outcome,
        CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                var calls = services.GetRequiredService<ToolCallRepository>();
                var id = ToolCallIds.For(request.RunId, request.CallId);
                var row = await calls.GetToolCall(id, cancellationToken);

                if (row is null)
                {
                    row = run.NewToolCallRow(id, toolId, request.ToolName, request.Arguments);
                    calls.AddToolCall(row);
                }

                Complete(row, status, outcome);
            },
            cancellationToken);

    /// <summary>
    /// Records a call the framework holds for approval, with the request's id and the model's call id, so the answer
    /// can be handed over again after a restart. Whether a person is asked is decided after this, by the governor.
    /// </summary>
    public Task RecordPendingApproval(string requestId, FunctionCallContent call, ToolDefinition tool, CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                var calls = services.GetRequiredService<ToolCallRepository>();
                var id = ToolCallIds.For(run.Execution.RunId, call.CallId);
                var arguments = run.Governor.Redact(MessageParts.ToJson(call.Arguments));

                if (await calls.GetToolCall(id, cancellationToken) is { } existing)
                {
                    RebindPendingApproval(existing, requestId, arguments);
                    return;
                }

                var row = run.NewToolCallRow(id, tool.ToolId, call.Name, arguments);
                row.Status = ToolCallStatus.PendingApproval;
                row.ApprovalRequestId = requestId;
                row.ModelCallId = call.CallId;
                calls.AddToolCall(row);
            },
            cancellationToken);

    /// <summary>
    /// Ends a call the tool itself refused before a person was asked, with the refusal as its result, so the model is
    /// told why and no card is shown. The framework answers the held request no in the same execution.
    /// </summary>
    public Task RefuseHeld(string callId, string reason, CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                var row = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCall(ToolCallIds.For(run.Execution.RunId, callId), cancellationToken);

                if (row is { Status: ToolCallStatus.PendingApproval })
                {
                    Complete(row, ToolCallStatus.Failed, Error(reason));
                }
            },
            cancellationToken);

    /// <summary>
    /// Records that a rule check let a held call go on with no person, and when. It holds for this call id and the
    /// arguments the row was written with, and nothing else: a call some person decided, one that started, or the
    /// same id with other arguments is refused. It never counts as a person's approval (see
    /// <see cref="WasApprovedByAPerson"/>), so it cannot turn a grant of ask, or a tool that always asks, into a run.
    /// </summary>
    public Task<bool> Clear(string callId, JsonElement arguments, CancellationToken cancellationToken) =>
        run.Database.Transact(
            async services =>
            {
                // The row is locked until this transaction ends. A clear therefore waits for a lock held across a
                // restart, and it reads an argument change that committed under that lock.
                var row = await services.GetRequiredService<ToolCallRepository>()
                    .GetToolCallForUpdate(ToolCallIds.For(run.Execution.RunId, callId), cancellationToken);

                if (row is not { DecidedByUserId: null, DecidedByWindowId: null, StartedAt: null, Status: ToolCallStatus.PendingApproval or ToolCallStatus.Approved }
                    || !JsonElement.DeepEquals(row.Arguments, run.Governor.Redact(arguments)))
                {
                    return false;
                }

                row.Status = ToolCallStatus.Approved;
                row.ClearedAt ??= DateTimeOffset.UtcNow;
                return true;
            },
            cancellationToken);

    /// <summary>
    /// The messages with every tool result replaced by its row's, where the row has one. A result the framework made
    /// for a call still waiting for approval is a refusal, so the row records it as denied.
    /// </summary>
    public async Task<IReadOnlyList<ChatMessage>> PreferRows(
        IReadOnlyList<ChatMessage> messages,
        ToolCallRepository calls,
        CancellationToken cancellationToken)
    {
        List<ChatMessage> reconciled = [];

        foreach (var message in messages)
        {
            List<AIContent> contents = [];

            foreach (var content in message.Contents)
            {
                contents.Add(content is FunctionResultContent result ? await PreferRow(result, calls, cancellationToken) : content);
            }

            var copy = message.Clone();
            copy.Contents = contents;
            reconciled.Add(copy);
        }

        return reconciled;
    }

    /// <summary>The outcome a call's row settled on, for a call history has no result for. Null while it waits for a human.</summary>
    public static ToolOutcome? SettledOutcome(ToolCall? row)
    {
        if (row?.Status is ToolCallStatus.PendingApproval or ToolCallStatus.Claimed or ToolCallStatus.Approved)
        {
            return null;
        }

        if (row is null || row.Status is ToolCallStatus.Running)
        {
            if (row is not null)
            {
                Complete(row, ToolCallStatus.Interrupted, Interrupted);
            }

            return Interrupted;
        }

        return row.Result is { } stored ? new ToolOutcome(stored, row.IsError) : Interrupted;
    }

    /// <summary>Denies every approval the thread is still waiting for, with the reason as the result.</summary>
    public static async Task ExpirePendingApprovals(
        ToolCallRepository calls,
        Guid threadId,
        string reason,
        CancellationToken cancellationToken)
    {
        foreach (var row in await calls.ListUnfinishedHumanCalls(threadId, cancellationToken))
        {
            if (row.Status is ToolCallStatus.Claimed)
            {
                Complete(
                    row,
                    ToolCallStatus.Denied,
                    new ToolOutcome(
                        MessageParts.ToJson(new { typed = false, note = "The value was not confirmed typed." }),
                        false));
            }
            else
            {
                Complete(row, ToolCallStatus.Denied, Error(reason));
            }
        }
    }

    #endregion

    #region Private Methods

    /// <summary>
    /// A call id the model reused for a new request is the same row, and it must point at the request a person is shown
    /// now, or their answer would name a request the framework no longer holds. A settled call stays settled, and one
    /// call's pending request is never replaced by another's.
    /// </summary>
    private static void RebindPendingApproval(ToolCall row, string requestId, JsonElement arguments)
    {
        if (row.Status is not ToolCallStatus.PendingApproval
            || (row.ApprovalRequestId is not null && row.ApprovalRequestId != requestId))
        {
            return;
        }

        row.Arguments = arguments;
        row.ApprovalRequestId = requestId;
    }

    private async Task<AIContent> PreferRow(FunctionResultContent result, ToolCallRepository calls, CancellationToken cancellationToken)
    {
        var row = await calls.GetToolCall(ToolCallIds.For(run.Execution.RunId, result.CallId), cancellationToken);

        if (row is null)
        {
            return result;
        }

        if (row.Status is ToolCallStatus.PendingApproval or ToolCallStatus.Claimed or ToolCallStatus.Approved)
        {
            Complete(row, ToolCallStatus.Denied, new ToolOutcome(MessageParts.ToJson(result.Result), true));
            return MessageParts.ToolResult(result.CallId, MessageParts.ToJson(result.Result), true);
        }

        var outcome = SettledOutcome(row)!;
        return MessageParts.ToolResult(result.CallId, outcome.Result, outcome.IsError);
    }

    // A call that started and never finished runs again only when its tool may: it only reads, or it is a delegation,
    // which resolves to the child run it began. That holds for a call a person approved too, which comes back here when
    // its approval is handed over again after a restart.
    private ToolOutcome? Settle(ToolCall row, ToolDefinition tool) => row.Status switch
    {
        ToolCallStatus.PendingApproval or ToolCallStatus.Claimed or ToolCallStatus.Approved => null,
        _ when row.StartedAt is null && row.Status is ToolCallStatus.Running => null,
        ToolCallStatus.Running when tool.MayRunAgainAfterInterruption && row.RunId == run.Execution.RunId => null,
        _ => SettledOutcome(row),
    };

    private static ToolOutcome? Start(ToolCall row)
    {
        row.Status = ToolCallStatus.Running;
        row.StartedAt = DateTimeOffset.UtcNow;
        return null;
    }

    private static void Complete(ToolCall row, ToolCallStatus status, ToolOutcome outcome)
    {
        row.Status = status;
        row.Result = outcome.Result;
        row.IsError = outcome.IsError;
        row.StartedAt ??= DateTimeOffset.UtcNow;
        row.FinishedAt = DateTimeOffset.UtcNow;
    }

    #endregion
}
