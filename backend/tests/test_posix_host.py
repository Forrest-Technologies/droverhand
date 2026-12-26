"""POSIX platform callbacks, D-Bus probes and X11 stop key offline tests.

Every native boundary is scripted: no real display, message bus, /proc entry or macOS
framework is touched. One test puts a scripted bus behind a real socket.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import pytest

from drover.desktop_overlay.place import Box
from drover.desktop_screen import posix_host, sentences
from drover.desktop_screen.checks import (
    LinuxAccessibility,
    LinuxDesktop,
    ScreenProbes,
    current_version,
    screen_obstacle,
)
from drover.desktop_screen.driver_screen import (
    FieldTexts,
    FieldWrite,
    Gtk4Field,
    ScreenSystem,
    Written,
)
from drover.desktop_screen.driver_source import NoStopKey, StopKey
from drover.desktop_screen.mac_window import FilledLine


class FakeLinuxApi:
    def __init__(self) -> None:
        self.exe_paths: dict[int, str | None] = {}
        self.uids: dict[int, int | None] = {}
        self.own_uid: int | None = 1000
        self.raise_exe = False
        self.raise_uid = False
        self.raise_own = False

    def exe_path(self, pid: int) -> str | None:
        if self.raise_exe:
            raise OSError("sample unreadable")
        return self.exe_paths.get(pid)

    def effective_uid(self, pid: int) -> int | None:
        if self.raise_uid:
            raise OSError("sample unreadable")
        return self.uids.get(pid)

    def current_uid(self) -> int | None:
        if self.raise_own:
            raise OSError("sample unreadable")
        return self.own_uid


class FakeMacApi:
    def __init__(self) -> None:
        self.bundle: str | None = "com.sample.mail"
        self.locked: bool | None = False
        self.console: bool | None = True
        self.own_uid: int | None = 501
        self.uids: dict[int, int | None] = {12: 501}
        self.accessibility: bool | None = True
        self.recording: bool | None = True
        self.request_accessibility_result: bool | None = True
        self.request_recording_result: bool | None = True
        self.raise_bundle = False
        self.raise_locked = False
        self.raise_console = False
        self.raise_uid = False
        self.raise_own = False
        self.raise_accessibility = False
        self.raise_recording = False
        self.raise_requests = False
        self.accessibility_requests = 0
        self.recording_requests = 0
        self.focused: tuple[str, str] | None = ("AXTextField", "")
        self.raise_elements = False

    def bundle_id(self, pid: int) -> str | None:
        del pid
        if self.raise_bundle:
            raise OSError("sample unreadable")
        return self.bundle

    def is_locked(self) -> bool | None:
        if self.raise_locked:
            raise OSError("sample unreadable")
        return self.locked

    def session_active(self) -> bool | None:
        if self.raise_console:
            raise OSError("sample unreadable")
        return self.console

    def process_uid(self, pid: int) -> int | None:
        if self.raise_uid:
            raise OSError("sample unreadable")
        return self.uids.get(pid)

    def current_uid(self) -> int | None:
        if self.raise_own:
            raise OSError("sample unreadable")
        return self.own_uid

    def focused_kind(self, pid: int, window_id: int) -> tuple[str, str] | None:
        if self.raise_elements:
            raise OSError("sample unreadable")
        return self.focused if window_id == 7 else None

    def words_at(self, pid: int, x: float, y: float) -> frozenset[str]:
        if self.raise_elements:
            raise OSError("sample unreadable")
        return frozenset({f"{x:g},{y:g}"})

    def is_at(self, pid: int, window_id: int, role: str, part: Box) -> bool:
        if self.raise_elements:
            raise OSError("sample unreadable")
        return window_id == 7 and role == "AXRow"

    def go_to_end(
        self, pid: int, window_id: int, line: FilledLine, stopped: Callable[[], bool]
    ) -> bool | None:
        if self.raise_elements:
            raise OSError("sample unreadable")
        return True if window_id == 7 and not stopped() else None

    def accessibility_trusted(self) -> bool | None:
        if self.raise_accessibility:
            raise OSError("sample unreadable")
        return self.accessibility

    def request_accessibility(self) -> bool | None:
        self.accessibility_requests += 1
        if self.raise_requests:
            raise OSError("sample unreadable")
        return self.request_accessibility_result

    def screen_recording_allowed(self) -> bool | None:
        if self.raise_recording:
            raise OSError("sample unreadable")
        return self.recording

    def request_screen_recording(self) -> bool | None:
        self.recording_requests += 1
        if self.raise_requests:
            raise OSError("sample unreadable")
        return self.request_recording_result


BusCall = tuple[str, str, str, str, str, bytes]


class FakeBus:
    def __init__(self, replies: list[bytes | Exception]) -> None:
        self.replies: deque[bytes | Exception] = deque(replies)
        self.calls: list[BusCall] = []
        self.closed = False

    def call(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: bytes = b"",
    ) -> bytes:
        self.calls.append((destination, path, interface, member, signature, body))
        if not self.replies:
            raise AssertionError("unexpected message bus call")
        reply = self.replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply

    def close(self) -> None:
        self.closed = True


class FakeOpener:
    def __init__(self, buses: list[FakeBus | Exception]) -> None:
        self.buses: deque[FakeBus | Exception] = deque(buses)
        self.calls: list[tuple[str, float, Mapping[str, str] | None]] = []

    def __call__(
        self, variable: str, timeout: float, env: Mapping[str, str] | None
    ) -> posix_host.LinuxBus:
        self.calls.append((variable, timeout, env))
        if not self.buses:
            raise AssertionError("unexpected message bus connection")
        item = self.buses.popleft()
        if isinstance(item, Exception):
            raise item
        return item


class FakeX11Api:
    def __init__(self) -> None:
        self.open_result: int | None = 42
        self.root = 100
        self.keycode = 9
        self.grab_results: deque[bool] = deque()
        self.opened: list[str | None] = []
        self.closed: list[int] = []
        self.grabs: list[tuple[int, int, int]] = []
        self.ungrabs: list[tuple[int, int, int]] = []
        self.events: deque[int] = deque()
        self.grab_called = threading.Event()
        self.ungrab_called = threading.Event()
        self.raise_on_open = False

    def open_display(self, name: str | None) -> int | None:
        self.opened.append(name)
        if self.raise_on_open:
            raise OSError("sample X11 failure")
        return self.open_result

    def close_display(self, display: int) -> None:
        self.closed.append(display)

    def default_root_window(self, display: int) -> int:
        del display
        return self.root

    def keysym_to_keycode(self, display: int, keysym: int) -> int:
        del display, keysym
        return self.keycode

    def grab_escape(self, display: int, keycode: int, root: int) -> bool:
        self.grabs.append((display, keycode, root))
        self.grab_called.set()
        return self.grab_results.popleft() if self.grab_results else True

    def ungrab_escape(self, display: int, keycode: int, root: int) -> None:
        self.ungrabs.append((display, keycode, root))
        self.ungrab_called.set()

    def pending(self, display: int) -> int:
        del display
        return len(self.events)

    def next_event_type(self, display: int) -> int:
        del display
        return self.events.popleft()


class FakeSocket:
    def __init__(self, incoming: bytes) -> None:
        self.incoming = bytearray(incoming)
        self.sent = bytearray()
        self.timeouts: list[float | None] = []
        self.closed = False

    def settimeout(self, value: float | None) -> None:
        self.timeouts.append(value)

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)

    def recv(self, size: int) -> bytes:
        if not self.incoming:
            return b""
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        return chunk

    def close(self) -> None:
        self.closed = True


def _bool_body(value: bool) -> bytes:
    return struct.pack("<I", 1 if value else 0)


def _variant_bool_body(value: bool) -> bytes:
    return b"\x01b\x00\x00" + struct.pack("<I", 1 if value else 0)


def _string_array_body(*values: str) -> bytes:
    elements = bytearray()
    for value in values:
        elements.extend(b"\0" * ((-len(elements)) % 4))
        raw = value.encode("utf-8")
        elements.extend(struct.pack("<I", len(raw)))
        elements.extend(raw)
        elements.append(0)
    return struct.pack("<I", len(elements)) + bytes(elements)


def _dbus_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return struct.pack("<I", len(raw)) + raw + b"\x00"


def _field_string(code: int, variant_signature: str, value: str) -> bytes:
    raw = value.encode("utf-8")
    data = bytearray(bytes([code, 1, ord(variant_signature), 0]))
    data.extend(struct.pack("<I", len(raw)))
    data.extend(raw)
    data.append(0)
    return bytes(data)


def _frame_bytes(
    kind: int,
    serial: int,
    body: bytes,
    *,
    reply_serial: int | None = None,
    signature: str = "",
    error_name: str | None = None,
) -> bytes:
    fields = bytearray()

    def pad_fields() -> None:
        fields.extend(b"\0" * ((-len(fields)) % 8))

    def add_field(code: int, variant_signature: str, value: str) -> None:
        pad_fields()
        fields.extend(_field_string(code, variant_signature, value))

    if error_name is not None:
        add_field(4, "s", error_name)
    if reply_serial is not None:
        pad_fields()
        fields.append(5)
        fields.extend(b"\x01u\x00")
        fields.extend(struct.pack("<I", reply_serial))
    if signature:
        pad_fields()
        fields.append(8)
        fields.extend(b"\x01g\x00")
        raw_signature = signature.encode("ascii")
        fields.append(len(raw_signature))
        fields.extend(raw_signature)
        fields.append(0)
    header = bytearray(b"l")
    header.extend(bytes([kind, 0, 1]))
    header.extend(struct.pack("<I", len(body)))
    header.extend(struct.pack("<I", serial))
    header.extend(struct.pack("<I", len(fields)))
    header.extend(fields)
    header.extend(b"\0" * ((-len(header)) % 8))
    return bytes(header) + body


async def _locked(system: ScreenSystem) -> bool:
    value = system.locked()
    if isinstance(value, bool):
        return value
    return bool(await value)


def test_linux_app_identity_is_the_program_file_and_fails_closed() -> None:
    api = FakeLinuxApi()
    api.exe_paths[10] = "/usr/bin/python3"
    api.exe_paths[11] = "/opt/Sample App/bin/sample (deleted)"
    api.exe_paths[12] = ""
    api.exe_paths[13] = "/usr/bin/bad\nname"
    api.exe_paths[14] = "/"

    assert posix_host.linux_app_of(10, api=api) == "python3"
    assert posix_host.linux_app_of(11, api=api) == "sample"
    assert posix_host.linux_app_of(12, api=api) is None
    assert posix_host.linux_app_of(13, api=api) is None
    assert posix_host.linux_app_of(14, api=api) is None
    assert posix_host.linux_app_of(99, api=api) is None
    assert posix_host.linux_app_of(0, api=api) is None
    assert posix_host.linux_app_of(-4, api=api) is None
    assert posix_host.linux_app_of(True, api=api) is None
    assert posix_host.linux_app_of(2_147_483_648, api=api) is None
    api.raise_exe = True
    assert posix_host.linux_app_of(10, api=api) is None


def test_linux_elevation_compares_effective_users_and_fails_closed() -> None:
    api = FakeLinuxApi()
    api.uids = {1: 1000, 2: 0, 3: 1001, 4: None, 5: -1, 6: True}
    assert not posix_host.linux_is_elevated(1, api=api)
    assert posix_host.linux_is_elevated(2, api=api)
    assert posix_host.linux_is_elevated(3, api=api)
    assert posix_host.linux_is_elevated(4, api=api)
    assert posix_host.linux_is_elevated(5, api=api)
    assert posix_host.linux_is_elevated(6, api=api)
    assert posix_host.linux_is_elevated(99, api=api)
    assert posix_host.linux_is_elevated(0, api=api)
    api.own_uid = None
    assert posix_host.linux_is_elevated(1, api=api)
    api.own_uid = 1000
    api.raise_uid = True
    assert posix_host.linux_is_elevated(1, api=api)
    api.raise_uid = False
    api.raise_own = True
    assert posix_host.linux_is_elevated(1, api=api)


def test_macos_app_identity_and_lock_and_session_fail_closed() -> None:
    api = FakeMacApi()
    assert posix_host.macos_app_of(12, api=api) == "com.sample.mail"
    assert posix_host.macos_app_of(0, api=api) is None
    assert posix_host.macos_app_of(12, api=api) is not None
    api.bundle = "  "
    assert posix_host.macos_app_of(12, api=api) is None
    api.bundle = "com.sample.\nbad"
    assert posix_host.macos_app_of(12, api=api) is None
    api.bundle = "com.sample.mail"
    api.raise_bundle = True
    assert posix_host.macos_app_of(12, api=api) is None

    api = FakeMacApi()
    assert posix_host.macos_is_locked(api=api) is False
    api.locked = True
    assert posix_host.macos_is_locked(api=api) is True
    api.locked = None
    assert posix_host.macos_is_locked(api=api) is True
    api.raise_locked = True
    assert posix_host.macos_is_locked(api=api) is True

    api = FakeMacApi()
    assert posix_host.macos_session_active(api=api) is True
    api.console = False
    assert posix_host.macos_session_active(api=api) is False
    api.console = None
    assert posix_host.macos_session_active(api=api) is False
    api.raise_console = True
    assert posix_host.macos_session_active(api=api) is False


def test_macos_element_reads_fail_closed() -> None:
    api = FakeMacApi()
    system = posix_host.screen_system(system="macos", mac_api=api)
    assert system.focused_kind is not None and system.words_at is not None
    assert system.focused_kind(12, 7) == ("AXTextField", "")
    assert system.focused_kind(12, 8) is None and system.focused_kind(0, 7) is None
    assert system.words_at(12, 3, 4) == {"3,4"} and system.words_at(0, 3, 4) == frozenset()
    assert system.go_to_end is not None and system.is_at is not None
    line, part = FilledLine(3, 4, "Ada"), Box(0, 0, 10, 10)
    assert system.go_to_end(12, 7, line, lambda: False)
    assert not system.go_to_end(0, 7, line, lambda: False)
    assert system.is_at(12, 7, "AXRow", part) and not system.is_at(0, 7, "AXRow", part)
    api.focused = ("", "AXSecureTextField")
    assert system.focused_kind(12, 7) is None
    api.raise_elements = True
    assert system.focused_kind(12, 7) is None and system.words_at(12, 3, 4) == frozenset()
    assert not system.go_to_end(12, 7, line, lambda: False)
    assert not system.is_at(12, 7, "AXRow", part)


def test_macos_elevation_compares_users_and_fails_closed() -> None:
    api = FakeMacApi()
    assert not posix_host.macos_is_elevated(12, api=api)
    api.uids[13] = 0
    assert posix_host.macos_is_elevated(13, api=api)
    api.uids[14] = 502
    assert posix_host.macos_is_elevated(14, api=api)
    api.uids[15] = None
    assert posix_host.macos_is_elevated(15, api=api)
    assert posix_host.macos_is_elevated(99, api=api)
    assert posix_host.macos_is_elevated(0, api=api)
    api.own_uid = None
    assert posix_host.macos_is_elevated(12, api=api)
    api.own_uid = 501
    api.raise_uid = True
    assert posix_host.macos_is_elevated(12, api=api)
    api.raise_uid = False
    api.raise_own = True
    assert posix_host.macos_is_elevated(12, api=api)


async def test_screen_system_dispatches_and_unknown_or_unavailable_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    linux_api = FakeLinuxApi()
    linux_api.exe_paths[20] = "/usr/bin/mail"
    linux_api.uids[20] = 1000
    linux_bus = FakeBus([_variant_bool_body(False)])
    opener = FakeOpener([linux_bus])
    linux = posix_host.screen_system(
        system="linux", linux_api=linux_api, open_bus=opener, env={"X": "y"}
    )
    assert await _locked(linux) is False
    assert linux.app_of(20) == "mail"
    assert linux.elevated(20) is False
    assert linux.as_png is None and linux.as_jpeg is None and linux.opening is None
    assert opener.calls == [("system", posix_host._BUS_LIMIT_SECONDS, {"X": "y"})]
    assert linux_bus.closed

    mac_api = FakeMacApi()
    mac = posix_host.screen_system(system="macos", mac_api=mac_api)
    assert mac.app_of(12) == "com.sample.mail"
    assert mac.elevated(12) is False
    assert mac.locked() is False

    for closed in (
        posix_host.screen_system(system="windows"),
        posix_host.screen_system(system="beos"),
    ):
        assert closed.app_of(12) is None
        assert closed.elevated(12) is True
        assert closed.locked() is True

    monkeypatch.setattr(posix_host, "_default_linux_api", lambda: None)
    monkeypatch.setattr(posix_host, "_default_mac_api", lambda: None)
    for closed in (
        posix_host.screen_system(system="linux"),
        posix_host.screen_system(system="macos"),
        posix_host.linux_screen_system(),
        posix_host.macos_screen_system(),
    ):
        assert closed.app_of(12) is None
        assert closed.elevated(12) is True
        assert closed.locked() is True


async def test_linux_screen_system_locks_through_the_system_bus_fail_closed() -> None:
    api = FakeLinuxApi()
    unlocked = FakeBus([_variant_bool_body(False)])
    system = posix_host.linux_screen_system(api=api, open_bus=FakeOpener([unlocked]))
    assert await _locked(system) is False
    assert unlocked.calls[0][0] == "org.freedesktop.login1"
    assert unlocked.calls[0][1] == "/org/freedesktop/login1/session/auto"
    assert unlocked.calls[0][2] == "org.freedesktop.DBus.Properties"
    assert unlocked.calls[0][3] == "Get"
    assert unlocked.calls[0][4] == "ss"
    assert b"org.freedesktop.login1.Session" in unlocked.calls[0][5]
    assert b"LockedHint" in unlocked.calls[0][5]

    locked = FakeBus([_variant_bool_body(True)])
    system_locked = posix_host.linux_screen_system(api=api, open_bus=FakeOpener([locked]))
    assert await _locked(system_locked) is True

    failed_open = posix_host.linux_screen_system(api=api, open_bus=FakeOpener([OSError("no bus")]))
    assert await _locked(failed_open) is True

    failed_call = FakeBus([RuntimeError("bus went away")])
    system_failed = posix_host.linux_screen_system(api=api, open_bus=FakeOpener([failed_call]))
    assert await _locked(system_failed) is True
    assert failed_call.closed

    malformed = FakeBus([b"\x01s\x00\x00" + struct.pack("<I", 1)])
    system_malformed = posix_host.linux_screen_system(api=api, open_bus=FakeOpener([malformed]))
    assert await _locked(system_malformed) is True


def _items_body(
    *items: tuple[str, int, tuple[str, ...]],
    names: tuple[str, ...] = (),
    states: tuple[int, ...] = (),
) -> bytes:
    """GTK 4's answer to GetItems, a((so)(so)(so)iiassusau)."""
    writer = posix_host._Writer()
    for number, (path, role, interfaces) in enumerate(items):
        writer.align(8)
        for name, place in ((":1.5", path), (":1.5", "/root"), ("", "/org/a11y/atspi/null")):
            writer.align(8)
            writer.string(name)
            writer.string(place)
        writer.u32(0xFFFFFFFF)
        writer.u32(0)
        writer.align(4)
        writer.data.extend(_string_array_body(*interfaces))
        writer.string(names[number] if names else "Sample name")
        writer.u32(role)
        writer.string("")
        writer.u32(8)
        writer.u32(states[number] if states else 1)
        writer.u32(2)
    return struct.pack("<II", len(writer.data), 0) + bytes(writer.data)


