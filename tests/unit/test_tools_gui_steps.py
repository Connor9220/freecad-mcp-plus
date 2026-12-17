"""Tests for the gui_steps tool: step checks, modes, pacing and the run's report."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from freecad_mcp import gui_steps as demo
from freecad_mcp.bridge.base import ExecutionResult


def _ok(result):
    return ExecutionResult(
        success=True, result=result, stdout="", stderr="", execution_time_ms=1.0
    )


@pytest.fixture
def mock_mcp():
    mcp = MagicMock()
    mcp._registered_tools = {}

    def tool_decorator():
        def wrapper(func):
            mcp._registered_tools[func.__name__] = func
            return func

        return wrapper

    mcp.tool = tool_decorator
    return mcp


def _bridge(*statuses):
    """A bridge answering the probe, the start and then each status in turn."""
    answers = [_ok({"running": False, "modal_dialog": False}), _ok({"started": True})]
    answers += [_ok(s) for s in statuses]
    bridge = AsyncMock()
    bridge.execute_python = AsyncMock(side_effect=answers)
    return bridge


@pytest.fixture
def gui_steps(mock_mcp, monkeypatch):
    from freecad_mcp.tools.gui_steps import register_steps_tools

    monkeypatch.setattr(demo.asyncio, "sleep", AsyncMock())
    holder = {}

    async def get_bridge():
        return holder["bridge"]

    register_steps_tools(mock_mcp, get_bridge)

    async def run(bridge, steps, **kwargs):
        holder["bridge"] = bridge
        return await mock_mcp._registered_tools["gui_steps"](steps, **kwargs)

    return run


STEPS = [{"actions": [{"click": {"tool": "PartDesign_Body"}}]}]
DONE = {
    "state": "done",
    "step": 1,
    "t_start": 10.0,
    "t_done": 12.5,
    "log": [{"step": 1, "caption": "", "notes": [], "errors": []}],
    "errors": [],
    "document": {
        "document": "Unnamed",
        "new": [["Body", "Body", "PartDesign::Body", True]],
    },
}


class TestSteps:
    def test_steps_need_no_caption(self):
        steps = demo.validate_steps(STEPS)
        assert steps[0]["caption"] == ""

    @pytest.mark.parametrize(
        ("action", "message"),
        [
            ({"click": {"nowhere": 1}}, "unknown click target"),
            ({"click": {"tool": "A", "tree": "B"}}, "one target"),
            ({"click": {"point": [1, 2]}}, "3 numbers"),
            ({"double_click": {"sketch": [1, 2, 3]}}, "2 numbers"),
            ({"right_click": {"sub": "Face6"}}, "Object.Face6"),
            ({"field": {"name": "Length"}}, "name and value"),
            ({"key": []}, "key name"),
            ({"type": 10}, "takes text"),
            ({"menu": "/"}, "path"),
            ({"fly": 1}, "unknown action"),
        ],
    )
    def test_bad_actions_are_refused_before_anything_runs(self, action, message):
        with pytest.raises(ValueError, match=message):
            demo.validate_steps([{"actions": [action]}], "mouse")

    def test_qt_mode_refuses_what_needs_the_mouse(self):
        for action in ({"click": {"sketch": [0, 0]}}, {"right_click": {"tree": "Pad"}}):
            with pytest.raises(ValueError, match="needs mode 'mouse'"):
                demo.validate_steps([{"actions": [action]}], "qt")

    def test_good_actions_pass(self):
        actions = [
            {"click": {"tool": "PartDesign_Pad"}},
            {"double_click": {"tree": "Sketch"}},
            {"click": {"sub": "Pad.Face6"}},
            {"click": {"point": [0, 0, 10]}},
            {"click": {"sketch": [5, 5.5]}},
            {"right_click": {"empty": True}},
            {"menu": "Part Design/Create body"},
            {"field": {"name": "Length", "value": "10 mm"}},
            {"type": "10 mm"},
            {"key": ["ctrl", "a"]},
            {"key": "esc"},
        ]
        assert (
            demo.validate_steps([{"actions": actions}], "mouse")[0]["actions"]
            == actions
        )


class TestRun:
    async def test_runs_with_the_mode_and_pace_and_reports_the_document(
        self, gui_steps
    ):
        bridge = _bridge({"state": "running", "step": 1}, DONE)
        result = await gui_steps(bridge, STEPS, mode="mouse", pace="fast")
        start = bridge.execute_python.call_args_list[1].args[0]
        assert "mode='mouse'" in start
        assert "'glide_ms': 120" in start
        assert "'captions': False" in start  # a fast run is no lesson
        assert "'pausable': False" in start
        assert result["ok"] is True
        assert result["seconds"] == 2.5
        assert result["failed"] is None
        assert result["document"]["new"][0][0] == "Body"

    async def test_reports_the_step_that_failed(self, gui_steps):
        failed = dict(
            DONE,
            state="failed",
            log=[
                {"step": 1, "caption": "", "notes": [], "errors": ["toolbar X: gone"]}
            ],
            gui={"modal_dialog": None, "popup_open": False, "task_panel": True},
        )
        result = await gui_steps(_bridge(failed), STEPS)
        assert result["ok"] is False
        assert result["failed"] == {
            "step": 1,
            "caption": "",
            "errors": ["toolbar X: gone"],
        }
        assert result["gui"]["task_panel"] is True

    async def test_unknown_pace_is_refused(self, gui_steps):
        with pytest.raises(ValueError, match="pace"):
            await gui_steps(_bridge(), STEPS, pace="slow")

    async def test_starts_inside_an_open_dialog(self, gui_steps):
        """The user sees the dialog; a run may work in it."""
        bridge = _bridge(DONE)
        bridge.execute_python.side_effect = [
            _ok({"running": False, "modal_dialog": True}),
            _ok({"started": True}),
            _ok(DONE),
        ]
        assert (await gui_steps(bridge, STEPS))["ok"] is True


class TestChecks:
    def test_expect_and_check_pass_through(self):
        steps = demo.validate_steps(
            [
                {
                    "actions": [{"key": "enter"}],
                    "expect": {"hint": "pick corner"},
                    "check": False,
                }
            ],
            "mouse",
        )
        assert steps[0]["expect"] == {"hint": "pick corner"}
        assert steps[0]["check"] is False

    def test_unknown_expectation_is_refused(self):
        with pytest.raises(ValueError, match="expect takes"):
            demo.validate_steps([{"actions": [], "expect": {"color": "red"}}], "mouse")

    def test_notes_are_all_versions_plus_this_one(self):
        notes = demo.notes_for("27.1")
        assert "## All versions" in notes
        assert "## FreeCAD 27.1" in notes
        assert "## FreeCAD 27.1" not in demo.notes_for("1.1")
        assert "on-view parameter" in demo.notes_for("26.3")

    async def test_gui_state_adds_the_notes(self, mock_mcp):
        from freecad_mcp.tools.gui_steps import register_steps_tools

        bridge = AsyncMock()
        bridge.execute_python = AsyncMock(
            return_value=_ok({"hint": "pick center", "version": "27.1"})
        )

        async def get_bridge():
            return bridge

        register_steps_tools(mock_mcp, get_bridge)
        state = await mock_mcp._registered_tools["gui_state"]()
        assert state["hint"] == "pick center"
        assert "Attachment panel" in state["notes"]


async def test_a_pause_does_not_count_against_the_timeout(gui_steps, monkeypatch):
    clock = iter(range(0, 10000, 100))
    monkeypatch.setattr(demo.time, "time", lambda: next(clock))
    paused = {"state": "running", "step": 1, "paused": True}
    bridge = _bridge(paused, paused, paused, DONE)
    result = await gui_steps(bridge, STEPS, mode="mouse", pace="teach", timeout_s=10)
    start = bridge.execute_python.call_args_list[1].args[0]
    assert "'pausable': True" in start
    assert "'captions': True" in start
    assert result["ok"] is True


def test_reloading_the_player_is_for_development_only(monkeypatch):
    monkeypatch.delenv("MCP_PLUS_DEV", raising=False)
    assert "fresh(" not in demo.player_code("status()")
    monkeypatch.setenv("MCP_PLUS_DEV", "1")
    assert "fresh('input', 'player')" in demo.player_code("status()")


def _answers(*items):
    """A bridge giving each answer in turn (an exception is raised instead)."""
    bridge = AsyncMock()
    bridge.execute_python = AsyncMock(
        side_effect=[i if isinstance(i, BaseException) else _ok(i) for i in items]
    )
    return bridge


PROBED = {"running": False, "modal_dialog": False, "display": ":0", "platform": "xcb"}


async def test_a_cancelled_call_stops_the_run(gui_steps):
    import asyncio

    bridge = _answers(PROBED, {"started": True}, asyncio.CancelledError(), {})
    with pytest.raises(asyncio.CancelledError):
        await gui_steps(bridge, STEPS)
    assert "abort(" in bridge.execute_python.call_args_list[-1].args[0]


async def test_freecad_not_answering_stops_the_run(gui_steps):
    gone = ConnectionError("gone")
    bridge = _answers(PROBED, {"started": True}, gone, gone, gone, {})
    result = await gui_steps(bridge, STEPS)
    assert "abort(" in bridge.execute_python.call_args_list[-1].args[0]
    assert any("stopped answering" in e for e in result["errors"])


async def test_a_recording_that_fails_keeps_what_the_steps_did(gui_steps, monkeypatch):
    from freecad_mcp.tools import gui_steps as tool

    monkeypatch.setattr(tool.gui_record, "is_nested", lambda _d: True)
    monkeypatch.setattr(tool.gui_record, "start", AsyncMock(return_value={}))
    monkeypatch.setattr(
        tool.gui_record, "stop", AsyncMock(side_effect=RuntimeError("ffprobe failed"))
    )
    bridge = _answers(PROBED, PROBED, {"started": True}, DONE)
    result = await gui_steps(bridge, STEPS, record="/fake/x.mp4")
    assert result["ok"] is True
    assert "ffprobe failed" in result["recording"]["error"]


class TestTestDisplays:
    """Only a display an Xvfb or Xephyr serves is recorded without asking."""

    def _proc(self, tmp_path, monkeypatch, *cmdlines):
        from freecad_mcp import gui_record

        for pid, args in enumerate(cmdlines, 100):
            (tmp_path / str(pid)).mkdir()
            (tmp_path / str(pid) / "cmdline").write_bytes(b"\0".join(args) + b"\0")
        monkeypatch.setattr(gui_record, "_PROC", tmp_path)
        return gui_record.is_nested

    def test_xephyr_and_xvfb_displays_are_test_displays(self, tmp_path, monkeypatch):
        is_nested = self._proc(
            tmp_path,
            monkeypatch,
            [b"/usr/bin/Xephyr", b":2", b"-screen", b"1920x1080"],
            [b"Xvfb", b":99"],
        )
        assert is_nested(":2") and is_nested(":99.0")

    def test_rdp_vnc_and_ssh_displays_are_someones_screen(self, tmp_path, monkeypatch):
        is_nested = self._proc(
            tmp_path,
            monkeypatch,
            [b"/usr/lib/xorg/Xorg", b":10", b"-config", b"xrdp/xorg.conf"],
            [b"Xvnc", b":3"],
        )
        assert not is_nested(":10")
        assert not is_nested(":3")
        assert not is_nested("localhost:10.0")
        assert not is_nested(":0")
