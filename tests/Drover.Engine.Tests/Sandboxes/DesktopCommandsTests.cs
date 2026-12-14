namespace Drover.Engine.Tests.Sandboxes;

/// <summary>
/// The commands behind the computer tools are programs and their arguments, never a shell line with a model's text in
/// it: coordinates are checked against the fixed screen, keys come from a fixed list, and typed text is one argument.
/// </summary>
public sealed class DesktopCommandsTests
{
    #region Arguments, Never A Shell

    [Fact]
    public void A_click_moves_and_clicks_in_one_xdotool_run()
    {
        var command = DesktopCommands.Click(10, 20, MouseButton.Left, twice: false);

        command.Program.Should().Be("xdotool");
        command.Arguments.Should().Equal("mousemove", "10", "20", "click", "1");
        command.Environment.Should().Contain("DISPLAY", ":0");
    }

    [Theory]
    [InlineData(MouseButton.Right, false, new[] { "mousemove", "1023", "767", "click", "3" })]
    [InlineData(MouseButton.Middle, false, new[] { "mousemove", "0", "0", "click", "2" })]
    [InlineData(MouseButton.Left, true, new[] { "mousemove", "512", "384", "click", "--repeat", "2", "1" })]
    public void Each_button_and_a_double_click_have_their_own_arguments(MouseButton button, bool twice, string[] expected)
    {
        var (x, y) = (int.Parse(expected[1], CultureInfo.InvariantCulture), int.Parse(expected[2], CultureInfo.InvariantCulture));

        DesktopCommands.Click(x, y, button, twice).Arguments.Should().Equal(expected);
    }

    [Theory]
    [InlineData("hello; rm -rf / && echo $(id)")]
    [InlineData("--window 1 'quoted' \"double\" `tick`")]
    [InlineData("line one\nline two\tafter a tab")]
    public void Typed_text_is_one_argument_after_the_end_of_options_however_it_looks(string text)
    {
        var command = DesktopCommands.Type(text);

        command.Program.Should().Be("xdotool");
        command.Arguments.Should().Equal("type", "--delay", "12", "--", text);
    }

    [Theory]
    [InlineData("")]
    [InlineData("bell\u0007")]
    [InlineData("escape\u001b[2J")]
    public void Text_that_is_empty_or_holds_control_characters_is_refused(string text)
    {
        var typing = () => DesktopCommands.Type(text);

        typing.Should().Throw<BuiltinToolException>();
    }

    [Fact]
    public void Text_longer_than_the_limit_is_refused()
    {
        var typing = () => DesktopCommands.Type(new string('a', DesktopCommands.MaxTypedCharacters + 1));

        typing.Should().Throw<BuiltinToolException>().WithMessage($"*{DesktopCommands.MaxTypedCharacters}*");
    }

    [Fact]
    public void A_persons_own_computer_takes_the_same_key_names()
    {
        ScreenKeys.Names.Should().BeEquivalentTo(
            DesktopCommands.KeyNames,
            "the computer checks a local.key job against the list the server checked the call against");
    }

    [Fact]
    public void Starting_the_display_holds_nothing_but_drovers_own_text()
    {
        var start = DesktopCommands.StartDisplay();

        start.Program.Should().Be("/bin/bash");
        start.Arguments[^1].Should().Contain("Xvfb :0 -ac -screen 0 1024x768x24").And.Contain("startxfce4").And.Contain("xdpyinfo -display :0");
        DesktopCommands.StartDisplay().Should().BeEquivalentTo(start, "nothing a caller passes can change it");
    }

    [Fact]
    public void The_display_checks_for_all_screen_tools_before_starting()
    {
        var script = DesktopCommands.StartDisplay().Arguments[^1];

        script.Should().Contain("""
            for desktop_tool in Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep; do
              command -v "$desktop_tool" >/dev/null 2>&1 || exit 5
            done
            if ! xdpyinfo -display :0
            """);
    }

    [Fact]
    public void A_session_that_has_been_up_a_while_is_not_waited_for_or_refused_while_a_part_of_it_restarts()
    {
        var script = DesktopCommands.StartDisplay().Arguments[^1];

        script.Should().Contain("""[ "${session_age:-0}" -ge 90 ] && exit 0""", "a screenshot every two seconds cannot wait a minute for a window manager");
        script.IndexOf("pgrep -x xfce4-session >/dev/null && exit 0", StringComparison.Ordinal)
            .Should().BeGreaterThan(script.IndexOf("seq 1 120", StringComparison.Ordinal), "a session that came up without its desktop still has a screen");
        script.TrimEnd().Should().EndWith("exit 4", "no session at all is still a failure");
    }

