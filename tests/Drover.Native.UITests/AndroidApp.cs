namespace Drover.Native.UITests;

/// <summary>
/// The installed Android app on the one device adb sees. The test server's port is reversed onto the device, so
/// the app reaches it at the same loopback address. The settings go in the extras of the intent that starts the
/// app, and its report comes back through the device log.
/// </summary>
internal sealed class AndroidApp : IAppUnderCheck
{
    #region Private Fields

    private static readonly TimeSpan patience = TimeSpan.FromMinutes(5);

    // A device that dropped mid-run gets this long to answer adb again and finish booting. Past it the run fails as
    // a dropped emulator rather than waiting out the job.
    private static readonly TimeSpan deviceReturnPatience = TimeSpan.FromMinutes(2);

    private static readonly AdbRetry adbRetry = new(WaitForDeviceToReturn);

    // The ports reversed onto each device. A device that drops loses them, so they are reversed again when it returns.
    private static readonly ConcurrentDictionary<(string Serial, int Port), bool> reversed = new();

    #endregion

    #region Properties

    public const string Package = "com.forresttechnologies.drover.checks";

    public const string Tag = "DroverUiCheck";

    #endregion

    #region Public Methods

    /// <summary>Starts the checks build from nothing on the device, with the settings in the start intent.</summary>
    public static async Task Launch(string serial, IReadOnlyDictionary<string, string> settings)
    {
        await Adb(serial, "shell", "am", "force-stop", Package);
        await Adb(serial, "shell", "pm", "clear", Package);
        var activity = await LauncherActivity(serial);
        string[] start = ["shell", "am", "start", "-W", "-n", activity];
        string[] extras = [.. settings.SelectMany(setting => (string[])["--es", setting.Key, $"'{setting.Value}'"])];

        // The extras carry the test account's password, which the device's error text may repeat, so a failure here
        // says only that it failed.
        await AdbWithheld(serial, [.. start, .. extras]);
    }

    public static async Task<string> ChooseDevice()
    {
        var serials = AndroidCheckGuard.Serials(await Adb(null, "devices"));
        var selected = Environment.GetEnvironmentVariable("DROVER_ANDROID_SERIAL");
        string? version = null;
        if (!string.IsNullOrWhiteSpace(selected) && serials.Contains(selected))
        {
            version = AndroidCheckGuard.VersionName(await Adb(selected, "shell", "dumpsys", "package", Package));
        }

        return AndroidCheckGuard.Choose(serials, selected, version)
            ?? throw new InvalidOperationException(
                "Refusing to clear a package that was not named for this run, or that is not the checks build.");
    }

    public static Task<string> Adb(string? serial, params string[] arguments)
    {
        var command = serial is null ? arguments : ["-s", serial, .. arguments];
        return Run(command, withhold: false);
    }

    /// <summary>
    /// Runs adb for a command whose arguments hold a secret. A failure is reported without the device's error text,
    /// which can repeat the arguments, so the harness log that is published cannot carry the secret.
    /// </summary>
    public static Task<string> AdbWithheld(string serial, params string[] arguments) =>
        Run(["-s", serial, .. arguments], withhold: true);

    /// <summary>Reverses the test server's port onto the device, and again whenever the device drops and returns.</summary>
    public static async Task Reverse(string serial, int port)
    {
        await Adb(serial, "reverse", $"tcp:{port}", $"tcp:{port}");
        reversed[(serial, port)] = true;
    }

    /// <summary>
    /// Removes a port reverse and returns adb's answer. One the device already lost, by dropping and returning, is
    /// already done: the answer is then why nothing was left, since throwing would hide what the run itself reported.
    /// </summary>
    public static async Task<string> RemoveReverse(string serial, int port)
    {
        reversed.TryRemove((serial, port), out _);

        try
        {
            return await Adb(serial, "reverse", "--remove", $"tcp:{port}");
        }
        catch (AdbCommandFailedException failure) when (AdbCommandFailedException.IsReverseGone(failure.Message))
        {
            return failure.Message;
        }
    }

    /// <summary>
    /// Writes a screenshot into <paramref name="destination"/>, which must be seekable: a device that drops mid-capture
    /// is waited for like any other adb command, and the capture starts again from an empty stream.
    /// </summary>
    public static async Task Capture(string serial, Stream destination, bool png)
    {
        string[] arguments = png
            ? ["-s", serial, "exec-out", "screencap", "-p"]
            : ["-s", serial, "exec-out", "screencap"];

        await adbRetry.Run(serial, async () =>
        {
            destination.SetLength(0);
            await CaptureOnce(arguments, destination);
            return string.Empty;
        });
    }

    #endregion

    #region Interface Implementations

