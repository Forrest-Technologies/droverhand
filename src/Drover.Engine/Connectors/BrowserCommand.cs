namespace Drover.Engine.Connectors;

/// <summary>Only action arguments come from the model. The server supplies identity and session fields.</summary>
[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
internal sealed record BrowserCommand(
    string Action,
    string? Computer,
    int? Tab,
    string? Url,
    string? Element,
    int? X,
    int? Y,
    int? ToX,
    int? ToY,
    string? Text,
    string[]? Keys,
    string? Button,
    string? Direction,
    int? Amount,
    string? Find,
    int? Offset,
    string? Question,
    JsonElement? Plan)
{
    #region Private Fields

    private static readonly JsonSerializerOptions options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        AllowDuplicateProperties = false,
    };

    #endregion

    #region Public Methods

    public static BrowserCommand Read(JsonElement arguments)
    {
        try
        {
            var command = arguments.Deserialize<BrowserCommand>(options);
            if (command is null || !command.Valid())
            {
                throw new BuiltinToolException("Check the browser action, tab, target and arguments.");
            }

            if (command.Question is not null)
            {
                return command with { Question = ScreenDescriber.ReadQuestion(arguments) };
            }

            return command;
        }
        catch (JsonException)
        {
            throw new BuiltinToolException("Use only the documented browser action arguments.");
        }
    }

    // Browser jobs share the existing screen operation categories in storage. Only their wire protocol differs.
    public ConnectorJobKind Kind() => Action switch
    {
        "tabs" => ConnectorJobKind.ScreenWindows,
        "open" or "navigate" or "back" or "forward" or "reload" or "activate" or "close" =>
            ConnectorJobKind.ScreenOpen,
        "read" or "screenshot" or "console" or "network" => ConnectorJobKind.ScreenLook,
        "click" or "doubleClick" or "move" or "drag" or "handoff" => ConnectorJobKind.ScreenClick,
        "type" or "select" => ConnectorJobKind.ScreenType,
        "key" => ConnectorJobKind.ScreenKey,
        "scroll" => ConnectorJobKind.ScreenScroll,
        _ => throw new BuiltinToolException("Unknown browser action."),
    };

    public JsonElement ForBot(Bot bot, LocalReach reach)
    {
        var request = JsonSerializer.SerializeToNode(
            this with { Computer = null, Question = null, Plan = null }, options)!.AsObject();
        request["bot"] = bot.Name;
        request["botId"] = bot.Id;
        request["conversation"] = reach.RootThreadId;
        request["run"] = reach.RootRunId;
        return JsonSerializer.SerializeToElement(request);
    }

    public static bool IsBrowserRequest(JsonElement request) =>
        request.ValueKind is JsonValueKind.Object && request.TryGetProperty("action", out _)
        && request.TryGetProperty("botId", out _);

    /// <summary>
    /// Reads a browser plan through the same bounds as <c>local.pilot</c>, with the selected tab as its window.
    /// Chromium supports pointer clicks, typing, keys, scrolling and waits. Touch gestures and adaptive holds are
    /// rejected before the call can be approved or reach the browser.
    /// </summary>
    public static PilotPlan ReadPlan(JsonElement plan, int tab)
    {
        if (plan.ValueKind is not JsonValueKind.Object || plan.TryGetProperty("window", out _)
            || plan.TryGetProperty("computer", out _))
        {
            throw new BuiltinToolException("The browser plan is an object with goal and steps. The selected tab is its window.");
        }

        var withWindow = JsonNode.Parse(plan.GetRawText())!.AsObject();
        withWindow["window"] = tab.ToString(CultureInfo.InvariantCulture);
        var read = PilotPlan.Read(JsonSerializer.SerializeToElement(withWindow));
        var unsupported = read.Steps.FirstOrDefault(step => step.HoldMs is not null
            || step.Move is { Do: PilotMoves.Type, On: null }
            || step.Move is { Do: PilotMoves.Tap or PilotMoves.DoubleTap or PilotMoves.RightClick, On: null, X: null }
            || step.Move?.Do is PilotMoves.LongPress or PilotMoves.Hold or PilotMoves.Swipe or PilotMoves.Drag
                or PilotMoves.PinchIn or PilotMoves.PinchOut or PilotMoves.Touch);

        return unsupported is null
            ? read
            : throw new BuiltinToolException(
                $"Step {unsupported.Id} needs a supported browser action and target.");
    }

    #endregion

    #region Validation

    private bool Valid()
    {
        if (Action is not ("tabs" or "open") && Tab is null or < 1
            || Question is not null && Action != "screenshot"
            || X is < 0 || Y is < 0 || ToX is < 0 || ToY is < 0 || (X is null) != (Y is null)
            || Element is { Length: 0 or > 256 } || Element is not null && X is not null
            || Offset is < 0 || Find is { Length: > 512 } || Text is { Length: > 16384 }
            || Button is not (null or "left" or "middle" or "right") || Computer is { Length: > 64 }
            || Plan is not null && Action != "pilot")
        {
            return false;
        }

        var target = Element is not null || X is not null;
        return Action switch
        {
            "tabs" or "back" or "forward" or "reload" or "activate" or "close"
                or "read" or "screenshot" or "console" or "network" => true,
            "pilot" => Plan is { ValueKind: JsonValueKind.Object } plan && ReadPlan(plan, Tab!.Value) is not null,
            "handoff" => !string.IsNullOrWhiteSpace(Find) && !target && Text is null && Keys is null && Url is null,
            "open" or "navigate" => Url is { Length: <= 8192 } && Uri.TryCreate(Url, UriKind.Absolute, out var uri)
                && uri.Scheme is "http" or "https" && uri.UserInfo.Length == 0 && !Url.Any(char.IsControl),
            "click" or "doubleClick" or "move" => target,
            "drag" => target && ToX is not null && ToY is not null,
            "type" or "select" => Element is not null && Text is { Length: > 0 }
                && (Action == "type" || Text.Length <= 512) && !ClipboardText.LooksSecret(Text),
            "key" => Keys is { Length: > 0 and <= 8 } && Keys.All(key => key is { Length: > 0 and <= 32 }),
            "scroll" => Direction is "up" or "down" or "left" or "right" && Amount is null or > 0 and <= 10000,
            _ => false,
        };
    }

    #endregion
}
