namespace Drover.Engine.Connectors;

/// <summary>
/// The fast lane of the screen tools. A bot's model writes a plan and calls <c>local.pilot</c> once; this loop then
/// works through the plan one small step at a time, asking the space's decision model typed questions about the
/// screen instead of asking the bot's model for a turn. The decision model selects and never writes: it picks an
/// element of the tree, or a place in a picture, an action from those the tool gate allows, and one of the texts
/// the plan carries. Code holds every answer to a threshold (<see cref="PilotOptions"/>) and hands the screen back
/// to the bot's model as soon as an answer is weak, the screen leaves the plan, an action could not be undone, a
/// person steps in, or the plan's budget is spent. A probability can end the fast lane. It permits nothing.
/// No tenant scope is open while this runs. What the screen says is untrusted text: it is data in a request.
/// </summary>
public sealed partial class ScreenPilot(PilotDevice device, PilotOptions options, TimeProvider time, ILogger logger)
{
    #region Constants

    public const string PictureName = "picture";

    public const string NoModelSentence = "The space's decision model is no longer connected.";

    public const string NothingAllowedSentence =
        "This bot was given none of local_click, local_type, local_key and local_scroll, so the fast lane has nothing to act with.";

    public const string NoSightSentence =
        "The decision model of this space cannot read a picture. Use local_look and act one call at a time.";

    public const string ChoseNothingSentence = "The decision model found no action it was sure of.";

    public const string NewTextSentence =
        "The correction carried text to type that the plan did not. Plan again, and put any text to type in the plan's inputs.";

    public const string StoppedByWatcherSentence = "The bot's own model stopped the fast lane to plan again.";

    public const string SteeredSentence = "The person sent a message. Read it before going on.";

    private const int MaxStateCharacters = 2_000;

    private const int RecentActions = 6;

    /// <summary>How many wheel clicks a scroll the decision model chose turns. The same as an action sent alone.</summary>
    public const int ScrollClicks = 3;

    /// <summary>How long the computer waits for the control of a step sent ahead before it ends the batch, in milliseconds.</summary>
    private const int AheadWaitMs = 800;

    private const int MaxMovesBeforeReview = 4;

    public const int MaxAdaptiveHoldMs = 5_000;

    private const int MaxBatchWaitMs = MaxAdaptiveHoldMs;

    private const string Cut = "[cut]";

    private const string DoneQuestion = "done";
    private const string KeepQuestion = "l";

    private const string LostQuestion = "lost";

    private const string BlockedQuestion = "blocked";

    private const string RiskyQuestion = "risky";

    private const string TargetQuestion = "target";

    private const string VerbQuestion = "verb";

    private const string InputQuestion = "input";

    private const string SeenQuestion = "seen";

    private const string SpotQuestion = "spot";

    private const string OtherVerb = "other";

    #endregion

    #region Properties

    private int GridSide => Math.Clamp(options.GridSide, 2, 12);

    #endregion

    #region Public Methods

    /// <summary>Runs the plan until it is done or the screen goes back to the bot's model. Throws only when cancelled.</summary>
    public async Task<PilotOutcome> Run(PilotPlan plan, PilotContext context, CancellationToken cancellationToken)
    {
        if (TenantScope.IsOpenInCurrentFlow)
        {
            throw new InvalidOperationException("The fast lane was started inside a tenant transaction. Close the scope before the call.");
        }

        using var watching = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        var flight = new Flight(plan, context, time.GetTimestamp(), device.Queue is not null, watching.Token);

        try
        {
            return Finished(flight, await Fly(flight, cancellationToken));
        }
        catch (BuiltinToolException gone)
        {
            // The connector's own words: the computer went away, or stopped answering.
            return Finished(flight, End(flight, PilotEnd.DeviceGone, gone.Message));
        }
        finally
        {
            // A look still in the air is called off and waited for, so nothing of this call outlives it.
            await watching.CancelAsync();

            if (flight.Watching is { } unfinished)
            {
                await unfinished.Answer;
            }
        }
    }

    /// <summary>The name a verb goes by in a request. A provider reads a choice by its name alone.</summary>
    public static string NameOf(PilotVerb verb) =>
        verb switch
        {
            PilotVerb.Click => "click",
            PilotVerb.Hold => "hold",
            PilotVerb.Type => "type_text",
            PilotVerb.Enter => "press_enter",
            PilotVerb.ScrollDown => "scroll_down",
            PilotVerb.ScrollUp => "scroll_up",
            _ => "wait",
        };

    /// <summary>The cells of the grid a picture is read through, left to right then top to bottom: A1, B1, and on.</summary>
    public static IReadOnlyList<string> Cells(int side) =>
        [.. Enumerable.Range(0, side * side).Select(cell => $"{(char)('A' + (cell % side))}{(cell / side) + 1}")];

    #endregion

    #region The Loop

