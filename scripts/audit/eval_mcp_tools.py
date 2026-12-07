"""eval_mcp_tools.py — Does an assistant pick the right MCP tool, and are the answers a sensible size?

One question per tool (23) plus five whose tool repeats, written the way a user would ask
them, each with the tool(s) that answer it and a canonical call. Three steps:

    python scripts/audit/eval_mcp_tools.py payloads            # run every canonical call plus the
                                                               # widest calls; size of each answer
    python scripts/audit/eval_mcp_tools.py prompt > p.md       # the catalogue and questions, for an
                                                               # assistant that sees nothing else
    python scripts/audit/eval_mcp_tools.py score answers.json  # score its picks and run its calls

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
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mcp_server.server import handle_rpc_request  # noqa: E402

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
               "include_route_geometry": True}),
    dict(id="matrix", query="We have warehouses in Pune, Nashik and Ahmednagar. Which is closest by road to Mundra and to JNPT?",
         expect=["gis_distance_matrix"],
         args={"origins": [{"type": "district", "district": d, "state": "Maharashtra"}
                           for d in ("Pune", "Nashik", "Ahmednagar")],
               "destinations": [{"type": "hub", "hub_type": "port", "name": n} for n in ("Mundra", "JNPT")]}),
    dict(id="quick_toll", query="Rough highway distance and toll count between 28.61, 77.21 and 19.07, 72.88?",
         expect=["gis_highway_route_and_tolls", "gis_route_toll_plazas"],
         args={"origin_lat": 28.61, "origin_lon": 77.21, "dest_lat": 19.07, "dest_lon": 72.88}),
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
]

# The widest calls the schemas allow, for the payload ceiling.
WIDE_CALLS = [
    ("gis_list_facilities", {"facility_type": "rail_station", "limit": 100}),
    ("gis_rank_districts", {"metric": "port_drive_time_hours", "limit": 100}),
    ("gis_compare_districts", {"districts": [{"district_code": c} for c in range(490, 540)]}),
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
    return dict(ok=not result.get("isError"), text_bytes=len(text.encode()), image_bytes=image,
                seconds=seconds, error=error)


def tokens(n_bytes: int) -> int:
    return round(n_bytes / BYTES_PER_TOKEN)


def cmd_payloads(_args) -> int:
    rows = [(f"{c['id']}", c["expect"][0], c["args"]) for c in CASES]
    rows += [(f"wide:{name.removeprefix('gis_')}", name, args) for name, args in WIDE_CALLS]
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


def cmd_prompt(_args) -> int:
    instructions, tools = catalogue()
    catalog = [{"name": t["name"], "title": t.get("title"), "description": t["description"],
                "input_schema": t["inputSchema"]} for t in tools]
    print("You are an assistant connected to an MCP server. Its instructions and tools are below; you know "
          "nothing else about it. For each user question, give the FIRST tool call you would make: the tool "
          "name and its arguments as JSON. Treat every question on its own: several may need the same tool and "
          "some tools may fit none. Do not read files or use other tools.\n")
    print("## Server instructions\n\n" + instructions + "\n")
    print("## Tools\n\n```json\n" + json.dumps(catalog, indent=1) + "\n```\n")
    print("## Questions\n")
    for c in CASES:
        print(f"- {c['id']}: {c['query']}")
    print('\nAnswer with only a JSON list: [{"id": "...", "tool": "...", "arguments": {...}}, ...]')
    return 0


def score(answers: list[dict]) -> int:
    by_id = {a["id"]: a for a in answers}
    print("| id | expected | picked | right | call ok | ~tokens | note |")
    print("|---|---|---|---|---|---:|---|")
    right = ran = 0
    for c in CASES:
        a = by_id.get(c["id"], {})
        tool = a.get("tool", "")
        good = tool in c["expect"]
        right += good
        r = call(tool, a.get("arguments") or {}) if tool else dict(ok=False, text_bytes=0, error="no answer")
        ran += r["ok"]
        note = "" if r["ok"] else (r.get("error") or "")[:140].replace("|", "/")
        print(f"| {c['id']} | {', '.join(t.removeprefix('gis_') for t in c['expect'])} | {tool.removeprefix('gis_')} "
              f"| {'yes' if good else '**no**'} | {'yes' if r['ok'] else 'no'} | {tokens(r['text_bytes']):,} | {note} |")
    print(f"\nRight tool: {right}/{len(CASES)}; calls that ran: {ran}/{len(CASES)}")
    return 0 if right == len(CASES) else 1


def cmd_score(args) -> int:
    return score(json.loads(pathlib.Path(args.answers).read_text()))


def cmd_anthropic(args) -> int:
    import requests

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print("ANTHROPIC_API_KEY is not set", file=sys.stderr)
        return 2
    instructions, tools = catalogue()
    api_tools = [{"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]}
                 for t in tools]
    answers = []
    for c in CASES:
        response = requests.post(
            "https://api.anthropic.com/v1/messages", timeout=120,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": args.model, "max_tokens": 1024, "system": instructions, "tools": api_tools,
                  "tool_choice": {"type": "any"}, "messages": [{"role": "user", "content": c["query"]}]})
        response.raise_for_status()
        use = next((b for b in response.json()["content"] if b["type"] == "tool_use"), {})
        answers.append({"id": c["id"], "tool": use.get("name", ""), "arguments": use.get("input", {})})
    if args.save:
        pathlib.Path(args.save).write_text(json.dumps(answers, indent=1))
    return score(answers)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("payloads").set_defaults(fn=cmd_payloads)
    sub.add_parser("prompt").set_defaults(fn=cmd_prompt)
    s = sub.add_parser("score")
    s.add_argument("answers")
    s.set_defaults(fn=cmd_score)
    a = sub.add_parser("anthropic")
    a.add_argument("--model", required=True)
    a.add_argument("--save")
    a.set_defaults(fn=cmd_anthropic)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
