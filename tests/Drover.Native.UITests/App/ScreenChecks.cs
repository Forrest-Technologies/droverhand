namespace Drover.Native.Checks;

/// <summary>
/// The screen checks every target runs: the app starts on the connect screen, connects to the test server, signs
/// in, opens the conversation with the test bot, sends a message and reads the reply, and goes back to the crew.
/// Every control is found by its automation id and used through its automation peer, as assistive technology
/// would, so a missing or renamed id fails the check that needs it. Each step reports a line; the last line says
/// whether all of them passed.
/// </summary>
internal sealed partial class ScreenChecks(Window window, CheckSettings settings)
{
    #region Private Fields

    public const string Tag = "DroverUiCheck";

    public const string Passed = "ui-check result: passed";

    public const string Failed = "ui-check result: failed";

    private const string Message = "Hello from the screen checks.";

    // How long a step waits for the screen it expects. The test server shares a small hosted runner with the
    // simulator, and signing in hashes a password on a thread pool that the same machine's load can starve, so a step
    // that talks to the server has taken 17 s in a passing run. A passing step returns the moment its screen is
    // there; this is only how long a real failure is given before it is reported.
    private static readonly TimeSpan patience = TimeSpan.FromSeconds(60);

    private static readonly TimeSpan startPatience = TimeSpan.FromSeconds(120);

    // The connect screen gives the server 30 s to answer, retrying a refusal. The check waits longer, so a server that
    // does not answer is reported with the screen's own problem text and not as a screen that never changed.
    private static readonly TimeSpan connectPatience = TimeSpan.FromSeconds(45);

    // How long a resize is given to hit the asked width before the width the window actually has is kept, when that
    // width is already the same phone or wide layout. The check needs that layout, not the exact pixel count. On
    // Windows the content never lands within 8 px of the size asked for, so every resize used to sit out a much
    // longer wait and the desktop run no longer finished in five minutes. One second is long enough for the host
    // to apply a size. A resize that still has to change layout is not cut short: this only applies once the
    // content is already in the layout that was asked for.
    private static readonly TimeSpan widthRefusal = TimeSpan.FromSeconds(1);

    // The widths a desktop window is made in turn, in pixels: the two the app is required to work at. A phone has the
    // one width it has, which is taken as it is (0).
    private static readonly int[] requiredWidths = OperatingSystem.IsAndroid() || OperatingSystem.IsIOS() ? [0] : [360, 1280];

    /// <summary>The width the checks run at when a check has made the window another.</summary>
    private const int PhoneWidth = 420;

    private static readonly TimeSpan poll = TimeSpan.FromMilliseconds(100);

    private readonly ILogger<ScreenChecks> logger = Log.For<ScreenChecks>();

    #endregion

    #region Public Methods

    public async Task Run()
    {
        var passed = false;

        try
        {
            if (settings.ChecksRestart)
            {
                await Step("restore sign-in", RestoreSignIn);
            }
            else if (settings.IsProof)
            {
                await Step("launch", Launch);
                await Step("connect", Connect);
                await Step("sign in", SignIn);
                await Step("open a conversation", OpenConversation);
                await Step("proof 1 chat: send a message and read the reply", SendMessage);
                await Step("proof 2 upload: attach a picture and send it", AttachPicture);
                await Step("proof 3 sandbox: open the screen and read its mode line", OpenSandboxScreen);
                await Step("proof 4 drag: turn on control and wait for the touch drag", ReadyForDrag);
            }
            else
            {
                await Step("launch", Launch);
                await Step("connect", Connect);
                await Step("sign in", SignIn);
                await Step("open a conversation", OpenConversation);
#if __IOS__
                await Step("render call audio offline", CheckIosAudio);
#endif
                await Step("notification position and swipe", NotificationSwipe);
                await Step("sentence rule", SentenceRule);
                await Step("composer bounds", ComposerBounds);
#if __IOS__
                await Step("conversation above the iOS keyboard", ConversationAboveKeyboard);
#endif
                await Step("model picker", ModelPicker);
                await Step("send a message", SendMessage);
                await Step("reply metrics", ReplyMetrics);
                await Step("suggested rule card", SuggestedRuleCard);
#if __ANDROID__
                await Step("composer keyboard after Recents", ComposerAfterRecents);
#endif
                await Step("stop while working", StopWhileWorking);
                await Step("file actions", FileActions);
                await Step("cards a bot shows", AgentCards);
                await Step("picker and quick replies", PickerCards);
                await Step("back", Back);
                await Step("projects list", ProjectsList);
                await Step("project chat and return", ProjectChat);
                await Step("project back", ProjectBack);
                await Step("target sizes", TargetSizes);
                await Step("long multiline editor", LongMultilineEditor);
                await Step("responsive controls", ResponsiveControls);
                await Step("voice page", VoicePage);
#if !__ANDROID__ && !__IOS__
                await Step("this computer", ThisComputer);
#endif
#if !__IOS__
                await Step("tool server sheet", ToolServerSheet);
#endif
#if __ANDROID__
                await Step("model connection sheet above the keyboard", ModelConnectionSheet);
                if (OperatingSystem.IsAndroidVersionAtLeast(37))
                {
                    await Step("scroll a workspace editor above the keyboard", WorkspaceEditorAboveKeyboard);
                }
#endif
                await Step("project create", ProjectCreate);
                await Step("project edit", ProjectEdit);
                await Step("find settings", FindSettings);
                await Step("switch the theme", SwitchTheme);
            }

            passed = true;
        }
        catch (CheckFailedException failure)
        {
            logger.LogError("The screen checks failed: {Reason}", failure.Message);
        }
        finally
        {
            Report(passed ? Passed : Failed);
            Finish();
        }
    }

    #endregion

    #region Steps

    private async Task Launch()
    {
        await Shown("ConnectAddress", startPatience);
#if !__ANDROID__ && !__IOS__
        // The native window can attach after the connect control is on screen. A resize before that is ignored,
        // and the host then stays at its first width, so ask again at a measured pace until the content is at
        // phone width without thrashing the macOS window surface.
        var resizedAt = TimeSpan.MinValue;
        var resizeTries = 0;
        var watch = System.Diagnostics.Stopwatch.StartNew();
        await Until("a window at phone width", () =>
        {
            if (Width() is > 0 and < 560)
            {
                return window.Content;
            }

            if (resizedAt == TimeSpan.MinValue || watch.Elapsed - resizedAt >= TimeSpan.FromSeconds(1))
            {
                // Asking for the size the window was last asked for changes nothing, so each ask differs by a few pixels.
                window.AppWindow.Resize(Physical(420 + (resizeTries++ % 2 * 4), 860));
                resizedAt = watch.Elapsed;
            }

            return null;
        }, startPatience);
#endif
    }

    private async Task RestoreSignIn()
    {
        await Shown("CrewRow", startPatience);
        if (Find("SignInEmail") is not null)
        {
            throw new CheckFailedException("the saved sign-in was not restored");
        }

        var services = ((App)Application.Current).Services;
        await services.GetRequiredService<NativeSession>().Clear(settings.Server, signedOutAccess: null);
        services.GetRequiredService<ServerAddress>().Forget();
    }

    private async Task Connect()
    {
        await Type("ConnectAddress", settings.Server.AbsoluteUri);
        await Press("ConnectSubmit");
        try
        {
            await Shown("SignInEmail", connectPatience);
        }
        catch (CheckFailedException failure)
            when (Find("ConnectProblem") is StatusNote { Text: { Length: > 0 } problem })
        {
            throw new CheckFailedException(problem, failure);
        }
    }

    private async Task SignIn()
    {
        await Type("SignInEmail", settings.Email);
        await Type("SignInPassword", settings.Password);
        await Press("SignInSubmit");
        await Shown("CrewRow");
    }

    /// <summary>
    /// Another theme reaches the open screen without a restart, in every group that changes at run time: a color
    /// repaints in place, and the numbers (type, density, shape, bloom, motion) are what the screen is made again
    /// from. The sample has a value in each group that the default theme does not, and switching back must give
    /// exactly what was there before.
    /// </summary>
    private async Task SwitchTheme()
    {
        var theme = ((App)Application.Current).Services.GetRequiredService<ThemeModel>();
        BuiltInThemes.AddSample(SampleTheme.Value);
        var before = await Observed(Row(), "the crew before the switch");
        if (!before.TextSizes.Contains(BuiltInThemes.Default.Type.Scale[2]))
        {
            throw new CheckFailedException("the default theme's base size is not on the open screen before the switch");
        }

        theme.Choose(new ThemeChoice(SampleTheme.Id, ThemeMode.Dark));
        var sample = await UntilSeen(
            "the open screen made again from the sample theme",
            seen => seen.RowMinimum == Row(sample: true) && seen.Corners == CornerLanguage.Ticked);

        // A text with no style of its own keeps the platform's default size, so the default theme's base size is not
        // required to be gone.
        Expect(sample.TextSizes.Contains(SampleTheme.BaseSize), "type: the base step of the scale");
        Expect(sample.Space == SampleTheme.SpaceFour, "density: the spacing multiplier");
        Expect(sample.FrameCut == SampleTheme.FrameCut, "shape: the size of a frame's corner");
        Expect(sample.Corners == CornerLanguage.Ticked, "shape: the corner language of the frames");
        Expect(
            sample.Bloom == SampleTheme.Bloom && sample.Duration == SampleTheme.Duration,
            "motion: bloom and the duration scale");
        Expect(Motion.Fades || Motion.IsReduced, "motion: a live state fades instead of looping");

        // The yard is drawn only where the screen is wide enough to show the working area, so it is read when it was
        // drawn.
        Expect(
            sample.Yard.Step == 0 || sample.Yard == (YardTexture.Grid, SampleTheme.YardStep),
            "surfaces: the yard texture and step");
        Expect(sample.CharacterLine == SampleTheme.CharacterLine, "characters: the part line weight");
        Expect(sample.Ember != before.Ember, "color: the accent repaints");

        theme.Choose(ThemeChoice.Default with { Mode = ThemeMode.Dark });
        var back = await UntilSeen(
            "the open screen made again from the default theme",
            seen => seen.RowMinimum == before.RowMinimum
                && seen.Corners == before.Corners
                && !seen.TextSizes.Contains(SampleTheme.BaseSize));
        Expect(back == before, "the default theme is exactly what it was before");
    }

