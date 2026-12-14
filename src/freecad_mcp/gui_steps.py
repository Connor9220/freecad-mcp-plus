# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""Steps for GuiDriver's player (server side): check them, start the run, read its end.

The steps run INSIDE FreeCAD in the add-on's ``guidriver.player`` (on Qt timers, so the
GUI never blocks); this module checks the step list before anything starts, starts the
run with one bridge call and reads its status with short calls until it ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    # execute(code, timeout_ms) -> the code's _result_ (raises on failure)
    Execute = Callable[[str, int], Awaitable[Any]]

ACTIONS = (
    "python",
    "command",
    "view",
    "wait",
    "property",
    "click",
    "double_click",
    "right_click",
    "move",
    "menu",
    "type",
    "key",
    "field",
)
CLICKS = ("click", "double_click", "right_click", "move")
TARGETS = (
    "tool",
    "tree",
    "sub",
    "point",
    "sketch",
    "empty",
    "button",
    "widget",
    "tab",
    "popup",
    "item",
    "input",
    "field",
)
MOUSE_ONLY = ("point", "sketch")  # targets that need the real pointer
MODES = ("qt", "mouse")
# what a step may expect of FreeCAD's state when it ends
EXPECT_KEYS = (
    "hint",
    "in_edit",
    "task_panel",
    "modal_dialog",
    "undo",
    "new_objects",
    "geometry",
    "selected",
    "focus",
)
VIEWS = ("iso", "isometric", "front", "top", "right", "left", "rear", "bottom", "fit")
NOTES = Path(__file__).parent / "gui_notes.md"
# Mouse pacing: glide per click, hold between steps, scale on settle waits, ms per key
PACES = {
    "fast": {"glide_ms": 120, "hold_ms": 100, "scale": 0.35, "type_ms": 15},
    "teach": {"glide_ms": 450, "hold_ms": 700, "scale": 1.0, "type_ms": 50},
    "demo": {"glide_ms": 450, "hold_ms": 3500, "scale": 1.0, "type_ms": 60},
}
QT_PACE = {"glide_ms": 0, "hold_ms": 0, "scale": 0.35, "type_ms": 0}
POLL_S = 0.25  # how often a run's status is read
ABORT_WAIT_S = 15  # how long stopping a run waits for FreeCAD

# A bridge call wraps the code in an undo step for each document. A poll changes nothing, so
# it drops that step: an open transaction between the user's clicks could take in what the
# next click does, and Undo would then revert the poll instead of the click.
DROP_STEP = (
    "_t = FreeCAD.getActiveTransaction()\n"
    "if _t and _t[0] == 'MCP+ AI change':\n"
    "    FreeCAD.closeActiveTransaction(True)\n"
)
_IMPORT = (
    "try:\n"
    "    {line}\n"
    "except (ImportError, AttributeError) as _e:\n"
    "    raise ImportError('GuiDriver has no step player in this FreeCAD: update the MCP+ "
    "add-on') from _e\n"
)
_PLAIN = "from freecad.MCPPlus.guidriver import player as _player"
# For MCP+ development (MCP_PLUS_DEV=1): an edited player.py / input.py takes effect on the
# next call, no FreeCAD restart
_FRESH = "from freecad.MCPPlus import guidriver as _gd; _player = _gd.fresh('input', 'player')"


def player_code(call: str) -> str:
    """Python run in FreeCAD: drop the poll's undo step, call the player."""
    line = _FRESH if os.environ.get("MCP_PLUS_DEV") else _PLAIN
    return DROP_STEP + _IMPORT.format(line=line) + f"_result_ = _player.{call}\n"


