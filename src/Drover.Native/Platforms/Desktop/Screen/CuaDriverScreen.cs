namespace Drover.Native.Platform;

/// <summary>
/// This computer's screen through the pinned driver: each <see cref="IScreen"/> member is one or two calls of the
/// driver's MCP tools, and this file is the only place that knows their names and arguments
/// (docs/architecture/22-your-own-computer.md, "The driver"). <see cref="ScreenJobs"/> checked every job before it
/// reached here. What the driver answers is data: a size, a list, a tree, a picture, and a code that is compared
/// with a fixed list. Its words are never followed, never shown to the person, and never logged. Each answer is cut to
/// a bound before it is used.
/// </summary>
/// <param name="driver">The driver's child process.</param>
/// <param name="system">What is asked of the system itself, beside the driver.</param>
/// <param name="onEnd">Called when this screen is let go, after the driver ended.</param>
internal sealed class CuaDriverScreen(DriverProcess driver, ScreenSystem system, Action? onEnd = null) : IScreen, IAsyncDisposable, IDisposable
{
    #region Private Fields

    private readonly Lock gate = new();

    /// <summary>The driver's own name for the tree of the last look at each window, which its element names start with.</summary>
    private readonly Dictionary<string, string> snapshots = [];

    /// <summary>How many pixels of the driver's picture one pixel of the picture sent stands for, where this app made it smaller.</summary>
    private readonly Dictionary<string, double> scales = [];

    /// <summary>The programs <see cref="Opener"/> found that <see cref="Open"/> has not started yet, by the id given for each.</summary>
    private readonly Dictionary<string, DesktopProgram> resolved = [];

    #endregion

    #region Constants

    public const string ListWindowsTool = "list_windows";

    public const string WindowStateTool = "get_window_state";

    public const string DesktopStateTool = "get_desktop_state";

    public const string ScreenSizeTool = "get_screen_size";

    public const string ClickTool = "click";

    public const string TypeTool = "type_text";

    public const string KeyTool = "press_key";

    public const string ChordTool = "hotkey";

    public const string ScrollTool = "scroll";

    public const string ClipboardReadTool = "clipboard_read";

    public const string ClipboardWriteTool = "clipboard_write";

    public const string ClipboardUnavailableSentence = "This computer's clipboard could not be used. Try again, or ask the person to copy it themselves.";

    public const string NotDoneSentence = "The screen did not do that. Look at the window again, then try once more.";

    public const string StaleElementSentence = "That element is from an earlier look. Look at the window again and name an element from its tree.";

    public const string UnknownKeySentence = "This computer's screen cannot press one of those keys.";

    public const string TreeHeader = "Name an element by the number in its brackets: [12] is element 12.";

    public const string OpenRefusedSentence =
        "This computer cannot say which program an app's name or a link would start, so a bot cannot open one. Open it from the windows instead: a click on its icon, or a key such as super.";

    /// <summary>The code the driver gives an action it cannot do without bringing the window forward.</summary>
    public const string BackgroundCode = "background_unavailable";

    /// <summary>The most programs kept between finding one and starting it.</summary>
    public const int MaxResolved = 16;

    /// <summary>The most windows read from one list.</summary>
    public const int MaxWindows = 400;

    /// <summary>The most characters of a window's title that are kept.</summary>
    public const int MaxTitleCharacters = 256;

    /// <summary>The most elements of a tree read to find a password field.</summary>
    public const int MaxElements = 5000;

    public static readonly TimeSpan CallLimit = TimeSpan.FromSeconds(30);

    public static readonly TimeSpan LookLimit = TimeSpan.FromSeconds(60);

