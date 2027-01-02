"""3.5 resilience: the acceptance fixtures on supplied figures and on a small synthetic network, and runs on the real one."""
from collections import Counter
import json
import math
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pyproj
import pytest
from shapely.geometry import LineString

from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.models.planning import SavedRun
from server.services.logistics_insights import misplaced
from server.services.planning import brief, exports, graph_edit, travel
from server.services.planning.contract import Progress, StudyCancelled
from server.services.planning.freight import compare_freight
from server.services.planning.resilience import assess_resilience, road_price
from server.services.planning.study_map import outcome
from server.services.planning.warehouses import plan_warehouses
from tests import routing_helpers

BASE = travel.projected((21.0, 79.0))
TO_WGS = pyproj.Transformer.from_crs(7755, 4326, always_xy=True)
MP = "Madhya Pradesh"


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


def _closing(facility, case="closed"):
    return {"case_id": case, "event": {"type": "facility_closed", "facility_id": facility}}


def _rows(case):
    return {r["record_id"]: r for r in case.rows}


# --- R01 to R03: closures on supplied figures ------------------------------------------------------------------------


def _ports_a_and_b(**changes):
    """60 t on A, of which 45 may also use B at 120 a tonne more, and 40 t on B."""
    def option(facility, hours, cost):
        return {"facility_id": facility, "hours": hours, "cost_inr_per_tonne": cost}
    return {
        "facilities": [{"facility_id": "A", "location": {"type": "coordinate", "latitude": 19.0, "longitude": 73.0}},
                       {"facility_id": "B", "location": {"type": "coordinate", "latitude": 22.8, "longitude": 69.7}}],
        "records": [
            {"record_id": "0045", "weight": 45, "assigned_facility_id": "A", "options": [option("A", 5, 1000), option("B", 9, 1120)]},
            {"record_id": "0015", "weight": 15, "assigned_facility_id": "A", "options": [option("A", 6, 1100)]},
            {"record_id": "0040", "weight": 40, "assigned_facility_id": "B", "options": [option("B", 4, 900)]}],
        "allocation_basis": "observed", "cost_basis": "supplied", "objective": "generalised_cost",
        "rate_note": "contracts of 2026-11-30", "scenarios": [_closing("A")], **changes}


def test_closing_a_port_diverts_45_and_leaves_15_unserved(store):
    result = assess_resilience(_ports_a_and_b(), store)
    base, case = result.cases
    assert base.totals["served_weight"] == 100 and [f["weight"] for f in base.totals["facilities"]] == [60, 40]
    totals = case.totals
    assert totals["exposed_weight"] == 60 and totals["exposed_percent_of_served"] == 60
    assert totals["served_weight"] == 85 and totals["by_allocation_outcome"]["unserved"] == {"records": 1, "weight": 15}
    assert totals["diverted_to"] == [{"facility_id": "B", "name": base_name(result, "B"), "records": 1, "weight": 45}]
    assert totals["comparable"] == {"weight": 85, "priced_weight": 85, "unpriced_weight": 0, "cost_change_inr_per_month": 5400}
    rows = _rows(case)
    assert rows["0045"]["allocation_outcome"] == "diverted" and rows["0045"]["cost_change_inr_per_tonne"] == 120
    assert rows["0045"]["hours_change"] == 4 and rows["0045"]["route_outcome"] == "lost_access"
    lost = rows["0015"]
    assert lost["facility_id"] is None and lost["cost_change_inr_per_tonne"] is None and lost["hours_change"] is None
    assert "closed" in lost["reason"] and rows["0040"]["allocation_outcome"] == "retained" and rows["0040"]["exposed"] is False
    assert {w.code for w in result.warnings} >= {"no_capacity_check", "newly_unserved"}
    assert result.provenance["graph_fingerprint"] is None          # supplied figures need no road network


def base_name(result, facility):
    return next(f["name"] for f in result.inputs["facilities"] if f["facility_id"] == facility)


def test_fixed_destinations_leave_all_60_unserved(store):
    totals = assess_resilience(_ports_a_and_b(adaptation="fixed"), store).cases[1].totals
    assert totals["served_weight"] == 40 and totals["by_allocation_outcome"]["unserved"]["weight"] == 60 and totals["diverted_to"] == []
    assert totals["comparable"]["cost_change_inr_per_month"] == 0 and totals["comparable"]["weight"] == 40


def test_an_event_that_touches_nobody_reproduces_the_baseline_and_order_does_not_matter(store):
    idle = {"facility_id": "C", "location": {"type": "coordinate", "latitude": 13.0, "longitude": 80.2}}
    request = _ports_a_and_b()
    request["facilities"].append(idle)
    for record in request["records"]:
        record["permitted_facility_ids"] = [o["facility_id"] for o in record["options"]]
    first = assess_resilience({**request, "scenarios": [_closing("C", "idle"), _closing("A", "a")]}, store)
    second = assess_resilience({**request, "scenarios": [_closing("A", "a"), _closing("C", "idle")]}, store)
    idle_case = first.cases[1]
    assert all(r["facility_id"] == r["baseline_facility_id"] and r["hours_change"] == 0 and r["cost_change_inr_per_tonne"] == 0
               and r["route_outcome"] == "unchanged" for r in idle_case.rows)
    assert idle_case.totals["exposed_weight"] == 0
    by_id = {c.case_id: c.model_dump() for c in second.cases}
    assert all(c.model_dump() == by_id[c.case_id] for c in first.cases)


