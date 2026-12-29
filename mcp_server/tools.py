"""
mcp_server/tools.py
High-level GIS4Logistics tool implementations callable by MCP servers and AI agents.
"""

from functools import lru_cache
from pathlib import Path
import re
from typing import Any

import pandas as pd
from server.models.phase1 import HighwayRoutePlanRequest

from gisindia4logistics.data_root import DataNotFoundError
from scripts.clean.standardize import clean_state_name
from server.config import settings
from server.dependencies import DataStore
from server.models.schemas import (
    CostParametersOverride,
    FreightCostSimulationRequest,
    FreightCostSimulationResponse,
    PortGravitySimulationRequest,
)
from server.services.districts import canonical_state, get_district_scorecard, validate_village_map_paths
from server.services.facilities import get_nearest_hubs
from server.services.freight import simulate_freight_cost, simulate_port_gravity
from server.services.routing_facade import plan_highway_route
from server.services.serialization import serialize_result, serialize_nearest_facilities


class _LazyDataStore:
    """Compatibility view of tools.store without retaining a singleton snapshot."""

    def __getattr__(self, name):
        return getattr(DataStore.get_instance(), name)

    def __setattr__(self, name, value):
        setattr(DataStore.get_instance(), name, value)


# Existing attribute access and explicit tools.store injection remain supported.
# No data (including the highway graph) is loaded while importing MCP tools.
store = _LazyDataStore()


def _get_store() -> DataStore:
    return DataStore.get_instance() if isinstance(store, _LazyDataStore) else store


def serialize_tool_result(value: Any) -> Any:
    """Recursively encode router dicts/lists and nested Pydantic JSON values."""
    return serialize_result(value)


def _canonical_district(district: Any, state: str | None) -> tuple[Any, str | None]:
    """A district's common or former name ('Kutch', 'Gurgaon') replaced by its LGD name, state filled in.

    Codes and empty values are returned without touching the data store.
    """
    if not isinstance(district, str) or not district.strip() or district.strip().isdigit():
        return district, state
    from server.services.logistics_insights import canonical_district
    return canonical_district(_get_store(), district, state)


def _canonical_location(ref: Any) -> Any:
    """A route location with a district's common or former name replaced; other locations as given."""
    if not (isinstance(ref, dict) and ref.get("type") == "district" and isinstance(ref.get("district"), str)):
        return ref
    from server.services.logistics_insights import canonical_location
    return canonical_location(_get_store(), ref)


def _major_port_name(port: str) -> str:
    """The canonical name of one of the 12 major ports from a name, alias or UN/LOCODE (else PlaceNotFoundError)."""
    from server.services.logistics_insights import resolve_major_port
    return resolve_major_port(_get_store(), port)[1]


def _commercial_port_name(port: str) -> str:
    """The canonical name of one of the 22 commercial ports, resolved the same way."""
    from server.services.logistics_insights import resolve_commercial_port
    return resolve_commercial_port(_get_store(), port)[1]


def tool_get_district_scorecard(district_name_or_code: str, state: str | None = None) -> dict[str, Any]:
    """
    Get a comprehensive logistics scorecard for an Indian district.
    Returns demographic population, nearest highway distance, nearest toll plaza,
    nearest railway station, nearest ICD/port/MMLP, and village accessibility shares.
    """
    district_name_or_code, state = _canonical_district(district_name_or_code, state)
    kwargs = {"code_or_name": district_name_or_code, "store": _get_store()}
    if state is not None:
        kwargs["state"] = state
    return serialize_result(
        get_district_scorecard(**kwargs),
        missing_nan=True,
    )


