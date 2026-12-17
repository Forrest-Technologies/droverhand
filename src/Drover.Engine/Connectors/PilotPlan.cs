namespace Drover.Engine.Connectors;

/// <summary>
/// What a step gathers: <see cref="Keep"/> says in one sentence which lines of the window to keep, and
/// <see cref="Screens"/> how many screens of it to go through, scrolling down between them.
/// </summary>
public sealed record PilotCollect(string Keep, int Screens)
{
    #region Constants

    public const int DefaultScreens = 6;

    public const int MaxScreens = 15;

    /// <summary>The most lines kept, and the most left for the bot's model to judge, in one plan.</summary>
    public const int MaxKept = 120;

    /// <summary>The most lines of one screen the decision model is asked about.</summary>
    public const int MaxLinesAScreen = 120;

    #endregion
}


/// <summary>
/// One step of a plan a bot's model wrote for the fast lane. <see cref="Expect"/> is how code learns the step is
/// done. <see cref="Inputs"/> are the only texts the step may type: a decision model selects, it never writes.
/// <see cref="Commit"/> marks a step that sends, pays, deletes, submits or publishes; the fast lane stops before it,
/// and the bot performs it through an ordinary screen tool, where the tool gate and a person's approval apply.
/// <see cref="Find"/> says what the step's control looks like, for a screen read by picture.
/// </summary>
public sealed record PilotStep(
    string Id,
    string Intent,
    string Expect,
    string? Find,
    IReadOnlyDictionary<string, string> Inputs,
    bool Commit,
    string? Hint)
{
    #region Properties

    /// <summary>
    /// What the step gathers from the window instead of acting on it, when it gathers: the decision model says of
    /// each line whether it fits, the window is scrolled, and the lines kept go back to the bot's model.
    /// </summary>
    public PilotCollect? Collect { get; init; }

    /// <summary>
    /// False when the bot's model gave no expectation, which only a step with an exact action may leave out. Nothing
    /// on the screen then says the step is done, so it is done when its action was taken.
    /// </summary>
    public bool Stated { get; init; } = true;

    /// <summary>
    /// The exact action the bot's model wrote for the step, when it wrote one. The computer carries it out by itself,
    /// as soon as it sees what the action watches for, and the decision model is asked only when it cannot.
    /// </summary>
    public PilotMove? Move { get; init; }

    public string? Recovery { get; init; }

    public string? RecoveryExpect { get; init; }

    public int? HoldMs { get; init; }

    public bool Routine { get; init; }

    #endregion
}


/// <summary>
/// An exact action of a step: what to do (<see cref="Do"/>, a word of <see cref="PilotMoves"/>), on which control by
/// its text (<see cref="On"/>) or at which point of the last picture, what the screen must show first
/// (<see cref="See"/>) or no longer show (<see cref="Gone"/>), and how long to wait for that
/// (<see cref="WaitMs"/>) before the computer stops and the decision model is asked.
/// </summary>
public sealed record PilotMove(string Do)
{
    #region Properties

    public string? On { get; init; }

    public int? X { get; init; }

    public int? Y { get; init; }

    public string? ToOn { get; init; }

    public int? ToX { get; init; }

    public int? ToY { get; init; }

    public string? Direction { get; init; }

    public int? Ms { get; init; }

    public string? See { get; init; }

    public string? Gone { get; init; }

    public int? WaitMs { get; init; }

    public IReadOnlyList<string>? Keys { get; init; }

    public string? Text { get; init; }

    public int? Amount { get; init; }

    public IReadOnlyList<LocalScreenStroke>? Fingers { get; init; }

    #endregion
}


/// <summary>
/// The plan <c>local.pilot</c> runs: a window to start in, a goal, and ordered steps. Read from the tool's arguments
/// and bounded here, before anything reaches a computer or a decision model. An input that looks like a secret is
/// refused: a plan is a tool argument, so it is in the run's events.
/// </summary>
public sealed record PilotPlan(string Window, string Goal, IReadOnlyList<PilotStep> Steps, int? Actions, int? Seconds)
{
    #region Constants

    public const int MaxSteps = 20;

    public const int MaxGoalCharacters = 500;

    public const int MaxStepCharacters = 300;

    public const int MaxGuidanceCharacters = 2_000;

    public const int MaxInputs = 8;

    public const int MaxInputNameCharacters = 40;

    public const string SecretInputSentence =
        $"An input looks like a password or a key. {LocalScreenTools.NeverAPassword}";