def _children_body(*names: str) -> bytes:
    writer = posix_host._Writer()
    for name in names:
        writer.align(8)
        writer.string(name)
        writer.string("/org/a11y/atspi/accessible/root")
    return struct.pack("<II", len(writer.data), 0) + bytes(writer.data)


_FIELD = ("org.a11y.atspi.Accessible", "org.a11y.atspi.Text", "org.a11y.atspi.EditableText")


def _field_texts(*replies: bytes | Exception) -> tuple[FieldTexts | None, FakeBus]:
    session = FakeBus([_dbus_string("unix:path=/run/sample/at-spi")])
    bus = FakeBus(list(replies))
    opener = FakeOpener([session, bus])
    texts = posix_host.linux_field_texts(20, open_bus=opener)
    assert opener.calls[1][2] == {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/sample/at-spi"}
    assert session.closed and bus.closed
    return texts, bus


def test_linux_tells_which_field_texts_gtk4_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    def fields(*texts: str | Entry) -> tuple[set[str], bool] | None:
        entries = [Entry(text) if isinstance(text, str) else text for text in texts]
        read = posix_host.linux_field_texts(20, open_bus=Gtk4Bus(*entries).open)
        return None if read is None else (set(read.shown), read.hiding)

    found = [_children_body(":1.5"), struct.pack("<I", 20)]
    items = _items_body(("/label", 29, ()), ("/name", 61, _FIELD))
    ada = [_dbus_string("Ada"), _dbus_string("Ada")]
    read, bus = _field_texts(*found, items, *ada)
    assert read == FieldTexts(
        frozenset({"Ada"}), False, (Gtk4Field((":1.5", "/name"), "Sample name", "", "Ada"),)
    )
    assert [(call[0], call[1], call[3]) for call in bus.calls] == [
        ("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root", "GetChildren"),
        ("org.freedesktop.DBus", "/org/freedesktop/DBus", "GetConnectionUnixProcessID"),
        (":1.5", "/org/a11y/atspi/cache", "GetItems"),
        (":1.5", "/name", "GetText"),
        (":1.5", "/name", "GetStringAtOffset"),
    ]
    assert fields("Ada", "") == ({"Ada"}, False)
    # A text of several paragraphs is drawn one by one, and a long one is not read to its end.
    long = Entry("a" * 5000, lines=True)
    assert fields("one\ntwo", long) == ({"one\ntwo", "a" * 4096}, False)
    # One line of one character can be dots. The program is asked for each, up to a limit.
    assert fields("a" * 128) == ({"a" * 128}, False)
    assert fields("a" * 129) == (set(), True)
    # Dots, also where a password starts with one or its last character still shows. GTK 4.20
    # gives them for the text too, and an app can choose another character for them.
    for newer in (False, True):
        secret = Entry("secret", dots="\u2022", newer=newer)
        assert fields("Ada", secret) == ({"Ada"}, True)
        assert fields(replace(secret, text="\u2022secret")) == (set(), True)
        assert fields(replace(secret, hint=True)) == (set(), True)
        assert fields(replace(secret, dots="#")) == (set(), True)
        # A text that starts with the character that the program chose, or a blank for each.
        assert fields(replace(secret, text="#abc", dots="#")) == (set(), True)
        assert fields(replace(secret, text="#" * 32 + "abc", dots="#", hint=True)) == (set(), True)
        assert fields(replace(secret, text=" Ada", dots=" ")) == (set(), True)
        # The same words in a field that shows them do not make a password known.
        assert fields("Ada", replace(secret, text="Ada")) == ({"Ada"} if newer else set(), True)
    # These would look the same in a field that hides them.
    assert fields("s", "\u2022\u2022x", "x\u25cf\u25cf") == (set(), False)
    assert fields("\u2022\u2022") == (set(), True)
    # A field that GTK itself calls a password, also when the person made it visible.
    assert fields(Entry("Ada", role=40)) == (set(), True) == fields(Entry(role=40))

    # A program that does not answer, one that is not there, and an answer of another kind.
    gone = posix_host._DBusError("org.freedesktop.DBus.Error.NameHasNoOwner")
    assert _field_texts(*found, gone)[0] is None
    assert _field_texts(_children_body(":1.5"), struct.pack("<I", 21))[0] is None
    assert _field_texts(_children_body(":1.5"), gone)[0] is None
    assert _field_texts(*found, items[:-4])[0] is None
    assert _field_texts(*found, struct.pack("<II", 4, 0) + b"\0" * 4)[0] is None
    assert posix_host.linux_field_texts(20, open_bus=FakeOpener([OSError("no bus")])) is None
    # Too many fields, and too much time.
    monkeypatch.setattr(posix_host, "_MAX_FIELDS", 0)
    assert fields("Ada") is None
    monkeypatch.undo()
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", -1.0)
    assert fields("Ada") is None


def test_a_late_answer_of_the_last_field_does_not_count(monkeypatch: pytest.MonkeyPatch) -> None:
    items = _items_body(("/name", 61, _FIELD))
    replies: list[bytes | Exception] = [
        _children_body(":1.5"),
        struct.pack("<I", 20),
        items,
        *[_dbus_string("Ada")] * 2,
    ]
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    class Slow(FakeBus):
        def call(self, *words: Any, **more: Any) -> bytes:
            now[0] += 3 if words[3] == "GetStringAtOffset" else 0.7
            return super().call(*words, **more)

    session = FakeBus([_dbus_string("unix:path=/run/sample/at-spi")])
    opener = FakeOpener([session, Slow(replies)])
    assert posix_host.linux_field_texts(20, open_bus=opener) is None


def test_a_bus_that_sends_other_messages_does_not_get_more_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    class Slow(FakeSocket):
        def recv(self, size: int) -> bytes:
            now[0] += 0.4
            return super().recv(size)

    sock = Slow(_frame_bytes(4, 50, b"", signature="s") * 50)
    with pytest.raises(posix_host._DBusError, match="too long"):
        _bus_for_test(sock).call("a.b", "/", "a.b", "Get")
    assert now[0] < 2


def _variant_number(value: int) -> bytes:
    return b"\x01i\x00\x00" + struct.pack("<I", value)


@dataclass
class Entry:
    """A field of a GTK 4 program. An entry leaves the caret in front of inserted text."""

    text: str = ""
    name: str = ""
    caret: int = 0
    role: int = 61
    states: int = 1 << 7
    # What is drawn for every character, and whether the last one still shows.
    dots: str = ""
    hint: bool = False
    # GTK 4.20 gives what is drawn when it is asked for the text. A bare line of text gives it
    # for one character too.
    newer: bool = False
    bare: bool = False
    writable: bool = True
    # A field with several lines moves its caret when text arrives. That kind and a bare line of
    # text do not let it be set in GTK 4.18.
    lines: bool = False
    fixed: bool = False
    # A program can shorten or change what is typed, and keep what it is asked to remove.
    most: int = 5000
    changes: Callable[[str], str] = str
    keeps: bool = False
    gone: bool = False

    @property
    def drawn(self) -> str:
        if not self.dots:
            return self.text
        shown = self.text[-1:] if self.hint else ""
        return self.dots * (len(self.text) - len(shown)) + shown


class Gtk4Bus:
    """The accessibility bus with one GTK 4 program, whose process is 20."""

    def __init__(self, *fields: Entry) -> None:
        self.fields = {f"/{place}": field for place, field in enumerate(fields)}
        self.calls: list[str] = []
        self.before: Callable[[str], None] = lambda member: None

    def open(self, _name: str, _limit: float, env: Mapping[str, str] | None) -> posix_host.LinuxBus:
        return self if env else FakeBus([_dbus_string("unix:path=/run/sample/at-spi")])

    def close(self) -> None: ...

    def field(self, number: int = 0) -> Gtk4Field:
        """What the program says of its field with that number."""
        place = f"/{number}"
        entry = self.fields[place]
        words = (entry.drawn if entry.newer else entry.text)[:4096]
        return Gtk4Field((":1.5", place), entry.name, "", words)

    async def write(self, field: Gtk4Field | None, text: str) -> Written:
        return await posix_host.linux_write_field(20, field, text, open_bus=self.open)

    def call(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: bytes = b"",
    ) -> bytes:
        del destination, signature
        self.before(member)
        self.calls.append(member)
        if member == "GetChildren":
            return _children_body(":1.5")
        if member == "GetConnectionUnixProcessID":
            return struct.pack("<I", 20)
        if member == "GetItems":
            fields = self.fields.values()
            return _items_body(
                *((place, field.role, _FIELD) for place, field in self.fields.items()),
                names=tuple(field.name for field in fields),
                states=tuple(field.states | field.lines << 17 for field in fields),
            )
        field = self.fields[path]
        if field.gone:
            raise posix_host._DBusError("org.freedesktop.DBus.Error.UnknownObject")
        words = posix_host._Reader(body)
        if member == "Get":
            assert words.string() == "org.a11y.atspi.Text"
            caret = words.string() == "CaretOffset"
            return _variant_number(field.caret if caret else len(field.text))
        if member == "GetText":
            text = field.drawn if field.newer else field.text
            return _dbus_string(text[words.u32() : words.u32()])
        if member == "GetStringAtOffset":
            return _dbus_string(field.drawn.split("\n")[0]) + b"\0" * 11
        if member == "GetCharacterAtOffset":
            text = field.drawn if field.bare else field.text
            return struct.pack("<I", ord((text[words.u32() :] or "\0")[0]))
        if member == "SetCaretOffset":
            if field.fixed or field.bare:
                raise posix_host._DBusError("org.freedesktop.DBus.Error.NotSupported")
            field.caret = words.u32()
            return _bool_body(True)
        if member == "RemoveSelection":
            # A bare line of text, and in GTK 4.18 one with several lines.
            if field.bare or (field.lines and field.fixed):
                raise posix_host._DBusError("org.freedesktop.DBus.Error.NotSupported")
            assert words.u32() == 1
            return _bool_body(False)
        assert interface == "org.a11y.atspi.EditableText"
        place = words.u32()
        if member == "DeleteText":
            if not field.keeps:
                field.text = field.text[:place] + field.text[words.u32() :]
            return _bool_body(not field.keeps)
        assert member == "InsertText"
        typed = words.string()
        assert words.u32() == len(typed.encode())
        if field.writable:
            typed = field.changes(typed)[: field.most - len(field.text)]
            field.text = field.text[:place] + typed + field.text[place:]
            field.caret += len(typed) if field.lines or place < field.caret else 0
        return _bool_body(field.writable)


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        (Entry(), "one, two, three"),
        # Where the caret was, in the middle of what the field held.
        (Entry(text="[]", caret=1), "[one, two, three]"),
        (Entry(text="[]", caret=1, lines=True, fixed=True), "[one, two, three]"),
        (
            Entry(text="d\u00e9j\u00e0 \U0001f600 ", caret=7),
            "d\u00e9j\u00e0 \U0001f600 one, two, three",
        ),
    ],
)
@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("newer", [True, False])
async def test_a_long_text_lands_in_a_gtk4_field_in_the_right_order(
    field: Entry, expected: str, named: bool, newer: bool
) -> None:
    field = replace(field, name="Sample" if named else "", newer=newer)
    other = Entry(text="Other", name="Other")
    bus = Gtk4Bus(other, field)
    now: Gtk4Field | None = bus.field(1)
    for part in ("one, ", "two, ", "three"):
        written = await bus.write(now, part)
        assert written.came is FieldWrite.TYPED
        now = written.field
    assert field.text == expected and other.text == "Other"
    assert now == bus.field(1)


