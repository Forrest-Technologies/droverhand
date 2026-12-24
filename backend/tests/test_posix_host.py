"""POSIX platform callbacks, D-Bus probes and X11 stop key offline tests.

Every native boundary is scripted: no real display, message bus, /proc entry or macOS
framework is touched. One test puts a scripted bus behind a real socket.
"""

from __future__ import annotations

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
from pathlib import Path
from typing import Any, cast

import pytest

from drover.desktop_screen import posix_host
from drover.desktop_screen.checks import (
    LinuxAccessibility,
    LinuxDesktop,
    ScreenProbes,
    current_version,
)
from drover.desktop_screen.driver_screen import FieldTexts, ScreenSystem
from drover.desktop_screen.driver_source import NoStopKey, StopKey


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


def _items_body(*items: tuple[str, int, tuple[str, ...]]) -> bytes:
    """GTK 4's answer to GetItems, a((so)(so)(so)iiassusau)."""
    writer = posix_host._Writer()
    for path, role, interfaces in items:
        writer.align(8)
        for name, place in ((":1.5", path), (":1.5", "/root"), ("", "/org/a11y/atspi/null")):
            writer.align(8)
            writer.string(name)
            writer.string(place)
        writer.u32(0xFFFFFFFF)
        writer.u32(0)
        writer.align(4)
        writer.data.extend(_string_array_body(*interfaces))
        writer.string("Sample name")
        writer.u32(role)
        writer.string("")
        writer.u32(8)
        writer.u32(1)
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
    gone = posix_host._DBusError("org.freedesktop.DBus.Error.NameHasNoOwner")
    found = [_children_body(":1.5"), struct.pack("<I", 20)]

    def fields(*texts: tuple[str, str], role: int = 61) -> tuple[set[str], bool] | None:
        items = _items_body(
            ("/label", 29, ()), *((f"/{n}", role, _FIELD) for n in range(len(texts)))
        )
        replies = [
            _dbus_string(word) + b"\0" * 11
            for held, drawn in texts
            for word in (held, drawn)[: 1 + bool(held)]
        ]
        read, bus = _field_texts(*found, items, *replies)
        assert not bus.replies
        return None if read is None else (set(read.shown), read.hiding)

    items = _items_body(("/label", 29, ()), ("/name", 61, _FIELD))
    _, bus = _field_texts(*found, items, _dbus_string("Ada"), _dbus_string("Ada"))
    assert [(call[0], call[1], call[3]) for call in bus.calls] == [
        ("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root", "GetChildren"),
        ("org.freedesktop.DBus", "/org/freedesktop/DBus", "GetConnectionUnixProcessID"),
        (":1.5", "/org/a11y/atspi/cache", "GetItems"),
        (":1.5", "/name", "GetText"),
        (":1.5", "/name", "GetStringAtOffset"),
    ]
    assert fields(("Ada", "Ada"), ("", "")) == ({"Ada"}, False)
    # A text of several paragraphs is drawn one by one, and a long one is not read to its end.
    assert fields(("one\ntwo", "one"), ("a" * 4096, "a" * 5000)) == (
        {"one\ntwo", "a" * 4096},
        False,
    )
    # Dots, also where a password starts with one or its last character still shows.
    assert fields(("Ada", "Ada"), ("secret", "\u2022" * 6)) == ({"Ada"}, True)
    assert fields(("\u2022secret", "\u2022" * 7)) == (set(), True)
    assert fields(("secret", "\u2022" * 5 + "t")) == (set(), True)
    # These would look the same in a field that hides them.
    alike = ("s", "\u2022\u2022", "\u2022\u2022x", "x\u25cf\u25cf")
    assert fields(*((text, text) for text in alike)) == (set(), False)
    # The same words in a field that shows them do not make a password known.
    assert fields(("Ada", "Ada"), ("Ada", "\u2022" * 3)) == (set(), True)
    # A field that GTK itself calls a password, also when the person made it visible.
    assert fields(("Ada", "Ada"), role=40) == (set(), True)

    # A program that does not answer, one that is not there, and an answer of another kind.
    assert _field_texts(*found, gone)[0] is None
    assert _field_texts(_children_body(":1.5"), struct.pack("<I", 21))[0] is None
    assert _field_texts(_children_body(":1.5"), gone)[0] is None
    assert _field_texts(*found, items[:-4])[0] is None
    assert _field_texts(*found, struct.pack("<II", 4, 0) + b"\0" * 4)[0] is None
    assert posix_host.linux_field_texts(20, open_bus=FakeOpener([OSError("no bus")])) is None
    # Too many fields, and too much time.
    monkeypatch.setattr(posix_host, "_MAX_FIELDS", 0)
    assert _field_texts(*found, items)[0] is None
    monkeypatch.undo()
    monkeypatch.setattr(posix_host, "_FIELDS_LIMIT_SECONDS", -1.0)
    assert _field_texts(*found, items, _dbus_string("Ada"), _dbus_string("Ada"))[0] is None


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
            now[0] += 3 if words[3] == "GetStringAtOffset" else 0.8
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


@pytest.mark.parametrize(
    ("after", "moved"),
    [
        # GTK 4 leaves the caret in front of the text. All of it, or what a short field takes.
        ([(3, 12), (0, 4)], ("/a", 12)),
        ([(3, 7), (0, 4)], ("/a", 7)),
        # The field moved the caret itself, as one with several lines does.
        ([(12, 12), (0, 4)], None),
        # Nothing was typed, more than was typed, or two fields changed.
        ([(3, 3), (0, 4)], None),
        ([(3, 13), (0, 4)], None),
        ([(3, 12), (0, 5)], None),
        # The other field went away.
        ([(3, 12), None], ("/a", 12)),
    ],
)
async def test_what_a_bot_types_next_in_a_gtk4_field_comes_after_what_it_typed(
    after: list[tuple[int, int] | None], moved: tuple[str, int] | None
) -> None:
    def opened(*replies: bytes | Exception) -> tuple[FakeBus, FakeBus]:
        return FakeBus([_dbus_string("unix:path=/run/sample/at-spi")]), FakeBus(list(replies))

    def carets(places: list[tuple[int, int] | None]) -> list[bytes | Exception]:
        gone = posix_host._DBusError("org.freedesktop.DBus.Error.UnknownObject")
        return [
            reply
            for place in places
            for reply in ([gone] if place is None else [_variant_number(n) for n in place])
        ]

    items = _items_body(("/a", 61, _FIELD), ("/b", 61, _FIELD), ("/label", 29, ()))
    found = [_children_body(":1.5"), struct.pack("<I", 20), items]
    first, second = (
        opened(*found, *carets([(3, 3), (0, 4)])),
        opened(*carets(after), _bool_body(True)),
    )
    opener = FakeOpener([*first, *second])
    async with posix_host.linux_typing(20, 9, open_bus=opener):
        assert not first[1].replies and len(opener.calls) == 2
    calls = [call for call in second[1].calls if call[3] == "SetCaretOffset"]
    expected = [] if moved is None else [(moved[0], struct.pack("<I", moved[1]))]
    assert [(call[1], call[5]) for call in calls] == expected


async def test_a_program_that_does_not_answer_is_typed_into_all_the_same() -> None:
    opener = FakeOpener([OSError("no bus")])
    async with posix_host.linux_typing(20, 9, open_bus=opener):
        typed = True
    assert typed and len(opener.calls) == 1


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
