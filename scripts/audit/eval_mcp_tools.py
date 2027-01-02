"""eval_mcp_tools.py — Does an assistant pick the right MCP tool, and are the answers a sensible size?

One question per tool (25) plus six whose tool repeats, written the way a user would ask
them, each with the tool(s) that answer it and a canonical call. Three splits: ``tuning``,
a deterministic ``heldout`` sampled from the national tables with entities disjoint from the
tuning set, and ``neighbours``, where tools close in purpose compete and the question does
not use their words. Three steps:

    python scripts/audit/eval_mcp_tools.py payloads --split heldout
    python scripts/audit/eval_mcp_tools.py prompt --split heldout > p.md
    python scripts/audit/eval_mcp_tools.py score answers.json --split heldout

answers.json is a list of {"id": ..., "tool": ..., "arguments": {...}} (the first call the
assistant would make for each question). `anthropic --model <id>` produces it through the
Messages API when ANTHROPIC_API_KEY is set (tools passed as tools, tool_choice "any").
Reports are printed as Markdown; docs/review/mcp_tool_eval_2026-12.md records a run.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import random
import sys
import time

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mcp_server.server import handle_rpc_request  # noqa: E402
from server.models.insight_vocabulary import metric_registry  # noqa: E402

# Approximate tokens per byte of JSON text (measured on these answers: ~3.3 bytes per token).
BYTES_PER_TOKEN = 3.3
LARGE_TOKENS = 10_000  # flag answers above this many tokens

CASES = [
    dict(id="rank", query="Which districts of Maharashtra have the worst rail access for their villages?",
         expect=["gis_rank_districts"],
         args={"metric": "rail_village_share_10km", "state": "Maharashtra", "order": "worst", "limit": 10}),
    dict(id="locate", query="I have a site at 26.85, 80.95. Which district and sub-district is that in?",
         expect=["gis_locate_point"], args={"latitude": 26.85, "longitude": 80.95}),
    dict(id="nearest", query="What are the closest ICDs and ports to a plant at 22.57 N, 88.36 E?",
         expect=["gis_find_nearest_facilities"],
         args={"latitude": 22.57, "longitude": 88.36, "facility_types": ["icds", "ports"]}),
    dict(id="list", query="List all the multimodal logistics parks in Assam.",
         expect=["gis_list_facilities"], args={"facility_type": "mmlp", "state": "Assam"}),
    dict(id="search", query="Is Nhava Sheva the same port as JNPT? What is its code?",
         expect=["gis_search_places"], args={"query": "Nhava Sheva"}),
    dict(id="tolls", query="Which toll plazas would a truck pass driving from Ludhiana to JNPT, and what would they cost?",
         expect=["gis_route_toll_plazas"],
         args={"origin": {"type": "district", "district": "Ludhiana", "state": "Punjab"},
               "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"}, "vehicle_type": "MAV_20T"}),
    dict(id="plan", query="Plan the highway route from Nagpur district to Hyderabad district, with the route geometry.",
         expect=["gis_plan_highway_route"],
         args={"origin": {"type": "district", "district": "Nagpur", "state": "Maharashtra"},
               "destination": {"type": "district", "district": "Hyderabad", "state": "Telangana"},
               "geometry_detail": "simplified"}),
    dict(id="matrix", query="We have warehouses in Pune, Nashik and Ahmednagar. Which is closest by road to Mundra and to JNPT?",
         expect=["gis_distance_matrix"],
         args={"origins": [{"type": "district", "district": d, "state": "Maharashtra"}
                           for d in ("Pune", "Nashik", "Ahmednagar")],
               "destinations": [{"type": "hub", "hub_type": "port", "name": n} for n in ("Mundra", "JNPT")]}),
    dict(id="quick_toll", query="Rough highway distance and toll count between 28.61, 77.21 and 19.07, 72.88?",
         expect=["gis_plan_highway_route", "gis_route_toll_plazas"],
         args={"origin": {"type": "coordinate", "latitude": 28.61, "longitude": 77.21},
               "destination": {"type": "coordinate", "latitude": 19.07, "longitude": 72.88}}),
    dict(id="catchment", query="Which districts are within 6 hours' drive of Paradip port, and how many people live there?",
         expect=["gis_get_facility_catchment"], args={"facility": "Paradip", "max_hours": 6}),
    dict(id="port_options", query="Which port should an exporter in Indore use?",
         expect=["gis_get_port_options"], args={"district": "Indore", "state": "Madhya Pradesh"}),
    dict(id="compare", query="Compare Ludhiana, Kanpur Nagar and Surat as locations for a distribution centre.",
         expect=["gis_compare_districts"],
         args={"districts": [{"district": "Ludhiana", "state": "Punjab"},
                             {"district": "Kanpur Nagar", "state": "Uttar Pradesh"},
                             {"district": "Surat", "state": "Gujarat"}]}),
    dict(id="underserved", query="Which villages in Sirohi district are farthest from a railway station?",
         expect=["gis_find_underserved_villages"],
         args={"state": "Rajasthan", "district": "Sirohi", "facility": "rail_station"}),
    dict(id="census", query="What were the population and literacy of Haveli taluka, Pune, in the 2011 Census?",
         expect=["gis_get_subdistrict_census"], args={"state": "Maharashtra", "district": "Pune", "sub_district": "Haveli"}),
    dict(id="freight", query="How much cargo did Paradip port handle in 2023-24?",
         expect=["gis_get_freight_statistics"], args={"series": "port", "fy": "2023-24", "entity_code": "INPRT"}),
    dict(id="dataset", query="Where does your toll plaza data come from, and under what licence?",
         expect=["gis_get_dataset_info"], args={"query": "toll"}),
    dict(id="state", query="Give me an overview of Odisha's logistics connectivity.",
         expect=["gis_get_state_profile"], args={"state": "Odisha"}),
    dict(id="district_map", query="Show me a map of India's districts by drive time to the nearest port.",
         expect=["gis_plot_district_map"], args={"metric": "port_drive_time_hours"}),
    dict(id="village_map", query="Map the villages of Kutch coloured by distance to the nearest port.",
         expect=["gis_plot_villages_map"],
         args={"state": "Gujarat", "district": "Kachchh", "metric": "dist_port_km", "output_format": "png"}),
    dict(id="gravity", query="If Paradip's capacity doubled, how would the major ports' hinterland shares change?",
         expect=["gis_simulate_port_catchment"], args={"custom_port_capacities": {"Paradip": 400}}),
    dict(id="scorecard", query="Give me a logistics scorecard for Gurgaon.",
         expect=["gis_get_district_scorecard", "gis_search_places"],
         args={"district_name_or_code": "Gurugram", "state": "Haryana"}),
    dict(id="subdistrict", query="How well connected to highways and railways is Shirpur sub-district in Dhule?",
         expect=["gis_get_subdistrict_profile"], args={"state": "Maharashtra", "district": "Dhule", "sub_district": "Shirpur"}),
    dict(id="cost", query="What would it cost to move 500 tonnes from Ludhiana to Kandla port by road, rail and the DFC?",
         expect=["gis_calculate_intermodal_freight_cost"],
         args={"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Kandla", "payload_tons": 500}),
    # Second questions for some tools, so a tool cannot be picked by elimination.
    dict(id="nearest_station", query="What is the nearest railway station and Gati Shakti cargo terminal to 19.99, 73.79?",
         expect=["gis_find_nearest_facilities"],
         args={"latitude": 19.99, "longitude": 73.79, "facility_types": ["rail_stations", "freight_terminals"]}),
    dict(id="rank_expressway", query="Which 10 districts in India are farthest by road from an expressway?",
         expect=["gis_rank_districts"], args={"metric": "expressway_drive_time_hours", "order": "worst", "limit": 10}),
    dict(id="lgd_code", query="What is the LGD code of Prayagraj district?",
         expect=["gis_search_places"], args={"query": "Prayagraj", "place_type": "district"}),
    dict(id="drive_time", query="How long does a truck take to drive from Pune to Nagpur?",
         expect=["gis_plan_highway_route", "gis_distance_matrix", "gis_route_toll_plazas"],
         args={"origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
               "destination": {"type": "district", "district": "Nagpur", "state": "Maharashtra"}}),
    dict(id="stations", query="List the NSG-2 railway stations in Bihar.",
         expect=["gis_list_facilities"], args={"facility_type": "rail_station", "state": "Bihar", "category": "NSG2"}),
    dict(id="optimize_hubs", query="Pick the best 3 MMLP or ICD locations to serve India's 2026 population by highway.",
         expect=["gis_optimize_hub_locations"], args={"num_hubs": 3, "candidate_pools": ["mmlps", "icds"], "objective": "p_median"}),
    dict(id="route_map", query="Draw a map of the highway route from Pune to JNPT with toll plazas and DFC lines.",
         expect=["gis_plot_route_map"],
         args={"origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
               "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"}}),
    dict(id="catchment_map", query="Show me a drive-time isochrone map for Mundra port.",
         expect=["gis_plot_catchment_map"], args={"mode": "isochrone", "hub_name": "Mundra"}),
]

# Choosing sites, drawing a route and drawing a catchment (3.2.0) against the older tools closest to them.
NEIGHBOUR_CASES = [
    dict(id="open_parks", query="We want to start with four distribution centres in logistics parks. Which parks should we take so "
                                "that as many people in India as possible are within 8 hours by truck?",
         expect=["gis_optimize_hub_locations"],
         args={"num_hubs": 4, "candidate_pools": ["mmlps"], "objective": "max_coverage", "target_hours": 8}),
    dict(id="add_depots", query="We already have a depot at Dadri ICD. Which two other container depots would shorten the average "
                                "drive to our customers across India the most?",
         expect=["gis_optimize_hub_locations", "gis_search_places", "gis_list_facilities"],
         args={"num_hubs": 3, "candidate_pools": ["icds"], "fixed_hubs": ["Dadri ICD"]}),
    dict(id="own_sites", query="We can rent land at Hosur (12.74, 77.83), Sriperumbudur (12.97, 79.95) or Hubballi (15.36, 75.12). "
                               "Which of the three is best placed to serve Karnataka and Tamil Nadu?",
         expect=["gis_optimize_hub_locations"],
         args={"num_hubs": 1, "candidate_pools": [], "demand_states": ["Karnataka", "Tamil Nadu"],
               "custom_candidates": [{"name": "Hosur", "latitude": 12.74, "longitude": 77.83},
                                     {"name": "Sriperumbudur", "latitude": 12.97, "longitude": 79.95},
                                     {"name": "Hubballi", "latitude": 15.36, "longitude": 75.12}]}),
    dict(id="district_choice", query="Krishnagiri, Kolar or Tumakuru: which of these districts has the best road and rail connections?",
         expect=["gis_compare_districts"],
         args={"districts": [{"district": "Krishnagiri", "state": "Tamil Nadu"}, {"district": "Kolar", "state": "Karnataka"},
                             {"district": "Tumakuru", "state": "Karnataka"}]}),
    dict(id="reach_map", query="Show me on a map how far a truck gets from the Nagpur logistics park within a day.",
         expect=["gis_plot_catchment_map"], args={"mode": "isochrone", "hub_name": "Nagpur MMLP"}),
    dict(id="reach_list", query="Which districts can we serve within 8 hours from the Nagpur logistics park? I need the names for a "
                                "spreadsheet.",
         expect=["gis_get_facility_catchment"], args={"facility": "Nagpur MMLP", "facility_type": "mmlp", "max_hours": 8}),
    dict(id="port_areas_map", query="Make a map of which port the different parts of Madhya Pradesh would ship through.",
         expect=["gis_plot_catchment_map"], args={"mode": "hinterland", "state": "Madhya Pradesh"}),
    dict(id="port_areas_what_if", query="Draw how the ports' areas would shift if Visakhapatnam could handle 200 million tonnes a year.",
         expect=["gis_plot_catchment_map"], args={"mode": "hinterland", "custom_port_capacities": {"Visakhapatnam": 200}}),
    dict(id="port_share", query="According to your model, which port gets most of Kanpur's export cargo, and which comes second?",
         expect=["gis_get_port_options"], args={"district": "Kanpur Nagar", "state": "Uttar Pradesh"}),
    dict(id="shaded_map", query="Shade the districts of Bihar by the drive to the nearest cargo terminal.",
         expect=["gis_plot_district_map"], args={"state": "Bihar", "metric": "freight_terminal_drive_time_hours"}),
    dict(id="road_picture", query="I need a picture for a presentation: the roads our trucks take from Surat to Nhava Sheva.",
         expect=["gis_plot_route_map"],
         args={"origin": {"type": "district", "district": "Surat", "state": "Gujarat"},
               "destination": {"type": "hub", "hub_type": "port", "name": "Nhava Sheva"}}),
    dict(id="road_booths", query="Draw the way from Ludhiana to Kandla and mark the toll booths on it.",
         expect=["gis_plot_route_map"],
         args={"origin": {"type": "district", "district": "Ludhiana", "state": "Punjab"},
               "destination": {"type": "hub", "hub_type": "port", "name": "Kandla"}}),
    dict(id="road_numbers", query="What distance and driving time should I plan for from Surat to Nhava Sheva? Numbers are enough.",
         expect=["gis_plan_highway_route", "gis_distance_matrix", "gis_route_toll_plazas"],
         args={"origin": {"type": "district", "district": "Surat", "state": "Gujarat"},
               "destination": {"type": "hub", "hub_type": "port", "name": "Nhava Sheva"}}),
    dict(id="greener", query="Is it greener to send 400 tonnes from Ludhiana to Mundra by train than by truck, and by how much?",
         expect=["gis_calculate_intermodal_freight_cost"],
         args={"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Mundra", "payload_tons": 400}),
]

DEFAULT_HELDOUT_SEED = 202612
SPLITS = ("tuning", "heldout", "neighbours")

# Entities already used in CASES so held-out questions avoid overlapping them.
_TUNING_DISTRICTS = {
    "PUNE", "NAGPUR", "HYDERABAD", "NASHIK", "AHILYANAGAR", "AHMEDNAGAR",
    "LUDHIANA", "INDORE", "KANPUR NAGAR", "SURAT", "SIROHI", "LEH LADAKH",
    "KANNIYAKUMARI", "KACHCHH", "GURUGRAM", "DHULE", "PRAYAGRAJ", "GAYA",
}
_TUNING_STATES = {"MAHARASHTRA", "ASSAM", "RAJASTHAN", "ODISHA", "BIHAR", "HARYANA", "PUNJAB", "GUJARAT"}
_TUNING_PORTS = {"INPRT", "INNSA", "INMUN", "INIXY"}


def build_heldout_cases(seed: int = DEFAULT_HELDOUT_SEED) -> list[dict]:
    """Deterministically sample a held-out question set over all tools, disjoint from tuning CASES."""
    rng = random.Random(seed)
    data_dir = ROOT / "data"

    travel = pd.read_csv(data_dir / "analysis" / "nh_district_travel_time_summary.csv")
    access = pd.read_csv(data_dir / "analysis" / "india_district_access_summary.csv")
    access = access[access["district"] != "__STATE__"]
    mainland = travel[
        (travel["is_island"] == False)  # noqa: E712
        & travel["district_code"].notna()
        & ~travel["district"].str.upper().isin(_TUNING_DISTRICTS)
    ].merge(
        access[["state", "district_code", "villages"]],
        on=["state", "district_code"],
        how="inner",
    )
    mainland = mainland[mainland["villages"] > 20].sort_values(["state", "district_code"]).reset_index(drop=True)
    # Exclude districts whose name appears in multiple states so unscoped lookups remain unambiguous.
    name_counts = travel["district"].str.upper().value_counts()
    unique_mainland = mainland[mainland["district"].str.upper().map(name_counts) == 1].reset_index(drop=True)

    d_rows = unique_mainland.iloc[rng.sample(range(len(unique_mainland)), 12)].to_dict("records")
    d_rank, d_score, d_port, d_under, d_vmap, d_cost = d_rows[0], d_rows[1], d_rows[2], d_rows[3], d_rows[4], d_rows[5]
    d_o1, d_o2, d_d1, d_c1, d_c2, d_c3 = d_rows[6], d_rows[7], d_rows[8], d_rows[9], d_rows[10], d_rows[11]

    # Disjoint state for state profile / district ranking / facility listing
    all_states = sorted(s for s in access["state"].dropna().unique() if s.upper() not in _TUNING_STATES)
    state_pick = rng.choice(all_states)

    # Disjoint major port for catchment / gravity / freight / distance matrix
    ports = pd.read_csv(data_dir / "logistics_hubs" / "ports.csv")
    major_ports = ports[
        (ports["hub_type"] == "major_port")
        & ~ports["unlocode"].isin(_TUNING_PORTS)
    ].sort_values("hub_code").to_dict("records")
    port_catch, port_cost, port_freight = rng.sample(major_ports, 3)

    # Disjoint MMLP / ICD for list_facilities & nearest point lookup
    icds = pd.read_csv(data_dir / "logistics_hubs" / "icds.csv")
    icds = icds[icds["state"].str.upper() != "ASSAM"].sort_values("hub_code").to_dict("records")
    icd_pick = rng.choice(icds)
    icd_state = icd_pick["state"]

    # Disjoint district centroid coords for locate / nearest / quick_toll
    import geopandas as gpd
    d_gdf = gpd.read_parquet(data_dir / "administrative" / "india_districts_lgd.parquet",
                             columns=["state", "district", "district_code", "geometry"])
    pts = d_gdf.geometry.representative_point()
    d_gdf["lat"] = pts.y.round(4)
    d_gdf["lon"] = pts.x.round(4)
    pts_df = d_gdf[d_gdf["district_code"].isin([d_o1["district_code"], d_d1["district_code"], d_score["district_code"]])]
    pt_map = {int(r["district_code"]): (float(r["lat"]), float(r["lon"])) for _, r in pts_df.iterrows()}
    loc_lat, loc_lon = pt_map[int(d_score["district_code"])]
    q_o_lat, q_o_lon = pt_map[int(d_o1["district_code"])]
    q_d_lat, q_d_lon = pt_map[int(d_d1["district_code"])]

    # Disjoint subdistrict for profile (from india_subdistrict_access.csv)
    sub_acc = pd.read_csv(data_dir / "analysis" / "india_subdistrict_access.csv", dtype={"sub_district_code": "string"})
    sub_acc = sub_acc[
        sub_acc["sub_district_code"].notna()
        & ~sub_acc["district"].str.upper().isin(_TUNING_DISTRICTS)
        & (sub_acc["sub_district"].str.upper() != "SHIRPUR")
    ]
    sub_counts = sub_acc.groupby(["state", "district"])["sub_district"].transform("count")
    sub_pool = sub_acc[sub_counts >= 1].sort_values(["state", "district", "sub_district_code"]).reset_index(drop=True)
    sub_prof = sub_pool.iloc[rng.randrange(len(sub_pool))]

    # Disjoint subdistrict for census (from census2011_subdistrict_key_indicators.csv)
    sub_cen = pd.read_csv(data_dir / "demographic" / "census2011_subdistrict_key_indicators.csv")
    sub_cen = sub_cen[
        (~sub_cen["is_non_subdistrict_area"])
        & (sub_cen["sub_district"].str.upper() != "HAVELI")
        & ~sub_cen["district"].str.upper().isin(_TUNING_DISTRICTS)
    ]
    cen_dup = sub_cen.duplicated(["state", "district", "sub_district"], keep=False)
    cen_pool = sub_cen[~cen_dup].sort_values(["state", "district", "sub_district"]).reset_index(drop=True)
    cen_row = cen_pool.iloc[rng.randrange(len(cen_pool))]

    # Dataset info keyword disjoint from "toll"
    dataset_topic = rng.choice(["rail", "waterway", "airport", "freight"])

    return [
        dict(id="heldout_rank",
             query=f"Which districts in {state_pick} have the best highway access for their villages?",
             expect=["gis_rank_districts"],
             args={"metric": "highway_village_share_10km", "state": state_pick, "order": "best", "limit": 10}),
        dict(id="heldout_locate",
             query=f"Which district and sub-district contain the coordinates {loc_lat}, {loc_lon}?",
             expect=["gis_locate_point"],
             args={"latitude": loc_lat, "longitude": loc_lon}),
        dict(id="heldout_nearest",
             query=f"Find the nearest ICDs and MMLPs to {q_o_lat} N, {q_o_lon} E.",
             expect=["gis_find_nearest_facilities"],
             args={"latitude": q_o_lat, "longitude": q_o_lon, "facility_types": ["icds", "mmlps"]}),
        dict(id="heldout_list",
             query=f"List all ICDs / CFSs located in {icd_state}.",
             expect=["gis_list_facilities"],
             args={"facility_type": "icd", "state": icd_state}),
        dict(id="heldout_search",
             query=f"What is the LGD code and location of {d_rank['district']} district in {d_rank['state']}?",
             expect=["gis_search_places"],
             args={"query": str(d_rank["district"]), "place_type": "district", "state": str(d_rank["state"])}),
        dict(id="heldout_tolls",
             query=(f"Which toll plazas lie on the highway route from {d_o1['district']} ({d_o1['state']}) "
                    f"to {d_d1['district']} ({d_d1['state']}), and what is the modelled toll cost?"),
             expect=["gis_route_toll_plazas"],
             args={"origin": {"type": "district", "district": str(d_o1["district"]), "state": str(d_o1["state"])},
                   "destination": {"type": "district", "district": str(d_d1["district"]), "state": str(d_d1["state"])},
                   "vehicle_type": "MAV_20T"}),
        dict(id="heldout_plan",
             query=(f"Plan the National Highway route from {d_o2['district']} ({d_o2['state']}) "
                    f"to {d_d1['district']} ({d_d1['state']}) including route geometry."),
             expect=["gis_plan_highway_route"],
             args={"origin": {"type": "district", "district": str(d_o2["district"]), "state": str(d_o2["state"])},
                   "destination": {"type": "district", "district": str(d_d1["district"]), "state": str(d_d1["state"])},
                   "include_route_geometry": True}),
        dict(id="heldout_matrix",
             query=(f"Compare highway distances and drive times from {d_o1['district']} and {d_o2['district']} "
                    f"to {port_catch['name']} and {port_cost['name']}."),
             expect=["gis_distance_matrix"],
             args={"origins": [
                       {"type": "district", "district": str(d_o1["district"]), "state": str(d_o1["state"])},
                       {"type": "district", "district": str(d_o2["district"]), "state": str(d_o2["state"])},
                   ],
                   "destinations": [
                       {"type": "hub", "hub_type": "port", "code": str(port_catch["unlocode"])},
                       {"type": "hub", "hub_type": "port", "code": str(port_cost["unlocode"])},
                   ]}),
        dict(id="heldout_quick_toll",
             query=f"Quick highway distance, drive time and toll estimate from {q_o_lat}, {q_o_lon} to {q_d_lat}, {q_d_lon}?",
             expect=["gis_plan_highway_route", "gis_route_toll_plazas"],
             args={"origin": {"type": "coordinate", "latitude": q_o_lat, "longitude": q_o_lon},
                   "destination": {"type": "coordinate", "latitude": q_d_lat, "longitude": q_d_lon}}),
        dict(id="heldout_catchment",
             query=f"Which districts are within 8 hours' drive of {port_catch['name']}, and what population do they cover?",
             expect=["gis_get_facility_catchment"],
             args={"facility": str(port_catch["unlocode"]), "max_hours": 8}),
        dict(id="heldout_port_options",
             query=f"Which major ports serve {d_port['district']} district in {d_port['state']}?",
             expect=["gis_get_port_options"],
             args={"district": str(d_port["district"]), "state": str(d_port["state"])}),
        dict(id="heldout_compare",
             query=f"Compare {d_c1['district']}, {d_c2['district']} and {d_c3['district']} for logistics connectivity.",
             expect=["gis_compare_districts"],
             args={"districts": [
                       {"district": str(d_c1["district"]), "state": str(d_c1["state"])},
                       {"district": str(d_c2["district"]), "state": str(d_c2["state"])},
                       {"district": str(d_c3["district"]), "state": str(d_c3["state"])},
                   ]}),
        dict(id="heldout_underserved",
             query=f"Which villages in {d_under['district']} ({d_under['state']}) are farthest from a National Highway?",
             expect=["gis_find_underserved_villages"],
             args={"state": str(d_under["state"]), "district": str(d_under["district"]), "facility": "nh", "min_distance_km": 5.0}),
        dict(id="heldout_census",
             query=f"What was the 2011 Census population and worker count of {cen_row['sub_district']} sub-district in {cen_row['district']}, {cen_row['state']}?",
             expect=["gis_get_subdistrict_census"],
             args={"state": str(cen_row["state"]), "district": str(cen_row["district"]), "sub_district": str(cen_row["sub_district"])}),
        dict(id="heldout_freight",
             query=f"How much cargo did {port_freight['name']} handle in 2022-23?",
             expect=["gis_get_freight_statistics"],
             args={"series": "port", "fy": "2022-23", "entity_code": str(port_freight["unlocode"])}),
        dict(id="heldout_dataset",
             query=f"What datasets cover {dataset_topic} in this catalog, including licence and vintage?",
             expect=["gis_get_dataset_info"],
             args={"query": dataset_topic}),
        dict(id="heldout_state",
             query=f"Summarise {state_pick}'s freight and rural connectivity profile.",
             expect=["gis_get_state_profile"],
             args={"state": state_pick}),
        dict(id="heldout_district_map",
             query="Draw a national district choropleth map of drive time to the nearest ICD.",
             expect=["gis_plot_district_map"],
             args={"metric": "icd_drive_time_hours"}),
        dict(id="heldout_village_map",
             query=f"Plot the villages of {d_vmap['district']} in {d_vmap['state']} coloured by distance to the nearest highway.",
             expect=["gis_plot_villages_map"],
             args={"state": str(d_vmap["state"]), "district": str(d_vmap["district"]),
                   "metric": "dist_nh_km", "output_format": "png"}),
        dict(id="heldout_gravity",
             query=f"If {port_cost['name']} increased its capacity to 250 MT, how would port hinterlands shift?",
             expect=["gis_simulate_port_catchment"],
             args={"custom_port_capacities": {str(port_cost["unlocode"]): 250}}),
        dict(id="heldout_scorecard",
             query=f"Give me the logistics scorecard for {d_score['district']} in {d_score['state']}.",
             expect=["gis_get_district_scorecard"],
             args={"district_name_or_code": str(d_score["district"]), "state": str(d_score["state"])}),
        dict(id="heldout_subdistrict",
             query=f"How far is {sub_prof['sub_district']} sub-district in {sub_prof['district']} ({sub_prof['state']}) from rail and ports?",
             expect=["gis_get_subdistrict_profile"],
             args={"state": str(sub_prof["state"]), "district": str(sub_prof["district"]), "sub_district": str(sub_prof["sub_district"])}),
        dict(id="heldout_cost",
             query=f"Calculate road vs rail vs DFC freight cost for 300 tonnes from {d_cost['district']} ({d_cost['state']}) to {port_cost['name']}.",
             expect=["gis_calculate_intermodal_freight_cost"],
             args={"origin_district": str(d_cost["district"]), "origin_state": str(d_cost["state"]),
                   "target_port": str(port_cost["name"]), "payload_tons": 300}),
        dict(id="heldout_optimize_hubs",
             query=f"Pick the 2 best MMLPs or ICDs to serve {state_pick} by highway drive time.",
             expect=["gis_optimize_hub_locations"],
             args={"num_hubs": 2, "demand_states": [state_pick], "candidate_pools": ["mmlps", "icds"],
                   "objective": "max_coverage", "target_hours": 12.0}),
        dict(id="heldout_route_map",
             query=f"Render a route map from {d_o1['district']} ({d_o1['state']}) to {port_catch['name']} showing toll plazas.",
             expect=["gis_plot_route_map"],
             args={"origin": {"type": "district", "district": str(d_o1["district"]), "state": str(d_o1["state"])},
                   "destination": {"type": "hub", "hub_type": "port", "code": str(port_catch["unlocode"])}}),
        dict(id="heldout_catchment_map",
             query=f"Plot the drive-time isochrone catchment map for {port_cost['name']}.",
             expect=["gis_plot_catchment_map"],
             args={"mode": "isochrone", "hub_name": str(port_cost["unlocode"])}),
    ]

# The widest calls the schemas allow, for the payload ceiling.
WIDE_CALLS = [
    ("gis_list_facilities", {"facility_type": "rail_station", "limit": 100}),
    ("gis_rank_districts", {"metric": "port_drive_time_hours", "limit": 100}),
    ("gis_compare_districts", {"districts": [{"district_code": c} for c in range(490, 540)]}),
    ("gis_compare_districts", {"districts": [{"district_code": c} for c in range(490, 495)], "metrics": list(metric_registry())}),
    ("gis_get_facility_catchment", {"facility": "JNPT", "max_hours": 48, "limit": 200}),
    ("gis_find_underserved_villages", {"state": "Uttar Pradesh", "district": "Prayagraj", "limit": 100}),
    ("gis_get_freight_statistics", {"limit": 200}),
    ("gis_get_subdistrict_profile", {"state": "Uttar Pradesh", "limit": 100}),
    ("gis_get_subdistrict_census", {"state": "Uttar Pradesh", "limit": 100}),
    ("gis_find_nearest_facilities", {"latitude": 18.52, "longitude": 73.86, "top_k": 10}),
    ("gis_plan_highway_route", {"origin": {"type": "district", "district": "Leh", "state": "Ladakh"},
                                "destination": {"type": "district", "district": "Kanniyakumari", "state": "Tamil Nadu"},
                                "include_route_geometry": True, "geometry_detail": "full"}),
    ("gis_route_toll_plazas", {"origin": {"type": "district", "district": "Leh", "state": "Ladakh"},
                               "destination": {"type": "district", "district": "Kanniyakumari", "state": "Tamil Nadu"}}),
    ("gis_distance_matrix", {"origins": [{"type": "district", "district_code": c} for c in range(490, 500)],
                             "destinations": [{"type": "hub", "hub_type": "port", "name": n}
                                              for n in ("JNPT", "Mundra", "Kandla", "Chennai", "Paradip")]}),
    ("gis_simulate_port_catchment", {}),
    ("gis_get_dataset_info", {"limit": 50}),
]


def rpc(method: str, params: dict | None = None) -> dict:
    return handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def catalogue() -> tuple[str, list[dict]]:
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "eval", "version": "1"}})["result"]
    return init.get("instructions", ""), rpc("tools/list")["result"]["tools"]


def call(tool: str, arguments: dict) -> dict:
    """Run one call; size of the text and image parts, error flag and hint, seconds."""
    start = time.perf_counter()
    response = rpc("tools/call", {"name": tool, "arguments": arguments})
    seconds = time.perf_counter() - start
    if "error" in response:
        return dict(ok=False, text_bytes=0, image_bytes=0, seconds=seconds, error=response["error"]["message"])
    result = response["result"]
    texts = [part.get("text", "") for part in result["content"] if part["type"] == "text"]
    text = "".join(texts)
    image = sum(len(part.get("data", "")) for part in result["content"] if part["type"] == "image")
    error = None
    if result.get("isError"):  # the error contract, then an optional "Hint: ..." part
        error = texts[-1] if len(texts) > 1 else json.loads(texts[0]).get("message", texts[0][:200])
    elif tool == "gis_distance_matrix":   # a pair that failed does not fail the call
        error = next((pair["error"]["message"] for pair in json.loads(texts[0]).get("pairs", []) if "error" in pair), None)
    return dict(ok=not result.get("isError") and error is None, text_bytes=len(text.encode()), image_bytes=image,
                seconds=seconds, error=error)


def tokens(n_bytes: int) -> int:
    return round(n_bytes / BYTES_PER_TOKEN)


def get_cases(split: str = "tuning", seed: int = DEFAULT_HELDOUT_SEED) -> list[dict]:
    if split == "tuning":
        return list(CASES)
    if split == "heldout":
        return build_heldout_cases(seed=seed)
    if split == "neighbours":
        return list(NEIGHBOUR_CASES)
    raise ValueError(f"Unknown split: {split!r}")


def cmd_payloads(args) -> int:
    cases = get_cases(args.split, args.seed)
    rows = [(f"{c['id']}", c["expect"][0], c["args"]) for c in cases]
    if args.split == "tuning":
        rows += [(f"wide:{name.removeprefix('gis_')}", name, args_) for name, args_ in WIDE_CALLS]
    print("| call | tool | ok | text KB | ~tokens | image KB | s |")
    print("|---|---|---|---:|---:|---:|---:|")
    failed = 0
    for label, tool, arguments in rows:
        r = call(tool, arguments)
        failed += not r["ok"]
        flag = " **large**" if tokens(r["text_bytes"]) > LARGE_TOKENS else ""
        status = "yes" if r["ok"] else f"no: {r['error']}"
        print(f"| {label} | {tool} | {status} | {r['text_bytes'] / 1024:.1f} | {tokens(r['text_bytes']):,}{flag} "
              f"| {r['image_bytes'] / 1024:.0f} | {r['seconds']:.1f} |")
    return 1 if failed else 0


def cmd_prompt(args) -> int:
    cases = get_cases(args.split, args.seed)
    instructions, tools = catalogue()
    catalog = [{"name": t["name"], "title": t.get("title"), "description": t["description"],
                "input_schema": t["inputSchema"]} for t in tools]
    print("You are an assistant connected to an MCP server. Its instructions and tools are below; you know "
          "nothing else about it. For each user question, give the FIRST tool call you would make: the tool "
          "name and its arguments as JSON. Treat every question on its own: several may need the same tool and "
          "some tools may fit none. Do not read files or use other tools.\n")
    print("## Server instructions\n\n" + instructions + "\n")
    print("## Tools\n\n```json\n" + json.dumps(catalog, indent=1) + "\n```\n")
    print(f"## Questions ({args.split})\n")
    for c in cases:
        print(f"- {c['id']}: {c['query']}")
    print('\nAnswer with only a JSON list: [{"id": "...", "tool": "...", "arguments": {...}}, ...]')
    return 0


def score(answers: list[dict], cases: list[dict] | None = None) -> int:
    cases = CASES if cases is None else cases
    by_id = {a["id"]: a for a in answers}
    print("| id | expected | picked | right | call ok | ~tokens | note |")
    print("|---|---|---|---|---|---:|---|")
    right = ran = 0
    for c in cases:
        a = by_id.get(c["id"], {})
        tool = a.get("tool", "")
        good = tool in c["expect"]
        right += good
        r = call(tool, a.get("arguments") or {}) if tool else dict(ok=False, text_bytes=0, error="no answer")
        ran += r["ok"]
        note = "" if r["ok"] else (r.get("error") or "")[:140].replace("|", "/")
        print(f"| {c['id']} | {', '.join(t.removeprefix('gis_') for t in c['expect'])} | {tool.removeprefix('gis_')} "
              f"| {'yes' if good else '**no**'} | {'yes' if r['ok'] else 'no'} | {tokens(r['text_bytes']):,} | {note} |")
    print(f"\nRight tool: {right}/{len(cases)}; calls that ran: {ran}/{len(cases)}")
    return 0 if right == len(cases) else 1


def cmd_score(args) -> int:
    cases = get_cases(args.split, args.seed)
    return score(json.loads(pathlib.Path(args.answers).read_text(encoding="utf-8")), cases=cases)


def cmd_anthropic(args) -> int:
    import requests

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
        return 2
    cases = get_cases(args.split, args.seed)
    instructions, tools = catalogue()
    api_tools = [{"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]}
                 for t in tools]
    answers = []
    for c in cases:
        response = requests.post(
            "https://api.anthropic.com/v1/messages", timeout=120,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": args.model, "max_tokens": 1024, "system": instructions, "tools": api_tools,
                  "tool_choice": {"type": "any"}, "messages": [{"role": "user", "content": c["query"]}]})
        response.raise_for_status()
        use = next((b for b in response.json()["content"] if b["type"] == "tool_use"), {})
        answers.append({"id": c["id"], "tool": use.get("name", ""), "arguments": use.get("input", {})})
    if args.save:
        pathlib.Path(args.save).write_text(json.dumps(answers, indent=1), encoding="utf-8")
    return score(answers, cases=cases)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_pay = sub.add_parser("payloads")
    p_pay.add_argument("--split", choices=SPLITS, default="tuning")
    p_pay.add_argument("--seed", type=int, default=DEFAULT_HELDOUT_SEED)
    p_pay.set_defaults(fn=cmd_payloads)

    p_pr = sub.add_parser("prompt")
    p_pr.add_argument("--split", choices=SPLITS, default="tuning")
    p_pr.add_argument("--seed", type=int, default=DEFAULT_HELDOUT_SEED)
    p_pr.set_defaults(fn=cmd_prompt)

    s = sub.add_parser("score")
    s.add_argument("answers")
    s.add_argument("--split", choices=SPLITS, default="tuning")
    s.add_argument("--seed", type=int, default=DEFAULT_HELDOUT_SEED)
    s.set_defaults(fn=cmd_score)

    a = sub.add_parser("anthropic")
    a.add_argument("--model", required=True)
    a.add_argument("--save")
    a.add_argument("--split", choices=SPLITS, default="tuning")
    a.add_argument("--seed", type=int, default=DEFAULT_HELDOUT_SEED)
    a.set_defaults(fn=cmd_anthropic)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # the sheet has a © sign; Windows would write it in its own encoding
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
