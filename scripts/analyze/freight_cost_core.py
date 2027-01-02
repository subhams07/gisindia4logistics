"""Pure, unrounded freight model shared by live and batch adapters.

Costs are INR/tonne, distances km, times hours, shipment quantity tonnes.
Tolls are a continuous distance/spacing heuristic, not matched toll plazas.
Telescopic rates and DFC eligibility are model assumptions, not official tariffs
or verified rail routes. Break-even distance is solved analytically from the
active cost parameters. DFC eligibility combines station proximity (<= 150 km)
and a DFC-served port when station data is supplied, and the truck leg to that
station is charged; without station data it falls back to corridor states. State normalization uses the
existing helper at an explicit boundary; calculate_unit_costs requires its
canonical spelling.
"""

from dataclasses import dataclass, fields
from collections.abc import Mapping
import math
from numbers import Real


@dataclass
class FreightCostParameters:
    # Road Trucking Parameters
    road_linehaul_rate: float = 3.30        # INR / tonne-km
    road_handling_cost: float = 140.0       # INR / tonne (loading + unloading)
    toll_cost_per_plaza: float = 340.0      # INR per plaza per commercial truck
    truck_payload_tons: float = 20.0        # Commercial truck payload capacity in MT
    toll_spacing_km: float = 65.0           # Average distance between highway toll plazas in km

    # Conventional Indian Railways Parameters
    rail_base_class_rate: float = 1.55      # Base telescopic rate factor (IR Class 120/140)
    rail_first_mile_rate: float = 4.20      # INR / tonne-km to nearest Goods Shed / GCT
    rail_first_mile_handling: float = 120.0 # INR / tonne for feeder handling
    rail_handling_and_siding: float = 220.0 # INR / tonne for siding charges + terminal handling
    rail_commercial_speed_kmh: float = 25.0 # Average commercial freight train speed in km/h
    rail_yard_detention_hours: float = 12.0 # Marshalling & yard detention delay in hours
    rail_circuity_factor: float = 1.08      # Rail network distance circuity vs highway

    # Dedicated Freight Corridor (DFC) Parameters
    dfc_linehaul_rate: float = 1.12         # INR / tonne-km (heavy haul double-stack container traction)
    dfc_handling_cost: float = 180.0        # INR / tonne for automated MMLP / GCT handling
    dfc_commercial_speed_kmh: float = 60.0  # Commercial average speed in km/h
    dfc_yard_transfer_hours: float = 3.0    # Transfer & feeder interchange delay in hours
    dfc_circuity_factor: float = 1.02       # DFC alignment circuity vs highway

    # Financial & Working Capital Parameters
    inventory_holding_rate: float = 7.50    # INR / tonne-hour (cargo time value & working capital)

    # Road and conventional rail follow NITI Aayog & RMI, Fast Tracking Freight in India (June 2021).
    # The separate DFC factor is a modelling assumption.
    road_co2_g_per_tkm: float = 101.0       # g CO2 / tonne-km (road HDV freight)
    rail_co2_g_per_tkm: float = 11.5        # g CO2 / tonne-km (conventional rail freight)
    dfc_co2_g_per_tkm: float = 9.5          # g CO2 / tonne-km (electrified heavy-haul double-stack DFC assumption)


def ir_telescopic_freight_rate(distance_km: float, base_class_rate: float = 1.55) -> float:
    """Computes Indian Railways telescopic freight tariff per tonne."""
    if distance_km <= 100:
        return distance_km * (base_class_rate * 1.35)
    elif distance_km <= 500:
        return 100 * (base_class_rate * 1.35) + (distance_km - 100) * (base_class_rate * 1.10)
    elif distance_km <= 1000:
        return 100 * (base_class_rate * 1.35) + 400 * (base_class_rate * 1.10) + (distance_km - 500) * (base_class_rate * 0.90)
    else:
        return 100 * (base_class_rate * 1.35) + 400 * (base_class_rate * 1.10) + 500 * (base_class_rate * 0.90) + (distance_km - 1000) * (base_class_rate * 0.75)


class FreightCoreError(ValueError):
    """Core-only failure; transport adapters decide public policy separately."""