    // Waits for the open screen to show what is asked, and says what it showed last when it never does.
    private async Task<Seen> UntilSeen(string what, Func<Seen, bool> holds)
    {
        try
        {
            return await Until(what, () => Observe() is { } seen && holds(seen) ? seen : null);
        }
        catch (CheckFailedException failure)
        {
            var last = Observe();
            var sizes = last is null ? string.Empty : string.Join(", ", last.TextSizes.Order());
            var shape = last is null ? string.Empty : $"corners {last.Corners}, frame {last.FrameCut}";
            var seen = last is null
                ? "no crew row"
                : $"row {last.RowMinimum}, {shape}, space {last.Space}, text sizes {sizes}";
            throw new CheckFailedException($"{failure.Message}; last seen: {seen}", failure);
        }
    }

    private async Task<Seen> Observed(double row, string what) =>
        await Until(what, () => Observe() is { } seen && seen.RowMinimum == row ? seen : null);

    private static double Row(bool sample = false) =>
        sample ? (Targets.IsCoarse ? SampleTheme.RowTouch : SampleTheme.RowPointer) : Targets.Row;

    private Seen? Observe()
    {
        var roots = Roots().SelectMany(root => Descendants(root).Prepend(root)).ToList();
        if (Find("CrewRow") is not { } row)
        {
            return null;
        }

        var sizes = roots.OfType<TextBlock>().Select(block => block.FontSize).ToHashSet();
        // A frame that has not been drawn yet, because it is not on screen, says nothing about the theme.
        var frames = roots.OfType<Facet>().Where(frame => frame.DrawnSize > 0).ToList();
        var yard = roots.OfType<Yard>().FirstOrDefault()?.Drawn ?? default;

        return new(
            row.MinHeight,
            sizes,
            Tokens.Number("DvSpace4"),
            frames.Count == 0 ? 0 : frames.Max(frame => frame.DrawnSize),
            frames.Count == 0 ? CornerLanguage.Faceted : frames[0].DrawnCorners,
            Tokens.Number("DvBloomIon"),
            Tokens.Number("DvDur2"),
            yard,
            Tokens.Number("DvCharacterLine"),
            Tokens.Color(row, "DvEmber"));
    }

    private void Expect(bool holds, string what)
    {
        if (!holds)
        {
            throw new CheckFailedException($"the theme did not change {what}");
        }
    }

    private async Task OpenConversation()
    {
        await Press("CrewRow");
        // The composer is visible while its conversation loads, but a person cannot type until it is enabled.
        await Until("ComposerField to be enabled", () =>
            Find("ComposerField") is TextBox { IsEnabled: true } field ? field : null);
    }

    /// <summary>
    /// A sentence rule is written from the keyboard: Enter adds it, every control has a name, and 360 px does not
    /// scroll sideways. The conversation is put back so the later steps still have it.
    /// </summary>
    private async Task SentenceRule()
    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        if (navigator.Current.Split('/', StringSplitOptions.RemoveEmptyEntries) is not ["talk", var id] || !Guid.TryParse(id, out var botId))
        {
            throw new CheckFailedException($"the conversation is not a talk address: {navigator.Current}");
        }

        var talk = navigator.Current;
        navigator.NavigateTo(Addresses.BotRules(botId));
        await Shown("SentenceRuleField");
        Require(Named(RulesSectionViewModel.SentenceLabel), "the sentence field has no accessible name");
        Require(Named(RulesSectionViewModel.AddSentenceLabel), "Add has no accessible name");
        await Fits(360, "SentenceRuleField", "the sentence field scrolls sideways");

        await Type("SentenceRuleField", "Always ask me before sending an email.");
        await PressEnter("SentenceRuleField");
        await Shown("SentenceRulePreview");
        string[] names =
        [
            RulesSectionViewModel.WhenLabel,
            RulesSectionViewModel.ThenLabel,
            RulesSectionViewModel.AppliesLabel,
            RulesSectionViewModel.MoreLabel,
            RulesSectionViewModel.SaveSentence,
            RulesSectionViewModel.Cancel,
        ];
        foreach (var name in names)
        {
            Require(Named(name), $"{name} has no accessible name");
        }

        await Fits(360, "SentenceRulePreview", "the sentence preview scrolls sideways");

        if (requiredWidths is not [0])
        {
            await AtWidth(PhoneWidth);
        }

