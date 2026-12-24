"""Resolve installed desktop programs and launch only the exact program found.

Port of ``DesktopPrograms.cs`` and the safe parts of ``DesktopOpening.cs`` from
``dotnet-final``. The rules that read each system's records are pure functions over data;
``SystemOpening`` supplies the reads through ``OpeningReads`` and implements the
``DesktopOpening`` protocol used by ``CuaDriverScreen``.

The only link accepted is an ``https://`` web link. It is placed only where an app's own
desktop entry or registered command explicitly takes one, never as a command line or shell
input. ``start`` launches only a program this opener resolved, once, with its full program
file and argument tuple, no shell, and only after the caller's consent step (``ScreenJobs``)
has let the opening through.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import logging
import os
import re
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

from drover.desktop_screen import sentences as msg
from drover.desktop_screen.checks import current_system
from drover.desktop_screen.constants import MAX_APP_NAME_CHARACTERS, MAX_LINK_CHARACTERS
from drover.desktop_screen.driver_screen import DesktopProgram
from drover.desktop_screen.errors import ConnectorRefusedError
from drover.desktop_screen.limits import ScreenLimits, has_control
from drover.desktop_screen.names import shown

_LOGGER = logging.getLogger(__name__)

MAX_APPS: Final = 4000
MAX_NAMES_LISTED: Final = 8
MAX_RESOLVED: Final = 64
MAX_DESKTOP_ENTRY_BYTES: Final = 64 * 1024
MAX_PLIST_BYTES: Final = 1024 * 1024
MAX_HELPER_OUTPUT_BYTES: Final = 2 * 1024 * 1024
MAX_ARGUMENTS: Final = 64
MAX_ARGUMENT_CHARACTERS: Final = 4096
MAX_NAME_CHARACTERS: Final = 512
ASK_LIMIT_SECONDS: Final = 20.0

NOT_AN_APP_SENTENCE: Final = (
    "This computer cannot say which program that would start, so a bot cannot open it."
)
NO_LINK_APP_SENTENCE: Final = "This computer has no app set to open web links."
UNSAFE_LINK_SENTENCE: Final = "This computer opens only web links that start with https://."
UNRESOLVED_PROGRAM_SENTENCE: Final = (
    "This computer starts only the program it found for this opening."
)

_MAC_FOLDERS: Final = (
    "/Applications",
    "/Applications/Utilities",
    "/System/Applications",
    "/System/Applications/Utilities",
)
_LINUX_EXTRA_FOLDERS: Final = (
    "/var/lib/flatpak/exports/share",
    "/var/lib/snapd/desktop",
)
_DEFAULT_DATA_FOLDERS: Final = ("/usr/local/share", "/usr/share")

ProgramSignature = tuple[str, str, str, tuple[str, ...], str | None, tuple[str, ...]]


def _is_rooted_path(path: str) -> bool:
    if not path or has_control(path):
        return False
    if path.startswith("/"):
        return True
    if path.startswith("\\\\"):
        return True
    return (
        len(path) >= 3
        and path[0].isascii()
        and path[0].isalpha()
        and path[1] == ":"
        and path[2] in ("\\", "/")
    )


def _safe_text(text: str) -> bool:
    return isinstance(text, str) and not has_control(text)


def _valid_https_link(link: str | None) -> bool:
    if not isinstance(link, str) or not 1 <= len(link) <= MAX_LINK_CHARACTERS:
        return False
    if not _safe_text(link) or any(character.isspace() for character in link):
        return False
    if "\\" in link or link[:8].lower() != "https://":
        return False
    try:
        parsed = urlsplit(link)
        port = parsed.port
    except ValueError:
        return False
    del port
    return (
        parsed.scheme.lower() == "https"
        and bool(parsed.hostname)
        and parsed.netloc != ""
        and parsed.username is None
        and parsed.password is None
    )


def _valid_app_name(app: str) -> bool:
    if not isinstance(app, str):
        return False
    wanted = app.strip()
    return (
        bool(wanted)
        and len(wanted) <= MAX_APP_NAME_CHARACTERS
        and not has_control(app)
        and not wanted.startswith("-")
    )


def _safe_arguments(arguments: Sequence[str]) -> bool:
    if len(arguments) > MAX_ARGUMENTS:
        return False
    return all(
        isinstance(argument, str)
        and _safe_text(argument)
        and len(argument) <= MAX_ARGUMENT_CHARACTERS
        for argument in arguments
    )


def _safe_program_file(file: str, app_id: str) -> bool:
    return (
        isinstance(file, str)
        and _is_rooted_path(file)
        and _safe_text(file)
        and len(file) <= MAX_ARGUMENT_CHARACTERS
        and isinstance(app_id, str)
        and _safe_text(app_id)
        and ScreenLimits.identity(app_id) is not None
        and not ScreenLimits.runs_code(app_id)
        and not ScreenLimits.runs_code(file)
    )


# ---------------------------------------------------------------------------
# The rules of each system's records (DesktopPrograms.cs)
# ---------------------------------------------------------------------------


def program_name(file: str) -> str:
    """The name of a program file with no folder and no ``.exe`` ending."""
    name = file[max(file.rfind("/"), file.rfind("\\")) + 1 :]
    return name[:-4] if name.casefold().endswith(".exe") else name


def named(programs: Sequence[DesktopProgram], name: str) -> DesktopProgram:
    """The one program ``name`` means, or a refusal that lists the candidates."""
    wanted = name.strip()
    label = shown(wanted, "that app")

    if wanted:
        matchers: tuple[Callable[[str], bool], ...] = (
            lambda value: value.casefold() == wanted.casefold(),
            lambda value: value.casefold().startswith(wanted.casefold()),
            lambda value: wanted.casefold() in value.casefold(),
        )
        for fits in matchers:
            found: list[DesktopProgram] = []
            seen: set[tuple[str, tuple[str, ...]]] = set()
            for program in programs:
                candidates = (program.name, *program.aliases)
                if not any(fits(candidate.strip()) for candidate in candidates):
                    continue
                key = (program.file, program.arguments)
                if key in seen:
                    continue
                seen.add(key)
                found.append(program)
            if len(found) == 1:
                return found[0]
            if len(found) > 1:
                names = ", ".join(
                    shown(program.name, program.app_id) for program in found[:MAX_NAMES_LISTED]
                )
                raise ConnectorRefusedError(
                    f"Several apps fit {label}: {names}. Give one of those names whole."
                )

    raise ConnectorRefusedError(
        f"No app on this computer is called {label}. Name it as the system shows it."
    )


class DesktopPrograms:
    """Names kept from ``DesktopPrograms.cs`` for callers that mirror the reference."""

    max_names_listed: Final = MAX_NAMES_LISTED
    not_an_app_sentence: Final = NOT_AN_APP_SENTENCE
    no_link_app_sentence: Final = NO_LINK_APP_SENTENCE

    @staticmethod
    def named(programs: Sequence[DesktopProgram], name: str) -> DesktopProgram:
        return named(programs, name)

    @staticmethod
    def program_name(file: str) -> str:
        return program_name(file)


@dataclass(frozen=True, slots=True)
class DesktopEntry:
    id: str
    name: str
    exec_line: str
    try_exec: str | None = None
    listed: bool = True
    deleted: bool = False
    in_terminal: bool = False
    terminal_emulator: bool = False


_WRAPPERS: Final = frozenset({"env", "setsid", "nohup", "systemd-run", "nice", "timeout"})
_LAUNCHERS: Final = frozenset({"flatpak", "snap", "gio", "gtk-launch", "gtk4-launch", "xdg-open"})
_OPTIONS_WITH_VALUE: Final = frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"})


class DesktopEntries:
    """Linux desktop entries: parsing and the program an entry starts."""

    @staticmethod
    def parse(id: str, text: str) -> DesktopEntry | None:
        text = text.removeprefix("\ufeff")
        keys: dict[str, str] = {}
        in_entry = False
        for raw in text.split("\n"):
            line = raw.strip()
            if line.startswith("["):
                in_entry = line == "[Desktop Entry]"
                continue
            equals = line.find("=")
            if not in_entry or line.startswith("#") or equals <= 0:
                continue
            key = line[:equals].strip()
            if key not in keys:
                keys[key] = DesktopEntries._unescaped(line[equals + 1 :].strip())

        if keys.get("Type") != "Application" or not keys.get("Name") or not keys.get("Exec"):
            return None
        categories = keys.get("Categories") or ""
        return DesktopEntry(
            id=id,
            name=keys["Name"],
            exec_line=keys["Exec"],
            try_exec=keys.get("TryExec"),
            listed=keys.get("NoDisplay") != "true" and keys.get("Hidden") != "true",
            deleted=keys.get("Hidden") == "true",
            in_terminal=keys.get("Terminal") == "true",
            terminal_emulator=any(
                category.strip().casefold() == "terminalemulator"
                for category in categories.split(";")
            ),
        )

    @staticmethod
    def words(exec_line: str) -> list[str]:
        words: list[str] = []
        word: list[str] = []
        started = False
        quoted = False
        at = 0
        while at < len(exec_line):
            character = exec_line[at]
            if quoted and character == "\\" and at + 1 < len(exec_line):
                at += 1
                word.append(exec_line[at])
            elif character == '"':
                quoted = not quoted
                started = True
            elif not quoted and character.isspace():
                if started:
                    words.append("".join(word))
                    word.clear()
                    started = False
            else:
                word.append(character)
                started = True
            at += 1
        if started:
            words.append("".join(word))
        return words

    @staticmethod
    def program(
        entry: DesktopEntry,
        link: str | None,
        find: Callable[[str], str | None],
    ) -> DesktopProgram | None:
        if link is not None and not _valid_https_link(link):
            return None
        if entry.deleted or entry.in_terminal or entry.terminal_emulator:
            return None
        if entry.try_exec and find(entry.try_exec) is None:
            return None

        words = DesktopEntries.words(entry.exec_line)
        if not words or "%" in words[0]:
            return None
        file = find(words[0])
        if file is None or not _is_rooted_path(file) or not _safe_text(file):
            return None

        run = DesktopEntries._run(words, find)
        if run is None or DesktopEntries._runs_anything(run, words):
            return None

        arguments, takes_link = DesktopEntries._expanded(words[1:], entry.name, link)
        if link is not None and not takes_link:
            return None
        if not _safe_arguments(arguments):
            return None

        app_id = entry.id.replace(".desktop", "") if run in _LAUNCHERS else run
        if not _safe_program_file(file, app_id):
            return None
        return DesktopProgram(
            name=entry.name,
            app_id=app_id,
            file=file,
            arguments=tuple(arguments),
            link=link,
        )

    @staticmethod
    def run_file(entry: DesktopEntry, find: Callable[[str], str | None]) -> str | None:
        words = DesktopEntries.words(entry.exec_line)
        if not words:
            return None
        return DesktopEntries._unwrapped(words, find)

    @staticmethod
    def _unwrapped(words: list[str], find: Callable[[str], str | None]) -> str | None:
        at = 0
        while at < len(words):
            file = find(words[at])
            if file is None or not _is_rooted_path(file) or not _safe_text(file):
                return None
            name = program_name(file).casefold()
            if name not in _WRAPPERS:
                return file
            at = DesktopEntries._after_options(words, at + 1, name == "env")
        return None

    @staticmethod
    def _after_options(words: list[str], at: int, assignments: bool) -> int:
        while at < len(words):
            word = words[at]
            if word == "--":
                return at + 1
            if word in _OPTIONS_WITH_VALUE:
                at += 2
            elif word.startswith("-") or (assignments and "=" in word and not word.startswith("/")):
                at += 1
            else:
                return at
        return at

    @staticmethod
    def _run(words: list[str], find: Callable[[str], str | None]) -> str | None:
        file = DesktopEntries._unwrapped(words, find)
        if file is None:
            return None
        return program_name(file).casefold()

    @staticmethod
    def _runs_anything(run: str, words: Sequence[str]) -> bool:
        if ScreenLimits.runs_code(run):
            return True
        if run not in _LAUNCHERS:
            return False
        for word in words:
            if word == "--shell":
                return True
            if word.startswith("--command=") and ScreenLimits.runs_code(word[len("--command=") :]):
                return True
        return False

    @staticmethod
    def _expanded(words: Sequence[str], name: str, link: str | None) -> tuple[list[str], bool]:
        arguments: list[str] = []
        takes_link = False
        for word in words:
            has_link = "%u" in word or "%U" in word
            takes_link = takes_link or has_link
            if has_link and link is None:
                continue
            expanded = DesktopEntries._fields(word, name, link)
            if expanded:
                arguments.append(expanded)
        return arguments, takes_link

    @staticmethod
    def _fields(word: str, name: str, link: str | None) -> str:
        expanded: list[str] = []
        at = 0
        while at < len(word):
            if word[at] != "%" or at + 1 == len(word):
                expanded.append(word[at])
                at += 1
                continue
            at += 1
            code = word[at]
            if code == "%":
                expanded.append("%")
            elif code in ("u", "U"):
                if link is not None:
                    expanded.append(link)
            elif code == "c":
                expanded.append(name)
            at += 1
        return "".join(expanded)

    @staticmethod
    def _unescaped(value: str) -> str:
        if "\\" not in value:
            return value
        text: list[str] = []
        at = 0
        while at < len(value):
            if value[at] != "\\" or at + 1 == len(value):
                text.append(value[at])
                at += 1
                continue
            at += 1
            code = value[at]
            if code == "s":
                text.append(" ")
            elif code == "n":
                text.append("\n")
            elif code == "t":
                text.append("\t")
            elif code == "r":
                text.append("\r")
            else:
                text.append(code)
            at += 1
        return "".join(text)


class MacProperties:
    """macOS property lists and app bundles."""

    DEFAULT_BROWSER: Final = "com.apple.Safari"
    OPEN_PROGRAM: Final = "/usr/bin/open"
    PLUTIL_PROGRAM: Final = "/usr/bin/plutil"

    @staticmethod
    def strings(xml: str, logger: logging.Logger | None = None) -> dict[str, str]:
        strings: dict[str, str] = {}
        for key, value in MacProperties._pairs(xml, logger):
            if MacProperties._local(value) == "string" and key not in strings:
                strings[key] = "".join(value.itertext())
        return strings

    @staticmethod
    def handler_of(xml: str, scheme: str, logger: logging.Logger | None = None) -> str | None:
        for key, value in MacProperties._pairs(xml, logger):
            if key != "LSHandlers":
                continue
            if MacProperties._local(value) != "array":
                return None
            for handler in list(value):
                if MacProperties._local(handler) != "dict":
                    continue
                strings: dict[str, str] = {}
                valid = True
                pairs = MacProperties._child_pairs(handler)
                for name, item in pairs:
                    if MacProperties._local(item) != "string":
                        continue
                    if name in strings:
                        valid = False
                        break
                    strings[name] = "".join(item.itertext())
                if not valid:
                    continue
                handler_scheme = strings.get("LSHandlerURLScheme")
                if handler_scheme is None or handler_scheme.casefold() != scheme.casefold():
                    continue
                bundle: str | None = (
                    strings.get("LSHandlerRoleAll")
                    if "LSHandlerRoleAll" in strings
                    else strings.get("LSHandlerRoleViewer")
                )
                if bundle and bundle != "-":
                    return bundle
            return None
        return None

    @staticmethod
    def program(
        bundle_folder: str,
        info: dict[str, str],
        link: str | None,
    ) -> DesktopProgram | None:
        if not _is_rooted_path(bundle_folder) or not _safe_text(bundle_folder):
            return None
        if link is not None and not _valid_https_link(link):
            return None
        trimmed = bundle_folder.rstrip("/")
        folder_name = trimmed[trimmed.rfind("/") + 1 :]
        if not folder_name:
            return None
        called = folder_name[:-4] if folder_name.casefold().endswith(".app") else folder_name
        identifier = info.get("CFBundleIdentifier") or ""
        kind = info.get("CFBundlePackageType")
        if not identifier or not _safe_text(identifier) or (kind is not None and kind != "APPL"):
            return None

        names: list[str] = []
        for candidate in (
            info.get("CFBundleDisplayName"),
            info.get("CFBundleName"),
            called,
        ):
            if candidate and candidate not in names:
                names.append(candidate)
        if not names:
            return None
        arguments = ["-a", bundle_folder]
        if link is not None:
            arguments.append(link)
        if not _safe_arguments(arguments) or not _safe_program_file(
            MacProperties.OPEN_PROGRAM, identifier
        ):
            return None
        return DesktopProgram(
            name=names[0],
            app_id=identifier,
            file=MacProperties.OPEN_PROGRAM,
            arguments=tuple(arguments),
            link=link,
            aliases=tuple(names),
        )

    @staticmethod
    def _local(element: ET.Element) -> str:
        tag = element.tag
        return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""

    @staticmethod
    def _dictionary(xml: str, logger: logging.Logger | None = None) -> ET.Element | None:
        target = logger or _LOGGER
        if not isinstance(xml, str) or not xml or len(xml) > MAX_PLIST_BYTES:
            return None
        if "<!ENTITY" in xml.upper():
            # A property list never needs entity declarations; refusing them blocks expansion.
            target.debug("A property list has an entity declaration.")
            return None
        try:
            # Standard library ElementTree does not resolve external entities or fetch DTDs.
            root = ET.fromstring(xml)  # noqa: S314 - DTD/entities are refused above
        except ET.ParseError as error:
            target.debug("A property list is not XML: %s", type(error).__name__)
            return None
        if MacProperties._local(root) == "dict":
            return root
        for child in list(root):
            if MacProperties._local(child) == "dict":
                return child
        return None

    @staticmethod
    def _child_pairs(
        dictionary: ET.Element,
    ) -> list[tuple[str, ET.Element]]:
        children = list(dictionary)
        pairs: list[tuple[str, ET.Element]] = []
        for at in range(0, len(children) - 1, 2):
            if MacProperties._local(children[at]) == "key":
                pairs.append(("".join(children[at].itertext()), children[at + 1]))
        return pairs

    @staticmethod
    def _pairs(xml: str, logger: logging.Logger | None = None) -> list[tuple[str, ET.Element]]:
        dictionary = MacProperties._dictionary(xml, logger)
        return [] if dictionary is None else MacProperties._child_pairs(dictionary)


class WindowsCommands:
    """Windows Start Menu shortcuts and registered URL commands."""

    @staticmethod
    def shortcuts(listing: str) -> list[DesktopProgram]:
        programs: list[DesktopProgram] = []
        for raw in listing.split("\n"):
            line = raw.rstrip("\r")
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) != 2:
                continue
            shortcut, target = parts
            if (
                not target.casefold().endswith(".exe")
                or program_name(target).casefold().startswith("unins")
                or ScreenLimits.runs_code(target)
                or not _safe_text(shortcut)
            ):
                continue
            name = WindowsCommands._name_of_shortcut(shortcut)
            if not name or len(name) > MAX_NAME_CHARACTERS or not _safe_text(name):
                continue
            if not _safe_program_file(target, program_name(target)):
                continue
            programs.append(
                DesktopProgram(
                    name=name,
                    app_id=program_name(target),
                    file=target,
                    arguments=(),
                )
            )
        return programs

    @staticmethod
    def command(command_line: str, name: str, link: str) -> DesktopProgram | None:
        if not _valid_https_link(link):
            return None
        words = WindowsCommands._split(command_line)
        if (
            not words
            or not words[0].casefold().endswith(".exe")
            or ScreenLimits.runs_code(words[0])
            or not _is_rooted_path(words[0])
            or not _safe_text(words[0])
        ):
            return None
        file = words[0]
        app_id = program_name(file)
        if not _safe_program_file(file, app_id):
            return None
        placed = False
        arguments: list[str] = []
        for word in words[1:]:
            if word == "%*":
                continue
            replaced = word.replace("%1", link).replace("%L", link).replace("%l", link)
            placed = placed or replaced != word
            arguments.append(replaced)
        if not placed:
            arguments.append(link)
        if not _safe_arguments(arguments):
            return None
        return DesktopProgram(
            name=name,
            app_id=app_id,
            file=file,
            arguments=tuple(arguments),
            link=link,
        )

    @staticmethod
    def _name_of_shortcut(path: str) -> str:
        file = path[max(path.rfind("/"), path.rfind("\\")) + 1 :]
        return file[:-4] if file.casefold().endswith(".lnk") else file

    @staticmethod
    def _split(command_line: str) -> list[str]:
        words: list[str] = []
        word: list[str] = []
        started = False
        quoted = False
        for character in command_line:
            if character == '"':
                quoted = not quoted
                started = True
            elif not quoted and character.isspace():
                if started:
                    words.append("".join(word))
                    word.clear()
                    started = False
            else:
                word.append(character)
                started = True
        if started:
            words.append("".join(word))
        return words


# ---------------------------------------------------------------------------
# Reading the system and starting the resolved program (DesktopOpening.cs)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OpeningReads:
    """What opening asks of the computer, as functions a test can replace."""

    variable: Callable[[str], str | None]
    run: Callable[[str, tuple[str, ...]], Awaitable[str | None]]
    file_exists: Callable[[str], bool]
    registry: Callable[[str, str | None], str | None]
    start: Callable[[str, tuple[str, ...]], None]

    @classmethod
    def this_computer(cls, logger: logging.Logger | None = None) -> OpeningReads:
        target = logger or _LOGGER

        def registry(key: str, name: str | None) -> str | None:
            return _default_registry(key, name, target)

        return cls(
            variable=lambda name: os.environ.get(name),
            run=_default_run,
            file_exists=os.path.isfile,
            registry=registry,
            start=_default_start,
        )


class SystemOpening:
    """Safe implementation of the ``DesktopOpening`` protocol."""

    def __init__(
        self,
        system: str,
        reads: OpeningReads,
        logger: logging.Logger | None = None,
    ) -> None:
        self.system = system
        self._reads = reads
        self._logger = logger or _LOGGER
        self._gate = threading.Lock()
        self._resolved: OrderedDict[ProgramSignature, int] = OrderedDict()

    async def resolve(self, app: str | None, link: str | None) -> DesktopProgram:
        has_app = app is not None and bool(app.strip())
        has_link = link is not None
        if has_app == has_link:
            raise ConnectorRefusedError(msg.OPEN_WHAT_SENTENCE)
        if has_link:
            if link is None or not _valid_https_link(link):
                raise ConnectorRefusedError(UNSAFE_LINK_SENTENCE)
        elif app is None or not _valid_app_name(app):
            raise ConnectorRefusedError(
                f"The app's name is at most {MAX_APP_NAME_CHARACTERS} characters on one line."
            )
        if self.system not in ("linux", "macos", "windows"):
            raise ConnectorRefusedError(msg.DRIVER_OPEN_REFUSED_SENTENCE)

        if has_link and link is not None:
            program = await self._for_link(link)
            if program is None:
                raise ConnectorRefusedError(NO_LINK_APP_SENTENCE)
        else:
            if app is None:
                raise ConnectorRefusedError(msg.OPEN_WHAT_SENTENCE)
            programs = await self._installed()
            program = named(programs, app)

        if self._signature(program) is None:
            raise ConnectorRefusedError(NOT_AN_APP_SENTENCE)
        self._remember(program)
        return program

    def start(self, program: DesktopProgram) -> None:
        signature = self._signature(program)
        if signature is None:
            raise ConnectorRefusedError(UNRESOLVED_PROGRAM_SENTENCE)
        with self._gate:
            count = self._resolved.get(signature)
            if count is None:
                raise ConnectorRefusedError(UNRESOLVED_PROGRAM_SENTENCE)
            if count <= 1:
                del self._resolved[signature]
            else:
                self._resolved[signature] = count - 1
        try:
            present = self._reads.file_exists(program.file)
        except Exception:  # noqa: BLE001 - an unreadable file check fails closed
            present = False
        if not present:
            raise ConnectorRefusedError(NOT_AN_APP_SENTENCE)
        try:
            self._reads.start(program.file, program.arguments)
        except Exception as error:  # noqa: BLE001 - any launch failure is refused
            self._logger.info("The app could not be started (%s).", type(error).__name__)
            raise ConnectorRefusedError(msg.DRIVER_NOT_DONE_SENTENCE) from None

    def _signature(self, program: DesktopProgram) -> ProgramSignature | None:
        if not isinstance(program, DesktopProgram):
            return None
        if (
            not isinstance(program.name, str)
            or not program.name
            or len(program.name) > MAX_NAME_CHARACTERS
            or not _safe_text(program.name)
            or not isinstance(program.file, str)
            or not _safe_program_file(program.file, program.app_id)
            or not isinstance(program.arguments, tuple)
            or not all(isinstance(argument, str) for argument in program.arguments)
            or not _safe_arguments(program.arguments)
            or not isinstance(program.aliases, tuple)
            or not all(
                isinstance(alias, str)
                and alias
                and len(alias) <= MAX_NAME_CHARACTERS
                and _safe_text(alias)
                for alias in program.aliases
            )
        ):
            return None
        if program.link is not None and not _valid_https_link(program.link):
            return None
        return (
            program.name,
            program.app_id,
            program.file,
            program.arguments,
            program.link,
            program.aliases,
        )

    def _remember(self, program: DesktopProgram) -> None:
        signature = self._signature(program)
        if signature is None:
            raise ConnectorRefusedError(NOT_AN_APP_SENTENCE)
        with self._gate:
            count = self._resolved.get(signature)
            if count is None:
                if len(self._resolved) >= MAX_RESOLVED:
                    self._resolved.popitem(last=False)
                self._resolved[signature] = 1
            else:
                self._resolved[signature] = count + 1
                self._resolved.move_to_end(signature)

    async def _ask(self, program: str, arguments: tuple[str, ...]) -> str | None:
        try:
            async with asyncio.timeout(ASK_LIMIT_SECONDS):
                answer = await self._reads.run(program, arguments)
        except TimeoutError:
            self._logger.debug("An opening lookup timed out.")
            return None
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - any lookup failure fails closed
            self._logger.debug("An opening lookup could not run (%s).", type(error).__name__)
            return None
        return answer if isinstance(answer, str) else None

    # -- Linux ---------------------------------------------------------------

    async def _installed(self) -> list[DesktopProgram]:
        if self.system == "linux":
            return self._linux_apps()
        if self.system == "macos":
            return await self._mac_apps()
        if self.system == "windows":
            return await self._windows_apps()
        raise ConnectorRefusedError(msg.DRIVER_OPEN_REFUSED_SENTENCE)

    async def _for_link(self, link: str) -> DesktopProgram | None:
        if self.system == "linux":
            return await self._linux_handler(link)
        if self.system == "macos":
            return await self._mac_handler(link)
        if self.system == "windows":
            return self._windows_handler(link)
        return None

    def _linux_data_folders(self) -> list[str]:
        home = self._reads.variable("HOME")
        own = self._reads.variable("XDG_DATA_HOME")
        if not own and home:
            own = os.path.join(home, ".local", "share")
        shared_text = self._reads.variable("XDG_DATA_DIRS")
        if shared_text:
            shared = [part for part in shared_text.split(os.pathsep) if part]
        else:
            shared = list(_DEFAULT_DATA_FOLDERS)
        folders = [*shared, *_LINUX_EXTRA_FOLDERS]
        if own:
            folders.insert(0, own)
            folders.append(os.path.join(own, "flatpak", "exports", "share"))
        distinct: list[str] = []
        seen: set[str] = set()
        for folder in folders:
            if folder not in seen and _is_rooted_path(folder) and _safe_text(folder):
                seen.add(folder)
                distinct.append(folder)
        return distinct

    def _linux_entries(self) -> list[DesktopEntry]:
        by_id: dict[str, DesktopEntry | None] = {}
        swapped: set[str] = set()
        find = self._find_on_path
        for data in self._linux_data_folders():
            folder = os.path.join(data, "applications")
            if not os.path.isdir(folder):
                continue
            for file in self._desktop_files(folder):
                try:
                    relative = os.path.relpath(file, folder)
                except ValueError:
                    continue
                entry_id = relative.replace("\\", "-").replace("/", "-")
                entry = self._read_entry(entry_id, file)
                if entry_id not in by_id:
                    by_id[entry_id] = entry
                    continue
                standing = by_id[entry_id]
                if standing is None or entry is None:
                    continue
                shadowed = DesktopEntries.run_file(entry, find)
                if shadowed is not None and DesktopEntries.run_file(standing, find) != shadowed:
                    swapped.add(entry_id)
        entries: list[DesktopEntry] = []
        for entry_id, entry in by_id.items():
            if entry_id not in swapped and entry is not None:
                entries.append(entry)
        return entries

    @staticmethod
    def _desktop_files(folder: str) -> list[str]:
        found: list[str] = []
        try:
            for root, directories, files in os.walk(folder, followlinks=False):
                directories.sort()
                for name in sorted(files):
                    if name.endswith(".desktop"):
                        found.append(os.path.join(root, name))
                        if len(found) >= MAX_APPS:
                            return found
        except OSError:
            return found
        return found

    def _read_entry(self, entry_id: str, file: str) -> DesktopEntry | None:
        try:
            with open(file, "rb") as handle:
                raw = handle.read(MAX_DESKTOP_ENTRY_BYTES)
            text = raw.decode("utf-8", errors="replace")
        except OSError as error:
            self._logger.debug("A desktop entry could not be read: %s", type(error).__name__)
            return None
        return DesktopEntries.parse(entry_id, text)

    def _find_on_path(self, program: str) -> str | None:
        if "/" in program:
            if _is_rooted_path(program) and self._reads.file_exists(program):
                return program
            return None
        path = self._reads.variable("PATH") or ""
        for folder in path.split(os.pathsep):
            if not folder or not _is_rooted_path(folder) or not _safe_text(folder):
                continue
            candidate = os.path.join(folder, program)
            if self._reads.file_exists(candidate):
                return candidate
        return None

    def _linux_apps(self) -> list[DesktopProgram]:
        programs: list[DesktopProgram] = []
        for entry in self._linux_entries():
            if not entry.listed:
                continue
            program = DesktopEntries.program(entry, None, self._find_on_path)
            if program is not None:
                programs.append(program)
        return programs

    async def _linux_handler(self, link: str) -> DesktopProgram | None:
        scheme = urlsplit(link).scheme.lower()
        answer = await self._ask("xdg-mime", ("query", "default", f"x-scheme-handler/{scheme}"))
        entry_id = (answer or "").strip()
        if (
            not entry_id
            or not entry_id.endswith(".desktop")
            or any(character.isspace() for character in entry_id)
            or "/" in entry_id
            or "\\" in entry_id
            or not _safe_text(entry_id)
        ):
            return None
        entry = next((found for found in self._linux_entries() if found.id == entry_id), None)
        if entry is None:
            return None
        return DesktopEntries.program(entry, link, self._find_on_path)

    # -- macOS ---------------------------------------------------------------

    async def _mac_apps(self) -> list[DesktopProgram]:
        home = self._reads.variable("HOME")
        folders = list(_MAC_FOLDERS)
        if home and _is_rooted_path(home) and _safe_text(home):
            folders.append(os.path.join(home, "Applications"))
        programs: list[DesktopProgram] = []
        seen = 0
        for folder in folders:
            if seen >= MAX_APPS:
                break
            try:
                entries = sorted(
                    (
                        entry
                        for entry in os.scandir(folder)
                        if entry.name.casefold().endswith(".app") and entry.is_dir()
                    ),
                    key=lambda entry: entry.name,
                )
            except OSError:
                continue
            for entry in entries:
                if seen >= MAX_APPS:
                    break
                seen += 1
                program = await self._read_bundle(entry.path, None)
                if program is not None:
                    programs.append(program)
        return programs

    async def _read_bundle(self, bundle: str, link: str | None) -> DesktopProgram | None:
        info = await self._property_list(os.path.join(bundle, "Contents", "Info.plist"))
        if info is None:
            return None
        return MacProperties.program(bundle, MacProperties.strings(info, self._logger), link)

    async def _property_list(self, file: str) -> str | None:
        if not _is_rooted_path(file) or not _safe_text(file):
            return None
        try:
            raw = await asyncio.to_thread(_read_file, file, MAX_PLIST_BYTES + 1)
        except OSError as error:
            self._logger.debug("A property list could not be read: %s", type(error).__name__)
            return None
        if len(raw) > MAX_PLIST_BYTES:
            return None
        text = raw.decode("utf-8", errors="replace")
        stripped = text.lstrip()
        if stripped.startswith(("<?xml", "<plist")):
            return text
        return await self._ask(
            MacProperties.PLUTIL_PROGRAM,
            ("-convert", "xml1", "-o", "-", "--", file),
        )

    async def _mac_handler(self, link: str) -> DesktopProgram | None:
        scheme = urlsplit(link).scheme.lower()
        home = self._reads.variable("HOME")
        listing: str | None = None
        if home and _is_rooted_path(home) and _safe_text(home):
            listing = await self._property_list(
                os.path.join(
                    home,
                    "Library",
                    "Preferences",
                    "com.apple.LaunchServices",
                    "com.apple.launchservices.secure.plist",
                )
            )
        wanted = (
            MacProperties.handler_of(listing, scheme, self._logger) if listing is not None else None
        )
        if wanted is None and scheme in ("http", "https"):
            wanted = MacProperties.DEFAULT_BROWSER
        if wanted is None:
            return None
        for found in await self._mac_apps():
            if (
                found.app_id.casefold() == wanted.casefold()
                and len(found.arguments) == 2
                and found.arguments[0] == "-a"
            ):
                return await self._read_bundle(found.arguments[1], link)
        return None

    # -- Windows -------------------------------------------------------------

    async def _windows_apps(self) -> list[DesktopProgram]:
        folders: list[str] = []
        for root in (
            self._reads.variable("ProgramData"),
            self._reads.variable("APPDATA"),
        ):
            if not root or not _is_rooted_path(root) or not _safe_text(root):
                continue
            folder = os.path.join(root, "Microsoft", "Windows", "Start Menu", "Programs")
            if await asyncio.to_thread(os.path.isdir, folder):
                folders.append(folder)
        if not folders:
            return []
        listing = await self._ask(
            "powershell.exe",
            (
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                _shortcut_script(folders),
            ),
        )
        programs = [
            program
            for program in WindowsCommands.shortcuts(listing or "")
            if self._reads.file_exists(program.file)
        ]
        return programs[:MAX_APPS]

    def _windows_handler(self, link: str) -> DesktopProgram | None:
        scheme = urlsplit(link).scheme.lower()
        user_choice = (
            "HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\Shell\\Associations"
            f"\\UrlAssociations\\{scheme}\\UserChoice"
        )
        chosen = self._reads.registry(user_choice, "ProgId")
        if chosen is not None and chosen != "":
            if (
                not _safe_text(chosen)
                or not chosen.strip()
                or any(character in chosen for character in "\\/")
                or chosen in (".", "..")
            ):
                return None
            command = self._reads.registry(
                f"HKEY_CLASSES_ROOT\\{chosen}\\shell\\open\\command", None
            )
        else:
            command = self._reads.registry(
                f"HKEY_CLASSES_ROOT\\{scheme}\\shell\\open\\command", None
            )
        if not command:
            return None
        program = WindowsCommands.command(command, shown(chosen, scheme), link)
        if program is None or not self._reads.file_exists(program.file):
            return None
        return program


# ---------------------------------------------------------------------------
# The real computer reads used by the factory
# ---------------------------------------------------------------------------


def _read_file(file: str, limit: int) -> bytes:
    with open(file, "rb") as handle:
        return handle.read(limit)


def _shortcut_prefix() -> str:
    return (
        "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
        "$shell = New-Object -ComObject WScript.Shell\n"
    )


def _shortcut_suffix() -> str:
    return (
        f" -Filter *.lnk -Recurse -ErrorAction SilentlyContinue | "
        f"Select-Object -First {MAX_APPS} | ForEach-Object {{\n"
        '    "$($_.FullName)`t$($shell.CreateShortcut($_.FullName).TargetPath)"\n'
        "}\n"
    )


def _shortcut_script(folders: Sequence[str]) -> str:
    quoted = ",".join("'" + folder.replace("'", "''") + "'" for folder in folders)
    script = f"{_shortcut_prefix()}Get-ChildItem -LiteralPath {quoted}{_shortcut_suffix()}"
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


_QUOTED_LIST = re.compile(r"^'(?:[^'\x00-\x1f]|'')*'(?:,'(?:[^'\x00-\x1f]|'')*')*$")


def _valid_shortcut_command(encoded: str) -> bool:
    if not encoded or len(encoded) > 256 * 1024:
        return False
    try:
        decoded = base64.b64decode(encoded.encode("ascii"), validate=True)
        script = decoded.decode("utf-16-le")
    except (ValueError, UnicodeError):
        return False
    prefix = _shortcut_prefix()
    suffix = _shortcut_suffix()
    if not script.startswith(prefix) or not script.endswith(suffix):
        return False
    middle = script[len(prefix) : len(script) - len(suffix)]
    marker = "Get-ChildItem -LiteralPath "
    if not middle.startswith(marker):
        return False
    listed = middle[len(marker) :]
    return bool(_QUOTED_LIST.match(listed))


def _helper_allowed(program: str, arguments: tuple[str, ...]) -> bool:
    if program == "xdg-mime":
        return arguments == ("query", "default", "x-scheme-handler/https")
    if program == "/usr/bin/plutil":
        return (
            len(arguments) == 6
            and arguments[:5] == ("-convert", "xml1", "-o", "-", "--")
            and _is_rooted_path(arguments[5])
            and _safe_text(arguments[5])
            and arguments[5].casefold().endswith(".plist")
        )
    if program == "powershell.exe":
        return (
            len(arguments) == 4
            and arguments[:3] == ("-NoProfile", "-NonInteractive", "-EncodedCommand")
            and _valid_shortcut_command(arguments[3])
        )
    return False


class _OutputTooLarge(Exception):
    """The helper wrote more than opening keeps."""


async def _read_helper_output(stream: asyncio.StreamReader) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_HELPER_OUTPUT_BYTES:
            raise _OutputTooLarge
        chunks.append(chunk)
    return b"".join(chunks)


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    try:
        process.kill()
    except (ProcessLookupError, OSError):
        pass
    try:
        await asyncio.wait_for(process.wait(), 5.0)
    except (TimeoutError, ProcessLookupError, OSError):
        pass


async def _default_run(program: str, arguments: tuple[str, ...]) -> str | None:
    if not _helper_allowed(program, arguments):
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            program,
            *arguments,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as error:
        _LOGGER.debug("An opening helper could not start: %s", type(error).__name__)
        return None
    stdout = process.stdout
    if stdout is None:
        await _stop_process(process)
        return None

    async def collect() -> bytes:
        output = await _read_helper_output(stdout)
        await process.wait()
        return output

    try:
        async with asyncio.timeout(ASK_LIMIT_SECONDS):
            output = await collect()
    except (TimeoutError, _OutputTooLarge, OSError):
        await _stop_process(process)
        return None
    except asyncio.CancelledError:
        await _stop_process(process)
        raise
    if process.returncode != 0:
        return None
    return output.decode("utf-8", errors="replace")


def _default_registry(key: str, name: str | None, logger: logging.Logger) -> str | None:
    if sys.platform != "win32":
        return None
    if has_control(key) or not key.startswith(("HKEY_CURRENT_USER\\", "HKEY_CLASSES_ROOT\\")):
        return None
    if name is not None and has_control(name):
        return None
    try:
        winreg: Any = importlib.import_module("winreg")
        root_name, _, subkey = key.partition("\\")
        root = (
            winreg.HKEY_CURRENT_USER
            if root_name == "HKEY_CURRENT_USER"
            else winreg.HKEY_CLASSES_ROOT
        )
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as opened:
            value, _kind = winreg.QueryValueEx(opened, name or "")
        return value if isinstance(value, str) else None
    except Exception as error:  # noqa: BLE001 - unreadable registry fails closed
        logger.debug("A registry value could not be read: %s", type(error).__name__)
        return None


def _default_start(program_file: str, arguments: tuple[str, ...]) -> None:
    if not _safe_program_file(program_file, program_name(program_file)):
        raise ValueError("Unsafe program file.")
    if not _safe_arguments(arguments):
        raise ValueError("Unsafe program arguments.")
    if sys.platform == "win32":
        # The person keeps using the program, so it must outlive a job object around this one.
        # Windows refuses the flag when that job does not allow it.
        for flags in (getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), 0):
            try:
                _ = subprocess.Popen(  # noqa: S603 - validated file and args, shell=False
                    [program_file, *arguments],
                    shell=False,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=flags,
                )
                return
            except PermissionError:
                if not flags:
                    raise
    else:
        _ = subprocess.Popen(  # noqa: S603 - validated file and args, shell=False
            [program_file, *arguments],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )


def create_opening(
    system: str | None = None,
    *,
    reads: OpeningReads | None = None,
    logger: logging.Logger | None = None,
) -> SystemOpening:
    """Build the computer's opener; tests pass scripted ``OpeningReads``."""
    return SystemOpening(
        system or current_system(),
        reads or OpeningReads.this_computer(logger),
        logger,
    )
