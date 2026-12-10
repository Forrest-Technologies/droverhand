namespace Drover.Presentation.Tests.Rules;

/// <summary>
/// A device that drops mid-run is waited for and the one adb command is run again, as #1293 asks; a command that
/// fails on a device that is still there is the check's own failure and is reported as it was.
/// </summary>
public sealed class AndroidDeviceDropTests
{
    #region Public Methods

    [Fact]
    public async Task Lost_device_is_waited_for_and_the_check_retried_once()
    {
        var waits = 0;
        var runs = 0;
        var retry = new AdbRetry(serial =>
        {
            waits++;
            serial.Should().Be("emulator-5554", "the wait goes to the device the command named");
            return Task.FromResult(true);
        });

        var output = await retry.Run("emulator-5554", () =>
        {
            runs++;
            return runs is 1
                ? Task.FromException<string>(DeviceLost())
                : Task.FromResult("Starting: Intent { act=android.intent.action.MAIN }");
        });

        output.Should().Be("Starting: Intent { act=android.intent.action.MAIN }");
        waits.Should().Be(1);
        runs.Should().Be(2);
    }

    [Fact]
    public async Task Device_that_never_returns_fails_with_an_emulator_dropped_message()
    {
        var waits = 0;
        var runs = 0;
        var retry = new AdbRetry(_ =>
        {
            waits++;
            return Task.FromResult(false);
        });

        var checking = async () => await retry.Run("emulator-5554", () =>
        {
            runs++;
            return Task.FromException<string>(DeviceLost());
        });

        var failure = await checking.Should().ThrowAsync<InvalidOperationException>(
            "a lost emulator is infrastructure, so the run says so instead of reporting a broken check");

        failure.Which.Message.Should().Contain("emulator dropped");
        failure.Which.Message.Should().Contain("emulator-5554");
        waits.Should().Be(1);
        runs.Should().Be(1, "a device that never came back is not asked a second time");
    }

    [Fact]
    public async Task Check_failure_with_a_present_device_is_not_retried()
    {
        var waits = 0;
        var runs = 0;
        var retry = new AdbRetry(_ =>
        {
            waits++;
            return Task.FromResult(true);
        });

        var checking = async () => await retry.Run("emulator-5554", () =>
        {
            runs++;
            return Task.FromException<string>(new AdbCommandFailedException(
                "adb -s emulator-5554 shell am failed: Error: Activity not started, unable to resolve Intent",
                deviceLost: false));
        });

        var failure = await checking.Should().ThrowAsync<AdbCommandFailedException>(
            "the device is there, so the command's own failure is what the run reports");

        failure.Which.Message.Should().Contain("Activity not started");
        waits.Should().Be(0);
        runs.Should().Be(1);
    }

    [Fact]
    public void The_error_text_of_a_dropped_device_is_recognised()
    {
        var activityMissing =
            "Error: Activity class {com.forresttechnologies.drover.checks/.MainActivity} does not exist.";

        AdbCommandFailedException.IsDeviceLost("adb: device 'emulator-5554' not found").Should().BeTrue();
        AdbCommandFailedException.IsDeviceLost("error: device offline").Should().BeTrue();
        AdbCommandFailedException.IsDeviceLost("adb: no devices/emulators found").Should().BeTrue();
        AdbCommandFailedException.IsDeviceLost(activityMissing).Should().BeFalse();
        AdbCommandFailedException.IsDeviceLost("Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]").Should().BeFalse();
    }

    [Fact]
    public void A_reverse_the_device_already_lost_is_recognised_and_nothing_else_is()
    {
        AdbCommandFailedException.IsReverseGone("adb: error: listener 'tcp:43225' not found").Should().BeTrue(
            "a device that dropped and came back has lost its reverses, so removing one is already done");
        AdbCommandFailedException.IsReverseGone("adb: device 'emulator-5554' not found").Should().BeFalse(
            "a lost device is a dropped emulator, not a finished cleanup");
        AdbCommandFailedException.IsReverseGone("adb: error: cannot bind listener: Address already in use")
            .Should().BeFalse();
    }

    #endregion

    #region Private Methods

    private static AdbCommandFailedException DeviceLost() =>
        new("adb -s emulator-5554 shell am failed: adb: device 'emulator-5554' not found", deviceLost: true);

    #endregion
}
