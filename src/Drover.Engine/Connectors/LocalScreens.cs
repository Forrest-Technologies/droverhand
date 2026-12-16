namespace Drover.Engine.Connectors;

/// <summary>
/// What the ten screen tools do on the server: check, when the call runs, every rule the run was offered them under,
/// find the computer the call means among those of the run's own person, decide whether the call waits for that
/// person's approval of the screen in this conversation, and hand the job to <see cref="ConnectorBroker"/>. The
/// approval is its own: one for the computer's folders never covers its screen, nor the reverse. No tenant scope is open while a job waits. A picture goes from the job's outcome to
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

    /// <summary>The JPEG quality a look asks for: text on a screen stays sharp at it.</summary>
    public const int LookQuality = 85;

    public const string TurnedOff =
        "Bots using the screen of a person's own computer is turned off on this server (deployment rule AllowLocalScreen).";

    public const string AttendedOnlySentence =
        "Bots can use a person's screen only in a conversation that person started with their own message. A routine never can, because nobody may be at the computer.";

    public const string NoScreenSentence =
        "None of this person's computers offers its screen right now. They turn on \"Let bots use this screen\" in the desktop app on that computer and keep the app open.";

    public const string CannotSeeSentence =
        "No image support. Use local_look with a window and treeOnly true, or configure a screen reader.";

    public const string NoPictureSentence = "The picture did not arrive. Try again.";

    public const string SharedConsentSentence =
        "Everyone in this conversation sees what it does and what it tells them about your screen.";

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

    /// <summary>What the card says approving lets the bots do.</summary>
    public static string ConsentSentence(string botName, string computerName) =>
        $"{botName} and the bots it hands work to want to use the screen of {computerName} for this conversation. They can see the apps on it, use them, and read and write its clipboard. The computer asks you before a bot first acts there.";

    /// <summary>
    /// True when the call waits for its person: no approval of this computer's screen for the root bot in the root
    /// conversation, or one given while the conversation was private that is now shared. A call no computer can
    /// take waits too, and is then refused with no card.
    /// </summary>
    public async Task<bool> RequiresApproval(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var found = await Find(call, cancellationToken, checkApproval: true);
        return !found.Approved;
    }

    /// <summary>
    /// Why a held call is refused with no card: a rule it was offered under no longer holds, or it names no computer
    /// that offers its screen.
    /// </summary>
    public async Task<string?> RefuseBeforeAsking(BuiltinToolCall call, CancellationToken cancellationToken) =>
        (await Find(call, cancellationToken)).Refusal;

    /// <summary>
    /// Binds the computer the person approves into the call's arguments, so the answer approves that computer's
    /// screen and no other, and says what the approval lets the bots do. The sentence names the computer, so the
    /// card is given nothing else to show.
    /// </summary>
    public async Task<ToolApprovalPreparation> PrepareApproval(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var found = await Find(call, cancellationToken);

        if (found.Computer is not { } computer || found.Reach is not { } reach)
        {
            throw new BuiltinToolException(found.Refusal!);
        }

        var botName = found.RootBot ?? "This bot";
        var arguments = JsonNode.Parse(call.Arguments.GetRawText()) as JsonObject ?? [];
        arguments["computer"] = computer.Name;
        var consent = ConsentSentence(botName, computer.Name);

        if (reach.Shared)
        {
            consent = $"{consent} {SharedConsentSentence}";
        }

        return new ToolApprovalPreparation(
            JsonSerializer.SerializeToElement(arguments),
            [new ToolApprovalDetail(ToolApprovalRequested.ConsentDetail, consent)]);
    }

    public async Task<JsonElement> Windows(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenJob(RunOf(reach), ConversationOf(reach), bot);
        var outcome = await broker.RunJob(call, computer.Id, ConnectorJobKind.ScreenWindows, JsonSerializer.SerializeToElement(request), cancellationToken);

        // The titles of the person's windows are text from anywhere.
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenWindowsResult>(outcome);
        var android = computer.Screen!.Platform == "android";
        var canGoHome = android && call.IsToolOffered(LocalScreenTools.KeyName);
        var windows = result.Windows ?? [];
        var atHome = windows.Any(window => window.IsHome && window.Usable is true);
        return LocalTools.Result(new
        {
            computer = computer.Name,
            platform = computer.Screen.Platform,
            windows = windows.Select(window => new
            {
                window = window.Id,
                app = window.App,
                title = window.Title,
                access = !android || window.Usable is null ? null : window.Usable is true ? "app" : canGoHome ? "homeOnly" : "protected",
                role = android && window.IsHome && window.Usable is true ? "home" : null,
            }),
            home = canGoHome && !atHome ? new
            {
                tool = "local_key",
                arguments = new { computer = computer.Name, window = windows.Count > 0 ? windows[0].Id : null, keys = (string[])["home"] },
            } : null,
            next = android ? PhoneNavigation(call, atHome, canGoHome) : null,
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
        var treeOnly = TreeOnly(call.Arguments);
        var find = SearchText(call.Arguments);

        if (treeOnly && (window is null || question is not null))
        {
            throw new BuiltinToolException("For treeOnly, name a window and omit question.");
        }

        if (!treeOnly && find is not null)
        {
            throw new BuiltinToolException("Use find with treeOnly true and a window.");
        }

        var (computer, reach, bot) = await Choose(call, cancellationToken);
        // A JPEG is a tenth of a PNG to send from a phone and reads the same. An older computer sends its PNG.
        var request = new LocalScreenLookJob(RunOf(reach), ConversationOf(reach), window, bot, treeOnly, find)
        {
            Quality = treeOnly ? null : LookQuality,
        };
        var payload = JsonSerializer.SerializeToElement(request);

        if (treeOnly)
        {
            return await ReadTree(call, computer, payload, cancellationToken);
        }

        var reader = await describer.FindReader(call, cancellationToken);

        if (reader is null && !call.ModelSeesImages)
        {
            throw new BuiltinToolException(CannotSeeSentence);
        }

        var outcome = await broker.RunScreenJob(
            call, computer.Id, ConnectorJobKind.ScreenLook, payload, cancellationToken);

        // What the screen shows is text and pixels from anywhere.
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        if (outcome.Picture is not { Length: > 0 } picture
            || PictureFormat.MediaType(picture) is not { } mediaType
            || PictureFormat.Size(picture) is not { } size)
        {
            throw new BuiltinToolException(NoPictureSentence);
        }

        var tree = Read<LocalScreenLookResult>(outcome).Tree;
        var platform = computer.Screen!.Platform;

        if (reader is null)
        {
            call.Attach(new ToolImage(picture, mediaType));
            call.PreviewScreen(picture);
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

        call.PreviewScreen(picture);
        return LocalTools.Result(new { computer = computer.Name, platform, picture = "described", width = size.Width, height = size.Height, description, tree });
    }

    public async Task<JsonElement> Click(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = RequiredId(arguments, "window");
        var (element, x, y) = Target(arguments, required: true);
        var button = ComputerTools.Word<MouseButton>(arguments, "button") ?? MouseButton.Left;
        var twice = ComputerTools.Flag(arguments, "double");
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenClickJob(RunOf(reach), ConversationOf(reach), window, element, x, y, button.ToString().ToLowerInvariant(), twice, bot);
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
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenTypeJob(RunOf(reach), ConversationOf(reach), window, text, element, bot);
        return await Act(call, computer, ConnectorJobKind.ScreenType, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    public async Task<JsonElement> Key(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var window = Id(arguments, "window");
        var keys = Keys(arguments);
        var repeat = ComputerTools.Integer(arguments, "repeat") ?? 1;

        if (repeat is < 1 or > ConnectorLimits.MaxNavigationPresses || repeat > 1 && !ScreenKeys.CanRepeat(keys))
        {
            throw new BuiltinToolException(
                $"Use repeat from 1 to {ConnectorLimits.MaxNavigationPresses} with one arrow, page_up or page_down.");
        }

        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var home = computer.Screen!.Platform == "android" && keys is ["home" or "super"];
        if (home)
        {
            // Older companions also understand the original Android name for Home.
            keys = ["super"];
        }
        else if (window is null)
        {
            throw new BuiltinToolException("The argument window is required except for Android Home.");
        }

        var request = new LocalScreenKeyJob(
            RunOf(reach), ConversationOf(reach), window ?? string.Empty, keys, bot, repeat == 1 ? null : repeat);
        var next = home && call.IsToolOffered(LocalScreenTools.WindowsName)
            ? "Call local_windows now to find the launcher and its dock."
            : null;
        return await Act(call, computer, ConnectorJobKind.ScreenKey, JsonSerializer.SerializeToElement(request), cancellationToken, next);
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
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenScrollJob(RunOf(reach), ConversationOf(reach), window, direction.ToString().ToLowerInvariant(), amount, element, x, y, bot);
        return await Act(call, computer, ConnectorJobKind.ScreenScroll, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    /// <summary>
    /// An app by its name, or a web link, never both. The computer finds the app that would open, and checks it as an
    /// app a bot acts in before anything opens.
    /// </summary>
    public async Task<JsonElement> Open(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var arguments = call.Arguments;
        var app = Text(arguments, "app");
        var link = Text(arguments, "link");

        if ((app is null) == (link is null))
        {
            throw new BuiltinToolException("Give app, the name of an app as the phone shows it, or link, a web link. Not both.");
        }

        if (app is not null && (app.Length > ConnectorLimits.MaxAppNameCharacters || app.Any(char.IsControl)))
        {
            throw new BuiltinToolException($"The app's name is at most {ConnectorLimits.MaxAppNameCharacters} characters on one line.");
        }

        if (link is not null
            && (link.Length > ConnectorLimits.MaxLinkCharacters
                || link.Any(character => char.IsControl(character) || char.IsWhiteSpace(character))
                || !Uri.TryCreate(link, UriKind.Absolute, out var web)
                || web.Scheme is not ("https" or "http")
                || string.IsNullOrEmpty(web.Host)))
        {
            throw new BuiltinToolException("The link is a web link that starts with https:// or http://.");
        }

        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenOpenJob(RunOf(reach), ConversationOf(reach), app, link, bot);
        return await Act(call, computer, ConnectorJobKind.ScreenOpen, JsonSerializer.SerializeToElement(request), cancellationToken);
    }


    /// <summary>
    /// The text on the computer's clipboard. A phone answers why it gives none. The computer drops text that looks like
    /// a secret, and the server asks again before the text becomes a result, so a secret is never in a run event
    /// whichever side is wrong. What the clipboard holds is text from anywhere.
    /// </summary>
    public async Task<JsonElement> ClipboardRead(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenJob(RunOf(reach), ConversationOf(reach), bot);
        var outcome = await broker.RunJob(call, computer.Id, ConnectorJobKind.ScreenClipboardRead, JsonSerializer.SerializeToElement(request), cancellationToken);

        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenClipboardResult>(outcome);

        if (ClipboardText.LooksSecret(result.Text ?? string.Empty))
        {
            return LocalTools.Result(new { computer = computer.Name, error = ClipboardText.SecretSentence });
        }

        return LocalTools.Result(new
        {
            computer = computer.Name,
            platform = computer.Screen!.Platform,
            text = result.Text,
            truncated = result.Truncated ? true : (bool?)null,
        });
    }

    /// <summary>
    /// Puts text on the clipboard. The text is an argument, so it is in the run's events: text that looks like a
    /// secret is refused here, before a job exists, and the same refusal is made again on the computer.
    /// </summary>
    public async Task<JsonElement> ClipboardWrite(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var text = call.Arguments.ValueKind is JsonValueKind.Object
            && call.Arguments.TryGetProperty("text", out var value)
            && value.ValueKind is JsonValueKind.String
                ? value.GetString() ?? string.Empty
                : throw new BuiltinToolException("The argument text is required and is text.");

        if (text.Length is 0 or > ConnectorLimits.MaxClipboardCharacters)
        {
            throw new BuiltinToolException($"The text is 1 to {ConnectorLimits.MaxClipboardCharacters} characters long.");
        }

        if (ClipboardText.LooksSecret(text))
        {
            throw new BuiltinToolException(ClipboardText.SecretSentence);
        }

        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenClipboardWriteJob(RunOf(reach), ConversationOf(reach), text, bot);
        return await Act(call, computer, ConnectorJobKind.ScreenClipboardWrite, JsonSerializer.SerializeToElement(request), cancellationToken);
    }

    /// <summary>
    /// The notifications showing on the phone, as text. The phone leaves out those of apps no bot is let into, and
    /// they are text from anywhere.
    /// </summary>
    public async Task<JsonElement> Notifications(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var (computer, reach, bot) = await Choose(call, cancellationToken);
        var request = new LocalScreenJob(RunOf(reach), ConversationOf(reach), bot);
        var outcome = await broker.RunJob(call, computer.Id, ConnectorJobKind.ScreenNotifications, JsonSerializer.SerializeToElement(request), cancellationToken);

        // What the notifications say was written by apps and by whoever wrote to the person.
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenNotificationsResult>(outcome);
        return LocalTools.Result(new
        {
            computer = computer.Name,
            platform = computer.Screen!.Platform,
            notifications = (result.Notifications ?? []).Select(Notified),
            truncated = result.Truncated,
        });
    }

    #endregion

    #region Choosing A Screen

    /// <summary>
    /// The computer the call runs on, with every rule read again when it runs: the server may have turned the screen
    /// off or the computer may have stopped offering it since the call was offered. Read as the run's person, so
    /// row-level security leaves out every other member's computer. The
    /// computer picked now must be one whose screen its person allowed in this conversation. With it comes the name
    /// of the bot the person talks to there, the root run's bot, which every job carries so the computer can tell
    /// its person who asks: the approval and each app's yes are for that bot and the bots it hands work to.
    /// </summary>
    internal async Task<(Connector Computer, LocalReach Reach, string? Bot)> Choose(BuiltinToolCall call, CancellationToken cancellationToken)
    {
        var found = await Find(call, cancellationToken, checkApproval: true);

        if (found.Computer is not { } computer || found.Reach is not { } reach)
        {
            throw new BuiltinToolException(found.Refusal!);
        }

        return found.Approved
            ? (computer, reach, found.RootBot)
            : throw new BuiltinToolException(
                $"The screen of {computer.Name} was not allowed in this conversation. Name the computer its person allowed, or ask again.");
    }

    /// <summary>
    /// The computer a call means, the run's reach and the root bot's name, or the sentence that says why it may use
    /// none.
    /// </summary>
    private Task<ScreenAccess> Find(
        BuiltinToolCall call,
        CancellationToken cancellationToken,
        bool checkApproval = false)
    {
        if (!deployment.Value.Rules.AllowLocalConnectors)
        {
            return Task.FromResult(new ScreenAccess(Refusal: ConnectorService.TurnedOff));
        }

        if (!deployment.Value.Rules.AllowLocalScreen)
        {
            return Task.FromResult(new ScreenAccess(Refusal: TurnedOff));
        }

        return call.Tenant.Transact(
            services => ReadAccess(services, call, checkApproval, cancellationToken),
            cancellationToken);
    }

    private async Task<ScreenAccess> ReadAccess(
        IServiceProvider services,
        BuiltinToolCall call,
        bool checkApproval,
        CancellationToken cancellationToken)
    {
        var reach = await LocalReach.Read(services, call.RunId, hub.HasOpenClaim, time.GetUtcNow(), cancellationToken);

        if (reach.Kind is not LocalRootKind.Attended)
        {
            return new ScreenAccess(Refusal: AttendedOnlySentence);
        }

        var bots = services.GetRequiredService<BotRepository>();
        var bot = await bots.FindBot(call.BotId, cancellationToken);

        var (picked, refusal) = Pick(reach, ComputerName(call.Arguments));

        if (picked is null)
        {
            return new ScreenAccess(Refusal: refusal);
        }

        var root = reach.RootBotId == call.BotId ? bot : await bots.FindBot(reach.RootBotId, cancellationToken);
        var computer = picked.Connector;
        var approval = checkApproval
            ? await services.GetRequiredService<ConnectorRepository>().FindApproval(
                computer.Id, reach.RootThreadId, reach.RootBotId, ConnectorApprovalScope.Screen, cancellationToken)
            : null;
        var approved = approval is not null && (!reach.Shared || approval.ApprovedShared);
        return new ScreenAccess(computer, reach, root?.Name, Approved: approved);
    }

    /// <summary>The computer a call means: the one it names, or the only one that offers its screen. Else why none.</summary>
    private static (LocalComputer? Computer, string? Refusal) Pick(LocalReach reach, string? name)
    {
        var offered = Offered(reach);

        // A screen this bot was not chosen for is named as that, not as no screen at all.
        var unchosen = reach.Unchosen.Where(computer => computer.Connector.Screen is not null).ToList();

        if (offered.Count == 0)
        {
            return (null, reach.Usable.Count == 0 ? reach.WhyNone() : unchosen.Count > 0 ? LocalReach.UnchosenSentence : NoScreenSentence);
        }

        var names = string.Join(", ", offered.Select(computer => computer.Connector.Name));

        if (!string.IsNullOrWhiteSpace(name))
        {
            var named = offered.FirstOrDefault(computer => IsNamed(computer, name));
            return named is not null ? (named, null)
                : unchosen.Any(computer => IsNamed(computer, name)) ? (null, LocalReach.UnchosenNamedSentence(name.Trim()))
                : (null, $"No computer named {name.Trim()} offers its screen here. Use one of: {names}.");
        }

        return offered.Count == 1
            ? (offered[0], null)
            : (null, $"More than one computer offers its screen here. Name one in computer: {names}.");
    }

    private static bool IsNamed(LocalComputer computer, string name) =>
        string.Equals(computer.Connector.Name, name.Trim(), StringComparison.OrdinalIgnoreCase);

    internal static string RunOf(LocalReach reach) => reach.RootRunId.ToString("N");

    internal static string ConversationOf(LocalReach reach) => reach.RootThreadId.ToString("N");

    #endregion

    #region Jobs And Results

    private static bool TreeOnly(JsonElement arguments)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty("treeOnly", out var value))
        {
            return false;
        }

        return value.ValueKind is JsonValueKind.True or JsonValueKind.False
            ? value.GetBoolean()
            : throw new BuiltinToolException("The argument treeOnly must be true or false.");
    }

    private static string? SearchText(JsonElement arguments)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty("find", out var value))
        {
            return null;
        }

        var text = value.ValueKind is JsonValueKind.String ? value.GetString() : null;

        return string.IsNullOrWhiteSpace(text) || text.Length > ConnectorLimits.MaxTreeSearchCharacters
            || text.Any(char.IsControl)
                ? throw new BuiltinToolException(
                    $"Use 1 to {ConnectorLimits.MaxTreeSearchCharacters} plain characters in find.")
                : text;
    }

    private async Task<JsonElement> ReadTree(
        BuiltinToolCall call,
        Connector computer,
        JsonElement payload,
        CancellationToken cancellationToken)
    {
        var outcome = await broker.RunJob(call, computer.Id, ConnectorJobKind.ScreenLook, payload, cancellationToken);
        await call.Taint();

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenTreeResult>(outcome);

        if (result.Tree is null)
        {
            throw new BuiltinToolException("The computer did not return a tree. Try local_look with a picture.");
        }

        return LocalTools.Result(new
        {
            computer = computer.Name,
            platform = computer.Screen!.Platform,
            tree = result.Tree,
            truncated = result.Truncated,
        });
    }

    /// <summary>A successful list describes visible windows. It never reports a competing session.</summary>
    private static string PhoneNavigation(BuiltinToolCall call, bool atHome, bool canGoHome)
    {
        List<string> steps = [];
        if (!atHome)
        {
            steps.Add("These are visible windows. A protected window does not mean the screen is busy.");
            if (call.IsToolOffered(LocalScreenTools.OpenName))
            {
                steps.Add("To open an app by name, use local_open.");
            }

            if (canGoHome)
            {
                steps.Add("To reach the dock, go Home even from a protected window, then call local_windows again.");
            }
        }

        if ((atHome || canGoHome) && call.IsToolOffered(LocalScreenTools.LookName))
        {
            steps.Add("Read the Home launcher's dock with local_look using treeOnly true, or use question if a screen reader is configured.");
            if (call.IsToolOffered(LocalScreenTools.ClickName))
            {
                steps.Add("Tap the icon with local_click, then call local_windows.");
            }
        }

        return steps.Count == 0 ? "The Home launcher is visible." : string.Join(" ", steps);
    }

    /// <summary>One action. A refusal from the computer is a result the bot can act on, not an error.</summary>
    private async Task<JsonElement> Act(
        BuiltinToolCall call,
        Connector computer,
        ConnectorJobKind kind,
        JsonElement request,
        CancellationToken cancellationToken,
        string? next = null)
    {
        var outcome = await broker.RunJob(call, computer.Id, kind, request, cancellationToken);

        if (outcome.IsError)
        {
            return Failed(computer, outcome);
        }

        var result = Read<LocalScreenActionResult>(outcome);
        return LocalTools.Result(new
        {
            done = result.Done,
            note = string.IsNullOrWhiteSpace(result.Note) ? null : result.Note,
            next = result.Done ? next : null,
        });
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

    /// <summary>One notification as the bot reads it; the phone hides a code or a secret first, and the server hides what got past.</summary>
    private static object Notified(LocalScreenNotification notification) =>
        NotificationSecrets.LooksSecret(notification.Title, notification.Text)
            ? new { app = notification.App, title = (string?)NotificationSecrets.HiddenSentence, text = (string?)null, time = notification.Time }
            : new { app = notification.App, title = notification.Title, text = notification.Text, time = notification.Time };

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

    /// <summary>A text argument trimmed, or null when it is left out or blank.</summary>
    private static string? Text(JsonElement arguments, string name)
    {
        if (arguments.ValueKind is not JsonValueKind.Object || !arguments.TryGetProperty(name, out var value) || value.ValueKind is JsonValueKind.Null)
        {
            return null;
        }

        return value.ValueKind is JsonValueKind.String
            ? string.IsNullOrWhiteSpace(value.GetString()) ? null : value.GetString()!.Trim()
            : throw new BuiltinToolException($"The argument {name} is text.");
    }

    private static string? ComputerName(JsonElement arguments) =>
        arguments.ValueKind is JsonValueKind.Object
        && arguments.TryGetProperty("computer", out var value)
        && value.ValueKind is JsonValueKind.String
        && !string.IsNullOrWhiteSpace(value.GetString())
            ? value.GetString()
            : null;

    #endregion

    #region Nested Types

    private sealed record ScreenAccess(
        Connector? Computer = null,
        LocalReach? Reach = null,
        string? RootBot = null,
        string? Refusal = null,
        bool Approved = false);

    #endregion
}