async def test_a_caret_that_the_person_moves_is_where_a_bot_types() -> None:
    field = Entry("[]", "Sample", caret=1)
    bus = Gtk4Bus(field)
    assert (await bus.write(bus.field(), "abc")).came is FieldWrite.TYPED and field.caret == 4
    field.caret = 2
    assert (await bus.write(bus.field(), "-")).came is FieldWrite.TYPED
    assert field.text == "[a-bc]"

    def move(member: str) -> None:
        # The person clicks in the field while the text arrives.
        if member == "GetText" and "InsertText" in bus.calls:
            field.caret = 0

    bus = Gtk4Bus(field)
    bus.before = move
    assert (await bus.write(bus.field(), "+")).came is FieldWrite.TYPED
    assert field.text == "[a-+bc]" and "SetCaretOffset" in bus.calls


async def test_a_text_that_a_field_does_not_take_as_it_is_ends_the_typing() -> None:
    for field, text, left in (
        (Entry("+", most=4, caret=1), "+one", "one"),
        (Entry("full", most=4), "full", ""),
        (Entry(changes=str.upper), "ONE, TWO", "ONE, TWO"),
        (Entry(changes=lambda typed: typed + " "), "one, two ", "one, two "),
        # A list that gets real bullets hides nothing.
        (Entry(changes=lambda typed: "\u2022 " + typed), "\u2022 one, two", "\u2022 one, two"),
    ):
        bus = Gtk4Bus(field)
        assert await bus.write(bus.field(), "one, two") == Written(FieldWrite.CHANGED, left=left)
        assert field.text == text
    # Also when what it holds could be dots.
    for typed, text in (("ca", "CA"), ("a", "A"), ("aaaa", "AAAA")):
        field = Entry(changes=str.upper)
        bus = Gtk4Bus(field)
        assert await bus.write(bus.field(), typed) == Written(FieldWrite.CHANGED, left=text)
    # The dots of GTK 4.20 are the text of the bot by chance. One by one it tells the characters.
    field = Entry(changes=str.upper, dots="a", newer=True)
    bus = Gtk4Bus(field)
    assert (await bus.write(bus.field(), "aaaa")).came is FieldWrite.CHANGED
    # The next part would land in front of this one.
    field = Entry(fixed=True)
    bus = Gtk4Bus(field)
    stayed = Written(FieldWrite.CURSOR_STAYED, left="one, two")
    assert await bus.write(bus.field(), "one, two") == stayed
    assert field.text == "one, two"


