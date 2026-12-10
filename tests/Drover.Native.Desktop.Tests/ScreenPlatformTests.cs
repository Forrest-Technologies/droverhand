namespace Drover.Native.Desktop.Tests;

/// <summary>
/// What a Linux session is found to be from its environment, the check lines that come of it, and Esc as the stop key
/// on an X11 display. The session's message bus is stood in for by functions; the stop key's test runs only where an
/// X11 display and the X test library are at hand, and is skipped elsewhere.
/// </summary>
public sealed class ScreenPlatformTests : IDisposable
{
    #region Private Fields

    private readonly FakeDriver fake = new();

    #endregion

    #region Public Methods

    [Theory]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=ubuntu:GNOME;DISPLAY=:0", "x11", "gnome", "X11 on GNOME")]
    [InlineData("XDG_SESSION_TYPE=wayland;XDG_CURRENT_DESKTOP=GNOME;WAYLAND_DISPLAY=wayland-0", "wayland", "gnome", "Wayland on GNOME")]
    [InlineData("XDG_SESSION_TYPE=wayland;XDG_CURRENT_DESKTOP=KDE", "wayland", "kde", "Wayland on KDE Plasma")]
    [InlineData("XDG_SESSION_TYPE=x11;DESKTOP_SESSION=plasmax11", "x11", "kde", "X11 on KDE Plasma")]
    [InlineData("XDG_SESSION_TYPE=X11;XDG_CURRENT_DESKTOP=XFCE", "x11", "xfce", "X11 on Xfce")]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=X-Cinnamon", "x11", "cinnamon", "X11 on Cinnamon")]
    [InlineData("XDG_SESSION_TYPE=wayland;XDG_CURRENT_DESKTOP=sway;SWAYSOCK=/run/user/1000/sway-ipc.sock", "wayland", "sway", "Wayland on Sway")]
    [InlineData("WAYLAND_DISPLAY=wayland-1;HYPRLAND_INSTANCE_SIGNATURE=sample", "wayland", "hyprland", "Wayland on Hyprland")]
    [InlineData("XDG_SESSION_TYPE=wayland;NIRI_SOCKET=/run/user/1000/niri.sock;XDG_CURRENT_DESKTOP=niri", "wayland", "niri", "Wayland on niri")]
    [InlineData("XDG_SESSION_TYPE=wayland;XDG_CURRENT_DESKTOP=wlroots:labwc", "wayland", "labwc", "Wayland on labwc")]
    [InlineData("DISPLAY=:99", "x11", "", "X11")]
    [InlineData("XDG_SESSION_TYPE=tty;DISPLAY=:1;XDG_SESSION_DESKTOP=sample-desktop", "x11", "sample-desktop", "X11 on sample-desktop")]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=Sample Desktop <b>!", "x11", "sampledesktopb", "X11 on sampledesktopb")]
    [InlineData("XDG_SESSION_TYPE=tty", "", "", "")]
    [InlineData("", "", "", "")]
    public void Session_type_and_desktop_are_detected(string environment, string session, string desktop, string named)
    {
        var found = LinuxDesktop.Detect(Variables(environment));

        found.Session.Should().Be(session);
        found.Desktop.Should().Be(desktop);
        found.Named.Should().Be(named);
    }

    [Fact]
    public void A_desktops_name_from_the_environment_is_kept_short()
    {
        var found = LinuxDesktop.Detect(Variables($"DISPLAY=:0;XDG_CURRENT_DESKTOP={new string('s', 200)}"));

        found.Desktop.Should().HaveLength(24);
    }

