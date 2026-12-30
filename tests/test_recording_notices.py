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