@pytest.mark.parametrize(
    ("start", "moment"),
    [
        ("", ("GetCharacterAtOffset", 1)),
        # The inserted text is read first, and then the whole field.
        ("", ("GetText", 2)),
        ("", ("GetStringAtOffset", 1)),
        # Behind the first 4096 characters only the inserted text itself is read.
        ("+-" * 2250, ("GetCharacterAtOffset", 1)),
        ("+-" * 2250, ("GetText", 3)),
        # The read of the whole field ends in the middle of it.
        ("+-" * 2047 + "+", ("GetText", 3)),
    ],
)
@pytest.mark.parametrize("typed", ["abc", "ab", "aaaa"])
async def test_a_text_that_changes_while_it_is_checked_is_not_called_typed(
    start: str, moment: tuple[str, int], typed: str
) -> None:
    field = Entry(start, caret=len(start))
    bus = Gtk4Bus(field)
    seen: list[str] = []

    def shout(member: str) -> None:
        if "InsertText" in bus.calls:
            seen.append(member)
            if (member, seen.count(member)) == moment:
                field.text = field.text.upper()

    bus.before = shout
    changed = Written(FieldWrite.CHANGED, left=typed.upper())
    assert await bus.write(bus.field(), typed) == changed
    assert field.text == start + typed.upper()


