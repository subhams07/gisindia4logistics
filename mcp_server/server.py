"""
mcp_server/server.py
Model Context Protocol (MCP) stdio server for Antigravity, Codex, and AI assistants.
Exposes GIS4Logistics datasets, routing, and simulation tools via JSON-RPC.
"""

import base64
import functools
import json
import logging
import math
from pathlib import Path
import sys
from contextlib import redirect_stdout
from typing import Any
from pydantic import ValidationError
from mcp_server import resources_prompts
from mcp_server.insight_catalog import (
    ARGUMENT_MODELS, INSIGHT_HANDLERS, NEAREST_FACILITY_TYPES_SCHEMA, TOOL_TITLES, insight_tools,
)
from server.models.insight_vocabulary import input_problems, metric_registry, schema_words
from server.models.phase1 import HighwayRoutePlanRequest
from server.models.schemas import CostParametersOverride, FreightCostSimulationRequest, PortGravitySimulationRequest

LOGGER = logging.getLogger(__name__)
MCP_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}

_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_PLOT_ANNOTATIONS = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

TOOLS_METADATA = [
    {
        "name": "gis_get_district_scorecard",
        "description": "Get a comprehensive logistics and accessibility scorecard for an Indian district (demographics, nearest NH, toll plaza, railway station, ICD, port, MMLP, and village accessibility shares).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "district_name_or_code": {
                    "type": "string",
                    "description": "District name (e.g. 'Pune', 'Indore', 'Ludhiana') or LGD code (e.g. '490' for Pune)"
                }
            },
            "required": ["district_name_or_code"]
        }
    },
    {
        "name": "gis_calculate_intermodal_freight_cost",
        "description": "Compare road, conventional rail and Dedicated Freight Corridor (DFC) costs (INR per tonne and per shipment) and CO2 emissions (co2_kg_per_ton, total_co2_kg, co2_savings_kg_per_ton, co2_savings_total_kg, co2_savings_pct; road and rail factors of NITI Aayog & RMI, June 2021; the DFC factor is an assumption) from a district to any of the 22 commercial ports. Specify a name, alias or UN/LOCODE such as JNPT or Mundra, or omit the port for the shortest modelled drive time. Cost rates and emission factors (road_co2_g_per_tkm, rail_co2_g_per_tkm, dfc_co2_g_per_tkm) can be overridden. DFC pricing requires a nearby corridor station and a Western DFC destination. break_even_distance_km is the first distance where rail or the DFC costs no more than road, or null if none.",
        "inputSchema": {}
    },
    {
        "name": "gis_find_nearest_facilities",
        "description": "Find the nearest logistics facilities to a coordinate in India by straight-line distance. Groups include sea ports, ICDs, MMLPs, air cargo, land-border ICPs, inland waterway terminals, FCI depots, industrial nodes and estates, PM MITRA parks, cold storage, e-NAM mandis, toll plazas, railway stations and Gati Shakti cargo terminals. Use facility_types to select groups.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "latitude": {"type": "number", "minimum": -90, "maximum": 90, "description": "Latitude coordinate (e.g. 18.5204)"},
                "longitude": {"type": "number", "minimum": -180, "maximum": 180, "description": "Longitude coordinate (e.g. 73.8567)"},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 10, "description": "Number of nearest facilities per category (default: 3)"}
            },
            "required": ["latitude", "longitude"]
        }
    },
    {
        "name": "gis_simulate_port_catchment",
        "description": "Simulates national port hinterland market share and captured population using the Huff/Reilly gravity model. Defaults to scope='commercial' (all 22 commercial ports: 12 IPA major + 10 non-major); set scope='major' for the 12 IPA major ports only. Baseline capacities (MT): Paradip 145.38, Deendayal (Kandla) 132.37, JNPT 85.82, Visakhapatnam 81.09, Kolkata incl. Haldia 66.39, Mumbai 67.26, Chennai 51.6, Kamarajar (Ennore) 45.28, New Mangalore 45.71, V.O. Chidambaranar (Tuticorin) 41.4, Cochin 36.32, Mormugao 20.63, Mundra 180, Krishnapatnam 59, Dhamra 43, Gangavaram 37, Hazira 26, Pipavav 12.5, Karaikal 12, Kattupalli 12, Dahej 10.3, Vizhinjam 10.5.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "alpha": {"type": "number", "description": "Port throughput capacity sensitivity exponent (default: 0.85)"},
                "beta": {"type": "number", "description": "Highway drive-time distance decay friction exponent (default: 1.65)"},
                "scope": {
                    "type": "string",
                    "enum": ["commercial", "major"],
                    "description": "Port universe: 'commercial' (all 22 commercial ports: 12 IPA major + 10 non-major, default) or 'major' (12 IPA major ports only)"
                },
                "custom_port_capacities": {
                    "type": "object",
                    "additionalProperties": {"type": "number", "exclusiveMinimum": 0},
                    "description": "Optional capacity overrides in MT keyed by port name, alias or UN/LOCODE, e.g. {\"Paradip\": 290, \"Mundra\": 220, \"JNPT\": 120}; baselines are in the tool description"
                }
            }
        }
    },
    {
        "name": "gis_plot_villages_map",
        "description": "Generates an interactive Leaflet HTML map or high-resolution PNG cartographic map of all villages in an Indian district, color-coded by accessibility metrics (railway, highway, ICD, port, or toll plaza proximity).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {"type": "string", "description": "State name, e.g. 'Haryana', 'Maharashtra'"},
                "district": {"type": "string", "description": "District name, e.g. 'Ambala', 'Pune'"},
                "metric": {
                    "type": "string",
                    "enum": ["dist_rail_station_km", "dist_nh_km", "dist_icd_km", "dist_freight_terminal_km", "dist_port_km", "dist_air_cargo_km", "dist_mmlp_km", "dist_toll_plaza_km"],
                    "description": "Accessibility metric: 'dist_rail_station_km', 'dist_nh_km', 'dist_icd_km', 'dist_freight_terminal_km', 'dist_port_km', 'dist_air_cargo_km', 'dist_mmlp_km', 'dist_toll_plaza_km' (default: 'dist_rail_station_km')"
                },
                "output_format": {
                    "type": "string",
                    "enum": ["html", "png", "both"],
                    "description": "Output format: 'html', 'png', 'both' (default: 'html')"
                }
            },
            "required": ["state", "district"]
        }
    }
]


