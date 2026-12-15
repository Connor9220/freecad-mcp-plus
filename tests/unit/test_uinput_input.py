"""Tests for the add-on's uinput pointer: key table, kernel structs, learning where it lands."""

import importlib.util
import struct
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="uinput is Linux only")

SPEC = importlib.util.spec_from_file_location(
    "uinput_input",
    Path(__file__).parents[2] / "freecad" / "MCPPlus" / "guidriver" / "uinput_input.py",
)
ui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ui)


class Screen:
    """A compositor that maps the device range onto one output, scaled, at an offset."""

    def __init__(self, x0, y0, w, h):
        self.x0, self.y0, self.w, self.h = x0, y0, w, h
        self.cursor = (0, 0)

    def move_raw(self, dx, dy):
        self.cursor = (
            self.x0 + round(dx * (self.w - 1) / ui.ABS_MAX),
            self.y0 + round(dy * (self.h - 1) / ui.ABS_MAX),
        )


def test_kernel_structs_have_the_kernels_sizes():
    assert struct.calcsize("HxxIiiiii") == 28  # uinput_abs_setup
    assert struct.calcsize("HHHH80sI") == 92  # uinput_setup
    assert struct.calcsize("llHHi") == 24  # input_event on 64-bit


def test_keys_cover_what_the_drivers_press():
    for name in (
        "Return",
        "Tab",
        "Escape",
        "Control_L",
        "Shift_L",
        "a",
        "z",
        "0",
        "9",
        "F1",
    ):
        assert name in ui.KEYS
    for shifted in ui.SHIFTED.values():
        assert shifted in ui.KEYS
    assert ui.KEYS["1"] == 2
    assert ui.KEYS["0"] == 11


@pytest.mark.parametrize(
    "output",
    [
        (0, 0, 1920, 1080),  # the guess is right
        (1920, 0, 1920, 1200),  # the device covers only the right-hand output
        (-1280, -200, 3200, 1400),  # a monitor left of and above the main one
    ],
)
def test_the_pointer_learns_where_it_lands(output):
    screen = Screen(*output)
    pointer = ui.Pointer(screen, (0, 0, 1920, 1080))
    for target in ((2500, 600), (2100, 300), (3000, 1000)):
        x = min(max(target[0], output[0] + 5), output[0] + output[2] - 5)
        y = min(max(target[1], output[1] + 5), output[1] + output[3] - 5)
        assert pointer.land(x, y, lambda: screen.cursor, lambda: None)


def test_each_window_keeps_its_own_mapping():
    main, dialog = Screen(3, 30, 1920, 1080), Screen(-400, -250, 1920, 1080)
    pointer = ui.Pointer(main, (0, 0, 1920, 1080))
    pointer.use("main")
    assert pointer.land(900, 500, lambda: main.cursor, lambda: None)
    pointer.device = dialog  # Qt now reports in the dialog's own frame
    pointer.use("dialog")
    assert pointer.land(300, 200, lambda: dialog.cursor, lambda: None)
    pointer.device = main
    pointer.use("main")
    moves = []
    main_move = main.move_raw
    main.move_raw = lambda dx, dy: (moves.append((dx, dy)), main_move(dx, dy))
    assert pointer.land(1000, 600, lambda: main.cursor, lambda: None)
    assert len(moves) == 1  # the main window's mapping was kept: no correcting


def test_a_first_move_off_the_window_learns_inside_it_first():
    """Natively on Wayland FreeCAD's window starts 30 px down and sees the cursor only there."""
    screen = Screen(0, 0, 1920, 1080)
    last = {"pos": (500, 470)}

    def where():
        x, y = screen.cursor
        if y >= 30:  # over the window: Qt reports window coordinates
            last["pos"] = (x, y - 30)
        return last["pos"]

    pointer = ui.Pointer(screen, (0, 0, 1920, 1080))
    assert not pointer.land(97, 15, where, lambda: None)  # nothing to learn from
    pointer = ui.Pointer(screen, (0, 0, 1920, 1080))
    assert pointer.land(97, 15, where, lambda: None, inside=(960, 510))
