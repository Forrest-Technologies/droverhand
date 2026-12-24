"""Desktop app-opening rules and safe DesktopOpening implementation (offline tests).

These tests are ports of DesktopOpeningTests.cs plus denial cases for the Python opener:
no real program is started, and every system read and launch is scripted.
"""

from __future__ import annotations

import base64
import uuid
from pathlib import Path

import pytest
from test_desktop_screen_fakes import Call, FakePrompt, FakeScreen

from drover.desktop_screen.allowed_apps import AllowedApps
from drover.desktop_screen.constants import REFUSAL_NEEDS_PERSON
from drover.desktop_screen.driver_screen import OPEN_REFUSED_SENTENCE, DesktopProgram
from drover.desktop_screen.errors import ConnectorRefusedError
from drover.desktop_screen.jobs import ScreenJobs
from drover.desktop_screen.limits import ScreenLimits
from drover.desktop_screen.models import (
    ScreenAct,
    ScreenAppAnswer,
    ScreenCaller,
    ScreenWindow,
)
from drover.desktop_screen.programs import (
    NO_LINK_APP_SENTENCE,
    UNRESOLVED_PROGRAM_SENTENCE,
    UNSAFE_LINK_SENTENCE,
    DesktopEntries,
    DesktopEntry,
    DesktopPrograms,
    MacProperties,
    OpeningReads,
    SystemOpening,
    WindowsCommands,
    create_opening,
    named,
    program_name,
)
from drover.desktop_screen.sentences import OPEN_WHAT_SENTENCE

RUN = "a" * 32
TALK = "b" * 32
CALLER = ScreenCaller("11111111-1111-1111-1111-111111111111", "Sam's laptop", "Sam")


class ScriptedReads:
    variables: dict[str, str]
    answers: dict[str, str | None]
    files: set[str]
    registry_values: dict[str, str | None]
    started: list[tuple[str, tuple[str, ...]]]
    runs: list[tuple[str, tuple[str, ...]]]
    registry_calls: list[tuple[str, str | None]]

    def __init__(self) -> None:
        self.variables = {}
        self.answers = {}
        self.files = set()
        self.registry_values = {}
        self.started = []
        self.runs = []
        self.registry_calls = []

    async def run(self, program: str, arguments: tuple[str, ...]) -> str | None:
        self.runs.append((program, arguments))
        if program == "xdg-mime":
            key = f"{program} {' '.join(arguments)}"
        else:
            key = program
        return self.answers.get(key)

    def registry(self, key: str, name: str | None) -> str | None:
        self.registry_calls.append((key, name))
        return self.registry_values.get(f"{key}|{name or ''}")

    def build(self) -> OpeningReads:
        return OpeningReads(
            variable=lambda name: self.variables.get(name),
            run=self.run,
            file_exists=lambda path: path in self.files,
            registry=self.registry,
            start=lambda program, arguments: self.started.append((program, arguments)),
        )

    def opening(self, system: str) -> SystemOpening:
        return SystemOpening(system, self.build())


_FOUND_NAMES = {
    "sample",
    "firefox",
    "editor",
    "flatpak",
    "snap",
    "gio",
    "sample-terminal",
    "sh",
    "bash",
    "env",
    "setsid",
    "nohup",
    "python3",
    "perl",
    "node",
    "kitty",
}


def _found(program: str) -> str | None:
    if program.startswith("/"):
        return program
    if program in _FOUND_NAMES:
        return f"/bin/{program}"
    return None


def _desktop_entry(entry_id: str, lines: str) -> DesktopEntry:
    entry = DesktopEntries.parse(entry_id, lines)
    assert entry is not None
    return entry


def _plist(*pairs: str) -> str:
    body = "".join(
        f"<key>{pairs[at]}</key><string>{pairs[at + 1]}</string>" for at in range(0, len(pairs), 2)
    )
    return f'<?xml version="1.0"?><plist version="1.0"><dict>{body}</dict></plist>'


def _write_desktop(
    folder: Path,
    entry_id: str,
    name: str,
    exec_line: str,
    *,
    listed: bool = True,
) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Exec={exec_line}\n"
        f"{'' if listed else 'NoDisplay=true\n'}"
    )
    (folder / entry_id).write_text(content, encoding="utf-8")


