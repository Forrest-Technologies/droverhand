"""DesktopCommands.cs: the commands behind a sandbox's screen, shared by every adapter that runs
them through its own command call (Docker and E2B).

Nothing a model wrote is parsed by a shell: coordinates are checked numbers, key names come
from a fixed list and become key symbols, typed text is one argument of its own, and a secret
goes through standard input. The screen is 1024 by 768, the size the display is started at.

Held buttons. A person's press leaves a marker file named for its button in the adapter's
runtime folder, and a watchdog in the sandbox that lets go of the button should the server
be gone. Everything in a sandbox runs as the one sandbox user, so nothing in that folder is
proof against the sandbox itself. What the scripts hold to:
  - they set PATH themselves and bash runs with -p, so a program or start-up file planted in
    the home folder is never run in their place;
  - anything standing where a marker should be, whatever its kind or mode, is cleared instead
    of failing every later call;
  - a lock somebody else keeps is waited for briefly and then passed, so it delays and never
    blocks.
"""

from __future__ import annotations

import hashlib
import logging
import textwrap
import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, replace

from drover.sandboxes.protocol import Button, Command, Handle, LetGo, Output, SecretPayload

_LOG = logging.getLogger(__name__)

SCREEN_WIDTH = 1024
SCREEN_HEIGHT = 768
MISSING_DESKTOP_SOFTWARE = 5
"""The display start's exit code when a program it needs is not installed."""
RELAY_PORT = 3128
"""The proxy login relay's port. The desktop image's browser wrapper names it too."""
DISPLAY = {"DISPLAY": ":0"}
"""The display every desktop command draws on, also set in a desktop sandbox's environment."""
TOOLS_COMMAND = "command -v Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep"
"""Every program the desktop scripts call (SandboxProviderConformance.DesktopToolsCommand)."""
DISPLAY_FRESH_SECONDS = 30.0
"""How long a display found running is taken to be running without asking again."""

_TOOL_PATH = "PATH=/usr/sbin:/usr/bin:/sbin:/bin\n"
_XDOTOOL = "/usr/bin/xdotool"
_DRAG_STEPS = 8
_DRAG_PAUSE = "0.02"
_BUTTON_NUMBERS: Mapping[str, str] = {"left": "1", "middle": "2", "right": "3"}
_BUTTON_NAMES: Mapping[str, Button] = {"1": "left", "2": "middle", "3": "right"}

KEY_SYMBOLS: Mapping[str, str] = {
    "alt": "Alt_L",
    "alt_left": "Alt_L",
    "alt_right": "Alt_R",
    "backspace": "BackSpace",
    "caps_lock": "Caps_Lock",
    "ctrl": "Control_L",
    "control": "Control_L",
    "ctrl_left": "Control_L",
    "ctrl_right": "Control_R",
    "delete": "Delete",
    "down": "Down",
    "end": "End",
    "enter": "Return",
    "escape": "Escape",
    "esc": "Escape",
    "home": "Home",
    "insert": "Insert",
    "left": "Left",
    "menu": "Menu",
    "page_down": "Page_Down",
    "page_up": "Page_Up",
    "right": "Right",
    "shift": "Shift_L",
    "shift_left": "Shift_L",
    "shift_right": "Shift_R",
    "space": "space",
    "super": "Super_L",
    "tab": "Tab",
    "up": "Up",
    "minus": "minus",
    "equal": "equal",
    "period": "period",
    "comma": "comma",
    "slash": "slash",
    **{f"f{number}": f"F{number}" for number in range(1, 13)},
    **{character: character for character in "abcdefghijklmnopqrstuvwxyz0123456789"},
}

