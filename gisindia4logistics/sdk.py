"""
gisindia4logistics.sdk
High-level typed Python SDK for GISIndia4Logistics.
"""

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from pydantic import BaseModel

from server.models.phase1 import HighwayRoutePlanRequest, LocationReference
from server.services import routing_facade
from server.services.serialization import serialize_result, serialize_nearest_facilities

from server.dependencies import DataStore
from server.services.districts import canonical_state, get_district_scorecard, validate_village_map_paths
from server.services.facilities import get_nearest_hubs
from server.services.freight import simulate_freight_cost, simulate_port_gravity
from server.models.schemas import (
    FreightCostSimulationRequest,
    FreightCostSimulationResponse,
    CostParametersOverride,
    NearestFacilitiesRequest,
    PortGravitySimulationRequest,
)
from scripts.analyze import plot_villages as _village_maps
from server.config import settings
from gisindia4logistics.data_root import DataNotFoundError, require_data_root  # noqa: F401 (re-exported)

def _ensure_data() -> None:
    """Fail with an actionable DataNotFoundError unless data (or an injected store) exists."""
    if DataStore._instance is None:
        require_data_root()


def get_data_store() -> DataStore:
    """Returns the singleton in-memory GISIndia4Logistics DataStore instance."""
    _ensure_data()
    return DataStore.get_instance()


def get_district(district_name_or_code: Union[str, int], *, state: str | None = None) -> Dict[str, Any]:
    """
    Get full logistics and demographic indicators for any Indian district (1-780).
    
    Example:
        >>> dist = gis.get_district("Pune")
        >>> print(dist["nearest_highway_km"], dist["nearest_port"]["name"])
    """
    store = get_data_store()
    return get_district_scorecard(str(district_name_or_code), store, state)


def _location(value: Any) -> Any:
    """A (latitude, longitude) pair as a coordinate reference; references as plain Python values."""
    if isinstance(value, BaseModel):
        # Extract Python values before instance validators can trust mutated fields.
        return value.model_dump(mode="python", warnings=False)
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return {"type": "coordinate", "latitude": value[0], "longitude": value[1]}
    return value


_UNSET: Any = object()


def plan_highway_route(
    origin: Tuple[float, float] | dict[str, Any] | LocationReference,
    destination: Tuple[float, float] | dict[str, Any] | LocationReference,
    vehicle_type: str = "MAV_20T",
    *,
    include_route_geometry: Any = _UNSET,
    geometry_detail: Any = _UNSET,
) -> Dict[str, Any]:
    """
    Strategic National Highway route: distance, drive time, toll estimate and quality.

    Each end is a (latitude, longitude) pair or a reference to a coordinate, district or
    hub. ``toll_estimate`` is modelled from the distance, not official FASTag tariffs.
    ``geometry_detail`` "simplified" or "full" adds the route line; passing
    ``include_route_geometry=True`` without ``geometry_detail`` also enables "simplified".

    Example:
        >>> route = gis.plan_highway_route((18.5204, 73.8567), {"type": "hub", "hub_type": "port", "name": "JNPT"})
        >>> print(route["distance_km"], route["drive_time_formatted"], route["toll_estimate"]["cost_inr"])
    """
    payload: Dict[str, Any] = {
        "origin": _location(origin),
        "destination": _location(destination),
        "vehicle_type": vehicle_type,
    }
    if include_route_geometry is not _UNSET:
        payload["include_route_geometry"] = include_route_geometry
    if geometry_detail is not _UNSET:
        payload["geometry_detail"] = geometry_detail
    request = HighwayRoutePlanRequest.model_validate(payload)
    _ensure_data()
    return serialize_result(routing_facade.plan_highway_route(request))