    public async Task<IReadOnlyList<string>> Run(IReadOnlyDictionary<string, string> settings, ILogger logger)
    {
        var serial = await ChooseDevice();
        var port = new Uri(settings["DROVER_UI_CHECK_SERVER"]).Port;
        var runId = settings.GetValueOrDefault("DROVER_UI_CHECK_RUN") ?? Guid.NewGuid().ToString("N");
        await Reverse(serial, port);

        try
        {
            await Launch(serial, settings);
            var lines = await ReadReport(serial, runId);

            if (!lines.Any(line => line.StartsWith(Program.ResultPrefix, StringComparison.Ordinal)))
            {
                var tagLog = await Adb(serial, "logcat", "-d", "-v", "epoch", "-s", $"{Tag}:*");
                var filtered = AndroidCheckGuard.TagLogsForRun(tagLog, runId, Tag);
                logger.LogError("The {Tag} log for this run:\n{Log}", Tag, string.Join('\n', filtered.TakeLast(300)));
            }

            return lines;
        }
        finally
        {
            await Adb(serial, "shell", "am", "force-stop", Package);
            await RemoveReverse(serial, port);
        }
    }

    #endregion

    #region Private Methods

    private static async Task<string> LauncherActivity(string serial) =>
        (await Adb(serial, "shell", "cmd", "package", "resolve-activity", "--brief", Package))
            .Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)[^1];

    private static Task<string> Run(string[] arguments, bool withhold) =>
        adbRetry.Run(FindSerial(arguments), () => RunOnce(arguments, withhold));

    /// <summary>
    /// The device a command names after -s, or null when it names none: a command with no device has nothing to wait
    /// for, so it fails as it did.
    /// </summary>
    private static string? FindSerial(string[] arguments) =>
        arguments is ["-s", var serial, ..] ? serial : null;

    private static async Task<string> RunOnce(string[] arguments, bool withhold)
    {
        var start = new ProcessStartInfo("adb") { RedirectStandardOutput = true, RedirectStandardError = true };

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        using var adb = Process.Start(start) ?? throw new InvalidOperationException("adb did not start.");
        var output = adb.StandardOutput.ReadToEndAsync();
        var error = adb.StandardError.ReadToEndAsync();
        await adb.WaitForExitAsync();

        if (adb.ExitCode != 0)
        {
            var failure = await error;
            throw new AdbCommandFailedException(
                withhold
                    ? $"adb {arguments[2]} {arguments[3]} failed with exit code {adb.ExitCode}; its output is withheld."
                    : $"adb {string.Join(' ', arguments.Take(4))} failed: {failure}",
                AdbCommandFailedException.IsDeviceLost(failure));
        }

        return await output;
    }

    private static async Task CaptureOnce(string[] arguments, Stream destination)
    {
        var start = new ProcessStartInfo("adb") { RedirectStandardOutput = true, RedirectStandardError = true };
        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        using var adb = Process.Start(start) ?? throw new InvalidOperationException("adb did not start.");
        var error = adb.StandardError.ReadToEndAsync();
        await adb.StandardOutput.BaseStream.CopyToAsync(destination);
        await adb.WaitForExitAsync();

        if (adb.ExitCode is not 0)
        {
            var failure = await error;
            throw new AdbCommandFailedException(
                $"adb screencap exited with {adb.ExitCode}: {failure}",
                AdbCommandFailedException.IsDeviceLost(failure));
        }
    }

    /// <summary>
    /// Waits for a device that dropped mid-run to answer adb again, then confirms it finished booting, inside one
    /// bound. False when it did not, which the caller reports as a dropped emulator.
    /// </summary>
    private static async Task<bool> WaitForDeviceToReturn(string serial)
    {
        var watch = Stopwatch.StartNew();
        if (await TryAdb(serial, deviceReturnPatience, "wait-for-device") is null)
        {
            return false;
        }

        while (watch.Elapsed < deviceReturnPatience)
        {
            var boot = await TryAdb(serial, TimeSpan.FromSeconds(30), "shell", "getprop", "sys.boot_completed");
            if (boot?.Trim() is "1")
            {
                return await RestoreReverses(serial);
            }

            await Task.Delay(TimeSpan.FromSeconds(2));
        }

        return false;
    }

    /// <summary>
    /// Reverses again every port the device had before it dropped, since adb drops them with the device. False when
    /// one cannot be restored, which the caller reports as a dropped emulator.
    /// </summary>
    private static async Task<bool> RestoreReverses(string serial)
    {
        foreach (var (_, port) in reversed.Keys.Where(key => key.Serial == serial))
        {
            if (await TryAdb(serial, TimeSpan.FromSeconds(30), "reverse", $"tcp:{port}", $"tcp:{port}") is null)
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>
    /// Runs adb for a device and returns its output when it exits 0 within the limit, or null when it did not.
    /// </summary>
    private static async Task<string?> TryAdb(string serial, TimeSpan limit, params string[] arguments)
    {
        var start = new ProcessStartInfo("adb") { RedirectStandardOutput = true, RedirectStandardError = true };
        string[] command = ["-s", serial, .. arguments];
        foreach (var argument in command)
        {
            start.ArgumentList.Add(argument);
        }

        using var adb = Process.Start(start);
        if (adb is null)
        {
            return null;
        }

        var output = adb.StandardOutput.ReadToEndAsync();
        var exited = adb.WaitForExitAsync();
        using var patience = new CancellationTokenSource();
        var answered = await Task.WhenAny(exited, Task.Delay(limit, patience.Token)) == exited;

        // The timer goes whether the device answered or ran out of time, so nothing keeps ticking behind the wait.
        await patience.CancelAsync();

        if (!answered)
        {
            // The device did not answer in the limit, so the wait adb started is ended here rather than left behind.
            if (!adb.HasExited)
            {
                adb.Kill(entireProcessTree: true);
            }

            await exited;
            return null;
        }

        await exited;
        return adb.ExitCode is 0 ? await output : null;
    }

    private static async Task CapturePaintedSheet(string serial, Stream image)
    {
        const int HeaderBytes = 16;
        var watch = Stopwatch.StartNew();
        using var raw = new MemoryStream();
        while (watch.Elapsed < TimeSpan.FromSeconds(15))
        {
            raw.SetLength(0);
            await Capture(serial, raw, png: false);
            var frame = raw.GetBuffer();
            if (PaintedSheetSize(frame.AsSpan(0, (int)raw.Length), HeaderBytes) is { } size)
            {
                // Encode the frame that passed the paint check. A second capture may see a different frame.
                await image.WriteAsync(ProofImages.FromRgba(size.Width, size.Height, frame, HeaderBytes));
                return;
            }

            await Task.Delay(TimeSpan.FromMilliseconds(250));
        }

        throw new InvalidOperationException("Android did not paint the model connection sheet above the keyboard.");
    }

    private static (int Width, int Height)? PaintedSheetSize(ReadOnlySpan<byte> frame, int headerBytes)
    {
        const int Rgba8888 = 1;
        if (frame.Length < headerBytes)
        {
            return null;
        }

        var width = BinaryPrimitives.ReadInt32LittleEndian(frame);
        var height = BinaryPrimitives.ReadInt32LittleEndian(frame[4..]);
        var format = BinaryPrimitives.ReadInt32LittleEndian(frame[8..]);
        if (width <= 0 || height <= 0 || format is not Rgba8888
            || frame.Length != headerBytes + (long)width * height * 4)
        {
            return null;
        }

        // Sample the app above the keyboard and below the status bar. A cleared window is a single color.
        var colors = new HashSet<int>();
        for (var row = height / 8; row < height / 2; row += 8)
        {
            for (var column = width / 16; column < width * 15 / 16; column += 8)
            {
                var offset = headerBytes + (row * width + column) * 4;
                colors.Add(BinaryPrimitives.ReadInt32LittleEndian(frame[offset..]));
            }
        }

        return colors.Count >= 4 ? (width, height) : null;
    }

    private static async Task<IReadOnlyList<string>> ReadReport(string serial, string runId)
    {
        var watch = Stopwatch.StartNew();
        var captured = new HashSet<string>(StringComparer.Ordinal);
        var directory = Environment.GetEnvironmentVariable("DROVER_ANDROID_SCREENSHOTS")
            ?? Path.Combine("artifacts", "android-layout");
        string[] screenshots = ["model-connection-keyboard-dark", "model-connection-keyboard-light"];

        while (true)
        {
            var lines = AndroidCheckGuard.ReportsForRun(
                await Adb(serial, "logcat", "-d", "-v", "epoch", "-s", $"{Tag}:I"),
                runId).ToList();

            if (lines.Any(line => line.StartsWith(Program.ResultPrefix, StringComparison.Ordinal)) || watch.Elapsed > patience)
            {
                return lines;
            }

            if (lines.Contains("ui-check switch: recents") && captured.Add("recents"))
            {
                await Adb(serial, "shell", "input", "keyevent", "KEYCODE_APP_SWITCH");
            }

            if (lines.Contains("ui-check switch: from recents") && captured.Add("from recents"))
            {
                var size = (await Adb(serial, "shell", "wm", "size"))
                    .Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)[^1];
                var dimensions = size[(size.LastIndexOf(' ') + 1)..].Split('x');
                var x = int.Parse(dimensions[0], CultureInfo.InvariantCulture) / 2;
                var y = int.Parse(dimensions[1], CultureInfo.InvariantCulture) / 2;
                await Adb(serial, "shell", "input", "tap", $"{x}", $"{y}");
            }

            if (lines.Contains("ui-check switch: home") && captured.Add("home"))
            {
                await Adb(serial, "shell", "input", "keyevent", "KEYCODE_HOME");
            }

            if (lines.Contains("ui-check switch: return") && captured.Add("return"))
            {
                await Adb(serial, "shell", "am", "start", "-W", "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER", "-f", "0x10200000", "-n", await LauncherActivity(serial));
            }

            foreach (var screenshot in screenshots)
            {
                if (lines.Contains($"ui-check capture: {screenshot}") && captured.Add(screenshot))
                {
                    Directory.CreateDirectory(directory);
                    await using var image = File.Create(Path.Combine(directory, $"{screenshot}.png"));
                    await CapturePaintedSheet(serial, image);
                    await Adb(serial, "shell", "input", "keyevent", "KEYCODE_BACK");
                }
            }

            await Task.Delay(TimeSpan.FromSeconds(1));
        }
    }

    #endregion
}
