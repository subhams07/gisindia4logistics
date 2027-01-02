"""Freight cost and port gravity simulation, for the REST API, the SDK and the MCP tools."""
import math
import re
from numbers import Real
from typing import Any

import pandas as pd
from pydantic import ValidationError

from scripts.analyze import freight_cost_core as freight_core
from scripts.analyze import producer_io
from scripts.analyze.port_hinterland_model import (
    ALL_COMMERCIAL_PORT_COLUMNS, COMMERCIAL_PORT_MATRIX_DATA, NON_MAJOR_PORT_COLUMNS, PORT_MATRIX_DATA,
)
from scripts.clean.dfc_quality import station_warnings
from scripts.clean.name_words import named_by
from scripts.clean.port_names import port_label
from scripts.clean.standardize import clean_state_name
from server.config import settings
from server.models.schemas import (
    FreightCostSimulationRequest, FreightCostSimulationResponse, ModalCostBreakdown, PortGravitySimulationRequest,
)
from server.services.districts import ISLAND_STATES, canonical_state, district_candidates, unknown_district
from server.services.exceptions import (
    AmbiguousError, DataUnavailableError, InvalidRequestError, NotFoundError,
)

PORT_CODE_ALIASES = {
    "inixy": "Deendayal Port (Kandla)", "prt001": "Deendayal Port (Kandla)",
    "inbom": "Mumbai Port", "prt002": "Mumbai Port",
    "innsa": "Jawaharlal Nehru Port (JNPT/Navi Mumbai)", "prt003": "Jawaharlal Nehru Port (JNPT/Navi Mumbai)",
    "inmrm": "Mormugao Port", "prt004": "Mormugao Port",
    "innml": "New Mangalore Port", "prt005": "New Mangalore Port",
    "incok": "Cochin Port", "prt006": "Cochin Port",
    "intut": "V.O. Chidambaranar Port (Tuticorin)", "prt007": "V.O. Chidambaranar Port (Tuticorin)",
    "inmaa": "Chennai Port", "prt008": "Chennai Port",
    "inenr": "Kamarajar Port (Ennore)", "prt009": "Kamarajar Port (Ennore)",
    "invtz": "Visakhapatnam Port", "prt010": "Visakhapatnam Port",
    "inprt": "Paradip Port", "prt011": "Paradip Port",
    "inccu": "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex",
    "prt012": "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex",
    "inmun": "Mundra Port", "prt013": "Mundra Port",
    "inpav": "Pipavav Port", "prt014": "Pipavav Port",
    "inhza": "Hazira Port", "prt015": "Hazira Port",
    "indah": "Dahej Port", "prt016": "Dahej Port",
    "indmq": "Dhamra Port", "prt017": "Dhamra Port",
    "inggv": "Gangavaram Port", "prt018": "Gangavaram Port",
    "inkri": "Krishnapatnam Port", "prt019": "Krishnapatnam Port",
    "inkrk": "Karaikal Port", "prt020": "Karaikal Port",
    "invzj": "Vizhinjam International Seaport", "prt021": "Vizhinjam International Seaport",
    "inkat": "Kattupalli Port", "prt022": "Kattupalli Port",
}


def _normalize_port_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _resolve_port_alias(value: str) -> str:
    norm = _normalize_port_name(value)
    if norm in PORT_CODE_ALIASES:
        return PORT_CODE_ALIASES[norm]
    return port_label(value, settings.DATA_PATH)


def resolve_port_capacity_aliases(custom_port_capacities: dict[str, float] | None) -> dict[str, float] | None:
    """Capacity overrides keyed by official port name, from a name ("Visakhapatnam"), an alias or a UN/LOCODE."""
    if not custom_port_capacities:
        return custom_port_capacities
    ports = list(ALL_COMMERCIAL_PORT_COLUMNS.values())
    resolved: dict[str, float] = {}
    for position, (raw_key, capacity) in enumerate(custom_port_capacities.items(), start=1):
        name = _resolve_port_alias(raw_key)
        if name not in ports:
            matches = named_by(name, ports)
            if len(matches) != 1:
                raise InvalidRequestError(f"Key {position} of custom_port_capacities "
                                          + ("fits several ports" if matches else "is not one of the 22 commercial ports")
                                          + f". Use one of: {', '.join(ports)}.")
            name = ports[matches[0]]
        if name in resolved:
            raise InvalidRequestError("custom_port_capacities names the same port twice.")
        resolved[name] = capacity
    return resolved


