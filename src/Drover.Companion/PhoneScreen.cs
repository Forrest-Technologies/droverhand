namespace Drover.Companion;

/// <summary>
/// This phone's screen for <see cref="ScreenJobs"/>, through the accessibility service: the windows on the screen
/// now, a window's node tree and its picture, node actions where a bot names an element, and gestures where it names a
/// point. <see cref="ScreenJobs"/> has checked every job before a member here is called. What a screen shows is
/// handed back as data and is never read, logged or kept here; only the nodes of the last look at each window are
/// held, so an element a bot names can be found again.
/// </summary>
public sealed class PhoneScreen(
    ScreenService service,
    ILogger logger,
    Func<NotificationReader?> reader) : IScreen
{
    #region Private Fields

    private readonly Lock gate = new();

    /// <summary>The last look at each window: its nodes, where it was on the display, and its picture's size.</summary>
    private readonly Dictionary<string, Look> looks = [];

    private int homeRequested;

    private DateTimeOffset lastPictureAt = DateTimeOffset.MinValue;

    #endregion

    #region Constants

    public const string GoneElementSentence = "That element is no longer on the screen. Look at the window again.";

    public const string NoFieldSentence = "No field has the keyboard there. Click the field first, then type.";

    public const string NotTakenSentence = "The app did not take that. Look at the window again.";

    public const string NoMiddleButtonSentence = "A phone has no middle button. A left click is a tap and a right click is a long press.";

    public const string NoLinkAppSentence = "No app on this phone opens that link.";

    public const string ChooserSentence =
        "This phone asks its person which app opens that link, and a bot never answers that. Open the browser by its name and type the link instead.";

    private const string WindowPrefix = "w";

    /// <summary>The package of Android itself, whose chooser asks which app opens a link.</summary>
    private const string AndroidPackage = "android";

    private const int TapMilliseconds = 60;

    private const int LongPressMilliseconds = 650;

    private const int SwipeMilliseconds = 300;

    private const int HomeWindowRetryCount = 20;

    /// <summary>How far in from the display's edges a swipe stays, so it is never Back, Home or the notifications.</summary>
    private const int EdgeShare = 10;

    /// <summary>Android 12 and later give an accessibility service three pictures a second, Android 11 one.</summary>
    private static readonly TimeSpan pictureEvery =
        TimeSpan.FromMilliseconds(OperatingSystem.IsAndroidVersionAtLeast(31) ? 350 : 1100);

    private static readonly TimeSpan homeWindowRetryEvery = TimeSpan.FromMilliseconds(50);

    #endregion

    #region Interface Implementations

    public Task<ScreenSize> Size(CancellationToken cancellationToken)
    {
        var display = Display();
        return Task.FromResult(new ScreenSize(display.Width, display.Height));
    }

    /// <summary>Locked, or with its screen off: nobody is looking, so nothing runs.</summary>
    public Task<bool> Locked(CancellationToken cancellationToken)
    {
        var keyguard = service.GetSystemService(Context.KeyguardService) as KeyguardManager;
        var power = service.GetSystemService(Context.PowerService) as PowerManager;
        return Task.FromResult(keyguard?.IsKeyguardLocked is not false || power?.IsInteractive is not true);
    }

    public async Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken)
    {
        var homePackage = HomePackage();
        var shown = Interlocked.Exchange(ref homeRequested, 0) == 1 && homePackage is not null
            ? await PhoneWindows.WaitFor(
                Shown,
                window => IsHome(window, homePackage),
                HomeWindowRetryCount,
                homeWindowRetryEvery,
                cancellationToken)
            : Shown();
        List<ScreenWindow> windows = [];

        foreach (var window in shown)
        {
            var package = RootOf(window)?.PackageName;
            windows.Add(new ScreenWindow($"{WindowPrefix}{window.Id}", AppName(package), window.Title, package)
            {
                IsHome = PhoneWindows.IsHome(package, homePackage, window.Type == AccessibilityWindowType.Application),
            });
        }

        return windows;
    }

    /// <summary>
    /// None, always. On a phone the app in front always has focus, so focus says nothing of the person; their touch
    /// is what takes the screen back (<see cref="ScreenService"/>).
    /// </summary>
    public Task<string?> Focused(CancellationToken cancellationToken) => Task.FromResult<string?>(null);

    public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) =>
        Capture(window, new ScreenPictureAsk(ConnectorLimits.MaxPictureSide, null), cancellationToken);

    /// <summary>
    /// The picture at the side asked for, as a JPEG at the quality asked for or a PNG. The tree's points are in the
    /// pixels of this picture, and a later point is placed by it.
    /// </summary>
    public async Task<ScreenCapture> Capture(string? window, ScreenPictureAsk ask, CancellationToken cancellationToken)
    {
        var mediaType = ask.Quality is null ? PictureFormat.Png : PictureFormat.Jpeg;

        if (window is not null)
        {
            var read = ReadWindow(window, true, ask.Side, cancellationToken);
            var windowPicture = await Picture(read.Area, read.Picture, ask.Quality, cancellationToken);
            Remember(window, read, true);
            return new ScreenCapture(windowPicture, read.Picture.Width, read.Picture.Height, read.Tree?.Text)
            {
                MediaType = mediaType,
            };
        }

        var display = Display();
        var size = PhonePicture.Scaled(display.Width, display.Height, ask.Side);
        var displayPicture = await Picture(display, size, ask.Quality, cancellationToken);

        return new ScreenCapture(displayPicture, size.Width, size.Height, null) { MediaType = mediaType };
    }

    /// <summary>
    /// Reads one window's current accessibility tree without taking or encoding a picture. Element ids from this
    /// tree remain usable. Point actions require a fresh picture.
    /// </summary>
    public Task<string?> ReadTree(string window, CancellationToken cancellationToken)
    {
        var read = ReadWindow(window, false, ConnectorLimits.MaxPictureSide, cancellationToken);
        Remember(window, read, false);
        return Task.FromResult(read.Tree?.Text);
    }

    public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken)
    {
        var node = element is null ? Keyboard(window) : Element(window, element);

        return Task.FromResult(node switch
        {
            null => ScreenField.Unknown,
            { Password: true } => ScreenField.Secure,
            { Editable: true } => ScreenField.Open,
            _ => ScreenField.Unknown,
        });
    }

    public async Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken)
    {
        if (button is ScreenButton.Middle)
        {
            throw new ConnectorRefusedException(NoMiddleButtonSentence);
        }

        var press = button is ScreenButton.Right ? LongPressMilliseconds : TapMilliseconds;

        if (target.Element is { } element && !twice)
        {
            var node = Element(window, element) ?? throw new ConnectorRefusedException(GoneElementSentence);
            var action = button is ScreenButton.Right ? NodeAction.LongClick : NodeAction.Click;

            if (Nearest(node, button is ScreenButton.Right ? candidate => candidate.LongClickable : candidate => candidate.Clickable) is { } takes)
            {
                Perform(takes, action);
                return ScreenAct.Done;
            }

            // Nothing in the tree takes a click here: the app reads the touch itself, so its middle is touched.
            var (middleX, middleY) = Middle(node);
            await Gesture(window, middleX, middleY, middleX, middleY, press, false, cancellationToken);
            return ScreenAct.Done;
        }

        var (x, y) = Point(window, target);
        await Gesture(window, x, y, x, y, press, twice, cancellationToken);
        return ScreenAct.Done;
    }

    /// <summary>
    /// Adds the piece to the end of what the field holds. A piece that ends with a new line presses the field's own
    /// enter after it, and one that ends with a tab moves to the next field.
    /// </summary>
    public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken)
    {
        var field = (element is null ? Keyboard(window) : Element(window, element)) ?? throw new ConnectorRefusedException(NoFieldSentence);
        var ending = text.Length > 0 && text[^1] is '\n' or '\t' ? text[^1] : (char?)null;
        var added = ending is null ? text : text[..^1];

        if (added.Length > 0)
        {
            SetText(field, $"{Held(field)}{added}");
        }

        if (ending is '\n')
        {
            Perform(field, AccessibilityNodeInfo.AccessibilityAction.ActionImeEnter!.Id);
        }
        else if (ending is '\t')
        {
            field.FocusSearch(FocusSearchDirection.Forward)?.PerformAction(NodeAction.Focus);
        }

        return Task.FromResult(ScreenAct.Done);
    }

    public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken)
    {
        switch (PhoneKeys.Read(keys))
        {
            case PhoneKey.Back:
                Global(GlobalAction.Back);
                break;
            case PhoneKey.Home:
                Global(GlobalAction.Home);
                Interlocked.Exchange(ref homeRequested, 1);
                break;
            case PhoneKey.Recents:
                Global(GlobalAction.Recents);
                break;
            case PhoneKey.Enter:
                Perform(Keyboard(window) ?? throw new ConnectorRefusedException(NoFieldSentence), AccessibilityNodeInfo.AccessibilityAction.ActionImeEnter!.Id);
                break;
            case PhoneKey.Backspace:
                var field = Keyboard(window) ?? throw new ConnectorRefusedException(NoFieldSentence);
                SetText(field, WithoutItsLast(Held(field)));
                break;
            case PhoneKey.PageUp:
                Perform(FirstThatScrolls(window), NodeAction.ScrollBackward);
                break;
            case PhoneKey.PageDown:
                Perform(FirstThatScrolls(window), NodeAction.ScrollForward);
                break;
            default:
                throw new ConnectorRefusedException(PhoneKeys.NoSuchKeySentence);
        }

        return Task.FromResult(ScreenAct.Done);
    }

    /// <summary>
    /// An element: the scroll action for that way where the app offers one, else forward or back, once per wheel
    /// click. A point, or neither: a swipe the other way from the direction, long enough to move a page, and kept off
    /// the display's edges, where a swipe would be Back, Home or the notifications.
    /// </summary>
    public async Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken)
    {
        if (target.Element is { } element)
        {
            var node = Element(window, element) ?? throw new ConnectorRefusedException(GoneElementSentence);
            var scrolls = Nearest(node, candidate => candidate.Scrollable) ?? throw new ConnectorRefusedException(NotTakenSentence);
            var action = ScrollAction(scrolls, direction);

            // The first step must be taken; a later one that is not means the end was reached.
            Perform(scrolls, action);

            for (var step = 1; step < clicks && scrolls.PerformAction((NodeAction)action); step++)
            {
                cancellationToken.ThrowIfCancellationRequested();
            }

            return ScreenAct.Done;
        }

        var area = AreaOf(window).Within(Inside(Display()));
        var (x, y) = target is { X: not null, Y: not null } ? Point(window, target) : ((area.Left + area.Right) / 2, (area.Top + area.Bottom) / 2);
        var ((fromX, fromY), (toX, toY)) = PhoneSwipe.For(area, x, y, direction, clicks);
        await Gesture(window, fromX, fromY, toX, toY, SwipeMilliseconds, false, cancellationToken);
        return ScreenAct.Done;
    }

    /// <summary>
    /// Sends one touch of one or more fingers, all down together. One finger that holds still first is sent as two
    /// parts of one stroke, so the app sees a long press that then moves, which is what a drag is.
    /// </summary>
    public async Task<ScreenAct> Touch(string window, IReadOnlyList<ScreenStroke> strokes, bool foreground, CancellationToken cancellationToken)
    {
        var area = AreaOf(window).Within(Inside(Display()));
        List<PhoneWindowBox> boxes = [.. OnScreen().Select(shown => new PhoneWindowBox($"{WindowPrefix}{shown.Id}", BoundsOf(shown), shown.Layer))];
        List<List<(int X, int Y)>> fingers = [];

        foreach (var stroke in strokes)
        {
            List<(int X, int Y)> places = [.. stroke.Points.Select(point => Place(window, area, point))];

            if (places.Select(place => PhonePicture.NotTheWindows(boxes, window, place.X, place.Y)).FirstOrDefault(refused => refused is not null) is { } refusal)
            {
                throw new ConnectorRefusedException(refusal);
            }

            fingers.Add(places);
        }

        if (strokes is [{ HoldMs: > 0 } dragged] && fingers[0].Count > 1)
        {
            using var still = Along([fingers[0][0]]);
            using var moving = Along(fingers[0]);
            var held = new GestureDescription.StrokeDescription(still, 0, dragged.HoldMs, true);
            await Send([held], cancellationToken);
            var moved = false;

            try
            {
                cancellationToken.ThrowIfCancellationRequested();
                await Send([held.ContinueStroke(moving, 0, dragged.Ms, false)!], cancellationToken);
                moved = true;
            }
            finally
            {
                if (!moved)
                {
                    // The finger is still down from the hold. Lift it where it is, whatever stopped the move.
                    _ = await Lift(held, still);
                }
            }

            return ScreenAct.Done;
        }

        List<Android.Graphics.Path> paths = [];

        try
        {
            List<GestureDescription.StrokeDescription> sent = [];

            for (var finger = 0; finger < strokes.Count; finger++)
            {
                var path = Along(fingers[finger]);
                paths.Add(path);
                sent.Add(new GestureDescription.StrokeDescription(path, strokes[finger].StartMs, strokes[finger].HoldMs + strokes[finger].Ms));
            }

            await Send(sent, cancellationToken);
            return ScreenAct.Done;
        }
        finally
        {
            foreach (var path in paths)
            {
                path.Dispose();
            }
        }
    }

    public Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken)
    {
        var manager = service.PackageManager ?? throw new ConnectorRefusedException(NotTakenSentence);

        if (link is not null)
        {
            using var viewing = Viewing(link);
            var package = Resolve(manager, viewing)?.ActivityInfo?.PackageName ?? throw new ConnectorRefusedException(NoLinkAppSentence);

            // Android's own chooser answers when no app is the link's default: the person picks, never a bot.
            return package == AndroidPackage
                ? throw new ConnectorRefusedException(ChooserSentence)
                : Task.FromResult(new ScreenWindow(package, AppName(package), null, package));
        }

        using var launcher = new Intent(Intent.ActionMain).AddCategory(Intent.CategoryLauncher);
        List<PhoneApp> apps = [];

        foreach (var entry in Launchable(manager, launcher))
        {
            cancellationToken.ThrowIfCancellationRequested();

            if (entry.ActivityInfo is not { PackageName: { } package, Name: { } activity })
            {
                continue;
            }

            var name = AppName(package);
            var icon = entry.LoadLabel(manager)?.Trim();

            if (!string.IsNullOrEmpty(icon))
            {
                apps.Add(new PhoneApp(icon, package, activity));
            }

            apps.Add(new PhoneApp(name, package));
        }

        var chosen = PhoneApps.Named(apps, app ?? string.Empty);
        var target = new ScreenWindow(
            chosen.Activity ?? chosen.Package, AppName(chosen.Package), null, chosen.Package);
        return Task.FromResult(target);
    }

    /// <summary>
    /// Starts the app <see cref="Opener"/> found, and in it the link: Android lets the accessibility service start an
    /// app's screen, as it lets the person. The link goes to that app and no other, so what opens is what was checked.
    /// </summary>
    public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken)
    {
        var package = app.AppId ?? throw new ConnectorRefusedException(NotTakenSentence);
        var opening = (link is not null
            ? Viewing(link).SetPackage(package)
            : app.Id == package
                ? service.PackageManager?.GetLaunchIntentForPackage(package)
                : new Intent(Intent.ActionMain).AddCategory(Intent.CategoryLauncher).SetClassName(package, app.Id))
            ?? throw new ConnectorRefusedException(NotTakenSentence);

        using (opening)
        {
            opening.AddFlags(ActivityFlags.NewTask);
            service.StartActivity(opening);
        }

        return Task.FromResult(ScreenAct.Done);
    }

    /// <summary>
    /// The notifications showing, all of them: <see cref="ScreenJobs"/> leaves out those of apps no bot is let into.
    /// Without the person's "Notification access" there is no reader, and the refusal says where to turn it on.
    /// </summary>
    public Task<IReadOnlyList<ScreenNotification>> Notifications(CancellationToken cancellationToken) =>
        reader() is { } connected
            ? Task.FromResult(connected.Showing(AppName))
            : throw new ConnectorRefusedException(PhoneGuide.NotificationAccessSentence);

    /// <summary>A phone holds no key and no button between actions, so there is nothing to let go of.</summary>
    public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

    /// <summary>
    /// Never read: Android 10 and later let only the app in front, or the keyboard the person chose, read the
    /// clipboard, and this service is neither. <see cref="ScreenJobs"/> answers a phone's read job with the same
    /// sentence before it gets here, so this is the second place that says it.
    /// </summary>
    public Task<string?> ReadClipboard(CancellationToken cancellationToken) =>
        throw new ConnectorRefusedException(ScreenJobs.PhoneClipboardSentence);

    /// <summary>
    /// Puts the text on the clipboard. Android lets any app write it, in the background too; the person pastes it where
    /// they choose, and nothing is pasted for them. Android 13 and later show the person a preview of what was copied.
    /// </summary>
    public Task WriteClipboard(string text, CancellationToken cancellationToken)
    {
        var clipboard = service.GetSystemService(Context.ClipboardService) as ClipboardManager ?? throw new ConnectorRefusedException(NotTakenSentence);
        using var clip = ClipData.NewPlainText(null, text);
        clipboard.PrimaryClip = clip;
        return Task.CompletedTask;
    }

    #endregion

    #region Windows

    private PhoneBounds Display()
    {
        var manager = service.GetSystemService(Context.WindowService).JavaCast<IWindowManager>()!;
        var bounds = manager.MaximumWindowMetrics.Bounds;
        return new PhoneBounds(0, 0, bounds.Width(), bounds.Height());
    }

    /// <summary>
    /// The windows a bot may be told of: every one on the screen but the keyboard, a split screen's divider, and the
    /// companion's own one-pixel window. A bot that could tap the keyboard would type where no check sees it.
    /// </summary>
    private List<AccessibilityWindowInfo> Shown()
    {
        var windows = OnScreen();

        return [.. windows.Where(window => window.Type is not
            (AccessibilityWindowType.InputMethod or AccessibilityWindowType.SplitScreenDivider))
            .OrderByDescending(window => window.IsActive)];
    }

    private AccessibilityNodeInfo? RootOf(AccessibilityWindowInfo window)
    {
        if (window.Root is { } root)
        {
            return root;
        }

        var active = service.RootInActiveWindow;
        return active?.WindowId == window.Id ? active : null;
    }

    private bool IsHome(AccessibilityWindowInfo window, string homePackage) =>
        PhoneWindows.IsHome(
            RootOf(window)?.PackageName,
            homePackage,
            window.Type == AccessibilityWindowType.Application);

    private string? HomePackage()
    {
        if (service.PackageManager is not { } manager)
        {
            return null;
        }

        using var home = new Intent(Intent.ActionMain).AddCategory(Intent.CategoryHome);
        var package = Resolve(manager, home)?.ActivityInfo?.PackageName;
        return PhoneWindows.ResolvedHome(package);
    }

    /// <summary>Every window on the screen now except the companion's own, which is a pixel that covers nothing.</summary>
    private List<AccessibilityWindowInfo> OnScreen()
    {
        var windows = (service.Windows ?? []).Where(window => window is not null
            && !(window.Type is AccessibilityWindowType.AccessibilityOverlay
                && BoundsOf(window) is { Width: <= 1, Height: <= 1 })).ToList();

        // During an app switch Android can expose the active root before the window list catches up.
        if (!windows.Any(window => window.IsActive && window.Type == AccessibilityWindowType.Application)
            && service.RootInActiveWindow?.Window is { Type: AccessibilityWindowType.Application } active)
        {
            PhonePicture.IncludeActive(windows, active, window => window.Id);
        }

        return windows;
    }

    private AccessibilityWindowInfo? Find(string window) =>
        Shown().FirstOrDefault(shown => string.Equals($"{WindowPrefix}{shown.Id}", window, StringComparison.Ordinal));

    private static PhoneBounds BoundsOf(AccessibilityWindowInfo window)
    {
        using var bounds = new Android.Graphics.Rect();
        window.GetBoundsInScreen(bounds);
        return new PhoneBounds(bounds.Left, bounds.Top, bounds.Right, bounds.Bottom);
    }

    private PhoneBounds AreaOf(string window) =>
        Find(window) is { } shown && BoundsOf(shown).Within(Display()) is { IsEmpty: false } area
            ? area
            : throw new ConnectorRefusedException(PhonePicture.GoneSentence);

    private string AppName(string? package) =>
        package is null ? "An app Android does not name" : Packages.Label(service, package, logger);

    /// <summary>The display less a share of its width and height at each edge, where the system's own swipes begin.</summary>
    private static PhoneBounds Inside(PhoneBounds display) =>
        new(
            display.Left + (display.Width / EdgeShare),
            display.Top + (display.Height / EdgeShare),
            display.Right - (display.Width / EdgeShare),
            display.Bottom - (display.Height / EdgeShare));

    private static Intent Viewing(Uri link) =>
        new Intent(Intent.ActionView, Android.Net.Uri.Parse(link.AbsoluteUri)).AddCategory(Intent.CategoryBrowsable);

    private static ResolveInfo? Resolve(PackageManager manager, Intent intent) =>
        OperatingSystem.IsAndroidVersionAtLeast(33)
            ? manager.ResolveActivity(intent, PackageManager.ResolveInfoFlags.Of((long)PackageInfoFlags.MatchDefaultOnly))
            : manager.ResolveActivity(intent, PackageInfoFlags.MatchDefaultOnly);

    private static IList<ResolveInfo> Launchable(PackageManager manager, Intent intent) =>
        OperatingSystem.IsAndroidVersionAtLeast(33)
            ? manager.QueryIntentActivities(intent, PackageManager.ResolveInfoFlags.Of(0L))
            : manager.QueryIntentActivities(intent, 0);

    #endregion

    #region The Tree

    private WindowRead ReadWindow(string window, bool includePoints, int side, CancellationToken cancellationToken)
    {
        var shown = Find(window) ?? throw new ConnectorRefusedException(PhonePicture.GoneSentence);
        var area = BoundsOf(shown).Within(Display());
        var root = RootOf(shown);

        if (area.IsEmpty)
        {
            throw new ConnectorRefusedException(PhonePicture.GoneSentence);
        }

        List<AccessibilityNodeInfo> nodes = [];
        var picture = PhonePicture.Scaled(area.Width, area.Height, side);
        var truncated = false;
        var tree = root is null
            ? null
            : PhoneTree.Write(
                Read(root, nodes, 0, cancellationToken, ref truncated),
                area,
                picture,
                includePoints,
                truncated);
        return new WindowRead(tree, nodes, area, picture);
    }

    private void Remember(string window, WindowRead read, bool pictured)
    {
        var elements = read.Tree?.Elements.ToDictionary(element => element.Key, element => read.Nodes[element.Value])
            ?? [];

        lock (gate)
        {
            looks[window] = pictured
                ? new Look(elements, read.Area, read.Picture)
                : new Look(elements, null, null);
        }
    }

    private static PhoneNode Read(
        AccessibilityNodeInfo node,
        List<AccessibilityNodeInfo> nodes,
        int depth,
        CancellationToken cancellationToken,
        ref bool truncated)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var key = nodes.Count;
        nodes.Add(node);
        using var bounds = new Android.Graphics.Rect();
        node.GetBoundsInScreen(bounds);
        var area = new PhoneBounds(bounds.Left, bounds.Top, bounds.Right, bounds.Bottom);

        // PhoneTree omits the entire subtree in either case. Avoid reading its children across Android IPC.
        if (area.IsEmpty || !node.VisibleToUser)
        {
            return new PhoneNode(key, null, null, null, default, PhoneTraits.None, []);
        }

        List<PhoneNode> children = [];
        var childCount = node.ChildCount;

        for (var index = 0; index < childCount; index++)
        {
            if (depth >= PhoneTree.MaxDepth || nodes.Count >= PhoneTree.MaxNodes)
            {
                truncated = true;
                break;
            }

            if (node.GetChild(index) is { } child)
            {
                children.Add(Read(child, nodes, depth + 1, cancellationToken, ref truncated));
            }
        }

        return new PhoneNode(
            key,
            node.ClassName,
            node.Password ? null : node.Text,
            node.ContentDescription,
            area,
            Traits(node),
            children);
    }

    private static PhoneTraits Traits(AccessibilityNodeInfo node) =>
        (node.Clickable ? PhoneTraits.Clickable : PhoneTraits.None)
        | (node.LongClickable ? PhoneTraits.LongClickable : PhoneTraits.None)
        | (node.Editable ? PhoneTraits.Editable : PhoneTraits.None)
        | (node.Password ? PhoneTraits.Password : PhoneTraits.None)
        | (node.Scrollable ? PhoneTraits.Scrollable : PhoneTraits.None)
        | (node.Checkable ? PhoneTraits.Checkable : PhoneTraits.None)
        | (IsChecked(node) ? PhoneTraits.Checked : PhoneTraits.None)
        | (node.Enabled ? PhoneTraits.None : PhoneTraits.Disabled)
        | (node.Focused ? PhoneTraits.Focused : PhoneTraits.None)
        | (node.Selected ? PhoneTraits.Selected : PhoneTraits.None);

    private static bool IsChecked(AccessibilityNodeInfo node) =>
        OperatingSystem.IsAndroidVersionAtLeast(36) ? node.CheckedState is CheckedState.True : node.Checked;

    /// <summary>The node an element id of the last look at the window stands for, read again now; null when it has gone.</summary>
    private AccessibilityNodeInfo? Element(string window, string element)
    {
        AccessibilityNodeInfo? node;

        lock (gate)
        {
            node = looks.GetValueOrDefault(window)?.Elements.GetValueOrDefault(element);
        }

        return node is not null && node.Refresh() ? node : null;
    }

    /// <summary>The node of the window that has the keyboard, or null when none has.</summary>
    private AccessibilityNodeInfo? Keyboard(string window) =>
        service.FindFocus(NodeFocus.Input) is { } focused && string.Equals($"{WindowPrefix}{focused.WindowId}", window, StringComparison.Ordinal)
            ? focused
            : null;

    private static AccessibilityNodeInfo? Nearest(AccessibilityNodeInfo node, Func<AccessibilityNodeInfo, bool> wanted)
    {
        var candidate = node;

        for (var level = 0; candidate is not null && level < PhoneTree.MaxDepth; level++)
        {
            if (wanted(candidate))
            {
                return candidate;
            }

            candidate = candidate.Parent;
        }

        return null;
    }

    /// <summary>The middle of a node as it is on the display now.</summary>
    private static (int X, int Y) Middle(AccessibilityNodeInfo node)
    {
        using var bounds = new Android.Graphics.Rect();
        node.GetBoundsInScreen(bounds);
        return (bounds.CenterX(), bounds.CenterY());
    }

    /// <summary>
    /// The scroll action that moves a node's content that way, where the app offers it; else forward for down and
    /// right, and back for up and left, which is all an older list knows.
    /// </summary>
    private static int ScrollAction(AccessibilityNodeInfo node, ScreenDirection direction)
    {
        var way = direction switch
        {
            ScreenDirection.Up => AccessibilityNodeInfo.AccessibilityAction.ActionScrollUp,
            ScreenDirection.Down => AccessibilityNodeInfo.AccessibilityAction.ActionScrollDown,
            ScreenDirection.Left => AccessibilityNodeInfo.AccessibilityAction.ActionScrollLeft,
            _ => AccessibilityNodeInfo.AccessibilityAction.ActionScrollRight,
        };

        if (way is not null && node.ActionList?.Any(offered => offered.Id == way.Id) is true)
        {
            return way.Id;
        }

        return (int)(direction is ScreenDirection.Down or ScreenDirection.Right ? NodeAction.ScrollForward : NodeAction.ScrollBackward);
    }

    private AccessibilityNodeInfo FirstThatScrolls(string window)
    {
        var shown = Find(window) ?? throw new ConnectorRefusedException(PhonePicture.GoneSentence);
        var root = RootOf(shown) ?? throw new ConnectorRefusedException(PhonePicture.GoneSentence);
        Queue<AccessibilityNodeInfo> waiting = new([root]);

        for (var seen = 0; waiting.Count > 0 && seen < PhoneTree.MaxNodes; seen++)
        {
            var node = waiting.Dequeue();

            if (node.Scrollable && node.VisibleToUser)
            {
                return node;
            }

            for (var index = 0; index < node.ChildCount; index++)
            {
                if (node.GetChild(index) is { } child)
                {
                    waiting.Enqueue(child);
                }
            }
        }

        throw new ConnectorRefusedException(NotTakenSentence);
    }

    #endregion

    #region Acting

    private static void Perform(AccessibilityNodeInfo node, NodeAction action)
    {
        if (!node.PerformAction(action))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }
    }

    private static void Perform(AccessibilityNodeInfo node, int action)
    {
        if (!node.PerformAction((NodeAction)action))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }
    }

    private void Global(GlobalAction action)
    {
        if (!service.PerformGlobalAction(action))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }
    }

    /// <summary>What a field holds, which is nothing while it shows its hint.</summary>
    private static string Held(AccessibilityNodeInfo field) =>
        field.ShowingHintText ? string.Empty : field.Text ?? string.Empty;

    private static void SetText(AccessibilityNodeInfo field, string text)
    {
        using var arguments = new Bundle();
        arguments.PutCharSequence(AccessibilityNodeInfo.ActionArgumentSetTextCharsequence, text);

        if (!field.PerformAction(NodeAction.SetText, arguments))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }
    }

    private static string WithoutItsLast(string text) =>
        text.Length == 0 ? text
        : text.Length > 1 && char.IsLowSurrogate(text[^1]) && char.IsHighSurrogate(text[^2]) ? text[..^2]
        : text[..^1];

    /// <summary>
    /// Where a point of the window's last picture lies on the display. <see cref="ScreenJobs"/> has checked it against
    /// that picture's size already; here it is mapped onto where the window was when it was pictured.
    /// </summary>
    private (int X, int Y) Point(string window, ScreenTarget target)
    {
        Look? look;

        lock (gate)
        {
            look = looks.GetValueOrDefault(window);
        }

        if (target is { X: { } x, Y: { } y })
        {
            return look is { Area: { } area, Picture: { } picture }
                && PhonePicture.OnDisplay(area, picture, x, y) is { } point
                ? point
                : throw new ConnectorRefusedException(ScreenJobs.NoPictureYetSentence);
        }

        // An element to tap twice: the middle of it, as it is now.
        var node = (target.Element is null ? null : Element(window, target.Element)) ?? throw new ConnectorRefusedException(GoneElementSentence);
        return Middle(node);
    }

    /// <summary>
    /// Sends one touch: a tap, a long press, two taps or a swipe. Nothing is sent when another window is over either
    /// end of it now. Android can cancel a gesture even when nobody touched the screen.
    /// </summary>
    private async Task Gesture(string window, int fromX, int fromY, int toX, int toY, int milliseconds, bool twice, CancellationToken cancellationToken)
    {
        List<PhoneWindowBox> boxes = [.. OnScreen().Select(shown => new PhoneWindowBox($"{WindowPrefix}{shown.Id}", BoundsOf(shown), shown.Layer))];

        if ((PhonePicture.NotTheWindows(boxes, window, fromX, fromY) ?? PhonePicture.NotTheWindows(boxes, window, toX, toY)) is { } refusal)
        {
            throw new ConnectorRefusedException(refusal);
        }

        using var path = new Android.Graphics.Path();
        path.MoveTo(fromX, fromY);
        path.LineTo(toX, toY);
        using var builder = new GestureDescription.Builder();
        builder.AddStroke(new GestureDescription.StrokeDescription(path, 0, milliseconds));

        if (twice)
        {
            builder.AddStroke(new GestureDescription.StrokeDescription(path, milliseconds + 120, milliseconds));
        }

        var sent = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        using var callback = new GestureEnd(sent);

        cancellationToken.ThrowIfCancellationRequested();
        if (!service.DispatchGesture(builder.Build()!, callback, null))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }

        await PhoneGesture.WaitForCompletion(sent.Task, cancellationToken);
    }

    /// <summary>
    /// Where a finger's place lies on the display: its target, or the middle of the window with none, moved by its
    /// share of the window's shorter side and kept inside the window.
    /// </summary>
    private (int X, int Y) Place(string window, PhoneBounds area, ScreenTouchPoint point)
    {
        var (x, y) = point.Target is { Element: null, X: null }
            ? ((area.Left + area.Right) / 2, (area.Top + area.Bottom) / 2)
            : Point(window, point.Target);
        var side = Math.Min(area.Width, area.Height);
        return (
            Math.Clamp(x + (int)Math.Round(point.Dx * side), area.Left, Math.Max(area.Left, area.Right - 1)),
            Math.Clamp(y + (int)Math.Round(point.Dy * side), area.Top, Math.Max(area.Top, area.Bottom - 1)));
    }

    private static Android.Graphics.Path Along(List<(int X, int Y)> places)
    {
        var path = new Android.Graphics.Path();
        path.MoveTo(places[0].X, places[0].Y);

        // A path of one place still needs a line, as a tap's does.
        foreach (var (x, y) in places.Count == 1 ? places : places.Skip(1))
        {
            path.LineTo(x, y);
        }

        return path;
    }

    private async Task Send(IReadOnlyList<GestureDescription.StrokeDescription> strokes, CancellationToken cancellationToken)
    {
        using var builder = new GestureDescription.Builder();

        foreach (var stroke in strokes)
        {
            builder.AddStroke(stroke);
        }

        var sent = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        using var callback = new GestureEnd(sent);

        cancellationToken.ThrowIfCancellationRequested();
        if (!service.DispatchGesture(builder.Build()!, callback, null))
        {
            throw new ConnectorRefusedException(NotTakenSentence);
        }

        await PhoneGesture.WaitForCompletion(sent.Task, cancellationToken);
    }

    /// <summary>Ends a stroke that was left to continue, so no finger stays on the screen.</summary>
    private async Task<bool> Lift(GestureDescription.StrokeDescription held, Android.Graphics.Path where)
    {
        try
        {
            await Send([held.ContinueStroke(where, 0, 1, false)!], CancellationToken.None);
            return true;
        }
        // Android already ended the touch: a gesture it cancels lifts its fingers, so there is nothing left to do.
#pragma warning disable DRV0005
        catch (ConnectorRefusedException)
        {
            return false;
        }
#pragma warning restore DRV0005
    }

    #endregion

    #region The Picture

    /// <summary>
    /// A picture of one area of the display at the size given, as a JPEG at <paramref name="quality"/> or a PNG when
    /// it is null. Android leaves a window an app marked secure black in it. The picture is held only until its bytes
    /// are returned.
    /// </summary>
    private async Task<byte[]> Picture(PhoneBounds area, ScreenSize size, int? quality, CancellationToken cancellationToken)
    {
        var wait = lastPictureAt + pictureEvery - DateTimeOffset.UtcNow;

        if (wait > TimeSpan.Zero)
        {
            await Task.Delay(wait, cancellationToken);
        }

        var taken = new TaskCompletionSource<AccessibilityService.ScreenshotResult>(TaskCreationOptions.RunContinuationsAsynchronously);
        using var callback = new PictureTaken(taken);
        service.TakeScreenshot(Android.Views.Display.DefaultDisplay, service.MainExecutor!, callback);
        await using var stop = cancellationToken.Register(() => taken.TrySetCanceled(cancellationToken));
        using var result = await taken.Task;
        lastPictureAt = DateTimeOffset.UtcNow;

        using var buffer = result.HardwareBuffer;
        using var whole = Android.Graphics.Bitmap.WrapHardwareBuffer(buffer, result.ColorSpace) ?? throw new InvalidOperationException("Android gave no picture.");
        buffer.Close();
        using var plain = whole.Copy(Android.Graphics.Bitmap.Config.Argb8888!, false) ?? throw new InvalidOperationException("The picture could not be read.");
        var inside = area.Within(new PhoneBounds(0, 0, plain.Width, plain.Height));
        using var cut = Android.Graphics.Bitmap.CreateBitmap(plain, inside.Left, inside.Top, inside.Width, inside.Height);
        using var scaled = Android.Graphics.Bitmap.CreateScaledBitmap(cut, size.Width, size.Height, true);
        using var written = new MemoryStream();
        var format = quality is null
            ? Android.Graphics.Bitmap.CompressFormat.Png!
            : Android.Graphics.Bitmap.CompressFormat.Jpeg!;

        if (!await scaled.CompressAsync(format, quality ?? 100, written))
        {
            throw new InvalidOperationException("The picture could not be written.");
        }

        return written.ToArray();
    }

    #endregion

    #region Nested Types

    /// <summary>
    /// What the last tree read left: the node of each element id, plus picture geometry only when it took a picture.
    /// </summary>
    private sealed record Look(
        IReadOnlyDictionary<string, AccessibilityNodeInfo> Elements,
        PhoneBounds? Area,
        ScreenSize? Picture);

    private sealed record WindowRead(
        PhoneTreeText? Tree,
        IReadOnlyList<AccessibilityNodeInfo> Nodes,
        PhoneBounds Area,
        ScreenSize Picture);

    private sealed class GestureEnd(TaskCompletionSource<bool> sent) : AccessibilityService.GestureResultCallback
    {
        #region Overrides

        public override void OnCompleted(GestureDescription? gestureDescription) => sent.TrySetResult(true);

        public override void OnCancelled(GestureDescription? gestureDescription) => sent.TrySetResult(false);

        #endregion
    }

    private sealed class PictureTaken(TaskCompletionSource<AccessibilityService.ScreenshotResult> taken)
        : Java.Lang.Object, AccessibilityService.ITakeScreenshotCallback
    {
        #region Interface Implementations

        public void OnSuccess(AccessibilityService.ScreenshotResult screenshot) => taken.TrySetResult(screenshot);

        // The code says why Android gave none; it holds nothing of the screen.
        public void OnFailure(int errorCode) => taken.TrySetException(new InvalidOperationException($"Android gave no picture ({errorCode})."));

        #endregion
    }

    #endregion
}
