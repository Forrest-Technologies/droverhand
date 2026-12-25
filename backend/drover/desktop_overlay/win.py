"""Clear windows over everything on Windows. They take no click and stay out of screen pictures."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Any, Final

from PIL import Image

from drover.desktop_overlay.painting import Point
from drover.desktop_overlay.place import Box

_CLASS: Final = "DroverHandPointer"
# Layered, clicks go through, not in the taskbar, never active, above the other windows.
_STYLE: Final = 0x80000 | 0x20 | 0x80 | 0x8000000 | 0x8
_POPUP: Final = 0x80000000
_TOPMOST: Final = -1
# No size, no move, no activation, no owner change.
_KEEP: Final = 0x1 | 0x2 | 0x10 | 0x200
_SHOW: Final = 0x40
_HIDE: Final = 0x80
_OUT_OF_PICTURES: Final = 0x11
_ULW_ALPHA: Final = 2
_NEAREST: Final = 2
_PER_MONITOR: Final = -4
_ANIMATIONS: Final = 0x1042
_REMOVE: Final = 1


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int32) for name in ("left", "top", "right", "bottom")]


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", ctypes.c_uint32),
        ("whole", _Rect),
        ("work", _Rect),
        ("flags", ctypes.c_uint32),
    ]


class _Blend(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ubyte) for name in ("op", "flags", "alpha", "format")]


class _Bitmap(ctypes.Structure):
    """BITMAPINFOHEADER"""

    _fields_ = [
        ("size", ctypes.c_uint32),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("planes", ctypes.c_uint16),
        ("bits", ctypes.c_uint16),
        ("rest", ctypes.c_uint32 * 6),
    ]


class _Class(ctypes.Structure):
    """WNDCLASSW"""

    _fields_ = [
        ("style", ctypes.c_uint32),
        ("procedure", ctypes.c_void_p),
        ("class_extra", ctypes.c_int32),
        ("window_extra", ctypes.c_int32),
        ("instance", ctypes.c_void_p),
        ("icon", ctypes.c_void_p),
        ("cursor", ctypes.c_void_p),
        ("background", ctypes.c_void_p),
        ("menu", ctypes.c_wchar_p),
        ("name", ctypes.c_wchar_p),
    ]


@dataclass(slots=True)
class _Window:
    handle: int
    size: _Point
    at: _Point
    memory: int = 0
    bitmap: int = 0
    alpha: int = 255


class WindowsCanvas:
    def __init__(self) -> None:
        loader: Any = getattr(ctypes, "WinDLL", None)
        if loader is None:
            raise OSError("Win32 is not available on this system.")
        self._user: Any = loader("user32", use_last_error=True)
        self._gdi: Any = loader("gdi32", use_last_error=True)
        self._monitors: Any = loader("shcore", use_last_error=True)
        handle, whole, number = ctypes.c_void_p, ctypes.c_int32, ctypes.c_uint32
        for library, name, result, arguments in (
            (self._user, "SetThreadDpiAwarenessContext", handle, (handle,)),
            (self._user, "RegisterClassW", ctypes.c_uint16, (handle,)),
            (
                self._user,
                "CreateWindowExW",
                handle,
                (number, ctypes.c_wchar_p, ctypes.c_wchar_p, number, whole, whole, whole, whole)
                + (handle, handle, handle, handle),
            ),
            (self._user, "DestroyWindow", whole, (handle,)),
            (self._user, "SetWindowDisplayAffinity", whole, (handle, number)),
            (
                self._user,
                "SetWindowPos",
                whole,
                (handle, handle, whole, whole, whole, whole, number),
            ),
            (
                self._user,
                "UpdateLayeredWindow",
                whole,
                (handle, handle, handle, handle, handle, handle, number, handle, number),
            ),
            (self._user, "GetDC", handle, (handle,)),
            (self._user, "ReleaseDC", whole, (handle, handle)),
            (self._user, "MonitorFromPoint", handle, (_Point, number)),
            (self._user, "GetMonitorInfoW", whole, (handle, handle)),
            (self._user, "SystemParametersInfoW", whole, (number, number, handle, number)),
            (self._user, "PeekMessageW", whole, (handle, handle, number, number, number)),
            (self._user, "DispatchMessageW", ctypes.c_ssize_t, (handle,)),
            (self._gdi, "CreateCompatibleDC", handle, (handle,)),
            (
                self._gdi,
                "CreateDIBSection",
                handle,
                (handle, handle, number, handle, handle, number),
            ),
            (self._gdi, "SelectObject", handle, (handle, handle)),
            (self._gdi, "DeleteDC", whole, (handle,)),
            (self._gdi, "DeleteObject", whole, (handle,)),
            (
                self._monitors,
                "GetDpiForMonitor",
                ctypes.c_long,
                (handle, whole, handle, handle),
            ),
        ):
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments
        # The screen driver gives real pixels, also on a display with a scale of its own.
        self._user.SetThreadDpiAwarenessContext(_PER_MONITOR)
        procedure = ctypes.cast(self._user.DefWindowProcW, ctypes.c_void_p)
        self._class = _Class(procedure=procedure, name=_CLASS)
        if not self._user.RegisterClassW(ctypes.byref(self._class)):
            raise OSError("Windows could not prepare the pointer.")
        self._windows: dict[str, _Window] = {}
        self._hidden = False
        moves = ctypes.c_int32(1)
        self._user.SystemParametersInfoW(_ANIMATIONS, 0, ctypes.byref(moves), 0)
        self.reduced_motion = not moves.value

    def area(self, at: Point) -> Box:
        info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
        self._user.GetMonitorInfoW(self._monitor(at), ctypes.byref(info))
        work = info.work
        return Box(work.left, work.top, work.right - work.left, work.bottom - work.top)

    def scale(self, at: Point) -> tuple[float, float]:
        across, down = ctypes.c_uint32(96), ctypes.c_uint32(96)
        self._monitors.GetDpiForMonitor(
            self._monitor(at), 0, ctypes.byref(across), ctypes.byref(down)
        )
        return 1, across.value / 96

    def put(self, key: str, image: Image.Image, at: Point, scale: float) -> None:
        del scale
        window = self._windows.get(key)
        if window is None:
            made = self._user.CreateWindowExW(
                _STYLE, _CLASS, None, _POPUP, 0, 0, 0, 0, None, None, None, None
            )
            if not made:
                raise OSError("Windows could not show the pointer.")
            # Windows before 10 version 2004 does not know this, and then only pictures of the whole
            # screen could show it. Those are taken while it is hidden.
            self._user.SetWindowDisplayAffinity(made, _OUT_OF_PICTURES)
            window = self._windows[key] = _Window(made, _Point(), _Point())
        self._free(window)
        header = _Bitmap(ctypes.sizeof(_Bitmap), image.width, -image.height, 1, 32)
        screen = self._user.GetDC(None)
        try:
            window.memory = self._gdi.CreateCompatibleDC(screen)
            pixels = ctypes.c_void_p()
            window.bitmap = self._gdi.CreateDIBSection(
                screen, ctypes.byref(header), 0, ctypes.byref(pixels), None, 0
            )
        finally:
            self._user.ReleaseDC(None, screen)
        if not window.memory or not window.bitmap or not pixels.value:
            raise OSError("Windows could not draw the pointer.")
        content = image.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(pixels, content, len(content))
        self._gdi.SelectObject(window.memory, window.bitmap)
        window.size = _Point(image.width, image.height)
        window.at = _Point(round(at[0]), round(at[1]))
        window.alpha = 255
        self._draw(window)
        if not self._hidden:
            self._raise(window)

    def move(self, key: str, at: Point) -> None:
        window = self._windows[key]
        window.at = _Point(round(at[0]), round(at[1]))
        self._draw(window)

    def fade(self, key: str, alpha: float) -> None:
        window = self._windows[key]
        window.alpha = round(max(0.0, min(1.0, alpha)) * 255)
        self._draw(window)

    def drop(self, key: str) -> None:
        window = self._windows.pop(key)
        self._user.DestroyWindow(window.handle)
        self._free(window)

    def hide(self, hidden: bool) -> None:
        self._hidden = hidden
        for window in self._windows.values():
            if hidden:
                self._user.SetWindowPos(window.handle, None, 0, 0, 0, 0, _KEEP | _HIDE | 0x4)
            else:
                self._raise(window)

    def pump(self) -> None:
        # Longer than MSG on every system.
        message = (ctypes.c_size_t * 8)()
        while self._user.PeekMessageW(ctypes.byref(message), None, 0, 0, _REMOVE):
            self._user.DispatchMessageW(ctypes.byref(message))

    def _raise(self, window: _Window) -> None:
        self._user.SetWindowPos(window.handle, _TOPMOST, 0, 0, 0, 0, _KEEP | _SHOW)

    def _draw(self, window: _Window) -> None:
        corner, blend = _Point(), _Blend(0, 0, window.alpha, 1)
        self._user.UpdateLayeredWindow(
            window.handle,
            None,
            ctypes.byref(window.at),
            ctypes.byref(window.size),
            window.memory,
            ctypes.byref(corner),
            0,
            ctypes.byref(blend),
            _ULW_ALPHA,
        )

    def _free(self, window: _Window) -> None:
        if window.memory:
            self._gdi.DeleteDC(window.memory)
        if window.bitmap:
            self._gdi.DeleteObject(window.bitmap)
        window.memory = window.bitmap = 0

    def _monitor(self, at: Point) -> Any:
        return self._user.MonitorFromPoint(_Point(round(at[0]), round(at[1])), _NEAREST)
