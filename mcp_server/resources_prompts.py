"""
mcp_server/resources_prompts.py
MCP server instructions, resources and prompts.

Listing is free: nothing here loads data until a resource is read. Resources
give an assistant the reference material it should cite (metric definitions,
limitations, sources and licences, versions); prompts are ready-made
workflows that clients show as commands.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote

SERVER_INSTRUCTIONS = """\
GISIndia4Logistics answers logistics questions about India from curated national data: Survey of India \
boundaries (36 states/UTs, 780 districts, 6,636 sub-districts, 658,248 villages), ports, ICDs, MMLPs, cargo \
terminals, railway stations and toll plazas, the National Highway network, Census 2011 population, and \
precomputed access, port-hinterland and freight-mode models.
- Resolve places first: gis_search_places gives exact names and LGD codes; gis_locate_point turns a coordinate \
into a district.
- Districts: gis_get_district_scorecard, gis_get_port_options, gis_rank_districts, gis_compare_districts and \
gis_plot_district_map (metric keys are in the resource gis4l://metrics).
- Routes: gis_plan_highway_route, gis_route_toll_plazas, gis_distance_matrix. Times are modelled National \
Highway times without congestion; tolls are modelled rates, not NHAI tariffs.
- Say what a number is: straight-line or modelled road distance, Census 2011 basis, uncalibrated gravity model. \
Repeat any 'caveat' a result carries.
- Boundaries follow the Survey of India depiction of India and are indicative. Road and toll data are \
© OpenStreetMap contributors (ODbL); gis_get_dataset_info gives every dataset's source and licence."""

LIMITATIONS_MD = """\
# Limitations of GISIndia4Logistics answers

## Distances and routes
- Village and facility distances are straight-line (WGS84 geodesic) unless a tool says "road" or "drive time".
- Road distances and drive times come from a strategic National Highway graph (OpenStreetMap, class speeds, \
no congestion, no turn restrictions, no port gates or border waits). They are not navigation.
- A modelled route more than 3x the straight line (and over 100 km longer) carries a `caveat`: hills, water, \
the Siliguri corridor, or a road missing from the strategic highway graph. Treat those figures as indicative.
- Island districts (Andaman and Nicobar, Lakshadweep) have no mainland road routes.

## Tolls and costs
- Route toll plazas are OpenStreetMap toll points near the modelled route, priced at a modelled per-plaza \
vehicle-class rate. They are not NHAI or FASTag tariffs.
- Freight costs by mode use illustrative parameters you can override; they are not tariffs or quotations.

## Models
- Port hinterlands use an uncalibrated Huff gravity model (alpha 0.85, beta 1.65 by default).
- Isochrones are approximate coverage of the highway graph.
- Population is Census 2011 allocated to current districts; state totals are conserved, but that is not accuracy \
for districts formed after 2011.

## Data
- Boundaries: Survey of India, indicative; not an authoritative depiction of India's boundaries.
- Railway station base: DataMeet (2016), no declared licence; station categories from a community source.
- Some facility coordinates are town or city approximations: check `coord_precision`.
"""

STATIC_RESOURCES = [
    {"uri": "gis4l://metrics", "name": "metrics", "title": "District metric registry",
     "description": "Every metric key accepted by gis_rank_districts, gis_compare_districts and "
                    "gis_plot_district_map, with unit, direction, source column and method.",
     "mimeType": "application/json"},
    {"uri": "gis4l://limitations", "name": "limitations", "title": "Limitations",
     "description": "What the answers are and are not: straight-line vs modelled distances, tolls, models, data.",
     "mimeType": "text/markdown"},
    {"uri": "gis4l://catalog", "name": "catalog", "title": "Dataset catalogue",
     "description": "All datasets with category, path, source, licence, vintage and quality status.",
     "mimeType": "application/json"},
    {"uri": "gis4l://licence", "name": "licence", "title": "Data licences and attribution",
     "description": "Licence classes, required attribution and the datasets under each licence.",
     "mimeType": "text/markdown"},
    {"uri": "gis4l://version", "name": "version", "title": "Versions",
     "description": "Server package version, data version and the Stage 4 model run behind the answers.",
     "mimeType": "application/json"},
]
RESOURCE_TEMPLATES = [
    {"uriTemplate": "gis4l://states/{state}", "name": "state-profile", "title": "State profile",
     "description": "The gis_get_state_profile summary of a state or UT, e.g. gis4l://states/Gujarat.",
     "mimeType": "application/json"},
]


class ResourceNotFound(KeyError):
    """No resource has this URI."""


def _data_dir() -> Path:
    from mcp_server.tools import _tools_data_dir
    return _tools_data_dir()


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, allow_nan=False, ensure_ascii=False)