def test_an_observed_choice_stays_even_when_another_port_is_cheaper(store):
    request = _ports_a_and_b(scenarios=[_closing("B")])
    request["records"][0]["options"][1]["cost_inr_per_tonne"] = 1
    rows = _rows(assess_resilience(request, store).cases[1])
    assert rows["0045"]["facility_id"] == "A" and rows["0045"]["allocation_outcome"] == "retained"
    chosen = _rows(assess_resilience({**request, "allocation_basis": "model_selected",
                                      "records": [{k: v for k, v in r.items() if k != "assigned_facility_id"} for r in request["records"]]},
                                     store).cases[0])
    assert chosen["0045"]["facility_id"] == "B"


def test_a_missing_assignment_is_unknown_not_unexposed(store):
    request = _ports_a_and_b()
    del request["records"][1]["assigned_facility_id"]
    result = assess_resilience(request, store)
    row, totals = _rows(result.cases[1])["0015"], result.cases[1].totals
    assert row["exposed"] is None and row["allocation_outcome"] == "unresolved" and result.status == "partial"
    assert totals["weight_without_known_baseline"] == 15 and totals["exposed_percent_of_served"] == pytest.approx(100 * 45 / 85)


def test_the_limits_of_the_study_hold_for_a_diversion(store):
    rows = _rows(assess_resilience(_ports_a_and_b(max_hours=8), store).cases[1])
    assert rows["0045"]["allocation_outcome"] == "unserved" and "over the limit of 8 h" in rows["0045"]["reason"]
    unpriced = _ports_a_and_b()
    unpriced["records"][0]["options"][1]["cost_inr_per_tonne"] = None
    row = _rows(assess_resilience(unpriced, store).cases[1])["0045"]
    assert row["allocation_outcome"] == "unresolved" and "no price" in row["reason"]


@pytest.mark.parametrize("change, text", [
    ({"scenarios": [_closing("Secret-9")]}, "scenarios row 1: facility_id is not a facility of this study"),
    ({"scenarios": [_closing("A"), _closing("B")]}, "case_id must be unique"),
    ({"rate_note": "no date"}, "rate_note with a date"),
    ({"cost_basis": "none"}, "cost_basis is required"),
    ({"all_districts": True}, "exactly one baseline"),
    ({"facilities": []}, "facilities are required"),
    ({"allocation_basis": "model_selected"}, "allocation_basis is model_selected"),
    ({"scenarios": [{"case_id": "x", "event": {"type": "road_closed", "graph_fingerprint": "0" * 64, "section_ids": ["1-2"]}}]}, "not tied to roads"),
    ({"facilities": [{"facility_id": "Secret-JNPT"}]}, "is not one of the"),
    ({"facilities": [{"facility_id": "PRT-003"}, {"facility_id": "JNPT"}]}, "facilities row 2 names a port that another row has too"),
    ({"cost_basis": "road_model"}, "records row 1 gives a cost, but cost_basis is not supplied"),
])
def test_requests_that_cannot_be_compared_are_refused_without_repeating_them(store, change, text):
    with pytest.raises(ToolInputError) as caught:
        assess_resilience(_ports_a_and_b(**change), store)
    assert text in str(caught.value) and "Secret" not in str(caught.value)


# --- R04 to R06: a small network ---------------------------------------------------------------------------------------
#
#            C                 A to B is 140 km direct, with one node M half way, or 280 km through C.
#          /   \               D hangs on B by a single road. X is a separate north-south road that crosses A-M
#   W --- A --M-- B --- E      without a junction at (35, 0).
#                 |
#                 D

XY = {"A": (0, 0), "M": (70, 0), "B": (140, 0), "C": (70, 121.24), "D": (140, -70), "W": (-20, 0), "E": (160, 0),
      "X1": (35, -200), "X2": (35, 200)}
NAMES = list(XY)
ROADS = [("A", "M"), ("M", "B"), ("A", "C"), ("C", "B"), ("B", "D"), ("W", "A"), ("B", "E"), ("X1", "X2")]


def _at(x_km, y_km):
    longitude, latitude = TO_WGS.transform(BASE[0] + 1000 * x_km, BASE[1] + 1000 * y_km)
    return {"type": "coordinate", "latitude": float(latitude), "longitude": float(longitude)}


def _network(monkeypatch, xy=XY, roads=ROADS, bridges=()):
    names = list(xy)
    index = [(names.index(a), names.index(b)) for a, b in [*roads, *bridges]]
    graph = routing_helpers.graph(BASE + 1000 * np.array([xy[n] for n in names], dtype=float), index,
                                  [(names.index(a), names.index(b)) for a, b in bridges])
    network = travel.Network(graph, travel.graph_fingerprint(graph))
    monkeypatch.setattr(travel, "capture", lambda store: network)
    monkeypatch.setattr(graph_edit, "_road_at", lambda *a: None)
    return network


def _section(network, a, b, names=NAMES):
    return graph_edit.section_of(network.graph, names.index(a), names.index(b)).id


def _roads_study(network, event, records=(("r", "A", 10.0),), facility="B", xy=XY, **changes):
    return {"facilities": [{"facility_id": "F", "location": _at(*xy[facility])}],
            "records": [{"record_id": i, "location": _at(*xy[p]), "weight": w} for i, p, w in records],
            "vehicle_type": "LMV", "scenarios": [{"case_id": "x", "event": event}], **changes}


def _closed(network, *sections, **more):
    return {"type": "road_closed", "graph_fingerprint": network.fingerprint, "section_ids": list(sections), **more}


pytestmark = pytest.mark.usefixtures("tiny_component_floor")


