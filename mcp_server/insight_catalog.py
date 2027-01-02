"""
mcp_server/insight_catalog.py
Tool metadata for the analysis tools added in 2.2.0, their argument models,
and display titles for every tool.

Only Pydantic and the fixed vocabulary are imported here, so listing tools
never loads pandas or the data; the work happens in mcp_server/tools.py and
server/services/logistics_insights.py.
"""

from __future__ import annotations

from typing import Any, List, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from server.models.insight_vocabulary import (
    DEFAULT_COMPARISON_WEIGHTS, FACILITY_TYPES, NEAREST_FACILITY_GROUPS, PLACE_TYPES, VILLAGE_FACILITIES, metric_registry,
)
from server.models.phase1 import DistrictComparisonRequest, LocationReference, VehicleType
from server.models.schemas import (
    FIXED_HUBS_HELP, OWN_SITES_HELP, POOLS_HELP, CatchmentMapRequest, CustomHubCandidate, RouteMapRequest,
)

TOOL_TITLES = {
    "gis_get_district_scorecard": "District logistics scorecard",
    "gis_calculate_intermodal_freight_cost": "Freight cost by mode (road, rail, DFC)",
    "gis_find_nearest_facilities": "Nearest facilities to a point",
    "gis_simulate_port_catchment": "Port hinterland simulation",
    "gis_plot_villages_map": "Village access map",
    "gis_plan_highway_route": "Plan a highway route",
    "gis_get_subdistrict_profile": "Sub-district access profile",
    "gis_get_subdistrict_census": "Sub-district Census 2011 figures",
    "gis_get_freight_statistics": "Freight statistics",
    "gis_search_places": "Search places and facilities",
    "gis_locate_point": "Locate a coordinate",
    "gis_list_facilities": "List facilities",
    "gis_get_state_profile": "State profile",
    "gis_rank_districts": "Rank districts by a metric",
    "gis_compare_districts": "Compare districts",
    "gis_get_port_options": "Port options for a district",
    "gis_get_facility_catchment": "Port or MMLP catchment",
    "gis_find_underserved_villages": "Underserved villages",
    "gis_route_toll_plazas": "Toll plazas along a route",
    "gis_distance_matrix": "Drive-time matrix",
    "gis_plot_district_map": "District map of a metric",
    "gis_get_dataset_info": "Dataset sources and licences",
    "gis_optimize_hub_locations": "Optimize logistics hub locations",
    "gis_plot_route_map": "Highway route map (PNG)",
    "gis_plot_catchment_map": "Isochrone or port catchment map (PNG)",
}

# Tools whose arguments are validated by a Pydantic model instead of the scalar checker.
_VEHICLE = {"type": "string", "enum": [v.value for v in VehicleType], "description": "Modelled vehicle class (default: MAV_20T)"}


MOST_COMPARED = 250         # districts x figures: 50 districts with the 5 default figures give about 21,000 tokens, the most that clients take


class CompareDistrictsArgs(DistrictComparisonRequest):
    """gis_compare_districts arguments: the Phase 1 comparison request, unknown keys refused."""
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _fits_one_answer(self) -> "CompareDistrictsArgs":
        if len(self.districts) * len(self.metrics or DEFAULT_COMPARISON_WEIGHTS) > MOST_COMPARED:
            raise ValueError(f"districts times metrics may be at most {MOST_COMPARED}: compare fewer districts or name fewer metrics in one call")
        return self


class RouteTollPlazasArgs(BaseModel):
    """gis_route_toll_plazas arguments."""
    model_config = ConfigDict(extra="forbid")
    origin: LocationReference = Field(..., description="Start: {type: coordinate|district|hub|place, ...}")
    destination: LocationReference = Field(..., description="End: {type: coordinate|district|hub|place, ...}")
    vehicle_type: VehicleType = Field(VehicleType.MAV_20T, description="Modelled vehicle class")
    buffer_m: float = Field(200.0, ge=25, le=500, allow_inf_nan=False,
                            description="Distance from the route within which a toll plaza counts (metres)")


class DistanceMatrixArgs(BaseModel):
    """gis_distance_matrix arguments."""
    model_config = ConfigDict(extra="forbid")
    origins: List[LocationReference] = Field(..., min_length=1, max_length=10,
                                             description="1-10 locations ({type: coordinate|district|hub|place, ...})")
    destinations: List[LocationReference] = Field(..., min_length=1, max_length=10,
                                                  description="1-10 locations ({type: coordinate|district|hub|place, ...})")
    vehicle_type: VehicleType = Field(VehicleType.MAV_20T, description="Modelled vehicle class")