def _check_target(n: int, kind: str, target: Any, mode: str) -> None:
    if not isinstance(target, dict) or len(target) != 1:
        raise ValueError(
            f"step {n}: {kind} takes one target such as {{'tool': 'PartDesign_Pad'}}"
        )
    ((tkind, arg),) = target.items()
    if tkind not in TARGETS:
        raise ValueError(f"step {n}: unknown {kind} target {tkind!r}; known: {TARGETS}")
    if mode == "qt" and (tkind in MOUSE_ONLY or kind == "right_click"):
        raise ValueError(f"step {n}: {kind} on {tkind} needs mode 'mouse'")
    sizes = {"point": 3, "sketch": 2}
    if tkind in sizes and not (
        isinstance(arg, list | tuple)
        and len(arg) == sizes[tkind]
        and all(isinstance(v, int | float) for v in arg)
    ):
        raise ValueError(f"step {n}: {tkind} takes {sizes[tkind]} numbers")
    if tkind == "sub" and "." not in str(arg):
        raise ValueError(
            f"step {n}: sub is Object.Face6, Object.Edge3 or Object.Vertex1"
        )


def _check_action(n: int, kind: str, arg: Any, mode: str) -> None:
    if kind not in ACTIONS:
        raise ValueError(f"step {n}: unknown action {kind!r}; known: {ACTIONS}")
    if kind in CLICKS:
        _check_target(n, kind, arg, mode)
    elif kind == "view" and str(arg).lower() not in VIEWS:
        raise ValueError(f"step {n}: view must be one of {VIEWS}")
    elif kind == "wait" and not 0 <= float(arg) <= 120:
        raise ValueError(f"step {n}: wait must be 0..120 s")
    elif kind == "property" and not (
        isinstance(arg, dict) and {"object", "name", "value"} <= set(arg)
    ):
        raise ValueError(f"step {n}: property needs object, name and value")
    elif kind == "field" and not (
        isinstance(arg, dict) and {"name", "value"} <= set(arg)
    ):
        raise ValueError(f"step {n}: field needs name and value")
    elif kind == "menu" and not str(arg).strip("/ "):
        raise ValueError(f"step {n}: menu is a path such as 'Part Design/Create body'")
    elif kind == "type" and not isinstance(arg, str):
        raise ValueError(f"step {n}: type takes text")
    elif kind == "key" and not (
        isinstance(arg, str)
        or (isinstance(arg, list) and arg and all(isinstance(k, str) for k in arg))
    ):
        raise ValueError(f"step {n}: key is a key name or a list such as ['ctrl', 'a']")


def validate_steps(steps: Any, mode: str = "qt") -> list[dict[str, Any]]:
    """Check the step list before anything starts; return a normalized copy."""
    if mode not in MODES:
        raise ValueError(f"mode is one of {MODES}")
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps must be a non-empty list")
    out = []
    for n, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"step {n}: must be a dict with 'actions'")
        actions = step.get("actions") or []
        if not isinstance(actions, list):
            raise ValueError(f"step {n}: 'actions' must be a list")
        expect = step.get("expect") or {}
        if not isinstance(expect, dict) or set(expect) - set(EXPECT_KEYS):
            raise ValueError(f"step {n}: expect takes {EXPECT_KEYS}")
        if not isinstance(step.get("check", True), bool):
            raise ValueError(f"step {n}: check is true or false")
        for a in actions:
            if not isinstance(a, dict) or len(a) != 1:
                raise ValueError(f"step {n}: each action is a one-key dict, got {a!r}")
            _check_action(n, *next(iter(a.items())), mode)
        out.append(
            {
                "caption": str(step.get("caption") or ""),
                "detail": str(step.get("detail") or ""),
                "actions": [{str(k): v for k, v in a.items()} for a in actions],
                "expect": dict(expect),
                "check": step.get("check", True),
            }
        )
    return out


async def probe(execute: Execute) -> dict[str, Any]:
    """Where a run would start: display, platform, input, a run already going."""
    return await execute(player_code("probe()"), 20000)


