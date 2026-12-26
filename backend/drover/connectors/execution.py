from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import cast
from uuid import UUID

import asyncpg

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.catalog import builtins
from drover.connectors.broker import ConnectorBroker, JobResult
from drover.connectors.browser import valid_command
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.files.model_images import fit_image
from drover.http import Problem
from drover.policy import DEFAULT, Policy

_KINDS = {
    "local.browser": "browser",
    "local.run": "run",
    "local.read_file": "read_file",
    "local.write_file": "write_file",
    "local.list_files": "list_files",
    "local.agent": "agent",
    "local.windows": "screen_windows",
    "local.look": "screen_look",
    # Its request has `marks`, which gives it a wire kind of its own.
    "local.show": "screen_look",
    "local.click": "screen_click",
    "local.type": "screen_type",
    "local.key": "screen_key",
    "local.scroll": "screen_scroll",
    "local.open": "screen_open",
    "local.clipboard_read": "screen_clipboard_read",
    "local.clipboard_write": "screen_clipboard_write",
    "local.notifications": "screen_notifications",
}
# Tools that run for as long as their call asks, and how much longer their answer is waited for.
_COMMANDS = frozenset({"local.run", "local.agent"})
_MARGIN = 60
_SCREEN_TOOLS = frozenset(name for name in _KINDS if name.startswith("local.")) - {
    "local.browser",
    "local.run",
    "local.read_file",
    "local.write_file",
    "local.list_files",
    "local.agent",
}
# The actions that may leave a browser tab showing something else.
_PAGE_ACTIONS = frozenset(
    {
        "open",
        "navigate",
        "back",
        "forward",
        "reload",
        "activate",
        "click",
        "doubleClick",
        "move",
        "drag",
        "type",
        "select",
        "key",
        "scroll",
    }
)
# What a tab does without a step that a picture could show to the person.
_UNPICTURED_ACTIONS = frozenset({"tabs", "handoff", "console", "close"})
# Asks a computer for a small picture of its window after the answer, with the bot's pointer in it.
# It is for the conversation of the computer's own person. No run waits for it or gets it.
_FRAMED = frozenset(
    {"local.look", "local.show", "local.click", "local.type", "local.key", "local.scroll"}
)
# How much of a screen comes with an action. A longer one is read in parts with `find`.
_MAX_SHOWN_TREE = 8_000
_SHOWN_IDS = (
    "These element ids replace all earlier ones. Points of an earlier picture no longer count."
)
_UNREAD = (
    "The action was done, but the window could not be read after it. Do not repeat the action. "
    "Look at the window before using an element or a point."
)
# The longest a screen may take to answer an action. A phone stops waiting once its words change.
_SETTLE_MS = 250
_ANDROID_SETTLE_MS = 800
# A screen used by its picture may have no words to show that it changed, so it waits it all.
_ANDROID_SIGHT_SETTLE_MS = 400
# Asks for a JPEG. Without a quality a computer sends a PNG, which is several times larger.
_PICTURE_QUALITY = 85
_READ_SECONDS = 15.0
# How long the browser add-on gives a person to sign in by themselves (HandoffTimeoutMs).
_HANDOFF_SECONDS = 300
# How a reading after a done action may fail. None of these make the action a failure.
_UNANSWERED = (Problem, ValueError, OSError, asyncpg.PostgresError, asyncpg.InterfaceError)
# What a computer answers when it does not know queues. It has done nothing then.
NO_QUEUE = (
    "Unknown job kind.",
    "This phone does not support job kind 'screen_queue'.",
    "This connector does not do screen_queue jobs. Update the connector on this computer.",
)
# What a computer answers that knows queues and not this step.
_UNKNOWN_STEP = "The job came without what it needs."
_RENUMBERED = (
    "The element ids of this window may be new now. Look at it again before you name an element."
)
_OLD_COMPUTER = (
    "Update DroverHand on this computer to drag, hold keys during a click or use a menu."
)
# What a computer answers that does not know marks.
_NO_MARKS = (
    "This phone does not support job kind 'screen_show'.",
    "This connector does not do screen_show jobs. Update the connector on this computer.",
)
# The other reasons of the connector itself. Any other text can hold what the screen shows.
_NO_JOBS = (
    "This computer does not let routines use it. Its person can allow that where the connector runs.",
    "A routine cannot use this computer's screen, because nobody may be at the computer.",
    (
        "This computer does not take work from shared conversations. "
        "Its person can allow that where the connector runs."
    ),
)
_OLD_FOR_MARKS = "Update DroverHand on this computer to show marks on its screen."
# How long the button is down on the way from one place to another.
_DRAG_MS = 500
# What makes a click more than a click. Only a step of a queue can say it: a computer that is asked
# in the ordinary way and does not know one of these would do a plain click instead.
_MORE_THAN_A_CLICK = frozenset({"toElement", "toX", "toY", "holding", "menu"})
# What a computer answers when an action broke off. Its input may have reached the screen by then.
_BROKE_OFF = "The screen could not do that."
# What a bot may say to each screen tool. A job holds nothing else: `steps` in a click would run
# actions nobody asked the tool gate about.
_ARGUMENTS = {
    tool.name: frozenset(cast("Mapping[str, object]", tool.inputSchema["properties"]))
    for tool in builtins()
    if tool.name in _SCREEN_TOOLS
}