def calculate_freight_cost(
    origin_district: str | None = None,
    target_port: Optional[str] = None,
    payload_tons: float = 20.0,
    road_linehaul_rate: Optional[float] = None,
    toll_cost_per_plaza: Optional[float] = None,
    rail_base_class_rate: Optional[float] = None,
    dfc_linehaul_rate: Optional[float] = None,
    inventory_holding_rate: Optional[float] = None,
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
) -> Dict[str, Any]:
    """
    Simulate and optimize generalized freight cost (INR/tonne), CO2 emissions
    (kg/tonne and shipment totals, road and rail factors of NITI Aayog & RMI, June 2021,
    DFC factor assumed by this project) and transit hours
    across Road Trucking, Conventional Indian Railways, and Dedicated Freight Corridor (DFC).
    Shipment weight scales totals continuously; only truck_payload_tons changes
    vehicle capacity used to allocate toll cost per tonne.
    
    Example:
        >>> cost = gis.calculate_freight_cost("Indore", target_port="Jawaharlal Nehru Port (JNPT/Navi Mumbai)", payload_tons=25.0)
        >>> print(cost["optimal_mode"], f"Savings: {cost['modal_shift_savings_pct']:.1f}%")
    """
    params = None
    override_kwargs = {}
    if road_linehaul_rate is not None:
        override_kwargs["road_linehaul_rate"] = road_linehaul_rate
    if toll_cost_per_plaza is not None:
        override_kwargs["toll_cost_per_plaza"] = toll_cost_per_plaza
    if rail_base_class_rate is not None:
        override_kwargs["rail_base_class_rate"] = rail_base_class_rate
    if dfc_linehaul_rate is not None:
        override_kwargs["dfc_linehaul_rate"] = dfc_linehaul_rate
    if inventory_holding_rate is not None:
        override_kwargs["inventory_holding_rate"] = inventory_holding_rate
    # Shipment quantity never implicitly changes vehicle capacity.
    additional_overrides = {
        "truck_payload_tons": truck_payload_tons,
        "road_handling_cost": road_handling_cost,
        "toll_spacing_km": toll_spacing_km,
        "rail_first_mile_rate": rail_first_mile_rate,
        "rail_first_mile_handling": rail_first_mile_handling,
        "rail_handling_and_siding": rail_handling_and_siding,
        "rail_commercial_speed_kmh": rail_commercial_speed_kmh,
        "rail_yard_detention_hours": rail_yard_detention_hours,
        "dfc_handling_cost": dfc_handling_cost,
        "dfc_commercial_speed_kmh": dfc_commercial_speed_kmh,
        "dfc_yard_transfer_hours": dfc_yard_transfer_hours,
        "road_co2_g_per_tkm": road_co2_g_per_tkm,
        "rail_co2_g_per_tkm": rail_co2_g_per_tkm,
        "dfc_co2_g_per_tkm": dfc_co2_g_per_tkm,
    }
    override_kwargs.update({key: value for key, value in additional_overrides.items() if value is not None})

    if override_kwargs:
        params = CostParametersOverride(**override_kwargs)

    req = FreightCostSimulationRequest(
        origin_district=origin_district,
        origin_district_code=origin_district_code,
        origin_state=origin_state,
        target_port=target_port,
        payload_tons=payload_tons,
        custom_parameters=params
    )
    store = get_data_store()
    res = simulate_freight_cost(req, store)
    return FreightCostSimulationResponse.model_validate(res).model_dump(mode="json")


def find_nearest(
    latitude: float,
    longitude: float,
    top_k: int = 3
) -> Dict[str, Any]:
    """
    Geodesic WGS84 distance search finding the closest infrastructure across all multi-modal
    categories (Ports, ICDs, MMLPs, Air Cargo, Waterways, Cold Storages, Mandis, Tolls).
    
    Example:
        >>> nearest = gis.find_nearest(latitude=28.6139, longitude=77.2090, top_k=2)
        >>> print(nearest["ports"], nearest["toll_plazas"])
    """
    query = NearestFacilitiesRequest(latitude=latitude, longitude=longitude, top_k=top_k)
    store = get_data_store()
    return serialize_nearest_facilities(get_nearest_hubs(query.latitude, query.longitude, query.top_k, store))


