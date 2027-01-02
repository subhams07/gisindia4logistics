"""4.0 network planning: the worked example, exhaustive checks that do not use the solver, and what a private study must not leak."""
from itertools import product
import json
import math
import random
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.services.planning import brief, exports, network, network_import, solver
from server.services.planning.contract import Progress, StudyCancelled
from server.services.planning.network import plan_network
from server.services.planning.network_import import example, read_network, templates


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


def _request(store, *scenarios, files=None, study=None, **settings):
    files = {**example(), **(files or {})}
    if study:
        files["study.json"] = json.dumps({**json.loads(files["study.json"]), **study})
    read = read_network(files, store, scenarios=[{"case_id": f"s{i}", **s} for i, s in enumerate(scenarios, start=1)], settings=settings)
    assert read.issues == []
    return read.request


def _located(nodes, state, latitude, longitude):
    """The nodes with the customer at a point."""
    return "node_id,kind,state,district,latitude,longitude\n" + "".join(
        f"C,customer,{state},,{latitude},{longitude}\n" if row.startswith("C,") else f"{row},,\n" for row in nodes.splitlines()[1:])


def _set(table, key, field, value):
    return {"type": "set", "table": table, **({} if key is None else {"id": key}), "field": field, "value": value}


def _amounts(case):
    return {(r["shipment_id"], r["path_id"]): r["tonnes"] for r in case.rows}


# --- N01, N02: import ----------------------------------------------------------------------------------------------------


def test_the_worked_example_is_ready_and_keeps_its_leading_zeros(store):
    read = read_network(example(), store)
    assert read.preview()["ready"] and read.tonnes == {"accepted": 100, "rejected": 0}
    assert read.request.shipments[0].shipment_id == "0007" and read.request.study.max_new_sites == 1
    quoted = {k: ("\ufeff" + v).encode("utf-8") for k, v in example().items()}
    assert read_network(quoted, store).request == read.request
    assert set(templates()) == set(network_import.TABLES) | {"study.json"}


def test_every_bad_row_is_named_once_with_a_remedy_and_without_its_value(store):
    files = example()
    files["shipments.csv"] += "0007,S,C,packaged,40,8,direct,\nSECRET-CO,S,NOWHERE,packaged,,8,none,\n5,S,C,SECRET-CARGO,5,8,direct,\n6,S,W,packaged,5,8,direct,\n"
    files["paths.csv"] = "path_id,first_lane_id,second_lane_id\ndirect,SC,\nvia_W,SW,\ncopy,SC,\nbad,WC,SW\n"
    files["lanes.csv"] += "XX,S,C,road,packaged,100,,5,fixture,2026-12-02,linehaul,\nYY,C,S,road,packaged,1,1,1,SECRET-RATE,2026-12-02,handling,\n"
    read = read_network(files, store)
    text = " ".join(i.text() for i in read.issues)
    assert read.request is None and "SECRET" not in text and "NOWHERE" not in text
    found = {(i.file, i.row, i.field) for i in read.issues}
    assert {("shipments.csv", 3, "shipment_id"), ("shipments.csv", 4, "tonnes"), ("shipments.csv", 5, "cargo"), ("shipments.csv", 6, "destination_id"),
            ("paths.csv", 3, "second_lane_id"), ("paths.csv", 4, "first_lane_id"), ("paths.csv", 5, "second_lane_id"),
            ("lanes.csv", 5, "unit_cost_inr_tonne"), ("lanes.csv", 6, "from_id"), ("lanes.csv", 6, "rate_date")} <= found
    assert read.tonnes["accepted"] == 100 and read.tonnes["rejected"] == 50 and all(i.remedy for i in read.issues)
    assert read.files["shipments.csv"]["rejected"] == 4


def test_a_refused_row_does_not_cause_a_second_complaint_where_it_is_used(store):
    files = example()
    files["lanes.csv"] = files["lanes.csv"].replace("SC,S,C,road,packaged,100,500", "SC,S,C,road,packaged,100,")
    read = read_network(files, store)
    assert [(i.file, i.row, i.field) for i in read.issues] == [("lanes.csv", 2, "unit_cost_inr_tonne")]


@pytest.mark.parametrize("change, field, text", [
    (lambda f: f.update({"lanes.csv": f["lanes.csv"].replace("2026-12-31", "2026-11-30", 1)}), "valid_until", "ran out"),
    (lambda f: f.update({"lanes.csv": f["lanes.csv"].replace("linehaul", "linehaul;handling")}), "included_charges", "charged on the lane and at the warehouse"),
    (lambda f: f.update({"lanes.csv": f["lanes.csv"].replace("linehaul", "linehaul;inventory_time")}), "included_charges", "not part of a quoted price"),
    (lambda f: f.update({"study.json": f["study.json"].replace("quoted", "generalised")}), "included_charges", "includes the value of time"),
    (lambda f: f.update({"warehouses.csv": f["warehouses.csv"].splitlines()[0] + "\n"}), "node_id", "no row with its capacity"),
    (lambda f: f.update({"alternatives.csv": "shipment_id,port_node_id\n0007,W\n"}), "port_node_id", "not a port"),
    (lambda f: f.update({"shipments.csv": f["shipments.csv"].replace("direct", "via_W")}), "baseline_path_id", "not marked existing"),
    (lambda f: f.update({"nodes.csv": f["nodes.csv"].replace("Bhopal", "Atlantis")}), "location", "not found"),
    (lambda f: f.update({"nodes.csv": f["nodes.csv"].replace("customer,Madhya Pradesh", "customer,Kerala")}), "location", ""),
    (lambda f: f.update({"nodes.csv": _located(f["nodes.csv"], "Kerala", 23.26, 77.41)}), "location", "not in the state given with it"),
    (lambda f: f.update({"nodes.csv": _located(f["nodes.csv"], "", 24.5, 67.5)}), "latitude", "not in India"),
])
def test_rows_that_do_not_fit_together_block_the_solve(store, change, field, text):
    files = example()
    change(files)
    read = read_network(files, store)
    assert read.request is None and any(i.field == field and text in i.reason for i in read.issues), [i.text() for i in read.issues]


