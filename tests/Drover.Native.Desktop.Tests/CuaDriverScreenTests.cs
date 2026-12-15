namespace Drover.Native.Desktop.Tests;

/// <summary>
/// This computer's screen through the driver, against a stand-in child that speaks MCP over its pipes
/// (<see cref="FakeDriver"/>): the pin, the fetch and the check of every file before a start, the environment the
/// child is given, the one driver tool behind each screen call, and what is done with what the child writes. The
/// pinned driver itself is not run here, so what its tools take and answer is as its package describes them.
/// </summary>
public sealed class CuaDriverScreenTests : IDisposable
{
    #region Private Fields

    private const string Window = "4242.77";

    private readonly FakeDriver fake = new();

    #endregion

    #region Public Methods

    [Fact]
    public void The_pin_in_this_build_is_whole()
    {
        var pin = DriverPin.Read();

        pin.Version.Should().Be("0.73.1");
        pin.Arguments.Should().Equal("mcp");
        pin.Artifacts.Keys.Should().BeEquivalentTo("windows-x64", "windows-arm64", "macos", "linux-x64", "linux-arm64");
        pin.Artifacts.Values.Should().OnlyContain(artifact => artifact.IsWhole && artifact.Url.Host == "files.pythonhosted.org");
        pin.Artifacts.Values.Select(artifact => artifact.Sha256).Should().OnlyHaveUniqueItems();
        pin.Artifacts["windows-x64"].Files.Select(file => file.Name).Should().BeEquivalentTo("cua-driver.exe", "cua-driver-uia.exe");
        pin.Environment.Keys.Should().NotContain(name => name.Contains("BYPASS", StringComparison.OrdinalIgnoreCase), "approvals are never bypassed");
    }

    [Fact]
    public async Task The_first_start_fetches_the_pinned_package_and_keeps_only_its_program_files()
    {
        var artifact = fake.Pin.Artifacts[FakeDriver.System];

        await using (await fake.Start())
        {
            fake.Fetched.Should().Equal(artifact.Url);
        }

        Directory.GetFiles(Path.GetDirectoryName(fake.KeptProgram)!).Select(Path.GetFileName)
            .Should().BeEquivalentTo(artifact.Files.Select(file => file.Name), "the package and what the pin does not list are not kept");

        await using (await fake.Start())
        {
            fake.Fetched.Should().HaveCount(1, "a driver that is here and is the pinned one is not fetched again");
        }
    }

    [Fact]
    public async Task A_hash_mismatch_never_starts_the_driver()
    {
        await fake.Store().Ready(TestContext.Current.CancellationToken);
        var changed = await File.ReadAllBytesAsync(fake.KeptProgram, TestContext.Current.CancellationToken);
        changed[^1] ^= 0xFF;
        await File.WriteAllBytesAsync(fake.KeptProgram, changed, TestContext.Current.CancellationToken);

        var start = async () => await fake.Start();

        (await start.Should().ThrowAsync<ScreenStartException>()).WithMessage(DriverStore.WrongFileSentence);
        fake.Log().Should().BeEmpty("a file that is not the pinned one is never run");
        File.Exists(fake.KeptProgram).Should().BeFalse("the file is removed");

        await using var again = await fake.Start();
        fake.Fetched.Should().HaveCount(2, "the next start fetches the pinned file again");
    }

    [Fact]
    public async Task A_package_that_is_not_the_pinned_one_is_not_unpacked()
    {
        fake.Package[^1] ^= 0xFF;

        var start = async () => await fake.Start();

        (await start.Should().ThrowAsync<ScreenStartException>()).WithMessage(DriverStore.FetchFailedSentence);
        fake.Log().Should().BeEmpty();
        Directory.Exists(Path.GetDirectoryName(fake.KeptProgram)!).Should().BeTrue();
        Directory.GetFiles(Path.GetDirectoryName(fake.KeptProgram)!).Should().BeEmpty("nothing is taken out of it, and it is not kept");
    }

    [Fact]
    public async Task A_package_longer_than_the_pinned_one_stops_being_read()
    {
        fake.Package = [.. fake.Package, .. new byte[1024 * 1024]];

        var start = async () => await fake.Start();

        (await start.Should().ThrowAsync<ScreenStartException>()).WithMessage(DriverStore.FetchFailedSentence);
        Directory.GetFiles(Path.GetDirectoryName(fake.KeptProgram)!).Should().BeEmpty();
    }