# A relay on the sandbox's own loopback that passes each request to the proxy in
# DROVER_UPSTREAM_PROXY with that address's login added. A browser started from the desktop
# reads the proxy address from the environment but not the login inside it.
PROXY_LOGIN_RELAY = textwrap.dedent(
    """\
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
            head = await reader.readuntil(b"\\r\\n\\r\\n")
            line, _, rest = head.partition(b"\\r\\n")
            fields = [field for field in rest.split(b"\\r\\n") if field and not field.lower().startswith(dropped)]
            fields.append(b"Proxy-Authorization: Basic " + login)
            if not line.startswith(b"CONNECT "):
                fields.append(b"Connection: close")
            up_reader, up_writer = await asyncio.open_connection(upstream.hostname, upstream.port or 80)
            up_writer.write(line + b"\\r\\n" + b"".join(field + b"\\r\\n" for field in fields) + b"\\r\\n")
            await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))
        except Exception:
            writer.close()
    async def main():
        server = await asyncio.start_server(serve, "127.0.0.1", int(os.environ.get("DROVER_RELAY_PORT", "3128")))
        async with server:
            await server.serve_forever()
    asyncio.run(main())"""
)

# Starts the display the way E2B's desktop SDK does, when it is not running: Xvfb on :0 at a
# fixed size, a wait for it to answer, the Xfce session, and a wait for its window manager and
# desktop. A session that has been up for a minute and a half is on the screen even while one
# of its parts restarts. A sandbox resumed from disk comes back with the old display's lock
# file, which is removed when no display runs. The script carries its own version: a session
# started by another version is ended and started again. Exit code 3: the display never
# answered. 4: no session came up. 5: a program is missing.
_START_DISPLAY = (
    textwrap.dedent(
        """\
        export DISPLAY=:0
        for desktop_tool in Xvfb startxfce4 xdotool scrot xdpyinfo setsid pgrep; do
          command -v "$desktop_tool" >/dev/null 2>&1 || exit {missing}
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
        session_running() {{ pgrep -x xfce4-session >/dev/null && pgrep -x xfwm4 >/dev/null && pgrep -x xfdesktop >/dev/null; }}
        case "${{HTTPS_PROXY:-}}" in
          http://*:*@*)
            if ! (exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null && command -v python3 >/dev/null 2>&1; then
              proxy_relay=$(cat <<'RELAY'
        {relay}
        RELAY
              )
              DROVER_UPSTREAM_PROXY="$HTTPS_PROXY" setsid -f python3 -c "$proxy_relay" </dev/null >/dev/null 2>&1
              for attempt in $(seq 1 20); do (exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null && break; sleep 0.1; done
            fi
            export HTTPS_PROXY=http://127.0.0.1:{port} HTTP_PROXY=http://127.0.0.1:{port} https_proxy=http://127.0.0.1:{port} http_proxy=http://127.0.0.1:{port}
            ;;
        esac
        session_running && exit 0
        session_age=$(ps -o etimes= -C xfce4-session 2>/dev/null | sort -n | tail -n 1 | tr -d ' ')
        [ "${{session_age:-0}}" -ge 90 ] && exit 0
        printf '%s' "$desktop_version" > /tmp/.drover-desktop
        pgrep -x xfce4-session >/dev/null || setsid -f startxfce4 </dev/null >/dev/null 2>&1
        for attempt in $(seq 1 120); do session_running && sleep 3 && exit 0; sleep 0.5; done
        pgrep -x xfce4-session >/dev/null && exit 0
        exit 4"""
    )
    .replace("{relay}", "{relay_body}")
    .format(missing=MISSING_DESKTOP_SOFTWARE, port=RELAY_PORT, relay_body="{relay_body}")
    .replace("{relay_body}", PROXY_LOGIN_RELAY)
)
# Versioned: a short hash of the script goes into it, so a sandbox can tell which version
# started its desktop.
START_DISPLAY_SCRIPT = _START_DISPLAY.replace(
    "DESKTOP_VERSION", hashlib.sha256(_START_DISPLAY.encode()).hexdigest().upper()[:16]
)


class DesktopActionError(ValueError):
    """A desktop action that names something this module does not send."""


def start_display() -> Command:
    """Starts the display and the desktop session when either is not running. Exit 0: both run."""
    return Command("/bin/bash", ("-p", "-c", START_DISPLAY_SCRIPT), 90, environment=DISPLAY)


