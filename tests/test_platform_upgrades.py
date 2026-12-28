"""Regression tests for platform upgrades: CI/Docker, geometry sentinel, alias parity,
SDK/REST insights parity, PlaceLocation, OD freight cost, analytical break-even,
DFC corridor eligibility, multi-candidate snapping, land-clipped concave isochrones,
2026 OSM rail/estates/hubs, and MoHFW 2026 population projections."""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely
import yaml
from fastapi.testclient import TestClient
from shapely.geometry import LineString, Point, box

import gisindia4logistics as gis
from scripts.analyze import freight_cost_core as core
from scripts.analyze import generate_isochrones as iso
from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze import plot_villages
from server.app import app
from server.dependencies import get_data_store
from server.models.phase1 import HighwayRoutePlanRequest, PlaceLocation
from server.services.exceptions import AmbiguousLocationError, InvalidLocationError
from server.services.location_resolver import LocationResolver
from server.services.routing_service import RoutingService
from tests.routing_helpers import graph, location

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# --------------------------------------------------------------------------- #
# 1. CI & Multi-arch Docker workflow hygiene
# --------------------------------------------------------------------------- #

def test_release_and_ci_workflows_valid_and_dynamic_version():
    rel_path = REPO / ".github" / "workflows" / "release-container.yml"
    ci_path = REPO / ".github" / "workflows" / "ci.yml"
    rel_text = rel_path.read_text(encoding="utf-8")
    rel = yaml.safe_load(rel_text)
    ci = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert isinstance(rel, dict) and "jobs" in rel
    assert isinstance(ci, dict) and "jobs" in ci
    assert "gisindia4logistics.__version__" in rel_text
    assert '["project"]["version"]' not in rel_text
    assert "linux/amd64" in rel_text and "linux/arm64" in rel_text


# --------------------------------------------------------------------------- #
# 2. include_route_geometry=True footgun fix
# --------------------------------------------------------------------------- #

def test_include_route_geometry_true_upgrades_default_detail():
    origin = {"type": "coordinate", "latitude": 18.5204, "longitude": 73.8567}
    dest = {"type": "coordinate", "latitude": 18.95, "longitude": 72.95}
    req_default = HighwayRoutePlanRequest.model_validate({"origin": origin, "destination": dest})
    assert req_default.geometry_detail == "none"

    req_true = HighwayRoutePlanRequest.model_validate(
        {"origin": origin, "destination": dest, "include_route_geometry": True}
    )
    assert req_true.geometry_detail == "simplified"

    req_explicit_none = HighwayRoutePlanRequest.model_validate(
        {"origin": origin, "destination": dest, "include_route_geometry": True, "geometry_detail": "none"}
    )
    assert req_explicit_none.geometry_detail == "none"

    sdk_route = gis.plan_highway_route(origin, dest, include_route_geometry=True)
    assert sdk_route["route_geometry"] is not None
    assert sdk_route["route_geometry"]["type"] == "LineString"
    assert sdk_route["route_quality"]["geometry_simplified"] is True


# --------------------------------------------------------------------------- #
# 3. Service-layer alias parity & 22 commercial ports
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("alias,expected_district", [
    ("Gurgaon", "GURUGRAM"),
    ("Kutch", "KACHCHH"),
    ("Allahabad", "PRAYAGRAJ"),
])
def test_district_aliases_across_sdk_and_rest(client, alias, expected_district):
    sc_sdk = gis.get_district(alias)
    assert sc_sdk["district"].upper() == expected_district
    res = client.get(f"/api/v1/admin/districts/{alias}")
    assert res.status_code == 200
    assert res.json()["district"].upper() == expected_district

    fc = gis.calculate_freight_cost(origin_district=alias, payload_tons=20.0)
    assert fc["origin_district"].upper() == expected_district


