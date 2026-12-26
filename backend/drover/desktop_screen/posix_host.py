"""macOS and Linux platform callbacks for the desktop screen driver host.

POSIX pieces of the ``dotnet-final`` reference: ``ScreenPlatform.cs`` and
``LocalProcess.ProgramOf`` (app identity, lock and elevation), ``LinuxSessionBus.cs``
(AT-SPI and logind probes over the session and system message buses), ``X11StopKey.cs``
(Esc as a passive X11 grab on a thread of its own) and the macOS permission probes
(Accessibility, Screen Recording and the active console session). ``MacStopKey`` is Esc on macOS. Native calls sit behind
small protocols so tests script them. Every unreadable or failed answer fails closed: no
app identity, locked, elevated, missing permission or no stop key.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import socket
import struct
import sys
import threading
import time
import unicodedata
import urllib.parse
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from drover.desktop_overlay.place import Box
from drover.desktop_screen.checks import (
    LinuxAccessibility,
    LinuxDesktop,
    ScreenCheck,
    ScreenCheckKind,
    ScreenFacts,
    ScreenFinding,
    ScreenProbes,
    ScreenReadiness,
    ScreenReport,
    current_system,
    lock_check,
    platform_report,
    read_screen_facts,
)
from drover.desktop_screen.driver_screen import (
    MASKS,
    FieldTexts,
    FieldWrite,
    Gtk4Field,
    ScreenSystem,
    Written,
)
from drover.desktop_screen.driver_source import NoStopKey, StopKey
from drover.desktop_screen.mac_window import FilledLine

_LOGGER = logging.getLogger(__name__)

_MAX_PID: Final = 2_147_483_647
_MAX_UID: Final = 4_294_967_295
_BUS_LIMIT_SECONDS: Final = 2.0
_ACCESSIBILITY_BUS: Final = "org.a11y.Bus"
_A11Y_PATH: Final = "/org/a11y/bus"
_A11Y_STATUS: Final = "org.a11y.Status"
_LOGIN1: Final = "org.freedesktop.login1"
_LOGIN1_SESSION: Final = "/org/freedesktop/login1/session/auto"
_DBUS: Final = "org.freedesktop.DBus"
_DBUS_PATH: Final = "/org/freedesktop/DBus"
_PROPERTIES: Final = "org.freedesktop.DBus.Properties"
_ATSPI_REGISTRY: Final = "org.a11y.atspi.Registry"
_ATSPI_ROOT: Final = "/org/a11y/atspi/accessible/root"
_ATSPI_ACCESSIBLE: Final = "org.a11y.atspi.Accessible"
_ATSPI_CACHE: Final = "org.a11y.atspi.Cache"
_ATSPI_CACHE_PATH: Final = "/org/a11y/atspi/cache"
_ATSPI_TEXT: Final = "org.a11y.atspi.Text"
_ATSPI_EDITABLE: Final = "org.a11y.atspi.EditableText"
_ATSPI_PASSWORD_ROLE: Final = 40
_ATSPI_EDITABLE_STATE: Final = 7
_ATSPI_FOCUSED_STATE: Final = 12
_ATSPI_MULTI_LINE_STATE: Final = 17
_ATSPI_PARAGRAPH: Final = 4
# As many characters as the driver reads of a field.
_FIELD_CHARACTERS: Final = 4096
# How many characters of a text that can be dots are asked for one by one. A longer one counts
# as hidden.
_CHECKED_CHARACTERS: Final = 128
# How often a text is read that changes between two answers.
_TRIES: Final = 3
_PARAGRAPH_END: Final = re.compile("\r\n|[\n\r\u2029]")
_MAX_FIELDS: Final = 500
_FIELDS_LIMIT_SECONDS: Final = 5.0
_MAX_REPLY_BYTES: Final = 16 * 1024 * 1024

ESCAPE_KEYSYM: Final = 0xFF1B
KEY_PRESS: Final = 2
X11_LOOK_EVERY_SECONDS: Final = 0.03
_X11_GRAB_MODE_ASYNC: Final = 1
_X11_MODIFIERS: Final = (0, 1 << 1, 1 << 4, (1 << 1) | (1 << 4))
_X11_EVENT_LONGS: Final = 24


# ---------------------------------------------------------------------------
# Shared validation
# ---------------------------------------------------------------------------


def _valid_pid(pid: int) -> bool:
    return isinstance(pid, int) and not isinstance(pid, bool) and 0 < pid <= _MAX_PID


def _valid_uid(uid: int | None) -> bool:
    return isinstance(uid, int) and not isinstance(uid, bool) and 0 <= uid <= _MAX_UID


def _has_control(text: str) -> bool:
    return any(unicodedata.category(character) == "Cc" for character in text)


def _program_name(path: str) -> str | None:
    name = path.rstrip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1].removesuffix(" (deleted)")
    if not name or not name.strip() or _has_control(name):
        return None
    return name


def _valid_bundle_id(value: str | None) -> str | None:
    if not isinstance(value, str) or not value or not value.strip():
        return None
    if len(value) > 255 or _has_control(value):
        return None
    return value


def _os_uid(name: str) -> int | None:
    probe: object = getattr(os, name, None)
    if not callable(probe):
        return None
    try:
        value: object = probe()
    except OSError:
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _close_quietly(bus: LinuxBus, logger: logging.Logger) -> None:
    try:
        bus.close()
    except Exception as error:  # noqa: BLE001 - closing a failed bus must not hide the result
        logger.debug("The message bus connection could not be closed (%s).", type(error).__name__)


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------


class MacApi(Protocol):
    """The macOS calls the screen callbacks and permission probes make."""

    def bundle_id(self, pid: int) -> str | None: ...

    def is_locked(self) -> bool | None: ...

    def session_active(self) -> bool | None: ...

    def process_uid(self, pid: int) -> int | None: ...

    def current_uid(self) -> int | None: ...

    def accessibility_trusted(self) -> bool | None: ...

    def request_accessibility(self) -> bool | None: ...

    def screen_recording_allowed(self) -> bool | None: ...

    def request_screen_recording(self) -> bool | None: ...

    def focused_kind(self, pid: int, window_id: int) -> tuple[str, str] | None: ...

    def words_at(self, pid: int, x: float, y: float) -> frozenset[str]: ...

    def is_at(self, pid: int, window_id: int, role: str, part: Box) -> bool: ...

    def go_to_end(
        self, pid: int, window_id: int, line: FilledLine, stopped: Callable[[], bool]
    ) -> bool | None: ...


class _ProcBsdInfo(ctypes.Structure):
    _fields_ = [
        ("pbi_flags", ctypes.c_uint32),
        ("pbi_status", ctypes.c_uint32),
        ("pbi_xstatus", ctypes.c_uint32),
        ("pbi_pid", ctypes.c_uint32),
        ("pbi_ppid", ctypes.c_uint32),
        ("pbi_uid", ctypes.c_uint32),
        ("pbi_gid", ctypes.c_uint32),
        ("pbi_ruid", ctypes.c_uint32),
        ("pbi_rgid", ctypes.c_uint32),
        ("pbi_svuid", ctypes.c_uint32),
        ("pbi_svgid", ctypes.c_uint32),
        ("rfu_1", ctypes.c_uint32),
        ("pbi_comm", ctypes.c_char * 16),
        ("pbi_name", ctypes.c_char * 32),
        ("pbi_nfiles", ctypes.c_uint32),
        ("pbi_pgid", ctypes.c_uint32),
        ("pbi_pjobc", ctypes.c_uint32),
        ("e_tdev", ctypes.c_uint32),
        ("e_tpgid", ctypes.c_uint32),
        ("pbi_nice", ctypes.c_int32),
        ("pbi_start_tvsec", ctypes.c_uint64),
        ("pbi_start_tvusec", ctypes.c_uint64),
    ]


_OBJC_PATHS: Final = ("/usr/lib/libobjc.A.dylib", "libobjc.dylib")
_APPKIT_PATHS: Final = ("/System/Library/Frameworks/AppKit.framework/AppKit", "AppKit")
_COREFOUNDATION_PATHS: Final = (
    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
    "CoreFoundation",
)
_COREGRAPHICS_PATHS: Final = (
    "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics",
    "CoreGraphics",
)
_HISERVICES_PATHS: Final = (
    (
        "/System/Library/Frameworks/ApplicationServices.framework/Frameworks/"
        "HIServices.framework/HIServices"
    ),
    "HIServices",
)
_LIBPROC_PATHS: Final = ("/usr/lib/libproc.dylib", "libproc.dylib")
_CFSTRING_UTF8: Final = 0x08000100
_PROC_PIDTBSDINFO: Final = 3
_UID_OFFSET: Final = 24
# How long a program may take to say what it shows. One that hangs must not hold up a bot's job.
_AX_WAIT_SECONDS: Final = 2.0
_AX_WORDS: Final = ("AXValue", "AXTitle", "AXDescription")
_AX_SECURE: Final = "AXSecureTextField"
_AX_LINES: Final = frozenset({"AXComboBox", "AXTextField"})
_AX_POINT: Final = 1
_AX_SIZE: Final = 2
_AX_RANGE: Final = 4
# How far up from what is at a place its element is looked for.
_AX_LEVELS: Final = 24

_LIBRARY_CACHE: dict[tuple[str, ...], Any] = {}
_LIBRARY_LOCK = threading.Lock()


def _load_first_library(paths: tuple[str, ...]) -> Any:
    with _LIBRARY_LOCK:
        cached = _LIBRARY_CACHE.get(paths)
        if cached is not None:
            return cached
    last: OSError | None = None
    for path in paths:
        try:
            library: Any = ctypes.CDLL(path)
        except OSError as error:
            last = error
            continue
        with _LIBRARY_LOCK:
            _LIBRARY_CACHE[paths] = library
        return library
    raise OSError("None of the libraries could be loaded.") from last


def _symbol_pointer(library: Any, name: str) -> int | None:
    try:
        value = ctypes.c_void_p.in_dll(library, name).value
    except (AttributeError, ValueError):
        return None
    return int(value) if value else None


def _symbol_address(library: Any, name: str) -> int | None:
    try:
        probe = ctypes.c_byte.in_dll(library, name)
    except (AttributeError, ValueError):
        return None
    try:
        return int(ctypes.addressof(probe))
    except TypeError:
        return None


class _CtypesMacApi:
    """The macOS framework calls through ctypes; failures propagate to the fail-closed wrappers."""

    def __init__(self) -> None:
        objc: Any = _load_first_library(_OBJC_PATHS)
        self._appkit: Any = _load_first_library(_APPKIT_PATHS)
        cf: Any = _load_first_library(_COREFOUNDATION_PATHS)
        cg: Any = _load_first_library(_COREGRAPHICS_PATHS)
        hiservices: Any = _load_first_library(_HISERVICES_PATHS)
        libproc: Any = _load_first_library(_LIBPROC_PATHS)
        self._cf = cf
        self._cg = cg
        self._hiservices = hiservices

        self._objc_get_class = objc.objc_getClass
        self._objc_get_class.argtypes = [ctypes.c_char_p]
        self._objc_get_class.restype = ctypes.c_void_p
        self._sel_register = objc.sel_registerName
        self._sel_register.argtypes = [ctypes.c_char_p]
        self._sel_register.restype = ctypes.c_void_p

        address = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        if not address:
            raise OSError("Objective-C message dispatch is unavailable.")
        self._msg_send_pid = ctypes.CFUNCTYPE(
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int
        )(address)
        self._msg_send = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
            address
        )
        self._sel_running_app = self._sel_register(b"runningApplicationWithProcessIdentifier:")
        self._sel_bundle_id = self._sel_register(b"bundleIdentifier")
        self._sel_utf8 = self._sel_register(b"UTF8String")
        self._pool_push = getattr(objc, "objc_autoreleasePoolPush", None)
        self._pool_pop = getattr(objc, "objc_autoreleasePoolPop", None)
        if callable(self._pool_push) and callable(self._pool_pop):
            self._pool_push.argtypes = []
            self._pool_push.restype = ctypes.c_void_p
            self._pool_pop.argtypes = [ctypes.c_void_p]
            self._pool_pop.restype = None
        else:
            self._pool_push = None
            self._pool_pop = None

        self._cf_string_create = cf.CFStringCreateWithCString
        self._cf_string_create.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self._cf_string_create.restype = ctypes.c_void_p
        self._cf_release = cf.CFRelease
        self._cf_release.argtypes = [ctypes.c_void_p]
        self._cf_release.restype = None
        self._cf_dict_get = cf.CFDictionaryGetValue
        self._cf_dict_get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._cf_dict_get.restype = ctypes.c_void_p
        self._cf_get_type_id = cf.CFGetTypeID
        self._cf_get_type_id.argtypes = [ctypes.c_void_p]
        self._cf_get_type_id.restype = ctypes.c_ulong
        self._cf_boolean_type_id = int(cf.CFBooleanGetTypeID())
        self._cf_boolean_value = cf.CFBooleanGetValue
        self._cf_boolean_value.argtypes = [ctypes.c_void_p]
        self._cf_boolean_value.restype = ctypes.c_ubyte
        self._cf_dict_create = cf.CFDictionaryCreate
        self._cf_dict_create.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        self._cf_dict_create.restype = ctypes.c_void_p

        self._cg_session_copy = cg.CGSessionCopyCurrentDictionary
        self._cg_session_copy.argtypes = []
        self._cg_session_copy.restype = ctypes.c_void_p
        self._cg_preflight = cg.CGPreflightScreenCaptureAccess
        self._cg_preflight.argtypes = []
        self._cg_preflight.restype = ctypes.c_bool
        self._cg_request = cg.CGRequestScreenCaptureAccess
        self._cg_request.argtypes = []
        self._cg_request.restype = ctypes.c_bool

        self._ax_trusted = hiservices.AXIsProcessTrusted
        self._ax_trusted.argtypes = []
        self._ax_trusted.restype = ctypes.c_ubyte
        self._ax_trusted_with_options = hiservices.AXIsProcessTrustedWithOptions
        self._ax_trusted_with_options.argtypes = [ctypes.c_void_p]
        self._ax_trusted_with_options.restype = ctypes.c_ubyte
        self._ax_application = hiservices.AXUIElementCreateApplication
        self._ax_application.argtypes = [ctypes.c_int]
        self._ax_application.restype = ctypes.c_void_p
        self._ax_set_timeout = hiservices.AXUIElementSetMessagingTimeout
        self._ax_set_timeout.argtypes = [ctypes.c_void_p, ctypes.c_float]
        self._ax_set_timeout.restype = ctypes.c_int
        self._ax_copy = hiservices.AXUIElementCopyAttributeValue
        self._ax_copy.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self._ax_copy.restype = ctypes.c_int
        self._ax_at = hiservices.AXUIElementCopyElementAtPosition
        self._ax_at.argtypes = [
            ctypes.c_void_p,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self._ax_at.restype = ctypes.c_int
        self._ax_set = hiservices.AXUIElementSetAttributeValue
        self._ax_set.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        self._ax_set.restype = ctypes.c_int
        self._ax_value = hiservices.AXValueCreate
        self._ax_value.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        self._ax_value.restype = ctypes.c_void_p
        self._ax_value_read = hiservices.AXValueGetValue
        self._ax_value_read.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
        self._ax_value_read.restype = ctypes.c_ubyte
        hiservices.AXValueGetTypeID.argtypes = []
        hiservices.AXValueGetTypeID.restype = ctypes.c_ulong
        self._ax_value_type_id = int(hiservices.AXValueGetTypeID())
        # Apple does not document this one. Without it nobody knows which window has the keyboard.
        self._ax_window = getattr(hiservices, "_AXUIElementGetWindow", None)
        if self._ax_window is not None:
            self._ax_window.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            self._ax_window.restype = ctypes.c_int
        self._cf_string_type_id = int(cf.CFStringGetTypeID())
        self._cf_string_length = cf.CFStringGetLength
        self._cf_string_length.argtypes = [ctypes.c_void_p]
        self._cf_string_length.restype = ctypes.c_long
        self._cf_string_read = cf.CFStringGetCString
        self._cf_string_read.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        self._cf_string_read.restype = ctypes.c_ubyte

        self._proc_pidinfo = libproc.proc_pidinfo
        self._proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        self._proc_pidinfo.restype = ctypes.c_int

    def _cf_string(self, text: str) -> int:
        pointer = self._cf_string_create(None, text.encode("utf-8"), _CFSTRING_UTF8)
        if not pointer:
            raise OSError("A CoreFoundation string could not be made.")
        return int(pointer)

    def _dictionary_bool(
        self, dictionary: int, symbol: str, literals: tuple[str, ...]
    ) -> tuple[bool, bool | None]:
        key = _symbol_pointer(self._cg, symbol) or _symbol_pointer(self._cf, symbol)
        if key is None:
            for literal in literals:
                literal_key = self._cf_string(literal)
                try:
                    value = self._cf_dict_get(
                        ctypes.c_void_p(dictionary), ctypes.c_void_p(literal_key)
                    )
                    if value:
                        return self._read_cf_bool(int(value))
                finally:
                    self._cf_release(ctypes.c_void_p(literal_key))
            return False, None
        value = self._cf_dict_get(ctypes.c_void_p(dictionary), ctypes.c_void_p(key))
        if not value:
            return False, None
        return self._read_cf_bool(int(value))

    def _read_cf_bool(self, value: int) -> tuple[bool, bool | None]:
        if int(self._cf_get_type_id(ctypes.c_void_p(value))) != self._cf_boolean_type_id:
            return True, None
        return True, bool(self._cf_boolean_value(ctypes.c_void_p(value)))

    def _session_dictionary(self) -> int | None:
        pointer = self._cg_session_copy()
        return int(pointer) if pointer else None

    def bundle_id(self, pid: int) -> str | None:
        running_class = self._objc_get_class(b"NSRunningApplication")
        if not running_class:
            return None
        token = self._pool_push() if self._pool_push is not None else None
        try:
            application = self._msg_send_pid(
                ctypes.c_void_p(running_class), self._sel_running_app, pid
            )
            if not application:
                return None
            bundle = self._msg_send(application, self._sel_bundle_id)
            if not bundle:
                return None
            text_pointer = self._msg_send(bundle, self._sel_utf8)
            if not text_pointer:
                return None
            raw = ctypes.string_at(text_pointer)
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return None
        finally:
            if token is not None and self._pool_pop is not None:
                self._pool_pop(ctypes.c_void_p(token))

    def is_locked(self) -> bool | None:
        dictionary = self._session_dictionary()
        if dictionary is None:
            return None
        try:
            locked_known, locked = self._dictionary_bool(
                dictionary,
                "kCGSSessionScreenIsLocked",
                ("CGSSessionScreenIsLocked", "kCGSSessionScreenIsLocked"),
            )
            console_known, console = self._dictionary_bool(
                dictionary,
                "kCGSSessionOnConsoleKey",
                ("CGSSessionOnConsoleKey", "kCGSSessionOnConsoleKey"),
            )
            if (locked_known and locked is None) or (console_known and console is None):
                return None
            if locked is True or console is False:
                return True
            if locked is False or console is True:
                return False
            return None
        finally:
            self._cf_release(ctypes.c_void_p(dictionary))

    def session_active(self) -> bool | None:
        dictionary = self._session_dictionary()
        if dictionary is None:
            return None
        try:
            known, console = self._dictionary_bool(
                dictionary,
                "kCGSSessionOnConsoleKey",
                ("CGSSessionOnConsoleKey", "kCGSSessionOnConsoleKey"),
            )
            if not known or console is None:
                return None
            return console
        finally:
            self._cf_release(ctypes.c_void_p(dictionary))

    def process_uid(self, pid: int) -> int | None:
        info = _ProcBsdInfo()
        filled = self._proc_pidinfo(
            pid,
            _PROC_PIDTBSDINFO,
            0,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if filled < _UID_OFFSET:
            return None
        return int(info.pbi_uid)

    def current_uid(self) -> int | None:
        return _os_uid("geteuid")

    def accessibility_trusted(self) -> bool | None:
        return bool(self._ax_trusted())

    def request_accessibility(self) -> bool | None:
        key = _symbol_pointer(self._hiservices, "kAXTrustedCheckOptionPrompt")
        owned_key = False
        if key is None:
            key = self._cf_string("AXTrustedCheckOptionPrompt")
            owned_key = True
        try:
            true_value = _symbol_pointer(self._cf, "kCFBooleanTrue")
            if true_value is None:
                return None
            keys = (ctypes.c_void_p * 1)(ctypes.c_void_p(key))
            values = (ctypes.c_void_p * 1)(ctypes.c_void_p(true_value))
            key_callbacks = _symbol_address(self._cf, "kCFTypeDictionaryKeyCallBacks")
            value_callbacks = _symbol_address(self._cf, "kCFTypeDictionaryValueCallBacks")
            if key_callbacks is None or value_callbacks is None:
                return None
            options = self._cf_dict_create(
                None,
                keys,
                values,
                1,
                ctypes.c_void_p(key_callbacks),
                ctypes.c_void_p(value_callbacks),
            )
            if not options:
                return None
            try:
                return bool(self._ax_trusted_with_options(ctypes.c_void_p(int(options))))
            finally:
                self._cf_release(ctypes.c_void_p(int(options)))
        finally:
            if owned_key and key is not None:
                self._cf_release(ctypes.c_void_p(key))

    def screen_recording_allowed(self) -> bool | None:
        return bool(self._cg_preflight())

    def request_screen_recording(self) -> bool | None:
        return bool(self._cg_request())

    @contextmanager
    def _program(self, pid: int) -> Iterator[int]:
        program = self._ax_application(pid)
        if not program:
            raise OSError("The program has no accessibility element.")
        try:
            self._ax_set_timeout(program, _AX_WAIT_SECONDS)
            yield int(program)
        finally:
            self._cf_release(program)

    @contextmanager
    def _attribute(self, element: int, name: str) -> Iterator[int | None]:
        key = self._cf_string(name)
        value = ctypes.c_void_p()
        try:
            failed = self._ax_copy(element, key, ctypes.byref(value))
            yield None if failed else value.value
        finally:
            if value.value:
                self._cf_release(value)
            self._cf_release(key)

    def _words(self, element: int, name: str) -> str:
        with self._attribute(element, name) as value:
            if value is None or int(self._cf_get_type_id(value)) != self._cf_string_type_id:
                return ""
            # A UTF-16 unit takes at most three bytes in UTF-8.
            room = 3 * int(self._cf_string_length(value)) + 1
            text = ctypes.create_string_buffer(room)
            if not self._cf_string_read(value, text, room, _CFSTRING_UTF8):
                return ""
            return text.value.decode("utf-8", errors="replace")

    def focused_kind(self, pid: int, window_id: int) -> tuple[str, str] | None:
        if self._ax_window is None:
            return None
        with (
            self._program(pid) as program,
            self._attribute(program, "AXFocusedUIElement") as focused,
        ):
            if focused is None:
                return None
            kind = self._words(focused, "AXRole"), self._words(focused, "AXSubrole")
            # Typed text can follow the keyboard into another window of the program.
            if kind[1] == _AX_SECURE or self._window_of(focused) == window_id:
                return kind
            return None

    @contextmanager
    def _at(self, pid: int, x: float, y: float) -> Iterator[int | None]:
        element = ctypes.c_void_p()
        with self._program(pid) as program:
            try:
                failed = self._ax_at(program, x, y, ctypes.byref(element))
                yield None if failed else element.value
            finally:
                if element.value:
                    self._cf_release(element)

    def _change(self, element: int, name: str, value: int) -> bool:
        key = self._cf_string(name)
        try:
            return not self._ax_set(element, key, value)
        finally:
            self._cf_release(key)

    def _window_of(self, element: int) -> int | None:
        found = ctypes.c_uint32()
        if self._ax_window is None or self._ax_window(element, ctypes.byref(found)):
            return None
        return found.value

    def _pair(self, element: int, name: str, kind: int) -> tuple[float, float] | None:
        pair = (ctypes.c_double * 2)()
        with self._attribute(element, name) as value:
            # An app can answer with anything, and only this type can be read as a pair.
            if value is None or int(self._cf_get_type_id(value)) != self._ax_value_type_id:
                return None
            if not self._ax_value_read(value, kind, pair):
                return None
        return pair[0], pair[1]

    def _is_part(self, element: int, role: str, part: Box, levels: int, until: float) -> bool:
        """Whether this is the element that fills that part of the screen, or something in it."""
        if self._words(element, "AXRole") == role:
            corner = self._pair(element, "AXPosition", _AX_POINT)
            size = self._pair(element, "AXSize", _AX_SIZE)
            if corner is not None and size is not None:
                sides = zip(
                    (*corner, *size), (part.x, part.y, part.width, part.height), strict=True
                )
                if all(abs(found - wanted) <= 1 for found, wanted in sides):
                    return True
        if not levels or time.monotonic() > until:
            return False
        with self._attribute(element, "AXParent") as parent:
            return parent is not None and self._is_part(parent, role, part, levels - 1, until)

    def is_at(self, pid: int, window_id: int, role: str, part: Box) -> bool:
        # Each question has its own limit, and a program that answers slowly gets many of them.
        until = time.monotonic() + _AX_WAIT_SECONDS
        with self._at(pid, *part.middle) as element:
            return (
                element is not None
                and self._window_of(element) == window_id
                and self._is_part(element, role, part, _AX_LEVELS, until)
            )

    def words_at(self, pid: int, x: float, y: float) -> frozenset[str]:
        with self._at(pid, x, y) as element:
            if element is None:
                return frozenset()
            return frozenset(filter(None, (self._words(element, name) for name in _AX_WORDS)))

    def go_to_end(
        self, pid: int, window_id: int, line: FilledLine, stopped: Callable[[], bool]
    ) -> bool | None:
        true = _symbol_pointer(self._cf, "kCFBooleanTrue")
        false = _symbol_pointer(self._cf, "kCFBooleanFalse")
        with self._at(pid, line.x, line.y) as found:
            if (
                found is None
                or true is None
                or self._window_of(found) != window_id
                or self._words(found, "AXRole") not in _AX_LINES
                or self._words(found, "AXSubrole") == _AX_SECURE
                or self._words(found, "AXValue") != line.holds
            ):
                return None
            with self._attribute(found, "AXFocused") as focused:
                has = None if focused is None else self._read_cf_bool(focused)[1]
            if has is not False:
                return True if has else None
            # macOS counts in UTF-16 units.
            length = len(line.holds.encode("utf-16-le")) // 2
            behind = self._ax_value(_AX_RANGE, (ctypes.c_long * 2)(length, 0))
            if not behind:
                return False
            try:
                if stopped() or not self._change(found, "AXFocused", true):
                    return False
                if any(self._change(found, "AXSelectedTextRange", behind) for _ in range(2)):
                    return True
                # All of the text is selected now, and the next text must not replace it.
                if false is not None:
                    self._change(found, "AXFocused", false)
                return False
            finally:
                self._cf_release(behind)


def _default_mac_api() -> MacApi | None:
    if sys.platform != "darwin":
        return None
    try:
        return _CtypesMacApi()
    except Exception as error:  # noqa: BLE001 - fail closed when any macOS library is unavailable
        _LOGGER.debug("macOS screen probes are unavailable (%s).", type(error).__name__)
        return None


def _mac_backend(api: MacApi | None) -> MacApi | None:
    return api if api is not None else _default_mac_api()


def macos_app_of(pid: int, *, api: MacApi | None = None) -> str | None:
    """The bundle identifier of a process, or None when macOS will not say."""
    if not _valid_pid(pid):
        return None
    backend = _mac_backend(api)
    if backend is None:
        return None
    try:
        return _valid_bundle_id(backend.bundle_id(pid))
    except Exception:  # noqa: BLE001 - fail closed: an unreadable identity leaves the app unknown
        return None


def macos_is_locked(*, api: MacApi | None = None) -> bool:
    """True when the console session is locked or its state cannot be read."""
    backend = _mac_backend(api)
    if backend is None:
        return True
    try:
        value = backend.is_locked()
    except Exception:  # noqa: BLE001 - fail closed: an unreadable session counts as locked
        return True
    return value if isinstance(value, bool) else True


def macos_session_active(*, api: MacApi | None = None) -> bool:
    """True only when macOS says this process is in the active console GUI session."""
    backend = _mac_backend(api)
    if backend is None:
        return False
    try:
        value = backend.session_active()
    except Exception:  # noqa: BLE001 - fail closed: an unreadable session is not active
        return False
    return value is True


def macos_is_elevated(pid: int, *, api: MacApi | None = None) -> bool:
    """True when the process has another effective user than this app, or is unknown."""
    if not _valid_pid(pid):
        return True
    backend = _mac_backend(api)
    if backend is None:
        return True
    try:
        own = backend.current_uid()
        target = backend.process_uid(pid)
    except Exception:  # noqa: BLE001 - fail closed: an unreadable process counts as elevated
        return True
    if not _valid_uid(own) or not _valid_uid(target):
        return True
    return target != own


def macos_focused_kind(
    pid: int, window_id: int, *, api: MacApi | None = None
) -> tuple[str, str] | None:
    """The role and subrole of what has the keyboard in this window, or None when unknown."""
    backend = _mac_backend(api)
    if backend is None or not _valid_pid(pid):
        return None
    try:
        kind = backend.focused_kind(pid, window_id)
    except Exception:  # noqa: BLE001 - fail closed: what cannot be read is not known
        return None
    return kind if kind is not None and kind[0] else None


def macos_words_at(pid: int, x: float, y: float, *, api: MacApi | None = None) -> frozenset[str]:
    """What this program shows at a place on the screen. Nothing when it does not say."""
    backend = _mac_backend(api)
    if backend is None or not _valid_pid(pid):
        return frozenset()
    try:
        return backend.words_at(pid, x, y)
    except Exception:  # noqa: BLE001 - fail closed: a place that cannot be read shows nothing
        return frozenset()


def macos_is_at(
    pid: int, window_id: int, role: str, part: Box, *, api: MacApi | None = None
) -> bool:
    """Whether this program has an element of this role in this part of the screen, uncovered."""
    backend = _mac_backend(api)
    if backend is None or not _valid_pid(pid):
        return False
    try:
        return backend.is_at(pid, window_id, role, part)
    except Exception:  # noqa: BLE001 - fail closed: what cannot be read is not there
        return False


def macos_go_to_end(
    pid: int,
    window_id: int,
    line: FilledLine,
    stopped: Callable[[], bool],
    *,
    api: MacApi | None = None,
) -> bool | None:
    """Gives the keyboard to this line, behind what it holds. None when it is not to be seen,
    and False when text would replace what it holds."""
    backend = _mac_backend(api)
    if backend is None or not _valid_pid(pid):
        return None
    try:
        return backend.go_to_end(pid, window_id, line, stopped)
    except Exception:  # noqa: BLE001 - fail closed: nothing is typed over what a person wrote
        return False


def macos_accessibility_allowed(*, api: MacApi | None = None) -> bool:
    """True only when macOS says this app is trusted for Accessibility."""
    backend = _mac_backend(api)
    if backend is None:
        return False
    try:
        value = backend.accessibility_trusted()
    except Exception:  # noqa: BLE001 - fail closed: an unreadable permission is missing
        return False
    return value is True


def macos_screen_recording_allowed(*, api: MacApi | None = None) -> bool:
    """True only when macOS says this app may record the screen."""
    backend = _mac_backend(api)
    if backend is None:
        return False
    try:
        value = backend.screen_recording_allowed()
    except Exception:  # noqa: BLE001 - fail closed: an unreadable permission is missing
        return False
    return value is True


def macos_request_accessibility(
    *, api: MacApi | None = None, logger: logging.Logger | None = None
) -> None:
    """Ask macOS to show its Accessibility prompt; a failure ends quietly."""
    backend = _mac_backend(api)
    if backend is None:
        return
    log = logger or _LOGGER
    try:
        backend.request_accessibility()
    except Exception as error:  # noqa: BLE001 - request boundary logs only the failure kind
        log.warning(
            "macOS could not be asked for Accessibility permission (%s).", type(error).__name__
        )


def macos_request_screen_recording(
    *, api: MacApi | None = None, logger: logging.Logger | None = None
) -> None:
    """Ask macOS to show its Screen Recording prompt; a failure ends quietly."""
    backend = _mac_backend(api)
    if backend is None:
        return
    log = logger or _LOGGER
    try:
        backend.request_screen_recording()
    except Exception as error:  # noqa: BLE001 - request boundary logs only the failure kind
        log.warning(
            "macOS could not be asked for Screen Recording permission (%s).", type(error).__name__
        )


@dataclass(frozen=True, slots=True)
class MacScreenProbes:
    """Permission and session questions only macOS can answer, each failing closed."""

    accessibility: Callable[[], Awaitable[bool]]
    screen_recording: Callable[[], Awaitable[bool]]
    session_active: Callable[[], Awaitable[bool]]
    request_accessibility: Callable[[], Awaitable[None]]
    request_screen_recording: Callable[[], Awaitable[None]]


def macos_probes(
    *, api: MacApi | None = None, logger: logging.Logger | None = None
) -> MacScreenProbes:
    """The macOS permission and session probes for this computer."""
    backend = _mac_backend(api)
    if backend is None:

        async def absent() -> bool:
            return False

        async def nothing() -> None:
            return None

        return MacScreenProbes(absent, absent, absent, nothing, nothing)

    async def accessibility() -> bool:
        return macos_accessibility_allowed(api=backend)

    async def screen_recording() -> bool:
        return macos_screen_recording_allowed(api=backend)

    async def session_active() -> bool:
        return macos_session_active(api=backend)

    async def request_accessibility() -> None:
        macos_request_accessibility(api=backend, logger=logger)

    async def request_screen_recording() -> None:
        macos_request_screen_recording(api=backend, logger=logger)

    return MacScreenProbes(
        accessibility,
        screen_recording,
        session_active,
        request_accessibility,
        request_screen_recording,
    )


def macos_screen_system(*, api: MacApi | None = None) -> ScreenSystem:
    """The macOS callbacks for ``ScreenSystem``, failing closed when macOS is unreadable."""
    backend = _mac_backend(api)
    if backend is None:
        return ScreenSystem(
            app_of=lambda _pid: None,
            locked=lambda: True,
            elevated=lambda _pid: True,
        )
    return ScreenSystem(
        app_of=lambda pid: macos_app_of(pid, api=backend),
        locked=lambda: macos_is_locked(api=backend),
        elevated=lambda pid: macos_is_elevated(pid, api=backend),
        focused_kind=lambda pid, window: macos_focused_kind(pid, window, api=backend),
        words_at=lambda pid, x, y: macos_words_at(pid, x, y, api=backend),
        is_at=lambda pid, window, role, part: macos_is_at(pid, window, role, part, api=backend),
        go_to_end=lambda pid, window, line, stopped: macos_go_to_end(
            pid, window, line, stopped, api=backend
        ),
    )


# ---------------------------------------------------------------------------
# Linux process identity and elevation
# ---------------------------------------------------------------------------


class LinuxApi(Protocol):
    """The Linux process reads the screen callbacks make."""

    def exe_path(self, pid: int) -> str | None: ...

    def effective_uid(self, pid: int) -> int | None: ...

    def current_uid(self) -> int | None: ...


class _SystemLinuxApi:
    def exe_path(self, pid: int) -> str | None:
        try:
            return os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return None

    def effective_uid(self, pid: int) -> int | None:
        try:
            text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        for line in text.splitlines():
            if not line.startswith("Uid:"):
                continue
            fields = line.split()
            if len(fields) < 3:
                return None
            effective = fields[2]
            if not effective.isascii() or not effective.isdigit():
                return None
            return int(effective)
        return None

    def current_uid(self) -> int | None:
        return _os_uid("geteuid")


def _default_linux_api() -> LinuxApi | None:
    if sys.platform.startswith("linux"):
        return _SystemLinuxApi()
    return None


def _linux_backend(api: LinuxApi | None) -> LinuxApi | None:
    return api if api is not None else _default_linux_api()


def linux_app_of(pid: int, *, api: LinuxApi | None = None) -> str | None:
    """The program file name of a process, or None when /proc will not say."""
    if not _valid_pid(pid):
        return None
    backend = _linux_backend(api)
    if backend is None:
        return None
    try:
        path = backend.exe_path(pid)
    except Exception:  # noqa: BLE001 - fail closed: an unreadable process leaves the app unknown
        return None
    if not isinstance(path, str) or not path:
        return None
    return _program_name(path)


def linux_is_elevated(pid: int, *, api: LinuxApi | None = None) -> bool:
    """True when the process has another effective user than this app, or is unknown."""
    if not _valid_pid(pid):
        return True
    backend = _linux_backend(api)
    if backend is None:
        return True
    try:
        own = backend.current_uid()
        target = backend.effective_uid(pid)
    except Exception:  # noqa: BLE001 - fail closed: an unreadable process counts as elevated
        return True
    if not _valid_uid(own) or not _valid_uid(target):
        return True
    return target != own


# ---------------------------------------------------------------------------
# Minimal D-Bus client for the fixed session and system bus questions
# ---------------------------------------------------------------------------


class _DBusError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _DBusRequest:
    destination: str
    path: str
    interface: str
    member: str
    signature: str
    body: bytes


@dataclass(frozen=True, slots=True)
class _Endpoint:
    path: str | None = None
    abstract: str | None = None

    @property
    def address(self) -> str:
        if self.path is not None:
            return self.path
        if self.abstract is not None:
            return "\0" + self.abstract
        raise _DBusError("The message bus address is incomplete.")


class LinuxBus(Protocol):
    """A D-Bus connection: one method call returns the reply body bytes."""

    def call(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: bytes = b"",
    ) -> bytes: ...

    def close(self) -> None: ...


BusOpener = Callable[[str, float, Mapping[str, str] | None], LinuxBus]

_ALIGNMENTS: Final = {
    "y": 1,
    "b": 4,
    "u": 4,
    "i": 4,
    "s": 4,
    "o": 4,
    "g": 1,
    "v": 1,
}


class _Writer:
    def __init__(self) -> None:
        self.data = bytearray()

    def align(self, alignment: int) -> None:
        pad = (-len(self.data)) % alignment
        if pad:
            self.data.extend(b"\0" * pad)

    def u32(self, value: int) -> None:
        self.align(4)
        self.data.extend(struct.pack("<I", value & 0xFFFFFFFF))

    def boolean(self, value: bool) -> None:
        self.u32(1 if value else 0)

    def string(self, value: str) -> None:
        raw = value.encode("utf-8")
        self.align(4)
        self.u32(len(raw))
        self.data.extend(raw)
        self.data.append(0)

    def signature(self, value: str) -> None:
        raw = value.encode("ascii")
        if len(raw) > 255:
            raise _DBusError("A D-Bus signature is too long.")
        self.data.append(len(raw))
        self.data.extend(raw)
        self.data.append(0)

    def variant_bool(self, value: bool) -> None:
        self.signature("b")
        self.align(4)
        self.boolean(value)


def _body_strings(*values: str) -> bytes:
    writer = _Writer()
    for value in values:
        writer.string(value)
    return bytes(writer.data)


def _body_enable_accessibility() -> bytes:
    writer = _Writer()
    writer.string(_A11Y_STATUS)
    writer.string("IsEnabled")
    writer.variant_bool(True)
    return bytes(writer.data)


def _body_numbers(*values: int) -> bytes:
    writer = _Writer()
    for value in values:
        writer.u32(value)
    return bytes(writer.data)


def _body_insert(position: int, text: str) -> bytes:
    writer = _Writer()
    writer.u32(position)
    writer.string(text)
    # GTK counts a text of several lines in bytes, and does not look at this for a single line.
    writer.u32(len(text.encode("utf-8")))
    return bytes(writer.data)


def _encode_method_call(serial: int, request: _DBusRequest) -> bytes:
    fields = _Writer()

    def add_string_field(code: int, variant_signature: str, value: str) -> None:
        fields.align(8)
        fields.data.append(code)
        fields.signature(variant_signature)
        fields.align(_ALIGNMENTS[variant_signature])
        fields.string(value)

    add_string_field(1, "o", request.path)
    add_string_field(2, "s", request.interface)
    add_string_field(3, "s", request.member)
    add_string_field(6, "s", request.destination)
    if request.signature:
        fields.align(8)
        fields.data.append(8)
        fields.signature("g")
        fields.align(1)
        fields.signature(request.signature)
    header = bytearray()
    header.extend(b"l")
    header.append(1)
    header.append(0)
    header.append(1)
    header.extend(struct.pack("<I", len(request.body)))
    header.extend(struct.pack("<I", serial & 0xFFFFFFFF))
    header.extend(struct.pack("<I", len(fields.data)))
    header.extend(fields.data)
    header.extend(b"\0" * ((-len(header)) % 8))
    return bytes(header) + request.body


def _read_string_from(data: bytes, pos: int, order: str) -> tuple[str, int]:
    if pos + 4 > len(data):
        raise _DBusError("A D-Bus string length is missing.")
    length = int(struct.unpack_from(order + "I", data, pos)[0])
    start = pos + 4
    end = start + length
    if end + 1 > len(data):
        raise _DBusError("A D-Bus string is truncated.")
    raw = data[start:end]
    if data[end] != 0:
        raise _DBusError("A D-Bus string has no terminator.")
    try:
        return raw.decode("utf-8"), end + 1
    except UnicodeDecodeError as error:
        raise _DBusError("A D-Bus string is not UTF-8.") from error


def _read_signature_from(data: bytes, pos: int) -> tuple[str, int]:
    if pos >= len(data):
        raise _DBusError("A D-Bus signature is missing.")
    length = data[pos]
    start = pos + 1
    end = start + length
    if end >= len(data) or data[end] != 0:
        raise _DBusError("A D-Bus signature is malformed.")
    try:
        return data[start:end].decode("ascii"), end + 1
    except UnicodeDecodeError as error:
        raise _DBusError("A D-Bus signature is not ASCII.") from error


@dataclass(frozen=True, slots=True)
class _Frame:
    kind: int
    reply_serial: int | None
    error_name: str | None
    signature: str | None
    body: bytes


def _decode_frame(data: bytes) -> _Frame:
    if len(data) < 16:
        raise _DBusError("A D-Bus message is too short.")
    endian = data[0:1]
    if endian == b"l":
        order = "<"
    elif endian == b"B":
        order = ">"
    else:
        raise _DBusError("A D-Bus message has an unknown byte order.")
    if data[3] != 1:
        raise _DBusError("A D-Bus message has an unknown protocol version.")
    kind = data[1]
    body_len = int(struct.unpack_from(order + "I", data, 4)[0])
    fields_len = int(struct.unpack_from(order + "I", data, 12)[0])
    header_end = 16 + fields_len
    padded_end = (header_end + 7) & ~7
    if padded_end + body_len > len(data):
        raise _DBusError("A D-Bus message is truncated.")
    fields_data = data[16:header_end]
    parsed: dict[int, object] = {}
    pos = 0
    while pos < len(fields_data):
        pos = (pos + 7) & ~7
        if pos >= len(fields_data):
            break
        code = fields_data[pos]
        pos += 1
        if pos >= len(fields_data):
            raise _DBusError("A D-Bus header field is truncated.")
        sig_len = fields_data[pos]
        pos += 1
        raw_sig = fields_data[pos : pos + sig_len]
        pos += sig_len
        if len(raw_sig) != sig_len or pos >= len(fields_data) or fields_data[pos] != 0:
            raise _DBusError("A D-Bus header signature is malformed.")
        pos += 1
        try:
            sig = raw_sig.decode("ascii")
        except UnicodeDecodeError as error:
            raise _DBusError("A D-Bus header signature is not ASCII.") from error
        alignment = _ALIGNMENTS.get(sig)
        if alignment is None:
            raise _DBusError("A D-Bus header field has an unsupported type.")
        pos += (-pos) % alignment
        if sig in ("s", "o"):
            text, pos = _read_string_from(fields_data, pos, order)
            parsed[code] = text
        elif sig == "u":
            if pos + 4 > len(fields_data):
                raise _DBusError("A D-Bus header number is truncated.")
            parsed[code] = int(struct.unpack_from(order + "I", fields_data, pos)[0])
            pos += 4
        elif sig == "g":
            text, pos = _read_signature_from(fields_data, pos)
            parsed[code] = text
        else:
            raise _DBusError("A D-Bus header field has an unsupported type.")
    reply_serial = parsed.get(5)
    error_name = parsed.get(4)
    signature = parsed.get(8)
    return _Frame(
        kind,
        reply_serial if isinstance(reply_serial, int) else None,
        error_name if isinstance(error_name, str) else None,
        signature if isinstance(signature, str) else None,
        data[padded_end : padded_end + body_len],
    )


class _Reader:
    def __init__(self, data: bytes, order: str = "<") -> None:
        self.data = data
        self.pos = 0
        self._order = order

    def align(self, alignment: int) -> None:
        self.pos += (-self.pos) % alignment

    def u32(self) -> int:
        self.align(4)
        if self.pos + 4 > len(self.data):
            raise _DBusError("A D-Bus body number is truncated.")
        value = int(struct.unpack_from(self._order + "I", self.data, self.pos)[0])
        self.pos += 4
        return value

    def boolean(self) -> bool:
        value = self.u32()
        if value not in (0, 1):
            raise _DBusError("A D-Bus boolean is not zero or one.")
        return value == 1

    def string(self) -> str:
        self.align(4)
        text, self.pos = _read_string_from(self.data, self.pos, self._order)
        return text

    def signature(self) -> str:
        text, self.pos = _read_signature_from(self.data, self.pos)
        return text

    def variant_bool(self) -> bool:
        if self.signature() != "b":
            raise _DBusError("A D-Bus property is not a boolean.")
        self.align(4)
        return self.boolean()

    def variant_number(self) -> int:
        if self.signature() != "i":
            raise _DBusError("A D-Bus property is not a number.")
        return self.u32()

    def reference(self) -> tuple[str, str]:
        self.align(8)
        return self.string(), self.string()

    def numbers(self) -> tuple[int, ...]:
        byte_len = self.u32()
        if byte_len % 4 or self.pos + byte_len > len(self.data):
            raise _DBusError("A D-Bus number array is truncated.")
        return tuple(self.u32() for _ in range(byte_len // 4))

    def items[Item](self, read: Callable[[], Item]) -> list[Item]:
        """An array of structs. Its length does not count the space before the first one."""
        byte_len = self.u32()
        self.align(8)
        end = self.pos + byte_len
        if end > len(self.data):
            raise _DBusError("A D-Bus array is truncated.")
        values: list[Item] = []
        while self.pos < end:
            self.align(8)
            values.append(read())
        if self.pos != end:
            raise _DBusError("A D-Bus array element overruns the array.")
        return values

    def string_array(self) -> list[str]:
        self.align(4)
        byte_len = self.u32()
        end = self.pos + byte_len
        if end > len(self.data):
            raise _DBusError("A D-Bus string array is truncated.")
        values: list[str] = []
        while self.pos < end:
            self.align(4)
            text = self.string()
            if self.pos > end:
                raise _DBusError("A D-Bus string array element overruns the array.")
            values.append(text)
        return values


def _read_bool(body: bytes) -> bool:
    return _Reader(body).boolean()


def _read_variant_bool(body: bytes) -> bool:
    return _Reader(body).variant_bool()


def _read_string_array(body: bytes) -> list[str]:
    return _Reader(body).string_array()


@dataclass(frozen=True, slots=True)
class _Accessible:
    path: str
    interfaces: tuple[str, ...]
    name: str
    role: int
    description: str
    states: tuple[int, ...]

    def has(self, state: int) -> bool:
        word, bit = divmod(state, 32)
        return word < len(self.states) and bool(self.states[word] >> bit & 1)


def _read_accessibles(body: bytes) -> list[_Accessible]:
    """What GTK 4 answers to GetItems: a((so)(so)(so)iiassusau)."""
    reader = _Reader(body)

    def one() -> _Accessible:
        _, path = reader.reference()
        reader.reference()
        reader.reference()
        reader.u32()
        reader.u32()
        interfaces = tuple(reader.string_array())
        name, role, description = reader.string(), reader.u32(), reader.string()
        return _Accessible(path, interfaces, name, role, description, reader.numbers())

    return reader.items(one)


def _parse_address(value: str | None) -> list[_Endpoint]:
    if not value:
        return []
    endpoints: list[_Endpoint] = []
    for part in value.split(";"):
        part = part.strip()
        if not part or ":" not in part:
            continue
        transport, _, rest = part.partition(":")
        if transport != "unix":
            continue
        options: dict[str, str] = {}
        for item in rest.split(","):
            key, separator, raw = item.partition("=")
            if not separator:
                continue
            try:
                options[key] = urllib.parse.unquote(raw, errors="strict")
            except UnicodeDecodeError:
                continue
        path = options.get("path")
        abstract = options.get("abstract")
        if path and path.startswith("/"):
            endpoints.append(_Endpoint(path=path))
        elif abstract:
            endpoints.append(_Endpoint(abstract=abstract))
    return endpoints


def _bus_addresses(variable: str, env: Mapping[str, str] | None) -> list[_Endpoint]:
    values = os.environ if env is None else env
    text: str | None
    if variable == "system":
        text = values.get("DBUS_SYSTEM_BUS_ADDRESS") or (
            "unix:path=/run/dbus/system_bus_socket;unix:path=/var/run/dbus/system_bus_socket"
        )
    else:
        text = values.get("DBUS_SESSION_BUS_ADDRESS")
    return _parse_address(text)


class _SocketLike(Protocol):
    def settimeout(self, value: float | None) -> None: ...

    def sendall(self, data: bytes) -> None: ...

    def recv(self, size: int) -> bytes: ...

    def close(self) -> None: ...


def _recv_exact(sock: _SocketLike, size: int, ends: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        left = ends - time.monotonic()
        if left <= 0:
            raise _DBusError("The message bus took too long.")
        sock.settimeout(left)
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise _DBusError("The message bus closed the connection.")
        data.extend(chunk)
    return bytes(data)


def _recv_line(sock: _SocketLike, ends: float) -> bytes:
    data = bytearray()
    while len(data) < 4096:
        chunk = _recv_exact(sock, 1, ends)
        if chunk == b"\n":
            return bytes(data)
        data.extend(chunk)
    raise _DBusError("The message bus sent an oversized authentication line.")


def _authenticate(sock: _SocketLike, timeout: float) -> None:
    ends = time.monotonic() + timeout
    sock.settimeout(timeout)
    sock.sendall(b"\0")
    uid = _os_uid("getuid")
    if uid is None:
        raise _DBusError("The user id is unavailable for D-Bus authentication.")
    identity = str(uid).encode("ascii").hex().encode("ascii")
    sock.sendall(b"AUTH EXTERNAL " + identity + b"\r\n")
    line = _recv_line(sock, ends)
    if not line.startswith(b"OK "):
        raise _DBusError("The message bus refused authentication.")
    sock.sendall(b"BEGIN\r\n")


class _Bus:
    def __init__(self, sock: _SocketLike, timeout: float) -> None:
        self._sock = sock
        self._timeout = timeout
        self._serial = 0
        self._gate = threading.Lock()

    def call(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: bytes = b"",
    ) -> bytes:
        request = _DBusRequest(destination, path, interface, member, signature, body)
        with self._gate:
            self._serial = (self._serial % 0xFFFFFFFF) + 1
            serial = self._serial
            raw = _encode_method_call(serial, request)
            try:
                # All parts of the answer, and what comes before it, share this time.
                ends = time.monotonic() + self._timeout
                self._sock.settimeout(self._timeout)
                self._sock.sendall(raw)
                while True:
                    frame = self._receive(ends)
                    if frame.reply_serial != serial:
                        continue
                    if frame.kind == 3:
                        raise _DBusError(frame.error_name or "The message bus refused the call.")
                    if frame.kind == 2:
                        return frame.body
            except OSError as error:
                raise _DBusError("The message bus transport failed.") from error

    def _receive(self, ends: float) -> _Frame:
        head = _recv_exact(self._sock, 12, ends)
        order = "<" if head[0:1] == b"l" else ">"
        body_len = int(struct.unpack_from(order + "I", head, 4)[0])
        tail = _recv_exact(self._sock, 4, ends)
        fields_len = int(struct.unpack_from(order + "I", tail, 0)[0])
        if body_len + fields_len > _MAX_REPLY_BYTES:
            raise _DBusError("A D-Bus message is too long.")
        remaining = fields_len + ((-fields_len) % 8)
        fields = _recv_exact(self._sock, remaining, ends)
        body = _recv_exact(self._sock, body_len, ends)
        return _decode_frame(head + tail + fields + body)

    def close(self) -> None:
        self._sock.close()


def _open_bus(variable: str, timeout: float, env: Mapping[str, str] | None) -> LinuxBus:
    endpoints = _bus_addresses(variable, env)
    if not endpoints:
        raise _DBusError("The message bus address is unavailable.")
    family: object = getattr(socket, "AF_UNIX", None)
    if not isinstance(family, int):
        raise _DBusError("Unix sockets are unavailable.")
    last: Exception | None = None
    for endpoint in endpoints:
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.settimeout(timeout)
            sock.connect(endpoint.address)
            _authenticate(sock, timeout)
            bus = _Bus(sock, timeout)
            # A message bus hangs up on a client that asks anything else first.
            bus.call(_DBUS, _DBUS_PATH, _DBUS, "Hello")
            return bus
        except (OSError, _DBusError) as error:
            last = error
            try:
                sock.close()
            except OSError:
                pass
    raise _DBusError("The message bus could not be reached.") from last


# ---------------------------------------------------------------------------
# Linux D-Bus probes
# ---------------------------------------------------------------------------


def linux_is_locked(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
    timeout: float = _BUS_LIMIT_SECONDS,
) -> bool:
    """True when logind says this session is locked or the answer cannot be read."""
    return linux_lock(env=env, logger=logger, open_bus=open_bus, timeout=timeout) is not False


def linux_lock(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
    timeout: float = _BUS_LIMIT_SECONDS,
) -> bool | None:
    """Whether logind says this session is locked, or None when it does not say."""
    log = logger or _LOGGER
    opener = open_bus or _open_bus
    try:
        bus = opener("system", timeout, env)
    except Exception as error:  # noqa: BLE001 - no bus answer says nothing
        log.debug(
            "The login service did not say whether this session is locked (%s).",
            type(error).__name__,
        )
        return None
    try:
        body = bus.call(
            _LOGIN1,
            _LOGIN1_SESSION,
            _PROPERTIES,
            "Get",
            "ss",
            _body_strings("org.freedesktop.login1.Session", "LockedHint"),
        )
        return _read_variant_bool(body)
    except Exception as error:  # noqa: BLE001 - an unreadable hint says nothing
        log.debug(
            "The login service did not say whether this session is locked (%s).",
            type(error).__name__,
        )
        return None
    finally:
        _close_quietly(bus, log)


def _probe_accessibility(
    log: logging.Logger,
    env: Mapping[str, str] | None,
    opener: BusOpener,
    timeout: float,
) -> LinuxAccessibility:
    try:
        bus = opener("session", timeout, env)
    except Exception as error:  # noqa: BLE001 - fail closed: no bus means no service
        log.info(
            "The session bus did not say whether the accessibility service runs (%s).",
            type(error).__name__,
        )
        return LinuxAccessibility.NOT_INSTALLED
    try:
        owned_body = bus.call(
            _DBUS,
            _DBUS_PATH,
            _DBUS,
            "NameHasOwner",
            "s",
            _body_strings(_ACCESSIBILITY_BUS),
        )
        if _read_bool(owned_body):
            enabled_body = bus.call(
                _ACCESSIBILITY_BUS,
                _A11Y_PATH,
                _PROPERTIES,
                "Get",
                "ss",
                _body_strings(_A11Y_STATUS, "IsEnabled"),
            )
            enabled = _read_variant_bool(enabled_body)
            return LinuxAccessibility.RUNNING if enabled else LinuxAccessibility.NOT_RUNNING
        names_body = bus.call(_DBUS, _DBUS_PATH, _DBUS, "ListActivatableNames", "", b"")
        names = _read_string_array(names_body)
        return (
            LinuxAccessibility.NOT_RUNNING
            if _ACCESSIBILITY_BUS in names
            else LinuxAccessibility.NOT_INSTALLED
        )
    except Exception as error:  # noqa: BLE001 - fail closed: malformed bus words mean no service
        log.info(
            "The session bus did not say whether the accessibility service runs (%s).",
            type(error).__name__,
        )
        return LinuxAccessibility.NOT_INSTALLED
    finally:
        _close_quietly(bus, log)


def _turn_on_accessibility(
    log: logging.Logger,
    env: Mapping[str, str] | None,
    opener: BusOpener,
    timeout: float,
) -> None:
    try:
        bus = opener("session", timeout, env)
    except Exception as error:  # noqa: BLE001 - request boundary logs only the failure kind
        log.warning("The accessibility service could not be turned on (%s).", type(error).__name__)
        return
    try:
        bus.call(_ACCESSIBILITY_BUS, _A11Y_PATH, _ACCESSIBILITY_BUS, "GetAddress", "", b"")
        bus.call(
            _ACCESSIBILITY_BUS,
            _A11Y_PATH,
            _PROPERTIES,
            "Set",
            "ssv",
            _body_enable_accessibility(),
        )
    except Exception as error:  # noqa: BLE001 - request boundary logs only the failure kind
        log.warning("The accessibility service could not be turned on (%s).", type(error).__name__)
    finally:
        _close_quietly(bus, log)


async def linux_accessibility(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
    limit_seconds: float = _BUS_LIMIT_SECONDS,
) -> LinuxAccessibility:
    """Ask the session bus whether AT-SPI runs, is merely not running, or is missing."""
    opener = open_bus or _open_bus
    return await asyncio.to_thread(
        _probe_accessibility, logger or _LOGGER, env, opener, limit_seconds
    )


async def linux_turn_on_accessibility(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
    limit_seconds: float = _BUS_LIMIT_SECONDS,
) -> None:
    """Ask the session bus to start AT-SPI and enable it; failures end quietly."""
    opener = open_bus or _open_bus
    await asyncio.to_thread(_turn_on_accessibility, logger or _LOGGER, env, opener, limit_seconds)


def _process_of(bus: LinuxBus, name: str) -> int | None:
    try:
        body = bus.call(
            _DBUS, _DBUS_PATH, _DBUS, "GetConnectionUnixProcessID", "s", _body_strings(name)
        )
    except _DBusError:
        # That program has just ended.
        return None
    return _Reader(body).u32()


# The name of a program on the bus, and one of its fields.
type _Field = tuple[str, _Accessible]


def _text_of(bus: LinuxBus, field: _Field, start: int, end: int) -> str:
    if start == end:
        return ""
    program, item = field
    body = _body_numbers(start, end)
    return _Reader(bus.call(program, item.path, _ATSPI_TEXT, "GetText", "ii", body)).string()


def _characters(bus: LinuxBus, field: _Field, start: int, end: int) -> str:
    """What the field holds there. GTK 4.20 gives dots for a hidden text, but not one by one."""
    program, item = field

    def one(place: int) -> str:
        body = _body_numbers(place)
        reply = bus.call(program, item.path, _ATSPI_TEXT, "GetCharacterAtOffset", "i", body)
        return chr(min(_Reader(reply).u32(), sys.maxunicode))

    return "".join(map(one, range(start, end)))


def _can_be_dots(field: _Field, text: str) -> bool:
    """GTK draws one character for all that it hides, and can leave the last typed one.

    Only a field with one line can hide its text.
    """
    if not text or field[1].has(_ATSPI_MULTI_LINE_STATE):
        return False
    return len(text) - max(Counter(text).values()) <= 1


def _held(bus: LinuxBus, field: _Field, typed: str = "") -> tuple[str, bool]:
    """What a field says that it holds, and whether the screen shows something else.

    Dots can look like what a bot typed only by chance, so that needs no proof.
    """
    program, item = field
    marked = item.role == _ATSPI_PASSWORD_ROLE
    held = _text_of(bus, field, 0, _FIELD_CHARACTERS)
    for _ in range(_TRIES):
        if not held or marked:
            return held, marked
        # The text of the layout on the screen: all of a single line, or the first paragraph.
        body = _body_numbers(0, _ATSPI_PARAGRAPH)
        answer = bus.call(program, item.path, _ATSPI_TEXT, "GetStringAtOffset", "iu", body)
        drawn = _Reader(answer).string()[:_FIELD_CHARACTERS]
        hides = (
            drawn not in (held, _PARAGRAPH_END.split(held, maxsplit=1)[0])
            or MASKS.issuperset(held)
            # A program can choose any character for the dots, also one that the text starts with.
            or (_can_be_dots(field, held) and held != typed and not _is_held(bus, field, held))
        )
        if not hides:
            return held, False
        # A text that changed between the answers differs from itself, and hides nothing.
        now = _text_of(bus, field, 0, _FIELD_CHARACTERS)
        if now == held:
            break
        held = now
    return held, True


def _is_held(bus: LinuxBus, field: _Field, text: str) -> bool:
    """Whether the characters are the text. One that is too long to ask for stays unknown."""
    return (
        len(text) <= _CHECKED_CHARACTERS
        and _tells_all(bus, field)
        and _characters(bus, field, 0, len(text)) == text
    )


def _tells_all(bus: LinuxBus, field: _Field) -> bool:
    """Whether the program tells what the field holds, and not only what it draws.

    A bare line of text tells what it draws, also one by one, and GTK does not support this
    question there. Any other field says no, because it never has a second selection.
    """
    program, item = field
    body = _body_numbers(1)
    try:
        bus.call(program, item.path, _ATSPI_TEXT, "RemoveSelection", "i", body)
    except _DBusError:
        return False
    return True


def _described(field: _Field, words: str) -> Gtk4Field:
    program, item = field
    return Gtk4Field((program, item.path), item.name, item.description, words)


def _in_time(ends: float) -> None:
    if time.monotonic() > ends:
        raise _DBusError("The program took too long.")


def _fields_of(bus: LinuxBus, pid: int, ends: float) -> list[_Field]:
    root = _Reader(bus.call(_ATSPI_REGISTRY, _ATSPI_ROOT, _ATSPI_ACCESSIBLE, "GetChildren"))
    fields: list[_Field] = []
    found = False
    for program in sorted({name for name, _ in root.items(root.reference)}):
        _in_time(ends)
        if _process_of(bus, program) != pid:
            continue
        found = True
        items = _read_accessibles(bus.call(program, _ATSPI_CACHE_PATH, _ATSPI_CACHE, "GetItems"))
        fields += [
            (program, item)
            for item in items
            if {_ATSPI_TEXT, _ATSPI_EDITABLE} <= set(item.interfaces)
        ]
    if not found or len(fields) > _MAX_FIELDS:
        raise _DBusError("The program is not there or has too many fields.")
    return fields


def _read_field_texts(bus: LinuxBus, pid: int, ends: float) -> FieldTexts:
    shown: set[str] = set()
    hidden: set[str] = set()
    fields: list[Gtk4Field] = []
    for field in _fields_of(bus, pid, ends):
        _in_time(ends)
        held, hides = _held(bus, field)
        fields.append(_described(field, held))
        if hides:
            hidden.add(held)
        elif sum(character not in MASKS for character in held) > 1:
            # GTK can show the last typed character of a password, and the others can be the
            # character that hides them. So a text with one other character proves nothing.
            shown.add(held)
    _in_time(ends)
    return FieldTexts(frozenset(shown - hidden), bool(hidden), tuple(fields))


def _caret_and_length(bus: LinuxBus, field: _Field) -> tuple[int, int]:
    program, item = field

    def number(name: str) -> int:
        body = _body_strings(_ATSPI_TEXT, name)
        return _Reader(
            bus.call(program, item.path, _PROPERTIES, "Get", "ss", body)
        ).variant_number()

    return number("CaretOffset"), number("CharacterCount")


def _ask_accessibility[Answer](
    ask: Callable[[LinuxBus, float], Answer],
    env: Mapping[str, str] | None,
    logger: logging.Logger | None,
    open_bus: BusOpener | None,
) -> Answer | None:
    """What the accessibility service answers in time. None when it does not."""
    log = logger or _LOGGER
    opener = open_bus or _open_bus
    timeout = _BUS_LIMIT_SECONDS
    ends = time.monotonic() + _FIELDS_LIMIT_SECONDS
    try:
        session = opener("session", timeout, env)
        try:
            body = session.call(_ACCESSIBILITY_BUS, _A11Y_PATH, _ACCESSIBILITY_BUS, "GetAddress")
        finally:
            _close_quietly(session, log)
        address = _Reader(body).string()
        bus = opener("session", timeout, {"DBUS_SESSION_BUS_ADDRESS": address})
        try:
            return ask(bus, ends)
        finally:
            _close_quietly(bus, log)
    except Exception as error:  # noqa: BLE001 - fail closed: without an answer no text is shown
        log.debug("The accessibility service gave no answer (%s).", type(error).__name__)
        return None


def linux_field_texts(
    pid: int,
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> FieldTexts | None:
    """The texts that the fields of a GTK 4 program hold and show. None when nobody can tell.

    GTK 4 gives a field that shows dots the same role name as any other, and gives its real text
    to every program that asks. The driver passes both on.
    """
    return _ask_accessibility(
        lambda bus, ends: _read_field_texts(bus, pid, ends), env, logger, open_bus
    )


class _Sending:
    """Whether a thread may still change a field, and whether it did."""

    def __init__(self, ends: float) -> None:
        self._gate = threading.Lock()
        self._ends = ends
        self._stopped = False
        self._sent = False

    def begin(self) -> bool:
        with self._gate:
            # The one who waits can be too busy to say that the time is up.
            may = not self._stopped and time.monotonic() < self._ends
            self._sent = self._sent or may
            return may

    def stop(self) -> bool:
        """Nothing begins after this. Returns whether something had."""
        with self._gate:
            self._stopped = True
            return self._sent


_NOTHING_TYPED: Final = Written(FieldWrite.NOT_TYPED)


async def linux_write_field(
    pid: int,
    expected: Gtk4Field | None,
    text: str,
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> Written:
    """Types into this field of a GTK 4 program, or into the one that has the keyboard."""
    sending = _Sending(time.monotonic() + _FIELDS_LIMIT_SECONDS)

    def ask(bus: LinuxBus, ends: float) -> Written:
        return _write(bus, _aim(bus, pid, expected, ends), expected, text, sending, ends)

    try:
        async with asyncio.timeout(_FIELDS_LIMIT_SECONDS):
            written = await asyncio.to_thread(_ask_accessibility, ask, env, logger, open_bus)
    except TimeoutError:
        written = None
    finally:
        # The thread goes on after a stop. It may not type any more.
        sent = sending.stop()
    return written or (Written(FieldWrite.UNSURE, left=text) if sent else _NOTHING_TYPED)


def _aim(bus: LinuxBus, pid: int, expected: Gtk4Field | None, ends: float) -> _Field | FieldWrite:
    fields = _fields_of(bus, pid, ends)
    if expected is not None:
        there = [field for field in fields if (field[0], field[1].path) == expected.place]
        return there[0] if there else FieldWrite.NOT_TYPED
    # As the driver does. In a window that is not in front no field has the keyboard.
    found = [field for field in fields if field[1].has(_ATSPI_FOCUSED_STATE)] or fields
    if len(found) != 1 or not found[0][1].has(_ATSPI_EDITABLE_STATE):
        return FieldWrite.NO_FIELD
    return found[0]


def _write(
    bus: LinuxBus,
    field: _Field | FieldWrite,
    expected: Gtk4Field | None,
    text: str,
    sending: _Sending,
    ends: float,
) -> Written:
    if isinstance(field, FieldWrite):
        return Written(field)
    held, hides = _held(bus, field)
    if hides:
        return Written(FieldWrite.HIDDEN)
    if expected is not None and not _described(field, held).is_still(expected):
        return _NOTHING_TYPED
    caret, length = _caret_and_length(bus, field)
    _in_time(ends)
    if not sending.begin():
        return _NOTHING_TYPED
    program, item = field
    body = _body_insert(caret, text)
    if not _read_bool(bus.call(program, item.path, _ATSPI_EDITABLE, "InsertText", "isi", body)):
        return _NOTHING_TYPED
    return _settle(bus, field, text, caret, length, sending)


def _settle(
    bus: LinuxBus, field: _Field, text: str, start: int, before: int, sending: _Sending
) -> Written:
    """Finds out what became of a text that was sent to a field."""
    for _ in range(_TRIES):
        caret, length = _caret_and_length(bus, field)
        end = start + max(0, length - before)
        took = _text_of(bus, field, start, end + 1)
        there = _characters(bus, field, start, min(end, start + len(text)))
        held, hides = _held(bus, field, text)
        same = not hides and took[: end - start] == there == text
        # A line of text leaves the caret in front of what is inserted, unless the person moved it.
        stayed = same and caret == start and not (sending.begin() and _moved(bus, field, end))
        now = _caret_and_length(bus, field)[1]
        # A program can change a text a moment later, or add the rest of a name. So the last
        # answer tells of the text and of what comes behind it.
        last = _text_of(bus, field, start, end + 1)
        steady = now == length and last == took
        if steady:
            break
    # An empty field gives no sign that it will show dots.
    if hides:
        came = _take_back(bus, field, text, (start, end), (caret, length), sending)
        return Written(came, left=text if came is FieldWrite.LEFT else "")
    if not (steady and same):
        return Written(FieldWrite.CHANGED, left=last[: end - start])
    if stayed:
        return Written(FieldWrite.CURSOR_STAYED, left=text)
    return Written(FieldWrite.TYPED, _described(field, held))


def _take_back(
    bus: LinuxBus,
    field: _Field,
    text: str,
    where: tuple[int, int],
    seen: tuple[int, int],
    sending: _Sending,
) -> FieldWrite:
    """Removes what a bot typed into a field that hides it, when that is surely what is there."""
    start, end = where
    if start == end:
        return FieldWrite.HIDDEN
    program, item = field
    try:
        there = _characters(bus, field, start, min(end, start + len(text) + 1))
        # Whoever types there moves the caret or changes the length. Only what comes after this
        # answer can still come too late.
        if there != text[: end - start] or _caret_and_length(bus, field) != seen:
            return FieldWrite.LEFT
        if not sending.begin():
            return FieldWrite.LEFT
        body = _body_numbers(start, end)
        call = (program, item.path, _ATSPI_EDITABLE, "DeleteText", "ii", body)
        gone = _read_bool(bus.call(*call))
        left = _caret_and_length(bus, field)[1]
    except _DBusError:
        return FieldWrite.LEFT
    return FieldWrite.HIDDEN if gone and left == seen[1] - (end - start) else FieldWrite.LEFT


def _moved(bus: LinuxBus, field: _Field, caret: int) -> bool:
    program, item = field
    body = _body_numbers(caret)
    try:
        call = (program, item.path, _ATSPI_TEXT, "SetCaretOffset", "i", body)
        return _read_bool(bus.call(*call))
    except _DBusError:
        return False


def linux_probes(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> ScreenProbes:
    """The Linux AT-SPI probes the driver source asks on an X11 session."""

    async def accessibility() -> LinuxAccessibility:
        return await linux_accessibility(env=env, logger=logger, open_bus=open_bus)

    async def turn_on() -> None:
        await linux_turn_on_accessibility(env=env, logger=logger, open_bus=open_bus)

    return ScreenProbes(accessibility, turn_on)


# What the pinned driver is linked with beyond the C library, as `readelf -d` lists it.
_DRIVER_LIBRARIES: Final = ("libX11.so.6", "libXi.so.6", "libxkbcommon.so.0")


def _missing_libraries(names: Sequence[str] = _DRIVER_LIBRARIES) -> tuple[str, ...]:
    missing: list[str] = []
    for name in names:
        try:
            _load_first_library((name,))
        except OSError:
            missing.append(name)
    return tuple(missing)


async def linux_screen_setup(
    driver_folder: str,
    has_driver: bool,
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
    missing_libraries: Callable[[], tuple[str, ...]] = _missing_libraries,
) -> ScreenReport:
    """What a person sees before they share the screen. It asks and changes nothing."""
    facts = screen_facts(driver_folder, has_driver, system="linux", env=env)
    report = await platform_report(facts, linux_probes(env=env, logger=logger, open_bus=open_bus))
    if report.readiness is not ScreenReadiness.READY:
        return report
    if missing := await asyncio.to_thread(missing_libraries):
        libraries = ScreenCheck(
            ScreenCheckKind.LINUX_LIBRARIES, ScreenFinding.LIBRARIES_MISSING, " and ".join(missing)
        )
        return ScreenReport((*report.checks, libraries))
    locked = await asyncio.to_thread(linux_lock, env=env, logger=logger, open_bus=open_bus)
    return ScreenReport((*report.checks, lock_check(locked)))


def linux_screen_system(
    *,
    api: LinuxApi | None = None,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> ScreenSystem:
    """The Linux callbacks for ``ScreenSystem``, failing closed when /proc is unreadable."""
    backend = _linux_backend(api)
    if backend is None:
        return ScreenSystem(
            app_of=lambda _pid: None,
            locked=lambda: True,
            elevated=lambda _pid: True,
        )

    async def locked() -> bool:
        return await asyncio.to_thread(linux_is_locked, env=env, logger=logger, open_bus=open_bus)

    async def field_texts(pid: int) -> FieldTexts | None:
        try:
            # A call can be waiting for its answer when the time is up.
            async with asyncio.timeout(_FIELDS_LIMIT_SECONDS):
                return await asyncio.to_thread(
                    linux_field_texts, pid, env=env, logger=logger, open_bus=open_bus
                )
        except TimeoutError:
            return None

    async def write_field(pid: int, field: Gtk4Field | None, text: str) -> Written:
        return await linux_write_field(pid, field, text, env=env, logger=logger, open_bus=open_bus)

    return ScreenSystem(
        app_of=lambda pid: linux_app_of(pid, api=backend),
        locked=locked,
        elevated=lambda pid: linux_is_elevated(pid, api=backend),
        field_texts=field_texts,
        write_field=write_field,
    )


# ---------------------------------------------------------------------------
# X11 stop key
# ---------------------------------------------------------------------------


class X11Api(Protocol):
    """The X11 calls the stop key makes, one method for each."""

    def open_display(self, name: str | None) -> int | None: ...

    def close_display(self, display: int) -> None: ...

    def default_root_window(self, display: int) -> int: ...

    def keysym_to_keycode(self, display: int, keysym: int) -> int: ...

    def grab_escape(self, display: int, keycode: int, root: int) -> bool: ...

    def ungrab_escape(self, display: int, keycode: int, root: int) -> None: ...

    def pending(self, display: int) -> int: ...

    def next_event_type(self, display: int) -> int: ...


_X11_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_X11_ERROR_LOCK = threading.Lock()
_X11_LIBRARY_PATHS: Final = ("libX11.so.6", "libX11.so")


def _load_x11() -> Any:
    last: OSError | None = None
    for path in _X11_LIBRARY_PATHS:
        try:
            return ctypes.CDLL(path)
        except OSError as error:
            last = error
    raise OSError("The X11 library could not be loaded.") from last


class _CtypesX11Api:
    def __init__(self) -> None:
        library: Any = _load_x11()
        self._library = library
        self._last_error = 0
        self._error_handler: Any = _X11_ERROR_HANDLER(self._on_error)
        self._event_size = _X11_EVENT_LONGS * ctypes.sizeof(ctypes.c_long)
        self._event_buffer = (ctypes.c_char * self._event_size)()

        self._open_display_call = library.XOpenDisplay
        self._open_display_call.argtypes = [ctypes.c_char_p]
        self._open_display_call.restype = ctypes.c_void_p
        self._close_display_call = library.XCloseDisplay
        self._close_display_call.argtypes = [ctypes.c_void_p]
        self._close_display_call.restype = ctypes.c_int
        self._root_call = library.XDefaultRootWindow
        self._root_call.argtypes = [ctypes.c_void_p]
        self._root_call.restype = ctypes.c_ulong
        self._keycode_call = library.XKeysymToKeycode
        self._keycode_call.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self._keycode_call.restype = ctypes.c_ubyte
        self._grab_call = library.XGrabKey
        self._grab_call.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._grab_call.restype = None
        self._ungrab_call = library.XUngrabKey
        self._ungrab_call.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_ulong,
        ]
        self._ungrab_call.restype = None
        self._sync_call = library.XSync
        self._sync_call.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._sync_call.restype = ctypes.c_int
        self._pending_call = library.XPending
        self._pending_call.argtypes = [ctypes.c_void_p]
        self._pending_call.restype = ctypes.c_int
        self._next_event_call = library.XNextEvent
        self._next_event_call.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._next_event_call.restype = ctypes.c_int
        self._set_error_handler_call = library.XSetErrorHandler
        self._set_error_handler_call.argtypes = [ctypes.c_void_p]
        self._set_error_handler_call.restype = ctypes.c_void_p

    def _on_error(self, _display: Any, _event: Any) -> int:
        self._last_error = 1
        return 0

    def _set_handler(self, handler: int) -> int:
        previous = self._set_error_handler_call(ctypes.c_void_p(handler))
        return int(previous or 0)

    def _own_handler(self) -> int:
        pointer = ctypes.cast(self._error_handler, ctypes.c_void_p).value
        return int(pointer or 0)

    def open_display(self, name: str | None) -> int | None:
        encoded = None if name is None else name.encode("utf-8")
        pointer = self._open_display_call(encoded)
        return int(pointer) if pointer else None

    def close_display(self, display: int) -> None:
        self._close_display_call(ctypes.c_void_p(display))

    def default_root_window(self, display: int) -> int:
        return int(self._root_call(ctypes.c_void_p(display)))

    def keysym_to_keycode(self, display: int, keysym: int) -> int:
        return int(self._keycode_call(ctypes.c_void_p(display), keysym))

    def grab_escape(self, display: int, keycode: int, root: int) -> bool:
        with _X11_ERROR_LOCK:
            self._last_error = 0
            previous = self._set_handler(self._own_handler())
            try:
                for modifier in _X11_MODIFIERS:
                    self._grab_call(
                        ctypes.c_void_p(display),
                        keycode,
                        modifier,
                        root,
                        0,
                        _X11_GRAB_MODE_ASYNC,
                        _X11_GRAB_MODE_ASYNC,
                    )
                self._sync_call(ctypes.c_void_p(display), 0)
            finally:
                self._set_handler(previous)
            if self._last_error == 0:
                return True
        self.ungrab_escape(display, keycode, root)
        return False

    def ungrab_escape(self, display: int, keycode: int, root: int) -> None:
        with _X11_ERROR_LOCK:
            self._last_error = 0
            previous = self._set_handler(self._own_handler())
            try:
                for modifier in _X11_MODIFIERS:
                    self._ungrab_call(ctypes.c_void_p(display), keycode, modifier, root)
                self._sync_call(ctypes.c_void_p(display), 0)
            finally:
                self._set_handler(previous)

    def pending(self, display: int) -> int:
        return max(0, int(self._pending_call(ctypes.c_void_p(display))))

    def next_event_type(self, display: int) -> int:
        self._next_event_call(ctypes.c_void_p(display), ctypes.byref(self._event_buffer))
        return int(ctypes.c_int.from_buffer(self._event_buffer).value)


def _default_x11_api() -> X11Api | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        return _CtypesX11Api()
    except Exception as error:  # noqa: BLE001 - fail closed when libX11 or a symbol is unavailable
        _LOGGER.debug("The X11 stop key is unavailable (%s).", type(error).__name__)
        return None


class X11StopKey:
    """Esc grabbed on the X11 root window only while a bot holds the screen.

    A thread of its own owns the display connection, as ``X11StopKey`` in
    ``dotnet-final`` does. Whether the display lets this app grab Esc is probed once at
    construction and let go at once. Wayland has no such grab and uses ``NoStopKey``.
    """

    def __init__(
        self,
        logger: logging.Logger | None = None,
        display_name: str | None = None,
        *,
        api: X11Api | None = None,
        look_every: float = X11_LOOK_EVERY_SECONDS,
    ) -> None:
        self._logger = logger or _LOGGER
        self._display_name = display_name
        self._api = api if api is not None else _default_x11_api()
        self._look_every = look_every
        self._gate = threading.Lock()
        self._pressed: Callable[[], None] | None = None
        self._works = False
        self._wanted = False
        self._disposed = False
        self._started = threading.Event()
        self._changed = threading.Event()
        self._thread: threading.Thread | None = None
        if self._api is None:
            return
        self._thread = threading.Thread(target=self._listen, name="Drover stop key", daemon=True)
        self._thread.start()
        self._started.wait()

    @property
    def works(self) -> bool:
        with self._gate:
            return self._works

    @property
    def pressed(self) -> Callable[[], None] | None:
        with self._gate:
            return self._pressed

    @pressed.setter
    def pressed(self, stop: Callable[[], None] | None) -> None:
        with self._gate:
            self._pressed = stop

    def hold(self, held: bool) -> None:
        with self._gate:
            if self._disposed or not self._works:
                return
            self._wanted = bool(held)
        self._changed.set()

    def dispose(self) -> None:
        with self._gate:
            if self._disposed:
                return
            self._disposed = True
            self._wanted = False
            thread = self._thread
        self._changed.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    def _listen(self) -> None:
        api = self._api
        if api is None:
            self._started.set()
            return
        display: int | None = None
        root = 0
        keycode = 0
        held = False
        ready = False
        try:
            display = api.open_display(self._display_name)
            if display is None:
                self._logger.info("No X11 display could be opened, so the card names Pause only.")
            else:
                root = api.default_root_window(display)
                keycode = api.keysym_to_keycode(display, ESCAPE_KEYSYM)
                if not keycode or not api.grab_escape(display, keycode, root):
                    self._logger.info(
                        "The X11 server did not let Esc be grabbed as the stop key, so the "
                        "card names Pause only."
                    )
                    api.close_display(display)
                    display = None
                else:
                    api.ungrab_escape(display, keycode, root)
                    with self._gate:
                        self._works = True
                    ready = True
        except Exception as error:  # noqa: BLE001 - fail closed: no stop key when the probe fails
            self._logger.info("The X11 stop key could not be started (%s).", type(error).__name__)
            if display is not None:
                try:
                    api.close_display(display)
                except Exception as close_error:  # noqa: BLE001 - cleanup must not raise
                    self._logger.debug(
                        "The X11 display could not be closed (%s).", type(close_error).__name__
                    )
            display = None
        finally:
            self._started.set()
        if not ready or display is None:
            return
        try:
            while True:
                with self._gate:
                    if self._disposed:
                        break
                    wanted = self._wanted
                if wanted != held:
                    if wanted:
                        held = api.grab_escape(display, keycode, root)
                    else:
                        api.ungrab_escape(display, keycode, root)
                        held = False
                    if not held:
                        self._changed.wait()
                        self._changed.clear()
                    continue
                if held:
                    pressed = False
                    while api.pending(display) > 0:
                        if api.next_event_type(display) == KEY_PRESS:
                            pressed = True
                    if pressed:
                        self._press()
                    self._changed.wait(self._look_every)
                else:
                    self._changed.wait()
                self._changed.clear()
        except Exception as error:  # noqa: BLE001 - the stop key thread must outlive failures
            self._logger.info("The stop key listener stopped (%s).", type(error).__name__)
        finally:
            if held:
                try:
                    api.ungrab_escape(display, keycode, root)
                except Exception as error:  # noqa: BLE001 - cleanup must not raise
                    self._logger.debug(
                        "The stop key could not be let go (%s).", type(error).__name__
                    )
            try:
                api.close_display(display)
            except Exception as error:  # noqa: BLE001 - cleanup must not raise
                self._logger.debug(
                    "The X11 display could not be closed (%s).", type(error).__name__
                )

    def _press(self) -> None:
        with self._gate:
            pressed = self._pressed
        if pressed is None:
            return
        try:
            pressed()
        except Exception as error:  # noqa: BLE001 - the thread owning the key must survive
            self._logger.error(
                "Stopping the bot from the stop key failed (%s).", type(error).__name__
            )


# ---------------------------------------------------------------------------
# macOS stop key
# ---------------------------------------------------------------------------


class MacKeyApi(Protocol):
    """The macOS event tap calls behind ``MacStopKey``. ``listen`` owns the calling thread."""

    def listen(self, ready: Callable[[bool], None], pressed: Callable[[], None]) -> None: ...

    def hold(self, held: bool) -> None: ...

    def stop(self) -> None: ...


_KEY_DOWN: Final = 10
_TAP_DISABLED: Final = frozenset({0xFFFFFFFE, 0xFFFFFFFF})
_KEYCODE_FIELD: Final = 9
_SOURCE_PROCESS_FIELD: Final = 41
_ESCAPE_KEYCODE: Final = 53
# Shift, Control, Option and Command. Option+Command+Esc must still open Force Quit.
_MODIFIERS: Final = 0x20000 | 0x40000 | 0x80000 | 0x100000


class _CtypesMacKeyApi:
    """A session event tap that takes a plain Esc from the person and passes on every other key.

    The tap is off except while a bot holds the screen. It needs the Accessibility permission
    that screen sharing already asks for.
    """

    def __init__(self) -> None:
        cf: Any = _load_first_library(_COREFOUNDATION_PATHS)
        cg: Any = _load_first_library(_COREGRAPHICS_PATHS)
        self._trusted = _load_first_library(_HISERVICES_PATHS).AXIsProcessTrusted
        self._trusted.argtypes = []
        self._trusted.restype = ctypes.c_ubyte
        self._proc_pidinfo = _load_first_library(_LIBPROC_PATHS).proc_pidinfo
        self._proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        self._proc_pidinfo.restype = ctypes.c_int
        pointer = ctypes.c_void_p
        self._callback_type = ctypes.CFUNCTYPE(pointer, pointer, ctypes.c_uint32, pointer, pointer)
        for library, name, result, arguments in (
            (
                cg,
                "CGEventTapCreate",
                pointer,
                [
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_uint32,
                    ctypes.c_uint64,
                    self._callback_type,
                    pointer,
                ],
            ),
            (cg, "CGEventTapEnable", None, [pointer, ctypes.c_bool]),
            (cg, "CGEventGetIntegerValueField", ctypes.c_int64, [pointer, ctypes.c_uint32]),
            (cg, "CGEventGetFlags", ctypes.c_uint64, [pointer]),
            (cf, "CFMachPortCreateRunLoopSource", pointer, [pointer, pointer, ctypes.c_long]),
            (cf, "CFMachPortInvalidate", None, [pointer]),
            (cf, "CFRunLoopGetCurrent", pointer, []),
            (cf, "CFRunLoopAddSource", None, [pointer, pointer, pointer]),
            (cf, "CFRunLoopRun", None, []),
            (cf, "CFRunLoopStop", None, [pointer]),
            (cf, "CFRelease", None, [pointer]),
        ):
            function = getattr(library, name)
            function.argtypes = arguments
            function.restype = result
        self._cf = cf
        self._cg = cg
        self._gate = threading.Lock()
        self._tap: int | None = None
        self._loop: int | None = None
        self._held = False
        self._stopped = False

    def listen(self, ready: Callable[[bool], None], pressed: Callable[[], None]) -> None:
        # Without the permission, asking for a tap could make macOS show a prompt of its own.
        mode = _symbol_pointer(self._cf, "kCFRunLoopCommonModes")
        if not self._trusted() or mode is None:
            ready(False)
            return

        def on_event(_proxy: int, kind: int, event: int, _context: int) -> int | None:
            if kind in _TAP_DISABLED:
                # macOS turns a tap off when an answer took too long.
                self._enable()
            elif kind == _KEY_DOWN and self._is_stop(event):
                pressed()
                return None
            return event

        callback = self._callback_type(on_event)
        # The session's events, before other programs, with leave to take one out.
        tap = self._cg.CGEventTapCreate(1, 0, 0, 1 << _KEY_DOWN, callback, None)
        if not tap:
            ready(False)
            return
        source = self._cf.CFMachPortCreateRunLoopSource(None, tap, 0)
        try:
            self._cg.CGEventTapEnable(tap, False)
            loop = self._cf.CFRunLoopGetCurrent()
            self._cf.CFRunLoopAddSource(loop, source, mode)
            with self._gate:
                self._tap, self._loop = tap, loop
            ready(True)
            while not self._stopped:
                self._cf.CFRunLoopRun()
        finally:
            with self._gate:
                self._tap = self._loop = None
            self._cf.CFMachPortInvalidate(tap)
            if source:
                self._cf.CFRelease(source)
            self._cf.CFRelease(tap)

    def hold(self, held: bool) -> None:
        with self._gate:
            self._held = held
        self._enable()

    def stop(self) -> None:
        with self._gate:
            self._stopped = True
            if self._loop is not None:
                self._cf.CFRunLoopStop(self._loop)

    def _enable(self) -> None:
        with self._gate:
            if self._tap is not None:
                self._cg.CGEventTapEnable(self._tap, self._held)

    def _is_stop(self, event: int) -> bool:
        if self._cg.CGEventGetIntegerValueField(event, _KEYCODE_FIELD) != _ESCAPE_KEYCODE:
            return False
        if self._cg.CGEventGetFlags(event) & _MODIFIERS:
            return False
        source = int(self._cg.CGEventGetIntegerValueField(event, _SOURCE_PROCESS_FIELD))
        return not self._is_own_child(source)

    def _is_own_child(self, pid: int) -> bool:
        """Whether the driver sent the key, which is a bot pressing Esc in an app."""
        if not _valid_pid(pid):
            return False
        info = _ProcBsdInfo()
        size = ctypes.sizeof(info)
        filled = self._proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), size)
        return bool(filled == size and info.pbi_ppid == os.getpid())


def _default_mac_key_api() -> MacKeyApi | None:
    if sys.platform != "darwin":
        return None
    try:
        return _CtypesMacKeyApi()
    except Exception as error:  # noqa: BLE001 - fail closed when any macOS library is unavailable
        _LOGGER.debug("The macOS stop key is unavailable (%s).", type(error).__name__)
        return None


class MacStopKey:
    """Esc taken from the person's keyboard only while a bot holds the screen."""

    def __init__(
        self, logger: logging.Logger | None = None, *, api: MacKeyApi | None = None
    ) -> None:
        self._logger = logger or _LOGGER
        self._api = api if api is not None else _default_mac_key_api()
        self._pressed: Callable[[], None] | None = None
        self._works = False
        self._started = threading.Event()
        self._thread: threading.Thread | None = None
        if self._api is None:
            return
        self._thread = threading.Thread(
            target=self._listen, args=(self._api,), name="Drover stop key", daemon=True
        )
        self._thread.start()
        self._started.wait()

    @property
    def works(self) -> bool:
        return self._works

    @property
    def pressed(self) -> Callable[[], None] | None:
        return self._pressed

    @pressed.setter
    def pressed(self, stop: Callable[[], None] | None) -> None:
        self._pressed = stop

    def hold(self, held: bool) -> None:
        if self._api is not None and self._works:
            self._api.hold(held)

    def dispose(self) -> None:
        if self._api is None or self._thread is None:
            return
        self._api.stop()
        if self._thread is not threading.current_thread():
            self._thread.join(2.0)

    def _listen(self, api: MacKeyApi) -> None:
        def ready(works: bool) -> None:
            self._works = works
            self._started.set()

        try:
            api.listen(ready, self._press)
        except Exception as error:  # noqa: BLE001 - fail closed: no stop key is promised
            self._logger.info("The macOS stop key stopped (%s).", type(error).__name__)
        finally:
            self._works = False
            self._started.set()

    def _press(self) -> None:
        # macOS holds back every key until the tap answers, so the bot is stopped elsewhere.
        threading.Thread(target=self._stop_bot, name="Drover stop", daemon=True).start()

    def _stop_bot(self) -> None:
        pressed = self._pressed
        if pressed is None:
            return
        try:
            pressed()
        except Exception as error:  # noqa: BLE001 - a failed stop is logged by its kind only
            self._logger.error(
                "Stopping the bot from the stop key failed (%s).", type(error).__name__
            )