NO_SCREEN_SOFTWARE = (
    "This sandbox lacks screen software. Rebuild it to add a screen. Rebuilding removes its files."
)
SCREEN_DID_NOT_START = (
    "The sandbox's screen did not start. Try again in a moment; if it keeps failing, rebuild "
    "the sandbox to get a new one."
)
_DISPLAYS_KEPT = 1024


class Displays:
    """SandboxMemo of the displays found running, by provider sandbox id, so a screen action
    starts the display once and does not ask on every action. An adapter forgets a sandbox
    whenever it may have lost its display: a pause, a resume, a restart, its end."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[str, float] = {}

    def fresh(self, provider_id: str) -> bool:
        seen = self._seen.get(provider_id)
        if seen is None:
            return False
        if self._clock() - seen < DISPLAY_FRESH_SECONDS:
            return True
        del self._seen[provider_id]
        return False

    def seen(self, provider_id: str) -> None:
        self._seen.pop(provider_id, None)
        if len(self._seen) >= _DISPLAYS_KEPT:
            del self._seen[next(iter(self._seen))]
        self._seen[provider_id] = self._clock()

    def forget(self, provider_id: str) -> None:
        self._seen.pop(provider_id, None)


def needs_display(action: Mapping[str, object]) -> bool:
    """Whether an action draws on the screen. Letting go of a button never starts a display."""
    return action.get("kind") not in {"release_held", "up"}


async def ensure_display(
    displays: Displays,
    handle: Handle,
    run: Callable[[Handle, Command], AsyncIterator[Output]],
    failure: Callable[[str], Exception],
) -> None:
    """EnsureDisplay: starts the display through the adapter's own command call when the memo
    has not seen it running in the last 30 seconds."""
    if displays.fresh(handle.provider_id):
        return
    exit_code: int | None = None
    async for output in run(replace(handle, for_bot=False), start_display()):
        if output.stream == "exit":
            exit_code = -1 if output.timed_out else output.exit_code
    if exit_code == MISSING_DESKTOP_SOFTWARE:
        raise failure(NO_SCREEN_SOFTWARE)
    if exit_code != 0:
        # 3: the display never answered. 4: no desktop session came up. -1: out of time.
        _LOG.warning(
            "The screen of sandbox %s did not start: its start script ended with %s",
            handle.provider_id,
            exit_code,
        )
        raise failure(SCREEN_DID_NOT_START)
    displays.seen(handle.provider_id)


def button_number(value: object) -> str:
    return _BUTTON_NUMBERS.get(value if isinstance(value, str) else "", "1")


def button_named(number: bytes) -> Button:
    """The button a script printed the number of."""
    found = _BUTTON_NAMES.get(number.decode("ascii", "replace"))
    if found is None:
        raise ValueError("The sandbox did not say which button was let go of.")
    return found


def let_go_of(flags: bytes) -> LetGo:
    """The buttons a script reported letting go of, as one ``0`` or ``1`` per button 1 to 3."""
    if len(flags) != 3 or flags.strip(b"01"):
        raise ValueError("The sandbox did not say which buttons were let go of.")
    return tuple(_BUTTON_NAMES[str(number)] for number in (1, 2, 3) if flags[number - 1] == 49)


@dataclass(frozen=True, slots=True)
class DesktopScripts:
    """The guest scripts of held buttons, with their markers in ``folder``."""

    folder: str

    @property
    def lock(self) -> str:
        # The independent watchdog cannot take the server's advisory lock. Marker checks and
        # X11 events are serialized on the folder's inode inside the sandbox. A marker is a
        # regular file. `held` is true for anything at its path, `real` only for a marker,
        # and `gone` removes whatever is there.
        return (
            _TOOL_PATH
            + f"""