def _finite_nonnegative(value, name: str, *, error: type[Exception] = InvalidRequestError) -> float:
    """Reject invalid model inputs/results before JSON can turn them into null."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise error(f"{name} must be finite and nonnegative") from None
    if not math.isfinite(number) or number < 0:
        raise error(f"{name} must be finite and nonnegative")
    return number


def _requested_port_route(
    target_port: str,
    district_row: pd.Series,
    port_matrix_df: pd.DataFrame | None,
) -> tuple[str, float, float]:
    """Resolve a requested major port to its matrix-backed distance and drive time."""
    if port_matrix_df is None:
        raise DataUnavailableError("District-to-port matrix data not loaded")

    # Check island status
    island_flag = district_row.get("is_island", False)
    is_island = (pd.notna(island_flag) and bool(island_flag)) or clean_state_name(district_row.get("state")) in ISLAND_STATES or str(district_row.get("district", "")).lower() in {
        "nicobars", "north and middle andaman", "south andamans", "lakshadweep"
    }
    if is_island:
        raise InvalidRequestError(f"District '{district_row.get('district')}' is an island with no contiguous highway network connection to mainland major ports")

    requested = _resolve_port_alias(target_port)
    if not _normalize_port_name(requested):
        raise InvalidRequestError("target_port must contain letters or digits")
    columns = list(ALL_COMMERCIAL_PORT_COLUMNS.items())
    exact = [pair for pair in columns if _normalize_port_name(pair[1]) == _normalize_port_name(requested)]
    matches = exact or [columns[i] for i in named_by(requested, ALL_COMMERCIAL_PORT_COLUMNS.values())]

    if len(matches) > 1:
        raise AmbiguousError("Ambiguous target_port")
    if not matches:
        supported = ", ".join(ALL_COMMERCIAL_PORT_COLUMNS.values())
        raise NotFoundError(f"Unknown or ambiguous target_port '{target_port}'. Supported values: {supported}")

    time_column, display_name = matches[0]
    distance_column = time_column.replace("drive_hours_to_", "road_km_to_", 1)
    matrix = port_matrix_df

    # Composite match on state + district (and code if available)
    state_str = clean_state_name(district_row["state"])
    dist_str = str(district_row["district"]).lower()
    code_val = district_row.get("district_code")

    m_filter = (matrix["state"].map(clean_state_name) == state_str) & (matrix["district"].astype(str).str.lower() == dist_str)
    if pd.notna(code_val) and "district_code" in matrix.columns:
        numeric_codes = pd.to_numeric(matrix["district_code"], errors="coerce")
        matrix_row = matrix[m_filter & (numeric_codes == float(code_val))]
    else:
        matrix_row = matrix[m_filter]

    if matrix_row.empty:
        raise NotFoundError(f"District '{district_row['district']} ({district_row['state']})' not found in the district-to-port matrix")
    if matrix_row.shape[0] > 1:
        raise AmbiguousError(f"Ambiguous district identity '{district_row['district']} ({district_row['state']})'")

    if time_column not in matrix_row.columns or distance_column not in matrix_row.columns:
        raise DataUnavailableError("Port matrix must be regenerated with distance columns")

    drive_hours = matrix_row.iloc[0][time_column]
    road_distance_km = matrix_row.iloc[0][distance_column]
    return (display_name,
            _freight_source_number(road_distance_km),
            _freight_source_number(drive_hours))


def _freight_source_number(value):
    """Stored numbers are strict; client coercion remains the schema's policy."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise DataUnavailableError("Freight source data is unavailable or invalid.")
    return _finite_nonnegative(value, "Freight source data", error=DataUnavailableError)


