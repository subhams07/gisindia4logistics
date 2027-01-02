"""MCP 2.2.0: analysis tools, resources, prompts, instructions, titles and input hints."""

import base64
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mcp_server.server import handle_rpc_request

INVALID = {"status": 422, "code": "invalid_request", "message": "Request input is invalid."}


def rpc(method, params=None, transport="stdio"):
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        request["params"] = params
    return handle_rpc_request(request, transport=transport)


def call(name, arguments, transport="stdio"):
    return rpc("tools/call", {"name": name, "arguments": arguments}, transport)["result"]


def payload(result):
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


@pytest.fixture(scope="module")
def store():
    from server.dependencies import DataStore
    return DataStore.get_instance()


# --------------------------------------------------------------------------- #
# Protocol surface (no data)
# --------------------------------------------------------------------------- #

def test_initialize_advertises_resources_prompts_and_instructions():
    result = rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert set(result["capabilities"]) == {"tools", "resources", "prompts"}
    assert result["capabilities"]["resources"] == {"listChanged": False, "subscribe": False}
    assert "gis_search_places" in result["instructions"] and "indicative" in result["instructions"]
    assert len(result["instructions"]) < 2000  # injected into every client conversation: keep it short


def test_every_tool_has_a_title_and_matching_annotations():
    tools = rpc("tools/list")["result"]["tools"]
    assert len(tools) == 25
    for tool in tools:
        assert tool["title"] and tool["annotations"]["title"] == tool["title"]
        assert tool["inputSchema"]["additionalProperties"] is False
    plots = {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}
    assert plots == {
        "gis_plot_villages_map",
        "gis_plot_district_map",
        "gis_plot_route_map",
        "gis_plot_catchment_map",
    }


def test_schema_enums_follow_the_vocabulary():
    from server.models import insight_vocabulary as vocab
    from server.services import logistics_insights as li

    tools = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
    registry = list(vocab.metric_registry())
    assert len(registry) == 47
    assert tools["gis_rank_districts"]["inputSchema"]["properties"]["metric"]["enum"] == registry
    assert tools["gis_plot_district_map"]["inputSchema"]["properties"]["metric"]["enum"] == registry
    assert tools["gis_search_places"]["inputSchema"]["properties"]["place_type"]["enum"] == list(vocab.PLACE_TYPES)
    assert tools["gis_list_facilities"]["inputSchema"]["properties"]["facility_type"]["enum"] == list(vocab.FACILITY_TYPES)
    groups = tools["gis_find_nearest_facilities"]["inputSchema"]["properties"]["facility_types"]["items"]["enum"]
    assert groups == list(vocab.NEAREST_FACILITY_GROUPS)
    # The analysis module re-exports the same objects, so the schemas and the checks cannot drift.
    assert li.FACILITY_TYPES is vocab.FACILITY_TYPES and li.metric_registry is vocab.metric_registry
    assert li.PLACE_TYPES is vocab.PLACE_TYPES and li.ISOCHRONE_HOURS is vocab.ISOCHRONE_HOURS


def test_resources_and_templates_are_listed():
    listed = rpc("resources/list")["result"]["resources"]
    assert [r["uri"] for r in listed] == ["gis4l://metrics", "gis4l://limitations", "gis4l://catalog",
                                          "gis4l://licence", "gis4l://version"]
    templates = rpc("resources/templates/list")["result"]["resourceTemplates"]
    assert templates[0]["uriTemplate"] == "gis4l://states/{state}"


def test_static_resources_read():
    import gisindia4logistics

    def read(uri):
        content = rpc("resources/read", {"uri": uri})["result"]["contents"][0]
        assert content["uri"] == uri
        return content

    from server.models.insight_vocabulary import metric_registry
    metrics = json.loads(read("gis4l://metrics")["text"])
    assert [m["key"] for m in metrics["metrics"]] == list(metric_registry())
    version = json.loads(read("gis4l://version")["text"])
    manifest = json.loads(Path("data/analysis/producer_manifest.json").read_text(encoding="utf-8"))
    assert version["server_version"] == gisindia4logistics.__version__
    assert version["stage4_run_id"] == manifest["run_id"]
    limitations = read("gis4l://limitations")
    assert limitations["mimeType"] == "text/markdown" and manifest["run_id"] in limitations["text"]
    catalog = json.loads(read("gis4l://catalog")["text"])
    assert catalog["count"] == len(catalog["datasets"]) >= 40
    assert "OpenStreetMap" in read("gis4l://licence")["text"]


