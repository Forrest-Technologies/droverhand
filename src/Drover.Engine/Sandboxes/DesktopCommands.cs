namespace Drover.Engine.Sandboxes;

/// <summary>A mouse button the computer tools press.</summary>
public enum MouseButton
{
    Left,
    Right,
    Middle,
}


/// <summary>A way the computer tools scroll.</summary>
public enum ScrollDirection
{
    Up,
    Down,
    Left,
    Right,
}


/// <summary>
/// The commands behind the computer tools, as a program and its arguments. Nothing a model wrote is ever parsed by a
/// shell: coordinates are checked numbers, key names come from a fixed list and become key symbols, and typed text is
/// one argument of its own. Drover writes the fixed shell lines that open the display and terminal. The screen
/// is fixed at 1024 by 768, the size the display is started at.
/// </summary>
public static class DesktopCommands
{
    #region Private Fields

    /// <summary>
    /// Starts the display the way E2B's desktop SDK does, when it is not running: Xvfb on :0 at a fixed size, a wait for
    /// it to answer, the Xfce session, and a wait for its window manager and desktop. Both start in their own session
    /// with no open output, so they outlive this command and its output stream ends when it does. A session just
    /// started gets three more seconds: its processes are up before it has drawn anything (a first screenshot was
    /// black without them, live). A session that has been up for a minute and a half is on the screen even while its
    /// window manager or desktop is restarting, so the screen is not held back, or refused, for those. A sandbox
    /// resumed from disk comes back without its display and with the old display's lock file, which would stop a
    /// new one from starting, so the lock and socket are removed when no display is running. A browser started from
    /// the desktop reads the proxy address from the environment but not the login inside it, and asks the person for
    /// one, so the session is started pointing at <see cref="ProxyLoginRelay"/>, which adds the login. The script
    /// carries its own version, and a session started by another version (or by none) is ended and started again, so
    /// a change to how the desktop starts reaches sandboxes made before it, the next time their screen is used. Exit code 3:
    /// the display never answered. Exit code 4: no session came up at all.
    /// </summary>
    private static readonly string startDisplayScript = Versioned(
        $$"""
        export DISPLAY=:0
        for desktop_tool in Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep; do
          command -v "$desktop_tool" >/dev/null 2>&1 || exit {{MissingDesktopSoftware}}
        done
        if ! xdpyinfo -display :0 >/dev/null 2>&1; then
          pgrep -x Xvfb >/dev/null || rm -f /tmp/.X0-lock /tmp/.X11-unix/X0
          setsid -f Xvfb :0 -ac -screen 0 1024x768x24 -retro -dpi 96 -nolisten tcp -nolisten unix </dev/null >/dev/null 2>&1
          for attempt in $(seq 1 40); do xdpyinfo -display :0 >/dev/null 2>&1 && break; sleep 0.25; done
          xdpyinfo -display :0 >/dev/null 2>&1 || exit 3
        fi
        desktop_version=DESKTOP_VERSION
        if [ "$(cat /tmp/.drover-desktop 2>/dev/null)" != "$desktop_version" ] && pgrep -x xfce4-session >/dev/null; then
          session_id=$(ps -o sid= -C xfce4-session | head -n 1 | tr -d ' ')
          [ -n "$session_id" ] && pkill -s "$session_id"
          pkill -x firefox-esr
          for attempt in $(seq 1 20); do pgrep -x xfce4-session >/dev/null || break; sleep 0.25; done
        fi
        session_running() { pgrep -x xfce4-session >/dev/null && pgrep -x xfwm4 >/dev/null && pgrep -x xfdesktop >/dev/null; }
        session_running && exit 0
        session_age=$(ps -o etimes= -C xfce4-session 2>/dev/null | sort -n | tail -n 1 | tr -d ' ')
        [ "${session_age:-0}" -ge 90 ] && exit 0
        case "${HTTPS_PROXY:-}" in
          http://*:*@*)
            if command -v python3 >/dev/null 2>&1; then
              proxy_relay=$(cat <<'RELAY'
        {{ProxyLoginRelay}}
        RELAY
              )
              DROVER_UPSTREAM_PROXY="$HTTPS_PROXY" setsid -f python3 -c "$proxy_relay" </dev/null >/dev/null 2>&1
              for attempt in $(seq 1 20); do (exec 3<>/dev/tcp/127.0.0.1/{{RelayPort}}) 2>/dev/null && break; sleep 0.1; done
              if (exec 3<>/dev/tcp/127.0.0.1/{{RelayPort}}) 2>/dev/null; then
                export HTTPS_PROXY=http://127.0.0.1:{{RelayPort}} HTTP_PROXY=http://127.0.0.1:{{RelayPort}} https_proxy=http://127.0.0.1:{{RelayPort}} http_proxy=http://127.0.0.1:{{RelayPort}}
              fi
            fi
            ;;
        esac
        printf '%s' "$desktop_version" > /tmp/.drover-desktop
        pgrep -x xfce4-session >/dev/null || setsid -f startxfce4 </dev/null >/dev/null 2>&1
        for attempt in $(seq 1 120); do session_running && sleep 3 && exit 0; sleep 0.5; done
        pgrep -x xfce4-session >/dev/null && exit 0
        exit 4
        """);

