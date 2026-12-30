"""Coverage tours must be connected in the directions a street map permits."""

import math

import pytest

from qmdesk.roads import Area, Coverage, RoadGraph, RoadNetwork, cover_area, square_key


HOME = (40.01, -83.01)


def point(east=0.0, north=0.0):
    return (HOME[0] + north / 111320.0,
            HOME[1] + east / (111320.0 * math.cos(math.radians(HOME[0]))))


def graph_of(*lines):
    graph = RoadGraph()
    graph.add_lines([("minor", "Street %d" % i, direction, points)
                     for i, (direction, points) in enumerate(lines)])
    return graph


def assert_allowed(graph, ids, start, end=None):
    assert ids and ids[0] == graph.nearest(*start)
    if end is not None:
        assert ids[-1] == graph.nearest(*end)
    for u, v in zip(ids, ids[1:]):
        assert v in graph.adj[u], "route must not jump between disconnected streets"
        assert graph.adj[u][v][3], "route must follow the permitted one-way direction"


@pytest.mark.parametrize("finish", ["start", "end"])
def test_one_way_dead_end_cannot_be_returned_as_a_round_trip(finish):
    a, b = point(), point(200)
    graph = graph_of((1, [a, b]))
    ids, why = cover_area(graph, Area([square_key(*HOME)]), a, a, finish)
    assert ids is None
    assert "one-way" in why and "Move" in why


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("finish", ["end", "anywhere"])
def test_one_way_dead_end_keeps_its_valid_open_route(direction, finish):
    a, b = point(), point(200)
    graph = graph_of((direction, [a, b]))
    start, end = (a, b) if direction == 1 else (b, a)
    ids, facts = cover_area(graph, Area([square_key(*HOME)]), start, end, finish)
    assert_allowed(graph, ids, start, end)
    assert facts["missed"] == 0


def test_requested_finish_upstream_of_one_way_is_unavailable():
    a, b = point(), point(200)
    graph = graph_of((1, [a, b]))
    ids, why = cover_area(graph, Area([square_key(*HOME)]), b, a, "end")
    assert ids is None and "one-way" in why


def test_disconnected_requested_finish_cannot_be_silently_omitted():
    a, b, c, d = point(), point(100), point(0, 200), point(100, 200)
    graph = graph_of((0, [a, b]), (0, [c, d]))
    ids, why = cover_area(graph, Area([square_key(*HOME)]), a, d, "end")
    assert ids is None and "connected route" in why


def test_two_way_dead_end_still_supports_a_round_trip():
    a, b = point(), point(200)
    graph = graph_of((0, [a, b]))
    ids, facts = cover_area(graph, Area([square_key(*HOME)]), a, finish="start")
    assert_allowed(graph, ids, a, a)
    assert graph.nearest(*b) in ids and facts["missed"] == 0


def test_directed_detour_keeps_a_complete_connected_round_trip():
    a, b, c = point(), point(200), point(100, 160)
    graph = graph_of((1, [a, b]), (0, [b, c]), (0, [c, a]))
    ids, facts = cover_area(graph, Area([square_key(*HOME)]), a, finish="start")
    assert_allowed(graph, ids, a, a)
    driven = {frozenset((u, v)) for u, v in zip(ids, ids[1:])}
    required = {frozenset((u, v)) for u, adj in enumerate(graph.adj) for v in adj}
    assert driven == required and facts["missed"] == 0


def test_a_gap_cannot_be_bridged_by_reversing_a_one_way():
    a, b = point(), point(200)
    graph = graph_of((1, [a, b]))
    tour = Coverage(graph, Area([square_key(*HOME)]))
    sa, sb = graph.nearest(*a), graph.nearest(*b)
    tour._build(tour._region(), {sa, sb})
    eid = next(i for i, edge in enumerate(tour.edges) if {edge.u, edge.v} == {sa, sb})
    forward = tour.edges[eid].u == sa
    # The next step itself is allowed, but getting from b to its start would require the forbidden direction.
    assert tour._legal([(eid, forward)], sb) is None


def test_a_gap_with_a_directed_detour_is_repaired():
    a, b, c = point(), point(200), point(100, 160)
    graph = graph_of((1, [a, b]), (1, [b, c]), (1, [c, a]))
    tour = Coverage(graph, Area([square_key(*HOME)]))
    sa, sb, sc = (graph.nearest(*p) for p in (a, b, c))
    tour._build(tour._region(), {sa, sb, sc})
    eid = next(i for i, edge in enumerate(tour.edges) if {edge.u, edge.v} == {sa, sb})
    steps = tour._legal([(eid, tour.edges[eid].u == sa)], sb)
    assert steps is not None
    ids = [sb]
    for i, forward in steps:
        edge = tour.edges[i]
        chain = edge.ids if forward else edge.ids[::-1]
        assert chain[0] == ids[-1]
        ids.extend(chain[1:])
    assert_allowed(graph, ids, b, b)
    assert sc in ids and sa in ids


@pytest.fixture
def distant_pin_network(monkeypatch):
    a, b, c, far = point(), point(160), point(80, 120), point(-1000)
    net = RoadNetwork(online=None)
    net.graph = graph_of((0, [a, b, c, a]), (0, [far, a]))
    # All street data is supplied by the fixture. Route joins still use the real directed graph pathfinder.
    monkeypatch.setattr(net, "ensure", lambda *args, **kwargs: True)
    return net, Area([], (a, b, 150)), a, far


def test_distant_start_round_trip_returns_to_the_actual_start(distant_pin_network):
    net, area, _a, far = distant_pin_network
    points, _names, _junctions, facts = net.cover(area, start=far, finish="start")
    ids = [net.graph.nearest(*p) for p in points]
    assert_allowed(net.graph, ids, far, far)
    assert facts["missed"] == 0


@pytest.mark.parametrize("which", ["start", "finish", "return"])
def test_distant_pin_connection_failure_is_reported(distant_pin_network, which):
    net, area, a, far = distant_pin_network
    near_id, far_id = net.graph.nearest(*a), net.graph.nearest(*far)
    u, v = (far_id, near_id) if which == "start" else (near_id, far_id)
    metres, name, cls, _allowed = net.graph.adj[u][v]
    net.graph.adj[u][v] = (metres, name, cls, False)
    if which == "start":
        result = net.cover(area, start=far, finish="anywhere")
    elif which == "finish":
        result = net.cover(area, start=a, end=far, finish="end")
    else:
        result = net.cover(area, start=far, finish="start")
    assert result[:3] == (None, None, None)
    assert "No allowed street route" in result[3]