def simulate_port_catchment(
    alpha: float = 0.85,
    beta: float = 1.65,
    custom_port_capacities: Optional[Dict[str, float]] = None,
    *,
    scope: str = "commercial",
) -> List[Dict[str, Any]]:
    """
    Simulate national port hinterland market share and captured population using
    the Huff/Reilly gravity model.

    Args:
        alpha: port throughput capacity sensitivity exponent (default: 0.85)
        beta: drive-time decay friction exponent (default: 1.65)
        custom_port_capacities: optional capacity overrides in MT keyed by port name,
            alias or UN/LOCODE, e.g. {"Paradip Port": 160.0}, as on the REST endpoint
        scope: 'commercial' (all 22 commercial ports: 12 IPA major + 10 non-major, default)
            or 'major' (12 IPA major ports only)
    """
    req = PortGravitySimulationRequest(
        alpha=alpha,
        beta=beta,
        scope=scope,
        custom_port_capacities=custom_port_capacities,
    )
    store = get_data_store()
    return simulate_port_gravity(req, store)


def plot_villages(
    state: str,
    district: str,
    metric: str = "dist_rail_station_km",
    output_format: str = "html",
    output_path: Optional[Union[str, Path]] = None
) -> Dict[str, Any]:
    """
    Generate an interactive Leaflet HTML map or high-resolution PNG choropleth map
    of all villages in a district color-coded by accessibility metrics.

    Same implementation, file names and result keys as the MCP tool
    ``gis_plot_villages_map``.

    Args:
        state: State name (e.g. 'Haryana', 'Maharashtra'); spelling variants are accepted
        district: District name (e.g. 'Ambala', 'Pune')
        metric: one of 'dist_rail_station_km', 'dist_nh_km', 'dist_icd_km',
            'dist_freight_terminal_km', 'dist_port_km', 'dist_air_cargo_km',
            'dist_mmlp_km', 'dist_toll_plaza_km'
        output_format: 'html', 'png', or 'both'
        output_path: Optional destination ending in .html or .png (with 'both', the
            other file takes the same name with the other suffix); default
            ``<GIS4LOGISTICS_OUTPUT_PATH>/maps/<state>_<district>_village_<metric>_map.<ext>``

    Returns:
        {"status", "state", "district", "metric", "villages_count",
         "outputs": {"html_map_path", "png_map_path"}} (keys for the formats written)
    """
    _village_maps.village_map_paths(state, district, metric, output_format, settings.OUTPUT_PATH / "maps", output_path)
    _village_maps.validate_metric(metric)
    _ensure_data()
    store = get_data_store()
    state = canonical_state(state)
    from scripts.clean.standardize import DATA_DIR as DEFAULT_PLOT_DATA_DIR
    if Path(_village_maps.DATA_DIR) != Path(DEFAULT_PLOT_DATA_DIR):
        data_dir = Path(_village_maps.DATA_DIR)
    else:
        data_dir = Path(store.data_dir)
    validate_village_map_paths(data_dir, state)
    from server.services.logistics_insights import canonical_district
    district, _ = canonical_district(store, district, state)
    return _village_maps.render_village_map(state, district, metric, output_format,
                                            output_dir=settings.OUTPUT_PATH / "maps", output_path=output_path,
                                            data_dir=data_dir)


# --- Logistics Insights & Spatial Analytics (parity with MCP / REST) ---------

def search_places(
    query: Optional[str] = None,
    *,
    place_type: str = "any",
    state: Optional[str] = None,
    limit: int = 10,
) -> Dict[str, Any]:
    """Search Indian states, districts, sub-districts, villages, industrial estates, hubs, stations and toll plazas."""
    from server.services import logistics_insights as insights
    return insights.search_places(get_data_store(), query=query, place_type=place_type, state=state, limit=limit)


def locate_point(latitude: float, longitude: float) -> Dict[str, Any]:
    """Reverse-geocode a WGS84 coordinate to state, LGD district, sub-district and nearest village."""
    from server.services import logistics_insights as insights
    return insights.locate_point(get_data_store(), latitude=latitude, longitude=longitude)