    [Fact]
    public async Task Telemetry_is_off_at_start()
    {
        await using (await fake.Start())
        {
        }

        var environment = fake.Environment();
        ((string?)environment["CUA_DRIVER_RS_TELEMETRY_ENABLED"]).Should().Be("0");
        ((string?)environment["CUA_TELEMETRY_ENABLED"]).Should().Be("0");
        ((string?)environment["CUA_DRIVER_RS_UPDATE_CHECK"]).Should().Be("0", "the driver never updates itself; the pin moves by a change to this repository");
        fake.Log()[0]["arguments"]!.AsArray().Select(argument => (string?)argument).Should().Equal("mcp");
    }

    [Fact]
    public async Task The_driver_is_given_a_clean_environment()
    {
        Environment.SetEnvironmentVariable("DROVER_SAMPLE_API_KEY", "sample-value-for-this-test");
        Environment.SetEnvironmentVariable("CUA_DRIVER_DANGEROUSLY_BYPASS_APPROVALS", "1");

        try
        {
            await using (await fake.Start())
            {
            }
        }
        finally
        {
            Environment.SetEnvironmentVariable("DROVER_SAMPLE_API_KEY", null);
            Environment.SetEnvironmentVariable("CUA_DRIVER_DANGEROUSLY_BYPASS_APPROVALS", null);
        }

        var given = fake.Environment().Select(variable => variable.Key).ToList();
        given.Should().NotContain("DROVER_SAMPLE_API_KEY", "nothing this app was started with reaches the driver unless it is on the fixed list");
        given.Should().NotContain("CUA_DRIVER_DANGEROUSLY_BYPASS_APPROVALS", "approvals are never bypassed, even when the app's own environment says so");

        // What the stand-in needs to run, and the one variable macOS itself gives every program, are not the app's doing.
        given.Where(name => !name.StartsWith("DOTNET_", StringComparison.Ordinal)
                && !name.StartsWith("FAKE_DRIVER_", StringComparison.Ordinal)
                && name != "__CF_USER_TEXT_ENCODING")
            .Should().BeSubsetOf([.. DriverProcess.Inherited, .. DriverPin.Read().Environment.Keys]);
    }