def test_a_closed_road_forces_the_bypass_and_the_shared_graph_stays_whole(store, monkeypatch):
    network = _network(monkeypatch)
    result = assess_resilience(_roads_study(network, _closed(network, _section(network, "A", "M"))), store)
    row = result.cases[1].rows[0]
    assert row["baseline_hours"] == pytest.approx(2.0, rel=0.02) and row["hours"] == pytest.approx(4.0, rel=0.02)
    assert row["exposed"] and row["route_outcome"] == "worsened" and row["allocation_outcome"] == "retained" and not row["needs_review"]
    event = result.cases[1].totals["event"]
    assert event["km_chosen"] == pytest.approx(140, rel=0.02) and event["both_directions"] and len(event["sections"]) == 1
    assert travel.graph_fingerprint(network.graph) == network.fingerprint
    assert assess_resilience(_roads_study(network, _closed(network, _section(network, "X1", "X2"))), store).cases[1].rows[0]["hours_change"] == 0


def test_a_section_runs_from_junction_to_junction():
    network = travel.Network(routing_helpers.graph(1000 * np.array(list(XY.values()), dtype=float),
                                                   [(NAMES.index(a), NAMES.index(b)) for a, b in ROADS]), "f")
    whole = graph_edit.section_of(network.graph, NAMES.index("M"), NAMES.index("B"))
    assert [NAMES[n] for n in whole.nodes] == ["A", "M", "B"]
    assert graph_edit.parse_section(network.graph, whole.id) == whole


def test_the_only_road_closed_is_lost_access_without_a_cost(store, monkeypatch):
    network = _network(monkeypatch)
    study = _roads_study(network, _closed(network, _section(network, "B", "D")), records=(("d", "D", 5.0), ("a", "A", 3.0)), cost_basis="road_model")
    case = assess_resilience(study, store).cases[1]
    row = _rows(case)["d"]
    assert row["route_outcome"] == "lost_access" and row["allocation_outcome"] == "unserved" and row["cost_inr_per_tonne"] is None
    assert case.totals["comparable"]["weight"] == 3 and case.totals["comparable"]["cost_change_inr_per_month"] == 0
    assert json.dumps(case.model_dump(), allow_nan=False)


def test_a_slower_road_is_used_until_the_bypass_is_faster(store, monkeypatch):
    network = _network(monkeypatch)
    section = _section(network, "A", "M")
    hours = {}
    for factor in (0.8, 0.25):
        event = {**_closed(network, section), "type": "road_slowed", "speed_factor": factor}
        hours[factor] = assess_resilience(_roads_study(network, event), store).cases[1].rows[0]["hours"]
    assert hours[0.8] == pytest.approx(2.5, rel=0.02) and hours[0.25] == pytest.approx(4.0, rel=0.02)
    for factor in (0, 1, 1.5):
        with pytest.raises(ToolInputError, match="speed_factor"):
            assess_resilience(_roads_study(network, {**_closed(network, section), "type": "road_slowed", "speed_factor": factor}), store)


def test_stale_unknown_and_assumed_sections_are_refused(store, monkeypatch):
    network = _network(monkeypatch, bridges=(("X2", "C"),))
    section = _section(network, "A", "M")
    bridge = "-".join(str(i) for i in sorted((NAMES.index("X2"), NAMES.index("C"))))
    for event, text in ((_closed(network, section) | {"graph_fingerprint": "0" * 64}, "network changed"),
                        (_closed(network, "0-77"), "does not name a mapped road"), (_closed(network, "0-2"), "does not name a mapped road"),
                        (_closed(network, "junk"), "has the form"), (_closed(network, bridge), "does not name a mapped road"),
                        (_closed(network), "section_ids")):
        with pytest.raises(ToolInputError, match=text):
            assess_resilience(_roads_study(network, event), store)


def test_a_closure_is_not_jumped_by_entering_the_network_elsewhere(store, monkeypatch):
    """P sits on the closed road near D. Another highway passes 8 km away, but the model knows no road to it."""
    xy = {**XY, "P": (140, -35), "N1": (148, -35), "N2": (160, -35)}
    network = _network(monkeypatch, xy, [("A", "M"), ("M", "B"), ("A", "C"), ("C", "B"), ("B", "P"), ("P", "D"), ("W", "A"), ("B", "E"),
                                         ("X1", "X2"), ("N1", "N2"), ("N2", "E")])
    section = _section(network, "B", "P", list(xy))
    row = assess_resilience(_roads_study(network, _closed(network, section), records=(("p", "P", 1.0),), xy=xy), store).cases[1].rows[0]
    assert row["route_outcome"] == "lost_access" and row["allocation_outcome"] == "unserved"
    assert row["needs_review"] and "another highway entry point" in row["review_note"]


def _two_carriageways_closed(store, monkeypatch, closed, beside):
    """Two roads 30 m apart, joined by assumed links, and a bypass. One of them is closed from end to end."""
    xy = {"A": (0, 0), "M1": (30, 0), "M2": (60, 0), "B": (100, 0), "N1": (30, .03), "N2": (60, .03), "A2": (.05, .03), "B2": (99.95, .03),
          "W": (-20, 0), "E": (120, 0), "C": (50, 90)}
    roads = [("A", "M1"), ("M1", "M2"), ("M2", "B"), ("A2", "N1"), ("N1", "N2"), ("N2", "B2"), ("W", "A"), ("B", "E"), ("A", "C"), ("C", "B")]
    network = _network(monkeypatch, xy, roads, [("A", "A2"), ("B", "B2"), ("M1", "N1"), ("M2", "N2")])
    if closed is not None:
        monkeypatch.setattr(graph_edit, "_road_at", lambda store, longitude, latitude:
                            beside if travel.projected((latitude, longitude))[1] > BASE[1] + 15 else closed)
    return assess_resilience(_roads_study(network, _closed(network, _section(network, "M1", "M2", list(xy))), xy=xy), store)


