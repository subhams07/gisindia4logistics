"""3.4 warehouse location: the acceptance fixture, an independent brute-force check, and studies on the real network."""
from itertools import combinations
import math
import random

import numpy as np
import pytest

from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import DistrictLocation, VehicleType
from server.services import routing_facade
from server.services.planning import travel, warehouses
from server.services.planning.brief import plain
from server.services.planning.contract import Progress, StudyCancelled
from server.services.planning.warehouses import Coverage, plan_warehouses, proven

X = math.inf
WEIGHTS = [40, 35, 15, 10, 5]
#          D1 D2 D3 D4 D5
HOURS = [[1, 1, 6, 6, X],    # A
         [2, 6, 4, 6, X],    # B
         [6, 2, 6, 1, X]]    # C
MP = "Madhya Pradesh"


def _table(limit=4.0, hours=HOURS, weights=WEIGHTS, ids="ABC"):
    return Coverage(list(ids), np.array(hours, dtype=float), weights, limit)


def _names(table, site_set):
    return "".join(table.ids[i] for i in site_set.new)


# --- The acceptance fixture ------------------------------------------------------------------------------------------


def test_one_site_covers_75_of_105():
    table = _table()
    best = table.search(1, [0, 1, 2], [], [])[0]
    assert _names(table, best) == "A" and best.covered == 75 and table.total() == 105


def test_two_sites_need_the_exact_answer_not_the_greedy_one():
    table = _table()
    ranked = table.search(2, [0, 1, 2], [], [])
    assert [(_names(table, s), s.covered) for s in ranked] == [("BC", 100), ("AB", 90), ("AC", 85)]
    assert 100 * ranked[0].covered / table.total() == pytest.approx(95.238, abs=0.001)
    assert ranked[0].weighted_hours / ranked[0].covered == pytest.approx(2.20)


def test_a_third_site_adds_nothing_and_takes_over_customers():
    table = _table()
    best = table.search(3, [0, 1, 2], [], [])[0]
    assert best.covered == 100
    nearest, _ = table.assign(best.new)
    assert [table.ids[i] if i >= 0 else None for i in nearest] == ["A", "A", "B", "C", None]


def test_a_mandatory_site_limits_the_pairs():
    table = _table()
    ranked = table.search(2, [1, 2], [0], [])
    assert [_names(table, s) for s in ranked] == ["AB", "AC"]


def test_an_existing_site_changes_the_best_addition():
    table = _table()
    ranked = table.search(1, [1, 2], [], [0])
    assert _names(table, ranked[0]) == "B" and ranked[0].covered == 90 and ranked[0].covered - table.score((), [0]).covered == 15


def test_the_limit_is_inclusive():
    assert _table(4.0).score([1], [0]).covered == 90
    assert _table(3.99).score([1], [0]).covered == 75


def test_equal_sites_go_to_the_first_id_in_any_input_order():
    hours = [[2, 5], [2, 5], [2, 5]]
    table = _table(hours=hours, weights=[1, 1])
    assert _names(table, table.search(1, [2, 0, 1], [], [])[0]) == "A"
    assert table.assign([2, 1])[0].tolist() == [1, 1]
    order = [3, 1, 4, 0, 2]
    shuffled = _table(hours=[[row[j] for j in order] for row in HOURS], weights=[WEIGHTS[j] for j in order])
    assert shuffled.search(2, [0, 1, 2], [], [])[0].covered == _table().search(2, [0, 1, 2], [], [])[0].covered


def test_less_travel_time_breaks_a_coverage_tie():
    table = _table(hours=[[3, 3], [1, 3], [3, 1]], weights=[1, 2])
    assert _names(table, table.search(1, [0, 1, 2], [], [])[0]) == "C"


@pytest.mark.parametrize("weights", [(0.1, 0.2, 0.3), (1.1, 2.2, 3.3), (100, 200, 300)])
def test_a_tie_is_not_decided_by_how_decimals_are_stored(weights):
    """A and B serve the same weight, B in less time. As floats, 0.1 + 0.2 is more than 0.3."""
    table = _table(hours=[[3.9, 3.9, X], [X, X, 1]], weights=weights, ids="AB")
    first, second = table.search(1, [0, 1], [], [])
    assert _names(table, first) == "B" and first.covered == second.covered and float(first.covered) == weights[2]
    table = _table(hours=[[1.1, 1.1, X], [X, X, 1.1]], weights=weights, ids="AB")       # the time is the same too
    assert [_names(table, s) for s in table.search(1, [1, 0], [], [])] == ["A", "B"]


def test_an_unknown_time_that_could_matter_withholds_the_claim():
    hours = [row[:] for row in HOURS]
    hours[0][3] = math.nan                      # A to D4: A+B could then reach 100 too
    table = _table(hours=hours)
    ranked = table.search(2, [0, 1, 2], [], [])
    assert _names(table, ranked[0]) == "BC" and not proven(ranked)
    hours = [row[:] for row in HOURS]
    hours[0][4] = math.nan                      # A to D5 (5 units) cannot lift A+B from 90 to 100
    assert proven(_table(hours=hours).search(2, [0, 1, 2], [], []))


