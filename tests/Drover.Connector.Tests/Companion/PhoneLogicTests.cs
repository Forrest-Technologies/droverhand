namespace Drover.Connector.Tests.Companion;

/// <summary>A phone's keys, and the arithmetic between a window and its picture.</summary>
public sealed class PhoneKeysTests
{
    #region Tests

    [Theory]
    [InlineData("escape", PhoneKey.Back)]
    [InlineData("esc", PhoneKey.Back)]
    [InlineData("super", PhoneKey.Home)]
    [InlineData("menu", PhoneKey.Recents)]
    [InlineData("enter", PhoneKey.Enter)]
    [InlineData("backspace", PhoneKey.Backspace)]
    [InlineData("page_up", PhoneKey.PageUp)]
    [InlineData("page_down", PhoneKey.PageDown)]
    public void A_phone_has_these_keys(string name, PhoneKey key) =>
        PhoneKeys.Read([name]).Should().Be(key);

    [Fact]
    public void Every_other_key_and_any_two_together_is_none()
    {
        PhoneKey?[] known = [.. ScreenKeys.Names.Select(name => PhoneKeys.Read([name])).Where(key => key is not null)];

        known.Should().HaveCount(8, "the eight names above are the only ones of the fixed list a phone takes");
        PhoneKeys.Read(["a"]).Should().BeNull();
        PhoneKeys.Read(["home"]).Should().BeNull("home is the keyboard's key for the start of a line, not the Home button");
        PhoneKeys.Read(["ctrl", "enter"]).Should().BeNull();
        PhoneKeys.Read(["enter", "enter"]).Should().BeNull();
        PhoneKeys.Read([]).Should().BeNull();
        PhoneKeys.Read(["Enter"]).Should().BeNull("names are taken exactly as the fixed list writes them");
    }

    [Fact]
    public void A_key_that_types_is_asked_about_its_field_first()
    {
        ScreenLimits.WouldType(["backspace"]).Should().BeTrue("so backspace is never pressed in a password field");
        ScreenLimits.WouldType(["enter"]).Should().BeFalse();
        ScreenLimits.For("android").RefusesKeys(["super"]).Should().BeFalse("a phone presses one key, so it has no refused combination");
    }

    #endregion
}


public sealed class PhonePictureTests
{
    #region Tests

    [Theory]
    [InlineData(1080, 2400, 576, 1280)]
    [InlineData(2400, 1080, 1280, 576)]
    [InlineData(800, 600, 800, 600)]
    [InlineData(1280, 1280, 1280, 1280)]
    [InlineData(16384, 1, 1280, 1)]
    [InlineData(0, 100, 0, 0)]
    public void A_picture_keeps_the_shape_and_is_never_over_the_limit_or_made_larger(int width, int height, int pictureWidth, int pictureHeight) =>
        PhonePicture.Scaled(width, height).Should().Be(new ScreenSize(pictureWidth, pictureHeight));

    [Fact]
    public void A_point_of_the_picture_is_the_middle_of_what_it_pictures()
    {
        var window = new PhoneBounds(0, 100, 1080, 2300);
        var picture = PhonePicture.Scaled(window.Width, window.Height);

        picture.Should().Be(new ScreenSize(628, 1280));
        PhonePicture.OnDisplay(window, picture, 0, 0).Should().Be((0, 100));
        PhonePicture.OnDisplay(window, picture, 314, 640).Should().Be((540, 1200));
        PhonePicture.OnDisplay(window, picture, 627, 1279).Should().Be((1079, 2299), "the last pixel lands inside the window");
        PhonePicture.OnDisplay(new PhoneBounds(10, 20, 110, 220), new ScreenSize(100, 200), 5, 7).Should().Be((15, 27), "an unscaled picture maps pixel for pixel");
    }

    [Theory]
    [InlineData(1080, 2400, 512, 230, 512)]
    [InlineData(2400, 1080, 256, 256, 115)]
    [InlineData(300, 200, 512, 300, 200)]
    [InlineData(1080, 2400, 5000, 576, 1280)]
    public void A_picture_asked_smaller_keeps_the_shape_and_its_side(int width, int height, int side, int pictureWidth, int pictureHeight) =>
        PhonePicture.Scaled(width, height, side).Should().Be(new ScreenSize(pictureWidth, pictureHeight));