def test_limits_apply_before_parsing_and_during_path_expansion(store, monkeypatch):
    with pytest.raises(ToolInputError, match=r"10\.\d MiB in total; the limit is 10 MiB"):
        read_network({**example(), "lanes.csv": "x" * (network_import.MAX_BYTES + 100_000)}, store)
    with pytest.raises(ToolInputError, match="not part of a network study"):
        read_network({**example(), "SECRET.csv": ""}, store)
    many = example()
    many["shipments.csv"] = many["shipments.csv"].splitlines()[0] + "\n" + "".join(f"{i},S,C,packaged,1,8,direct,\n" for i in range(2001))
    assert "2,001 rows, over the limit of 2,000" in read_network(many, store).issues[0].text()
    request = _request(store)
    monkeypatch.setattr(network, "MAX_OPTIONS", 1)
    with pytest.raises(ToolInputError, match="2 combinations of shipment and path"):
        plan_network(request, store)


def test_expansion_stops_on_the_first_excess_pair(store, monkeypatch):
    files = example()
    files["shipments.csv"] = files["shipments.csv"].splitlines()[0] + "\n" + "".join(
        f"{i},S,C,packaged,1,8,direct,\n" for i in range(100))
    tables = network._tables(_request(store, files=files))
    seen = []
    original = network.option

    def count(*args):
        seen.append(1)
        return original(*args)

    monkeypatch.setattr(network, "option", count)
    monkeypatch.setattr(network, "MAX_OPTIONS", 10)
    with pytest.raises(ToolInputError, match="at least 11"):
        network.eligible(tables)
    assert len(seen) == 11


def test_exclusions_are_bounded_during_expansion(store, monkeypatch):
    request = _request(store, {"changes": [_set("shipments", "0007", "max_hours", 1)]})
    monkeypatch.setattr(network, "MAX_EXCLUSION_DETAILS", 0)
    result = plan_network(request, store)
    case = result.cases[-1]
    assert case.exclusions[0]["counts_by_rule"] == {"hours": 2}
    assert case.exclusions[0]["omitted_details"] == 2 and not case.exclusions[0]["reasons"]
    assert "over the shipment's limit" in case.totals["diagnostic"]["rows"][0]["reason"]
    assert any(w.code == "exclusion_details_limited" and w.case_id == case.case_id for w in result.warnings)


def test_many_slow_paths_do_not_hide_a_feasible_plan(store):
    files = example()
    files["shipments.csv"] = files["shipments.csv"].splitlines()[0] + "\n" + "".join(
        f"{i},S,C,packaged,0.01,8,direct,5\n" for i in range(2000))
    files["lanes.csv"] = "\n".join(files["lanes.csv"].splitlines()[:2]) + "\n" + "".join(
        f"L{i},S,C,road,packaged,100,100,10,fixture,2026-12-01,linehaul,2026-12-31\n" for i in range(11))
    files["paths.csv"] = "\n".join(files["paths.csv"].splitlines()[:2]) + "\n" + "".join(
        f"slow{i},L{i},\n" for i in range(11))
    plan = plan_network(_request(store, files=files), store).cases[1]
    assert plan.totals["solver"]["status"] == "optimal" and plan.totals["served_tonnes"] == 20
    assert plan.totals["total_inr_per_month"] == 10000
    assert len(plan.exclusions) == 2000 and all(e["counts_by_rule"] == {"hours": 11} for e in plan.exclusions)
    assert sum(len(e["reasons"]) for e in plan.exclusions) == 20000
    assert sum(e["omitted_details"] for e in plan.exclusions) == 2000


def test_transfer_handling_cannot_be_in_both_quotes(store):
    files = example()
    files["warehouses.csv"] = files["warehouses.csv"].replace("6000,20", "6000,0")
    files["lanes.csv"] = files["lanes.csv"].replace("2,fixture,2026-12-01,linehaul,", "2,fixture,2026-12-01,linehaul;handling,")
    read = read_network(files, store)
    assert read.request is None and any(i.file == "paths.csv" and i.row == 3 and "both lanes" in i.reason for i in read.issues)
    data = _request(store).model_dump()
    data["warehouses"][0]["handling_inr_tonne"] = 0
    for lane in data["lanes"][1:]:
        lane["included_charges"].append("handling")
    with pytest.raises(ToolInputError, match="both lanes"):
        plan_network(data, store)


def test_a_scenario_cannot_charge_handling_twice(store):
    files = example()
    files["lanes.csv"] = files["lanes.csv"].replace("100,100,2,fixture,2026-12-01,linehaul", "100,100,2,fixture,2026-12-01,linehaul;handling")
    files["warehouses.csv"] = files["warehouses.csv"].replace("6000,20", "6000,0")
    case = {"case_id": "extra", "changes": [_set("warehouses", "W", "handling_inr_tonne", 20)]}
    read = read_network(files, store, scenarios=[case])
    assert read.request is None and read.issues[0].row == 3 and read.issues[0].field == "included_charges"
    request = _request(store, files=files).model_dump()
    with pytest.raises(ToolInputError, match="scenarios row 1: handling is charged"):
        plan_network({**request, "scenarios": [case]}, store)
    case["changes"].append(_set("warehouses", "W", "handling_inr_tonne", 0))
    assert read_network(files, store, scenarios=[case]).request is not None


def test_a_column_of_another_name_can_be_mapped(store):
    files = example()
    files["shipments.csv"] = files["shipments.csv"].replace("tonnes", "MT dispatched")
    assert ("shipments.csv", 1, "tonnes") in {(i.file, i.row, i.field) for i in read_network(files, store).issues}
    read = read_network(files, store, mapping={"shipments.csv": {"tonnes": "MT dispatched"}})
    assert read.issues == [] and read.request.shipments[0].tonnes == 100
    files["nodes.csv"] = _located(files["nodes.csv"], "Madhya Pradesh", 23.26, 77.41)
    assert read_network(files, store, mapping={"shipments.csv": {"tonnes": "MT dispatched"}}).issues == []


# --- N03 to N07: the worked example ----------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def worked(store):
    return plan_network(_request(store, {"changes": [{"type": "close", "table": "lanes", "id": "SC"}]}, compare_without_sites=["W"]), store)


