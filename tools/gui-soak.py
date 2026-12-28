"""Offscreen popup, summary and rotation disposal with a busy allocation worker."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import weakref

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QMDESK_OFFLINE"] = "1"
os.environ["QMDESK_WINDOW_POPUPS"] = "0"


def rss():
    if os.name != "nt":
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1024
        return None
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                    ("working", ctypes.c_size_t), ("other", ctypes.c_size_t * 6)]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    read = kernel.K32GetProcessMemoryInfo
    read.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), wintypes.DWORD]
    if not read(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return counters.working


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=float, default=15)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if not 0 < args.minutes <= 120:
        parser.error("minutes must be between 0 and 120")
    with tempfile.TemporaryDirectory(prefix="qmdesk-gui-soak-") as settings:
        for name in ("XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA"):
            os.environ[name] = settings
        os.environ["QUARTERMASTER_CONFIG"] = str(Path(settings) / "config.json")
        run(args)


def run(args):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QtMsgType, qVersion, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
    from qmdesk import popups, qtgc, theme
    from qmdesk.drivesummary import DriveSummary
    from qmdesk.rotation import Rotation
    from qmdesk.tilemap import TileMap

    errors, warnings = [], []
    def exception(kind, value, tb):
        errors.append(str(value))
        sys.__excepthook__(kind, value, tb)
    sys.excepthook = exception
    # The offscreen plugin repeats harmless window-manager messages on every popup.
    def qt_message(kind, context, message):
        if message.startswith("QFontDatabase: Cannot find font directory"):
            if message not in warnings:
                warnings.append(message)
            return
        if "plugin does not support" not in message and kind in (
                QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) and len(errors) < 100:
            errors.append(message)
    qInstallMessageHandler(qt_message)
    app = QApplication([])
    theme.load_fonts()
    app.setFont(theme.ui_font(10))
    app.setStyleSheet(theme.STYLE)
    collector = qtgc.install(app)
    collected_on = set()
    callback = lambda phase, info: collected_on.add(threading.get_ident()) if phase == "start" else None
    gc.callbacks.append(callback)
    owner = threading.get_ident()
    stopped = threading.Event()

    def allocate():
        while not stopped.is_set():
            for _ in range(1000):
                value = []
                value.append(value)
            stopped.wait(.02)

    worker = threading.Thread(target=allocate, name="allocation-soak")
    worker.start()
    canvas = TileMap(online=False)
    canvas.resize(640, 480)
    canvas.show()
    references, samples = [], []
    start, next_sample, cycles, baseline = time.monotonic(), 0.0, 0, None
    max_cycle, result = 0.0, "failed"

    def cycle():
        window = QMainWindow()
        window.ctl = SimpleNamespace(cfg={}, prefs={})
        window.open_page = lambda *_: None
        window.cycle = window
        window.show()
        Rotation(window, {}, screen_display=SimpleNamespace())
        summary = DriveSummary(window, {}, 0, 0)
        popups.show(summary)
        summary._logs()
        dialog = QDialog(window)
        QTimer.singleShot(1, dialog.reject)
        popups.run(dialog)
        dialog.deleteLater()
        references.append(weakref.ref(window))
        window.close()

    try:
        while time.monotonic() - start < args.minutes * 60:
            tick = time.monotonic()
            cycle()
            canvas.repaint()
            app.processEvents()
            cycles += 1
            if cycles % 25 == 0:
                collector.collect(full=True)
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                assert all(reference() is None for reference in references), "Closed windows retained"
                references.clear()
                assert not errors, errors[:5]
                assert collected_on == {owner}, "Cycles collected outside GUI thread"
                assert not gc.isenabled(), "Automatic worker collection re-enabled"
                current = rss()
                if baseline is None:
                    baseline = current
                assert current <= baseline + 96 * 1024 * 1024, "GUI resident memory growth"
            max_cycle = max(max_cycle, time.monotonic() - tick)
            if time.monotonic() >= next_sample:
                sample = {"seconds": round(time.monotonic() - start, 2), "cycles": cycles,
                          "rss_bytes": rss(), "threads": threading.active_count(),
                          "max_cycle_seconds": round(max_cycle, 4)}
                samples.append(sample)
                print(json.dumps(sample), flush=True)
                next_sample = time.monotonic() + 60
            time.sleep(.02)
        result = "passed"
    finally:
        stopped.set()
        worker.join(5)
        canvas.close()
        collector.collect(full=True)
        gc.callbacks.remove(callback)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"result": result, "seconds": time.monotonic() - start,
            "python": sys.version, "qt": qVersion(), "cycles": cycles, "samples": samples,
            "physical_hardware_tested": False, "errors": errors, "warnings": warnings}, indent=2) + "\n")
    print("PASS: GUI disposal soak", flush=True)


if __name__ == "__main__":
    main()
