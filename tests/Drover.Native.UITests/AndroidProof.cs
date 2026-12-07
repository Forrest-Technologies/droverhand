namespace Drover.Native.UITests;

/// <summary>
/// The manual proof of the Android basics, on the one emulator adb sees: the app installed on it is the build made
/// for the checks, and it talks to the test server of this run. This class sends a message by touch with the keyboard
/// open, rotates the open conversation, chooses a picture in the system's file picker, drags over the sandbox
/// picture, and asks the server what reached it. Each step prints one pass or fail line. A failure keeps the
/// artifacts folder: a screenshot, the device log, the last screen the harness read, and a recording of the run.
/// </summary>
internal sealed class AndroidProof(ILogger logger, string artifacts)
{
    #region Private Fields

    private const string DeviceRecording = "/sdcard/drover-proof.mp4";

    private const string DeviceScreen = "/sdcard/drover-proof-ui.xml";

    private const int StepCount = 5;

    private static readonly TimeSpan patience = TimeSpan.FromMinutes(6);

    private static readonly TimeSpan pickPatience = TimeSpan.FromSeconds(60);

    private static readonly TimeSpan dragPatience = TimeSpan.FromSeconds(60);

    // A drag that works reaches the sandbox within a second or two of the lift; this is the bound on waiting for
    // one that does not.
    private static readonly TimeSpan releasePatience = TimeSpan.FromSeconds(10);

    private static readonly TimeSpan poll = TimeSpan.FromSeconds(1);

    private readonly List<(string Step, bool Passed, string Detail)> verdicts = [];

    private string lastScreen = string.Empty;

    private (bool Passed, string Detail) rotation = (false, "the app never reached the conversation");

    #endregion

    #region Properties

    /// <summary>The name of the picture the proof attaches. The app looks for it in the conversation.</summary>
    public const string PictureName = "drover-proof.png";

    #endregion

    #region Public Methods

    /// <summary>Runs the proof and says whether every step passed.</summary>
    public async Task<bool> Run(
        CheckAccount account,
        MemorySandboxProvider sandbox,
        byte[] attachment,
        IReadOnlyDictionary<string, string> settings)
    {
        Directory.CreateDirectory(artifacts);
        var serial = await AndroidApp.ChooseDevice();
        var port = new Uri(settings["DROVER_UI_CHECK_SERVER"]).Port;
        var runId = settings["DROVER_UI_CHECK_RUN"];
        var local = Path.Combine(artifacts, PictureName);
        await File.WriteAllBytesAsync(local, attachment);
        await AndroidApp.Adb(serial, "reverse", $"tcp:{port}", $"tcp:{port}");
        await AndroidApp.Adb(serial, "push", local, $"/sdcard/Download/{PictureName}");
        await AndroidApp.Adb(
            serial,
            "shell",
            "am",
            "broadcast",
            "-a",
            "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
            "-d",
            $"file:///sdcard/Download/{PictureName}");
        using var recording = StartRecording(serial);

        try
        {
            await AndroidApp.Launch(serial, settings);
            var lines = await Drive(serial, runId, sandbox);
            await Judge(account, sandbox, attachment, lines);
        }
        finally
        {
            await Collect(serial, runId, recording);
            await AndroidApp.Adb(serial, "shell", "am", "force-stop", AndroidApp.Package);
            await AndroidApp.Adb(serial, "reverse", "--remove", $"tcp:{port}");
        }

        await File.WriteAllLinesAsync(
            Path.Combine(artifacts, "proof-summary.md"),
            verdicts.Select(verdict => $"- {(verdict.Passed ? "PASS" : "FAIL")} {verdict.Step}: {verdict.Detail}"));
        return verdicts.Count is StepCount && verdicts.All(verdict => verdict.Passed);
    }

    #endregion

    #region Driving