    private static readonly byte[] pngSignature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];

    /// <summary>The key names <see cref="ScreenKeys.Names"/> has that the driver calls something else.</summary>
    private static readonly Dictionary<string, string> driverKeys = new(StringComparer.Ordinal)
    {
        ["esc"] = "escape",
        ["page_up"] = "pageup",
        ["page_down"] = "pagedown",
        ["minus"] = "-",
        ["equal"] = "=",
        ["period"] = ".",
        ["comma"] = ",",
        ["slash"] = "/",
    };

    private static readonly Dictionary<string, string> driverModifiers = new(StringComparer.Ordinal)
    {
        ["ctrl"] = "ctrl",
        ["control"] = "ctrl",
        ["ctrl_left"] = "ctrl",
        ["ctrl_right"] = "ctrl",
        ["alt"] = "alt",
        ["alt_left"] = "alt",
        ["alt_right"] = "alt",
        ["shift"] = "shift",
        ["shift_left"] = "shift",
        ["shift_right"] = "shift",
        ["super"] = "super",
    };

    /// <summary>Keys of the fixed list the driver has no name for.</summary>
    private static readonly HashSet<string> keysTheDriverLacks = ["caps_lock", "menu"];

    #endregion

    #region Interface Implementations

    public async Task<ScreenSize> Size(CancellationToken cancellationToken)
    {
        var answer = await Call(ScreenSizeTool, [], CallLimit, cancellationToken);

        var data = answer.Data();
        var width = data is { } wide ? DriverAnswer.Number(wide, "width") : null;
        var height = data is { } high ? DriverAnswer.Number(high, "height") : null;

        return width is >= 1 and <= 16384 && height is >= 1 and <= 16384
            ? new ScreenSize((int)width, (int)height)
            : throw new DriverFailedException("The screen driver gave no size for the display.");
    }

    public Task<bool> Locked(CancellationToken cancellationToken) => system.Locked(cancellationToken);

    public async Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken) =>
        [.. (await List(cancellationToken)).Select(window => new ScreenWindow(window.Id, window.App, window.Title, system.AppOf(window.Pid)))];

    /// <summary>
    /// The window in front, which is the one the person is in. The driver gives each window its place in the stack;
    /// where it gives none, no window is said to have focus.
    /// </summary>
    public async Task<string?> Focused(CancellationToken cancellationToken) =>
        (await List(cancellationToken)).Where(window => window.Front is not null).MaxBy(window => window.Front)?.Id;

    public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) =>
        Capture(window, new ScreenPictureAsk(ConnectorLimits.MaxPictureSide, null), cancellationToken);

    /// <summary>
    /// The driver is asked for the picture at the side wanted. A JPEG is made here from what it sent, and where that
    /// cannot be done the PNG at that side goes instead: a look never fails for its encoding.
    /// </summary>
    public async Task<ScreenCapture> Capture(string? window, ScreenPictureAsk ask, CancellationToken cancellationToken)
    {
        var side = Math.Clamp(ask.Side, ConnectorLimits.MinPictureSide, ConnectorLimits.MaxPictureSide);
        var wanted = ask with { Side = side };

        if (window is null)
        {
            var display = await Call(
                DesktopStateTool,
                new JsonObject { ["max_image_dimension"] = side },
                LookLimit,
                cancellationToken);
            return Pictured(null, display, null, wanted);
        }

        var (answer, tree) = await WindowState(window, side, cancellationToken);
        return Pictured(window, answer, tree, wanted);
    }

    public async Task<string?> ReadTree(string window, CancellationToken cancellationToken)
    {
        var (_, tree) = await WindowState(window, null, cancellationToken);
        return tree;
    }

    /// <summary>
    /// Read from the window's tree as the driver gives it now. A named element is open unless the tree marks it as a
    /// password field. With no element named, the keyboard could be anywhere in the window: it is open only when the
    /// whole tree was read and holds no password field at all.
    /// </summary>
    public async Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken)
    {
        var target = Target(window);
        var arguments = target.Arguments();
        arguments["include_screenshot"] = false;
        arguments["include_accessibility_tree"] = true;
        arguments["tree_format"] = "elements";
        var answer = await Call(WindowStateTool, arguments, CallLimit, cancellationToken);

        if (answer.IsError || answer.Data() is not { } data
            || !data.TryGetProperty("elements", out var elements) || elements.ValueKind is not JsonValueKind.Array)
        {
            return ScreenField.Unknown;
        }

        var whole = DriverAnswer.Flag(data, "truncated") is not true
            && DriverAnswer.Flag(data, "degraded") is not true
            && DriverAnswer.Flag(data, "elements_complete") is not false
            && elements.GetArrayLength() <= MaxElements;
        var read = elements.EnumerateArray().Take(MaxElements).ToList();

        if (element is null)
        {
            return whole && !read.Any(IsPassword) ? ScreenField.Open : ScreenField.Unknown;
        }

        var index = ElementIndex(element);
        var found = read.Where(item => DriverAnswer.Number(item, "element_index") == index).Take(1).ToList();

        return found switch
        {
            [] => ScreenField.Unknown,
            [var item] when IsPassword(item) => ScreenField.Secure,
            _ => ScreenField.Open,
        };
    }

    public async Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken)
    {
        var arguments = Aimed(window, target, required: true);
        arguments["button"] = button switch
        {
            ScreenButton.Right => "right",
            ScreenButton.Middle => "middle",
            _ => "left",
        };
        arguments["count"] = twice ? 2 : 1;
        arguments["delivery_mode"] = Delivery(foreground);
        return Came(await Call(ClickTool, arguments, CallLimit, cancellationToken), foreground);
    }

    public async Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken)
    {
        var arguments = Aimed(window, new ScreenTarget(element, null, null), required: false);
        arguments["text"] = text;

        // The background is the driver's own default for text and keys; only the other way is asked for by name.
        if (foreground)
        {
            arguments["delivery_mode"] = Delivery(true);
        }

        return Came(await Call(TypeTool, arguments, CallLimit, cancellationToken), foreground);
    }

    public async Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken)
    {
        if (keys.Any(keysTheDriverLacks.Contains))
        {
            throw new ConnectorRefusedException(UnknownKeySentence);
        }

        var arguments = Target(window).Arguments();
        List<string> modifiers = [.. keys.Where(driverModifiers.ContainsKey).Select(held => driverModifiers[held]).Distinct()];
        List<string> others = [.. keys.Where(named => !driverModifiers.ContainsKey(named)).Select(named => driverKeys.GetValueOrDefault(named, named))];
        string tool;

        if (others is [var one])
        {
            tool = KeyTool;
            arguments["key"] = one;
            arguments["modifiers"] = new JsonArray([.. modifiers.Select(modifier => (JsonNode)modifier)]);
        }
        else
        {
            // Modifiers alone, or several keys at once, are a chord, which the driver takes as one list.
            tool = ChordTool;
            arguments["keys"] = new JsonArray([.. modifiers.Concat(others).Select(pressed => (JsonNode)pressed)]);
        }

        if (foreground)
        {
            arguments["delivery_mode"] = Delivery(true);
        }

        return Came(await Call(tool, arguments, CallLimit, cancellationToken), foreground);
    }

    public async Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken)
    {
        var arguments = Aimed(window, target, required: false);
        arguments["direction"] = direction.ToString().ToLowerInvariant();
        arguments["by"] = "line";
        arguments["amount"] = clicks;
        arguments["delivery_mode"] = Delivery(foreground);
        return Came(await Call(ScrollTool, arguments, CallLimit, cancellationToken), foreground);
    }

    /// <summary>
    /// The program the name or the link would start, found by this computer's own records and not by the driver, which
    /// cannot say which program it would start before it runs: <see cref="DesktopOpening"/> reads it, and
    /// <see cref="ScreenJobs"/> checks it as any app. The resolved program is kept under the id this returns, so
    /// <see cref="Open"/> starts that program and no name or link is looked up a second time.
    /// </summary>
    public async Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken)
    {
        var opening = system.Opening ?? throw new ConnectorRefusedException(OpenRefusedSentence);
        var program = await opening.Resolve(app, link, cancellationToken);
        var id = Guid.NewGuid().ToString("N");

        lock (gate)
        {
            if (resolved.Count >= MaxResolved)
            {
                resolved.Remove(resolved.Keys.First());
            }

            resolved[id] = program;
        }

        return new ScreenWindow(id, program.Name, null, program.AppId);
    }

    /// <summary>
    /// Starts the program <see cref="Opener"/> resolved under the app's id: its file and arguments exactly, with no
    /// shell. An id this screen did not give, one already used, or a link other than the one resolved is refused.
    /// </summary>
    public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken)
    {
        DesktopProgram? program;

        lock (gate)
        {
            resolved.Remove(app.Id, out program);
        }

        if (system.Opening is not { } opening
            || program is null
            || !string.Equals(program.AppId, app.AppId, StringComparison.Ordinal)
            || !string.Equals(program.Link, link?.AbsoluteUri, StringComparison.Ordinal))
        {
            throw new ConnectorRefusedException(NotDoneSentence);
        }

        opening.Start(program);
        return Task.FromResult(ScreenAct.Done);
    }

    /// <summary>
    /// Nothing is held between two calls: the driver presses and lets go inside each of its own actions, and an
    /// action that was stopped was told so (<see cref="DriverProcess"/> sends the cancellation). So there is nothing
    /// here to let go.
    /// </summary>
    public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

    public async ValueTask DisposeAsync()
    {
        await driver.DisposeAsync();
        onEnd?.Invoke();
    }

    /// <summary>The app is closing: the driver is ended at once, so it never outlives the app.</summary>
    public void Dispose()
    {
        driver.Dispose();
        onEnd?.Invoke();
    }


    /// <summary>
    /// The clipboard's text, asked of the driver on purpose: its read gives the kinds the clipboard holds, and its text
    /// only when asked. Cut a character past what a bot is given, so <see cref="ScreenJobs"/> can tell a longer one.
    /// </summary>
    public async Task<string?> ReadClipboard(CancellationToken cancellationToken)
    {
        var answer = await Call(ClipboardReadTool, new JsonObject { ["include_text"] = true }, CallLimit, cancellationToken);

        if (answer.IsError || answer.Data() is not { } data)
        {
            throw new ConnectorRefusedException(ClipboardUnavailableSentence);
        }

        return DriverAnswer.Text(data, "text") is { Length: > 0 } text ? Bounded(text, ConnectorLimits.MaxClipboardCharacters + 1) : null;
    }

    public async Task WriteClipboard(string text, CancellationToken cancellationToken)
    {
        var answer = await Call(ClipboardWriteTool, new JsonObject { ["text"] = text }, CallLimit, cancellationToken);

        if (answer.IsError || (answer.Data() is { } data && DriverAnswer.Text(data, "effect") == "refused"))
        {
            throw new ConnectorRefusedException(ClipboardUnavailableSentence);
        }
    }

    #endregion

    #region Calling The Driver

    private async Task<DriverAnswer> Call(string tool, JsonObject arguments, TimeSpan limit, CancellationToken cancellationToken)
    {
        if (driver.Ended)
        {
            throw new DriverFailedException("The screen driver is not running.");
        }

        return await driver.Call(tool, arguments, limit, cancellationToken);
    }

    /// <summary>The windows on the screen now, as the driver lists them, each cut to its bounds.</summary>
    private async Task<List<Listed>> List(CancellationToken cancellationToken)
    {
        var answer = await Call(ListWindowsTool, new JsonObject { ["on_screen_only"] = true }, CallLimit, cancellationToken);

        if (answer.IsError || answer.Data() is not { } data
            || !data.TryGetProperty("windows", out var windows) || windows.ValueKind is not JsonValueKind.Array)
        {
            throw new DriverFailedException("The screen driver gave no list of windows.");
        }

        List<Listed> listed = [];

        foreach (var window in windows.EnumerateArray().Take(MaxWindows))
        {
            if (DriverAnswer.Number(window, "window_id") is not { } id
                || DriverAnswer.Number(window, "pid") is not { } pid
                || pid is <= 0 or > int.MaxValue
                || DriverAnswer.Flag(window, "minimized") is true)
            {
                continue;
            }

            listed.Add(new Listed(
                $"{pid}.{id}",
                (int)pid,
                Bounded(DriverAnswer.Text(window, "app_name"), ScreenJobs.MaxNameCharacters),
                DriverAnswer.Text(window, "title") is { Length: > 0 } title ? Bounded(title, MaxTitleCharacters) : null,
                DriverAnswer.Number(window, "z_index")));
        }

        return listed;
    }

    /// <summary>
    /// Refresh the element snapshot for either kind of look: with a picture at most <paramref name="side"/> on its
    /// longest side, or with none. Only a picture establishes a scale.
    /// </summary>
    private async Task<(DriverAnswer Answer, string? Tree)> WindowState(
        string window,
        int? side,
        CancellationToken cancellationToken)
    {
        var picture = side is not null;
        var arguments = Target(window).Arguments();
        arguments["include_screenshot"] = picture;
        arguments["include_accessibility_tree"] = true;
        arguments["tree_format"] = "markdown";

        if (side is { } longest)
        {
            arguments["max_image_dimension"] = longest;
        }

        var answer = await Call(WindowStateTool, arguments, picture ? LookLimit : CallLimit, cancellationToken);

        if (answer.IsError)
        {
            throw new DriverFailedException(picture
                ? "The screen driver gave no picture."
                : "The screen driver gave no accessibility tree.");
        }

        var data = answer.Data();
        var tree = data is { } held
            ? DriverAnswer.Text(held, "tree_markdown")
            : string.Join('\n', answer.Texts);

        lock (gate)
        {
            scales.Remove(window);

            if (data is { } named && DriverAnswer.Text(named, "snapshot_id") is { Length: > 0 and <= 64 } snapshot)
            {
                snapshots[window] = snapshot;
            }
            else
            {
                snapshots.Remove(window);
            }
        }

        var text = Bounded(tree, ScreenJobs.MaxTreeCharacters);
        return (answer, string.IsNullOrWhiteSpace(text) ? null : $"{TreeHeader}\n{text}");
    }

    /// <summary>
    /// The picture of an answer as a PNG no longer than the side asked for, or a JPEG of it where one was asked for
    /// and can be made. The driver is asked for that size; where it sent another, or another format, the system's own
    /// picture code makes it one.
    /// </summary>
    private ScreenCapture Pictured(string? window, DriverAnswer answer, string? tree, ScreenPictureAsk ask)
    {
        if (answer.IsError || answer.Picture is not { Length: > 0 } picture)
        {
            throw new DriverFailedException("The screen driver gave no picture.");
        }

        var (width, height) = PngSize(picture);
        var png = Math.Min(width, height) >= 1 && Math.Max(width, height) <= ask.Side
            ? new ScreenCapture(picture, width, height, tree)
            : system.AsPng(picture, ask.Side) is { } made
                ? made with { Tree = tree }
                : throw new DriverFailedException("The screen driver's picture could not be read.");
        var sent = ask.Quality is { } quality && AsJpeg(picture, ask.Side, quality, png) is { } jpeg
            ? jpeg with { Tree = tree }
            : png;

        if (window is not null)
        {
            lock (gate)
            {
                scales[window] = width > sent.Width ? (double)width / sent.Width : 1;
            }
        }

        return sent;
    }

    /// <summary>
    /// The picture as a JPEG at <paramref name="quality"/>, the same size as the PNG it stands in for, or null where it
    /// cannot be made so.
    /// </summary>
    private ScreenCapture? AsJpeg(byte[] picture, int side, int quality, ScreenCapture png) =>
        system.AsJpeg?.Invoke(picture, side, quality) is { } jpeg
        && PictureFormat.MediaType(jpeg.Picture) == PictureFormat.Jpeg
        && (jpeg.Width, jpeg.Height) == (png.Width, png.Height)
            ? jpeg with { MediaType = PictureFormat.Jpeg }
            : null;

    /// <summary>
    /// What an action came to, read from the driver's codes. An action it refused for want of the foreground is the
    /// one answer <see cref="ScreenJobs"/> acts on; any other refusal is told to the bot in this app's own words.
    /// </summary>
    private static ScreenAct Came(DriverAnswer answer, bool foreground)
    {
        var data = answer.Data();
        var effect = data is { } read ? DriverAnswer.Text(read, "effect") : null;

        if (!answer.IsError && effect != "refused")
        {
            return ScreenAct.Done;
        }

        var error = data is { } held && held.TryGetProperty("error", out var given) ? given : (JsonElement?)null;
        var code = (error is { } coded ? DriverAnswer.Text(coded, "code") : null)
            ?? (data is { } flat ? DriverAnswer.Text(flat, "code") : null);
        var toForeground = data is { } asked && asked.TryGetProperty("escalation", out var escalation)
            && DriverAnswer.Text(escalation, "target") == "foreground";

        if (!foreground && (toForeground || code?.StartsWith(BackgroundCode, StringComparison.Ordinal) is true))
        {
            return ScreenAct.NotInBackground;
        }

        throw new ConnectorRefusedException(NotDoneSentence);
    }

    #endregion

    #region Windows And Elements

    /// <summary>
    /// The process and the window an id of ours names. A window of a program that runs as administrator is refused
    /// in words before the driver is asked anything about it.
    /// </summary>
    private WindowTarget Target(string window)
    {
        var parts = window.Split('.', 2);

        if (parts.Length != 2
            || !int.TryParse(parts[0], NumberStyles.None, CultureInfo.InvariantCulture, out var pid)
            || !long.TryParse(parts[1], NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var id))
        {
            throw new ConnectorRefusedException(ScreenJobs.NotListedSentence);
        }

        if (system.Elevated(pid))
        {
            throw new ConnectorRefusedException(ScreenPlatform.ElevatedSentence);
        }

        return new WindowTarget(pid, id);
    }

    /// <summary>The arguments that aim an action: the window, and an element of its last tree or a point of its last picture.</summary>
    private JsonObject Aimed(string window, ScreenTarget target, bool required)
    {
        var arguments = Target(window).Arguments();

        if (target.Element is { } element)
        {
            arguments["element_token"] = Token(window, element);
        }
        else if (target is { X: { } x, Y: { } y })
        {
            double scale;

            lock (gate)
            {
                scale = scales.GetValueOrDefault(window, 1);
            }

            arguments["x"] = Math.Round(x * scale);
            arguments["y"] = Math.Round(y * scale);
        }
        else if (required)
        {
            throw new ConnectorRefusedException(ScreenJobs.IncompleteSentence);
        }

        return arguments;
    }

    /// <summary>The driver's name for an element: the tree of the last look at the window, and the element's number in it.</summary>
    private string Token(string window, string element)
    {
        string? snapshot;

        lock (gate)
        {
            snapshot = snapshots.GetValueOrDefault(window);
        }

        return snapshot is not null && ElementIndex(element) is { } index
            ? $"{snapshot}:{index}"
            : throw new ConnectorRefusedException(StaleElementSentence);
    }

    /// <summary>The number of an element as a bot names it: <c>12</c>, or <c>[12]</c> as the tree writes it.</summary>
    private static long? ElementIndex(string element) =>
        long.TryParse(element.AsSpan().Trim().TrimStart('[').TrimEnd(']'), NumberStyles.None, CultureInfo.InvariantCulture, out var index)
            ? index
            : null;

    private static bool IsPassword(JsonElement element) => DriverAnswer.Flag(element, "is_password") is true;

    private static string Delivery(bool foreground) => foreground ? "foreground" : "background";

    /// <summary>Text from the driver with its control characters taken out, cut at a length.</summary>
    private static string Bounded(string? text, int most)
    {
        if (string.IsNullOrEmpty(text))
        {
            return string.Empty;
        }

        var kept = new StringBuilder(Math.Min(text.Length, most));

        foreach (var character in text)
        {
            if (kept.Length >= most)
            {
                break;
            }

            if (!char.IsControl(character) || character is '\n' or '\t')
            {
                kept.Append(character);
            }
        }

        return kept.ToString();
    }

    /// <summary>The width and height a PNG says it has, or nothing for bytes that are not one.</summary>
    private static (int Width, int Height) PngSize(byte[] picture) =>
        picture.Length >= 24 && picture.AsSpan().StartsWith(pngSignature)
            ? (BinaryPrimitives.ReadInt32BigEndian(picture.AsSpan(16)), BinaryPrimitives.ReadInt32BigEndian(picture.AsSpan(20)))
            : (0, 0);

    #endregion

    #region Nested Types

    private sealed record Listed(string Id, int Pid, string App, string? Title, long? Front);

    private readonly record struct WindowTarget(int Pid, long Window)
    {
        public JsonObject Arguments() => new() { ["pid"] = Pid, ["window_id"] = Window };
    }

    #endregion
}


/// <summary>
/// What the screen asks of the system itself, beside the driver: the name of the program a window belongs to, whether
/// the computer is locked, whether a program runs as administrator, and a picture made a PNG, or a JPEG at a quality,
/// of a size that can be sent, and what finds the program a name or a link would start. Read from the system and not
/// from the driver, since refusals go by them. With no opening, nothing opens by name or link; with no way to make a
/// JPEG, a look asked for one gets the PNG.
/// </summary>
internal sealed record ScreenSystem(
    Func<int, string?> AppOf,
    Func<CancellationToken, Task<bool>> Locked,
    Func<int, bool> Elevated,
    Func<byte[], int, ScreenCapture?> AsPng,
    DesktopOpening? Opening = null,
    Func<byte[], int, int, ScreenCapture?>? AsJpeg = null);
