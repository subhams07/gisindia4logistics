"""Fixes from the December 2026 MCP evaluation (scripts/audit/eval_mcp_tools.py): district aliases,
major-port names, port-gravity capacities, stations and cargo terminals near a point,
the route geometry cap and compact answers."""

import json

import pandas as pd
import pytest

from mcp_server import tools as mcp_tools
from mcp_server.server import handle_rpc_request
from scripts.clean.standardize import DATA_DIR


def call(name, arguments):
    return handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}})["result"]


def payload(result):
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture(scope="module")
def store():
    from server.dependencies import DataStore
    return DataStore.get_instance()


def test_alias_table_points_at_real_districts():
    aliases = pd.read_csv(DATA_DIR / "aliases" / "district_aliases.csv", comment="#", dtype=str)
    districts = pd.read_parquet(DATA_DIR / "administrative" / "india_districts_lgd.parquet",
                                columns=["state", "district"])
    known = set(zip(districts["state"], districts["district"]))
    assert list(aliases.columns) == ["alias", "state", "district"]
    assert [row for row in zip(aliases["state"], aliases["district"]) if row not in known] == []
    assert not aliases.duplicated(["alias", "state"]).any()


@pytest.mark.parametrize("name,state,expected", [
    ("Kutch", None, ("KACHCHH", "Gujarat")),
    ("Gurgaon", None, ("GURUGRAM", "Haryana")),            # Census 2011 name
    ("Trivandrum", "Kerala", ("Thiruvananthapuram", "Kerala")),
    ("Aurangabad", "Maharashtra", ("CHHATRAPATI SAMBHAJI NAGAR", "Maharashtra")),
    ("Aurangabad", "Bihar", ("Aurangabad", "Bihar")),      # a district of that name exists: kept
    ("Pune", None, ("Pune", None)),
    ("490", None, ("490", None)),                           # codes are left alone
    ("Nowhere", None, ("Nowhere", None)),
])
def test_canonical_district(store, name, state, expected):
    from server.services.logistics_insights import canonical_district
    assert canonical_district(store, name, state) == expected


def test_aliases_reach_every_district_tool(store):
    assert payload(call("gis_get_district_scorecard", {"district_name_or_code": "Gurgaon"}))["district"] == "GURUGRAM"
    assert payload(call("gis_get_port_options", {"district": "Baroda"}))["district"] == "VADODARA"
    assert payload(call("gis_find_underserved_villages",
                        {"state": "Gujarat", "district": "Kutch", "limit": 1}))["district"] == "KACHCHH"
    profile = payload(call("gis_get_subdistrict_profile", {"district": "Kutch"}))
    assert profile["total_matches"] > 0 and {r["district"] for r in profile["subdistricts"]} == {"KACHCHH"}
    matrix = payload(call("gis_distance_matrix", {
        "origins": [{"type": "district", "district": "Poona"}],
        "destinations": [{"type": "hub", "hub_type": "port", "name": "JNPT"}]}))
    assert matrix["pairs"][0]["drive_time_hours"] > 0


def test_unknown_village_map_district_is_not_found_with_a_hint(store):
    result = call("gis_plot_villages_map", {"state": "Gujarat", "district": "Nowhere"})
    assert result["isError"]
    assert json.loads(result["content"][0]["text"])["code"] == "location_not_found"
    assert "gis_search_places" in result["content"][1]["text"]


def test_a_refusal_says_which_name_was_meant(store):
    """The two errors both models ran into in the blind test of 3.2.0, and a district name that stands for two."""
    def hint(name, arguments):
        result = call(name, arguments)
        assert result["isError"] and json.loads(result["content"][0]["text"])["message"], result
        return result["content"][1]["text"]

    fixed = payload(call("gis_optimize_hub_locations", {"num_hubs": 1, "candidate_pools": ["icds"], "fixed_hubs": ["Dadri ICD"]}))
    assert fixed["fixed_hubs_used"] == ["ICD Dadri"]
    asked = hint("gis_optimize_hub_locations", {"num_hubs": 1, "candidate_pools": ["icds"], "fixed_hubs": ["Dadri Atlantis"]})
    assert "fixed_hubs[0]" in asked and "ICD Dadri" in asked and "Atlantis" not in asked
    for tool, extra in (("gis_plot_catchment_map", {"mode": "hinterland"}), ("gis_simulate_port_catchment", {})):
        asked = hint(tool, {**extra, "custom_port_capacities": {"Atlantis": 200}})
        assert "Key 1 of custom_port_capacities" in asked and "Visakhapatnam Port" in asked and "Atlantis" not in asked
    parks = hint("gis_plot_catchment_map", {"mode": "isochrone", "hub_name": "Atlantis"})
    assert "MMLP Nagpur (Sindi)" in parks and "Mundra Port" in parks and "Atlantis" not in parks
    assert "KANPUR DEHAT" in hint("gis_get_port_options", {"district": "Kanpur", "state": "Uttar Pradesh"}).upper()
    assert "fits several" in hint("gis_get_facility_catchment", {"facility": "Port", "max_hours": 6})


