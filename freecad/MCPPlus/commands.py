# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2025-2026 Sean P. Kane <spkane@gmail.com>
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""MCP+ Bridge commands for the FreeCAD workbench.

This module defines the GUI commands for starting, stopping, and
checking the status of the MCP bridge server.
"""

from __future__ import annotations

from typing import Any

import FreeCAD

from .path_utils import get_addon_path, get_icon_path

# FreeCADGui is imported lazily in methods that need it, as this module
# may be imported during headless operation where FreeCADGui is not available

# Re-export for any modules that might import from commands
__all__ = ["get_addon_path", "get_icon_path"]

# Global reference to the plugin instance
_mcp_plugin: Any = None

# Track current running configuration for restart detection
_running_config: dict[str, int] | None = None


def is_bridge_running() -> bool:
    """Check if the MCP bridge is currently running.

    This is a public helper to encapsulate access to the private _mcp_plugin state.

    Returns:
        True if the bridge is running, False otherwise.
    """
    return _mcp_plugin is not None and _mcp_plugin.is_running


class StartMCPBridgeCommand:
    """Command to start the MCP bridge server."""

    def GetResources(self) -> dict[str, str]:
        """Return the command resources (icon, menu text, tooltip)."""
        # Get configured ports for tooltip (fall back to defaults if import fails)
        try:
            from .preferences import get_socket_port, get_xmlrpc_port

            xmlrpc_port = get_xmlrpc_port()
            socket_port = get_socket_port()
        except Exception:
            xmlrpc_port = 9875
            socket_port = 9876

        return {
            "Pixmap": get_icon_path("Resources/Icons/mcp_start.svg"),
            "MenuText": "Start MCP+ Bridge",
            "ToolTip": (
                "Start the MCP bridge server for AI assistant integration.\n"
                f"Listens on XML-RPC (port {xmlrpc_port}) and Socket (port {socket_port})."
            ),
        }

    def IsActive(self) -> bool:
        """Return True if the command can be executed."""
        return _mcp_plugin is None or not _mcp_plugin.is_running

    def Activated(self) -> None:
        """Execute the command to start the MCP bridge."""
        global _mcp_plugin, _running_config

        if _mcp_plugin is not None and _mcp_plugin.is_running:
            FreeCAD.Console.PrintWarning("MCP+ Bridge is already running.\n")
            return

        try:
            from .freecad_mcp_bridge.server import FreecadMCPPlugin
            from .preferences import (
                get_socket_port,
                get_status_bar_enabled,
                get_xmlrpc_port,
            )
            from .Qt.status_widget import (
                update_status_error,
                update_status_running,
                update_status_starting,
            )

            # Update status bar widget if enabled
            if get_status_bar_enabled():
                update_status_starting()

            xmlrpc_port = get_xmlrpc_port()
            socket_port = get_socket_port()

            # Create plugin in a local variable first to avoid leaving
            # a partially initialized instance in _mcp_plugin if start() fails
            plugin = FreecadMCPPlugin(
                port=socket_port,
                xmlrpc_port=xmlrpc_port,
                enable_xmlrpc=True,
            )
            plugin.start()

            # Only assign to globals after start() succeeds
            _mcp_plugin = plugin
            _running_config = {
                "xmlrpc_port": xmlrpc_port,
                "socket_port": socket_port,
            }

            # Update status bar widget
            if get_status_bar_enabled():
                update_status_running(
                    xmlrpc_port, socket_port, _mcp_plugin.request_count
                )

            FreeCAD.Console.PrintMessage("\n")
            FreeCAD.Console.PrintMessage("=" * 50 + "\n")
            FreeCAD.Console.PrintMessage("MCP+ Bridge started!\n")
            FreeCAD.Console.PrintMessage(f"  - XML-RPC: localhost:{xmlrpc_port}\n")
            FreeCAD.Console.PrintMessage(f"  - Socket:  localhost:{socket_port}\n")
            FreeCAD.Console.PrintMessage("=" * 50 + "\n")
            FreeCAD.Console.PrintMessage(
                "\nYou can now connect your MCP client (Claude Code, etc.) to FreeCAD.\n"
            )

        except ImportError as e:
            # Clear any stale state to ensure clean retry
            _mcp_plugin = None
            _running_config = None
            FreeCAD.Console.PrintError(f"Failed to import MCP+ Bridge module: {e}\n")
            FreeCAD.Console.PrintError("Ensure the MCP+ addon is properly installed.\n")
            try:
                from .preferences import get_status_bar_enabled
                from .Qt.status_widget import update_status_error

                if get_status_bar_enabled():
                    update_status_error(str(e))
            except Exception:
                pass
        except Exception as e:
            # Clear any stale state to ensure clean retry
            _mcp_plugin = None
            _running_config = None
            FreeCAD.Console.PrintError(f"Failed to start MCP+ Bridge: {e}\n")
            try:
                from .preferences import get_status_bar_enabled
                from .Qt.status_widget import update_status_error

                if get_status_bar_enabled():
                    update_status_error(str(e))
            except Exception:
                pass


class StopMCPBridgeCommand:
    """Command to stop the MCP bridge server."""

    def GetResources(self) -> dict[str, str]:
        """Return the command resources (icon, menu text, tooltip)."""
        return {
            "Pixmap": get_icon_path("Resources/Icons/mcp_stop.svg"),
            "MenuText": "Stop MCP+ Bridge",
            "ToolTip": "Stop the running MCP bridge server.",
        }

    def IsActive(self) -> bool:
        """Return True if the command can be executed."""
        return _mcp_plugin is not None and _mcp_plugin.is_running

    def Activated(self) -> None:
        """Execute the command to stop the MCP bridge."""
        global _mcp_plugin, _running_config

        if _mcp_plugin is None or not _mcp_plugin.is_running:
            FreeCAD.Console.PrintWarning("MCP+ Bridge is not running.\n")
            return

        try:
            _mcp_plugin.stop()
            _mcp_plugin = None
            _running_config = None

            # Update status bar widget
            try:
                from .preferences import get_status_bar_enabled
                from .Qt.status_widget import update_status_stopped

                if get_status_bar_enabled():
                    update_status_stopped()
            except Exception:
                pass

            FreeCAD.Console.PrintMessage("\n")
            FreeCAD.Console.PrintMessage("=" * 50 + "\n")
            FreeCAD.Console.PrintMessage("MCP+ Bridge stopped.\n")
            FreeCAD.Console.PrintMessage("=" * 50 + "\n")

        except Exception as e:
            FreeCAD.Console.PrintError(f"Failed to stop MCP+ Bridge: {e}\n")


class MCPBridgeStatusCommand:
    """Command to show MCP bridge status."""

    def GetResources(self) -> dict[str, str]:
        """Return the command resources (icon, menu text, tooltip)."""
        return {
            "Pixmap": get_icon_path("Resources/Icons/mcp_status.svg"),
            "MenuText": "MCP+ Bridge Status",
            "ToolTip": "Show the current status of the MCP bridge server.",
        }

    def IsActive(self) -> bool:
        """Return True if the command can be executed."""
        return True

    def Activated(self) -> None:
        """Execute the command to show MCP bridge status."""
        FreeCAD.Console.PrintMessage("\n")
        FreeCAD.Console.PrintMessage("=" * 50 + "\n")
        FreeCAD.Console.PrintMessage("MCP+ Bridge Status\n")
        FreeCAD.Console.PrintMessage("=" * 50 + "\n")

        if _mcp_plugin is None:
            FreeCAD.Console.PrintMessage("Status: Not initialized\n")
        elif not _mcp_plugin.is_running:
            FreeCAD.Console.PrintMessage("Status: Stopped\n")
        else:
            FreeCAD.Console.PrintMessage("Status: Running\n")
            FreeCAD.Console.PrintMessage(f"  Instance ID: {_mcp_plugin.instance_id}\n")
            FreeCAD.Console.PrintMessage(f"  XML-RPC Port: {_mcp_plugin.xmlrpc_port}\n")
            FreeCAD.Console.PrintMessage(f"  Socket Port: {_mcp_plugin.socket_port}\n")
            FreeCAD.Console.PrintMessage(
                f"  Requests processed: {_mcp_plugin.request_count}\n"
            )
            for line in _activity(_mcp_plugin.bridge_status()):
                FreeCAD.Console.PrintMessage(f"  {line}\n")

        FreeCAD.Console.PrintMessage("=" * 50 + "\n")


def _activity(status: dict) -> list[str]:
    """What the bridge is doing right now, from its status, in a few lines."""
    busy = status.get("busy")
    lines = []
    if busy:
        running = busy.get("running_s")
        lines.append(
            f"Busy: running a request for {running:.0f} s"
            if running is not None
            else "Busy: running a request"
        )
    else:
        lines.append("Busy: no")
    if status.get("queue_depth"):
        lines.append(f"Waiting: {status['queue_depth']} request(s)")
    if status.get("modal_dialog"):
        lines.append(f"Waiting on the dialog: {status['modal_dialog']!r}")
    if status.get("approval_pending"):
        lines.append(f"Waiting for your approval: {status['approval_pending']}")
    return lines


class MCPBridgePreferencesCommand:
    """Command that opens the MCP+ page in Edit > Preferences."""

    def GetResources(self) -> dict[str, str]:
        """Return the command resources (icon, menu text, tooltip)."""
        return {
            "Pixmap": get_icon_path("Resources/Icons/preferences-mcp_plus.svg"),
            "MenuText": "MCP+ Bridge Preferences...",
            "ToolTip": "Configure MCP+ Bridge settings (ports, auto-start, etc.)",
        }

    def IsActive(self) -> bool:
        """Return True if the command can be executed."""
        return True

    def Activated(self) -> None:
        """Open Edit > Preferences at the MCP+ page."""
        import FreeCADGui

        FreeCADGui.showPreferences("MCP+")
