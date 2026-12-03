"""Tests for the FreeCAD Robust MCP workbench auto-start logic.

These tests verify that auto-start runs from init_gui.py with proper diagnostic
logging, and that importing the package starts nothing.

This test suite was added after discovering a bug where auto-start wasn't
working because the code flow wasn't properly logging which path was taken,
making it difficult to debug.
"""

import ast
from pathlib import Path

import pytest

# Get the addon directory path (new-style namespace package format)
ADDON_DIR = Path(__file__).parent.parent.parent.parent / "freecad" / "MCPPlus"


class TestAutoStartPreferences:
    """Tests for auto-start preference functions."""

    @pytest.fixture
    def preferences_code(self) -> str:
        """Load preferences.py content."""
        return (ADDON_DIR / "preferences.py").read_text()

    def test_get_auto_start_function_exists(self, preferences_code: str) -> None:
        """preferences.py should have get_auto_start function."""
        assert "def get_auto_start" in preferences_code

    def test_set_auto_start_function_exists(self, preferences_code: str) -> None:
        """preferences.py should have set_auto_start function."""
        assert "def set_auto_start" in preferences_code

    def test_auto_start_default_is_false(self, preferences_code: str) -> None:
        """Default auto-start should be False for safety."""
        assert "DEFAULT_AUTO_START = False" in preferences_code

    def test_auto_start_uses_param_path(self, preferences_code: str) -> None:
        """Auto-start should use FreeCAD parameter system."""
        assert "PARAM_PATH" in preferences_code
        assert "Mod/MCPPlus" in preferences_code

    def test_get_auto_start_returns_bool(self, preferences_code: str) -> None:
        """get_auto_start should return a bool."""
        # Check for GetBool call
        assert "GetBool" in preferences_code
        # Use AST to verify return type annotation
        tree = ast.parse(preferences_code)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "get_auto_start":
                assert node.returns is not None, (
                    "get_auto_start should have return annotation"
                )
                # Check if return annotation is 'bool'
                if isinstance(node.returns, ast.Name):
                    assert node.returns.id == "bool", "Return type should be bool"
                elif isinstance(node.returns, ast.Constant):
                    # Python 3.9+ may use Constant for some annotations
                    assert node.returns.value == "bool", "Return type should be bool"
                else:
                    pytest.fail(
                        f"Unexpected return annotation type: {type(node.returns)}"
                    )
                return
        pytest.fail("get_auto_start function not found in preferences.py")


class TestPackageImportStartsNothing:
    """Importing freecad.MCPPlus must not start the bridge, threads or timers (Addon Index)."""

    def test_init_is_only_a_docstring(self) -> None:
        """__init__.py holds a docstring and nothing that runs."""
        tree = ast.parse((ADDON_DIR / "__init__.py").read_text())
        assert len(tree.body) == 1
        assert isinstance(tree.body[0], ast.Expr)
        assert isinstance(tree.body[0].value, ast.Constant)


class TestGuiWaiterUsage:
    """Tests for GuiWaiter class usage in auto-start."""

    @pytest.fixture
    def bridge_utils_code(self) -> str:
        """Load bridge_utils.py content."""
        return (ADDON_DIR / "freecad_mcp_bridge" / "bridge_utils.py").read_text()

    def test_gui_waiter_class_exists(self, bridge_utils_code: str) -> None:
        """GuiWaiter class should exist in bridge_utils.py."""
        assert "class GuiWaiter" in bridge_utils_code

    def test_gui_waiter_has_start_method(self, bridge_utils_code: str) -> None:
        """GuiWaiter should have a start method."""
        assert "def start(self)" in bridge_utils_code

    def test_gui_waiter_checks_gui_up(self, bridge_utils_code: str) -> None:
        """GuiWaiter should check FreeCAD.GuiUp."""
        assert "GuiUp" in bridge_utils_code

    def test_gui_waiter_uses_repeating_timer(self, bridge_utils_code: str) -> None:
        """GuiWaiter should use a repeating timer to poll GUI state."""
        # setSingleShot(False) means repeating
        assert "setSingleShot(False)" in bridge_utils_code

    def test_gui_waiter_has_timeout(self, bridge_utils_code: str) -> None:
        """GuiWaiter should have a timeout to prevent infinite waiting."""
        assert "max_retries" in bridge_utils_code or "timeout" in bridge_utils_code

    def test_gui_waiter_defers_callback(self, bridge_utils_code: str) -> None:
        """GuiWaiter should defer callback after GUI is ready.

        This prevents starting the bridge too early when FreeCAD is still
        initializing, which could cause race conditions.
        """
        # Check for specific defer-related patterns to avoid false positives
        # Look for the defer timer, defer_ms parameter, or deferring log message
        has_defer_timer = "_defer_timer" in bridge_utils_code
        has_defer_ms = "defer_ms" in bridge_utils_code
        has_deferring_message = "deferring" in bridge_utils_code.lower()
        assert any([has_defer_timer, has_defer_ms, has_deferring_message]), (
            "GuiWaiter should have defer functionality "
            "(expected _defer_timer, defer_ms, or 'deferring' in code)"
        )

    def test_gui_waiter_logs_waiting_message(self, bridge_utils_code: str) -> None:
        """GuiWaiter should log when it starts waiting."""
        assert "Waiting for GUI" in bridge_utils_code

    def test_gui_waiter_logs_ready_message(self, bridge_utils_code: str) -> None:
        """GuiWaiter should log when GUI becomes ready."""
        assert "GUI ready" in bridge_utils_code

    def test_gui_waiter_logs_timeout_error(self, bridge_utils_code: str) -> None:
        """GuiWaiter should log error on timeout."""
        assert "did not become ready" in bridge_utils_code