    [Fact]
    public void A_display_lock_left_by_a_display_that_is_gone_is_removed_before_a_new_one_starts()
    {
        var script = DesktopCommands.StartDisplay().Arguments[^1];

        var removal = script.IndexOf("pgrep -x Xvfb >/dev/null || rm -f /tmp/.X0-lock /tmp/.X11-unix/X0", StringComparison.Ordinal);
        removal.Should().BeGreaterThan(-1, "a sandbox resumed from disk keeps the lock of a display it no longer runs");
        removal.Should().BeLessThan(script.IndexOf("setsid -f Xvfb", StringComparison.Ordinal), "the lock is cleared before the display is started");
    }

    [Fact]
    public void Every_screen_use_keeps_the_browser_on_the_login_relay_when_the_proxy_has_a_login()
    {
        var script = DesktopCommands.StartDisplay().Arguments[^1];
        var relay = "export HTTPS_PROXY=http://127.0.0.1:3128";

        script.Should().Contain("http://*:*@*)", "a proxy without a login needs no relay")
            .And.Contain(relay)
            .And.NotContain("if (exec 3<>/dev/tcp/127.0.0.1:3128)",
                "a failed relay must leave Firefox at loopback instead of exposing the upstream login prompt");
        script.IndexOf(relay, StringComparison.Ordinal)
            .Should().BeLessThan(script.IndexOf("session_running && exit 0", StringComparison.Ordinal),
                "a healthy desktop still restarts a relay that died")
            .And.BeLessThan(script.IndexOf("setsid -f startxfce4", StringComparison.Ordinal),
                "the session and every browser it starts inherit the relay");
        script.Should().Contain("import asyncio").And.Contain("\nRELAY\n", "the relay's code is passed whole, with nothing a model wrote in it");
    }

    [Fact]
    public void The_desktop_image_never_gives_firefox_the_proxy_login()
    {
        var dockerfile = File.ReadAllText(Path.Combine(RepositoryRoot(), "sandbox-images", "desktop", "Dockerfile"));

        dockerfile.Should().Contain("'    relay=http://127.0.0.1:3128'")
            .And.Contain("'    export HTTPS_PROXY=$relay HTTP_PROXY=$relay https_proxy=$relay http_proxy=$relay'")
            .And.NotContain("'    if (exec 3<>/dev/tcp/127.0.0.1/3128)",
                "Firefox must fail locally when the relay is down instead of showing Drover's proxy login");
    }

    [Fact]
    public void A_desktop_started_by_another_version_of_the_script_is_started_again()
    {
        var script = DesktopCommands.StartDisplay().Arguments[^1];
        var version = script.Split('\n').Single(line => line.StartsWith("desktop_version=", StringComparison.Ordinal))["desktop_version=".Length..];

        version.Should().MatchRegex("^[0-9A-F]{16}$", "the version is the script's own hash");
        script.Should().Contain("""[ "$(cat /tmp/.drover-desktop 2>/dev/null)" != "$desktop_version" ] && pgrep -x xfce4-session""")
            .And.Contain("pkill -s \"$session_id\"");
        script.IndexOf("pkill -s", StringComparison.Ordinal).Should().BeLessThan(script.IndexOf("session_running && exit 0", StringComparison.Ordinal), "an old session is ended before a running one counts");
        script.IndexOf("""printf '%s' "$desktop_version" > /tmp/.drover-desktop""", StringComparison.Ordinal)
            .Should().BeLessThan(script.IndexOf("setsid -f startxfce4", StringComparison.Ordinal), "the session it starts is marked with this version");
    }

    [Fact]
    public async Task The_login_relay_adds_the_proxy_login_a_browser_leaves_out()
    {
        var cancel = TestContext.Current.CancellationToken;
        using var upstream = new TcpListener(IPAddress.Loopback, 0);
        upstream.Start();
        var relayPort = FreePort();
        using var relay = StartRelay($"http://sbx-1:to%3Aken@127.0.0.1:{((IPEndPoint)upstream.LocalEndpoint).Port}", relayPort);

        {
            using var browser = await Connect(relayPort, cancel);
            var toRelay = browser.GetStream();
            await toRelay.WriteAsync("CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\nProxy-Connection: keep-alive\r\n\r\n"u8.ToArray(), cancel);
            using var proxy = await upstream.AcceptTcpClientAsync(cancel);
            var toProxy = proxy.GetStream();

            var asked = await ReadHead(toProxy, cancel);
            asked.Should().StartWith("CONNECT example.com:443 HTTP/1.1\r\n")
                .And.Contain($"Proxy-Authorization: Basic {Convert.ToBase64String("sbx-1:to:ken"u8)}\r\n")
                .And.NotContain("Proxy-Connection");

            await toProxy.WriteAsync("HTTP/1.1 200 Connection established\r\n\r\n"u8.ToArray(), cancel);
            (await ReadHead(toRelay, cancel)).Should().StartWith("HTTP/1.1 200", "the tunnel's answer and everything after it pass through");
        }
    }