def tool_calculate_intermodal_freight_cost(
    origin_district: str | None = None,
    target_port: str | None = None,
    payload_tons: float = 20.0,
    road_linehaul_rate: float | None = None,
    toll_cost_per_plaza: float | None = None,
    rail_base_class_rate: float | None = None,
    dfc_linehaul_rate: float | None = None,
    inventory_holding_rate: float | None = None,
    *,
    origin_district_code: int | None = None,
    origin_state: str | None = None,
    truck_payload_tons: float | None = None,
    road_handling_cost: float | None = None,
    toll_spacing_km: float | None = None,
    rail_first_mile_rate: float | None = None,
    rail_first_mile_handling: float | None = None,
    rail_handling_and_siding: float | None = None,
    rail_commercial_speed_kmh: float | None = None,
    rail_yard_detention_hours: float | None = None,
    dfc_handling_cost: float | None = None,
    dfc_commercial_speed_kmh: float | None = None,
    dfc_yard_transfer_hours: float | None = None,
    road_co2_g_per_tkm: float | None = None,
    rail_co2_g_per_tkm: float | None = None,
    dfc_co2_g_per_tkm: float | None = None,
) -> dict[str, Any]:
    """
    Simulates and compares end-to-end generalized freight costs and CO2 emissions across:
    1. Road Trucking (Multi-Axle Vehicle on National Highways)
    2. Conventional Indian Railways Freight (Telescopic Tariff)
    3. Dedicated Freight Corridor (DFC Heavy-Haul Rail)
    
    Shipment quantity scales totals, not vehicle capacity. Only
    truck_payload_tons changes capacity used for per-tonne toll allocation.
    Returns cost per tonne, total shipment outlay, CO2 kg/tonne and totals,
    co2_savings_* vs road (NITI Aayog & RMI June 2021 factors; overridable via
    road_co2_g_per_tkm, rail_co2_g_per_tkm, dfc_co2_g_per_tkm), transit hours,
    optimal mode, financial savings, and break-even distance.
    """
    arguments = locals()
    overrides = {name: arguments[name] for name in CostParametersOverride.model_fields
                 if arguments[name] is not None}
    if origin_district_code is None:
        origin_district, origin_state = _canonical_district(origin_district, origin_state)
    if target_port is not None:
        target_port = _commercial_port_name(target_port)
    custom_params = CostParametersOverride.model_validate(overrides, strict=True) if overrides else None
    req = FreightCostSimulationRequest.model_validate({
        "origin_district": origin_district,
        "origin_district_code": origin_district_code,
        "origin_state": origin_state,
        "target_port": target_port,
        "payload_tons": payload_tons,
        "custom_parameters": custom_params,
    }, strict=True)
    res = simulate_freight_cost(req=req, store=_get_store())
    encoded = serialize_tool_result(res)
    return FreightCostSimulationResponse.model_validate(encoded).model_dump(mode="json")


def tool_find_nearest_facilities(latitude: float, longitude: float, top_k: int = 3,
                                 facility_types: list[str] | None = None) -> dict[str, Any]:
    """
    Finds the nearest logistics infrastructure (Sea Ports, ICDs, MMLPs, Air Cargo,
    Inland Waterway Terminals, Cold Storage, APMC Mandis, Toll Plazas, Railway Stations and Gati Shakti
    cargo terminals) to any coordinate.
    ``facility_types`` keeps only the named result groups (e.g. ["ports", "icds"]).
    """
    from server.models.insight_vocabulary import NEAREST_FACILITY_GROUPS, ToolInputError

    if not -90.0 <= latitude <= 90.0:
        raise ValueError("latitude must be between -90 and 90")
    if not -180.0 <= longitude <= 180.0:
        raise ValueError("longitude must be between -180 and 180")
    if not 1 <= top_k <= 10:
        raise ValueError("top_k must be between 1 and 10")
    if facility_types is not None:
        unknown = set(facility_types) - set(NEAREST_FACILITY_GROUPS)
        if unknown or not facility_types:
            raise ToolInputError(f"facility_types takes one or more of: {', '.join(NEAREST_FACILITY_GROUPS)}")
    result = get_nearest_hubs(latitude=latitude, longitude=longitude, top_k=top_k, store=_get_store())
    if facility_types is not None:
        result = {group: items for group, items in result.items() if group in facility_types}
    return serialize_nearest_facilities(result)


_UNSET: Any = object()


def tool_plan_highway_route(
    origin: dict[str, Any], destination: dict[str, Any], vehicle_type: str = "MAV_20T",
    include_route_geometry: Any = _UNSET, geometry_detail: Any = _UNSET,
) -> dict[str, Any]:
    """Highway route between coordinates, districts or hubs, with a distance-based toll estimate and quality."""
    payload: dict[str, Any] = {
        "origin": _canonical_location(origin),
        "destination": _canonical_location(destination),
        "vehicle_type": vehicle_type,
    }
    if include_route_geometry is not _UNSET:
        payload["include_route_geometry"] = include_route_geometry
    if geometry_detail is not _UNSET:
        payload["geometry_detail"] = geometry_detail
    request = HighwayRoutePlanRequest.model_validate(payload)
    return _cap_route_geometry(serialize_result(plan_highway_route(request=request, store=_get_store())))


