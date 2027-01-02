"""The Logs page's tabs: aircraft and LoRa logs on their own, with what each holds and where it was heard."""

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from quartermaster import accounts

from qmdesk import logbook
from test_logs import STEM, _controller, write_aircraft, write_drive, write_lora, write_mesh

LISTEN, PACKETS = "quartermaster_20261203-211500", "quartermaster_20261204-211500"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path, monkeypatch):
    from qmdesk.window import MainWindow
    monkeypatch.setattr(accounts, "PATH", tmp_path / "accounts.json")
    accounts.save({"wdgwars_key": "k" * 64, "wardrift_key": "w" * 40, "wigle_name": "AIDabc", "wigle_token": "t" * 32},
                  accounts.PATH)
    ctl = _controller(tmp_path)
    write_drive(ctl.root)
    logs = ctl.root / "logs"
    begun = logbook.started(LISTEN)
    write_aircraft(logs, LISTEN, begun)
    write_mesh(logs, LISTEN, begun)
    write_lora(logs, LISTEN, begun)
    write_lora(logs, PACKETS, begun + 86400)
    window = MainWindow(ctl, splash=False)
    window.resize(1280, 800)
    window.show()
    window.open_page("Logs")
    page = window.pages["Logs"]
    page.refresh()
    yield page
    window.close()
    ctl.close()


def cells(page, row):
    return [page.rows.index(row, column).data() for column in range(page.rows.columnCount())]


def test_held_counts_the_table_beside_the_file(tmp_path):
    begun = logbook.started(LISTEN)
    write_aircraft(tmp_path, LISTEN, begun)
    write_mesh(tmp_path, LISTEN, begun)
    write_lora(tmp_path, LISTEN, begun)
    air = logbook.held(tmp_path / (LISTEN + ".aircraft.json.gz"))
    nodes = logbook.held(tmp_path / (LISTEN + ".mesh.json.gz"))
    assert air["count"] == 4 and air["placed"] == 3
    assert nodes["count"] == 2 and nodes["placed"] == 1 and nodes["packets"] > 0
    assert logbook.held(tmp_path / (LISTEN + ".lora.jsonl")) is None
    assert logbook.held(tmp_path / "quartermaster_20200101-000000.aircraft.json.gz") is None
    assert logbook.started(LISTEN) == 1796332500 and logbook.started("something.csv") is None


def test_aircraft_tab_lists_each_listen_with_what_it_heard(page):
    page.open_tab("aircraft")
    assert [f["name"] for f in page._paths] == [LISTEN + ".aircraft.json.gz", STEM + ".aircraft.json.gz"]
    listen, drive = cells(page, 0), cells(page, 1)
    assert listen[0].startswith(time.strftime("%a %Y-%m-%d %H:%M", time.localtime(logbook.started(LISTEN))))
    assert listen[1] == "4 aircraft · 3 mapped"
    assert listen[3].startswith("Listening") and drive[3].startswith("Wardrive")
    assert LISTEN in page.rows.index(0, 0).data(Qt.ItemDataRole.ToolTipRole)
    assert page.table.isColumnHidden(4) and not page.table.isColumnHidden(5)        # WiGLE takes no aircraft
    assert page.tab_buttons["aircraft"].text().split() == ["Aircraft", "2"]
    for tool in (page.b_report, page.b_export, page.b_history, page.b_import, page.show_pick, page.drop_hint):
        assert tool.isHidden()


