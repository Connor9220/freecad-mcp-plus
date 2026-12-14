# GUI notes for gui_steps

What is known about driving FreeCAD's GUI with the mouse and keyboard. gui_state returns the
"All versions" section plus the one for the running version. Add to it whenever a run teaches
something; keep each note to what to do and why.

## All versions

- Find things by name, not by position: toolbar commands by command name (`PartDesign_Pad`),
  tree items by Name or Label, task panel fields by their label.
- Check boxes only toggle when the box itself is clicked; `field` and `button` already do that.
- Never use Escape or Ctrl+Z while a sketch is open: they can close the sketch. End a sketcher
  tool with a right-click in empty space; close the sketch with the task panel's OK.
- A toolbar button with a small arrow is a dropdown; `{"click": {"tool": ...}}` opens it and
  picks the command when it is not the button's current one.
- Text typed goes to whatever has the keyboard focus. After clicking a checkbox or combo in a
  task panel, the focus stays there; click into the field (or the 3D view) first.
- The model tree hides the Origin's planes until it is expanded; `tree` expands it.
- Typing `=` in a number field opens the Expression Editor. While its suggestion list is open,
  keys like Ctrl+A go to the list, not the text; type the whole expression in one go, close
  the list with a click on the text box (`{"click": {"widget": "expression"}}`, step with
  `"check": false`; the click lands where the list does not cover the box), then click the
  editor's OK. `{"button": "OK"}` keeps to the dialog on top; if its OK is disabled (the
  expression is not valid) the run stops instead of pressing the task panel's OK.
- Wayland sessions: the mouse moves through a uinput device (needs write access to
  /dev/uinput, e.g. a udev rule `KERNEL=="uinput", TAG+="uaccess"`). FreeCAD may run natively
  or on XWayland. Wayland doesn't tell FreeCAD where its windows are, so the pointer learns
  each window's place from where FreeCAD sees the cursor: the first click into a new window
  or dialog takes a few extra small moves. Text is typed through Qt (any keyboard layout);
  shortcuts like Ctrl+A use US key positions.
- An action that changes nothing stops the run; that is usually a step that was not needed
  (the popup already closed, the field already had the value). Drop it and go on.

## FreeCAD 27.1

- Workbench tabs are icons only; switch with `{"menu": "View/Workbench/Part Design"}`.
- New Sketch with nothing selected opens the Attachment panel, not a plane list: click the
  plane in the tree (`{"click": {"tree": "XY_Plane"}}`), then OK.
- The rectangle is one tool (`Sketcher_CreateRectangle`) with a Mode combo
  ("Mode (M)": "Center, width, height") and a "Rounded corners (U)" checkbox.
- The sketch closes with the task panel's OK; there is no Close button.
- External geometry: `Sketcher_Projection` (in the `Sketcher_CompExternal` dropdown), then
  click the edge (`{"sub": "Pad.Edge19"}`); turn `Sketcher_ToggleConstruction` on first so the
  projection is construction geometry, and off after. Parametric walls: constrain the new
  shape to the projected edge (`Sketcher_ConstrainDistanceX` / `...DistanceY` between two
  points opens "Insert Length": Ctrl+A, type the value, OK) instead of typing its size.
- Constraint tools stay active after their OK: right-click to end one before the next tool,
  else the next toolbar click changes nothing (same input hint).
- The input hint at the bottom of the window says what the active tool expects next
  ("pick center", "pick corner", "set corner radius"); `expect: {"hint": ...}` checks it.

## FreeCAD 26.3, 27.1

- Sketcher on-view parameter boxes (sizes typed into the 3D view) appear only after the mouse
  moves following the first click: click, then `move`, then type. The focused box's text is
  selected, so type right away, then Enter: Enter locks that value and moves the focus to the
  next box itself; after the last box the tool goes on (rectangle: size, then corner radius).
- Don't press Tab after Enter (the focus has already moved; Tab cycles back), and don't press
  End or Shift+Home in a locked box: any key but Tab unlocks it again.
- Boxes not yet typed into follow the mouse, so keep the mouse still while typing.
- Ctrl+Enter takes every box of the step at once; a shortcut, not needed.
- Unit: numbers typed into on-view boxes are in the user's unit system.