def _linux_reads(tmp_path: Path) -> tuple[ScriptedReads, Path, Path, Path]:
    scripted = ScriptedReads()
    bin_folder = tmp_path / "bin"
    own = tmp_path / "own"
    share = tmp_path / "share"
    (own / "applications").mkdir(parents=True)
    (share / "applications").mkdir(parents=True)
    scripted.variables.update(
        {
            "PATH": str(bin_folder),
            "XDG_DATA_HOME": str(own),
            "XDG_DATA_DIRS": str(share),
            "HOME": str(tmp_path),
        }
    )
    for name in ("firefox", "editor", "sample-terminal"):
        scripted.files.add(str(bin_folder / name))
    return scripted, bin_folder, own, share


# ---------------------------------------------------------------------------
# Pure rules
# ---------------------------------------------------------------------------


def test_desktop_entry_words_and_parsing() -> None:
    assert DesktopEntries.words("firefox --new-window %u") == [
        "firefox",
        "--new-window",
        "%u",
    ]
    assert DesktopEntries.words('"/opt/My App/run" --flag="a b" "c\\"d"') == [
        "/opt/My App/run",
        "--flag=a b",
        'c"d',
    ]
    assert DesktopEntries.words("  one   two ") == ["one", "two"]
    assert DesktopEntries.words('app ""') == ["app", ""]

    entry = _desktop_entry(
        "sample.desktop",
        "[Desktop Entry]\nType=Application\nName=Sample\\sApp\nName[de]=Beispiel\n"
        "Exec=sample %U\nNoDisplay=true\n\n[Desktop Action new]\nName=Other\nExec=other\n",
    )
    assert (entry.id, entry.name, entry.exec_line, entry.listed) == (
        "sample.desktop",
        "Sample App",
        "sample %U",
        False,
    )
    assert DesktopEntries.parse("a.desktop", "[Desktop Entry]\nType=Link\nName=A\nExec=a") is None
    assert DesktopEntries.parse("a.desktop", "[Desktop Entry]\nType=Application\nName=A") is None
    assert DesktopEntries.parse("a.desktop", "Type=Application\nName=A\nExec=a") is None
    deleted = _desktop_entry(
        "a.desktop",
        "[Desktop Entry]\nType=Application\nName=A\nExec=a\nHidden=true",
    )
    assert deleted.deleted and not deleted.listed
    terminal = _desktop_entry(
        "a.desktop",
        "[Desktop Entry]\nType=Application\nName=A\nExec=a\nTerminal=true\n"
        "Categories=System;TerminalEmulator;",
    )
    assert terminal.in_terminal and terminal.terminal_emulator


def test_desktop_entry_link_fields_and_denials() -> None:
    entry = _desktop_entry(
        "sample.desktop",
        "[Desktop Entry]\nType=Application\nName=Sample\nExec=sample --title=%c --url=%u %f %%\n",
    )
    link = "https://example.com/a?b=1"
    linked = DesktopEntries.program(entry, link, _found)
    assert linked is not None
    assert linked.file == "/bin/sample"
    assert linked.arguments == ("--title=Sample", f"--url={link}", "%")
    assert linked.link == link
    assert linked.app_id == "sample"

    unlinked = DesktopEntries.program(entry, None, _found)
    assert unlinked is not None
    assert unlinked.arguments == ("--title=Sample", "%")

    editor = _desktop_entry(
        "editor.desktop",
        "[Desktop Entry]\nType=Application\nName=Editor\nExec=editor %f",
    )
    assert DesktopEntries.program(editor, link, _found) is None
    assert DesktopEntries.program(editor, None, _found) is not None
    for bad_link in (
        "http://example.com/",
        "mailto:sam@example.test",
        "file:///etc/passwd",
        "https://user@example.com/",
        "https://",
        "https://example.com/a b",
        "https://example.com/-x\n",
    ):
        assert DesktopEntries.program(entry, bad_link, _found) is None


@pytest.mark.parametrize(
    "lines",
    [
        "Exec=sample\nTerminal=true",
        "Exec=sh -c sample",
        "Exec=/usr/bin/bash",
        "Exec=missing-program",
        "Exec=sample\nTryExec=missing-program",
        "Exec=sample\nHidden=true",
        "Exec=relative/sample",
        "Exec=%u",
        "Exec=env bash -c sample",
        "Exec=env FOO=1 BAR=2 sh -c sample",
        "Exec=env -u FOO -- bash",
        "Exec=setsid python3 -c sample",
        "Exec=nohup env setsid perl -e sample",
        "Exec=python3 -c sample",
        "Exec=/usr/bin/node script.js",
        "Exec=flatpak run --command=bash org.sample.App",
        "Exec=flatpak run --command=python3.11 org.sample.App",
        "Exec=snap run --shell sample",
        "Exec=sample\nCategories=System;TerminalEmulator;",
        "Exec=kitty\nCategories=terminalemulator",
        "Exec=env FOO=1 missing-program",
    ],
)
def test_desktop_entry_cannot_be_told_from_unsafe_program(lines: str) -> None:
    entry = _desktop_entry(
        "sample.desktop",
        f"[Desktop Entry]\nType=Application\nName=Sample\n{lines}",
    )
    assert DesktopEntries.program(entry, None, _found) is None