def test_unknown_resource_and_bad_uri():
    missing = rpc("resources/read", {"uri": "gis4l://nothing"})
    assert missing["error"]["code"] == -32002 and missing["error"]["data"] == {"uri": "gis4l://nothing"}
    assert rpc("resources/read", {})["error"]["code"] == -32602
    assert rpc("resources/read", {"uri": "gis4l://states/a/b"})["error"]["code"] == -32002


def test_prompts_render_their_arguments():
    names = [p["name"] for p in rpc("prompts/list")["result"]["prompts"]]
    assert names == ["district_logistics_brief", "port_selection", "compare_districts", "underserved_villages",
                     "route_check"]
    got = rpc("prompts/get", {"name": "compare_districts",
                              "arguments": {"districts": "Pune, Nagpur ,", "focus": "rail"}})["result"]
    text = got["messages"][0]["content"]["text"]
    assert got["messages"][0]["role"] == "user"
    assert "Pune; Nagpur." in text and '"rail_village_share_10km": 0.4' in text and "gis_compare_districts" in text
    villages = rpc("prompts/get", {"name": "underserved_villages",
                                   "arguments": {"state": "Bihar", "district": "Gaya", "facility": "icd"}})
    assert "'dist_icd_km'" in villages["result"]["messages"][0]["content"]["text"]


@pytest.mark.parametrize("params", [
    {"name": "route_check", "arguments": {"origin": "Pune"}},             # missing destination
    {"name": "route_check", "arguments": {"origin": "Pune", "destination": "  "}},
    {"name": "nope", "arguments": {}},
    {"name": "route_check", "arguments": {"origin": "A", "destination": "B", "colour": "red"}},
    {"name": "route_check", "arguments": {"origin": "A", "destination": 5}},
])
def test_prompt_argument_errors(params):
    assert rpc("prompts/get", params)["error"]["code"] == -32602


# --------------------------------------------------------------------------- #
# Input errors: fixed contract first, then a hint
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name,arguments,expected", [
    ("gis_compare_districts", {"districts": [{"district": "Pune"}]}, "districts: List should have at least 2"),
    ("gis_compare_districts", {"districts": [{"district": "Pune"}, {"district": "Agra"}], "metrics": ["speed"]},
     "metrics: unknown metric key"),
    ("gis_rank_districts", {"metric": "port_drive_time_hours", "limit": 500}, "limit violates maximum 100"),
    ("gis_rank_districts", {"metric": "warp_factor"}, "metric must be one of"),
    ("gis_find_nearest_facilities", {"latitude": 18.5, "longitude": 73.8, "facility_types": ["harbours"]},
     "facility_types items must be among"),
    ("gis_route_toll_plazas", {"origin": {"type": "hub", "name": "JNPT"},
                               "destination": {"type": "district", "district": "Pune"}}, "origin.hub.hub_type"),
    ("gis_distance_matrix", {"origins": [], "destinations": [{"type": "district", "district": "Pune"}]},
     "origins: List should have at least 1"),
])
def test_input_errors_keep_the_contract_and_add_a_hint(name, arguments, expected):
    result = call(name, arguments)
    assert result["isError"] is True
    assert json.loads(result["content"][0]["text"]) == INVALID
    assert result["content"][1]["text"].startswith("Hint: ") and expected in result["content"][1]["text"]


PUNE = {"type": "district", "district": "Pune"}