@pytest.mark.parametrize("closed, beside", [
    (None, None), (("NH49", "", False), ("NH49;220", "", False)), (("NH334B;709B", "", False), ("NH709B", "Delhi Road", False)),
    (("NH128B", "", False), ("", "", True)), (("", "", True), ("NH21", "", False)), (("", "Flyover", True), ("", "Flyover", True))])
def test_the_other_carriageway_and_the_assumed_links_close_too(store, monkeypatch, closed, beside):
    """Closing one carriageway must not leave the other open, whatever number the data gives to it."""
    result = _two_carriageways_closed(store, monkeypatch, closed, beside)
    row, event = result.cases[1].rows[0], result.cases[1].totals["event"]
    assert event["km_other_carriageway"] == pytest.approx(100, rel=0.02) and event["assumed_links_included"] >= 2
    assert row["hours"] == pytest.approx(2 * math.hypot(50, 90) / 70, rel=0.02) and event["left_open_beside"] == []


@pytest.mark.parametrize("beside, name", [(("NH53", "", False), "NH53"), (("", "Dimapur Bypass", True), "Dimapur Bypass (connecting road)")])
def test_another_road_beside_a_closed_one_stays_open_and_is_named(store, monkeypatch, beside, name):
    result = _two_carriageways_closed(store, monkeypatch, ("NH29", "", False), beside)
    row, event = result.cases[1].rows[0], result.cases[1].totals["event"]
    assert event["km_other_carriageway"] == 0 and row["exposed"] and row["hours"] == pytest.approx(row["baseline_hours"], rel=0.01)
    assert [x["road"] for x in event["left_open_beside"]] == [name] and event["left_open_beside"][0]["km"] == pytest.approx(100, rel=0.02)
    found = next(w for w in result.warnings if w.code == "road_beside_stays_open")
    assert name in found.message and found.case_id == "x"


def _expressway(alignment, interchanges, **more):
    def pairs(points):
        return [[p["longitude"], p["latitude"]] for p in (_at(*xy) for xy in points)]
    return {"type": "expressway_opened", "alignment": pairs(alignment), "interchanges": pairs(interchanges), "speed_kmh": 100, **more}


def test_a_road_crossed_without_an_interchange_gains_nothing(store, monkeypatch):
    network = _network(monkeypatch)
    study = _roads_study(network, _expressway([(0, 0), (35, 0), (140, 0)], [(0, 0), (140, 0)]), records=(("a", "A", 1.0), ("x", "X1", 1.0)))
    case = assess_resilience(study, store).cases[1]
    rows = _rows(case)
    assert rows["a"]["hours"] == pytest.approx(1.4, rel=0.03) and rows["a"]["route_outcome"] == "improved"
    assert rows["x"]["route_outcome"] == "still_disconnected" and rows["x"]["allocation_outcome"] == "unserved"
    assert case.totals["event"]["hypothetical"] and case.totals["exposed_weight"] is None


def test_an_interchange_is_in_india_but_a_bridge_may_cross_a_gulf(store):
    def study(alignment, interchanges):
        return {"all_districts": True, "facilities": [{"facility_id": "PRT-013"}], "scenarios": [
            {"case_id": "x", "event": {"type": "expressway_opened", "alignment": alignment, "interchanges": interchanges, "speed_kmh": 100.0}}]}
    across = [(72.0829, 21.7333), (72.42, 21.4), (72.9117, 21.6186)]             # from NH 751 over the Gulf of Khambhat to NH 64
    assert misplaced(store, *reversed(across[1])) and len(assess_resilience(study(across, [across[0], across[-1]]), store).cases) == 2
    for points, which in (([(74.34, 31.55), (74.87, 31.63)], 1), ([(74.87, 31.63), (74.34, 31.55)], 2)):       # Lahore and Amritsar
        with pytest.raises(ToolInputError, match=f"interchanges: point {which} is not in India"):
            assess_resilience(study(points, points), store)


def test_an_interchange_joins_a_long_stretch_between_two_nodes(store, monkeypatch):
    """The crossing road X1-X2 is one straight piece of 400 km, with its nearest nodes 200 km away."""
    network = _network(monkeypatch)
    line = [(0, 0), (35, 20), (140, 0)]
    case = assess_resilience(_roads_study(network, _expressway(line, line), records=(("x", "X1", 1.0), ("a", "A", 1.0))), store).cases[1]
    rows = _rows(case)
    assert rows["x"]["route_outcome"] == "newly_reachable"
    onward = math.hypot(105, 20)
    assert rows["x"]["hours"] == pytest.approx(220 / 70 + onward / 100, rel=0.02) and rows["x"]["km"] == pytest.approx(220 + onward, rel=0.02)
    assert rows["a"]["hours"] == pytest.approx(math.hypot(35, 20) / 100 + onward / 100, rel=0.03)
    assert max(i["km_to_highway"] for i in case.totals["event"]["interchanges"]) < 0.1

    # Two interchanges of a slow road on one stretch: the old road between them stays as long as it was.
    pair = graph_edit.with_expressway(network, [(p["latitude"], p["longitude"]) for p in (_at(35, -50), _at(60, 0), _at(35, 50))],
                                      [(p["latitude"], p["longitude"]) for p in (_at(35, -50), _at(35, 50))], 10.0)
    ends = [(p["latitude"], p["longitude"]) for p in (_at(35, -200), _at(35, 200))]
    whole, cut = (travel.routes(n, ends[:1], ends[1:])[0, 0] for n in (network, pair.network))
    assert cut.km == pytest.approx(whole.km) and whole.km == pytest.approx(400, rel=0.02)
    n = pair.base_nodes
    assert pair.network.graph.nh_graph[n + 2, n + 3] == pytest.approx(100 / 70, rel=0.02)

    far = _roads_study(network, _expressway([(0, 0), (60, 40), (140, 0)], [(0, 0), (60, 40), (140, 0)]))
    with pytest.raises(ToolInputError, match=r"interchange 2 is 2[45]\.\d km from the nearest mapped highway"):
        assess_resilience(far, store)                # 25 km from X1-X2, and 41 km from the nearest node


