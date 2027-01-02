"""
GISIndia4Logistics — Open Geospatial & Multimodal Freight Intelligence Platform for India
"""

# The only place the version is written: pyproject.toml, the API, MCP and the citation read it from here.
__version__ = "3.2.0"

__all__ = [
    "get_district",
    "plan_highway_route",
    "calculate_freight_cost",
    "calculate_od_freight_cost",
    "find_nearest",
    "simulate_port_catchment",
    "optimize_hub_locations",
    "plot_villages",
    "plot_district_map",
    "plot_route_map",
    "plot_catchment_map",
    "plot_hub_network_map",
    "search_places",
    "locate_point",
    "list_facilities",
    "get_state_profile",
    "rank_districts",
    "compare_districts",
    "get_port_options",
    "get_facility_catchment",
    "find_underserved_villages",
    "route_toll_plazas",
    "distance_matrix",
    "compare_freight",
    "plan_warehouses",
    "assess_resilience",
    "plan_network",
    "list_road_sections",
    "read_places",
    "read_network",
    "export_study",
    "open_study",
    "rerun_study",
    "planning_options",
    "planning_templates",
    "get_dataset_info",
    "get_data_store",
]


def __getattr__(name):
    """Resolve public functions by identity without loading SDK at CLI startup."""
    if name in __all__:
        from importlib import import_module
        value = getattr(import_module("gisindia4logistics.sdk"), name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
