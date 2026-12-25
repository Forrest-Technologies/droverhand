"""Clear windows over everything on a Mac. They take no click and stay out of screen pictures."""

from __future__ import annotations

import ctypes
from typing import Any, Final

from PIL import Image

from drover.desktop_overlay.painting import Point
from drover.desktop_overlay.place import Box

_FRAMEWORKS: Final = "/System/Library/Frameworks/{0}.framework/{0}"
_ACCESSORY: Final = 1
_NONACTIVATING_PANEL: Final = 1 << 7
_BUFFERED: Final = 2
_SCREEN_SAVER_LEVEL: Final = 1000
# On every space, still while spaces change, next to full screen apps, and never in a window cycle.
_EVERYWHERE: Final = 1 << 0 | 1 << 4 | 1 << 6 | 1 << 8
_NO_ANIMATION: Final = 2
_PREMULTIPLIED_LAST: Final = 1


class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _CGSize(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _CGRect(ctypes.Structure):
    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


class MacCanvas:
    def __init__(self) -> None:
        handle, number, real = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_double
        size = ctypes.c_size_t
        ctypes.CDLL(_FRAMEWORKS.format("AppKit"))
        ctypes.CDLL(_FRAMEWORKS.format("QuartzCore"))
        self._objc: Any = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        self._cg: Any = ctypes.CDLL(_FRAMEWORKS.format("CoreGraphics"))
        self._cf: Any = ctypes.CDLL(_FRAMEWORKS.format("CoreFoundation"))
        for library, name, result, arguments in (
            (self._objc, "objc_getClass", handle, (ctypes.c_char_p,)),
            (self._objc, "sel_registerName", handle, (ctypes.c_char_p,)),
            (self._objc, "objc_autoreleasePoolPush", handle, ()),
            (self._objc, "objc_autoreleasePoolPop", None, (handle,)),
            (self._cg, "CGMainDisplayID", number, ()),
            (self._cg, "CGDisplayBounds", _CGRect, (number,)),
            (
                self._cg,
                "CGGetDisplaysWithPoint",
                ctypes.c_int32,
                (_CGPoint, number, ctypes.POINTER(number), ctypes.POINTER(number)),
            ),
            (self._cg, "CGDisplayCopyDisplayMode", handle, (number,)),
            (self._cg, "CGDisplayModeGetWidth", size, (handle,)),
            (self._cg, "CGDisplayModeGetPixelWidth", size, (handle,)),
            (self._cg, "CGDisplayModeRelease", None, (handle,)),
            (self._cg, "CGColorSpaceCreateDeviceRGB", handle, ()),
            (self._cg, "CGDataProviderCreateWithCFData", handle, (handle,)),
            (self._cg, "CGDataProviderRelease", None, (handle,)),
            (self._cg, "CGImageRelease", None, (handle,)),
            (
                self._cg,
                "CGImageCreate",
                handle,
                (size, size, size, size, size, handle, number, handle, handle)
                + (ctypes.c_bool, ctypes.c_int32),
            ),
            (self._cf, "CFDataCreate", handle, (handle, ctypes.c_char_p, ctypes.c_long)),
            (self._cf, "CFRelease", None, (handle,)),
            (
                self._cf,
                "CFRunLoopRunInMode",
                ctypes.c_int32,
                (handle, real, ctypes.c_bool),
            ),
        ):
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments
        self._mode = ctypes.c_void_p.in_dll(self._cf, "kCFRunLoopDefaultMode")
        self._colors = self._cg.CGColorSpaceCreateDeviceRGB()
        self._windows: dict[str, tuple[int, float]] = {}
        self._hidden = False
        pool = self._objc.objc_autoreleasePoolPush()
        self._app = self._send(self._class("NSApplication"), "sharedApplication")
        if not self._app:
            raise OSError("There is no screen to draw on.")
        self._send(self._app, "setActivationPolicy:", _ACCESSORY, kinds=(ctypes.c_long,))
        workspace = self._send(self._class("NSWorkspace"), "sharedWorkspace")
        self.reduced_motion = bool(
            self._send(workspace, "accessibilityDisplayShouldReduceMotion", result=ctypes.c_bool)
        )
        self._objc.objc_autoreleasePoolPop(pool)

    def area(self, at: Point) -> Box:
        bounds = self._cg.CGDisplayBounds(self._display(at))
        return Box(bounds.origin.x, bounds.origin.y, bounds.size.width, bounds.size.height)

    def scale(self, at: Point) -> tuple[float, float]:
        mode = self._cg.CGDisplayCopyDisplayMode(self._display(at))
        if not mode:
            return 1, 1
        wide = self._cg.CGDisplayModeGetPixelWidth(mode) / self._cg.CGDisplayModeGetWidth(mode)
        self._cg.CGDisplayModeRelease(mode)
        return wide, wide

    def put(self, key: str, image: Image.Image, at: Point, scale: float) -> None:
        pool = self._objc.objc_autoreleasePoolPush()
        try:
            width, height = image.width / scale, image.height / scale
            known = self._windows.get(key)
            window = known[0] if known else self._open()
            self._windows[key] = window, height
            frame = self._frame(at, width, height)
            self._send(window, "setFrame:display:", frame, False, kinds=(_CGRect, ctypes.c_bool))
            view = self._send(window, "contentView")
            layer = self._send(view, "layer")
            picture = self._picture(image)
            self._send(layer, "setContentsScale:", scale, kinds=(ctypes.c_double,))
            self._send(layer, "setContents:", picture, kinds=(ctypes.c_void_p,))
            self._cg.CGImageRelease(picture)
            self.fade(key, 1)
            if not self._hidden:
                self._send(window, "orderFrontRegardless")
        finally:
            self._objc.objc_autoreleasePoolPop(pool)

    def move(self, key: str, at: Point) -> None:
        window, height = self._windows[key]
        corner = self._frame(at, 0, height).origin
        self._send(window, "setFrameOrigin:", corner, kinds=(_CGPoint,))

    def fade(self, key: str, alpha: float) -> None:
        self._send(self._windows[key][0], "setAlphaValue:", alpha, kinds=(ctypes.c_double,))

    def drop(self, key: str) -> None:
        window, _ = self._windows.pop(key)
        pool = self._objc.objc_autoreleasePoolPush()
        self._send(window, "orderOut:", None, kinds=(ctypes.c_void_p,))
        self._send(window, "close")
        self._send(window, "release")
        self._objc.objc_autoreleasePoolPop(pool)

    def hide(self, hidden: bool) -> None:
        self._hidden = hidden
        for window, _ in self._windows.values():
            if hidden:
                self._send(window, "orderOut:", None, kinds=(ctypes.c_void_p,))
            else:
                self._send(window, "orderFrontRegardless")

    def pump(self) -> None:
        pool = self._objc.objc_autoreleasePoolPush()
        self._send(self._class("CATransaction"), "flush")
        self._cf.CFRunLoopRunInMode(self._mode, 0.0, False)
        self._objc.objc_autoreleasePoolPop(pool)

    def _open(self) -> int:
        window = self._send(
            self._send(self._class("NSPanel"), "alloc"),
            "initWithContentRect:styleMask:backing:defer:",
            _CGRect(),
            _NONACTIVATING_PANEL,
            _BUFFERED,
            False,
            kinds=(_CGRect, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_bool),
        )
        if not window:
            raise OSError("There is no screen to draw on.")
        clear = self._send(self._class("NSColor"), "clearColor")
        self._send(window, "setBackgroundColor:", clear, kinds=(ctypes.c_void_p,))
        for name, value in (
            ("setReleasedWhenClosed:", False),
            ("setOpaque:", False),
            ("setHasShadow:", False),
            ("setHidesOnDeactivate:", False),
            ("setIgnoresMouseEvents:", True),
        ):
            self._send(window, name, value, kinds=(ctypes.c_bool,))
        for name, number in (
            ("setLevel:", _SCREEN_SAVER_LEVEL),
            ("setCollectionBehavior:", _EVERYWHERE),
            ("setAnimationBehavior:", _NO_ANIMATION),
            # Older versions of macOS leave such a window out of pictures of the screen.
            ("setSharingType:", 0),
        ):
            self._send(window, name, number, kinds=(ctypes.c_long,))
        view = self._send(window, "contentView")
        self._send(view, "setWantsLayer:", True, kinds=(ctypes.c_bool,))
        return int(window)

    def _picture(self, image: Image.Image) -> int:
        pixels = image.convert("RGBa").tobytes()
        data = self._cf.CFDataCreate(None, pixels, len(pixels))
        provider = self._cg.CGDataProviderCreateWithCFData(data)
        self._cf.CFRelease(data)
        picture = self._cg.CGImageCreate(
            image.width,
            image.height,
            8,
            32,
            4 * image.width,
            self._colors,
            _PREMULTIPLIED_LAST,
            provider,
            None,
            True,
            0,
        )
        self._cg.CGDataProviderRelease(provider)
        return int(picture or 0)

    def _frame(self, at: Point, width: float, height: float) -> _CGRect:
        """AppKit counts from the bottom of the first display, and everything else from its top."""
        main = self._cg.CGDisplayBounds(self._cg.CGMainDisplayID())
        return _CGRect(_CGPoint(at[0], main.size.height - at[1] - height), _CGSize(width, height))

    def _display(self, at: Point) -> int:
        found, count = ctypes.c_uint32(), ctypes.c_uint32()
        self._cg.CGGetDisplaysWithPoint(_CGPoint(*at), 1, found, count)
        return found.value if count.value else int(self._cg.CGMainDisplayID())

    def _class(self, name: str) -> int:
        return int(self._objc.objc_getClass(name.encode()) or 0)

    def _send(
        self,
        target: int | None,
        name: str,
        *values: object,
        kinds: tuple[Any, ...] = (),
        result: Any = ctypes.c_void_p,
    ) -> Any:
        kind = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, *kinds)
        call = kind(("objc_msgSend", self._objc))
        return call(target, self._objc.sel_registerName(name.encode()), *values)