    // Reads the app's report until it says it is done or has failed. When it says it is waiting for something only
    // the harness can do, the harness does it: touching Send, choosing the picture, and the drag.
    private async Task<IReadOnlyList<string>> Drive(string serial, string runId, MemorySandboxProvider sandbox)
    {
        var watch = Stopwatch.StartNew();
        var sendAttempted = false;
        var picked = false;
        var dragged = false;
        IReadOnlyList<string> lines = [];

        while (watch.Elapsed < patience)
        {
            lines = AndroidCheckGuard.ReportsForRun(
                await AndroidApp.Adb(serial, "logcat", "-d", "-v", "epoch", "-s", $"{AndroidApp.Tag}:I"), runId);

            if (lines.Any(line => line.StartsWith("ui-check fail", StringComparison.Ordinal)))
            {
                return lines;
            }

            if (!sendAttempted && lines.Contains("ui-check wait: touch Send with the keyboard open"))
            {
                sendAttempted = true;
                rotation = await RotateConversation(serial);
                if (!rotation.Passed)
                {
                    return lines;
                }

                await SendWithKeyboard(serial);
            }
            else if (!picked && lines.Any(line => line.StartsWith("ui-check wait: choose", StringComparison.Ordinal)))
            {
                picked = true;
                await Pick(serial);
            }
            else if (!dragged && lines.Any(line => line.StartsWith("ui-check wait: drag", StringComparison.Ordinal)))
            {
                dragged = true;
                await Drag(serial, sandbox);
            }
            else if (dragged && lines.Any(line => line.StartsWith(Program.ResultPrefix, StringComparison.Ordinal)))
            {
                return lines;
            }

            await Task.Delay(poll);
        }

        logger.LogError("The app did not finish its steps in {Minutes} minutes", patience.TotalMinutes);
        return lines;
    }

    private async Task<(bool Passed, string Detail)> RotateConversation(string serial)
    {
        var autoRotate = await ReadRotationSetting(serial, "accelerometer_rotation");
        var userRotation = await ReadRotationSetting(serial, "user_rotation");
        var composerId = $"{AndroidApp.Package}:id/ComposerField";
        var messageListId = $"{AndroidApp.Package}:id/MessageList";
        var draft = (await Screen(serial)).FirstOrDefault(node => node.Id == composerId)?.Text;
        if (string.IsNullOrWhiteSpace(draft))
        {
            return (false, "the open conversation had no draft before rotation");
        }

        try
        {
            (int Orientation, string Name)[] phases =
            [
                (0, "portrait-start"), (1, "landscape-first"), (0, "portrait-first"),
                (1, "landscape-second"), (0, "portrait-second"),
            ];
            foreach (var (orientation, name) in phases)
            {
                await AndroidApp.Adb(serial, "shell", "cmd", "window", "user-rotation", "lock", $"{orientation}");
                var watch = Stopwatch.StartNew();
                var rendered = false;
                while (watch.Elapsed < TimeSpan.FromSeconds(8))
                {
                    var nodes = await Screen(serial);
                    if (nodes.Any(node => node.Id == composerId && node.Text == draft)
                        && nodes.Any(node => node.Id == messageListId)
                        && await ConversationFrameIsPainted(serial, landscape: orientation is 1))
                    {
                        rendered = true;
                        break;
                    }

                    await Task.Delay(poll);
                }

                await Keep($"{name} screenshot", async () =>
                {
                    await using var image = File.Create(Path.Combine(artifacts, $"rotation-{name}.png"));
                    await AndroidApp.Capture(serial, image, png: true);
                });
                if (!rendered)
                {
                    return (false, $"{name} did not show a painted conversation and its original draft");
                }
            }

            return (true, "the conversation and draft stayed visible through two round trips");
        }
        finally
        {
            await RestoreRotationSetting(serial, "user_rotation", userRotation);
            await RestoreRotationSetting(serial, "accelerometer_rotation", autoRotate);
        }
    }

    private static async Task<string> ReadRotationSetting(string serial, string key) =>
        (await AndroidApp.Adb(serial, "shell", "settings", "get", "system", key)).Trim();