def test_a_new_road_helps_only_the_trips_that_drive_on_it(store, monkeypatch):
    """Two places lie beside a stretch of 400 km without a node near them, so today they go a long way round to X2. A new road has both of its
    interchanges on that stretch, one beside each place. There a trip could simply go on by the old road, or from the north turn at the other
    interchange and come back: no gain from the new road. It saves what it saves between its interchanges, to the trip that needs both."""
    network = _network(monkeypatch)
    event = _expressway([(35, -45), (60, 0), (35, 45)], [(35, -45), (35, 45)], toll_inr_per_km=100.0)
    study = _roads_study(network, event, records=(("north", "N", 1.0), ("south", "S", 1.0)), facility="X2", xy={**XY, "N": (40, 45), "S": (40, -45)},
                         cost_basis="road_model")
    case = assess_resilience(study, store).cases[1]
    north, south = (_rows(case)[i] for i in ("north", "south"))
    assert north["route_outcome"] == "unchanged" and north["hours"] == north["baseline_hours"] and case.totals["event"]["routes_changed"] == 1
    new_road, old_road = 2 * math.hypot(25, 45), 90
    assert south["route_outcome"] == "improved" and south["km"] == pytest.approx(south["baseline_km"] + new_road - old_road, rel=0.01)
    assert south["hours"] == pytest.approx(south["baseline_hours"] + new_road / 100 - old_road / 70, rel=0.01)
    assert south["cost_inr_per_tonne"] - south["baseline_cost_inr_per_tonne"] == pytest.approx(new_road * 100 / 20, rel=0.1)


def test_a_road_is_found_beside_the_middle_of_a_long_stretch(monkeypatch):
    network = _network(monkeypatch)
    here = _at(37, 80)
    found = graph_edit.road_sections({"near": here, "radius_km": 5.0}, SimpleNamespace())
    assert [s["section_id"] for s in found["sections"]] == [_section(network, "X1", "X2")] and found["sections"][0]["km_away"] == pytest.approx(2, rel=0.03)
    assert graph_edit.road_sections({"near": here, "radius_km": 1.0}, SimpleNamespace())["sections"] == []
    crossing = graph_edit.road_sections({"near": _at(35, 0), "radius_km": 1.0, "limit": 1}, SimpleNamespace())
    assert len(crossing["sections"]) == 1 and crossing["sections_found"] == 2


def test_a_road_that_shortens_an_observed_trip_never_takes_its_service_away(store, monkeypatch):
    """The trip took longer than the limit of the study before. That it is still over the limit is no reason to lose it."""
    network = _network(monkeypatch)
    study = _roads_study(network, _expressway([(0, 0), (140, 0)], [(0, 0), (140, 0)]), max_hours=1.0, allocation_basis="observed")
    study["records"][0]["assigned_facility_id"] = "F"
    row = assess_resilience(study, store).cases[1].rows[0]
    assert row["baseline_hours"] == pytest.approx(2.0, rel=0.02) and row["hours"] == pytest.approx(1.4, rel=0.03)
    assert row["allocation_outcome"] == "retained" and row["route_outcome"] == "improved"
    closed = {**study, "scenarios": [{"case_id": "x", "event": _closed(network, _section(network, "A", "M"))}]}
    row = assess_resilience(closed, store).cases[1].rows[0]
    assert row["allocation_outcome"] == "unserved" and "over the limit of 1 h" in row["reason"]      # longer than before, and over the limit


def test_an_option_for_one_facility_does_not_close_the_others(store, monkeypatch):
    network = _network(monkeypatch)
    study = _roads_study(network, _closed(network, _section(network, "X1", "X2")))
    study["facilities"].append({"facility_id": "G", "location": _at(*XY["C"])})
    study["records"][0]["options"] = [{"facility_id": "F", "hours": 9.0}]
    row = assess_resilience(study, store).cases[0].rows[0]
    assert row["facility_id"] == "G" and row["hours"] == pytest.approx(2.0, rel=0.02)           # calculated, and shorter than the supplied 9 h
    study["records"][0]["permitted_facility_ids"] = ["F"]
    row = assess_resilience(study | {"scenarios": [_closing("F")]}, store).cases[0].rows[0]
    assert row["facility_id"] == "F" and row["hours"] == 9.0