TOOLS_METADATA.append({
    "name": "gis_plan_highway_route",
    "description": "National Highway route between two places (each a coordinate, district, hub or named place such as an industrial estate): distance, drive time, a toll estimate from the distance (one plaza per 65 km at a modelled vehicle rate, not a FASTag tariff), route quality and provenance. For the toll plazas actually along the route use gis_route_toll_plazas. Not navigation. Set geometry_detail to 'simplified' or 'full' for the route line (at most 1,000 points here).",
    "inputSchema": HighwayRoutePlanRequest.model_json_schema(),
})

TOOLS_METADATA.extend([
    {
        "name": "gis_get_subdistrict_profile",
        "description": "Query sub-district infrastructure access metrics and official LGD sub-district directory linkage across India's 6,636 ABDB sub-districts (preserves alphanumeric carveout codes such as 00285N001). Requires at least one location filter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {"type": ["string", "null"], "description": "State/UT name, e.g. 'Uttarakhand', 'Maharashtra'"},
                "district": {"type": ["string", "null"], "description": "District name (exact or substring), e.g. 'Chamoli', 'Pune'"},
                "sub_district": {"type": ["string", "null"], "description": "Sub-district / taluka name (exact or substring), e.g. 'Ghat', 'Mulshi'"},
                "sub_district_code": {"type": ["string", "null"], "description": "ABDB/LGD sub-district code (e.g. '00285N001', '285')"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Maximum rows to return (default: 25, max: 100)"},
            },
            "anyOf": [
                {"required": ["state"]},
                {"required": ["district"]},
                {"required": ["sub_district"]},
                {"required": ["sub_district_code"]},
            ],
        },
    },
    {
        "name": "gis_get_subdistrict_census",
        "description": "Query Census 2011 sub-district Primary Census Abstract & Table A-01 indicators (population, literacy, workers, area sq. km, villages, towns) from ORGI GODL-India tables. Requires at least one filter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {"type": ["string", "null"], "description": "State/UT name"},
                "district": {"type": ["string", "null"], "description": "Census 2011 district name"},
                "sub_district": {"type": ["string", "null"], "description": "Census 2011 sub-district name"},
                "census_subdistrict_code": {"type": ["string", "null"], "description": "Census 2011 5-digit sub-district code (e.g. '00001')"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Maximum rows to return (default: 25, max: 100)"},
            },
            "anyOf": [
                {"required": ["state"]},
                {"required": ["district"]},
                {"required": ["sub_district"]},
                {"required": ["census_subdistrict_code"]},
            ],
        },
    },
    {
        "name": "gis_get_freight_statistics",
        "description": "Query reconciled annual freight statistics: Indian Railways loading (FY20-FY25), major port throughput (FY20-FY24), and MoRTH road network length indicators.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "series": {
                    "type": "string",
                    "enum": ["all", "rail", "port", "road"],
                    "description": "Freight series filter: 'all', 'rail', 'port', or 'road' (default: 'all')",
                },
                "fy": {"type": ["string", "null"], "description": "Fiscal year filter, e.g. '2024-25', '2023-24'"},
                "entity_code": {"type": ["string", "null"], "description": "'ALL_INDIA' (rail, road), 'ALL_MAJOR_PORTS', or a major port by name, alias or UN/LOCODE ('Paradip', 'INPRT')"},
                "commodity_group": {"type": ["string", "null"], "description": "Commodity or road class filter, e.g. 'coal', 'national_highways', 'all'"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Maximum rows to return (default: 50, max: 200)"},
            },
        },
    },
])