    [Fact]
    public void Passwords_go_to_stdin_and_cannot_submit_the_remote_prompt()
    {
        var password = Guid.NewGuid().ToString("N");
        var command = DesktopCommands.TypePassword(password);
        command.Arguments.Should().Equal("type", "--clearmodifiers", "--delay", "12", "--file", "-");
        Encoding.UTF8.GetString(command.StandardInput!.Value.Span).Should().Be(password);
        command.ToString().Should().NotContain(password);

        var withEnter = () => DesktopCommands.TypePassword($"{password}\n");
        withEnter.Should().Throw<BuiltinToolException>();
    }

    [Fact]
    public void Opening_a_terminal_launches_a_detached_program_on_the_sandbox_display()
    {
        var command = DesktopCommands.OpenTerminal();
        command.Program.Should().Be("/bin/bash");
        command.Environment["DISPLAY"].Should().Be(":0");
        command.Arguments[^1].Should().Contain("setsid -f").And.Contain("xfce4-terminal");
    }

    [Fact]
    public void A_screenshot_and_its_removal_name_only_the_file()
    {
        DesktopCommands.Screenshot("/tmp/drover-screen-x.png").Arguments.Should().Equal("--pointer", "/tmp/drover-screen-x.png");
        DesktopCommands.Remove("/tmp/drover-screen-x.png").Arguments.Should().Equal("-f", "--", "/tmp/drover-screen-x.png");
    }

    #endregion

    #region The Pointer

    [Theory]
    [InlineData(MouseButton.Left, "1")]
    [InlineData(MouseButton.Right, "3")]
    [InlineData(MouseButton.Middle, "2")]
    public void A_press_moves_to_the_point_and_holds_the_button_down_in_one_xdotool_run(MouseButton button,
        string number)
    {
        var command = DesktopCommands.MouseDown(10, 20, button);

        command.Program.Should().Be("xdotool");
        command.Arguments.Should().Equal("mousemove", "10", "20", "mousedown", number);
        command.Environment.Should().Contain("DISPLAY", ":0");
    }

    [Fact]
    public void A_move_only_moves_the_pointer()
    {
        DesktopCommands.MouseMove(300, 400).Arguments.Should().Equal("mousemove", "300", "400");
    }

    [Fact]
    public void A_release_lets_go_of_the_button_where_the_pointer_is_or_at_a_point_when_one_is_given()
    {
        DesktopCommands.MouseUp(MouseButton.Right, null, null).Arguments.Should().Equal("mouseup", "3");
        DesktopCommands.MouseUp(MouseButton.Left, 7, 8).Arguments.Should().Equal("mousemove", "7", "8", "mouseup", "1");
    }

    [Fact]
    public void Letting_go_of_every_held_button_is_one_run_with_a_short_time_limit()
    {
        var command = DesktopCommands.Release([MouseButton.Left, MouseButton.Middle]);

        command.Arguments.Should().Equal("mouseup", "1", "mouseup", "2");
        command.Timeout.Should().BeLessThanOrEqualTo(TimeSpan.FromSeconds(10));
    }

    [Fact]
    public void A_release_of_no_button_is_refused()
    {
        ((Func<CommandRequest>)(() => DesktopCommands.Release([]))).Should().Throw<BuiltinToolException>();
    }

    [Fact]
    public void A_drag_presses_moves_along_a_bounded_line_and_releases_in_one_run()
    {
        var command = DesktopCommands.Drag(100, 200, 500, 600, MouseButton.Left);

        command.Program.Should().Be("xdotool");
        command.Arguments.Take(5).Should().Equal("mousemove", "100", "200", "mousedown", "1");
        command.Arguments.TakeLast(2).Should().Equal("mouseup", "1");
        command.Arguments.Skip(5).Where(argument => argument == "mousemove")
            .Should().HaveCount(DesktopCommands.DragSteps + 1);
        command.Arguments.Skip(5).Where(argument => argument == "mousemove")
            .Should().HaveCount(9, "eight points on the way and one at the end, whatever the constant says");
        command.Arguments.Should().ContainInOrder("mousemove", "500", "600", "sleep", "mouseup");
        command.Arguments.Count(argument => argument == "mousedown").Should().Be(1);
        command.Arguments.Count(argument => argument == "mouseup").Should().Be(1);
    }