class ParameterValidationError(FreightCoreError):
    category = "parameters"


class SourceValidationError(FreightCoreError):
    category = "source"


class ShipmentValidationError(FreightCoreError):
    category = "shipment"


class CalculationError(FreightCoreError):
    category = "calculation"


@dataclass(frozen=True)
class CostComponents:
    """What the unit cost of a mode is made of, in INR per tonne. The six parts add up to that cost.

    ``access_*`` is the truck leg between a shipper and the rail terminal, at each end that has one.
    ``inventory_time`` values the hours in transit: no carrier invoices it.
    """

    linehaul: float
    tolls: float
    access_haulage: float
    access_handling: float
    handling: float
    inventory_time: float


@dataclass(frozen=True)
class ModeUnitCost:
    cost_per_ton_inr: float
    transit_time_hours: float
    distance_km: float
    co2_kg_per_ton: float = 0.0
    components: CostComponents | None = None


@dataclass(frozen=True)
class FreightUnitResult:
    road: ModeUnitCost
    conventional_rail: ModeUnitCost
    dfc_rail: ModeUnitCost | None
    optimal_mode: str
    modal_shift_savings_per_ton_inr: float
    modal_shift_savings_pct: float
    break_even_distance_km: float | None
    first_mile_km: float
    first_mile_fallback_used: bool
    last_mile_km: float = 0.0
    dfc_first_mile_km: float | None = None
    dfc_last_mile_km: float | None = None
    co2_savings_kg_per_ton: float = 0.0
    co2_savings_pct: float = 0.0


@dataclass(frozen=True)
class ShipmentCosts:
    """Total INR and kg CO2 for independently supplied shipment quantity, not capacity."""

    shipment_tons: float
    road: float
    conventional_rail: float
    dfc_rail: float | None
    modal_shift_savings_total_inr: float
    road_co2_kg: float = 0.0
    conventional_rail_co2_kg: float = 0.0
    dfc_rail_co2_kg: float | None = None
    co2_savings_total_kg: float = 0.0


_POSITIVE_PARAMETERS = frozenset({
    "truck_payload_tons", "toll_spacing_km", "rail_commercial_speed_kmh",
    "dfc_commercial_speed_kmh", "rail_circuity_factor", "dfc_circuity_factor",
})
_DFC_STATES = frozenset({
    "Uttar Pradesh", "Haryana", "Rajasthan", "Gujarat", "Maharashtra",
    "Punjab", "Bihar",
})
# Ports on the Western DFC (Dadri-JNPT) or its Gujarat feeder lines. Kolkata is not one: the Eastern DFC ends at
# Sonnagar in Bihar, about 490 km short of it (data/rail/dfc_network.geojson).
DFC_SERVED_PORTS = frozenset({
    "Jawaharlal Nehru Port (JNPT/Navi Mumbai)",
    "Mumbai Port",
    "Deendayal Port (Kandla)",
    "Mundra Port",
    "Pipavav Port",
    "Hazira Port",
    "Dahej Port",
})
DFC_MAX_STATION_FEEDER_KM = 150.0
# Road km per straight-line km to a DFC station: the median of districts 30-200 km from their nearest freight
# terminal in nh_district_travel_time_summary.csv (554 districts, 2026-12).
DFC_FEEDER_ROAD_FACTOR = 1.4
MAX_TERMINAL_KM = 100.0
MISSING_TERMINAL_KM = 50.0


def is_dfc_served_port(port_name: str | None) -> bool:
    if not isinstance(port_name, str) or not port_name.strip():
        return False
    return port_name.strip() in DFC_SERVED_PORTS


def is_dfc_corridor_eligible(min_dfc_station_km: float | None, target_port: str | None) -> bool:
    """True when origin is within DFC_MAX_STATION_FEEDER_KM of a DFC station and target_port is DFC-served."""
    if min_dfc_station_km is None or isinstance(min_dfc_station_km, bool):
        return False
    try:
        dist = float(min_dfc_station_km)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(dist) and 0.0 <= dist <= DFC_MAX_STATION_FEEDER_KM and is_dfc_served_port(target_port)


