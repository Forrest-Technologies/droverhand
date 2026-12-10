namespace Drover.Engine.Connectors;

/// <summary>
/// What the six screen tools do on the server: check, when the call runs, every rule the run was offered them under,
/// find the computer the call means among those of the run's own person, and hand the job to
/// <see cref="ConnectorBroker"/>. No tenant scope is open while a job waits. A picture goes from the job's outcome to
/// the bot's next model call, or to the model set to read the screen for the bot, and nowhere else. The computer
/// checks the window, the point, the keys and the text again, and refuses apps of its own.
/// </summary>
public sealed class LocalScreens(
    ConnectorBroker broker,
    ConnectorHub hub,
    ScreenDescriber describer,
    IOptions<DeploymentPolicyOptions> deployment,
    TimeProvider time)
{
    #region Constants

    public const string TurnedOff =
        "Bots using the screen of a person's own computer is turned off on this server (deployment rule AllowLocalScreen).";

    public const string AttendedOnlySentence =
        "Bots can use a person's screen only in a conversation that person started with their own message. A routine never can, because nobody may be at the computer.";

    public const string NoScreenSentence =
        "None of this person's computers offers its screen right now. They turn on \"Let bots use this screen\" in the desktop app on that computer and keep the app open.";

    public const string CannotSeeSentence =
        "This bot's model cannot read images and no model is set to read the screen for it, so it cannot use a screen. A person can set one in the bot's Model settings.";

    public const string NoPictureSentence = "The picture did not arrive. Try again.";

    private const int DefaultScrollClicks = 3;

    #endregion

    #region Public Methods

    /// <summary>
    /// The computers whose screen a run's tree may use: only under a root run its person started with their own
    /// message, and of the computers that run may use at all, those that are connected now and reported a screen.
    /// </summary>
    public static IReadOnlyList<LocalComputer> Offered(LocalReach reach) =>
        reach.Kind is LocalRootKind.Attended
            ? [.. reach.Usable.Where(computer => computer.Connected && computer.Connector.Screen is not null)]
            : [];

    public async Task<JsonElement> Windows(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var (computer, reach) = await Choose(call, cancellationToken);
        var request = new LocalScreenJob(RunOf(reach), ConversationOf(reach));
        var outcome = await broker.RunJob(call, computer.Id, ConnectorJobKind.ScreenWindows, JsonSerializer.SerializeToElement(request), cancellationToken);

        // The titles of the person's windows are text from anywhere.
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenWindowsResult>(outcome);
        return LocalTools.Result(new
        {
            computer = computer.Name,
            platform = computer.Screen!.Platform,
            windows = (result.Windows ?? []).Select(window => new { window = window.Id, app = window.App, title = window.Title }),
        });
    }

    /// <summary>
    /// The window's tree as text and its picture. Read by the bot's own model, the picture is attached for its next
    /// call. With a model set to read the screen for the bot, that model gets the picture and the bot gets its words.
    /// A result that says it worked but brought no picture is a failure.
    /// </summary>
    public async Task<JsonElement> Look(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var window = Id(call.Arguments, "window");
        var question = ScreenDescriber.ReadQuestion(call.Arguments);
        var (computer, reach) = await Choose(call, cancellationToken);
        var reader = await describer.FindReader(call, cancellationToken);

        if (reader is null && !call.ModelSeesImages)
        {
            throw new BuiltinToolException(CannotSeeSentence);
        }

        var request = new LocalScreenLookJob(RunOf(reach), ConversationOf(reach), window);
        var outcome = await broker.RunScreenJob(call, computer.Id, ConnectorJobKind.ScreenLook, JsonSerializer.SerializeToElement(request), cancellationToken);

        // What the screen shows is text and pixels from anywhere.
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        if (outcome.Picture is not { Length: > 0 } picture || DesktopCommands.ReadPngSize(picture) is not { } size)
        {
            throw new BuiltinToolException(NoPictureSentence);
        }

        var tree = Read<LocalScreenLookResult>(outcome).Tree;
        var platform = computer.Screen!.Platform;

        if (reader is null)
        {
            call.Attach(new ToolImage(picture, "image/png"));
            return LocalTools.Result(new { computer = computer.Name, platform, picture = "attached", width = size.Width, height = size.Height, tree });
        }

        string description;

        try
        {
            description = await describer.Describe(call, reader, new SandboxScreenshot(picture, size.Width, size.Height, NewSandbox: false), question, cancellationToken);
        }
        catch (BuiltinToolException unread)
        {
            // The picture is kept nowhere and no other model sees it: the bot is told why, and still has the tree.
            return LocalTools.Result(new { computer = computer.Name, platform, picture = "not described", width = size.Width, height = size.Height, reader = unread.Message, tree });
        }

        return LocalTools.Result(new { computer = computer.Name, platform, picture = "described", width = size.Width, height = size.Height, description, tree });
    }

    public async Task<JsonElement> Click(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = RequiredId(arguments, "window");
        var (element, x, y) = Target(arguments, required: true);
        var button = ComputerTools.Word<MouseButton>(arguments, "button") ?? MouseButton.Left;
        var twice = ComputerTools.Flag(arguments, "double");
        var (computer, reach) = await Choose(call, cancellationToken);
        var request = new LocalScreenClickJob(RunOf(reach), ConversationOf(reach), window, element, x, y, button.ToString().ToLowerInvariant(), twice);
        return await Act(call, computer, ConnectorJobKind.ScreenClick, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    public async Task<JsonElement> Type(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = RequiredId(arguments, "window");
        var text = arguments.ValueKind is JsonValueKind.Object
            && arguments.TryGetProperty("text", out var value)
            && value.ValueKind is JsonValueKind.String
                ? value.GetString() ?? string.Empty
                : throw ComputerTools.Missing("text");

        if (text.Length is 0 or > ConnectorLimits.MaxTypedCharacters)
        {
            throw new BuiltinToolException($"The text to type is 1 to {ConnectorLimits.MaxTypedCharacters} characters long.");
        }

        if (text.Any(character => char.IsControl(character) && character is not '\n' and not '\t'))
        {
            throw new BuiltinToolException($"The text to type cannot hold control characters other than new lines and tabs. Use {LocalScreenTools.KeyName} for other keys.");
        }

        var element = Id(arguments, "element");
        var (computer, reach) = await Choose(call, cancellationToken);
        var request = new LocalScreenTypeJob(RunOf(reach), ConversationOf(reach), window, text, element);
        return await Act(call, computer, ConnectorJobKind.ScreenType, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    public async Task<JsonElement> Key(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = RequiredId(arguments, "window");
        var keys = Keys(arguments);
        var (computer, reach) = await Choose(call, cancellationToken);
        var request = new LocalScreenKeyJob(RunOf(reach), ConversationOf(reach), window, keys);
        return await Act(call, computer, ConnectorJobKind.ScreenKey, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    public async Task<JsonElement> Scroll(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = RequiredId(arguments, "window");
        var direction = ComputerTools.Word<ScrollDirection>(arguments, "direction") ?? throw ComputerTools.Missing("direction");
        var amount = ComputerTools.Integer(arguments, "amount") ?? DefaultScrollClicks;

        if (amount is < 1 or > ConnectorLimits.MaxScrollClicks)
        {
            throw new BuiltinToolException($"Scroll by 1 to {ConnectorLimits.MaxScrollClicks}.");
        }

        var (element, x, y) = Target(arguments, required: false);
        var (computer, reach) = await Choose(call, cancellationToken);
        var request = new LocalScreenScrollJob(RunOf(reach), ConversationOf(reach), window, direction.ToString().ToLowerInvariant(), amount, element, x, y);
        return await Act(call, computer, ConnectorJobKind.ScreenScroll, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    #endregion

    #region Choosing A Screen

    /// <summary>
    /// The computer the call runs on, with every rule read again when it runs: the server may have turned the screen
    /// off, the computer may have stopped offering it, or the bot may have lost its reader, since the call was
    /// offered. Read as the run's person, so row-level security leaves out every other member's computer.
    /// </summary>
    private async Task<(Connector Computer, LocalReach Reach)> Choose(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            throw new BuiltinToolException(ConnectorService.TurnedOff);
        }

        if (!deployment.Value.Rules.AllowLocalScreen)
        {
            throw new BuiltinToolException(TurnedOff);
        }

        var (reach, hasReader) = await call.Tenant.Transact(
            async services =>
            {
                var read = await LocalReach.Read(services, call.RunId, hub.HasOpenClaim, time.GetUtcNow(), cancellationToken);
                var bot = await services.GetRequiredService<BotRepository>().FindBot(call.BotId, cancellationToken);
                return (read, bot?.SandboxSettings.ScreenReader is not null);
            },
            cancellationToken);

        if (reach.Kind is not LocalRootKind.Attended)
        {
            throw new BuiltinToolException(AttendedOnlySentence);
        }

        if (!call.ModelSeesImages && !hasReader)
        {
            throw new BuiltinToolException(CannotSeeSentence);
        }

        return (Pick(reach, ComputerName(call.Arguments)).Connector, reach);
    }

    /// <summary>The computer a call means: the one it names, or the only one that offers its screen.</summary>
    private static LocalComputer Pick(LocalReach reach, string? name)
    {
        var offered = Offered(reach);

        if (offered.Count == 0)
        {
            throw new BuiltinToolException(reach.Usable.Count == 0 ? reach.WhyNone() : NoScreenSentence);
        }

        var names = string.Join(", ", offered.Select(computer => computer.Connector.Name));

        if (!string.IsNullOrWhiteSpace(name))
        {
            return offered.FirstOrDefault(computer => string.Equals(computer.Connector.Name, name.Trim(), StringComparison.OrdinalIgnoreCase))
                ?? throw new BuiltinToolException($"No computer named {name.Trim()} offers its screen here. Use one of: {names}.");
        }

        return offered.Count == 1
            ? offered[0]
            : throw new BuiltinToolException($"More than one computer offers its screen here. Name one in computer: {names}.");
    }

    private static string RunOf(LocalReach reach) => reach.RootRunId.ToString("N");

    private static string ConversationOf(LocalReach reach) => reach.RootThreadId.ToString("N");

    #endregion

    #region Jobs And Results

    /// <summary>One action. A refusal from the computer is a result the bot can act on, not an error.</summary>
    private async Task<JsonElement> Act(
        BuiltinToolCall call,
        Connector computer,
        ConnectorJobKind kind,
        JsonElement request,
        CancellationToken cancellationToken)
    {
        var outcome = await broker.RunJob(call, computer.Id, kind, request, cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenActionResult>(outcome);
        return LocalTools.Result(new { done = result.Done, note = string.IsNullOrWhiteSpace(result.Note) ? null : result.Note });
    }

    private static T Read<T>(ConnectorJobOutcome outcome)
        where T : class
    {
        const string Unreadable = "The computer answered with something this tool cannot read.";

        try
        {
            return outcome.Result.ValueKind is JsonValueKind.Object && outcome.Result.Deserialize<T>() is { } result
                ? result
                : throw new BuiltinToolException(Unreadable);
        }
        catch (JsonException)
        {
            throw new BuiltinToolException(Unreadable);
        }
    }

    private static JsonElement Failed(Connector computer, ConnectorJobOutcome outcome) =>
        LocalTools.Result(new
        {
            computer = computer.Name,
            error = outcome.Result.ValueKind is JsonValueKind.Object
                && outcome.Result.TryGetProperty("error", out var error)
                && error.ValueKind is JsonValueKind.String
                    ? error.GetString()
                    : "The computer could not do that.",
        });

    #endregion

    #region Arguments

    /// <summary>
    /// Where an action lands: an element of the tree, or a point in the last picture, never both. A click needs one;
    /// a scroll may name neither.
    /// </summary>
    private static (string? Element, int? X, int? Y) Target(JsonElement arguments, bool required)
    {
        var element = Id(arguments, "element");
        var x = ComputerTools.Integer(arguments, "x");
        var y = ComputerTools.Integer(arguments, "y");

        if (x.HasValue != y.HasValue)
        {
            throw new BuiltinToolException("Give both x and y for a point, or neither.");
        }

        if (element is not null && x.HasValue)
        {
            throw new BuiltinToolException("Give element, or x and y, not both.");
        }

        if (required && element is null && !x.HasValue)
        {
            throw new BuiltinToolException("Give element from the window's tree, or both x and y in the last picture's pixels.");
        }

        if (x is { } atX && y is { } atY && (atX is < 0 or >= ConnectorLimits.MaxPictureSide || atY is < 0 or >= ConnectorLimits.MaxPictureSide))
        {
            throw new BuiltinToolException($"The point ({atX}, {atY}) is outside any picture. x and y are 0 to {ConnectorLimits.MaxPictureSide - 1}, in the last picture's pixels.");
        }

        return (element, x, y);
    }

    /// <summary>The keys to press, each from the fixed list the sandbox tools use, in lower case.</summary>
    private static List<string> Keys(JsonElement arguments)
    {
        List<string> keys = arguments.ValueKind is JsonValueKind.Object
            && arguments.TryGetProperty("keys", out var value)
            && value.ValueKind is JsonValueKind.Array
            && value.EnumerateArray().All(key => key.ValueKind is JsonValueKind.String)
                ? [.. value.EnumerateArray().Select(key => (key.GetString() ?? string.Empty).Trim().ToLowerInvariant())]
                : throw new BuiltinToolException("The argument keys is required and is a list of key names.");

        if (keys.Count is 0 or > ConnectorLimits.MaxKeysAtOnce)
        {
            throw new BuiltinToolException($"Press 1 to {ConnectorLimits.MaxKeysAtOnce} keys at once.");
        }

        return keys.FirstOrDefault(key => !DesktopCommands.KeyNames.Contains(key)) is { } unknown
            ? throw new BuiltinToolException($"There is no key named \"{unknown}\". Use a letter, a digit, or one of: {string.Join(", ", DesktopCommands.KeyNames.Where(key => key.Length > 1))}.")
            : keys;
    }

    private static string RequiredId(JsonElement arguments, string name) =>
        Id(arguments, name) ?? throw new BuiltinToolException($"The argument {name} is required and must be text.");

    /// <summary>A window or element id, or null when it is left out. One that is too long or holds a control character is refused.</summary>
    private static string? Id(JsonElement arguments, string name)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        var id = value.ValueKind is JsonValueKind.String
            ? value.GetString() ?? string.Empty
            : throw new BuiltinToolException($"The argument {name} is text.");

        if (string.IsNullOrWhiteSpace(id))
        {
            return null;
        }

        return id.Length > ConnectorLimits.MaxScreenIdCharacters || id.Any(char.IsControl)
            ? throw new BuiltinToolException($"The argument {name} is an id of at most {ConnectorLimits.MaxScreenIdCharacters} characters, as local_windows or local_look gave it.")
            : id;
    }

    private static string? ComputerName(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Object
        && arguments.TryGetProperty("computer", out var value)
        && value.ValueKind is JsonValueKind.String
        && !string.IsNullOrWhiteSpace(value.GetString())
            ? value.GetString()
            : null;

    #endregion
}