    [Fact]
    public void A_drag_goes_through_evenly_spaced_points_that_are_all_on_the_screen()
    {
        var command = DesktopCommands.Drag(0, 767, 1023, 0, MouseButton.Left);

        var points = command.Arguments
            .Select((argument, index) => (argument, index))
            .Where(item => item.argument == "mousemove")
            .Select(item => (X: int.Parse(command.Arguments[item.index + 1], CultureInfo.InvariantCulture),
                Y: int.Parse(command.Arguments[item.index + 2], CultureInfo.InvariantCulture)))
            .ToList();

        points.Should().HaveCount(DesktopCommands.DragSteps + 2);
        points.Should().OnlyContain(point => point.X >= 0 && point.X < DesktopCommands.ScreenWidth && point.Y >= 0
            && point.Y < DesktopCommands.ScreenHeight);
        points[0].Should().Be((0, 767));
        points[^1].Should().Be((1023, 0));
        points.Select(point => point.X).Should().BeInAscendingOrder();
        points.Select(point => point.Y).Should().BeInDescendingOrder();
        points.Should().HaveCount(10, "the press, eight points on the way, and the end");
        points.Should().OnlyHaveUniqueItems("no point on the way repeats another");

        for (var step = 0; step < points.Count; step++)
        {
            // Each point is within a pixel of where an equal share of the way falls on the straight line.
            var share = step / 9.0;
            points[step].X.Should().BeCloseTo((int)Math.Round(1023 * share), 1);
            points[step].Y.Should().BeCloseTo((int)Math.Round(767 - (767 * share)), 1);
        }
    }

    [Fact]
    public void A_drag_has_time_to_finish_within_its_command_limit()
    {
        var command = DesktopCommands.Drag(0, 0, 1023, 767, MouseButton.Left);

        command.Timeout.Should().BeLessThanOrEqualTo(TimeSpan.FromSeconds(30));
    }

    [Theory]
    [InlineData(-1, 0)]
    [InlineData(0, -1)]
    [InlineData(1024, 0)]
    [InlineData(0, 768)]
    public void A_pointer_point_off_the_screen_is_refused_in_a_plain_sentence(int x, int y)
    {
        ((Func<CommandRequest>)(() => DesktopCommands.MouseDown(x, y, MouseButton.Left)))
            .Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
        ((Func<CommandRequest>)(() => DesktopCommands.MouseMove(x, y)))
            .Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
        ((Func<CommandRequest>)(() => DesktopCommands.MouseUp(MouseButton.Left, x, y)))
            .Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
        ((Func<CommandRequest>)(() => DesktopCommands.Drag(x, y, 5, 5, MouseButton.Left)))
            .Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
        ((Func<CommandRequest>)(() => DesktopCommands.Drag(5, 5, x, y, MouseButton.Left)))
            .Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
    }

    [Fact]
    public void A_release_with_half_a_point_is_refused()
    {
        ((Func<CommandRequest>)(() => DesktopCommands.MouseUp(MouseButton.Left, 10, null)))
            .Should().Throw<BuiltinToolException>();
    }

    #endregion

    #region Keys

    [Fact]
    public void Keys_pressed_together_become_one_chord_of_key_symbols()
    {
        DesktopCommands.Key(["ctrl", "L"]).Arguments.Should().Equal("key", "Control_L+l");
        DesktopCommands.Key(["Enter"]).Arguments.Should().Equal("key", "Return");
        DesktopCommands.Key(["shift", "alt", "f4"]).Arguments.Should().Equal("key", "Shift_L+Alt_L+F4");
    }

    [Theory]
    [InlineData("Return; reboot")]
    [InlineData("ctrl+alt")]
    [InlineData("XF86PowerOff")]
    [InlineData("--clearmodifiers")]
    [InlineData("é")]
    public void A_key_name_not_on_the_list_is_refused(string name)
    {
        var pressing = () => DesktopCommands.Key(["ctrl", name]);

        pressing.Should().Throw<BuiltinToolException>().WithMessage("There is no key named*");
    }

    [Fact]
    public void No_keys_or_too_many_at_once_are_refused()
    {
        ((Func<CommandRequest>)(() => DesktopCommands.Key([]))).Should().Throw<BuiltinToolException>();
        ((Func<CommandRequest>)(() => DesktopCommands.Key(["a", "b", "c", "d", "e", "f"]))).Should().Throw<BuiltinToolException>();
    }

    #endregion

