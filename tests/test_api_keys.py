"""Settings > API Keys: at the bottom of Settings, and a saved key locked behind Test, Change and Remove."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import accounts, config

from qmdesk.core import Controller


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def keyfile(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    monkeypatch.setattr(accounts, "PATH", path)
    return path


def spin(app, seconds=0.2):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def make_card(tmp_path):
    from qmdesk.pages import ApiKeysCard
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.tested = []
    ctl.test_key = lambda service, done: ctl.tested.append(service)
    card = ApiKeysCard(ctl)
    card.resize(700, 900)
    card.show()
    return ctl, card


def test_no_key_shows_boxes_and_save_needs_every_part(app, tmp_path, keyfile):
    ctl, card = make_card(tmp_path)
    wigle = card.sites["wigle"]
    assert wigle.editor.isVisible() and not wigle.locked.isVisible()
    assert not wigle.b_cancel.isVisible()
    assert not wigle.b_save.isEnabled()
    wigle.edits["wigle_name"].setText("AIDname")
    assert not wigle.b_save.isEnabled()             # half a WiGLE key is not saved
    wigle.edits["wigle_token"].setText("token-token-t0k3n")
    assert wigle.b_save.isEnabled()
    wigle.save()
    spin(app)
    assert accounts.load()["wigle_token"] == "token-token-t0k3n"
    assert wigle.locked.isVisible() and not wigle.editor.isVisible()
    assert all(not e.text() for e in wigle.edits.values())      # nothing left in a box to type over
    assert ctl.tested == ["wigle"]                  # a new key is tested at once
    assert wigle.mask.text().endswith("0k3n") and "t0k3n" not in wigle.mask.text()
    card.close()


def test_wigle_encoded_text_fills_both(app, tmp_path, keyfile):
    import base64
    _ctl, card = make_card(tmp_path)
    wigle = card.sites["wigle"]
    wigle.edits["wigle_name"].setText(base64.b64encode(b"AIDxyz123:secrettoken").decode())
    assert wigle.b_save.isEnabled()
    wigle.save()
    assert accounts.load()["wigle_name"] == "AIDxyz123" and accounts.load()["wigle_token"] == "secrettoken"
    card.close()


def test_saved_key_is_locked_until_change(app, tmp_path, keyfile):
    accounts.save({"wdgwars_key": "k" * 60 + "WXYZ"}, keyfile)
    ctl, card = make_card(tmp_path)
    site = card.sites["wdgwars"]
    assert site.locked.isVisible() and not site.editor.isVisible()
    assert site.mask.text().endswith("WXYZ")
    site.b_test.click()
    assert ctl.tested == ["wdgwars"] and site.result.text() == "Testing…"
    site.change()
    assert site.editor.isVisible() and site.b_cancel.isVisible()
    site.edits["wdgwars_key"].setText("oops")
    site.cancel()                                    # Cancel keeps the old key
    assert accounts.load()["wdgwars_key"].endswith("WXYZ")
    assert site.locked.isVisible() and not site.edits["wdgwars_key"].text()
    site.change()
    site.edits["wdgwars_key"].setText("n" * 64)
    site.save()
    assert accounts.load()["wdgwars_key"] == "n" * 64
    assert site.locked.isVisible()
    card.close()


def test_remove_needs_two_presses(app, tmp_path, keyfile):
    accounts.save({"wardrift_key": "w" * 40}, keyfile)
    _ctl, card = make_card(tmp_path)
    site = card.sites["wardrift"]
    site.b_remove.click()
    assert accounts.load()["wardrift_key"] == "w" * 40      # one press only asks
    assert site.b_remove.objectName() == "danger"
    site._confirm.stop()
    site._unarm()
    assert site.b_remove.text() == "Remove"
    site.b_remove.click()
    site.b_remove.click()
    assert accounts.load()["wardrift_key"] == ""
    assert site.editor.isVisible() and not site.locked.isVisible()
    card.close()


def test_keys_are_last_in_settings(app, tmp_path, keyfile):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    settings = window.pages["Settings"]
    lay = settings.body.layout()
    widgets = [lay.itemAt(i).widget() for i in range(lay.count()) if lay.itemAt(i).widget() is not None]
    assert widgets[-1] is settings.keys
    window.open_api_keys()
    spin(app, 0.4)
    assert not settings.keys.visibleRegion().isEmpty()
    assert QApplication.focusWidget() is settings.keys.sites["wigle"].edits["wigle_name"]
    window.close()


@pytest.mark.parametrize("size", [(960, 600), (600, 960)])
def test_keys_card_fits(app, tmp_path, keyfile, size):
    accounts.save({"wigle_name": "AIDabc", "wigle_token": "t" * 32, "wdgwars_key": "k" * 64}, keyfile)
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(*size)
    window.show()
    window.open_api_keys()
    spin(app, 0.4)
    settings = window.pages["Settings"]
    card = settings.keys
    assert card.width() <= settings.scroll.viewport().width()
    for site in card.sites.values():
        for b in (site.b_test, site.b_change, site.b_remove):
            if b.isVisible():
                assert b.width() >= b.minimumSizeHint().width() - 1
    window.close()