@dataclass(frozen=True, slots=True)
class ConnectorCall:
    space_id: UUID
    user_id: UUID
    audience_user_id: UUID
    run_id: UUID
    thread_id: UUID
    bot_id: UUID
    tool_call_id: UUID
    tool_name: str
    arguments: Mapping[str, object]
    unattended: bool = False
    shared: bool = False
    wait_seconds: float = 120.0
    root_thread: UUID | None = None
    root_run: UUID | None = None
    # Whether an action may answer with the screen it left. The tool gate decides: the bot must
    # also hold the grant to read that screen, and no rule may be waiting to judge the reading.
    shows_screen: bool = False
    # Whether that answer may be a picture too: the bot's own model must be able to see one.
    shows_picture: bool = False


@dataclass(frozen=True, slots=True)
class _Computer:
    id: UUID
    name: str
    platform: str
    bot_name: str


class ConnectorExecution:
    """Hands an already-authorized local tool call to one currently eligible connector."""

    def __init__(
        self, pool: DatabasePool, broker: ConnectorBroker, policy: Policy = DEFAULT
    ) -> None:
        self._pool = pool
        self._broker = broker
        self._longest = policy.limit("MaxSandboxCommandSeconds")
        # True once a computer has answered: from then on the outcome holds that computer's text.
        self.answered = False

    async def execute(self, call: ConnectorCall) -> ToolOutcome:
        if call.tool_name in {"local.browser", "local_browser"} and (
            call.arguments.get("action") == "pilot" or "plan" in call.arguments
        ):
            return self._error("Fast browser plans run on the server.")
        if call.tool_name == "local.browser" and not valid_command(call.arguments):
            return self._error("Check the browser action, tab and arguments.")
        if call.tool_name == "local.show" and not isinstance(call.arguments.get("marks"), list):
            # Without marks this job would be a look, which the bot may have no leave for.
            return self._error("Give marks, a list. An empty list clears them.")
        kind = _KINDS.get(call.tool_name)
        if kind is None:
            return self._error("This is not a supported local computer call.")
        computer = await self._choose(call)
        if isinstance(computer, str):
            return self._error(computer)
        request = self._request(call, computer)
        step: dict[str, object] | None = None
        more = call.tool_name == "local.click" and any(
            call.arguments.get(name) is not None for name in _MORE_THAN_A_CLICK
        )
        if more:
            if not isinstance(call.arguments.get("window"), str):
                return self._error("Name the window, from local_windows.", computer.name)
            asked = _more_than_a_click(call.arguments, computer.platform)
            if isinstance(asked, str):
                return self._error(asked, computer.name)
            step = asked
        elif call.shows_screen:
            step = self._step(call, computer.platform)
        if step is not None:
            # A bot without leave to read gets the action done, and nothing is pictured for it.
            seen = call if call.shows_screen else replace(call, shows_picture=False)
            shown = await self._act(seen, computer, step)
            if more and shown is not None and _UNKNOWN_STEP in _said(shown):
                return self._error(_OLD_COMPUTER, computer.name)
            if shown is not None:
                return shown if call.shows_screen else without_screen(shown)
            if more:
                return self._error(_OLD_COMPUTER, computer.name)
        running = 0.0
        if call.tool_name in _COMMANDS:
            # A command may run longer than any other call is waited for.
            allowed = min(self._timeout(call.arguments), self._longest)
            request["timeoutSeconds"] = allowed
            running = allowed + _MARGIN
        elif call.tool_name == "local.browser" and call.arguments.get("action") == "handoff":
            running = _HANDOFF_SECONDS + _MARGIN
        result = await self._ask(call, computer, kind, request, call.wait_seconds, running)
        if result is None:
            return self._error("The computer did not finish this call in time.", computer.name)
        self.answered = True
        if (
            call.tool_name == "local.browser"
            and call.arguments.get("action") == "screenshot"
            and not result.is_error
        ):
            fitted = await fit_image(result.picture) if result.picture else None
            if not fitted:
                return self._error(
                    "No usable screenshot arrived. Use read on this tab.", computer.name
                )
            data, media, width, height = fitted
            viewport = result.result if isinstance(result.result, dict) else {}
            return ToolOutcome(
                {
                    "computer": computer.name,
                    "width": width,
                    "height": height,
                    "cssWidth": viewport.get("cssWidth"),
                    "cssHeight": viewport.get("cssHeight"),
                },
                picture=(data, media),
            )
        if call.tool_name == "local.show":
            return self._marks_shown(computer, result)
        outcome = self._outcome(call.tool_name, computer, result)
        if call.tool_name == "local.browser" and not result.is_error:
            return await self._tab_pictured(call, outcome, result.picture)
        if (
            call.tool_name == "local.look"
            and call.arguments.get("treeOnly") is not True
            and not result.is_error
            and result.picture
        ):
            picture = await _picture_of(result)
            if picture is not None:
                return ToolOutcome(outcome.result, picture=picture)
            return self._error(
                "The screen picture was invalid. Read the window again.", computer.name
            )
        if (
            call.shows_screen
            and call.tool_name == "local.open"
            and computer.platform == "android"
            and not outcome.is_error
        ):
            return await self._opened(call, computer, outcome)
        if call.tool_name == "local.type" and not call.shows_screen:
            return without_screen(outcome)
        return outcome

    async def _ask(
        self,
        call: ConnectorCall,
        computer: _Computer,
        kind: str,
        request: Mapping[str, object],
        seconds: float,
        running: float = 0,
    ) -> JobResult | None:
        return await self._broker.ask(
            call.space_id,
            call.user_id,
            computer.id,
            call.tool_call_id,
            kind,
            dict(request),
            bot_id=call.bot_id,
            unattended=call.unattended,
            shared=call.shared,
            timeout_seconds=seconds,
            running_seconds=running,
        )

    @staticmethod
    def _step(call: ConnectorCall, platform: str) -> dict[str, object] | None:
        """The action as the one step of a queue, which answers with the window it left.

        Reading a window forgets its last picture. So an action at a point of that picture brings
        the next one back, or stays an ordinary job when the bot's model cannot see it. Typing
        with no element may follow a picture, so it stays an ordinary job too.
        """
        given = call.arguments
        point = {key: given[key] for key in ("x", "y") if given.get(key) is not None}
        if not isinstance(given.get("window"), str) or (point and not call.shows_picture):
            return None
        element = given.get("element")
        match call.tool_name:
            case "local.click" if element is not None or point:
                step = {
                    "do": "click",
                    "element": element,
                    **point,
                    "button": given.get("button"),
                    "twice": given.get("double"),
                }
            case "local.type" if element is not None:
                step = {"do": "type", "element": element, "text": given.get("text")}
            # A repeat has a job of its own, and Home leaves the window altogether.
            case "local.key" if "repeat" not in given and not _is_home(given, platform):
                step = {"do": "key", "keys": given.get("keys")}
            case "local.scroll":
                step = {
                    "do": "scroll",
                    "element": element,
                    **point,
                    "direction": given.get("direction"),
                    "amount": 3 if given.get("amount") is None else given["amount"],
                }
            case _:
                return None
        return {key: value for key, value in step.items() if value is not None}

    async def _act(
        self, call: ConnectorCall, computer: _Computer, step: Mapping[str, object]
    ) -> ToolOutcome | None:
        """Does one action and reads its window in the same trip, or None when nothing was done
        because the computer does not know how."""
        window = call.arguments["window"]
        # Reading a window forgets its last picture, so a bot that goes by one gets the next.
        given = call.arguments
        picture = call.shows_picture and any(given.get(at) is not None for at in ("x", "toX"))
        settle = _SETTLE_MS
        if computer.platform == "android":
            settle = _ANDROID_SIGHT_SETTLE_MS if picture else _ANDROID_SETTLE_MS
        result = await self._ask(
            call,
            computer,
            "screen_click",
            {
                "run": call.run_id.hex,
                "conversation": call.thread_id.hex,
                "window": window,
                "steps": [dict(step)],
                "bot": computer.bot_name,
                "picture": picture,
                "frame": True,
                **({"quality": _PICTURE_QUALITY} if picture else {}),
                # Calls side by side name elements by the numbers of one look, so none may read.
                **({"settleMs": settle} if call.shows_screen else {"read": False}),
            },
            call.wait_seconds,
        )
        if result is None:
            return self._error("The computer did not finish this call in time.", computer.name)
        value = result.result if isinstance(result.result, dict) else {}
        if result.is_error and value.get("error") in NO_QUEUE:
            return None
        self.answered = True
        # A computer that is paused or busy refuses the job as it refuses any other.
        if result.is_error or (value.get("done") is False and "ran" not in value):
            return self._outcome(call.tool_name, computer, result)
        ran, stop = value.get("ran"), value.get("stop")
        # A phone paused or locked right after the action still says that it ran.
        if (
            type(ran) is not int
            or ran not in (0, 1)
            or stop not in ("done", "refused", "timeout", "ambiguous")
            or (ran == 0 and stop == "done")
            # It broke off part way, so the input may be on the screen already.
            or (ran == 0 and value.get("note") == _BROKE_OFF)
        ):
            return self._error(
                "The computer did not confirm the action. Read the window before trying again.",
                computer.name,
            )
        output: dict[str, object] = {"computer": computer.name, "done": ran == 1}
        for key in ("note", "reason"):
            if isinstance(value.get(key), str):
                output[key] = value[key]
        if isinstance(value.get("names"), list):
            output["names"] = value["names"]
        if not call.shows_screen:
            # An older computer has read the window all the same.
            note = output.get("note")
            if stop == "done":
                # Then a note is about the reading, and would sound as if the action had failed.
                output.pop("note", None)
                if note or "tree" in value:
                    output["note"] = _RENUMBERED
            elif "tree" in value and note != _UNKNOWN_STEP:
                output["note"] = f"{note} {_RENUMBERED}" if note else _RENUMBERED
            return ToolOutcome(cast("JsonValue", output))
        output.update(_shown(window, value, result.truncated))
        seen = await _picture_of(result) if picture else None
        if stop == "done" and "screen" not in output and not picture and call.shows_picture:
            # A window without words, such as a game, is seen by its picture.
            result = await self._look(call, computer, window) or result
            seen = await _picture_of(result)
            # The words may have come by now, and reading them numbered the elements anew.
            late = result.result if isinstance(result.result, dict) else {}
            output.update(_shown(window, late, result.truncated))
        if seen is not None:
            size = cast("Mapping[str, object]", result.result)
            screen = cast("dict[str, object]", output.get("screen", {"window": window}))
            output["screen"] = {
                **screen,
                "picture": {"width": size["width"], "height": size["height"]},
            }
        if stop == "done":
            # The action is done, so a note can only be about the reading. On its own it sounds as
            # if the action had failed, and the bot would do it again.
            why = output.pop("note", None)
            if "screen" not in output or (picture and seen is None):
                output["note"] = f"{_UNREAD} {why}" if why else _UNREAD
        return ToolOutcome(cast("JsonValue", output), picture=seen)

    async def _look(
        self, call: ConnectorCall, computer: _Computer, window: object, *, tree: bool = False
    ) -> JobResult | None:
        """Reads a window after an action that is done, so a failure here is only a missing answer."""
        try:
            read = await self._ask(
                call,
                computer,
                "screen_look",
                {
                    "run": call.run_id.hex,
                    "conversation": call.thread_id.hex,
                    "window": window,
                    **({"treeOnly": True} if tree else {"quality": _PICTURE_QUALITY}),
                    "bot": computer.bot_name,
                    "frame": True,
                },
                _READ_SECONDS,
            )
        except _UNANSWERED:
            return None
        return read if read is not None and not read.is_error else None

    @staticmethod
    async def _tab_pictured(
        call: ConnectorCall, outcome: ToolOutcome, content: bytes | None
    ) -> ToolOutcome:
        """Adds the picture a tab sent with its page. When it did not arrive or cannot be read, the
        action stands and the page does not speak of a picture."""
        fitted = await fit_image(content) if content and call.shows_picture else None
        shown = outcome.result.get("result") if isinstance(outcome.result, dict) else None
        page = shown.get("page") if isinstance(shown, dict) else None
        size = page.pop("picture", None) if isinstance(page, dict) else None
        if not fitted or not isinstance(page, dict) or not isinstance(size, dict):
            return outcome
        data, media, width, height = fitted
        page["picture"] = {**size, "width": width, "height": height}
        return replace(outcome, picture=(data, media))

    async def _opened(
        self, call: ConnectorCall, computer: _Computer, outcome: ToolOutcome
    ) -> ToolOutcome:
        """Adds the window of the app a phone just opened, and what it shows.

        The app is open already. A reading that fails is left out and never makes that a failure.
        """
        app = call.arguments.get("app")
        opened = outcome.result
        if not isinstance(app, str) or not isinstance(opened, dict) or opened.get("done") is False:
            return outcome
        base = {
            "run": call.run_id.hex,
            "conversation": call.thread_id.hex,
            "bot": computer.bot_name,
        }
        try:
            listed = await self._ask(call, computer, "screen_windows", base, _READ_SECONDS)
        except _UNANSWERED:
            return outcome
        if listed is None or listed.is_error or not isinstance(listed.result, dict):
            return outcome
        window = _window_of(app, listed.result.get("windows"))
        if window is None:
            return outcome
        read = await self._look(call, computer, window, tree=True)
        value = read.result if read is not None else None
        shown = _shown(window, value if isinstance(value, dict) else {}, False)
        return ToolOutcome({**opened, "window": window, **cast("dict[str, JsonValue]", shown)})

    async def _choose(self, call: ConnectorCall) -> _Computer | str:
        async with TenantScope(
            self._pool.raw_pool, TenantContext(call.space_id, call.user_id)
        ).begin() as work:
            rows = await work.connection.fetch(
                """SELECT c.id,c.name,c.platform,c.folders,c.agents,c.screen,
                          c.allow_routines,c.allow_shared,b.name bot_name
                     FROM tool_calls tc JOIN runs r ON r.id=tc.run_id
                     JOIN runs root ON root.id=r.root_run_id
                     JOIN threads h ON h.id=root.thread_id
                     JOIN bots b ON b.id=r.bot_id
                     JOIN connectors c ON c.space_id=r.space_id
                       AND c.audience_user_id=r.principal_user_id
                    WHERE tc.id=$1 AND tc.run_id=$2 AND r.bot_id=$3 AND tc.tool_name IN ($5::text,replace($5::text,'.','_'))
                      AND r.principal_user_id=$4 AND tc.status='running'
                      AND r.cancel_requested_at IS NULL AND root.cancel_requested_at IS NULL
                      AND r.status IN ('queued','running','waiting')
                      AND root.status IN ('queued','running','waiting')
                      AND r.lease_owner IS NOT NULL AND r.lease_expires_at>clock_timestamp()
                      AND EXISTS(SELECT 1 FROM effective_grants(r.bot_id) g
                                  WHERE g.tool_id=tc.tool_id AND g.effect IN ('ask','allow'))
                      AND (tc.tool_name NOT IN ('local.browser','local_browser') OR (
                        root.trigger='message' AND h.audience_user_id=root.principal_user_id
                        AND r.principal_user_id=root.principal_user_id))
                      AND c.paired_at IS NOT NULL AND c.last_seen_at>now()-interval '60 seconds'
                      AND (NOT c.only_chosen_bots OR EXISTS(
                        SELECT 1 FROM connector_bots cb
                         WHERE cb.connector_id=c.id AND cb.bot_id=r.bot_id))
                    ORDER BY c.name,c.id""",
                call.tool_call_id,
                call.run_id,
                call.bot_id,
                call.user_id,
                call.tool_name,
            )
            await work.commit()
        eligible = [row for row in rows if self._capable(call, row)]
        selected = call.arguments.get("computer")
        if selected is not None and not isinstance(selected, str):
            return "The computer name is invalid."
        if selected:
            folded = selected.casefold()
            eligible = [
                row
                for row in eligible
                if str(row["id"]) == selected or str(row["name"]).casefold() == folded
            ]
        if not eligible:
            return "No allowed connected computer can run this call."
        if len(eligible) != 1:
            return "Name which connected computer to use."
        row = eligible[0]
        return _Computer(row["id"], row["name"], row["platform"], row["bot_name"])

    @staticmethod
    def _capable(call: ConnectorCall, row: asyncpg.Record) -> bool:
        if call.unattended and not row["allow_routines"]:
            return False
        if call.shared and not row["allow_shared"]:
            return False
        if call.tool_name == "local.browser":
            return bool(row["platform"] == "browser" and not call.unattended and not call.shared)
        if row["platform"] == "browser":
            return False
        if call.tool_name in _SCREEN_TOOLS:
            return row["screen"] is not None
        if call.tool_name == "local.agent":
            return bool(row["folders"] and row["agents"])
        return bool(row["folders"])

    @staticmethod
    def _request(call: ConnectorCall, computer: _Computer) -> dict[str, object]:
        arguments = {key: value for key, value in call.arguments.items() if key != "computer"}
        if call.tool_name == "local.run":
            return {
                "command": arguments.get("command"),
                "folder": arguments.get("folder"),
                "timeoutSeconds": ConnectorExecution._timeout(arguments),
            }
        if call.tool_name == "local.agent":
            return {
                "prompt": arguments.get("prompt"),
                "agent": arguments.get("agent"),
                "folder": arguments.get("folder"),
                "conversation": call.thread_id.hex,
                "timeoutSeconds": ConnectorExecution._timeout(arguments),
            }
        if call.tool_name == "local.browser":
            if arguments.get("action") == "pilot" or "plan" in arguments:
                raise ValueError("A raw browser plan cannot be sent to a browser.")
            return {
                **{
                    key: value
                    for key, value in arguments.items()
                    if key not in ("plan", "question")
                },
                "bot": computer.bot_name,
                "botId": str(call.bot_id),
                "conversation": str(call.root_thread or call.thread_id),
                "run": str(call.root_run or call.run_id),
                # An add-on that does not know these answers as before.
                **(
                    {"read": True, **({"picture": True} if call.shows_picture else {})}
                    if call.shows_screen and arguments.get("action") in _PAGE_ACTIONS
                    else {}
                ),
                **({} if arguments.get("action") in _UNPICTURED_ACTIONS else {"frame": True}),
            }
        if call.tool_name in _SCREEN_TOOLS:
            allowed = _ARGUMENTS[call.tool_name]
            return {
                **{key: value for key, value in arguments.items() if key in allowed},
                "run": call.run_id.hex,
                "conversation": call.thread_id.hex,
                **(
                    {"quality": _PICTURE_QUALITY}
                    if call.tool_name == "local.look" and arguments.get("treeOnly") is not True
                    else {}
                ),
                "bot": computer.bot_name,
                **({"frame": True} if call.tool_name in _FRAMED else {}),
            }
        return arguments

    @staticmethod
    def _timeout(arguments: Mapping[str, object]) -> int:
        value = arguments.get("timeout_seconds", 60)
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 60

    @staticmethod
    def _outcome(tool: str, computer: _Computer, result: JobResult) -> ToolOutcome:
        if result.is_error:
            supplied = result.result.get("error") if isinstance(result.result, dict) else None
            reason = supplied if isinstance(supplied, str) else "The computer could not do that."
            return ConnectorExecution._error(reason, computer.name)
        if tool == "local.run":
            value = result.result if isinstance(result.result, dict) else {}
            stdout = "".join(text for stream, text in result.output if stream != "stderr")
            stderr = "".join(text for stream, text in result.output if stream == "stderr")
            output: dict[str, object] = {
                "computer": computer.name,
                "exit_code": value.get("exitCode"),
                "stdout": stdout,
                "stderr": stderr,
                "platform": value.get("platform", computer.platform),
            }
            if result.truncated:
                output["truncated"] = True
            if value.get("timedOut") is True:
                output["error"] = "The command did not finish within its time limit."
            return ToolOutcome(cast("JsonValue", output))
        if tool == "local.browser":
            return ToolOutcome(
                cast("JsonValue", {"computer": computer.name, "result": result.result})
            )
        value = (
            dict(result.result) if isinstance(result.result, dict) else {"result": result.result}
        )
        value = {"computer": computer.name, **value}
        if result.truncated:
            value["truncated"] = True
        return ToolOutcome(cast("JsonValue", value))

    @staticmethod
    def _marks_shown(computer: _Computer, result: JobResult) -> ToolOutcome:
        """Only whether the marks are there. This tool gives no leave to see the screen, and a
        server or a computer that does not know marks takes the job for a look."""
        value = result.result if isinstance(result.result, dict) else {}
        if result.is_error:
            if value.get("error") in _NO_MARKS:
                return ConnectorExecution._error(_OLD_FOR_MARKS, computer.name)
            if value.get("error") in _NO_JOBS:
                return ConnectorExecution._outcome("local.show", computer, result)
            return ConnectorExecution._error("The computer could not do that.", computer.name)
        done = value.get("done")
        if not isinstance(done, bool):
            return ConnectorExecution._error(_OLD_FOR_MARKS, computer.name)
        shown: dict[str, object] = {"computer": computer.name, "done": done}
        if isinstance(note := value.get("note"), str):
            shown["note"] = note
        return ToolOutcome(cast("JsonValue", shown))

    @staticmethod
    def _error(reason: str, computer: str | None = None) -> ToolOutcome:
        value: dict[str, object] = {"error": reason}
        if computer is not None:
            value = {"computer": computer, **value}
        return ToolOutcome(cast("JsonValue", value), True)