held() {{ [ -e "$1" ] || [ -L "$1" ]; }}
real() {{ [ -f "$1" ] && [ ! -L "$1" ]; }}
gone() {{
  rm -rf -- "$1" 2>/dev/null && return 0
  chmod -R u+rwx -- "$1" 2>/dev/null
  rm -rf -- "$1" 2>/dev/null && return 0
  mv -T -- "$1" "{self.folder}/.junk-$$-$RANDOM" 2>/dev/null
}}
[ -d {self.folder} ] && [ ! -L {self.folder} ] || mkdir -p {self.folder} 2>/dev/null
exec 9<{self.folder} || exit 1
flock -w 2 9 || :
"""
        )

    @property
    def release_held(self) -> str:
        """Lets go of every button with a marker; the hand-back of a screen."""
        return (
            self.lock
            + f"""
for button in 1 2 3; do
  file="{self.folder}/pointer-$button.pid"
  held "$file" || continue
  timeout -k 1 2 xdotool mouseup "$button" || exit 1
  gone "$file" || exit 1
done
"""
        )

    @property
    def let_go_for_bot(self) -> str:
        """The start of a bot's call: it lets go of what a person holds inside its own command,
        so it costs no second round trip and needs no record in the process that noted the
        press. The check without the lock is safe because every press is sent under the
        sandbox's command lock, which the caller holds; only the watchdog runs beside it, and
        the lock covers that. The first bytes of stdout say what happened, before the command
        can write anything (see ``BOT_HEAD``): 0 nothing was held, 1 it was let go of, 2 it
        could not be and nothing ran; then, after 1, which buttons were let go of. A button
        whose marker was gone is not named, so the server's own record of its press stands.

        The head is the sandbox's own account of itself. It keeps an ordinary bot's call from
        landing on a person's drag. Earlier commands of that bot ran as the same user and could
        have removed a marker, so nothing that must hold whatever the bot does rests on it.
        Sets ``held`` for the caller; the command follows."""
        return f"""
held=0 lifted=000
for file in {self.folder}/pointer-[123].pid; do
  [ -e "$file" ] || [ -L "$file" ] || continue
  held=2
  if lifted=$( (
    export DISPLAY=:0
{self.lock}
    for button in 1 2 3; do
      file="{self.folder}/pointer-$button.pid"
      if held "$file"; then
        timeout -k 1 2 xdotool mouseup "$button" >/dev/null || exit 1
        gone "$file" || exit 1
        printf 1
      else
        printf 0
      fi
    done
  ) </dev/null 2>/dev/null ); then held=1; else lifted=000; fi
  break
done
printf '\\036drover-held %s %s\\n' "$held" "$lifted"
unset lifted file
"""

    @property
    def down(self) -> str:
        # Start the independent release before sending input. Keep the marker on a failed
        # lift so handback can retry. A replaced marker disarms an old timer. The server lets
        # go first, 10 seconds after the pressing session last moved and 60 after the press.
        # This timer is the fallback for a server that is gone: it waits 15 seconds from the
        # last time a move of that session touched the marker, and never past 75 seconds from
        # the press.
        return (
            self.lock
            + f"""
file="{self.folder}/pointer-$3.pid"
real "$file" || gone "$file" || exit 1
setsid bash -p -c '
  PATH=/usr/sbin:/usr/bin:/sbin:/bin
  born=$(date +%s)
  sleep 15
  while :; do
    exec 9<{self.folder} || exit 1
    flock -w 5 9 || :
    [ "$(cat "$2" 2>/dev/null)" = "$$" ] || exit 0
    now=$(date +%s)
    kept=$(stat -c %Y "$2") || exit 1
    left=$((kept + 15 - now))
    if [ "$left" -le 0 ] || [ $((now - born)) -ge 75 ]; then break; fi
    if [ $((born + 75 - now)) -lt "$left" ]; then left=$((born + 75 - now)); fi
    exec 9<&-
    sleep "$left"
  done
  DISPLAY=:0 timeout -k 1 2 xdotool mouseup "$1" && rm -f -- "$2"
' bash "$3" "$file" 9<&- </dev/null >/dev/null 2>&1 &
printf '%s' "$!" > "$file" || exit 1
exec timeout -k 1 2 xdotool mousemove "$1" "$2" mousedown "$3"
"""
        )

    @property
    def move(self) -> str:
        # A move by the session that pressed keeps its buttons: touching a marker moves its
        # watchdog's deadline. A marker that is gone is never made here.
        return (
            self.lock
            + f"""
