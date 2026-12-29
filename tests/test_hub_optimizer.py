"""Tests for server/services/hub_optimizer.py."""

from __future__ import annotations

import json
from types import SimpleNamespace

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from scripts.clean.graph_builder import PROJ_EPSG, build_canonical_highway_graph
from server.dependencies import DataStore
from server.services.exceptions import DataUnavailableError, InvalidRequestError
from server.services.hub_optimizer import optimize_hub_locations


def _make_chain_store(
    *,
    district_rows: list[dict],
    hubs_dict: dict[str, pd.DataFrame],
    segments: list[tuple[tuple[float, float], tuple[float, float], str]],
    include_geometry_gdf: bool = True,
) -> SimpleNamespace:
    """Build a lightweight synthetic store with a real validated canonical NH graph."""
    nh = gpd.GeoDataFrame(
        [{"highway": hw, "geometry": LineString([p1, p2])} for p1, p2, hw in segments],
        crs=4326,
    ).to_crs(PROJ_EPSG)
    graph_time, graph_dist, coords, labels, tree, bridge_mask = build_canonical_highway_graph(nh)

    if include_geometry_gdf:
        districts_df = gpd.GeoDataFrame(
            district_rows,
            geometry=[Point(r["longitude"], r["latitude"]).buffer(0.01) for r in district_rows],
            crs=4326,
        )
    else:
        districts_df = pd.DataFrame(district_rows)

    return SimpleNamespace(
        data_dir=None,
        districts_df=districts_df,
        hubs_dict=hubs_dict,
        nh_graph=graph_time,
        nh_distance_graph=graph_dist,
        nh_node_xy=coords,
        nh_comp_labels=labels,
        nh_tree=tree,
        nh_bridge_mask=bridge_mask,
    )


def _classic_counterexample_store() -> SimpleNamespace:
    """Linear chain A --(52 km)-- L --(209 km)-- C --(209 km)-- R --(52 km)-- B.

    Greedy (k=2) picks C first (mean 3.80h vs 4.75h for A/B), then adds A (mean 2.38h).
    Teitz-Bart swaps C -> B to find the true optimum {A, B} (mean 0.95h).
    """
    pts = {
        "A": (75.5, 20.0),
        "L": (76.0, 20.0),
        "C": (78.0, 20.0),
        "R": (80.0, 20.0),
        "B": (80.5, 20.0),
    }
    segments = [
        (pts["A"], pts["L"], "primary"),
        (pts["L"], pts["C"], "primary"),
        (pts["C"], pts["R"], "primary"),
        (pts["R"], pts["B"], "primary"),
    ]
    district_rows = [
        {
            "state": "Maharashtra",
            "district": "LeftDist",
            "district_code": 101,
            "pop_2011": 1_000_000,
            "pop_2026_projected": 1_200_000,
            "latitude": 20.0,
            "longitude": 76.0,
        },
        {
            "state": "Odisha",
            "district": "RightDist",
            "district_code": 102,
            "pop_2011": 1_000_000,
            "pop_2026_projected": 1_200_000,
            "latitude": 20.0,
            "longitude": 80.0,
        },
    ]
    mmlps = pd.DataFrame(
        [
            {"name": "Hub C", "hub_type": "mmlp", "state": "Maharashtra", "latitude": 20.0, "longitude": 78.0},
            {"name": "Hub A", "hub_type": "mmlp", "state": "Maharashtra", "latitude": 20.0, "longitude": 75.5},
            {"name": "Hub B", "hub_type": "mmlp", "state": "Odisha", "latitude": 20.0, "longitude": 80.5},
        ]
    )
    return _make_chain_store(
        district_rows=district_rows,
        hubs_dict={"mmlps": mmlps, "icds": pd.DataFrame(columns=["name", "hub_type", "state", "latitude", "longitude"])},
        segments=segments,
        include_geometry_gdf=False,
    )


def test_teitz_bart_improves_over_greedy_p_median():
    store = _classic_counterexample_store()
    res = optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"], objective="p_median")

    # JSON serializable with no NaN/Inf
    json.dumps(res, allow_nan=False)

    assert res["teitz_bart_swaps"] >= 1
    selected_names = {h["name"] for h in res["selected_hubs"]}
    assert selected_names == {"Hub A", "Hub B"}

    # Elbow curve tracks the greedy path (starts with Hub C)
    assert [step["k"] for step in res["marginal_gain_by_hub"]] == [1, 2]
    assert res["marginal_gain_by_hub"][0]["hub_name"] == "Hub C"
    assert res["marginal_gain_by_hub"][0]["improvement_vs_prev"] is None
    assert res["marginal_gain_by_hub"][1]["improvement_vs_prev"] > 0

    # Teitz-Bart strictly beat the greedy step-2 mean drive hours
    assert res["network_summary"]["weighted_mean_drive_hours"] < res["marginal_gain_by_hub"][1]["weighted_mean_drive_hours"]
    assert res["network_summary"]["objective_value"] == res["network_summary"]["weighted_mean_drive_hours"]
    assert res["network_summary"]["within_4h_pct"] == 100.0


