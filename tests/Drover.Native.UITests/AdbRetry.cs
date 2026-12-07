namespace Drover.Native.UITests;

/// <summary>
/// Runs one adb command, and when the device itself has gone, waits for it to come back and runs that command once
/// more. A command that fails on a device that is still there is the check's own failure, and is reported as it is.
/// A device that does not come back fails as a dropped emulator, so the run reads as infrastructure rather than a
/// product bug.
/// </summary>
internal sealed class AdbRetry(Func<string, Task<bool>> waitForDevice)
{
    #region Public Methods

    public async Task<string> Run(string? serial, Func<Task<string>> command)
    {
        try
        {
            return await command();
        }
        catch (AdbCommandFailedException failure) when (failure.DeviceLost)
        {
            if (serial is null)
            {
                throw;
            }

            return await RunAgainAfterDeviceReturns(serial, command, failure);
        }
    }

    #endregion

    #region Device Recovery

    private async Task<string> RunAgainAfterDeviceReturns(
        string serial,
        Func<Task<string>> command,
        AdbCommandFailedException failure)
    {
        if (!await waitForDevice(serial))
        {
            throw BuildEmulatorDroppedFailure(serial, failure);
        }

        try
        {
            return await command();
        }
        catch (AdbCommandFailedException again) when (again.DeviceLost)
        {
            throw BuildEmulatorDroppedFailure(serial, again);
        }
    }

    private static InvalidOperationException BuildEmulatorDroppedFailure(string serial, Exception cause) =>
        new($"The Android emulator dropped mid-run: adb lost device '{serial}' and it did not come back.", cause);

    #endregion
}