@pytest.mark.parametrize("name,arguments,expected", [
    ("gis_route_toll_plazas", {"origin": {"type": "district", "district": "SECRET", "colour": "SECRET"}, "destination": PUNE},
     "origin.district: has a field that is not known"),
    ("gis_plan_highway_route", {"origin": {"type": "SECRET"}, "destination": PUNE}, "origin: type must be one of 'coordinate'"),
    ("gis_plan_highway_route", {"origin": {"type": "district", "district": "Pune", "SECRET": 1}, "destination": PUNE},
     "origin.district: has a field that is not known"),
    ("gis_plot_catchment_map", {"mode": "hinterland", "custom_port_capacities": {"SECRET": "much"}}, "custom_port_capacities: Input should be"),
    ("gis_compare_districts", {"districts": [{"district": "Pune"}, {"district": "Agra"}], "weights": {"SECRET": "x"}}, "weights: Input should be"),
    ("gis_optimize_hub_locations", {"SECRET": 1}, "Unknown arguments; this tool takes: candidate_pools"),
    ("gis_rank_districts", {"metric": "port_drive_time_hours", "SECRET": 1}, "Unknown arguments; this tool takes: limit"),
])
def test_hints_and_the_log_never_repeat_what_was_sent(name, arguments, expected, caplog):
    """Neither the values nor names of fields and ports that the caller made up."""
    result = call(name, arguments)
    assert result["isError"] is True and expected in result["content"][1]["text"]
    assert "SECRET" not in json.dumps(result) + caplog.text and name in caplog.text


@pytest.mark.parametrize("name, arguments", [
    ("gis_get_district_scorecard", {"district_name_or_code": "SECRET"}),
    ("gis_calculate_intermodal_freight_cost", {"origin_district": "SECRET"}),
    ("gis_plan_highway_route", {"origin": {"type": "place", "query": "SECRET"}, "destination": PUNE}),
])
def test_failed_lookups_do_not_log_the_query_in_a_traceback(name, arguments, caplog):
    result = call(name, arguments)
    assert result["isError"] is True and name in caplog.text
    assert "SECRET" not in json.dumps(result) + caplog.text
    assert not any(record.exc_info for record in caplog.records if record.name == "mcp_server.server")


@pytest.mark.parametrize("name,handler,arguments,read", [
    ("gis_plot_route_map", "tool_plot_route_map", {"origin": PUNE, "destination": PUNE, "include_tolls": "false"}, {"include_tolls": False}),
    ("gis_route_toll_plazas", "tool_route_toll_plazas", {"origin": PUNE, "destination": PUNE, "buffer_m": "200"}, {"buffer_m": 200.0}),
    ("gis_optimize_hub_locations", "tool_optimize_hub_locations", {"num_hubs": "2", "fixed_hubs": None}, {"num_hubs": 2}),
])
def test_a_tool_gets_its_arguments_as_they_were_read(name, handler, arguments, read, monkeypatch):
    """"false" passed the check as false, and the tool then took the text for true."""
    from mcp_server import server

    seen = {}
    monkeypatch.setattr(server, handler, lambda **given: seen.update(given) or {}, raising=False)
    assert payload(call(name, arguments)) == {} and seen == {**arguments, **read}


@pytest.mark.parametrize("name,arguments,code,why", [
    ("gis_calculate_intermodal_freight_cost", {"origin_district": "South Andamans"}, "invalid_request", "is an island with no contiguous highway"),
    ("gis_calculate_intermodal_freight_cost", {"origin_district": "Indore", "payload_tons": 1e308}, "invalid_request", "exceeds numerical range"),
    ("gis_calculate_intermodal_freight_cost", {"origin_district": "Indore", "origin_state": "Gujarat"}, "invalid_request", "Conflicting supplied"),
    ("gis_get_port_options", {"district": "Indore", "state": "Gujarat"}, "invalid_location", "that belong together"),
])
def test_a_refusal_says_why(store, name, arguments, code, why):
    result = call(name, arguments)
    assert json.loads(result["content"][0]["text"])["code"] == code and why in result["content"][1]["text"]
    assert "Indore" not in json.dumps(result) and "Gujarat" not in json.dumps(result)


@pytest.mark.parametrize("name,field", [("gis_calculate_intermodal_freight_cost", "origin_district"), ("gis_get_port_options", "district"),
                                        ("gis_get_district_scorecard", "district_name_or_code")])
def test_two_districts_with_one_name_are_both_offered(store, name, field):
    """Bilaspur is a district of Chhattisgarh and one of Himachal Pradesh, 1,000 km apart."""
    refused = json.loads(call(name, {field: "Bilaspur"})["content"][0]["text"])
    assert refused["code"] == "ambiguous_location"
    assert {(c["state"], c["district_code"]) for c in refused["candidates"]} == {("Chhattisgarh", 375), ("Himachal Pradesh", 15)}


