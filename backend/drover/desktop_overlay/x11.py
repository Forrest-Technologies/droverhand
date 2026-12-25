"""Clear windows over everything on Linux with X11. A click goes to what is under them."""

from __future__ import annotations

import ctypes
import subprocess
from dataclasses import dataclass
from typing import Any, Final

from PIL import Image

from drover.desktop_overlay.painting import Point
from drover.desktop_overlay.place import Box

_TRUE_COLOR: Final = 4
_INPUT_OUTPUT: Final = 1
_Z_PIXMAP: Final = 2
_SHAPE_BOUNDING: Final = 0
_SHAPE_INPUT: Final = 2
_SHAPE_SET: Final = 0
_CARDINAL: Final = 6
_REPLACE: Final = 0
# Back pixel, border pixel, override redirect and color map.
_ATTRIBUTES: Final = 1 << 1 | 1 << 3 | 1 << 9 | 1 << 13
_MOST: Final = 0xFFFFFFFF


class _VisualInfo(ctypes.Structure):
    _fields_ = [
        ("visual", ctypes.c_void_p),
        ("id", ctypes.c_ulong),
        ("screen", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("kind", ctypes.c_int),
        ("masks", ctypes.c_ulong * 3),
        ("size", ctypes.c_int),
        ("bits", ctypes.c_int),
    ]


class _Attributes(ctypes.Structure):
    """XSetWindowAttributes"""

    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class _ImageHead(ctypes.Structure):
    """The start of XImage, up to its pixels."""

    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
    ]


@dataclass(slots=True)
class _Window:
    handle: int
    size: tuple[int, int]


