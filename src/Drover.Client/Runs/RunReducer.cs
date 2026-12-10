namespace Drover.Client.Runs;

/// <summary>
/// Turns a run's events into the view a screen renders. It is a pure function: the same events in the same order
/// give the same view, and an event at or below <see cref="RunView.LastSeq"/> changes nothing, so feeding any prefix
/// of a log and then the rest, or the same event twice after a reconnect, ends in the same place as feeding it all
/// at once.
/// </summary>
public static class RunReducer
{
    #region Public Methods

    public static RunView Apply(RunView view, RunEventResponse stored)
    {
        if (stored.Seq <= view.LastSeq)
        {
            return view;
        }

        var seen = view with { LastSeq = stored.Seq };

        // A stream carries a whole run tree. An event of a run this one handed work to goes to that work's view, under
        // the call that handed it over; any other run's event moves the cursor and nothing else here.
        return stored.RunId == view.RunId ? ApplyOwn(seen, stored) : PassDown(seen, stored);
    }

    public static RunView Apply(RunView view, IEnumerable<RunEventResponse> events)
    {
        var current = view;
        PendingDelta? delta = null;
        PendingOutput? output = null;

        foreach (var stored in events)
        {
            var lastSeq = delta?.Seq ?? output?.Seq ?? current.LastSeq;
            if (stored.Seq <= lastSeq)
            {
                continue;
            }

            if (stored.Type is RunEventTypes.MessageDelta)
            {
                var next = RunEventTypes.Read<MessageDelta>(stored);
                if (delta is not null
                    && delta.RunId == stored.RunId
                    && delta.MessageId == next.MessageId
                    && delta.PartIndex == next.PartIndex
                    && delta.Kind == next.Kind)
                {
                    delta.Text.Append(next.Text);
                    delta.Seq = stored.Seq;
                    continue;
                }

                Flush(ref current, ref delta, ref output);
                delta = new(stored.RunId, next.MessageId, next.PartIndex, next.Kind, stored.CreatedAt, stored.Seq, new(next.Text));
                continue;
            }

            if (stored.Type is RunEventTypes.ToolOutput)
            {
                var next = RunEventTypes.Read<ToolOutput>(stored);
                if (output is not null
                    && output.RunId == stored.RunId
                    && output.ToolCallId == next.ToolCallId
                    && output.Stream == next.Stream)
                {
                    output.Text.Append(next.Text);
                    output.Seq = stored.Seq;
                    continue;
                }

                Flush(ref current, ref delta, ref output);
                output = new(stored.RunId, next.ToolCallId, next.Stream, stored.Seq, new(next.Text));
                continue;
            }

            Flush(ref current, ref delta, ref output);
            current = Apply(current, stored);
        }

        Flush(ref current, ref delta, ref output);
        return current;
    }

    #endregion

    #region Private Methods

    private static void Flush(ref RunView view, ref PendingDelta? delta, ref PendingOutput? output)
    {
        if (delta is not null)
        {
            var payload = new MessageDelta(delta.MessageId, delta.PartIndex, delta.Kind, delta.Text.ToString());
            view = ApplyDelta(view, delta.RunId, delta.Seq, delta.At, payload);
            delta = null;
        }

        if (output is not null)
        {
            var payload = new ToolOutput(output.ToolCallId, output.Stream, output.Text.ToString());
            view = ApplyOutput(view, output.RunId, output.Seq, payload);
            output = null;
        }
    }

    private static RunView ApplyDelta(RunView view, Guid runId, long seq, DateTimeOffset at, MessageDelta delta)
    {
        if (seq <= view.LastSeq)
        {
            return view;
        }

        var seen = view with { LastSeq = seq };
        return runId == view.RunId
            ? AppendDelta(seen, delta, at)
            : PassDown(seen, runId, child => ApplyDelta(child, runId, seq, at, delta));
    }