    #region The Screen

    [Theory]
    [InlineData(-1, 0)]
    [InlineData(0, -1)]
    [InlineData(1024, 0)]
    [InlineData(0, 768)]
    [InlineData(5000, 5000)]
    public void A_point_off_the_screen_is_refused(int x, int y)
    {
        ((Func<CommandRequest>)(() => DesktopCommands.Click(x, y, MouseButton.Left, false))).Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
        ((Func<CommandRequest>)(() => DesktopCommands.Scroll(ScrollDirection.Down, 1, x, y))).Should().Throw<BuiltinToolException>().WithMessage("*off the screen*");
    }

    [Fact]
    public void Scrolling_clicks_the_wheel_at_a_point_or_where_the_pointer_is()
    {
        DesktopCommands.Scroll(ScrollDirection.Up, 3, null, null).Arguments.Should().Equal("click", "--repeat", "3", "4");
        DesktopCommands.Scroll(ScrollDirection.Down, 2, 100, 200).Arguments.Should().Equal("mousemove", "100", "200", "click", "--repeat", "2", "5");
    }

    [Theory]
    [InlineData(0, null, null)]
    [InlineData(21, null, null)]
    [InlineData(3, 10, null)]
    public void A_scroll_with_a_wrong_amount_or_half_a_point_is_refused(int amount, int? x, int? y)
    {
        ((Func<CommandRequest>)(() => DesktopCommands.Scroll(ScrollDirection.Down, amount, x, y))).Should().Throw<BuiltinToolException>();
    }

    [Fact]
    public void The_size_of_a_png_is_read_from_its_header_and_anything_else_is_not_a_png()
    {
        DesktopCommands.ReadPngSize(TestPng.Make(1024, 768)).Should().Be((1024, 768));
        DesktopCommands.ReadPngSize("not a picture at all, just text"u8).Should().BeNull();
        DesktopCommands.ReadPngSize(TestPng.Make(1024, 768).AsSpan(0, 20)).Should().BeNull();
    }

    #endregion

    #region Private Methods

    private static string RepositoryRoot()
    {
        var folder = new DirectoryInfo(AppContext.BaseDirectory);

        while (folder is not null && !File.Exists(Path.Combine(folder.FullName, "Drover.slnx")))
        {
            folder = folder.Parent;
        }

        return folder?.FullName ?? throw new InvalidOperationException("The repository root was not found above the test binaries.");
    }

    private static int FreePort()
    {
        using var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();

        return ((IPEndPoint)probe.LocalEndpoint).Port;
    }

    // The relay is Python that runs inside a sandbox, and only Python running it shows that it adds the login.
#pragma warning disable RS0030
    private static Stop StartRelay(string upstream, int port)
    {
        var start = new ProcessStartInfo("python3", ["-c", DesktopCommands.ProxyLoginRelay]) { RedirectStandardError = true };
        start.Environment["DROVER_UPSTREAM_PROXY"] = upstream;
        start.Environment["DROVER_RELAY_PORT"] = port.ToString(CultureInfo.InvariantCulture);
        var relay = Process.Start(start)!;

        return new Stop(() =>
        {
            relay.Kill();
            relay.Dispose();
        });
    }
#pragma warning restore RS0030

    private static async Task<TcpClient> Connect(int port, CancellationToken cancellationToken)
    {
        SocketException? refused = null;

        for (var attempt = 0; attempt < 100; attempt++)
        {
            TcpClient client = new();
            refused = await TryConnect(client, port, cancellationToken);

            if (refused is null)
            {
                return client;
            }

            client.Dispose();
            await Task.Delay(TimeSpan.FromMilliseconds(100), cancellationToken);
        }

        throw new InvalidOperationException("The relay never listened.", refused);
    }

    private static async Task<SocketException?> TryConnect(TcpClient client, int port, CancellationToken cancellationToken)
    {
        try
        {
            await client.ConnectAsync(IPAddress.Loopback, port, cancellationToken);

            return null;
        }
        catch (SocketException refused)
        {
            return refused;
        }
    }

    private static async Task<string> ReadHead(NetworkStream stream, CancellationToken cancellationToken)
    {
        var head = new StringBuilder();
        var one = new byte[1];

        while (!head.ToString().EndsWith("\r\n\r\n", StringComparison.Ordinal) && await stream.ReadAsync(one, cancellationToken) == 1)
        {
            head.Append((char)one[0]);
        }

        return head.ToString();
    }

    #endregion

    #region Nested Types

    private sealed class Stop(Action stop) : IDisposable
    {
        public void Dispose() => stop();
    }

    #endregion
}