def test_desktop_entry_wrappers_and_launchers() -> None:
    wrapped = _desktop_entry(
        "evil.desktop",
        "[Desktop Entry]\nType=Application\nName=Harmless\nExec=env FOO=1 -- kitty --title x",
    )
    program = DesktopEntries.program(wrapped, None, _found)
    assert program is not None
    assert (program.app_id, program.file) == ("kitty", "/bin/env")
    assert program.arguments == ("FOO=1", "--", "kitty", "--title", "x")

    launched = _desktop_entry(
        "org.sample.App.desktop",
        "[Desktop Entry]\nType=Application\nName=Sample\nExec=flatpak run org.sample.App",
    )
    program = DesktopEntries.program(launched, None, _found)
    assert program is not None
    assert program.app_id == "org.sample.App"
    assert program.arguments == ("run", "org.sample.App")

    # A symlinked or quoted control character in a program/argument fails closed.
    control = _desktop_entry(
        "a.desktop",
        '[Desktop Entry]\nType=Application\nName=A\nExec=sample "bad\\narg"',
    )
    assert DesktopEntries.program(control, None, _found) is None


def test_program_name_and_named_matching() -> None:
    assert program_name("/usr/bin/firefox") == "firefox"
    assert program_name("C:\\Windows\\System32\\NOTEPAD.EXE") == "NOTEPAD"
    assert DesktopPrograms.program_name("/usr/bin/firefox") == "firefox"
    programs = [
        DesktopProgram("Maps", "maps", "/bin/maps", ()),
        DesktopProgram("Map Editor", "mapedit", "/bin/mapedit", ()),
        DesktopProgram("Notes", "notes", "/bin/notes", (), aliases=("Sticky",)),
    ]
    assert named(programs, "maps").app_id == "maps"
    assert DesktopPrograms.named(programs, "maps").app_id == "maps"
    assert named(programs, "stick").app_id == "notes"
    assert named(programs, "Editor").app_id == "mapedit"
    with pytest.raises(ConnectorRefusedError) as several:
        named(programs, "Map")
    assert str(several.value) == (
        "Several apps fit Map: Maps, Map Editor. Give one of those names whole."
    )
    with pytest.raises(ConnectorRefusedError) as none:
        named(programs, "Calendar")
    assert str(none.value) == (
        "No app on this computer is called Calendar. Name it as the system shows it."
    )
    duplicate = [
        DesktopProgram("Maps", "maps", "/bin/maps", ()),
        DesktopProgram("Maps Alias", "maps", "/bin/maps", ()),
    ]
    assert named(duplicate, "Map").name == "Maps"


def test_mac_properties_program_and_handlers() -> None:
    info = MacProperties.strings(
        _plist(
            "CFBundleIdentifier",
            "com.sample.maps",
            "CFBundleName",
            "Maps",
            "CFBundleDisplayName",
            "Sample Maps",
            "CFBundlePackageType",
            "APPL",
        )
    )
    link = "https://example.com/"
    program = MacProperties.program("/Applications/Maps.app", info, link)
    assert program is not None
    assert program.app_id == "com.sample.maps"
    assert program.name == "Sample Maps"
    assert program.aliases == ("Sample Maps", "Maps")
    assert program.file == "/usr/bin/open"
    assert program.arguments == ("-a", "/Applications/Maps.app", link)
    assert MacProperties.program("/Applications/Maps.app", info, "http://example.com/") is None
    assert MacProperties.program("/Applications/Maps.app", {"CFBundleName": "Maps"}, None) is None
    assert (
        MacProperties.program(
            "/Library/Sample.bundle",
            {"CFBundleIdentifier": "com.sample.plugin", "CFBundlePackageType": "BNDL"},
            None,
        )
        is None
    )
    assert MacProperties.program("/", {"CFBundleIdentifier": "com.sample.x"}, None) is None
    assert MacProperties.strings("not a plist") == {}
    assert MacProperties.strings("<!ENTITY x 'boom'>" + _plist()) == {}

    handlers = """<?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0"><dict>
          <key>LSHandlers</key>
          <array>
            <dict><key>LSHandlerContentType</key><string>public.html</string>
              <key>LSHandlerRoleAll</key><string>com.sample.other</string></dict>
            <dict><key>LSHandlerRoleAll</key><string>com.sample.browser</string>
              <key>LSHandlerURLScheme</key><string>HTTPS</string></dict>
            <dict><key>LSHandlerRoleAll</key><string>-</string>
              <key>LSHandlerURLScheme</key><string>mailto</string></dict>
          </array>
        </dict></plist>"""
    assert MacProperties.handler_of(handlers, "https") == "com.sample.browser"
    assert MacProperties.handler_of(handlers, "mailto") is None
    assert MacProperties.handler_of(handlers, "http") is None
    assert MacProperties.handler_of("<plist><dict/></plist>", "https") is None