TOOLS_METADATA.extend(insight_tools())
PLOT_TOOLS = frozenset({
    "gis_plot_villages_map",
    "gis_plot_district_map",
    "gis_plot_route_map",
    "gis_plot_catchment_map",
})


def _freight_input_schema() -> dict[str, Any]:
    # Reuse REST field descriptions/constraints, never import the SDK (which
    # eagerly imports plotting). MCP flattens the same economic overrides.
    from server.models.schemas import (
        CostParametersOverride,
        FreightCostSimulationRequest,
    )

    properties = FreightCostSimulationRequest.model_json_schema()["properties"].copy()
    properties.pop("custom_parameters")
    for name, field in CostParametersOverride.model_json_schema()["properties"].items():
        properties[name] = {**field, "default": None}
    return {
        "type": "object", "properties": properties, "additionalProperties": False,
        "anyOf": [{"required": ["origin_district"]}, {"required": ["origin_district_code"]}],
    }


for _tool in TOOLS_METADATA:
    _tool["inputSchema"]["additionalProperties"] = False
    _tool["title"] = TOOL_TITLES[_tool["name"]]
    _tool["annotations"] = dict(_PLOT_ANNOTATIONS if _tool["name"] in PLOT_TOOLS else _READ_ONLY_ANNOTATIONS)
    _tool["annotations"]["title"] = _tool["title"]  # 2025-03-26 clients read the title here
    if _tool["name"] == "gis_calculate_intermodal_freight_cost":
        _tool["inputSchema"] = _freight_input_schema()
    elif _tool["name"] == "gis_get_district_scorecard":
        _tool["inputSchema"]["properties"]["state"] = {
            "type": ["string", "null"], "description": "State to disambiguate district names",
        }
    elif _tool["name"] == "gis_find_nearest_facilities":
        _tool["inputSchema"]["properties"]["facility_types"] = dict(NEAREST_FACILITY_TYPES_SCHEMA)


def _has_filter_value(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val.strip())
    return True


def _refuse_unknown(schema: dict[str, Any], args: dict[str, Any]) -> None:
    if args.keys() - schema["properties"].keys():
        raise ValueError(f"Unknown arguments; this tool takes: {', '.join(sorted(schema['properties']))}")


