# MCP+ Release Notes

## Version 0.8.2 (2026-12-17)

### Changed

- Housekeeping.
- MCP+ passes the security scan FreeCAD's add-on reports run (bandit) with no findings. Tests use
  fake paths instead of `/tmp`, and the intentional spots (running sent Python, the token-checked
  XML-RPC, fixed `subprocess` calls) are marked with their reasons.

### Removed

- The Docker image files and the old PyPI and Docker release recipes, which MCP+ doesn't use.
- The Safety CLI check, which needed an account.

## Version 0.8.1 (2026-12-15)

### Fixed

- A long `gui_steps` run could stop partway with "already deleted" or "'QWidget' object has no
  attribute ..." when it opened a Python task panel again (seen with CAM's Tool Controller editor
  and Profile). The way the GUI tools (`gui_steps`, `gui_panel`, `gui_health`, ...) searched for
  widgets made PySide keep a closed panel's wrappers, and the next panel could get the old ones.
  They now walk the widget tree in a way that leaves the wrappers alone.
- `gui_steps`: a sketch point outside the view no longer fails with a Coin argument error when
  the view zooms out to reach it.
- Windows: the MCP server no longer fails at startup with `No module named 'resource'`. The
  headless runner (`fc_eval`, `cam_tests`) runs there at below-normal priority, with no memory
  cap, and a timeout kills its process tree.
- The server builds from an install with no git history, such as the Addon Manager's copy. Before,
  `uv run --project <add-on>` failed with "setuptools-scm was unable to detect version". The
  version now comes from the add-on's own.
- A first start could fail on Windows when uv picked Python 3.15, for which `pywin32` (needed by
  the MCP SDK there) has no build yet. The add-on now tells uv to use Python 3.13
  (`.python-version`).
- macOS: a headless run (`fc_eval`, `cam_tests`) carries on without its memory cap when the system
  refuses one, instead of failing before FreeCAD starts.

### Changed

- The live checks also see the camera, the view on top, the tab shown and non-modal windows
  (such as the toolbit selector), and a change must still be there 100 ms later, so a hover hint
  that comes and goes doesn't count.
- A field named by its label is the widget next to that label in the layout. The label's buddy
  is no longer looked at.

## Version 0.8.0 (2026-12-14)

### Added

- **GUI steps** (`gui_steps`): plays a list of GUI steps (toolbar buttons, menus, tree items, task panel
  fields, sketch points, keys, typing) in one call, two ways:
  - `mode="qt"` (default): fast, through FreeCAD and Qt, no mouse.
  - `mode="mouse"`: the real pointer and keyboard, so you can watch it work. Pace `fast`
    (default), or `teach` / `demo` with a caption for each step; press Space to pause.
- Every action is checked against what FreeCAD shows (input hint, undo, edit mode, task panel,
  dialogs, Report view), and a step can say what it expects. A failed step reports what FreeCAD
  showed before and after it.
- **GUI state** (`gui_state`): what FreeCAD's GUI shows right now, with notes on driving this FreeCAD version.
- **Recording** (`gui_record_start`, `gui_record_stop`): record FreeCAD's display into an .mp4 while any
  tool works (X11, needs ffmpeg). `gui_steps` can record a run too.
- Mouse runs work in a Wayland session through `/dev/uinput` (needs write access to it).

### Changed

- A mouse run, recording your screen and `python` steps ask first, like the AI's code ("This
  session" or "Always" stops the asking). Mode `qt` doesn't ask, and refuses typing into the
  Python console or running macros.

### Removed

- `cam_record_demo`: `gui_steps` with `record` replaces it.

## Version 0.7.4 (2026-12-14)

### Fixed

- Socket mode (`FREECAD_MODE=socket`): a run longer than 30 s no longer leaves the connection one
  answer behind, which made every later call fail ("up but not responding") until the bridge was
  restarted. Runs wait their own time, and a request given up on closes the connection; the next
  call connects again.
- Socket mode: the first call after FreeCAD restarts connects again instead of failing. Calls that
  arrive together share one new connection, and a call waiting behind one that failed gets a
  "Connection lost" error, not an internal one.
- Stopping the bridge while a client is connected no longer prints a "Task was destroyed but it is
  pending" traceback, even when it is stopped twice.
- **MCP+ Bridge Status** also says whether the bridge is busy and for how long, how many requests
  wait, and any dialog or approval a run waits on. (A run that keeps FreeCAD busy the whole time
  holds the menu too; Bridge Status answers once FreeCAD is free again.)
- Refusing a **Listen on** address that wasn't accepted now says how to accept it without the GUI
  (the `AcceptedListenAddresses` preference).
- The Addon Manager shows the README's robot logo, and every feature name in bold.

## Version 0.7.3 (2026-12-14)

### Added

- Setting **Listen on** to an address besides localhost shows a warning first; the bridge listens
  there only once you accept it.

### Fixed

- The bridge no longer writes to FreeCAD's status bar every five seconds; the status indicator
  stays.
- `package.xml` has no `<subdirectory>`, so the add-on's module names stay off `sys.path`.
- The repository URLs in `package.xml` match the GitHub name's case, so the Addon Manager no
  longer warns that they differ.

## Version 0.7.2 (2026-12-07)

### Changed

- **MCP+ Bridge Preferences...** opens the MCP+ page in Edit > Preferences instead of its own
  dialog.
- The status bar indicator uses the theme's colors.
- `package.xml` lists CAM and Draft as optional dependencies.

## Version 0.7.1 (2026-12-02)

### Added

- **Approval before AI code runs**: FreeCAD shows the code and asks before `execute_python`,
  `execute_python_file`, `safe_execute`, `run_macro` or `fc_eval` runs it (once, this session or
  always; Cancel by default). Headless FreeCAD refuses unless **Headless AI Permission** allows it.
