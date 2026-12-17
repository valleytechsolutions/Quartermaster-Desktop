"""The card shown when a wardrive stops: what the drive found, how far and how fast it went, and what to do next
(look at it on the Analyze page, send it to the upload sites, find the log)."""

import weakref
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QVBoxLayout

from . import theme, units
from .widgets import BandBar, button, fmt_time, label


def facts(st, metres, peak, miles=False):
    """The numbers of a finished drive, as (title, value, colour, detail), for the card and for tests."""
    elapsed = st.get("elapsed", 0) or 0
    wifi, bands = st.get("wifi", 0), st.get("bands") or {}
    security = st.get("security") or {}
    open_count = security.get("OPEN", 0) + security.get("WEP", 0)
    alerts = (st.get("watch") or {}).get("alerts", 0)
    speed = metres / elapsed if elapsed > 30 else None
    hours = elapsed / 3600.0
    per_hour = int(round(wifi / hours)) if hours > 0.05 else None
    return [
        ("Wi-Fi networks", "{:,}".format(wifi), theme.GOLD,
         "  ·  ".join("%s GHz %s" % (b, "{:,}".format(bands.get(b, 0))) for b in ("2.4", "5", "6"))),
        ("Bluetooth", "{:,}".format(st.get("ble", 0)), theme.BLE_COLOR, "LE and classic"),
        ("Open Wi-Fi", "{:,}".format(open_count), theme.AMBER,
         ("%d%% of Wi-Fi" % round(100.0 * open_count / wifi)) if wifi else "No password"),
        ("Alerts", "{:,}".format(alerts), theme.RED if alerts else theme.MUTED, "Drive Alerts"),
        ("Time", fmt_time(elapsed), theme.TEXT, ("{:,} networks an hour".format(per_hour)) if per_hour else ""),
        ("Distance", units.distance(metres, miles), theme.TEXT,
         ("average " + units.speed(speed, miles)) if speed else ""),
        ("Best minute", "{:,}".format(peak), theme.GREEN, "new in one minute"),
        ("Logged", "{:,}".format(st.get("rows", 0)), theme.TEXT,
         "{:,} sightings".format(st.get("sightings", 0))),
    ]


class DriveSummary(QDialog):
    """Not modal: the app keeps running behind it, and a new drive can start straight away."""

    def __init__(self, window, st, metres, peak):
        super().__init__(window)
        # A closed summary can outlive its window until Qt processes deferred deletes.
        self.win = weakref.proxy(window)
        self.setWindowTitle("Drive summary")
        self.setProperty("sheetTitle", False)     # its own heading says it
        self.setObjectName("summary")
        self.setStyleSheet("#summary { background: %s; }" % theme.BG)
        self.log = st.get("log") or ""
        ctl = window.ctl
        miles = units.imperial(ctl.cfg, ctl.prefs)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        title = label("Drive complete", None, 15, QFont.Weight.Bold)
        head.addWidget(title)
        head.addStretch(1)
        if self.log:
            name = label(Path(self.log).name, "muted", 8.5)
            name.setToolTip(self.log)
            head.addWidget(name)
        lay.addLayout(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.values = {}
        for i, (name, value, color, detail) in enumerate(facts(st, metres, peak, miles)):
            box = QFrame()
            box.setObjectName("card")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.setSpacing(0)
            bl.addWidget(label(name.upper(), "statLabel", 7.5, QFont.Weight.DemiBold))
            v = label(value, "statValue", 17, QFont.Weight.Bold)
            v.setStyleSheet("color: %s;" % color)
            bl.addWidget(v)
            sub = label(detail, "statSub", 8)
            bl.addWidget(sub)
            if name == "Wi-Fi networks":
                bar = BandBar()
                bar.set_counts(st.get("bands") or {})
                bl.addSpacing(4)
                bl.addWidget(bar)
            self.values[name] = value
            grid.addWidget(box, i // 4, i % 4)
        lay.addLayout(grid)

        up = {}
        try:
            up = ctl.upload_status()
        except Exception:
            pass
        if up.get("keys"):
            note = ("It goes to your upload sites by itself." if ctl.cfg.get("auto_upload", True)
                    else "Automatic upload is off: press Upload now to send it.")
        else:
            note = "Add your WiGLE, WDGWars or Wardrift keys in Settings > API Keys to send drives there."
        lay.addWidget(label(note, "help", 9, wrap=True))

        buttons = QHBoxLayout()
        self.again = QCheckBox("Show after every drive")
        self.again.setChecked(True)
        self.again.toggled.connect(lambda on: ctl.prefs.set("drive_summary", bool(on)))
        buttons.addWidget(self.again)
        buttons.addStretch(1)
        if self.log and "Analyze" in getattr(window, "pages", {}):
            buttons.addWidget(button("Analyze this drive", "primary", self._analyze))
        if up.get("keys"):
            buttons.addWidget(button("Upload now", None, self._upload))
        buttons.addWidget(button("Logs", None, self._logs))
        close = button("Close", None, self.close)
        close.setDefault(True)
        buttons.addWidget(close)
        lay.addLayout(buttons)
        self.setMinimumWidth(min(760, max(560, window.width() - 120)))

    def _analyze(self):
        self.close()
        self.win.analyze([self.log])

    def _upload(self):
        self.win.ctl.upload_now()
        self.win.toast("Uploading the drive")
        self.close()

    def _logs(self):
        self.close()
        self.win.open_page("Logs")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)