def _validate_tool_arguments(schema: dict[str, Any], args: dict[str, Any]) -> None:
    """Validate advertised scalar inputs without JSON/Pydantic coercion."""
    properties = schema["properties"]
    missing = set(schema.get("required", [])) - args.keys()
    if missing:
        raise ValueError(f"Missing arguments: {', '.join(sorted(missing))}")
    if "anyOf" in schema and not any(
        all(_has_filter_value(args.get(name)) for name in option["required"])
        for option in schema["anyOf"]
    ):
        options = [" + ".join(option["required"]) for option in schema["anyOf"]]
        raise ValueError(f"One of {', '.join(options)} is required")
    for name, value in args.items():
        field = properties[name]
        variants = field.get("anyOf", [field])
        types = []
        for variant in variants:
            kind = variant.get("type")
            types.extend(kind if isinstance(kind, list) else [kind])
        if type(value) is list and "array" in types:
            # A list of enumerated strings (facility_types); richer arrays use an argument model.
            items = field.get("items", {})
            if not field.get("minItems", 0) <= len(value) <= field.get("maxItems", len(value)):
                raise ValueError(f"{name} must have at least {field.get('minItems', 0)} item(s)")
            if any(type(item) is not str or item not in items.get("enum", [item]) for item in value):
                raise ValueError(f"{name} items must be among {items.get('enum')}")
            if field.get("uniqueItems") and len(set(value)) != len(value):
                raise ValueError(f"{name} items must be unique")
            continue
        if type(value) is dict and "object" in types:
            # A name -> positive number mapping (custom_port_capacities).
            for key, item in value.items():
                if type(key) is not str or type(item) not in (int, float) or not math.isfinite(item) or item <= 0:
                    raise ValueError(f"{name} must map names to finite positive numbers")
            continue
        valid = (
            (value is None and "null" in types)
            or (type(value) is str and "string" in types)
            or (type(value) is int and ("integer" in types or "number" in types))
            or (type(value) is float and "number" in types and math.isfinite(value))
        )
        if not valid:
            raise ValueError(f"{name} must have type {' or '.join(types)}")
        if "enum" in field and value not in field["enum"]:
            raise ValueError(f"{name} must be one of {field['enum']}")
        if value is None:
            continue
        constraints = next((variant for variant in variants if variant.get("type") != "null"), field)
        for key, compare in (
            ("minimum", lambda x, y: x >= y), ("maximum", lambda x, y: x <= y),
            ("exclusiveMinimum", lambda x, y: x > y), ("exclusiveMaximum", lambda x, y: x < y),
        ):
            if key in constraints and not compare(value, constraints[key]):
                raise ValueError(f"{name} violates {key} {constraints[key]}")
        if type(value) is str and len(value) > constraints.get("maxLength", len(value)):
            raise ValueError(f"{name} violates maxLength {constraints['maxLength']}")


@functools.lru_cache(maxsize=1)
def _server_icons() -> list[dict[str, Any]]:
    """The project logo as an inline PNG, for clients that show a server's icon (MCP 2025-11-25 `icons`)."""
    path = Path(__file__).resolve().parents[1] / "server" / "static" / "icon-64.png"
    if not path.is_file():
        return []
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return [{"src": f"data:image/png;base64,{data}", "mimeType": "image/png", "sizes": ["64x64"]}]


def _package_version() -> str:
    """Package version for serverInfo; reads the package __init__ only, never the SDK module."""
    from gisindia4logistics import __version__
    return __version__


_LAZY_TOOL_ATTRS = frozenset({
    "serialize_tool_result",
    "tool_calculate_intermodal_freight_cost",
    "tool_find_nearest_facilities",
    "tool_get_district_scorecard",
    "tool_get_freight_statistics",
    "tool_get_subdistrict_census",
    "tool_get_subdistrict_profile",
    "tool_plan_highway_route",
    "tool_plot_villages_map",
    "tool_simulate_port_catchment",
    *INSIGHT_HANDLERS.values(),
})


def __getattr__(name: str) -> Any:
    if name in _LAZY_TOOL_ATTRS:
        from mcp_server import tools as _tools
        return getattr(_tools, name)
    if name == "DataStore":
        from server.dependencies import DataStore
        return DataStore
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Claude Desktop reportedly rejects a tool result over about 1 MB, and a 300 dpi village map is up to
# ~2 MB as base64. Assistants scale images to about this size anyway.
INLINE_PNG_MAX_PX = 1600