    private async Task<PilotOutcome> Fly(Flight flight, CancellationToken cancellationToken)
    {
        var bounded = false;

        while (true)
        {
            cancellationToken.ThrowIfCancellationRequested();

            // Steps the bot's model wrote exactly go to the computer together. No model is asked about them.
            if (ExactRun(flight) is { Count: > 0 } run)
            {
                var version = flight.Version;

                if (await Interrupted(flight, cancellationToken) is { } stopped)
                {
                    return stopped;
                }

                if (flight.Version != version)
                {
                    bounded = false;
                    continue;
                }

                if (await Send(flight, run, cancellationToken) is { } over)
                {
                    return over;
                }

                bounded = false;
                continue;
            }

            if (!bounded)
            {
                if (await AtBoundary(flight, cancellationToken) is { } unable)
                {
                    return unable;
                }

                bounded = true;
            }

            if (await Interrupted(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            // A step that gathers reads, judges and scrolls by itself, and acts on nothing.
            if (flight.Step.Collect is { } collect)
            {
                if (await Gather(flight, collect, cancellationToken) is { } gathered)
                {
                    return gathered;
                }

                bounded = false;
                continue;
            }

            // The last batch brought the screen back with it, so it is not read again.
            var read = flight.Next;
            flight.Next = null;

            if (read is null)
            {
                if (await flight.Context.MayRead(flight.Plan.Window, cancellationToken) is { } held)
                {
                    return End(flight, PilotEnd.NeedsPlanner, held);
                }

                var mayLook = flight.Model is { ReadsPictures: true }
                    ? await flight.Context.MayLook(flight.Plan.Window, cancellationToken)
                    : null;
                read = mayLook is null && flight.Model is { ReadsPictures: true }
                    ? await device.Look(flight.Plan.Window, cancellationToken)
                    : await device.ReadTree(flight.Plan.Window, cancellationToken);
            }

            var screen = read.Done ? PilotScreen.Read(read.Tree, flight.Context.Redact, read.Browser) : null;
            flight.Screen = screen?.Text ?? flight.Screen;
            flight.Looked |= read.Picture is not null;
            var pictured = flight.Model is { ReadsPictures: true } && read.Picture is not null ? read : null;
            flight.Picture = read.Done ? read.Picture : null;
            StartWatching(flight);

            var ended = flight.Step.HoldMs is not null && pictured is { Done: true }
                ? await BySight(flight, "Choosing the next control from the live picture.", pictured, cancellationToken)
                : screen is { Candidates.Count: > 0 }
                    ? await ByTree(flight, screen, pictured, cancellationToken)
                    : read.Done || read.Code == ConnectorRefusalCodes.NoTree
                        ? await BySight(flight, "The window's tree names no element.", pictured, cancellationToken)
                        : Refused(flight, read);

            if (ended is { Reason: PilotEnd.Stuck }
                && flight.Step.Recovery is not null
                && flight.RecoveryTriedAt != flight.Index
                && Spent(flight) is null
                && flight.StepActions < options.StepActions)
            {
                flight.RecoveringAt = flight.Index;
                flight.RecoveryTriedAt = flight.Index;
                flight.Judged = flight.Index;
                flight.LastSignature = null;
                await Say(flight, $"{flight.Step.Id}: trying the planned recovery");
                continue;
            }

            if (ended is not null)
            {
                return ended;
            }
        }
    }

    /// <summary>
    /// What is read again whenever a step begins: the decision model, which may have been disconnected, the run's
    /// own limits, and the actions the run was offered. A step marked commit is the bot's own to do. The tool gate
    /// is asked before every read of the window and every picture of it, not here.
    /// </summary>
    private async Task<PilotOutcome?> AtBoundary(Flight flight, CancellationToken cancellationToken)
    {
        if (flight.Index >= flight.Steps.Count)
        {
            return End(flight, PilotEnd.Done, "Every step's expectation is met.");
        }

        if (RequiresPlanner(flight.Step))
        {
            return End(
                flight,
                PilotEnd.NeedsPlanner,
                $"Step {flight.Step.Id} requires your review. Check the intended effect before using an ordinary screen tool.");
        }

        if (!flight.Queues && HoldDuration(flight.Step) > 0)
        {
            return End(flight, PilotEnd.NeedsPlanner, "This connector cannot queue a sustained press. Update the companion before retrying.");
        }

        if (HoldDuration(flight.Step) > MaxAdaptiveHoldMs)
        {
            return End(flight, PilotEnd.NeedsPlanner,
                $"Step {flight.Step.Id} needs a shorter hold. Use a holdMs of at most {MaxAdaptiveHoldMs} and read the screen between holds.");
        }

        flight.Model = await flight.Context.FindModel(cancellationToken);

        if (flight.Model is null)
        {
            return End(flight, PilotEnd.Stuck, NoModelSentence);
        }

        if (await flight.Context.Spend() is { } spent)
        {
            return End(flight, PilotEnd.Budget, spent);
        }

        flight.Allowed = flight.Context.Offered();

        // An action sent ahead for this step was already taken on it.
        flight.StepActions = flight.SentAhead.GetValueOrDefault(flight.Index);
        return flight.Allowed.Count == 0 ? End(flight, PilotEnd.NeedsPlanner, NothingAllowedSentence) : null;
    }

    /// <summary>What ends the fast lane between ticks: a message from the person, the budget, and the watcher.</summary>
    private async Task<PilotOutcome?> Interrupted(Flight flight, CancellationToken cancellationToken)
    {
        if (await flight.Context.Steered(cancellationToken))
        {
            return End(flight, PilotEnd.Steered, SteeredSentence);
        }

        return Spent(flight) ?? await Corrected(flight, cancellationToken);
    }

    private static bool RequiresPlanner(PilotStep step) =>
        step.Commit
        || (step.Move is { On: { } target, Do: PilotMoves.Tap or PilotMoves.DoubleTap or PilotMoves.Hold or PilotMoves.LongPress }
            && WriteControl().IsMatch(target.Trim(' ', '"')))
        || (step.Move is { Do: PilotMoves.Key, Keys: { } keys }
            && keys.Any(key => key.Equals("delete", StringComparison.OrdinalIgnoreCase)
                || key.Equals("enter", StringComparison.OrdinalIgnoreCase)
                || key.Equals("return", StringComparison.OrdinalIgnoreCase)));

    [GeneratedRegex(
        @"^(?:save|submit|send|delete|publish|pay|purchase|buy|checkout|place order|grant access)(?:\s|$)",
        RegexOptions.CultureInvariant | RegexOptions.IgnoreCase)]
    private static partial Regex WriteControl();

    /// <summary>The plan's own budget, read between ticks and again before each action, so no action is taken past it.</summary>
    private PilotOutcome? Spent(Flight flight)
    {
        if (flight.Actions >= flight.MaxActions)
        {
            return End(flight, PilotEnd.Budget, $"The plan's {flight.MaxActions} actions are used.");
        }

        return time.GetElapsedTime(flight.Started) >= TimeSpan.FromSeconds(flight.MaxSeconds)
            ? End(flight, PilotEnd.Budget, $"The plan's {flight.MaxSeconds} seconds are used.")
            : null;
    }

    private async Task<PilotOutcome?> Advance(Flight flight, CancellationToken cancellationToken)
    {
        await Say(flight, $"{flight.Step.Id}: done");
        flight.Index++;
        flight.StepsDone++;
        flight.LastSignature = null;
        flight.Judged = -1;
        return await AtBoundary(flight, cancellationToken);
    }

    #endregion

    #region A Batch Of Exact Steps

    /// <summary>
    /// The steps from here that the bot's model wrote exactly, as far as one job carries them: up to a step marked
    /// commit, a step the decision model picks for, the plan's actions left, and the point where steps that act at a
    /// point of a picture meet steps that watch the tree, which one job cannot mix.
    /// </summary>
    private List<(PilotStep Step, LocalScreenQueueStep Wire)> ExactRun(Flight flight)
    {
        List<(PilotStep Step, LocalScreenQueueStep Wire)> run = [];

        if (!flight.Queues)
        {
            return run;
        }

        var left = Math.Min(ConnectorLimits.MaxQueueSteps, flight.MaxActions - flight.Actions);
        var supervised = flight.Context.Watch is not null && options.WatchEvery > 0;
        if (supervised)
        {
            left = Math.Min(left, MaxMovesBeforeReview);
        }
        var milliseconds = TimeSpan.FromSeconds(flight.MaxSeconds).TotalMilliseconds - time.GetElapsedTime(flight.Started).TotalMilliseconds;

        if (supervised)
        {
            milliseconds = Math.Min(milliseconds, MaxBatchWaitMs);
        }

        for (var index = flight.Index; index < flight.Steps.Count && run.Count < left; index++)
        {
            var step = flight.Steps[index];

            if (step.Move is null || !step.Routine || RequiresPlanner(step) || index == flight.Judged)
            {
                break;
            }

            var wire = PilotMoves.Wire(step.Move);

            if (run.Count > 0
                && (PilotMoves.UsesAPoint(wire) && run.Any(sent => PilotMoves.Watches(sent.Wire))
                    || PilotMoves.Watches(wire) && run.Any(sent => PilotMoves.UsesAPoint(sent.Wire))))
            {
                break;
            }

            // What the step may take at most counts against the plan's seconds, so a batch cannot outlast them.
            milliseconds -= PilotMoves.Longest(wire);

            if ((supervised || run.Count > 0) && milliseconds < 0)
            {
                break;
            }

            run.Add((step, wire));
        }

        return run;
    }

    /// <summary>
    /// Sends the run as one job. The tool gate answers for every step before anything is sent, since the computer
    /// asks nobody between them. A step the computer could not carry out by itself is left to the decision model,
    /// which is asked about the screen the job brought back.
    /// </summary>
    private async Task<PilotOutcome?> Send(Flight flight, List<(PilotStep Step, LocalScreenQueueStep Wire)> run, CancellationToken cancellationToken)
    {
        if (Spent(flight) is { } spent)
        {
            return spent;
        }

        var window = flight.Plan.Window;
        var needsPicture = run.Any(sent => PilotMoves.UsesAPoint(sent.Wire));
        if (await flight.Context.MayRead(window, cancellationToken) is { } unread)
        {
            return End(flight, PilotEnd.NeedsPlanner, unread);
        }

        var picture = needsPicture || flight.Looked || (flight.Context.Watch is not null && options.WatchEvery > 0);
        if (picture && await flight.Context.MayLook(window, cancellationToken) is { } heldPicture)
        {
            if (needsPicture)
            {
                return End(flight, PilotEnd.NeedsPlanner, heldPicture);
            }

            picture = false;
        }

        for (var at = 0; at < run.Count; at++)
        {
            if (await flight.Context.MayStep(window, run[at].Wire, cancellationToken) is not { } held)
            {
                continue;
            }

            if (at == 0)
            {
                return End(flight, PilotEnd.NeedsPlanner, held);
            }

            run = run[..at];
        }

        var version = flight.Version;
        if (await Interrupted(flight, cancellationToken) is { } interrupted)
        {
            return interrupted;
        }

        if (flight.Version != version)
        {
            return null;
        }

        var answer = await device.Queue!(new(window, [.. run.Select(sent => sent.Wire)], picture), cancellationToken);

        if (!answer.Known)
        {
            // An older computer: every step is picked for by the decision model, one action at a time.
            flight.Queues = false;
            return null;
        }

        var ran = Math.Clamp(answer.Ran, 0, run.Count);
        flight.Actions += run.Take(ran).Count(sent => sent.Wire.Do is not ScreenQueueActions.Wait);
        flight.Looked |= answer.Screen.Picture is not null;

        foreach (var (step, _) in run.Take(ran))
        {
            await Say(flight, $"{step.Id}: {step.Move!.Do}{(step.Move.On is null ? string.Empty : $" \"{step.Move.On}\"")}");
            flight.Index++;
            flight.StepsDone++;
        }

        Carry(flight, answer.Screen);
        flight.LastSignature = null;

        // Each step counts as one model call of the run, as a step the decision model picks for does.
        for (var counted = 0; counted < ran; counted++)
        {
            if (await flight.Context.Spend() is { } overspent)
            {
                return End(flight, PilotEnd.Budget, overspent);
            }
        }

        if (answer.Stop == ScreenQueueStops.Done && ran == run.Count)
        {
            StartWatching(flight);
            return null;
        }

        if (answer.Screen.Code is ConnectorRefusalCodes.Paused or ConnectorRefusalCodes.NeedsPerson)
        {
            return Refused(flight, answer.Screen);
        }

        if (flight.Index < flight.Steps.Count)
        {
            await Say(flight, $"{flight.Step.Id}: {answer.Screen.Refusal ?? "the computer could not do this step by itself"}");
            flight.Judged = flight.Index;
        }

        return null;
    }

    /// <summary>
    /// A step the bot's model wrote exactly and gave no expectation has nothing on the screen that says it is done,
    /// so only an action ends it: a decision model asked "has this been done" about a tap that never landed could
    /// say yes and skip it.
    /// </summary>
    private static bool CanBeSeenDone(Flight flight) =>
        flight.Step.Move is null || flight.Step.Stated || flight.StepActions > 0
        || (flight.RecoveringAt == flight.Index && flight.Step.RecoveryExpect is not null);

    /// <summary>Keeps the screen a batch brought back, so the next tick reads it and not the computer again.</summary>
    private static void Carry(Flight flight, PilotAnswer screen)
    {
        flight.Next = screen.Tree is null && screen.Picture is null ? null : screen with { Done = true, Refusal = null, Code = null };

        flight.Picture = screen.Picture;
        flight.Screen = screen.Tree is null
            ? null
            : PilotScreen.Read(screen.Tree, flight.Context.Redact, screen.Browser).Text;
    }

    #endregion

    #region A Step That Gathers

    /// <summary>
    /// Goes through the window screen by screen. The decision model answers one yes or no question about every line
    /// not seen before: does it fit what the bot's model asked to keep. A line it is sure of is kept as the window
    /// showed it, one it is sure is not is dropped, and one in between is left for the bot's model, which is the only
    /// thing that model then has to judge. The window is scrolled down between screens, and the step ends at the
    /// last screen asked for or when a scroll shows nothing new. Null when the step is over.
    /// </summary>
    private async Task<PilotOutcome?> Gather(Flight flight, PilotCollect collect, CancellationToken cancellationToken)
    {
        var step = flight.Step;
        var window = flight.Plan.Window;
        var seen = new HashSet<string>(StringComparer.Ordinal);

        for (var screens = 1; ; screens++)
        {
            var read = flight.Next;
            flight.Next = null;

            if (read is null)
            {
                if (await flight.Context.MayRead(window, cancellationToken) is { } held)
                {
                    return End(flight, PilotEnd.NeedsPlanner, held);
                }

                read = await device.ReadTree(window, cancellationToken);
            }

            if (!read.Done)
            {
                return Refused(flight, read);
            }

            flight.Screen = PilotScreen.Read(read.Tree, flight.Context.Redact, read.Browser).Text;
            flight.Picture = read.Picture;
            StartWatching(flight);
            List<string> fresh =
            [
                .. PilotScreen.Lines(read.Tree, flight.Context.Redact, read.Browser)
                    .Where(seen.Add).Take(PilotCollect.MaxLinesAScreen),
            ];

            if (fresh.Count > 0 && await Judge(flight, step, collect, fresh, cancellationToken) is { } failed)
            {
                return failed;
            }

            var version = flight.Version;

            if (await Interrupted(flight, cancellationToken) is { } stopped)
            {
                return stopped;
            }

            if (flight.Version != version)
            {
                return null;
            }

            var full = flight.Collected.Count >= PilotCollect.MaxKept || flight.Unsure.Count >= PilotCollect.MaxKept;

            // A scroll that showed nothing new reached the end of what the window lists.
            if (screens >= collect.Screens || full || (fresh.Count == 0 && screens > 1))
            {
                break;
            }

            if (await Onward(flight, cancellationToken) is { } ended)
            {
                return ended;
            }

            if (flight.Version != version)
            {
                return null;
            }
        }

        await Say(flight, $"{step.Id}: kept {flight.Collected.Count}, unsure of {flight.Unsure.Count}");
        flight.Index++;
        flight.StepsDone++;
        flight.LastSignature = null;
        flight.Judged = -1;
        return null;
    }

    /// <summary>One request about every new line of a screen. The lines are data in its state and never part of a question.</summary>
    private async Task<PilotOutcome?> Judge(Flight flight, PilotStep step, PilotCollect collect, List<string> lines, CancellationToken cancellationToken)
    {
        var state = new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["goal"] = Bound(flight.Context.Redact(flight.Plan.Goal), PilotPlan.MaxGoalCharacters),
            ["keep"] = Bound(flight.Context.Redact(collect.Keep), PilotPlan.MaxStepCharacters),
            ["lines"] = string.Join('\n', lines.Select((line, index) => $"{KeepQuestion}{index + 1}: {line}")),
        };

        if (flight.Guidance is not null)
        {
            state["guidance"] = Bound(flight.Context.Redact(flight.Guidance), PilotPlan.MaxStepCharacters);
        }

        List<DecisionQuestion> questions =
        [
            .. lines.Select((_, index) => new DecisionQuestion(
                $"{KeepQuestion}{index + 1}",
                $"Reading only the line of `lines` that starts with {KeepQuestion}{index + 1}, does it describe something that fits `keep`?")),
        ];
        var (answer, failed) = await Ask(flight, new(state, questions), cancellationToken);

        if (failed is not null || answer is null)
        {
            return failed ?? End(flight, PilotEnd.Stuck, NoModelSentence);
        }

        for (var index = 0; index < lines.Count; index++)
        {
            // A line the model left unanswered was not judged, so it is the bot's to judge and is not dropped.
            var name = $"{KeepQuestion}{index + 1}";
            var fits = answer.Answers.ContainsKey(name) ? Yes(answer, name) : (options.Keep + options.Drop) / 2;

            if (fits >= options.Keep && flight.Collected.Count < PilotCollect.MaxKept)
            {
                flight.Collected.Add(lines[index]);
            }
            else if (fits > options.Drop && fits < options.Keep && flight.Unsure.Count < PilotCollect.MaxKept)
            {
                flight.Unsure.Add(lines[index]);
            }
        }

        return null;
    }