def without_screen(outcome: ToolOutcome) -> ToolOutcome:
    """The outcome of an action without what the computer shows."""
    value = outcome.result
    if not isinstance(value, dict):
        return replace(outcome, picture=None)
    kept = {key: item for key, item in value.items() if key not in ("screen", "window", "names")}
    tab = kept.get("result")
    if isinstance(tab, dict):
        kept["result"] = {key: item for key, item in tab.items() if key != "page"}
    return replace(outcome, result=kept, picture=None)


def _said(outcome: ToolOutcome) -> tuple[object, ...]:
    value = outcome.result if isinstance(outcome.result, dict) else {}
    return value.get("note"), value.get("error")


def _more_than_a_click(given: Mapping[str, object], platform: str) -> dict[str, object] | str:
    """The step of a drag, a click with keys held, or a menu item, or why there is none."""
    places = {key: given[key] for key in ("element", "x", "y") if given.get(key) is not None}
    ends = {
        key: given[name]
        for key, name in (("element", "toElement"), ("x", "toX"), ("y", "toY"))
        if given.get(name) is not None
    }
    holding, menu = given.get("holding"), given.get("menu")
    if any(not str(place.get("element", "-")).strip() for place in (places, ends)):
        return "Name an element by its number in the window's tree."
    if sum((bool(ends), holding is not None, menu is not None)) != 1:
        return "Give one of a place to drag to, keys to hold, or a menu item."
    plain = given.get("button") in (None, "left") and not given.get("double")
    if menu is not None:
        if places or not plain:
            return "A menu item needs no place, button or double click."
        if platform == "android":
            return "A phone has no menu bar."
        return {"do": "menu", "path": menu}
    if holding is not None:
        if not plain:
            return "A click with keys held is one click of the left button."
        if platform == "android":
            return "A phone has no keys to hold during a click."
        return {"do": "click_holding", **places, "keys": holding}
    if not plain or not places:
        return "A drag goes from element, or x and y, to toElement, or toX and toY."
    stroke: dict[str, object] = {"points": [places, ends], "ms": _DRAG_MS}
    if platform == "android":
        # A phone picks a thing up when the finger first rests on it.
        stroke["holdMs"] = 650
    return {"do": "touch", "strokes": [stroke]}