def _inline_png(path: str | Path) -> str:
    """Base64 of a reduced copy of a map PNG (at most 1,600 px, 256 colours); the file is not changed."""
    import io

    from PIL import Image

    with Image.open(path) as source:
        image = source.convert("RGB")
    image.thumbnail((INLINE_PNG_MAX_PX, INLINE_PNG_MAX_PX), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.quantize(256).save(buffer, "PNG", optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _http_map(req_id: Any, tool_name: str, handler, args: dict[str, Any], _tools) -> dict[str, Any]:
    import tempfile

    if tool_name == "gis_plot_villages_map":
        args = {**args, "output_format": args.get("output_format", "png")}  # PNG is the HTTP default
        if args["output_format"] not in HTTP_MAP_FORMATS:
            return _tool_failure(req_id, {
                "status": 422, "code": "invalid_request",
                "message": "The hosted server returns village maps as PNG images only; use output_format 'png'.",
            })
    serialize_fn = globals().get("serialize_tool_result") or _tools.serialize_tool_result
    with tempfile.TemporaryDirectory(prefix="gis4l-map-") as tmp:
        res = handler(**args, output_dir=tmp)
        png_path = (res.get("outputs") or {}).get("png_map_path")
        if not png_path or not Path(png_path).is_file():
            raise RuntimeError("PNG map was not produced")
        image = _inline_png(png_path)
    summary = {key: value for key, value in res.items() if key != "outputs"}
    summary["outputs"] = {"png_map": "inline image (content[1])"}
    return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [
        {"type": "text", "text": json.dumps(serialize_fn(summary), separators=(",", ":"), allow_nan=False)},
        {"type": "image", "data": image, "mimeType": "image/png"},
    ]}}


def _tool_failure(req_id: Any, contract: dict[str, Any], hint: str | None = None) -> dict[str, Any]:
    """An isError result: the fixed error contract first, then (if any) a hint the caller can act on."""
    content = [{"type": "text", "text": json.dumps(contract, allow_nan=False)}]
    if hint:
        content.append({"type": "text", "text": f"Hint: {hint}"})
    return {"jsonrpc": "2.0", "id": req_id, "result": {"isError": True, "content": content}}


def _input_hint(error: Exception, schema: dict[str, Any]) -> str | None:
    """What was wrong with the arguments: field paths and rule text only, never the submitted values."""
    if isinstance(error, ValidationError):
        return input_problems(error, schema_words(schema), limit=4, whole="arguments")
    if isinstance(error, ValueError):  # raised by this module's checks, worded here
        return str(error) or None
    return None


def _runtime_hint(error: Exception) -> str | None:
    """A hint for a failed call: our own analysis messages, or a fixed note on names."""
    from server.models.insight_vocabulary import CHOOSE_NOTE, CONFLICT_NOTE, NOT_FOUND_NOTE, ToolInputError
    from server.services.exceptions import AmbiguousLocationError, InvalidLocationError, LocationNotFoundError, PlaceNotFoundError

    if isinstance(error, PlaceNotFoundError):
        return f"{error} {NOT_FOUND_NOTE}"
    if isinstance(error, ToolInputError):
        return str(error)
    if isinstance(error, AmbiguousLocationError) and error.candidates:
        return CHOOSE_NOTE
    if isinstance(error, (LocationNotFoundError, AmbiguousLocationError)):
        return NOT_FOUND_NOTE
    if isinstance(error, InvalidLocationError):
        return CONFLICT_NOTE
    return None