async def test_what_a_field_holds_last_is_what_stays_of_a_text() -> None:
    # The read of the whole field ends in the middle of the text.
    for size in range(4085, 4100):
        field = Entry("+-" * (size // 2) + "+" * (size % 2), caret=size)
        field.changes = lambda typed: typed.replace("!", "")
        bus = Gtk4Bus(field)
        left = Written(FieldWrite.CHANGED, left="rm -rf ")
        assert await bus.write(bus.field(), "rm !-rf ") == left
    # The program sent the text and cleared the field.
    field = Entry()
    bus = Gtk4Bus(field)

    def send(member: str) -> None:
        if member == "GetText" and bus.calls.count(member) == 2:
            field.text = ""

    bus.before = send
    assert await bus.write(bus.field(), "rm -rf ") == Written(FieldWrite.CHANGED)


async def test_a_field_that_changes_at_every_answer_gets_no_text() -> None:
    field = Entry("ab")
    bus = Gtk4Bus(field)

    def turn(member: str) -> None:
        if member == "GetStringAtOffset":
            field.text = field.text[::-1]

    bus.before = turn
    assert await bus.write(bus.field(), "x") == Written(FieldWrite.HIDDEN)
    assert "InsertText" not in bus.calls and len(bus.calls) < 30
    # One that changes a single time hides nothing.
    field = Entry("ab")
    bus = Gtk4Bus(field)

    def turn_once(member: str) -> None:
        if member not in bus.calls:
            turn(member)

    bus.before = turn_once
    assert (await bus.write(None, "x")).came is FieldWrite.TYPED and field.text == "xba"


@pytest.mark.parametrize("hint", [True, False])
@pytest.mark.parametrize("dots", ["#", " "])
async def test_a_bare_line_that_can_be_dots_counts_as_hidden(hint: bool, dots: str) -> None:
    # It tells only what it draws, so nobody knows whether that is what it holds.
    field = Entry("secret", caret=6, dots=dots, hint=hint, newer=True, bare=True)
    bus = Gtk4Bus(field)
    read = posix_host.linux_field_texts(20, open_bus=bus.open)
    assert read is not None and read.hiding and not read.shown
    for meant in (bus.field(), None):
        assert await bus.write(meant, "z") == Written(FieldWrite.HIDDEN)
    assert field.text == "secret" and "InsertText" not in bus.calls
    # Nothing but a line of text can hide what it holds.
    for text, lines in (("Ada", False), ("----", True)):
        field = Entry(text, caret=len(text), lines=lines, fixed=True, bare=not lines)
        bus = Gtk4Bus(field)
        came = (await bus.write(bus.field(), "z")).came
        assert came is (FieldWrite.TYPED if lines else FieldWrite.CURSOR_STAYED)
        assert field.text == text + "z"
    # What a bot typed shows as it is, also when it could be dots.
    for text in ("10", "aaaa"):
        field = Entry(bare=True)
        bus = Gtk4Bus(field)
        stayed = Written(FieldWrite.CURSOR_STAYED, left=text)
        assert await bus.write(bus.field(), text) == stayed and field.text == text


@pytest.mark.parametrize("size", [0, 4090, 4095, 4500])
@pytest.mark.parametrize("behind", ["", "]"])
@pytest.mark.parametrize("name", ["City", ""])
@pytest.mark.parametrize("kind", ["", "lines", "fixed", "newer"])
@pytest.mark.parametrize(
    ("typed", "whole"), [("Lon", "London"), ("NY", "New York"), ("Lon", "LON"), ("Lon", "")]
)
async def test_a_text_that_a_program_changes_a_moment_later_is_not_called_typed(
    size: int, behind: str, name: str, kind: str, typed: str, whole: str
) -> None:
    before = ("+-" * 2250)[:size]
    came: list[FieldWrite] = []
    # The program does it before one of the answers: the first, the second and so on to the last.
    for late in range(1, 60):
        field = Entry(before + behind, name, caret=size)
        field.lines, field.fixed, field.newer = (kind == one for one in ("lines", "fixed", "newer"))
        bus = Gtk4Bus(field)
        after: list[str] = []

        def change(
            member: str,
            bus: Gtk4Bus = bus,
            field: Entry = field,
            after: list[str] = after,
            late: int = late,
        ) -> None:
            if "InsertText" in bus.calls:
                after.append(member)
                if len(after) == late:
                    field.text = before + whole + behind

        bus.before = change
        written = await bus.write(bus.field(), typed)
        came.append(written.came)
        if len(after) < late:
            break
        assert written == Written(FieldWrite.CHANGED, left=whole), (late, after)
        assert field.text == before + whole + behind
    # Without a change it is typed, and every answer had its turn.
    assert came[-1] is (FieldWrite.CURSOR_STAYED if kind == "fixed" else FieldWrite.TYPED)
    assert 8 <= len(came) < 59


async def test_a_field_that_does_not_stop_growing_is_not_called_typed() -> None:
    field = Entry()
    bus = Gtk4Bus(field)

    def grow(member: str) -> None:
        if member == "Get" and "InsertText" in bus.calls:
            field.text += "+"

    bus.before = grow
    written = await bus.write(bus.field(), "abc")
    assert written.came is FieldWrite.CHANGED and written.left.startswith("abc+")

    # One whose length is another at the end of every look, with the text of the bot in between.
    field = Entry()
    bus = Gtk4Bus(field)
    asked: list[str] = []

    def turn(member: str) -> None:
        if member == "Get" and "InsertText" in bus.calls:
            asked.append(member)
            field.text = "abc+" if len(asked) % 4 == 0 else "abc"

    bus.before = turn
    assert await bus.write(bus.field(), "abc") == Written(FieldWrite.CHANGED, left="abc")


async def test_text_goes_only_to_the_one_gtk4_field_that_was_meant() -> None:
    async def write(
        meant: int | None, *fields: Entry, then: Callable[[Gtk4Bus], None] = lambda bus: None
    ) -> tuple[FieldWrite, list[str]]:
        bus = Gtk4Bus(*fields)
        field = None if meant is None else bus.field(meant)
        then(bus)
        came = (await bus.write(field, "x y")).came
        return came, [field.text for field in bus.fields.values()]

    def swap(bus: Gtk4Bus) -> None:
        first, second = bus.fields["/0"], bus.fields["/1"]
        first.text, second.text = second.text, first.text

    def rename(bus: Gtk4Bus) -> None:
        bus.fields["/0"].name = "City"

    def leave(bus: Gtk4Bus) -> None:
        del bus.fields["/0"]

    focused = 1 << 7 | 1 << 12
    assert await write(1, Entry(), Entry()) == (FieldWrite.TYPED, ["", "x y"])
    # A field that holds something else, or got another name, or is no longer there.
    names = Entry("Ada", "Name"), Entry("Eve", "Name")
    not_typed = FieldWrite.NOT_TYPED
    assert await write(1, *names, then=swap) == (not_typed, ["Eve", "Ada"])
    assert await write(0, Entry("Ada", "Name"), then=rename) == (not_typed, ["Ada"])
    assert await write(0, Entry(), then=leave) == (not_typed, [])
    # Without a name of its own: the field with the keyboard, or the only one.
    assert await write(None, Entry(), Entry(states=focused)) == (FieldWrite.TYPED, ["", "x y"])
    assert await write(None, Entry()) == (FieldWrite.TYPED, ["x y"])
    assert await write(None, Entry(), Entry()) == (FieldWrite.NO_FIELD, ["", ""])
    assert await write(None, Entry(states=0)) == (FieldWrite.NO_FIELD, [""])
    assert await write(None) == (FieldWrite.NO_FIELD, [])
    # The field takes no text. Another one never gets it instead.
    fixed = Entry(name="Name", writable=False)
    assert await write(0, fixed, Entry(states=focused)) == (not_typed, ["", ""])


@pytest.mark.parametrize("newer", [True, False])
async def test_text_does_not_stay_in_a_gtk4_field_that_hides_it(newer: bool) -> None:
    async def write(field: Entry, text: str = "by a bot") -> tuple[FieldWrite, bool]:
        bus = Gtk4Bus(field)
        written = await bus.write(bus.field(), text)
        assert written.field is None
        return written.came, "InsertText" in bus.calls

    hidden = Entry(name="Name", dots="\u2022", newer=newer)
    for field, sent in (
        (hidden, True),
        (replace(hidden, hint=True), True),
        # A character that nobody expects, and a field that takes only a part.
        (replace(hidden, dots="b"), True),
        (replace(hidden, dots=" "), True),
        (replace(hidden, most=3), True),
        # What it held looks like its own dots, and more of it than is read one by one.
        (replace(hidden, text="#" * 40, caret=40, dots="#", hint=True), True),
        (replace(hidden, text="#" * 32 + "abc", caret=35, dots="#", hint=True), False),
        (replace(hidden, text="#" * 200 + "abc", caret=203, dots="#", hint=True), False),
        (replace(hidden, text="secret"), False),
        (Entry("Ada", "Name", role=40, newer=newer), False),
    ):
        before = field.text
        assert await write(field) == (FieldWrite.HIDDEN, sent)
        assert field.text == before
    # The text of a bot can look like dots.
    assert await write(replace(hidden, dots=""), "**") == (FieldWrite.HIDDEN, True)
    # The program keeps the text or changes it, so nobody can say what may be removed.
    assert await write(replace(hidden, keeps=True)) == (FieldWrite.LEFT, True)
    bare = replace(hidden, bare=True, newer=True)
    for field in (replace(bare), replace(bare, hint=True), replace(bare, dots="x")):
        assert await write(field) == (FieldWrite.LEFT, True)
    changed = replace(hidden, changes=str.upper)
    assert await write(changed) == (FieldWrite.LEFT, True)
    assert changed.text == "BY A BOT"


@pytest.mark.parametrize("newer", [True, False])
async def test_what_the_person_types_in_a_hidden_field_is_never_removed(newer: bool) -> None:
    field = Entry(name="Name", dots="\u2022", newer=newer)
    bus = Gtk4Bus(field)

    def type_too(member: str) -> None:
        if member == "Get" and "InsertText" in bus.calls and "sample" not in field.text:
            field.text = "sample" + field.text

    bus.before = type_too
    left = Written(FieldWrite.LEFT, left="by a bot")
    assert await bus.write(bus.field(), "by a bot") == left
    assert field.text == "sampleby a bot" and "DeleteText" not in bus.calls

    # At every moment until the text is removed: over the first character, or behind the text.
    for late in range(2 * len("by a bot")):
        for change in (lambda text: "X" + text[1:], lambda text: text + "X"):
            field = Entry(name="Name", dots="\u2022", newer=newer)
            bus = Gtk4Bus(field)
            changed: list[str] = []

            def replace_too(
                member: str,
                field: Entry = field,
                bus: Gtk4Bus = bus,
                late: int = late,
                change: Callable[[str], str] = change,
                changed: list[str] = changed,
            ) -> None:
                if (
                    member == "GetCharacterAtOffset"
                    and not changed
                    and bus.calls.count(member) == late
                ):
                    field.text = change(field.text)
                    field.caret = 1 if field.text.startswith("X") else len(field.text)
                    changed.append(field.text)

            bus.before = replace_too
            assert await bus.write(bus.field(), "by a bot") == left
            assert [field.text] == changed and "DeleteText" not in bus.calls


@pytest.mark.parametrize("late", range(2, 8))
async def test_a_hidden_field_that_grows_while_it_is_checked_keeps_its_text(late: int) -> None:
    field = Entry(name="Name", dots="\u2022", newer=True)
    bus = Gtk4Bus(field)

    def insert(member: str) -> None:
        # The caret and the length are two answers, and the person types between them.
        if member == "Get" and bus.calls.count(member) == late:
            field.text, field.caret = "X" + field.text, 1

    bus.before = insert
    assert await bus.write(bus.field(), "abc") == Written(FieldWrite.LEFT, left="abc")
    assert field.text == "Xabc" and "DeleteText" not in bus.calls


async def test_nothing_is_removed_from_a_hidden_field_after_the_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = Entry(name="Name", dots="\u2022", newer=True)
    bus = Gtk4Bus(field)
    go_on, ended = threading.Event(), threading.Event()

    def hold(member: str) -> None:
        # The last look at the text before it would be removed.
        if member == "GetCharacterAtOffset" and bus.calls.count(member) == 3:
            assert go_on.wait(5)

    bus.before = hold
    monkeypatch.setattr(bus, "close", ended.set)
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", 0.1)
    assert await bus.write(bus.field(), "abc") == Written(FieldWrite.UNSURE, left="abc")
    go_on.set()
    assert await asyncio.to_thread(ended.wait, 5)
    assert field.text == "abc" and "DeleteText" not in bus.calls


async def test_a_gtk4_field_that_goes_away_or_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = Entry(name="Name")
    bus = Gtk4Bus(field)
    before = bus.field()

    def leave(member: str) -> None:
        # A dialog can close because of what was typed in it. Nobody can say that it did.
        field.gone = bool(field.text)

    bus.before = leave
    assert await bus.write(before, "x") == Written(FieldWrite.UNSURE, left="x")
    assert await bus.write(bus.field(), "x") == Written(FieldWrite.NOT_TYPED)
    no_bus = FakeOpener([OSError("no bus")])
    refused = await posix_host.linux_write_field(20, before, "x", open_bus=no_bus)
    assert refused == Written(FieldWrite.NOT_TYPED)

    # Too late, also for a call that is still waiting.
    slow = Gtk4Bus(Entry(name="Name"))
    slow.before = lambda member: time.sleep(0.02)
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", 0.05)
    assert await slow.write(slow.field(), "x") == Written(FieldWrite.NOT_TYPED)
    system = posix_host.linux_screen_system(api=FakeLinuxApi(), open_bus=slow.open)
    assert system.field_texts is not None and await system.field_texts(20) is None
    await asyncio.sleep(0.3)
    assert "InsertText" not in slow.calls


async def test_a_text_that_was_sent_before_the_time_was_up_is_not_called_untyped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = Entry(name="Name")
    bus = Gtk4Bus(field)
    go_on = threading.Event()

    def hold(member: str) -> None:
        if member == "Get" and field.text:
            assert go_on.wait(5)

    bus.before = hold
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", 0.2)
    assert await bus.write(bus.field(), "one") == Written(FieldWrite.UNSURE, left="one")
    go_on.set()
    await asyncio.sleep(0.2)
    # Nobody waits for it any more, so the caret stays with the person.
    assert field.text == "one" and field.caret == 0 and "SetCaretOffset" not in bus.calls


async def test_the_time_is_up_also_when_nobody_can_say_so(monkeypatch: pytest.MonkeyPatch) -> None:
    field = Entry(name="Name")
    bus = Gtk4Bus(field)
    bus.before = lambda member: time.sleep(0.05 if member == "Get" and field.text else 0)
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", 0.1)
    writing = asyncio.ensure_future(bus.write(bus.field(), "one"))
    await asyncio.sleep(0.02)
    # The one who waits is busy, so the thread has to know by itself.
    time.sleep(0.4)  # noqa: ASYNC251 - the busy event loop is what is tested
    assert (await writing).left == "one"
    assert field.caret == 0 and "SetCaretOffset" not in bus.calls


async def test_nothing_is_typed_in_a_gtk4_field_after_a_stop() -> None:
    field = Entry(name="Name")
    bus = Gtk4Bus(field)
    reached, go_on = threading.Event(), threading.Event()

    def hold(member: str) -> None:
        if member == "Get":
            reached.set()
            assert go_on.wait(5)

    bus.before = hold
    typing = asyncio.ensure_future(bus.write(bus.field(), "x"))
    await asyncio.to_thread(reached.wait, 5)
    typing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await typing
    go_on.set()
    await asyncio.sleep(0.2)
    assert not field.text and "InsertText" not in bus.calls


def test_a_bus_message_that_is_too_long_is_not_read() -> None:
    near, far = socket.socketpair()
    with near, far:
        far.sendall(b"l\2\1\1" + struct.pack("<III", 0xFFFFFFF0, 1, 16))
        with pytest.raises(posix_host._DBusError, match="too long"):
            posix_host._Bus(near, 1.0).call("a.b", "/", "a.b", "Get")


async def test_linux_accessibility_states_and_turn_on_through_the_session_bus() -> None:
    running_bus = FakeBus([_bool_body(True), _variant_bool_body(True)])
    opener = FakeOpener([running_bus])
    probes = posix_host.linux_probes(open_bus=opener, env={"A": "b"})
    assert isinstance(probes, ScreenProbes)
    assert await probes.accessibility() is LinuxAccessibility.RUNNING
    assert running_bus.closed
    assert opener.calls == [("session", posix_host._BUS_LIMIT_SECONDS, {"A": "b"})]
    assert running_bus.calls[0][0:4] == (
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameHasOwner",
    )
    assert running_bus.calls[0][4] == "s"
    assert running_bus.calls[0][5] == _dbus_string("org.a11y.Bus")
    assert running_bus.calls[1][0:4] == (
        "org.a11y.Bus",
        "/org/a11y/bus",
        "org.freedesktop.DBus.Properties",
        "Get",
    )
    assert running_bus.calls[1][4] == "ss"
    assert running_bus.calls[1][5] == _dbus_string("org.a11y.Status") + _dbus_string("IsEnabled")

    disabled_bus = FakeBus([_bool_body(True), _variant_bool_body(False)])
    assert (
        await posix_host.linux_accessibility(open_bus=FakeOpener([disabled_bus]))
        is LinuxAccessibility.NOT_RUNNING
    )

    activatable_bus = FakeBus(
        [_bool_body(False), _string_array_body("org.example.Service", "org.a11y.Bus")]
    )
    assert (
        await posix_host.linux_accessibility(open_bus=FakeOpener([activatable_bus]))
        is LinuxAccessibility.NOT_RUNNING
    )
    assert activatable_bus.calls[1][0:4] == (
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "ListActivatableNames",
    )
    assert activatable_bus.calls[1][4] == ""

    missing_bus = FakeBus([_bool_body(False), _string_array_body("org.example.Other")])
    assert (
        await posix_host.linux_accessibility(open_bus=FakeOpener([missing_bus]))
        is LinuxAccessibility.NOT_INSTALLED
    )

    for failure in (
        FakeOpener([OSError("no bus")]),
        FakeOpener([FakeBus([RuntimeError("bus died")])]),
        FakeOpener([FakeBus([b"\x07\x00\x00\x00"])]),
        FakeOpener([FakeBus([_bool_body(True), b"\x01b\x00"])]),
    ):
        assert (
            await posix_host.linux_accessibility(open_bus=failure)
            is LinuxAccessibility.NOT_INSTALLED
        )


async def test_linux_turn_on_accessibility_asks_and_swallows_failures(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus = FakeBus([_dbus_string("/org/a11y/bus"), b""])
    await posix_host.linux_turn_on_accessibility(open_bus=FakeOpener([bus]))
    assert bus.closed
    assert bus.calls[0][0:4] == ("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress")
    assert bus.calls[0][4] == ""
    assert bus.calls[1][0:4] == (
        "org.a11y.Bus",
        "/org/a11y/bus",
        "org.freedesktop.DBus.Properties",
        "Set",
    )
    assert bus.calls[1][4] == "ssv"
    assert bus.calls[1][5] == (
        _dbus_string("org.a11y.Status")
        + _dbus_string("IsEnabled")
        + b"\x01b\x00\x00\x00\x00"
        + struct.pack("<I", 1)
    )

    with caplog.at_level(logging.WARNING, logger="drover.desktop_screen.posix_host"):
        await posix_host.linux_turn_on_accessibility(open_bus=FakeOpener([RuntimeError("no bus")]))
        await posix_host.linux_turn_on_accessibility(
            open_bus=FakeOpener([FakeBus([RuntimeError("bus refused")])])
        )
    assert any("could not be turned on" in record.message for record in caplog.records)

    probes = posix_host.linux_probes(open_bus=FakeOpener([FakeBus([b"", b""])]))
    await probes.turn_on_accessibility()


def test_screen_facts_and_probes_preserve_wayland_and_no_session_refusal() -> None:
    x11 = posix_host.screen_facts(
        "/home/sample/driver",
        True,
        system="linux",
        env={
            "XDG_SESSION_TYPE": "x11",
            "XDG_CURRENT_DESKTOP": "ubuntu:GNOME",
            "DISPLAY": ":0",
        },
    )
    assert x11.system == "linux" and x11.has_driver
    assert x11.linux == LinuxDesktop("x11", "gnome")
    wayland = posix_host.screen_facts(
        "/home/sample/driver",
        True,
        system="linux",
        env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
    )
    assert wayland.linux.session == "wayland"
    no_session = posix_host.screen_facts("/home/sample/driver", True, system="linux", env={})
    assert no_session.linux == LinuxDesktop()
    mac = posix_host.screen_facts("/Users/sample/Library/Drover", True, system="macos", env={})
    assert mac.system == "macos" and mac.version == current_version()

    opener = FakeOpener([FakeBus([_bool_body(True), _variant_bool_body(True)])])
    assert isinstance(posix_host.screen_probes(system="linux", open_bus=opener), ScreenProbes)
    assert posix_host.screen_probes(system="macos") is None
    assert posix_host.screen_probes(system="windows") is None


def test_dbus_frame_encoding_and_decoding_round_trip_and_errors() -> None:
    request = posix_host._DBusRequest(
        "org.sample.Service",
        "/org/sample/Path",
        "org.sample.Interface",
        "DoThing",
        "ss",
        _dbus_string("first") + _dbus_string("second"),
    )
    raw = posix_host._encode_method_call(7, request)
    assert raw[0:4] == b"l\x01\x00\x01"
    assert struct.unpack_from("<I", raw, 4)[0] == len(request.body)
    assert raw.endswith(request.body)
    assert len(raw) % 8 == (len(request.body) % 8)
    frame = posix_host._decode_frame(raw)
    assert frame.kind == 1 and frame.reply_serial is None
    assert frame.signature == "ss"
    assert frame.body == request.body
    fields = posix_host._decode_frame(_frame_bytes(2, 9, b"", reply_serial=7))
    assert fields.kind == 2 and fields.reply_serial == 7
    assert fields.body == b""

    reply = _frame_bytes(2, 99, _variant_bool_body(True), reply_serial=7, signature="v")
    decoded = posix_host._decode_frame(reply)
    assert decoded.kind == 2
    assert decoded.reply_serial == 7
    assert decoded.signature == "v"
    assert posix_host._read_variant_bool(decoded.body) is True

    error = _frame_bytes(3, 100, b"", reply_serial=7, error_name="org.sample.Error")
    parsed_error = posix_host._decode_frame(error)
    assert parsed_error.kind == 3
    assert parsed_error.reply_serial == 7
    assert parsed_error.error_name == "org.sample.Error"

    with pytest.raises(posix_host._DBusError):
        posix_host._decode_frame(b"l\x02")
    with pytest.raises(posix_host._DBusError):
        posix_host._decode_frame(raw[:-1])
    with pytest.raises(posix_host._DBusError):
        posix_host._read_variant_bool(_bool_body(True))
    with pytest.raises(posix_host._DBusError):
        posix_host._read_bool(b"\x02\x00\x00\x00")
    with pytest.raises(posix_host._DBusError):
        posix_host._read_string_array(b"\x09\x00\x00\x00abc")


def test_bus_call_matches_replies_and_raises_errors() -> None:
    signal = _frame_bytes(4, 50, b"", signature="s")
    reply = _frame_bytes(2, 51, _bool_body(True), reply_serial=1, signature="b")
    sock = FakeSocket(signal + reply)
    bus = _bus_for_test(sock)
    body = bus.call(
        "org.sample.Service",
        "/org/sample/Path",
        "org.sample.Interface",
        "DoThing",
        "s",
        _dbus_string("value"),
    )
    assert body == _bool_body(True)
    # Every part of the answer gets what is left of one time.
    assert sock.timeouts[0] == 1.5
    assert all(0 < (left or 0) <= 1.5 for left in sock.timeouts)
    sent = posix_host._decode_frame(bytes(sock.sent))
    assert sent.kind == 1 and sent.signature == "s"
    assert sent.body == _dbus_string("value")
    bus.close()
    assert sock.closed

    error_sock = FakeSocket(
        _frame_bytes(
            3, 12, b"", reply_serial=1, error_name="org.freedesktop.DBus.Error.AccessDenied"
        )
    )
    with pytest.raises(posix_host._DBusError, match="AccessDenied"):
        _bus_for_test(error_sock).call(
            "org.sample.Service",
            "/org/sample/Path",
            "org.sample.Interface",
            "DoThing",
        )

    with pytest.raises(posix_host._DBusError):
        _bus_for_test(FakeSocket(b"")).call(
            "org.sample.Service",
            "/org/sample/Path",
            "org.sample.Interface",
            "DoThing",
        )


def _message_bus(listener: socket.socket, asked: list[bytes]) -> None:
    """Answers one client the way dbus-daemon does: it hangs up unless Hello comes first."""
    client, _address = listener.accept()
    with client, client.makefile("rb") as given:
        client.settimeout(5)
        assert given.read(1) == b"\0" and given.readline().startswith(b"AUTH EXTERNAL ")
        client.sendall(b"OK 0123456789abcdef0123456789abcdef\r\n")
        assert given.readline() == b"BEGIN\r\n"
        while len(head := given.read(16)) == 16:
            body, serial, fields = struct.unpack("<III", head[4:16])
            rest = given.read(fields + (-fields) % 8)
            given.read(body)
            asked.append(next(name for name in (b"Hello", b"NameHasOwner", b"Get") if name in rest))
            if asked[0] != b"Hello":
                return
            if asked[-1] == b"Hello":
                name = _dbus_string(":1.7")
                client.sendall(_frame_bytes(2, 1, name, reply_serial=serial, signature="s"))
                # The bus also says which name the client got. No one asked for that.
                client.sendall(_frame_bytes(4, 2, name, signature="s"))
            elif asked[-1] == b"NameHasOwner":
                client.sendall(_frame_bytes(2, 3, _bool_body(True), reply_serial=serial))
            else:
                client.sendall(_frame_bytes(2, 4, _variant_bool_body(False), reply_serial=serial))


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="needs Unix sockets")
async def test_the_probes_introduce_themselves_to_a_real_bus_socket() -> None:
    # A Unix socket's path can only be short, so pytest's own folder is too long on macOS.
    with tempfile.TemporaryDirectory(prefix="bus") as folder:
        path = str(Path(folder) / "bus")
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(path)
            listener.listen(2)
            listener.settimeout(5)
            address = f"unix:path={path}"
            env = {"DBUS_SESSION_BUS_ADDRESS": address, "DBUS_SYSTEM_BUS_ADDRESS": address}

            asked: list[bytes] = []
            bus = threading.Thread(target=_message_bus, args=(listener, asked))
            bus.start()
            found = await posix_host.linux_accessibility(env=env)
            bus.join(5)
            assert found is LinuxAccessibility.NOT_RUNNING
            assert asked == [b"Hello", b"NameHasOwner", b"Get"]

            asked = []
            bus = threading.Thread(target=_message_bus, args=(listener, asked))
            bus.start()
            assert posix_host.linux_is_locked(env=env) is False
            bus.join(5)
            assert asked == [b"Hello", b"Get"]


def _bus_for_test(sock: FakeSocket) -> posix_host._Bus:
    return posix_host._Bus(sock, 1.5)


def test_bus_address_parsing_and_environment_defaults() -> None:
    assert posix_host._parse_address(None) == []
    assert posix_host._parse_address("tcp:host=localhost,port=1") == []
    assert posix_host._parse_address("unix:path=/run/user/1000/bus") == [
        posix_host._Endpoint(path="/run/user/1000/bus")
    ]
    assert posix_host._parse_address("unix:path=relative") == []
    assert posix_host._parse_address("unix:abstract=%00sample") == [
        posix_host._Endpoint(abstract="\x00sample")
    ]
    assert posix_host._parse_address("unix:path=/first;unix:abstract=second") == [
        posix_host._Endpoint(path="/first"),
        posix_host._Endpoint(abstract="second"),
    ]
    parsed = posix_host._parse_address("unix:path=/run%20user/bus")
    assert parsed == [posix_host._Endpoint(path="/run user/bus")]
    assert posix_host._bus_addresses(
        "session", {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/session/bus"}
    ) == [posix_host._Endpoint(path="/session/bus")]
    assert posix_host._bus_addresses("session", {}) == []
    system = posix_host._bus_addresses("system", {})
    assert system and system[0].path == "/run/dbus/system_bus_socket"
    custom = posix_host._bus_addresses(
        "system", {"DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/system/bus"}
    )
    assert custom == [posix_host._Endpoint(path="/system/bus")]


def test_macos_permission_and_session_probes_fail_closed() -> None:
    api = FakeMacApi()
    assert posix_host.macos_accessibility_allowed(api=api) is True
    assert posix_host.macos_screen_recording_allowed(api=api) is True
    assert posix_host.macos_session_active(api=api) is True
    posix_host.macos_request_accessibility(api=api)
    posix_host.macos_request_screen_recording(api=api)
    assert api.accessibility_requests == 1 and api.recording_requests == 1

    api.accessibility = False
    api.recording = None
    api.console = None
    assert posix_host.macos_accessibility_allowed(api=api) is False
    assert posix_host.macos_screen_recording_allowed(api=api) is False
    assert posix_host.macos_session_active(api=api) is False
    api.accessibility = cast("bool | None", "yes")
    assert posix_host.macos_accessibility_allowed(api=api) is False
    api.accessibility = True
    api.recording = True
    api.console = True
    api.raise_accessibility = True
    api.raise_recording = True
    api.raise_console = True
    api.raise_requests = True
    assert posix_host.macos_accessibility_allowed(api=api) is False
    assert posix_host.macos_screen_recording_allowed(api=api) is False
    assert posix_host.macos_session_active(api=api) is False
    posix_host.macos_request_accessibility(api=api)
    posix_host.macos_request_screen_recording(api=api)


async def test_macos_probes_await_and_absent_macos_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = FakeMacApi()
    probes = posix_host.macos_probes(api=api)
    assert await probes.accessibility() is True
    assert await probes.screen_recording() is True
    assert await probes.session_active() is True
    await probes.request_accessibility()
    await probes.request_screen_recording()
    assert api.accessibility_requests == 1 and api.recording_requests == 1

    monkeypatch.setattr(posix_host, "_default_mac_api", lambda: None)
    absent = posix_host.macos_probes()
    assert await absent.accessibility() is False
    assert await absent.screen_recording() is False
    assert await absent.session_active() is False
    await absent.request_accessibility()
    await absent.request_screen_recording()
    assert posix_host.macos_accessibility_allowed() is False
    assert posix_host.macos_screen_recording_allowed() is False
    assert posix_host.macos_session_active() is False
    assert posix_host.macos_app_of(12) is None
    assert posix_host.macos_is_locked() is True
    assert posix_host.macos_is_elevated(12) is True


def test_x11_stop_key_probes_holds_presses_releases_and_disposes() -> None:
    api = FakeX11Api()
    key = posix_host.X11StopKey(logging.getLogger("test-posix"), ":99", api=api, look_every=0.01)
    try:
        assert key.works is True
        assert api.opened == [":99"]
        assert api.grabs == [(42, 9, 100)]
        assert api.ungrabs == [(42, 9, 100)]
        assert api.closed == []

        pressed = threading.Event()
        stops: list[int] = []

        def stop() -> None:
            stops.append(1)
            pressed.set()

        key.pressed = stop
        assert key.pressed is stop

        api.grab_called.clear()
        api.ungrab_called.clear()
        key.hold(True)
        assert api.grab_called.wait(2.0)
        api.ungrab_called.clear()
        api.events.append(3)
        api.events.append(posix_host.KEY_PRESS)
        assert pressed.wait(2.0)
        assert stops == [1]

        api.ungrab_called.clear()
        key.hold(False)
        assert api.ungrab_called.wait(2.0)
        api.events.append(posix_host.KEY_PRESS)
        pressed.clear()
        assert api.pending(42) == 1
        # While released the event is not read and no callback runs.
        assert not pressed.wait(0.05)
        assert api.pending(42) == 1

        key.dispose()
        key.dispose()
        assert api.closed == [42]
        grabs_after_dispose = len(api.grabs)
        key.hold(True)
        assert len(api.grabs) == grabs_after_dispose
    finally:
        key.dispose()


def test_x11_stop_key_callback_failure_keeps_the_thread_alive() -> None:
    api = FakeX11Api()
    key = posix_host.X11StopKey(logging.getLogger("test-posix"), ":99", api=api, look_every=0.01)
    try:
        failures = 0

        def stop() -> None:
            nonlocal failures
            failures += 1
            raise RuntimeError("sample stop failed")

        key.pressed = stop
        key.hold(True)
        assert api.grab_called.wait(2.0)
        api.events.append(posix_host.KEY_PRESS)
        deadline = threading.Event()
        for _ in range(200):
            if failures:
                break
            deadline.wait(0.01)
        assert failures == 1
        api.events.append(posix_host.KEY_PRESS)
        for _ in range(200):
            if failures >= 2:
                break
            deadline.wait(0.01)
        assert failures == 2
    finally:
        key.dispose()


def test_x11_stop_key_probe_failures_and_missing_library_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    no_display = FakeX11Api()
    no_display.open_result = None
    key = posix_host.X11StopKey(api=no_display)
    assert key.works is False
    key.hold(True)
    key.dispose()
    assert no_display.grabs == [] and no_display.ungrabs == []
    assert no_display.closed == []

    no_keycode = FakeX11Api()
    no_keycode.keycode = 0
    key = posix_host.X11StopKey(api=no_keycode)
    assert key.works is False
    assert no_keycode.grabs == []
    assert no_keycode.closed == [42]
    key.dispose()

    refused_grab = FakeX11Api()
    refused_grab.grab_results.append(False)
    key = posix_host.X11StopKey(api=refused_grab)
    assert key.works is False
    assert refused_grab.grabs == [(42, 9, 100)]
    assert refused_grab.ungrabs == []
    assert refused_grab.closed == [42]
    key.dispose()

    raising = FakeX11Api()
    raising.raise_on_open = True
    key = posix_host.X11StopKey(api=raising)
    assert key.works is False
    key.dispose()

    monkeypatch.setattr(posix_host, "_default_x11_api", lambda: None)
    missing = posix_host.X11StopKey()
    assert missing.works is False
    missing.hold(True)
    missing.dispose()


def test_stop_key_refuses_wayland_no_session_and_selects_x11_only() -> None:
    fake = FakeX11Api()
    wayland = posix_host.linux_stop_key(
        env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"},
        api=fake,
    )
    assert isinstance(wayland, NoStopKey)
    assert wayland.works is False
    assert fake.opened == []

    no_session = posix_host.linux_stop_key(env={}, api=fake)
    assert isinstance(no_session, NoStopKey)
    assert fake.opened == []

    no_display = posix_host.linux_stop_key(env={"XDG_SESSION_TYPE": "x11"}, api=fake)
    assert isinstance(no_display, NoStopKey)
    assert fake.opened == []

    x11 = posix_host.linux_stop_key(env={"XDG_SESSION_TYPE": "x11", "DISPLAY": ":7"}, api=fake)
    try:
        assert not isinstance(x11, NoStopKey)
        assert x11.works is True
        assert fake.opened == [":7"]
    finally:
        x11.dispose()

    assert isinstance(posix_host.stop_key(system="windows"), NoStopKey)
    assert isinstance(
        posix_host.stop_key(
            system="linux",
            env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
            api=fake,
        ),
        NoStopKey,
    )


def test_stop_key_types_are_protocol_compatible() -> None:
    key: StopKey = posix_host.X11StopKey(api=FakeX11Api())
    try:
        assert key.pressed is None
        key.pressed = None
        key.hold(False)
    finally:
        key.dispose()


class FakeMacKeys:
    """An event tap that a test presses."""

    def __init__(self, *, works: bool = True) -> None:
        self.works = works
        self.held: list[bool] = []
        self.press: Callable[[], None] = lambda: None
        self.stopped = threading.Event()

    def listen(self, ready: Callable[[bool], None], pressed: Callable[[], None]) -> None:
        self.press = pressed
        ready(self.works)
        if self.works:
            self.stopped.wait(5)

    def hold(self, held: bool) -> None:
        self.held.append(held)

    def stop(self) -> None:
        self.stopped.set()


def test_macos_stop_key_stops_the_bot_without_holding_back_the_key() -> None:
    api = FakeMacKeys()
    key = posix_host.stop_key(system="macos", mac_api=api)
    assert key.works
    released, stopped = threading.Event(), threading.Event()

    def stop() -> None:
        released.wait(5)
        stopped.set()

    key.pressed = stop
    key.hold(True)
    api.press()  # Returns while the stop itself still waits.
    assert not stopped.is_set()
    released.set()
    assert stopped.wait(5)
    key.hold(False)
    assert api.held == [True, False]
    key.dispose()
    assert not key.works


def test_macos_stop_key_is_not_promised_without_permission() -> None:
    api = FakeMacKeys(works=False)
    key = posix_host.macos_stop_key(api=api)
    assert not key.works
    key.hold(True)
    assert not api.held
    key.dispose()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS event taps")
def test_macos_key_calls_exist_and_only_a_plain_esc_counts() -> None:
    api = posix_host._CtypesMacKeyApi()
    values = {posix_host._KEYCODE_FIELD: 53, posix_host._SOURCE_PROCESS_FIELD: 0}
    flags = 0

    class Events:
        @staticmethod
        def CGEventGetIntegerValueField(_event: int, field: int) -> int:
            return values[field]

        @staticmethod
        def CGEventGetFlags(_event: int) -> int:
            return flags

    api._cg = Events
    assert api._is_stop(1)
    flags = 0x100000 | 0x80000  # Option+Command+Esc opens Force Quit.
    assert not api._is_stop(1)
    flags = 0
    values[posix_host._KEYCODE_FIELD] = 36
    assert not api._is_stop(1)
    values[posix_host._KEYCODE_FIELD] = 53
    with subprocess.Popen(["/bin/sleep", "30"]) as child:
        try:
            values[posix_host._SOURCE_PROCESS_FIELD] = child.pid
            assert not api._is_stop(1), "A key from the driver must not stop its own bot"
        finally:
            child.kill()
    values[posix_host._SOURCE_PROCESS_FIELD] = 1
    assert api._is_stop(1)


_X11 = {"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "XFCE", "DISPLAY": ":0"}
_RUNNING = [_bool_body(True), _variant_bool_body(True)]


@pytest.mark.parametrize(
    ("env", "buses", "missing", "sentence"),
    [
        (
            {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"},
            [],
            (),
            sentences.WAYLAND_SENTENCE,
        ),
        ({}, [], (), sentences.NO_SESSION_SENTENCE),
        (
            _X11,
            [FakeBus([_bool_body(False), _string_array_body("org.example.Other")])],
            (),
            sentences.ACCESSIBILITY_MISSING_SENTENCE,
        ),
        (
            _X11,
            [FakeBus([_bool_body(True), _variant_bool_body(False)])],
            (),
            sentences.ACCESSIBILITY_OFF_SENTENCE,
        ),
        (
            _X11,
            [FakeBus(list(_RUNNING))],
            ("libXi.so.6", "libxkbcommon.so.0"),
            sentences.libraries_sentence("libXi.so.6 and libxkbcommon.so.0"),
        ),
        (
            _X11,
            [FakeBus(list(_RUNNING)), FakeBus([_variant_bool_body(True)])],
            (),
            sentences.SCREEN_LOCKED_SENTENCE,
        ),
        (
            _X11,
            [FakeBus(list(_RUNNING)), OSError("no login service")],
            (),
            sentences.LOCK_NOT_KNOWN_SENTENCE,
        ),
        (_X11, [FakeBus(list(_RUNNING)), FakeBus([_variant_bool_body(False)])], (), None),
    ],
)
async def test_linux_says_what_stands_in_the_way_before_anyone_shares(
    env: dict[str, str],
    buses: list[FakeBus | Exception],
    missing: tuple[str, ...],
    sentence: str | None,
) -> None:
    opener = FakeOpener(buses)
    report = await posix_host.linux_screen_setup(
        "/home/sample/driver", True, env=env, open_bus=opener, missing_libraries=lambda: missing
    )
    assert screen_obstacle(report) == sentence
    # It read and changed nothing: the service is only turned on when a person asks for it.
    assert not opener.buses
    assert not any(
        call[3] == "Set" for bus in buses if isinstance(bus, FakeBus) for call in bus.calls
    )


async def test_a_linux_without_a_component_says_so() -> None:
    report = await posix_host.linux_screen_setup("/home/sample/driver", False, env=_X11)
    assert screen_obstacle(report) == sentences.NO_SCREEN_SUPPORT_SENTENCE


def test_a_library_that_is_not_there_is_missing() -> None:
    assert posix_host._missing_libraries(("libdrover-no-such.so.9",)) == ("libdrover-no-such.so.9",)