def _is_home(given: Mapping[str, object], platform: str) -> bool:
    keys = given.get("keys")
    names = [str(key).casefold() for key in keys] if isinstance(keys, list) else []
    return names == ["home"] or (platform == "android" and names == ["super"])


async def _picture_of(result: JobResult) -> tuple[bytes, str] | None:
    """The picture a computer sent, when it can be read and has the size the points go by."""
    fitted = await fit_image(result.picture) if result.picture else None
    if not fitted or not isinstance(result.result, dict):
        return None
    data, media, width, height = fitted
    if (width, height) != (result.result.get("width"), result.result.get("height")):
        return None
    return data, media


def _shown(window: object, value: Mapping[str, object], cut: bool) -> dict[str, object]:
    """The screen an action left, short enough to come with every action."""
    tree = value.get("tree")
    if not isinstance(tree, str) or not tree.strip():
        return {}
    screen: dict[str, object] = {"window": window, "tree": tree, "ids": _SHOWN_IDS}
    if len(tree) > _MAX_SHOWN_TREE:
        kept = tree[: _MAX_SHOWN_TREE + 1].rpartition("\n")[0]
        screen["tree"] = kept or tree[:_MAX_SHOWN_TREE]
        cut = True
    if cut or value.get("truncated") is True:
        screen["truncated"] = True
    return {"screen": screen}


def _window_of(app: str, windows: object) -> str | None:
    """The window of the app that was asked for, by its name or its package."""
    asked = app.strip().casefold()
    for window in windows if isinstance(windows, list) else ():
        if not isinstance(window, dict) or window.get("usable") is False:
            continue
        names = (window.get("app"), window.get("packageName"))
        found = window.get("id")
        if isinstance(found, str) and any(
            isinstance(name, str) and name.casefold() == asked for name in names
        ):
            return found
    return None