def _validate_input(tool_name: str, schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Complete input-only validation before any store access or calculation. Returns the arguments to use.

    A request model reads "false" as false and "200" as 200: the tool gets what was read, not what was sent.
    """
    _refuse_unknown(schema, args)
    if tool_name == "gis_plan_highway_route":
        HighwayRoutePlanRequest.model_validate_json(json.dumps(args, allow_nan=False))
        return args                     # the tool reads them with this model again
    if tool_name in ARGUMENT_MODELS:
        args = ARGUMENT_MODELS[tool_name].model_validate_json(json.dumps(args, allow_nan=False)).model_dump(mode="json", exclude_unset=True)
        if set(args.get("metrics") or []) - set(metric_registry()):
            raise ValueError("metrics: unknown metric key; the registered keys are in the resource gis4l://metrics")
        return args
    _validate_tool_arguments(schema, args)
    if tool_name == "gis_calculate_intermodal_freight_cost":
        overrides = {k: v for k, v in args.items() if k in CostParametersOverride.model_fields and v is not None}
        request = {k: v for k, v in args.items() if k in FreightCostSimulationRequest.model_fields}
        request["custom_parameters"] = CostParametersOverride.model_validate(overrides, strict=True) if overrides else None
        FreightCostSimulationRequest.model_validate(request, strict=True)
    elif tool_name == "gis_simulate_port_catchment":
        PortGravitySimulationRequest.model_validate(args, strict=True)
    return args


HTTP_MAP_FORMATS = {"png"}


def handle_rpc_request(req: dict[str, Any], *, transport: str = "stdio") -> dict[str, Any] | None:
    """Answer one JSON-RPC message (None for a notification).

    ``transport="http"`` (the hosted /mcp endpoint) differs in one place: a
    village map is rendered into a temporary directory, returned only as an
    inline PNG, and deleted, so a shared server keeps no files and reveals no
    server paths. HTML maps are refused there; use "png".
    """
    if (
        not isinstance(req, dict)
        or req.get("jsonrpc") != "2.0"
        or not isinstance(req.get("method"), str)
        or ("id" in req and (
            isinstance(req["id"], bool)
            or not isinstance(req["id"], (str, int, float, type(None)))
            or isinstance(req["id"], float) and not math.isfinite(req["id"])      # 1e400
        ))
    ):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    method = req.get("method")
    req_id = req.get("id")

    # Only absence of id denotes a notification; an explicit null id is
    # discouraged by JSON-RPC but still requires a response.
    if "id" not in req:
        if method == "notifications/initialized":
            LOGGER.info("MCP client initialized session")
        return None

    raw_params = req.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32602, "message": "Invalid params: params must be a JSON object"},
        }
    params = raw_params or {}


    if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated_version = (
            requested_version
            if isinstance(requested_version, str) and requested_version in SUPPORTED_PROTOCOL_VERSIONS
            else MCP_PROTOCOL_VERSION
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated_version,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"listChanged": False, "subscribe": False},
                    "prompts": {"listChanged": False},
                },
                "serverInfo": {"name": "gisindia4logistics", "title": "GISIndia4Logistics",
                               "version": _package_version(),
                               **({"icons": icons} if (icons := _server_icons()) else {})},
                "instructions": resources_prompts.SERVER_INSTRUCTIONS,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_METADATA}
        }

    if method in ("resources/list", "resources/templates/list", "resources/read", "prompts/list", "prompts/get"):
        return _resources_and_prompts(req_id, method, params)

    elif method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(args, dict):
            return {
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: arguments must be a JSON object"},
            }

        metadata = next((tool for tool in TOOLS_METADATA if tool["name"] == tool_name), None)
        if metadata is None:
            return {
                "jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": "Tool not found; tools/list gives the names"},
            }
        try:
            args = _validate_input(tool_name, metadata["inputSchema"], args)
        except (ValueError, TypeError, OverflowError, RecursionError) as error:
            hint = _input_hint(error, metadata["inputSchema"])
            LOGGER.warning("MCP tool call with invalid input: %s: %s", tool_name, hint)       # no traceback: it would hold the values
            return _tool_failure(req_id, {
                "status": 422, "code": "invalid_request", "message": "Request input is invalid.",
            }, hint)

        from gisindia4logistics.data_root import DataNotFoundError, data_not_found_contract, require_data_root
        from mcp_server import tools as _tools
        from server.dependencies import DataStore
        from server.services.error_contract import route_error_contract
        from server.services.exceptions import DataIntegrityError

        try:
            if isinstance(_tools.store, _tools._LazyDataStore) and DataStore._instance is None:
                require_data_root()
            handler_names = {
                **INSIGHT_HANDLERS,
                "gis_get_district_scorecard": "tool_get_district_scorecard",
                "gis_calculate_intermodal_freight_cost": "tool_calculate_intermodal_freight_cost",
                "gis_find_nearest_facilities": "tool_find_nearest_facilities",
                "gis_plan_highway_route": "tool_plan_highway_route",
                "gis_simulate_port_catchment": "tool_simulate_port_catchment",
                "gis_plot_villages_map": "tool_plot_villages_map",
                "gis_get_subdistrict_profile": "tool_get_subdistrict_profile",
                "gis_get_subdistrict_census": "tool_get_subdistrict_census",
                "gis_get_freight_statistics": "tool_get_freight_statistics",
            }
            attr_name = handler_names[tool_name]
            handler = globals().get(attr_name) or getattr(_tools, attr_name)
            if transport == "http" and tool_name in PLOT_TOOLS:
                return _http_map(req_id, tool_name, handler, args, _tools)
            res = handler(**args)

            serialize_fn = globals().get("serialize_tool_result") or _tools.serialize_tool_result
            content: list[dict[str, Any]] = [{
                "type": "text",
                "text": json.dumps(serialize_fn(res), separators=(",", ":"), allow_nan=False),
            }]
            if tool_name in PLOT_TOOLS:
                png_path = (res.get("outputs") or {}).get("png_map_path")
                if png_path and Path(png_path).is_file():
                    content.append({
                        "type": "image",
                        "data": _inline_png(png_path),
                        "mimeType": "image/png",
                    })

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": content},
            }
        except Exception as e:
            # Service exceptions and their causes can contain names, coordinates and request values.
            LOGGER.warning("MCP tool call failed: %s (%s)", tool_name, type(e).__name__)
            if isinstance(e, DataNotFoundError):
                return _tool_failure(req_id, data_not_found_contract())
            from server.models.insight_vocabulary import ToolInputError
            if isinstance(e, ToolInputError):
                return _tool_failure(req_id, {
                    "status": 422, "code": "invalid_request", "message": "Request input is invalid.",
                }, _runtime_hint(e))
            if isinstance(e, ValidationError):
                e = DataIntegrityError("Calculated response is invalid.")
            return _tool_failure(req_id, route_error_contract(e), _runtime_hint(e))

    else:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": "Method not supported"}
        }


def _resources_and_prompts(req_id: Any, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """resources/list, resources/templates/list, resources/read, prompts/list and prompts/get."""
    def ok(result):
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def invalid(code, message):
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "resources/list":
        return ok({"resources": resources_prompts.STATIC_RESOURCES})
    if method == "resources/templates/list":
        return ok({"resourceTemplates": resources_prompts.RESOURCE_TEMPLATES})
    if method == "prompts/list":
        return ok({"prompts": resources_prompts.PROMPTS})
    if method == "prompts/get":
        try:
            return ok(resources_prompts.get_prompt(params.get("name"), params.get("arguments")))
        except resources_prompts.PromptError as error:
            return invalid(-32602, f"Invalid params: {error}")
    uri = params.get("uri")
    if not isinstance(uri, str) or not uri:
        return invalid(-32602, "Invalid params: uri must be a string")
    from gisindia4logistics.data_root import DataNotFoundError
    try:
        return ok(resources_prompts.read_resource(uri))
    except resources_prompts.ResourceNotFound:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32002, "message": "Resource not found", "data": {"uri": uri}}}
    except DataNotFoundError:
        LOGGER.warning("MCP resource needs the data")
        return invalid(-32603, "The GISIndia4Logistics data is not available on this server.")
    except Exception as error:
        LOGGER.warning("MCP resource read failed (%s)", type(error).__name__)
        hint = _runtime_hint(error)
        return invalid(-32603, f"Resource could not be read.{' ' + hint if hint else ''}")


def run_stdio_server():
    """Reads JSON-RPC lines from stdin and writes responses to stdout."""
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, force=True)
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")       # MCP messages are UTF-8; Windows would read its own code page
    protocol_stdout = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line, parse_constant=_reject_json_constant)
            # Legacy graph/map code and third-party progress output must not
            # share the protocol stream. Include imports inside tool dispatch.
            with redirect_stdout(sys.stderr):
                res = handle_rpc_request(req)
            if res is not None:
                protocol_stdout.write(json.dumps(res, allow_nan=False) + "\n")
                protocol_stdout.flush()
        except Exception as error:
            LOGGER.warning("Failed to parse MCP request (%s)", type(error).__name__)
            err_res = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"}
            }
            protocol_stdout.write(json.dumps(err_res, allow_nan=False) + "\n")
            protocol_stdout.flush()


def _reject_json_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


if __name__ == "__main__":
    run_stdio_server()
