# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""GuiDriver's step player and screen recording, as MCP tools.

- gui_state: what FreeCAD's GUI shows and expects now, and the GUI notes for its version.
- gui_steps: do a task in FreeCAD's GUI as a list of steps, in one call: through Qt
  ("qt", nothing moves on screen) or with the real mouse and keyboard ("mouse").
- gui_record_start / gui_record_stop: record FreeCAD's display while anything runs.
"""

import json
from collections.abc import Awaitable, Callable
from typing import Any

from freecad_mcp import gui_record
from freecad_mcp import gui_steps as player
from freecad_mcp.tools.approval import require_approval

_SCREEN = "Records your screen: everything shown on it, not just FreeCAD."
_MOUSE = (
    "Moves your mouse and presses keys, which reach every window, not just FreeCAD."
)


def register_steps_tools(mcp: Any, get_bridge: Callable[[], Awaitable[Any]]) -> None:
    """Register the step player and recording tools with the MCP+ server."""

    async def execute(code: str, timeout_ms: int) -> Any:
        bridge = await get_bridge()
        result = await bridge.execute_python(code, timeout_ms)
        if result.success:
            return result.result
        raise RuntimeError(
            result.error_traceback
            or f"{result.error_type}: {getattr(result, 'error_message', None) or result.stderr}"
        )

    async def ask(what: str, text: str, reasons: list[str]) -> None:
        """The user's OK, by the same rule as the AI's code (Always / session skip it)."""
        if reasons:
            await require_approval(get_bridge, what, text, " ".join(reasons))

    @mcp.tool()
    async def gui_state() -> dict[str, Any]:
        """What FreeCAD's GUI shows and expects right now; call it before gui_steps.

        Cheap (no screenshot). Read "notes" first: what is known about driving this
        FreeCAD version's GUI (how its tools take input, where things are).

        Returns:
            {"hint" (the active tool's input hint, e.g. "pick corner"), "workbench",
            "document", "in_edit", "task_panel", "modal_dialog", "popup_open", "focus"
            (widget with its text, cursor and selection), "selection", "undo" (newest
            undo entry), "undo_count", "objects", "geometry" (of the sketch in edit),
            "inputs" (visible fields with their values), "version", "notes"}.
        """
        return await player.gui_state(execute)

    @mcp.tool()
    async def gui_steps(
        steps: list[dict[str, Any]],
        mode: str = "qt",
        pace: str = "fast",
        captions: bool | None = None,
        title: str | None = None,
        record: str | None = None,
        timeout_s: int = 600,
    ) -> dict[str, Any]:
        """Do a task in FreeCAD's GUI as a list of steps, in one call.

        Choose the mode from what the user asked: "qt" (default) does each step through
        Qt and FreeCAD directly, fast, nothing moves on screen; "mouse" does it with the
        real pointer and keyboard so the user can watch ("show me", "with the mouse");
        add pace "teach" when they want to follow along or learn. Call gui_state first and
        read its notes. Targets are found by name when each step runs; every action must
        change something FreeCAD shows (input hint, undo stack, editor, task panel, focus,
        values, selection), else the run stops and hands back the GUI state before and
        after. Typing only goes into a text or number field; a key that closes the editor
        or task panel, a Report view error or a step whose "expect" fails stops the run.
        Continue from there with a new call. When a run teaches something about this
        FreeCAD's GUI, add it to the MCP+ GUI notes (src/freecad_mcp/gui_notes.md).

        FreeCAD asks the user first (as for the AI's code, unless they allowed that for
        the session or always) in mode "mouse", when recording their screen, and when
        steps run python.

        Args:
            steps: [{"caption": str (optional, shown on screen; made from the actions
                when left out), "detail": str (optional), "actions": [...],
                "expect": {...} (optional), "check": false (optional: skip the
                "changed something" check, e.g. for Enter that only confirms)}].
                expect: what holds when the step ends (waited for up to 2 s):
                "hint": text in the input hint, "in_edit": Name or false,
                "task_panel": bool, "modal_dialog": title or null, "undo": true or
                text of a new undo entry, "new_objects": n, "geometry": n (sketch in
                edit), "selected": "Pad.Face6", "focus": text in the focus.
                Actions (one key each):
                {"click": target}, {"double_click": target}, {"right_click": target}
                (mouse only), {"move": target} (mouse only; nothing in qt) with one
                target: {"tool": "PartDesign_Pad"} (toolbar button, or its toolbar
                dropdown; in qt the command runs), {"tree": Name or Label}, {"sub":
                "Pad.Face6"} (a face, edge or vertex; Name or Label before the dot),
                {"point": [x, y, z]} and {"sketch": [x, y]} (mouse only: world mm, mm in
                the sketch being edited), {"empty": true} (empty 3D space: clears the
                selection), {"button": text}, {"widget": objectName}, {"tab": text},
                {"popup": item text in the open menu or dropdown}, {"item": row text
                (or its start) in a visible list, not the model tree}, {"input": start of
                the text a field shows, for fields with no label such as the Sketcher's
                on-view boxes}, {"field": label or objectName}.
                {"menu": "Part Design/Create body"}. {"field": {"name": label or
                objectName, "value": ...}} fills a task panel or dialog field (give
                units, e.g. "10 mm"). {"type": text} into the focused field, {"key":
                "esc" or ["ctrl", "a"]} (in qt keys reach the focused widget only, not
                FreeCAD's shortcuts). {"property": {"object", "name", "value"}} edits a
                Property View value. {"command": "Std_ViewFitAll"} runs a command.
                {"view": "iso"|"front"|"top"|...|"fit"}. {"wait": s}. {"python": code}.
            mode: "qt" (default) or "mouse".
            pace: mouse only: "fast" (default), "teach" (visible glides, short holds;
                only when the user asks to follow along or learn) or "demo" (3.5 s
                holds). In teach and demo the user can press Space to pause before the
                next action and again to go on; a pause doesn't count against timeout_s.
            captions: show each step's caption over the 3D view (default: only at teach
                and demo pace).
            title: heading above every caption.
            record: an .mp4 path: record FreeCAD's display while the steps run (X11).
            timeout_s: upper bound for the whole run; it is stopped after that.

        Returns:
            {"ok", "state" ("done", "failed", "aborted"), "mode", "steps_run", "steps",
            "seconds", "failed" ({"step", "caption", "errors"} or None), "notes",
            "errors", "document" ({"document", "new": [[Name, Label, TypeId, valid]],
            "broken": [[Name, Label, State]]}), "gui" (gui_state at the end), "before"
            (gui_state before the action that failed), "chapters" (step start times),
            "recording" (when recorded: output, duration_s; chapter times are then
            seconds into the video)}.
        """
        reasons = []
        if mode == "mouse":
            reasons.append(_MOUSE)
        first = await player.probe(execute) if record else {}
        if record and not gui_record.is_nested(first.get("display")):
            reasons.append(_SCREEN)
        if any(
            "python" in a
            for s in steps
            for a in s.get("actions", [])
            if isinstance(a, dict)
        ):
            reasons.append("Python steps run as code.")
        await ask("gui_steps", json.dumps(steps, indent=1), reasons)
        rec = None
        if record:
            rec = await gui_record.start(
                str(first.get("display") or ""),
                str(first.get("platform") or ""),
                record,
            )
        try:
            result = await player.play(
                execute, steps, mode=mode, pace=pace, captions=captions, title=title,
                timeout_s=timeout_s,
            )  # fmt: skip
        finally:
            if rec is not None:
                # a recording that fails to finish must not hide what the steps did
                try:
                    video = await gui_record.stop()
                except Exception as exc:
                    video = {"error": f"recording failed: {exc}"}
        if rec is not None:
            t0, run_t0 = video.pop("t_start", None), result.get("t_start")
            if t0 and run_t0:  # chapter times into the video
                for ch in result["chapters"]:
                    ch["t"] = round(max(0.0, ch["t"] + run_t0 - t0), 2)
            result["recording"] = video
        return result

    @mcp.tool()
    async def gui_record_start(output: str) -> dict[str, Any]:
        """Start recording FreeCAD's display into an .mp4, whatever drives FreeCAD next.

        For recording work done with any tool (regular tools, python, gui_steps); stop
        with gui_record_stop. X11 only; the MCP server must run on FreeCAD's computer.
        Recording the user's own screen asks them first (as for the AI's code); a nested
        test display (an Xvfb or Xephyr) does not.

        Returns:
            {"recording": output path, "display", "size"}.
        """
        first = await player.probe(execute)
        display = str(first.get("display") or "")
        if not gui_record.is_nested(display):
            await ask("gui_record_start", f"record {display} into {output}", [_SCREEN])
        return await gui_record.start(display, str(first.get("platform") or ""), output)

    @mcp.tool()
    async def gui_record_stop() -> dict[str, Any]:
        """Stop the recording and write the final .mp4 (H.264, at most 1600 px wide).

        Returns:
            {"output", "duration_s"} ("warning" when the final encode failed and the
            raw capture was kept).
        """
        return await gui_record.stop()