def test_the_baseline_reconciles(worked):
    base = worked.cases[0]
    assert _amounts(base) == {("0007", "direct"): 100} and base.totals["total_inr_per_month"] == 50_000 and base.totals["violations"] == []
    assert base.totals["observed"]["percent_of_tonnes"] == 100 and base.totals["observed"]["recorded_minus_modelled_inr"] == 0


def test_splitting_opens_w_and_saves_6000(worked):
    plan = worked.cases[1]
    assert _amounts(plan) == {("0007", "direct"): 40, ("0007", "via_W"): 60}
    t = plan.totals
    assert (t["variable_inr_per_month"], t["fixed_inr_per_month"], t["total_inr_per_month"], t["opened_site_ids"]) == (38_000, 6_000, 44_000, ["W"])
    assert t["served_tonnes"] == 100 and {x["lane_id"]: x["tonnes"] for x in t["lanes"]} == {"SC": 40, "SW": 60, "WC": 60}
    assert t["warehouses"][0]["tonnes"] == 60 and t["binding"] == [{"kind": "warehouse", "id": "W"}]
    assert t["against_baseline"]["saving_inr_per_month"] == 6_000 and t["solver"]["status"] == "optimal" and t["solver"]["gap_inr_per_month"] == 0
    assert t["without_sites"] == [{"site_id": "W", "opened_in_plan": True, "solver_status": "optimal", "total_inr_per_month": 50_000, "unserved_tonnes": 0,
                                   "extra_inr_per_month": 6_000}]
    assert plan.rows[1]["hours"] == 5                       # two hours, one hour in the warehouse, two hours


def test_a_closed_lane_leaves_40_unserved_and_claims_no_saving(worked):
    case = worked.cases[2]
    assert case.rows == [] and case.totals["solver"]["status"] == "infeasible" and "against_baseline" not in case.totals
    assert case.totals["before_adapting"]["exposed_tonnes"] == 100
    found = case.totals["diagnostic"]
    assert found["label"] == "Diagnostic, not a plan" and (found["served_tonnes"], found["unserved_tonnes"]) == (60, 40)
    assert next(r for r in found["rows"] if r["status"] == "unserved")["reason"] == "warehouse W is full"
    assert "full_service_impossible" in {w.code for w in worked.warnings}


def test_reopening_the_lane_gives_the_same_plan_again(store, worked):
    again = plan_network(_request(store), store)
    assert [r for r in again.cases[1].rows] == [r for r in worked.cases[1].rows]


def test_partial_service_is_a_service_change_first_and_never_a_saving(store):
    request = _request(store, {"changes": [{"type": "close", "table": "lanes", "id": "SC"}, _set("study", None, "require_full_service", False)]})
    totals = plan_network(request, store).cases[2].totals
    against = totals["against_baseline"]
    assert (totals["served_tonnes"], totals["unserved_tonnes"]) == (60, 40) and against["same_service"] is False
    assert against["saving_inr_per_month"] is None and against["service_change_tonnes"] == -40 and against["matched_tonnes"] == 60
    assert against["variable_change_on_matched_inr_per_month"] == 18_000 - 30_000 and against["fixed_change_inr_per_month"] == 6_000


@pytest.mark.parametrize("fixed, opened, total", [(6_000, ["W"], 44_000), (11_999, ["W"], 49_999), (12_000, [], 50_000), (12_001, [], 50_000)])
def test_the_fixed_cost_decides_and_a_tie_keeps_the_site_closed(store, fixed, opened, total):
    case = plan_network(_request(store, {"changes": [_set("warehouses", "W", "fixed_inr_month", fixed)]}), store).cases[2]
    assert case.totals["opened_site_ids"] == opened and case.totals["total_inr_per_month"] == total


def test_no_new_sites_and_an_indivisible_shipment_keep_the_direct_lane(store):
    result = plan_network(_request(store, {"changes": [_set("study", None, "max_new_sites", 0)]}, {"changes": [_set("study", None, "allow_split", False)]},
                                   {"changes": [_set("study", None, "fixed_budget_inr_month", 5_000)]}), store)
    assert all(_amounts(c) == {("0007", "direct"): 100} for c in result.cases[2:])
    two = example()["shipments.csv"].splitlines()[0] + "\nA,S,C,packaged,60,8,direct,\nB,S,C,packaged,40,8,direct,\n"
    plan = plan_network(_request(store, files={"shipments.csv": two}, study={"allow_split": False}), store).cases[1]
    assert _amounts(plan) == {("A", "via_W"): 60, ("B", "direct"): 40} and plan.totals["total_inr_per_month"] == 44_000


def test_a_whole_shipment_stays_whole_within_the_tolerance_of_the_solver(store, monkeypatch):
    """To the solver 0.9999995 is one. Of 2,000 tonnes the rest is a kilogram, and that is not a second path."""
    real = solver.Solver.__call__

    def rough(self, problem, *args, **settings):
        found = real(self, problem, *args, **settings)
        if found["x"] is not None:
            found["x"] = np.where(problem["integer"] > 0, np.clip(found["x"], 5e-7, 1 - 5e-7), found["x"])
        return found

    monkeypatch.setattr(solver.Solver, "__call__", rough)
    files = {"shipments.csv": example()["shipments.csv"].splitlines()[0] + "\nA,S,C,packaged,2000,8,direct,\nB,S,C,packaged,1500,8,direct,\n",
             "lanes.csv": example()["lanes.csv"].replace("packaged,100,", "packaged,5000,"),
             "warehouses.csv": example()["warehouses.csv"].replace("candidate,60,", "candidate,1600,")}
    plan = plan_network(_request(store, files=files, study={"allow_split": False}), store).cases[1]
    assert plan.totals["solver"]["status"] == "optimal" and _amounts(plan) == {("A", "direct"): 2000, ("B", "via_W"): 1500}