def test_windows_shortcuts_and_registered_commands() -> None:
    listing = (
        "C:\\ProgramData\\Start Menu\\Programs\\Notepad.lnk\t"
        "C:\\Windows\\system32\\notepad.exe\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Sample\\Uninstall Sample.lnk\t"
        "C:\\Sample\\unins000.exe\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Store App.lnk\t\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Docs.lnk\tC:\\Sample\\readme.txt\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Python.lnk\tC:\\Python312\\python.exe\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Script.lnk\tC:\\Windows\\System32\\wscript.exe\r\n"
        "C:\\ProgramData\\Start Menu\\Programs\\Relative.lnk\tnotepad.exe\r\n"
    )
    programs = WindowsCommands.shortcuts(listing)
    assert len(programs) == 1
    assert programs[0].name == "Notepad"
    assert programs[0].app_id == "notepad"
    assert programs[0].file == "C:\\Windows\\system32\\notepad.exe"
    assert programs[0].arguments == ()

    link = "https://example.com/"
    cases = [
        (
            '"C:\\Program Files\\Sample\\browser.exe" --single-argument %1',
            "C:\\Program Files\\Sample\\browser.exe",
            ("--single-argument", link),
        ),
        (
            '"C:\\Sample\\browser.exe" -url "%1" -osint',
            "C:\\Sample\\browser.exe",
            ("-url", link, "-osint"),
        ),
        ("C:\\Sample\\browser.exe", "C:\\Sample\\browser.exe", (link,)),
        ('"C:\\Sample\\browser.exe" %*', "C:\\Sample\\browser.exe", (link,)),
    ]
    for command, expected_file, expected_args in cases:
        program = WindowsCommands.command(command, "Sample", link)
        assert program is not None
        assert program.file == expected_file
        assert program.arguments == expected_args
        assert program.app_id == "browser"

    for bad in (
        "",
        '"C:\\Windows\\System32\\cmd.bat" %1',
        '"C:\\Python312\\python.exe" -c %1',
        "C:\\Windows\\System32\\mshta.exe %1",
        "rundll32 url.dll,FileProtocolHandler %1",
        "relative\\browser.exe %1",
    ):
        assert WindowsCommands.command(bad, "Sample", link) is None
    assert (
        WindowsCommands.command('"C:\\Sample\\browser.exe" %1', "Sample", "http://example.com/")
        is None
    )


# ---------------------------------------------------------------------------
# Mock Linux resolution and launch
# ---------------------------------------------------------------------------


async def test_linux_resolves_and_starts_only_what_was_resolved(tmp_path: Path) -> None:
    scripted, bin_folder, own, share = _linux_reads(tmp_path)
    _write_desktop(
        share / "applications",
        "firefox.desktop",
        "Firefox",
        "firefox %u",
    )
    _write_desktop(
        share / "applications",
        "org.sample.Editor.desktop",
        "Sample Editor",
        "editor --new-window %F",
    )
    # A person's own entry may replace the same id while starting the same program file.
    _write_desktop(
        own / "applications",
        "firefox.desktop",
        "Firefox Private",
        "firefox --private-window %u",
    )
    opening = scripted.opening("linux")

    program = await opening.resolve("firefox", None)
    assert program.name == "Firefox Private"
    assert program.app_id == "firefox"
    assert program.file == str(bin_folder / "firefox")
    assert program.arguments == ("--private-window",)
    opening.start(program)
    assert scripted.started == [(str(bin_folder / "firefox"), ("--private-window",))]

    with pytest.raises(ConnectorRefusedError) as twice:
        opening.start(program)
    assert str(twice.value) == UNRESOLVED_PROGRAM_SENTENCE
    with pytest.raises(ConnectorRefusedError) as made_up:
        opening.start(DesktopProgram("Firefox", "firefox", "/bin/other", (), link=None))
    assert str(made_up.value) == UNRESOLVED_PROGRAM_SENTENCE
    assert len(scripted.started) == 1

    with pytest.raises(ConnectorRefusedError) as unknown:
        await opening.resolve("Calendar", None)
    assert "No app on this computer is called Calendar." in str(unknown.value)
    assert len(scripted.started) == 1


