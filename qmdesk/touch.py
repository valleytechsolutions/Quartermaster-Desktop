"""Finger scrolling, as on a tablet: every list, table, text box and scrolling page follows a finger, glides on
after a flick and stops under a touch. A tap is still a click.

Each scrolling area gets a QScroller on its viewport. Touch input drives it, so a mouse still selects, drags and
clicks as before; the "touch_drag" pref adds dragging with the mouse too, for the touch screens that reach Linux as a
mouse. A finger on a map pans the map: TileMap stops the page's scroller when it is touched.

Scrolling areas made later (a tab opened for the first time, a combo box's list, a dialog) are picked up by a light
sweep: findChildren is answered in C++, and an area already done is skipped by a property, so it costs next to
nothing. No event filter sits on the whole application, which would run Python for every event.
"""

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QAbstractSlider, QApplication, QScrollBar,
                               QScroller, QScrollerProperties)

SWEEP_MS = 1500
FRAME_RATE = "Fps60"         # how often a glide after a flick is drawn (QScrollerProperties.FrameRates)
DONE = "qm_touch"           # the property an area gets once it scrolls by finger
SKIP = "no_touch_scroll"    # set it on an area that handles touch itself


def _metric(props, name, value):
    try:
        props.setScrollMetric(getattr(QScrollerProperties.ScrollMetric, name), value)
    except (AttributeError, TypeError):
        pass


def feel(scroller):
    """Tablet-like: no rubber band past the ends (the dark gap looked broken), a short glide, and a drag that starts
    after a few millimetres so a tap on a row stays a tap."""
    props = scroller.scrollerProperties()
    off = QScrollerProperties.OvershootPolicy.OvershootAlwaysOff
    _metric(props, "VerticalOvershootPolicy", off)
    _metric(props, "HorizontalOvershootPolicy", off)
    _metric(props, "DragStartDistance", 0.003)
    _metric(props, "DecelerationFactor", 0.35)
    _metric(props, "MaximumVelocity", 0.6)
    _metric(props, "AxisLockThreshold", 0.6)
    _metric(props, "MousePressEventDelay", 0.0)
    _metric(props, "FrameRate", getattr(QScrollerProperties.FrameRates, FRAME_RATE))
    scroller.setScrollerProperties(props)


def enable(area, mouse=False):
    """Make one scrolling area follow a finger. Returns True when it was set up now."""
    if area.property(DONE) or area.property(SKIP):
        return False
    viewport = area.viewport()
    if viewport is None:
        return False
    area.setProperty(DONE, True)
    QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.TouchGesture)
    if mouse:
        QScroller.grabGesture(viewport, QScroller.ScrollerGestureType.LeftMouseButtonGesture)
    feel(QScroller.scroller(viewport))
    if isinstance(area, QAbstractItemView):
        # Row by row jumps under a finger; pixel by pixel follows it.
        area.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        area.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    return True


def hold_page(widget):
    """A finger on this widget works the widget: every scrolling page it sits in stays where it is."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea) and parent.viewport() is not None and \
                QScroller.hasScroller(parent.viewport()):
            QScroller.scroller(parent.viewport()).stop()
        parent = parent.parentWidget()


class SliderGuard(QObject):
    """Sliders inside a scrolling page: dragging one sideways moves the slider, not the page."""

    PRESSES = (QEvent.Type.TouchBegin, QEvent.Type.MouseButtonPress)

    def eventFilter(self, watched, event):
        if event.type() in self.PRESSES:
            hold_page(watched)
        return False


GUARD = None


def guard_sliders(root):
    global GUARD
    if GUARD is None:
        GUARD = SliderGuard()
    for slider in root.findChildren(QAbstractSlider):
        if isinstance(slider, QScrollBar) or slider.property(DONE):
            continue
        slider.setProperty(DONE, True)
        slider.installEventFilter(GUARD)


def sweep(roots, mouse=False):
    """Set up every scrolling area under the given widgets. Returns how many were new."""
    count = 0
    for root in roots:
        if root is None:
            continue
        areas = root.findChildren(QAbstractScrollArea)
        if isinstance(root, QAbstractScrollArea):
            areas.append(root)
        for area in areas:
            count += enable(area, mouse)
        guard_sliders(root)
    return count


class Touch(QObject):
    """Keeps every window's scrolling areas finger-ready while the app runs."""

    def __init__(self, prefs=None, parent=None):
        super().__init__(parent)
        self.prefs = prefs if prefs is not None else {}
        self.timer = QTimer(self)
        self.timer.setInterval(SWEEP_MS)
        self.timer.timeout.connect(self.sweep)

    @property
    def mouse(self):
        return self.prefs.get("touch_drag") == "mouse"

    def start(self):
        self.sweep()
        self.timer.start()

    def sweep(self):
        # Only windows on the screen: a closed or hidden one is set up again when it shows (the next sweep).
        app = QApplication.instance()
        roots = [w for w in app.topLevelWidgets() if w.isVisible()] if app is not None else ()
        return sweep(roots, self.mouse)

    def stop(self):
        self.timer.stop()

    def redo(self):
        """After the mouse choice changes: every area set up again."""
        app = QApplication.instance()
        for root in app.topLevelWidgets() if app is not None else ():
            for area in root.findChildren(QAbstractScrollArea):
                if area.property(DONE):
                    viewport = area.viewport()
                    if viewport is not None:
                        QScroller.ungrabGesture(viewport)
                    area.setProperty(DONE, False)
        return self.sweep()