# An assistant's context holds the answer: a 3,000 km route's full geometry is ~120,000 tokens.
MAX_ROUTE_POINTS = 1000


def _cap_route_geometry(result: dict[str, Any]) -> dict[str, Any]:
    """Simplify a route line to at most MAX_ROUTE_POINTS vertices (the REST API keeps the full line)."""
    geometry = result.get("route_geometry") if isinstance(result, dict) else None
    coords = (geometry or {}).get("coordinates") or []
    if geometry is None or geometry.get("type") != "LineString" or len(coords) <= MAX_ROUTE_POINTS:
        return result
    from shapely.geometry import LineString

    line, tolerance = LineString(coords), 0.0005
    simple = line.simplify(tolerance)
    while len(simple.coords) > MAX_ROUTE_POINTS:
        tolerance *= 2
        simple = line.simplify(tolerance)
    capped = [[round(x, 5), round(y, 5)] for x, y in simple.coords]
    return {**result, "route_geometry": {**geometry, "coordinates": capped},
            "route_geometry_note": (f"Simplified from {len(coords):,} to {len(capped):,} points "
                                    f"(tolerance {tolerance:g} degrees) to fit an assistant's context; "
                                    "the REST endpoint POST /api/v1/route/highway returns the full line.")}


def tool_simulate_port_catchment(alpha: float = 0.85, beta: float = 1.65,
                                 custom_port_capacities: dict[str, float] | None = None,
                                 scope: str = "commercial") -> list[dict[str, Any]]:
    """
    Simulates national port hinterland market share and captured population using
    the Huff/Reilly gravity model. Defaults to scope="commercial" (all 22 commercial
    ports: 12 IPA major + 10 non-major); set scope="major" for the 12 IPA major ports only.
    """
    if custom_port_capacities:  # names, aliases or UN/LOCODEs ('Paradip', 'Mundra', 'JNPT', 'INIXY')
        resolved: dict[str, float] = {}
        for port, capacity in custom_port_capacities.items():
            name = _commercial_port_name(port)
            if name in resolved:
                raise ValueError("custom_port_capacities names the same port twice")
            resolved[name] = capacity
        custom_port_capacities = resolved
    req = PortGravitySimulationRequest(
        alpha=alpha,
        beta=beta,
        scope=scope,
        custom_port_capacities=custom_port_capacities,
    )
    res = simulate_port_gravity(req=req, store=_get_store())
    return serialize_tool_result(res)


def tool_plot_villages_map(
    state: str,
    district: str,
    metric: str = "dist_rail_station_km",
    output_format: str = "html",
    output_dir=None,
) -> dict[str, Any]:
    """
    Generates an interactive Leaflet HTML map or high-resolution PNG map
    displaying all villages in a district colored by accessibility metric.
    Same implementation, file names and result keys as the SDK's plot_villages.
    ``output_dir`` defaults to <GIS4LOGISTICS_OUTPUT_PATH>/maps (the HTTP
    transport passes a temporary directory it deletes afterwards).
    """
    from scripts.analyze import plot_villages
    from scripts.clean.standardize import DATA_DIR as DEFAULT_PLOT_DATA_DIR
    from server.services.logistics_insights import PlaceNotFoundError

    output_dir = settings.OUTPUT_PATH / "maps" if output_dir is None else Path(output_dir)
    plot_villages.village_map_paths(state, district, metric, output_format, output_dir)
    plot_villages.validate_metric(metric)
    state = canonical_state(state)
    # Honor monkeypatched plot_villages.DATA_DIR in tests; otherwise use the store's data_dir.
    if Path(plot_villages.DATA_DIR) != Path(DEFAULT_PLOT_DATA_DIR):
        data_dir = Path(plot_villages.DATA_DIR)
    else:
        data_dir = _tools_data_dir()
    validate_village_map_paths(data_dir, state)
    district, _ = _canonical_district(district, state)
    try:
        return plot_villages.render_village_map(state, district, metric, output_format,
                                                output_dir=output_dir, data_dir=data_dir)
    except ValueError as error:
        if "not found in state" in str(error):
            raise PlaceNotFoundError(f"No district of that name in {state}.") from None
        raise