x=$1
y=$2
shift 2
timeout -k 1 2 xdotool mousemove "$x" "$y" || exit 1
for button in "$@"; do
  file="{self.folder}/pointer-$button.pid"
  real "$file" && touch -- "$file"
done
exit 0
"""
        )

    @property
    def up(self) -> str:
        return (
            self.lock
            + f"""
file="{self.folder}/pointer-$1.pid"
shift
timeout -k 1 2 xdotool "$@" && gone "$file"
"""
        )

    @property
    def let_go(self) -> str:
        """A deadline's release of a press it cannot tell from a bot's own: it lifts only a
        button the sandbox still records, and prints the button's number when it did."""
        return (
            self.lock
            + f"""
file="{self.folder}/pointer-$1.pid"
held "$file" || exit 0
timeout -k 1 2 xdotool mouseup "$1" >/dev/null && gone "$file" && printf '%s' "$1"
"""
        )

    def command(self, action: Mapping[str, object]) -> Command:
        """The command for one checked desktop action (``SandboxInput`` as the runtime made it)."""
        kind = action["kind"]
        if kind == "release_held":
            return _shell(self.release_held, (), 10)
        if kind == "down":
            return _shell(
                self.down,
                (str(action["x"]), str(action["y"]), button_number(action.get("button"))),
                30,
            )
        if kind == "up":
            button = button_number(action.get("button"))
            if action.get("recorded"):
                return _shell(self.let_go, (button,), 10)
            move = (
                ("mousemove", str(action["x"]), str(action["y"]))
                if "x" in action and "y" in action
                else ()
            )
            return _shell(self.up, (button, *move, "mouseup", button), 10)
        if kind == "move":
            held = action.get("held", [])
            if not isinstance(held, list):
                raise DesktopActionError("The desktop pointer action was invalid.")
            if held:
                return _shell(
                    self.move,
                    (str(action["x"]), str(action["y"]), *(button_number(b) for b in held)),
                    10,
                )
            return _xdotool(("mousemove", str(action["x"]), str(action["y"])))
        if kind == "open_terminal":
            return _shell(
                'terminal=$(command -v xfce4-terminal || command -v x-terminal-emulator) || exit 127; setsid -f "$terminal" </dev/null >/dev/null 2>&1',
                (),
                30,
            )
        return _xdotool(_pointer_and_keys(action))