    /// <summary>
    /// A relay on the sandbox's own loopback that passes each request to the proxy in <c>DROVER_UPSTREAM_PROXY</c> with
    /// that address's login added. A plain request closes its connection after one answer, so every request carries the
    /// login. A second relay finds the port taken and exits.
    /// </summary>
    internal const string ProxyLoginRelay =
        """
        import asyncio, base64, os
        from urllib.parse import unquote, urlsplit
        upstream = urlsplit(os.environ["DROVER_UPSTREAM_PROXY"])
        login = base64.b64encode((unquote(upstream.username) + ":" + unquote(upstream.password)).encode())
        dropped = (b"proxy-authorization:", b"proxy-connection:", b"connection:")
        async def pipe(reader, writer):
            try:
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()
            except Exception:
                pass
            finally:
                writer.close()
        async def serve(reader, writer):
            try:
                head = await reader.readuntil(b"\r\n\r\n")
                line, _, rest = head.partition(b"\r\n")
                fields = [field for field in rest.split(b"\r\n") if field and not field.lower().startswith(dropped)]
                fields.append(b"Proxy-Authorization: Basic " + login)
                if not line.startswith(b"CONNECT "):
                    fields.append(b"Connection: close")
                up_reader, up_writer = await asyncio.open_connection(upstream.hostname, upstream.port or 80)
                up_writer.write(line + b"\r\n" + b"".join(field + b"\r\n" for field in fields) + b"\r\n")
                await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
            except Exception:
                writer.close()
        async def main():
            server = await asyncio.start_server(serve, "127.0.0.1", int(os.environ.get("DROVER_RELAY_PORT", "3128")))
            async with server:
                await server.serve_forever()
        asyncio.run(main())
        """;

    /// <summary>The relay's port. The desktop image's Firefox wrapper (sandbox-images/desktop/Dockerfile) names it too.</summary>
    internal const int RelayPort = 3128;

    /// <summary>The longest a command that lets go of a held button may run.</summary>
    private static readonly TimeSpan releaseLimit = TimeSpan.FromSeconds(10);

    private const string DragPause = "0.02";

    /// <summary>Key names a model may use, and the X key symbol each one is. Any other name is refused.</summary>
    private static readonly FrozenDictionary<string, string> keySymbols = BuildKeySymbols();

    #endregion

    #region Properties

    internal const int MissingDesktopSoftware = 5;

    public const int ScreenWidth = 1024;

    public const int ScreenHeight = 768;

    public const int MaxTypedCharacters = FieldLimits.TypedText;

    public const int MaxKeysAtOnce = 5;

    public const int MaxScrollClicks = 20;

    /// <summary>How many points a drag passes between its press and its release, so a window manager sees it.</summary>
    public const int DragSteps = 8;

    /// <summary>The longest letting go of held buttons may take, whatever it waits on.</summary>
    public static TimeSpan ReleaseLimit => releaseLimit;

    /// <summary>The display every desktop command draws on, also set in the sandbox's environment when it is made.</summary>
    public static IReadOnlyDictionary<string, string> Environment { get; } = new Dictionary<string, string> { ["DISPLAY"] = ":0" };

    /// <summary>The key names a model may use, in order, for the tool's description and its refusals.</summary>
    public static IReadOnlyList<string> KeyNames { get; } = [.. keySymbols.Keys.Order(StringComparer.Ordinal)];