        navigator.NavigateTo(talk);
        await Until("the composer", () => Find("ComposerField") is TextBox { IsEnabled: true } field ? field : null);
    }

    private async Task Fits(int width, string id, string problem)
    {
        foreach (var asked in requiredWidths)
        {
            await AtWidth(asked);

            if (asked == width || requiredWidths is [0])
            {
                Require(!ScrollsSideways(await Shown(id)), problem);
            }
        }
    }

    private bool Named(string name) => Roots()
        .SelectMany(root => Descendants(root).Prepend(root))
        .Any(element => AutomationProperties.GetName(element) == name);

    private static bool ScrollsSideways(DependencyObject element)
    {
        for (var at = VisualTreeHelper.GetParent(element); at is not null; at = VisualTreeHelper.GetParent(at))
        {
            if (at is ScrollViewer viewer && viewer.ScrollableWidth > 1)
            {
                return true;
            }
        }

        return false;
    }

    private static void Require(bool holds, string problem)
    {
        if (!holds)
        {
            throw new CheckFailedException(problem);
        }
    }

    /// <summary>
    /// The automation box of each composer button is where the button is drawn, within 2 px, at both widths the app
    /// is required to work at, with the options row open and again once the field is three lines tall, which moves
    /// everything above it. The browser build keeps its accessible boxes apart from the drawn controls, so
    /// <c>check-native-browser.mjs</c> asks the canvas; here the peer's rectangle is compared with the control's own.
    /// </summary>
    private async Task ComposerBounds()
    {
        var field = await Shown("ComposerField") as TextBox ?? throw new CheckFailedException("the composer field is missing");
        Require(field.FontSize == Tokens.Number("DvText14"), "the composer should use the interface body size");

        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            await Press("ComposerMore");
            await AreWhereDrawn($"at {Width():0} px with the options open", "ComposerMore", "ComposerAttach", "ComposerSend");
            var draft = BoundsInWindow(field);
            var more = BoundsInWindow(await Shown("ComposerMore"));
            var send = BoundsInWindow(await Shown("ComposerSend"));
            Require(draft.Left <= more.Left + 1 && draft.Right >= send.Right - 1
                && draft.Bottom <= Math.Min(more.Top, send.Top) + 1,
                "the draft should span the actions without overlapping them");
            var oneLine = field.ActualHeight;
            if (Targets.IsCoarse && Width() >= 360)
            {
                await Type("ComposerField", Message);
                field.UpdateLayout();
                Require(field.ActualHeight <= oneLine + 1, "a short draft should fit on one line with unused actions hidden");
            }

            await Type("ComposerField", "one\ntwo\nthree");
            await Until("the field to grow", () => Find("ComposerField") is { } grown && grown.ActualHeight > oneLine + 20 ? grown : null);
            await AreWhereDrawn($"at {Width():0} px with the field three lines tall", "ComposerMore", "ComposerAttach", "ComposerSend");
            await Type("ComposerField", string.Empty);
            await Press("ComposerMore");
        }

        await AtWidth(PhoneWidth);
    }

    /// <summary>
    /// While a run is in progress Stop stands where Send was. The check server's model says it started and then holds
    /// its third run until it is stopped, so this sends a message, looks at Stop and the options button at both
    /// required widths, waits for the run's first words, and then presses Stop, which ends the run and brings Send
    /// back. Pressed before those words, Stop could end the run before it reached its model call, and the held turn
    /// would go to the next step's run instead.
    /// </summary>
    private async Task StopWhileWorking()
    {
        await Type("ComposerField", HeldRun.Request);
        await Press("ComposerSend");
        await Shown("ComposerStop");

        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            await AreWhereDrawn($"at {Width():0} px with a run in progress", "ComposerMore", "ComposerStop");
            var stop = await Shown("ComposerStop");
            var before = BoundsInWindow(stop);
            await Type("ComposerField", "x");
            var send = await Shown("ComposerSend");
            send.UpdateLayout();
            Require(AutomationProperties.GetName(send) is "Queue" or "Steer",
                "the busy action should name what sending will do");
            var alternate = await Shown("ComposerAlternateSend");
            var other = AutomationProperties.GetName(send) == "Queue" ? "Steer" : "Queue";
            Require(AutomationProperties.GetName(alternate) == other
                && BoundsInWindow(alternate).Left >= BoundsInWindow(await Shown("ComposerMore")).Right - 1
                && BoundsInWindow(alternate).Right <= BoundsInWindow(send).Left + 1,
                "the other busy action should fit between More and the preferred action");
            Require(Math.Abs(before.Left - BoundsInWindow(stop).Left) <= 1
                && BoundsInWindow(send).Right <= BoundsInWindow(stop).Left + 1,
                "typing should leave Stop in place with the send action beside it");
            await Type("ComposerField", string.Empty);
        }

        await AtWidth(PhoneWidth);
        await Until($"the held run's words \"{HeldRun.Started}\" in MessageList", () =>
            Find("MessageList") is { } list && Words(list).Any(words => words.Contains(HeldRun.Started, StringComparison.Ordinal))
                ? list
                : null);
        await Press("ComposerStop");
        await Until("Send to come back once the run is stopped", () => Find("ComposerStop") is null ? Find("ComposerSend") : null);
    }

    /// <summary>
    /// Makes the window <paramref name="width"/> wide. A resize asked for before the window is ready can be undone by
    /// the host's own first size, and asking for the same size again changes nothing, so each ask differs from the
    /// last by a few pixels. A window can refuse a width (a smallest size a system keeps a window above, a screen
    /// smaller than the width), so once <see cref="widthRefusal"/> has passed the width it gave is taken if it is in
    /// the same layout, phone or wide, as the width asked for: what the check is about is that layout.
    /// </summary>
    private async Task AtWidth(int width)
    {
        if (width == 0)
        {
            return;
        }

#if !__ANDROID__ && !__IOS__
        var asked = 0;
        var resizedAt = TimeSpan.MinValue;
        var watch = System.Diagnostics.Stopwatch.StartNew();
        await Until($"a window {width} px wide", () =>
        {
            var phone = (double)Styles.Dictionary["DvBreakPhone"];
            var now = Width();
            if (Math.Abs(now - width) <= 8
                || (watch.Elapsed > widthRefusal && now > 0 && (now < phone) == (width < phone)))
            {
                return window.Content;
            }

            if (resizedAt == TimeSpan.MinValue || watch.Elapsed - resizedAt >= TimeSpan.FromSeconds(1))
            {
                window.AppWindow.Resize(Physical(width + (asked++ % 2 * 4), 860));
                resizedAt = watch.Elapsed;
            }

            return null;
        });

        // The content takes its new layout on the frames after the window reaches its width: look until it is the
        // same twice running.
        var lastWidth = -1d;
        await Until("the layout to settle", () =>
        {
            var now = (window.Content as FrameworkElement)?.ActualWidth ?? 0;
            var settled = Math.Abs(now - lastWidth) < 0.5;
            lastWidth = now;
            return settled ? window.Content : null;
        });
#else
        await Task.CompletedTask;
#endif
    }

    private async Task AreWhereDrawn(string state, params string[] ids)
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");

        foreach (var id in ids)
        {
            var element = await Shown(id);
            var drawn = element.TransformToVisual(root).TransformBounds(new Windows.Foundation.Rect(0, 0, element.ActualWidth, element.ActualHeight));
            var peer = FrameworkElementAutomationPeer.CreatePeerForElement(element)
                ?? throw new CheckFailedException($"{id} has no automation peer");
            var box = peer.GetBoundingRectangle();

            if (Math.Abs(box.X - drawn.X) > 2 || Math.Abs(box.Y - drawn.Y) > 2
                || Math.Abs(box.Width - drawn.Width) > 2 || Math.Abs(box.Height - drawn.Height) > 2)
            {
                var said = $"its automation box is {box.X:0.#},{box.Y:0.#} {box.Width:0.#}x{box.Height:0.#}";
                throw new CheckFailedException(
                    $"{id} {state}: {said} but it is drawn at {drawn.X:0.#},{drawn.Y:0.#} {drawn.Width:0.#}x{drawn.Height:0.#}");
            }
        }
    }

    private async Task SendMessage()
    {
        await Type("ComposerField", Message);
        if (settings.IsProof)
        {
            Report("ui-check wait: touch Send with the keyboard open");
        }
        else
        {
            await Press("ComposerSend");
        }

        await Until($"the reply \"{settings.Reply}\" in MessageList", () =>
            Find("MessageList") is { } list && Words(list).Any(words => words.Contains(settings.Reply, StringComparison.Ordinal))
                ? list
                : null);

        // The reply's text arrives before the event that ends its run, and until that event Stop still stands for this
        // run. A step after this one that looked for Stop would find this run's and stop a run that has already ended,
        // so the step ends only once the run has.
        await Until("the reply's run to end", () => Find("ComposerStop") is null ? Find("ComposerSend") : null);
        var header = Descendants(await Shown("TalkBotSettings")).OfType<Avatar>().Single();
        var messages = await Shown("MessageList");
        var portrait = await Until("the bot portrait on the reply", () => Descendants(messages)
            .OfType<ChatEntry>().SelectMany(Descendants).OfType<Avatar>().FirstOrDefault(IsShown));
        Require(portrait.BotName == header.BotName && portrait.Hue == header.Hue
            && portrait.Size >= Tokens.Number("DvAvatar32")
            && AutomationProperties.GetName(portrait).Contains(header.BotName, StringComparison.Ordinal),
            "the reply should identify the same bot as the header visually and by name");
    }

    // The system's own file picker is another app: the harness chooses the picture there while this step waits, so
    // the file reaches the conversation the way a person's attached screenshot does.
    private async Task AttachPicture()
    {
        var name = settings.ProofPicture ?? throw new CheckFailedException("no picture was named for the proof");
        await Type("ComposerField", "Here is the picture.");
        await Press("ComposerMore");
        await Press("ComposerAttach");
        Report($"ui-check wait: choose {name} in the system picker");
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");

        // The tray says each file's state in words, and announces it once it is up: "1 file ready to send." A file that
        // did not go says "Not uploaded", or one of the server's refusals in words.
        await Until($"{name} to be uploaded", () =>
        {
            var said = Words(root).ToList();

            if (said.FirstOrDefault(IsFailure) is { } failure)
            {
                throw new CheckFailedException($"the attachment said \"{failure}\"");
            }

            return said.Any(words => words.Contains("ready to send", StringComparison.Ordinal)) ? root : null;
        }, TimeSpan.FromSeconds(90));

        await Press("ComposerSend");
        await Until($"{name} in MessageList", () =>
            Find("MessageList") is { } list && Words(list).Any(words => words.Contains(name, StringComparison.Ordinal))
                ? list
                : null);
    }

    private async Task OpenSandboxScreen()
    {
        var bot = settings.ProofBot ?? throw new CheckFailedException("no bot was named for the proof");
        ((App)Application.Current).Services.GetRequiredService<Navigator>().NavigateTo($"/bots/{bot}/sandbox");
        await Shown("SandboxPicture", startPatience);
        await Until("the view-only mode line", () => WindowSays("View only.") ? window.Content : null);
    }

    private async Task ReadyForDrag()
    {
        if (await Shown("SandboxControl") is not Switch control)
        {
            throw new CheckFailedException("SandboxControl is not a switch");
        }

        control.Value = true;
        await Until(
            "the control mode line",
            () => WindowSays("Clicks and keys go to the sandbox.") ? window.Content : null);
        Report("ui-check wait: drag the sandbox picture");
    }

    private async Task ReplyMetrics()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        foreach (var style in new[] { ConversationStyle.Bubbles, ConversationStyle.Document })
        {
            foreach (var width in new[] { 280, 360, 680 })
            {
                await CheckReplyMetrics(root, style, width);
            }
        }
    }

    private async Task CheckReplyMetrics(FrameworkElement root, ConversationStyle style, int width)
    {
        var reply = new ChatEntry { Width = width };
        var id = Guid.CreateVersion7();
        var message = new ChatMessage("sample", false, "Sample reply")
        {
            At = DateTimeOffset.UnixEpoch,
            RunId = id,
            EndsReply = true,
            FinishesReply = true,
        };
        var usage = new RunUsageDetail(id, "USD", new UsageFigure(0.004m, 148_180, 33_921), null)
        {
            ModelOutputRate = 123.4,
        };
        var options = new ChatEntryParameters("Sample bot", 0)
        {
            ShowReplyMetrics = true,
            Style = style,
            LoadUsage = _ => Task.FromResult(usage),
        };
        var popup = new Popup { XamlRoot = root.XamlRoot, Child = reply, IsOpen = true };
        try
        {
            reply.Show(message, options, isNewest: false);
            reply.ShowMetrics();
            var caption = await Until("usage inside the reply", () => Descendants(reply).OfType<TextBlock>()
                .FirstOrDefault(part => IsShown(part) && part.Text == ReplyUsageViewModel.Metrics(usage)));
            Require(AutomationProperties.GetName(caption).Contains("123.4 output tokens per second", StringComparison.Ordinal),
                "the caption did not name the output rate");
            FrameworkElement bubble = style is ConversationStyle.Bubbles
                ? Descendants(reply).OfType<Facet>().First(surface => Descendants(surface).Contains(caption))
                : reply;
            var bounds = BoundsIn(caption, bubble);
            Require(bounds.Left >= -1 && bounds.Right <= bubble.ActualWidth + 1 && bounds.Bottom <= bubble.ActualHeight + 1,
                "usage extends outside a narrow bubble");
            reply.Show(message, options with { ShowReplyMetrics = false }, isNewest: false);
            Require(!IsShown(caption), "turning off reply usage left the caption behind");
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private bool WindowSays(string words) =>
        Words(window.Content ?? throw new CheckFailedException("the window has no content"))
            .Any(said => said.Contains(words, StringComparison.Ordinal));

    private static bool IsFailure(string words) =>
        words.StartsWith("Not uploaded", StringComparison.Ordinal) || IsRefusal(words);

    private static bool IsRefusal(string words) =>
        Enum.GetValues<FileRefusal>().Where(refusal => refusal is not FileRefusal.None)
            .Any(refusal => words == FileWords.Refused(refusal, "Check bot"));

    private async Task FileActions()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var card = new FileCard
        {
            Width = 300,
            File = new SharedFile(Guid.CreateVersion7(), "sample.md", "text/markdown", 5_000, "/files/sample", true,
                DateTimeOffset.UnixEpoch, Preview: "Sample document"),
            ReadWhole = _ => Task.FromResult(new FileText("Sample document in full.", false)),
        };
        var popup = new Popup { XamlRoot = root.XamlRoot, Child = card, IsOpen = true };
        try
        {
            var expand = await Until("the action to read the full text", () =>
                Descendants(card).OfType<InlineAction>().FirstOrDefault(action => IsShown(action) && action.Label == "Show all"));
            var preview = await Until("the action to preview Markdown", () =>
                Descendants(card).OfType<InlineAction>().FirstOrDefault(action => IsShown(action) && action.Label == "Preview"));
            Require(AutomationProperties.GetName(expand).Contains("sample.md", StringComparison.Ordinal)
                && AutomationProperties.GetName(preview).Contains("sample.md", StringComparison.Ordinal), "file actions must name the file");
            Require(Math.Abs(BoundsIn(expand, card).Top - BoundsIn(preview, card).Top) <= 1,
                "reading and previewing should share a row");
            Require(expand.ActualHeight >= Targets.Minimum - 1 && preview.ActualHeight >= Targets.Minimum - 1,
                "a file action lost its tap target");
            card.Width = 160;
            await Until("the preview action to wrap", () =>
                BoundsIn(preview, card).Top >= BoundsIn(expand, card).Bottom - 1 ? card : null);
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private async Task Back()
    {
        await Press("TalkBack");
        await Until("the crew without the conversation", () =>
            Find("CrewRow") is { } row && Find("ComposerField") is null ? row : null);
    }

    /// <summary>
    /// Every pressable control on Bots and Status is at least a pointer's height with a pointer, or a finger's
    /// height on a device. The card's row carries the height of the link inside its name, so the link itself is not
    /// measured.
    /// </summary>
    private async Task LongMultilineEditor()
    {
        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var sample = string.Concat(Enumerable.Repeat("Sample instructions that wrap onto the next line. ", 60));
        var area = new TextArea { Width = 272, Rows = 4, Label = "Sample instructions", Value = sample };
        var popup = new Popup { XamlRoot = root.XamlRoot, Child = area, IsOpen = true };
        try
        {
            var input = await Until("the instructions to be shown", () =>
                Descendants(area).OfType<TextBox>().FirstOrDefault(IsShown));
            var viewport = (area.Rows * input.FontSize * Tokens.Number("DvLeadingText")) + input.Padding.Top + input.Padding.Bottom;
            Require(input.ActualHeight <= viewport + 1, "a long value grew the editor beyond its rows");
            input.SelectionStart = input.Text.Length;
            Require(input.SelectionStart == sample.Length && input.Text == sample, "the end of the text must remain editable");
            area.Width = 208;
            await Until("the editor to narrow", () => input.ActualWidth <= area.Width + 1 ? input : null);
            Require(input.ActualHeight <= viewport + 1 && area.Value == sample, "wrapping changed the editor height or value");
        }
        finally
        {
            popup.IsOpen = false;
        }
    }

    private async Task TargetSizes()
    {
        var minimum = OperatingSystem.IsAndroid() || OperatingSystem.IsIOS() ? 44d : 32d;
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();

        navigator.NavigateTo(Addresses.Bots);
        await Shown("NewBot");
        CheckHeights("Bots", minimum);

        navigator.NavigateTo(Addresses.Status);
        await Until("the status report", () => WindowSays("This server") ? window.Content : null);
        CheckHeights("Status", minimum);

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    private void CheckHeights(string screen, double minimum)
    {
        if (window.Content is not FrameworkElement root)
        {
            throw new CheckFailedException($"{screen} has no content to measure");
        }

        var pressables = Descendants(root).Prepend(root)
            .OfType<FrameworkElement>()
            .Where(IsShown)
            .Where(element => element is Pressable or ToggleButton)
            .Where(element => element is not RowLink)
            .ToList();

        if (pressables.Count == 0)
        {
            throw new CheckFailedException($"{screen} has no pressable controls to measure");
        }

        var small = pressables
            .Where(element => element.ActualHeight < minimum - 0.5)
            .Select(element =>
                $"{element.GetType().Name} {AutomationProperties.GetName(element)}: {element.ActualHeight:0.#}px")
            .ToList();

        if (small.Count > 0)
        {
            throw new CheckFailedException(
                $"{screen} has pressable controls below {minimum:0}px: {string.Join("; ", small)}");
        }
    }

    /// <summary>
    /// The projects screen draws each project as a card whose name opens it, at both widths the app must work at.
    /// The check server makes one project and passes its address to the app.
    /// </summary>
    private async Task ProjectsList()
    {
        var project = settings.ProjectId
            ?? throw new CheckFailedException("no project was named for the screen checks");
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            navigator.NavigateTo(Addresses.Projects);
            await Press("ProjectCard");
            await Until("the project screen", () =>
                navigator.Current == Addresses.Project(project) ? window.Content : null);
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    /// <summary>
    /// The check server has no speech model. So the Voice page says what voice needs and its link goes to Models, at
    /// both widths the app must work at, and the conversation shows no control of voice: no microphone and no Call.
    /// </summary>
    private async Task NotificationSwipe()
    {
        Require(SwipeDismiss.Reached(100, 2, 360, true, false) && SwipeDismiss.Reached(-100, 2, 360, true, false),
            "a toast must dismiss to either side");
        Require(SwipeDismiss.Reached(1, -100, 360, true, false) && SwipeDismiss.Reached(1, 100, 360, false, true),
            "a toast can go up and a sheet can go down");
        Require(!SwipeDismiss.Reached(8, 0, 360, true, false) && !SwipeDismiss.Reached(80, 80, 360, false, true)
            && !SwipeDismiss.Reached(0, 100, 360, false, false), "short, diagonal and scrolling gestures must cancel");

        var root = window.Content as FrameworkElement ?? throw new CheckFailedException("the window has no content");
        var service = new ToastService(TimeProvider.System);
        using var model = new ToastHostViewModel(service);
        var screen = new Border { Background = Tokens.Transparent, Child = Styles.Text("Sample page") };
        var host = new ToastHost(screen) { Width = 320, Height = 256, Model = model };
        var popup = new Popup { XamlRoot = root.XamlRoot, Child = host, IsOpen = true };
        try
        {
            await Until("the page to fill its host", () => IsShown(screen) && screen.ActualHeight >= host.Height - 1 ? screen : null);
            service.Show("Sample saved.", ToastKind.Success);
            var message = await Until("the feedback to appear", () => Descendants(host).OfType<TextBlock>()
                .FirstOrDefault(part => IsShown(part) && AutomationProperties.GetName(part) == "Success Sample saved."));
            host.UpdateLayout();
            var feedback = BoundsIn(message, host);
            var page = BoundsIn(screen, host);
            Require(feedback.Bottom <= page.Top + 1,
                $"feedback covers the page: feedback {feedback.Y}+{feedback.Height}, page {page.Y}+{page.Height}, host {host.ActualHeight}");
            Require(screen.ActualHeight + message.ActualHeight <= host.ActualHeight + 1,
                $"feedback covers the page ({screen.ActualHeight} + {message.ActualHeight} in {host.ActualHeight})");
            model.Dismiss(service.Toasts.Single());
            await Until("the page to reclaim the space", () =>
                screen.ActualHeight >= host.Height - 1 && BoundsIn(screen, host).Top < 1 ? screen : null);
        }
        finally
        {
            host.Model = null;
            popup.IsOpen = false;
        }
    }

    private async Task VoicePage()
    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            navigator.NavigateTo(Addresses.Voice);
            await Shown("VoiceNeedsModel");
            await Press("VoiceConnectOne");
            await Until("the models screen", () => navigator.Current == Addresses.Models ? window.Content : null);
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
        await OpenConversation();

        if (Find("ComposerMicrophone") is not null || Find("TalkCall") is not null)
        {
            throw new CheckFailedException("a control of voice is shown although nothing can listen or hold a call");
        }

        await Back();
    }

#if !__ANDROID__ && !__IOS__
    /// <summary>
    /// On a desktop the Computers screen offers this computer: one press picks the run's folder (the harness answers
    /// the system's dialog), pairs with the signed-in session, shows no code, and the connector reaches the server, which
    /// then lists the computer as connected, once, in this computer's own card. Both widths the app must work at.
    /// </summary>
    private async Task ThisComputer()
    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        // The name, not the whole path: the app shows the path with links resolved (/private/var on macOS).
        var folder = System.IO.Path.GetFileName(Checks.CheckFolder.Path);
        await AtWidth(requiredWidths[0]);
        navigator.NavigateTo(Addresses.Computers);
        await Press("LetBotsWorkButton");
        await Until("the connected folder", () =>
            WindowSays(folder) && WindowSays(ComputersViewModel.ConnectedWords) ? window.Content : null, TimeSpan.FromSeconds(60));

        if (WindowSays("drover-connector ") || !WindowSays(ComputersViewModel.AddComputerWords))
        {
            throw new CheckFailedException("this computer showed a pairing command, or the way to add another computer went");
        }

        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            await Shown("AllowRoutinesSwitch");
            await Shown("AllowSharedSwitch");
            await ThisScreen();
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    /// <summary>
    /// The same card offers this computer's screen, here a sample one with sample apps and a sample bot
    /// (<see cref="Checks.SampleScreenSource"/>): off until its switch is turned, every state the system can put it in
    /// says its sentence, a bot's first use of an app asks once with three answers, an app always allowed is listed
    /// and can be removed, and Pause stops the bot until Resume. Every control is used through its automation peer.
    /// Each bot action is a job put to the computer's screen jobs, as a connector puts the server's.
    /// </summary>
    private async Task ThisScreen()
    {
        var services = ((App)Application.Current).Services;
        var source = services.GetRequiredService<Checks.SampleScreenSource>();
        var screen = services.GetRequiredService<DesktopScreen>();
        var here = services.GetRequiredService<IThisComputer>();
        var mail = Checks.SampleScreenSource.Windows[0];

        await Shown("AllowScreenSwitch");
        Require(Find("TakeOverSwitch") is null, "the screen is off, and its second switch is shown");
        Require(WindowSays(ComputersViewModel.ScreenSentence), "the screen's switch does not say what turning it on allows");
        Require(Find("ScreenPauseButton") is null && !WindowSays(ComputersViewModel.AlwaysAllowedTitle), "the screen is off, and it shows a bot or an app");

        foreach (var (readiness, sentence, stays) in new[]
        {
            (ScreenReadiness.UnsignedBuild, ComputersViewModel.UnsignedBuildSentence, false),
            (ScreenReadiness.DesktopNotSupported, ComputersViewModel.DesktopNotSupportedSentence, false),
            (ScreenReadiness.NoDesktopSession, ComputersViewModel.NoDesktopSessionSentence, false),
            (ScreenReadiness.ProtectedFolder, ComputersViewModel.ProtectedFolderSentence, false),
            (ScreenReadiness.MissingPermission, ScreenCheckPanel.MacAccessibilityMissingSentence, true),
            (ScreenReadiness.RestartNeeded, ScreenCheckPanel.MacRestartNeededSentence, true),
        })
        {
            source.Readiness = readiness;
            await here.CheckScreen();

            if (stays)
            {
                // The person's wish is kept while the system has not allowed it; the sentence says what is missing.
                await Turn("AllowScreenSwitch", on: true);
            }

            await Until($"the sentence for {readiness}", () => WindowSays(sentence) ? window.Content : null);
            Require(
                await Shown("AllowScreenSwitch") is Switch { IsEnabled: var enabled } && enabled == stays,
                $"the screen's switch can{(stays ? "not" : string.Empty)} be turned while the system says {readiness}");
            Require(screen.Jobs is null, $"a screen is offered to bots while the system says {readiness}");
            Require(
                await Shown("ScreenCheckRows") is Disclosure { Open: true, Summary: "1 check has not passed" },
                $"the check panel is not open on its failing line while the system says {readiness}");
            Require(WindowSays(ScreenCheckPanel.NotPassedWords), $"the failing line does not say so in words while the system says {readiness}");
            Require(!ScrollsSideways(await Shown("AllowScreenSwitch")), $"the card scrolls sideways while the system says {readiness}");

            if (stays)
            {
                await Turn("AllowScreenSwitch", on: false);
            }
        }

        // A line the app can put right has one button, named for what it does, and the button reaches the source.
        source.Readiness = ScreenReadiness.MissingPermission;
        await here.CheckScreen();
        await Turn("AllowScreenSwitch", on: true);
        var fix = (Button)await Shown("ScreenFixAccessibilitySettings");
        Require(AutomationProperties.GetName(fix) == ScreenCheckPanel.AccessibilitySettingsWords, "the fix is not named for what it does");
        Require(!ScrollsSideways(fix), "the check panel scrolls sideways");
        await Press("ScreenFixAccessibilitySettings");
        await Until("the fix to reach this computer", () => source.Fixes.Contains(ScreenFix.AccessibilitySettings) ? window.Content : null);
        Require(Find("ScreenTestStart") is null, "the self-test is offered while a check has not passed");
        await Turn("AllowScreenSwitch", on: false);
        Require(Find("ScreenCheckRows") is null, "a screen that is off and can be turned on lists checks");

        source.Readiness = ScreenReadiness.Ready;
        await here.CheckScreen();
        await Turn("AllowScreenSwitch", on: true);
        await Until("the screen to be offered", () => screen.Jobs is not null ? window.Content : null);

        // Every check passed: the panel says so in its one line, and opened it lists each line as passed and offers
        // the self-test, which says how it went. The check build opens no test window, so its test does not pass.
        var checks = (Disclosure)await Until(
            "the check panel to say every check passes",
            () => Find("ScreenCheckRows") is Disclosure { Summary: ScreenCheckPanel.EveryCheckPassesWords } panel ? panel : null);
        Require(ScreenCheckPanel.Json(here.Screen).Contains("\"status\": \"ok\"", StringComparison.Ordinal), "the details do not say what the panel says");
        checks.Open = true;
        var test = (Button)await Shown("ScreenTestStart");
        Require(AutomationProperties.GetName(test) == ScreenCheckPanel.TestWords, "the self-test's button is not named");
        Require(!WindowSays(ScreenCheckPanel.NotPassedWords), "a line says it has not passed while every check passes");
        await Press("ScreenTestStart");
        await Until("the self-test to say how it went", () => WindowSays(ScreenCheckPanel.TestFailedSentence) ? window.Content : null);
        checks.Open = false;
        var jobs = screen.Jobs!;
        await Turn("TakeOverSwitch", on: true);
        await Until("take over to reach the screen jobs", () => jobs.TakeOver ? window.Content : null);
        await Turn("TakeOverSwitch", on: false);

        // "Advanced" is closed and says every safeguard is on. Opened through its automation peer, each switch says
        // what it risks and reaches the screen jobs; turned back, every limit holds again.
        var advanced = (Disclosure)await Shown("ScreenAdvanced");
        Require(!advanced.Open && advanced.Summary == ComputersViewModel.EveryLimitOnWords, "Advanced starts open, or does not say every safeguard is on");
        var opener = Descendants(advanced).OfType<Microsoft.UI.Xaml.Controls.Button>()
            .Select(button => FrameworkElementAutomationPeer.CreatePeerForElement(button)?.GetPattern(PatternInterface.ExpandCollapse))
            .OfType<IExpandCollapseProvider>()
            .FirstOrDefault() ?? throw new CheckFailedException("Advanced cannot be opened through its automation peer");
        opener.Expand();
        await Until("Advanced to open", () => advanced.Open ? advanced : null);

        foreach (var (freedom, words, risk) in new[]
        {
            (ScreenFreedom.EveryApp, ComputersViewModel.EveryAppWords, ComputersViewModel.EveryAppRisk),
            (ScreenFreedom.GuardedApps, ComputersViewModel.GuardedAppsWords, ComputersViewModel.GuardedAppsRisk),
            (ScreenFreedom.AnyKeys, ComputersViewModel.AnyKeysWords, ComputersViewModel.AnyKeysRisk),
            (ScreenFreedom.AnyText, ComputersViewModel.AnyTextWords, ComputersViewModel.AnyTextRisk),
        })
        {
            var turned = await Shown($"ScreenFreedom{freedom}");
            Require(turned is Switch { Value: false, Label: var label } && label == words, $"the switch for {freedom} starts on, or is not named in words");
            Require(WindowSays(risk), $"the switch for {freedom} does not say what turning it on risks");
            await Turn($"ScreenFreedom{freedom}", on: true);
            Require(ReferenceEquals(Find($"ScreenFreedom{freedom}"), turned), $"turning the switch for {freedom} drew the card again, which loses the keyboard's place");
            Require(!ScrollsSideways(turned), $"the card scrolls sideways with the switch for {freedom} on");
        }

        await Until("every choice to reach the screen jobs", () =>
            jobs.Choices == new ScreenChoices(AskForEachApp: false, RefuseApps: false, RefuseKeys: false, RefuseText: false) ? window.Content : null);
        await Until("Advanced to say four safeguards are off", () => advanced.Summary == "4 safeguards are off" ? advanced : null);

        foreach (var freedom in Enum.GetValues<ScreenFreedom>())
        {
            await Turn($"ScreenFreedom{freedom}", on: false);
        }

        await Until("every limit to hold again", () => jobs.Choices == ScreenChoices.Safe ? window.Content : null);
        opener.Collapse();
        await jobs.Do(
            ConnectorJobKinds.ScreenWindows,
            JsonSerializer.SerializeToElement(new LocalScreenJob(
                Checks.SampleScreenSource.Run, Checks.SampleScreenSource.Conversation, Checks.SampleScreenSource.Bot)),
            Checks.SampleScreenSource.Caller,
            CancellationToken.None);
        await Until("the bot on the screen", () =>
            WindowSays(ComputersViewModel.UsingWords(Checks.SampleScreenSource.Bot, null)) ? window.Content : null);

        // The bot's first use of an app: the question, closed with the keyboard, asks again; "Always allow" lists it.
        var closedClick = SampleBotClicks(jobs, mail);
        var asked = ScreenAppPromptViewModel.QuestionFor(Checks.SampleScreenSource.Bot, mail.App);
        await Shown("ScreenAppAllowOnce");
        var refuse = await Shown("ScreenAppDontAllow");
        await Until("the focus on the answer that allows nothing", () => IsFocused(refuse) ? refuse : null);
        Require(Named(ScreenAppPromptViewModel.AlwaysAllowFor(mail.App)), "the question's \"Always allow\" does not name the app");
        Require(Says(asked), "the question does not name the bot and the app");
        OpenDialog().CloseFromKeyboardForCheck();
        await Until("the question to close", () => Find("ScreenAppAllowOnce") is null ? window.Content : null);
        await closedClick;
        Require(screen.State.Apps.Count == 0, "closing the question allowed the app");
        var alwaysAllowedClick = SampleBotClicks(jobs, mail);
        await Shown("ScreenAppAlwaysAllow");
        await Press("ScreenAppAlwaysAllow");
        await alwaysAllowedClick;
        await Until("the app to be listed", () =>
            WindowSays(ComputersViewModel.AlwaysAllowedTitle) && Named(ComputersViewModel.RemoveAppAccessibleName(mail.App)) ? window.Content : null);

        await SampleBotClicks(jobs, mail);
        await Until("the bot at work in the app", () =>
            WindowSays(ComputersViewModel.UsingWords(Checks.SampleScreenSource.Bot, mail.App)) ? window.Content : null);
        Require(Named(ComputersViewModel.PauseAccessibleName), "Pause has no accessible name");
        await Press("ScreenPauseButton");
        await Until("Paused", () =>
            WindowSays(ComputersViewModel.PausedWords) && Named(ComputersViewModel.ResumeAccessibleName) ? window.Content : null);
        Require(screen.State.Paused, "Pause did not pause the screen");
        Require(!ScrollsSideways(await Shown("ScreenPauseButton")), "the card scrolls sideways while paused");
        await Press("ScreenPauseButton");
        await Until("the screen session to end", () =>
            !screen.State.InUse && !screen.State.Paused && Find("ScreenPauseButton") is null ? window.Content : null);
        await jobs.Do(
            ConnectorJobKinds.ScreenWindows,
            JsonSerializer.SerializeToElement(new LocalScreenJob(
                Checks.SampleScreenSource.Run, Checks.SampleScreenSource.Conversation, Checks.SampleScreenSource.Bot)),
            Checks.SampleScreenSource.Caller,
            CancellationToken.None);
        await Until("the relisted screen to offer Pause", () =>
            screen.State.InUse && Named(ComputersViewModel.PauseAccessibleName) ? window.Content : null);

        // The other two answers, each for another app: one lets the bot in for the conversation, one keeps it out.
        var notes = Checks.SampleScreenSource.Windows[1];
        var allowedOnceClick = SampleBotClicks(jobs, notes);
        await Shown("ScreenAppAllowOnce");
        await Press("ScreenAppAllowOnce");
        await allowedOnceClick;
        await Until("the bot at work after \"Allow once\"", () =>
            WindowSays(ComputersViewModel.UsingWords(Checks.SampleScreenSource.Bot, notes.App))
                ? window.Content
                : null);
        Require(!Named(ComputersViewModel.RemoveAppAccessibleName(notes.App)), "\"Allow once\" listed the app as always allowed");

        var calendar = Checks.SampleScreenSource.Windows[2];
        var refusedClick = SampleBotClicks(jobs, calendar);
        await Shown("ScreenAppDontAllow");
        await Press("ScreenAppDontAllow");
        await refusedClick;
        await Until("the question to close", () => Find("ScreenAppDontAllow") is null ? window.Content : null);
        var toldAgain = await SampleBotClicks(jobs, calendar);
        var told = toldAgain.Result.TryGetProperty("note", out var note) ? note.GetString() : null;
        Require(
            told == ScreenJobs.NotAllowedSentence(Checks.SampleScreenSource.Caller.Person, calendar.App),
            "the bot was not told the person refused");
        Require(Find("ScreenAppDontAllow") is null, "an app the person refused asked again in the same conversation");
        Require(
            !WindowSays(ComputersViewModel.UsingWords(Checks.SampleScreenSource.Bot, calendar.App)),
            "the bot is shown at work in an app the person refused");

        await PressNamed(ComputersViewModel.RemoveAppAccessibleName(mail.App));
        await Until("the list to go with its last app", () => !WindowSays(ComputersViewModel.AlwaysAllowedTitle) ? window.Content : null);

        await Turn("AllowScreenSwitch", on: false);
        await Until("the screen to be taken back", () =>
            screen.Jobs is null && Find("TakeOverSwitch") is null && Find("ScreenPauseButton") is null ? window.Content : null);
    }

    /// <summary>One click by the sample bot in a window of the sample screen, in the check's one conversation.</summary>
    private static Task<LocalJobOutcome> SampleBotClicks(ScreenJobs jobs, ScreenWindow window) =>
        jobs.Do(
            ConnectorJobKinds.ScreenClick,
            JsonSerializer.SerializeToElement(new LocalScreenClickJob(
                Checks.SampleScreenSource.Run, Checks.SampleScreenSource.Conversation, window.Id, "e1", null, null, "left", false, Checks.SampleScreenSource.Bot)),
            Checks.SampleScreenSource.Caller,
            CancellationToken.None);

    /// <summary>Turns the switch with the id through its automation peer, as a press of Space on it does.</summary>
    private async Task Turn(string id, bool on)
    {
        var target = await Until($"{id} to be enabled", () => Find(id) is Switch { IsEnabled: true } found ? found : null);

        if (target.Value == on)
        {
            return;
        }

        if (FrameworkElementAutomationPeer.CreatePeerForElement(target)?.GetPattern(PatternInterface.Toggle) is not IToggleProvider toggle)
        {
            throw new CheckFailedException($"{id} cannot be turned through its automation peer");
        }

        toggle.Toggle();
        await Until($"{id} to be {(on ? "on" : "off")}", () => Find(id) is Switch found && found.Value == on ? found : null);
    }

    /// <summary>Presses the one button with the accessible name through its automation peer.</summary>
    private async Task PressNamed(string name)
    {
        var target = await Until($"a button named {name}", () => Roots()
            .SelectMany(root => Descendants(root).Prepend(root))
            .OfType<Microsoft.UI.Xaml.Controls.Button>()
            .FirstOrDefault(button => button.IsEnabled && AutomationProperties.GetName(button) == name));

        if (FrameworkElementAutomationPeer.CreatePeerForElement(target)?.GetPattern(PatternInterface.Invoke) is not IInvokeProvider invoker)
        {
            throw new CheckFailedException($"{name} cannot be pressed through its automation peer");
        }

        invoker.Invoke();
    }

    /// <summary>Whether the window or anything open over it says the words.</summary>
    private bool Says(string words) => Roots().Any(root => Words(root).Any(said => said.Contains(words, StringComparison.Ordinal)));

    private Dialog OpenDialog() => Roots()
        .SelectMany(root => Descendants(root).Prepend(root))
        .OfType<Dialog>()
        .FirstOrDefault(element => element.Open)
        ?? throw new CheckFailedException("no dialog is open");
#endif

    private async Task ProjectChat()
    {
        var id = settings.ProjectId ?? throw new CheckFailedException("no project for a chat");
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        var folder = Addresses.Project(id);
        navigator.NavigateTo(folder);
        await Press("NewProjectChat");
        await Shown("ProjectChatBack");
        await Shown("ComposerField");
        var address = navigator.Current;
        Require(address.StartsWith($"{folder}/chat/", StringComparison.Ordinal), "the project opened a side chat");
        await Press("ProjectChatBack");
        await Until("the project without a duplicate history entry", () =>
            navigator.Current == folder && navigator.Previous != address ? Find("ProjectChatRow") : null);
        await Press("ProjectChatRow");
        await Shown("ProjectChatBack");
        Require(navigator.Current == address, "the project did not reopen the same conversation");
        navigator.StepBack();
        await Until("Back to the folder", () => navigator.Current == folder ? Find("ProjectChatRow") : null);
        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
    }

    /// <summary>
    /// The header's back button on a project takes a person to the projects screen, at both widths the app must work
    /// at. The screen checks make one project through the API and pass its address to the app.
    /// </summary>
    private async Task ProjectBack()
    {
        var project = settings.ProjectId
            ?? throw new CheckFailedException("no project was named for the screen checks");
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            navigator.NavigateTo(Addresses.Project(project));
            await Shown("ScreenBack");
            await Press("ScreenBack");
            await Until("the projects screen", () =>
                navigator.Current == Addresses.Projects && Find("ScreenBack") is null ? window.Content : null);
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    /// <summary>
    /// The add form opens as a sheet from the header action and takes the focus into its Name field. The check then
    /// takes the keyboard close path Escape uses and requires the focus to go back to the action that opened it.
    /// </summary>
    /// <summary>
    /// The model chip opens the picker as a sheet at phone width. Its search box and its first row have accessible
    /// names, and the sheet closes from the keyboard.
    /// </summary>
    private async Task ModelPicker()
    {
        await Press("ConversationModel");
        await Shown("ModelPickerSearch");
        Require(Named("Search models"), "the picker's search box has no accessible name");
        Require(
            Roots()
                .SelectMany(root => Descendants(root).Prepend(root))
                .Any(element => AutomationProperties.GetName(element).StartsWith("Use the bot's default", StringComparison.Ordinal)),
            "the bot's default row has no accessible name");

        var sheet = Roots()
            .SelectMany(root => Descendants(root).Prepend(root))
            .OfType<Sheet>()
            .FirstOrDefault(element => element.Open)
            ?? throw new CheckFailedException("the picker's sheet is not open");
        sheet.CloseFromKeyboardForCheck();

        await Until("the picker to close", () => Find("ModelPickerSearch") is null ? window.Content : null);
    }

    private async Task ToolServerSheet()
    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        navigator.NavigateTo(Addresses.Tools);
        var add = await Shown("AddToolServer");
        await Until("AddToolServer to take focus", () =>
        {
            add.Focus(FocusState.Keyboard);
            return IsFocused(add) ? add : null;
        });

        await Press("AddToolServer");
        var name = await Shown("ToolServerName");
        await Until("the Name field to take focus", () => IsFocused(name) ? name : null);

        var sheet = Roots()
            .SelectMany(root => Descendants(root).Prepend(root))
            .OfType<Sheet>()
            .FirstOrDefault(element => element.Open)
            ?? throw new CheckFailedException("the add sheet is not open");
        sheet.CloseFromKeyboardForCheck();

        await Until("the sheet to close", () => Find("ToolServerName") is null ? window.Content : null);
        await Until("the focus to return to AddToolServer", () => IsFocused(add) ? add : null);
    }

    private static Windows.Foundation.Rect BoundsInWindow(FrameworkElement element) =>
        element.TransformToVisual(null).TransformBounds(new(0, 0, element.ActualWidth, element.ActualHeight));

#if __IOS__
    private async Task ConversationAboveKeyboard()
    {
        var pane = Windows.UI.ViewManagement.InputPane.GetForCurrentView();
        var header = await Shown("TalkBack");
        var status = await Shown("ConversationStatus");
        var send = await Shown("ComposerSend");
        var field = await Shown("ComposerField") as TextBox ?? throw new CheckFailedException("the composer field is missing");
        var top = BoundsInWindow(header).Top;
        var bottom = BoundsInWindow(status).Bottom;

        // Focus alone can settle before Uno tries to move the viewport. A tap can reverse that order.
        var showing = (Windows.UI.ViewManagement.InputPaneVisibilityEventArgs?)null;
        pane.Showing += KeyboardShowing;
        try
        {
            field.Focus(FocusState.Pointer);
            var opened = await Until("the iOS software keyboard to open", () => pane.Visible && IsFocused(field) ? showing : null);
            Require(opened.EnsuredFocusedElementInView, "the padded shell should prevent a second viewport adjustment");
        }
        finally
        {
            pane.Showing -= KeyboardShowing;
        }

        // The first layout can be right before the queued focus adjustment moves the whole page.
        var settled = System.Diagnostics.Stopwatch.StartNew();
        await Until("the header and footer to stay at the safe edges while typing", () =>
        {
            if (!pane.Visible || Math.Abs(BoundsInWindow(header).Top - top) > 1
                || Math.Abs(BoundsInWindow(status).Bottom - pane.OccludedRect.Top) > 1)
            {
                settled.Restart();
                return null;
            }

            return settled.Elapsed >= TimeSpan.FromMilliseconds(500) ? status : null;
        });
        Require(BoundsInWindow(send).Bottom <= pane.OccludedRect.Top, "Send should stay above the keyboard");
        pane.TryHide();
        await Until("the conversation to regain its full height", () =>
            !pane.Visible && Math.Abs(BoundsInWindow(status).Bottom - bottom) <= 1 ? status : null);

        void KeyboardShowing(
            Windows.UI.ViewManagement.InputPane sender,
            Windows.UI.ViewManagement.InputPaneVisibilityEventArgs args) => showing = args;
    }
#endif

#if __ANDROID__
    private async Task ComposerAfterRecents()
    {
        if (!OperatingSystem.IsAndroidVersionAtLeast(30))
        {
            return;
        }

        var field = await Shown("ComposerField") as TextBox
            ?? throw new CheckFailedException("the composer field is missing");
        var status = await Shown("ConversationStatus");
        var activity = Uno.UI.ContextHelper.Current as Droid.MainActivity
            ?? throw new CheckFailedException("the Android activity is missing");
        var pane = Windows.UI.ViewManagement.InputPane.GetForCurrentView();
        const string Draft = "Draft through Recents";
        field.Text = Draft;
        field.Focus(FocusState.Programmatic);
        pane.TryShow();
        await Until("the composer above the visible keyboard in a full-size window", () =>
            HasFullWindow(activity) && MeetsBottomInset(activity, status, keyboardVisible: true) ? field : null);

        Report("ui-check switch: recents");
        await Until("Recents to take focus", () => !activity.HasWindowFocus ? field : null);
        Report("ui-check switch: from recents");
        var settledAt = (long?)null;
        await Until("the composer to settle above the restored keyboard", RestoredComposer);
        Require(ReferenceEquals(Find("ComposerField"), field) && field.Text == Draft,
            "the same composer should keep its draft after Recents");
        pane.TryHide();
        field.Text = string.Empty;
        await Until("the composer to return to the bottom after the keyboard closes", () =>
            MeetsBottomInset(activity, status, keyboardVisible: false) ? field : null);

        FrameworkElement? RestoredComposer()
        {
            if (!activity.HasWindowFocus || !HasFullWindow(activity)
                || !MeetsBottomInset(activity, status, keyboardVisible: true))
            {
                settledAt = null;
                return null;
            }

            settledAt ??= System.Diagnostics.Stopwatch.GetTimestamp();
            return System.Diagnostics.Stopwatch.GetElapsedTime(settledAt.Value) >= TimeSpan.FromMilliseconds(400)
                ? field
                : null;
        }
    }

    private static bool HasFullWindow(Droid.MainActivity activity)
    {
        if (!OperatingSystem.IsAndroidVersionAtLeast(30)
            || activity.Window?.DecorView is not { IsAttachedToWindow: true } decor
            || activity.WindowManager?.CurrentWindowMetrics.Bounds is not { } bounds)
        {
            return false;
        }

        var location = new int[2];
        decor.GetLocationOnScreen(location);
        return location[0] == bounds.Left && location[1] == bounds.Top
            && decor.Width == bounds.Width() && decor.Height == bounds.Height();
    }

    private async Task ModelConnectionSheet()
    {
        if (!OperatingSystem.IsAndroidVersionAtLeast(30))
        {
            return;
        }

        var theme = ((App)Application.Current).Services.GetRequiredService<ThemeModel>();
        var choice = theme.Choice;
        try
        {
            await ModelConnectionSheetIn(theme, ThemeMode.Dark);
            await ModelConnectionSheetIn(theme, ThemeMode.Light);
        }
        finally
        {
            theme.Choose(choice);
        }
    }

    private async Task ModelConnectionSheetIn(ThemeModel theme, ThemeMode mode)
    {
        theme.Choose(theme.Choice with { Mode = mode });
        var expectedTheme = mode is ThemeMode.Dark ? ElementTheme.Dark : ElementTheme.Light;
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        var activity = Uno.UI.ContextHelper.Current as Droid.MainActivity
            ?? throw new CheckFailedException("the Android activity is missing");
        var root = await Until("the chosen theme", () =>
            window.Content is FrameworkElement content && content.ActualTheme == expectedTheme ? content : null);
        var xamlRoot = root.XamlRoot ?? throw new CheckFailedException("the window has no XAML root");
        navigator.NavigateTo(Addresses.Models);
        await Press("AddModelConnection");
        var name = await Shown("ModelConnectionName");
        var editor = await Until("the connection name to take focus", () =>
            IsFocused(name) ? FocusManager.GetFocusedElement(xamlRoot) as FrameworkElement : null);

        var scroll = VisualTreeHelper.GetParent(editor);
        while (scroll is not null && scroll is not ScrollViewer)
        {
            scroll = VisualTreeHelper.GetParent(scroll);
        }

        if (scroll is not ScrollViewer viewport || VisualTreeHelper.GetParent(viewport) is not FrameworkElement panel)
        {
            throw new CheckFailedException("the connection form has no scrollable panel");
        }

        var pane = Windows.UI.ViewManagement.InputPane.GetForCurrentView();
        pane.TryShow();
        await Until("the sheet to sit directly above the visible keyboard", () =>
            MeetsBottomInset(activity, panel, keyboardVisible: true) ? panel : null);
        await Until("the focused connection name to stay inside the scroll viewport", () =>
        {
            var bounds = BoundsInWindow(viewport);
            var field = BoundsInWindow(editor);
            return IsFocused(name) && field.Top >= bounds.Top - 1 && field.Bottom <= bounds.Bottom + 1
                ? editor
                : null;
        });

        // The harness captures the painted sheet, then closes the keyboard with Android Back.
        Report($"ui-check capture: model-connection-keyboard-{mode.ToString().ToLowerInvariant()}");
        await Until("the sheet to return to the bottom after the keyboard closes", () =>
            IsShown(panel) && MeetsBottomInset(activity, panel, keyboardVisible: false) ? panel : null);
        navigator.StepBack();
        await Until("the model connection sheet to close", () => Find("ModelConnectionName") is null ? root : null);
    }

    [System.Runtime.Versioning.SupportedOSPlatform("android37.0")]
    private async Task WorkspaceEditorAboveKeyboard()

    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        var activity = Uno.UI.ContextHelper.Current as Droid.MainActivity
            ?? throw new CheckFailedException("the Android activity is missing");
        navigator.NavigateTo(Addresses.Instructions);
        var field = await Shown("DefaultStyleField");
        var editor = await Until("the default style editor", () =>
            Descendants(field).OfType<TextBox>().FirstOrDefault(IsShown));
        var layout = Roots().SelectMany(Descendants).OfType<WorkLayout>().FirstOrDefault(IsShown)
            ?? throw new CheckFailedException("the instructions page has no workspace layout");
        var pane = Windows.UI.ViewManagement.InputPane.GetForCurrentView();
        editor.Focus(FocusState.Programmatic);
        pane.TryShow();
        await Until("the focused editor to scroll into view above the visible keyboard", () =>
        {
            var bounds = BoundsInWindow(layout.Scroller);
            var input = BoundsInWindow(editor);
            return HasFullWindow(activity) && MeetsBottomInset(activity, layout, keyboardVisible: true)
                && IsFocused(field) && input.Top >= bounds.Top - 1 && input.Bottom <= bounds.Bottom + 1
                    ? editor
                    : null;
        });
        pane.TryHide();
        await Until("the workspace to return to the bottom after the keyboard closes", () =>
            MeetsBottomInset(activity, layout, keyboardVisible: false) ? layout : null);
    }

    private static bool MeetsBottomInset(
        Droid.MainActivity activity, FrameworkElement element, bool keyboardVisible)
    {
        var content = activity.FindViewById(Android.Resource.Id.Content);
        if (!OperatingSystem.IsAndroidVersionAtLeast(30)
            || content?.RootWindowInsets is not { } insets
            || activity.WindowManager?.CurrentWindowMetrics.Bounds is not { } windowBounds
            || activity.Resources?.DisplayMetrics?.Density is not { } density)
        {
            return false;
        }

        var ime = Android.Views.WindowInsets.Type.Ime();
        if (insets.IsVisible(ime) != keyboardVisible)
        {
            return false;
        }

        var types = ime | Android.Views.WindowInsets.Type.SystemBars() | Android.Views.WindowInsets.Type.DisplayCutout();
        var location = new int[2];
        content.GetLocationOnScreen(location);
        var elementBottom = location[1] + BoundsInWindow(element).Bottom * density;
        var safeBottom = windowBounds.Bottom - insets.GetInsets(types).Bottom;
        return Math.Abs(elementBottom - safeBottom) <= 2 * density;
    }

#endif

    /// <summary>
    /// A new project is made from the header's plus button, at both widths the app must work at. The name is typed
    /// into the dialog's field and Enter makes the project and opens its page.
    /// </summary>
    private async Task ProjectCreate()
    {
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        const string Name = "Project from the dialog";
        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            navigator.NavigateTo(Addresses.Projects);
            await Press("NewProject");
            await Type("NewProjectName", Name);
            await PressEnter("NewProjectName");
            await Until($"the project named {Name}", () =>
            {
                var address = navigator.Current.ToString();
                return WindowSays(Name) && address.StartsWith($"{Addresses.Projects}/", StringComparison.Ordinal)
                    ? window.Content
                    : null;
            });
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    /// <summary>
    /// A project reads before it edits: no text field is on the page until the header's Edit button opens the sheet,
    /// and Escape closes it again, at both widths the app must work at.
    /// </summary>
    private async Task ProjectEdit()
    {
        var project = settings.ProjectId ?? throw new CheckFailedException("no project was named for the screen checks");
        var navigator = ((App)Application.Current).Services.GetRequiredService<Navigator>();
        foreach (var width in requiredWidths)
        {
            await AtWidth(width);
            navigator.NavigateTo(Addresses.Project(project));
            await Shown("ScreenBack");
            var edit = await Shown("EditProject");
            await Until("EditProject to take focus", () =>
            {
                edit.Focus(FocusState.Keyboard);
                return IsFocused(edit) ? edit : null;
            });
            if (VisibleEditor() is { } shown)
            {
                throw new CheckFailedException($"the project showed a text field before Edit: {shown.GetType().Name}");
            }

            await Press("EditProject");
            await Shown("ProjectNameField");
            var sheet = Roots()
                .SelectMany(root => Descendants(root).Prepend(root))
                .OfType<Sheet>()
                .FirstOrDefault(element => element.Open)
                ?? throw new CheckFailedException("the edit sheet is not open");
            sheet.CloseFromKeyboardForCheck();

            await Until("the edit sheet to close", () => Find("ProjectNameField") is null ? window.Content : null);
            await Until("the focus to return to EditProject", () => IsFocused(edit) ? edit : null);
        }

        navigator.NavigateTo(Addresses.Home);
        await Shown("CrewRow");
        await AtWidth(PhoneWidth);
    }

    private async Task FindSettings()
    {
        var trigger = await Shown("OpenSettings");
        Require(AutomationProperties.GetName(trigger).StartsWith("Settings", StringComparison.Ordinal),
            "the dock does not identify Settings");
        await Press("OpenSettings");
        var field = await Shown("SettingsSearch");
        var sheet = Roots().SelectMany(root => Descendants(root).Prepend(root)).OfType<Sheet>()
            .FirstOrDefault(element => element.Open) ?? throw new CheckFailedException("the settings sheet is not open");
        await Type("SettingsSearch", "appear");
        await Until("only Appearance in filtered settings", () =>
            Roots().SelectMany(root => Descendants(root)).OfType<MenuItem>()
                .Where(IsShown).Select(AutomationProperties.GetName).SequenceEqual(["Appearance"]) ? field : null);
        sheet.CloseFromKeyboardForCheck();
        await Until("the settings sheet to close", () => Find("SettingsSearch") is null ? trigger : null);
    }

    #endregion

    #region Actions

    /// <summary>
    /// A size in device independent pixels as the window's physical size. <c>AppWindow.Resize</c> takes physical
    /// pixels, so on a screen drawn at a scale above 1 (a Retina Mac) a size asked for as 360 would be 180 wide.
    /// </summary>
    private Windows.Graphics.SizeInt32 Physical(int width, int height)
    {
        var scale = window.Content?.XamlRoot?.RasterizationScale ?? 1;
        return new((int)Math.Round(width * scale), (int)Math.Round(height * scale));
    }

    private double Width() => (window.Content as FrameworkElement)?.ActualWidth ?? 0;

    private async Task Step(string name, Func<Task> step)
    {
        var watch = System.Diagnostics.Stopwatch.StartNew();

        try
        {
            await step();
        }
        catch (CheckFailedException failure)
        {
            Report($"ui-check fail: {name}: {failure.Message}");
            throw;
        }
        catch (Exception exception)
        {
            Report($"ui-check fail: {name}: {exception}");
            throw new CheckFailedException($"{name} threw {exception.GetType().Name}", exception);
        }

        Report($"ui-check pass: {name} ({watch.ElapsedMilliseconds} ms)");
    }

    private Task<FrameworkElement> Shown(string id, TimeSpan? wait = null) => Until(id, () => Find(id), wait);

    /// <summary>Puts the text in the editor with the id, or the editor inside it, as a person typing would leave it.</summary>
    private async Task Type(string id, string text)
    {
        var target = await Shown(id);

        switch (Descendants(target).Prepend(target).FirstOrDefault(IsEditor))
        {
            case TextBox box:
                box.Text = text;
                break;
            case PasswordBox box:
                box.Password = text;
                break;
#if __ANDROID__
            case Droid.AndroidTextEditor box:
                box.Text = text;
                break;
#endif
            default:
                throw new CheckFailedException($"{id} holds no text editor");
        }

        // A field passes what was typed on to its form when the editor says it changed.
        if (target is Field field)
        {
            await Until($"{id} to hold what was typed", () => field.Value == text ? field : null);
        }
    }

    /// <summary>Presses the control with the id through its automation peer, once it can be pressed.</summary>
    private async Task Press(string id)
    {
        var target = await Until($"{id} to be enabled", () =>
            Find(id) is Microsoft.UI.Xaml.Controls.Button { IsEnabled: true } button ? button : null);

        if (FrameworkElementAutomationPeer.CreatePeerForElement(target)?.GetPattern(PatternInterface.Invoke)
            is not Microsoft.UI.Xaml.Automation.Provider.IInvokeProvider invoker)
        {
            throw new CheckFailedException($"{id} cannot be pressed through its automation peer");
        }

        invoker.Invoke();
    }

    /// <summary>Submits the field the way Enter does, which is the path the key takes.</summary>
    private async Task PressEnter(string id)
    {
        if (await Shown(id) is not Field field)
        {
            throw new CheckFailedException($"{id} is not a field that Enter can submit");
        }

        field.SubmitFromKeyboard();
    }

    /// <summary>The first text editor actually drawn on the screen, including an open dialog or sheet.</summary>
    private FrameworkElement? VisibleEditor() => Roots()
        .SelectMany(root => Descendants(root).Prepend(root))
        .OfType<FrameworkElement>()
        .FirstOrDefault(element => IsShown(element) && IsEditor(element));

    private bool IsFocused(FrameworkElement element)
    {
        if (window.Content?.XamlRoot is not { } root)
        {
            return false;
        }

        for (var at = FocusManager.GetFocusedElement(root) as DependencyObject; at is not null; at = VisualTreeHelper.GetParent(at))
        {
            if (ReferenceEquals(at, element))
            {
                return true;
            }
        }

        return false;
    }
    // The next look is a timer tick rather than a delay so the check keeps running on the window's dispatcher.
    private Task<T> Until<T>(string what, Func<T?> probe, TimeSpan? wait = null)
        where T : class
    {
        if (probe() is { } already)
        {
            return Task.FromResult(already);
        }

        var found = new TaskCompletionSource<T>();
        var watch = System.Diagnostics.Stopwatch.StartNew();
        var limit = wait ?? patience;
        var queue = window.DispatcherQueue.CreateTimer();
        queue.Interval = poll;
        queue.IsRepeating = true;
        queue.Tick += (_, _) => Look(found, watch, limit, what, probe, queue.Stop);
        queue.Start();
        return found.Task;
    }

    private void Look<T>(
        TaskCompletionSource<T> found,
        System.Diagnostics.Stopwatch watch,
        TimeSpan limit,
        string what,
        Func<T?> probe,
        Action stop)
        where T : class
    {
        try
        {
            if (probe() is { } hit)
            {
                stop();
                found.TrySetResult(hit);
                return;
            }

            if (watch.Elapsed > limit)
            {
                stop();
                found.TrySetException(new CheckFailedException($"waited {limit.TotalSeconds:0} s for {what}"));
            }
        }
        catch (Exception exception)
        {
            stop();
            logger.LogError(exception, "The screen checks could not look at the page.");
            found.TrySetException(exception);
        }
    }

    #endregion

    #region The Tree

    /// <summary>The element on screen with the automation id, in the window or in an open popup.</summary>
    private FrameworkElement? Find(string id) => Roots()
        .SelectMany(root => Descendants(root).Prepend(root))
        .OfType<FrameworkElement>()
        .FirstOrDefault(element => AutomationIds.Matches(AutomationProperties.GetAutomationId(element), IsShown(element), id));

    private IEnumerable<DependencyObject> Roots()
    {
        if (window.Content is not { } content)
        {
            return [];
        }

        var popups = content.XamlRoot is { } root ? VisualTreeHelper.GetOpenPopupsForXamlRoot(root) : [];
        return popups.Select(popup => popup.Child).OfType<DependencyObject>().Prepend(content);
    }

    private static IEnumerable<DependencyObject> Descendants(DependencyObject root)
    {
        var waiting = new Stack<DependencyObject>([root]);

        while (waiting.TryPop(out var next))
        {
            for (var index = VisualTreeHelper.GetChildrenCount(next) - 1; index >= 0; index--)
            {
                var child = VisualTreeHelper.GetChild(next, index);
                waiting.Push(child);
                yield return child;
            }
        }
    }

    private static bool IsShown(FrameworkElement element)
    {
        if (!element.IsLoaded || element.ActualWidth <= 0 || element.ActualHeight <= 0)
        {
            return false;
        }

        for (DependencyObject? at = element; at is not null; at = VisualTreeHelper.GetParent(at))
        {
            if (at is UIElement { Visibility: Visibility.Collapsed })
            {
                return false;
            }
        }

        return true;
    }

    private static bool IsEditor(DependencyObject element) => element switch
    {
        TextBox or PasswordBox => true,
#if __ANDROID__
        Droid.AndroidTextEditor => true,
#endif
        _ => false,
    };

    /// <summary>The words inside the element, one entry for each piece of text, collapsed parts included.</summary>
    private static IEnumerable<string> Words(DependencyObject root) => Descendants(root).Select(TextOf).Where(words => words.Length > 0);

    /// <summary>The words drawn on screen under <paramref name="root"/>: a collapsed part says nothing.</summary>
    private static IEnumerable<string> DrawnWords(DependencyObject root) =>
        Descendants(root).OfType<FrameworkElement>().Where(IsShown).Select(TextOf).Where(words => words.Length > 0);

    private static string TextOf(DependencyObject element) => element switch
    {
        TextBlock block => block.Text,
        RichTextBlock block => string.Concat(block.Blocks
            .OfType<Microsoft.UI.Xaml.Documents.Paragraph>()
            .SelectMany(paragraph => Runs(paragraph.Inlines))),
        _ => string.Empty,
    };

    private static IEnumerable<string> Runs(IEnumerable<Microsoft.UI.Xaml.Documents.Inline> inlines)
    {
        foreach (var inline in inlines)
        {
            if (inline is Microsoft.UI.Xaml.Documents.Run run)
            {
                yield return run.Text;
            }
            else if (inline is Microsoft.UI.Xaml.Documents.Span span)
            {
                foreach (var words in Runs(span.Inlines))
                {
                    yield return words;
                }
            }
        }
    }

    #endregion

    #region Reporting

    private void Report(string line)
    {
#if __ANDROID__
        var entry = string.IsNullOrEmpty(settings.RunId) ? line : $"{settings.RunId} {line}";
        Android.Util.Log.Info(Tag, entry);
#else
        if (settings.ReportPath is { } path)
        {
            File.AppendAllText(path, $"{line}\n");
        }
#endif
        logger.LogWarning("{Line}", line);
    }

    // A desktop app closes, which tells the harness the report is complete. Android and iOS stay open: the harness
    // reads the result and stops the app itself.
    private static void Finish()
    {
#if !__ANDROID__ && !__IOS__
        Application.Current.Exit();
#endif
    }

    #endregion

    #region Nested Types

    private sealed class CheckFailedException(string message, Exception? inner = null) : Exception(message, inner);

    /// <summary>
    /// What a check read off the open screen: one value from each group the theme changes at run time. The set of text
    /// sizes is not part of equality, because which texts are on screen depends on what has loaded.
    /// </summary>
    private sealed record Seen(
        double RowMinimum,
        HashSet<double> TextSizes,
        double Space,
        double FrameCut,
        CornerLanguage Corners,
        double Bloom,
        double Duration,
        (YardTexture Texture, double Step) Yard,
        double CharacterLine,
        Color Ember)
    {
        public bool Equals(Seen? other) =>
            other is not null && RowMinimum == other.RowMinimum && Space == other.Space
            && FrameCut == other.FrameCut && Corners == other.Corners && Bloom == other.Bloom
            && Duration == other.Duration && CharacterLine == other.CharacterLine && Ember == other.Ember;

        public override int GetHashCode() => HashCode.Combine(RowMinimum, Space, FrameCut, Bloom, Duration, Ember);
    }

    #endregion
}