def _tools_data_dir() -> Path:
    if not isinstance(store, _LazyDataStore) and hasattr(store, "data_dir"):
        return Path(store.data_dir)
    if DataStore._instance is not None:
        return Path(DataStore._instance.data_dir)
    return Path(settings.DATA_PATH)


@lru_cache(maxsize=16)
def _cached_csv_records(path_str: str, mtime_ns: int, str_cols: tuple[str, ...]) -> pd.DataFrame:
    dtype_map = {col: "string" for col in str_cols}
    if str_cols:
        return pd.read_csv(path_str, dtype=dtype_map, keep_default_na=True)
    return pd.read_csv(path_str)


def _read_data_csv(rel_path: str, str_cols: tuple[str, ...] = ()) -> pd.DataFrame:
    path = _tools_data_dir() / rel_path
    if not path.is_file():
        raise DataNotFoundError(path)
    return _cached_csv_records(str(path), path.stat().st_mtime_ns, str_cols).copy()


def _filter_text_column(df: pd.DataFrame, col: str, query: str, *, allow_substring: bool = True) -> pd.DataFrame:
    q = query.strip()
    if not q or col not in df.columns:
        return df
    vals = df[col].fillna("").astype(str).str.strip().str.casefold()
    q_cf = q.casefold()
    exact = df[vals == q_cf]
    if not exact.empty or not allow_substring:
        return exact
    return df[vals.str.contains(re.escape(q_cf), regex=True, na=False)]


def _filter_state_column(df: pd.DataFrame, query: str | None) -> pd.DataFrame:
    if not query or not query.strip():
        return df
    q = query.strip()
    canon = clean_state_name(q) or q
    vals = df["state"].fillna("").astype(str).str.strip().str.casefold()
    return df[vals == canon.casefold()]