    #endregion

    #region Public Methods

    /// <summary>Starts the display and the desktop session when either is not running. Exit code 0 means both run.</summary>
    public static CommandRequest StartDisplay() =>
        CommandRequest.Shell(startDisplayScript) with { Environment = Environment, Timeout = TimeSpan.FromSeconds(90) };

    /// <summary>Opens a desktop terminal whose process can outlive the launch request.</summary>
    public static CommandRequest OpenTerminal() => CommandRequest.Shell(
        """
        terminal=$(command -v xfce4-terminal || command -v x-terminal-emulator) || exit 127
        setsid -f "$terminal" </dev/null >/dev/null 2>&1
        """) with
    { Environment = Environment };

    /// <summary>A screenshot of the whole screen, with the pointer, into a file only Drover names.</summary>
    public static CommandRequest Screenshot(string path) => Command("scrot", "--pointer", path);

    public static CommandRequest ActiveWindow() => Command("xdotool", "getactivewindow");

    public static CommandRequest ActiveWindowTitle() => Command("xdotool", "getactivewindow", "getwindowname");

    /// <summary>
    /// Reads the focused browser address through accessibility when the desktop exposes it there. The script holds no
    /// page or model text, and exits without an origin when no focused browser field can be read.
    /// </summary>
    public static CommandRequest BrowserOrigin() => CommandRequest.Shell(
        """
        python3 - <<'PY'
        import os
        import re
        try:
          import pyatspi
        except Exception:
          raise SystemExit(0)
        def walk(node):
          yield node
          try:
            for index in range(node.childCount):
              yield from walk(node.getChildAtIndex(index))
          except Exception:
            pass
        try:
          desktop = pyatspi.Registry.getDesktop(0)
          for app in desktop:
            for node in walk(app):
              name = getattr(node, 'name', '') or ''
              if not re.match(r'^https?://', name):
                continue
              try:
                state = node.getState()
                if state.contains(pyatspi.STATE_FOCUSED) or state.contains(pyatspi.STATE_ACTIVE):
                  host = name.split('/', 3)
                  print('/'.join(host[:3]))
                  raise SystemExit(0)
              except SystemExit:
                raise
              except Exception:
                pass
        except Exception:
          pass
        PY
        """) with
    { Environment = Environment };

    public static CommandRequest Remove(string path) => Command("rm", "-f", "--", path);

    /// <summary>Moves the pointer and clicks, in one xdotool run, so the click lands where the pointer went.</summary>
    public static CommandRequest Click(int x, int y, MouseButton button, bool twice)
    {
        CheckPoint(x, y);
        string[] repeat = twice ? ["--repeat", "2"] : [];
        return Command(["xdotool", "mousemove", Number(x), Number(y), "click", .. repeat, ButtonNumber(button)]);
    }

    /// <summary>
    /// Moves the pointer and holds the button down, in one xdotool run, so the press lands where the pointer went. The
    /// button stays down until <see cref="MouseUp"/> or <see cref="Release"/> lets go of it.
    /// </summary>
    public static CommandRequest MouseDown(int x, int y, MouseButton button)
    {
        CheckPoint(x, y);
        return Command("xdotool", "mousemove", Number(x), Number(y), "mousedown", ButtonNumber(button));
    }

    /// <summary>Moves the pointer. A button that is held stays held, which is how a window is dragged.</summary>
    public static CommandRequest MouseMove(int x, int y)
    {
        CheckPoint(x, y);
        return Command("xdotool", "mousemove", Number(x), Number(y));
    }

    /// <summary>Lets go of a button, at a point when one is given and where the pointer is when not.</summary>
    public static CommandRequest MouseUp(MouseButton button, int? x, int? y)
    {
        if (x.HasValue != y.HasValue)
        {
            throw new BuiltinToolException("Give both x and y to let go at a point, or neither to let go where it is.");
        }

        string[] move = [];

        if (x is { } atX && y is { } atY)
        {
            CheckPoint(atX, atY);
            move = ["mousemove", Number(atX), Number(atY)];
        }

        return Command(["xdotool", .. move, "mouseup", ButtonNumber(button)]);
    }