class TestInitGuiAutoStart:
    """Tests for auto-start logic in init_gui.py.

    init_gui.py is the entry point for auto-start at FreeCAD GUI startup (importing the
    package starts nothing). It defers the bridge start with QTimer.singleShot().
    """

    @pytest.fixture
    def initgui_code(self) -> str:
        """Load init_gui.py content."""
        return (ADDON_DIR / "init_gui.py").read_text()

    def test_uses_single_shot_timer_for_auto_start(self, initgui_code: str) -> None:
        """init_gui.py should use QTimer.singleShot for deferred auto-start."""
        # Should use singleShot with a delay
        assert "QTimer.singleShot" in initgui_code
        assert "_auto_start_bridge" in initgui_code

    def test_checks_auto_start_preference(self, initgui_code: str) -> None:
        """init_gui.py should check auto-start preference before scheduling.

        Uses AST-based analysis to verify there's an if-condition that calls
        get_auto_start(), rather than relying on brittle string matching.
        """
        tree = ast.parse(initgui_code)

        def is_get_auto_start_call(node: ast.AST) -> bool:
            """Check if node is a call to get_auto_start()."""
            if not isinstance(node, ast.Call):
                return False
            func = node.func
            # Handle direct name: get_auto_start()
            if isinstance(func, ast.Name) and func.id == "get_auto_start":
                return True
            # Handle attribute access: module.get_auto_start()
            return isinstance(func, ast.Attribute) and func.attr == "get_auto_start"

        def contains_get_auto_start_call(node: ast.AST) -> bool:
            """Check if node or any children contain get_auto_start call."""
            return any(is_get_auto_start_call(child) for child in ast.walk(node))

        # Find any ast.If node whose test contains a get_auto_start call
        for node in ast.walk(tree):
            if isinstance(node, ast.If) and contains_get_auto_start_call(node.test):
                return  # Found an if-condition invoking get_auto_start()

        pytest.fail(
            "init_gui.py should have an if-condition that calls get_auto_start() "
            "to check whether auto-start is enabled before scheduling"
        )

    def test_auto_start_bridge_function_exists(self, initgui_code: str) -> None:
        """init_gui.py should have _auto_start_bridge callback function."""
        assert "def _auto_start_bridge" in initgui_code

    def test_auto_start_bridge_checks_if_running(self, initgui_code: str) -> None:
        """_auto_start_bridge should check if bridge is already running."""
        # Parse the function and check for is_bridge_running check
        tree = ast.parse(initgui_code)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_auto_start_bridge":
                func_code = ast.unparse(node)
                assert "is_bridge_running" in func_code
                return
        pytest.fail("_auto_start_bridge function not found")

    def test_auto_start_syncs_status_bar(self, initgui_code: str) -> None:
        """_auto_start_bridge should sync status bar after starting bridge."""
        # Parse the function and check for sync_status_with_bridge call
        tree = ast.parse(initgui_code)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_auto_start_bridge":
                func_code = ast.unparse(node)
                assert "sync_status_with_bridge" in func_code
                return
        pytest.fail("_auto_start_bridge function not found")

    def test_logs_auto_start_scheduled(self, initgui_code: str) -> None:
        """init_gui.py should log when auto-start is scheduled."""
        assert "Auto-start scheduled" in initgui_code

    def test_logs_auto_start_disabled(self, initgui_code: str) -> None:
        """init_gui.py should log when auto-start is disabled."""
        assert "Auto-start disabled" in initgui_code
