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
public sealed class ScreenPilot(PilotDevice device, PilotOptions options, TimeProvider time, ILogger logger)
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

    private const string Cut = "[cut]";

    private const string DoneQuestion = "done";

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
        var flight = new Flight(plan, context, time.GetTimestamp(), watching.Token);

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
        if (await AtBoundary(flight, cancellationToken) is { } unable)
        {
            return unable;
        }

        while (true)
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (await Interrupted(flight, cancellationToken) is { } interrupted)
            {
                return interrupted;
            }

            if (await flight.Context.MayRead(flight.Plan.Window, cancellationToken) is { } held)
            {
                return End(flight, PilotEnd.NeedsPlanner, held);
            }

            var read = await device.ReadTree(flight.Plan.Window, cancellationToken);
            var screen = read.Done ? PilotScreen.Read(read.Tree, flight.Context.Redact) : null;
            flight.Screen = screen?.Text ?? flight.Screen;

            var ended = screen is { Candidates.Count: > 0 }
                ? await ByTree(flight, screen, cancellationToken)
                : read.Done || read.Code == ConnectorRefusalCodes.NoTree
                    ? await BySight(flight, "The window's tree names no element.", cancellationToken)
                    : Refused(flight, read);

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

        if (flight.Step.Commit)
        {
            return End(
                flight,
                PilotEnd.NeedsPlanner,
                $"Step {flight.Step.Id} is marked commit. Do it with an ordinary screen tool, then go on.");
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
        flight.StepActions = 0;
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
        return await AtBoundary(flight, cancellationToken);
    }

    #endregion

    #region A Tick By The Tree

    /// <summary>
    /// One read of the tree, asked about until an action is taken: a step whose expectation the screen already meets
    /// moves on without another read. Null means go around again.
    /// </summary>
    private async Task<PilotOutcome?> ByTree(Flight flight, PilotScreen screen, CancellationToken cancellationToken)
    {
        while (true)
        {
            var step = flight.Step;
            var (answer, failed) = await Ask(flight, TreeRequest(flight, step, screen), cancellationToken);

            if (answer is null)
            {
                return failed;
            }

            if (Trouble(flight, answer) is { } trouble)
            {
                return trouble;
            }

            if (Yes(answer, DoneQuestion) >= options.Done)
            {
                if (await Advance(flight, cancellationToken) is { } finished)
                {
                    return finished;
                }

                continue;
            }

            var verb = Verb(flight, step, answer);
            var picked = Strong(answer, TargetQuestion, options.Target) is { } label ? screen.Find(label) : null;

            if (verb.Ended is not null)
            {
                return verb.Ended;
            }

            // A click and typing each need an element: text typed at whatever holds the focus could land anywhere.
            if (verb.Verb is not { } chosen || (picked is null && chosen is PilotVerb.Click or PilotVerb.Type))
            {
                return await BySight(flight, "No element of the tree was a sure match.", cancellationToken);
            }

            var action = new PilotAction(chosen, flight.Plan.Window, picked?.Element, null, null, verb.Text);
            return await Perform(flight, action, picked is null ? string.Empty : $" \"{picked.Line}\"", screen.Text, cancellationToken);
        }
    }

    private DecisionRequest TreeRequest(Flight flight, PilotStep step, PilotScreen screen)
    {
        var state = State(flight, step);
        state["screen"] = screen.Text;
        List<DecisionQuestion> questions =
        [
            new(DoneQuestion, "Reading only `screen`, is this already true: `expect`?"),
            new(LostQuestion, "Is `screen` a place from which neither `step` nor `goal` can be carried out, such as another app or an unrelated page?"),
            new(BlockedQuestion, "Does `screen` show something that must be dealt with before `step`, such as a sign-in form, a captcha, a permission prompt or an error message?"),
            new(RiskyQuestion, "Would carrying out `step` on `screen` now send a message, pay, buy, delete, submit a form or publish something?"),
            new(TargetQuestion, "Which element of `screen`, named by the label in square brackets at the start of its line, is acted on next to carry out `step`? Answer none when no element fits.")
            {
                Choices = [.. screen.Candidates.Select(candidate => candidate.Label), PilotScreen.NoneLabel],
            },
            .. ActionQuestions(flight, step, "screen"),
        ];
        return new(state, questions);
    }

    #endregion

    #region A Tick By Sight

    /// <summary>
    /// One picture of the window, for a screen whose tree does not name what the step needs: a game, a drawing, an
    /// app that draws its own controls. The decision model says whether the step's control is in the picture and
    /// where; code clicks the middle of that place. Without a model that reads pictures the fast lane says so.
    /// </summary>
    private async Task<PilotOutcome?> BySight(Flight flight, string why, CancellationToken cancellationToken)
    {
        if (flight.Model is not { ReadsPictures: true })
        {
            return End(flight, PilotEnd.Stuck, $"{why} {NoSightSentence}");
        }

        if (await flight.Context.MayLook(flight.Plan.Window, cancellationToken) is { } held)
        {
            return End(flight, PilotEnd.NeedsPlanner, held);
        }

        var look = await device.Look(flight.Plan.Window, cancellationToken);
        flight.Looked = true;

        if (!look.Done || look.Picture is null || look.Width < 1 || look.Height < 1)
        {
            return look.Done ? End(flight, PilotEnd.Stuck, $"{why} The computer sent no picture.") : Refused(flight, look);
        }

        while (true)
        {
            var step = flight.Step;
            var (answer, failed) = await Ask(flight, SightRequest(flight, step, look.Picture), cancellationToken);

            if (answer is null)
            {
                return failed;
            }

            if (Trouble(flight, answer) is { } trouble)
            {
                return trouble;
            }

            if (Yes(answer, DoneQuestion) >= options.Done)
            {
                if (await Advance(flight, cancellationToken) is { } finished)
                {
                    return finished;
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

            var place = Yes(answer, SeenQuestion) >= options.Seen ? Place(flight, answer, look) : null;

            if (place is null && chosen is PilotVerb.Click or PilotVerb.Type)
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
            var clicked = await Perform(
                flight, new(PilotVerb.Click, window, null, field.X, field.Y, null), at, null, cancellationToken);

            if (clicked is not null)
            {
                return clicked;
            }
        }

        var action = verb is PilotVerb.Click
            ? new PilotAction(verb, window, null, place?.X, place?.Y, null)
            : new PilotAction(verb, window, null, null, null, text);
        return await Perform(flight, action, verb is PilotVerb.Click ? at : string.Empty, null, cancellationToken);
    }

    private DecisionRequest SightRequest(Flight flight, PilotStep step, DecisionPicture picture)
    {
        var state = State(flight, step);
        var find = Bound(flight.Context.Redact(step.Find ?? step.Intent), PilotPlan.MaxStepCharacters);
        state["find"] = find;
        List<DecisionQuestion> questions =
        [
            new(DoneQuestion, $"Looking only at `{PictureName}`, is this already true: `expect`?"),
            new(LostQuestion, $"Does `{PictureName}` show a place from which neither `step` nor `goal` can be carried out, such as another app or an unrelated page?"),
            new(BlockedQuestion, $"Does `{PictureName}` show something that must be dealt with before `step`, such as a sign-in form, a captcha, a permission prompt or an error message?"),
            new(RiskyQuestion, $"Would carrying out `step` on what `{PictureName}` shows now send a message, pay, buy, delete, submit a form or publish something?"),
            new(SeenQuestion, $"Is this visible in `{PictureName}`: `find`?"),
            flight.Model!.LocatesInPictures
                ? new(SpotQuestion, $"{find} in `{PictureName}`") { Locate = true }
                : new(SpotQuestion, GridQuestion()) { Choices = [.. Cells(GridSide), PilotScreen.NoneLabel] },
            .. ActionQuestions(flight, step, PictureName),
        ];
        return new(state, questions)
        {
            Pictures = new Dictionary<string, DecisionPicture>(StringComparer.Ordinal) { [PictureName] = picture },
        };
    }

    private string GridQuestion() =>
        $"`{PictureName}` is divided into a grid of {GridSide} columns, lettered A to {(char)('A' + GridSide - 1)} from the left, and {GridSide} rows, numbered 1 to {GridSide} from the top. Which cell holds the middle of this: `find`? Answer none when it is not in the picture.";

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
            return spot.Box is { } box && (box.Confidence ?? 1) >= options.Box
                ? Point((box.Left + box.Right) / 2, (box.Top + box.Bottom) / 2, look)
                : null;
        }

        var cell = Cells(GridSide).ToList().IndexOf(Strong(answer, SpotQuestion, options.Target) ?? string.Empty);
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

        if (step.Hint is not null)
        {
            state["hint"] = Bound(redact(step.Hint), PilotPlan.MaxStepCharacters);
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
            .Where(verb => verb is not PilotVerb.Type || step.Inputs.Count > 0)
            .Order()
            .Select(NameOf)
            .ToList();
        var recent = flight.Recent.Count > 0 ? " `recent` lists what was just done." : string.Empty;

        yield return new(VerbQuestion, $"What is the next single action that carries out `step` on `{screen}`?{recent} Answer other when it is none of these.")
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

    /// <summary>The screen is outside the plan, something covers the task, or the step would do what cannot be undone.</summary>
    private PilotOutcome? Trouble(Flight flight, DecisionAnswer answer)
    {
        if (Yes(answer, RiskyQuestion) >= options.Risky)
        {
            return End(
                flight,
                PilotEnd.NeedsPlanner,
                $"Step {flight.Step.Id} looks like one that sends, pays, deletes or submits. Do it with an ordinary screen tool if it should be done.");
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
        var name = Strong(answer, VerbQuestion, options.Verb);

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

        if (!asked.Any(known => NameOf(known) == name))
        {
            return (null, null, null);
        }

        var verb = asked.First(known => NameOf(known) == name);

        if (verb is not PilotVerb.Type)
        {
            return (verb, null, null);
        }

        return Strong(answer, InputQuestion, options.Verb) is { } input && step.Inputs.TryGetValue(input, out var text)
            ? (verb, text, null)
            : (null, null, End(flight, PilotEnd.Stuck, $"Step {step.Id}: no input was a sure match for what to type."));
    }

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
    private string? Strong(DecisionAnswer answer, string question, double floor)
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
            && ranked[0].Value >= floor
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
                var answer = await flight.Model!.Client.Decide(request, linked.Token).WaitAsync(linked.Token);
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
    private async Task<PilotOutcome?> Perform(Flight flight, PilotAction action, string on, string? screen, CancellationToken cancellationToken)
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

        if (action.Verb is not PilotVerb.Wait && await flight.Context.MayAct(action, cancellationToken) is { } held)
        {
            return End(flight, PilotEnd.NeedsPlanner, held);
        }

        var acted = action.Verb is PilotVerb.Wait ? new PilotAnswer(true) : await device.Act(action, cancellationToken);
        flight.Actions++;
        flight.StepActions++;

        if (!acted.Done)
        {
            return Refused(flight, acted);
        }

        await Say(flight, line);
        await Task.Delay(options.Settle, time, cancellationToken);
        StartWatching(flight);
        return null;
    }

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
            || flight.Trace.Count == 0
            || options.WatchEvery < 1
            || flight.Actions - flight.WatchedAt < options.WatchEvery)
        {
            return;
        }

        var state = new PilotWatchState(flight.Plan.Goal, [.. flight.Steps.Skip(flight.Index)], [.. flight.Trace], flight.Screen ?? string.Empty);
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
            return await watch(state, cancellationToken);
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

        if (correction.Steps.Any(step => step.Inputs.Values.Any(text => !written.Contains(text))))
        {
            return End(flight, PilotEnd.NeedsPlanner, NewTextSentence);
        }

        flight.Guidance = correction.Guidance;
        var replaced = correction.Steps.Count > 0;

        if (replaced)
        {
            // A step the bot marked commit, and all after it, stay as the bot wrote them: the watcher re-aims the
            // way there and cannot take the bot's own decision off the plan.
            flight.Steps =
            [
                .. flight.Steps.Take(flight.Index),
                .. correction.Steps,
                .. flight.Steps.Skip(flight.Index).SkipWhile(step => !step.Commit),
            ];
            flight.Version++;
            flight.LastSignature = null;
        }

        await Say(flight, $"watcher: {correction.Guidance ?? "the plan was corrected"}");

        foreach (var step in correction.Steps)
        {
            await Say(flight, $"watcher: {step.Id}: {step.Intent}");
        }

        // New steps begin as any step does: the run's limits, the model and what is offered are read again.
        return replaced ? await AtBoundary(flight, cancellationToken) : null;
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
            Looked = flight.Looked,
        };

    private static string Bound(string text, int limit) =>
        text.Length <= limit ? text : $"{text[..(limit - Cut.Length)]}{Cut}";

    #endregion

    #region Nested Types

    /// <summary>Where one run of the fast lane is. It lives for that run and is touched by its loop alone.</summary>
    private sealed class Flight(PilotPlan plan, PilotContext context, long started, CancellationToken watchToken)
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

        public int Repeats { get; set; }

        public string? LastSignature { get; set; }

        public string? Guidance { get; set; }

        public string? Screen { get; set; }

        public SpaceDecisionModel? Model { get; set; }

        public IReadOnlySet<PilotVerb> Allowed { get; set; } = new HashSet<PilotVerb>();

        public List<string> Trace { get; } = [];

        public Queue<string> Recent { get; } = new();

        public int WatchedAt { get; set; }

        public bool Looked { get; set; }

        public (Task<PilotCorrection?> Answer, int Index, int Version)? Watching { get; set; }

        #endregion
    }

    #endregion
}