def test_commercial_ports_aliases_matrix_catchment_and_gravity(client):
    # Freight cost targeting a non-major commercial port via UN/LOCODE (Mundra = INMUN)
    fc = gis.calculate_freight_cost(origin_district="Ahmadabad", target_port="INMUN", payload_tons=20.0)
    assert fc["target_port"] == "Mundra Port"
    assert fc["road_distance_km"] > 0
    assert fc["dfc_rail"] is not None  # Ahmedabad is 27 km from New Sanand (WDFC) + Mundra is WDFC-served

    # Port options returns both 12 IPA major ports and all 22 commercial ports
    opts = gis.get_port_options("Ahmadabad", state="Gujarat")
    assert len(opts["major_ports_by_drive_time"]) == 12
    assert len(opts["all_commercial_ports_by_drive_time"]) == 22
    assert any(p["port"] == "Mundra Port" for p in opts["all_commercial_ports_by_drive_time"])

    # Catchment works for non-major commercial ports (Mundra, Vizhinjam)
    catch = gis.get_facility_catchment("Mundra", max_hours=8.0, facility_type="port")
    assert catch["facility"] == "Mundra Port"
    assert catch["district_count"] > 0
    assert catch["population_2026_projected_total"] > catch["population_total"]

    # Port gravity accepts custom non-major port capacity dynamically
    grav = gis.simulate_port_catchment(custom_port_capacities={"Mundra Port": 180.0})
    assert any(row["port_name"] == "Mundra Port" and row["captured_districts_count"] > 0 for row in grav)

    # REST port isochrones includes all 22 commercial ports (88 features)
    iso_res = client.get("/api/v1/route/isochrones/ports")
    assert iso_res.status_code == 200
    feats = iso_res.json()["features"]
    assert len(feats) == 88
    kinds = {f["properties"]["hub_name"]: f["properties"]["hub_type"] for f in feats}
    assert kinds["Mundra Port"] == "minor_port" and kinds["Paradip Port"] == "major_port"
    assert sorted(kinds.values()).count("major_port") == 12


# --------------------------------------------------------------------------- #
# 4. Track B SDK/REST insights parity, PlaceLocation, and OD freight cost
# --------------------------------------------------------------------------- #

def test_sdk_and_rest_insights_parity(client):
    searched = gis.search_places("Chakan", place_type="industrial_estate")
    assert searched["returned"] >= 1
    rest_search = client.get("/api/v1/places/search", params={"query": "Chakan", "place_type": "industrial_estate"})
    assert rest_search.status_code == 200
    assert rest_search.json()["results"][0]["name"] == searched["results"][0]["name"]

    loc_sdk = gis.locate_point(18.5204, 73.8567)
    loc_rest = client.get("/api/v1/places/locate", params={"latitude": 18.5204, "longitude": 73.8567})
    assert loc_rest.status_code == 200
    assert loc_rest.json()["district_code"] == loc_sdk["district_code"] == 490

    ranked = client.get("/api/v1/insights/districts/rank", params={"metric": "port_drive_time_hours", "limit": 5})
    assert ranked.status_code == 200
    assert len(ranked.json()["districts"]) == 5

    st_prof = gis.get_state_profile("Gujarat")
    assert st_prof["state"] == "Gujarat"
    assert st_prof["population_2026_projected"] > st_prof["population"]

    ds_info = gis.get_dataset_info(query="industrial_estates")
    assert ds_info["returned"] >= 1


def test_place_location_resolution_and_od_freight_cost(client):
    store = get_data_store()
    resolver = LocationResolver()
    resolved = resolver.resolve(PlaceLocation(query="Chakan", state="Maharashtra"), store)
    assert resolved.match_method == "place_search"
    assert 18.0 <= resolved.latitude <= 19.5 and 73.0 <= resolved.longitude <= 74.5

    od = gis.calculate_od_freight_cost(
        origin={"type": "district", "district": "Ludhiana", "state": "Punjab"},
        destination={"type": "hub", "hub_type": "port", "name": "JNPT"},
        payload_tons=24.0,
    )
    assert od["road_distance_km"] > 1000
    assert od["dfc_rail"] is not None  # Ludhiana (EDFC) to JNPT (WDFC)
    assert od["optimal_mode"] == "Dedicated Freight Corridor (DFC)"

    od_rest = client.post(
        "/api/v1/simulate/freight-cost/od",
        json={
            "origin": {"type": "place", "query": "Chakan", "state": "Maharashtra"},
            "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"},
            "payload_tons": 20.0,
        },
    )
    assert od_rest.status_code == 200, od_rest.text
    assert od_rest.json()["road_distance_km"] > 50