def test_a_comparison_stays_small_enough_for_one_answer(store):
    """Clients cut off or refuse an answer above about 25,000 tokens; 50 districts with every figure had 150,000."""
    from server.models.insight_vocabulary import DEFAULT_COMPARISON_WEIGHTS, metric_registry

    districts, every = [{"district_code": c} for c in range(490, 540)], list(metric_registry())
    refused = call("gis_compare_districts", {"districts": districts, "metrics": every[:len(DEFAULT_COMPARISON_WEIGHTS) + 1]})
    assert refused["isError"] is True and "compare fewer districts or name fewer metrics" in refused["content"][1]["text"]
    for arguments in ({"districts": districts}, {"districts": districts[:5], "metrics": every}):
        answer = call("gis_compare_districts", arguments)
        assert payload(answer)["cohort_size"] == len(arguments["districts"]) and len(answer["content"][0]["text"]) < 25_000 * 3.3


def test_an_unknown_tool_is_refused_without_its_name():
    answer = rpc("tools/call", {"name": "gis_SECRET", "arguments": {}})
    assert answer["error"]["code"] == -32601 and "SECRET" not in json.dumps(answer)


def test_runtime_errors_carry_safe_hints(store):
    from server.models.insight_vocabulary import NOT_FOUND_NOTE

    mmlp = call("gis_get_facility_catchment", {"facility": "Nagpur", "facility_type": "mmlp", "max_hours": 5})
    assert json.loads(mmlp["content"][0]["text"]) == INVALID
    assert "one of 4, 8, 12 (" in mmlp["content"][1]["text"]
    state = call("gis_rank_districts", {"metric": "population", "state": "Atlantis"})
    assert json.loads(state["content"][0]["text"])["code"] == "location_not_found"
    assert state["content"][1]["text"] == f"Hint: Unknown state or UT. {NOT_FOUND_NOTE}"
    assert "Atlantis" not in json.dumps(state)
    legacy = call("gis_get_district_scorecard", {"district_name_or_code": "Gotham"})
    assert json.loads(legacy["content"][0]["text"])["code"] == "location_not_found"
    assert legacy["content"][1]["text"] == f"Hint: {NOT_FOUND_NOTE}"


# --------------------------------------------------------------------------- #
# Analysis tools on the committed data
# --------------------------------------------------------------------------- #

def test_detour_caveat_thresholds():
    from server.services.logistics_insights import detour_caveat

    assert detour_caveat(545.5, 22.5).startswith("long_detour:")
    assert detour_caveat(20.0, 3.5) is None            # 5.7x, but only 16.5 km longer
    assert detour_caveat(250.0, 100.0) is None         # 2.5x
    assert detour_caveat(None, 10.0) is None and detour_caveat(100.0, 0.0) is None
    assert detour_caveat(float("nan"), 10.0) is None


def test_search_and_locate(store):
    found = payload(call("gis_search_places", {"query": "Gaya"}))
    assert found["results"][0] == {**found["results"][0], "type": "district", "name": "Gaya", "state": "Bihar",
                                   "district_code": 196}
    port = payload(call("gis_search_places", {"query": "INNSA", "place_type": "facility"}))
    assert [r["name"] for r in port["results"]] == ["Jawaharlal Nehru Port (JNPT/Navi Mumbai)"]
    village = call("gis_search_places", {"query": "Kalami", "place_type": "village"})
    assert "needs a state" in village["content"][1]["text"]
    point = payload(call("gis_locate_point", {"latitude": 18.5204, "longitude": 73.8567}))
    assert (point["state"], point["district"], point["district_code"]) == ("Maharashtra", "PUNE", 490)