    [Fact]
    public void A_point_of_a_smaller_picture_lands_where_the_larger_one_would()
    {
        var window = new PhoneBounds(0, 100, 1080, 2300);
        var picture = PhonePicture.Scaled(window.Width, window.Height, 512);

        picture.Should().Be(new ScreenSize(251, 512));
        PhonePicture.OnDisplay(window, picture, 125, 256).Should().Be((540, 1202));
        PhonePicture.OnDisplay(window, picture, 250, 511).Should().Be((1077, 2297), "the last pixel lands inside the window");
        PhonePicture.InPicture(window, picture, 540, 1200).Should().Be((125, 256), "a point a tree gives is in the smaller picture's pixels");
        PhonePicture.OnDisplay(window, picture, 251, 0).Should().BeNull("the larger picture's pixels are outside the smaller one");
    }

    [Theory]
    [InlineData(-1, 0)]
    [InlineData(0, -1)]
    [InlineData(628, 0)]
    [InlineData(0, 1280)]
    public void A_point_outside_the_picture_is_nowhere(int x, int y) =>
        PhonePicture.OnDisplay(new PhoneBounds(0, 100, 1080, 2300), new ScreenSize(628, 1280), x, y).Should().BeNull();

    [Fact]
    public void A_touch_lands_only_where_nothing_is_over_the_window()
    {
        List<PhoneWindowBox> windows =
        [
            new("mail", new PhoneBounds(0, 0, 1080, 2400), 1),
            new("keyboard", new PhoneBounds(0, 1500, 1080, 2400), 5),
            new("heads-up", new PhoneBounds(40, 60, 1040, 300), 9),
            new("wallpaper", new PhoneBounds(0, 0, 1080, 2400), 0),
        ];

        PhonePicture.NotTheWindows(windows, "mail", 500, 900).Should().BeNull("only a window beneath it is there");
        PhonePicture.NotTheWindows(windows, "mail", 500, 1800).Should().Be(PhonePicture.CoveredSentence, "the keyboard is over it");
        PhonePicture.NotTheWindows(windows, "mail", 500, 100).Should().Be(PhonePicture.CoveredSentence, "a notification dropped in");
        PhonePicture.NotTheWindows(windows, "mail", 500, 2400).Should().Be(PhonePicture.CoveredSentence, "the point is outside the window");
        PhonePicture.NotTheWindows(windows, "keyboard", 500, 1800).Should().BeNull("nothing is over the top window there");
        PhonePicture.NotTheWindows(windows, "closed", 500, 900).Should().Be(PhonePicture.GoneSentence);
    }

    [Fact]
    public void An_app_recovered_during_launch_takes_taps_only_where_it_is_uncovered()
    {
        List<PhoneWindowBox> windows =
        [
            new("keyboard", new PhoneBounds(0, 1500, 1080, 2400), 5),
            new("notification", new PhoneBounds(0, 0, 1080, 300), 8),
        ];
        var active = new PhoneWindowBox("app", new PhoneBounds(0, 0, 1080, 2400), 1);
        PhonePicture.NotTheWindows(windows, "app", 500, 900).Should().Be(PhonePicture.GoneSentence);
        PhonePicture.IncludeActive(windows, active, window => window.Id);
        PhonePicture.IncludeActive(windows, active with { Layer = 10 }, window => window.Id);

        windows.Should().HaveCount(3);
        PhonePicture.NotTheWindows(windows, "app", 500, 900).Should().BeNull();
        PhonePicture.NotTheWindows(windows, "app", 500, 100).Should().Be(PhonePicture.CoveredSentence);
        PhonePicture.NotTheWindows(windows, "app", 500, 1800).Should().Be(PhonePicture.CoveredSentence);
    }

    [Fact]
    public void A_windows_part_on_the_display_is_what_is_pictured()
    {
        var display = new PhoneBounds(0, 0, 1080, 2400);

        new PhoneBounds(-50, 2000, 1200, 2600).Within(display).Should().Be(new PhoneBounds(0, 2000, 1080, 2400));
        new PhoneBounds(2000, 0, 2100, 100).Within(display).IsEmpty.Should().BeTrue();
    }

    #endregion
}


public sealed class PhoneWindowsTests
{
    #region Tests

    [Theory]
    [InlineData("com.sample.launcher", "com.sample.launcher")]
    [InlineData("android", null)]
    [InlineData(null, null)]
    public void Androids_resolver_is_not_a_home_app(string? package, string? expected) =>
        PhoneWindows.ResolvedHome(package).Should().Be(expected);