def test_shipments_share_a_lane_and_a_warehouse(store):
    two = example()["shipments.csv"].splitlines()[0] + "\nA,S,C,packaged,50,8,direct,\nB,S,C,packaged,50,8,direct,\n"
    lanes = example()["lanes.csv"].replace("SC,S,C,road,packaged,100", "SC,S,C,road,packaged,45")
    result = plan_network(_request(store, {"changes": [_set("lanes", "SC", "capacity_tonnes", 30)]}, files={"shipments.csv": two, "lanes.csv": lanes}), store)
    base, plan, tight = result.cases
    assert base.totals["violations"] == [{"rule": "lane_capacity", "id": "SC", "value": 100, "limit": 45}]
    assert plan.totals["against_baseline"]["baseline_breaks_limits"] and plan.totals["like_for_like"]["solver_status"] == "infeasible"
    assert _amounts(plan) == {("A", "direct"): 40, ("A", "via_W"): 10, ("B", "via_W"): 50}      # planned as one load, given out in ID order
    assert tight.totals["solver"]["status"] == "infeasible" and tight.totals["diagnostic"]["unserved_tonnes"] == 10


PORTS = {
    "nodes.csv": "node_id,kind,state,district,hub_type,hub_code\nS,source,Madhya Pradesh,Indore,,\nP,port,,,port,PRT-013\nQ,port,,,port,PRT-003\n",
    "warehouses.csv": "", "alternatives.csv": "shipment_id,port_node_id\nflex,Q\n",
    "shipments.csv": "shipment_id,origin_id,destination_id,cargo,tonnes,max_hours,baseline_path_id\nfirm,S,P,steel,30,40,to_P\nflex,S,P,steel,70,40,to_P\n",
    "lanes.csv": "lane_id,from_id,to_id,mode,cargo,capacity_tonnes,unit_cost_inr_tonne,hours,rate_source,rate_date,included_charges\n"
                 "SP,S,P,road,steel,500,2000,14,fixture,2026-11-01,linehaul\nSQ,S,Q,road,steel,500,2300,19,fixture,2026-11-01,linehaul\n"
                 "SR,S,Q,rail,steel,500,100,30,fixture,2026-11-01,linehaul\n",
    "paths.csv": "path_id,first_lane_id\nto_P,SP\nto_Q,SQ\nrail_Q,SR\n"}


def test_a_closed_port_cannot_be_its_own_alternative(store):
    files = {**example(), **PORTS}
    files["nodes.csv"] = files["nodes.csv"].replace("PRT-003", "PRT-013")
    read = read_network(files, store)
    assert read.request is None and any(i.file == "nodes.csv" and i.row == 4 and "already has a node" in i.reason for i in read.issues)
    data = _request(store, {"changes": [{"type": "close", "table": "nodes", "id": "P"}]}, files=PORTS).model_dump()
    data["nodes"][2]["location"]["code"] = "prt-013"
    with pytest.raises(ToolInputError, match="already has a node"):
        plan_network(data, store)


def test_an_icd_cannot_be_used_as_an_alternate_port(store):
    files = {**example(), **PORTS}
    files["nodes.csv"] = files["nodes.csv"].replace("port,PRT-003", "icd,ICD-001")
    read = read_network(files, store)
    assert read.request is None
    assert any(i.file == "nodes.csv" and i.row == 4 and "registered code" in i.reason for i in read.issues)


def test_a_closed_port_moves_only_the_shipment_that_may_use_another(store):
    close = {"type": "close", "table": "nodes", "id": "P"}
    request = _request(store, {"changes": [close, _set("study", None, "require_full_service", False)]}, {"changes": [close]},
                       {"changes": [close, _set("shipments", "flex", "max_hours", 18), _set("study", None, "require_full_service", False)]}, files=PORTS)
    result = plan_network(request, store)
    base, _, soft, hard, late = result.cases
    assert base.totals["by_port"] == [{"port_node_id": "P", "tonnes": 100}]
    assert soft.totals["before_adapting"]["exposed_percent"] == 100 and _amounts(soft) == {("flex", "to_Q"): 70, ("firm", None): 30}
    row = next(r for r in soft.rows if r["shipment_id"] == "flex")
    assert row["delivered_to_id"] == "Q" and row["hours"] == 19 and "closed" in next(r["reason"] for r in soft.rows if r["shipment_id"] == "firm")
    assert hard.totals["solver"]["status"] == "infeasible" and hard.totals["diagnostic"]["unserved_tonnes"] == 30
    assert late.totals["unserved_tonnes"] == 100 and any("over the shipment's limit" in x for e in late.exclusions for x in e["reasons"])
    assert "service_not_confirmed" in {w.code for w in result.warnings}      # the cheap rail lane was left out
    accepted = plan_network(_request(store, files=PORTS, study={"accept_assumed_services": True}), store).cases[1]
    assert _amounts(accepted)[("flex", "rail_Q")] == 70


def test_changes_are_checked_and_a_new_rate_needs_its_source(store):
    for change, text in ((_set("lanes", "SC", "unit_cost_inr_tonne", 1), "needs a note"), (_set("lanes", "SECRET", "capacity_tonnes", 1), "no row has this ID"),
                         (_set("warehouses", "W", "max_hours", 1), "no field that can be changed"), (_set("warehouses", "W", "status", "SECRET"), "status"),
                         (_set("study", "W", "allow_split", True), "none for the study"), ({"type": "close", "table": "nodes", "id": "S"}, "no warehouse or port")):
        with pytest.raises(ToolInputError, match=text) as caught:
            plan_network(_request(store, {"changes": [change]}), store)
        assert "scenarios row 1, change 1" in str(caught.value) and "SECRET" not in str(caught.value)
    up = plan_network(_request(store, {"note": "diesel, 2026-12-01", "changes": [{"type": "scale", "table": "lanes", "field": "unit_cost_inr_tonne", "factor": 1.1,
                                                                                 "mode": "road"}]}), store).cases[2]
    assert up.totals["before_adapting"]["cost_if_nothing_moves_inr_per_month"] == pytest.approx(55_000)
    assert up.totals["total_inr_per_month"] == pytest.approx(47_680) and len(up.changes) == 1


# --- N03, N06, N07: what counts as today, what a change causes, and which limit is to blame ------------------------------------

