"""A subprocess contains any native failure in cross-thread Qt object disposal."""

import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent


def test_workers_cannot_collect_gui_cycles_and_event_loop_reclaims_them():
    script = dedent("""
        import gc, threading, weakref
        from PySide6.QtCore import QCoreApplication, QEvent, QObject
        from PySide6.QtWidgets import QApplication, QMainWindow
        from qmdesk import qtgc, wars

        app = QApplication([])
        collector = qtgc.install(app)
        assert collector is qtgc.install(app)
        collector.timer.setInterval(1)
        owner = threading.get_ident()
        disposed, collections, rejected, generations = [], [], [], []
        def collection(phase, info):
            if phase == 'start':
                collections.append(threading.get_ident())
                generations.append(info['generation'])
        gc.callbacks.append(collection)

        class Probe(QObject):
            def __init__(self):
                super().__init__()
                self.cycle = self
            def __del__(self):
                disposed.append(threading.get_ident())

        for cycle in range(100):
            probe = Probe()
            reference = weakref.ref(probe)
            del probe
            def allocate():
                for _ in range(3000):
                    value = []
                    value.append(value)
                wars._all_at_once(lambda: [dict(a=i) for i in range(1000)])
                try:
                    collector.collect()
                except RuntimeError:
                    rejected.append(True)
            worker = threading.Thread(target=allocate)
            worker.start()
            worker.join(5)
            assert not worker.is_alive() and not gc.isenabled()
            assert reference() is not None
            collector.collect(full=True)
            assert reference() is None
            app.processEvents()
        assert len(disposed) == 100 and set(disposed) == {owner}
        assert collections and set(collections) == {owner} and len(rejected) == 100
        assert generations and set(generations) <= {0, 2}

        # Native widgets are also released safely, before another paint or popup.
        for _ in range(100):
            widget = QMainWindow()
            widget.cycle = widget
            widget.show()
            app.processEvents()
            widget.close()
            reference = weakref.ref(widget)
            del widget
            collector.collect(full=True)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            assert reference() is None
        assert len(gc.garbage) == 0
    """)
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script],
                            cwd=Path(__file__).resolve().parents[1],
                            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                            capture_output=True, text=True, errors="replace", timeout=60)
    assert result.returncode == 0, result.stderr[-12000:]