def test_an_interchange_connects_and_the_old_road_stays_the_better_one_when_the_toll_is_high(store, monkeypatch):
    xy = {**XY, "X1": (-15, -200), "X2": (-15, 200), "X0": (-15, 0)}         # over 150 km from B, so no straight line reaches it
    roads = [r for r in ROADS if r != ("X1", "X2")] + [("X1", "X0"), ("X0", "X2")]
    network = _network(monkeypatch, xy, roads)
    line = [(-15, 0), (0, 0), (140, 0)]
    rows = _rows(assess_resilience(_roads_study(network, _expressway(line, line), records=(("x", "X1", 2.0),), xy=xy), store).cases[1])
    assert rows["x"]["route_outcome"] == "newly_reachable" and rows["x"]["allocation_outcome"] == "newly_served"

    def priced(toll, **more):
        study = _roads_study(network, _expressway(line, line, **({} if toll is None else {"toll_inr_per_km": toll})), xy=xy,
                             cost_basis="road_model", **more)
        result = assess_resilience(study, store)
        return result.cases[1].rows[0], {w.code for w in result.warnings}
    dear, _ = priced(500.0, objective="generalised_cost")
    assert dear["hours_change"] == 0 and dear["cost_change_inr_per_tonne"] == 0
    cheap, _ = priced(0.0, objective="generalised_cost")
    assert cheap["hours_change"] < 0 and cheap["cost_change_inr_per_tonne"] < 0
    unknown, codes = priced(None)
    assert unknown["hours_change"] < 0 and unknown["cost_inr_per_tonne"] is None and {"toll_unknown", "unpriced_weight"} <= codes


def test_a_vehicle_that_may_not_use_the_road_gains_nothing(store, monkeypatch):
    network = _network(monkeypatch)
    result = assess_resilience(_roads_study(network, _expressway([(0, 0), (140, 0)], [(0, 0), (140, 0)], allowed_vehicles=["MAV_20T"])), store)
    assert result.cases[1].rows[0]["hours_change"] == 0 and "vehicle_not_allowed" in {w.code for w in result.warnings}


# --- R05: a new terminal -----------------------------------------------------------------------------------------------


def _terminal(network, **event):
    """The old terminal is 70 km from D by road; the new one at P is 30 km away."""
    return _roads_study(network, {"type": "terminal_opened", "terminal_id": "NEW", "location": _at(140, -40), "cargo": ["Cement"],
                                  "existing": [{"facility_id": "OLD", "location": _at(*XY["B"])}], **event},
                        records=(("d", "D", 10.0), ("a", "A", 1.0)), facilities=[], cargo="cement")


@pytest.fixture
def terminal_network(monkeypatch):
    xy = {**XY, "P": (140, -40)}
    return _network(monkeypatch, xy, [r for r in ROADS if r != ("B", "D")] + [("B", "P"), ("P", "D")])


def test_a_nearer_terminal_saves_40_km_and_168_rupees_a_tonne(store, terminal_network):
    onward = {"destination": "Mundra", "truck_rate_inr_per_tonne_km": 4.20, "note": "rate card of 2026-12-01"}
    case = assess_resilience(_terminal(terminal_network, onward_service=onward, handling_inr_per_tonne=30.0), store).cases[1]
    rows = _rows(case)
    assert rows["d"]["km_change"] == pytest.approx(-40, rel=0.02) and rows["d"]["facility_id"] == "NEW" and rows["d"]["baseline_facility_id"] == "OLD"
    assert rows["d"]["truck_leg_change_inr_per_tonne"] == pytest.approx(-168, rel=0.02)
    assert rows["d"]["new_terminal_handling_inr_per_tonne"] == 30       # stated beside the saving, not netted into it
    assert rows["a"]["km_change"] == 0 and rows["a"]["allocation_outcome"] == "retained"
    assert case.totals["records_nearer"] == 1 and case.totals["truck_leg_change_inr_per_month"] == pytest.approx(-1680, rel=0.02)
    # The mean is over the records it is nearer for: "for them the trip falls from 70 to 30 km".
    assert [case.totals["mean_km_before"], case.totals["mean_km_after"]] == pytest.approx([rows["d"]["baseline_km"], rows["d"]["km"]])


def test_a_study_of_a_terminal_alone_can_be_read_saved_and_shared(store, terminal_network):
    request = _terminal(terminal_network)
    result = assess_resilience(request, store)
    run = exports.run_of(request, result)
    page = brief.page(run, store)
    assert "Each is compared with the terminal that is nearest to it today." in page and "falls from 71 to 31 km" in page
    assert "nearest to it today" in brief.plain(result)
    assert set(exports.files(run, "private", store)) >= {"run.json", "brief.html", "tables/rows.csv"}
    shared = exports.files(run, "shared")["summary.csv"].decode("utf-8-sig")
    assert "weight served" not in shared and "faster than today" in shared


def test_without_onward_evidence_only_the_distance_is_reported(store, terminal_network):
    case = assess_resilience(_terminal(terminal_network), store).cases[1]
    assert _rows(case)["d"]["km_change"] == pytest.approx(-40, rel=0.02)
    assert _rows(case)["d"]["truck_leg_change_inr_per_tonne"] is None and case.totals["truck_leg_change_inr_per_month"] is None


@pytest.mark.parametrize("event, reason", [({"cargo": ["coal"]}, "cargo"), ({"direction": "unloading"}, "only unloads"), ({"access": "restricted"}, "restricted")])
def test_a_terminal_that_cannot_take_the_cargo_changes_nothing(store, terminal_network, event, reason):
    result = assess_resilience(_terminal(terminal_network, **event), store)
    assert all(r["km_change"] == 0 and r["facility_id"] == "OLD" for r in result.cases[1].rows)
    assert reason in result.cases[1].totals["event"]["not_usable_because"] and "terminal_not_usable" in {w.code for w in result.warnings}


# --- Saved studies and the real network ----------------------------------------------------------------------------------


def _saved(request, result):
    return json.loads(SavedRun(software_version="test", saved_at="2026-12-30T00:00:00Z", request=request, result=result).model_dump_json())