class X11Canvas:
    def __init__(self) -> None:
        self._x: Any = ctypes.CDLL("libX11.so.6")
        self._shapes: Any = ctypes.CDLL("libXext.so.6")
        pointer, whole, number = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
        xid, text = ctypes.c_ulong, ctypes.c_char_p
        for library, name, result, arguments in (
            (self._x, "XOpenDisplay", pointer, (text,)),
            (self._x, "XDefaultScreen", whole, (pointer,)),
            (self._x, "XDefaultRootWindow", xid, (pointer,)),
            (self._x, "XDefaultVisual", pointer, (pointer, whole)),
            (self._x, "XDefaultDepth", whole, (pointer, whole)),
            (self._x, "XDisplayWidth", whole, (pointer, whole)),
            (self._x, "XDisplayHeight", whole, (pointer, whole)),
            (self._x, "XInternAtom", xid, (pointer, text, whole)),
            (self._x, "XGetSelectionOwner", xid, (pointer, xid)),
            (self._x, "XMatchVisualInfo", whole, (pointer, whole, whole, whole, pointer)),
            (self._x, "XCreateColormap", xid, (pointer, xid, pointer, whole)),
            (
                self._x,
                "XCreateWindow",
                xid,
                (pointer, xid, whole, whole, number, number, number, whole, number, pointer)
                + (xid, pointer),
            ),
            (self._x, "XDestroyWindow", whole, (pointer, xid)),
            (self._x, "XMapRaised", whole, (pointer, xid)),
            (self._x, "XUnmapWindow", whole, (pointer, xid)),
            (self._x, "XMoveWindow", whole, (pointer, xid, whole, whole)),
            (self._x, "XResizeWindow", whole, (pointer, xid, number, number)),
            (self._x, "XClearWindow", whole, (pointer, xid)),
            (self._x, "XSetWindowBackgroundPixmap", whole, (pointer, xid, xid)),
            (self._x, "XCreatePixmap", xid, (pointer, xid, number, number, number)),
            (
                self._x,
                "XCreateBitmapFromData",
                xid,
                (pointer, xid, text, number, number),
            ),
            (self._x, "XFreePixmap", whole, (pointer, xid)),
            (self._x, "XCreateGC", pointer, (pointer, xid, xid, pointer)),
            (self._x, "XFreeGC", whole, (pointer, pointer)),
            (
                self._x,
                "XCreateImage",
                ctypes.POINTER(_ImageHead),
                (pointer, pointer, number, whole, whole, pointer, number, number, whole, whole),
            ),
            (
                self._x,
                "XPutImage",
                whole,
                (pointer, xid, pointer, pointer, whole, whole, whole, whole, number, number),
            ),
            (self._x, "XFree", whole, (pointer,)),
            (
                self._x,
                "XChangeProperty",
                whole,
                (pointer, xid, xid, xid, whole, whole, pointer, whole),
            ),
            (self._x, "XSync", whole, (pointer, whole)),
            (
                self._shapes,
                "XShapeCombineRectangles",
                None,
                (pointer, xid, whole, whole, whole, pointer, whole, whole, whole),
            ),
            (
                self._shapes,
                "XShapeCombineMask",
                None,
                (pointer, xid, whole, whole, whole, xid, whole),
            ),
        ):
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments
        self._display = self._x.XOpenDisplay(None)
        if not self._display:
            raise OSError("There is no screen to draw on.")
        self._screen = self._x.XDefaultScreen(self._display)
        self._root = self._x.XDefaultRootWindow(self._display)
        self._visual = self._x.XDefaultVisual(self._display, self._screen)
        self._depth = self._x.XDefaultDepth(self._display, self._screen)
        # Only a program that puts the windows together can show one that is partly clear.
        manager = self._atom(f"_NET_WM_CM_S{self._screen}")
        found = _VisualInfo()
        self._blends = bool(
            self._x.XGetSelectionOwner(self._display, manager)
            and self._x.XMatchVisualInfo(
                self._display, self._screen, 32, _TRUE_COLOR, ctypes.byref(found)
            )
        )
        if self._blends:
            self._visual, self._depth = found.visual, 32
        elif self._depth not in (24, 32):
            raise OSError("This screen has too few colors.")
        self._colors = self._x.XCreateColormap(self._display, self._root, self._visual, 0)
        self._windows: dict[str, _Window] = {}
        self._hidden = False
        self.reduced_motion = _animations_are_off()

    def area(self, at: Point) -> Box:
        del at
        return Box(
            0,
            0,
            self._x.XDisplayWidth(self._display, self._screen),
            self._x.XDisplayHeight(self._display, self._screen),
        )

    def scale(self, at: Point) -> tuple[float, float]:
        # X11 has one size of pixel for all displays, and says of it only what a person chose.
        del at
        return 1, 1

    def put(self, key: str, image: Image.Image, at: Point, scale: float) -> None:
        del scale
        window = self._windows.get(key)
        if window is None:
            window = self._windows[key] = _Window(self._open(image.size), image.size)
        elif window.size != image.size:
            self._x.XResizeWindow(self._display, window.handle, *image.size)
            window.size = image.size
        self._x.XMoveWindow(self._display, window.handle, round(at[0]), round(at[1]))
        self._fill(window.handle, image)
        if not self._blends:
            self._cut_out(window.handle, image)
        self.fade(key, 1)
        self._x.XClearWindow(self._display, window.handle)
        if not self._hidden:
            self._x.XMapRaised(self._display, window.handle)

    def move(self, key: str, at: Point) -> None:
        window = self._windows[key]
        self._x.XMoveWindow(self._display, window.handle, round(at[0]), round(at[1]))

    def fade(self, key: str, alpha: float) -> None:
        if self._blends:
            value = round(max(0.0, min(1.0, alpha)) * _MOST)
            self._set(self._windows[key].handle, "_NET_WM_WINDOW_OPACITY", value)

    def drop(self, key: str) -> None:
        self._x.XDestroyWindow(self._display, self._windows.pop(key).handle)

    def hide(self, hidden: bool) -> None:
        self._hidden = hidden
        for window in self._windows.values():
            if hidden:
                self._x.XUnmapWindow(self._display, window.handle)
            else:
                self._x.XMapRaised(self._display, window.handle)

    def pump(self) -> None:
        # The windows ask for no events, so there is only something to send.
        self._x.XSync(self._display, 1)

    def _open(self, size: tuple[int, int]) -> int:
        wanted = _Attributes(override_redirect=1, colormap=self._colors)
        handle = self._x.XCreateWindow(
            self._display,
            self._root,
            0,
            0,
            *size,
            0,
            self._depth,
            _INPUT_OUTPUT,
            self._visual,
            _ATTRIBUTES,
            ctypes.byref(wanted),
        )
        # With no area for input, clicks and the wheel go to the window under it.
        self._shapes.XShapeCombineRectangles(
            self._display, handle, _SHAPE_INPUT, 0, 0, None, 0, _SHAPE_SET, 0
        )
        return int(handle)

    def _fill(self, window: int, image: Image.Image) -> None:
        """The picture becomes the background, which the X server draws again by itself."""
        width, height = image.size
        shown = image.convert("RGBa") if self._blends else _solid(image)
        content = shown.convert("RGBa").tobytes("raw", "BGRa")
        pixels = ctypes.create_string_buffer(content, len(content))
        pixmap = self._x.XCreatePixmap(self._display, window, width, height, self._depth)
        tools = self._x.XCreateGC(self._display, pixmap, 0, None)
        made = self._x.XCreateImage(
            self._display,
            self._visual,
            self._depth,
            _Z_PIXMAP,
            0,
            ctypes.addressof(pixels),
            width,
            height,
            32,
            0,
        )
        if made:
            self._x.XPutImage(self._display, pixmap, tools, made, 0, 0, 0, 0, width, height)
            self._x.XFree(made)
        self._x.XSetWindowBackgroundPixmap(self._display, window, pixmap)
        self._x.XFreeGC(self._display, tools)
        self._x.XFreePixmap(self._display, pixmap)

    def _cut_out(self, window: int, image: Image.Image) -> None:
        """Leaves the clear parts out of the window's shape."""
        solid = image.getchannel("A").point(lambda alpha: 255 if alpha > 127 else 0)
        bits = solid.convert("1").tobytes("raw", "1;R")
        mask = self._x.XCreateBitmapFromData(self._display, window, bits, *image.size)
        self._shapes.XShapeCombineMask(
            self._display, window, _SHAPE_BOUNDING, 0, 0, mask, _SHAPE_SET
        )
        self._x.XFreePixmap(self._display, mask)

    def _set(self, window: int, name: str, value: int) -> None:
        held = ctypes.c_ulong(value)
        self._x.XChangeProperty(
            self._display,
            window,
            self._atom(name),
            _CARDINAL,
            32,
            _REPLACE,
            ctypes.byref(held),
            1,
        )

    def _atom(self, name: str) -> int:
        return int(self._x.XInternAtom(self._display, name.encode(), 0))


def _solid(image: Image.Image) -> Image.Image:
    """The picture without its half clear edge, which would come out black."""
    flat = Image.new("RGBA", image.size, (255, 255, 255, 255))
    flat.alpha_composite(image)
    return flat


def _animations_are_off() -> bool:
    try:
        answer = subprocess.run(
            ["/usr/bin/gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return answer.stdout.strip() == "false"