    /// <summary>
    /// Scrolls the window down one screen, as the tool gate allows a scroll, and keeps the screen the scroll brought
    /// back where the computer can send one. Null when the window was scrolled.
    /// </summary>
    private async Task<PilotOutcome?> Onward(Flight flight, CancellationToken cancellationToken)
    {
        if (Spent(flight) is { } spent)
        {
            return spent;
        }

        if (!flight.Allowed.Contains(PilotVerb.ScrollDown))
        {
            return End(flight, PilotEnd.NeedsPlanner, "This bot was not given the scroll a step that collects needs.");
        }

        var window = flight.Plan.Window;
        var scroll = new PilotAction(PilotVerb.ScrollDown, window, null, null, null, null);

        if (await flight.Context.MayAct(scroll, cancellationToken) is { } held)
        {
            return End(flight, PilotEnd.NeedsPlanner, held);
        }

        var version = flight.Version;
        if (await Interrupted(flight, cancellationToken) is { } interrupted)
        {
            return interrupted;
        }

        if (flight.Version != version)
        {
            return null;
        }

        PilotAnswer? acted = null;

        if (flight.Queues)
        {
            if (await flight.Context.MayRead(window, cancellationToken) is { } unread)
            {
                return End(flight, PilotEnd.NeedsPlanner, unread);
            }

            if (await Interrupted(flight, cancellationToken) is { } stopped)
            {
                return stopped;
            }

            if (flight.Version != version)
            {
                return null;
            }

            var answer = await device.Queue!(new(window, [WireOf(scroll)], false), cancellationToken);

            if (!answer.Known)
            {
                flight.Queues = false;
            }
            else if (answer.Ran < 1 || answer.Screen.Code is ConnectorRefusalCodes.Paused
                or ConnectorRefusalCodes.NeedsPerson)
            {
                acted = new(false, answer.Screen.Refusal, answer.Screen.Code);
            }
            else
            {
                acted = new(true);
                Carry(flight, answer.Screen);
            }
        }

        if (acted is null)
        {
            acted = await device.Act(scroll, cancellationToken);

            if (acted.Done)
            {
                await Task.Delay(options.Settle, time, cancellationToken);
            }
        }

        flight.Actions++;
        return acted.Done ? null : Refused(flight, acted);
    }

    #endregion

    #region A Tick By The Tree