class OptimizeHubLocationsArgs(BaseModel):
    """gis_optimize_hub_locations arguments (always compact: include_assignments=False)."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    num_hubs: int = Field(3, ge=1, le=10, description="Number of hubs to select (1-10)")
    candidate_pools: list[Literal["mmlps", "icds", "ports", "industrial_estates", "industrial_nodes"]] | None = Field(
        None, description=POOLS_HELP)
    custom_candidates: list[CustomHubCandidate] | None = Field(None, description=OWN_SITES_HELP)
    objective: Literal["p_median", "max_coverage"] = Field(
        "p_median",
        description="'p_median' (minimize weighted drive hours, default) or 'max_coverage' (maximize demand within target_hours)",
    )
    target_hours: float = Field(12.0, gt=0.0, le=100.0, description="Drive-time coverage threshold in hours (default: 12)")
    weight_by: Literal["pop_2026_projected", "pop_2011", "uniform"] = Field(
        "pop_2026_projected",
        description="'pop_2026_projected' (default), 'pop_2011', or 'uniform'",
    )
    demand_states: list[str] | None = Field(None, description="Restrict demand districts to these states/UTs")
    candidate_states: list[str] | None = Field(None, description="Restrict candidate hubs to these states/UTs")
    fixed_hubs: list[str] | None = Field(None, description=FIXED_HUBS_HELP)


class RouteMapArgs(RouteMapRequest):
    """gis_plot_route_map arguments."""


class CatchmentMapArgs(CatchmentMapRequest):
    """gis_plot_catchment_map arguments."""


ARGUMENT_MODELS: dict[str, type[BaseModel]] = {
    "gis_compare_districts": CompareDistrictsArgs,
    "gis_route_toll_plazas": RouteTollPlazasArgs,
    "gis_distance_matrix": DistanceMatrixArgs,
    "gis_optimize_hub_locations": OptimizeHubLocationsArgs,
    "gis_plot_route_map": RouteMapArgs,
    "gis_plot_catchment_map": CatchmentMapArgs,
}

LOCATION_HELP = (
    "Locations are objects: {\"type\": \"district\", \"district\": \"Pune\", \"state\": \"Maharashtra\"} "
    "(or \"district_code\": 490), {\"type\": \"hub\", \"hub_type\": \"port\", \"name\": \"JNPT\"} (or \"code\": "
    "\"INNSA\"), {\"type\": \"coordinate\", \"latitude\": 18.52, \"longitude\": 73.86}, or {\"type\": \"place\", "
    "\"query\": \"Chakan MIDC\"} for a named estate, hub, station or town (exact name; a shared name returns the "
    "candidates to choose from)."
)


def _text(description: str, nullable: bool = True) -> dict[str, Any]:
    return {"type": ["string", "null"] if nullable else "string", "maxLength": 200, "description": description}


def _int(low: int, high: int, default: int, what: str) -> dict[str, Any]:
    return {"type": "integer", "minimum": low, "maximum": high, "description": f"{what} (default: {default})"}


def _metric_schema() -> dict[str, Any]:
    return {"type": "string", "enum": list(metric_registry()),
            "description": "Registered metric key, e.g. 'port_drive_time_hours', 'rail_village_share_10km', "
                           "'population'. The resource gis4l://metrics describes each one."}


def _compare_schema() -> dict[str, Any]:
    schema = CompareDistrictsArgs.model_json_schema()
    metrics = schema["properties"]["metrics"]
    for variant in metrics.get("anyOf", [metrics]):
        if variant.get("type") == "array":
            variant["items"] = {"type": "string", "enum": list(metric_registry())}
    schema["properties"]["metrics"]["description"] = (
        "Metric keys to compare (default: port and cargo-terminal drive time, highway access, rail access of "
        "villages, population). See gis4l://metrics.")
    return schema


def insight_tools() -> list[dict[str, Any]]:
    """Metadata (name, title, description, inputSchema) of the 2.2.0 analysis tools."""
    return [
        {
            "name": "gis_search_places",
            "description": "Find Indian states, districts, sub-districts, villages, logistics facilities, railway "
                           "stations or toll plazas by name, part of a name, a district's Census 2011 name ('Gurgaon'), "
                           "an alias ('Nhava Sheva', 'Kandla') or a code (LGD district, sub-district or village "
                           "code, station code, hub code, UN/LOCODE). "
                           "Use it first when a name may be misspelt or ambiguous: results carry the exact names "
                           "and codes the other tools accept. Villages need a state.",
            "inputSchema": {"type": "object", "properties": {
                "query": _text("Name, part of a name or code, e.g. 'Gaya', 'Nhava Sheva', 'Mulshi', '490'. With "
                               "place_type 'district' and a state, leave empty to list the state's districts."),
                "place_type": {"type": "string", "enum": list(PLACE_TYPES),
                               "description": "What to search (default: 'any'; 'village' needs a state)"},
                "state": _text("State or UT to search within, e.g. 'Bihar'"),
                "limit": _int(1, 50, 10, "Maximum results"),
            }},
        },
        {
            "name": "gis_locate_point",
            "description": "Reverse lookup of a latitude/longitude in India: the state, district (with LGD code), "
                           "sub-district and nearest village, on the Survey of India boundaries.",
            "inputSchema": {"type": "object", "properties": {
                "latitude": {"type": "number", "minimum": -90, "maximum": 90, "description": "Latitude, e.g. 18.5204"},
                "longitude": {"type": "number", "minimum": -180, "maximum": 180,
                              "description": "Longitude, e.g. 73.8567"},
            }, "required": ["latitude", "longitude"]},
        },
        {
            "name": "gis_list_facilities",
            "description": "List facilities of one type (ports, ICDs, land-border ICPs, air cargo airports, MMLPs, "
                           "inland waterway terminals, FCI depots, industrial nodes, industrial estates, PM MITRA parks, cold storage, "
                           "e-NAM mandis, Gati Shakti cargo terminals, railway stations, toll plazas), filtered by "
                           "state, text (name, code, town) or category (for toll plazas, the NH number). Returns "
                           "codes, coordinates with their precision, operator and source.",
            "inputSchema": {"type": "object", "properties": {
                "facility_type": {"type": "string", "enum": list(FACILITY_TYPES),
                                  "description": "Facility type, e.g. 'icd', 'mmlp', 'rail_station', 'toll_plaza'"},
                "state": _text("State or UT, e.g. 'Gujarat'"),
                "query": _text("Text in the name, code or town, e.g. 'Dadri', 'INNSA', 'Nagpur'"),
                "category": _text("Category text, e.g. 'NSG2' (stations), 'major_port', '48' (toll plazas on NH48)"),
                "limit": _int(1, 100, 25, "Maximum facilities"),
                "offset": {"type": "integer", "minimum": 0, "maximum": 100000,
                           "description": "Skip this many matches, for paging (default: 0)"},
            }, "required": ["facility_type"]},
        },
        {
            "name": "gis_get_state_profile",
            "description": "Summary of a state or UT: population, districts, facilities by type, village access "
                           "(mean distances weighted by residents, shares of villages), and its best- and worst-connected districts.",
            "inputSchema": {"type": "object", "properties": {
                "state": _text("State or UT, e.g. 'Odisha', 'Jammu and Kashmir'", nullable=False),
            }, "required": ["state"]},
        },
        {
            "name": "gis_rank_districts",
            "description": "Rank districts, nationally or within a state, by one registered metric (drive time "
                           "to a port or cargo terminal, share of villages near a railway station, population, "
                           "...). Values come with national and state percentiles; a road-route value over 3x the "
                           "straight line carries a 'caveat'.",
            "inputSchema": {"type": "object", "properties": {
                "metric": _metric_schema(),
                "state": _text("Limit to one state or UT"),
                "order": {"type": "string", "enum": ["best", "worst"],
                          "description": "'best' (default) or 'worst' first; the metric's direction decides which "
                                         "end is best"},
                "limit": _int(1, 100, 10, "Districts to return"),
            }, "required": ["metric"]},
        },
        {
            "name": "gis_compare_districts",
            "description": "Score and rank 2 to 50 districts on registered metrics with optional weights. Each "
                           "metric's score is the district's national percentile (100 = best in India); the "
                           "overall score is their weighted mean, and each district lists its strengths and gaps. "
                           "Name districts as {\"district\": \"Pune\", \"state\": \"Maharashtra\"} or "
                           "{\"district_code\": 490}.",
            "inputSchema": _compare_schema(),
        },
        {
            "name": "gis_get_port_options",
            "description": "For one district: drive time and road distance to each of the 22 commercial "
                           "ports (the 12 major ports also listed apart), its gravity-model hinterland (primary and secondary port, "
                           "contestability) and the modelled road, rail and DFC freight cost to its target port.",
            "inputSchema": {"type": "object", "properties": {
                "district": _text("District name or LGD code, e.g. 'Nagpur' or '484'", nullable=False),
                "state": _text("State, to disambiguate the district name"),
            }, "required": ["district"]},
        },
        {
            "name": "gis_get_facility_catchment",
            "description": "Districts, and their population, within a drive time of a commercial port (from the "
                           "Stage 4 port matrix) or of an MMLP (from its 4, 8 or 12 hour isochrone).",
            "inputSchema": {"type": "object", "properties": {
                "facility": _text("One of the 22 commercial ports (name, alias or UN/LOCODE, e.g. 'JNPT', 'Mundra', 'INIXY') "
                                  "or an MMLP name",
                                  nullable=False),
                "max_hours": {"type": "number", "exclusiveMinimum": 0, "maximum": 48,
                              "description": "Drive time in hours (MMLPs: 4, 8 or 12)"},
                "facility_type": {"type": "string", "enum": ["port", "mmlp"],
                                  "description": "'port' (one of the 22 commercial ports, default) or 'mmlp'"},
                "limit": _int(1, 200, 50, "Districts to list (totals cover all)"),
            }, "required": ["facility", "max_hours"]},
        },
        {
            "name": "gis_find_underserved_villages",
            "description": "A district's villages farthest from a facility type (railway station, National "
                           "Highway, ICD, port, ...), with the count and share beyond min_distance_km. Distances "
                           "are straight-line geodesic, from the village access tables.",
            "inputSchema": {"type": "object", "properties": {
                "state": _text("State or UT, e.g. 'Bihar'", nullable=False),
                "district": _text("District name, e.g. 'Gaya'", nullable=False),
                "facility": {"type": "string", "enum": list(VILLAGE_FACILITIES),
                             "description": "Facility type (default: 'rail_station'; 'nh' is a National Highway)"},
                "min_distance_km": {"type": "number", "exclusiveMinimum": 0, "maximum": 2000,
                                    "description": "Villages farther than this count as underserved (default: 25)"},
                "limit": _int(1, 100, 20, "Villages to list, farthest first"),
            }, "required": ["state", "district"]},
        },
        {
            "name": "gis_route_toll_plazas",
            "description": "Highway route between two locations plus the OpenStreetMap toll plazas within "
                           "buffer_m of it, in order along the route, each priced at the modelled vehicle-class "
                           "rate (not NHAI tariffs). A list, not a picture: gis_plot_route_map draws the route with its "
                           "plazas. " + LOCATION_HELP,
            "inputSchema": RouteTollPlazasArgs.model_json_schema(),
        },
        {
            "name": "gis_distance_matrix",
            "description": "Modelled highway drive time and road distance for every origin-destination pair (up "
                           "to 10 x 10, at most 50 pairs), with the nearest origin for each destination. Use it "
                           "to pick the closest depot, port or plant. " + LOCATION_HELP,
            "inputSchema": DistanceMatrixArgs.model_json_schema(),
        },
        {
            "name": "gis_plot_district_map",
            "description": "PNG map of one registered metric by district for a state or all India, on the "
                           "Survey of India boundaries (indicative), returned as an image.",
            "inputSchema": {"type": "object", "properties": {
                "metric": _metric_schema(),
                "state": _text("State or UT; omit for all India"),
            }, "required": ["metric"]},
        },
        {
            "name": "gis_get_dataset_info",
            "description": "Catalogue entries for the datasets behind the answers: source, licence, vintage, "
                           "resolution and quality status. Use it to cite sources or check how current data is.",
            "inputSchema": {"type": "object", "properties": {
                "query": _text("Text in the dataset name, description or path, e.g. 'toll', 'census'"),
                "category": _text("Catalogue category, e.g. 'administrative', 'rail', 'logistics_hubs'"),
                "limit": _int(1, 50, 20, "Entries to return"),
            }},
        },
        {
            "name": "gis_optimize_hub_locations",
            "description": "Select 1 to 10 well-placed warehouse or distribution-centre hub locations across India's "
                           "National Highway network using deterministic greedy initialization and Teitz-Bart "
                           "1-swap local search: a good set, not a proven best one. Choose candidate_pools ('mmlps', 'icds', 'ports', "
                           "'industrial_estates', 'industrial_nodes') and/or custom_candidates (your own sites; given "
                           "alone, only they are compared), objective "
                           "('p_median' or 'max_coverage'), weight_by ('pop_2026_projected', 'pop_2011', "
                           "'uniform'), optional state filters, and fixed_hubs. Returns selected hubs, "
                           "network summary metrics, and marginal gain curve (compact: omits per-district rows; "
                           "use REST POST /api/v1/simulate/hub-locations with include_assignments=true for all rows).",
            "inputSchema": _optimize_schema(),
        },
        {
            "name": "gis_plot_route_map",
            "description": "Render a static PNG National Highway route map between two locations with optional "
                           "OpenStreetMap toll plaza (<=1 km) and Dedicated Freight Corridor (DFC) overlays plus "
                           "a Survey of India indicative-boundary context inset. Returns summary metadata and "
                           "an inline PNG image (<1 MB). " + LOCATION_HELP,
            "inputSchema": RouteMapArgs.model_json_schema(),
        },
        {
            "name": "gis_plot_catchment_map",
            "description": "Render a static PNG catchment map on Survey of India indicative boundaries: either "
                           "mode='isochrone' (nested 4/8/12/24 h drive-time bands for any of the 22 commercial "
                           "ports or 4/8/12 h for 20 MMLPs, areas in ESRI:102028) or mode='hinterland' (live Huff gravity "
                           "port-catchment & contestability map for 22 commercial or 12 major ports, optionally "
                           "zoomed to a state). Returns summary metadata and an inline PNG image (<1 MB).",
            "inputSchema": CatchmentMapArgs.model_json_schema(),
        },
    ]


def _optimize_schema() -> dict[str, Any]:
    schema = OptimizeHubLocationsArgs.model_json_schema()
    schema["properties"]["candidate_pools"] = {
        "anyOf": [
            {
                "type": "array",
                "items": {"type": "string", "enum": ["mmlps", "icds", "ports", "industrial_estates", "industrial_nodes"]},
                "uniqueItems": True,
            },
            {"type": "null"},
        ],
        "default": None,
        "description": POOLS_HELP,
    }
    schema["properties"]["objective"] = {
        "type": "string",
        "enum": ["p_median", "max_coverage"],
        "default": "p_median",
        "description": "'p_median' (minimize weighted drive hours, default) or 'max_coverage' (maximize demand within target_hours)",
    }
    schema["properties"]["weight_by"] = {
        "type": "string",
        "enum": ["pop_2026_projected", "pop_2011", "uniform"],
        "default": "pop_2026_projected",
        "description": "'pop_2026_projected' (default), 'pop_2011', or 'uniform'",
    }
    return schema


INSIGHT_HANDLERS = {
    "gis_search_places": "tool_search_places",
    "gis_locate_point": "tool_locate_point",
    "gis_list_facilities": "tool_list_facilities",
    "gis_get_state_profile": "tool_get_state_profile",
    "gis_rank_districts": "tool_rank_districts",
    "gis_compare_districts": "tool_compare_districts",
    "gis_get_port_options": "tool_get_port_options",
    "gis_get_facility_catchment": "tool_get_facility_catchment",
    "gis_find_underserved_villages": "tool_find_underserved_villages",
    "gis_route_toll_plazas": "tool_route_toll_plazas",
    "gis_distance_matrix": "tool_distance_matrix",
    "gis_plot_district_map": "tool_plot_district_map",
    "gis_get_dataset_info": "tool_get_dataset_info",
    "gis_optimize_hub_locations": "tool_optimize_hub_locations",
    "gis_plot_route_map": "tool_plot_route_map",
    "gis_plot_catchment_map": "tool_plot_catchment_map",
}

NEAREST_FACILITY_TYPES_SCHEMA = {
    "type": "array", "items": {"type": "string", "enum": list(NEAREST_FACILITY_GROUPS)}, "minItems": 1,
    "uniqueItems": True,
    "description": "Only these result groups, e.g. [\"ports\", \"icds\"] (default: all)",
}