SITES = "node_id,status,capacity_tonnes,fixed_inr_month,handling_inr_tonne,handling_hours\n"
LANES = "lane_id,from_id,to_id,mode,cargo,capacity_tonnes,unit_cost_inr_tonne,hours,rate_source,rate_date,included_charges,valid_until\n"
SHIPMENTS = "shipment_id,origin_id,destination_id,cargo,tonnes,max_hours,baseline_path_id\n"


def _lanes(**given):
    """The three lanes of the worked example with other (capacity, price, hours)."""
    rows = {"SC": ("S,C", 100, 500, 5), "SW": ("S,W", 100, 100, 2), "WC": ("W,C", 100, 180, 2)}
    rows |= {k: (rows[k][0], *v) for k, v in given.items()}
    return LANES + "".join(f"{k},{ends},road,packaged,{cap},{price},{hours},fixture,2026-12-01,linehaul,2026-12-31\n" for k, (ends, cap, price, hours) in rows.items())


def _written(request, result, store):
    """The page as text, after every other way to take the study away has been tried."""
    run = exports.run_of(request, result)
    assert exports.files(run, "private", store) and exports.files(run, "shared", store)
    return " ".join(brief.plain(result, width=10_000).split())


def test_no_relative_change_when_the_baseline_is_free(store):
    files = example()
    files["lanes.csv"] = files["lanes.csv"].replace("100,500,5", "100,0,5")
    files["warehouses.csv"] = files["warehouses.csv"].replace("candidate", "required_new")
    files["shipments.csv"] = files["shipments.csv"].replace(",50000", ",0")
    request = _request(store, files=files)
    result = plan_network(request, store)
    assert result.cases[1].totals["against_baseline"]["saving_percent"] is None
    assert "\u20b96,000 more than today" in _written(request, result, store)


def test_a_required_site_costs_nothing_today_and_counts_in_every_plan(store):
    change = {"note": "contract of 2026-12-01", "changes": [_set("lanes", "SC", "unit_cost_inr_tonne", 510)]}
    request = _request(store, change, files={"warehouses.csv": SITES + "W,required_new,60,20000,20,1\n"})
    result = plan_network(request, store)
    base, plan, dearer = (c.totals for c in result.cases)
    assert base["total_inr_per_month"] == 50_000 and base["opened_site_ids"] == [] and base["warehouses"][0]["open"] is False
    assert plan["total_inr_per_month"] == 40 * 500 + 60 * 300 + 20_000 and plan["opened_site_ids"] == ["W"]
    assert plan["against_baseline"]["saving_inr_per_month"] == -8_000 and plan["against_baseline"]["fixed_change_inr_per_month"] == 20_000
    assert dearer["before_adapting"]["cost_if_nothing_moves_inr_per_month"] == 51_000
    assert "₹8,000 (16.0%) more than today" in _written(request, result, store)


@pytest.mark.parametrize("site, study, why", [
    ("W,required_new,60,6000,20,1", {"max_new_sites": 0}, "requires more new sites (1) than max_new_sites allows (0)"),
    ("W,existing,60,6000,20,1", {"fixed_budget_inr_month": 1_000}, "fixed cost of the existing and the required sites alone is over"),
    ("W,required_new,60,6000,20,1", {"fixed_budget_inr_month": 1_000}, "fixed cost of the existing and the required sites alone is over")])
@pytest.mark.parametrize("partial", [False, True])
def test_limits_that_contradict_each_other_are_named_for_what_they_are(store, site, study, why, partial):
    request = _request(store, files={"warehouses.csv": SITES + site + "\n"}, study={**study, "require_full_service": not partial})
    result = plan_network(request, store)
    totals = result.cases[1].totals
    assert totals["solver"]["status"] == "infeasible" and why in totals["diagnostic"]["reason"] and totals["diagnostic"]["served_tonnes"] is None
    assert why in next(w.effect for w in result.warnings if w.code == "full_service_impossible") and why in _written(request, result, store)


def test_a_site_that_is_required_and_closed_is_neither_opened_nor_paid_for(store):
    request = _request(store, {"changes": [{"type": "close", "table": "nodes", "id": "W"}]}, files={"warehouses.csv": SITES + "W,required_new,60,6000,20,1\n"})
    closed = plan_network(request, store).cases[2].totals
    assert closed["total_inr_per_month"] == 50_000 and closed["opened_site_ids"] == [] and closed["against_baseline"]["saving_inr_per_month"] == 0


def test_the_fixed_budget_is_named_when_it_keeps_a_candidate_closed(store):
    wide = {"warehouses.csv": SITES + "W,candidate,200,6000,20,1\n", "lanes.csv": _lanes(SC=(200, 500, 5), SW=(200, 100, 2), WC=(200, 180, 2))}
    request = _request(store, files=wide, study={"fixed_budget_inr_month": 5_000})
    result = plan_network(request, store)
    assert result.cases[1].totals["binding"] == [{"kind": "fixed_budget", "id": "study"}] and result.cases[0].totals["binding"] == []
    assert "What is left of the fixed-cost budget is too little for at least one candidate" in _written(request, result, store)
    free = _request(store, files=wide)
    result = plan_network(free, store)
    assert result.cases[1].totals["opened_site_ids"] == ["W"] and result.cases[1].totals["binding"] == []
    assert "Nothing: no lane or warehouse is full, and no limit" in _written(free, result, store)
    shut = _request(store, {"changes": [{"type": "close", "table": "nodes", "id": "W"}]}, files=wide)
    assert plan_network(shut, store).cases[2].totals["binding"] == []       # a closed candidate is not waiting for a limit


def test_hours_that_add_up_to_the_limit_are_in_time(store):
    files = {"warehouses.csv": SITES + "W,existing,100,0,0,0\n", "lanes.csv": _lanes(SC=(100, 500, 3), SW=(100, 100, 1.1), WC=(100, 180, 2.2)),
             "shipments.csv": SHIPMENTS + "0007,S,C,packaged,100,3.3,via_W\n"}
    base, plan = plan_network(_request(store, files=files), store).cases
    assert 1.1 + 2.2 > 3.3 and base.totals["violations"] == [] and base.rows[0]["within_time_limit"]
    assert _amounts(plan) == {("0007", "via_W"): 100} and plan.exclusions == [] and plan.rows[0]["within_time_limit"]