@pytest.fixture(scope="module")
def indore(store):
    request = {"origin": {"type": "district", "state": MP, "district": "Indore"}, "tonnes_per_month": 1000.0, "port_codes": ["PRT-003", "PRT-013", "PRT-015"],
               "scenarios": [{"case_id": "without_first", "exclude_port_codes": ["PRT-015"]}]}
    return request, compare_freight(request, store)


def test_closing_the_first_port_of_a_saved_comparison_gives_its_own_answer_without_that_port(store, indore):
    request, result = indore
    first = result.cases[0].totals["shortlist"][0]
    assert first["port_code"] == "PRT-015"
    study = assess_resilience({"baseline_run": _saved(request, result), "scenarios": [_closing("PRT-015"), ]}, store)
    row, expected = study.cases[1].rows[0], result.cases[1].totals["shortlist"][0]
    assert (row["facility_id"], row["mode"]) == (expected["port_code"], expected["mode"])
    assert row["cost_inr_per_tonne"] == expected["cost_inr_per_tonne"] and row["baseline_cost_inr_per_tonne"] == first["cost_inr_per_tonne"]
    gap = result.cases[0].totals["next_best"]["cost_gap_inr_per_tonne"]
    assert study.cases[1].totals["comparable"]["cost_change_inr_per_month"] == pytest.approx(1000 * gap)
    assert study.inputs["baseline"]["run_id"] == result.run_id


def test_a_saved_corridor_choice_still_names_its_unconfirmed_station(store):
    request = {"origin": {"type": "district", "district": "Daman"}, "tonnes_per_month": 100,
               "port_codes": ["PRT-003", "PRT-013"], "modes": ["dfc"]}
    result = compare_freight(request, store)
    study = assess_resilience({"baseline_run": _saved(request, result), "scenarios": [_closing("PRT-003")]}, store)
    assert any(w.code == "unconfirmed_dfc_station" and "New Vapi" in w.message for w in study.warnings)


def test_a_saved_study_keeps_its_own_settings_and_cargo(store, indore):
    request, result = indore
    given = {"baseline_run": _saved(request, result), "scenarios": [_closing("PRT-015")]}
    for name, value in {"max_hours": 5.0, "objective": "transit_time", "vehicle_type": "2_AXLE_TRUCK", "allocation_basis": "observed", "weight_unit": "customers",
                        "cargo": "cement"}.items():
        with pytest.raises(ToolInputError, match=f"^{name}: the saved study was made with another value"):
            assess_resilience({**given, name: value}, store)
    assert assess_resilience({**given, "objective": "generalised_cost", "cargo": " General", "max_hours": None}, store).status == "complete"

    boxes = {**request, "cargo": "Container"}
    terminal = {"type": "terminal_opened", "terminal_id": "NEW", "location": {"type": "coordinate", "latitude": 22.72, "longitude": 75.86}, "cargo": ["container"]}
    study = assess_resilience({"baseline_run": _saved(boxes, compare_freight(boxes, store)), "scenarios": [{"case_id": "x", "event": terminal}]}, store)
    assert study.inputs["cargo"] == "container" and study.cases[1].totals["event"]["not_usable_because"] is None
    assert study.cases[1].totals["records_nearer"] == 1


def test_a_terminal_where_one_stands_already_is_nearer_for_nobody(store):
    """The published hours are rounded to two decimals. A gain below that is not a gain."""
    old = store.freight_terminals_df.set_index("name").loc["Kalmeshwar"]
    event = {"type": "terminal_opened", "terminal_id": "T", "location": {"type": "coordinate", "latitude": float(old["latitude"]), "longitude": float(old["longitude"])},
             "cargo": ["general"]}
    case = assess_resilience({"all_districts": True, "scenarios": [{"case_id": "x", "event": event}]}, store).cases[1]
    assert len(case.rows) == 780 and case.totals["records_nearer"] == 0
    assert (case.totals["mean_km_before"], case.totals["mean_km_after"]) == (None, None)


def test_a_dollar_sign_in_a_name_is_not_a_formula(store, monkeypatch):
    network = _network(monkeypatch)
    request = _roads_study(network, _closed(network, _section(network, "A", "M")))
    request["scenarios"][0]["case_id"] = "Dock $1_{ and $2"
    page = brief.page(exports.run_of(request, assess_resilience(request, store)), store)
    assert "data:image/png" in page and "Dock $1_{ and $2" in page


def test_a_saved_study_from_other_data_is_refused(store, indore):
    request, result = indore
    saved = _saved(request, result)
    old = json.loads(json.dumps(saved))
    old["result"]["provenance"]["stage4_run_id"] = "earlier"
    with pytest.raises(ToolInputError, match="other published tables"):
        assess_resilience({"baseline_run": old, "scenarios": [_closing("PRT-015")]}, store)


@pytest.fixture(scope="module")
def warehouses(store):
    def at(name):
        return {"type": "district", "state": MP, "district": name}
    request = {"sites": [{"site_id": f"S-{n}", "location": at(n)} for n in ("Indore", "Bhopal")],
               "demand": [{"demand_id": n, "location": at(n), "weight": w} for n, w in (("Dewas", 30.0), ("Ujjain", 20.0), ("Sehore", 25.0), ("Raisen", 10.0))],
               "weight_unit": "tonnes_per_month", "new_site_count": 2, "max_hours": 4.0}
    return request, plan_warehouses(request, store)


@pytest.mark.parametrize("harm", [lambda case: case["rows"][0].pop("latitude"), lambda case: case["rows"][0].update(weight="many"),
                                  lambda case: case["totals"].update(open_site_ids=["S-Gone"])])
