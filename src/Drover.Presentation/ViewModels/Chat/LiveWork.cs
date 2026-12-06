namespace Drover.Presentation.ViewModels.Chat;

/// <summary>What one step of a run was: reasoning, a tool call, or words written.</summary>
public enum TrailStep
{
    Thinking,
    Tool,
    Writing,
}

/// <summary>
/// How a step of the trail stands: live while the bot is on it, done once it is past, and for a tool call, ok or failed
/// by how the call ended.
/// </summary>
public enum TrailOutcome
{
    Live,
    Done,
    Ok,
    Failed,
}

/// <summary>One tick of the trail: one real step of the run, never one made up to fill the line.</summary>
public sealed record TrailMark(TrailStep Step, TrailOutcome Outcome);

/// <summary>What the live edge shows: nothing at rest, or the state the bot is in.</summary>
public enum LiveEdge
{
    None,
    Thinking,
    Tool,
    Writing,
    Waiting,
}

/// <summary>
/// The work of the run a conversation is on, as the live edge of the conversation shows it: the trail of its steps,
/// the state in words for the ticker, and what the live edge mark shows. Everything here comes from the messages of
/// the turn the run is writing; nothing is invented to fill a gap. At rest there is nothing to show.
/// </summary>
/// <param name="Trail">The newest steps of the turn, oldest first, at most <see cref="MostMarks"/> of them.</param>
/// <param name="Earlier">How many steps came before those, which the trail counts instead of drawing.</param>
/// <param name="State">The state in words, as the status line says it. Null at rest.</param>
/// <param name="Edge">What the live edge mark shows.</param>
/// <param name="Tool">The name of the tool that runs (<c>sandbox.run</c>), or its words where it has no name, while the edge shows one.</param>
public sealed record LiveWork(IReadOnlyList<TrailMark> Trail, int Earlier, string? State, LiveEdge Edge, string? Tool)
{
    #region Private Fields

    /// <summary>The most ticks the trail draws. A longer run is counted, not drawn, so the trail has a bound.</summary>
    public const int MostMarks = 24;

    #endregion

    #region Properties

    /// <summary>Nothing works, so nothing shows and nothing moves.</summary>
    public static LiveWork Rest { get; } = new([], 0, null, LiveEdge.None, null);

    /// <summary>True while a run works and there is something to show.</summary>
    public bool Shown => Edge is not LiveEdge.None || EndedAt is not null;

    public bool Queued { get; init; }

    public DateTimeOffset? BeganAt { get; init; }

    public DateTimeOffset? EndedAt { get; init; }

    /// <summary>How many steps the turn has taken, the ones drawn and the ones counted.</summary>
    public int Steps => Earlier + Trail.Count;

    /// <summary>
    /// What a screen reader is told, whichever pieces are drawn: the state in words and how many steps the run has taken.
    /// </summary>
    public string AccessibleName => !Shown ? string.Empty
        : Steps is 0 ? State ?? TurnLedger.Thinking
        : $"{State ?? TurnLedger.Thinking}, {Steps} {(Steps is 1 ? "step" : "steps")} so far";

    #endregion

    #region Public Methods

    /// <summary>The state text the selected live display already provides above the composer.</summary>
    public string? DisplayedState(LivenessStyle style) =>
        !Shown || EndedAt is not null ? null
        : style.Ticker ? State
        : style.Edge && Edge is LiveEdge.Waiting ? ConversationStatusViewModel.WaitingForYou
        : null;

    public TimeSpan? Elapsed(DateTimeOffset now) =>
        BeganAt is { } began ? TimeSpan.FromTicks(Math.Max(0, ((EndedAt ?? now) - began).Ticks))
        : Queued || EndedAt is not null ? TimeSpan.Zero : null;

    /// <summary>The work a conversation shows now, from its current run or its last finished run.</summary>
    public static LiveWork Of(ConversationStatusFacts facts, RunView? run = null, ThreadRunTiming? lastRun = null)
    {
        if (!facts.Working)
        {
            if (run?.FinishedAt is { } end
                && (lastRun is null || (lastRun.RunId != run.RunId && lastRun.FinishedAt < end)))
            {
                return Rest with { State = run.Status, BeganAt = run.StartedAt, EndedAt = end };
            }

            return lastRun is { } finished
                ? Rest with { State = finished.Status, BeganAt = finished.StartedAt, EndedAt = finished.FinishedAt }
                : Rest;
        }

        var turn = Turn(facts.Messages);
        var marks = Marks(turn).ToList();
        var running = turn.SelectMany(message => message.Tools).LastOrDefault(tool => Live(tool.Phase));
        var arriving = turn.LastOrDefault(message => message.Streaming);
        var edge = facts.Waiting ? LiveEdge.Waiting
            : arriving is { Thinking: false, Text.Length: > 0 } ? LiveEdge.Writing
            : arriving is { Thinking: true } ? LiveEdge.Thinking
            : running is not null ? LiveEdge.Tool
            : LiveEdge.Thinking;

        // Before the run has taken a step of its own, the one thing it is doing is thinking.
        if (marks.Count is 0 && edge is LiveEdge.Thinking)
        {
            marks.Add(new(TrailStep.Thinking, TrailOutcome.Live));
        }

        var earlier = Math.Max(0, marks.Count - MostMarks);
        return new(
            [.. marks.Skip(earlier)],
            earlier,
            ConversationStatusViewModel.State(facts) ?? TurnLedger.Thinking,
            edge,
            edge is LiveEdge.Tool ? ToolName(running) : null)
        {
            Queued = run?.Status is "queued",
            BeganAt = run?.StartedAt,
        };
    }

    #endregion

    #region Private Methods

    // The turn the run writes: the bot's messages after the last thing a person said.
    private static List<ChatMessage> Turn(IReadOnlyList<ChatMessage> messages)
    {
        var last = -1;
        for (var index = messages.Count - 1; index >= 0; index--)
        {
            if (messages[index].FromPerson)
            {
                last = index;
                break;
            }
        }

        return [.. messages.Skip(last + 1).Where(message => !message.FromPerson)];
    }

    // In the order a message holds them: its reasoning, its words, then the calls that follow its words.
    private static IEnumerable<TrailMark> Marks(IEnumerable<ChatMessage> turn)
    {
        foreach (var message in turn)
        {
            if (message.Reasoning is not null)
            {
                yield return new(TrailStep.Thinking, message.Thinking ? TrailOutcome.Live : TrailOutcome.Done);
            }

            if (message.Text.Length > 0)
            {
                yield return new(TrailStep.Writing, message.Streaming ? TrailOutcome.Live : TrailOutcome.Done);
            }

            foreach (var tool in message.Tools)
            {
                yield return new(TrailStep.Tool, Outcome(tool.Phase));
            }
        }
    }

    private static string? ToolName(ToolCard? tool) => tool?.Tool is { Length: > 0 } name ? name : tool?.Label;

    private static bool Live(ToolPhase phase) => phase is ToolPhase.Starting or ToolPhase.Approved or ToolPhase.Running;

    private static TrailOutcome Outcome(ToolPhase phase) => phase switch
    {
        _ when Live(phase) => TrailOutcome.Live,
        ToolPhase.WaitingForYou => TrailOutcome.Live,
        ToolPhase.Done => TrailOutcome.Ok,
        ToolPhase.Failed => TrailOutcome.Failed,
        _ => TrailOutcome.Done,
    };

    #endregion
}