def _first_distance_at_or_below(a_road, b_road, segments):
    """Smallest d >= 0 where a mode (segments of d_from, d_to, intercept, slope) costs no more than road; else None."""
    for d_from, d_to, a, b in segments:
        if (a - a_road) + (b - b_road) * d_from <= 0.0:
            return d_from
        if b < b_road:
            crossing = (a - a_road) / (b_road - b)
            if crossing <= d_to + 1e-9:
                return crossing
    return None


def solve_break_even_distance_km(
    p: FreightCostParameters,
    first_mile_km: float,
    effective_road_speed_kmh: float,
    *,
    dfc_eligible: bool,
    dfc_first_mile_km: float | None = None,
    last_mile_cost: float = 0.0,
    dfc_last_mile_cost: float = 0.0,
) -> float | None:
    """The shortest highway distance (km, 1 decimal) at which conventional rail or DFC costs no more than road.

    0.0 means rail is already no dearer at any distance from zero; None means it never catches up with road
    (for example with zero road rates). Road and DFC are linear in highway distance; conventional rail is linear
    within each of the four telescopic brackets of rail distance (0-100, 100-500, 500-1000, over 1000 km).
    """
    road_speed = effective_road_speed_kmh if effective_road_speed_kmh > 0 else 60.0
    a_road = p.road_handling_cost
    b_road = (
        p.road_linehaul_rate
        + (p.toll_cost_per_plaza / p.truck_payload_tons) / p.toll_spacing_km
        + p.inventory_holding_rate / road_speed
    )
    a_rail = (_feeder_cost(p, first_mile_km) + last_mile_cost + p.rail_handling_and_siding
              + p.rail_yard_detention_hours * p.inventory_holding_rate)
    factor, rate = p.rail_circuity_factor, p.rail_base_class_rate
    time_slope = factor * p.inventory_holding_rate / p.rail_commercial_speed_kmh
    rail = []
    for low, high, multiple in ((0.0, 100.0, 1.35), (100.0, 500.0, 1.10), (500.0, 1000.0, 0.90), (1000.0, math.inf, 0.75)):
        intercept = ir_telescopic_freight_rate(low, rate) - low * rate * multiple
        rail.append((low / factor, high / factor, a_rail + intercept, rate * multiple * factor + time_slope))
    distances = [_first_distance_at_or_below(a_road, b_road, rail)]
    if dfc_eligible:
        a_dfc = (_feeder_cost(p, first_mile_km if dfc_first_mile_km is None else dfc_first_mile_km) + dfc_last_mile_cost
                 + p.dfc_handling_cost + p.dfc_yard_transfer_hours * p.inventory_holding_rate)
        b_dfc = p.dfc_circuity_factor * (p.dfc_linehaul_rate + p.inventory_holding_rate / p.dfc_commercial_speed_kmh)
        distances.append(_first_distance_at_or_below(a_road, b_road, [(0.0, math.inf, a_dfc, b_dfc)]))
    reached = [d for d in distances if d is not None and math.isfinite(d)]
    return round(float(min(reached)), 1) if reached else None