    /// <summary>
    /// Lets go of every one of these buttons wherever the pointer is. For a button a person left held, so it has a
    /// short limit of its own: nothing may wait on it.
    /// </summary>
    public static CommandRequest Release(IReadOnlyList<MouseButton> buttons)
    {
        if (buttons.Count is 0)
        {
            throw new BuiltinToolException("Name a button to let go of.");
        }

        return Command(["xdotool", .. buttons.SelectMany(button => (string[])["mouseup", ButtonNumber(button)])]) with
        {
            Timeout = releaseLimit,
        };
    }

    /// <summary>
    /// Presses at the start, passes <see cref="DragSteps"/> evenly spaced points on the line to the end, and lets go
    /// there, in one xdotool run. Both ends are checked, and a line between two points on the screen never leaves it.
    /// The pauses are short, so a window manager sees a press, a drag and a release and not a jump.
    /// </summary>
    public static CommandRequest Drag(int fromX, int fromY, int toX, int toY, MouseButton button)
    {
        CheckPoint(fromX, fromY);
        CheckPoint(toX, toY);
        List<string> arguments =
        [
            "xdotool",
            "mousemove",
            Number(fromX),
            Number(fromY),
            "mousedown",
            ButtonNumber(button),
            "sleep",
            DragPause,
        ];

        for (var step = 1; step <= DragSteps; step++)
        {
            var (x, y) = (Between(fromX, toX, step), Between(fromY, toY, step));
            arguments.AddRange(["mousemove", Number(x), Number(y), "sleep", DragPause]);
        }

        arguments.AddRange(["mousemove", Number(toX), Number(toY), "sleep", DragPause]);
        arguments.AddRange(["mouseup", ButtonNumber(button)]);
        return Command([.. arguments]);
    }

    /// <summary>Types the text as it is: it is one argument, after <c>--</c>, so nothing in it is read as an option.</summary>
    public static CommandRequest Type(string text)
    {
        if (text.Length is 0 or > MaxTypedCharacters)
        {
            throw new BuiltinToolException($"The text to type is 1 to {MaxTypedCharacters} characters long.");
        }

        if (text.Any(character => char.IsControl(character) && character is not '\n' and not '\t'))
        {
            throw new BuiltinToolException("The text to type cannot hold control characters other than new lines and tabs. Use computer.key for other keys.");
        }

        return Command("xdotool", "type", "--delay", "12", "--", text);
    }

    /// <summary>Types a password into the window with focus. The password goes through stdin without an Enter.</summary>
    public static CommandRequest TypePassword(string password)
    {
        if (password.Length is 0 or > MaxTypedCharacters || password.Any(char.IsControl))
        {
            throw new BuiltinToolException($"A password must be 1 to {MaxTypedCharacters} characters without control characters.");
        }

        return Command("xdotool", "type", "--clearmodifiers", "--delay", "12", "--file", "-") with
        {
            StandardInput = Encoding.UTF8.GetBytes(password),
        };
    }

    /// <summary>Presses the keys together and lets them go, such as ctrl and l. Every name must be on the fixed list.</summary>
    public static CommandRequest Key(IReadOnlyList<string> names)
    {
        if (names.Count is 0 or > MaxKeysAtOnce)
        {
            throw new BuiltinToolException($"Press 1 to {MaxKeysAtOnce} keys at once.");
        }

        List<string> symbols =
        [
            .. names.Select(name => keySymbols.TryGetValue(name.Trim().ToLowerInvariant(), out var symbol)
                ? symbol
                : throw new BuiltinToolException($"There is no key named \"{name}\". Use a letter, a digit, or one of: {string.Join(", ", KeyNames.Where(key => key.Length > 1))}.")),
        ];
        return Command("xdotool", "key", string.Join('+', symbols));
    }

    /// <summary>Scrolls with the wheel, at a point when one is given and where the pointer is when not.</summary>
    public static CommandRequest Scroll(ScrollDirection direction, int amount, int? x, int? y)
    {
        if (amount is < 1 or > MaxScrollClicks)
        {
            throw new BuiltinToolException($"Scroll by 1 to {MaxScrollClicks}.");
        }

        if (x.HasValue != y.HasValue)
        {
            throw new BuiltinToolException("Give both x and y to scroll at a point, or neither to scroll where the pointer is.");
        }

        string[] move = [];

        if (x is { } atX && y is { } atY)
        {
            CheckPoint(atX, atY);
            move = ["mousemove", Number(atX), Number(atY)];
        }

        // X11's wheel buttons: 4 and 5 turn it up and down, 6 and 7 tilt it left and right.
        var wheel = direction switch
        {
            ScrollDirection.Up => "4",
            ScrollDirection.Down => "5",
            ScrollDirection.Left => "6",
            _ => "7",
        };
        return Command(["xdotool", .. move, "click", "--repeat", Number(amount), wheel]);
    }

