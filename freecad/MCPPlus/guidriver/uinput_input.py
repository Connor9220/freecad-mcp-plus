# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""A virtual pointer and keyboard through /dev/uinput, for Wayland sessions.

On Wayland, XTest into XWayland does not move the pointer the user sees; a uinput device
does, because the compositor takes it for a real one. Needs write access to /dev/uinput.

The compositor decides how the device's absolute range maps onto the screens (one output,
all of them, scaled or not), so :class:`Pointer` learns that mapping from where FreeCAD
then sees the cursor, and corrects each move until it lands. Qt-free: the caller passes
in how to read the cursor position and how to let FreeCAD see the move.

Keys are Linux key codes, i.e. positions on a US keyboard; use them for named keys and
shortcuts, and type text through the toolkit instead (other layouts put symbols elsewhere).
"""

from __future__ import annotations

import fcntl
import os
import struct
import time

EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
SYN_REPORT = 0
ABS_X, ABS_Y = 0x00, 0x01
ABS_MAX = 32767
BTN = {1: 0x110, 3: 0x111, 2: 0x112}  # X button number -> BTN_LEFT/RIGHT/MIDDLE

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_ABSBIT = 0x40045567
UI_DEV_SETUP = 0x405C5503
UI_ABS_SETUP = 0x401C5504
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
BUS_VIRTUAL = 0x06
SETTLE_S = 0.5  # the compositor needs a moment to pick up a new device

# X keysym names -> Linux KEY_* codes (US positions)
_ROWS = (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44))
KEYS = {c: code for row, start in _ROWS for code, c in enumerate(row, start)}
KEYS.update({str(d): 1 + d for d in range(1, 10)})
KEYS.update(
    {
        "0": 11,
        "Escape": 1,
        "minus": 12,
        "equal": 13,
        "BackSpace": 14,
        "Tab": 15,
        "Return": 28,
        "Control_L": 29,
        "semicolon": 39,
        "apostrophe": 40,
        "Shift_L": 42,
        "comma": 51,
        "period": 52,
        "slash": 54,
        "Alt_L": 56,
        "space": 57,
        "Home": 102,
        "Up": 103,
        "Prior": 104,
        "Next": 109,
        "Insert": 110,
        "Left": 105,
        "Right": 106,
        "End": 107,
        "Down": 108,
        "Delete": 111,
        "Super_L": 125,
    }
)
KEYS.update({f"F{n}": 58 + n for n in range(1, 11)})
KEYS.update({"F11": 87, "F12": 88})
# shifted keysyms: the key they are on (the caller holds Shift)
SHIFTED = {
    "quotedbl": "apostrophe",
    "underscore": "minus",
    "asterisk": "8",
    "plus": "equal",
    "parenleft": "9",
    "parenright": "0",
    "less": "comma",
    "greater": "period",
    "colon": "semicolon",
    "percent": "5",
    "asciicircum": "6",
}


def available() -> bool:
    """Whether this user may create a uinput device."""
    return os.access("/dev/uinput", os.W_OK)


class Device:
    """One virtual device: an absolute pointer over 0..ABS_MAX and a keyboard."""

    def __init__(self, name: bytes = b"MCP+ virtual pointer") -> None:
        self.fd: int | None = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in (EV_SYN, EV_KEY, EV_ABS):
            fcntl.ioctl(self.fd, UI_SET_EVBIT, ev)
        for code in set(BTN.values()) | set(KEYS.values()):
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        for axis in (ABS_X, ABS_Y):
            fcntl.ioctl(self.fd, UI_SET_ABSBIT, axis)
            # struct uinput_abs_setup: code, then input_absinfo (value, min, max, fuzz, flat, res)
            fcntl.ioctl(
                self.fd,
                UI_ABS_SETUP,
                struct.pack("HxxIiiiii", axis, 0, 0, ABS_MAX, 0, 0, 0),
            )
        # struct uinput_setup: input_id (bus, vendor, product, version), name[80], ff_effects_max
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x4D50, 1, name, 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(SETTLE_S)

    def _emit(self, *events: tuple[int, int, int]) -> None:
        # struct input_event: timeval (ignored), type, code, value
        data = b"".join(
            struct.pack("llHHi", 0, 0, t, c, v)
            for t, c, v in (*events, (EV_SYN, SYN_REPORT, 0))
        )
        os.write(self.fd, data)  # type: ignore[arg-type]

    def move_raw(self, dx: int, dy: int) -> None:
        """Put the pointer at device coordinates (0..ABS_MAX)."""
        self._emit((EV_ABS, ABS_X, dx), (EV_ABS, ABS_Y, dy))

    def button(self, number: int, down: bool) -> None:
        """Press or release mouse button 1, 2 or 3 (X numbering)."""
        self._emit((EV_KEY, BTN[number], int(bool(down))))

    def key(self, keysym: str, down: bool) -> None:
        """Press or release the key of an X keysym name ("Return", "a", "Control_L")."""
        name = SHIFTED.get(keysym, keysym)
        if name not in KEYS:
            raise ValueError(f"no uinput key for {keysym!r}")
        self._emit((EV_KEY, KEYS[name], int(bool(down))))

    def close(self) -> None:
        """Remove the device."""
        if self.fd is not None:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            os.close(self.fd)
            self.fd = None


class Pointer:
    """Screen positions (as FreeCAD sees them) -> device coordinates, learned by looking.

    Starts from the guess that the device spans ``desktop`` (x, y, width, height); every
    move that lands somewhere else teaches the real mapping (a scale and offset per axis).
    Natively on Wayland each window sees itself at 0,0, so each keeps its own mapping
    (:meth:`use`); a new window starts from the last one's.
    """

    TRIES = 6
    TOLERANCE = 1  # pixels

    def __init__(self, device: Device, desktop: tuple[int, int, int, int]) -> None:
        x, y, w, h = desktop
        self.device = device
        # per axis: device = a * screen + b
        self.fit = [[ABS_MAX / max(1, w - 1), -x * ABS_MAX / max(1, w - 1)]]
        self.fit.append([ABS_MAX / max(1, h - 1), -y * ABS_MAX / max(1, h - 1)])
        self.seen: list[list[tuple[float, float]]] = [[], []]  # (device, screen) pairs
        self.windows: dict = {}  # window key -> (fit, seen)
        self.window = None

    def use(self, window) -> None:
        """Map for ``window`` from now on (any key, e.g. the window the click goes to)."""
        if window == self.window:
            return
        if self.window is not None:
            self.windows[self.window] = (self.fit, self.seen)
        fit, seen = self.windows.get(window) or ([f[:] for f in self.fit], [[], []])
        self.fit, self.seen, self.window = fit, seen, window

    def _device(self, axis: int, screen: float) -> int:
        a, b = self.fit[axis]
        return max(0, min(ABS_MAX, round(a * screen + b)))

    def move(self, x: float, y: float) -> None:
        """Move without checking (glides)."""
        self.device.move_raw(self._device(0, x), self._device(1, y))

    def land(self, x: float, y: float, where, pump, inside=None) -> bool:
        """Move to (x, y) and correct until where() says the cursor is there.

        where() -> (x, y) the cursor position as FreeCAD sees it; pump() lets FreeCAD take
        in the move. FreeCAD only sees the cursor over its own windows: when a move leaves
        where() unchanged, the pointer went somewhere else (a panel of the desktop), so it
        first learns at ``inside``, a point known to be in FreeCAD's window. False when it
        never got there.
        """
        probed = inside is None
        if not probed and not any(self.seen):
            # a window not seen yet: learn in its middle first. Near its edges the cursor may
            # be on the window's title bar, which reports positions in another frame
            probed = True
            ix, iy = inside
            dev = (self._device(0, ix), self._device(1, iy))
            self.device.move_raw(*dev)
            pump()
            got = where()
            for axis in (0, 1):
                self._learn(axis, dev[axis], got[axis])
        for _ in range(self.TRIES):
            before = where()
            dev = (self._device(0, x), self._device(1, y))
            self.device.move_raw(*dev)
            pump()
            got = where()
            if abs(got[0] - x) <= self.TOLERANCE and abs(got[1] - y) <= self.TOLERANCE:
                return True
            if got == before:  # not over FreeCAD: nothing to learn here
                if probed:
                    return False
                probed = True
                ix, iy = inside
                dev = (self._device(0, ix), self._device(1, iy))
                self.device.move_raw(*dev)
                pump()
                got = where()
            for axis in (0, 1):
                self._learn(axis, dev[axis], got[axis])
        return False

    def _learn(self, axis: int, device: int, screen: float) -> None:
        seen = self.seen[axis]
        seen.append((device, screen))
        del seen[:-4]
        pairs = {round(s): d for d, s in seen}
        if len(pairs) >= 2:
            # least squares through the latest distinct points: device = a * screen + b
            pts = [(s, d) for s, d in pairs.items()]
            n = len(pts)
            ms = sum(s for s, _ in pts) / n
            md = sum(d for _, d in pts) / n
            var = sum((s - ms) ** 2 for s, _ in pts)
            if var > 0:
                a = sum((s - ms) * (d - md) for s, d in pts) / var
                if a > 0:
                    self.fit[axis] = [a, md - a * ms]
                    return
        a = self.fit[axis][0]
        self.fit[axis][1] = (
            device - a * screen
        )  # one point: keep the scale, fix the offset


_device: Device | None = None


def device() -> Device:
    """The process's one virtual device (made on first use, removed at exit)."""
    global _device
    if _device is None:
        import atexit

        _device = Device()
        atexit.register(_device.close)
    return _device
