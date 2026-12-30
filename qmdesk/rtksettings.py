"""Correction service setup, separate from choosing the physical GPS receiver."""
from PySide6.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from . import popups, rtkconfig, theme
from .widgets import button, label


class Dialog(QDialog):
    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setWindowTitle("RTK corrections")
        self.resize(580, 570)
        lay = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow(label("An outdoor antenna provides ordinary GNSS positioning. RTK also needs live RTCM "
                          "corrections from a nearby base station or an NTRIP service. Enter the details supplied "
                          "by your service, and select the LG290P receiver as the GPS source.", "help", 10, wrap=True))
        options = rtkconfig.load() if not ctl.demo else dict(rtkconfig.DEFAULTS)
        self.enabled = QCheckBox("Enable RTK corrections")
        self.enabled.setChecked(options["enabled"])
        form.addRow(self.enabled)
        self.inputs = {}
        for key, title in (("host", "Caster hostname"), ("mountpoint", "Mountpoint"),
                           ("username", "Username"), ("password", "Password")):
            edit = QLineEdit(options[key])
            edit.setMaxLength(256)
            if key == "password":
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.inputs[key] = edit
            form.addRow(title, edit)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(options["port"])
        form.addRow("Port", self.port)
        self.tls = QCheckBox("Use TLS")
        self.tls.setChecked(options["tls"])
        form.addRow(self.tls)
        self.gga = QCheckBox("Send position to service")
        self.gga.setChecked(options["send_gga"])
        form.addRow(self.gga)
        form.addRow(label("Virtual reference station services usually require your current position. Without TLS, "
                          "the connection exposes credentials and position to the network. Credentials are saved "
                          "locally; Windows protects the password for your user account.", "help", 9, wrap=True))
        self.error = label("", None, 10, wrap=True)
        self.error.setStyleSheet("color: " + theme.RED)
        form.addRow(self.error)
        scroll.setWidget(body)
        lay.addWidget(scroll)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Cancel", None, self.reject))
        row.addWidget(button("Save", "primary", self.save))
        lay.addLayout(row)

    def save(self):
        options = {key: edit.text() for key, edit in self.inputs.items()}
        options.update(enabled=self.enabled.isChecked(), tls=self.tls.isChecked(), send_gga=self.gga.isChecked(),
                       port=self.port.value())
        try:
            options = rtkconfig.validated(options) if self.ctl.demo else rtkconfig.save(options)
        except (OSError, ValueError):
            self.error.setText("Check the hostname, port and mountpoint. The settings could not be saved.")
            return
        if hasattr(self.ctl.gps, "configure_rtk"):
            self.ctl.gps.configure_rtk(options)
        self.accept()


def show(ctl, parent):
    popups.run(Dialog(ctl, parent))
