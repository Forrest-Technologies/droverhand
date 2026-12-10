namespace Drover.Engine.Runs;

/// <summary>
/// A run that was just queued, the events to publish once its transaction has committed, and the message that
/// started it.
/// </summary>
public sealed record QueuedRun(Run Run, IReadOnlyList<RunEvent> Events, Message? Trigger = null);

/// <summary>
/// A thread's line of work. A thread has one root run at a time. A message sent while that run works is stored as
/// pending: it has no position, so it is not yet part of the conversation the model reads. When the run ends, the
/// oldest pending message starts the next run, in the same transaction, so a message is never left with nothing to
/// answer it. Callers hold the lock on the thread row, which is what makes "is a run active" and "is a message
/// pending" one question.
/// </summary>
public sealed class ThreadLine(
    MessageRepository messages,
    RunRepository runs,
    RunEventRepository events,
    ToolCallRepository toolCalls,
    ThreadRepository threads,
    HandoffNotes handoffs,
    TimeProvider time)
{
    #region Private Fields

    private const string EndedBeforeApproval = "The run ended before this call was approved.";

    #endregion

    #region Public Methods

    /// <summary>
    /// Queues the run that answers a message, appends <c>run.queued</c>, and wakes the workers at commit. A message a
    /// schedule sent starts a run triggered by the schedule, whenever it starts one.
    /// </summary>
    public async Task<QueuedRun> Queue(ChatThread thread, Message trigger, Guid principalUserId, CancellationToken cancellationToken)
    {
        if (thread.Origin is ThreadOrigin.Delegation)
        {
            throw new InvalidOperationException(
                "A delegation conversation takes no messages from people, so it starts no run.");
        }

        var fromCall = trigger.Parts.Any(part => part is CallBodyPart);
        var fromOutside = trigger.Parts.Any(part => part is CallBodyPart or EmailBodyPart);
        var run = new Run
        {
            ThreadId = thread.Id,
            BotId = thread.BotId,
            PrincipalUserId = principalUserId,
            Trigger = TriggerOf(thread, trigger),
            TriggerMessageId = trigger.Id,
            Tainted = fromOutside,
            RequiresCallApproval = fromCall,
        };
        run.RootRunId = run.Id;
        runs.Add(run);
        var queued = RunEventWriter.Event(
            run.Id,
            RunEventTypes.RunQueued,
            new RunStatusChanged(RunStatus.Queued.ToWireName(), null, null, run.Attempt, null));
        var stored = await events.Append(run.Id, thread, [queued], cancellationToken);
        await runs.SignalWorkers(cancellationToken);
        return new QueuedRun(run, stored, trigger);
    }

    /// <summary>
    /// Gives the run's pending messages their place in the conversation: the one that started it and every other
    /// pending message of the same person, in the order they were sent. A run acts for one person, so it takes that
    /// person's messages only; another member's wait for a run of their own. Once cancellation is requested, only
    /// the triggering message is placed. The caller locks the run and then the thread to serialize cancellation
    /// and every writer that assigns message positions.
    /// </summary>
    public async Task<IReadOnlyList<Message>> PlaceMessagesOf(Run run, ChatThread thread, CancellationToken cancellationToken)
    {
        var pending = await messages.ListPendingMessages(thread.Id, cancellationToken);

        if (run.ParentRunId is not null || pending.All(message => message.Id != run.TriggerMessageId))
        {
            return [];
        }

        var stopping = run.CancelRequestedAt is not null || run.Status is RunStatus.Cancelled;
        List<Message> taken =
        [
            .. pending.Where(message => message.AuthorUserId == run.PrincipalUserId
                && (!stopping || message.Id == run.TriggerMessageId)),
        ];

        foreach (var message in taken)
        {
            message.RunId = run.Id;
        }

        if (taken.Any(message => message.Parts.Any(part => part is CallBodyPart)))
        {
            run.Tainted = true;
            run.RequiresCallApproval = true;
        }
        else if (taken.Any(message => message.Parts.Any(part => part is EmailBodyPart)))
        {
            run.Tainted = true;
        }

        await messages.AppendMessages(thread, taken, cancellationToken);
        return taken;
    }

    /// <summary>
    /// A root run has ended for good. Its own messages join the conversation if they never did, approvals nobody
    /// answered are denied, and the oldest message still pending starts the next run. Null when nothing is pending.
    /// </summary>
    public async Task<QueuedRun?> RunEnded(Run run, ChatThread thread, CancellationToken cancellationToken)
    {
        if (run.ParentRunId is not null)
        {
            return null;
        }

        await PlaceMessagesOf(run, thread, cancellationToken);

        foreach (var call in await toolCalls.ListUnfinishedHumanCalls(thread.Id, cancellationToken))
        {
            ToolDecisions.Expire(call, EndedBeforeApproval, time.GetUtcNow());
        }

        // The query answers from the database, where the messages placed a moment ago are still pending; the rows
        // in hand know better.
        var pending = await messages.ListPendingMessages(thread.Id, cancellationToken);

        // A pending message a rule withheld joins the conversation where people read it and starts nothing.
        await messages.AppendMessages(thread, [.. pending.Where(message => message is { Position: null, Withheld: true })], cancellationToken);
        return pending.FirstOrDefault(message => message.Position is null && message.AuthorUserId is not null) is { AuthorUserId: { } author } next
            ? await Queue(thread, next, author, cancellationToken)
            : null;
    }

    /// <summary>
    /// A root run has ended for good, so nothing beneath it may go on. Every run below it that has not ended is
    /// cancelled as cancelled by its parent, with its approvals denied, its usage added up its tree, and its
    /// <c>run.cancelled</c> written to the tree's log. Returns the events, to publish once the transaction has committed.
    /// </summary>
    public async Task<IReadOnlyList<RunEvent>> EndOpenDescendants(Run root, CancellationToken cancellationToken)
    {
        if (root.ParentRunId is not null)
        {
            return [];
        }

        List<RunEvent> written = [];

        foreach (var child in await runs.ListOpenDescendantsForUpdate(root.Id, cancellationToken))
        {
            child.Status = RunStatus.Cancelled;
            child.StatusReason = RunReasons.CancelledByParent;
            child.CancelRequestedAt ??= time.GetUtcNow();
            child.FinishedAt = time.GetUtcNow();
            await runs.AddToSubtreeUsage(child.Id, child.Usage, cancellationToken);

            if (await threads.GetThreadForUpdate(child.ThreadId, cancellationToken) is not { } thread)
            {
                continue;
            }

            foreach (var call in await toolCalls.ListUnfinishedHumanCalls(thread.Id, cancellationToken))
            {
                ToolDecisions.Expire(call, EndedBeforeApproval, time.GetUtcNow());
            }

            var cancelled = new RunStatusChanged(RunStatus.Cancelled.ToWireName(), child.StatusReason, null, child.Attempt, child.Usage.ToTotals());
            written.AddRange(await events.Append(root.Id, thread, [RunEventWriter.Event(child.Id, RunEventTypes.RunCancelled, cancelled)], cancellationToken));
            await handoffs.Append(child, cancellationToken);
        }

        return written;
    }

    #endregion

    #region Private Methods

    private static RunTrigger TriggerOf(ChatThread thread, Message trigger) => thread.Origin switch
    {
        ThreadOrigin.Initiative => RunTrigger.Initiative,
        _ when trigger.ScheduleId is not null => RunTrigger.Schedule,
        _ => RunTrigger.Message,
    };

    #endregion
}

/// <summary>What a decision does to a <c>tool_calls</c> row. A denial is stored as the call's result, so the model is told.</summary>
public static class ToolDecisions
{
    #region Public Methods

    public static void Deny(ToolCall call, string reason, DateTimeOffset now)
    {
        call.Status = ToolCallStatus.Denied;
        call.Result = JsonSerializer.SerializeToElement(new { error = reason });
        call.IsError = true;
        call.FinishedAt = now;
    }

    public static void Expire(ToolCall call, string reason, DateTimeOffset now)
    {
        if (call.Status is not ToolCallStatus.Claimed)
        {
            Deny(call, reason, now);
            return;
        }

        call.Status = ToolCallStatus.Denied;
        call.Result = JsonSerializer.SerializeToElement(
            new { typed = false, note = "The value was not confirmed typed." });
        call.IsError = false;
        call.FinishedAt = now;
    }

    #endregion
}