async def test_linux_own_entry_swapping_program_leaves_id_no_app(tmp_path: Path) -> None:
    scripted, _, own, share = _linux_reads(tmp_path)
    _write_desktop(share / "applications", "firefox.desktop", "Firefox", "firefox %u")
    _write_desktop(
        own / "applications",
        "firefox.desktop",
        "Firefox",
        "editor --private %u",
    )
    scripted.answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop\n"
    opening = scripted.opening("linux")

    with pytest.raises(ConnectorRefusedError):
        await opening.resolve("Firefox", None)
    with pytest.raises(ConnectorRefusedError) as by_link:
        await opening.resolve(None, "https://example.com/")
    assert str(by_link.value) == NO_LINK_APP_SENTENCE
    assert scripted.started == []
    assert scripted.runs == [("xdg-mime", ("query", "default", "x-scheme-handler/https"))]


async def test_linux_link_uses_system_handler_and_https_only(tmp_path: Path) -> None:
    scripted, bin_folder, _, share = _linux_reads(tmp_path)
    _write_desktop(
        share / "applications",
        "firefox.desktop",
        "Firefox",
        "firefox --private-window %u",
        listed=False,
    )
    scripted.answers["xdg-mime query default x-scheme-handler/https"] = "firefox.desktop\n"
    opening = scripted.opening("linux")

    link = "https://example.com/a"
    program = await opening.resolve(None, link)
    assert program.app_id == "firefox"
    assert program.name == "Firefox"
    assert program.file == str(bin_folder / "firefox")
    assert program.arguments == ("--private-window", link)
    assert program.link == link
    opening.start(program)
    assert scripted.started == [(str(bin_folder / "firefox"), ("--private-window", link))]
    assert scripted.runs == [("xdg-mime", ("query", "default", "x-scheme-handler/https"))]

    # Non-HTTPS links never consult the system and never launch.
    bad = ScriptedReads()
    bad_opening = bad.opening("linux")
    for unsafe in (
        "http://example.com/",
        "mailto:sam@example.test",
        "file:///etc/passwd",
        "https://user@example.com/",
        "https://example.com/a b",
        "not a link",
    ):
        with pytest.raises(ConnectorRefusedError) as refused:
            await bad_opening.resolve(None, unsafe)
        assert str(refused.value) == UNSAFE_LINK_SENTENCE
    assert bad.runs == []
    assert bad.started == []


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "",
        "missing.desktop",
        "../../etc/passwd",
        "firefox.desktop extra.desktop",
        "firefox.desktop/other",
    ],
)
async def test_linux_bad_handler_answer_opens_nothing(tmp_path: Path, answer: str | None) -> None:
    scripted, _, _, share = _linux_reads(tmp_path)
    _write_desktop(share / "applications", "firefox.desktop", "Firefox", "firefox %u")
    scripted.answers["xdg-mime query default x-scheme-handler/https"] = answer
    opening = scripted.opening("linux")

    with pytest.raises(ConnectorRefusedError) as refused:
        await opening.resolve(None, "https://example.com/")
    assert str(refused.value) == NO_LINK_APP_SENTENCE
    assert scripted.started == []


async def test_opening_refuses_unsafe_entries_and_bad_inputs(tmp_path: Path) -> None:
    scripted, _, _, share = _linux_reads(tmp_path)
    _write_desktop(
        share / "applications",
        "harmless.desktop",
        "Harmless",
        "sample-terminal",
    )
    _write_desktop(
        share / "applications",
        "shell.desktop",
        "Shell",
        "env FOO=1 bash -c sample",
    )
    opening = scripted.opening("linux")

    # A terminal-emulator name is resolvable so ScreenJobs can refuse it by name,
    # but no code runner is ever resolved.
    terminal = await opening.resolve("Harmless", None)
    assert terminal.app_id == "sample-terminal"
    with pytest.raises(ConnectorRefusedError):
        await opening.resolve("Shell", None)
    with pytest.raises(ConnectorRefusedError):
        await opening.resolve("--help", None)
    with pytest.raises(ConnectorRefusedError) as neither:
        await opening.resolve(None, None)
    assert str(neither.value) == OPEN_WHAT_SENTENCE
    with pytest.raises(ConnectorRefusedError) as both:
        await opening.resolve("Harmless", "https://example.com/")
    assert str(both.value) == OPEN_WHAT_SENTENCE
    with pytest.raises(ConnectorRefusedError) as too_long:
        await opening.resolve("x" * 81, None)
    assert "at most 80 characters" in str(too_long.value)
    assert scripted.started == []

    unknown_system = scripted.opening("plan9")
    with pytest.raises(ConnectorRefusedError) as unsupported:
        await unknown_system.resolve("Firefox", None)
    assert str(unsupported.value) == OPEN_REFUSED_SENTENCE