async def _abort(execute: Execute, reason: str) -> None:
    """Stop the run in FreeCAD, if FreeCAD answers; never raises."""
    with contextlib.suppress(Exception):
        await asyncio.shield(
            asyncio.wait_for(
                execute(player_code(f"abort({reason!r})"), 10000), ABORT_WAIT_S
            )
        )


async def play(
    execute: Execute,
    steps: list[dict[str, Any]],
    mode: str = "qt",
    pace: str = "fast",
    captions: bool | None = None,
    title: str | None = None,
    timeout_s: int = 600,
) -> dict[str, Any]:
    """Play the steps in FreeCAD's GUI; see gui_steps."""
    steps = validate_steps(steps, mode)
    if pace not in PACES:
        raise ValueError(f"pace must be one of {tuple(PACES)}")
    timeout_s = max(10, min(int(timeout_s), 3600))
    first = await probe(execute)
    if first.get("running"):
        raise RuntimeError("a run is already in progress in this FreeCAD")
    p = QT_PACE if mode == "qt" else PACES[pace]
    # captions are for someone following along: teach and demo pace, not a fast run
    teaching = mode == "mouse" and pace != "fast"
    shown = teaching if captions is None else bool(captions)
    settings = dict(p, title=title, captions=shown, pausable=teaching)
    await execute(
        player_code(f"start({steps!r}, mode={mode!r}, **{settings!r})"), 20000
    )

    status: dict[str, Any] = {}
    warnings: list[str] = []
    last = time.time()
    deadline = last + timeout_s
    failures = 0
    try:
        while True:
            await asyncio.sleep(POLL_S)
            try:
                status = await execute(player_code("status()"), 10000)
                failures = 0
            except Exception as exc:
                failures += 1
                if failures >= 3:
                    warnings.append(f"FreeCAD stopped answering status calls: {exc}")
                    await _abort(execute, "FreeCAD stopped answering")
                    break
                continue
            if status.get("state") in ("done", "failed", "aborted", "none"):
                break
            now = time.time()
            if status.get("paused"):  # the user paused it: their time, not the run's
                deadline += now - last
            last = now
            if now > deadline:
                status = await execute(
                    player_code(f"abort('timed out after {timeout_s} s')"), 10000
                )
                break
    except BaseException:
        # the call was cancelled (or failed): the run must not go on driving the GUI
        await _abort(execute, "the call that started it ended")
        raise

    log = status.get("log") or []
    failed = next((e for e in log if e.get("errors")), None)
    t0, t1 = status.get("t_start"), status.get("t_done")
    return {
        "ok": status.get("state") == "done",
        "state": status.get("state"),
        "mode": mode,
        "steps_run": status.get("step"),
        "steps": len(steps),
        "seconds": round(t1 - t0, 1) if t0 and t1 else None,
        "failed": {
            "step": failed["step"],
            "caption": failed["caption"],
            "errors": failed["errors"],
        }
        if failed
        else None,
        "notes": [f"step {e['step']}: {n}" for e in log for n in e.get("notes") or []],
        "errors": list(status.get("errors") or []) + warnings,
        "document": status.get("document"),
        "gui": status.get("gui"),
        "before": status.get("before"),
        "t_start": t0,
        "chapters": [  # seconds after the run started
            {
                "step": e["step"],
                "t": round(e["t"] - t0, 2),
                "caption": e.get("caption", ""),
            }
            for e in log
            if t0 and e.get("t")
        ],
    }


def notes_for(version: str) -> str:
    """The GUI notes for every version plus the sections naming this version ("27.1")."""
    import re

    out, keep = [], False
    for line in NOTES.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            keep = title == "All versions" or version in re.findall(r"\d+\.\d+", title)
        if keep:
            out.append(line)
    return "\n".join(out).strip()


async def gui_state(execute: Execute) -> dict[str, Any]:
    """FreeCAD's GUI state as a run sees it, with the notes for its version."""
    state = await execute(player_code("gui_state()"), 20000)
    state["notes"] = notes_for(str(state.get("version")))
    return state