# --------------------------------------------------------------------------- #
# 5. Stage 4 modeling upgrades: break-even, DFC eligibility, k-snap, concave hull
# --------------------------------------------------------------------------- #

def test_analytical_break_even_responds_to_custom_rates():
    base = core.calculate_unit_costs(500.0, 8.0, 25.0, "Odisha")
    expensive_road = core.calculate_unit_costs(
        500.0, 8.0, 25.0, "Odisha", parameters={"road_linehaul_rate": 5.50}
    )
    cheap_road = core.calculate_unit_costs(
        500.0, 8.0, 25.0, "Odisha", parameters={"road_linehaul_rate": 2.20}
    )
    assert expensive_road.break_even_distance_km < base.break_even_distance_km < cheap_road.break_even_distance_km
    # Verify crossing point accuracy: at break_even distance, road cost ~= rail cost
    d_star = base.break_even_distance_km
    eff_speed = 500.0 / 8.0
    at_star = core.calculate_unit_costs(d_star, d_star / eff_speed, 25.0, "Odisha")
    assert abs(at_star.road.cost_per_ton_inr - at_star.conventional_rail.cost_per_ton_inr) < 1.0


def test_dfc_station_and_corridor_eligibility():
    # Pune (92 km to New Panvel WDFC) -> JNPT (WDFC) => DFC eligible
    pune = gis.calculate_freight_cost(origin_district="Pune", target_port="JNPT")
    assert pune["dfc_rail"] is not None
    # Nagpur (~550 km from nearest DFC station, despite being in Maharashtra) => NOT DFC eligible
    nagpur = gis.calculate_freight_cost(origin_district="Nagpur", target_port="JNPT")
    assert nagpur["dfc_rail"] is None
    # Pune -> Chennai Port (not DFC-served) => NOT DFC eligible
    pune_chennai = gis.calculate_freight_cost(origin_district="Pune", target_port="Chennai Port")
    assert pune_chennai["dfc_rail"] is None


def test_multi_candidate_snapping_avoids_spur_backtracking():
    """Synthetic graph where nearest node (0) sits on a slow 40 km backtracking spur,
    while node (2) is 5 km away directly on the fast main trunk toward destination (3)."""
    service = RoutingService()
    base = np.array(service.to_proj.transform(78.0, 22.0))
    # Node 0 is 1 km west of origin (nearest!), connected via slow backtracking loop 0->1->2
    # Node 2 is 5 km east of origin, directly on trunk 2->3 (100 km east)
    xy = [
        base + (-1000.0, 0.0),    # 0: nearest spur end (1 km away)
        base + (-40000.0, 0.0),   # 1: 40 km backtracking loop
        base + (5000.0, 0.0),     # 2: main trunk entry (5 km east, > 3 km min_sep from node 0)
        base + (105000.0, 0.0),   # 3: destination
    ]
    store = graph(xy, [(0, 1), (1, 2), (2, 3)])
    origin = location(service, base)
    dest = location(service, xy[3])
    result, path = service.calculate_highway_route_with_path(origin, dest, store=store)
    # Multi-candidate snapping picks node 2 instead of backtracking 84 km through node 1!
    assert path.node_ids == (2, 3)
    assert result.distance_km < 110.0


def test_concave_hull_land_clipping_and_monotonicity():
    # L-shaped set of nodes along a coast; ocean lies in the inner quadrant (x > 50000, y > 50000)
    xs1 = np.linspace(0, 100000, 20)
    ys1 = np.zeros_like(xs1)
    xs2 = np.zeros(20)
    ys2 = np.linspace(5000, 100000, 20)
    pts_small = np.column_stack([xs1[:10], ys1[:10]])
    pts_large = np.vstack([np.column_stack([xs1, ys1]), np.column_stack([xs2, ys2])])
    land_mask = box(-20000, -20000, 120000, 120000).difference(box(20000, 20000, 120000, 120000))

    p_small = iso.build_catchment_polygon(pts_small, land_mask=land_mask, previous_polygon=None)
    p_large = iso.build_catchment_polygon(pts_large, land_mask=land_mask, previous_polygon=p_small)
    assert p_small.is_valid and p_large.is_valid
    # Strictly nested (monotonic across thresholds within simplification tolerance)
    assert p_small.difference(p_large.buffer(2 * iso.SIMPLIFY_M + 1)).area <= 1.0
    # Concave + land-clipped polygon does not spill deeply into the ocean cutout
    ocean_spill = p_large.intersection(box(25000, 25000, 120000, 120000)).area
    assert ocean_spill < 1e6  # < 1 sq km tolerance vs ~6,000 sq km for unclipped convex hull