    private static async Task RestoreRotationSetting(string serial, string key, string value)
    {
        string[] command = value is "null" ? ["delete", "system", key] : ["put", "system", key, value];
        await AndroidApp.Adb(serial, ["shell", "settings", .. command]);
    }

    private static async Task<bool> ConversationFrameIsPainted(string serial, bool landscape)
    {
        using var raw = new MemoryStream();
        await AndroidApp.Capture(serial, raw, png: false);
        return PaintedInOrientation(raw.GetBuffer().AsSpan(0, (int)raw.Length), landscape);
    }

    private static bool PaintedInOrientation(ReadOnlySpan<byte> frame, bool landscape)
    {
        const int HeaderBytes = 16;
        const int Rgba8888 = 1;
        if (frame.Length < HeaderBytes)
        {
            return false;
        }

        var width = BinaryPrimitives.ReadInt32LittleEndian(frame);
        var height = BinaryPrimitives.ReadInt32LittleEndian(frame[4..]);
        var pixelFormat = BinaryPrimitives.ReadInt32LittleEndian(frame[8..]);
        if (width <= 0 || height <= 0 || (width > height) != landscape || pixelFormat is not Rgba8888
            || frame.Length != HeaderBytes + (long)width * height * 4)
        {
            return false;
        }

        // The proof uses the default dark theme, whose backgrounds are lighter than a cleared surface.
        // Sample across the app, skipping the system bars, so a few painted controls cannot hide a black region.
        for (var row = 2; row <= 10; row++)
        {
            var painted = 0;
            for (var column = 2; column <= 10; column++)
            {
                var offset = HeaderBytes + ((height * row / 12) * width + width * column / 12) * 4;
                if (frame[offset] >= 8 || frame[offset + 1] >= 8 || frame[offset + 2] >= 8)
                {
                    painted++;
                }
            }

            if (painted < 8)
            {
                return false;
            }
        }

        return true;
    }

    private async Task SendWithKeyboard(string serial)
    {
        var fieldId = $"{AndroidApp.Package}:id/ComposerField";
        var sendId = $"{AndroidApp.Package}:id/ComposerSend";
        var watch = Stopwatch.StartNew();
        var focused = false;
        while (watch.Elapsed < pickPatience)
        {
            var nodes = await Screen(serial);
            if (!focused && nodes.FirstOrDefault(node => node.Id == fieldId) is { } field)
            {
                await Tap(serial, field);
                focused = true;
            }
            else if (focused && nodes.FirstOrDefault(node => node.Id == sendId) is { } send
                && (await AndroidApp.Adb(serial, "shell", "dumpsys", "input_method"))
                    .Contains("mInputShown=true", StringComparison.Ordinal))
            {
                var x = (send.Left + send.Right) / 2;
                var y = (send.Top + send.Bottom) / 2;
                // Separate down and up so a keyboard dismissal can move the button during the touch.
                await AndroidApp.Adb(serial, "shell", "input", "swipe", $"{x}", $"{y}", $"{x}", $"{y}", "170");
                return;
            }

            await Task.Delay(poll);
        }

        logger.LogError("The proof did not find Send with the Android keyboard open");
    }

    // The system's picker is another app. It opens where it was last left, so the picture is looked for where it is,
    // and the roots list is opened to go to Downloads when it is not in sight.
    private async Task Pick(string serial)
    {
        var watch = Stopwatch.StartNew();
        var chosen = false;

        while (watch.Elapsed < pickPatience)
        {
            var nodes = await Screen(serial);

            if (nodes.Count is 0 || !nodes.Any(node => node.Package.Contains("documentsui", StringComparison.Ordinal)))
            {
                // Nothing read is a screen that was busy drawing; only a screen read without the picker says it closed.
                if (chosen && nodes.Count > 0)
                {
                    return;
                }

                await Task.Delay(poll);
                continue;
            }

            if (chosen && nodes.FirstOrDefault(IsConfirm) is { } confirm)
            {
                await Tap(serial, confirm);
                return;
            }

            if (!chosen && nodes.FirstOrDefault(node => node.Text == PictureName) is { } file)
            {
                await Tap(serial, file);
                chosen = true;
            }
            else if (!chosen && nodes.FirstOrDefault(node => node.Text == "Downloads") is { } downloads)
            {
                await Tap(serial, downloads);
            }
            else if (!chosen && nodes.FirstOrDefault(node => node.Description == "Show roots") is { } roots)
            {
                await Tap(serial, roots);
            }

            await Task.Delay(poll);
        }

        logger.LogError(
            "The picker never offered {Picture}; the last screen read is kept as the-last-screen.xml",
            PictureName);
    }