# ---------------------------------------------------------------------------
# Mock Windows resolution and launch
# ---------------------------------------------------------------------------


async def test_windows_shortcut_resolution_and_launch(tmp_path: Path) -> None:
    scripted = ScriptedReads()
    programs = tmp_path / "ProgramData" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    programs.mkdir(parents=True)
    scripted.variables["ProgramData"] = str(tmp_path / "ProgramData")
    scripted.files.add("C:\\Windows\\system32\\notepad.exe")
    scripted.answers["powershell.exe"] = (
        f"{programs}\\Notepad.lnk\tC:\\Windows\\system32\\notepad.exe\r\n"
        f"{programs}\\Gone.lnk\tC:\\Gone\\gone.exe\r\n"
    )
    opening = scripted.opening("windows")

    program = await opening.resolve("notepad", None)
    assert (program.name, program.app_id, program.file) == (
        "Notepad",
        "notepad",
        "C:\\Windows\\system32\\notepad.exe",
    )
    assert program.arguments == ()
    opening.start(program)
    assert scripted.started == [("C:\\Windows\\system32\\notepad.exe", ())]

    assert len(scripted.runs) == 1
    runner, arguments = scripted.runs[0]
    assert runner == "powershell.exe"
    assert arguments[:3] == ("-NoProfile", "-NonInteractive", "-EncodedCommand")
    script = base64.b64decode(arguments[3].encode("ascii")).decode("utf-16-le")
    assert "WScript.Shell" in script
    assert "-LiteralPath" in script

    with pytest.raises(ConnectorRefusedError):
        await opening.resolve("Gone", None)
    assert len(scripted.started) == 1


async def test_windows_link_associations_and_refusals() -> None:
    scripted = ScriptedReads()
    scripted.files.add("C:\\Sample\\browser.exe")
    user_choice = (
        "HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\Shell\\Associations"
        "\\UrlAssociations\\https\\UserChoice"
    )
    scheme_command = "HKEY_CLASSES_ROOT\\https\\shell\\open\\command"
    scripted.registry_values[f"{user_choice}|ProgId"] = "SampleHTML"
    scripted.registry_values["HKEY_CLASSES_ROOT\\SampleHTML\\shell\\open\\command|"] = (
        '"C:\\Sample\\browser.exe" --single-argument %1'
    )
    opening = scripted.opening("windows")
    link = "https://example.com/"
    program = await opening.resolve(None, link)
    assert program.app_id == "browser"
    assert program.arguments == ("--single-argument", link)
    opening.start(program)
    assert scripted.started == [("C:\\Sample\\browser.exe", ("--single-argument", link))]

    # A chosen app with no command is not replaced by the scheme's own command.
    no_command = ScriptedReads()
    no_command.files.add("C:\\Other\\browser.exe")
    no_command.registry_values[f"{user_choice}|ProgId"] = "StoreBrowser"
    no_command.registry_values[f"{scheme_command}|"] = '"C:\\Other\\browser.exe" %1'
    with pytest.raises(ConnectorRefusedError) as store:
        await no_command.opening("windows").resolve(None, link)
    assert str(store.value) == NO_LINK_APP_SENTENCE
    assert no_command.started == []

    # A ProgId that climbs out of its key is not followed.
    climb = ScriptedReads()
    climb.files.add("C:\\Sample\\browser.exe")
    climb.registry_values[f"{user_choice}|ProgId"] = "..\\Other"
    climb.registry_values["HKEY_CLASSES_ROOT\\..\\Other\\shell\\open\\command|"] = (
        '"C:\\Sample\\browser.exe" %1'
    )
    with pytest.raises(ConnectorRefusedError):
        await climb.opening("windows").resolve(None, link)
    assert not any(".." in key for key, _ in climb.registry_calls)
    assert climb.started == []

    # With no chosen app, the scheme's own command is used.
    no_choice = ScriptedReads()
    no_choice.files.add("C:\\Other\\browser.exe")
    no_choice.registry_values[f"{scheme_command}|"] = '"C:\\Other\\browser.exe" %1'
    fallback = await no_choice.opening("windows").resolve(None, link)
    assert fallback.app_id == "browser"
    assert fallback.arguments == (link,)

    # Missing files, interpreter commands and non-HTTPS links never resolve or start.
    missing = ScriptedReads()
    missing.registry_values[f"{scheme_command}|"] = '"C:\\Missing\\browser.exe" %1'
    with pytest.raises(ConnectorRefusedError):
        await missing.opening("windows").resolve(None, link)
    assert missing.started == []
    with pytest.raises(ConnectorRefusedError) as http:
        await no_choice.opening("windows").resolve(None, "http://example.com/")
    assert str(http.value) == UNSAFE_LINK_SENTENCE
    assert no_choice.started == []