    private static RunView ApplyOutput(RunView view, Guid runId, long seq, ToolOutput output)
    {
        if (seq <= view.LastSeq)
        {
            return view;
        }

        var seen = view with { LastSeq = seq };
        return runId == view.RunId
            ? AppendOutput(seen, output)
            : PassDown(seen, runId, child => ApplyOutput(child, runId, seq, output));
    }

    private static RunView ApplyOwn(RunView view, RunEventResponse stored) => stored.Type switch
    {
        RunEventTypes.RunQueued or RunEventTypes.RunStarted or RunEventTypes.RunWaiting or RunEventTypes.RunCompleted
            or RunEventTypes.RunFailed or RunEventTypes.RunCancelled => ChangeStatus(view, stored),
        RunEventTypes.StepStarted => StartMessage(view, RunEventTypes.Read<StepChanged>(stored)),
        RunEventTypes.StepDiscarded => DiscardMessage(view, RunEventTypes.Read<StepChanged>(stored)),
        RunEventTypes.MessageDelta => AppendDelta(view, RunEventTypes.Read<MessageDelta>(stored), stored.CreatedAt),
        RunEventTypes.MessageCompleted => CompleteMessage(view, RunEventTypes.Read<MessageCompleted>(stored).Message),
        RunEventTypes.MessageDelivered => DeliverMessage(view, RunEventTypes.Read<MessageDelivered>(stored).Message),
        RunEventTypes.ToolRequested => RequestTool(view, RunEventTypes.Read<ToolRequested>(stored), stored.CreatedAt),
        RunEventTypes.ToolApprovalRequested => AwaitApproval(view, RunEventTypes.Read<ToolApprovalRequested>(stored)),
        RunEventTypes.ToolApproved => ChangeTool(view, RunEventTypes.Read<ToolDecided>(stored).ToolCallId, tool => tool with { State = "approved", ApprovedByPerson = true }),
        RunEventTypes.ToolDenied => ChangeTool(view, RunEventTypes.Read<ToolDecided>(stored).ToolCallId, tool => tool with { State = "denied" }),
        RunEventTypes.ToolStarted => ChangeTool(view, RunEventTypes.Read<ToolStarted>(stored).ToolCallId, tool => tool with { State = "running" }),
        RunEventTypes.ToolOutput => AppendOutput(view, RunEventTypes.Read<ToolOutput>(stored)),
        RunEventTypes.ToolCompleted => CompleteTool(view, RunEventTypes.Read<ToolCompleted>(stored)),
        RunEventTypes.UsageRecorded => AddUsage(view, RunEventTypes.Read<UsageRecorded>(stored)),
        RunEventTypes.DelegationStarted => StartDelegation(view, RunEventTypes.Read<DelegationStarted>(stored)),
        RunEventTypes.DelegationCompleted => CompleteDelegation(view, RunEventTypes.Read<DelegationCompleted>(stored)),
        RunEventTypes.RuleSuggested => OfferRule(view, RunEventTypes.Read<RuleSuggested>(stored)),

        // A type this client does not know yet is skipped, so an older client keeps working against a newer server.
        _ => view,
    };

    // A run that is over has no call left open: one that still waited for an answer was stopped with it.
    private static RunView ChangeStatus(RunView view, RunEventResponse stored)
    {
        var changed = RunEventTypes.Read<RunStatusChanged>(stored);
        return view with
        {
            Status = changed.Status,
            Reason = changed.Reason,
            Error = changed.Error,
            Attempt = changed.Attempt,
            StartedAt = stored.Type is RunEventTypes.RunStarted ? view.StartedAt ?? stored.CreatedAt : view.StartedAt,
            FinishedAt = changed.Status is "completed" or "failed" or "cancelled" ? stored.CreatedAt : null,
            Usage = changed.Usage ?? view.Usage,
            ToolCalls = changed.Status is "completed" or "failed" or "cancelled" && view.ToolCalls.Any(tool => tool.IsOpen)
                ? [.. view.ToolCalls.Select(tool => tool.Settled())]
                : view.ToolCalls,
        };

    }

