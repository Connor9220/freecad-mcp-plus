# MCP+

## Overview

MCP+ lets AI assistants like Claude Code and Cursor work in a live FreeCAD session through the
Model Context Protocol (MCP), with CAM tools.

## Components

### MCP+ Workbench (bridge)

A FreeCAD workbench that exposes FreeCAD's functionality via XML-RPC and JSON-RPC, to callers
that present the MCP+ token. Install via the FreeCAD Addon Manager.

**Features:**

- Auto-start on FreeCAD launch (configurable)
- Status bar indicator showing connection state
- Toolbar buttons to start/stop the bridge
- Works in both GUI and headless modes

### MCP+ Server

The MCP server that connects AI assistants to the bridge. It ships inside the add-on and runs
with `uv run --project <add-on folder> freecad-mcp`.

**Capabilities:**

- 150+ CAD tools for creating and modifying geometry
- PartDesign and Sketcher support
- CAM review, post-processing and GUI-driving tools
- Export to STEP, STL, 3MF, OBJ, IGES formats
- Screenshot capture and view control (GUI mode)
- Python code execution in FreeCAD context

## Quick Start

1. Install MCP+ via the FreeCAD Addon Manager
2. Start FreeCAD (the bridge starts automatically if enabled)
3. Point your AI assistant at the add-on folder:
   `uv run --project <add-on folder> freecad-mcp`

## Documentation

See the README: <https://github.com/Connor9220/freecad-mcp-plus#readme>

## License

- Code: MIT License
- Icons: MIT (same as the code)