    // A finger goes down on the sandbox picture, holds, moves across it, and lifts: real touch events from the system,
    // as a person's finger makes them, not a call into the app.
    private async Task Drag(string serial, MemorySandboxProvider sandbox)
    {
        var watch = Stopwatch.StartNew();

        while (watch.Elapsed < dragPatience)
        {
            var nodes = await Screen(serial);

            if (nodes.FirstOrDefault(IsSandboxPicture) is { } picture)
            {
                var (left, top) = (picture.Left, picture.Top);
                var (width, height) = (picture.Right - picture.Left, picture.Bottom - picture.Top);
                var (screenWidth, screenHeight) = (nodes.Max(node => node.Right), nodes.Max(node => node.Bottom));

                // The device reports only what is on screen, so a picture that is not all there is cut short. It is
                // below the controls on a phone, so the page is scrolled by a finger that starts in its margin, where
                // the picture cannot take it.
                if (height < width * 0.7 || picture.Bottom > screenHeight * 0.88)
                {
                    await AndroidApp.Adb(
                        serial,
                        "shell",
                        "input",
                        "swipe",
                        "8",
                        $"{screenHeight * 7 / 10}",
                        "8",
                        $"{screenHeight * 4 / 10}",
                        "500");
                    await Task.Delay(poll);
                    continue;
                }

                var (fromX, fromY) = (left + (width * 44 / 100), top + (height * 22 / 100));
                var (toX, toY) = (left + (width * 64 / 100), top + (height * 48 / 100));
                logger.LogInformation(
                    "Dragging from {FromX},{FromY} to {ToX},{ToY} over the sandbox picture",
                    fromX,
                    fromY,
                    toX,
                    toY);
                await AndroidApp.Adb(
                    serial,
                    "shell",
                    "input",
                    "draganddrop",
                    $"{fromX}",
                    $"{fromY}",
                    $"{toX}",
                    $"{toY}",
                    "1500");
                await WaitForRelease(sandbox);
                return;
            }

            await Task.Delay(poll);
        }

        logger.LogError(
            "The sandbox picture in control mode was not on the screen after {Seconds} seconds",
            dragPatience.TotalSeconds);
    }

    // The server is asked what it received, so the wait ends when the release has arrived, or after a bound.
    private static async Task WaitForRelease(MemorySandboxProvider sandbox)
    {
        var watch = Stopwatch.StartNew();

        while (watch.Elapsed < releasePatience && !PointerEvents.Of(sandbox.Commands).Any(IsRelease))
        {
            await Task.Delay(poll);
        }
    }

    #endregion

    #region Judging

    private async Task Judge(
        CheckAccount account,
        MemorySandboxProvider sandbox,
        byte[] attachment,
        IReadOnlyList<string> lines)
    {
        Say(1, "chat: one touch on Send with the keyboard open sends the message and the bot replies", InApp(lines, 1));
        Say(
            2,
            "upload: the picture is attached and sent, and the server stored the same bytes",
            await JudgeUpload(account, attachment, InApp(lines, 2)));
        var opened = InApp(lines, 3);
        Say(
            3,
            "sandbox: the screen opens with its picture and its mode line",
            opened.Passed && sandbox.Commands.Any(command => command.Program is "scrot")
                ? (true, "the picture was asked for and the mode line was shown")
                : (false, opened.Passed ? "the sandbox was never asked for its picture" : opened.Detail));
        Say(
            4,
            "drag: a finger drag on the sandbox picture reaches the sandbox as a down, moves and an up",
            JudgeDrag([.. PointerEvents.Of(sandbox.Commands)], InApp(lines, 4)));
        Say(5, "rotation: the conversation and its draft remain visible", rotation);
    }

