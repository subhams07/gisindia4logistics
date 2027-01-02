"""
server/models/insight_vocabulary.py
The fixed vocabulary of the analysis tools: facility types, place types, the
district metric registry and the thresholds behind their caveats.

It imports only Pydantic models and the plain-data module with the metric wording, so
the MCP server can build its tool schemas (enums of metrics, facility and place types)
without loading pandas or the data. ``server/services/logistics_insights.py`` does the analysis.
"""

from __future__ import annotations

import functools
from typing import Any

from pydantic import ValidationError

from scripts.analyze.district_metrics import (  # noqa: F401  (re-exported; plain data, imports nothing)
    DEFAULT_COMPARISON_WEIGHTS, DETOUR_MIN_EXTRA_KM, DETOUR_RATIO, DRIVE_FACILITIES, VILLAGE_FACILITIES, metric_definitions,
)

NOT_FOUND_NOTE = "Use gis_search_places to find the exact name or LGD code."
CHOOSE_NOTE = "Several places fit. Choose one of the candidates: add its state, or give its code or its latitude and longitude."
CONFLICT_NOTE = ("Give one district, town or facility, with a name, state, code and type that belong together. "
                 "gis_search_places returns all of them.")


class ToolInputError(ValueError):
    """An input problem found by the analysis tools; the message is written by this
    project (never copied from a library) and is safe to show to the caller."""


def schema_words(schema: Any) -> frozenset[str]:
    """Every field name and fixed word of a JSON schema. Any other key in the path of an error is the caller's own text."""
    words: set[str] = set()

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            words.update(node.get("properties", ()))
            words.update(w for w in (node.get("const"), *node.get("enum", ())) if isinstance(w, str))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(schema)
    return frozenset(words)


def input_problems(error: ValidationError, words: frozenset[str], limit: int = 8, whole: str = "request") -> str:
    """The fields and rules of a validation error, without any of the input. ``whole`` names the request itself."""
    def name(path: Any) -> str:
        return ".".join(str(p) for p in path if isinstance(p, int) or p in words) or whole

    parts = []
    for item in error.errors(include_input=False, include_url=False)[:limit]:
        where, kind = name(item["loc"]), item["type"]
        text = {"missing": "is required", "string_pattern_mismatch": "has characters that are not allowed"}.get(kind)
        if kind.startswith("union_tag"):      # the message would repeat the tag that was sent
            text = f"type must be one of {tags}" if (tags := item.get("ctx", {}).get("expected_tags")) else "type is missing or not known"
        if kind == "extra_forbidden":  # the name of an unknown field is the caller's own text
            where, text = name(item["loc"][:-1]), "has a field that is not known"
        parts.append(f"{where}: {text or item['msg'].removeprefix('Value error, ')}")
    more = error.error_count() - limit
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


# Facility registers: type -> where the rows come from (a hub file or a DataStore table) and a label.
FACILITY_TYPES: dict[str, dict[str, Any]] = {
    "port": {"source": ("hub", "ports"), "label": "Sea port"},
    "icd": {"source": ("hub", "icds"), "label": "Inland container depot / CFS"},
    "icp": {"source": ("hub", "icps"), "label": "Integrated check post (land border)"},
    "air_cargo": {"source": ("hub", "air_cargo"), "label": "Air cargo airport"},
    "mmlp": {"source": ("hub", "mmlps"), "label": "Multimodal logistics park"},
    "iw_terminal": {"source": ("hub", "iw_terminals"), "label": "Inland waterway terminal"},
    "fci_depot": {"source": ("hub", "fci_depots"), "label": "FCI food storage depot"},
    "industrial_node": {"source": ("hub", "industrial_nodes"), "label": "Industrial corridor node"},
    "industrial_estate": {"source": ("hub", "industrial_estates"), "label": "Industrial estate / park (OpenStreetMap)"},
    "pm_mitra_park": {"source": ("hub", "pm_mitra_parks"), "label": "PM MITRA textile park"},
    "cold_chain": {"source": ("hub", "cold_chain"), "label": "Cold storage"},
    "enam_mandi": {"source": ("hub", "enam_mandis"), "label": "e-NAM agricultural market"},
    "freight_terminal": {"source": ("attr", "freight_terminals_df"), "label": "Gati Shakti cargo terminal (GCT)"},
    "rail_station": {"source": ("attr", "rail_stations_df"), "label": "Railway station"},
    "toll_plaza": {"source": ("attr", "toll_plazas_df"), "label": "Toll plaza (OpenStreetMap)"},
}

# Result groups of gis_find_nearest_facilities (hub file keys plus toll plazas).
NEAREST_FACILITY_GROUPS = ("ports", "icds", "mmlps", "air_cargo", "icps", "iw_terminals", "fci_depots",
                           "industrial_nodes", "industrial_estates", "pm_mitra_parks", "cold_chain",
                           "enam_mandis", "toll_plazas", "rail_stations", "freight_terminals")

PLACE_TYPES = ("any", "state", "district", "sub_district", "village", "facility",
               "industrial_estate", "rail_station", "toll_plaza")

# Hours with a precomputed MMLP isochrone polygon (data/analysis/mmlp_isochrones.geojson).
ISOCHRONE_HOURS = (4.0, 8.0, 12.0)


@functools.lru_cache(maxsize=1)
def metric_registry() -> dict[str, dict[str, Any]]:
    """Registered district metrics (Phase 1 MetricDefinition fields), keyed by metric key."""
    from server.models.phase1 import MetricDefinition

    return {item["key"]: MetricDefinition(**item).model_dump() for item in metric_definitions()}