def _required_source_text(value, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataUnavailableError(f"Invalid stored {name}")
    return value


def _positive_power(base: float, exponent: float, *, error: type[Exception]) -> float:
    """Keep the legacy utility arithmetic, rejecting overflow and underflow."""
    try:
        value = base ** exponent
    except OverflowError:
        raise error("Gravity input exceeds numerical range") from None
    if not math.isfinite(value) or value <= 0:
        raise error("Gravity input exceeds numerical range")
    return value


def _nearest(frame, longitude: float, latitude: float) -> tuple[float | None, str | None]:
    """Keep the identity of the same station whose distance is used for pricing."""
    from server.services.logistics_insights import geodesic_km
    if frame is None or not {"latitude", "longitude"}.issubset(frame.columns):
        return None, None
    points = frame.dropna(subset=["latitude", "longitude"])
    if points.empty:
        return None, None
    distances = geodesic_km(longitude, latitude, points["longitude"].to_numpy(dtype=float), points["latitude"].to_numpy(dtype=float))
    index = int(distances.argmin())
    return float(distances[index]), points.iloc[index].get("station_name")


def dfc_access(store, longitude: float, latitude: float) -> tuple[float | None, str | None]:
    stations = _loaded(store, "dfc_stations_df")
    km, name = _nearest(stations, longitude, latitude)
    return km, station_warnings(stations).get(name)


def _district_dfc_access(store, state: str, district: str, district_code) -> tuple[float | None, str | None]:
    """Nearest station and any warning. Small test stores without geometry use corridor states."""
    data_dir = getattr(store, "data_dir", None)
    if data_dir is None or not (data_dir / "administrative" / "india_districts_lgd.parquet").is_file():
        return None, None
    from server.services.logistics_insights import _district_key, _district_points
    points = _district_points(store)
    hit = points[points["_key"] == _district_key(state, district_code, district)]
    if hit.empty:
        return None, None
    return dfc_access(store, float(hit["longitude"].iloc[0]), float(hit["latitude"].iloc[0]))


def _loaded(store, name: str):
    """Without the list of stations or terminals, rail would only seem to be out of reach."""
    if (frame := getattr(store, name, None)) is None:
        raise DataUnavailableError("The loaded data has no list of DFC stations or cargo terminals.")
    return frame


def simulate_freight_cost(req: FreightCostSimulationRequest, store) -> dict[str, Any]:
    """Simulate end-to-end freight cost (Road vs Rail vs DFC) for any district with custom economic parameters."""
    # Revalidate a plain Python dump: Pydantic otherwise trusts typed instances,
    # including nested overrides mutated through __dict__ / model_construct.
    try:
        req = FreightCostSimulationRequest.model_validate(req.model_dump(mode="python"))
    except ValidationError:
        raise InvalidRequestError("Request input is invalid.") from None
    if store.travel_time_df is None:
        raise DataUnavailableError("Travel time summary data not loaded")

    df = store.travel_time_df
    if not {"district", "state"}.issubset(df.columns):
        raise DataUnavailableError("Invalid stored district identity")

    # Every supplied identifier is a constraint, never permission to fall back.
    origin_district = req.origin_district
    origin_state = req.origin_state
    if req.origin_district_code is None and origin_district:
        exact_hit = (df.district.astype("string").str.lower() == origin_district.lower()).fillna(False).any()
        if hasattr(store, "data_dir") and getattr(store, "districts_df", None) is not None:
            from server.services.logistics_insights import canonical_district, district_anywhere
            canon_name, canon_state = canonical_district(store, origin_district, origin_state)
            if str(canon_name).lower() != origin_district.lower():
                origin_district = str(canon_name)
                if origin_state is None and canon_state is not None:
                    origin_state = canon_state
            elif origin_state is not None and not exact_hit:
                origin_district = district_anywhere(store, origin_district)

    m = df
    constraints = []
    if req.origin_district_code is not None:
        if "district_code" not in df.columns:
            raise DataUnavailableError("Invalid stored district identity")
        constraints.append(pd.to_numeric(df.district_code, errors="coerce") == req.origin_district_code)
    if origin_district:
        constraints.append(df.district.astype("string").str.lower() == origin_district.lower())
    if origin_state is not None:
        constraints.append(df.state.map(clean_state_name) == canonical_state(origin_state))
    for constraint in constraints:
        m = m[constraint.reindex(m.index).fillna(False)]
    if m.empty:
        identity_constraints = constraints[:int(req.origin_district_code is not None) + int(bool(req.origin_district))]
        if len(constraints) > 1 and any(c.any() for c in identity_constraints):
            raise InvalidRequestError("Conflicting supplied district identifiers")
        raise unknown_district(df, req.origin_district, req.origin_state,
                               f"District '{req.origin_district or req.origin_district_code}' not found with supplied identifiers")
    if len(m) != 1:
        raise AmbiguousError(f"Ambiguous district identity '{req.origin_district or req.origin_district_code}'", candidates=district_candidates(m))
    match = m.iloc[0]

    # Validate source labels before island checks, matrix resolution or costs.
    d_name = _required_source_text(match.get("district"), "district name")
    source_state = _required_source_text(match.get("state"), "state name")
    try:
        st_name = freight_core.normalize_freight_state(source_state)
    except freight_core.SourceValidationError:
        raise DataUnavailableError("Freight source data is unavailable or invalid.") from None

    # Reject islands for land freight
    island_flag = match.get("is_island", False)
    if (pd.notna(island_flag) and bool(island_flag)) or clean_state_name(match["state"]) in ISLAND_STATES:
        raise InvalidRequestError(f"District '{match['district']} ({match['state']})' is an island with no contiguous highway network connection to mainland major ports")

    if req.target_port:
        target_port, road_dist_km, drive_time_hrs = _requested_port_route(
            req.target_port,
            match,
            store.port_matrix_df,
        )
    else:
        target_port = _required_source_text(match.get("nearest_port_name"), "nearest port name")
        road_dist_km = match.get("port_road_distance_km")
        drive_time_hrs = match.get("port_drive_time_hours")
    terminal = match.get("freight_terminal_road_distance_km")
    terminal = None if terminal is None or pd.isna(terminal) else terminal
    parameters = req.custom_parameters.model_dump(mode="python") if req.custom_parameters is not None else None
    payload = req.payload_tons if req.payload_tons is not None else FreightCostSimulationRequest.model_fields["payload_tons"].default
    dfc_km, station_warning = _district_dfc_access(store, st_name, d_name, match.get("district_code"))
    try:
        unit = freight_core.calculate_unit_costs(
            road_dist_km, drive_time_hrs, terminal, st_name, parameters, dfc_station_km=dfc_km,
            dfc_eligible=None if dfc_km is None else freight_core.is_dfc_corridor_eligible(dfc_km, target_port),
        )
        shipment = freight_core.scale_shipment(unit, payload)
    except freight_core.SourceValidationError:
        raise DataUnavailableError("Freight source data is unavailable or invalid.") from None
    except (freight_core.ParameterValidationError, freight_core.ShipmentValidationError):
        raise InvalidRequestError("Freight input is invalid.") from None
    except freight_core.CalculationError:
        # Keep freight's existing overflow compatibility, not routing's policy.
        raise InvalidRequestError("Freight calculation exceeds numerical range.") from None

    def breakdown(mode, total, total_co2):
        return ModalCostBreakdown(
            cost_per_ton_inr=round(mode.cost_per_ton_inr, 1),
            total_shipment_cost_inr=round(total, 1),
            transit_time_hours=round(mode.transit_time_hours, 1),
            co2_kg_per_ton=round(mode.co2_kg_per_ton, 2),
            total_co2_kg=round(total_co2, 2),
        )

    try:
        response = {
            "origin_district": d_name,
            "state": st_name,
            "target_port": target_port,
            "road_distance_km": round(unit.road.distance_km, 1),
            "road": breakdown(unit.road, shipment.road, shipment.road_co2_kg),
            "conventional_rail": breakdown(unit.conventional_rail, shipment.conventional_rail, shipment.conventional_rail_co2_kg),
            "dfc_rail": None if unit.dfc_rail is None else breakdown(unit.dfc_rail, shipment.dfc_rail, shipment.dfc_rail_co2_kg),
            "dfc_station_warnings": [station_warning] if unit.dfc_rail is not None and station_warning else [],
            "optimal_mode": unit.optimal_mode,
            "modal_shift_savings_per_ton_inr": round(unit.modal_shift_savings_per_ton_inr, 1),
            "modal_shift_savings_total_inr": round(shipment.modal_shift_savings_total_inr, 1),
            "modal_shift_savings_pct": round(unit.modal_shift_savings_pct, 1),
            "co2_savings_kg_per_ton": round(unit.co2_savings_kg_per_ton, 2),
            "co2_savings_total_kg": round(shipment.co2_savings_total_kg, 2),
            "co2_savings_pct": round(unit.co2_savings_pct, 1),
            "break_even_distance_km": unit.break_even_distance_km,
        }
        FreightCostSimulationResponse.model_validate(response)
    except ValidationError:
        raise DataUnavailableError("Freight calculation output is invalid.") from None
    return response


def simulate_port_gravity(req: PortGravitySimulationRequest, store) -> list[dict[str, Any]]:
    """Simulate national port market contestability and captured hinterland population under custom parameters."""
    if store.port_matrix_df is None:
        raise DataUnavailableError("Port matrix data not loaded")

    df_matrix = store.port_matrix_df.copy()
    alpha = req.alpha if req.alpha is not None else 0.85
    beta = req.beta if req.beta is not None else 1.65
    alpha = _finite_nonnegative(alpha, "alpha")
    beta = _finite_nonnegative(beta, "beta")

    # Population lookup
    if (store.districts_df is None
            or not {"district_code", "state", "district", "pop_2011"}.issubset(store.districts_df.columns)):
        raise DataUnavailableError("District population data not loaded or invalid")
    # Same join as the batch producer: (state, district_code), then (state, district) for
    # the uncoded districts (Nazul, Shahdara, Mirpur, Muzaffarabad; 2.26 M people) that a code-only lookup dropped.
    for value in store.districts_df["pop_2011"]:  # a stored NaN/inf/negative is corrupt, not "no match"
        _finite_nonnegative(value, "stored district population", error=DataUnavailableError)
    try:
        populations = producer_io.district_population(df_matrix, store.districts_df)
    except ValueError:
        raise DataUnavailableError("District population data not loaded or invalid") from None

    scope = req.scope if req.scope is not None else "commercial"
    if scope not in ("commercial", "major"):
        raise InvalidRequestError("scope must be 'commercial' or 'major'")
    port_data = (COMMERCIAL_PORT_MATRIX_DATA if scope == "commercial" else PORT_MATRIX_DATA).copy()
    custom: dict[str, float] = {}

    if req.custom_port_capacities:
        custom = resolve_port_capacity_aliases(req.custom_port_capacities)
        # In scope='major', retain compatibility for explicit custom capacities on non-major ports.
        non_major_by_name = {name: col for col, name in NON_MAJOR_PORT_COLUMNS.items()}
        for k, (p_name, _) in list(port_data.items()):
            if p_name in custom:
                port_data[k] = (p_name, float(custom[p_name]))
        if scope == "major":
            for p_name, cap in custom.items():
                if p_name in non_major_by_name:
                    col = non_major_by_name[p_name]
                    if col not in df_matrix.columns:
                        raise DataUnavailableError(f"Port matrix lacks column for '{p_name}'")
                    port_data[col] = (p_name, float(cap))

    capacity_utilities = {
        name: _positive_power(cap, alpha, error=InvalidRequestError)
        for name, cap in port_data.values()
    }

    port_cols = [c for c in port_data.keys() if c in df_matrix.columns]

    captured_districts = {p_name: 0 for p_name, _ in port_data.values()}
    captured_pop = {p_name: 0 for p_name, _ in port_data.values()}
    total_valid = 0

    for index, row in df_matrix.iterrows():
        pop = populations.loc[index]
        pop = _finite_nonnegative(0 if pd.isna(pop) else pop, "stored district population", error=DataUnavailableError)

        utilities = {}
        for p_col in port_cols:
            clean_name, _ = port_data[p_col]
            h_val = row.get(p_col)
            if pd.notna(h_val):
                drive_hrs = _finite_nonnegative(h_val, "stored port drive time", error=DataUnavailableError)
                if drive_hrs == 0:
                    continue
                denominator = _positive_power(drive_hrs / 5.0, beta, error=DataUnavailableError)
                u = capacity_utilities[clean_name] / denominator
                custom_port = clean_name in custom
                error = InvalidRequestError if custom_port else DataUnavailableError
                if not math.isfinite(u) or u <= 0:
                    raise error("Gravity input exceeds numerical range")
                utilities[clean_name] = u

        if not utilities:
            continue

        p_winner = max(utilities, key=utilities.get)
        captured_districts[p_winner] += 1
        captured_pop[p_winner] = _finite_nonnegative(
            captured_pop[p_winner] + pop, "stored captured population", error=DataUnavailableError
        )
        total_valid += 1

    out = []
    for p_name, count in captured_districts.items():
        out.append({
            "port_name": p_name,
            "captured_districts_count": count,
            "market_share_districts_pct": round((count / total_valid) * 100.0, 1) if total_valid > 0 else 0.0,
            "captured_population_cr": round(captured_pop[p_name] / 1e7, 2)
        })

    out.sort(key=lambda x: x["captured_districts_count"], reverse=True)
    return out


def _rail_access(store, place) -> dict[str, Any]:
    """How rail and DFC reach one end of a trip: is it a port, and how far are the nearest terminal and DFC station."""
    port = place.source_dataset == "ports.csv" or place.canonical_name in ALL_COMMERCIAL_PORT_COLUMNS.values()
    dfc_km, caution = dfc_access(store, place.longitude, place.latitude)
    if port:
        served = freight_core.is_dfc_served_port(place.canonical_name)
        return {"port": True, "terminal_km": 0.0, "dfc_km": 0.0, "dfc_ok": None if dfc_km is None else served}
    terminal_km, _ = _nearest(_loaded(store, "freight_terminals_df"), place.longitude, place.latitude)
    near = None if dfc_km is None else dfc_km <= freight_core.DFC_MAX_STATION_FEEDER_KM
    return {"port": False, "warning": caution, "terminal_km": terminal_km, "dfc_km": dfc_km, "dfc_ok": near}


def simulate_od_freight_cost(
    origin: dict[str, Any],
    destination: dict[str, Any],
    *,
    payload_tons: float = 20.0,
    custom_parameters: dict[str, Any] | None = None,
    store=None,
) -> dict[str, Any]:
    """Compare Road vs Conventional Rail vs DFC freight cost between ANY two routable locations."""
    from server.models.phase1 import HighwayRoutePlanRequest
    from server.services import routing_facade

    route_req = HighwayRoutePlanRequest.model_validate({
        "origin": origin,
        "destination": destination,
        "vehicle_type": "MAV_20T",
        "geometry_detail": "none",
    })
    route = routing_facade.plan_highway_route(route_req, store=store)
    orig_state = route.origin.state
    dest_state = route.destination.state
    if not orig_state:
        from server.services.logistics_insights import locate_point
        located = locate_point(store, route.origin.latitude, route.origin.longitude)
        orig_state = located.get("state")
    if not dest_state:
        from server.services.logistics_insights import locate_point
        located = locate_point(store, route.destination.latitude, route.destination.longitude)
        dest_state = located.get("state")
    if not orig_state:
        raise InvalidRequestError("Origin coordinates lie outside India's state boundaries.")
    canonical_orig_state = freight_core.normalize_freight_state(orig_state)
    canonical_dest_state = freight_core.normalize_freight_state(dest_state) if dest_state else None

    # Rail needs a truck leg at each inland end; a port has its own siding. The model charges the shipper's end first,
    # so an import (port to inland) is costed like the same trip outwards.
    ends = [_rail_access(store, route.origin), _rail_access(store, route.destination)]
    if ends[0]["port"] and not ends[1]["port"]:
        ends.reverse()
    shipper, other = ends
    dfc_eligible = None if None in (shipper["dfc_ok"], other["dfc_ok"]) else shipper["dfc_ok"] and other["dfc_ok"]
    try:
        unit = freight_core.calculate_unit_costs(
            route.distance_km, route.drive_time_hours, shipper["terminal_km"], canonical_orig_state, custom_parameters,
            dfc_eligible=dfc_eligible, dfc_station_km=shipper["dfc_km"],
            inland_destination=not other["port"], destination_terminal_km=other["terminal_km"],
            destination_dfc_station_km=other["dfc_km"],
        )
        shipment = freight_core.scale_shipment(unit, payload_tons)
    except (freight_core.ParameterValidationError, freight_core.ShipmentValidationError):
        raise InvalidRequestError("Freight input is invalid.") from None
    except freight_core.CalculationError:
        raise InvalidRequestError("Freight calculation exceeds numerical range.") from None

    def breakdown(mode, total, total_co2):
        return {
            "cost_per_ton_inr": round(mode.cost_per_ton_inr, 1),
            "total_shipment_cost_inr": round(total, 1),
            "transit_time_hours": round(mode.transit_time_hours, 1),
            "co2_kg_per_ton": round(mode.co2_kg_per_ton, 2),
            "total_co2_kg": round(total_co2, 2),
        }

    return {
        "origin": route.origin.model_dump(mode="json"),
        "destination": route.destination.model_dump(mode="json"),
        "origin_state": canonical_orig_state,
        "destination_state": canonical_dest_state,
        "road_distance_km": round(unit.road.distance_km, 1),
        "road": breakdown(unit.road, shipment.road, shipment.road_co2_kg),
        "conventional_rail": breakdown(unit.conventional_rail, shipment.conventional_rail, shipment.conventional_rail_co2_kg),
        "dfc_rail": None if unit.dfc_rail is None else breakdown(unit.dfc_rail, shipment.dfc_rail, shipment.dfc_rail_co2_kg),
        "dfc_station_warnings": list(dict.fromkeys(end["warning"] for end in ends if end.get("warning"))) if unit.dfc_rail is not None else [],
        "optimal_mode": unit.optimal_mode,
        "modal_shift_savings_per_ton_inr": round(unit.modal_shift_savings_per_ton_inr, 1),
        "modal_shift_savings_total_inr": round(shipment.modal_shift_savings_total_inr, 1),
        "modal_shift_savings_pct": round(unit.modal_shift_savings_pct, 1),
        "co2_savings_kg_per_ton": round(unit.co2_savings_kg_per_ton, 2),
        "co2_savings_total_kg": round(shipment.co2_savings_total_kg, 2),
        "co2_savings_pct": round(unit.co2_savings_pct, 1),
        "break_even_distance_km": unit.break_even_distance_km,
        "truck_legs_km": {
            "rail": round(unit.first_mile_km + unit.last_mile_km, 1),
            "dfc": None if unit.dfc_rail is None else round(unit.dfc_first_mile_km + unit.dfc_last_mile_km, 1),
        },
        "route_quality": route.route_quality.model_dump(mode="json"),
    }