def test_lora_tab_joins_nodes_and_packets_and_deletes_both(page):
    page.open_tab("lora")
    assert [f["name"] for f in page._paths] == [PACKETS + ".lora.jsonl", LISTEN + ".mesh.json.gz",
                                                 STEM + ".mesh.json.gz"]
    assert cells(page, 0)[1] == "packets only" and cells(page, 1)[1] == "2 nodes · 1 mapped"
    assert LISTEN + ".lora.jsonl" in page.rows.index(1, 0).data(Qt.ItemDataRole.ToolTipRole)
    logs = page.ctl.root / "logs"
    page.delete([page._paths[1]], confirm=False)
    assert not list(logs.glob(LISTEN + ".mesh*")) and not list(logs.glob(LISTEN + ".lora*"))
    assert (logs / (LISTEN + ".aircraft.json.gz")).exists() and (logs / (STEM + ".lora.jsonl")).exists()


def test_upload_all_sends_only_the_tab(page, monkeypatch):
    asked = []
    monkeypatch.setattr(page.ctl, "upload_now", lambda names=None, service=None: asked.append(names) or 1)
    page.open_tab("aircraft")
    page.upload_all()
    page.open_tab("all")
    page.upload_all()
    assert sorted(asked[0]) == [STEM + ".aircraft.json.gz", LISTEN + ".aircraft.json.gz"] and asked[1] is None


def test_a_log_opens_at_its_kind_and_the_other_tabs_come_back(app, page):
    page.open_tab("lora")
    page.table.selectRow(1)
    page.open_logs()
    page.analyzer.open(page.analyzer.paths, wait=True)
    assert page.analyzer.current == "lora"
    page.show_list()
    page.open_tab("drives")
    assert [f["kind"] for f in page._paths] == ["Wi-Fi + BT"] and not page.b_history.isHidden()
    page.open_logs()
    page.analyzer.open(page.analyzer.paths, wait=True)
    assert page.analyzer.current == "overview"
    page.show_list()
    page.open_tab("all")
    assert len(page._paths) == 8 and not page.table.isColumnHidden(4)
    assert cells(page, 0)[0].startswith("quartermaster_")


def test_imported_only_does_not_empty_the_listening_tabs(page):
    page.show_pick.setCurrentIndex(page.show_pick.findData("imported"))
    page.open_tab("aircraft")
    assert len(page._paths) == 2
    page.log_search.setText("no such log")
    page._filter_logs()
    assert not page._paths and "No logs match" in page.table_hint.source


@pytest.mark.parametrize("size", [(800, 480), (480, 800), (720, 720), (960, 600)])
def test_tabs_fit_every_screen(app, page, size):
    page.window().resize(*size)
    for key in ("aircraft", "lora", "drives", "all"):
        page.open_tab(key)
        for _ in range(4):
            app.processEvents()
        assert page.minimumSizeHint().width() <= page.width()
        assert page.table.horizontalScrollBar().maximum() == 0
        assert all(b.fontMetrics().horizontalAdvance(b.text()) <= b.width() for b in page.tab_buttons.values())


def test_tabs_take_two_rows_where_their_names_do_not_fit(app):
    """Windows draws wider letters, and the four names then don't fit side by side on a narrow screen."""
    from qmdesk.widgets import TabButton, TabRow
    window = QWidget()
    window.resize(1600, 200)
    row = TabRow(window)
    tabs = [TabButton(name) for name in ("All logs  11", "Wardrives  1", "Aircraft  3", "LoRa  4")]
    for b in tabs:
        row.add(b)
    window.show()
    fits = sum(b.sizeHint().width() for b in tabs) + 3 * row.GAP
    for width, rows in ((fits + 200, 1), (fits, 1), (fits - 1, 2), (row.minimumSizeHint().width(), 2), (fits, 1)):
        row.resize(width, row.height())
        app.processEvents()
        assert row.width() == width
        assert len({b.y() for b in tabs}) == rows
        assert all(b.width() >= b.sizeHint().width() and row.rect().contains(b.geometry()) for b in tabs)
        assert not any(a.geometry().intersects(b.geometry()) for a in tabs for b in tabs if a is not b)
    # A count that grows needs more room.
    tabs[0].setText("All logs  12,345")
    app.processEvents()
    assert len({b.y() for b in tabs}) == 2
    window.close()