def test_unknown_time_can_break_a_tie_even_when_every_customer_is_covered():
    def rank(hours):
        return _table(hours=[[2, 1], [hours, 1], [5, 8]], weights=[1, 1], limit=6).search(1, [0, 1], [], [2])
    uncertain = rank(math.nan)
    assert uncertain[0].new == (0,) and not proven(uncertain)
    assert rank(1)[0].new == (1,) and proven(rank(1))


def test_the_search_agrees_with_an_independent_oracle():
    rng = random.Random(20261230)
    for _ in range(60):
        n, m, k = rng.randint(3, 7), rng.randint(2, 9), rng.randint(1, 3)
        hours = [[rng.choice([X, *range(1, 9)]) for _ in range(m)] for _ in range(n)]
        weights = [rng.randint(1, 9) for _ in range(m)]
        ids = "ABCDEFG"[:n]
        existing = [0] if rng.random() < 0.5 else []
        candidates = [i for i in range(n) if i not in existing]

        def value(chosen):
            served = [min(hours[i][j] for i in [*existing, *chosen]) for j in range(m)]
            inside = [j for j in range(m) if served[j] <= 4]
            return -sum(weights[j] for j in inside), sum(weights[j] * served[j] for j in inside), [ids[i] for i in chosen]

        expected = min(value(c) for c in combinations(candidates, min(k, len(candidates))))
        found = _table(hours=hours, weights=weights, ids=ids).search(min(k, len(candidates)), candidates, [], existing)[0]
        assert (-found.covered, found.weighted_hours, [ids[i] for i in found.new]) == expected


def test_the_largest_search_is_quick():
    rng = np.random.default_rng(1)
    table = Coverage([f"S{i:02d}" for i in range(20)], rng.uniform(0, 10, (20, 200)), rng.uniform(1, 9, 200), 4.0)
    assert len(table.search(3, list(range(20)), [], [])) == 1140


# --- On the real network -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def store():
    instance = DataStore.get_instance()
    instance.ensure_highway_graph()
    return instance


def _district(name, state=MP):
    return {"type": "district", "state": state, "district": name}


STUDY = {
    "sites": [{"site_id": "west", "location": _district("Indore")}, {"site_id": "central", "location": _district("Bhopal")},
              {"site_id": "east", "location": _district("Jabalpur")}],
    "demand": [{"demand_id": "0007", "location": _district("Dewas"), "weight": 40},
               {"demand_id": "7", "location": _district("Sagar"), "weight": 25},
               {"demand_id": "D3", "location": _district("Rewa"), "weight": 25},
               {"demand_id": "sea", "location": _district("Lakshadweep", "Lakshadweep"), "weight": 5}],
    "weight_unit": "tonnes_per_month", "new_site_count": 2, "max_hours": 5,
}


@pytest.fixture(scope="module")
def study(store):
    return plan_warehouses(STUDY, store)


def test_a_study_reports_every_customer_and_reconciles(study):
    assert study.status == "complete" and [c.case_id for c in study.cases] == ["baseline", "open_1", "open_2"]
    for case in study.cases:
        assert [r["demand_id"] for r in case.rows] == ["0007", "7", "D3", "sea"]
        assert math.fsum(case.totals["weight_by_status"].values()) == case.totals["total_weight"] == 95
        assert math.fsum(r["weight"] for r in case.rows if r["status"] == "covered") == case.totals["covered_weight"]
        assert math.fsum(s["assigned_weight"] for s in case.totals["sites"]) == case.totals["covered_weight"]
    last = study.cases[-1]
    assert last.totals["proven_best"] and last.totals["sets_checked"] == 3
    sea = next(r for r in last.rows if r["demand_id"] == "sea")
    assert sea["status"] == "disconnected" and sea["hours"] is None and sea["assigned_site_id"] is None
    assert {w.code: w.message for w in study.warnings}["disconnected_demand"] == "1 customer has no road connection to an open site."
    assert study.cases[0].totals["mean_hours_covered"] is None


def test_the_travel_table_equals_single_routes(store, study):
    """Every site-customer pair of the study, for another vehicle class, against the public route operation."""
    service = routing_facade._service_for_store(store)
    network = travel.capture(store)
    ends = [service.resolver.resolve(DistrictLocation(state=MP, district=d), store) for d in ("Indore", "Jabalpur", "Dewas", "Rewa")]
    points = [(p.latitude, p.longitude) for p in ends]
    table = travel.routes(network, points[:2], points[2:])
    for (i, j), route in table.items():
        single = service.calculate_highway_route(ends[i], ends[2 + j], VehicleType.LCV, include_route_geometry=False, store=store)
        assert round(route.hours(VehicleType.LCV), 2) == single.drive_time_hours
        assert round(route.km, 2) == single.distance_km
        assert route.quality == single.route_quality.quality