    #endregion

    #region Properties

    public string? Guidance { get; init; }

    public double MinimumConfidence { get; init; }

    #endregion

    #region Public Methods

    /// <summary>The plan in a call's arguments, or a sentence the model reads that says what is wrong with it.</summary>
    public static PilotPlan Read(JsonElement arguments)
    {
        if (arguments.ValueKind is not JsonValueKind.Object)
        {
            throw new BuiltinToolException("The plan is an object with window, goal and steps.");
        }

        var window = Line(arguments, "window", ConnectorLimits.MaxScreenIdCharacters)
            ?? throw new BuiltinToolException("The argument window is required: the window's id, from local_windows.");
        var goal = Line(arguments, "goal", MaxGoalCharacters)
            ?? throw new BuiltinToolException("The argument goal is required: one sentence that says what to get done.");
        var steps = arguments.TryGetProperty("steps", out var listed) ? ReadSteps(listed) : [];

        if (steps.Count == 0)
        {
            throw new BuiltinToolException($"Give 1 to {MaxSteps} steps.");
        }

        var budget = arguments.TryGetProperty("budget", out var given) && given.ValueKind is JsonValueKind.Object
            ? given
            : default;
        return new(window, goal, steps, Count(budget, "actions"), Count(budget, "seconds"))
        {
            Guidance = Line(arguments, "guidance", MaxGuidanceCharacters),
            MinimumConfidence = ReadConfidence(arguments),
        };
    }

    /// <summary>
    /// Steps as a plan or a watcher's correction lists them. A list that is not steps, or one that breaks a bound,
    /// is refused whole in words.
    /// </summary>
    public static IReadOnlyList<PilotStep> ReadSteps(JsonElement listed)
    {
        if (listed.ValueKind is not JsonValueKind.Array || listed.GetArrayLength() > MaxSteps)
        {
            throw new BuiltinToolException($"Give 1 to {MaxSteps} steps.");
        }

        List<PilotStep> steps = [];

        foreach (var item in listed.EnumerateArray())
        {
            steps.Add(ReadStep(item, steps.Count + 1));
        }

        return steps.Select(step => step.Id).Distinct(StringComparer.Ordinal).Count() == steps.Count
            ? steps
            : throw new BuiltinToolException("Each step needs its own id.");
    }

    #endregion

    #region Reading A Step

    private static PilotStep ReadStep(JsonElement item, int number)
    {
        if (item.ValueKind is not JsonValueKind.Object)
        {
            throw new BuiltinToolException($"Step {number} is an object with intent and expect.");
        }

        var intent = Line(item, "intent", MaxStepCharacters)
            ?? throw new BuiltinToolException($"Step {number} needs intent: what to do, in one sentence.");
        var inputs = ReadInputs(item, number);
        var move = PilotMoves.Read(item, number, inputs);
        var collect = ReadCollect(item, number);

        if (collect is not null && move is not null)
        {
            throw new BuiltinToolException($"Step {number} either collects or does an exact action, not both.");
        }

        var stated = Line(item, "expect", MaxStepCharacters);
        var expect = stated
            ?? (collect is not null
                ? $"The lines that fit were collected: {collect.Keep}"
                : move is null
                ? throw new BuiltinToolException($"Step {number} needs expect: what the screen shows once it is done.")
                : $"This has been done: {intent}");
        var commit = item.TryGetProperty("commit", out var marked) && marked.ValueKind is JsonValueKind.True;
        return new(
            Line(item, "id", MaxInputNameCharacters) ?? $"s{number}",
            intent,
            expect,
            Line(item, "find", MaxStepCharacters),
            inputs,
            commit,
            Line(item, "hint", MaxStepCharacters))
        {
            Move = move,
            Collect = collect,
            Stated = stated is not null,
            Recovery = Line(item, "recovery", MaxStepCharacters),
            RecoveryExpect = Line(item, "recoveryExpect", MaxStepCharacters),
            HoldMs = ReadHoldMs(item, number, move, collect),
            Routine = item.TryGetProperty("routine", out var routine) && routine.ValueKind is JsonValueKind.True,
        };
    }

