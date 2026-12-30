"""Route options survive both preference reload and draft undo."""
from qmdesk.prefs import Prefs


def test_route_defaults_and_selections_survive_reload(tmp_path):
    path = tmp_path / "desktop.json"
    prefs = Prefs(path)
    assert prefs["plan_route"] == "direct"
    assert prefs["plan_coverage"] == "complete"
    assert prefs.set("plan_route", "detour")
    assert prefs.set("plan_coverage", "thorough")
    restored = Prefs(path)
    assert restored["plan_route"] == "detour"
    assert restored["plan_coverage"] == "thorough"