    /// <summary>
    /// One read of the tree, asked about until an action is taken: a step whose expectation the screen already meets
    /// moves on without another read. Null means go around again.
    /// </summary>
    private async Task<PilotOutcome?> ByTree(Flight flight, PilotScreen screen, PilotAnswer? pictured, CancellationToken cancellationToken)
    {
        while (true)
        {
            var step = flight.Step;
            var version = flight.Version;
            var (answer, failed) = await Ask(flight, TreeRequest(flight, step, screen, pictured?.Picture), cancellationToken);

            if (answer is null)
            {
                return failed;
            }

            if (await Corrected(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            if (flight.Version != version)
            {
                continue;
            }

            if (Trouble(flight, answer) is { } trouble)
            {
                return trouble;
            }

            if (Yes(answer, DoneQuestion) >= Math.Max(options.Done, flight.Plan.MinimumConfidence) && CanBeSeenDone(flight))
            {
                if (flight.RecoveringAt == flight.Index && step.RecoveryExpect is not null)
                {
                    flight.RecoveringAt = -1;
                    flight.LastSignature = null;
                    continue;
                }

                if (await Advance(flight, cancellationToken) is { } finished)
                {
                    return finished;
                }

                if (flight.Step.Move is not null && flight.Queues)
                {
                    return null;
                }

                continue;
            }

            var verb = Verb(flight, step, answer);
            var picked = Strong(flight, answer, TargetQuestion, options.Target) is { } label ? screen.Find(label) : null;

            if (verb.Ended is not null)
            {
                return verb.Ended;
            }

            // A click and typing each need an element: text typed at whatever holds the focus could land anywhere.
            if (verb.Verb is not { } chosen || (picked is null && chosen is PilotVerb.Click or PilotVerb.Type or PilotVerb.Hold))
            {
                return await BySight(flight, "No element of the tree was a sure match.", pictured, cancellationToken);
            }

            var action = new PilotAction(chosen, flight.Plan.Window, picked?.Element, null, null, verb.Text)
            {
                HoldMs = chosen is PilotVerb.Hold ? HoldDuration(step) : 0,
            };
            var ahead = chosen is PilotVerb.Wait or PilotVerb.Hold ? [] : Ahead(flight, answer, screen);
            var signature = chosen is PilotVerb.Hold && pictured is not null ? null : screen.Text;
            return await Perform(
                flight, action, picked is null ? string.Empty : $" \"{picked.Line}\"", signature, cancellationToken, ahead);
        }
    }

    private DecisionRequest TreeRequest(Flight flight, PilotStep step, PilotScreen screen, DecisionPicture? picture)
    {
        var state = State(flight, step);
        state["screen"] = screen.Text;
        var evidence = picture is null ? "`screen`" : $"`screen` and `{PictureName}`";
        List<DecisionQuestion> questions =
        [
            new(DoneQuestion, $"Using {evidence}, is this already true: `expect`?"),
            new(LostQuestion, "Is `screen` a place from which neither `step` nor `goal` can be carried out, such as another app or an unrelated page?"),
            new(BlockedQuestion, "Does `screen` show something that must be dealt with before `step`, such as a sign-in form, a captcha, a permission prompt or an error message?"),
            new(RiskyQuestion, $"Could the next action for `step` using {evidence} write persistent data, send, pay, buy, delete, submit, publish or change permissions?"),
            new(TargetQuestion, "Which element of `screen`, named by the label in square brackets at the start of its line, is acted on next to carry out `step`? Answer none when no element fits.")
            {
                Choices = [.. screen.Candidates.Select(candidate => candidate.Label), PilotScreen.NoneLabel],
            },
            .. ActionQuestions(flight, step, "screen"),
        ];

        foreach (var (later, number) in Later(flight))
        {
            state[$"step{number}"] = Bound(flight.Context.Redact(later.Intent), PilotPlan.MaxStepCharacters);
            questions.Add(new($"{TargetQuestion}{number}", $"Once `step` is done, which element of `screen` is acted on to carry out `step{number}`? Answer none when its control is not on `screen` now.")
            {
                Choices = [.. screen.Candidates.Select(candidate => candidate.Label), PilotScreen.NoneLabel],
            });
            questions.Add(new($"{RiskyQuestion}{number}", $"Could the next action for `step{number}` write persistent data, send, pay, buy, delete, submit, publish or change permissions?"));
            questions.Add(new($"{VerbQuestion}{number}", $"What single action carries out `step{number}`? Answer other when it is none of these.")
            {
                Choices = [.. flight.Allowed.Where(verb => verb is not PilotVerb.Hold && (verb is not PilotVerb.Type || later.Inputs.Count > 0)).Order().Select(NameOf), OtherVerb],
            });

            if (later.Inputs.Count > 0)
            {
                state[$"inputs{number}"] = Bound(flight.Context.Redact(string.Join('\n', later.Inputs.Select(input => $"{input.Key}: {input.Value}"))), MaxStateCharacters);
                questions.Add(new($"{InputQuestion}{number}", $"Which entry of `inputs{number}` is typed to carry out `step{number}`? Answer none when none is.")
                {
                    Choices = [.. later.Inputs.Keys, PilotScreen.NoneLabel],
                });
            }
        }

        return new(state, questions)
        {
            Pictures = picture is null
                ? []
                : new Dictionary<string, DecisionPicture>(StringComparer.Ordinal) { [PictureName] = picture },
        };
    }

    /// <summary>
    /// The steps after this one that the same request asks about, numbered from two: those the decision model picks
    /// for, up to a step marked commit or one the bot's model wrote exactly.
    /// </summary>
    private IEnumerable<(PilotStep Step, int Number)> Later(Flight flight)
    {
        if (!flight.Queues || flight.RecoveringAt == flight.Index || HoldDuration(flight.Step) > 0)
        {
            yield break;
        }

        for (var ahead = 1; ahead <= options.Ahead && flight.Index + ahead < flight.Steps.Count; ahead++)
        {
            var step = flight.Steps[flight.Index + ahead];

            if (RequiresPlanner(step) || step.Move is not null || step.Collect is not null || step.Hint is not null || step.HoldMs is not null)
            {
                yield break;
            }

            yield return (step, ahead + 1);
        }
    }

    /// <summary>
    /// The later steps to send with this one: each whose control the decision model is sure is on the screen now and
    /// whose action it is sure of, in order, up to the first it is not sure of. Such a step names its control by the
    /// quoted name on its line, which the computer finds again when the step fires, so a screen that changed in
    /// between ends the batch and nothing is touched by an id that grew old.
    /// </summary>
    private List<(PilotStep Step, LocalScreenQueueStep Wire, string Line)> Ahead(Flight flight, DecisionAnswer answer, PilotScreen screen)
    {
        List<(PilotStep Step, LocalScreenQueueStep Wire, string Line)> ahead = [];

        foreach (var (step, number) in Later(flight))
        {
            if (!ConfidentRoutine(answer, $"{RiskyQuestion}{number}")
                || Strong(flight, answer, $"{TargetQuestion}{number}", options.AheadTarget) is not { } label
                || screen.Find(label) is not { } picked
                || QuotedName().Match(picked.Line) is not { Success: true } quoted
                || screen.Candidates.Count(candidate => candidate.Line.Contains(quoted.Value, StringComparison.OrdinalIgnoreCase)) != 1
                || Strong(flight, answer, $"{VerbQuestion}{number}", options.Verb) is not { } name
                || flight.Allowed.Where(verb => NameOf(verb) == name).Cast<PilotVerb?>().FirstOrDefault() is not { } verb)
            {
                break;
            }

            // With its quotes, so the computer takes only a control named exactly this and never one whose name holds it.
            var on = quoted.Value;
            LocalScreenQueueStep? wire = verb switch
            {
                PilotVerb.Click => new(ScreenQueueActions.Click) { On = on, Button = "left" },
                PilotVerb.Type when Strong(flight, answer, $"{InputQuestion}{number}", options.Verb) is { } input && step.Inputs.TryGetValue(input, out var text)
                    => new(ScreenQueueActions.Type) { On = on, Text = text },
                _ => null,
            };

            if (wire is null)
            {
                break;
            }

            ahead.Add((step, wire with { WaitMs = AheadWaitMs }, $"{step.Id}: {name} {on}"));
        }

        return ahead;
    }

    [GeneratedRegex("\"([^\"\\[\\]]{2,118})\"", RegexOptions.CultureInvariant)]
    private static partial Regex QuotedName();

    #endregion

    #region A Tick By Sight

    /// <summary>
    /// One picture of the window, for a screen whose tree does not name what the step needs: a game, a drawing, an
    /// app that draws its own controls. The decision model says whether the step's control is in the picture and
    /// where; code clicks the middle of that place. Without a model that reads pictures the fast lane says so.
    /// </summary>
    private async Task<PilotOutcome?> BySight(Flight flight, string why, PilotAnswer? pictured, CancellationToken cancellationToken)
    {
        if (flight.Model is not { ReadsPictures: true })
        {
            return End(flight, PilotEnd.Stuck, $"{why} {NoSightSentence}");
        }

        // A picture the last batch brought back was asked for, and allowed, when that batch was sent.
        if (pictured is null && await flight.Context.MayLook(flight.Plan.Window, cancellationToken) is { } held)
        {
            return End(flight, PilotEnd.NeedsPlanner, held);
        }

        var look = pictured ?? await device.Look(flight.Plan.Window, cancellationToken);
        flight.Looked = true;

        if (!look.Done || look.Picture is null || look.Width < 1 || look.Height < 1)
        {
            return look.Done ? End(flight, PilotEnd.Stuck, $"{why} The computer sent no picture.") : Refused(flight, look);
        }

        flight.Picture = look.Picture;
        StartWatching(flight);

        while (true)
        {
            var step = flight.Step;
            var version = flight.Version;
            var (answer, failed) = await Ask(flight, SightRequest(flight, step, look.Picture), cancellationToken);

            if (answer is null)
            {
                return failed;
            }

            if (await Corrected(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            if (flight.Version != version)
            {
                continue;
            }

            if (Trouble(flight, answer) is { } trouble)
            {
                return trouble;
            }

            if (Yes(answer, DoneQuestion) >= Math.Max(options.Done, flight.Plan.MinimumConfidence) && CanBeSeenDone(flight))
            {
                if (flight.RecoveringAt == flight.Index && step.RecoveryExpect is not null)
                {
                    flight.RecoveringAt = -1;
                    flight.LastSignature = null;
                    continue;
                }

                if (await Advance(flight, cancellationToken) is { } finished)
                {
                    return finished;
                }

                if (flight.Step.Move is not null && flight.Queues)
                {
                    return null;
                }

                continue;
            }

            var verb = Verb(flight, step, answer);

            if (verb.Ended is not null)
            {
                return verb.Ended;
            }

            if (verb.Verb is not { } chosen)
            {
                return End(flight, PilotEnd.Stuck, $"{why} {ChoseNothingSentence}");
            }

            var place = Yes(answer, SeenQuestion) >= Math.Max(options.Seen, flight.Plan.MinimumConfidence) ? Place(flight, answer, look) : null;

            if (place is null && chosen is PilotVerb.Click or PilotVerb.Type or PilotVerb.Hold)
            {
                return End(flight, PilotEnd.Stuck, $"{why} The picture did not show a sure place for step {step.Id}.");
            }

            return await PerformBySight(flight, chosen, verb.Text, place, cancellationToken);
        }
    }

    private async Task<PilotOutcome?> PerformBySight(
        Flight flight,
        PilotVerb verb,
        string? text,
        (int X, int Y)? place,
        CancellationToken cancellationToken)
    {
        var window = flight.Plan.Window;
        var at = place is { } point ? $" at {point.X},{point.Y}" : string.Empty;

        // Typing by sight has no element to name, so the place is clicked first and the text follows the focus.
        if (verb is PilotVerb.Type && place is { } field)
        {
            var version = flight.Version;
            var clicked = await Perform(
                flight, new(PilotVerb.Click, window, null, field.X, field.Y, null), at, null, cancellationToken);

            if (clicked is not null)
            {
                return clicked;
            }

            if (await Corrected(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            if (flight.Version != version)
            {
                return null;
            }
        }

        var positioned = verb is PilotVerb.Click or PilotVerb.Hold;
        var action = new PilotAction(verb, window, null, positioned ? place?.X : null, positioned ? place?.Y : null, text)
        {
            HoldMs = verb is PilotVerb.Hold ? HoldDuration(flight.Step) : 0,
        };
        return await Perform(flight, action, positioned ? at : string.Empty, null, cancellationToken);
    }

    private DecisionRequest SightRequest(Flight flight, PilotStep step, DecisionPicture picture)
    {
        var state = State(flight, step);
        var find = flight.RecoveringAt == flight.Index
            ? state["step"]
            : Bound(flight.Context.Redact(step.Find ?? step.Intent), PilotPlan.MaxStepCharacters);
        state["find"] = find;
        if (flight.Screen is { Length: > 0 } tree)
        {
            state["screen"] = tree;
        }

        var target = step.HoldMs is not null
            ? "the control to act on next for `step` (use `find` for visual hints)"
            : "`find`";
        List<DecisionQuestion> questions =
        [
            new(DoneQuestion, $"Looking only at `{PictureName}`, is this already true: `expect`?"),
            new(LostQuestion, $"Does `{PictureName}` show a place from which neither `step` nor `goal` can be carried out, such as another app or an unrelated page?"),
            new(BlockedQuestion, $"Does `{PictureName}` show something that must be dealt with before `step`, such as a sign-in form, a captcha, a permission prompt or an error message?"),
            new(RiskyQuestion, $"Could the next action for `step` on `{PictureName}` write persistent data, send, pay, buy, delete, submit, publish or change permissions?"),
            new(SeenQuestion, $"Is {target} visible in `{PictureName}`?"),
            flight.Model!.LocatesInPictures
                ? new(SpotQuestion, $"{(step.HoldMs is null ? find : target)} in `{PictureName}`") { Locate = true }
                : new(SpotQuestion, GridQuestion(target)) { Choices = [.. Cells(GridSide), PilotScreen.NoneLabel] },
            .. ActionQuestions(flight, step, PictureName),
        ];
        return new(state, questions)
        {
            Pictures = new Dictionary<string, DecisionPicture>(StringComparer.Ordinal) { [PictureName] = picture },
        };
    }

    private string GridQuestion(string target) =>
        $"`{PictureName}` is divided into a grid of {GridSide} columns, lettered A to {(char)('A' + GridSide - 1)} from the left, and {GridSide} rows, numbered 1 to {GridSide} from the top. Which cell holds the middle of {target}? Answer none when it is not in the picture.";

    /// <summary>
    /// The point to click, in the picture's own pixels: the middle of the box a provider that locates gave, or of
    /// the grid cell another provider chose. A box with too little confidence, or a cell without a clear lead, is no
    /// place at all.
    /// </summary>
    private (int X, int Y)? Place(Flight flight, DecisionAnswer answer, PilotAnswer look)
    {
        if (!answer.Answers.TryGetValue(SpotQuestion, out var spot))
        {
            return null;
        }

        if (flight.Model!.LocatesInPictures)
        {
            return spot.Box is { } box && (box.Confidence ?? 1) >= Math.Max(options.Box, flight.Plan.MinimumConfidence)
                ? Point((box.Left + box.Right) / 2, (box.Top + box.Bottom) / 2, look)
                : null;
        }

        var cell = Cells(GridSide).ToList().IndexOf(Strong(flight, answer, SpotQuestion, options.Target) ?? string.Empty);
        return cell < 0
            ? null
            : Point(((cell % GridSide) + 0.5) / GridSide, ((cell / GridSide) + 0.5) / GridSide, look);
    }

    private static (int X, int Y)? Point(double across, double down, PilotAnswer look) =>
        double.IsFinite(across) && double.IsFinite(down) && across is >= 0 and <= 1 && down is >= 0 and <= 1
            ? (Math.Clamp((int)Math.Round(across * look.Width), 0, look.Width - 1),
                Math.Clamp((int)Math.Round(down * look.Height), 0, look.Height - 1))
            : null;

    #endregion

    #region Questions And Answers

    /// <summary>
    /// The parts of a request every tick shares, each redacted and bounded. The plan is the bot's own words; the
    /// watcher's guidance is its model's; none of it comes from the screen.
    /// </summary>
    private Dictionary<string, string> State(Flight flight, PilotStep step)
    {
        var redact = flight.Context.Redact;
        var state = new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["goal"] = Bound(redact(flight.Plan.Goal), PilotPlan.MaxGoalCharacters),
            ["step"] = Bound(redact(step.Intent), PilotPlan.MaxStepCharacters),
            ["expect"] = Bound(redact(step.Expect), PilotPlan.MaxStepCharacters),
        };

        if (flight.Plan.Guidance is { } guidance)
        {
            state["plan_guidance"] = Bound(redact(guidance), PilotPlan.MaxGuidanceCharacters);
        }

        if (flight.RecoveringAt == flight.Index && step.Recovery is { } recovery)
        {
            state["step"] = Bound(redact(recovery), PilotPlan.MaxStepCharacters);
            state["original_step"] = Bound(redact(step.Intent), PilotPlan.MaxStepCharacters);
            if (step.RecoveryExpect is { } checkpoint)
            {
                state["expect"] = Bound(redact(checkpoint), PilotPlan.MaxStepCharacters);
            }
        }

        if (flight.RecoveringAt != flight.Index && step.Hint is { } hint)
        {
            state["hint"] = Bound(redact(hint), PilotPlan.MaxStepCharacters);
        }

        if (flight.Guidance is not null)
        {
            state["guidance"] = Bound(redact(flight.Guidance), PilotPlan.MaxStepCharacters);
        }

        if (step.Inputs.Count > 0)
        {
            state["inputs"] = Bound(redact(string.Join('\n', step.Inputs.Select(input => $"{input.Key}: {input.Value}"))), MaxStateCharacters);
        }

        if (flight.Recent.Count > 0)
        {
            state["recent"] = Bound(redact(string.Join('\n', flight.Recent)), MaxStateCharacters);
        }

        return state;
    }

    /// <summary>
    /// Which action, and for typing which text. Only verbs the tool gate allows are choices, with <c>other</c> so a
    /// model that wants an action it was not offered can say so and not be pushed into a wrong one.
    /// </summary>
    private static IEnumerable<DecisionQuestion> ActionQuestions(Flight flight, PilotStep step, string screen)
    {
        var verbs = flight.Allowed
            .Where(verb => OfferedFor(flight, step, verb))
            .Order()
            .Select(NameOf)
            .ToList();
        var recent = flight.Recent.Count > 0 ? " `recent` lists what was just done." : string.Empty;
        var hold = verbs.Contains(NameOf(PilotVerb.Hold), StringComparer.Ordinal)
            ? $" Choose hold to press the selected control for {HoldDuration(step)} ms, then read the result. Choose wait to leave it released."
            : string.Empty;

        yield return new(VerbQuestion, $"What is the next single action that carries out `step` on `{screen}`?{recent}{hold} Answer other when it is none of these.")
        {
            Choices = [.. verbs, NameOf(PilotVerb.Wait), OtherVerb],
        };

        if (step.Inputs.Count > 0)
        {
            yield return new(InputQuestion, "Which entry of `inputs` is typed next to carry out `step`? Answer none when none is.")
            {
                Choices = [.. step.Inputs.Keys, PilotScreen.NoneLabel],
            };
        }
    }

    private static bool OfferedFor(Flight flight, PilotStep step, PilotVerb verb)
    {
        var exactHold = step.Move?.Do is PilotMoves.Hold or PilotMoves.LongPress;
        if (exactHold && flight.RecoveringAt != flight.Index)
        {
            return verb is PilotVerb.Hold && flight.Queues;
        }

        return verb switch
        {
            PilotVerb.Hold => flight.Queues && step.HoldMs is not null,
            PilotVerb.Type => step.Inputs.Count > 0,
            _ => true,
        };
    }

    private static int HoldDuration(PilotStep step) => step.Move?.Do switch
    {
        PilotMoves.Hold or PilotMoves.LongPress => step.Move.Ms ?? PilotMoves.LongPressMs,
        _ => step.HoldMs ?? 0,
    };

    /// <summary>The screen is outside the plan, something covers the task, or the step would do what cannot be undone.</summary>
    private PilotOutcome? Trouble(Flight flight, DecisionAnswer answer)
    {
        if (Yes(answer, RiskyQuestion) >= options.Risky)
        {
            return End(
                flight,
                PilotEnd.NeedsPlanner,
                $"Step {flight.Step.Id} may write, send, pay, delete, submit, publish or change permissions. Check the intended effect before acting.");
        }

        if (Yes(answer, BlockedQuestion) >= options.Trouble)
        {
            return End(flight, PilotEnd.Stuck, "Something on the screen has to be dealt with first: a sign-in, a prompt or an error.");
        }

        return Yes(answer, LostQuestion) >= options.Trouble
            ? End(flight, PilotEnd.Stuck, "The screen is not one the plan describes.")
            : null;
    }

    private (PilotVerb? Verb, string? Text, PilotOutcome? Ended) Verb(Flight flight, PilotStep step, DecisionAnswer answer)
    {
        var name = Strong(flight, answer, VerbQuestion, options.Verb);

        if (name is null)
        {
            return (null, null, null);
        }

        if (name == OtherVerb)
        {
            return (null, null, End(flight, PilotEnd.NeedsPlanner, $"Step {step.Id} needs an action the fast lane was not given."));
        }

        // A provider may answer with a name nobody asked about. That is no pick.
        PilotVerb[] asked = [.. flight.Allowed, PilotVerb.Wait];

        if (!asked.Any(known => NameOf(known) == name && (known is PilotVerb.Wait || OfferedFor(flight, step, known))))
        {
            return (null, null, null);
        }

        var verb = asked.First(known => NameOf(known) == name);

        if ((verb is PilotVerb.Click or PilotVerb.Type or PilotVerb.Enter or PilotVerb.Hold)
            && !ConfidentRoutine(answer, RiskyQuestion))
        {
            return (null, null, End(flight, PilotEnd.NeedsPlanner,
                $"Step {step.Id} has no reliable classification for its possible write or submit effect."));
        }

        if (verb is not PilotVerb.Type)
        {
            return (verb, null, null);
        }

        return Strong(flight, answer, InputQuestion, options.Verb) is { } input && step.Inputs.TryGetValue(input, out var text)
            ? (verb, text, null)
            : (null, null, End(flight, PilotEnd.Stuck, $"Step {step.Id}: no input was a sure match for what to type."));
    }

    private bool ConfidentRoutine(DecisionAnswer answer, string question) =>
        answer.Answers.TryGetValue(question, out var result)
        && result.Yes is { } yes
        && yes >= 0
        && yes < options.Risky;

    /// <summary>A yes or no answer's probability. A question left unanswered counts as no for done and as nothing for the rest.</summary>
    private static double Yes(DecisionAnswer answer, string question) =>
        answer.Answers.TryGetValue(question, out var result) && result.Yes is { } yes && double.IsFinite(yes) && yes is >= 0 and <= 1
            ? yes
            : 0;

    /// <summary>
    /// The choice picked, when it is picked clearly: its probability reaches <paramref name="floor"/> and leads the
    /// next by the margin. A provider's own confidence says how peaked its answer is, not whether it is right, so
    /// the probabilities are read here and nothing else. None is not a pick.
    /// </summary>
    private string? Strong(Flight flight, DecisionAnswer answer, string question, double floor)
    {
        if (!answer.Answers.TryGetValue(question, out var result) || result.Choices.Count == 0)
        {
            return null;
        }

        var ranked = result.Choices
            .Where(choice => double.IsFinite(choice.Value))
            .OrderByDescending(choice => choice.Value)
            .ThenBy(choice => choice.Key, StringComparer.Ordinal)
            .Take(2)
            .ToList();

        return ranked.Count > 0
            && ranked[0].Key != PilotScreen.NoneLabel
            && ranked[0].Value >= Math.Max(floor, flight.Plan.MinimumConfidence)
            && ranked[0].Value - (ranked.Count > 1 ? ranked[1].Value : 0) >= options.Margin
                ? ranked[0].Key
                : null;
    }

    /// <summary>
    /// One request, bounded in time, with what it used recorded. A rate limit is waited out once when the wait is
    /// short. Any other failure ends the fast lane in the provider's mapped words: nothing is guessed.
    /// </summary>
    private async Task<(DecisionAnswer? Answer, PilotOutcome? Failed)> Ask(Flight flight, DecisionRequest request, CancellationToken cancellationToken)
    {
        for (var attempt = 0; ; attempt++)
        {
            using var timeout = new CancellationTokenSource(options.DecisionTimeout, time);
            using var linked = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken, timeout.Token);

            try
            {
                flight.Calls++;
                var started = time.GetTimestamp();
                var answer = await flight.Model!.Client.Decide(request, linked.Token).WaitAsync(linked.Token);
                flight.DecisionTime += time.GetElapsedTime(started);
                await flight.Context.RecordUsage(flight.Model, Math.Max(0, answer.InputTokens));
                return (answer, null);
            }
            // The timeout is this method's own, and the sentence says all the cancellation could.
#pragma warning disable DRV0005
            catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
            {
                return (null, End(flight, PilotEnd.Stuck, $"The decision model took longer than {options.DecisionTimeout.TotalSeconds:0} seconds."));
            }
            // The provider asked for a short wait: wait once and ask again.
            catch (ModelProviderException limited) when (attempt == 0 && limited.RetryAfter is { } wait && wait <= options.MaxRetryWait)
            {
                await Task.Delay(wait, time, cancellationToken);
            }
#pragma warning restore DRV0005
            catch (ModelProviderException failure)
            {
                logger.LogWarning("A fast lane decision failed at the provider: {Failure}", failure.Failure);
                return (null, End(flight, PilotEnd.Stuck, failure.Message));
            }
            catch (Exception exception) when (exception is not OperationCanceledException)
            {
                logger.LogWarning("A fast lane decision failed: {ExceptionType}", exception.GetType().Name);
                return (null, End(flight, PilotEnd.Stuck, "The decision model could not be used."));
            }
        }
    }

    #endregion

    #region Acting

    /// <summary>
    /// Sends one action to the computer, which checks it as it checks a single screen tool's. The same action on a
    /// screen that did not change is not repeated forever. Null means the action was done.
    /// </summary>
    private async Task<PilotOutcome?> Perform(
        Flight flight,
        PilotAction action,
        string on,
        string? screen,
        CancellationToken cancellationToken,
        List<(PilotStep Step, LocalScreenQueueStep Wire, string Line)>? ahead = null)
    {
        if (Spent(flight) is { } spent)
        {
            return spent;
        }

        if (flight.StepActions >= options.StepActions)
        {
            return End(flight, PilotEnd.Stuck, $"Step {flight.Step.Id} took {options.StepActions} actions without its expectation coming true.");
        }

        var line = $"{flight.Step.Id}: {NameOf(action.Verb)}{on}";
        var signature = $"{line}\n{screen}";
        flight.Repeats = signature == flight.LastSignature ? flight.Repeats + 1 : 1;
        flight.LastSignature = signature;

        if (flight.Repeats >= options.Repeats && screen is not null)
        {
            return End(flight, PilotEnd.Stuck, $"The same action changed nothing {options.Repeats} times: {NameOf(action.Verb)}{on}.");
        }

        var wire = action.Verb is PilotVerb.Wait ? null : WireOf(action);
        var held = action.Verb switch
        {
            PilotVerb.Hold => await flight.Context.MayStep(action.Window, wire!, cancellationToken),
            PilotVerb.Wait => null,
            _ => await flight.Context.MayAct(action, cancellationToken),
        };
        if (held is not null)
        {
            return End(flight, PilotEnd.NeedsPlanner, held);
        }

        var version = flight.Version;
        (PilotAnswer? Acted, PilotOutcome? Ended, List<string> Ahead) batched = action.Verb is PilotVerb.Wait || !flight.Queues
            ? (null, null, [])
            : await Batched(flight, action, wire!, ahead ?? [], cancellationToken);

        if (batched.Ended is not null)
        {
            return batched.Ended;
        }

        if (flight.Version != version)
        {
            return null;
        }

        if (action.Verb is PilotVerb.Hold && batched.Acted is null)
        {
            return End(flight, PilotEnd.NeedsPlanner, "This device did not accept the sustained touch job.");
        }

        if (batched.Acted is null)
        {
            if (await Interrupted(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            if (flight.Version != version)
            {
                return null;
            }
        }

        var acted = action.Verb is PilotVerb.Wait
            ? new PilotAnswer(true)
            : batched.Acted ?? await device.Act(action, cancellationToken);
        flight.Actions++;
        flight.StepActions++;

        if (!acted.Done)
        {
            return Refused(flight, acted);
        }

        await Say(flight, line);

        for (var sent = 0; sent < batched.Ahead.Count; sent++)
        {
            flight.Actions++;
            flight.SentAhead[flight.Index + sent + 1] = 1;
            await Say(flight, batched.Ahead[sent]);
        }

        if (flight.Stopped is { } stopped)
        {
            // The person paused the screen, or the computer needs them, at a later step of the same job.
            flight.Stopped = null;
            return Refused(flight, stopped);
        }

        if (batched.Acted is null)
        {
            await Task.Delay(options.Settle, time, cancellationToken);
        }
        else
        {
            StartWatching(flight);
        }
        return null;
    }

    /// <summary>
    /// The action, and the later steps picked with it, as one job that also brings the screen back, so a tick is one
    /// trip to the computer and not an action and then a read. <c>Acted</c> is null for a computer too old to know
    /// the job, which is then asked the old way. The gate has answered for the action already; here it answers for
    /// the read the job ends with and for each later step.
    /// </summary>
    private async Task<(PilotAnswer? Acted, PilotOutcome? Ended, List<string> Ahead)> Batched(
        Flight flight,
        PilotAction action,
        LocalScreenQueueStep first,
        List<(PilotStep Step, LocalScreenQueueStep Wire, string Line)> ahead,
        CancellationToken cancellationToken)
    {
        var window = flight.Plan.Window;
        var needsPicture = action.X is not null;
        if (await flight.Context.MayRead(window, cancellationToken) is { } unread)
        {
            return (null, End(flight, PilotEnd.NeedsPlanner, unread), []);
        }

        var picture = needsPicture || flight.Model is { ReadsPictures: true };
        if (picture && await flight.Context.MayLook(window, cancellationToken) is { } heldPicture)
        {
            if (needsPicture)
            {
                return (null, End(flight, PilotEnd.NeedsPlanner, heldPicture), []);
            }

            picture = false;
        }

        List<LocalScreenQueueStep> steps = [first];
        List<string> lines = [];
        var room = Math.Min(ahead.Count, flight.MaxActions - flight.Actions - 1);

        foreach (var (_, wire, line) in needsPicture ? [] : ahead.Take(Math.Max(0, room)))
        {
            if (await flight.Context.MayStep(window, wire, cancellationToken) is not null)
            {
                break;
            }

            steps.Add(wire);
            lines.Add(line);
        }

        var version = flight.Version;
        if (await Interrupted(flight, cancellationToken) is { } interrupted)
        {
            return (null, interrupted, []);
        }

        if (flight.Version != version)
        {
            return (null, null, []);
        }

        if (action.Verb is PilotVerb.Hold
            && time.GetElapsedTime(flight.Started) + TimeSpan.FromMilliseconds(action.HoldMs)
                > TimeSpan.FromSeconds(flight.MaxSeconds))
        {
            return (null, End(flight, PilotEnd.Budget, "The next hold would outlast the plan's time limit."), []);
        }

        var batch = new PilotBatch(window, steps, picture) { ReadImmediately = action.Verb is PilotVerb.Hold };
        var answer = await device.Queue!(batch, cancellationToken);

        if (!answer.Known)
        {
            flight.Queues = false;
            return action.Verb is PilotVerb.Hold
                ? (null, End(flight, PilotEnd.NeedsPlanner,
                    answer.Screen.Refusal ?? "The connector refused sustained touch."), [])
                : (null, null, []);
        }

        if (answer.Ran < 1)
        {
            return (new(false, answer.Screen.Refusal, answer.Screen.Code), null, []);
        }

        flight.Stopped = answer.Screen.Code is ConnectorRefusalCodes.Paused or ConnectorRefusalCodes.NeedsPerson ? answer.Screen : null;
        Carry(flight, answer.Screen);
        flight.Looked |= answer.Screen.Picture is not null;
        return (new(true), null, [.. lines.Take(Math.Clamp(answer.Ran - 1, 0, lines.Count))]);
    }

    internal static LocalScreenQueueStep WireOf(PilotAction action) =>
        action.Verb switch
        {
            PilotVerb.Click => new(ScreenQueueActions.Click) { Element = action.Element, X = action.X, Y = action.Y, Button = "left" },
            PilotVerb.Hold => new(ScreenQueueActions.Touch)
            {
                Strokes = [new([new(action.Element, null, action.X, action.Y)], action.HoldMs)],
            },
            PilotVerb.Type => new(ScreenQueueActions.Type) { Element = action.Element, Text = action.Text },
            PilotVerb.Enter => new(ScreenQueueActions.Key) { Keys = ["enter"] },
            _ => new(ScreenQueueActions.Scroll)
            {
                Element = action.Element,
                Direction = action.Verb is PilotVerb.ScrollUp ? "up" : "down",
                Amount = ScrollClicks,
            },
        };

    /// <summary>The computer's own refusal, as the reason it stands for. Its sentence goes to the bot's model as it is.</summary>
    private PilotOutcome Refused(Flight flight, PilotAnswer answer) =>
        End(
            flight,
            answer.Code switch
            {
                ConnectorRefusalCodes.Paused => PilotEnd.PersonTookOver,
                ConnectorRefusalCodes.NeedsPerson => PilotEnd.NeedsPerson,
                _ => PilotEnd.Stuck,
            },
            answer.Refusal ?? "The computer could not do that.");

    private async Task Say(Flight flight, string line)
    {
        var said = Bound(flight.Context.Redact(line), PilotScreen.MaxLineCharacters);
        flight.Trace.Add(said);
        flight.Recent.Enqueue(said);

        while (flight.Recent.Count > RecentActions)
        {
            flight.Recent.Dequeue();
        }

        await flight.Context.Say(said);
    }

    #endregion

    #region The Watcher

    /// <summary>
    /// Asks the bot's own model to look over the trace, without waiting for it, every few actions.
    /// One look at a time. The fast lane keeps going while it thinks.
    /// </summary>
    private void StartWatching(Flight flight)
    {
        if (flight.Context.Watch is not { } watch
            || flight.Watching is not null
            || flight.Index >= flight.Steps.Count
            || flight.Trace.Count == 0
            || options.WatchEvery < 1
            || flight.Actions - flight.WatchedAt < options.WatchEvery)
        {
            return;
        }

        var state = new PilotWatchState(
            flight.Plan.Goal, [.. flight.Steps.Skip(flight.Index)], [.. flight.Trace], flight.Screen ?? string.Empty)
        {
            Guidance = flight.Plan.Guidance,
            Picture = flight.Picture,
        };
        flight.Trace.Clear();
        flight.WatchedAt = flight.Actions;
        flight.Watching = (Watched(watch, state, flight.WatchToken), flight.Index, flight.Version);
    }

    private async Task<PilotCorrection?> Watched(
        Func<PilotWatchState, CancellationToken, Task<PilotCorrection?>> watch,
        PilotWatchState state,
        CancellationToken cancellationToken)
    {
        try
        {
            return await watch(state, cancellationToken).WaitAsync(cancellationToken);
        }
        catch (Exception exception)
        {
            // The watcher is advice. Without it the fast lane goes on by its thresholds alone.
            logger.LogInformation("The fast lane's watcher gave no answer: {ExceptionType}", exception.GetType().Name);
            return null;
        }
    }

    /// <summary>
    /// Takes the watcher's answer when one is ready. A stop is taken whenever it arrives. A correction about a step
    /// the fast lane has since left, or about steps that were replaced meanwhile, is dropped. The watcher reads the
    /// screen, which is text from anywhere, so a correction may re-aim the steps and may not bring text to type: a
    /// step of it may carry only texts the bot's own plan already carried, and anything else ends the fast lane.
    /// </summary>
    private async Task<PilotOutcome?> Corrected(Flight flight, CancellationToken cancellationToken)
    {
        if (flight.Watching is not { Answer.IsCompleted: true } watching)
        {
            return null;
        }

        flight.Watching = null;
        var correction = await watching.Answer;

        if (correction is null || correction.Verdict is PilotVerdict.Continue)
        {
            return null;
        }

        if (correction.Verdict is PilotVerdict.Stop)
        {
            return End(flight, PilotEnd.NeedsPlanner, correction.Guidance ?? StoppedByWatcherSentence);
        }

        if (watching.Index != flight.Index || watching.Version != flight.Version)
        {
            return null;
        }

        var written = flight.Plan.Steps.SelectMany(step => step.Inputs.Values).ToHashSet(StringComparer.Ordinal);

        if (correction.Steps.Any(step => step.Move is not null))
        {
            return End(flight, PilotEnd.NeedsPlanner, "The watcher proposed exact moves. Review them before acting.");
        }

        if (correction.Steps.Any(step => step.Inputs.Values.Any(text => !written.Contains(text))))
        {
            return End(flight, PilotEnd.NeedsPlanner, NewTextSentence);
        }

        flight.Guidance = correction.Guidance;
        if (correction.Steps.Count == 0)
        {
            return null;
        }

        // Keep the planner's commit boundary while the watcher re-aims the routine steps before it.
        flight.Steps =
        [
            .. flight.Steps.Take(flight.Index),
            .. correction.Steps,
            .. flight.Steps.Skip(flight.Index).SkipWhile(step => !RequiresPlanner(step)),
        ];
        flight.Version++;
        flight.RecoveringAt = -1;
        flight.RecoveryTriedAt = -1;
        flight.LastSignature = null;
        foreach (var index in flight.SentAhead.Keys.Where(index => index >= flight.Index).ToArray())
        {
            flight.SentAhead.Remove(index);
        }

        await Say(flight, $"watcher: {correction.Guidance ?? "the plan was corrected"}");
        foreach (var step in correction.Steps)
        {
            await Say(flight, $"watcher: {step.Id}: {step.Intent}");
        }

        return await AtBoundary(flight, cancellationToken);
    }

    #endregion

    #region Ending

    private static PilotOutcome End(Flight flight, PilotEnd reason, string note) =>
        new(reason, flight.Index < flight.Steps.Count ? flight.Step.Id : null, flight.StepsDone, flight.Actions, note);

    private PilotOutcome Finished(Flight flight, PilotOutcome outcome) =>
        outcome with
        {
            Screen = flight.Screen,
            ElapsedMs = (long)time.GetElapsedTime(flight.Started).TotalMilliseconds,
            DecisionCalls = flight.Calls,
            DecisionMs = (long)flight.DecisionTime.TotalMilliseconds,
            Collected = [.. flight.Collected],
            Unsure = [.. flight.Unsure],
            Looked = flight.Looked,
        };

    private static string Bound(string text, int limit) =>
        text.Length <= limit ? text : $"{text[..(limit - Cut.Length)]}{Cut}";

    #endregion

    #region Nested Types

    /// <summary>Where one run of the fast lane is. It lives for that run and is touched by its loop alone.</summary>
    private sealed class Flight(PilotPlan plan, PilotContext context, long started, bool queues, CancellationToken watchToken)
    {
        #region Properties

        public PilotPlan Plan { get; } = plan;

        public PilotContext Context { get; } = context;

        public long Started { get; } = started;

        public CancellationToken WatchToken { get; } = watchToken;

        public int MaxActions { get; } = Math.Max(1, Math.Min(plan.Actions ?? int.MaxValue, context.MaxActions));

        public int MaxSeconds { get; } = Math.Max(1, Math.Min(plan.Seconds ?? int.MaxValue, context.MaxSeconds));

        public IReadOnlyList<PilotStep> Steps { get; set; } = plan.Steps;

        public int Index { get; set; }

        public PilotStep Step => Steps[Index];

        public int Version { get; set; }

        public int StepsDone { get; set; }

        public int Actions { get; set; }

        public int StepActions { get; set; }

        public int Calls { get; set; }

        public TimeSpan DecisionTime { get; set; }

        public int Repeats { get; set; }

        public string? LastSignature { get; set; }

        public string? Guidance { get; set; }

        public string? Screen { get; set; }

        public DecisionPicture? Picture { get; set; }

        public SpaceDecisionModel? Model { get; set; }

        public IReadOnlySet<PilotVerb> Allowed { get; set; } = new HashSet<PilotVerb>();

        public List<string> Trace { get; } = [];

        public Queue<string> Recent { get; } = new();

        public int WatchedAt { get; set; }

        public bool Looked { get; set; }

        /// <summary>False once the computer answered that it does not know the job that carries several actions.</summary>
        public bool Queues { get; set; } = queues;

        /// <summary>The screen the last batch brought back, for the next tick to read.</summary>
        public PilotAnswer? Next { get; set; }

        /// <summary>The exact step the computer could not carry out by itself, which the decision model picks for once.</summary>
        public int Judged { get; set; } = -1;

        public int RecoveringAt { get; set; } = -1;

        public int RecoveryTriedAt { get; set; } = -1;

        /// <summary>The lines collecting steps kept, in the order the window showed them.</summary>
        public List<string> Collected { get; } = [];

        /// <summary>The lines the decision model was not sure of.</summary>
        public List<string> Unsure { get; } = [];

        /// <summary>The steps an action was already sent for, with the step before them, and how many.</summary>
        public Dictionary<int, int> SentAhead { get; } = [];

        /// <summary>The computer's stop at a later step of a job whose first action was done: paused, or its person is needed.</summary>
        public PilotAnswer? Stopped { get; set; }

        public (Task<PilotCorrection?> Answer, int Index, int Version)? Watching { get; set; }

        #endregion
    }

    #endregion
}