def test_freight_cost_takes_every_commercial_port_and_explains_others(store):
    default = payload(call("gis_calculate_intermodal_freight_cost",
                           {"origin_district": "Balasore", "origin_state": "Odisha"}))
    assert default["target_port"] == "Dhamra Port"  # fastest commercial port, outside the 12-port gravity baseline
    kandla = payload(call("gis_calculate_intermodal_freight_cost",
                          {"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Kandla"}))
    assert kandla["target_port"] == "Deendayal Port (Kandla)"
    mundra = payload(call("gis_calculate_intermodal_freight_cost",
                          {"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Mundra"}))
    assert mundra["target_port"] == "Mundra Port"
    result = call("gis_calculate_intermodal_freight_cost",
                  {"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Singapore"})
    assert result["isError"] and "22 commercial ports" in result["content"][1]["text"]


def test_port_gravity_takes_aliases_and_lists_baseline_capacities(store):
    import re

    from scripts.analyze.port_hinterland_model import COMMERCIAL_PORT_MATRIX_DATA
    tools = handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    description = next(t["description"] for t in tools if t["name"] == "gis_simulate_port_catchment")
    listed = [float(v) for v in re.findall(r"(\d+(?:\.\d+)?)(?=,|\.$)", description.split("(MT):")[1])]
    assert listed == [capacity for _, capacity in COMMERCIAL_PORT_MATRIX_DATA.values()]  # same values, same order

    base = {r["port_name"]: r for r in payload(call("gis_simulate_port_catchment", {}))}
    assert len(base) == 22
    major = {r["port_name"]: r for r in payload(call("gis_simulate_port_catchment", {"scope": "major"}))}
    assert len(major) == 12
    doubled = {r["port_name"]: r for r in payload(call("gis_simulate_port_catchment",
                                                        {"custom_port_capacities": {"Paradip": 290.76}}))}
    by_label = {r["port_name"]: r for r in payload(call("gis_simulate_port_catchment",
                                                         {"custom_port_capacities": {"Paradip Port": 290.76}}))}
    assert doubled == by_label
    assert doubled["Paradip Port"]["captured_districts_count"] >= base["Paradip Port"]["captured_districts_count"]
    assert call("gis_simulate_port_catchment", {"custom_port_capacities": {"Paradip": 1, "INPRT": 2}})["isError"]


def test_freight_statistics_take_a_port_name(store):
    by_name = payload(call("gis_get_freight_statistics", {"series": "port", "fy": "2023-24", "entity_code": "Paradip"}))
    by_code = payload(call("gis_get_freight_statistics", {"series": "port", "fy": "2023-24", "entity_code": "INPRT"}))
    assert by_name["records"] == by_code["records"] and by_name["total_matches"] == 1


def test_nearest_stations_and_cargo_terminals(store):
    found = payload(call("gis_find_nearest_facilities", {
        "latitude": 19.99, "longitude": 73.79, "top_k": 2, "facility_types": ["rail_stations", "freight_terminals"]}))
    assert set(found) == {"rail_stations", "freight_terminals"}
    station = found["rail_stations"][0]
    assert station["code"] and station["state"] == "Maharashtra" and station["distance_straight_line_km"] < 15
    assert found["freight_terminals"][0]["name"]
    near_border = payload(call("gis_find_nearest_facilities", {
        "latitude": 23.40, "longitude": 88.77, "top_k": 3, "facility_types": ["rail_stations"]}))
    assert all(s["code"] not in {"DSN", "DHCA"} for s in near_border["rail_stations"])


def test_route_geometry_is_capped():
    coords = [[70 + i * 0.001, 20 + (i % 7) * 0.0003] for i in range(5000)]
    capped = mcp_tools._cap_route_geometry({"route_geometry": {"type": "LineString", "coordinates": coords}})
    assert len(capped["route_geometry"]["coordinates"]) <= mcp_tools.MAX_ROUTE_POINTS
    assert capped["route_geometry"]["coordinates"][0] == coords[0]
    assert "5,000" in capped["route_geometry_note"]
    small = {"route_geometry": {"type": "LineString", "coordinates": coords[:10]}}
    assert mcp_tools._cap_route_geometry(small) is small


def test_long_route_with_full_geometry_fits_a_context(store):
    result = call("gis_plan_highway_route", {
        "origin": {"type": "district", "district": "Leh", "state": "Ladakh"},
        "destination": {"type": "district", "district": "Kanniyakumari", "state": "Tamil Nadu"},
        "geometry_detail": "full"})
    text = result["content"][0]["text"]
    route = json.loads(text)
    assert len(route["route_geometry"]["coordinates"]) <= mcp_tools.MAX_ROUTE_POINTS
    assert len(text) < 40_000


def test_answers_are_compact_json(store):
    text = call("gis_get_state_profile", {"state": "Goa"})["content"][0]["text"]
    assert "\n" not in text and ": " not in text.split('"')[0]
    assert json.loads(text)["state"] == "Goa"


@pytest.mark.parametrize("query,lgd_name", [
    ({"sub_district_code": "6987"}, None),       # Bhanpuri, Chhattisgarh: in LGD this number is a tehsil of Madhya Pradesh
    ({"state": "Rajasthan", "sub_district": "Rajakhera"}, None),       # number of Raisinghnagar, 500 km away
    ({"state": "Chhattisgarh", "sub_district": "Arjunda"}, "Arjunda"),
    ({"state": "Ladakh", "sub_district": "Nyoma"}, "Nyoma"),           # LGD has moved it to another district
    ({"state": "Andhra Pradesh", "sub_district": "Podile"}, "Podili"),
])
def test_a_directory_name_needs_more_than_an_equal_number(store, query, lgd_name):
    rows = payload(call("gis_get_subdistrict_profile", query))["subdistricts"]
    assert [r["lgd_subdistrict_name"] for r in rows] == [lgd_name]