    [Theory]
    [InlineData("com.sample.launcher", "com.sample.launcher", true, true)]
    [InlineData("com.sample.launcher", "com.sample.launcher", false, false)]
    [InlineData("com.sample.overlay", "com.sample.launcher", true, false)]
    [InlineData("com.sample.launcher", null, true, false)]
    [InlineData(null, "com.sample.launcher", true, false)]
    public void Home_is_only_the_matching_application_window(
        string? package,
        string? homePackage,
        bool isApplication,
        bool expected) =>
        PhoneWindows.IsHome(package, homePackage, isApplication).Should().Be(expected);

    [Fact]
    public async Task A_home_transition_is_read_until_the_launcher_appears()
    {
        IReadOnlyList<HomeWindow>[] changing =
        [
            [],
            [new("com.android.systemui", false)],
            [new("com.android.systemui", false), new("com.sample.launcher", true)],
        ];
        var reads = 0;

        var windows = await PhoneWindows.WaitFor<HomeWindow>(
            () => changing[Math.Min(reads++, changing.Length - 1)],
            window => PhoneWindows.IsHome(window.Package, "com.sample.launcher", window.IsApplication),
            4,
            TimeSpan.Zero,
            TestContext.Current.CancellationToken);

        reads.Should().Be(3);
        windows.Should().ContainSingle(window => window.Package == "com.sample.launcher");
    }

    [Fact]
    public async Task A_home_transition_stops_after_its_bound_when_the_launcher_never_appears()
    {
        var reads = 0;

        var windows = await PhoneWindows.WaitFor<HomeWindow>(
            () =>
            {
                reads++;
                return [new HomeWindow("com.android.systemui", false)];
            },
            window => PhoneWindows.IsHome(window.Package, "com.sample.launcher", window.IsApplication),
            2,
            TimeSpan.Zero,
            TestContext.Current.CancellationToken);

        reads.Should().Be(3, "the initial read plus two retries is the whole bound");
        windows.Should().ContainSingle().Which.Package.Should().Be("com.android.systemui");
    }

    [Fact]
    public async Task A_home_transition_wait_is_cancellable_only_while_home_is_missing()
    {
        using var stopped = new CancellationTokenSource();
        await stopped.CancelAsync();

        var alreadyHome = await PhoneWindows.WaitFor<HomeWindow>(
            () => [new HomeWindow("com.sample.launcher", true)],
            window => PhoneWindows.IsHome(window.Package, "com.sample.launcher", window.IsApplication),
            2,
            TimeSpan.FromSeconds(1),
            stopped.Token);
        var missing = async () => await PhoneWindows.WaitFor<HomeWindow>(
            () => [],
            window => PhoneWindows.IsHome(window.Package, "com.sample.launcher", window.IsApplication),
            2,
            TimeSpan.FromSeconds(1),
            stopped.Token);

        alreadyHome.Should().ContainSingle();
        await missing.Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion

    #region Nested Types

    private sealed record HomeWindow(string Package, bool IsApplication);

    #endregion
}


public sealed class PhoneTouchTests
{
    #region Tests

    [Theory]
    [InlineData(0, false, true, false)]
    [InlineData(-1, true, true, false)]
    [InlineData(-1, null, true, false)]
    [InlineData(7, true, true, false)]
    [InlineData(7, null, true, false)]
    [InlineData(7, false, false, false)]
    [InlineData(7, false, true, true)]
    public void Only_a_physical_screen_source_counts_as_touch(
        int deviceId, bool? isVirtual, bool fromScreen, bool expected)
    {
        new PhoneTouch(deviceId, isVirtual, fromScreen).IsPhysical.Should().Be(expected);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task An_explicit_stop_wins_even_if_the_android_callback_has_already_arrived(bool completed)
    {
        using var stop = new CancellationTokenSource();
        await stop.CancelAsync();
        var wait = () => PhoneGesture.WaitForCompletion(Task.FromResult(completed), stop.Token);
        await wait.Should().ThrowAsync<OperationCanceledException>();
    }

    #endregion
}


/// <summary>The swipe a scroll at a point is on a phone.</summary>
public sealed class PhoneSwipeTests
{
    #region Private Fields

