import os

import pytest


@pytest.fixture(autouse=True)
def fake_linux_uid_on_windows(monkeypatch):
    # These tests use in-memory radio/NM backends. A stable UID is needed to
    # validate journal names even when their protocol tests run on Windows.
    if os.name == "nt":
        monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