# --------------------------------------------------------------------------- #
# 6. Data upgrades: MoHFW 2026 pop, 2026 OSM rail/estates, hub precision, maps
# --------------------------------------------------------------------------- #

def test_mohfw_2026_projections_and_conservation():
    est = pd.read_csv(DATA / "demographic" / "district_population_estimates.csv")
    proj = pd.read_csv(DATA / "demographic" / "state_population_projections.csv")
    assert len(proj) == 36
    assert "pop_2026_projected" in est.columns
    assert int(est["pop_2011"].sum()) == 1_210_854_974
    assert int(est["pop_2026_projected"].sum()) == int(round(proj["pop_2026_projected_k"].sum() * 1000)) == 1_423_436_000
    by_state = est.groupby("state")["pop_2026_projected"].sum()
    for _, r in proj.iterrows():
        assert int(by_state[r["state"]]) == int(round(r["pop_2026_projected_k"] * 1000))


def test_upgraded_osm_rail_estates_and_hub_quality():
    rail = pd.read_csv(DATA / "rail" / "railway_stations.csv")
    assert len(rail) >= 9000
    assert rail["station_code"].duplicated().sum() == 0
    assert rail.duplicated(subset=["latitude", "longitude"]).sum() == 0
    estates = pd.read_csv(DATA / "logistics_hubs" / "industrial_estates.csv")
    estates_pq = pd.read_parquet(DATA / "logistics_hubs" / "industrial_estates.parquet")
    assert len(estates) == len(estates_pq) >= 300

    ports = pd.read_csv(DATA / "logistics_hubs" / "ports.csv")
    assert (ports["coord_precision"] == "site").all()


@pytest.mark.parametrize("query,code", [("awb", "CPSN"), ("NAN", "NAN")])
def test_rail_endpoint_preserves_station_codes(client, query, code):
    response = client.get("/api/v1/hubs/rail/stations", params={"search": query, "limit": 500})
    assert response.status_code == 200
    assert code in {row["station_code"] for row in response.json()}


def test_map_renderers_do_not_open_a_gui(tmp_path, monkeypatch):
    from matplotlib import pyplot

    def forbid_window(*args, **kwargs):
        pytest.fail("Map requests must not open a GUI in a server worker")

    monkeypatch.setattr(pyplot, "figure", forbid_window)
    gis.plot_district_map("port_drive_time_hours", state="Goa", output_path=tmp_path / "district.png")
    gis.plot_villages("Sikkim", "Gangtok", output_format="png", output_path=tmp_path / "villages.png")
    for filename in ("district.png", "villages.png"):
        assert (tmp_path / filename).read_bytes().startswith(b"\x89PNG")


def test_estates_hold_no_defence_site_plant_or_nameless_area():
    from scripts.fetch.build_industrial_estates import estate_name_problem
    for name in ("Naval Dock Yard", "Hindustan Aeronautics Limited Sukhoi Engine Division", "Ordnance Factory Bolangir",
                 "BARC Vizag", "Kudankulam Nuclear Power Plant", "Hi-Tech Defence and Aerospace Park"):
        assert estate_name_problem(name) == "defence, space or nuclear", name
    for name in ("Bhilai Steel Plant", "Tata Motors", "Industrial Area", "MIDC", "Phase 1", "Sector 10", "Mihan Sez Power Plant"):
        assert estate_name_problem(name) is not None, name
    for name in ("Peenya Industrial Area", "MIDC Bhosari", "IMT Kharkhoda", "Noida Special Economic Zone"):
        assert estate_name_problem(name) is None, name
    estates = pd.read_csv(DATA / "logistics_hubs" / "industrial_estates.csv")
    assert estates["name"].map(estate_name_problem).isna().all()
    assert estates["name"].str.contains("Manesar").any()