    private static int? ReadHoldMs(JsonElement item, int number, PilotMove? move, PilotCollect? collect)
    {
        if (!item.TryGetProperty("holdMs", out var value))
        {
            return null;
        }

        return move is null && collect is null
            && value.ValueKind is JsonValueKind.Number && value.TryGetInt32(out var duration)
            && duration is >= 1 and <= ScreenPilot.MaxAdaptiveHoldMs
            ? duration
            : throw new BuiltinToolException(
                $"Step {number}: holdMs must be 1 to {ScreenPilot.MaxAdaptiveHoldMs} ms on a step without do or collect.");
    }

    private static PilotCollect? ReadCollect(JsonElement step, int number)
    {
        if (!step.TryGetProperty("collect", out var given) || given.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        if (given.ValueKind is not JsonValueKind.Object || Line(given, "keep", MaxStepCharacters) is not { } keep)
        {
            throw new BuiltinToolException($"Step {number}: collect needs keep, one sentence saying which lines of the screen to keep.");
        }

        var screens = PilotCollect.DefaultScreens;

        if (given.TryGetProperty("screens", out var count) && count.ValueKind is not JsonValueKind.Null)
        {
            screens = count.ValueKind is JsonValueKind.Number && count.TryGetInt32(out var whole) && whole is >= 1 and <= PilotCollect.MaxScreens
                ? whole
                : throw new BuiltinToolException($"Step {number}: collect.screens is a whole number from 1 to {PilotCollect.MaxScreens}.");
        }

        return new(keep, screens);
    }

    private static Dictionary<string, string> ReadInputs(JsonElement step, int number)
    {
        var inputs = new Dictionary<string, string>(StringComparer.Ordinal);

        if (!step.TryGetProperty("inputs", out var given) || given.ValueKind is JsonValueKind.Null)
        {
            return inputs;
        }

        if (given.ValueKind is not JsonValueKind.Object)
        {
            throw new BuiltinToolException($"Step {number}: inputs is an object of names and the texts to type.");
        }

        foreach (var input in given.EnumerateObject())
        {
            inputs[InputName(input.Name, number)] = InputText(input.Value, number);
        }

        return inputs.Count <= MaxInputs
            ? inputs
            : throw new BuiltinToolException($"Step {number}: give at most {MaxInputs} inputs.");
    }

    private static string InputName(string name, int number) =>
        name.Length is > 0 and <= MaxInputNameCharacters && name.All(character => char.IsAsciiLetterOrDigit(character) || character == '_')
            ? name
            : throw new BuiltinToolException(
                $"Step {number}: name an input with 1 to {MaxInputNameCharacters} letters, digits or underscores.");

    private static string InputText(JsonElement value, int number)
    {
        var text = value.ValueKind is JsonValueKind.String ? value.GetString() ?? string.Empty : string.Empty;

        if (text.Length is 0 or > ConnectorLimits.MaxTypedCharacters
            || text.Any(character => char.IsControl(character) && character is not '\n' and not '\t'))
        {
            throw new BuiltinToolException(
                $"Step {number}: an input is 1 to {ConnectorLimits.MaxTypedCharacters} characters of text to type.");
        }

        return ClipboardText.LooksSecret(text) ? throw new BuiltinToolException(SecretInputSentence) : text;
    }

    #endregion

    #region Reading A Value

    /// <summary>A text on one line, trimmed, or null when it is left out. One that is too long is refused.</summary>
    internal static string? Line(JsonElement holder, string name, int limit)
    {
        if (!holder.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        var text = value.ValueKind is JsonValueKind.String
            ? (value.GetString() ?? string.Empty).Trim()
            : throw new BuiltinToolException($"The argument {name} is text.");

        if (text.Length == 0)
        {
            return null;
        }

        return text.Length > limit || text.Any(char.IsControl)
            ? throw new BuiltinToolException($"The argument {name} is at most {limit} characters on one line.")
            : text;
    }

    private static double ReadConfidence(JsonElement arguments)
    {
        if (!arguments.TryGetProperty("minimumConfidence", out var value))
        {
            return 0;
        }

        return value.ValueKind is JsonValueKind.Number
            && value.TryGetDouble(out var confidence)
            && confidence is >= 0 and <= 1
            ? confidence
            : throw new BuiltinToolException("The argument minimumConfidence is a number from 0 through 1.");
    }

    private static int? Count(JsonElement holder, string name) =>
        holder.ValueKind is JsonValueKind.Object
        && holder.TryGetProperty(name, out var value)
        && value.ValueKind is JsonValueKind.Number
        && value.TryGetInt32(out var count)
        && count > 0
            ? count
            : null;

    #endregion
}
