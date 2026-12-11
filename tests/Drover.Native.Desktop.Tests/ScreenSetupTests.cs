namespace Drover.Native.Desktop.Tests;

/// <summary>
/// The screen's setup: what the check lines come to, which settings page a fix opens on which system, the self-test,
/// that the system is asked for a permission only when the person turns the switch on, and starting the app again.
/// Nothing here touches a real screen or opens a real window.
/// </summary>
public sealed class ScreenSetupTests : IDisposable
{
    #region Private Fields

    private readonly DirectoryInfo folder = Directory.CreateTempSubdirectory("drover-screen-setup-");

    private readonly SampleScreenSource source = new();

    private readonly Storage storage = new();

    private readonly Guid person = Guid.Parse("00000000-0000-7000-8000-0000000000a1");

    #endregion

    #region Public Methods

    [Theory]
    [InlineData(ScreenFinding.Passed, ScreenReadiness.Ready)]
    [InlineData(ScreenFinding.NotCheckedYet, ScreenReadiness.Ready)]
    [InlineData(ScreenFinding.NoDesktopSession, ScreenReadiness.NoDesktopSession)]
    [InlineData(ScreenFinding.ProtectedFolder, ScreenReadiness.ProtectedFolder)]
    [InlineData(ScreenFinding.UnsignedBuild, ScreenReadiness.UnsignedBuild)]
    [InlineData(ScreenFinding.NoSession, ScreenReadiness.DesktopNotSupported)]
    [InlineData(ScreenFinding.DesktopNotSupported, ScreenReadiness.DesktopNotSupported)]
    [InlineData(ScreenFinding.AccessibilityMissing, ScreenReadiness.MissingPermission)]
    [InlineData(ScreenFinding.ScreenRecordingMissing, ScreenReadiness.MissingPermission)]
    [InlineData(ScreenFinding.AccessibilityNotRunning, ScreenReadiness.MissingPermission)]
    [InlineData(ScreenFinding.AccessibilityNotInstalled, ScreenReadiness.MissingPermission)]
    [InlineData(ScreenFinding.PortalNotRunning, ScreenReadiness.MissingPermission)]
    [InlineData(ScreenFinding.ScreenRecordingNeedsRestart, ScreenReadiness.RestartNeeded)]
    public void What_the_lines_found_decides_whether_the_screen_can_start(ScreenFinding finding, ScreenReadiness expected) =>
        new ScreenReport([new(ScreenCheckKind.WindowsSession, ScreenFinding.Passed), new(ScreenCheckKind.MacAccessibility, finding)])
            .Readiness.Should().Be(expected);