def test_a_damaged_plan_is_no_baseline(store, warehouses, harm):
    request, result = warehouses
    saved = _saved(request, result)
    harm(saved["result"]["cases"][-1])
    with pytest.raises(ToolInputError, match="damaged or was changed"):
        assess_resilience({"baseline_run": saved, "baseline_run_case_id": result.cases[-1].case_id, "scenarios": [_closing("S-Indore", "site")]}, store)


def test_a_closed_warehouse_and_a_closed_road_on_a_saved_plan(store, warehouses):
    request, result = warehouses
    plan = result.cases[-1]
    found = graph_edit.road_sections({"origin": {"type": "district", "state": MP, "district": "Indore"},
                                      "destination": {"type": "district", "state": MP, "district": "Dewas"}}, store)
    longest = max(found["sections"], key=lambda s: s["km"])
    road = {"type": "road_closed", "graph_fingerprint": found["graph_fingerprint"], "section_ids": [longest["section_id"]]}
    study = assess_resilience({"baseline_run": _saved(request, result), "baseline_run_case_id": plan.case_id, "cost_basis": "road_model",
                               "scenarios": [_closing("S-Indore", "site"), {"case_id": "road", "event": road}]}, store)
    base, site, closed = study.cases
    assert {r["record_id"]: r["facility_id"] for r in base.rows} == {r["demand_id"]: r["assigned_site_id"] for r in plan.rows}
    assert [r["hours"] for r in base.rows] == [r["hours"] for r in plan.rows]
    lost = next(s for s in plan.totals["sites"] if s["site_id"] == "S-Indore")["lost_without_it"]
    assert site.totals["by_allocation_outcome"]["unserved"]["weight"] == pytest.approx(lost)
    # On the map and the page only those lose service who had it.
    assert sum(r["weight"] for r in site.rows if outcome(r) == "unserved") == pytest.approx(lost)
    dewas = _rows(closed)["Dewas"]
    assert dewas["exposed"] and (dewas["hours_change"] is None or dewas["hours_change"] > 0)
    assert all(r["hours_change"] is None or r["hours_change"] >= 0 for r in closed.rows)


def test_every_district_is_accounted_for_when_a_road_opens(store):
    stages = []
    line = [[75.92, 22.75], [77.3, 19.2], [78.48, 17.4]]
    event = {"type": "expressway_opened", "alignment": line, "interchanges": [line[0], line[-1]], "speed_kmh": 100}
    study = assess_resilience({"all_districts": True, "facilities": [{"facility_id": "PRT-003"}], "cost_basis": "road_model",
                               "scenarios": [{"case_id": "road", "event": event | {"toll_inr_per_km": 12.0}}, _closing("PRT-003")]}, store,
                              Progress(lambda *step: stages.append(step)))
    road, closed = study.cases[1:]
    assert len(road.rows) == 780 and road.totals["total_weight"] == 780 and sum(r["district_code"] is None for r in road.rows) == 4
    assert road.totals["by_route_outcome"]["still_disconnected"]["records"] == 4
    assert not any((r["hours_change"] or 0) > 0 for r in road.rows)
    for case in (road, closed):
        assert sum(v["weight"] for v in case.totals["by_allocation_outcome"].values()) == 780
        assert sum(v["records"] for v in case.totals["by_route_outcome"].values()) == 780
    assert closed.totals["by_allocation_outcome"]["unserved"]["records"] == 780 and closed.totals["comparable"]["cost_change_inr_per_month"] is None
    # Nicobars, both other districts of the Andamans and Lakshadweep have no road to a port today, so they do not lose one.
    for case, kinds in ((road, {"unchanged", "faster"}), (closed, {"unserved"})):
        found = Counter(outcome(r) for r in case.rows)
        assert found.pop("still_disconnected") == 4 and set(found) <= kinds and sum(found.values()) == 776
    assert any(s[0].startswith("Rerouting") for s in stages)
    base = _rows(study.cases[0])["410"]
    assert base["place"] == "Indore" and base["cost_inr_per_tonne"] == road_price(base["km"], base["hours"] * 0.8, {})


def test_a_study_can_be_cancelled_between_stages(store):
    progress = Progress(lambda stage, *_: progress.cancel())
    with pytest.raises(StudyCancelled):
        assess_resilience(_ports_a_and_b(), store, progress)


def test_roads_are_called_by_number_and_connectors_are_never_highways(tmp_path):
    roads = gpd.GeoDataFrame({"nh": ["48", "NE4", "27", None], "ref": ["NH48", "NE-4", "NH27", None], "name": [None, None, None, "Old Road"],
                              "gap_fill": [None, None, True, None]}, geometry=[LineString([(75 + i, 22), (75 + i, 23)]) for i in range(4)], crs=4326)
    (tmp_path / "roads").mkdir()
    roads.to_parquet(tmp_path / "roads" / "india_nh_network.parquet")
    here = SimpleNamespace(data_dir=tmp_path)
    assert [graph_edit._road_label(here, 75.0 + i, 22.5) for i in range(4)] == ["NH48", "NE4", "unnamed road (connecting road for NH27)", "Old Road"]
    nh48, ne4 = roads.to_crs(7755).geometry[:2]
    assert graph_edit._same_road(here, nh48, nh48) and not graph_edit._same_road(here, nh48, ne4)
    assert graph_edit._numbers("NH334B;709B") == {"334B", "709B"} and graph_edit._numbers("NE4;148N") & graph_edit._numbers("NH148N")
