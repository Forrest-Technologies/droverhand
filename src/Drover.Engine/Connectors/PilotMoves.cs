namespace Drover.Engine.Connectors;

/// <summary>
/// The exact actions a plan's step may name, read from the bot's model and written as the queue step the computer
/// carries out. Everything a hand does on a screen is here: a tap, two taps, a long press, a press held for a time, a
/// swipe, a drag, a pinch, several fingers at once, typing, keys, a scroll and a wait.
/// </summary>
public static class PilotMoves
{
    #region Constants

    public const string Tap = "tap";

    public const string DoubleTap = "double_tap";

    public const string RightClick = "right_click";

    public const string LongPress = "long_press";

    public const string Hold = "hold";

    public const string Swipe = "swipe";

    public const string Drag = "drag";

    public const string PinchIn = "pinch_in";

    public const string PinchOut = "pinch_out";

    public const string Touch = "touch";

    public const string Type = "type";

    public const string Key = "key";

    public const string Scroll = "scroll";

    public const string Wait = "wait";

    /// <summary>How long a step waits for what it watches for when the plan names no time, in milliseconds.</summary>
    public const int DefaultWaitMs = 2000;

    public const string MixSentence = "a step that uses a point (x and y) cannot also wait for words (see, gone, on, toOn). Use two steps.";

    private const int LongPressMs = 650;

    private const int SwipeMs = 250;

    private const int DragMs = 500;

    private const int PinchMs = 400;

    private const int ScrollClicks = 3;

    /// <summary>How far a swipe by direction travels each side of where it starts, as a share of the window's shorter side.</summary>
    private const double SwipeReach = 0.3;

    public static readonly IReadOnlyList<string> All =
        [Tap, DoubleTap, RightClick, LongPress, Hold, Swipe, Drag, PinchIn, PinchOut, Touch, Type, Key, Scroll, Wait];

    private static readonly string[] directions = ["up", "down", "left", "right"];

    #endregion

    #region Public Methods

    /// <summary>The step's exact action, or null when it names none and the decision model picks one.</summary>
    public static PilotMove? Read(JsonElement step, int number, IReadOnlyDictionary<string, string> inputs)
    {
        if (PilotPlan.Line(step, "do", 20) is not { } word)
        {
            return null;
        }

        if (!All.Contains(word, StringComparer.Ordinal))
        {
            throw new BuiltinToolException($"Step {number}: do is one of {string.Join(", ", All)}.");
        }

        var move = new PilotMove(word)
        {
            On = Watched(step, "on"),
            X = Whole(step, "x", number, 0, 100_000),
            Y = Whole(step, "y", number, 0, 100_000),
            ToOn = Watched(step, "toOn"),
            ToX = Whole(step, "toX", number, 0, 100_000),
            ToY = Whole(step, "toY", number, 0, 100_000),
            Direction = PilotPlan.Line(step, "direction", 10),
            Ms = Whole(step, "ms", number, 1, ConnectorLimits.MaxTouchMs),
            See = Watched(step, "see"),
            Gone = Watched(step, "gone"),
            WaitMs = Whole(step, "waitMs", number, 0, ConnectorLimits.MaxQueueWaitMs),
            Keys = Keys(step, number),
            Text = Typed(step, number, word, inputs),
            Amount = Whole(step, "amount", number, 1, ConnectorLimits.MaxScrollClicks),
            Fingers = Fingers(step, number),
        };

        if (Problem(move) is { } problem)
        {
            throw new BuiltinToolException($"Step {number}: {problem}");
        }

        var wire = Wire(move);

        // The computer drops a picture's geometry when it reads the tree, so one step cannot use both.
        return UsesAPoint(wire) && Watches(wire)
            ? throw new BuiltinToolException($"Step {number}: {MixSentence}")
            : move;
    }

    /// <summary>The longest a step may take on the computer, in milliseconds: its wait, then its touch or its pause.</summary>
    public static int Longest(LocalScreenQueueStep step) =>
        (step.WaitMs ?? 0)
        + (step.Ms ?? 0)
        + (step.Strokes ?? []).Select(stroke => stroke.StartMs + stroke.HoldMs + stroke.Ms).DefaultIfEmpty(0).Max();

