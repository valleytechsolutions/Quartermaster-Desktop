"""The audit of 0.2.33: Recon keeps placing devices whatever page is shown, a plan's coverage no longer freezes the
window on long drives, and one unreadable log no longer stops a whole report."""

import os
import random
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import analysis, logbook, plans
from qmdesk.core import Controller
from test_analyze import HEADER, drive_rows, write_log


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def settle(app, rounds=4):
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


# Plans
def naive_covered(plan, route):
    dense = plans.densify(plan)
    return sum(1 for p in dense if any(plans.distance_m(p, r[:2]) < plans.COVERED_M for r in route)) / len(dense)


@pytest.mark.parametrize("lat", [0.0, 40.0, -55.0, 70.0])
def test_coverage_of_a_plan_is_exactly_what_it_was_only_quicker(lat):
    rnd = random.Random(lat)
    route, here = [], [lat, -83.0]
    for _ in range(3000):
        here[0] += rnd.uniform(-0.00006, 0.00008)
        here[1] += rnd.uniform(-0.00006, 0.0001)
        route.append((here[0], here[1], 1))
    plan = [route[i][:2] for i in range(0, 3000, 150)] + [(lat + 0.2, -82.8), (lat + 0.25, -82.7)]
    assert plans.covered(plan, route) == pytest.approx(naive_covered(plan, route))
    assert 0.0 < plans.covered(plan, route) < 1.0


def test_coverage_of_a_long_plan_after_hours_of_driving_takes_a_moment():
    rnd = random.Random(3)
    route, here = [], [40.0, -83.0]
    for _ in range(40000):          # some 6 hours at one point every 6 m
        here[0] += rnd.uniform(-0.00005, 0.00006)
        here[1] += rnd.uniform(-0.00005, 0.00007)
        route.append((here[0], here[1], 1))
    plan = [route[i][:2] for i in range(0, 40000, 500)]
    began = time.perf_counter()
    plans.covered(plan, route)
    assert time.perf_counter() - began < 1.0      # took several seconds, every 10 seconds, on the window's thread


# Unreadable logs
def test_one_broken_log_leaves_the_others_in_the_report(tmp_path):
    good = write_log(tmp_path / "quartermaster_20261128-100000.wigle.csv")
    broken = tmp_path / "quartermaster_20261128-110000.wigle.csv.gz"
    broken.write_bytes(b"\x1f\x8b\x08\x00not really gzip")
    foreign = tmp_path / "notes.csv"
    foreign.write_text("a,b,c\n1,2,3\n")
    report = analysis.analyze([good, broken, foreign], root=tmp_path)
    assert report.devices and report.files == [good]
    assert [p for p, _ in report.unreadable] == [broken, foreign]
    with pytest.raises(ValueError):
        analysis.analyze([foreign], root=tmp_path)


def test_the_logs_page_lists_a_log_it_could_not_read(tmp_path):
    good = write_log(tmp_path / "quartermaster_20261128-100000.wigle.csv")
    # Starts like a WiGLE log, so it passes the quick look, then breaks off inside a compressed stream.
    import gzip
    whole = gzip.compress((HEADER + "\n".join(drive_rows(40)) + "\n").encode())
    cut = tmp_path / "quartermaster_20261128-120000.wigle.csv.gz"
    cut.write_bytes(whole[:len(whole) // 2])
    book = logbook.open_logs([good, cut], root=tmp_path, with_companions=False)
    assert book.report is not None and book.report.devices
    assert good in book.files and cut not in book.files
    assert cut in [p for p, _ in book.missing]
    # With nothing readable, the page still opens and says why.
    book = logbook.open_logs([cut], root=tmp_path, with_companions=False)
    assert book.report is None and [p for p, _ in book.missing] == [cut]


# Recon off screen
def test_recon_keeps_placing_devices_while_another_page_is_shown(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.timer.stop()
    window.resize(1280, 800)
    window.show()
    ctl.start()
    ctl.start_recon()
    window.open_page("Settings")
    ran = []
    ctl.later(lambda: ran.append(True))
    end = time.time() + 6
    while time.time() < end:
        window.refresh()
        settle(app)
    assert ran                               # the engine's calls ran with Settings shown
    assert ctl.locator.tracks                # and Recon placed what it heard
    ctl.close()