def list_facilities(
    facility_type: str,
    *,
    state: Optional[str] = None,
    query: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = 25,
    offset: int = 0,
) -> Dict[str, Any]:
    """List facilities of one type filtered by state, text, or category/NH number."""
    from server.services import logistics_insights as insights
    return insights.list_facilities(
        get_data_store(), facility_type=facility_type, state=state, query=query,
        category=category, limit=limit, offset=offset,
    )


def get_state_profile(state: str) -> Dict[str, Any]:
    """State/UT summary: population, districts, facilities, village access and best/worst districts."""
    from server.services import logistics_insights as insights
    return insights.state_profile(get_data_store(), state=state)


def rank_districts(
    metric: str,
    *,
    state: Optional[str] = None,
    order: str = "best",
    limit: int = 10,
) -> Dict[str, Any]:
    """Rank districts nationally or within a state by a registered metric."""
    from server.services import logistics_insights as insights
    return insights.rank_districts(get_data_store(), metric=metric, state=state, order=order, limit=limit)


def compare_districts(
    districts: List[Dict[str, Any]],
    *,
    metrics: Optional[List[str]] = None,
    weights: Optional[Dict[str, float]] = None,
    missing_value_policy: str = "exclude_metric",
) -> Dict[str, Any]:
    """Score and rank 2-50 candidate districts across registered metrics with optional weights.

    ``missing_value_policy``: ``exclude_metric`` (default), ``worst_score``, ``state_median`` or ``national_median``.
    """
    from server.services import logistics_insights as insights
    payload: Dict[str, Any] = {"districts": districts, "missing_value_policy": missing_value_policy}
    if metrics is not None:
        payload["metrics"] = metrics
    if weights is not None:
        payload["weights"] = weights
    return insights.compare_districts(get_data_store(), payload)


def get_port_options(district: str, *, state: Optional[str] = None) -> Dict[str, Any]:
    """Port drive times, hinterland contestability and freight modal split for a district."""
    from server.services import logistics_insights as insights
    return insights.port_options(get_data_store(), district=district, state=state)


def get_facility_catchment(
    facility: str,
    max_hours: float,
    *,
    facility_type: str = "port",
    limit: int = 50,
) -> Dict[str, Any]:
    """Districts and population within a drive time of a port or MMLP."""
    from server.services import logistics_insights as insights
    return insights.facility_catchment(
        get_data_store(), facility=facility, max_hours=max_hours, facility_type=facility_type, limit=limit
    )


def find_underserved_villages(
    state: str,
    district: str,
    *,
    facility: str = "rail_station",
    min_distance_km: float = 25.0,
    limit: int = 20,
) -> Dict[str, Any]:
    """Find villages in a district farthest from a facility type (geodesic straight-line)."""
    from server.services import logistics_insights as insights
    return insights.underserved_villages(
        get_data_store(), state=state, district=district, facility=facility,
        min_distance_km=min_distance_km, limit=limit,
    )


def route_toll_plazas(
    origin: Tuple[float, float] | dict[str, Any] | LocationReference,
    destination: Tuple[float, float] | dict[str, Any] | LocationReference,
    vehicle_type: str = "MAV_20T",
    *,
    buffer_m: float = 200.0,
) -> Dict[str, Any]:
    """Highway route plus OpenStreetMap toll plazas within buffer_m along the route."""
    from server.services import logistics_insights as insights
    return insights.route_toll_plazas(
        get_data_store(), origin=_location(origin), destination=_location(destination),
        vehicle_type=vehicle_type, buffer_m=buffer_m,
    )


def distance_matrix(
    origins: List[Tuple[float, float] | dict[str, Any] | LocationReference],
    destinations: List[Tuple[float, float] | dict[str, Any] | LocationReference],
    vehicle_type: str = "MAV_20T",
) -> Dict[str, Any]:
    """Origin-destination highway drive time and distance matrix (up to 10x10, max 50 pairs)."""
    from server.services import logistics_insights as insights
    return insights.distance_matrix(
        get_data_store(),
        origins=[_location(o) for o in origins],
        destinations=[_location(d) for d in destinations],
        vehicle_type=vehicle_type,
    )