    [Theory]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=GNOME", "Running", ScreenReadiness.Ready, "Passed,Passed")]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=GNOME", "NotRunning", ScreenReadiness.MissingPermission, "Passed,AccessibilityNotRunning")]
    [InlineData("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=GNOME", "NotInstalled", ScreenReadiness.MissingPermission, "Passed,AccessibilityNotInstalled")]
    [InlineData("XDG_SESSION_TYPE=tty", "Running", ScreenReadiness.DesktopNotSupported, "NoSession")]
    public void An_X11_session_is_offered_and_says_what_its_accessibility_service_does(
        string environment,
        string accessibility,
        ScreenReadiness readiness,
        string findings)
    {
        var report = ScreenPlatform.Report(Linux(environment) with { Accessibility = Enum.Parse<LinuxAccessibility>(accessibility) });

        report.Readiness.Should().Be(readiness);
        string.Join(',', report.Checks.Select(check => check.Finding)).Should().Be(findings);
        report.Checks[0].Kind.Should().Be(ScreenCheckKind.LinuxSession);
    }

    [Fact]
    public void The_session_line_names_the_session_it_found()
    {
        ScreenPlatform.Report(Linux("XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=XFCE")).Checks[0]
            .Should().Be(new ScreenCheck(ScreenCheckKind.LinuxSession, ScreenFinding.Passed, "X11 on Xfce"));
        ScreenPlatform.Report(Linux(string.Empty)).Checks.Should().Equal(new ScreenCheck(ScreenCheckKind.LinuxSession, ScreenFinding.NoSession));
    }

    [Fact]
    public async Task The_session_is_asked_about_accessibility_only_where_the_driver_can_use_it_and_the_fix_turns_it_on()
    {
        var asked = 0;
        var turnedOn = 0;
        var running = LinuxAccessibility.NotRunning;
        var probes = new ScreenProbes(
            _ =>
            {
                asked++;
                return Task.FromResult(running);
            },
            _ =>
            {
                turnedOn++;
                running = LinuxAccessibility.Running;
                return Task.CompletedTask;
            });
        var environment = "XDG_SESSION_TYPE=x11;XDG_CURRENT_DESKTOP=GNOME";
        using var source = fake.Source(facts: () => Linux(environment), probes: probes);

        var before = await source.Check(TestContext.Current.CancellationToken);
        before.Checks.Should().Contain(new ScreenCheck(ScreenCheckKind.LinuxAccessibility, ScreenFinding.AccessibilityNotRunning));
        asked.Should().Be(1);

        await source.Fix(ScreenFix.TurnOnAccessibility, TestContext.Current.CancellationToken);
        var after = await source.Check(TestContext.Current.CancellationToken);

        turnedOn.Should().Be(1);
        after.Readiness.Should().Be(ScreenReadiness.Ready, "AT-SPI that was not running is turned on by the line's own button");

        environment = "XDG_SESSION_TYPE=tty";
        await source.Check(TestContext.Current.CancellationToken);
        asked.Should().Be(2, "a session with no screen is not asked about its accessibility service");
        fake.Fetched.Should().BeEmpty("a check fetches and starts nothing");
    }

    [Fact]
    public async Task A_session_bus_with_no_accessibility_service_says_so_and_turning_it_on_ends_quietly()
    {
        Assert.SkipUnless(
            OperatingSystem.IsLinux() && !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("DBUS_SESSION_BUS_ADDRESS")),
            "This test needs a session bus.");
        var before = await LinuxSessionBus.Accessibility(NullLogger.Instance, TestContext.Current.CancellationToken);
        Assert.SkipUnless(before is LinuxAccessibility.NotInstalled, "This test needs a session bus with no accessibility service.");

        await LinuxSessionBus.TurnOnAccessibility(NullLogger.Instance, TestContext.Current.CancellationToken);

        (await LinuxSessionBus.Accessibility(NullLogger.Instance, TestContext.Current.CancellationToken))
            .Should().Be(LinuxAccessibility.NotInstalled, "a service the bus cannot start stays missing, and the line keeps saying so");
    }

    [Fact]
    public void Esc_on_an_X11_display_stops_the_bot_only_while_one_holds_the_screen()
    {
        var display = Environment.GetEnvironmentVariable("DISPLAY");
        Assert.SkipUnless(OperatingSystem.IsLinux() && !string.IsNullOrEmpty(display), "This test needs an X11 display.");
        Assert.SkipUnless(NativeLibrary.TryLoad("libXtst.so.6", out _) && NativeLibrary.TryLoad("libX11.so.6", out _), "This test needs the X11 and X test libraries.");

        var presses = 0;
        using var key = new X11StopKey(NullLogger.Instance, display) { Pressed = () => Interlocked.Increment(ref presses) };
        key.Works.Should().BeTrue("the display lets Esc be grabbed");

        PressEscape(display!);
        Thread.Sleep(X11StopKey.LookEvery * 10);
        Volatile.Read(ref presses).Should().Be(0, "the key is the person's own until a bot holds the screen");

        key.Hold(true);
        Thread.Sleep(X11StopKey.LookEvery * 10);
        PressEscape(display!);
        SpinWait.SpinUntil(() => Volatile.Read(ref presses) > 0, TimeSpan.FromSeconds(5)).Should().BeTrue("Esc stops the bot while it holds the screen");

        using (var second = new X11StopKey(NullLogger.Instance, display))
        {
            second.Works.Should().BeFalse("a key another program holds is not promised, and asking for it ends nothing");
        }

        key.Hold(false);
        Thread.Sleep(X11StopKey.LookEvery * 10);
        var before = Volatile.Read(ref presses);
        PressEscape(display!);
        Thread.Sleep(X11StopKey.LookEvery * 10);
        Volatile.Read(ref presses).Should().Be(before, "the key is let go when the bot lets go of the screen");
    }

    [Fact]
    public void With_no_display_the_stop_key_does_not_work_and_nothing_is_promised()
    {
        Assert.SkipUnless(OperatingSystem.IsLinux() && NativeLibrary.TryLoad("libX11.so.6", out _), "This test needs the X11 library.");

        using var key = new X11StopKey(NullLogger.Instance, ":4094");

        key.Works.Should().BeFalse();
        key.Hold(true);
        key.Hold(false);
    }

    public void Dispose() => fake.Dispose();

    #endregion

    #region Private Methods

    private static Func<string, string?> Variables(string environment)
    {
        var values = environment.Split(';', StringSplitOptions.RemoveEmptyEntries)
            .Select(pair => pair.Split('=', 2))
            .ToDictionary(pair => pair[0], pair => pair[1], StringComparer.Ordinal);
        return values.GetValueOrDefault;
    }

    private static ScreenFacts Linux(string environment) =>
        new("linux", 1, "/home/sample/.local/share/Drover/Screen/driver/0.73.1", true) { Linux = LinuxDesktop.Detect(Variables(environment)) };

    // One press and release of Esc, as the X test extension sends it: through the server, as a keyboard would.
    private static void PressEscape(string display)
    {
        var connection = XOpenDisplay(display);
        connection.Should().NotBe(IntPtr.Zero);
        var keycode = XKeysymToKeycode(connection, 0xff1b);
        XTestFakeKeyEvent(connection, keycode, 1, 0);
        XTestFakeKeyEvent(connection, keycode, 0, 0);
        XFlush(connection);
        XCloseDisplay(connection);
    }

    #endregion

    #region X11

    [DllImport("libX11.so.6", CharSet = CharSet.Ansi, BestFitMapping = false, ThrowOnUnmappableChar = true)]
    private static extern IntPtr XOpenDisplay(string? name);

    [DllImport("libX11.so.6")]
    private static extern void XCloseDisplay(IntPtr display);

    [DllImport("libX11.so.6")]
    private static extern void XFlush(IntPtr display);

    [DllImport("libX11.so.6")]
    private static extern byte XKeysymToKeycode(IntPtr display, ulong keysym);

    [DllImport("libXtst.so.6")]
    private static extern void XTestFakeKeyEvent(IntPtr display, uint keycode, int press, ulong delay);

    #endregion
}