def test_a_site_is_judged_by_the_studys_own_rule_on_service(store):
    """Without W the lane carries 70 t of 100 t. The study allows that, so there is a plan, and it is not compared by cost."""
    request = _request(store, files={"lanes.csv": _lanes(SC=(70, 500, 5))}, study={"require_full_service": False}, compare_without_sites=["W"])
    result = plan_network(request, store)
    found = result.cases[1].totals["without_sites"][0]
    assert (found["solver_status"], found["unserved_tonnes"], found["total_inr_per_month"], found["extra_inr_per_month"]) == ("optimal", 30, 35_000, None)
    dear = _request(store, files={"warehouses.csv": SITES + "W,candidate,60,60000,20,1\n"}, compare_without_sites=["W"])
    result = plan_network(dear, store)
    assert result.cases[1].totals["without_sites"][0]["opened_in_plan"] is False and "the plan does not open it" in _written(dear, result, store)


def test_a_change_is_not_blamed_for_what_breaks_a_limit_today(store):
    files = {"shipments.csv": SHIPMENTS + "late,S,C,packaged,40,4,direct\nfine,S,C,packaged,50,8,direct\n", "lanes.csv": _lanes(SC=(80, 500, 5), SW=(100, 100, 1), WC=(100, 180, 1))}
    request = _request(store, {"changes": [{"type": "scale", "table": "warehouses", "field": "fixed_inr_month", "factor": 1.1}]},
                       {"changes": [_set("lanes", "SC", "capacity_tonnes", 60)]}, {"changes": [_set("shipments", "fine", "max_hours", 4.5)]}, files=files)
    result = plan_network(request, store)
    base, _, rent, lane, hours = (c.totals for c in result.cases)
    assert {v["rule"] for v in base["violations"]} == {"time_limit", "lane_capacity"}
    rent, lane, hours = (t["before_adapting"] for t in (rent, lane, hours))
    assert (rent["exposed_tonnes"], rent["over_capacity"], rent["cost_if_nothing_moves_inr_per_month"]) == (0, [], 45_000)
    assert lane["exposed_tonnes"] == 0 and [(x["id"], x["limit"]) for x in lane["over_capacity"]] == [("SC", 60)]
    assert hours["exposed_shipments"] == ["fine"] and hours["reasons"] == ["takes 5 h, over the shipment's limit of 4.5 h"]
    assert "today's flows can go on as before" in _written(request, result, store)


def test_the_page_compares_new_sites_with_the_best_plan_without_them(store):
    files = {"warehouses.csv": SITES + "W,existing,60,1000,20,1\nV,candidate,100,500,0,0\n", "nodes.csv": example()["nodes.csv"] + "V,warehouse,Madhya Pradesh,Ujjain\n",
             "lanes.csv": _lanes(SC=(60, 500, 5)) + "SV,S,V,road,packaged,100,50,2,fixture,2026-12-01,linehaul,2026-12-31\nVC,V,C,road,packaged,100,100,2,fixture,2026-12-01,linehaul,2026-12-31\n",
             "paths.csv": example()["paths.csv"] + "via_V,SV,VC\n"}
    request = _request(store, files=files)
    result = plan_network(request, store)
    fair = result.cases[1].totals["like_for_like"]
    assert result.cases[0].totals["violations"][0]["rule"] == "lane_capacity" and result.cases[1].totals["total_inr_per_month"] == 16_500
    assert fair["total_inr_per_month"] == 60 * 300 + 40 * 500 + 1_000 and fair["saving_of_the_plan_inr_per_month"] == 22_500
    assert "Without new sites, the best plan that keeps them costs ₹39,000 a month, ₹22,500 more than this plan." in _written(request, result, store)


def test_the_gap_is_a_share_of_the_whole_cost(store, monkeypatch):
    request = _request(store, files={"warehouses.csv": SITES + "W,existing,60,6000,20,1\n"})
    _answer(monkeypatch, lambda r: {**r, "status": 1, "bound": r["objective"] * 0.9})
    result = plan_network(request, store)
    totals = result.cases[1].totals
    assert totals["total_inr_per_month"] == 44_000 and totals["solver"]["gap_inr_per_month"] == pytest.approx(3_800)
    assert totals["solver"]["gap_percent"] == pytest.approx(100 * 3_800 / 44_000) and "could cost up to 8.64% less" in _written(request, result, store)
    _answer(monkeypatch, lambda r: {**r, "status": 1, "bound": None})
    assert "It is not known how much cheaper a plan could be." in _written(request, plan_network(request, store), store)


@pytest.mark.parametrize("failing", [1, 2, 3])
def test_flows_and_sites_agree_whichever_search_ends_early(failing):
    """The first search finds the cost, the second the fewest sites, the third settles ties. Each may run out of time."""
    s = _random_study(3)
    tables = network._tables(network.validated(network.NetworkPlanRequest, _as_request(s, True)))
    options, asked = network.eligible(tables)[0], []

    def ask(problem, limit, tick):
        asked.append(1)
        found = solver.solve(problem, limit)
        if len(asked) == 1:                       # the same cost with a site too many: every site open that may be
            return found
        return {**found, "status": 1, "x": None, "objective": None} if len(asked) >= failing else found
    plan = network.solve(tables, options, ask, 30.0, lambda *_: None, shortfall=False)
    used = {o.site for o in options if (o.shipment, o.path) in plan.tonnes and o.site}
    assert plan.status == "optimal" and used <= set(plan.opened) and network.broken(tables, plan.tonnes, plan.opened, full_service=True) == []


# --- N05: against an exhaustive search ---------------------------------------------------------------------------------------


