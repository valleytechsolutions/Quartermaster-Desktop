"""Setting up meshtasticd for a USB-to-SPI LoRa stick, from the LoRa page: the setup script runs as root through
pkexec (your password, asked by the desktop), and what it says shows as it says it."""

from pathlib import Path
import shlex
import shutil

from PySide6.QtCore import QProcess
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from . import theme
from .widgets import button, label

SCRIPT = Path(__file__).resolve().parent / "assets" / "meshtasticd-setup.sh"


def command(config=""):
    """The command to run by hand, for a system without pkexec."""
    return "sudo bash %s%s" % (shlex.quote(str(SCRIPT)), " " + shlex.quote(config) if config else "")


class SetupDialog(QDialog):
    def __init__(self, parent=None, config="", stick="LoRa stick", which=shutil.which, start=True):
        super().__init__(parent)
        self.setWindowTitle("Set up meshtasticd")
        self.setModal(True)
        self.resize(620, 420)
        self.config = config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        lay.addWidget(label("Set up the %s" % stick, None, 13, QFont.Weight.Bold))
        self.intro = label(
            "This stick has no firmware of its own: Meshtastic's Linux service, meshtasticd, runs its radio. This "
            "installs meshtasticd from Meshtastic's own repository if it is missing, turns on the stick's settings "
            "and starts the service. Your computer asks for your password.", "muted", 9.5, wrap=True)
        lay.addWidget(self.intro)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFont(theme.mono_font(9))
        lay.addWidget(self.log, 1)
        self.state = label("", None, 9.5, wrap=True)
        lay.addWidget(self.state)
        row = QHBoxLayout()
        row.addStretch(1)
        self.b_copy = button("Copy command", None, self._copy)
        self.b_close = button("Close", "primary", self.accept)
        row.addWidget(self.b_copy)
        row.addWidget(self.b_close)
        lay.addLayout(row)
        self.proc = None
        self.pkexec = which("pkexec")
        if start:
            self.run()

    def run(self):
        if not SCRIPT.is_file():
            self._done(False, "The setup script is missing from this install. Run the installer again.")
            return
        if not self.pkexec:
            self.log.setPlainText("This system has no pkexec to ask for your password. Run this in a terminal:\n\n"
                                  + command(self.config))
            self.state.setText("Once it says meshtasticd is running, Quartermaster connects by itself.")
            return
        self.b_copy.hide()
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        args = ["bash", str(SCRIPT)] + ([self.config] if self.config else [])
        self.state.setText("Working. This can take a few minutes the first time.")
        self.b_close.setEnabled(False)
        self.proc.start(self.pkexec, args)

    def _read(self):
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        self.log.moveCursor(self.log.textCursor().MoveOperation.End)
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _finished(self, code, _status):
        self.b_close.setEnabled(True)
        if code == 0:
            self._done(True, "Done. meshtasticd is running, and the LoRa page connects to it in a few seconds.")
        elif code in (126, 127):
            self._done(False, "Not done: the password was not given.")
            self.b_copy.show()
        else:
            self._done(False, "Not done. What went wrong is above. You can also run it by hand (Copy command).")
            self.b_copy.show()

    def _done(self, ok, words):
        self.state.setText(words)
        self.state.setStyleSheet("color: %s;" % (theme.GREEN if ok else theme.AMBER))

    def _copy(self):
        QGuiApplication.clipboard().setText(command(self.config))
        self.b_copy.setText("Copied")

    def closeEvent(self, event):
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self):
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            return
        super().reject()