def test_hub_sources_are_the_ones_that_were_checked():
    checks = pd.read_csv(REPO / "docs" / "review" / "hub_source_check.csv")
    for fname, rows in checks.groupby("file"):
        table = pd.read_csv(DATA / "logistics_hubs" / fname).set_index("hub_code")
        assert (table.loc[rows["hub_code"], "source_url"].to_numpy() == rows["source_url"].to_numpy()).all()
    named = checks[checks["result"] == "named in source"]
    assert not named["source_url"].str.contains("wikipedia").any()
    assert not named["source_url"].str.fullmatch(r"https?://[^/]+/?").any()  # a home page names no facility


def test_precision_is_unverified_without_evidence():
    for fname in ("industrial_nodes.csv", "pm_mitra_parks.csv", "cold_chain_storages.csv", "enam_mandis.csv"):
        assert (pd.read_csv(DATA / "logistics_hubs" / fname)["coord_precision"] == "unverified").all(), fname


@pytest.mark.parametrize("query,state,expected", [
    ("Gurgaon", None, "GURUGRAM"), ("JNPT", None, "Jawaharlal Nehru Port (JNPT/Navi Mumbai)"),
    ("Pune", None, "PUNE"), ("Kanpur Central", None, "Kanpur Central"), ("Aurangabad", "Bihar", "Aurangabad"),
    ("Varanasi Junction", None, "Varanasi Junction Railway Station"), ("Chakan MIDC", None, "chakan industrial area"),
])
def test_a_place_resolves_by_its_own_name(query, state, expected):
    assert LocationResolver().resolve(PlaceLocation(query=query, state=state), get_data_store()).canonical_name == expected


@pytest.mark.parametrize("query,option", [
    ("Kanpur Junction", None), ("Bengaluru Junction", None), ("Atlantis Junction", None), ("Salem Port", "SALEM"),
    ("Aurangabad", "CHHATRAPATI SAMBHAJI NAGAR"), ("Bilaspur", "BILASPUR"),
])
def test_an_uncertain_place_is_an_error_that_lists_the_options(client, query, option):
    with pytest.raises(AmbiguousLocationError) as error:
        LocationResolver().resolve(PlaceLocation(query=query), get_data_store())
    assert error.value.candidates and (option is None or option in [c["name"] for c in error.value.candidates])
    response = client.post("/api/v1/simulate/freight-cost/od", json={
        "origin": {"type": "place", "query": query}, "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"}})
    assert 400 <= response.status_code < 500 and "detail" in response.json()


@pytest.mark.parametrize("query", ["Goa", "Delhi"])
def test_a_state_is_not_a_place_to_route_from(query):
    with pytest.raises(InvalidLocationError):
        LocationResolver().resolve(PlaceLocation(query=query), get_data_store())


def test_inland_freight_cost_is_the_same_in_both_directions():
    nagpur, lucknow = ({"type": "district", "district": d, "state": s} for d, s in (("Nagpur", "Maharashtra"), ("Lucknow", "Uttar Pradesh")))
    there, back = gis.calculate_od_freight_cost(nagpur, lucknow), gis.calculate_od_freight_cost(lucknow, nagpur)
    assert there["conventional_rail"]["cost_per_ton_inr"] == pytest.approx(back["conventional_rail"]["cost_per_ton_inr"], abs=0.2)
    assert there["truck_legs_km"]["rail"] > 0


def test_plot_villages_metric_overlay_specs_and_data_dir(tmp_path):
    assert "dist_icd_km" in plot_villages.METRIC_OVERLAY_SPECS
    assert "dist_port_km" in plot_villages.METRIC_OVERLAY_SPECS
    assert "dist_toll_plaza_km" in plot_villages.METRIC_OVERLAY_SPECS
    res = plot_villages.render_village_map(
        "Goa", "NORTH GOA", metric="dist_port_km", output_format="html",
        output_dir=tmp_path, data_dir=DATA,
    )
    html = Path(res["outputs"]["html_map_path"]).read_text(encoding="utf-8")
    assert "Mormugao Port" in html