def _number(value, name, error_type, *, positive=False):
    # Do not silently coerce strings, booleans, complex or missing values.
    if isinstance(value, bool) or not isinstance(value, Real):
        raise error_type(f"{name} must be a real finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError, TypeError):
        raise error_type(f"{name} exceeds numerical range") from None
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        bound = "positive" if positive else "nonnegative"
        raise error_type(f"{name} must be finite and {bound}")
    return number


def resolve_parameters(parameters=None) -> FreightCostParameters:
    """Copy/validate current values, never cache a mutable dataclass.

    A mapping is an override boundary: None entries retain defaults and unknown
    keys fail even when their value is None. A dataclass is a complete parameter
    set: every actual field must be valid (including after caller mutation).
    The relocated legacy constructor itself remains unchanged/unvalidated.
    """
    defaults = FreightCostParameters()
    names = {field.name for field in fields(defaults)}
    if parameters is None:
        values = {name: getattr(defaults, name) for name in names}
    elif isinstance(parameters, FreightCostParameters):
        values = {name: getattr(parameters, name) for name in names}
    elif isinstance(parameters, Mapping):
        if any(name not in names for name in parameters):
            raise ParameterValidationError("Unknown freight parameter key")
        values = {
            name: parameters[name] if name in parameters and parameters[name] is not None
            else getattr(defaults, name) for name in names
        }
    else:
        raise ParameterValidationError("Expected FreightCostParameters or an override mapping")
    return FreightCostParameters(**{
        name: _number(value, name, ParameterValidationError,
                      positive=name in _POSITIVE_PARAMETERS)
        for name, value in values.items()
    })


def normalize_freight_state(state: str) -> str:
    """Pure boundary using the actual shared alias policy, never a new table."""
    from scripts.clean.standardize import clean_state_name

    if not isinstance(state, str) or not state.strip():
        raise SourceValidationError("state must be a recognized state name")
    normalized = clean_state_name(state)
    if normalized is None:
        raise SourceValidationError("state must be a recognized state name")
    return normalized


def _feeder_cost(p: FreightCostParameters, km: float) -> float:
    """INR/tonne for one truck leg between the shipper and a rail terminal."""
    return km * p.rail_first_mile_rate + p.rail_first_mile_handling


def _terminal_leg(km, name, cap_km=MAX_TERMINAL_KM):
    """(km, fallback used) of a truck leg to a terminal: missing is 50 km, longer observations are priced up to ``cap_km``."""
    if km is None:
        return MISSING_TERMINAL_KM, True
    if isinstance(km, Real) and not isinstance(km, bool):
        try:
            if math.isnan(km):
                return MISSING_TERMINAL_KM, True
        except (OverflowError, TypeError, ValueError):
            raise SourceValidationError(f"{name} exceeds numerical range") from None
    km = _number(km, name, SourceValidationError)
    return (km if cap_km is None else min(km, cap_km)), False


def _calculated(value, name):
    return _number(value, name, CalculationError)


def _signed(value, name):
    """A finite result of either sign, for a difference that can go the other way."""
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise CalculationError(f"{name} must be a real finite number")
    return float(value)


def calculate_unit_costs(
    road_km: float,
    drive_hours: float,
    terminal_km: float | None,
    state: str,
    parameters: FreightCostParameters | Mapping | None = None,
    *,
    dfc_eligible: bool | None = None,
    dfc_station_km: float | None = None,
    inland_destination: bool = False,
    destination_terminal_km: float | None = None,
    destination_dfc_station_km: float | None = None,
    terminal_cap_km: float | None = MAX_TERMINAL_KM,
) -> FreightUnitResult:
    """Validate source/model inputs and calculate unrounded per-tonne costs.

    State must already be canonical (normalize_freight_state is the separate
    boundary). Only None/numeric NaN terminal observations are missing; all
    other invalid observations fail. First-mile observations are priced up to
    ``terminal_cap_km`` (100 km; None prices the whole leg), with 50 km used for
    missing values. When ``dfc_eligible`` is supplied (from spatial proximity to
    DFC stations + DFC-served destination corridor), it governs DFC
    availability; otherwise state membership is used.
    ``dfc_station_km`` is the straight line to the DFC station; its truck leg is
    then charged in full (1.4 road km per km), else DFC shares rail's first mile.
    A port has its own rail siding. An ``inland_destination`` does not, so rail
    and DFC also pay a truck leg there, by the same rules as at the origin.
    ``break_even_distance_km`` is solved analytically from the active parameters.
    CO2 savings compare the cheapest mode with road and are negative when it emits more.
    """
    p = resolve_parameters(parameters)
    if terminal_cap_km is not None:
        terminal_cap_km = _number(terminal_cap_km, "terminal_cap_km", ParameterValidationError)
    road_km = _number(road_km, "road_km", SourceValidationError)
    drive_hours = _number(drive_hours, "drive_hours", SourceValidationError)
    canonical = normalize_freight_state(state)
    if state != canonical:
        raise SourceValidationError("state must use canonical spelling; normalize at the boundary")
    first_mile_km, fallback = _terminal_leg(terminal_km, "terminal_km", terminal_cap_km)
    dfc_first_mile_km = first_mile_km if dfc_station_km is None else (
        _number(dfc_station_km, "dfc_station_km", SourceValidationError) * DFC_FEEDER_ROAD_FACTOR)
    last_mile_km = dfc_last_mile_km = last_mile_cost = dfc_last_mile_cost = 0.0
    if inland_destination:
        last_mile_km, _ = _terminal_leg(destination_terminal_km, "destination_terminal_km", terminal_cap_km)
        dfc_last_mile_km = last_mile_km if destination_dfc_station_km is None else (
            _number(destination_dfc_station_km, "destination_dfc_station_km", SourceValidationError) * DFC_FEEDER_ROAD_FACTOR)
        last_mile_cost = _calculated(_feeder_cost(p, last_mile_km), "last mile cost")
        dfc_last_mile_cost = _calculated(_feeder_cost(p, dfc_last_mile_km), "DFC last mile cost")
    access_handling = p.rail_first_mile_handling * (2.0 if inland_destination else 1.0)

    # Check intermediates too: even zero rates must not hide distance/time or
    # divisor overflow. Keep arithmetic order identical to existing live model.
    road_linehaul = _calculated(road_km * p.road_linehaul_rate, "road linehaul")
    toll_count = _calculated(road_km / p.toll_spacing_km, "continuous toll count")
    toll_per_ton = _calculated(p.toll_cost_per_plaza / p.truck_payload_tons, "toll per tonne")
    road_tolls = _calculated(toll_count * toll_per_ton, "road tolls")
    road_time = _calculated(drive_hours * p.inventory_holding_rate, "road time cost")
    road_cost = _calculated(road_linehaul + road_tolls + road_time + p.road_handling_cost, "road cost")
    road_co2 = _calculated(_calculated(road_km * p.road_co2_g_per_tkm, "road CO2 factor") / 1000.0, "road CO2")
    first_mile_cost = _calculated(_feeder_cost(p, first_mile_km), "first mile cost")
    rail_dist = _calculated(road_km * p.rail_circuity_factor, "rail distance")
    rail_tariff = _calculated(ir_telescopic_freight_rate(rail_dist, p.rail_base_class_rate), "rail tariff")
    rail_hours = _calculated(rail_dist / p.rail_commercial_speed_kmh + p.rail_yard_detention_hours, "rail time")
    rail_time = _calculated(rail_hours * p.inventory_holding_rate, "rail time cost")
    rail_cost = _calculated(first_mile_cost + rail_tariff + p.rail_handling_and_siding + rail_time + last_mile_cost, "rail cost")
    rail_feeder_km = _calculated(first_mile_km + last_mile_km, "rail feeder distance")
    rail_co2 = _calculated(
        (_calculated(rail_dist * p.rail_co2_g_per_tkm, "rail linehaul CO2")
         + _calculated(rail_feeder_km * p.road_co2_g_per_tkm, "rail feeder CO2")) / 1000.0,
        "rail CO2",
    )
    road = ModeUnitCost(road_cost, drive_hours, road_km, road_co2,
                        CostComponents(road_linehaul, road_tolls, 0.0, 0.0, p.road_handling_cost, road_time))
    rail = ModeUnitCost(rail_cost, rail_hours, rail_dist, rail_co2,
                        CostComponents(rail_tariff, 0.0, rail_feeder_km * p.rail_first_mile_rate, access_handling,
                                       p.rail_handling_and_siding, rail_time))
    dfc = None
    modes = {"Road Trucking": road_cost, "Conventional Rail": rail_cost}
    mode_co2 = {"Road Trucking": road_co2, "Conventional Rail": rail_co2}
    eligible = (canonical in _DFC_STATES) if dfc_eligible is None else bool(dfc_eligible)
    if eligible:
        dfc_dist = _calculated(road_km * p.dfc_circuity_factor, "DFC distance")
        dfc_tariff = _calculated(dfc_dist * p.dfc_linehaul_rate, "DFC linehaul")
        dfc_hours = _calculated(dfc_dist / p.dfc_commercial_speed_kmh + p.dfc_yard_transfer_hours, "DFC time")
        dfc_time = _calculated(dfc_hours * p.inventory_holding_rate, "DFC time cost")
        dfc_first_cost = _calculated(_feeder_cost(p, dfc_first_mile_km), "DFC first mile cost")
        dfc_cost = _calculated(
            dfc_first_cost + dfc_tariff + p.dfc_handling_cost + dfc_time + dfc_last_mile_cost, "DFC cost")
        dfc_feeder_km = _calculated(dfc_first_mile_km + dfc_last_mile_km, "DFC feeder distance")
        dfc_co2 = _calculated(
            (_calculated(dfc_dist * p.dfc_co2_g_per_tkm, "DFC linehaul CO2")
             + _calculated(dfc_feeder_km * p.road_co2_g_per_tkm, "DFC feeder CO2")) / 1000.0,
            "DFC CO2",
        )
        dfc = ModeUnitCost(dfc_cost, dfc_hours, dfc_dist, dfc_co2,
                           CostComponents(dfc_tariff, 0.0, dfc_feeder_km * p.rail_first_mile_rate, access_handling,
                                          p.dfc_handling_cost, dfc_time))
        modes["Dedicated Freight Corridor (DFC)"] = dfc_cost
        mode_co2["Dedicated Freight Corridor (DFC)"] = dfc_co2
    winner = min(modes, key=modes.get)
    savings = _calculated(max(road_cost - modes[winner], 0.0), "unit savings")
    savings_pct = _calculated((savings / road_cost) * 100.0 if road_cost > 0 else 0.0, "savings percent")
    co2_savings = _signed(road_co2 - mode_co2[winner], "unit CO2 savings")
    co2_savings_pct = _signed((co2_savings / road_co2) * 100.0 if road_co2 > 0 else 0.0, "CO2 savings percent")
    eff_speed = (road_km / drive_hours) if (road_km > 0 and drive_hours > 0) else 60.0
    break_even = solve_break_even_distance_km(
        p, first_mile_km, eff_speed, dfc_eligible=eligible, dfc_first_mile_km=dfc_first_mile_km,
        last_mile_cost=last_mile_cost, dfc_last_mile_cost=dfc_last_mile_cost)
    return FreightUnitResult(road, rail, dfc, winner, savings, savings_pct, break_even, first_mile_km, fallback,
                             last_mile_km, dfc_first_mile_km if eligible else None,
                             dfc_last_mile_km if eligible else None, co2_savings, co2_savings_pct)


def scale_shipment(result: FreightUnitResult, shipment_tons: float) -> ShipmentCosts:
    """Scale validated unit costs and CO2 emissions separately; capacity never changes here.

    Quantity must be positive and finite. Nonfinite totals are calculation
    failures, not source/parameter errors; no public error mapping is implied.
    """
    quantity = _number(shipment_tons, "shipment_tons", ShipmentValidationError, positive=True)
    if not isinstance(result, FreightUnitResult):
        raise CalculationError("Expected FreightUnitResult")

    def total(mode, name):
        if not isinstance(mode, ModeUnitCost):
            raise CalculationError(f"Invalid {name} result")
        cost = _calculated(mode.cost_per_ton_inr, f"{name} unit cost")
        return _calculated(cost * quantity, f"{name} shipment cost")

    def total_co2(mode, name):
        co2 = _calculated(mode.co2_kg_per_ton, f"{name} unit CO2")
        return _calculated(co2 * quantity, f"{name} shipment CO2")

    savings = _calculated(result.modal_shift_savings_per_ton_inr, "unit savings")
    co2_savings = _signed(result.co2_savings_kg_per_ton, "unit CO2 savings")
    return ShipmentCosts(
        quantity, total(result.road, "road"), total(result.conventional_rail, "rail"),
        None if result.dfc_rail is None else total(result.dfc_rail, "DFC"),
        _calculated(savings * quantity, "shipment savings"),
        total_co2(result.road, "road"), total_co2(result.conventional_rail, "rail"),
        None if result.dfc_rail is None else total_co2(result.dfc_rail, "DFC"),
        _signed(co2_savings * quantity, "shipment CO2 savings"),
    )