def test_search_finds_codes_and_aliases(store):
    """The examples in the tool description: LGD and other codes, and facility aliases, not only names."""
    by_code = payload(call("gis_search_places", {"query": "490"}))["results"]
    assert (by_code[0]["type"], by_code[0]["name"], by_code[0]["district_code"]) == ("district", "PUNE", 490)
    assert {"type": "sub_district", "name": "Khetri", "sub_district_code": "490"}.items() <= by_code[1].items()
    carveout = payload(call("gis_search_places", {"query": "05330N001", "place_type": "sub_district"}))["results"]
    assert [r["name"] for r in carveout] == ["ANANTAPUR URBAN"]
    alias = payload(call("gis_search_places", {"query": "Nhava Sheva"}))["results"]
    assert (alias[0]["type"], alias[0]["name"]) == ("port", "Jawaharlal Nehru Port (JNPT/Navi Mumbai)")
    kandla = payload(call("gis_search_places", {"query": "Kandla", "place_type": "facility"}))["results"]
    assert kandla[0]["name"] == "Deendayal Port (Kandla)"
    renamed = payload(call("gis_search_places", {"query": "Gurgaon", "place_type": "district"}))["results"]
    assert [(r["name"], r["district_code"], r["census2011_name"]) for r in renamed] == [("GURUGRAM", 62, "Gurgaon")]
    villages = payload(call("gis_search_places", {"query": "Gaya", "place_type": "village", "state": "Bihar",
                                                  "limit": 1}))["results"]
    code = villages[0]["village_code"]
    same = payload(call("gis_search_places", {"query": code, "place_type": "village", "state": "Bihar"}))["results"]
    assert same[0]["village_code"] == code and same[0]["name"] == villages[0]["name"]


def test_text_inputs_are_capped():
    result = call("gis_search_places", {"query": "x" * 201})
    assert json.loads(result["content"][0]["text"]) == INVALID
    assert result["content"][1]["text"] == "Hint: query violates maxLength 200"


def test_list_facilities_filters(store):
    tolls = payload(call("gis_list_facilities", {"facility_type": "toll_plaza", "state": "Gujarat",
                                                 "category": "48", "limit": 100}))
    assert tolls["returned"] > 0 and all(f["state"] == "Gujarat" for f in tolls["facilities"])
    assert all("48" in f["details"]["nh_number"].replace(" ", "").upper().replace("NH", "").split(";")
               or "48" in f["details"]["nh_number"] for f in tolls["facilities"])
    page = payload(call("gis_list_facilities", {"facility_type": "icd", "limit": 5, "offset": 5}))
    assert page["offset"] == 5 and page["returned"] == 5 and page["truncated"] is True


def test_rank_flags_long_detours(store):
    # Tripura reaches its nearest port (Kolkata) through the Siliguri corridor: a real long detour
    ranked = payload(call("gis_rank_districts", {"metric": "port_drive_time_hours", "state": "Tripura", "limit": 8}))
    assert len(ranked["districts"]) == 8
    assert all(r["caveat"].startswith("long_detour:") for r in ranked["districts"])
    assert any("carry a 'caveat'" in note for note in ranked["notes"])
    # Goa's gap (NH66 over the Zuari bridge has no ref in OSM) was closed in 2.3.0: no caveat any more
    goa = payload(call("gis_rank_districts", {"metric": "port_drive_time_hours", "state": "Goa", "limit": 5}))
    rows = {r["district"]: r for r in goa["districts"]}
    assert set(rows) == {"NORTH GOA", "SOUTH GOA", "KUSHAVATI"}
    assert not any("caveat" in r for r in rows.values())
    assert not any("carry a 'caveat'" in note for note in goa["notes"])


def test_compare_districts_contract(store):
    result = payload(call("gis_compare_districts", {"districts": [
        {"district": "Pune", "state": "Maharashtra"}, {"district_code": 484}, {"district": "West Tripura", "state": "Tripura"}]}))
    assert result["cohort_size"] == 3 and abs(sum(result["weights_used"].values()) - 1) < 1e-9
    assert {d["district"] for d in result["districts"]} == {"PUNE", "NAGPUR", "WEST TRIPURA"}   # 484 is Nagpur in LGD
    assert [d["rank"] for d in result["districts"]] == [1, 2, 3]
    scores = [d["overall_score"] for d in result["districts"]]
    assert scores == sorted(scores, reverse=True) and all(0 <= s <= 100 for s in scores)
    tripura = next(d for d in result["districts"] if d["district"] == "WEST TRIPURA")
    port = next(m for m in tripura["metrics"] if m["metric"] == "port_drive_time_hours")
    assert port["caveat"].startswith("long_detour:")
    duplicate = call("gis_compare_districts", {"districts": [{"district_code": 484}, {"district": "Nagpur"}]})
    assert "listed twice" in duplicate["content"][1]["text"]