    private static async Task<(bool Passed, string Detail)> JudgeUpload(
        CheckAccount account,
        byte[] attachment,
        (bool Passed, string Detail) app)
    {
        if (!app.Passed)
        {
            return app;
        }

        if (await account.StoredFile(PictureName) is not { } stored)
        {
            return (false, $"the app said the picture went, but the server holds no file named {PictureName}");
        }

        var sent = Convert.ToHexStringLower(SHA256.HashData(attachment));
        var kept = Convert.ToHexStringLower(SHA256.HashData(stored));
        return sent == kept
            ? (true, $"{attachment.Length} bytes sent, the same {stored.Length} bytes stored, sha256 {kept[..16]}")
            : (false, $"{attachment.Length} bytes were sent but the server stored {stored.Length} bytes that differ");
    }

    private static (bool Passed, string Detail) JudgeDrag(PointerEvent[] events, (bool Passed, string Detail) app)
    {
        if (!app.Passed)
        {
            return app;
        }

        var held = PointerEvents.Held(events);

        if (events is [{ Kind: PointerKind.Down } down, .. { Length: >= 1 } moves, { Kind: PointerKind.Up } up]
            && moves.All(pointer => pointer.Kind is PointerKind.Move) && held.Count is 0)
        {
            return (true, $"down at {down.X},{down.Y}, {moves.Length} moves, up at {up.X},{up.Y}, no button left held");
        }

        return (false, $"the sandbox recorded {Describe(events, held)}; a drag is a down, one or more moves and an up");
    }

    private static string Describe(PointerEvent[] events, List<string> held)
    {
        if (events.Length is 0)
        {
            return "no pointer events";
        }

        var kinds = string.Join(", ", events.Select(pointer => pointer.Kind.ToString().ToLowerInvariant()));
        return held.Count > 0 ? $"{kinds} with a button still held" : kinds;
    }

    // What the app said of one of its four steps: it passed, it failed and said why, or it never got there.
    private static (bool Passed, string Detail) InApp(IReadOnlyList<string> lines, int number)
    {
        var prefix = $"proof {number} ";

        var pass = $"ui-check pass: {prefix}";
        var fail = $"ui-check fail: {prefix}";

        if (lines.FirstOrDefault(line => line.StartsWith(pass, StringComparison.Ordinal)) is { } passed)
        {
            return (true, passed["ui-check pass: ".Length..]);
        }

        return lines.FirstOrDefault(line => line.StartsWith(fail, StringComparison.Ordinal)) is { } failed
            ? (false, failed["ui-check fail: ".Length..])
            : (false, "the app never reached this step");
    }

    private void Say(int number, string what, (bool Passed, string Detail) verdict)
    {
        verdicts.Add(($"{number}/{StepCount} {what}", verdict.Passed, verdict.Detail));
        logger.LogInformation(
            "PROOF {Verdict} {Number}/{StepCount} {What}: {Detail}",
            verdict.Passed ? "PASS" : "FAIL",
            number,
            StepCount,
            what,
            verdict.Detail);
    }

    #endregion

    #region The Device

    private async Task<IReadOnlyList<ScreenNode>> Screen(string serial)
    {
        try
        {
            // The dump fails while the app is drawing; the next look is a second away.
            await AndroidApp.Adb(serial, "shell", "uiautomator", "dump", DeviceScreen);
            lastScreen = await AndroidApp.Adb(serial, "exec-out", "cat", DeviceScreen);
            return [.. XDocument.Parse(lastScreen).Descendants("node").Select(ScreenNode.From)];
        }
        catch (InvalidOperationException failure)
        {
            logger.LogDebug(failure, "The screen could not be read this time");
            return [];
        }
    }

    private static bool IsConfirm(ScreenNode node) => node.Text is "Open" or "Select" or "OPEN" or "SELECT";

