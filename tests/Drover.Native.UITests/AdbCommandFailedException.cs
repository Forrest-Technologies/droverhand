namespace Drover.Native.UITests;

/// <summary>
/// An adb command that exited with a failure. <see cref="DeviceLost"/> separates the two kinds: the device itself
/// went away, which the harness can wait out, from the command failing on a device that is still there, which is the
/// check's own failure.
/// </summary>
internal sealed class AdbCommandFailedException(string message, bool deviceLost) : InvalidOperationException(message)
{
    #region Properties

    public bool DeviceLost { get; } = deviceLost;

    #endregion

    #region Public Methods

    /// <summary>
    /// True when adb's error text says the device went away: it is offline, it is not found, or there is no device
    /// at all. A message about anything else is a command that failed on a device that is still there.
    /// </summary>
    public static bool IsDeviceLost(string adbError) =>
        adbError.Contains("device offline", StringComparison.OrdinalIgnoreCase)
        || adbError.Contains("no devices/emulators found", StringComparison.OrdinalIgnoreCase)
        || (adbError.Contains("device", StringComparison.OrdinalIgnoreCase)
            && adbError.Contains("not found", StringComparison.OrdinalIgnoreCase));

    /// <summary>
    /// True when adb's error text says a port reverse is already gone. A device that dropped and came back has lost
    /// every reverse, so removing one then has nothing left to do.
    /// </summary>
    public static bool IsReverseGone(string adbError) =>
        adbError.Contains("listener", StringComparison.OrdinalIgnoreCase)
        && adbError.Contains("not found", StringComparison.OrdinalIgnoreCase);

    #endregion
}