def _random_study(seed):
    """Up to four shipments, three candidate sites and every direct and one-transfer path, with awkward capacities."""
    rng = random.Random(seed)
    sites, shipments = [f"W{i}" for i in range(rng.randint(1, 3))], [f"T{i}" for i in range(rng.randint(2, 4))]
    lanes, paths = {}, {}
    for t in shipments:
        lanes[f"{t}-direct"] = (rng.choice([20, 40, 80]), rng.randint(30, 60) * 10)
        paths[f"{t}-direct"] = (f"{t}-direct",)
    for w in sites:
        lanes[f"in-{w}"] = (rng.choice([30, 60, 90]), rng.randint(5, 15) * 10)
        for t in shipments:
            lanes[f"{w}-{t}"] = (rng.choice([20, 40, 80]), rng.randint(5, 20) * 10)
            paths[f"{t}-{w}"] = (f"in-{w}", f"{w}-{t}")
    return {"tonnes": {t: rng.choice([10, 15, 20, 35]) for t in shipments}, "lanes": lanes, "paths": paths, "max_new": rng.randint(1, len(sites)),
            "sites": {w: (rng.choice([25, 40, 70]), rng.randint(0, 40) * 100, rng.randint(0, 4) * 10) for w in sites}}


def _as_request(s, allow_split):
    point = {"type": "district", "state": "Madhya Pradesh", "district": "Indore"}
    ends = {t: ("S", f"C-{t}") for t in s["tonnes"]}

    def lane(key, a, b):
        capacity, cost = s["lanes"][key]
        return {"lane_id": key, "from_id": a, "to_id": b, "mode": "road", "cargo": "goods", "capacity_tonnes": float(capacity), "unit_cost_inr_tonne": float(cost),
                "hours": 1.0, "rate_source": "made up", "rate_date": "2026-11-01", "included_charges": ["linehaul"]}
    return {
        "study": {"period": "2026-12", "assessment_date": "2026-12-01", "cost_basis": "quoted", "max_new_sites": s["max_new"], "allow_split": allow_split},
        "nodes": [{"node_id": "S", "kind": "source", "location": point}, *({"node_id": w, "kind": "warehouse", "location": point} for w in s["sites"]),
                  *({"node_id": c, "kind": "customer", "location": point} for _, c in ends.values())],
        "warehouses": [{"node_id": w, "status": "candidate", "capacity_tonnes": float(cap), "fixed_inr_month": float(fixed), "handling_inr_tonne": float(h),
                        "handling_hours": 0.0} for w, (cap, fixed, h) in s["sites"].items()],
        "shipments": [{"shipment_id": t, "origin_id": "S", "destination_id": f"C-{t}", "cargo": "goods", "tonnes": float(q), "max_hours": 9.0,
                       "baseline_path_id": f"{t}-direct"} for t, q in s["tonnes"].items()],
        "lanes": [*(lane(f"{t}-direct", *ends[t]) for t in s["tonnes"]), *(lane(f"in-{w}", "S", w) for w in s["sites"]),
                  *(lane(f"{w}-{t}", w, ends[t][1]) for w in s["sites"] for t in s["tonnes"])],
        "paths": [{"path_id": p, "first_lane_id": legs[0], **({"second_lane_id": legs[1]} if len(legs) == 2 else {})} for p, legs in s["paths"].items()]}


def _site(path):
    return path.split("-", 1)[1] if not path.endswith("direct") else None


def _exhaustive(s, step):
    """Least cost over every division of the shipments into pieces of ``step`` tonnes (None keeps them whole), with no solver."""
    ways = []
    for t, q in s["tonnes"].items():
        mine = [p for p in s["paths"] if p.startswith(f"{t}-")]
        if step is None:
            ways.append([((p, q),) for p in mine])
        else:
            units = q // step
            ways.append([tuple((p, n * step) for p, n in zip(mine, parts) if n)
                         for parts in product(range(units + 1), repeat=len(mine)) if sum(parts) == units])
    best = math.inf
    for choice in product(*ways):
        lanes, sites, cost = {}, {}, 0
        for path, q in (piece for part in choice for piece in part):
            for leg in s["paths"][path]:
                lanes[leg] = lanes.get(leg, 0) + q
                cost += q * s["lanes"][leg][1]
            if (w := _site(path)) is not None:
                sites[w] = sites.get(w, 0) + q
                cost += q * s["sites"][w][2]
        if len(sites) <= s["max_new"] and all(q <= s["lanes"][k][0] for k, q in lanes.items()) and all(q <= s["sites"][w][0] for w, q in sites.items()):
            best = min(best, cost + sum(s["sites"][w][1] for w in sites))
    return best


def _solved(request, allow_split):
    tables = network._tables(network.validated(network.NetworkPlanRequest, request))
    options, _ = network.eligible(tables)
    plan = network.solve(tables, options, lambda problem, limit, tick: solver.solve(problem, limit), 30.0, lambda *_: None, shortfall=False)
    if plan.status == "infeasible":
        return math.inf
    assert plan.status == "optimal" and network.broken(tables, plan.tonnes, plan.opened, full_service=True) == []
    assert plan.objective == pytest.approx(network._total(tables, plan), abs=0.01)
    return plan.objective


@pytest.mark.parametrize("seed", range(40))
def test_whole_shipments_match_an_exhaustive_search(seed):
    s = _random_study(seed)
    assert _solved(_as_request(s, False), False) == pytest.approx(_exhaustive(s, None), abs=0.01)


@pytest.mark.parametrize("seed", range(12))
def test_split_shipments_match_an_exhaustive_search_in_five_tonne_steps(seed):
    """All loads and capacities are multiples of five, and such a flow problem has an optimum in whole steps."""
    s = _random_study(100 + seed)
    s["tonnes"] = dict(list(s["tonnes"].items())[:2])
    s["paths"] = {p: legs for p, legs in s["paths"].items() if p.split("-")[0] in s["tonnes"]}
    assert _solved(_as_request(s, True), True) == pytest.approx(_exhaustive(s, 5), abs=0.01)


def test_row_order_does_not_change_the_answer(store):
    s = _random_study(7)
    request = _as_request(s, True)
    turned = {k: (list(reversed(v)) if isinstance(v, list) else v) for k, v in request.items()}
    a, b = (plan_network(r, store).cases[1] for r in (request, turned))
    assert a.rows == b.rows and a.totals["opened_site_ids"] == b.totals["opened_site_ids"]


# --- N05, N08, N09: honest status, books that balance, nothing left behind -------------------------------------------------------


