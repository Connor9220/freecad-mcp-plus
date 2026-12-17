# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
# SPDX-FileNotice: Part of MCP+.

"""GuiDriver's step player: a task as a list of steps, done in FreeCAD's GUI.

Mode "qt" does each step through Qt and FreeCAD directly (nothing moves on screen); mode
"mouse" does it with the real pointer and keyboard (see :mod:`input`), at a pace a person
can follow, with captions and Space to pause. Both find their targets by name when the
step runs, and check after every action that FreeCAD changed (input hint, undo stack,
editor, task panel, focus, values, selection, Report view errors); a run stops at the
first action that did nothing.

The GUI thread is never blocked: every step is a chain of small actions run one after
another by ``QTimer.singleShot``, so a bridge call only starts the run and returns; the
server reads :func:`status`. Entry points: :func:`probe`, :func:`start`, :func:`status`,
:func:`abort`, :func:`gui_state`. Results are XML-RPC safe (string keys).
"""

import contextlib
import html
import os
import re
import time
import traceback

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtGui, QtWidgets

from . import widgets
from .input import _cursor, _type_qt, for_display, input_backend, keys_qt

CAPTION_NAME = "mcpStepsCaption"
_VIEWPORT_NAME = "qt_scrollarea_viewport"  # Qt's name for a scroll area's viewport
STALE_S = 60.0  # a "running" run with no activity for this long can be replaced


FIND_MS = 2000  # how long a click waits for its target to appear
WAIT_STEP_MS = (
    1000  # long waits go in pieces: a pause takes hold, and the run stays live
)
SETTLE_MS = 1500  # how long a live action has to show an effect
# live actions that must change something FreeCAD shows (else the run stops)
EFFECT_ACTIONS = (
    "click",
    "double_click",
    "right_click",
    "menu",
    "type",
    "key",
    "field",
    "property",
    "command",
    "click_tree",
    "click_button",
    "panel_combo",
)
ZOOM_OUT = 1.5  # camera height factor per zoom-out step toward an off-view point
ZOOM_TRIES = 12

_VIEWS = {
    "iso": "viewIsometric",
    "isometric": "viewIsometric",
    "front": "viewFront",
    "top": "viewTop",
    "right": "viewRight",
    "left": "viewLeft",
    "rear": "viewRear",
    "bottom": "viewBottom",
}


def _alive(w):
    """False for a Python wrapper whose Qt object was already deleted."""
    if w is None:
        return False
    try:
        import shiboken6 as shiboken
    except ImportError:
        try:
            import shiboken2 as shiboken
        except ImportError:
            shiboken = None
    if shiboken is not None:
        return shiboken.isValid(w)
    try:
        w.objectName()
        return True
    except RuntimeError:
        return False


def _mw():
    return FreeCADGui.getMainWindow()


