"""
server/models/insight_vocabulary.py
The fixed vocabulary of the analysis tools: facility types, place types, the
district metric registry and the thresholds behind their caveats.

It imports only Pydantic models, so the MCP server can build its tool schemas
(enums of metrics, facility and place types) without loading pandas or the
data. ``server/services/logistics_insights.py`` does the analysis.
"""

from __future__ import annotations

import functools
from typing import Any

NOT_FOUND_NOTE = "Use gis_search_places to find the exact name or LGD code."


class ToolInputError(ValueError):
    """An input problem found by the analysis tools; the message is written by this
    project (never copied from a library) and is safe to show to the caller."""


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
ISOCHRONE_HOURS = (4.0, 8.0, 12.0, 24.0)

# A modelled route this much longer than the straight line is real (hills, water, the Siliguri corridor) or
# a road missing from the strategic highway graph; either way the figure gets a caveat.
DETOUR_RATIO = 3.0
DETOUR_MIN_EXTRA_KM = 100.0

# Stage 4 travel-time targets: facility prefix of the *_drive_time_hours columns -> wording.
DRIVE_FACILITIES = {
    "port": "nearest port (any of the 22)",
    "freight_terminal": "nearest Gati Shakti cargo terminal (GCT)",
    "rail_station": "nearest railway station",
    "icd": "nearest inland container depot (ICD)",
    "mmlp": "nearest multimodal logistics park (MMLP)",
    "air_cargo": "nearest air cargo airport",
    "icp": "nearest land-border check post (ICP)",
    "expressway": "nearest expressway",
    "toll_plaza": "nearest toll plaza",
}
# Village access facilities: prefix of the access-summary columns -> (metric short name, wording).
VILLAGE_FACILITIES = {
    "nh": ("highway", "a National Highway"),
    "expressway": ("expressway", "an expressway"),
    "rail_station": ("rail", "a railway station"),
    "freight_terminal": ("freight_terminal", "a Gati Shakti cargo terminal"),
    "port": ("port", "a port"),
    "icd": ("icd", "an ICD"),
    "icp": ("icp", "an ICP"),
    "air_cargo": ("air_cargo", "an air cargo airport"),
    "mmlp": ("mmlp", "an MMLP"),
    "iw_terminal": ("iw_terminal", "an inland waterway terminal"),
    "fci_depot": ("fci_depot", "an FCI depot"),
    "toll_plaza": ("toll_plaza", "a toll plaza"),
}
DEFAULT_COMPARISON_WEIGHTS = {
    "port_drive_time_hours": 0.35,
    "freight_terminal_drive_time_hours": 0.25,
    "highway_access_distance_km": 0.15,
    "rail_village_share_10km": 0.15,
    "population": 0.10,
}


@functools.lru_cache(maxsize=1)
def metric_registry() -> dict[str, dict[str, Any]]:
    """Registered district metrics (Phase 1 MetricDefinition fields), keyed by metric key."""
    from server.models.phase1 import MetricDefinition

    defs: list[dict[str, Any]] = []
    for fac, what in DRIVE_FACILITIES.items():
        defs.append(dict(key=f"{fac}_drive_time_hours", label=f"Drive time to {what}", unit="hours",
                         direction="lower_is_better", source_column=f"{fac}_drive_time_hours",
                         description=f"Modelled National Highway drive time from the district's representative "
                                     f"point to the {what} (Stage 4); null for island districts."))
    for fac in ("port", "freight_terminal"):
        defs.append(dict(key=f"{fac}_road_distance_km", label=f"Road distance to {DRIVE_FACILITIES[fac]}",
                         unit="km", direction="lower_is_better", source_column=f"{fac}_road_distance_km",
                         description="Geodesic length of the modelled National Highway route (Stage 4)."))
    defs.append(dict(key="highway_access_distance_km", label="Distance to the National Highway network", unit="km",
                     direction="lower_is_better", source_column="highway_access_dist_km",
                     description="Straight-line feeder distance from the district point to the nearest NH node."))
    for fac, (short, what) in VILLAGE_FACILITIES.items():
        for km in (10, 25):
            defs.append(dict(key=f"{short}_village_share_{km}km", label=f"Share of villages within {km} km of {what}",
                             unit="%", direction="higher_is_better", source_column=f"{fac}_within_{km}km_pct",
                             description=f"Percent of the district's villages whose representative point lies within "
                                         f"{km} km (geodesic, straight line) of {what}."))
    for fac in ("nh", "rail_station", "freight_terminal", "icd", "mmlp", "port"):
        short, what = VILLAGE_FACILITIES[fac]
        defs.append(dict(key=f"{short}_village_median_km", label=f"Median village distance to {what}", unit="km",
                         direction="lower_is_better", source_column=f"{fac}_median_km",
                         description=f"Median geodesic straight-line distance from the district's villages to {what}."))
    defs.append(dict(key="population", label="Population (Census 2011 basis, current district)", unit="persons",
                     direction="higher_is_better", source_column="population",
                     description="Census 2011 population allocated to current LGD districts (state totals conserved)."))
    defs.append(dict(key="population_density_per_sqkm", label="Population density", unit="persons/km²",
                     direction="higher_is_better", source_column="population_density_per_sqkm",
                     description="Population divided by equal-area district area (ESRI:102028)."))
    defs.append(dict(key="modal_shift_savings_pct", label="Freight cost saving from the best mode vs road", unit="%",
                     direction="higher_is_better", source_column="modal_shift_savings_pct",
                     description="Modelled saving per tonne to the district's target port when moving from road to "
                                 "the cheapest mode (rail or DFC); parameters are illustrative, not tariffs."))
    defs.append(dict(key="port_contestability_index", label="Port choice (hinterland contestability)", unit="index 0-1",
                     direction="higher_is_better", source_column="contestability_index",
                     description="1 when two major ports are equally attractive under the uncalibrated gravity model, "
                                 "0 when one port is captive."))
    defs.append(dict(key="primary_port_drive_time_hours", label="Drive time to the most likely major port",
                     unit="hours", direction="lower_is_better", source_column="primary_port_drive_hours",
                     description="Drive time to the primary port of the gravity-model hinterland (12 major ports)."))
    registry = {}
    for item in defs:
        weight = DEFAULT_COMPARISON_WEIGHTS.get(item["key"], 0.1)
        registry[item["key"]] = MetricDefinition(default_weight=weight, **item).model_dump()
    return registry