def test_max_coverage_and_tie_break():
    store = _classic_counterexample_store()
    # With target_hours=4.0, EVERY single hub C covers both districts (100% coverage).
    # Tie-breaker favors lower weighted mean drive hours -> Hub C beats Hub A / Hub B.
    res_4h = optimize_hub_locations(
        store, num_hubs=1, candidate_pools=["mmlps"], objective="max_coverage", target_hours=4.0
    )
    assert res_4h["network_summary"]["within_target_hours_pct"] == 100.0
    assert res_4h["network_summary"]["objective_value"] == 100.0
    assert [h["name"] for h in res_4h["selected_hubs"]] == ["Hub C"]

    # With target_hours=2.0, Hub C covers 0% while A and B each cover 50%; k=2 picks {A, B} -> 100%!
    res_2h = optimize_hub_locations(
        store, num_hubs=2, candidate_pools=["mmlps"], objective="max_coverage", target_hours=2.0
    )
    assert res_2h["network_summary"]["within_target_hours_pct"] == 100.0
    assert {h["name"] for h in res_2h["selected_hubs"]} == {"Hub A", "Hub B"}


def test_fixed_hubs_never_swapped_out():
    store = _classic_counterexample_store()
    res = optimize_hub_locations(
        store,
        num_hubs=2,
        candidate_pools=["mmlps"],
        objective="p_median",
        fixed_hubs=["hub c"],  # case-insensitive match
    )
    assert res["fixed_hubs_used"] == ["Hub C"]
    names = {h["name"] for h in res["selected_hubs"]}
    assert "Hub C" in names
    fixed_flags = {h["name"]: h["is_fixed"] for h in res["selected_hubs"]}
    assert fixed_flags["Hub C"] is True
    assert res["marginal_gain_by_hub"][0]["hub_name"] == "Hub C"


def test_weighted_vs_uniform_selection():
    # Make LeftDist 10x heavier than RightDist so k=1 switches from Hub C (3.80h avg) to Hub A!
    store = _classic_counterexample_store()
    store.districts_df["pop_2026_projected"] = [10_000_000, 1_000_000]
    store.districts_df["pop_2011"] = [8_000_000, 900_000]

    res_weighted = optimize_hub_locations(
        store, num_hubs=1, candidate_pools=["mmlps"], weight_by="pop_2026_projected"
    )
    assert [h["name"] for h in res_weighted["selected_hubs"]] == ["Hub A"]
    assert res_weighted["weight_by"] == "pop_2026_projected"

    res_uniform = optimize_hub_locations(
        store, num_hubs=1, candidate_pools=["mmlps"], weight_by="uniform"
    )
    assert [h["name"] for h in res_uniform["selected_hubs"]] == ["Hub C"]
    assert res_uniform["weight_by"] == "uniform"


def test_pop_2026_fallback_to_pop_2011():
    store = _classic_counterexample_store()
    store.districts_df = store.districts_df.drop(columns=["pop_2026_projected"])

    res = optimize_hub_locations(
        store, num_hubs=1, candidate_pools=["mmlps"], weight_by="pop_2026_projected"
    )
    assert res["weight_by"] == "pop_2011"
    assert any("fell back" in n.lower() for n in res["notes"])


def test_custom_candidates_and_state_filters():
    store = _classic_counterexample_store()
    # Use alias "Orissa" -> canonical "Odisha" for both demand and candidate filters.
    res = optimize_hub_locations(
        store,
        num_hubs=1,
        candidate_pools=[],
        custom_candidates=[
            {"name": "Custom R Yard", "latitude": 20.0, "longitude": 80.0, "state": "Orissa"},
            {"name": "Custom L Yard", "latitude": 20.0, "longitude": 76.0, "state": "Maharashtra"},
        ],
        demand_states=["Orissa"],
        candidate_states=["Orissa"],
        include_assignments=True,
    )
    assert res["candidate_count"] == 1
    assert res["demand_districts_count"] == 1
    assert [h["name"] for h in res["selected_hubs"]] == ["Custom R Yard"]
    assert res["selected_hubs"][0]["hub_type"] == "custom"
    assert res["selected_hubs"][0]["state"] == "Odisha"
    assert res["network_summary"]["weighted_mean_drive_hours"] == 0.0
    assert len(res["assignments"]) == 1
    assert res["assignments"][0]["district"] == "RightDist"


