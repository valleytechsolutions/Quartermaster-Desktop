"""Popups are solid windows. Dialogs and message boxes were see-through (the style sheet's QWidget rule came after the
window rule and won), so on a compositor they flickered between the app and whatever was behind them."""

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFileDialog, QMenu, QMessageBox

from qmdesk import theme

PROBE = QColor("#ff00ff")       # a colour no theme uses: if it shows, the window let it through


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def original_theme(app):
    yield
    theme.apply(theme.DEFAULT)
    app.setStyleSheet(theme.STYLE)


def see_through(widget):
    widget.resize(320, 200)
    widget.ensurePolished()
    img = QImage(widget.size(), QImage.Format.Format_ARGB32)
    img.fill(PROBE)
    widget.render(img, QPoint(0, 0))
    spots = [(3, 3), (3, widget.height() // 2), (widget.width() - 4, widget.height() - 4)]
    return [s for s in spots if QColor(img.pixel(*s)) == PROBE]


def popups():
    box = QMessageBox(QMessageBox.Icon.Question, "Update Quartermaster Desktop?", "A new version is out.",
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
    box.button(QMessageBox.StandardButton.Yes).setText("Update now")
    menu = QMenu()
    menu.addAction("Export")
    files = QFileDialog()
    files.setOption(QFileDialog.Option.DontUseNativeDialog)
    combo = QComboBox()
    combo.addItems(["one", "two"])
    yield "message box", box
    yield "dialog", QDialog()
    yield "menu", menu
    yield "file dialog", files
    yield "combo list", combo.view().window()


@pytest.mark.parametrize("key", theme.ORDER)
def test_every_popup_is_solid_in_every_theme(app, key):
    theme.apply(key)
    app.setStyleSheet(theme.STYLE)
    for name, widget in popups():
        assert not see_through(widget), "%s is see-through in the %s theme" % (name, key)


def test_the_apps_own_dialogs_are_solid(app):
    from qmdesk.settingspage import ListEditor
    app.setStyleSheet(theme.STYLE)
    dialog = ListEditor("Ignored names", "One per line.", ["home"], 50, 32)
    assert not see_through(dialog)
