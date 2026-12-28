from types import SimpleNamespace

from quartermaster.radio.wifi import AdapterScanner


def scanner(adapter, clock=lambda: 10.0):
    return AdapterScanner(adapter, clock=clock, requester=SimpleNamespace(close=lambda: None),
                          health_reader=lambda *args: {"rfkill": "", "admin_up": True})