def linux_stop_key(
    *,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    api: X11Api | None = None,
) -> StopKey:
    """An X11 stop key on an X11 session, otherwise NoStopKey (Wayland is refused)."""
    values = os.environ if env is None else env
    desktop = LinuxDesktop.detect(lambda name: values.get(name))
    if desktop.session != LinuxDesktop.X11:
        return NoStopKey()
    display = values.get("DISPLAY")
    if not display:
        return NoStopKey()
    return X11StopKey(logger, display, api=api)


def macos_stop_key(
    *, logger: logging.Logger | None = None, api: MacKeyApi | None = None
) -> StopKey:
    """Esc on macOS. Without the Accessibility permission it does not work, so the card names Pause."""
    return MacStopKey(logger, api=api)


# ---------------------------------------------------------------------------
# Platform dispatch
# ---------------------------------------------------------------------------


def _closed_screen_system() -> ScreenSystem:
    return ScreenSystem(
        app_of=lambda _pid: None,
        locked=lambda: True,
        elevated=lambda _pid: True,
    )


def _chosen_system(system: str | None) -> str:
    return system if system is not None else current_system()


def screen_system(
    *,
    system: str | None = None,
    mac_api: MacApi | None = None,
    linux_api: LinuxApi | None = None,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> ScreenSystem:
    """Dispatch to the macOS or Linux ``ScreenSystem`` callbacks; unknown systems fail closed."""
    chosen = _chosen_system(system)
    if chosen == "macos":
        return macos_screen_system(api=mac_api)
    if chosen == "linux":
        return linux_screen_system(api=linux_api, env=env, logger=logger, open_bus=open_bus)
    return _closed_screen_system()


def screen_facts(
    driver_folder: str,
    has_driver: bool,
    *,
    system: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ScreenFacts:
    """POSIX screen facts read now, preserving the Wayland and no-session refusal."""
    chosen = _chosen_system(system)
    variable: Callable[[str], str | None] | None = None
    if env is not None:
        variable = lambda name: env.get(name)
    return read_screen_facts(
        system=chosen,
        driver_folder=driver_folder,
        has_driver=has_driver,
        variable=variable,
    )


def screen_probes(
    *,
    system: str | None = None,
    env: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
    open_bus: BusOpener | None = None,
) -> ScreenProbes | None:
    """The probes ``DriverScreenSource`` accepts: AT-SPI on Linux, none on macOS."""
    chosen = _chosen_system(system)
    if chosen == "linux":
        return linux_probes(env=env, logger=logger, open_bus=open_bus)
    return None


def stop_key(
    logger: logging.Logger | None = None,
    *,
    system: str | None = None,
    env: Mapping[str, str] | None = None,
    api: X11Api | None = None,
    mac_api: MacKeyApi | None = None,
) -> StopKey:
    """Dispatch to the X11 or macOS stop key; Wayland and unknown sessions get NoStopKey."""
    chosen = _chosen_system(system)
    if chosen == "linux":
        return linux_stop_key(env=env, logger=logger, api=api)
    if chosen == "macos":
        return macos_stop_key(logger=logger, api=mac_api)
    return NoStopKey()