@pytest.mark.parametrize("cancel", [False, True])
def test_private_route_points_stay_in_one_capture(store, cancel):
    network = travel.capture(store)
    point = (23.123456, 77.123456)
    progress = Progress()
    if cancel:
        progress.cancel()
        with pytest.raises(StudyCancelled):
            travel.routes(network, [point], [point], progress=progress)
    else:
        travel.routes(network, [point], [point])
        assert point in network._entries
    assert point not in travel.capture(store)._entries
    assert all(point not in key for key in travel._ROUTES)


def test_user_coordinates_do_not_warm_shared_routes_even_when_a_study_fails(store, monkeypatch):
    point = (23.123456, 77.123456)
    demand = {"demand_id": "client", "location": {"type": "coordinate", "latitude": point[0], "longitude": point[1]}, "weight": 2}
    request = {**STUDY, "demand": [demand]}
    plan_warehouses(request, store)
    assert all(point not in key for key in travel._ROUTES)

    def interrupted(*args):
        raise StudyCancelled("cancelled")

    monkeypatch.setattr(travel, "_solve", interrupted)
    with pytest.raises(StudyCancelled):
        plan_warehouses(request, store)
    assert point not in travel.capture(store)._entries
    assert all(point not in key for key in travel._ROUTES)


def test_a_new_limit_reuses_the_travel_times(store, study, monkeypatch):
    def no_search(*args, **kwargs):
        raise AssertionError("routes were calculated again")
    monkeypatch.setattr(travel, "_solve", no_search)
    locked = plan_warehouses({**STUDY, "max_hours": 3.5, "locked_site_ids": ["east", "west"]}, store)
    assert [c.case_id for c in locked.cases] == ["baseline", "locked"]
    assert "proven_best" not in locked.cases[1].totals
    assert "best for its own number of sites" in plain(study) and "best for" not in plain(locked)
    assert locked.cases[1].totals["covered_weight"] < study.cases[-1].totals["covered_weight"]


def test_a_failed_route_makes_the_study_partial(store, study, monkeypatch):
    real = travel.routes

    def one_lost(*args, **kwargs):
        out = real(*args, **kwargs)
        return {**out, (0, 0): travel.Route("unknown", "lost")}
    monkeypatch.setattr(warehouses.travel, "routes", one_lost)
    partial = plan_warehouses(STUDY, store)
    assert partial.status == "partial" and partial.provenance["unknown_routes"] == 1
    assert "unknown_routes" in {w.code for w in partial.warnings}
    unsure = partial.model_copy(deep=True)
    unsure.cases[-1].totals["proven_best"] = False
    assert "best for its own number of sites" not in plain(unsure)


def test_cancelling_leaves_nothing(store):
    progress = Progress()
    progress.cancel()
    with pytest.raises(StudyCancelled):
        plan_warehouses(STUDY, store, progress)


@pytest.mark.parametrize("change, part", [
    ({"new_site_count": 3, "sites": STUDY["sites"][:2]}, "only 2 sites"),
    ({"new_site_count": 4}, "new_site_count"), ({"max_hours": 0}, "max_hours"), ({"max_hours": 49}, "max_hours"),
    ({"weight_unit": "residents_proxy"}, "weight_vintage"), ({"weight_unit": "boxes"}, "weight_unit"),
    ({"demand": [{**STUDY["demand"][0], "weight": 0}]}, "weight"), ({"demand": STUDY["demand"][:1] * 2}, "unique"),
    ({"sites": [*STUDY["sites"], {"site_id": "twin", "location": _district("Indore")}]}, "same place"),
    ({"sites": [{**s, "role": "mandatory"} for s in STUDY["sites"]]}, "mandatory"),
    ({"demand": [{"demand_id": "x", "location": _district("Zzsecretplace"), "weight": 1}]}, "demand row 1"),
    ({"demand": [{"demand_id": "x", "location": {"type": "coordinate", "latitude": 75.86, "longitude": 22.72}, "weight": 1}]}, "demand row 1: latitude and longitude look swapped"),
    ({"sites": [*STUDY["sites"], {"site_id": "abroad", "location": {"type": "coordinate", "latitude": 31.55, "longitude": 74.34}}]}, "sites row 4: the point is not in India"),
    ({"locked_site_ids": ["nope"]}, "locked_site_ids"),
    ({"demand": [{"demand_id": str(i), "location": _district("Dewas"), "weight": 1} for i in range(201)]}, "200"),
])
def test_bad_studies_are_refused_with_the_field_named(store, change, part):
    with pytest.raises(ToolInputError) as error:
        plan_warehouses({**STUDY, **change}, store)
    assert part in str(error.value) and "Zzsecretplace" not in str(error.value)
