"""Windows platform callbacks for the desktop screen driver host.

Windows pieces of the ``dotnet-final`` reference: ``ScreenPlatform.cs`` (session and
locked or secure desktop checks, elevation), ``LocalProcess.ProgramOf`` (app identity) and
``WindowsStopKey`` (``RegisterHotKey`` for Esc on a thread of its own). Win32 calls sit
behind small protocols so tests script them. Every unreadable or failed answer fails
closed: no app name, locked, elevated, no interactive session and no stop key.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any, Protocol

from drover.desktop_screen.checks import (
    ScreenFacts,
    ScreenReadiness,
    ScreenReport,
    current_version,
    lock_check,
    screen_platform_report,
)
from drover.desktop_screen.driver_screen import ScreenSystem

_LOGGER = logging.getLogger(__name__)

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_DESKTOP_READOBJECTS = 0x0001
_MAX_PID = 2_147_483_647
_MAX_SESSION = 0xFFFFFFFF
_IMAGE_PATH_CHARACTERS = 32_768

HOTKEY_ID = 0x4452
MOD_NOREPEAT = 0x4000
VK_ESCAPE = 0x1B
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
GUI_IN_MENU = 0x4
MESSAGE_HOLD = 0x8001
MESSAGE_LET_GO = 0x8002


class Win32Api(Protocol):
    """The Win32 calls the screen callbacks make, one method for each."""

    def open_process(self, access: int, inherit: bool, pid: int) -> int | None: ...

    def close_handle(self, handle: int) -> None: ...

    def process_image_path(self, process: int) -> str | None: ...

    def current_process(self) -> int: ...

    def open_process_token(self, process: int, access: int) -> int | None: ...

    def token_is_elevated(self, token: int) -> bool | None: ...

    def open_input_desktop(self, flags: int, inherit: bool, access: int) -> int | None: ...

    def close_desktop(self, desktop: int) -> None: ...

    def current_process_id(self) -> int: ...

    def process_session_id(self, pid: int) -> int | None: ...

    def window_thread(self, window: int) -> int: ...

    def thread_flags(self, thread: int) -> int | None: ...


class StopKeyApi(Protocol):
    """The Win32 hot-key and thread-message calls of the stop key, one method for each."""

    def current_thread_id(self) -> int: ...

    def register_hot_key(self, window: int, hotkey_id: int, modifiers: int, key: int) -> bool: ...

    def unregister_hot_key(self, window: int, hotkey_id: int) -> bool: ...

    def create_queue(self) -> None: ...

    def next_message(self) -> tuple[int, int] | None: ...

    def post_thread_message(self, thread_id: int, message: int) -> bool: ...


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int32) for name in ("left", "top", "right", "bottom")]


class _ThreadInfo(ctypes.Structure):
    """GUITHREADINFO"""

    _fields_ = [
        ("size", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("windows", ctypes.c_void_p * 6),
        ("caret", _Rect),
    ]


class _Message(ctypes.Structure):
    _fields_ = [
        ("window", ctypes.c_void_p),
        ("message", ctypes.c_uint32),
        ("w_param", ctypes.c_size_t),
        ("l_param", ctypes.c_ssize_t),
        ("time", ctypes.c_uint32),
        ("point", _Point),
    ]


def _load_dll(name: str) -> Any:
    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        raise OSError("Win32 is not available on this system.")
    return loader(name, use_last_error=True)


class _CtypesWin32:
    def __init__(self) -> None:
        kernel32: Any = _load_dll("kernel32")
        advapi32: Any = _load_dll("advapi32")
        user32: Any = _load_dll("user32")

        self._open_process = kernel32.OpenProcess
        self._open_process.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        self._open_process.restype = ctypes.c_void_p

        self._close_handle = kernel32.CloseHandle
        self._close_handle.argtypes = [ctypes.c_void_p]
        self._close_handle.restype = ctypes.c_int

        self._query_image = kernel32.QueryFullProcessImageNameW
        self._query_image.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._query_image.restype = ctypes.c_int

        self._current_process = kernel32.GetCurrentProcess
        self._current_process.argtypes = []
        self._current_process.restype = ctypes.c_void_p

        self._get_current_process_id = kernel32.GetCurrentProcessId
        self._get_current_process_id.argtypes = []
        self._get_current_process_id.restype = ctypes.c_uint32

        self._process_id_to_session_id = kernel32.ProcessIdToSessionId
        self._process_id_to_session_id.argtypes = [
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._process_id_to_session_id.restype = ctypes.c_int

        self._open_process_token = advapi32.OpenProcessToken
        self._open_process_token.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self._open_process_token.restype = ctypes.c_int

        self._get_token_information = advapi32.GetTokenInformation
        self._get_token_information.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._get_token_information.restype = ctypes.c_int

        self._open_input_desktop = user32.OpenInputDesktop
        self._open_input_desktop.argtypes = [
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_uint32,
        ]
        self._open_input_desktop.restype = ctypes.c_void_p

        self._close_desktop = user32.CloseDesktop
        self._close_desktop.argtypes = [ctypes.c_void_p]
        self._close_desktop.restype = ctypes.c_int

        self._window_thread = user32.GetWindowThreadProcessId
        self._window_thread.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        self._window_thread.restype = ctypes.c_uint32

        self._thread_info = user32.GetGUIThreadInfo
        self._thread_info.argtypes = [ctypes.c_uint32, ctypes.POINTER(_ThreadInfo)]
        self._thread_info.restype = ctypes.c_int

    def open_process(self, access: int, inherit: bool, pid: int) -> int | None:
        handle = self._open_process(access, 1 if inherit else 0, pid)
        return int(handle) if handle else None

    def close_handle(self, handle: int) -> None:
        self._close_handle(handle)

    def process_image_path(self, process: int) -> str | None:
        size = ctypes.c_uint32(_IMAGE_PATH_CHARACTERS)
        buffer = ctypes.create_unicode_buffer(_IMAGE_PATH_CHARACTERS)
        if not self._query_image(process, 0, buffer, ctypes.byref(size)):
            return None
        return str(buffer.value) if buffer.value else None

    def current_process(self) -> int:
        handle = self._current_process()
        return int(handle) if handle is not None else 0

    def open_process_token(self, process: int, access: int) -> int | None:
        token = ctypes.c_void_p()
        if not self._open_process_token(process, access, ctypes.byref(token)):
            return None
        return int(token.value) if token.value else None

    def token_is_elevated(self, token: int) -> bool | None:
        elevated = ctypes.c_uint32(0)
        needed = ctypes.c_uint32(0)
        ok = self._get_token_information(
            token,
            _TOKEN_ELEVATION,
            ctypes.cast(ctypes.pointer(elevated), ctypes.c_void_p),
            ctypes.sizeof(elevated),
            ctypes.byref(needed),
        )
        if not ok:
            return None
        return elevated.value != 0

    def open_input_desktop(self, flags: int, inherit: bool, access: int) -> int | None:
        desktop = self._open_input_desktop(flags, 1 if inherit else 0, access)
        return int(desktop) if desktop else None

    def close_desktop(self, desktop: int) -> None:
        self._close_desktop(desktop)

    def current_process_id(self) -> int:
        return int(self._get_current_process_id())

    def process_session_id(self, pid: int) -> int | None:
        session = ctypes.c_uint32(0)
        if not self._process_id_to_session_id(pid, ctypes.byref(session)):
            return None
        return int(session.value)

    def window_thread(self, window: int) -> int:
        return int(self._window_thread(window, None))

    def thread_flags(self, thread: int) -> int | None:
        info = _ThreadInfo(size=ctypes.sizeof(_ThreadInfo))
        return int(info.flags) if self._thread_info(thread, ctypes.byref(info)) else None


class _CtypesStopKeyApi:
    def __init__(self) -> None:
        kernel32: Any = _load_dll("kernel32")
        user32: Any = _load_dll("user32")

        self._get_current_thread_id = kernel32.GetCurrentThreadId
        self._get_current_thread_id.argtypes = []
        self._get_current_thread_id.restype = ctypes.c_uint32

        self._register_hot_key = user32.RegisterHotKey
        self._register_hot_key.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.c_uint32,
        ]
        self._register_hot_key.restype = ctypes.c_int

        self._unregister_hot_key = user32.UnregisterHotKey
        self._unregister_hot_key.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._unregister_hot_key.restype = ctypes.c_int

        self._peek_message = user32.PeekMessageW
        self._peek_message.argtypes = [
            ctypes.POINTER(_Message),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_uint32,
        ]
        self._peek_message.restype = ctypes.c_int

        self._get_message = user32.GetMessageW
        self._get_message.argtypes = [
            ctypes.POINTER(_Message),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
        ]
        self._get_message.restype = ctypes.c_int

        self._post_thread_message = user32.PostThreadMessageW
        self._post_thread_message.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        self._post_thread_message.restype = ctypes.c_int

    def current_thread_id(self) -> int:
        return int(self._get_current_thread_id())

    def register_hot_key(self, window: int, hotkey_id: int, modifiers: int, key: int) -> bool:
        return bool(self._register_hot_key(window, hotkey_id, modifiers, key))

    def unregister_hot_key(self, window: int, hotkey_id: int) -> bool:
        return bool(self._unregister_hot_key(window, hotkey_id))

    def create_queue(self) -> None:
        message = _Message()
        self._peek_message(ctypes.byref(message), None, 0, 0, 0)

    def next_message(self) -> tuple[int, int] | None:
        message = _Message()
        if self._get_message(ctypes.byref(message), None, 0, 0) <= 0:
            return None
        return int(message.message), int(message.w_param)

    def post_thread_message(self, thread_id: int, message: int) -> bool:
        return bool(self._post_thread_message(thread_id, message, 0, 0))


def _default_api() -> Win32Api | None:
    if sys.platform != "win32":
        return None
    try:
        return _CtypesWin32()
    except Exception as error:  # noqa: BLE001 - Win32 load boundary
        # Fail closed: any loader or signature failure leaves the probes unavailable.
        _LOGGER.debug("Win32 screen probes are unavailable (%s).", type(error).__name__)
        return None


def _default_stop_key_api() -> StopKeyApi | None:
    if sys.platform != "win32":
        return None
    try:
        return _CtypesStopKeyApi()
    except Exception as error:  # noqa: BLE001 - Win32 load boundary
        # Fail closed: no stop key is promised when Win32 cannot be loaded.
        _LOGGER.debug("The Windows stop key is unavailable (%s).", type(error).__name__)
        return None


def _valid_pid(pid: int) -> bool:
    return isinstance(pid, int) and not isinstance(pid, bool) and 0 < pid <= _MAX_PID


def _program_name(path: str) -> str | None:
    name = path.replace("/", "\\").rsplit("\\", 1)[-1]
    if name.casefold().endswith(".exe"):
        name = name[:-4]
    if not name or not name.strip():
        return None
    if any(ord(character) < 32 or ord(character) == 127 for character in name):
        return None
    return name


def program_of(pid: int, *, api: Win32Api | None = None) -> str | None:
    """The program name for a process, without its folder or ``.exe``; None if unknown."""
    if not _valid_pid(pid):
        return None
    backend = api if api is not None else _default_api()
    if backend is None:
        return None
    try:
        process = backend.open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if process is None:
            return None
        try:
            path = backend.process_image_path(process)
        finally:
            backend.close_handle(process)
        if path is None:
            return None
        return _program_name(path)
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Fail closed: any Win32 failure means the app of the window is unknown.
        return None


def is_locked(*, api: Win32Api | None = None) -> bool:
    """True when the input desktop is unreachable: locked, secure desktop, or unknown."""
    backend = api if api is not None else _default_api()
    if backend is None:
        return True
    try:
        desktop = backend.open_input_desktop(0, False, _DESKTOP_READOBJECTS)
        if desktop is None:
            return True
        try:
            return False
        finally:
            backend.close_desktop(desktop)
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Fail closed: an unreadable input desktop counts as locked.
        return True


def _token_elevated(backend: Win32Api, process: int) -> bool | None:
    try:
        token = backend.open_process_token(process, _TOKEN_QUERY)
        if token is None:
            return None
        try:
            return backend.token_is_elevated(token)
        finally:
            backend.close_handle(token)
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Fail closed: an unreadable token is an unknown elevation state.
        return None


def is_elevated(pid: int, *, api: Win32Api | None = None) -> bool:
    """True when the program runs as administrator while this app does not, or is unknown."""
    backend = api if api is not None else _default_api()
    if backend is None or not _valid_pid(pid):
        return True
    try:
        self_elevated = _token_elevated(backend, backend.current_process())
        if self_elevated is True:
            return False
        if self_elevated is not False:
            return True
        process = backend.open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if process is None:
            return True
        try:
            elevated = _token_elevated(backend, process)
        finally:
            backend.close_handle(process)
        return elevated is not False
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Fail closed: an unreadable process counts as elevated.
        return True


def in_menu(window: int, *, api: Win32Api) -> bool:
    """Whether a menu that Windows draws has the keyboard of the program of this window."""
    try:
        thread = api.window_thread(window)
        # Thread 0 would mean the window in front, whichever that is.
        flags = api.thread_flags(thread) if thread else None
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Without an answer the menus count as drawn by the program itself.
        return False
    return flags is not None and bool(flags & GUI_IN_MENU)


def current_session(*, api: Win32Api | None = None) -> int | None:
    """The Windows session id of this process; None when Windows will not say."""
    backend = api if api is not None else _default_api()
    if backend is None:
        return None
    try:
        pid = backend.current_process_id()
        if not _valid_pid(pid):
            return None
        session = backend.process_session_id(pid)
        if session is None or not 0 <= session <= _MAX_SESSION:
            return None
        return session
    except Exception:  # noqa: BLE001 - Win32 boundary fails closed
        # Fail closed: no answer becomes session 0, which has no desktop.
        return None


def screen_facts(
    driver_folder: str,
    has_driver: bool,
    *,
    api: Win32Api | None = None,
) -> ScreenFacts:
    """Windows screen facts read now, with an unreadable session treated as session 0."""
    session = current_session(api=api)
    return ScreenFacts(
        "windows",
        0 if session is None else session,
        driver_folder,
        has_driver,
        current_version(),
    )


def screen_setup(
    driver_folder: str, has_driver: bool, *, api: Win32Api | None = None
) -> ScreenReport:
    """What a person sees before they share the screen. It asks and changes nothing."""
    report = screen_platform_report(screen_facts(driver_folder, has_driver, api=api))
    if report.readiness is not ScreenReadiness.READY:
        return report
    return ScreenReport((*report.checks, lock_check(is_locked(api=api))))


def screen_system(api: Win32Api | None = None) -> ScreenSystem:
    """The Windows callbacks for ``ScreenSystem``, failing closed when Win32 is unavailable."""
    backend = api if api is not None else _default_api()
    if backend is None:
        return ScreenSystem(
            app_of=lambda _pid: None,
            locked=lambda: True,
            elevated=lambda _pid: True,
            is_windows=True,
        )
    return ScreenSystem(
        app_of=lambda pid: program_of(pid, api=backend),
        locked=lambda: is_locked(api=backend),
        elevated=lambda pid: is_elevated(pid, api=backend),
        is_windows=True,
        in_menu=lambda window: in_menu(window, api=backend),
    )


class WindowsStopKey:
    """Esc registered with Windows only while a bot holds the screen.

    A thread of its own owns the ``RegisterHotKey`` registration and message queue, as
    ``WindowsStopKey`` in ``dotnet-final`` does. The key is probed once at construction
    and let go at once; it is registered on hold and let go when the hold ends.
    """

    def __init__(
        self,
        logger: logging.Logger | None = None,
        *,
        api: StopKeyApi | None = None,
    ) -> None:
        self._logger = logger or _LOGGER
        self._api = api if api is not None else _default_stop_key_api()
        self._gate = threading.Lock()
        self._pressed: Callable[[], None] | None = None
        self._works = False
        self._thread_id: int | None = None
        self._disposed = False
        self._started = threading.Event()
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
            if self._disposed or not self._works or self._thread_id is None:
                return
            api = self._api
            thread_id = self._thread_id
        if api is None:
            return
        message = MESSAGE_HOLD if held else MESSAGE_LET_GO
        try:
            api.post_thread_message(thread_id, message)
        except Exception as error:  # noqa: BLE001 - stop key thread must survive
            self._logger.debug(
                "The stop key could not be told to change (%s).", type(error).__name__
            )

    def dispose(self) -> None:
        with self._gate:
            if self._disposed:
                return
            self._disposed = True
            api = self._api
            thread_id = self._thread_id
            thread = self._thread
        if api is not None and thread_id is not None:
            try:
                api.post_thread_message(thread_id, WM_QUIT)
            except Exception as error:  # noqa: BLE001 - disposal keeps going
                self._logger.debug(
                    "The stop key could not be told to stop (%s).", type(error).__name__
                )
        if thread is not None and thread is not threading.current_thread():
            thread.join(2.0)

    def _listen(self) -> None:
        api = self._api
        if api is None:
            self._started.set()
            return
        ready = False
        registered = False
        try:
            thread_id = api.current_thread_id()
            with self._gate:
                self._thread_id = thread_id
            works = api.register_hot_key(0, HOTKEY_ID, MOD_NOREPEAT, VK_ESCAPE)
            if works:
                api.unregister_hot_key(0, HOTKEY_ID)
            else:
                self._logger.info(
                    "Windows did not let Esc be registered as the stop key, so the card "
                    "names Pause only."
                )
            with self._gate:
                self._works = works
            api.create_queue()
            ready = True
        except Exception as error:  # noqa: BLE001 - probe boundary fails closed
            # Fail closed: no stop key is promised when the probe fails.
            with self._gate:
                self._works = False
            self._logger.info(
                "Windows did not let Esc be registered as the stop key, so the card "
                "names Pause only (%s).",
                type(error).__name__,
            )
        finally:
            self._started.set()
        if not ready:
            return
        try:
            while True:
                message = api.next_message()
                if message is None:
                    break
                kind, w_param = message
                if kind == MESSAGE_HOLD and not registered:
                    registered = api.register_hot_key(0, HOTKEY_ID, MOD_NOREPEAT, VK_ESCAPE)
                elif kind == MESSAGE_LET_GO and registered:
                    api.unregister_hot_key(0, HOTKEY_ID)
                    registered = False
                elif kind == WM_HOTKEY and registered and w_param == HOTKEY_ID:
                    self._press()
        except Exception as error:  # noqa: BLE001 - listener thread must survive
            # The key's own thread logs the kind of failure and lets go safely.
            self._logger.info("The stop key listener stopped (%s).", type(error).__name__)
        finally:
            if registered:
                try:
                    api.unregister_hot_key(0, HOTKEY_ID)
                except Exception as error:  # noqa: BLE001 - disposal keeps going
                    self._logger.debug(
                        "The stop key could not be let go (%s).", type(error).__name__
                    )

    def _press(self) -> None:
        with self._gate:
            pressed = self._pressed
        if pressed is None:
            return
        try:
            pressed()
        except Exception as error:  # noqa: BLE001 - key thread must outlive stop
            # The thread that owns the key must outlive whatever the stop does.
            self._logger.error(
                "Stopping the bot from the stop key failed (%s).", type(error).__name__
            )
