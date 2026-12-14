# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

# guidriver -- drive the FreeCAD GUI from Python like a user would (for the MCP
# bridge): toolbar commands, task panel widgets, OK/Cancel, modal dialogs
# answered by rule. CAM-specific rules and checks live in guidriver.cam.
#
#   from freecad.MCPPlus import guidriver as gd
#   r = gd.run("PartDesign_Pad", modal=[gd.modal.message_box("OK")])
#   p = gd.panel()                      # the open task panel
#   p.dump()                            # pages/widgets: value, hidden, disabled
#   p.set("Length", "10 mm"); p.click("someButton")
#   p.ok()                              # the task view's real OK button
#   gd.edit(obj)                        # double-click equivalent
#
# A task as a list of steps, through Qt or the real mouse: guidriver.player (gui_steps).

from . import modal, taskpanel, widgets
from .modal import expect
from .taskpanel import edit, run, select

panel = taskpanel.current

__all__ = [
    "edit",
    "expect",
    "fresh",
    "modal",
    "panel",
    "reload",
    "run",
    "select",
    "taskpanel",
    "widgets",
]


def _reload_order(name):
    # Generic modules first, then guidriver.cam's (deepest first), packages
    # last, so `from .x import f` bindings pick up the reloaded functions.
    parts = name.split(".")[__name__.count(".") :]
    cam = len(parts) > 1 and parts[1] == "cam"
    return (cam, -len(parts), name)


_MTIMES: dict = {}  # module name -> source mtime when last loaded


def fresh(*names):
    """Import these guidriver modules, reloading any whose source changed since it was loaded.

    So an edited player.py or input.py takes effect on the next MCP call, without
    restarting FreeCAD. Give the modules in import order: once one is reloaded, the ones
    after it are too, as they hold names imported from it. A module already loaded before
    the first call here is reloaded once, as its file may have changed since. Returns the
    last module.
    """
    import importlib
    import os
    import sys

    module = None
    changed = False
    for name in names:
        full = f"{__name__}.{name}"
        loaded = full in sys.modules
        module = importlib.import_module(full)
        mtime = os.stat(module.__file__).st_mtime
        if changed or (loaded and _MTIMES.get(name) != mtime):
            module = importlib.reload(module)
            changed = True
        _MTIMES[name] = mtime
    return module


def reload():
    """Reload all guidriver modules (after editing them)."""
    import importlib
    import sys

    for name in sorted(
        [n for n in sys.modules if n.startswith(__name__ + ".")], key=_reload_order
    ):
        importlib.reload(sys.modules[name])
    return importlib.reload(sys.modules[__name__])