def plot_district_map(
    metric: str,
    *,
    state: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Render a PNG choropleth map of a district metric for a state or all India."""
    from scripts.analyze.plot_districts import render_district_map
    return render_district_map(
        get_data_store(), metric=metric, state=state,
        output_dir=settings.OUTPUT_PATH / "maps",
        output_path=Path(output_path) if output_path is not None else None,
    )


def get_dataset_info(
    query: Optional[str] = None,
    *,
    category: Optional[str] = None,
    limit: int = 20,
) -> Dict[str, Any]:
    """Query catalog.yaml entries (source, licence, vintage, quality status)."""
    from server.services import logistics_insights as insights
    return insights.dataset_info(get_data_store(), query=query, category=category, limit=limit)


def calculate_od_freight_cost(
    origin: Tuple[float, float] | dict[str, Any] | LocationReference,
    destination: Tuple[float, float] | dict[str, Any] | LocationReference,
    *,
    payload_tons: float = 20.0,
    custom_parameters: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compare Road vs Conventional Rail vs DFC freight cost and CO2 emissions between any two routable Indian locations.

    ``custom_parameters`` accepts any ``CostParametersOverride`` field including
    ``road_co2_g_per_tkm``, ``rail_co2_g_per_tkm``, and ``dfc_co2_g_per_tkm``.
    """
    from server.services.freight import simulate_od_freight_cost
    params = CostParametersOverride(**custom_parameters).model_dump(mode="python") if custom_parameters else None
    return simulate_od_freight_cost(
        origin=_location(origin),
        destination=_location(destination),
        payload_tons=payload_tons,
        custom_parameters=params,
        store=get_data_store(),
    )


def optimize_hub_locations(
    num_hubs: int = 3,
    *,
    candidate_pools: Optional[List[str]] = None,
    custom_candidates: Optional[List[Dict[str, Any]]] = None,
    objective: str = "p_median",
    target_hours: float = 12.0,
    weight_by: str = "pop_2026_projected",
    demand_states: Optional[List[str]] = None,
    candidate_states: Optional[List[str]] = None,
    fixed_hubs: Optional[List[str]] = None,
    include_assignments: bool = False,
) -> Dict[str, Any]:
    """Select warehouse/DC sites for 1-10 hubs over India's National Highway network.

    Uses deterministic greedy initialization (seeded with ``fixed_hubs``) followed by Teitz-Bart 1-swap
    local search: a good set from a large pool, not a proven best one. ``plan_warehouses`` proves the best
    1-3 sites from your own short list and demand. The candidates are the logistics parks and container depots,
    or your ``custom_candidates`` alone if you give any; ``candidate_pools`` names other pools or adds them.
    """
    from server.services.hub_optimizer import optimize_hub_locations as _optimize
    return _optimize(
        get_data_store(),
        num_hubs=num_hubs,
        candidate_pools=candidate_pools,
        custom_candidates=custom_candidates,
        objective=objective,
        target_hours=target_hours,
        weight_by=weight_by,
        demand_states=demand_states,
        candidate_states=candidate_states,
        fixed_hubs=fixed_hubs,
        include_assignments=include_assignments,
    )


def plot_route_map(
    origin: Tuple[float, float] | dict[str, Any] | LocationReference,
    destination: Tuple[float, float] | dict[str, Any] | LocationReference,
    *,
    include_tolls: bool = True,
    include_dfc: bool = True,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Render a static PNG highway route map with optional OSM toll plaza and DFC overlays."""
    from server.services.logistics_maps import route_map
    return route_map(
        get_data_store(),
        _location(origin),
        _location(destination),
        include_tolls=include_tolls,
        include_dfc=include_dfc,
        output_dir=settings.OUTPUT_PATH / "maps",
        output_path=Path(output_path) if output_path is not None else None,
    )


def plot_catchment_map(
    mode: str = "isochrone",
    *,
    hub_name: Optional[str] = None,
    hub_kind: str = "auto",
    scope: str = "commercial",
    alpha: float = 0.85,
    beta: float = 1.65,
    custom_port_capacities: Optional[Dict[str, float]] = None,
    state: Optional[str] = None,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Render a static PNG drive-time isochrone map (port/MMLP) or live Huff port hinterland catchment map."""
    from server.services.logistics_maps import catchment_map
    return catchment_map(
        get_data_store(),
        mode,
        hub_name=hub_name,
        hub_kind=hub_kind,
        scope=scope,
        alpha=alpha,
        beta=beta,
        custom_port_capacities=custom_port_capacities,
        state=state,
        output_dir=settings.OUTPUT_PATH / "maps",
        output_path=Path(output_path) if output_path is not None else None,
    )


def plot_hub_network_map(
    optimization: Dict[str, Any], *, output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Draw a result of ``optimize_hub_locations(include_assignments=True)``: hubs and the districts each serves (PNG)."""
    from server.services.logistics_maps import hub_network_map
    return hub_network_map(
        get_data_store(),
        optimization,
        output_dir=settings.OUTPUT_PATH / "maps",
        output_path=Path(output_path) if output_path is not None else None,
    )


# --------------------------------------------------------------------------- #
# Planning studies: freight, warehouse locations, resilience and networks
# --------------------------------------------------------------------------- #


def _planned(calculate: Callable[..., Any], request: Any, fields: Dict[str, Any], progress: Optional[Callable[[str, int, int], None]]) -> Dict[str, Any]:
    """Run a study on a request given as a dict, as keywords, or as a dict with some fields replaced by keywords."""
    from server.services.planning.contract import Progress
    given = request.model_dump(mode="json", exclude_unset=True) if isinstance(request, BaseModel) else dict(request or {})
    return calculate({**given, **fields}, get_data_store(), Progress(progress)).model_dump(mode="json")


def _saved_run(run: Any) -> Any:
    """A saved study from its run.json, the folder that holds it, or its content as a dict."""
    from server.services.planning import exports
    if isinstance(run, (dict, BaseModel)):
        return exports.read_run(run.model_dump(mode="json") if isinstance(run, BaseModel) else run)
    path = Path(run)
    return exports.read_run((path / exports.RUN if path.is_dir() else path).read_bytes())


def compare_freight(request: Optional[Dict[str, Any]] = None, *, progress: Optional[Callable[[str, int, int], None]] = None, **fields: Any) -> Dict[str, Any]:
    """
    Rank ports and modes for the freight of one district, and show what would change the order.

    Example:
        >>> result = gis.compare_freight(origin={"type": "district", "district": "Indore", "state": "Madhya Pradesh"}, tonnes_per_month=500,
        ...                              scenarios=[{"case_id": "no-dahej", "exclude_port_codes": ["PRT-016"]}])
        >>> [(r["port_name"], r["mode"]) for r in result["cases"][0]["totals"]["shortlist"][:2]]

    ``progress`` is called with the stage, the steps done and their number.
    """
    from server.services.planning.freight import compare_freight as calculate
    return _planned(calculate, request, fields, progress)


def plan_warehouses(request: Optional[Dict[str, Any]] = None, *, progress: Optional[Callable[[str, int, int], None]] = None, **fields: Any) -> Dict[str, Any]:
    """Find the best 1-3 new sites of your list for your demand and time limit, by checking every set."""
    from server.services.planning.warehouses import plan_warehouses as calculate
    return _planned(calculate, request, fields, progress)


def assess_resilience(request: Optional[Dict[str, Any]] = None, *, progress: Optional[Callable[[str, int, int], None]] = None, **fields: Any) -> Dict[str, Any]:
    """Compare today with a closed facility or road, a slower road, a new terminal or a new expressway."""
    from server.services.planning.resilience import assess_resilience as calculate
    return _planned(calculate, request, fields, progress)


def plan_network(request: Optional[Dict[str, Any]] = None, *, progress: Optional[Callable[[str, int, int], None]] = None, **fields: Any) -> Dict[str, Any]:
    """Rebuild today's network from your shipments and lanes, and find the least-cost plan within your limits. See ``read_network``."""
    from server.services.planning.network import plan_network as calculate
    return _planned(calculate, request, fields, progress)


def list_road_sections(request: Optional[Dict[str, Any]] = None, **fields: Any) -> Dict[str, Any]:
    """Mapped road sections around a place (``near``, ``radius_km``) or along a route (``origin``, ``destination``), to close or slow down."""
    from server.services.planning.graph_edit import road_sections
    return road_sections({**(request or {}), **fields}, get_data_store())


def read_places(kind: str, source: Any, *, mapping: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """
    Check a CSV file (or DataFrame) of ``sites``, ``demand``, ``facilities`` or ``records``.

    ``records`` in the answer fits into a study once ``ready`` is true; ``issues`` names every problem with its line.
    ``mapping`` says which column holds a field, e.g. ``{"weight": "MT per month"}``.
    """
    from server.services.planning.place_import import read_places as read
    content = source.to_csv(index=False) if hasattr(source, "to_csv") else Path(source).read_bytes()
    found = read(kind, content, get_data_store(), mapping=mapping)
    return {**found.preview(), "records": found.rows}


def read_network(source: Any, *, mapping: Optional[Dict[str, Dict[str, str]]] = None, scenarios: Any = (), compare_without_sites: Any = (),
                 solver_seconds: float = 120.0) -> Dict[str, Any]:
    """
    Check the files of a network study: a folder with study.json and the CSV files, or their texts by file name.

    ``request`` in the answer goes to ``plan_network`` once ``ready`` is true. ``planning_templates()`` has blank files and an example.
    """
    from server.services.planning import network_import
    files = source if isinstance(source, dict) else network_import.files_in(Path(source))
    found = network_import.read_network(files, get_data_store(), mapping=mapping, scenarios=scenarios,
                                        settings={"compare_without_sites": list(compare_without_sites), "solver_seconds": solver_seconds})
    return {**found.preview(), "request": found.request.model_dump(mode="json", exclude_unset=True) if found.request else None}


def export_study(folder: Union[str, Path], *, kind: str, run: Any = None, request: Optional[Dict[str, Any]] = None,
                 result: Optional[Dict[str, Any]] = None, overwrite: bool = False) -> str:
    """
    Write a study to a new folder, in full or not at all.

    ``kind="private"`` has every input, the tables and a page to print. ``kind="shared"`` has only measures without names, places or rates.
    The study is a ``request`` with its ``result``, or a saved ``run`` (its folder, run.json or content).
    """
    from server.models.insight_vocabulary import ToolInputError
    from server.services.planning import exports
    if (run is None) == (request is None or result is None):
        raise ToolInputError("Give either run, or request and result.")
    store = get_data_store()
    study = exports.checked(_saved_run(run), store) if run is not None else exports.run_of(request, result)
    return str(exports.save(exports.files(study, kind, store), folder, overwrite=overwrite))


def open_study(run: Any) -> Dict[str, Any]:
    """A saved study (its folder, run.json or content), marked ``historical`` when data or software changed since."""
    from server.services.planning import exports
    return exports.opened(_saved_run(run), get_data_store())


def rerun_study(run: Any, *, progress: Optional[Callable[[str, int, int], None]] = None) -> Dict[str, Any]:
    """Ask a saved study's question again of today's data. The saved study is not changed."""
    from server.services.planning import exports
    from server.services.planning.contract import Progress
    return exports.rerun(_saved_run(run), get_data_store(), Progress(progress)).model_dump(mode="json")


def planning_options() -> Dict[str, Any]:
    """Port codes, rate names with their defaults, units and limits of the planning studies."""
    from server.services.planning.options import options
    return options(get_data_store())


def planning_templates() -> Dict[str, Dict[str, str]]:
    """Blank CSV files by name, and a small made-up network study."""
    from server.services.planning.options import templates
    return templates()