def _metrics_text() -> str:
    from server.models.insight_vocabulary import DEFAULT_COMPARISON_WEIGHTS, metric_registry
    return _json({
        "metrics": list(metric_registry().values()),
        "default_comparison_weights": DEFAULT_COMPARISON_WEIGHTS,
        "notes": ["direction says which end is better; percentiles and scores are direction-adjusted (100 best).",
                  "Drive times and road distances are modelled National Highway routes (Stage 4)."],
    })


def _catalog_rows() -> list[dict[str, Any]]:
    from server.services.logistics_insights import catalog_entries
    return catalog_entries(_data_dir())


def _catalog_text() -> str:
    rows = _catalog_rows()
    fields = ("name", "category", "path", "provider", "license", "vintage", "quality_status")
    return _json({
        "datasets": [{k: row[k] for k in fields if row.get(k) not in (None, "")} for row in rows],
        "count": len(rows),
        "notes": ["gis_get_dataset_info gives the full entry (source URL, resolution, quality notes)."
                  if rows else "catalog.yaml is not available in this installation."],
    })


def _licence_text() -> str:
    lines = [
        "# Data licences and attribution", "",
        "Code is MIT. Each dataset keeps its publisher's terms; there is no single data licence.", "",
        "Required attribution in answers and maps:",
        "- Boundaries: Survey of India (indicative; not an authoritative depiction of India's boundaries); "
        "LGD codes from lgdirectory.gov.in.",
        "- Roads, National Highway network and toll plazas: © OpenStreetMap contributors (ODbL).",
        "- Census 2011: Office of the Registrar General of India (GODL-India).",
        "- Facilities: the source URL on each row (gis_list_facilities).", "",
    ]
    rows = _catalog_rows()
    if rows:
        groups: dict[str, list[str]] = {}
        for row in rows:
            groups.setdefault(str(row.get("license") or "not stated"), []).append(str(row.get("name")))
        lines.append("## Datasets by licence")
        for licence, names in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
            lines.append(f"- **{licence}** ({len(names)}): " + "; ".join(names))
    licence_file = _data_dir().resolve().parent / "DATA_LICENSE.md"
    if licence_file.is_file():
        lines += ["", "Full terms: DATA_LICENSE.md in the GISIndia4Logistics repository."]
    return "\n".join(lines) + "\n"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _version_text() -> str:
    from gisindia4logistics import __version__
    data_dir = _data_dir()
    manifest = _read_json(data_dir / "version_manifest.json")
    producer = _read_json(data_dir / "analysis" / "producer_manifest.json")
    return _json({
        "server_version": __version__,
        "data_version": manifest.get("data_version"),
        "data_manifest_generated_at_utc": manifest.get("generated_at_utc"),
        "stage4_run_id": producer.get("run_id"),
        "model_version": manifest.get("model_version"),
    })


def _limitations_text() -> str:
    producer = _read_json(_data_dir() / "analysis" / "producer_limitations.json")
    extra = producer.get("limitations") or []
    if not extra:
        return LIMITATIONS_MD
    return LIMITATIONS_MD + "\n## Stage 4 model run (" + str(producer.get("run_id")) + ")\n" + "".join(
        f"- {item}\n" for item in extra)


def _state_profile_text(state: str) -> str:
    from mcp_server.tools import tool_get_state_profile
    return _json(tool_get_state_profile(state))


_STATIC_READERS = {
    "gis4l://metrics": _metrics_text,
    "gis4l://limitations": _limitations_text,
    "gis4l://catalog": _catalog_text,
    "gis4l://licence": _licence_text,
    "gis4l://version": _version_text,
}