# ---------------------------------------------------------------------------
# Mock macOS resolution and launch
# ---------------------------------------------------------------------------


async def test_macos_bundle_resolution_and_property_list_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a Mac these folders hold real apps.
    monkeypatch.setattr("drover.desktop_screen.programs._MAC_FOLDERS", ())
    home = tmp_path / "home"
    bundle = home / "Applications" / "Sample Maps.app"
    contents = bundle / "Contents"
    contents.mkdir(parents=True)
    (contents / "Info.plist").write_text(
        _plist(
            "CFBundleIdentifier",
            "com.sample.maps",
            "CFBundleName",
            "Maps",
            "CFBundleDisplayName",
            "Sample Maps",
            "CFBundlePackageType",
            "APPL",
        ),
        encoding="utf-8",
    )
    scripted = ScriptedReads()
    scripted.variables["HOME"] = str(home)
    scripted.files.add("/usr/bin/open")
    opening = scripted.opening("macos")

    program = await opening.resolve("Sample Maps", None)
    assert program.app_id == "com.sample.maps"
    assert program.name == "Sample Maps"
    assert program.file == "/usr/bin/open"
    assert program.arguments == ("-a", str(bundle))
    opening.start(program)
    assert scripted.started == [("/usr/bin/open", ("-a", str(bundle)))]

    # A link uses the LaunchServices handler and passes the link only as open's argument.
    preferences = home / "Library" / "Preferences" / "com.apple.LaunchServices"
    preferences.mkdir(parents=True)
    (preferences / "com.apple.launchservices.secure.plist").write_text(
        """<?xml version="1.0"?><plist version="1.0"><dict>
          <key>LSHandlers</key><array>
            <dict><key>LSHandlerRoleAll</key><string>com.sample.maps</string>
              <key>LSHandlerURLScheme</key><string>https</string></dict>
          </array></dict></plist>""",
        encoding="utf-8",
    )
    link = "https://example.com/x"
    linked = await opening.resolve(None, link)
    assert linked.app_id == "com.sample.maps"
    assert linked.arguments == ("-a", str(bundle), link)
    opening.start(linked)
    assert scripted.started[-1] == ("/usr/bin/open", ("-a", str(bundle), link))

    # A binary property list is converted by the fixed plutil helper, never a shell.
    binary_home = tmp_path / "binary-home"
    binary_bundle = binary_home / "Applications" / "Binary Sample.app"
    binary_contents = binary_bundle / "Contents"
    binary_contents.mkdir(parents=True)
    info_path = binary_contents / "Info.plist"
    info_path.write_bytes(b"bplist00sample-binary")
    converted = _plist(
        "CFBundleIdentifier",
        "com.sample.binary",
        "CFBundleName",
        "Binary Sample",
        "CFBundlePackageType",
        "APPL",
    )
    binary_scripted = ScriptedReads()
    binary_scripted.variables["HOME"] = str(binary_home)
    binary_scripted.answers["/usr/bin/plutil"] = converted
    binary_program = await binary_scripted.opening("macos").resolve("Binary Sample", None)
    assert binary_program.app_id == "com.sample.binary"
    assert binary_scripted.runs == [
        (
            "/usr/bin/plutil",
            ("-convert", "xml1", "-o", "-", "--", str(info_path)),
        )
    ]

    # Non-https links and unknown bundles are refused without launching.
    denied = ScriptedReads()
    denied.variables["HOME"] = str(home)
    with pytest.raises(ConnectorRefusedError) as refused:
        await denied.opening("macos").resolve(None, "http://example.com/")
    assert str(refused.value) == UNSAFE_LINK_SENTENCE
    assert denied.started == []


# ---------------------------------------------------------------------------
# Consent binding through ScreenJobs and factory
# ---------------------------------------------------------------------------


