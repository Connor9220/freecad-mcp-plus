"""Tests for the GuiDriver tools module and the add-on's guidriver package."""

import ast
import sys
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from freecad_mcp.bridge.base import ExecutionResult
from freecad_mcp.tools.gui_driver import guidriver_code

ROOT = Path(__file__).parent.parent.parent
ADDON_DIR = ROOT / "freecad" / "MCPPlus"
GUIDRIVER = ADDON_DIR / "guidriver"

TOOLS = {
    "gui_run_command": "freecad.MCPPlus.guidriver.mcp",
    "gui_panel": "freecad.MCPPlus.guidriver.mcp",
    "gui_edit": "freecad.MCPPlus.guidriver.mcp",
    "cam_gui_add_base": "freecad.MCPPlus.guidriver.cam.mcp",
    "cam_gui_check": "freecad.MCPPlus.guidriver.cam.mcp",
    "cam_gui_post": "freecad.MCPPlus.guidriver.cam.mcp",
}


def _ok(result=None):
    return ExecutionResult(
        success=True,
        result=result or {"ok": True},
        stdout="",
        stderr="",
        execution_time_ms=1.0,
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


@pytest.fixture
def mock_bridge():
    bridge = AsyncMock()
    bridge.execute_python = AsyncMock(return_value=_ok())
    return bridge


@pytest.fixture
def tools(mock_mcp, mock_bridge):
    from freecad_mcp.tools.gui_driver import register_guidriver_tools

    async def get_bridge():
        return mock_bridge

    register_guidriver_tools(mock_mcp, get_bridge)
    return mock_mcp._registered_tools


def _sent(mock_bridge):
    args = mock_bridge.execute_python.call_args.args
    return args[0], args[1]


def _run_sent(code, module):
    """Exec the generated code against a stub guidriver module; return the call."""
    calls = []
    stub = types.ModuleType(module)

    def __getattr__(name):
        def entry(**kwargs):
            calls.append((name, kwargs))
            return {"called": name}

        return entry

    stub.__getattr__ = __getattr__
    parents = module.split(".")
    saved = {
        n: sys.modules.get(n)
        for n in [".".join(parents[: i + 1]) for i in range(len(parents))]
    }
    try:
        for i in range(len(parents) - 1):
            pkg = types.ModuleType(".".join(parents[: i + 1]))
            pkg.__path__ = []
            sys.modules[pkg.__name__] = pkg
        sys.modules[module] = stub
        for i in range(len(parents) - 1):
            setattr(
                sys.modules[".".join(parents[: i + 1])],
                parents[i + 1],
                sys.modules[".".join(parents[: i + 2])],
            )
        ns = {}
        compiled = compile(code, "<guidriver>", "exec")
        exec(compiled, ns)  # noqa: S102  # nosec B102
    finally:
        for n, m in saved.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m
    assert ns["_result_"] == {"called": calls[0][0]}
    return calls[0]


class TestRegistration:
    def test_all_tools_registered(self, tools):
        assert set(tools) == set(TOOLS)

    def test_registered_by_register_all_tools(self, mock_mcp):
        from freecad_mcp.tools import register_all_tools

        register_all_tools(mock_mcp, AsyncMock())
        assert set(TOOLS) <= set(mock_mcp._registered_tools)
        # existing GUI tools are not duplicated
        assert "gui_health" in mock_mcp._registered_tools


class TestGeneratedCode:
    def test_code_imports_guidriver_with_clear_error(self):
        code = guidriver_code("run_command", {"command": "Part_Box"})
        assert "import freecad.MCPPlus.guidriver.mcp as _gd" in code
        assert "update the MCP+ add-on" in code
        assert "_result_ = _gd.run_command(**{'command': 'Part_Box'})" in code
        compile(code, "<test>", "exec")

    def test_code_quotes_strings_safely(self):
        code = guidriver_code("run_command", {"command": "x'); import os; ('"})
        _name, kwargs = _run_sent(code, "freecad.MCPPlus.guidriver.mcp")
        assert kwargs["command"] == "x'); import os; ('"

    @pytest.mark.asyncio
    async def test_gui_run_command(self, tools, mock_bridge):
        rules = ["input_int", {"rule": "message_box", "args": ["Yes"]}]
        result = await tools["gui_run_command"](
            command="CAM_Profile", modal_rules=rules, select=[["Body", "Face1"]]
        )
        assert result == {"ok": True}
        code, timeout = _sent(mock_bridge)
        assert timeout == 60000
        name, kwargs = _run_sent(code, "freecad.MCPPlus.guidriver.mcp")
        assert name == "run_command"
        assert kwargs == {
            "command": "CAM_Profile",
            "modal": rules,
            "select": [["Body", "Face1"]],
            "doc_name": None,
        }

    @pytest.mark.asyncio
    async def test_gui_panel_set_many(self, tools, mock_bridge):
        await tools["gui_panel"](
            action="set", values={"stepDown": "0.25 in", "stepOver": 30}, page="Heights"
        )
        name, kwargs = _run_sent(_sent(mock_bridge)[0], "freecad.MCPPlus.guidriver.mcp")
        assert name == "panel"
        assert kwargs["action"] == "set"
        assert kwargs["values"] == {"stepDown": "0.25 in", "stepOver": 30}
        assert kwargs["page"] == "Heights"
        assert kwargs["modal"] is None

    @pytest.mark.asyncio
    async def test_gui_panel_ok_timeout(self, tools, mock_bridge):
        await tools["gui_panel"](action="ok", timeout_ms=5000)
        code, timeout = _sent(mock_bridge)
        assert timeout == 5000
        assert _run_sent(code, "freecad.MCPPlus.guidriver.mcp")[1]["action"] == "ok"

    @pytest.mark.asyncio
    async def test_gui_edit(self, tools, mock_bridge):
        await tools["gui_edit"](object_name="Profile", doc_name="Doc")
        name, kwargs = _run_sent(_sent(mock_bridge)[0], "freecad.MCPPlus.guidriver.mcp")
        assert name == "edit"
        assert kwargs == {"object_name": "Profile", "modal": None, "doc_name": "Doc"}

    @pytest.mark.asyncio
    async def test_cam_gui_add_base(self, tools, mock_bridge):
        await tools["cam_gui_add_base"](
            selections=[["Clone", ["Face1", "Face2"]]], clear=True
        )
        name, kwargs = _run_sent(
            _sent(mock_bridge)[0], "freecad.MCPPlus.guidriver.cam.mcp"
        )
        assert name == "add_base"
        assert kwargs["selections"] == [["Clone", ["Face1", "Face2"]]]
        assert kwargs["clear"] is True

    @pytest.mark.asyncio
    async def test_cam_gui_check(self, tools, mock_bridge):
        await tools["cam_gui_check"](job="Job", include_summary=True)
        name, kwargs = _run_sent(
            _sent(mock_bridge)[0], "freecad.MCPPlus.guidriver.cam.mcp"
        )
        assert name == "check"
        assert kwargs == {
            "job_name": "Job",
            "tabs": False,
            "summary": True,
            "doc_name": None,
        }

    @pytest.mark.asyncio
    async def test_cam_gui_post_passes_deny_list(self, tools, mock_bridge, monkeypatch):
        monkeypatch.setenv("FREECAD_CAM_POST_DENY", " nibbler , ,live")
        await tools["cam_gui_post"](
            job="Job", postprocessor="linuxcnc", dust=[True, False]
        )
        code, timeout = _sent(mock_bridge)
        assert timeout == 120000
        name, kwargs = _run_sent(code, "freecad.MCPPlus.guidriver.cam.mcp")
        assert name == "post"
        assert kwargs["deny"] == ["nibbler", "live"]
        assert kwargs["postname"] == "linuxcnc"
        assert kwargs["dust"] == [True, False]
        assert kwargs["show_editor"] is False

    @pytest.mark.asyncio
    async def test_failure_raises_with_traceback(self, tools, mock_bridge):
        mock_bridge.execute_python = AsyncMock(
            return_value=ExecutionResult(
                success=False,
                result=None,
                stdout="",
                stderr="",
                execution_time_ms=1.0,
                error_type="RuntimeError",
                error_traceback="Traceback: no task panel is open",
            )
        )
        with pytest.raises(ValueError, match="no task panel is open"):
            await tools["gui_panel"](action="ok")


class TestAddonPackage:
    def test_addon_package_holds_guidriver(self):
        """The freecad.MCPPlus package holds the guidriver package."""
        assert (ROOT / "freecad" / "MCPPlus" / "guidriver" / "__init__.py").exists()

    @pytest.mark.parametrize(
        "rel",
        [
            "__init__.py",
            "widgets.py",
            "modal.py",
            "taskpanel.py",
            "mcp.py",
            "player.py",
            "input.py",
            "uinput_input.py",
            "cam/__init__.py",
            "cam/modal.py",
            "cam/taskpanel.py",
            "cam/inspect.py",
            "cam/mcp.py",
            "cam/recipes/__init__.py",
            "cam/recipes/class_tray.py",
        ],
    )
    def test_layout(self, rel):
        assert (GUIDRIVER / rel).exists()

    @pytest.mark.parametrize(
        "path", sorted(GUIDRIVER.rglob("*.py")), ids=lambda p: p.name
    )
    def test_python311_syntax_and_qt_imports(self, path):
        """FreeCAD 1.1 ships Python 3.11; Qt only via FreeCAD's PySide wrapper."""
        tree = ast.parse(path.read_text(), feature_version=(3, 11))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                assert not n.startswith(("PySide2", "PySide6")), f"{path}: imports {n}"
                assert "camdriver" not in n, f"{path}: imports {n}"

    def test_generic_part_has_no_cam_rules(self):
        src = (GUIDRIVER / "modal.py").read_text()
        for cam_rule in ("def tc_chooser", "def job_create", "def nibblerbot_post"):
            assert cam_rule not in src
        assert "def tc_chooser" in (GUIDRIVER / "cam" / "modal.py").read_text()

    @pytest.mark.parametrize(
        "path",
        sorted(GUIDRIVER.rglob("*.py")),
        ids=lambda p: str(p.relative_to(GUIDRIVER)),
    )
    def test_imports_without_x11(self, path):
        """Windows/macOS: importing GuiDriver loads no X11 library and no Linux-only module.

        input.py loads Xlib/XTest only when the mouse is driven; uinput_input (fcntl) is
        imported only then too.
        """
        tree = ast.parse(path.read_text())
        for node in tree.body:
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""] + [a.name for a in node.names]
            for n in names:
                last = n.split(".")[-1]
                assert last != "uinput_input", f"{path}: imports {n} at module level"
                if path.name not in ("input.py", "uinput_input.py"):
                    assert last not in ("ctypes", "fcntl"), f"{path}: imports {n}"
            if not isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                assert "LoadLibrary" not in ast.unparse(node), (
                    f"{path}: loads a library"
                )


ADDON_OWN = {
    p.stem if p.name != "__init__.py" else p.parent.name
    for p in ADDON_DIR.rglob("*.py")
} | {"Qt"}


@pytest.mark.parametrize(
    "path", sorted(ADDON_DIR.rglob("*.py")), ids=lambda p: str(p.relative_to(ADDON_DIR))
)
def test_addon_imports_itself_relatively(path):
    """The add-on imports its own modules relatively, so none of its names
    (commands, preferences, Qt, guidriver, ...) take over FreeCAD's namespace."""
    if path.name in ("startup_bridge.py", "blocking_bridge.py"):
        return  # scripts run by path; they import freecad.MCPPlus.* explicitly
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        else:
            continue
        for n in names:
            assert n.split(".")[0] not in ADDON_OWN, f"{path}: absolute import of {n}"