def read_resource(uri: str) -> dict[str, Any]:
    """The resources/read result for a URI; ResourceNotFound when there is none."""
    if uri in _STATIC_READERS:
        meta = next(r for r in STATIC_RESOURCES if r["uri"] == uri)
        return {"contents": [{"uri": uri, "mimeType": meta["mimeType"], "text": _STATIC_READERS[uri]()}]}
    prefix = "gis4l://states/"
    if uri.startswith(prefix) and len(uri) > len(prefix) and "/" not in uri[len(prefix):]:
        return {"contents": [{"uri": uri, "mimeType": "application/json",
                              "text": _state_profile_text(unquote(uri[len(prefix):]))}]}
    raise ResourceNotFound(uri)


# --------------------------------------------------------------------------- #
# Prompts
# --------------------------------------------------------------------------- #

_FOCUS_WEIGHTS = {
    "ports": {"port_drive_time_hours": 0.5, "freight_terminal_drive_time_hours": 0.2,
              "highway_access_distance_km": 0.2, "population": 0.1},
    "rail": {"freight_terminal_drive_time_hours": 0.4, "rail_village_share_10km": 0.4, "port_drive_time_hours": 0.2},
    "highways": {"highway_access_distance_km": 0.4, "highway_village_share_10km": 0.3, "port_drive_time_hours": 0.3},
}
_VILLAGE_MAP_METRIC = {
    "rail_station": "dist_rail_station_km", "nh": "dist_nh_km", "icd": "dist_icd_km",
    "freight_terminal": "dist_freight_terminal_km", "port": "dist_port_km", "air_cargo": "dist_air_cargo_km",
    "mmlp": "dist_mmlp_km", "toll_plaza": "dist_toll_plaza_km",
}
_CLOSING = ("Give units, say whether each distance is straight-line or a modelled road route, repeat any "
            "'caveat' a result carries, and end with a one-line source note (Survey of India boundaries, "
            "indicative; OpenStreetMap road data, ODbL).")

PROMPTS = [
    {"name": "district_logistics_brief", "title": "District logistics brief",
     "description": "A one-page logistics brief for a district: access, ports and freight mode, gaps.",
     "arguments": [{"name": "district", "description": "District name or LGD code, e.g. 'Nagpur'", "required": True},
                   {"name": "state", "description": "State, if the name is ambiguous", "required": False}]},
    {"name": "port_selection", "title": "Choose an export port",
     "description": "Compare the major ports for a district by drive time, hinterland and freight cost by mode.",
     "arguments": [{"name": "district", "description": "Origin district, e.g. 'Ludhiana'", "required": True},
                   {"name": "state", "description": "State, if the name is ambiguous", "required": False},
                   {"name": "cargo", "description": "Cargo, e.g. 'containers' or 'bulk'", "required": False}]},
    {"name": "compare_districts", "title": "Compare districts as logistics locations",
     "description": "Score and rank candidate districts, with strengths and gaps.",
     "arguments": [{"name": "districts", "description": "Comma-separated, e.g. 'Pune, Nagpur, Indore (Madhya "
                                                         "Pradesh)'", "required": True},
                   {"name": "focus", "description": "'balanced' (default), 'ports', 'rail' or 'highways'",
                    "required": False}]},
    {"name": "underserved_villages", "title": "Villages far from a facility",
     "description": "Villages of a district far from a railway station (or another facility), with a map.",
     "arguments": [{"name": "state", "description": "State, e.g. 'Bihar'", "required": True},
                   {"name": "district", "description": "District, e.g. 'Gaya'", "required": True},
                   {"name": "facility", "description": "rail_station (default), nh, icd, freight_terminal, port, "
                                                       "air_cargo, mmlp, toll_plaza, ...", "required": False}]},
    {"name": "route_check", "title": "Route, time and tolls",
     "description": "Distance, drive time and the toll plazas along a highway route.",
     "arguments": [{"name": "origin", "description": "Start: district, facility or 'lat,lon'", "required": True},
                   {"name": "destination", "description": "End: district, facility or 'lat,lon'", "required": True},
                   {"name": "vehicle_type", "description": "LMV, LCV, 2_AXLE_TRUCK, MAV_20T (default) or "
                                                           "7_AXLE_OVERSIZED", "required": False}]},
]


class PromptError(ValueError):
    """Unknown prompt or missing argument (JSON-RPC invalid params)."""


def _place(district: str, state: str | None) -> str:
    return f"{district} ({state})" if state else district