    [Fact]
    public async Task Each_driver_tool_maps_to_one_screen_call()
    {
        fake.Answers(CuaDriverScreen.ScreenSizeTool, new JsonObject { ["width"] = 1920, ["height"] = 1080 });
        fake.Answers(CuaDriverScreen.ListWindowsTool, Listed());
        fake.Answers(CuaDriverScreen.DesktopStateTool, [], FakeDriver.Png(1280, 720));
        fake.Answers(
            CuaDriverScreen.WindowStateTool,
            new JsonObject
            {
                ["snapshot_id"] = "s1",
                ["tree_markdown"] = "- [3] button Send",
                ["elements"] = new JsonArray(new JsonObject { ["element_index"] = 3, ["is_password"] = false }),
            },
            FakeDriver.Png(800, 600));

        foreach (var tool in (string[])[CuaDriverScreen.ClickTool, CuaDriverScreen.TypeTool, CuaDriverScreen.KeyTool, CuaDriverScreen.ChordTool, CuaDriverScreen.ScrollTool])
        {
            fake.Answers(tool, new JsonObject { ["effect"] = "confirmed" });
        }

        var cancellation = TestContext.Current.CancellationToken;

        await using (var screen = await fake.Start())
        {
            (await screen.Size(cancellation)).Should().Be(new ScreenSize(1920, 1080));
            (await screen.Windows(cancellation)).Should().Equal(
                new ScreenWindow("5151.9", "Sample notes", null, "sample-app-5151"),
                new ScreenWindow(Window, "Sample mail", "Sample inbox", "sample-app-4242"));
            (await screen.Focused(cancellation)).Should().Be(Window, "the window highest in the stack is the one in front");
            (await screen.Capture(null, cancellation)).Should().BeEquivalentTo(new { Width = 1280, Height = 720, Tree = (string?)null });

            var looked = await screen.Capture(Window, cancellation);
            looked.Tree.Should().Be($"{CuaDriverScreen.TreeHeader}\n- [3] button Send");
            (looked.Width, looked.Height).Should().Be((800, 600));

            (await screen.Field(Window, "3", cancellation)).Should().Be(ScreenField.Open);
            (await screen.Click(Window, new ScreenTarget("[3]", null, null), ScreenButton.Left, true, false, cancellation)).Should().Be(ScreenAct.Done);
            (await screen.Click(Window, new ScreenTarget(null, 10, 20), ScreenButton.Right, false, true, cancellation)).Should().Be(ScreenAct.Done);
            (await screen.Type(Window, "3", "Sample words", false, cancellation)).Should().Be(ScreenAct.Done);
            (await screen.Key(Window, ["ctrl", "page_down"], false, cancellation)).Should().Be(ScreenAct.Done);
            (await screen.Key(Window, ["ctrl", "shift"], true, cancellation)).Should().Be(ScreenAct.Done);
            (await screen.Scroll(Window, new ScreenTarget(null, null, null), ScreenDirection.Down, 3, false, cancellation)).Should().Be(ScreenAct.Done);
            await screen.Release(cancellation);
        }

        var calls = fake.Calls();
        calls.Select(call => call.Tool).Should().Equal(
            CuaDriverScreen.ScreenSizeTool,
            CuaDriverScreen.ListWindowsTool,
            CuaDriverScreen.ListWindowsTool,
            CuaDriverScreen.DesktopStateTool,
            CuaDriverScreen.WindowStateTool,
            CuaDriverScreen.WindowStateTool,
            CuaDriverScreen.ClickTool,
            CuaDriverScreen.ClickTool,
            CuaDriverScreen.TypeTool,
            CuaDriverScreen.KeyTool,
            CuaDriverScreen.ChordTool,
            CuaDriverScreen.ScrollTool);

        Json(calls[4].Arguments).Should().Be(
            """{"pid":4242,"window_id":77,"include_screenshot":true,"include_accessibility_tree":true,"tree_format":"markdown","max_image_dimension":1568}"""
                .Replace("1568", ConnectorLimits.MaxPictureSide.ToString(CultureInfo.InvariantCulture), StringComparison.Ordinal));
        Json(calls[5].Arguments).Should().Be("""{"pid":4242,"window_id":77,"include_screenshot":false,"include_accessibility_tree":true,"tree_format":"elements"}""");
        Json(calls[6].Arguments).Should().Be("""{"pid":4242,"window_id":77,"element_token":"s1:3","button":"left","count":2,"delivery_mode":"background"}""");
        Json(calls[7].Arguments).Should().Be("""{"pid":4242,"window_id":77,"x":10,"y":20,"button":"right","count":1,"delivery_mode":"foreground"}""");
        Json(calls[8].Arguments).Should().Be("""{"pid":4242,"window_id":77,"element_token":"s1:3","text":"Sample words"}""");
        Json(calls[9].Arguments).Should().Be("""{"pid":4242,"window_id":77,"key":"pagedown","modifiers":["ctrl"]}""");
        Json(calls[10].Arguments).Should().Be("""{"pid":4242,"window_id":77,"keys":["ctrl","shift"],"delivery_mode":"foreground"}""");
        Json(calls[11].Arguments).Should().Be("""{"pid":4242,"window_id":77,"direction":"down","by":"line","amount":3,"delivery_mode":"background"}""");

        var sent = fake.Sent();
        ((string?)sent[0]["method"]).Should().Be("initialize");
        ((string?)sent[0]["params"]!["protocolVersion"]).Should().Be(DriverProcess.ProtocolVersion);
        ((string?)sent[1]["method"]).Should().Be("notifications/initialized");
        ((string?)fake.Log()[^1]["event"]).Should().Be("ended", "a closed input is how the driver is asked to end");
    }

    [Fact]
    public async Task An_action_that_needs_the_foreground_is_told_as_that()
    {
        fake.Answers(
            CuaDriverScreen.ClickTool,
            new JsonObject { ["effect"] = "refused", ["error"] = new JsonObject { ["code"] = "background_unavailable_occluded", ["hint"] = "Sample hint." } });
        await using var screen = await fake.Start();
        var point = new ScreenTarget(null, 5, 5);

        (await screen.Click(Window, point, ScreenButton.Left, false, false, TestContext.Current.CancellationToken)).Should().Be(ScreenAct.NotInBackground);

        var inFront = async () => await screen.Click(Window, point, ScreenButton.Left, false, true, TestContext.Current.CancellationToken);
        (await inFront.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.NotDoneSentence, "the driver's own words are never passed on");
    }