# ---------------------------------------------------------------- action queue
class Queue:
    """Chain of (delay_ms, fn) actions, each run on a QTimer after the previous one."""

    def __init__(self, run, on_done=None, root=None):
        self.run = run
        self.items = []
        self.on_done = on_done
        self.root = root or self  # the queue that is actually running

    def add(self, delay, fn=None):
        """Run fn (default: nothing) delay ms after the previous action."""
        self.items.append((int(delay), fn or (lambda: None)))
        return self

    def wait(self, ms):
        """Pause for ms, scaled by the run's pace."""
        ms = int(ms * self.run.scale)
        while ms > WAIT_STEP_MS:
            self.add(WAIT_STEP_MS)
            ms -= WAIT_STEP_MS
        return self.add(ms)

    def defer(self, builder, delay=0):
        """builder(sub_queue) runs when reached; the actions it adds run next."""

        def expand():
            sub = Queue(self.run, root=self.root)
            builder(sub)
            self.root.items[0:0] = sub.items

        return self.add(delay, expand)

    def click(
        self, target_fn, glide_ms=None, b=1, on_fail=None, what="click", double=False
    ):
        """Glide to target_fn() -> (x, y) and click (button b, twice if double; b 0 moves only).

        A target that is not there yet (LookupError) is looked for again for FIND_MS.
        If it is still not found, nothing is clicked; the error is recorded and
        on_fail() runs instead.
        """
        run = self.run
        ms = int(run.glide_ms if glide_ms is None else glide_ms)

        def begin(next_):
            deadline = time.time() + FIND_MS / 1000
            st = {"i": 0, "n": max(1, ms // 16), "presses": 0}

            def fail(exc):
                run.last_click_ok = False
                if on_fail is None:
                    run.error(f"{what}: {exc}")
                else:
                    try:
                        on_fail()
                        run.note(f"{what}: {exc}; done without the mouse")
                    except Exception as exc2:
                        run.error(f"{what}: {exc}; fallback failed: {exc2}")
                next_()

            def locate():
                if run.stopped:
                    return
                try:
                    st["to"] = target_fn()
                except LookupError as exc:
                    if time.time() < deadline:
                        QtCore.QTimer.singleShot(100, locate)
                    else:
                        fail(exc)
                    return
                except Exception as exc:
                    fail(exc)
                    return
                st["from"] = _cursor()
                tick()

            def tick():
                if run.stopped:
                    return
                st["i"] += 1
                t = st["i"] / st["n"]
                s = t * t * (3 - 2 * t)
                (x0, y0), (x1, y1) = st["from"], st["to"]
                run.x.move(x0 + (x1 - x0) * s, y0 + (y1 - y0) * s)
                if st["i"] < st["n"]:
                    QtCore.QTimer.singleShot(16, tick)
                    return
                try:
                    run.x.land(x1, y1)
                except LookupError as exc:
                    fail(exc)
                    return
                if b == 0:
                    run.last_click_ok = True
                    next_()
                else:
                    QtCore.QTimer.singleShot(60, press)

            def press():
                run.x.button(True, b)
                QtCore.QTimer.singleShot(70, release)

            def release():
                run.x.button(False, b)
                st["presses"] += 1
                if double and st["presses"] < 2:
                    # Qt needs a short gap to see two clicks as a double-click
                    QtCore.QTimer.singleShot(90, press)
                    return
                run.last_click_ok = True
                next_()

            locate()

        self.items.append((0, ("async", begin)))
        return self

    def poll(self, ready, ms, on_timeout):
        """Wait (up to ms) until ready() is true; then go on, else on_timeout() first."""
        run = self.run

        def begin(next_):
            deadline = time.time() + ms / 1000

            def look():
                if run.stopped:
                    return
                try:
                    if ready():
                        next_()
                        return
                except Exception as exc:
                    run.error(f"{type(exc).__name__}: {exc}")
                    next_()
                    return
                if time.time() < deadline:
                    QtCore.QTimer.singleShot(100, look)
                    return
                try:
                    on_timeout()
                except Exception as exc:
                    run.error(str(exc))
                next_()

            look()

        self.items.append((0, ("async", begin)))
        return self

    def until(self, find, what):
        """Wait (up to FIND_MS) until find() stops raising LookupError."""
        last = {}

        def found():
            try:
                find()
            except LookupError as exc:
                last["exc"] = exc
                return False
            return True

        return self.poll(
            found, FIND_MS, lambda: self.run.error(f"{what}: {last['exc']}")
        )

    def type(self, text, per=None):
        """Type text key by key (Shift for capitals and shifted symbols)."""
        per = self.run.type_ms if per is None else per
        for ch in str(text):

            def press(c=ch):
                if c == " ":
                    self.run.own_spaces += 1  # not the user's Space (pause)
                if self.run.x is None:
                    _type_qt(c)
                else:
                    self.run.x.type_char(c)

            self.add(per, press)
        return self

    def keys(self, *combo):
        """Press a key combination such as Control_L + a."""

        def f():
            x = self.run.x
            if x is None:
                keys_qt(*combo)
                return
            self.run.own_spaces += sum(1 for k in combo if k.lower() == "space")
            pressed = []
            try:
                for k in combo:
                    x.key(k, True)
                    pressed.append(k)
            finally:
                # never leave a key (Ctrl...) held down on the user's keyboard
                for k in reversed(pressed):
                    x.key(k, False)

        return self.add(80, f)

    def start(self):
        """Run the chain (returns at once)."""
        self._next()

    def _next(self):
        run = self.run
        if run.stopped:
            return
        if run.failed:
            run.fail()
            return
        if run.paused:
            run.touch()  # paused by the user, not stale
            QtCore.QTimer.singleShot(100, self._next)
            return
        run.touch()
        run.keep_caption_on_top()
        if not self.items:
            if self.on_done:
                QtCore.QTimer.singleShot(0, self.on_done)
            return
        delay, fn = self.items.pop(0)
        if isinstance(fn, tuple):  # async action: calls next_ itself
            QtCore.QTimer.singleShot(delay, lambda: self._guard_async(fn[1]))
            return

        def go():
            if run.stopped:
                return
            try:
                fn()
            except Exception as exc:
                run.error(f"{type(exc).__name__}: {exc}")
            finally:
                self._next()

        QtCore.QTimer.singleShot(delay, go)

    def _guard_async(self, begin):
        if self.run.stopped:
            return
        try:
            begin(self._next)
        except Exception as exc:
            self.run.error(f"{type(exc).__name__}: {exc}")
            self._next()


# ---------------------------------------------------------------- target finders
def _center(w, rect=None):
    r = rect if rect is not None else w.rect()
    g = w.mapToGlobal(r.center())
    return g.x(), g.y()


def _press_point(w):
    """Where a click presses w: check boxes and radio buttons on their box, else the middle.

    A click on the empty part of a wide check box does nothing.
    """
    if isinstance(w, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)):
        opt = QtWidgets.QStyleOptionButton()
        opt.initFrom(w)
        element = (
            QtWidgets.QStyle.SE_CheckBoxIndicator
            if isinstance(w, QtWidgets.QCheckBox)
            else QtWidgets.QStyle.SE_RadioButtonIndicator
        )
        return _center(w, w.style().subElementRect(element, opt, w))
    return _uncovered(w)


def _uncovered(w):
    """A point of w that nothing covers, its middle first.

    A suggestion list or menu can lie over the middle, and a click there picks from the list.
    """
    r = w.rect()
    spots = [(0.5, 0.5)] + [
        (fx, fy) for fy in (0.2, 0.5, 0.8) for fx in (0.15, 0.5, 0.85)
    ]
    for fx, fy in spots:
        g = w.mapToGlobal(QtCore.QPoint(int(r.width() * fx), int(r.height() * fy)))
        hit = QtWidgets.QApplication.widgetAt(g)
        if hit is w or (hit is not None and w.isAncestorOf(hit)):
            return g.x(), g.y()
    raise LookupError(f"{_name(w)} is covered")


def _visible_tab(names):
    """(bar, index) of a visible tab whose text is one of names, else None."""
    for bar in widgets.below(_mw(), QtWidgets.QTabBar):
        if not bar.isVisible():
            continue
        for i in range(bar.count()):
            if bar.tabText(i).replace("&", "") in names:
                return bar, i
    return None


def _tab_needs_click(names):
    found = _visible_tab(names)
    return found is not None and found[0].currentIndex() != found[1]


def _tab_target(names):
    def f():
        found = _visible_tab(names)
        if found is None:
            raise LookupError(f"tab {names[0]!r} not found")
        bar, i = found
        return _center(bar, bar.tabRect(i))

    return f


def _prop_editor():
    for t in widgets.below(_mw(), QtWidgets.QTreeView, "propertyEditorData"):
        if t.isVisible():
            return t
    raise LookupError("Property View (Data) is not visible")


def _prop_index(label, prop_name, col=1):
    p = _prop_editor()
    m = p.model()
    squeezed = prop_name.replace(" ", "")
    for g in range(m.rowCount()):
        gi = m.index(g, 0)
        for r in range(m.rowCount(gi)):
            i = m.index(r, 0, gi)
            text = str(m.data(i) or "")
            if text in (label, prop_name) or text.replace(" ", "") == squeezed:
                return m.index(r, col, gi)
    raise LookupError(f"property {label!r} is not in the Property View")


def _prop_cell(label, prop_name, xfrac=0.35):
    def f():
        p = _prop_editor()
        i = _prop_index(label, prop_name)
        p.scrollTo(i)
        r = p.visualRect(i)
        g = _viewport(p).mapToGlobal(
            QtCore.QPoint(r.left() + int(r.width() * xfrac), r.center().y())
        )
        return g.x(), g.y()

    return f


def _tree_widget():
    for t in widgets.below(_mw(), QtWidgets.QTreeWidget):
        if t.metaObject().className() == "Gui::TreeWidget":
            return t
    raise LookupError("tree view not found")


def _tree_item(label):
    """The model tree row labeled label, in the active document's branch.

    Walks down from the document's row (child(), never parent(): with PySide 6 a parent()
    wrapper can leave the child's wrapper reading as deleted). Collapsed rows on the way are
    expanded; FreeCAD may rebuild rows then, so the search runs again.
    """

    def walk(item, trail):
        if item.text(0) == label:
            return [*trail, item]
        for k in range(item.childCount()):
            hit = walk(item.child(k), [*trail, item])
            if hit:
                return hit
        return None

    def find(expanded=False):
        t = _tree_widget()
        if not t.isVisible():
            raise LookupError("the tree view is hidden (auto-hide overlay?)")
        doc = FreeCAD.ActiveDocument
        tops = [t.topLevelItem(k) for k in range(t.topLevelItemCount())]
        roots = [r for r in tops if doc is not None and r.text(0) == doc.Label] or tops
        path = next((p for p in (walk(r, []) for r in roots) if p), None)
        if path is None:
            raise LookupError(f"tree item {label!r} not found in the active document")
        collapsed = [a for a in path[:-1] if not a.isExpanded()]
        if collapsed and not expanded:
            for a in collapsed:
                a.setExpanded(True)
            return find(expanded=True)
        it = path[-1]
        t.scrollToItem(it)
        r = t.visualItemRect(it)
        if r.isEmpty():
            raise LookupError(f"tree item {label!r} is not visible")
        g = _viewport(t).mapToGlobal(
            QtCore.QPoint(r.left() + min(40, r.width() // 2), r.center().y())
        )
        return g.x(), g.y()

    def f():
        try:
            return find()
        except RuntimeError as exc:  # rows deleted while the tree rebuilds: look again
            raise LookupError(f"tree item {label!r}: {exc}") from exc

    return f


def _popup_item(text):
    def f():
        w = QtWidgets.QApplication.activePopupWidget()
        if w is None:
            raise LookupError("no dropdown or menu is open")
        if isinstance(w, QtWidgets.QMenu):
            for a in w.actions():
                if a.isVisible() and _plain(a.text()) == _plain(text):
                    return _center(w, w.actionGeometry(a))
            raise LookupError(f"menu has no item {text!r}")
        views = (
            [w]
            if isinstance(w, QtWidgets.QAbstractItemView)
            else widgets.below(w, QtWidgets.QAbstractItemView)
        )
        view = views[0] if views else None
        if view is None:
            raise LookupError("the open popup has no item list")
        m = view.model()
        for r in range(m.rowCount()):
            i = m.index(r, 0)
            if str(m.data(i)) == str(text):
                view.scrollTo(i)
                g = _viewport(view).mapToGlobal(view.visualRect(i).center())
                return g.x(), g.y()
        raise LookupError(f"dropdown has no item {text!r}")

    return f


def _viewport(view):
    """view.viewport(), found among its children (see widgets.below)."""
    return next(c for c in widgets.kids(view) if c.objectName() == _VIEWPORT_NAME)


def _mdi_area():
    return next(iter(widgets.below(_mw(), QtWidgets.QMdiArea)), None)


def _view3d_empty():
    v = _mdi_area()
    if v is None:
        raise LookupError("no 3D view area")
    g = v.mapToGlobal(QtCore.QPoint(int(v.width() * 0.08), int(v.height() * 0.88)))
    return g.x(), g.y()


def _all_widgets(cls):
    """Widgets of class cls in the visible windows, the main window's first."""
    seen = {}
    for top in [_mw(), *QtWidgets.QApplication.topLevelWidgets()]:
        if _alive(top) and top.isVisible():
            for w in widgets.below(top, cls):
                seen.setdefault(id(w), w)
    return list(seen.values())


def _button(text):
    """Where to press the button :func:`_find_button` finds."""
    return lambda: _press_point(_find_button(text))


def _find_button(text):
    """A visible button with this text; a dialog on top that has one keeps the choice to it.

    Never fall through to the main window's button of the same name: a disabled OK in the
    Expression Editor must not press the task panel's OK.
    """
    app = QtWidgets.QApplication
    on_top = [w for w in (app.activeModalWidget(), app.activeWindow()) if w is not None]
    named = [
        b
        for b in _all_widgets(QtWidgets.QAbstractButton)
        if b.isVisible() and b.text().replace("&", "") == text
    ]
    dialog = [b for b in named if b.window() in on_top and b.window() is not _mw()]
    found = dialog or named
    enabled = [b for b in found if b.isEnabled()]
    if enabled:
        return enabled[0]
    if found:
        raise LookupError(f"button {text!r} is disabled")
    raise LookupError(f"no visible button {text!r}")


def _named_widget(name):
    found = [w for w in _all_widgets(QtWidgets.QWidget) if w.objectName() == name]
    if not found:
        raise LookupError(f"no widget named {name!r}")
    visible = [w for w in found if w.isVisible()]
    return (visible or found)[0]


def _tab_of(w):
    """Target for the QTabWidget tab that holds w, or None if w is not in one."""
    node = w
    while node is not None:
        p = node.parentWidget()
        if isinstance(p, QtWidgets.QStackedWidget) and isinstance(
            p.parentWidget(), QtWidgets.QTabWidget
        ):
            tw = p.parentWidget()
            idx = tw.indexOf(node)
            if tw.currentIndex() == idx:
                return None
            bar = widgets.kids(tw, QtWidgets.QTabBar)[0]
            return lambda: _center(bar, bar.tabRect(idx))
        node = p
    return None


def _plain(text):
    """Menu, button and label text without accelerators, shortcuts, a trailing colon or dots."""
    text = str(text).split("\t")[0].replace("&", "").strip()
    return text.rstrip(":").rstrip(".…").strip().lower()


def _toolbar_button(cmd):
    def f():
        for b in widgets.below(_mw(), QtWidgets.QToolButton):
            if b.isVisible() and any(a.objectName() == cmd for a in b.actions()):
                return _center(b)
        raise LookupError(f"no visible toolbar button for {cmd}")

    return f


def _toolbar_group(cmd):
    """(button, action) for a visible toolbar dropdown that holds cmd, else None."""
    for b in widgets.below(_mw(), QtWidgets.QToolButton):
        for menu in widgets.kids(b, QtWidgets.QMenu) if b.isVisible() else ():
            for a in menu.actions():
                if a.objectName() == cmd:
                    return b, a
    return None


def _menu_bar():
    return widgets.kids(_mw(), QtWidgets.QMenuBar)[0]


def _menubar_item(text):
    def f():
        bar = _menu_bar()
        for a in bar.actions():
            if a.isVisible() and _plain(a.text()) == _plain(text):
                return _center(bar, bar.actionGeometry(a))
        raise LookupError(f"no menu {text!r} in the menu bar")

    return f


def _view_item(text):
    """Where to click the row :func:`_find_view_item` finds."""

    def f():
        v, i = _find_view_item(text)
        v.scrollTo(i)
        return _center(_viewport(v), v.visualRect(i))

    return f


def _find_view_item(text):
    """(view, index): a row in a visible list or tree view (not the model tree) whose text
    is or starts with text."""
    key, seen = _plain(text), []
    for v in _all_widgets(QtWidgets.QAbstractItemView):
        m = v.model() if v.isVisible() else None
        if m is None or v.metaObject().className() == "Gui::TreeWidget":
            continue
        for r in range(m.rowCount()):
            i = m.index(r, 0)
            seen.append(str(m.data(i) or ""))
            if _plain(seen[-1]).startswith(key):
                return v, i
    raise LookupError(f"no visible list item {text!r}; items: {seen[:20]}")


def _input_showing(text):
    """A visible text or number field whose text starts with text.

    For fields with no name or label, such as the Sketcher's on-view boxes.
    """

    def f():
        key = str(text).strip()
        for w in _all_widgets(QtWidgets.QWidget):
            if isinstance(w, _TEXT_INPUTS) and w.isVisible():
                shown = w.text() if hasattr(w, "text") else w.toPlainText()
                if str(shown).strip().startswith(key):
                    return _center(w)
        raise LookupError(f"no visible field showing {text!r}")

    return f


def _visible_widget(name):
    def f():
        for w in _all_widgets(QtWidgets.QWidget):
            if w.objectName() == name and w.isVisible():
                return _uncovered(w)
        raise LookupError(f"no visible widget named {name!r}")

    return f


def _layout_neighbor(label):
    """The widget laid out right of label in its form, grid or row layout, else None.

    Told from the layout positions of the label's siblings: itemAt() and widget() would tie
    the wrappers together (see widgets.below).
    """
    parent = label.parentWidget()
    if parent is None:
        return None
    siblings = widgets.kids(parent)
    for lay in widgets.below(parent, QtWidgets.QLayout, through=QtWidgets.QLayout):
        idx = lay.indexOf(label)
        if idx < 0:
            continue
        form = isinstance(lay, QtWidgets.QFormLayout)
        grid = isinstance(lay, QtWidgets.QGridLayout)
        at = lay.getItemPosition(idx) if form or grid else None

        def beside(item):
            i = lay.indexOf(item)
            if i < 0:
                return False
            if form:
                return lay.getItemPosition(i) == (
                    at[0],
                    QtWidgets.QFormLayout.FieldRole,
                )
            if grid:
                row, col, rows, cols = lay.getItemPosition(i)
                return row <= at[0] < row + rows and col <= at[1] + at[3] < col + cols
            return i == idx + 1

        for item in [*siblings, *widgets.kids(lay, QtWidgets.QLayout)]:
            if not beside(item):
                continue
            if isinstance(item, QtWidgets.QWidget):
                return item
            inside = [w for w in siblings if item.indexOf(w) >= 0]
            if inside:  # a nested row: its first widget
                return min(inside, key=item.indexOf)
    return None


def _field_widget(name):
    """The visible input widget called name (objectName), or labeled name."""
    for w in _all_widgets(QtWidgets.QWidget):
        if w.objectName() == name and w.isVisible():
            return w
    key = _plain(name)
    for b in _all_widgets(QtWidgets.QAbstractButton):
        if b.isVisible() and b.isCheckable() and _plain(b.text()) == key:
            return b
    for lab in _all_widgets(QtWidgets.QLabel):
        if lab.isVisible() and _plain(lab.text()) == key:
            w = _layout_neighbor(lab)
            if w is not None and w.isVisible():
                return w
    raise LookupError(f"no visible field {name!r}")


def _graphics_view():
    gdoc = FreeCADGui.ActiveDocument
    view = gdoc.activeView() if gdoc else None
    if view is None or not hasattr(view, "graphicsView"):
        raise LookupError("no active 3D view")
    # FreeCAD holds the graphics view's wrapper as long as the view lives
    return view, view.graphicsView().viewport()


def _screen_point(vp, px, py):
    """Global screen position of viewport pixel (px, py) (Coin: origin bottom left).

    LookupError when it is outside the 3D view or covered (e.g. by an overlay panel).
    """
    dpr = vp.devicePixelRatioF()
    x, y = px / dpr, vp.height() - py / dpr
    if not (2 <= x < vp.width() - 2 and 2 <= y < vp.height() - 2):
        raise LookupError("the point is outside the 3D view")
    g = vp.mapToGlobal(QtCore.QPoint(round(x), round(y)))
    if QtWidgets.QApplication.widgetAt(g) is not vp:
        raise LookupError("the point is covered by a panel")
    return g.x(), g.y()


def _zoom_out(view):
    cam = view.getCameraNode()
    if hasattr(cam, "height"):  # orthographic
        cam.height.setValue(float(cam.height.getValue()) * ZOOM_OUT)
    else:
        view.zoomOut()


def _world_point(fn):
    """Target at the 3D point fn() returns; zooms out until the point is in view."""

    def f():
        view, vp = _graphics_view()
        for _ in range(ZOOM_TRIES):
            px, py = view.getPointOnViewport(fn())
            try:
                return _screen_point(vp, px, py)
            except LookupError:
                _zoom_out(view)
        return _screen_point(vp, *view.getPointOnViewport(fn()))

    return f


def _sketch_point(x, y):
    def at():
        gdoc = FreeCADGui.ActiveDocument
        vp = gdoc.getInEdit() if gdoc else None
        sk = getattr(vp, "Object", None)
        if sk is None or not sk.isDerivedFrom("Sketcher::SketchObject"):
            raise LookupError("no sketch is open for editing")
        return sk.getGlobalPlacement().multVec(FreeCAD.Vector(float(x), float(y), 0))

    return _world_point(at)


def _element_samples(el):
    """Points on a face, edge or vertex, the most central first."""
    if el.ShapeType == "Vertex":
        return [el.Point]
    if el.ShapeType == "Edge":
        a, b = el.FirstParameter, el.LastParameter
        pts = [el.valueAt(a + (b - a) * k / 20) for k in range(1, 20)]
        return sorted(pts, key=lambda p: (p - el.valueAt((a + b) / 2)).Length)
    verts, tris = el.tessellate(0.2)
    centers = [(verts[i] + verts[j] + verts[k]) * (1 / 3) for i, j, k in tris]
    c = el.CenterOfMass
    return sorted(centers, key=lambda p: (p - c).Length)[:200]


def _element_target(ref):
    """Target on a visible spot of a face, edge or vertex: "Pad.Face6" (Name or Label)."""
    obj_ref, _, sub = str(ref).rpartition(".")

    def f():
        if not obj_ref:
            raise ValueError(
                f"{ref!r}: use Object.Face6, Object.Edge3 or Object.Vertex1"
            )
        obj = _find_object(obj_ref)
        el = obj.Shape.getElement(sub).copy()
        # Shape includes the object's own placement; add its containers' (Body, Part)
        outer = obj.getGlobalPlacement().multiply(obj.Placement.inverse())
        el.transformShape(outer.toMatrix())
        view, vp = _graphics_view()
        for p in _element_samples(el):
            px, py = view.getPointOnViewport(p)
            try:
                target = _screen_point(vp, px, py)
            except LookupError:
                continue
            info = view.getObjectInfo((px, py))
            if info and info.get("Object") == obj.Name and info.get("Component") == sub:
                return target
        raise LookupError(f"{obj.Label}.{sub} is not visible in the 3D view")

    return f


def _close_popup():
    w = QtWidgets.QApplication.activePopupWidget()
    if w is not None:
        w.close()
        return True
    return False


# ---------------------------------------------------------------- properties
def _find_object(ref):
    doc = FreeCAD.ActiveDocument
    if doc is None:
        raise LookupError("no active document")
    obj = doc.getObject(ref)
    if obj is None:
        matches = doc.getObjectsByLabel(ref)
        obj = matches[0] if matches else None
    if obj is None:
        raise LookupError(f"no object {ref!r} in {doc.Name}")
    return obj


def _find_property(obj, name):
    squeezed = str(name).replace(" ", "")
    for p in obj.PropertiesList:
        if p in (name, squeezed) or p.lower() == squeezed.lower():
            return p
    raise LookupError(f"{obj.Label} has no property {name!r}")


def _as_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "checked")
    return bool(value)


def _with_units(obj, prop, value):
    """Text to type: bare numbers get an explicit unit.

    The Property View shows (and parses) values in the user's unit schema, which
    is often inches.
    """
    text = str(value).strip()
    cur = getattr(obj, prop)
    if not isinstance(cur, FreeCAD.Units.Quantity):
        return text
    try:
        float(text)
    except ValueError:
        return text  # already carries a unit (or is an expression)
    for suffix in ("mm", "deg", "mm/min", "s"):
        with contextlib.suppress(Exception):
            if cur.Unit == FreeCAD.Units.Quantity(f"1 {suffix}").Unit:
                return f"{text} {suffix}"
    return text


def _value_matches(obj, prop, kind, value):
    cur = getattr(obj, prop)
    if kind == "bool":
        return bool(cur) == _as_bool(value)
    if kind == "enum":
        return str(cur) == str(value)
    if isinstance(cur, FreeCAD.Units.Quantity):
        try:
            want = FreeCAD.Units.Quantity(str(value))
        except Exception:
            return False
        return abs(cur.Value - want.Value) <= 1e-6 * max(1.0, abs(want.Value))
    if isinstance(cur, bool):
        return cur == _as_bool(value)
    if isinstance(cur, (int, float)):
        try:
            return abs(float(cur) - float(value)) <= 1e-9 * max(1.0, abs(float(value)))
        except ValueError:
            return False
    return str(cur) == str(value)


def _set_directly(obj, prop, kind, value):
    cur = getattr(obj, prop)
    if kind == "bool":
        setattr(obj, prop, _as_bool(value))
    elif kind == "enum" or isinstance(cur, FreeCAD.Units.Quantity):
        setattr(obj, prop, str(value))
    elif isinstance(cur, bool):
        setattr(obj, prop, _as_bool(value))
    elif isinstance(cur, int):
        setattr(obj, prop, int(float(value)))
    elif isinstance(cur, float):
        setattr(obj, prop, float(value))
    else:
        setattr(obj, prop, value)


# ---------------------------------------------------------------- the run
class _SpacePause(QtCore.QObject):
    """The user's Space pauses or resumes the run; the run's own Space keys pass through.

    Installed on the application while the run lasts. The Space is eaten, so FreeCAD's own
    Space (show/hide) does not act on it.
    """

    def __init__(self, run):
        super().__init__()
        self.run = run
        self.eating = False  # the Space now going through is the user's
        self.last = None  # (event type, timestamp) of that key event
        QtWidgets.QApplication.instance().installEventFilter(self)

    def remove(self):
        """Stop listening for Space."""
        with contextlib.suppress(Exception):
            QtWidgets.QApplication.instance().removeEventFilter(self)

    def eventFilter(self, watched, event):
        """Space presses from the user toggle the pause."""
        kind = event.type()
        if kind not in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            return False
        if event.key() != QtCore.Qt.Key_Space or event.isAutoRepeat():
            return False
        # Qt hands one key to the window, the widget and maybe its parents: decide once
        seen = (int(kind.value if hasattr(kind, "value") else kind), event.timestamp())
        if seen == self.last:
            return self.eating
        self.last = seen
        run = self.run
        if kind == QtCore.QEvent.KeyPress:
            if run.own_spaces > 0:
                run.own_spaces -= 1
                self.eating = False
                return False
            self.eating = True
            run.toggle_pause()
        return self.eating


class Run:
    """One run: steps, caption, log. Lives on FreeCADGui._mcp_steps.

    Stops at the first action that fails or changes nothing, and reports the document's
    new and broken objects at the end.
    """

    def __init__(
        self,
        steps,
        mode="qt",
        title=None,
        hold_ms=0,
        glide_ms=120,
        scale=0.35,
        type_ms=15,
        captions=False,
        pausable=False,
    ):
        self.steps = steps
        self.mode = mode
        self.direct = mode == "qt"
        self.title = title or ""
        self.hold_ms = int(hold_ms)
        self.glide_ms = int(glide_ms)
        self.display = os.environ.get("DISPLAY")
        self.scale = float(scale)
        self.type_ms = int(type_ms)
        self.captions = bool(captions)
        self.x = None if self.direct else for_display(self.display)
        doc = FreeCAD.ActiveDocument
        self.doc_before = {o.Name for o in doc.Objects} if doc else set()
        self.failed = False
        self.gui = None
        self.before = None  # GUI state before the live action now running
        self.noop = False  # the action found nothing to do (field already set)
        self.paused = False
        self.own_spaces = 0  # Space presses the run itself sent (not a pause)
        self.cap = None  # the caption shown: (caption, detail, n, total)
        self.space = _SpacePause(self) if pausable else None
        self.step_start = None  # ... and before the current step
        self.report_len = len(_report_text())
        self.state = "starting"
        self.stopped = False
        self.i = 0
        self.t_start = time.time()
        self.t_first = None
        self.t_done = None
        self.last = time.time()
        self.log = []
        self.cur = None
        self.errors = []
        self.last_click_ok = False
        self.label = None
        self.ns = {
            "__builtins__": __builtins__,
            "FreeCAD": FreeCAD,
            "App": FreeCAD,
            "FreeCADGui": FreeCADGui,
            "Gui": FreeCADGui,
            "QtCore": QtCore,
            "QtGui": QtGui,
            "QtWidgets": QtWidgets,
        }

    # -- bookkeeping
    def touch(self):
        """Mark activity (a stale run can be replaced)."""
        self.last = time.time()

    def keep_caption_on_top(self):
        """Docks and overlays can restack above the caption; raise it again."""
        if _alive(self.label) and self.label.isVisible():
            self.label.raise_()

    def error(self, msg):
        """Record an error on the current step (or the run); the run stops."""
        target = self.cur["errors"] if self.cur is not None else self.errors
        target.append(str(msg))
        self.failed = True

    def note(self, msg):
        """Record a note on the current step."""
        if self.cur is not None:
            self.cur["notes"].append(str(msg))

    def status(self):
        """XML-RPC safe snapshot of the run."""
        done = self.state in ("done", "failed", "aborted")
        return {
            "document": _document_summary(self.doc_before) if done else None,
            "gui": self.gui,
            "before": self.before if self.state == "failed" else None,
            "state": self.state,
            "paused": self.paused,
            "step": self.i,
            "n": len(self.steps),
            "t_start": self.t_start,
            "t_first": self.t_first,
            "t_done": self.t_done,
            "idle_s": round(time.time() - self.last, 2),
            "log": [dict(e) for e in self.log],
            "errors": list(self.errors),
            "display": self.display,
            "mode": self.mode,
        }

    # -- caption overlay
    def _caption(self, caption, detail, n, total):
        self.cap = (caption, detail, n, total)
        mw = _mw()
        lab = self.label if _alive(self.label) else None
        if lab is None:
            _remove_captions()
            lab = QtWidgets.QLabel(mw)
            lab.setObjectName(CAPTION_NAME)
            lab.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
            lab.setStyleSheet(
                "QLabel{background:rgba(15,18,24,215);color:#f2f2f2;"
                "border-left:6px solid #e5484d;padding:10px 16px;font-size:20px;"
                "border-radius:4px}"
            )
            lab.setWordWrap(True)
            self.label = lab
        parts = []
        if self.title:
            parts.append(
                f"<span style='font-size:13px;color:#9aa4b2'>{html.escape(self.title)}</span>"
            )
        parts.append(f"<b>{html.escape(caption)}</b>")
        if detail:
            parts.append(
                f"<span style='font-size:16px;color:#c8c8c8'>{html.escape(detail)}</span>"
            )
        if self.paused:
            parts.append("<b style='color:#f5c542'>Paused: press Space to go on</b>")
        foot = f"step {n}/{total}" + (" · Space pauses" if self.space else "")
        parts.append(f"<span style='font-size:13px;color:#8a8a8a'>{foot}</span>")
        lab.setText("<br>".join(parts))
        lab.setFixedWidth(760)
        lab.adjustSize()
        view = _mdi_area()
        if view is not None:
            p = view.mapTo(mw, QtCore.QPoint(0, 0))
            lab.move(p.x() + max(24, view.width() - lab.width() - 24), p.y() + 24)
        lab.show()
        lab.raise_()

    # -- steps
    def begin(self):
        """Schedule the first step."""
        self.state = "running"
        QtCore.QTimer.singleShot(300, self._run_step)

    def _run_step(self):
        if self.stopped:
            return
        self.touch()
        if self.paused:
            QtCore.QTimer.singleShot(100, self._run_step)
            return
        if self.i >= len(self.steps):
            self._finish()
            return
        step = self.steps[self.i]
        self.i += 1
        caption = str(step.get("caption", "") or "")
        detail = str(step.get("detail", "") or "")
        if not caption and self.captions:
            caption = "; ".join(_describe(a) for a in step.get("actions") or [])
        now = time.time()
        if self.t_first is None:
            self.t_first = now
        self.cur = {
            "step": self.i,
            "t": now,
            "caption": caption,
            "detail": detail,
            "t_end": None,
            "actions_s": None,
            "notes": [],
            "errors": [],
        }
        self.log.append(self.cur)
        if self.captions:
            try:
                self._caption(caption, detail, self.i, len(self.steps))
            except Exception as exc:
                self.error(f"caption: {exc}")
            QtWidgets.QApplication.processEvents()

        q = Queue(self, on_done=self._step_done)
        q.add(0, lambda: setattr(self, "step_start", _live_state()))
        for action in step.get("actions") or []:
            q.add(0, lambda: setattr(self, "before", _live_state()))
            q.add(0, lambda: setattr(self, "noop", False))
            q.defer(lambda sub, a=action: self._build_action(sub, a))
            q.defer(lambda sub, a=action, st=step: self._check_action(sub, a, st))
        if step.get("expect"):
            q.defer(lambda sub, st=step: self._check_expect(sub, st["expect"]))
        q.start()

    # -- live checks: FreeCAD's own signals say whether an action did anything
    def _check_action(self, q, action, step):
        """After an action: it changed something, closed nothing by accident, logged no error."""
        kind = next(iter(action))
        before = self.before
        looks = {"changed": 0}

        def changed():
            # two looks in a row: a hover hint that comes and goes is no effect
            looks["changed"] = looks["changed"] + 1 if _live_state() != before else 0
            return looks["changed"] >= 2

        if kind in EFFECT_ACTIONS and step.get("check", True) and not self.noop:
            q.poll(
                changed,
                SETTLE_MS,
                lambda: self.error(
                    f"{_describe(action)}: nothing changed in FreeCAD "
                    f"(hint {before['hint']!r}, focus {before['focus']!r})"
                ),
            )

        def lost():
            after = _live_state()
            expect = step.get("expect") or {}
            if kind not in ("key", "type"):
                return
            if before["in_edit"] and not after["in_edit"] and "in_edit" not in expect:
                self.error(
                    f"{_describe(action)} closed the editor of {before['in_edit']}"
                )
            elif (
                before["task_panel"]
                and not after["task_panel"]
                and "task_panel" not in expect
            ):
                self.error(f"{_describe(action)} closed the task panel")

        q.add(0, lost)
        q.add(0, self._check_report)

    def _check_report(self):
        """Errors FreeCAD printed to the Report view since the last check stop the run."""
        text = _report_text()
        new = text[self.report_len :] if len(text) >= self.report_len else text
        self.report_len = len(text)
        bad = [line for line in new.splitlines() if _REPORT_PROBLEM.search(line)]
        if bad:
            self.error("Report view: " + " | ".join(bad[:3])[:600])

    def _check_expect(self, q, expect):
        """Wait (up to FIND_MS) until the step's expected GUI state holds."""
        start = self.step_start or {}
        misses = {}

        def holds():
            now = _live_state()
            misses.clear()
            misses.update(_expect_misses(expect, start, now))
            return not misses

        q.poll(holds, FIND_MS, lambda: self.error(f"expected {misses}"))

    def _step_done(self):
        if self.stopped:
            return
        cur = self.cur
        cur["t_end"] = time.time()
        cur["actions_s"] = round(cur["t_end"] - cur["t"], 2)
        if self.failed:
            self.fail()
            return
        QtCore.QTimer.singleShot(self.hold_ms, self._run_step)

    def _finish(self, state="done"):
        if self.space is not None:
            self.space.remove()
        if self.gui is None:
            self.gui = _gui_state()
        self.t_done = time.time()
        self.cur = None
        _remove_captions()
        self.label = None
        self.state = state

    def toggle_pause(self):
        """Space: pause before the next action, or go on."""
        self.paused = not self.paused
        self.touch()
        if self.cap is not None and self.captions:
            self._caption(*self.cap)

    def fail(self):
        """Stop the run after an error; keep what the GUI showed at that moment."""
        if self.stopped:
            return
        self.stopped = True
        self.gui = _gui_state()
        _close_popup()
        self._finish("failed")

    def abort(self, reason="aborted"):
        """Stop the chain, close popups and remove the caption."""
        self.stopped = True
        if self.space is not None:
            self.space.remove()
        if self.state in ("starting", "running"):
            self.state = "aborted"
            self.errors.append(reason)
        self.t_done = self.t_done or time.time()
        _close_popup()
        _remove_captions()
        self.label = None

    # -- actions
    def _build_action(self, q, action):
        if not isinstance(action, dict) or len(action) != 1:
            self.error(f"bad action {action!r}")
            return
        kind, arg = next(iter(action.items()))
        _refuse_code(kind, arg)
        builder = getattr(self, f"_act_{kind}", None)
        if builder is None:
            self.error(f"unknown action {kind!r}")
            return
        builder(q, arg)

    def _act_python(self, q, code):
        def run_code():
            self.ns["doc"] = FreeCAD.ActiveDocument
            try:
                compiled = compile(str(code), f"<step {self.i}>", "exec")
                exec(compiled, self.ns)  # noqa: S102  # nosec B102  # a python step runs its own code
            except Exception:
                self.error("python: " + traceback.format_exc(limit=3).strip()[-800:])

        q.add(0, run_code).wait(200)

    def _act_command(self, q, name):
        # deferred so a modal dialog the command opens does not stall the chain
        q.add(
            0, lambda: QtCore.QTimer.singleShot(0, lambda: FreeCADGui.runCommand(name))
        )
        q.wait(700)

    def _act_wait(self, q, seconds):
        q.wait(max(0, int(float(seconds) * 1000)))

    def _act_view(self, q, which):
        which = str(which).lower()

        def apply():
            gdoc = FreeCADGui.ActiveDocument
            view = gdoc.activeView() if gdoc else None
            if view is None:
                raise LookupError("no active 3D view")
            if which != "fit":
                meth = _VIEWS.get(which)
                if meth is None:
                    raise ValueError(f"unknown view {which!r}")
                getattr(view, meth)()
            view.fitAll()

        q.add(0, apply).wait(700)

    def _ensure_tab(self, q, names):
        if _tab_needs_click(names):
            q.click(_tab_target(names), what=f"tab {names[0]}").wait(350)

    def _select_in_tree(self, q, obj):
        sel = FreeCADGui.Selection.getSelection()
        if len(sel) == 1 and sel[0] is obj:
            return  # clicking a selected item again may start a rename
        self._ensure_tab(q, ("Model", "Tree View", "Tree view"))
        q.click(
            _tree_item(obj.Label),
            what=f"tree item {obj.Label}",
            on_fail=lambda: (
                FreeCADGui.Selection.clearSelection(),
                FreeCADGui.Selection.addSelection(obj),
            ),
        ).wait(650)

    def _act_property(self, q, spec):
        obj = _find_object(spec["object"])
        prop = _find_property(obj, spec["name"])
        label = str(spec["name"])
        value = spec.get("value")
        type_id = obj.getTypeIdOfProperty(prop)
        if type_id == "App::PropertyEnumeration":
            kind = "enum"
            choices = obj.getEnumerationsOfProperty(prop)
            if str(value) not in choices:
                raise ValueError(f"{prop}: {value!r} is not one of {choices}")
        elif type_id == "App::PropertyBool":
            kind = "bool"
        else:
            kind = "text"
        for path, _expr in list(getattr(obj, "ExpressionEngine", []) or []):
            if path == prop or path.split(".")[0] == prop:
                obj.setExpression(path, None)
                self.note(f"cleared expression on {obj.Label}.{prop} before the edit")

        if self.direct:

            def set_it():
                # one undo step, as the Property View makes
                obj.Document.openTransaction(f"Edit {obj.Label}.{prop}")
                _set_directly(obj, prop, kind, value)
                obj.Document.commitTransaction()
                obj.Document.recompute()

            q.add(0, set_it).wait(200)
            return
        self._select_in_tree(q, obj)
        self._ensure_tab(q, ("Property View", "Model"))
        self._ensure_tab(q, ("Data",))
        cell = _prop_cell(label, prop)

        def fallback():
            _close_popup()
            if not _value_matches(obj, prop, kind, value):
                _set_directly(obj, prop, kind, value)
                self.note(f"{obj.Label}.{prop}: mouse edit missed, set directly")

        if kind == "enum":
            q.click(cell, what=f"{prop} cell").wait(450)

            def open_again(sub):
                if QtWidgets.QApplication.activePopupWidget() is None:
                    sub.click(cell, what=f"{prop} dropdown").wait(450)

            q.defer(open_again)
            q.click(_popup_item(value), glide_ms=380, what=f"{prop} item {value!r}")
            q.wait(500)
        elif kind == "bool":

            def toggle(sub):
                if not _value_matches(obj, prop, kind, value):
                    sub.click(cell, what=f"{prop} checkbox").wait(500)

            q.defer(toggle)
        else:
            text = _with_units(obj, prop, value)
            q.click(cell, what=f"{prop} cell").wait(300)

            def typing(sub):
                # never type into whatever else has the keyboard focus
                fw = QtWidgets.QApplication.focusWidget()
                try:
                    editor = _prop_editor()
                except LookupError:
                    editor = None
                if self.last_click_ok and fw is not None and editor is not None:
                    if editor.isAncestorOf(fw):
                        sub.keys("Control_L", "a").type(text).keys("Return").wait(500)
                        return
                self.note(f"{prop}: no value editor got the focus; not typing")

            q.defer(typing)
            value = text
        q.add(0, fallback)

    def _act_click(self, q, target, b=1, double=False):
        if self.direct:
            self._direct_click(q, target, b, double)
            return
        if "tool" in target and b == 1 and not double:
            q.defer(lambda sub: self._click_tool(sub, target["tool"]))
            return
        fn, what, on_fail = _target(target)
        q.click(fn, b=b, double=double, on_fail=on_fail, what=what).wait(500)

    def _click_tool(self, q, cmd):
        """Toolbar button for cmd, or its item in a toolbar dropdown; else run cmd."""
        fn, what, on_fail = _target({"tool": cmd})
        try:
            fn()
        except LookupError:
            group = _toolbar_group(cmd)
            if group is not None:
                button, action = group

                def arrow():
                    # the style says where the arrow is (FreeCAD's sits bottom right)
                    opt = QtWidgets.QStyleOptionToolButton()
                    button.initStyleOption(opt)
                    rect = button.style().subControlRect(
                        QtWidgets.QStyle.CC_ToolButton,
                        opt,
                        QtWidgets.QStyle.SC_ToolButtonMenu,
                        button,
                    )
                    return _center(button, rect)

                q.click(arrow, what=f"dropdown of {cmd}").wait(350)
                q.click(
                    _popup_item(action.text()), glide_ms=300, what=f"menu item {cmd}"
                )
                q.wait(500)
                return
        q.click(fn, on_fail=on_fail, what=what).wait(500)

    def _act_move(self, q, target):
        if not self.direct:  # nothing to move without the mouse
            self._act_click(q, target, b=0)

    def _direct_click(self, q, target, b, double):
        """Mode "qt": what the click would do, done through FreeCAD and Qt."""
        ((kind, arg),) = target.items()
        if b == 3 or kind in ("point", "sketch"):
            raise ValueError(f"{kind} clicks and right-clicks need mode 'mouse'")
        found = {}

        def find():
            found["it"] = _direct_target(kind, arg)
            return True

        q.until(find, what=f"{kind} {arg}")
        q.add(0, lambda: _direct_press(kind, arg, found["it"], double)).wait(300)

    def _act_double_click(self, q, target):
        self._act_click(q, target, double=True)

    def _act_right_click(self, q, target):
        self._act_click(q, target, b=3)

    def _act_menu(self, q, path):
        parts = [p.strip() for p in str(path).split("/") if p.strip()]
        if self.direct:
            q.add(0, lambda: _deferred(_no_code(_menu_action(parts)).trigger)).wait(300)
            return
        q.click(_menubar_item(parts[0]), what=f"menu {parts[0]}").wait(350)
        for part in parts[1:]:
            q.click(_popup_item(part), glide_ms=300, what=f"menu item {part}").wait(350)

    def _act_type(self, q, text):
        def guard():
            w = QtWidgets.QApplication.focusWidget()
            _refuse_code_editor(w, "typing")
            if not isinstance(w, _TEXT_INPUTS):
                if not isinstance(
                    getattr(w, "parentWidget", lambda: None)(), _TEXT_INPUTS
                ):
                    raise LookupError(
                        f"not typing {text!r}: the keyboard focus is on {_name(w)}, "
                        "not a text or number field"
                    )

        q.add(0, guard)
        q.type(str(text)).wait(200)

    def _act_key(self, q, keys):
        q.add(
            0,
            lambda: _refuse_code_editor(
                QtWidgets.QApplication.focusWidget(), "pressing keys"
            ),
        )
        q.keys(*([keys] if isinstance(keys, str) else keys)).wait(250)

    def _act_field(self, q, spec):
        name, value = str(spec["name"]), spec.get("value")
        q.until(lambda: _field_widget(name), what=f"field {name!r}")
        q.add(0, lambda: _refuse_code_editor(_field_widget(name), "filling"))
        if self.direct:

            def set_it():
                w = _field_widget(name)
                if isinstance(w, QtWidgets.QAbstractButton):
                    want = _as_bool(value)
                    self.noop = w.isChecked() == want
                    widgets.set(w, want)
                elif isinstance(w, QtWidgets.QComboBox) and w.currentText() == str(
                    value
                ):
                    self.noop = True
                else:
                    widgets.set(w, value)

            q.add(0, set_it).wait(300)
            return

        def build(sub):
            w = _field_widget(name)
            tab = _tab_of(w)
            if tab is not None:
                sub.click(tab, what=f"tab of {name}").wait(500)
            if isinstance(w, QtWidgets.QComboBox):
                if w.currentText() == str(value):
                    self.noop = True
                    return
                sub.click(lambda: _center(w), what=f"{name} dropdown").wait(400)
                sub.click(
                    _popup_item(value), glide_ms=300, what=f"{name} item {value!r}"
                )
                sub.wait(400)
            elif isinstance(w, QtWidgets.QAbstractButton):
                if w.isChecked() == _as_bool(value):
                    self.noop = True
                    return
                sub.click(lambda: _press_point(w), what=f"{name} checkbox").wait(400)
            elif isinstance(w, (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit)):
                sub.click(lambda: _center(w), what=f"field {name}").wait(250)
                # Tab, not Return: Return can close the task panel
                sub.keys("Control_L", "a").type(str(value)).keys("Tab").wait(400)
            else:
                raise LookupError(f"{name}: can't fill a {type(w).__name__}")

        q.defer(build)


# Ways FreeCAD runs Python nobody approved in this call: a macro file, the macro editor's
# text, the Python console. Code goes in a python step, which asks the user first.
_CODE_COMMANDS = (
    "Std_DlgMacroExecute",
    "Std_MacroStep",
    "Std_MacroStartDebug",
    "Std_RecentMacros",
    "Std_Macro_",
)
_CODE_EDITORS = ("Gui::PythonConsole", "Gui::PythonEditor")
_USE_PYTHON = "it runs code: use a python step, which asks the user first"


def _refuse_code(kind, arg):
    """Refuse a command (or toolbar button) that runs a macro or the macro editor."""
    name = (
        arg.get("tool") if isinstance(arg, dict) else arg if kind == "command" else None
    )
    if name is not None and str(name).startswith(_CODE_COMMANDS):
        raise PermissionError(f"not running {name}: {_USE_PYTHON}")


def _no_code(action):
    """The action, unless it runs a macro (see _refuse_code)."""
    if action is not None:
        _refuse_code("command", action.objectName())
    return action


def _refuse_code_editor(w, what):
    """Refuse typing or keys into the Python console or a macro editor: they run code."""
    while w is not None:
        if any(w.inherits(c) for c in _CODE_EDITORS):
            raise PermissionError(
                f"not {what} in FreeCAD's Python console or editor: {_USE_PYTHON}"
            )
        w = w.parentWidget()


def _deferred(fn):
    """Run fn from the event loop: a command or button may open a modal dialog, which must
    not hold up the run."""
    QtCore.QTimer.singleShot(0, fn)


def _menu_action(parts):
    """The QAction at the end of a menu path such as ["Part Design", "Create body"]."""
    actions = _menu_bar().actions()
    for n, part in enumerate(parts):
        hit = next(
            (a for a in actions if a.isVisible() and _plain(a.text()) == _plain(part)),
            None,
        )
        if hit is None:
            raise LookupError(
                f"no menu item {part!r} in {' > '.join(parts[:n]) or 'the menu bar'}"
            )
        if n == len(parts) - 1:
            if not hit.isEnabled():
                raise LookupError(f"menu item {part!r} is disabled")
            return hit
        owner = hit.parent()  # a menu owns its own action; menu() ties the wrappers
        own = isinstance(owner, QtWidgets.QMenu) and hit not in owner.actions()
        menu = owner if own else hit.menu()
        if menu is None:
            raise LookupError(f"{part!r} has no submenu")
        menu.aboutToShow.emit()  # menus that fill themselves when opened
        actions = menu.actions()
    raise LookupError("empty menu path")


def _direct_target(kind, arg):
    """Mode "qt": the object a click on this target would act on (LookupError: not yet)."""
    if kind == "tool":
        if arg not in FreeCADGui.listCommands():
            raise LookupError(f"no command {arg}")
        return arg
    if kind in ("tree", "sub"):
        ref, _, sub = str(arg).rpartition(".") if kind == "sub" else (arg, "", "")
        return _find_object(ref), sub
    if kind == "button":
        return _find_button(str(arg))
    if kind in ("widget", "field"):
        if kind == "field":
            return _field_widget(str(arg))
        for w in _all_widgets(QtWidgets.QWidget):
            if w.objectName() == arg and w.isVisible():
                return w
        raise LookupError(f"no visible widget named {arg!r}")
    if kind == "tab":
        found = _visible_tab((str(arg),))
        if found is None:
            raise LookupError(f"tab {arg!r} not found")
        return found
    if kind == "item":
        return _find_view_item(str(arg))
    if kind == "popup":
        w = QtWidgets.QApplication.activePopupWidget()
        if w is None:
            raise LookupError("no dropdown or menu is open")
        return w
    if kind == "input":
        for w in _all_widgets(QtWidgets.QWidget):
            if isinstance(w, _TEXT_INPUTS) and w.isVisible():
                shown = w.text() if hasattr(w, "text") else w.toPlainText()
                if str(shown).strip().startswith(str(arg).strip()):
                    return w
        raise LookupError(f"no visible field showing {arg!r}")
    if kind == "empty":
        return None
    raise ValueError(f"unknown click target {kind!r}")


def _direct_press(kind, arg, it, double):
    """Mode "qt": do what clicking (or double-clicking) the target does."""
    sel = FreeCADGui.Selection
    if kind == "tool":
        _deferred(lambda: FreeCADGui.runCommand(it))
    elif kind in ("tree", "sub"):
        obj, sub = it
        if double and kind == "tree":
            _deferred(lambda: FreeCADGui.ActiveDocument.setEdit(obj.Name))
        else:
            sel.clearSelection()
            if sub:
                sel.addSelection(obj, sub)
            else:
                sel.addSelection(obj)
    elif kind == "empty":
        sel.clearSelection()
    elif kind == "tab":
        bar, i = it
        bar.setCurrentIndex(i)
    elif kind == "item":
        view, index = it
        view.setCurrentIndex(index)
        view.clicked.emit(index)
        if double:
            view.doubleClicked.emit(index)
            view.activated.emit(index)
    elif kind == "popup":
        if isinstance(it, QtWidgets.QMenu):
            action = next(
                (
                    a
                    for a in it.actions()
                    if a.isVisible() and _plain(a.text()) == _plain(arg)
                ),
                None,
            )
            if action is None:
                raise LookupError(f"menu has no item {arg!r}")
            _no_code(action)
            it.close()
            _deferred(action.trigger)
        else:
            combo = it
            while combo is not None and not isinstance(combo, QtWidgets.QComboBox):
                combo = combo.parentWidget()
            if combo is None:
                raise LookupError("the open popup is not a dropdown")
            combo.hidePopup()
            widgets.set(combo, arg)
    elif isinstance(it, QtWidgets.QAbstractButton):
        for action in it.actions():
            _no_code(action)
        _deferred(it.click)
    else:  # a field: give it the keyboard
        it.setFocus(QtCore.Qt.MouseFocusReason)
        if isinstance(it, QtWidgets.QAbstractSpinBox):
            it.selectAll()
        elif isinstance(it, QtWidgets.QLineEdit):
            it.selectAll()


def _target(spec):
    """(target_fn, what, on_fail) for a click target such as {"tool": "PartDesign_Pad"}."""
    ((kind, arg),) = spec.items()
    if kind == "tool":
        return (
            _toolbar_button(arg),
            f"toolbar {arg}",
            lambda: QtCore.QTimer.singleShot(0, lambda: FreeCADGui.runCommand(arg)),
        )
    if kind == "tree":
        try:
            label = _find_object(arg).Label
        except LookupError:
            label = str(arg)
        return _tree_item(label), f"tree item {label}", None
    if kind == "sub":
        return _element_target(arg), str(arg), None
    if kind == "point":
        return (
            _world_point(lambda: FreeCAD.Vector(*map(float, arg))),
            f"point {arg}",
            None,
        )
    if kind == "sketch":
        return _sketch_point(*arg), f"sketch point {arg}", None
    if kind == "empty":
        return _view3d_empty, "empty 3D spot", None
    finders = {
        "button": _button,
        "widget": _visible_widget,
        "tab": lambda t: _tab_target((t,)),
        "popup": _popup_item,
        "item": _view_item,
        "input": _input_showing,
        "field": lambda n: lambda: _press_point(_field_widget(n)),
    }
    if kind not in finders:
        raise ValueError(f"unknown click target {kind!r}")
    return finders[kind](str(arg)), f"{kind} {arg}", None


def _describe(action):
    """Caption text for an action, for steps without a caption."""
    ((kind, arg),) = action.items()
    if kind in ("click", "double_click", "right_click", "move"):
        ((tkind, targ),) = arg.items()
        where = {
            "tool": "toolbar",
            "tree": "tree",
            "sub": "",
            "empty": "empty space",
        }.get(tkind, tkind)
        what = "" if tkind == "empty" else str(targ)
        verb = "Move to" if kind == "move" else kind.replace("_", " ").capitalize()
        return f"{verb} {where} {what}".replace("  ", " ").strip()
    if kind == "field":
        return f"{arg['name']}: {arg.get('value')}"
    if kind == "property":
        return f"{arg['object']} > {arg['name']}: {arg.get('value')}"
    if kind == "menu":
        return f"Menu {arg.replace('/', ' > ')}"
    if kind == "type":
        return f"Type {arg}"
    if kind == "key":
        return "Press " + (arg if isinstance(arg, str) else "+".join(arg))
    return f"{kind} {arg}"


def _document_summary(before):
    """New objects since the run started, and any object left broken."""
    doc = FreeCAD.ActiveDocument
    if doc is None:
        return {"document": None, "new": [], "broken": []}

    def broken(o):
        return "Invalid" in o.State or "Error" in o.State

    return {
        "document": doc.Name,
        "new": [
            [o.Name, o.Label, o.TypeId, not broken(o)]
            for o in doc.Objects
            if o.Name not in before
        ],
        "broken": [[o.Name, o.Label, list(o.State)] for o in doc.Objects if broken(o)],
    }


_INPUTS = (
    QtWidgets.QAbstractSpinBox,
    QtWidgets.QLineEdit,
    QtWidgets.QComboBox,
    QtWidgets.QAbstractButton,
    QtWidgets.QTextEdit,
    QtWidgets.QPlainTextEdit,
)
_TEXT_INPUTS = (
    QtWidgets.QAbstractSpinBox,
    QtWidgets.QLineEdit,
    QtWidgets.QTextEdit,
    QtWidgets.QPlainTextEdit,
)
_REPORT_PROBLEM = re.compile(r"Traceback|Exception|\bError\b")


def _value(w):
    """A widget's value as text (with the text cursor and selection of text fields)."""
    if isinstance(w, QtWidgets.QAbstractSpinBox):
        w = next(iter(widgets.kids(w, QtWidgets.QLineEdit)), w)
    if isinstance(w, QtWidgets.QLineEdit):
        return f"{w.text()!r} cursor {w.cursorPosition()} sel {w.selectedText()!r}"
    if isinstance(w, (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
        c = w.textCursor()
        return (
            f"{w.toPlainText()[-80:]!r} cursor {c.position()} sel {c.selectedText()!r}"
        )
    if isinstance(w, QtWidgets.QComboBox):
        return repr(w.currentText())
    if isinstance(w, QtWidgets.QAbstractButton) and w.isCheckable():
        return "checked" if w.isChecked() else "unchecked"
    return ""


def _name(w):
    if w is None:
        return None
    label = w.objectName() or getattr(w, "text", lambda: "")() or ""
    return f"{type(w).__name__} {str(label)[:40]!r}"


def _hint(under=None):
    """FreeCAD's input hint (what the active tool expects next), if this version has one.

    under: the main window's widgets, when the caller has walked them already."""
    for w in widgets.below(_mw()) if under is None else under:
        if (
            isinstance(w, QtWidgets.QLabel)
            and w.metaObject().className() == "Gui::InputHintWidget"
            and w.isVisible()
        ):
            text = QtGui.QTextDocumentFragment.fromHtml(w.text()).toPlainText()
            return " ".join(text.split()) or None
    return None


def _report_text():
    for w in widgets.below(_mw(), QtWidgets.QTextEdit):
        if w.metaObject().className() == "Gui::DockWnd::ReportOutput":
            return w.toPlainText()
    return ""


def _expect_misses(expect, start, now):
    """{key: what was found} for each expectation the GUI state now does not meet."""
    miss = {}
    for key, want in expect.items():
        if key == "hint":
            if str(want).lower() not in str(now["hint"] or "").lower():
                miss[key] = now["hint"]
        elif key in ("in_edit", "task_panel", "modal_dialog"):
            got, target = now[key], want
            if key == "in_edit" and isinstance(want, str) and got:
                with contextlib.suppress(LookupError):
                    target = _find_object(want).Name
            if (bool(got) != target) if isinstance(target, bool) else (got != target):
                miss[key] = got
        elif key == "undo":
            if now["undo_count"] <= start.get("undo_count", 0) or (
                isinstance(want, str) and want.lower() not in str(now["undo"]).lower()
            ):
                miss[key] = now["undo"]
        elif key == "new_objects":
            if now["objects"] - start.get("objects", 0) < int(want):
                miss[key] = now["objects"] - start.get("objects", 0)
        elif key == "geometry":
            if now["geometry"] != int(want):
                miss[key] = now["geometry"]
        elif key == "selected":
            if want not in now["selection"]:
                miss[key] = now["selection"]
        elif key == "focus":
            if str(want).lower() not in str(now["focus"]).lower():
                miss[key] = now["focus"]
        else:
            miss[key] = "unknown expectation"
    return miss


def _live_state():
    """What the live checks compare: the GUI state, and the camera, the view on top, the tabs
    shown and the open windows (a non-modal one, such as the toolbit selector, counts)."""
    mw, gdoc = _mw(), FreeCADGui.ActiveDocument
    under = widgets.below(mw)
    camera = None
    with contextlib.suppress(Exception):
        camera = gdoc.ActiveView.getCamera() if gdoc else None
    return dict(
        _gui_state(under),
        camera=camera,
        view=[
            w.windowTitle()
            for w in under
            if isinstance(w, QtWidgets.QMdiSubWindow)
            and w.windowState() & QtCore.Qt.WindowActive
        ],
        tabs=[
            w.tabText(w.currentIndex())
            for w in under
            if isinstance(w, QtWidgets.QTabBar) and w.isVisible() and w.count()
        ],
        windows=sorted(
            w.windowTitle()
            for w in QtWidgets.QApplication.topLevelWidgets()
            if _alive(w) and w.isVisible() and w is not mw and w.windowTitle()
        ),
    )


def _gui_state(under=None):
    """What FreeCAD shows and expects: hint, editor, panel, focus, inputs, undo, selection.

    under: the main window's widgets, when the caller has walked them already."""
    app = QtWidgets.QApplication
    modal, popup = app.activeModalWidget(), app.activePopupWidget()
    doc, gdoc = FreeCAD.ActiveDocument, FreeCADGui.ActiveDocument
    vp = gdoc.getInEdit() if gdoc else None
    edited = getattr(vp, "Object", None)
    focus = app.focusWidget()
    under = widgets.below(_mw()) if under is None else under
    inputs = []
    for w in [*under, *(widgets.below(modal) if modal is not None else ())]:
        if (
            isinstance(w, _INPUTS)
            and w.isVisible()
            and not isinstance(w.parentWidget(), QtWidgets.QAbstractSpinBox)
            and (not isinstance(w, QtWidgets.QAbstractButton) or w.isCheckable())
        ):
            inputs.append(f"{_name(w)} = {_value(w)}")
    sel = [
        f"{s.ObjectName}.{sub}" if sub else s.ObjectName
        for s in FreeCADGui.Selection.getSelectionEx()
        for sub in (s.SubElementNames or [""])
    ]
    undo = list(getattr(doc, "UndoNames", []) or []) if doc else []
    return {
        "hint": _hint(under),
        "workbench": FreeCADGui.activeWorkbench().name(),
        "document": doc.Name if doc else None,
        "in_edit": edited.Name if edited is not None else None,
        "task_panel": bool(FreeCADGui.Control.activeDialog()),
        "modal_dialog": modal.windowTitle() if modal is not None else None,
        "popup_open": popup is not None,
        "focus": f"{_name(focus)} = {_value(focus)}" if focus is not None else None,
        "selection": sel[:20],
        "undo": undo[0] if undo else None,
        "undo_count": len(undo),
        "objects": len(doc.Objects) if doc else 0,
        "geometry": getattr(edited, "GeometryCount", None),
        "inputs": inputs[:80],
    }


def _remove_captions():
    mw = _mw()
    for lab in widgets.below(mw, QtWidgets.QLabel, CAPTION_NAME):
        if _alive(lab):
            lab.hide()
            lab.setParent(None)
            lab.deleteLater()


def _current():
    return getattr(FreeCADGui, "_mcp_steps", None)


# ---------------------------------------------------------------- entry points
def probe():
    """What a run would start from: display, platform, dialogs, a run in progress."""
    app = QtWidgets.QApplication
    run = _current()
    return {
        "display": os.environ.get("DISPLAY"),
        "platform": QtGui.QGuiApplication.platformName(),
        "input": input_backend(),
        "pid": os.getpid(),
        "modal_dialog": bool(app.activeModalWidget()),
        "popup": bool(app.activePopupWidget()),
        "task_panel": bool(FreeCADGui.Control.activeDialog()),
        "running": bool(run is not None and run.state in ("starting", "running")),
        "active_document": FreeCAD.ActiveDocument.Name
        if FreeCAD.ActiveDocument
        else None,
    }


def start(steps, mode="qt", **settings):
    """Start a run on QTimers and return at once; read status().

    Mode "mouse" needs X11 (also XWayland) or, natively on Wayland, the uinput device,
    whose pointer learns where FreeCAD's windows are (Wayland doesn't tell). A run starts
    from what the user sees, open dialogs and popups included.
    """
    if mode not in ("qt", "mouse"):
        raise ValueError(f"mode is 'qt' or 'mouse', not {mode!r}")
    if mode == "mouse":
        platform = QtGui.QGuiApplication.platformName()
        native_wayland = platform == "wayland" and input_backend() == "uinput"
        if not native_wayland and (platform != "xcb" or not os.environ.get("DISPLAY")):
            raise RuntimeError(
                f"the mouse can't be driven where FreeCAD runs ({platform!r}): it needs X11, "
                "or a Wayland session with /dev/uinput"
            )
    run = _current()
    if (
        run is not None
        and run.state in ("starting", "running")
        and time.time() - run.last < STALE_S
    ):
        raise RuntimeError("a run is already in progress")
    if run is not None:
        run.abort("replaced by a new run")
    _remove_captions()
    run = Run(list(steps), mode, **settings)
    FreeCADGui._mcp_steps = run
    run.begin()
    return {"started": True, "n": len(run.steps), "t_start": run.t_start}


def gui_state():
    """The GUI state a run checks against, plus the FreeCAD version."""
    return dict(_gui_state(), version=".".join(FreeCAD.Version()[:2]))


def status():
    """Status of the current (or last) run."""
    run = _current()
    if run is None:
        return {"state": "none"}
    return run.status()


def abort(reason="aborted by the server"):
    """Abort the current run and clean up its caption."""
    run = _current()
    if run is None:
        _remove_captions()
        return {"state": "none"}
    run.abort(reason)
    return run.status()