def test_island_and_disconnected_exclusion():
    store = _classic_counterexample_store()
    extra = pd.DataFrame(
        [
            {
                "state": "Andaman and Nicobar Islands",
                "district": "NICOBARS",
                "district_code": 603,
                "pop_2011": 35_000,
                "pop_2026_projected": 38_000,
                "latitude": 7.0,
                "longitude": 93.8,
            },
            {
                "state": "Lakshadweep",
                "district": "Lakshadweep",
                "district_code": 553,
                "pop_2011": 64_000,
                "pop_2026_projected": 70_000,
                "latitude": 10.5,
                "longitude": 72.6,
            },
        ]
    )
    store.districts_df = pd.concat([store.districts_df, extra], ignore_index=True)

    res = optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"])
    assert res["demand_districts_count"] == 2
    assert res["network_summary"]["unreachable_districts_count"] == 2
    assert any("NICOBARS" in n for n in res["network_summary"]["unreachable_district_names"])
    assert any("Lakshadweep" in n for n in res["network_summary"]["unreachable_district_names"])


def test_include_assignments_toggle_and_determinism():
    store = _classic_counterexample_store()
    r1 = optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"], include_assignments=False)
    r2 = optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"], include_assignments=False)
    assert "assignments" not in r1
    assert json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True)

    r3 = optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"], include_assignments=True)
    assert "assignments" in r3 and len(r3["assignments"]) == 2
    assert set(r3["assignments"][0].keys()) == {
        "state",
        "district",
        "district_code",
        "latitude",
        "longitude",
        "assigned_hub_name",
        "assigned_hub_index",
        "drive_time_hours",
        "weight",
    }
    # Cache populated on store
    assert hasattr(store, "_hub_opt_cache")
    assert len(store._hub_opt_cache["cand_vectors"]) == 3


def test_validation_errors():
    store = _classic_counterexample_store()

    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, num_hubs=True)  # bool rejected
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, num_hubs=0)
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, num_hubs=11)
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, num_hubs=5, candidate_pools=["mmlps"])  # > 3 candidates
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, candidate_pools=["airports"])
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, candidate_pools=[])
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, objective="min_cost")
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, target_hours=0)
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, target_hours=101)
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, target_hours=float("nan"))
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, target_hours=True)
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, weight_by="gdp")
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, demand_states=["Narnia"])
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, candidate_states=["Atlantis"])
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(store, num_hubs=2, candidate_pools=["mmlps"], fixed_hubs=["Nonexistent"])
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(
            store, num_hubs=1, candidate_pools=["mmlps"], fixed_hubs=["Hub A", "Hub B"]
        )
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(
            store,
            candidate_pools=["mmlps"],
            custom_candidates=[{"name": "", "latitude": 20.0, "longitude": 77.0}],
        )
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(
            store,
            candidate_pools=["mmlps"],
            custom_candidates=[{"name": "Bad", "latitude": 99.0, "longitude": 77.0}],
        )
    with pytest.raises(InvalidRequestError):
        optimize_hub_locations(
            store,
            candidate_pools=["mmlps"],
            custom_candidates=[{"name": "NaN Hub", "latitude": float("nan"), "longitude": 77.0}],
        )

    # Missing graph raises DataUnavailableError
    no_graph_store = _classic_counterexample_store()
    no_graph_store.nh_graph = None
    with pytest.raises(DataUnavailableError):
        optimize_hub_locations(no_graph_store, num_hubs=1, candidate_pools=["mmlps"])


def test_real_data_smoke_three_hubs():
    store = DataStore.get_instance()
    res = optimize_hub_locations(
        store,
        num_hubs=3,
        candidate_pools=["mmlps", "icds"],
        objective="p_median",
        target_hours=12.0,
        weight_by="pop_2026_projected",
    )
    json.dumps(res, allow_nan=False)

    assert res["num_hubs"] == 3
    assert len(res["selected_hubs"]) == 3
    assert res["candidate_count"] == 64  # 20 MMLPs + 44 ICDs
    assert res["weight_by"] == "pop_2026_projected"
    # Mainland India 2026 projected population should be > 135 Cr (1.35e9)
    assert res["total_weight"] > 1.35e9

    ns = res["network_summary"]
    assert ns["within_4h_pct"] <= ns["within_8h_pct"] <= ns["within_12h_pct"] <= ns["within_24h_pct"]
    assert ns["within_12h_pct"] == ns["within_target_hours_pct"]
    assert ns["unreachable_districts_count"] == 4  # 3 Andaman & Nicobar + 1 Lakshadweep
    assert ns["weighted_mean_drive_hours"] > 0
    assert ns["max_drive_hours"] >= ns["weighted_median_drive_hours"] > 0
    assert len(res["marginal_gain_by_hub"]) == 3
    assert "assignments" not in res