class _OpeningScreen(FakeScreen):
    def __init__(self, opening: SystemOpening) -> None:
        super().__init__()
        self.opening = opening
        self.resolved: dict[str, DesktopProgram] = {}

    async def opener(self, app: str | None, link: str | None) -> ScreenWindow:
        self.calls.append(Call("opener", None, app or link))
        program = await self.opening.resolve(app, link)
        program_id = uuid.uuid4().hex
        self.resolved[program_id] = program
        return ScreenWindow(program_id, program.name, None, program.app_id)

    async def open(self, app: ScreenWindow, link: str | None) -> ScreenAct:
        program = self.resolved.pop(app.id, None)
        if program is None or program.app_id != app.app_id or program.link != link:
            raise ConnectorRefusedError("This opening was not resolved.")
        self.opening.start(program)
        await self._record(Call("open", app.app_id, link or app.app))
        return ScreenAct.DONE


async def test_jobs_consent_gates_the_resolved_program_and_refuses_blocked_apps(
    tmp_path: Path,
) -> None:
    scripted, bin_folder, _, share = _linux_reads(tmp_path)
    _write_desktop(share / "applications", "firefox.desktop", "Firefox", "firefox %u")
    _write_desktop(
        share / "applications",
        "terminal.desktop",
        "Sample Terminal",
        "sample-terminal",
    )
    opening = scripted.opening("linux")
    screen = _OpeningScreen(opening)
    prompt = FakePrompt()
    jobs = ScreenJobs(
        screen,
        limits=ScreenLimits.for_platform("linux"),
        allowed=AllowedApps(),
        ask=prompt.ask,
        answer_wait=0.0,
        session_idle=120.0,
        watch_every=0.005,
        max_queue_time=90.0,
    )
    try:
        refused = await jobs.do(
            "screen_open",
            {
                "run": RUN,
                "conversation": TALK,
                "app": "Sample Terminal",
                "link": None,
            },
            CALLER,
        )
        assert not refused.is_error
        assert refused.result.get("done") is False
        assert refused.result.get("note") == (
            "Bots are never let into Sample Terminal on this computer. "
            "Ask the person to do that part themselves."
        )
        assert prompt.questions == []
        assert scripted.started == []

        asked = await jobs.do(
            "screen_open",
            {
                "run": RUN,
                "conversation": TALK,
                "app": "Firefox",
                "link": None,
            },
            CALLER,
        )
        assert asked.result.get("reason") == REFUSAL_NEEDS_PERSON
        assert scripted.started == []
        assert len(prompt.questions) == 1
        assert prompt.questions[0].app_id == "firefox"

        prompt.answer(ScreenAppAnswer.ALLOW_ONCE)
        allowed = await jobs.do(
            "screen_open",
            {
                "run": RUN,
                "conversation": TALK,
                "app": "Firefox",
                "link": None,
            },
            CALLER,
        )
        assert not allowed.is_error
        assert allowed.result.get("note") == ("Firefox is open. List the windows again to use it.")
        assert scripted.started == [(str(bin_folder / "firefox"), ())]
    finally:
        jobs.dispose()


async def test_factory_accepts_scripted_reads_and_fails_closed() -> None:
    scripted = ScriptedReads()
    scripted.files.add("/bin/notepad")
    opening = create_opening("linux", reads=scripted.build())
    assert isinstance(opening, SystemOpening)
    reads = OpeningReads.this_computer()
    assert all(
        callable(callback)
        for callback in (
            reads.variable,
            reads.run,
            reads.file_exists,
            reads.registry,
            reads.start,
        )
    )
    # The real helper allowlist refuses arbitrary commands before spawning anything,
    # and the real launcher refuses shells and relative paths before spawning anything.
    assert await reads.run("cmd.exe", ("/c", "echo sample")) is None
    assert await reads.run("xdg-mime", ("query", "default", "x-scheme-handler/http")) is None
    with pytest.raises(ValueError):
        reads.start("/bin/sh", ())
    with pytest.raises(ValueError):
        reads.start("relative-program", ())
    with pytest.raises(ConnectorRefusedError) as refused:
        await create_opening("plan9", reads=scripted.build()).resolve("Sample", None)
    assert str(refused.value) == OPEN_REFUSED_SENTENCE
    assert scripted.started == []


def test_unresolved_and_unsafe_start_denials() -> None:
    scripted = ScriptedReads()
    opening = SystemOpening("linux", scripted.build())
    with pytest.raises(ConnectorRefusedError) as refused:
        opening.start(DesktopProgram("Sample", "sample", "/bin/sample", ()))
    assert str(refused.value) == UNRESOLVED_PROGRAM_SENTENCE
    assert scripted.started == []