    [Fact]
    public async Task The_clipboard_is_read_with_its_text_asked_for_and_written_as_text()
    {
        fake.Answers(CuaDriverScreen.ClipboardReadTool, new JsonObject { ["text"] = "Milk and eggs (sample)" });
        fake.Answers(CuaDriverScreen.ClipboardWriteTool, new JsonObject { ["written_type"] = "text" });
        await using var screen = await fake.Start();
        var cancellation = TestContext.Current.CancellationToken;

        (await screen.ReadClipboard(cancellation)).Should().Be("Milk and eggs (sample)");
        await screen.WriteClipboard("Shopping list (sample)", cancellation);

        var calls = fake.Calls();
        calls.Select(call => call.Tool).Should().Equal(CuaDriverScreen.ClipboardReadTool, CuaDriverScreen.ClipboardWriteTool);
        Json(calls[0].Arguments).Should().Be("""{"include_text":true}""");
        Json(calls[1].Arguments).Should().Be("""{"text":"Shopping list (sample)"}""");
    }

    [Fact]
    public async Task A_clipboard_the_driver_cannot_use_is_told_in_this_apps_words()
    {
        fake.Answers(CuaDriverScreen.ClipboardReadTool, new JsonObject { ["message"] = "Sample driver words." }, isError: true);
        fake.Answers(CuaDriverScreen.ClipboardWriteTool, new JsonObject { ["effect"] = "refused" });
        await using var screen = await fake.Start();
        var cancellation = TestContext.Current.CancellationToken;

        var read = async () => await screen.ReadClipboard(cancellation);
        var write = async () => await screen.WriteClipboard("Sample", cancellation);

        (await read.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.ClipboardUnavailableSentence);
        (await write.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.ClipboardUnavailableSentence);
    }