    /// <summary>The move as the step of a queue the computer carries out.</summary>
    public static LocalScreenQueueStep Wire(PilotMove move)
    {
        var watches = move.See is not null || move.Gone is not null || move.On is not null || move.ToOn is not null
            || (move.Fingers ?? []).Any(finger => finger.Points.Any(point => point.On is not null));
        var step = new LocalScreenQueueStep(ScreenQueueActions.Touch)
        {
            See = move.See,
            Gone = move.Gone,
            WaitMs = watches ? move.WaitMs ?? DefaultWaitMs : null,
        };
        var at = new LocalScreenPoint(null, move.On, move.X, move.Y);

        return move.Do switch
        {
            Tap or DoubleTap or RightClick => step with
            {
                Do = ScreenQueueActions.Click,
                On = move.On,
                X = move.X,
                Y = move.Y,
                Button = move.Do is RightClick ? "right" : "left",
                Twice = move.Do is DoubleTap,
            },
            LongPress or Hold => step with { Strokes = [new([at], move.Ms ?? LongPressMs)] },
            Swipe => step with { Strokes = [new(Swiped(move, at), move.Ms ?? SwipeMs)] },
            Drag => step with
            {
                Strokes = [new([at, new(null, move.ToOn, move.ToX, move.ToY)], move.Ms ?? DragMs, 0, LongPressMs)],
            },
            PinchIn or PinchOut => step with { Strokes = Pinched(at, move.Do is PinchOut, move.Ms ?? PinchMs) },
            Touch => step with { Strokes = move.Fingers },
            Type => step with { Do = ScreenQueueActions.Type, On = move.On, Text = move.Text },
            Key => step with { Do = ScreenQueueActions.Key, Keys = move.Keys },
            Scroll => step with
            {
                Do = ScreenQueueActions.Scroll,
                On = move.On,
                X = move.X,
                Y = move.Y,
                Direction = move.Direction,
                Amount = move.Amount ?? ScrollClicks,
            },
            _ => step with { Do = ScreenQueueActions.Wait, Ms = move.Ms },
        };
    }

    /// <summary>True for a step that acts at a point of a picture, which a queue cannot mix with watching the tree.</summary>
    public static bool UsesAPoint(LocalScreenQueueStep step) =>
        step.X is not null || (step.Strokes ?? []).Any(stroke => stroke.Points.Any(point => point.X is not null));

    /// <summary>True for a step the computer reads the window's tree for before it acts.</summary>
    public static bool Watches(LocalScreenQueueStep step) =>
        step.See is not null || step.Gone is not null || step.On is not null
        || (step.Strokes ?? []).Any(stroke => stroke.Points.Any(point => point.On is not null));

    #endregion

    #region Private Methods

    private static string? Problem(PilotMove move)
    {
        if (move.X.HasValue != move.Y.HasValue || move.ToX.HasValue != move.ToY.HasValue)
        {
            return "give both x and y for a point, or neither.";
        }

        if (move.On is not null && move.X is not null || move.ToOn is not null && move.ToX is not null)
        {
            return "name a control by on, or a point by x and y, not both.";
        }

        var hasTarget = move.On is not null || move.X is not null;
        var hasEnd = move.ToOn is not null || move.ToX is not null;
        var hasWay = move.Direction is not null && directions.Contains(move.Direction, StringComparer.Ordinal);

        return move.Do switch
        {
            Tap or DoubleTap or RightClick or LongPress when !hasTarget => "say where: on, the text of the control, or x and y in the last picture.",
            Hold when !hasTarget || move.Ms is null => "a hold needs where (on, or x and y) and ms, how long to keep pressing.",
            Swipe when hasEnd == hasWay => "a swipe needs direction (up, down, left or right) or where it ends (toOn, or toX and toY), not both.",
            Drag when !hasTarget || !hasEnd => "a drag needs where it starts (on, or x and y) and where it ends (toOn, or toX and toY).",
            Touch when move.Fingers is not { Count: > 0 } => "a touch needs fingers.",
            Type when move.Text is null => "typing needs input, the name of one of the step's inputs.",
            Key when move.Keys is not { Count: > 0 } => "a key press needs keys.",
            Scroll when !hasWay => "a scroll needs direction: up, down, left or right.",
            Wait when move.Ms is null => "a wait needs ms.",
            _ => null,
        };
    }