def _prompt_text(name: str, args: dict[str, str]) -> str:
    if name == "district_logistics_brief":
        place = _place(args["district"], args.get("state"))
        return (f"Write a one-page logistics brief for the district {place}, using the gisindia4logistics tools. "
                "If the name could be ambiguous, resolve it with gis_search_places. Then call "
                "gis_get_district_scorecard, gis_get_port_options, gis_rank_districts (metric "
                "'port_drive_time_hours', limited to its state, to place it among its neighbours) and "
                "gis_find_underserved_villages (facility 'rail_station'). Structure: three-line summary; "
                "connectivity (highway, rail, cargo terminals); ports and freight mode; gaps; data notes. " + _CLOSING)
    if name == "port_selection":
        place = _place(args["district"], args.get("state"))
        cargo = f" for {args['cargo']}" if args.get("cargo") else ""
        return (f"Recommend export ports{cargo} for {place}. Call gis_get_port_options, then "
                "gis_calculate_intermodal_freight_cost for the two or three best ports. Compare drive time, road "
                "distance, hinterland probability and cost per tonne by road, rail and DFC in one table; recommend "
                "a primary and an alternative port and say what would change the choice. Freight costs use "
                "illustrative parameters and the hinterland model is uncalibrated. " + _CLOSING)
    if name == "compare_districts":
        names = [part.strip() for part in args["districts"].split(",") if part.strip()]
        focus = (args.get("focus") or "balanced").strip().lower()
        weights = _FOCUS_WEIGHTS.get(focus)
        weighting = (f" Use metrics and weights {json.dumps(weights)}." if weights
                     else " Use the default metrics and weights.")
        return (f"Compare these districts as logistics locations: {'; '.join(names)}. Resolve unclear names with "
                "gis_search_places, then call gis_compare_districts once with all of them, each as "
                "{\"district\": ..., \"state\": ...}." + weighting + " Show a ranked table (overall score and "
                "each metric's value and score), then strengths and gaps per district. Scores are national "
                "percentiles (100 = best in India). " + _CLOSING)
    if name == "underserved_villages":
        facility = (args.get("facility") or "rail_station").strip()
        map_metric = _VILLAGE_MAP_METRIC.get(facility)
        mapping = (f" Then call gis_plot_villages_map with metric '{map_metric}' and output_format 'png'."
                   if map_metric else "")
        return (f"Find the villages of {args['district']}, {args['state']} that are far from the nearest "
                f"'{facility}'. Call gis_find_underserved_villages (facility '{facility}', min_distance_km 25)."
                + mapping + " Report how many villages and what share lie beyond 25 km, list the ten farthest "
                "with their distances, and say where in the district a new facility would shorten the most "
                "distances, without claiming a site is feasible. Distances are straight-line. " + _CLOSING)
    if name == "route_check":
        vehicle = (args.get("vehicle_type") or "MAV_20T").strip()
        return (f"Check the highway route from {args['origin']} to {args['destination']} for vehicle class "
                f"{vehicle}. Resolve both ends with gis_search_places (or use coordinates), then call "
                "gis_route_toll_plazas with location objects and this vehicle_type. Report distance, drive time, "
                "the toll plazas in order with the modelled total, and compare it with the distance-based "
                "estimate. Tolls are modelled rates, not NHAI tariffs; times exclude congestion. " + _CLOSING)
    raise PromptError("Unknown prompt; see prompts/list")


def get_prompt(name: Any, arguments: Any) -> dict[str, Any]:
    """The prompts/get result; PromptError for an unknown prompt or a missing required argument."""
    meta = next((p for p in PROMPTS if p["name"] == name), None)
    if meta is None:
        raise PromptError("Unknown prompt; see prompts/list")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict) or not all(isinstance(v, str) for v in arguments.values()):
        raise PromptError("Prompt arguments must be an object of strings")
    known = {a["name"] for a in meta["arguments"]}
    unknown = set(arguments) - known
    if unknown:
        raise PromptError(f"Unknown arguments; this prompt takes: {', '.join(sorted(known))}")
    missing = [a["name"] for a in meta["arguments"] if a["required"] and not arguments.get(a["name"], "").strip()]
    if missing:
        raise PromptError(f"Missing arguments: {', '.join(missing)}")
    args = {k: v.strip() for k, v in arguments.items() if v.strip()}
    return {"description": meta["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": _prompt_text(name, args)}}]}