    [Fact]
    public async Task A_password_field_is_secure_and_an_unread_tree_is_unknown()
    {
        var elements = new JsonArray(
            new JsonObject { ["element_index"] = 1, ["is_password"] = false },
            new JsonObject { ["element_index"] = 2, ["is_password"] = true });
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["elements"] = elements.DeepClone() });
        await using var screen = await fake.Start();
        var cancellation = TestContext.Current.CancellationToken;

        (await screen.Field(Window, "1", cancellation)).Should().Be(ScreenField.Open);
        (await screen.Field(Window, "2", cancellation)).Should().Be(ScreenField.Secure);
        (await screen.Field(Window, "9", cancellation)).Should().Be(ScreenField.Unknown, "an element the tree does not hold is not known to be open");
        (await screen.Field(Window, null, cancellation)).Should().Be(ScreenField.Unknown, "the keyboard could be in the password field");

        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["elements"] = new JsonArray(elements[0]!.DeepClone()), ["truncated"] = true });
        (await screen.Field(Window, null, cancellation)).Should().Be(ScreenField.Unknown, "a tree that was cut may hide a password field");

        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["elements"] = new JsonArray(elements[0]!.DeepClone()) });
        (await screen.Field(Window, null, cancellation)).Should().Be(ScreenField.Open);
    }

    [Fact]

    public async Task A_tree_can_be_read_without_a_picture_and_replaces_the_last_element_snapshot()

    {
        fake.Answers(
            CuaDriverScreen.WindowStateTool,
            new JsonObject { ["snapshot_id"] = "pictured", ["tree_markdown"] = "- [1] button Old" },
            FakeDriver.Png(4000, 2000));
        fake.Answers(CuaDriverScreen.ClickTool, new JsonObject { ["effect"] = "confirmed" });
        var converted = 0;
        var made = new ScreenCapture([1, 2, 3], 1000, 500, null);
        await using var screen = await fake.Start(FakeDriver.Plain with
        {
            AsPng = (_, _) =>
            {
                converted++;
                return made;
            },
        });
        var cancellation = TestContext.Current.CancellationToken;

        await screen.Capture(Window, cancellation);
        converted.Should().Be(1);

        fake.Answers(
            CuaDriverScreen.WindowStateTool,
            new JsonObject { ["snapshot_id"] = "tree-only", ["tree_markdown"] = "- [2] button New" });

        (await screen.ReadTree(Window, cancellation)).Should().Be($"{CuaDriverScreen.TreeHeader}\n- [2] button New");
        converted.Should().Be(1, "reading a tree does not process an image");

        await screen.Click(Window, new ScreenTarget("2", null, null), ScreenButton.Left, false, false, cancellation);
        await screen.Click(Window, new ScreenTarget(null, 10, 20), ScreenButton.Left, false, false, cancellation);

        var calls = fake.Calls();
        calls[1].Arguments.Should().HaveCount(5);
        ((int)calls[1].Arguments["pid"]!).Should().Be(4242);
        ((int)calls[1].Arguments["window_id"]!).Should().Be(77);
        ((bool)calls[1].Arguments["include_screenshot"]!).Should().BeFalse();
        ((bool)calls[1].Arguments["include_accessibility_tree"]!).Should().BeTrue();
        ((string?)calls[1].Arguments["tree_format"]).Should().Be("markdown");
        ((string?)calls[2].Arguments["element_token"]).Should().Be("tree-only:2");
        ((double)calls[3].Arguments["x"]!, (double)calls[3].Arguments["y"]!).Should().Be((10, 20),
            "coordinates from a picture before the tree-only read no longer use its scale");
    }

    [Fact]

    public async Task A_failed_tree_read_does_not_return_the_drivers_metadata()

    {
        fake.Answers(
            CuaDriverScreen.WindowStateTool,
            new JsonObject { ["message"] = "Sample private driver metadata." },
            isError: true);
        await using var screen = await fake.Start();

        var read = async () => await screen.ReadTree(Window, TestContext.Current.CancellationToken);

        (await read.Should().ThrowAsync<DriverFailedException>())
            .WithMessage("The screen driver gave no accessibility tree.");
    }

    [Fact]
    public async Task A_missing_tree_does_not_turn_snapshot_metadata_into_screen_text()
    {
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["snapshot_id"] = "sample" });
        await using var screen = await fake.Start();

        (await screen.ReadTree(Window, TestContext.Current.CancellationToken)).Should().BeNull();
    }

    [Fact]
    public async Task A_window_that_runs_as_administrator_is_refused_in_words()
    {
        await using var screen = await fake.Start(FakeDriver.Plain with { Elevated = pid => pid == 4242 });

        var click = async () => await screen.Click(Window, new ScreenTarget(null, 1, 1), ScreenButton.Left, false, false, TestContext.Current.CancellationToken);
        var look = async () => await screen.Capture(Window, TestContext.Current.CancellationToken);

        (await click.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage("That window runs as administrator, so a bot cannot use it.");
        (await look.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(ScreenPlatform.ElevatedSentence);
        fake.Calls().Should().BeEmpty("the driver is asked nothing about that window");
    }

    [Fact]
    public async Task An_element_from_an_earlier_look_is_refused()
    {
        await using var screen = await fake.Start();

        var click = async () => await screen.Click(Window, new ScreenTarget("3", null, null), ScreenButton.Left, false, false, TestContext.Current.CancellationToken);

        (await click.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.StaleElementSentence);
        fake.Calls().Should().BeEmpty();
    }

    [Fact]
    public async Task What_the_driver_writes_is_cut_to_a_bound_and_never_followed()
    {
        var listed = Listed();
        listed["windows"]![0]!["title"] = new string('t', 5000);
        listed["windows"]![0]!["app_name"] = $"Sample\u0007 mail {new string('n', 500)}";
        fake.Answers(CuaDriverScreen.ListWindowsTool, listed);
        fake.Answers(
            CuaDriverScreen.WindowStateTool,
            new JsonObject { ["snapshot_id"] = "s1", ["tree_markdown"] = new string('x', ScreenJobs.MaxTreeCharacters + 5000) },
            FakeDriver.Png(4000, 2000));
        fake.Misbehaves(CuaDriverScreen.ClickTool, "@noise");
        var made = new ScreenCapture([1, 2, 3], 1000, 500, null);
        await using var screen = await fake.Start(FakeDriver.Plain with { AsPng = (_, side) => side == ConnectorLimits.MaxPictureSide ? made : null });
        var cancellation = TestContext.Current.CancellationToken;

        var window = (await screen.Windows(cancellation))[0];
        window.Title.Should().HaveLength(CuaDriverScreen.MaxTitleCharacters);
        window.App.Should().HaveLength(ScreenJobs.MaxNameCharacters).And.StartWith("Sample mail", "control characters are taken out");

        var looked = await screen.Capture(Window, cancellation);
        looked.Tree.Should().HaveLength(CuaDriverScreen.TreeHeader.Length + 1 + ScreenJobs.MaxTreeCharacters);
        (looked.Picture, looked.Width, looked.Height).Should().Be((made.Picture, 1000, 500), "a picture larger than may be sent is made smaller here");

        (await screen.Click(Window, new ScreenTarget(null, 10, 20), ScreenButton.Left, false, false, cancellation))
            .Should().Be(ScreenAct.Done, "a line that is not an answer is dropped, whatever it says");
        var click = fake.Calls()[^1].Arguments;
        ((double)click["x"]!, (double)click["y"]!).Should().Be((40, 80), "a point of the smaller picture is a point of the driver's own");
    }

    [Fact]
    public async Task A_look_asks_the_driver_for_the_side_it_wants()
    {
        fake.Answers(CuaDriverScreen.DesktopStateTool, [], FakeDriver.Png(512, 288));
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["snapshot_id"] = "s1", ["tree_markdown"] = "- [1] button Send" }, FakeDriver.Png(640, 320));
        fake.Answers(CuaDriverScreen.ClickTool, new JsonObject { ["effect"] = "confirmed" });
        await using var screen = await fake.Start();
        var cancellation = TestContext.Current.CancellationToken;

        var display = await screen.Capture(null, new ScreenPictureAsk(512, null), cancellation);
        var window = await screen.Capture(Window, new ScreenPictureAsk(640, null), cancellation);
        await screen.Click(Window, new ScreenTarget(null, 10, 20), ScreenButton.Left, false, false, cancellation);
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["snapshot_id"] = "s2" }, FakeDriver.Png(256, 128));
        await screen.Capture(Window, new ScreenPictureAsk(1, null), cancellation);

        (display.Width, display.Height, display.MediaType).Should().Be((512, 288, PictureFormat.Png));
        (window.Width, window.Height, window.MediaType).Should().Be((640, 320, PictureFormat.Png));
        window.Picture.Should().Equal(FakeDriver.Png(640, 320), "a picture the driver made at the side asked for is sent as it came");
        var calls = fake.Calls();
        ((int)calls[0].Arguments["max_image_dimension"]!).Should().Be(512);
        ((int)calls[1].Arguments["max_image_dimension"]!).Should().Be(640);
        ((double)calls[2].Arguments["x"]!, (double)calls[2].Arguments["y"]!).Should().Be((10, 20), "the driver's picture was the one sent");
        ((int)calls[3].Arguments["max_image_dimension"]!).Should().Be(ConnectorLimits.MinPictureSide, "no side below the least is asked of the driver");
    }

    [Fact]
    public async Task A_point_of_a_picture_made_smaller_here_is_a_point_of_the_drivers_own()
    {
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["snapshot_id"] = "s1", ["tree_markdown"] = "- [1] button Send" }, FakeDriver.Png(2560, 1280));
        fake.Answers(CuaDriverScreen.ClickTool, new JsonObject { ["effect"] = "confirmed" });
        List<int> sides = [];
        await using var screen = await fake.Start(FakeDriver.Plain with
        {
            AsPng = (_, side) =>
            {
                sides.Add(side);
                return new ScreenCapture(FakeDriver.Png(side, side / 2), side, side / 2, null);
            },
        });
        var cancellation = TestContext.Current.CancellationToken;

        var looked = await screen.Capture(Window, new ScreenPictureAsk(640, null), cancellation);
        await screen.Click(Window, new ScreenTarget(null, 10, 20), ScreenButton.Left, false, false, cancellation);

        sides.Should().Equal(640);
        (looked.Width, looked.Height).Should().Be((640, 320), "a driver that sent more than was asked has its picture made smaller here");
        var click = fake.Calls()[^1].Arguments;
        ((double)click["x"]!, (double)click["y"]!).Should().Be((40, 80), "a point of the smaller picture is a point of the driver's own");
    }

    [Fact]
    public async Task A_jpeg_comes_back_when_asked_and_the_png_when_none_can_be_made()
    {
        byte[] jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 0, 16, 1, 2, 3];
        fake.Answers(CuaDriverScreen.WindowStateTool, new JsonObject { ["snapshot_id"] = "s1", ["tree_markdown"] = "- [1] button Send" }, FakeDriver.Png(640, 320));
        fake.Answers(CuaDriverScreen.ClickTool, new JsonObject { ["effect"] = "confirmed" });
        List<(int Side, int Quality)> asked = [];
        ScreenCapture? made = new(jpeg, 640, 320, null);
        await using var screen = await fake.Start(FakeDriver.Plain with
        {
            AsJpeg = (_, side, quality) =>
            {
                asked.Add((side, quality));
                return made;
            },
        });
        var cancellation = TestContext.Current.CancellationToken;

        var plain = await screen.Capture(Window, new ScreenPictureAsk(640, null), cancellation);
        var small = await screen.Capture(Window, new ScreenPictureAsk(640, 70), cancellation);
        made = null;
        var unmade = await screen.Capture(Window, new ScreenPictureAsk(640, 70), cancellation);
        made = new ScreenCapture(jpeg, 600, 300, null);
        var misSized = await screen.Capture(Window, new ScreenPictureAsk(640, 70), cancellation);
        made = new ScreenCapture(FakeDriver.Png(640, 320), 640, 320, null);
        var notJpeg = await screen.Capture(Window, new ScreenPictureAsk(640, 70), cancellation);

        asked.Should().Equal([(640, 70), (640, 70), (640, 70), (640, 70)], "the plain look asked for no JPEG");
        plain.MediaType.Should().Be(PictureFormat.Png, "no JPEG is made unless one is asked for");
        plain.Picture.Should().Equal(FakeDriver.Png(640, 320));
        small.MediaType.Should().Be(PictureFormat.Jpeg);
        small.Picture.Should().Equal(jpeg);
        (small.Width, small.Height, small.Tree).Should().Be((640, 320, $"{CuaDriverScreen.TreeHeader}\n- [1] button Send"));

        foreach (var fallback in new[] { unmade, misSized, notJpeg })
        {
            fallback.MediaType.Should().Be(PictureFormat.Png, "a look never fails for its encoding");
            fallback.Picture.Should().Equal(FakeDriver.Png(640, 320));
            (fallback.Width, fallback.Height).Should().Be((640, 320));
        }
    }

    [Fact]
    public async Task A_line_longer_than_is_taken_ends_the_driver()
    {
        fake.Misbehaves(CuaDriverScreen.ScrollTool, "@too-long");
        await using var screen = await fake.Start();
        var cancellation = TestContext.Current.CancellationToken;

        var scroll = async () => await screen.Scroll(Window, new ScreenTarget(null, null, null), ScreenDirection.Up, 1, false, cancellation);
        await scroll.Should().ThrowAsync<DriverFailedException>();

        var size = async () => await screen.Size(cancellation);
        await size.Should().ThrowAsync<DriverFailedException>("nothing more is asked of a driver that was ended");
    }

    [Fact]
    public async Task A_stopped_action_tells_the_driver_it_is_cancelled()
    {
        fake.Misbehaves(CuaDriverScreen.TypeTool, "@silent");
        using var stopped = CancellationTokenSource.CreateLinkedTokenSource(TestContext.Current.CancellationToken);

        await using (var screen = await fake.Start())
        {
            var typing = screen.Type(Window, null, "Sample words", false, stopped.Token);
            await WaitFor(() => fake.Calls().Count == 1);
            await stopped.CancelAsync();

            var typed = async () => await typing;
            await typed.Should().ThrowAsync<OperationCanceledException>();

            // A flushed pipe does not mean the child has logged the message. Disposal can end it first.
            await WaitFor(() => fake.Sent().Any(message => (string?)message["method"] == "notifications/cancelled"));
        }

        var cancelled = fake.Sent().Single(message => (string?)message["method"] == "notifications/cancelled");
        var call = fake.Sent().Single(message => (string?)message["method"] == "tools/call");
        ((long)cancelled["params"]!["requestId"]!).Should().Be((long)call["id"]!);
    }

    [Fact]
    public async Task Closing_the_app_ends_the_driver_at_once()
    {
        fake.Misbehaves(CuaDriverScreen.TypeTool, "@silent");
        var screen = await fake.Start();
        var typing = screen.Type(Window, null, "Sample words", false, TestContext.Current.CancellationToken);
        await WaitFor(() => fake.Calls().Count == 1);

        new DesktopScreenEnd(screen).Dispose();

        var typed = async () => await typing;
        await typed.Should().ThrowAsync<DriverFailedException>("an action that was waiting is not left waiting");
        var size = async () => await screen.Size(TestContext.Current.CancellationToken);
        await size.Should().ThrowAsync<DriverFailedException>();
    }

    [Fact]
    public async Task A_key_the_driver_has_no_name_for_is_refused()
    {
        await using var screen = await fake.Start();

        var press = async () => await screen.Key(Window, ["caps_lock"], false, TestContext.Current.CancellationToken);

        (await press.Should().ThrowAsync<ConnectorRefusedException>()).WithMessage(CuaDriverScreen.UnknownKeySentence);
        fake.Calls().Should().BeEmpty();
    }

    [Fact]
    public async Task Esc_is_registered_only_while_the_source_is_told_to_hold_it()
    {
        var key = new SampleStopKey { Works = true };
        var source = fake.Source(stopKey: key);
        var stops = 0;

        source.EscStops.Should().BeTrue();
        var screen = (CuaDriverScreen)await source.Start(() => stops++, TestContext.Current.CancellationToken);
        key.Held.Should().BeEmpty("starting the screen holds no key; a bot does not have it yet");

        source.Hold(true);
        key.Pressed!();
        stops.Should().Be(1);
        source.Hold(false);
        source.Hold(true);
        await screen.DisposeAsync();

        key.Held.Should().Equal([true, false, true, false], "the key is let go when the screen is let go");
        fake.Source().EscStops.Should().BeFalse("a system with no stop key names Pause only");
    }

    [Theory]
    [InlineData("windows", 1, @"C:\Users\sample\AppData\Local\Drover\Screen\driver\0.73.1", true, ScreenReadiness.Ready)]
    [InlineData("windows", 0, @"C:\Users\sample\AppData\Local\Drover\Screen\driver\0.73.1", true, ScreenReadiness.NoDesktopSession)]
    [InlineData("windows", 1, @"C:\Program Files\WindowsApps\Sample.Drover_1.0.0.0_x64\driver\0.73.1", true, ScreenReadiness.ProtectedFolder)]
    [InlineData("windows", 1, @"C:\Users\sample\AppData\Local\Microsoft\windowsapps\driver", true, ScreenReadiness.ProtectedFolder)]
    [InlineData("windows", 1, @"C:\Users\sample\driver", false, ScreenReadiness.NotInThisBuild)]
    [InlineData("macos", 1, "/Users/sample/Library/Drover/Screen/driver", true, ScreenReadiness.NotInThisBuild)]
    [InlineData("linux", 1, "/home/sample/.local/share/Drover/Screen/driver", false, ScreenReadiness.NotInThisBuild)]
    public async Task The_system_says_whether_the_screen_can_be_offered(string system, int session, string folder, bool hasDriver, ScreenReadiness expected)
    {
        var source = fake.Source(facts: () => new ScreenFacts(system, session, folder, hasDriver));

        var report = await source.Check(TestContext.Current.CancellationToken);

        report.Readiness.Should().Be(expected);
        report.Checks.Select(check => check.Kind).Should().Equal(
            expected is ScreenReadiness.NotInThisBuild ? [] : [ScreenCheckKind.WindowsSession, ScreenCheckKind.DriverFolder],
            "Windows has two conditions of its own, and each is a line; Linux's are in ScreenPlatformTests");
        fake.Fetched.Should().BeEmpty("asking whether the screen can be offered fetches and starts nothing");
        fake.Log().Should().BeEmpty();
    }

    public void Dispose() => fake.Dispose();

    #endregion

    #region Private Methods

    private static JsonObject Listed() => new()
    {
        ["windows"] = new JsonArray(
            new JsonObject { ["window_id"] = 9, ["pid"] = 5151, ["app_name"] = "Sample notes", ["title"] = "", ["z_index"] = 1 },
            new JsonObject { ["window_id"] = 77, ["pid"] = 4242, ["app_name"] = "Sample mail", ["title"] = "Sample inbox", ["z_index"] = 4 },
            new JsonObject { ["window_id"] = 12, ["pid"] = 6161, ["app_name"] = "Sample music", ["title"] = "Sample album", ["minimized"] = true },
            new JsonObject { ["window_id"] = "not a number", ["pid"] = 7171, ["app_name"] = "Sample files" }),
    };

    private static string Json(JsonObject arguments) => arguments.ToJsonString();

    private static async Task WaitFor(Func<bool> met)
    {
        for (var tries = 0; tries < 500 && !met(); tries++)
        {
            await Task.Delay(TimeSpan.FromMilliseconds(20), TestContext.Current.CancellationToken);
        }

        met().Should().BeTrue();
    }

    #endregion

    #region Nested Types

    /// <summary>Lets a screen go the way the desktop app does when it closes: as a plain disposable, with no wait.</summary>
    private sealed class DesktopScreenEnd(IScreen screen) : IDisposable
    {
        #region Interface Implementations

        public void Dispose() => ((IDisposable)screen).Dispose();

        #endregion
    }

    private sealed class SampleStopKey : IStopKey
    {
        #region Properties

        public List<bool> Held { get; } = [];

        #endregion

        #region Interface Implementations

        public bool Works { get; init; }

        public Action? Pressed { get; set; }

        public void Hold(bool held) => Held.Add(held);

        public void Dispose() => Held.Clear();

        #endregion
    }

    #endregion
}