    /// <summary>The width and height a PNG file says it has, or null when the bytes are not a PNG.</summary>
    public static (int Width, int Height)? ReadPngSize(ReadOnlySpan<byte> png)
    {
        ReadOnlySpan<byte> signature = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
        var header = "IHDR"u8;

        if (png.Length < 24 || !png[..8].SequenceEqual(signature) || !png[12..16].SequenceEqual(header))
        {
            return null;
        }

        var width = BinaryPrimitives.ReadInt32BigEndian(png[16..20]);
        var height = BinaryPrimitives.ReadInt32BigEndian(png[20..24]);
        return width > 0 && height > 0 ? (width, height) : null;
    }

    public static void CheckPoint(int x, int y)
    {
        if (x is < 0 or >= ScreenWidth || y is < 0 or >= ScreenHeight)
        {
            throw new BuiltinToolException(
                $"""
                The point ({x}, {y}) is off the screen. The screen is {ScreenWidth} by {ScreenHeight}.
                x is 0 to {ScreenWidth - 1}, y is 0 to {ScreenHeight - 1}.
                """);
        }
    }

    #endregion

    #region Private Methods

    /// <summary>Puts a short hash of the script into it, so a sandbox can tell which version started its desktop.</summary>
    private static string Versioned(string script) =>
        script.Replace("DESKTOP_VERSION", Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(script)))[..16], StringComparison.Ordinal);

    private static int Between(int from, int to, int step) => from + ((to - from) * step / (DragSteps + 1));

    private static CommandRequest Command(params string[] argv) =>
        new() { Program = argv[0], Arguments = argv[1..], Environment = Environment, Timeout = TimeSpan.FromSeconds(30) };

    private static string Number(int value) => value.ToString(CultureInfo.InvariantCulture);

    private static string ButtonNumber(MouseButton button) => button switch
    {
        MouseButton.Right => "3",
        MouseButton.Middle => "2",
        _ => "1",
    };

    /// <summary>The names E2B's desktop SDK maps, plus every lower-case letter and digit, which are their own symbols.</summary>
    private static FrozenDictionary<string, string> BuildKeySymbols()
    {
        Dictionary<string, string> named = new(StringComparer.Ordinal)
        {
            ["alt"] = "Alt_L",
            ["alt_left"] = "Alt_L",
            ["alt_right"] = "Alt_R",
            ["backspace"] = "BackSpace",
            ["caps_lock"] = "Caps_Lock",
            ["ctrl"] = "Control_L",
            ["control"] = "Control_L",
            ["ctrl_left"] = "Control_L",
            ["ctrl_right"] = "Control_R",
            ["delete"] = "Delete",
            ["down"] = "Down",
            ["end"] = "End",
            ["enter"] = "Return",
            ["escape"] = "Escape",
            ["esc"] = "Escape",
            ["home"] = "Home",
            ["insert"] = "Insert",
            ["left"] = "Left",
            ["menu"] = "Menu",
            ["page_down"] = "Page_Down",
            ["page_up"] = "Page_Up",
            ["right"] = "Right",
            ["shift"] = "Shift_L",
            ["shift_left"] = "Shift_L",
            ["shift_right"] = "Shift_R",
            ["space"] = "space",
            ["super"] = "Super_L",
            ["tab"] = "Tab",
            ["up"] = "Up",
            ["minus"] = "minus",
            ["equal"] = "equal",
            ["period"] = "period",
            ["comma"] = "comma",
            ["slash"] = "slash",
        };

        foreach (var function in Enumerable.Range(1, 12))
        {
            named[$"f{function}"] = $"F{function}";
        }

        foreach (var character in "abcdefghijklmnopqrstuvwxyz0123456789")
        {
            named[character.ToString()] = character.ToString();
        }

        return named.ToFrozenDictionary(StringComparer.Ordinal);
    }

    #endregion
}