    private static RunView StartMessage(RunView view, StepChanged step) =>
        view.Messages.Any(message => message.Id == step.MessageId)
            ? view
            : view with { Messages = view.Messages.Add(new MessageView(step.MessageId, "assistant", [], IsStreaming: true, step.Step)) };

    /// <summary>The step was cut off and its message never stored, so its partial output goes.</summary>
    private static RunView DiscardMessage(RunView view, StepChanged step) =>
        view with { Messages = view.Messages.RemoveAll(message => message.Id == step.MessageId && message.IsStreaming) };

    private static RunView AppendDelta(RunView view, MessageDelta delta, DateTimeOffset at)
    {
        var index = view.Messages.FindIndex(message => message.Id == delta.MessageId);
        var message = index < 0 ? new MessageView(delta.MessageId, "assistant", [], IsStreaming: true, null) : view.Messages[index];

        if (!message.IsStreaming)
        {
            return view;
        }

        var parts = message.Parts;

        while (parts.Count <= delta.PartIndex)
        {
            parts = parts.Add(new PartView(delta.Kind, string.Empty));
        }

        var part = parts[delta.PartIndex];
        var grown = message with
        {
            At = message.At ?? at,
            Parts = parts.SetItem(delta.PartIndex, part with { Text = $"{part.Text}{delta.Text}" }),
        };
        return view with { Messages = index < 0 ? view.Messages.Add(grown) : view.Messages.SetItem(index, grown) };
    }

    private static RunView CompleteMessage(RunView view, MessageResponse stored)
    {
        var index = view.Messages.FindIndex(message => message.Id == stored.Id);
        var completed = MessageView.From(stored) with { Step = index < 0 ? null : view.Messages[index].Step };
        return view with { Messages = index < 0 ? view.Messages.Add(completed) : view.Messages.SetItem(index, completed) };
    }

    // A delivered message was taken by the step still open, so it stands before that step's reply, as the stored
    // conversation orders them. The server announces it only once the reply is in, after the step began.
    private static RunView DeliverMessage(RunView view, MessageResponse stored)
    {
        if (view.Messages.Any(message => message.Id == stored.Id))
        {
            return CompleteMessage(view, stored);
        }

        var open = view.Messages.FindIndex(message => message.IsStreaming);
        var delivered = MessageView.From(stored);
        return view with { Messages = open < 0 ? view.Messages.Add(delivered) : view.Messages.Insert(open, delivered) };
    }

    // The event names the suggestion and the message. The sentence arrives with the message, so the view
    // only remembers that a card was offered, once.
    private static RunView OfferRule(RunView view, RuleSuggested offered) =>
        view.OfferedRules.Any(item => item.SuggestionId == offered.SuggestionId)
            ? view
            : view with { OfferedRules = view.OfferedRules.Add(offered) };

    private static RunView RequestTool(RunView view, ToolRequested requested, DateTimeOffset at) =>
        view.ToolCalls.Any(tool => tool.ToolCallId == requested.ToolCallId)
            ? view
            : view with
            {
                ToolCalls = view.ToolCalls.Add(new ToolCallView(
                    requested.ToolCallId,
                    requested.ToolName,
                    requested.Title,
                    requested.Arguments,
                    requested.Effect,
                    "requested")
                { RequestedAt = at }),
            };

    private static RunView AwaitApproval(RunView view, ToolApprovalRequested approval) =>
        ChangeTool(
            view,
            approval.ToolCallId,
            tool => tool with
            {
                State = "awaiting_approval",
                RequestId = approval.RequestId,
                Details = approval.Details ?? tool.Details,
                ApprovedByPerson = false,
            });

    private static RunView AppendOutput(RunView view, ToolOutput output) =>
        ChangeTool(view, output.ToolCallId, tool => tool with { Pieces = Append(tool.Pieces, output) });