def test_port_options_and_catchment(store):
    goa = payload(call("gis_get_port_options", {"district": "North Goa", "state": "Goa"}))
    assert len(goa["major_ports_by_drive_time"]) == 12
    assert goa["nearest_port_any"]["port"] == "Mormugao Port" and "caveat" not in goa["nearest_port_any"]
    assert goa["nearest_port_any"]["road_distance_km"] < 60          # 546 km before the 2.3.0 gap fill
    times = [p["drive_time_hours"] for p in goa["major_ports_by_drive_time"]]
    assert times == sorted(times)
    jnpt = payload(call("gis_get_facility_catchment", {"facility": "INNSA", "max_hours": 6}))
    assert jnpt["facility"] == "Jawaharlal Nehru Port (JNPT/Navi Mumbai)" and not jnpt["truncated"]
    assert all(d["drive_time_hours"] <= 6 for d in jnpt["districts"])
    assert jnpt["population_total"] == sum(d["population"] for d in jnpt["districts"])
    assert jnpt["district_count"] == len(jnpt["districts"]) == sum(s["districts"] for s in jnpt["by_state"])


def test_underserved_villages_counts(store):
    result = payload(call("gis_find_underserved_villages", {"state": "Bihar", "district": "Gaya", "limit": 3}))
    assert result["villages"] == result["villages_with_distance"] > 0
    assert result["share_beyond_threshold_pct"] == round(100 * result["villages_beyond_threshold"]
                                                         / result["villages_with_distance"], 1)
    distances = [v["distance_km"] for v in result["farthest_villages"]]
    assert len(distances) == 3 and distances == sorted(distances, reverse=True) and distances[-1] > 25


def test_state_profile_and_dataset_info(store):
    goa = payload(call("gis_get_state_profile", {"state": "goa"}))
    assert goa["state"] == "Goa" and goa["districts"] == 3
    assert payload(call("gis_get_state_profile", {"state": "Goa"})) == goa
    template = rpc("resources/read", {"uri": "gis4l://states/Goa"})["result"]["contents"][0]
    assert json.loads(template["text"]) == goa
    info = payload(call("gis_get_dataset_info", {"query": "toll"}))
    assert info["returned"] >= 1 and all("license" in d for d in info["datasets"])


def test_nearest_facilities_filter(store):
    result = payload(call("gis_find_nearest_facilities", {"latitude": 18.52, "longitude": 73.86, "top_k": 2,
                                                          "facility_types": ["ports", "toll_plazas"]}))
    assert set(result) == {"ports", "toll_plazas"} and all(len(v) == 2 for v in result.values())


def test_distance_matrix_flags_and_isolates_failures(store):
    result = payload(call("gis_distance_matrix", {
        "origins": [{"type": "district", "district": "West Tripura", "state": "Tripura"},
                    {"type": "coordinate", "latitude": 11.62, "longitude": 92.73}],   # Port Blair: no road route
        "destinations": [{"type": "hub", "hub_type": "port", "code": "INCCU"}]}))
    tripura, island = result["pairs"]
    assert tripura["straight_line_km"] < 400 and tripura["caveat"].startswith("long_detour:")   # via Siliguri
    assert island["error"]["status"] == 422 and "distance_km" not in island
    assert result["nearest_origin_by_destination"][0]["origin"] == tripura["origin"]


def test_route_toll_plazas_are_ordered_and_modelled(store):
    result = payload(call("gis_route_toll_plazas", {
        "origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
        "destination": {"type": "hub", "hub_type": "port", "code": "INNSA"}, "vehicle_type": "MAV_20T"}))
    tolls = result["tolls"]
    along = [p["distance_along_route_km"] for p in tolls["matched_plazas"]]
    assert tolls["matched_plaza_count"] == len(along) >= 1 and along == sorted(along)
    assert all(p["tariff_status"] == "modelled" and p["distance_from_route_m"] <= 200
               for p in tolls["matched_plazas"])
    assert tolls["official_total_inr"] is None
    assert tolls["estimated_total_inr"] == pytest.approx(sum(p["tariff_inr"] for p in tolls["matched_plazas"]))


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #

def test_toll_matching_is_geodesic_and_merges_clusters():
    from server.services.logistics_insights import geodesic_km, match_toll_plazas

    line = [[73.0, 18.0], [73.0, 19.0]]                      # 110.6 km due north
    tolls = pd.DataFrame({
        "toll_id": ["T1", "T2", "T3", "T4"], "osm_node_id": [1, 2, 3, 4], "name": ["A", "A2", "B", "Far"],
        "state": "Maharashtra", "district": "X", "nh_number": "NH48",
        "latitude": [18.2, 18.2045, 18.7, 18.5], "longitude": [73.0005, 72.9990, 73.0, 73.05],
        "source_url": "https://www.openstreetmap.org/node/1",
    })
    matched = match_toll_plazas(line, tolls, buffer_m=200)
    assert [m["toll_plaza_id"] for m in matched] == ["T1", "T3"]     # T2 is 0.5 km further on: same plaza
    assert matched[0]["also_matched"] == ["T2"] and matched[1]["also_matched"] == []
    expected_m = float(geodesic_km(73.0005, 18.2, 73.0, 18.2)) * 1000
    assert matched[0]["distance_from_route_m"] == pytest.approx(expected_m, abs=0.5)
    assert matched[1]["distance_along_route_km"] == pytest.approx(float(geodesic_km(73, 18, 73, 18.7)), abs=0.05)


def test_district_map_helpers():
    from scripts.analyze.plot_districts import class_breaks, legend_decimals

    assert legend_decimals([0.1, 5.3, 33.3], "hours") == 1
    assert legend_decimals([0.04, 0.9], "index 0-1") == 2
    assert legend_decimals([1, 12_345], "persons/km²") == 0
    values = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, np.nan], dtype=float)
    breaks = class_breaks(values)
    assert len(breaks) == 4 and np.all(np.diff(breaks) > 0) and 1 < breaks[0] and breaks[-1] <= 10
    assert class_breaks(np.array([np.nan])).size == 0
    assert class_breaks(np.array([5.0, 5.0, 5.0])).size == 0          # one class when every value is equal


def test_district_map_over_both_transports(store, monkeypatch, tmp_path):
    from server.config import settings
    monkeypatch.setattr(settings, "OUTPUT_PATH", tmp_path)

    hosted = call("gis_plot_district_map", {"metric": "population", "state": "Goa"}, transport="http")
    assert [b["type"] for b in hosted["content"]] == ["text", "image"]
    assert base64.b64decode(hosted["content"][1]["data"]).startswith(b"\x89PNG")
    summary = json.loads(hosted["content"][0]["text"])
    assert summary["districts_mapped"] == 3 and "png_map_path" not in hosted["content"][0]["text"]
    assert not list(tmp_path.rglob("*.png"))                              # hosted maps leave no files

    local = call("gis_plot_district_map", {"metric": "port_drive_time_hours", "state": "Goa"})
    path = Path(json.loads(local["content"][0]["text"])["outputs"]["png_map_path"])
    assert path.is_file() and path.parent == tmp_path / "maps"
    assert [b["type"] for b in local["content"]] == ["text", "image"]
    assert "caveats" not in json.loads(local["content"][0]["text"])           # Goa's gap closed in 2.3.0
    tripura = call("gis_plot_district_map", {"metric": "port_drive_time_hours", "state": "Tripura"})
    assert json.loads(tripura["content"][0]["text"])["caveats"]["long_detour_districts"] == 8
    savings = call("gis_plot_district_map", {"metric": "modal_shift_savings_pct", "state": "Uttar Pradesh"})
    caveats = json.loads(savings["content"][0]["text"])["caveats"]
    assert caveats["unconfirmed_dfc_districts"] == 9 and "long_detour_districts" not in caveats
    assert "New Etawah" in caveats["station_warnings"]["ETAWAH (Uttar Pradesh)"]


def test_village_map_carries_the_boundary_disclaimer():
    from scripts.analyze import plot_villages

    assert "Survey of India" in plot_villages.MAP_FOOTER and "indicative" in plot_villages.MAP_FOOTER
    assert plot_villages.RENDER_LOCK is plot_villages._RENDER_LOCK