    private static IReadOnlyList<LocalScreenPoint> Swiped(PilotMove move, LocalScreenPoint start)
    {
        if (move.Direction is null)
        {
            return [start, new(null, move.ToOn, move.ToX, move.ToY)];
        }

        var (dx, dy) = move.Direction switch
        {
            "up" => (0.0, -SwipeReach),
            "down" => (0.0, SwipeReach),
            "left" => (-SwipeReach, 0.0),
            _ => (SwipeReach, 0.0),
        };

        // With no place named, the finger crosses the middle of the window: it starts as far before it as it ends after.
        return move.On is null && move.X is null
            ? [start with { Dx = -dx, Dy = -dy }, start with { Dx = dx, Dy = dy }]
            : [start, start with { Dx = dx * 2, Dy = dy * 2 }];
    }

    private static IReadOnlyList<LocalScreenStroke> Pinched(LocalScreenPoint at, bool apart, int ms)
    {
        const double Near = 0.05;
        const double Far = 0.3;
        var (begin, end) = apart ? (Near, Far) : (Far, Near);
        return
        [
            new([at with { Dx = -begin }, at with { Dx = -end }], ms),
            new([at with { Dx = begin }, at with { Dx = end }], ms),
        ];
    }

    private static string? Watched(JsonElement step, string name) =>
        PilotPlan.Line(step, name, ConnectorLimits.MaxWatchCharacters);

    private static int? Whole(JsonElement step, string name, int number, int least, int most)
    {
        if (!step.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        return value.ValueKind is JsonValueKind.Number && value.TryGetInt32(out var whole) && whole >= least && whole <= most
            ? whole
            : throw new BuiltinToolException($"Step {number}: {name} is a whole number from {least} to {most}.");
    }

    private static List<string>? Keys(JsonElement step, int number)
    {
        if (!step.TryGetProperty("keys", out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        List<string> keys = value.ValueKind is JsonValueKind.Array
            ? [.. value.EnumerateArray().Select(key => key.ValueKind is JsonValueKind.String ? key.GetString() ?? string.Empty : string.Empty)]
            : [];

        return keys.Count is > 0 and <= ConnectorLimits.MaxKeysAtOnce && keys.All(key => ScreenKeys.Names.Contains(key))
            ? keys
            : throw new BuiltinToolException($"Step {number}: keys is 1 to {ConnectorLimits.MaxKeysAtOnce} key names, as local_key takes them.");
    }

    /// <summary>The text a typing step types: the input it names, or the step's only input. Never text of its own.</summary>
    private static string? Typed(JsonElement step, int number, string word, IReadOnlyDictionary<string, string> inputs)
    {
        if (word is not Type)
        {
            return null;
        }

        var name = PilotPlan.Line(step, "input", PilotPlan.MaxInputNameCharacters);

        return name is null && inputs.Count == 1
            ? inputs.Values.Single()
            : name is not null && inputs.TryGetValue(name, out var text)
                ? text
                : throw new BuiltinToolException($"Step {number}: input names one of the step's inputs, which hold the text to type.");
    }

    private static List<LocalScreenStroke>? Fingers(JsonElement step, int number)
    {
        if (!step.TryGetProperty("fingers", out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        try
        {
            var fingers = value.Deserialize<List<LocalScreenStroke>>();

            if (fingers is { Count: >= 1 and <= ConnectorLimits.MaxStrokes }
                && fingers.All(finger => finger?.Points is { Count: >= 1 and <= ConnectorLimits.MaxStrokePoints } points
                    && points.All(point => point is not null && (point.On is null || point.On.Length <= ConnectorLimits.MaxWatchCharacters))
                    && finger.Ms >= 1 && finger.StartMs >= 0 && finger.HoldMs >= 0
                    && (long)finger.Ms + finger.StartMs + finger.HoldMs <= ConnectorLimits.MaxTouchMs))
            {
                return fingers;
            }
        }
        // Whatever shape was sent, the bot's model is told the one that is read.
#pragma warning disable DRV0005
        catch (JsonException)
        {
        }
#pragma warning restore DRV0005

        throw new BuiltinToolException(
            $"Step {number}: fingers is 1 to {ConnectorLimits.MaxStrokes} fingers, each with points (1 to {ConnectorLimits.MaxStrokePoints} of on, or x and y, with dx and dy) and ms, and at most {ConnectorLimits.MaxTouchMs} ms long.");
    }

    #endregion
}