def tool_get_subdistrict_profile(
    state: str | None = None,
    district: str | None = None,
    sub_district: str | None = None,
    sub_district_code: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Query sub-district infrastructure access metrics and optional LGD directory linkage.

    Preserves alphanumeric SoI ABDB carveout codes (e.g. '00285N001', '07314NOO1')
    and requires at least one location filter with bounded result size.
    """
    if not any(isinstance(v, str) and v.strip() for v in (state, district, sub_district, sub_district_code)):
        raise ValueError("Provide at least one filter: state, district, sub_district, or sub_district_code")
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit must be between 1 and 100")

    df = _read_data_csv(
        "analysis/india_subdistrict_access.csv",
        str_cols=("district_code", "sub_district_code"),
    )
    filtered = _filter_state_column(df, state)
    if district and district.strip():
        by_name = _filter_text_column(filtered, "district", district, allow_substring=True)
        if by_name.empty:  # a common or former name ('Kutch', 'Gurgaon')
            lgd_name, lgd_state = _canonical_district(district, state)
            by_name = _filter_text_column(_filter_state_column(df, lgd_state), "district", lgd_name,
                                          allow_substring=False)
        filtered = by_name
    if sub_district and sub_district.strip():
        filtered = _filter_text_column(filtered, "sub_district", sub_district, allow_substring=True)
    if sub_district_code and sub_district_code.strip():
        q_code = sub_district_code.strip()
        if re.fullmatch(r"[0-9]+", q_code):
            q_code = str(int(q_code))
        codes = filtered["sub_district_code"].fillna("").astype(str).str.strip()
        filtered = filtered[codes.str.casefold() == q_code.casefold()]

    total_matches = int(len(filtered))
    sliced = filtered.sort_values(["state", "district", "sub_district"], kind="mergesort").head(int(limit)).copy()

    # Attach official LGD sub-district name & Census 2011 code on matching string codes
    lgd_path = _tools_data_dir() / "administrative" / "lgd_subdistricts.csv"
    if lgd_path.is_file() and not sliced.empty:
        lgd = _cached_csv_records(
            str(lgd_path), lgd_path.stat().st_mtime_ns, ("sub_district_code", "census2011_code")
        )
        lgd_map = lgd.set_index("sub_district_code")[["sub_district_name", "census2011_code"]].to_dict("index")
        extras = [lgd_map.get(str(c).strip() if pd.notna(c) else "") for c in sliced["sub_district_code"]]
        sliced["lgd_subdistrict_name"] = [e["sub_district_name"] if e else None for e in extras]
        sliced["census2011_code"] = [e["census2011_code"] if e else None for e in extras]

    records = serialize_result(sliced.to_dict(orient="records"), missing_nan=True)
    return {
        "total_matches": total_matches,
        "returned": len(records),
        "truncated": total_matches > len(records),
        "subdistricts": records,
    }


def tool_get_subdistrict_census(
    state: str | None = None,
    district: str | None = None,
    sub_district: str | None = None,
    census_subdistrict_code: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Query Census 2011 sub-district PCA & Table A-01 demographic/area indicators (ORGI GODL-India)."""
    if not any(isinstance(v, str) and v.strip() for v in (state, district, sub_district, census_subdistrict_code)):
        raise ValueError("Provide at least one filter: state, district, sub_district, or census_subdistrict_code")
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit must be between 1 and 100")

    df = _read_data_csv(
        "demographic/census2011_subdistrict_key_indicators.csv",
        str_cols=("census_state_code", "census_district_code", "census_subdistrict_code"),
    )
    filtered = _filter_state_column(df, state)
    if district and district.strip():
        filtered = _filter_text_column(filtered, "district", district, allow_substring=True)
    if sub_district and sub_district.strip():
        filtered = _filter_text_column(filtered, "sub_district", sub_district, allow_substring=True)
    if census_subdistrict_code and census_subdistrict_code.strip():
        q_code = census_subdistrict_code.strip()
        if re.fullmatch(r"[0-9]+", q_code):
            q_code = q_code.zfill(5)
        codes = filtered["census_subdistrict_code"].fillna("").astype(str).str.strip()
        filtered = filtered[codes == q_code]

    total_matches = int(len(filtered))
    sliced = filtered.sort_values(
        ["population", "census_state_code", "census_district_code", "census_subdistrict_code"],
        ascending=[False, True, True, True],
        kind="mergesort",
    ).head(int(limit))
    records = serialize_result(sliced.to_dict(orient="records"), missing_nan=True)
    return {
        "total_matches": total_matches,
        "returned": len(records),
        "truncated": total_matches > len(records),
        "source": "ORGI Census 2011 PCA & Table A-01 (GODL-India)",
        "records": records,
    }


FREIGHT_SERIES_FILES = {
    "rail": "freight/rail_freight_annual.csv",
    "port": "freight/port_throughput_annual.csv",
    "road": "freight/road_indicators_annual.csv",
}


def tool_get_freight_statistics(
    series: str = "all",
    fy: str | None = None,
    entity_code: str | None = None,
    commodity_group: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Query reconciled annual rail freight, major port throughput, and MoRTH road statistics."""
    if series not in ("all", "rail", "port", "road"):
        raise ValueError("series must be one of 'all', 'rail', 'port', 'road'")
    if not 1 <= int(limit) <= 200:
        raise ValueError("limit must be between 1 and 200")

    targets = list(FREIGHT_SERIES_FILES.items()) if series == "all" else [(series, FREIGHT_SERIES_FILES[series])]
    frames = []
    for name, rel_path in targets:
        part = _read_data_csv(rel_path)
        part.insert(0, "series", name)
        frames.append(part)
    df = pd.concat(frames, ignore_index=True)

    if fy and fy.strip():
        df = _filter_text_column(df, "fy", fy, allow_substring=False)
    if entity_code and entity_code.strip():
        by_code = _filter_text_column(df, "entity_code", entity_code, allow_substring=False)
        if by_code.empty:  # a major port by name or alias ('Paradip', 'Kandla') -> its UN/LOCODE
            ports = _read_data_csv("logistics_hubs/ports.csv")
            codes = ports.loc[ports["name"] == _major_port_name(entity_code), "unlocode"].dropna()
            if not codes.empty:
                by_code = _filter_text_column(df, "entity_code", str(codes.iloc[0]), allow_substring=False)
        df = by_code
    if commodity_group and commodity_group.strip():
        df = _filter_text_column(df, "commodity_group", commodity_group, allow_substring=True)

    total_matches = int(len(df))
    sliced = df.sort_values(
        ["fy", "series", "entity_code", "commodity_group"],
        ascending=[False, True, True, True],
        kind="mergesort",
    ).head(int(limit))
    records = serialize_result(sliced.to_dict(orient="records"), missing_nan=True)
    return {
        "total_matches": total_matches,
        "returned": len(records),
        "truncated": total_matches > len(records),
        "records": records,
    }


# --------------------------------------------------------------------------- #
# Analysis tools over the national tables (server/services/logistics_insights)
# --------------------------------------------------------------------------- #

def _insights():
    from server.services import logistics_insights
    return logistics_insights


def tool_search_places(query: str | None = None, place_type: str = "any", state: str | None = None,
                       limit: int = 10) -> dict[str, Any]:
    """Find states, districts, sub-districts, villages, facilities, stations or toll plazas by name or code."""
    return serialize_result(_insights().search_places(_get_store(), query, place_type, state, limit))


def tool_locate_point(latitude: float, longitude: float) -> dict[str, Any]:
    """The state, district, sub-district and nearest village for a coordinate."""
    return serialize_result(_insights().locate_point(_get_store(), latitude, longitude))


def tool_list_facilities(facility_type: str, state: str | None = None, query: str | None = None,
                         category: str | None = None, limit: int = 25, offset: int = 0) -> dict[str, Any]:
    """Facilities of one type with codes, coordinates, coordinate precision and sources."""
    return serialize_result(_insights().list_facilities(_get_store(), facility_type, state, query, category,
                                                        limit, offset))


def tool_get_state_profile(state: str) -> dict[str, Any]:
    """A state's population, districts, facilities, access figures and best/worst districts."""
    return serialize_result(_insights().state_profile(_get_store(), state))


def tool_rank_districts(metric: str, state: str | None = None, order: str = "best", limit: int = 10) -> dict[str, Any]:
    """Districts ranked by one registered metric, nationally or within a state."""
    return serialize_result(_insights().rank_districts(_get_store(), metric, state, order, limit))


def tool_compare_districts(districts: list[dict[str, Any]], metrics: list[str] | None = None,
                           weights: dict[str, float] | None = None,
                           missing_value_policy: str = "exclude_metric") -> dict[str, Any]:
    """Score and rank 2-50 districts on registered metrics (Phase 1 district comparison contract)."""
    request = {"districts": districts, "metrics": metrics, "weights": weights,
               "missing_value_policy": missing_value_policy}
    return serialize_result(_insights().compare_districts(_get_store(), request))


def tool_get_port_options(district: str, state: str | None = None) -> dict[str, Any]:
    """All 22 commercial ports by drive time from a district, with its hinterland and modal split."""
    return serialize_result(_insights().port_options(_get_store(), district, state))


def tool_get_facility_catchment(facility: str, max_hours: float, facility_type: str = "port",
                                limit: int = 50) -> dict[str, Any]:
    """Districts and population within a drive time of a major port or an MMLP."""
    return serialize_result(_insights().facility_catchment(_get_store(), facility, max_hours, facility_type, limit))


def tool_find_underserved_villages(state: str, district: str, facility: str = "rail_station",
                                   min_distance_km: float = 25.0, limit: int = 20) -> dict[str, Any]:
    """A district's villages farthest from a facility type, with the share beyond a distance."""
    return serialize_result(_insights().underserved_villages(_get_store(), state, district, facility,
                                                             min_distance_km, limit))


def tool_route_toll_plazas(origin: dict[str, Any], destination: dict[str, Any], vehicle_type: str = "MAV_20T",
                           buffer_m: float = 200.0) -> dict[str, Any]:
    """Highway route plus the OpenStreetMap toll plazas along it, priced at modelled rates."""
    return serialize_result(_insights().route_toll_plazas(_get_store(), origin, destination, vehicle_type, buffer_m))


def tool_distance_matrix(origins: list[dict[str, Any]], destinations: list[dict[str, Any]],
                         vehicle_type: str = "MAV_20T") -> dict[str, Any]:
    """Highway drive time and distance between up to 10 origins and 10 destinations (50 pairs)."""
    return serialize_result(_insights().distance_matrix(_get_store(), origins, destinations, vehicle_type))


def tool_plot_district_map(metric: str, state: str | None = None, output_dir=None) -> dict[str, Any]:
    """PNG choropleth of one registered metric by district, for a state or all India.

    ``output_dir`` defaults to <GIS4LOGISTICS_OUTPUT_PATH>/maps (the HTTP
    transport passes a temporary directory it deletes afterwards).
    """
    from scripts.analyze.plot_districts import render_district_map

    output_dir = settings.OUTPUT_PATH / "maps" if output_dir is None else Path(output_dir)
    return serialize_result(render_district_map(_get_store(), metric, state, output_dir=output_dir))


def tool_get_dataset_info(query: str | None = None, category: str | None = None, limit: int = 20) -> dict[str, Any]:
    """Catalogue entries (source, licence, vintage, quality) for the datasets behind the answers."""
    return serialize_result(_insights().dataset_info(_get_store(), query, category, limit))


def tool_optimize_hub_locations(
    num_hubs: int = 3,
    candidate_pools: list[str] | None = None,
    custom_candidates: list[dict[str, Any]] | None = None,
    objective: str = "p_median",
    target_hours: float = 12.0,
    weight_by: str = "pop_2026_projected",
    demand_states: list[str] | None = None,
    candidate_states: list[str] | None = None,
    fixed_hubs: list[str] | None = None,
) -> dict[str, Any]:
    """Select optimal logistics hub locations across India's NH network (compact payload)."""
    from server.services.hub_optimizer import optimize_hub_locations
    return serialize_result(
        optimize_hub_locations(
            _get_store(),
            num_hubs=num_hubs,
            candidate_pools=candidate_pools,
            custom_candidates=custom_candidates,
            objective=objective,
            target_hours=target_hours,
            weight_by=weight_by,
            demand_states=demand_states,
            candidate_states=candidate_states,
            fixed_hubs=fixed_hubs,
            include_assignments=False,
        )
    )


def tool_plot_route_map(
    origin: dict[str, Any],
    destination: dict[str, Any],
    include_tolls: bool = True,
    include_dfc: bool = True,
    output_dir=None,
) -> dict[str, Any]:
    """Render a static PNG highway route map with optional toll plazas and DFC overlays."""
    from scripts.analyze.plot_logistics_maps import render_route_map
    from server.models.insight_vocabulary import ToolInputError
    from server.services.exceptions import DataUnavailableError, GISIndia4LogisticsError

    output_dir = settings.OUTPUT_PATH / "maps" if output_dir is None else Path(output_dir)
    try:
        res = render_route_map(
            _get_store(),
            origin=_canonical_location(origin),
            destination=_canonical_location(destination),
            include_tolls=include_tolls,
            include_dfc=include_dfc,
            output_dir=output_dir,
        )
    except GISIndia4LogisticsError:
        raise
    except FileNotFoundError:
        raise DataUnavailableError("Required map boundary layer is unavailable.") from None
    except ValueError as exc:
        raise ToolInputError(str(exc)) from None
    out_path = res.pop("output_path")
    res["outputs"] = {"png_map_path": out_path}
    return serialize_result(res)


def tool_plot_catchment_map(
    mode: str = "isochrone",
    hub_name: str | None = None,
    hub_kind: str = "auto",
    scope: str = "commercial",
    alpha: float = 0.85,
    beta: float = 1.65,
    custom_port_capacities: dict[str, float] | None = None,
    state: str | None = None,
    output_dir=None,
) -> dict[str, Any]:
    """Render a static PNG drive-time isochrone or Huff port hinterland catchment map."""
    from scripts.analyze.plot_logistics_maps import render_isochrone_map, render_port_catchment_map
    from server.models.insight_vocabulary import ToolInputError
    from server.services.exceptions import DataUnavailableError, GISIndia4LogisticsError
    from server.services.freight import resolve_port_capacity_aliases

    output_dir = settings.OUTPUT_PATH / "maps" if output_dir is None else Path(output_dir)
    try:
        if mode == "isochrone":
            if not hub_name or not str(hub_name).strip():
                raise ToolInputError("hub_name is required when mode='isochrone'.")
            res = render_isochrone_map(
                _get_store(),
                hub_name=hub_name,
                hub_kind=hub_kind,
                output_dir=output_dir,
            )
        elif mode == "hinterland":
            capacities = resolve_port_capacity_aliases(custom_port_capacities)
            res = render_port_catchment_map(
                _get_store(),
                scope=scope,
                alpha=alpha,
                beta=beta,
                custom_port_capacities=capacities,
                state=state,
                output_dir=output_dir,
            )
        else:
            raise ToolInputError("mode must be 'isochrone' or 'hinterland'.")
    except (GISIndia4LogisticsError, ToolInputError):
        raise
    except FileNotFoundError:
        raise DataUnavailableError("Required catchment or boundary layer is unavailable.") from None
    except ValueError as exc:
        raise ToolInputError(str(exc)) from None
    out_path = res.pop("output_path")
    res["outputs"] = {"png_map_path": out_path}
    return serialize_result(res)