def _pointer_and_keys(action: Mapping[str, object]) -> tuple[str, ...]:
    kind = action["kind"]
    if kind == "click":
        repeat = ("--repeat", "2") if action.get("twice") else ()
        return (
            "mousemove",
            str(action["x"]),
            str(action["y"]),
            "click",
            *repeat,
            button_number(action.get("button")),
        )
    if kind == "drag":
        start_x, start_y = _coordinate(action, "x"), _coordinate(action, "y")
        end_x, end_y = _coordinate(action, "x2"), _coordinate(action, "y2")
        button = button_number(action.get("button"))
        steps = (
            item
            for step in range(1, _DRAG_STEPS + 1)
            for item in (
                "mousemove",
                str(start_x + (end_x - start_x) * step // (_DRAG_STEPS + 1)),
                str(start_y + (end_y - start_y) * step // (_DRAG_STEPS + 1)),
                "sleep",
                _DRAG_PAUSE,
            )
        )
        return (
            "mousemove",
            str(start_x),
            str(start_y),
            "mousedown",
            button,
            "sleep",
            _DRAG_PAUSE,
            *steps,
            "mousemove",
            str(end_x),
            str(end_y),
            "sleep",
            _DRAG_PAUSE,
            "mouseup",
            button,
        )
    if kind == "type":
        return ("type", "--delay", "12", "--", str(action.get("text", "")))
    if kind == "key":
        keys = action.get("keys")
        if not isinstance(keys, list):
            raise DesktopActionError("The desktop key action was invalid.")
        try:
            return ("key", "+".join(KEY_SYMBOLS[str(key)] for key in keys))
        except KeyError as error:
            raise DesktopActionError("The desktop key action was invalid.") from error
    if kind == "scroll":
        amount = action.get("amount", 3)
        if type(amount) is not int:
            raise DesktopActionError("The desktop scroll action was invalid.")
        # X11's wheel buttons: 4 and 5 turn it up and down, 6 and 7 tilt it left and right.
        wheel = {"up": "4", "down": "5", "left": "6", "right": "7"}[str(action["direction"])]
        move = (
            ("mousemove", str(action["x"]), str(action["y"]))
            if "x" in action and "y" in action
            else ()
        )
        return (*move, "click", "--repeat", str(amount), wheel)
    raise DesktopActionError("The desktop adapter does not support this action.")


def screenshot() -> Command:
    """The whole screen, with the pointer, as PNG on standard output, in one call."""
    # A folder for each capture, so that two at once never share a file. A capture that was killed
    # could not remove its folder, so each one first clears those left for over a minute.
    return _shell(
        "find /tmp -maxdepth 1 -name 'drover-screen.*' -mmin +1 -exec rm -rf {} + 2>/dev/null; "
        "shot=$(mktemp -d /tmp/drover-screen.XXXXXX) || exit 1; "
        'scrot --pointer "$shot/screen.png" && cat "$shot/screen.png"; rm -rf "$shot"',
        (),
        30,
    )


def type_secret(payload: SecretPayload) -> Command:
    """Clicks the field and types the value from standard input, with Enter when asked."""
    return Command(
        "/bin/bash",
        (
            "-p",
            "-c",
            _TOOL_PATH + 'export DISPLAY=:0; xdotool mousemove "$1" "$2" click 1; '
            "xdotool type --clearmodifiers --delay 12 --file -; "
            '[ "$3" = 1 ] && xdotool key Return || true',
            "bash",
            str(payload.x),
            str(payload.y),
            "1" if payload.submit else "0",
        ),
        30,
        stdin=payload.value.encode(),
    )


BOT_HEAD = b"\x1edrover-held "
BOT_HEAD_BYTES = len(BOT_HEAD) + 6
"""The head of a bot's command: ``BOT_HEAD``, the state, a space, three button flags, a newline."""


def read_bot_head(head: bytes) -> LetGo | None:
    """What a bot's call reported letting go of, or ``None`` when it ran nothing because a held
    button stayed down. Anything else is not the wrapper's word and raises ``ValueError``."""
    state = head[len(BOT_HEAD) : len(BOT_HEAD) + 1]
    if (
        len(head) != BOT_HEAD_BYTES
        or not head.startswith(BOT_HEAD)
        or not head.endswith(b"\n")
        or state not in (b"0", b"1", b"2")
        or head[len(BOT_HEAD) + 1 : len(BOT_HEAD) + 2] != b" "
        or head[len(BOT_HEAD) + 2 : len(BOT_HEAD) + 5].strip(b"01")
    ):
        raise ValueError("The sandbox command did not say what was held.")
    lifted = let_go_of(head[len(BOT_HEAD) + 2 : len(BOT_HEAD) + 5])
    if state == b"2":
        return None
    if state == b"0" and lifted:
        raise ValueError("The sandbox command did not say what was held.")
    return lifted


def _coordinate(action: Mapping[str, object], name: str) -> int:
    value = action.get(name)
    if type(value) is not int:
        raise DesktopActionError("The desktop pointer action was invalid.")
    return value


def _shell(script: str, arguments: tuple[str, ...], timeout: int) -> Command:
    body = script if script.startswith(_TOOL_PATH) else _TOOL_PATH + script
    return Command(
        "/bin/bash", ("-p", "-c", body, "bash", *arguments), timeout, environment=DISPLAY
    )


def _xdotool(arguments: tuple[str, ...]) -> Command:
    return Command(_XDOTOOL, arguments, 30, environment=DISPLAY)
