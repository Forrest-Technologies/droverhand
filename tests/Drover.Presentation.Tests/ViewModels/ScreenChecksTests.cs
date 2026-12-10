namespace Drover.Presentation.Tests.ViewModels;

/// <summary>
/// The check panel's two faces come from one list: the lines a person reads and the JSON "Copy details" puts on the
/// clipboard say the same thing, and the JSON carries nothing the lines do not.
/// </summary>
public sealed class ScreenChecksTests
{
    #region Public Methods

    [Fact]
    public void Json_matches_the_panel()
    {
        const string Refused = "The screen driver could not be downloaded. Check this computer's connection.";
        var screen = new ThisScreenState(
            ScreenReadiness.MissingPermission,
            true,
            false,
            [new("com.sample.mail", "Sample mail")],
            Problem: Refused,
            Checks:
            [
                new(ScreenCheckKind.MacBuild, ScreenFinding.Passed),
                new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing),
                new(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingNeedsRestart),
                new(ScreenCheckKind.LinuxSession, ScreenFinding.DesktopNotSupported, "Wayland on a sample desktop"),
                new(ScreenCheckKind.Driver, ScreenFinding.DriverFailed),
            ],
            System: "macos",
            SelfTest: ScreenSelfTest.Failed);

        var rows = ScreenCheckPanel.Rows(screen);
        using var json = JsonDocument.Parse(ScreenCheckPanel.Json(screen));
        var root = json.RootElement;

        root.EnumerateObject().Select(property => property.Name).Should().Equal("status", "system", "allowed", "checks", "selfTest");
        root.GetProperty("status").GetString().Should().Be("driver_unreachable");
        root.GetProperty("system").GetString().Should().Be("macos");
        root.GetProperty("allowed").GetBoolean().Should().BeTrue();
        root.GetProperty("selfTest").GetString().Should().Be("failed");

        var checks = root.GetProperty("checks").EnumerateArray().ToList();
        checks.Should().HaveCount(rows.Count, "one entry for each line of the panel, in its order");

        foreach (var (check, row) in checks.Zip(rows))
        {
            check.EnumerateObject().Select(property => property.Name).Should().Equal("check", "result", "passed", "says");
            check.GetProperty("says").GetString().Should().Be(row.Sentence, "the details quote the sentence the person saw");
            check.GetProperty("passed").GetBoolean().Should().Be(row.Passed);
        }

        checks.Select(check => check.GetProperty("check").GetString()).Should().Equal(
            "mac_build", "mac_accessibility", "mac_screen_recording", "linux_session", "driver");
        checks.Select(check => check.GetProperty("result").GetString()).Should().Equal(
            "passed", "accessibility_missing", "screen_recording_needs_restart", "desktop_not_supported", "driver_failed");
        ScreenCheckPanel.Json(screen).Should().NotContain("Sample mail", "the apps a person allowed are no part of a check");
    }

    [Theory]
    [InlineData(ScreenFinding.Passed, "ok", "Every check passes")]
    [InlineData(ScreenFinding.Checking, "degraded", "Checking")]
    [InlineData(ScreenFinding.NotCheckedYet, "degraded", "Not checked yet")]
    [InlineData(ScreenFinding.DriverFailed, "driver_unreachable", "1 check has not passed")]
    public void The_status_and_the_closed_panels_line_follow_the_lines(ScreenFinding driver, string status, string summary)
    {
        var screen = new ThisScreenState(
            ScreenReadiness.Ready,
            true,
            false,
            [],
            Checks: [new(ScreenCheckKind.WindowsSession, ScreenFinding.Passed), new(ScreenCheckKind.Driver, driver)]);
        var rows = ScreenCheckPanel.Rows(screen);

        ScreenCheckPanel.Status(rows).Should().Be(status);
        ScreenCheckPanel.Summary(rows).Should().Be(summary);
        using var json = JsonDocument.Parse(ScreenCheckPanel.Json(screen));
        json.RootElement.GetProperty("status").GetString().Should().Be(status);
        json.RootElement.GetProperty("system").GetString().Should().Be("unknown", "a head that named no system");
    }

    [Fact]
    public void Several_open_lines_are_counted_and_no_line_is_not_ok()
    {
        var screen = new ThisScreenState(
            ScreenReadiness.MissingPermission,
            true,
            false,
            [],
            Checks:
            [
                new(ScreenCheckKind.MacAccessibility, ScreenFinding.AccessibilityMissing),
                new(ScreenCheckKind.MacScreenRecording, ScreenFinding.ScreenRecordingMissing),
                new(ScreenCheckKind.Driver, ScreenFinding.NotCheckedYet),
            ]);

        ScreenCheckPanel.Summary(ScreenCheckPanel.Rows(screen)).Should().Be("2 checks have not passed", "a line that waits for the others has not failed");
        ScreenCheckPanel.Status(ScreenCheckPanel.Rows(ThisScreenState.None)).Should().Be("degraded", "a panel with no line checked nothing");
    }

    #endregion
}
