#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2025-2026 Sean P. Kane <spkane@gmail.com>
# SPDX-FileNotice: Part of MCP+.

r"""Blocking FreeCAD MCP+ Server.

This script starts the MCP bridge server and blocks with run_forever().
It works with both freecad (GUI) and freecadcmd (headless) modes.

Use this script when you need FreeCAD to keep running (CI, background servers).
For interactive GUI sessions, use startup_bridge.py instead (non-blocking).

Usage:
    # Headless mode (no GUI features):
    freecadcmd ~/.local/share/FreeCAD/Mod/freecad/MCPPlus/\
        freecad_mcp_bridge/blocking_bridge.py

    # GUI mode (full features including screenshots):
    freecad ~/.local/share/FreeCAD/Mod/freecad/MCPPlus/\
        freecad_mcp_bridge/blocking_bridge.py

    # On macOS:
    /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd \
        ~/Library/Application\ Support/FreeCAD/Mod/freecad/MCPPlus/\
        freecad_mcp_bridge/blocking_bridge.py

Note: In headless mode (freecadcmd), GUI features like screenshots are not available.
For full functionality, run with the freecad GUI executable.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

# Check if we're running inside FreeCAD
try:
    import FreeCAD

    print(f"FreeCAD version: {FreeCAD.Version()[0]}.{FreeCAD.Version()[1]}")
except ImportError:
    print("ERROR: This script must be run with freecad or freecadcmd.")
    print("")
    print("Usage:")
    print("  freecadcmd /path/to/freecad/MCPPlus/freecad_mcp_bridge/blocking_bridge.py")
    print("")
    print("On macOS (if workbench installed):")
    print("  /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd \\")
    print(
        "    ~/Library/Application\\ Support/FreeCAD/Mod/freecad/MCPPlus/"
        "freecad_mcp_bridge/blocking_bridge.py"
    )
    print("")
    print("On Linux (if workbench installed):")
    print(
        "  freecadcmd ~/.local/share/FreeCAD/Mod/freecad/MCPPlus/"
        "freecad_mcp_bridge/blocking_bridge.py"
    )
    sys.exit(1)

# Import through the installed add-on (freecad.MCPPlus) so this script sees the bridge its
# workbench may have started. Run from a plain checkout, register the add-on folder next to
# this script as freecad.MCPPlus by its file path (sys.path stays untouched).
if importlib.util.find_spec("freecad.MCPPlus") is None:
    _addon_dir = Path(__file__).resolve().parents[1]
    _spec = importlib.util.spec_from_file_location(
        "freecad.MCPPlus",
        _addon_dir / "__init__.py",
        submodule_search_locations=[str(_addon_dir)],
    )
    sys.modules["freecad.MCPPlus"] = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(sys.modules["freecad.MCPPlus"])

from freecad.MCPPlus.freecad_mcp_bridge.bridge_utils import get_running_plugin
from freecad.MCPPlus.freecad_mcp_bridge.server import FreecadMCPPlugin

# Check if bridge is already running (from the workbench's auto-start)
plugin = get_running_plugin()

if plugin is None:
    # Get configuration from environment variables (with defaults)
    try:
        socket_port = int(os.environ.get("FREECAD_SOCKET_PORT", "9876"))
        xmlrpc_port = int(os.environ.get("FREECAD_XMLRPC_PORT", "9875"))
    except ValueError as e:
        print(f"ERROR: Invalid port configuration: {e}")
        print("FREECAD_SOCKET_PORT and FREECAD_XMLRPC_PORT must be integers.")
        sys.exit(1)

    # Create and run the plugin
    plugin = FreecadMCPPlugin(
        port=socket_port,  # JSON-RPC socket port
        xmlrpc_port=xmlrpc_port,  # XML-RPC port
        enable_xmlrpc=True,
    )

    # Start the plugin
    plugin.start()

# Print status messages with flush to ensure they appear immediately
# (FreeCAD's Python may have buffered stdout)
# Plugin is guaranteed non-None at this point (either from get_running_plugin or created above)
actual_xmlrpc_port = plugin.xmlrpc_port
actual_socket_port = plugin.socket_port

print("", flush=True)
print("=" * 60, flush=True)
gui_mode = "GUI" if FreeCAD.GuiUp else "headless"
print(f"MCP+ Bridge started in {gui_mode} mode!", flush=True)
print(f"  - XML-RPC: localhost:{actual_xmlrpc_port}", flush=True)
print(f"  - Socket: localhost:{actual_socket_port}", flush=True)
print("", flush=True)
if not FreeCAD.GuiUp:
    print(
        "Note: Screenshot and view features are not available in headless mode.",
        flush=True,
    )
print("Press Ctrl+C to stop.", flush=True)
print("=" * 60, flush=True)
print("", flush=True)

# Run forever (blocks until Ctrl+C)
# Plugin is guaranteed non-None at this point
plugin.run_forever()
