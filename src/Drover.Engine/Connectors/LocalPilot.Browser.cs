namespace Drover.Engine.Connectors;

public sealed partial class LocalPilot
{
    #region Private Fields

    private static readonly HashSet<PilotVerb> browserVerbs =
    [
        PilotVerb.Click, PilotVerb.Type, PilotVerb.Enter, PilotVerb.ScrollDown, PilotVerb.ScrollUp,
    ];

    #endregion

    #region Browser Plans

    internal async Task<JsonElement> RunBrowser(
        BuiltinToolCall call, Connector browser, LocalReach reach, Bot bot,
        int tab, JsonElement plan, CancellationToken token)
    {
        var rules = deployment.Value.Rules;
        if (!await call.Tenant.Transact(
            services => FastUseReady(services, call.Tenant.SpaceId, rules, token), token))
        {
            throw new BuiltinToolException("Fast computer use requires the space setting and a ready decision model.");
        }

        var seat = new Seat(call, browser, reach.RootRunId.ToString(), reach.RootThreadId.ToString(), bot.Name, tab);
        return await RunPlan(seat, BrowserCommand.ReadPlan(plan, tab), rules, token);
    }

    private static PilotContext BrowserContext(Seat seat, PilotContext context) =>
        context with
        {
            Offered = () => browserVerbs,
            MayRead = (_, token) => BrowserGate(seat, "read", [], token),
            MayLook = (_, token) => BrowserGate(seat, "screenshot", [], token),
            MayAct = (action, token) => BrowserStep(seat, ScreenPilot.WireOf(action), token),
            MayStep = (_, step, token) => BrowserStep(seat, step, token),
        };

    private static Task<string?> BrowserStep(Seat seat, LocalScreenQueueStep step, CancellationToken token)
    {
        if (step.Do == ScreenQueueActions.Wait)
        {
            return Task.FromResult<string?>(null);
        }

        if (step.Do == ScreenQueueActions.Touch)
        {
            return Task.FromResult<string?>("This browser does not support touch gestures.");
        }

        var arguments = JsonSerializer.SerializeToNode(BrowserWire(step))!.AsObject();
        arguments.Remove("do");
        arguments.Remove("twice");
        return BrowserGate(seat, step.Twice ? "doubleClick" : step.Do, arguments, token);
    }

    private static Task<string?> BrowserGate(Seat seat, string action, JsonObject arguments, CancellationToken token)
    {
        arguments["action"] = action;
        arguments["tab"] = seat.Tab;
        return Held(seat, LocalBrowser.Name, arguments, token);
    }

    // The pilot counts wheel detents. Browser input and its gate both use CSS pixels.
    private static LocalScreenQueueStep BrowserWire(LocalScreenQueueStep step) =>
        step.Do == ScreenQueueActions.Scroll ? step with { Amount = (step.Amount ?? ScrollClicks) * 100 } : step;

    #endregion

    #region Browser Jobs

    private PilotDevice BrowserDevice(Seat seat) =>
        new(
            (window, token) => BrowserRead(seat, window, false, token),
            (window, token) => BrowserRead(seat, window, true, token),
            (_, _) => throw new BuiltinToolException("Update the browser extension to run fast plans."))
        {
            Queue = (batch, token) => BrowserQueue(seat, batch, token),
        };

    private async Task<PilotAnswer> BrowserRead(Seat seat, string window, bool picture, CancellationToken token) =>
        (await BrowserQueue(seat, new PilotBatch(window, [], picture), token)).Screen;

    private async Task<PilotBatchAnswer> BrowserQueue(Seat seat, PilotBatch batch, CancellationToken token)
    {
        var request = JsonSerializer.SerializeToElement(new
        {
            action = "pilot",
            tab = seat.Tab,
            bot = seat.Bot,
            botId = seat.Call.BotId,
            conversation = seat.Conversation,
            run = seat.Run,
            steps = batch.Steps.Select(BrowserWire),
            picture = batch.Picture,
            side = Math.Clamp(options.Value.PictureSide, ConnectorLimits.MinPictureSide, ConnectorLimits.MaxPictureSide),
            quality = Math.Clamp(options.Value.PictureQuality, 1, 100),
            settleMs = 0,
        });
        var kind = batch.Steps.Count == 0 ? ConnectorJobKind.ScreenLook : ConnectorJobKind.ScreenClick;
        var outcome = batch.Picture
            ? await broker.RunScreenJob(seat.Call, seat.Computer.Id, kind, request, token)
            : await broker.RunJob(seat.Call, seat.Computer.Id, kind, request, token);

        // Never fall back to single actions after an uncertain delivery. Input may already have landed.
        if (outcome.IsError)
        {
            throw new BuiltinToolException(Refusal(outcome).Refusal ?? "The browser refused the plan.");
        }

        if (outcome.Result.ValueKind != JsonValueKind.Object || !outcome.Result.TryGetProperty("ran", out _)
            || Read<LocalScreenQueueResult>(outcome) is not { } result
            || result.Ran < 0 || result.Ran > batch.Steps.Count
            || result.Stop is not (ScreenQueueStops.Done or ScreenQueueStops.Refused
                or ScreenQueueStops.Timeout or ScreenQueueStops.Ambiguous)
            || result.Stop == ScreenQueueStops.Done && result.Ran != batch.Steps.Count)
        {
            throw new BuiltinToolException("The browser did not confirm which steps ran. Read the tab before continuing.");
        }

        var reason = result.Stop == ScreenQueueStops.Refused
            ? result.Reason is ConnectorRefusalCodes.Paused ? result.Reason : ConnectorRefusalCodes.NeedsPerson
            : result.Reason;
        var answer = new PilotAnswer(result.Stop == ScreenQueueStops.Done, result.Note, reason)
        {
            Browser = true,
            Tree = result.Tree,
            TreeTruncated = result.Truncated,
        };

        if (outcome.Picture is { Length: > 0 } bytes && PictureFormat.MediaType(bytes) is { } mediaType
            && LocalBrowser.ViewportSide(outcome.Result, "cssWidth") is { } width
            && LocalBrowser.ViewportSide(outcome.Result, "cssHeight") is { } height)
        {
            answer = answer with
            {
                Picture = new DecisionPicture(bytes, mediaType),
                Width = width,
                Height = height,
            };
        }

        return new(true, result.Ran, result.Stop, answer);
    }

    #endregion
}