    private static bool IsSandboxPicture(ScreenNode node) =>
        node.Description.Contains("Click or tap the desktop", StringComparison.Ordinal);

    private static bool IsRelease(PointerEvent pointer) => pointer.Kind is PointerKind.Up;

    private static async Task Tap(string serial, ScreenNode node) =>
        await AndroidApp.Adb(
            serial,
            "shell",
            "input",
            "tap",
            $"{(node.Left + node.Right) / 2}",
            $"{(node.Top + node.Bottom) / 2}");

    private static Process StartRecording(string serial)
    {
        var start = new ProcessStartInfo("adb") { RedirectStandardOutput = true, RedirectStandardError = true };

        string[] arguments =
        [
            "-s", serial, "shell", "screenrecord", "--time-limit", "180", "--size", "540x1200", DeviceRecording,
        ];

        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        return Process.Start(start) ?? throw new InvalidOperationException("adb did not start the recording.");
    }

    // A failed run is read from what is kept, so everything is kept whether the run passed or not. Keeping is best
    // effort: a recording that cannot be pulled must not hide the verdict.
    private async Task Collect(string serial, string runId, Process recording)
    {
        await Keep("the final screenshot", async () =>
        {
            await using var file = File.Create(Path.Combine(artifacts, "final-screen.png"));
            await AndroidApp.Capture(serial, file, png: true);
        });
        await Keep("the device log", async () =>
        {
            var tail = await AndroidApp.Adb(serial, "logcat", "-d", "-v", "epoch", "-t", "4000");
            await File.WriteAllTextAsync(Path.Combine(artifacts, "logcat-tail.txt"), tail);
            var tagged = await AndroidApp.Adb(serial, "logcat", "-d", "-v", "epoch", "-s", $"{AndroidApp.Tag}:*");
            await File.WriteAllLinesAsync(
                Path.Combine(artifacts, "app-report.txt"),
                AndroidCheckGuard.TagLogsForRun(tagged, runId, AndroidApp.Tag));
        });
        await Keep(
            "the last screen read",
            () => File.WriteAllTextAsync(Path.Combine(artifacts, "the-last-screen.xml"), lastScreen));
        await Keep("the screen recording", async () =>
        {
            await AndroidApp.Adb(serial, "shell", "pkill", "-INT", "screenrecord");
            using var finishing = new CancellationTokenSource(TimeSpan.FromSeconds(15));
            await recording.WaitForExitAsync(finishing.Token);
            await AndroidApp.Adb(serial, "pull", DeviceRecording, Path.Combine(artifacts, "proof.mp4"));
        });
    }

    private async Task Keep(string what, Func<Task> keep)
    {
        try
        {
            await keep();
        }
        catch (Exception failure)
            when (failure is InvalidOperationException or IOException or OperationCanceledException)
        {
            logger.LogWarning(failure, "Could not keep {What}", what);
        }
    }

    #endregion

    #region Nested Types

    /// <summary>One element of the screen the device's accessibility service reports, with its box in pixels.</summary>
    private sealed record ScreenNode(
        string Package,
        string Id,
        string Text,
        string Description,
        int Left,
        int Top,
        int Right,
        int Bottom)
    {
        public static ScreenNode From(XElement node)
        {
            var bounds = node.Attribute("bounds")?.Value ?? string.Empty;
            int[] box =
            [
                .. System.Text.RegularExpressions.Regex.Matches(bounds, @"\d+")
                    .Select(number => int.Parse(number.Value, CultureInfo.InvariantCulture)),
            ];

            return new ScreenNode(
                node.Attribute("package")?.Value ?? string.Empty,
                node.Attribute("resource-id")?.Value ?? string.Empty,
                node.Attribute("text")?.Value ?? string.Empty,
                node.Attribute("content-desc")?.Value ?? string.Empty,
                box.ElementAtOrDefault(0),
                box.ElementAtOrDefault(1),
                box.ElementAtOrDefault(2),
                box.ElementAtOrDefault(3));
        }
    }

    #endregion
}