- **One undo step per run**: everything a run changes undoes in one step.
- **Signed requests and answers**: every request and answer is signed with the token, which can't be
  turned off. Unsigned requests, GETs and requests from web pages get a 403.
- **Remote connections**: Listen on takes localhost plus one other address, encrypted with TLS-PSK;
  FreeCAD asks the first time each other computer connects.
- **SECURITY.md** with supported versions and how to report a vulnerability.

### Changed

- Agent files live in a private work dir instead of `/tmp`.
- Importing the add-on starts nothing; auto-start runs from the workbench at GUI startup.
- The bridge scripts no longer change `sys.path`.

### Fixed

- Running `blocking_bridge.py` or `startup_bridge.py` from a plain checkout broke the bridge's
  relative imports, so approvals were denied.
- The screenshot temp file is removed when saving the image fails.

## Version 0.7.0 (2026-10-28)

First stable release of MCP+.

- CAM tools, GUI health tools and GuiDriver for FreeCAD CAM
- Per-user auth token required by default; settings under Edit > Preferences > MCP+
- Paged non-blocking output for long Python runs
- Fixes for pad/revolve/groove, sketch info, screenshots and package.xml

## Version 0.6.2 (2026-01-18)

This release fixes some auto-start issues and improves the overall startup experience across all supported modes.

### Added

- No new features in this release.

### Changed

- **Repository restructured**: This addon now focuses solely on the MCP Bridge Workbench. Standalone macros have been moved to dedicated repositories for independent release cycles.
- **Cleaner startup messages**: Removed duplicate success messages when bridge auto-starts.

### Fixed

- **Auto-start not working at FreeCAD startup**: Fixed bug where auto-start only worked when manually selecting the workbench. For FreeCAD workbench addons, `Init.py` does NOT run at startup - only `InitGui.py` module-level code runs. Auto-start logic has been moved to `InitGui.py`.
- **Status bar not appearing after auto-start**: The status bar widget now syncs immediately after the bridge starts, instead of on a timer that ran before the bridge was ready.
- **Integration test crashes**: Fixed race condition where the bridge could start before `FreeCAD.GuiUp` was `True`, causing Qt operations to run on a background thread and crash FreeCAD. Auto-start is now deferred with `QTimer.singleShot()` to allow the GUI to stabilize.

### Note

The standalone macros (Cut Object for Magnets and Multi Export) are now maintained in separate repositories:

- [freecad-macro-cut-for-magnets](https://github.com/spkane/freecad-macro-cut-for-magnets)
- [freecad-macro-3d-print-multi-export](https://github.com/spkane/freecad-macro-3d-print-multi-export)

Each macro can now be installed independently via the FreeCAD Addon Manager.

## Version 0.6.1 (2026-01-12)

Release notes for changes between v0.5.0-beta and v0.6.1.

### Major Change: Macro to Workbench

The MCP Bridge has been completely rewritten from a simple macro (`Start MCP Bridge`) to a full **FreeCAD Workbench**. This provides:

- Native FreeCAD Addon Manager installation
- Integrated toolbar with start/stop/status controls
- Preferences panel for configuration
- Real-time status widget showing connection state
- Proper lifecycle management with FreeCAD

### Added

- **FreeCAD Workbench**: Full workbench with toolbar, icons, and menus
- **Addon Manager support**: Install directly from FreeCAD's Addon Manager
- **Preferences panel**: Configure ports, auto-start, and logging from Edit > Preferences
- **Status widget**: Real-time display of bridge status, connected clients, and uptime
- **Auto-start option**: Optionally start the bridge automatically when FreeCAD launches
- **Start/Stop commands**: Toolbar buttons and menu items to control the bridge
- **Custom icons**: Professional SVG icons for all commands and status indicators
- **GUI mode support**: Full integration with FreeCAD's 3D view for screenshots
- **Headless mode support**: Works with `freecadcmd` for automation pipelines

### Changed

- **Architecture**: Complete rewrite from single macro to modular workbench structure
- **Server code**: Bridge server now lives in `freecad_mcp_bridge/` package within the addon
- **Configuration**: Settings now stored in FreeCAD's preference system instead of environment variables
- **Startup behavior**: Bridge waits for GUI initialization before starting (prevents crashes)

### Fixed

- **GUI crash on macOS**: Fixed race condition where bridge started before Qt event loop was ready
- **Thread safety**: All FreeCAD operations now execute on the main thread via queue processor
- **Startup timeout**: Increased GUI wait timeout to 60 seconds for slow FreeCAD startups
- **Clean shutdown**: Proper cleanup of servers and threads when FreeCAD exits

### Removed

- **Start MCP Bridge macro**: Replaced by the workbench (macro no longer needed)

### Installation

**Via FreeCAD Addon Manager (Recommended):**

1. Open FreeCAD
2. Go to Tools > Addon Manager
3. Search for "Robust MCP Bridge"
4. Click Install
5. Restart FreeCAD

**Manual Installation:**

Copy the `FreecadRobustMCPBridge` folder to your FreeCAD Mod directory:

- **macOS**: `~/Library/Application Support/FreeCAD/Mod/`
- **Linux**: `~/.local/share/FreeCAD/Mod/`
- **Windows**: `%APPDATA%/FreeCAD/Mod/`

### Upgrade Notes

- **Uninstall the old macro**: If you had `StartMCPBridge.FCMacro`, you can delete it
- **Auto-start disabled by default**: Enable in Preferences if you want the bridge to start automatically
- **Same ports**: Default ports remain 9875 (XML-RPC) and 9876 (JSON-RPC Socket)