    /// <summary>A window inside a 1080 by 2400 display, less a tenth at each edge.</summary>
    private static readonly PhoneBounds area = new(108, 240, 972, 2160);

    #endregion

    #region Tests

    [Theory]
    [InlineData(ScreenDirection.Down, 540, 1679, 540, 720)]
    [InlineData(ScreenDirection.Up, 540, 721, 540, 1680)]
    [InlineData(ScreenDirection.Right, 755, 1200, 324, 1200)]
    [InlineData(ScreenDirection.Left, 325, 1200, 756, 1200)]
    public void The_finger_moves_the_other_way_from_the_direction(ScreenDirection direction, int fromX, int fromY, int toX, int toY) =>
        PhoneSwipe.For(area, 540, 1200, direction, 3).Should().Be(((fromX, fromY), (toX, toY)), "three clicks are half the area's side");

    [Fact]
    public void A_swipe_near_an_edge_is_moved_inside_whole()
    {
        var (from, to) = PhoneSwipe.For(area, 120, 300, ScreenDirection.Left, 20);

        from.Should().Be((108, 300));
        to.X.Should().Be(108 + (863 * 9 / 10), "it keeps its length, nine tenths at most, and its way");
        PhoneSwipe.For(area, 540, 2150, ScreenDirection.Up, 1).To.Y.Should().Be(2159, "it never ends past the area");
        PhoneSwipe.For(area, 2000, 5000, ScreenDirection.Down, 1).From.X.Should().Be(971, "a point outside the area is brought into it");
    }

    #endregion
}


/// <summary>Which app a bot means by a name.</summary>
public sealed class PhoneAppsTests
{
    #region Private Fields

    private static readonly List<PhoneApp> apps =
    [
        new("Maps (sample)", "com.sample.maps"),
        new("Mail (sample)", "com.sample.mail"),
        new("Mail Pro (sample)", "com.sample.mailpro"),
        new("Notes (sample)", "com.sample.notes"),
    ];

    #endregion

    #region Tests

    [Theory]
    [InlineData("maps (SAMPLE)", "com.sample.maps")]
    [InlineData("  Mail (sample) ", "com.sample.mail")]
    [InlineData("Not", "com.sample.notes")]
    [InlineData("Pro", "com.sample.mailpro")]
    public void The_whole_name_wins_then_its_start_then_any_part(string name, string package) =>
        PhoneApps.Named(apps, name).Package.Should().Be(package);

    [Fact]
    public void A_launcher_label_selects_its_activity_even_when_the_package_name_is_different()
    {
        PhoneApp[] entries =
        [
            new("Inbox", "com.sample.chat", "com.sample.chat.Inbox"),
            new("Messaging Suite", "com.sample.chat"),
            new("Messages", "com.sample.chat", "com.sample.chat.Threads"),
        ];
        PhoneApps.Named(entries, "Messages").Activity.Should().Be("com.sample.chat.Threads");
        PhoneApps.Named(entries, "Messaging Suite").Package.Should().Be("com.sample.chat");
    }

    [Fact]
    public void Duplicate_icon_labels_can_be_resolved_by_package_without_guessing()
    {
        PhoneApp[] messages =
        [
            new("Messages", "com.sample.messages"),
            new("Messages", "com.other.messages"),
            new("com.other.messages", "com.sample.unrelated"),
        ];
        var ambiguous = () => PhoneApps.Named(messages, "Messages");
        ambiguous.Should().Throw<ConnectorRefusedException>()
            .WithMessage("*com.sample.messages*com.other.messages*");
        PhoneApps.Named(messages, "com.other.messages").Package.Should().Be("com.other.messages");
        var missing = () => PhoneApps.Named(messages, "com.unknown.messages");
        missing.Should().Throw<ConnectorRefusedException>();
    }

    [Fact]
    public void Two_apps_that_fit_as_well_are_never_picked_between()
    {
        var several = () => PhoneApps.Named(apps, "Ma");
        var none = () => PhoneApps.Named(apps, "Camera");
        var empty = () => PhoneApps.Named(apps, " ");

        several.Should().Throw<ConnectorRefusedException>().WithMessage("Several apps fit Ma: Maps (sample), Mail (sample), Mail Pro (sample). Give one of those names whole.");
        none.Should().Throw<ConnectorRefusedException>().WithMessage("No app on this phone is called Camera.*");
        empty.Should().Throw<ConnectorRefusedException>();
    }

    #endregion
}