    [Fact]
    public void A_line_that_can_never_pass_outweighs_one_the_person_can_put_right()
    {
        new ScreenReport([new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing), new(ScreenCheckKind.MacBuild, ScreenFinding.UnsignedBuild)])
            .Readiness.Should().Be(ScreenReadiness.UnsignedBuild, "the switch cannot be turned, whatever else is missing");
        new ScreenReport([new(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingNeedsRestart), new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing)])
            .Readiness.Should().Be(ScreenReadiness.MissingPermission);
        ScreenReport.NotInThisBuild.Readiness.Should().Be(ScreenReadiness.NotInThisBuild);
    }

    [Theory]
    [InlineData("macos", "14.0", ScreenFix.AccessibilitySettings, "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")]
    [InlineData("macos", "15.3", ScreenFix.ScreenRecordingSettings, "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")]
    [InlineData("macos", "26.0", ScreenFix.AccessibilitySettings, "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")]
    [InlineData("macos", "13.6", ScreenFix.AccessibilitySettings, null)]
    [InlineData("macos", "14.0", ScreenFix.TryAgain, null)]
    [InlineData("macos", "14.0", ScreenFix.Restart, null)]
    [InlineData("windows", "10.0.19045", ScreenFix.AccessibilitySettings, null)]
    [InlineData("windows", "10.0.26100", ScreenFix.ScreenRecordingSettings, null)]
    [InlineData("linux", "6.8", ScreenFix.AccessibilitySettings, null)]
    public void A_fix_opens_the_settings_page_of_this_system_and_version_or_none(string system, string version, ScreenFix fix, string? page) =>
        (ScreenFixLinks.For(system, Version.Parse(version), fix)?.OriginalString).Should().Be(page);

    [Fact]
    public void A_fix_with_no_page_is_null()
    {
        ScreenFixLinks.For("windows", new(10, 0, 26100), ScreenFix.AccessibilitySettings).Should().BeNull();
        ScreenFixLinks.For("macos", new(13, 6), ScreenFix.ScreenRecordingSettings).Should().BeNull("an older macOS has another settings app");
    }

    [Fact]
    public async Task The_self_test_clicks_the_button_the_tree_names()
    {
        var window = new TestWindow();
        var screen = new TestScreen(window) { Tree = "[3] AXWindow \"DroverHand screen test\"\n  [14] AXButton \"Press to finish the test\"" };

        (await Run(screen, window)).Should().BeTrue();

        screen.Clicked.Should().ContainSingle().Which.Should().Be((TestScreen.Id, new ScreenTarget("14", null, null), false));
        window.Closed.Should().BeTrue("the test window is closed when the test ends");
    }

    [Fact]
    public async Task Where_the_tree_lists_no_button_the_middle_of_the_window_is_clicked_and_the_window_may_come_forward()
    {
        var window = new TestWindow();
        var screen = new TestScreen(window) { Tree = null, BackgroundOnly = true };

        (await Run(screen, window)).Should().BeTrue();

        screen.Clicked.Should().Equal(
            (TestScreen.Id, new ScreenTarget(null, 160, 120), false),
            (TestScreen.Id, new ScreenTarget(null, 160, 120), true));
    }

    [Fact]
    public async Task A_click_that_never_reaches_the_button_fails_the_test_within_its_limit()
    {
        var window = new TestWindow();
        var screen = new TestScreen(window) { Reaches = false };

        (await Run(screen, window, TimeSpan.FromMilliseconds(300))).Should().BeFalse();
        window.Closed.Should().BeTrue();
    }

    [Fact]
    public async Task A_window_the_screen_never_lists_fails_the_test()
    {
        var window = new TestWindow();
        var screen = new TestScreen(window) { Lists = false };

        (await Run(screen, window, TimeSpan.FromMilliseconds(300))).Should().BeFalse();
        screen.Clicked.Should().BeEmpty();
    }

    [Fact]
    public void The_button_is_found_by_its_words_and_no_other_line()
    {
        ScreenTest.Element("[1] window\n[22] button Sample other\n[7] button Press to finish the test", "Press to finish the test").Should().Be("7");
        ScreenTest.Element("[1] window\n[2] button Sample other", "Press to finish the test").Should().BeNull();
        ScreenTest.Element("button Press to finish the test", "Press to finish the test").Should().BeNull("a line with no element number names nothing to click");
        ScreenTest.Element(null, "Press to finish the test").Should().BeNull();
    }

    [Fact]
    public async Task The_system_is_asked_for_a_permission_only_when_the_person_turns_the_switch_on()
    {
        source.Readiness = ScreenReadiness.MissingPermission;
        using var screen = Screen();

        await screen.Open(person);
        await screen.Check();
        await screen.Check();
        source.Requests.Should().Be(0, "opening the card and looking at it asks the person for nothing");

        await screen.SetAllowed(true);
        source.Requests.Should().Be(1);
        screen.State.Checks.Should().Equal(
            new ScreenCheck(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing),
            new ScreenCheck(ScreenCheckKind.Driver, ScreenFinding.NotCheckedYet));

        await screen.Check();
        await screen.SetAllowed(false);
        source.Requests.Should().Be(1, "checking again and turning it off ask nothing");
        source.Started.Should().BeEmpty();
    }

    [Fact]
    public async Task The_lines_are_the_systems_and_then_the_drivers_and_the_driver_passes_once_it_answers()
    {
        using var screen = Screen();
        await screen.Open(person);

        screen.State.Checks.Should().Equal(
            new ScreenCheck(ScreenCheckKind.WindowsSession, ScreenFinding.Passed),
            new ScreenCheck(ScreenCheckKind.DriverFolder, ScreenFinding.Passed),
            new ScreenCheck(ScreenCheckKind.Driver, ScreenFinding.NotCheckedYet));
        screen.State.System.Should().Be(LocalProcess.Platform);

        await screen.SetAllowed(true);

        screen.State.Checks.Should().HaveCount(3).And.OnlyContain(check => check.Passed);
        screen.State.Readiness.Should().Be(ScreenReadiness.Ready);
    }

    [Fact]
    public async Task Try_again_starts_a_driver_that_failed_once_more_and_a_settings_fix_goes_to_the_system()
    {
        source.FailsToStart = true;
        using var screen = Screen();
        await screen.Open(person);
        await screen.SetAllowed(true);

        screen.State.Checks.Should().Contain(new ScreenCheck(ScreenCheckKind.Driver, ScreenFinding.DriverFailed));
        screen.State.Problem.Should().Be(DesktopScreen.StartFailedSentence);
        await screen.Check();
        source.Started.Should().BeEmpty("a failed start is not tried again until the person asks");

        source.FailsToStart = false;
        await screen.Fix(ScreenFix.TryAgain);

        screen.State.Problem.Should().BeNull();
        screen.State.Checks.Should().Contain(new ScreenCheck(ScreenCheckKind.Driver, ScreenFinding.Passed));
        source.Started.Should().ContainSingle();

        await screen.Fix(ScreenFix.AccessibilitySettings);
        await screen.Fix(ScreenFix.None);
        source.Fixes.Should().Equal(ScreenFix.AccessibilitySettings);
    }

    [Fact]
    public async Task Restart_is_handed_to_the_app_and_never_to_the_system()
    {
        var restarts = 0;
        using var screen = Screen(restart: () =>
        {
            restarts++;
            return Task.CompletedTask;
        });
        await screen.Open(person);

        await screen.Fix(ScreenFix.Restart);

        restarts.Should().Be(1);
        source.Fixes.Should().BeEmpty();
    }

    [Fact]
    public async Task The_self_test_runs_on_the_started_screen_and_says_how_it_went()
    {
        var window = new TestWindow();
        var tested = new TestScreen(window);
        source.Next = tested;
        List<ScreenSelfTest> seen = [];
        using var screen = Screen(() => Task.FromResult<IScreenTestWindow>(window));
        await screen.Open(person);

        await screen.Test();
        screen.State.SelfTest.Should().Be(ScreenSelfTest.NotRun, "a screen that is off is not tested");

        await screen.SetAllowed(true);
        screen.Changed += () => seen.Add(screen.State.SelfTest);
        await screen.Test();

        seen.Should().Equal(ScreenSelfTest.Running, ScreenSelfTest.Passed);
        tested.Clicked.Should().ContainSingle();

        await screen.SetAllowed(false);
        screen.State.SelfTest.Should().Be(ScreenSelfTest.NotRun, "a result belongs to the screen it was run on");
    }

    [Fact]
    public async Task A_self_test_with_no_window_to_open_fails_and_says_so()
    {
        using var screen = Screen();
        await screen.Open(person);
        await screen.SetAllowed(true);

        await screen.Test();

        screen.State.SelfTest.Should().Be(ScreenSelfTest.Failed);
    }

    [Theory]
    [InlineData("macos", "/Applications/DroverHand.app/Contents/MacOS/Drover.Native", "/usr/bin/open", "-n|/Applications/DroverHand.app")]
    [InlineData("macos", "/Users/sample/build/Drover.Native", "/Users/sample/build/Drover.Native", "--sample")]
    [InlineData("windows", @"C:\Users\sample\AppData\Local\DroverHand\Drover.Native.exe", @"C:\Users\sample\AppData\Local\DroverHand\Drover.Native.exe", "--sample")]
    [InlineData("linux", "/opt/droverhand/Drover.Native", "/opt/droverhand/Drover.Native", "--sample")]
    public void The_app_is_started_again_as_this_system_starts_it(string system, string program, string expected, string arguments)
    {
        var command = AppRestart.Command(system, program, ["--sample"]);

        command.Should().NotBeNull();
        command!.Value.Program.Should().Be(expected);
        string.Join('|', command.Value.Arguments).Should().Be(arguments);
        AppRestart.Command(system, null, []).Should().BeNull("a program that does not know its own path cannot start itself");
    }

    [Fact]
    public void Starting_again_leaves_a_note_that_is_read_once_so_the_app_opens_on_the_checks()
    {
        var marker = Path.Combine(folder.FullName, "kept", "return-to-checks");
        List<string> started = [];
        var closed = 0;

        AppRestart.TakeMarker(marker, NullLogger.Instance).Should().BeFalse("the app was not started again");
        AppRestart.Restart(marker, (program, _) => started.Add(program), () => closed++, NullLogger.Instance).Should().BeTrue();

        started.Should().ContainSingle();
        closed.Should().Be(1);
        AppRestart.TakeMarker(marker, NullLogger.Instance).Should().BeTrue();
        AppRestart.TakeMarker(marker, NullLogger.Instance).Should().BeFalse("the note is read once");
    }

    [Fact]
    public void An_app_that_could_not_be_started_again_stays_open_and_leaves_no_note()
    {
        var marker = Path.Combine(folder.FullName, "kept", "return-to-checks");
        var closed = 0;

        AppRestart.Restart(marker, (_, _) => throw new ConnectorRefusedException("A sample refusal."), () => closed++, NullLogger.Instance)
            .Should().BeFalse();

        closed.Should().Be(0);
        File.Exists(marker).Should().BeFalse();
    }

    public void Dispose() => folder.Delete(recursive: true);

    #endregion

    #region Private Methods

    private DesktopScreen Screen(Func<Task<IScreenTestWindow>>? open = null, Func<Task>? restart = null) =>
        new(source, storage, Path.Combine(folder.FullName, "kept", "allowed-apps.json"), NullLogger<DesktopScreen>.Instance, open, restart);

    private static Task<bool> Run(TestScreen screen, TestWindow window, TimeSpan? within = null) =>
        ScreenTest.Run(
            screen,
            () => Task.FromResult<IScreenTestWindow>(window),
            TimeProvider.System,
            NullLogger.Instance,
            TestContext.Current.CancellationToken,
            within);

    #endregion

    #region Nested Types

    private sealed class Storage : ISecureStorage
    {
        #region Private Fields

        private readonly ConcurrentDictionary<string, string> values = new();

        #endregion

        #region Interface Implementations

#pragma warning disable DRV0001 // The storage API's own names.
        public Task<string?> GetAsync(string key) => Task.FromResult(values.GetValueOrDefault(key));

        public Task SetAsync(string key, string value)
        {
            values[key] = value;
            return Task.CompletedTask;
        }
#pragma warning restore DRV0001

        public bool Remove(string key) => values.TryRemove(key, out _);

        #endregion
    }

    /// <summary>The test window as the app would open it, with no window behind it.</summary>
    private sealed class TestWindow : IScreenTestWindow
    {
        #region Private Fields

        private readonly TaskCompletionSource clicked = new(TaskCreationOptions.RunContinuationsAsynchronously);

        #endregion

        #region Properties

        public bool Closed { get; private set; }

        #endregion

        #region Public Methods

        public void Press() => clicked.TrySetResult();

        #endregion

        #region Interface Implementations

        public string Title => "DroverHand screen test";

        public string ButtonWords => "Press to finish the test";

        public Task Clicked => clicked.Task;

        public ValueTask DisposeAsync()
        {
            Closed = true;
            return ValueTask.CompletedTask;
        }

        #endregion
    }

    /// <summary>A screen with other windows and the test window, whose click presses the window's button.</summary>
    private sealed class TestScreen(TestWindow test) : IScreen
    {
        #region Constants

        public const string Id = "w-screen-test";

        #endregion

        #region Properties

        public string? Tree { get; init; } = "[5] button Press to finish the test";

        /// <summary>Answers a background click as one that needs the window in front.</summary>
        public bool BackgroundOnly { get; init; }

        public bool Reaches { get; init; } = true;

        public bool Lists { get; init; } = true;

        public List<(string Window, ScreenTarget Target, bool Foreground)> Clicked { get; } = [];

        #endregion

        #region Interface Implementations

        public Task<ScreenSize> Size(CancellationToken cancellationToken) => Task.FromResult(new ScreenSize(1920, 1080));

        public Task<bool> Locked(CancellationToken cancellationToken) => Task.FromResult(false);

        public Task<IReadOnlyList<ScreenWindow>> Windows(CancellationToken cancellationToken)
        {
            List<ScreenWindow> open = [new(SampleScreen.Window, SampleScreen.App, "Sample inbox", SampleScreen.AppId)];

            if (Lists)
            {
                open.Add(new(Id, "DroverHand", test.Title, "sample.droverhand"));
            }

            return Task.FromResult<IReadOnlyList<ScreenWindow>>(open);
        }

        public Task<string?> Focused(CancellationToken cancellationToken) => Task.FromResult<string?>(null);

        public Task<ScreenCapture> Capture(string? window, CancellationToken cancellationToken) =>
            Task.FromResult(new ScreenCapture([], 320, 240, Tree));

        public Task<ScreenField> Field(string window, string? element, CancellationToken cancellationToken) => Task.FromResult(ScreenField.Open);

        public Task<ScreenAct> Click(string window, ScreenTarget target, ScreenButton button, bool twice, bool foreground, CancellationToken cancellationToken)
        {
            Clicked.Add((window, target, foreground));

            if (BackgroundOnly && !foreground)
            {
                return Task.FromResult(ScreenAct.NotInBackground);
            }

            if (Reaches)
            {
                test.Press();
            }

            return Task.FromResult(ScreenAct.Done);
        }

        public Task<ScreenAct> Type(string window, string? element, string text, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenAct> Key(string window, IReadOnlyList<string> keys, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenAct> Scroll(string window, ScreenTarget target, ScreenDirection direction, int clicks, bool foreground, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task<ScreenWindow> Opener(string? app, Uri? link, CancellationToken cancellationToken) =>
            throw new ConnectorRefusedException("This sample screen opens nothing.");

        public Task<ScreenAct> Open(ScreenWindow app, Uri? link, CancellationToken cancellationToken) =>
            Task.FromResult(ScreenAct.Done);

        public Task Release(CancellationToken cancellationToken) => Task.CompletedTask;

        #endregion
    }

    #endregion
}
