# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""The real mouse and keyboard for GuiDriver's player: XTest on X11, uinput on Wayland.

:func:`for_display` returns an object with ``move``, ``land``, ``button``, ``key`` and
``type_char``; positions are the global ones Qt gives (``mapToGlobal``).

XTest (ctypes) sends real X11 input to the display FreeCAD runs on. No Xlib query
functions are called (XDisplayWidth crashed FreeCAD); only XOpenDisplay, the keysym
lookups, XTest fake events and XFlush. In a Wayland session the input goes through a
uinput device (see :mod:`uinput_input`), which also works when FreeCAD runs natively on
Wayland. MCP_PLUS_INPUT=xtest|uinput chooses.
"""

import ctypes
import ctypes.util
import os
import time

import FreeCADGui
from PySide import QtCore, QtGui, QtWidgets

# keysym names of characters a "key" action may name
_KEYSYMS = {
    " ": "space",
    ".": "period",
    ",": "comma",
    "-": "minus",
    "/": "slash",
    "=": "equal",
    "'": "apostrophe",
    ";": "semicolon",
    "\n": "Return",
    "\t": "Tab",
    "+": "plus",
    "*": "asterisk",
    "(": "parenleft",
    ")": "parenright",
    "_": "underscore",
    ":": "colon",
    '"': "quotedbl",
    "%": "percent",
    "^": "asciicircum",
    "<": "comma",  # US layout: Shift+comma (the "less" keysym may sit on another key)
    ">": "period",
}
# friendly key names for the "key" action
_KEY_NAMES = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "shift": "Shift_L",
    "alt": "Alt_L",
    "super": "Super_L",
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "del": "Delete",
    "delete": "Delete",
    "backspace": "BackSpace",
    "space": "space",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pgup": "Prior",
    "pagedown": "Next",
    "pgdn": "Next",
    "insert": "Insert",
    "ins": "Insert",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
}
UINPUT_SETTLE_S = (
    0.03  # how long FreeCAD gets to see a uinput move before it is checked
)
XTEST_LAND_TRIES = (
    10  # checks (XTEST_LAND_S apart) that the pointer got where it was sent
)
XTEST_LAND_S = 0.01
_UNICODE_KEYSYM = (
    0x01000000  # X keysym of a character past Latin-1: this + its code point
)


def _mw():
    return FreeCADGui.getMainWindow()


def _center(w, rect=None):
    r = rect if rect is not None else w.rect()
    g = w.mapToGlobal(r.center())
    return g.x(), g.y()


class _XInput:
    """Real pointer/keyboard events through XTest on one X display."""

    def __init__(self, display):
        x11 = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
        xt = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Xtst") or "libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        x11.XKeycodeToKeysym.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int]
        x11.XKeycodeToKeysym.restype = ctypes.c_ulong
        x11.XStringToKeysym.restype = ctypes.c_ulong
        x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        xt.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        xt.XTestFakeButtonEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        xt.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        self.x11, self.xt = x11, xt
        self.dpy = x11.XOpenDisplay(display.encode())
        if not self.dpy:
            raise RuntimeError(f"cannot open X display {display!r} for XTest")
        self.display = display

    def move(self, x, y):
        nx, ny = _native(x, y)
        self.xt.XTestFakeMotionEvent(self.dpy, -1, round(nx), round(ny), 0)
        self.x11.XFlush(self.dpy)

    def button(self, down, b=1):
        self.xt.XTestFakeButtonEvent(self.dpy, b, 1 if down else 0, 0)
        self.x11.XFlush(self.dpy)

    def key(self, name, down):
        name = _KEYSYMS.get(name) or _KEY_NAMES.get(name.lower(), name)
        ks = self.x11.XStringToKeysym(name.encode())
        kc = self.x11.XKeysymToKeycode(self.dpy, ks) if ks else 0
        if not kc:
            raise ValueError(f"no key for {name!r}")
        self._press(kc, down)

    def _press(self, kc, down):
        self.xt.XTestFakeKeyEvent(self.dpy, kc, 1 if down else 0, 0)
        self.x11.XFlush(self.dpy)

    def land(self, x, y):
        """Check FreeCAD sees the pointer at (x, y): a miss (scaling) must not click."""
        for _ in range(XTEST_LAND_TRIES):
            cx, cy = _cursor()
            if abs(cx - x) <= 2 and abs(cy - y) <= 2:
                return
            time.sleep(XTEST_LAND_S)
        raise LookupError(f"the pointer went to {cx}, {cy}, not {round(x)}, {round(y)}")

    def _keycode(self, name):
        return self.x11.XKeysymToKeycode(
            self.dpy, self.x11.XStringToKeysym(name.encode())
        )

    def type_char(self, ch):
        """Type one character with the key the keyboard layout has for it (Shift if so).

        A character no key makes without AltGr and the like goes straight to the field.
        """
        if ch in "\n\t":
            kc, shift = self._keycode(_KEYSYMS[ch]), False
        else:
            cp = ord(ch)
            ks = cp if cp < 0x100 else _UNICODE_KEYSYM + cp
            kc = self.x11.XKeysymToKeycode(self.dpy, ks)
            levels = (
                [self.x11.XKeycodeToKeysym(self.dpy, kc, i) for i in (0, 1)]
                if kc
                else []
            )
            if ks not in levels:
                _type_qt(ch)
                return
            shift = levels[0] != ks
        shift_kc = self._keycode("Shift_L")
        if shift:
            self._press(shift_kc, True)
        try:
            self._press(kc, True)
            self._press(kc, False)
        finally:
            if shift:
                self._press(shift_kc, False)


class _UinputInput:
    """The pointer and keys through a uinput device, for Wayland sessions.

    The compositor moves the pointer the user sees. Where the device's positions land is
    learned from where FreeCAD then sees the cursor (Pointer.land). Text is typed through
    Qt key events to the focused field, so the keyboard layout does not matter; named keys
    and shortcuts go through the device (US key positions).
    """

    def __init__(self):
        try:
            from . import uinput_input as ui
        except ImportError as exc:
            raise RuntimeError(
                "driving the mouse on Wayland needs the uinput support of GuiDriver"
            ) from exc
        if not ui.available():
            raise RuntimeError(
                "driving the mouse on Wayland needs write access to /dev/uinput, e.g. "
                'a udev rule KERNEL=="uinput", TAG+="uaccess" (then log in again)'
            )
        self.ui = ui
        pointer = getattr(ui, "pointer", None)
        if pointer is None:
            g = QtGui.QGuiApplication.primaryScreen().virtualGeometry()
            pointer = ui.pointer = ui.Pointer(
                ui.device(), (g.x(), g.y(), g.width(), g.height())
            )
        self.pointer = pointer

    def _use_window(self):
        """Use the mapping of the window the click goes to; return that window.

        That is a dialog on top, else the active window.
        """
        app = QtWidgets.QApplication
        w = app.activeModalWidget() or app.activeWindow() or _mw()
        # the window itself, not its title (which changes as documents change)
        self.pointer.use(int(w.winId()))
        return w

    def move(self, x, y):
        self._use_window()
        self.pointer.move(x, y)

    def land(self, x, y):
        """Correct the last move until FreeCAD sees the cursor at (x, y)."""
        window = self._use_window()

        def pump():
            QtWidgets.QApplication.processEvents()
            time.sleep(UINPUT_SETTLE_S)
            QtWidgets.QApplication.processEvents()

        inside = _center(window)
        if not self.pointer.land(x, y, _cursor, pump, inside):
            raise LookupError(f"the pointer does not get to {round(x)}, {round(y)}")

    def button(self, down, b=1):
        self.ui.device().button(b, down)

    def key(self, name, down):
        name = _KEYSYMS.get(name) or _KEY_NAMES.get(name.lower(), name)
        self.ui.device().key(name, down)
        # let the compositor take in a modifier before the key it modifies
        time.sleep(UINPUT_SETTLE_S)

    def type_char(self, ch):
        _type_qt(ch)


# Qt key codes of the named keys, for keys sent through Qt (mode "qt")
_QT_KEYS = {
    "Return": "Key_Return",
    "Tab": "Key_Tab",
    "Escape": "Key_Escape",
    "BackSpace": "Key_Backspace",
    "Delete": "Key_Delete",
    "Home": "Key_Home",
    "End": "Key_End",
    "Up": "Key_Up",
    "Down": "Key_Down",
    "Left": "Key_Left",
    "Right": "Key_Right",
    "space": "Key_Space",
    "Prior": "Key_PageUp",
    "Next": "Key_PageDown",
    "Insert": "Key_Insert",
    **{f"F{n}": f"Key_F{n}" for n in range(1, 13)},
}
_QT_MODIFIERS = {
    "Control_L": "ControlModifier",
    "Shift_L": "ShiftModifier",
    "Alt_L": "AltModifier",
    "Super_L": "MetaModifier",
}


def _focus():
    w = QtWidgets.QApplication.focusWidget()
    if w is None:
        raise LookupError("nothing has the keyboard focus")
    return w


def _type_qt(ch):
    """Type one character through Qt into the focused field (any keyboard layout)."""
    w = _focus()
    key = QtCore.Qt.Key_Space if ch == " " else QtCore.Qt.Key_unknown
    if ch.isalnum() and ch.isascii():
        key = getattr(QtCore.Qt, f"Key_{ch.upper()}", key)
    for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        QtWidgets.QApplication.sendEvent(
            w, QtGui.QKeyEvent(kind, key, QtCore.Qt.NoModifier, ch)
        )


def keys_qt(*names):
    """Press a key or chord through Qt on the focused widget (Return, Tab, Ctrl+A...).

    Reaches the widget only: FreeCAD's own shortcuts (Ctrl+Z...) need the real keyboard.
    """
    names = [_KEYSYMS.get(n) or _KEY_NAMES.get(n.lower(), n) for n in names]
    mods, key = names[:-1], names[-1]
    flags = QtCore.Qt.NoModifier
    for m in mods:
        if m not in _QT_MODIFIERS:
            raise ValueError(f"{m!r} is not a modifier")
        flags |= getattr(QtCore.Qt, _QT_MODIFIERS[m])
    if key in _QT_KEYS:
        code, text = getattr(QtCore.Qt, _QT_KEYS[key]), " " if key == "space" else ""
    elif len(key) == 1:
        code = getattr(QtCore.Qt, f"Key_{key.upper()}", QtCore.Qt.Key_unknown)
        text = "" if mods else key
    else:
        raise ValueError(f"no Qt key for {key!r}")
    w = _focus()
    for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        QtWidgets.QApplication.sendEvent(w, QtGui.QKeyEvent(kind, code, flags, text))


def input_backend():
    """How a live run drives the GUI: "xtest" (X11) or "uinput" (a Wayland session).

    MCP_PLUS_INPUT=xtest|uinput chooses; otherwise a Wayland session gets uinput.
    """
    forced = os.environ.get("MCP_PLUS_INPUT", "").strip().lower()
    if forced in ("xtest", "uinput"):
        return forced
    return "uinput" if os.environ.get("WAYLAND_DISPLAY") else "xtest"


_X11 = {}  # display -> XTest input, kept for the session


def _xinput(display):
    """XTest input on ``display`` (one X connection per display)."""
    if display not in _X11:
        _X11[display] = _XInput(display)
    return _X11[display]


def for_display(display):
    """The input for a live run: uinput in a Wayland session, else XTest on ``display``."""
    return _UinputInput() if input_backend() == "uinput" else _xinput(display)


def _native(x, y):
    """X server pixels of a Qt global point; they differ when Qt scales (HiDPI).

    Qt keeps each screen's corner in X pixels and scales positions within the screen.
    """
    p = QtCore.QPoint(round(x), round(y))
    screen = QtGui.QGuiApplication.screenAt(p) or QtGui.QGuiApplication.primaryScreen()
    g, r = screen.geometry(), screen.devicePixelRatio()
    return g.x() + (x - g.x()) * r, g.y() + (y - g.y()) * r


def _cursor():
    p = QtGui.QCursor.pos()
    return p.x(), p.y()