    // A piece on the stream the last one was on joins it, so a screen marks each change of stream once.
    private static ImmutableList<ToolOutputPiece> Append(ImmutableList<ToolOutputPiece> pieces, ToolOutput output) =>
        pieces is [.., var last] && last.Stream == output.Stream
            ? pieces.SetItem(pieces.Count - 1, last with { Text = $"{last.Text}{output.Text}" })
            : pieces.Add(new ToolOutputPiece(output.Stream, output.Text));

    private static RunView CompleteTool(RunView view, ToolCompleted completed) =>
        ChangeTool(
            view,
            completed.ToolCallId,
            tool => tool with
            {
                State = completed.Outcome,
                IsError = completed.IsError,
                Preview = completed.Preview,
                DurationMs = completed.DurationMs,
            });

    private static RunView ChangeTool(RunView view, Guid toolCallId, Func<ToolCallView, ToolCallView> change)
    {
        var index = view.ToolCalls.FindIndex(tool => tool.ToolCallId == toolCallId);
        return index < 0 ? view : view with { ToolCalls = view.ToolCalls.SetItem(index, change(view.ToolCalls[index])) };
    }

    private static RunView PassDown(RunView view, RunEventResponse stored) =>
        PassDown(view, stored.RunId, child => Apply(child, stored));

    private static RunView PassDown(RunView view, Guid runId, Func<RunView, RunView> update)
    {
        var index = view.ToolCalls.FindIndex(tool => tool.Delegation?.Child.Holds(runId) is true);

        if (index < 0)
        {
            return view;
        }

        var tool = view.ToolCalls[index];
        var work = tool.Delegation!;
        return view with { ToolCalls = view.ToolCalls.SetItem(index, tool with { Delegation = work with { Child = update(work.Child) } }) };
    }

    private static RunView StartDelegation(RunView view, DelegationStarted started) =>
        ChangeTool(
            view,
            started.ToolCallId,
            tool => tool.Delegation is not null
                ? tool
                : tool with
                {
                    Delegation = new DelegationView(started.ChildRunId, started.ChildBotId, started.ChildThreadId, RunView.Start(started.ChildRunId)),
                });

    private static RunView CompleteDelegation(RunView view, DelegationCompleted completed) =>
        ChangeTool(
            view,
            completed.ToolCallId,
            tool => tool.Delegation is { } work
                ? tool with
                {
                    Delegation = work with
                    {
                        Outcome = completed.Outcome,
                        Answer = completed.Summary,
                        HandoffMessageId = completed.HandoffMessageId,
                    },
                }
                : tool);

    private static RunView AddUsage(RunView view, UsageRecorded used) =>
        view with
        {
            Usage = new UsageTotals(
                view.Usage.Input + used.Input,
                view.Usage.Output + used.Output,
                view.Usage.Cached + used.Cached,
                view.Usage.Cost + (used.Cost ?? 0)),
        };

    #endregion

    #region Nested Types

    private sealed class PendingDelta(
        Guid runId,
        Guid messageId,
        int partIndex,
        string kind,
        DateTimeOffset at,
        long seq,
        StringBuilder text)
    {
        #region Properties

        public Guid RunId { get; } = runId;

        public Guid MessageId { get; } = messageId;

        public int PartIndex { get; } = partIndex;

        public string Kind { get; } = kind;

        public DateTimeOffset At { get; } = at;

        public long Seq { get; set; } = seq;

        public StringBuilder Text { get; } = text;

        #endregion
    }

    private sealed class PendingOutput(Guid runId, Guid toolCallId, string stream, long seq, StringBuilder text)
    {
        #region Properties

        public Guid RunId { get; } = runId;

        public Guid ToolCallId { get; } = toolCallId;

        public string Stream { get; } = stream;

        public long Seq { get; set; } = seq;

        public StringBuilder Text { get; } = text;

        #endregion
    }

    #endregion
}
