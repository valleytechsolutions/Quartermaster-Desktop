"""Sensors: the tyre pressure sensors, weather stations, meters, doorbells and remotes an RTL-SDR stick hears
through rtl_433, and a warning when a car's tyre sensors keep turning up along your route."""

import subprocess
import time

from PySide6.QtWidgets import QHBoxLayout

from . import sensors, theme
from .pages import cell, filling, fit_columns, page_layout, table
from .widgets import EmptyHint, Chip, Page, Reflow, StatCard, button, label

COLUMNS = ("Kind", "Model", "ID", "Reading", "Signal", "Heard", "Places", "Spread", "Last heard")


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%d s ago" % seconds
    if seconds < 3600:
        return "%d min ago" % (seconds // 60)
    return "%d h ago" % (seconds // 3600)


class SensorsPage(Page):
    title = "Sensors"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        self.help = label("Tyre pressure sensors, weather stations, utility meters, doorbells and remotes, heard "
                          "with rtl_433 on an RTL-SDR stick. It only listens. A car whose tyre sensors keep "
                          "turning up along your route, kilometres apart, raises a Car following you? alert "
                          "while you wardrive. Mark your own car's sensors as yours so they never do.", "help",
                          9.5, wrap=True)
        lay.addWidget(self.help)
        stats = self.counters = Reflow(min_width=112)
        self.cards = {}
        for key, title, color in (("all", "Sensors", theme.GOLD), (sensors.TYRE, "Tyre sensors", theme.CYAN),
                                  (sensors.WEATHER, "Weather", theme.GREEN), (sensors.METER, "Meters", theme.VIOLET),
                                  ("other", "Other", theme.BLUE)):
            self.cards[key] = StatCard(title, color)
            stats.add(self.cards[key])
        lay.addWidget(stats)
        self.status_row = row = QHBoxLayout()
        self.state = Chip("Not listening")
        row.addWidget(self.state)
        self.note = label("", "muted", 9, wrap=True)
        row.addWidget(self.note, 1)
        self.b_folder = button("Open folder", None, self.open_folder)
        row.addWidget(self.b_folder)
        lay.addLayout(row)
        self.table = table(COLUMNS, stretch=3)
        self.table_hint = EmptyHint(self.table, "Plug in an RTL-SDR stick and press Listen: tyre sensors, weather stations and meters nearby show here.")
        # Too narrow for every column: the least useful step aside first, and come back when there is room.
        fit_columns(self.table, (0, 3, 2, 8, 4, 1, 5, 7, 6))
        lay.addWidget(self.table, 1)
        self.foot = label("Select your car's tyre sensors and press Mine (again to undo), or press My car while "
                          "driving to mark the four strongest. Gold rows are yours; red rows seemed to follow you.",
                          "muted", 8.5, wrap=True)
        lay.addWidget(self.foot)
        self._keys = []
        self._sig = None
        self.b_listen = button("Listen", "primary", self.toggle)

    def actions(self):
        return [self.b_listen, button("Mine", None, self.mark_mine), button("My car", None, self.my_car_now)]

    def set_shape(self, shape):
        """Portrait: a shorter name on the folder button, so the state and its note keep the room. A short
        screen: the words above and under the list step aside, so the list has rows to show."""
        super().set_shape(shape)
        self.b_folder.setText("Folder" if shape == "narrow" else "Open folder")
        self.help.setVisible(shape != "short")
        self.foot.setVisible(shape != "short")

    def toggle(self):
        if self.ctl.sensors_running():
            self.ctl.stop_sensors()
            self.window().toast("Stopped listening for sensors")
        else:
            why = self.ctl.start_sensors(by_hand=True)     # pressed here: it gets a stick as any tool does
            if why:
                self.window().toast(why, theme.AMBER, 6)
            else:
                self.window().toast("Listening for sensors")
        self.refresh()

    def _selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._keys[r] for r in rows if r < len(self._keys)]

    def mark_mine(self):
        """Mark the selected sensors as yours, or, when they all are already, as not yours."""
        keys = self._selected()
        if not keys:
            self.window().toast("Select your car's sensors first", theme.AMBER)
            return
        mine = list(self.ctl.prefs.get("my_sensors", []))
        if all(k in mine for k in keys):
            self.ctl.set_my_sensors([k for k in mine if k not in keys])
            self.window().toast("%d sensor%s no longer marked as yours" % (len(keys), "" if len(keys) == 1 else "s"))
        else:
            self.ctl.set_my_sensors(mine + keys)
            self.window().toast("%d sensor%s marked as yours" % (len(keys), "" if len(keys) == 1 else "s"))
        self._sig = None
        self.refresh()

    def my_car_now(self):
        """The four strongest tyre sensors of the last three minutes: your own car's, heard from inside it."""
        keys = self.ctl.sensor_hub.recent_tyres()[:4]
        if not keys:
            self.window().toast("No tyre sensors heard in the last 3 minutes. Drive a little with Listen on.",
                                theme.AMBER, 6)
            return
        self.ctl.set_my_sensors(list(self.ctl.prefs.get("my_sensors", [])) + keys)
        self.window().toast("The %d strongest tyre sensors are now marked as your car's" % len(keys))
        self._sig = None
        self.refresh()

    def open_folder(self):
        folder = self.ctl.root / "sensors"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["xdg-open", str(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            self.window().toast(str(folder))

    def refresh(self):
        ctl = self.ctl
        status = ctl.sensor_status()
        running = status["state"] == "running"
        self.b_listen.setText("Stop" if running else "Listen")
        if running:
            plan = sensors.PLANS.get(status.get("plan"), ())
            self.state.set("Listening on %s" % " and ".join(f.replace("M", " MHz") for f in plan), "ok")
            self.note.setText("With the wardrive" if status.get("by_drive") else "")
        else:
            self.state.set("Not listening", "warn" if status.get("error") else "")
            self.note.setText(status.get("error") or "Press Listen, or start a wardrive: with Sensors on Auto in "
                                                     "Settings it listens whenever a stick is free.")
        counts = ctl.sensor_hub.counts()
        total = sum(counts.values())
        self.cards["all"].set(total, "%d messages" % ctl.sensor_hub.messages)
        for key in (sensors.TYRE, sensors.WEATHER, sensors.METER):
            self.cards[key].set(counts.get(key, 0))
        self.cards["other"].set(total - sum(counts.get(k, 0) for k in (sensors.TYRE, sensors.WEATHER,
                                                                        sensors.METER)))
        now = time.time()
        rows = ctl.sensor_hub.rows(now)[:500]
        sig = [(r["key"], r["count"], r["mine"], r["followed"], int(r["age"]) // 5) for r in rows]
        if sig == self._sig:
            return
        self._sig = sig
        self._keys = [r["key"] for r in rows]
        self.table.setRowCount(len(rows))
        with filling(self.table):
            for i, r in enumerate(rows):
                color = theme.GOLD if r["mine"] else theme.RED if r["followed"] else None
                values = (r["kind"] + ("  (mine)" if r["mine"] else "  (followed you?)" if r["followed"] else ""),
                          r["model"], r["id"], r["reading"] or "—",
                          "—" if r["level"] is None else "%.1f dB" % r["level"], r["count"], r["places"],
                          "%.1f km" % (r["spread"] / 1000.0) if r["spread"] >= 100 else "—", ago(r["age"]))
                for col, value in enumerate(values):
                    self.table.setItem(i, col, cell(value, color, mono=col == 2))
        self.table._fitter.fit()        # readings change how wide the columns need to be