def test_the_books_balance_by_shipment_lane_site_and_mode(store):
    request = _as_request(_random_study(3), True)
    for case in plan_network(request, store).cases:
        t, rows = case.totals, case.rows
        for shipment in request["shipments"]:
            assert math.fsum(r["tonnes"] for r in rows if r["shipment_id"] == shipment["shipment_id"]) == pytest.approx(shipment["tonnes"], abs=1e-6)
        for lane in t["lanes"]:
            assert lane["tonnes"] == pytest.approx(math.fsum(r["tonnes"] for r in rows if lane["lane_id"] in (r["first_lane_id"], r["second_lane_id"])), abs=1e-6)
        for site in t["warehouses"]:
            assert site["tonnes"] == pytest.approx(math.fsum(r["tonnes"] for r in rows if r["warehouse_id"] == site["site_id"]), abs=1e-6)
        parts = math.fsum([*(x["cost_inr_per_month"] for x in t["by_mode"]), *(x["handling_inr_per_month"] + x["fixed_inr_per_month"] for x in t["warehouses"])])
        assert parts == pytest.approx(t["total_inr_per_month"], abs=0.01) and t["variable_inr_per_month"] == pytest.approx(
            math.fsum(r["variable_cost_inr_per_month"] for r in rows), abs=0.01)


def _answer(monkeypatch, change):
    real = solver.solve
    monkeypatch.setattr(solver.Solver, "__enter__", lambda self: self)
    monkeypatch.setattr(solver, "solve", lambda problem, limit: change(real(problem, limit)))


def test_a_time_limit_and_a_failed_check_are_named_for_what_they_are(store, monkeypatch):
    request = _request(store)
    _answer(monkeypatch, lambda r: {**r, "status": 1, "bound": r["objective"] * 0.9})
    result = plan_network(request, store)
    assert result.cases[1].totals["solver"]["status"] == "feasible_limit" and result.cases[1].totals["solver"]["gap_percent"] == pytest.approx(10)
    assert "not_proven_best" in {w.code for w in result.warnings}
    for answer, status in (({"status": 1, "x": None, "objective": None}, "no_solution_limit"), ({"status": -1, "x": None, "objective": None}, "error")):
        _answer(monkeypatch, lambda r, answer=answer: {**r, **answer})
        result = plan_network(request, store)
        assert result.cases[1].totals["solver"]["status"] == status and result.cases[1].rows == [] and result.cases[1].status == "unavailable"
        assert result.cases[0].status == "complete" and result.status == "partial"


def test_an_answer_that_breaks_a_limit_is_never_shown(store, monkeypatch):
    monkeypatch.setattr(network, "_tonnes", lambda model, x: {("0007", "via_W"): 100.0})
    case = plan_network(_request(store), store).cases[1]
    assert case.totals["solver"]["status"] == "error" and case.rows == []


def test_cancelling_ends_the_child_process(store, monkeypatch):
    children = []
    enter = solver.Solver.__enter__

    def watched(self):
        out = enter(self)
        children.append(self._child)
        return out
    monkeypatch.setattr(solver.Solver, "__enter__", watched)
    progress = Progress(lambda stage, *_: progress.cancel() if stage.startswith("Solving") else None)
    with pytest.raises(StudyCancelled):
        plan_network(_request(store), store, progress)
    assert children and all(c is None or c.poll() is not None for c in children)


SLOW_CHILD = """
import pickle, struct, sys, time
def read(stream):
    size = stream.read(8)
    return pickle.loads(stream.read(struct.unpack("<Q", size)[0])) if len(size) == 8 else None
while (asked := read(sys.stdin.buffer)) is not None:
    time.sleep(asked[0]["sleep"])
    data = pickle.dumps({"status": 0, "x": None, "objective": asked[0]["name"], "bound": None, "nodes": 0, "seconds": 0.0})
    sys.stdout.buffer.write(struct.pack("<Q", len(data)) + data)
    sys.stdout.buffer.flush()
"""


def test_a_late_answer_is_never_taken_for_that_of_the_next_problem(monkeypatch):
    monkeypatch.setattr(solver, "_START", SLOW_CHILD)
    monkeypatch.setattr(solver, "GRACE_SECONDS", 0.4)
    with solver.Solver() as ask:
        hung = ask._child
        assert ask({"name": "first", "sleep": 1.0}, 0.0)["status"] == -1 and hung.poll() is not None
        assert ask({"name": "second", "sleep": 0.0}, 10.0)["objective"] == "second"
        ask._child.kill()
        ask._child.wait()
        assert ask({"name": "third", "sleep": 0.0}, 10.0)["status"] == -1
        assert ask({"name": "fourth", "sleep": 0.0}, 10.0)["objective"] == "fourth"


def test_a_laptop_that_slept_has_not_used_up_the_time(monkeypatch):
    clock = {"now": 0.0}

    def monotonic():
        clock["now"] += 3_600.0                   # an hour passes between any two looks at the clock
        return clock["now"]
    monkeypatch.setattr(solver, "_START", SLOW_CHILD)
    monkeypatch.setattr(solver, "time", SimpleNamespace(monotonic=monotonic))
    with solver.Solver() as ask:
        found = ask({"name": "only", "sleep": 0.5}, 30.0)
    assert found["objective"] == "only" and found["seconds"] < 30


def test_a_private_study_leaves_no_file_and_keeps_names_out_of_errors_and_inputs(store, caplog):
    files = {k: v.replace("0007", "SENTINEL-CUSTOMER").replace("fixture", "SENTINEL-RATE") for k, v in example().items()}
    before = set(Path(tempfile.gettempdir()).iterdir())
    request = _request(store, files=files)
    result = plan_network(request, store)
    left = {p for p in set(Path(tempfile.gettempdir()).iterdir()) - before if "SENTINEL" in p.name}
    assert not left and "SENTINEL" not in caplog.text
    assert "SENTINEL" not in json.dumps([result.inputs, result.provenance, [w.model_dump() for w in result.warnings]], default=str)
    broken = request.model_dump()
    broken["shipments"][0]["tonnes"] = -5.5
    with pytest.raises(ToolInputError) as caught:
        plan_network(broken, store)
    assert "SENTINEL" not in str(caught.value) and "5.5" not in str(caught.value)
