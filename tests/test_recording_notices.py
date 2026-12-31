"""Recording failures remain visible even when the normal log list is unchanged."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from qmdesk.wardrive import WardrivePage
from test_log_uploads import _window


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_storage_pause_and_failed_final_save_are_visible(app):
    notice = QLabel()
    page = SimpleNamespace(recording_notice=notice)
    WardrivePage._recording_state(page, {"storage_paused": True, "error": "disk full"}, True)
    assert not notice.isHidden() and "Recording paused" in notice.text()
    assert "automatically" in notice.text() and notice.toolTip() == "disk full"
    WardrivePage._recording_state(page, {"failed": "summary save failed"}, False)
    assert not notice.isHidden() and "recovery files" in notice.text()
    assert notice.toolTip() == "summary save failed"
    WardrivePage._recording_state(page, {}, True)
    assert notice.isHidden() and not notice.toolTip()


def test_recovery_notice_refreshes_without_admitting_private_files(app, tmp_path):
    ctl, window, page = _window(tmp_path)
    try:
        window.timer.stop()
        page.refresh()
        original = [row["path"] for row in page._paths]
        assert page.recovery_notice.isHidden()
        recovery = ctl.logs_dir / ".recovery"
        recovery.mkdir()
        retained = recovery / "quartermaster_20261229-000000.wigle.csv"
        retained.write_text("private recovery evidence", encoding="utf-8")
        page.refresh()
        assert not page.recovery_notice.isHidden() and not page.b_recovery.isHidden()
        assert [row["path"] for row in page._paths] == original
        assert retained.name not in ctl.uploader.sendable()
        retained.unlink()
        page.refresh()
        assert page.recovery_notice.isHidden() and page.b_recovery.isHidden()
    finally:
        window.close()
        ctl.close()



def test_retained_omissions_and_finishing_alert_storage_are_visible(app):
    notice = QLabel()
    page = SimpleNamespace(recording_notice=notice)
    status = {"storage_pressure": {"skipped": 27}, "alert_detection": {"sweep_dropped": 4},
              "alert_storage": {"storage_errors": 1, "storage_dropped": 2, "storage_failed": 0,
                                "storage_finishing": True, "storage_pending": 3}}
    WardrivePage._recording_state(page, status, False)
    assert not notice.isHidden()
    assert "27 Wi-Fi/Bluetooth" in notice.text() and "4 grouped Wi-Fi" in notice.text()
    assert "Saving 3 alert records" in notice.text() and "Alert records dropped: 2" in notice.toolTip()
    status["alert_storage"]["storage_pending"] = 0
    WardrivePage._recording_state(page, status, False)
    assert "Finishing alert log synchronization" in notice.text()


def test_permanent_ownership_error_does_not_promise_automatic_retry(app):
    notice = QLabel()
    page = SimpleNamespace(recording_notice=notice)
    WardrivePage._recording_state(page, {"storage_paused": True, "storage_pressure": {"reason": "restart"}}, True)
    assert "restart" in notice.text() and "automatically" not in notice.text()


def test_alert_status_aggregation_retains_only_bounded_numeric_facts():
    from quartermaster.engine import Wardrive
    first = SimpleNamespace(status=lambda: {"storage_pending": 2, "storage_errors": 1,
        "storage_finishing": True, "sweep_dropped": 3, "log": "private", "storage_bytes": -1})
    other = SimpleNamespace(status=lambda: {"storage_pending": 1, "storage_errors": True,
        "storage_dropped": 2 ** 64, "sweep_dropped": 2, "storage_error": "private"})
    drive = Wardrive.__new__(Wardrive)
    drive._watches, drive.watch = [first, other, first], first
    assert drive.alert_storage_status() == {"storage_pending": 3, "storage_errors": 1, "storage_finishing": True}
    assert drive.alert_detection_status() == {"sweep_dropped": 5}
    drive.watch = None
    assert drive.alert_storage_status()["storage_finishing"]
