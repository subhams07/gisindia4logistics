"""Compare ports and modes for the freight of one district: a baseline and up to five changed cases.

Prices come from the shared freight core on the published district-port matrix, so the baseline equals the published
modal split. What this adds: every selected port with every mode, the parts of each price, the listed rail terminal with
its evidence, reasons for whatever is left out, and what would have to change for another choice to win.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from datetime import date
import functools
from typing import Any

import pandas as pd

from scripts.analyze import freight_cost_core as core
from scripts.analyze import producer_io
from scripts.analyze.port_hinterland_model import ALL_COMMERCIAL_PORT_COLUMNS
from scripts.clean.dfc_quality import station_warnings
from server.models.insight_vocabulary import ToolInputError
from server.models.planning import BASELINE, FreightPlanRequest, PlanningCase, PlanningResult, PlanningWarning
from server.services.exceptions import (
    AmbiguousLocationError, DataIntegrityError, DataUnavailableError, InvalidLocationError, LocationNotFoundError,
)
from server.services.freight import PORT_CODE_ALIASES, _resolve_port_alias
from server.services.planning import evidence
from server.services.planning.contract import Progress, delta, envelope, finite, rupees_apart, stage4_run, validated, warning
from server.services.planning.places import shown

NEAR_TIE_INR = 1.0
CLOSE_PERCENT = 5.0
MODE_LABELS = {"road": "Road Trucking", "rail": "Conventional Rail", "dfc": "Dedicated Freight Corridor (DFC)"}
_MODE_BY_LABEL = {label: mode for mode, label in MODE_LABELS.items()}
OUTSIDE_SCOPE = ("ocean freight, port dwell and terminal charges at the port", "taxes, insurance and packing",
                 "rail or DFC schedules and wagon availability")


@dataclass(frozen=True)
class Port:
    code: str
    name: str
    hours_column: str


@dataclass(frozen=True)
class Origin:
    """A district as the freight model sees it: its published road access and its nearest rail and DFC points."""
    state: str
    district: str
    district_code: int | None
    island: bool
    terminal_name: str | None
    terminal_km: float | None
    dfc_station_name: str | None
    dfc_station_km: float | None
    published_port: str | None
    links: dict[str, tuple[float | None, float | None]]   # port code -> (road km, road hours)
    dfc_warning: str | None = None


@dataclass(frozen=True)
class Settings:
    """The effective inputs of one case, after inheriting from the baseline."""
    rates: dict[str, float]
    feeder_policy: str = "published"
    feeder_km: float | None = None
    max_transit_hours: float | None = None
    without_ports: frozenset[str] = frozenset()
    without_modes: frozenset[str] = frozenset()


@functools.lru_cache(maxsize=1)
def ports() -> dict[str, Port]:
    """The 22 commercial ports by hub code, each tied to its column of the published matrix."""
    column = {name: col for col, name in ALL_COMMERCIAL_PORT_COLUMNS.items()}
    return {f"PRT-{key[3:]}": Port(f"PRT-{key[3:]}", name, column[name])
            for key, name in sorted(PORT_CODE_ALIASES.items()) if key.startswith("prt")}


def port_codes(store, selected: Iterable[str] | None, field: str = "port_codes") -> list[str]:
    """Hub codes for codes, UN/LOCODEs, names or registered aliases, without repeats and in code order."""
    if selected is None:
        return list(ports())
    wanted = set()
    for position, value in enumerate(selected):
        code = _port_code(store, value)
        if code is None:
            raise ToolInputError(f"{field}[{position}] is not one of the 22 commercial ports. Use a code from "
                                 f"PRT-001 to PRT-022, a UN/LOCODE or the port's name.")
        wanted.add(code)
    return sorted(wanted)


def _port_code(store, value: str) -> str | None:
    """A code, name or alias, or words that only one port has in its name, as in every other tool. Part of a word is not enough."""
    from server.models.phase1 import HubLocation
    from server.services import routing_facade

    if not isinstance(value, str) or not value.strip():
        return None
    by_name = {p.name: p.code for p in ports().values()}
    code = by_name.get(_resolve_port_alias(value))
    if code is None:
        try:
            found = routing_facade._service_for_store(store).resolver.resolve(HubLocation(hub_type="port", name=value), store)
        except (LocationNotFoundError, InvalidLocationError, AmbiguousLocationError, DataIntegrityError):
            return None
        code = by_name.get(found.canonical_name)
    return code


# --------------------------------------------------------------------------- #
# Origins from the published tables
# --------------------------------------------------------------------------- #


@functools.lru_cache(maxsize=2)
def _origins_cached(data_dir: str, stamp: tuple, store_ref) -> dict[tuple, Origin]:
    from server.services.logistics_insights import district_table

    store = store_ref.store
    table = district_table(store)
    stations = producer_io.district_dfc_station(table, data_dir)
    warnings = station_warnings(store.dfc_stations_df) if getattr(store, "dfc_stations_df", None) is not None else {}
    out = {}
    for position, row in enumerate(table.to_dict("records")):
        links = {}
        for port in ports().values():
            km_column = port.hours_column.replace("drive_hours_to_", "road_km_to_", 1)
            links[port.code] = (finite(row.get(km_column)), finite(row.get(port.hours_column)))
        code = finite(row.get("district_code"))
        named = row.get("nearest_freight_terminal_name")
        dfc_km = None if stations is None else finite(stations["dfc_station_km"].iloc[position])
        dfc_name = None if stations is None or dfc_km is None else stations["dfc_station_name"].iloc[position]
        published = row.get("nearest_port_name")
        out[row["_key"]] = Origin(
            state=str(row["state"]), district=str(row["district"]), district_code=None if code is None else int(code),
            island=bool(row.get("is_island")) if pd.notna(row.get("is_island")) else producer_io.is_island_state(row["state"]),
            terminal_name=str(named) if pd.notna(named) else None,
            terminal_km=finite(row.get("freight_terminal_road_distance_km")),
            dfc_station_name=str(dfc_name) if dfc_name is not None and pd.notna(dfc_name) else None, dfc_station_km=dfc_km,
            published_port=str(published) if pd.notna(published) else None, links=links, dfc_warning=warnings.get(dfc_name))
    return out


class _StoreRef:
    """Lets a cache key hold a store by identity without comparing tables."""

    def __init__(self, store):
        self.store = store

    def __hash__(self):
        return id(self.store)

    def __eq__(self, other):
        return isinstance(other, _StoreRef) and other.store is self.store


def origins(store) -> dict[tuple, Origin]:
    """Every current district by (state, LGD code), or (state, NAME) where there is no code."""
    if store.travel_time_df is None or store.port_matrix_df is None:
        raise DataUnavailableError("The published travel times and port matrix are not loaded.")
    stamp = (id(store.travel_time_df), id(store.port_matrix_df), id(store.districts_df), id(getattr(store, "dfc_stations_df", None)))
    return _origins_cached(str(store.data_dir), stamp, _StoreRef(store))


def resolve_origin(store, location) -> tuple[Origin, Any]:
    """The one district a reference names, with its representative point."""
    from server.services import routing_facade
    from server.services.logistics_insights import _district_key

    resolved = routing_facade._service_for_store(store).resolver.resolve(location, store)
    key = _district_key(resolved.state, resolved.district_code, resolved.district)
    try:
        return origins(store)[key], resolved
    except KeyError:
        raise DataUnavailableError("The district has no row in the published travel times.") from None


# --------------------------------------------------------------------------- #
# Pricing
# --------------------------------------------------------------------------- #


def price(origin: Origin, port: Port, settings: Settings) -> dict[str, dict[str, Any]]:
    """Road, rail and DFC to one port, unrounded. A mode without a price carries ``reason_code`` and ``reason``."""
    km, hours = origin.links[port.code]
    if km is None or hours is None:
        gone = {"reason_code": "no_road_route", "reason": "no modelled road route to this port"}
        return {mode: dict(gone) for mode in MODE_LABELS}
    policy = settings.feeder_policy
    terminal_km = settings.feeder_km if policy == "user_distance" else origin.terminal_km
    cap = core.MAX_TERMINAL_KM if policy == "published" else None
    eligible = None if origin.dfc_station_km is None else core.is_dfc_corridor_eligible(origin.dfc_station_km, port.name)

    def unit(leg_km, leg_cap):
        try:
            return core.calculate_unit_costs(km, hours, leg_km, core.normalize_freight_state(origin.state), settings.rates,
                                             dfc_eligible=eligible, dfc_station_km=origin.dfc_station_km, terminal_cap_km=leg_cap)
        except core.SourceValidationError:
            raise DataUnavailableError("Freight source data is unavailable or invalid.") from None
        except core.ParameterValidationError:
            raise ToolInputError("custom_parameters: a rate is outside its allowed range") from None
        except core.CalculationError:
            raise ToolInputError("custom_parameters: the calculation exceeds the numerical range") from None

    result = unit(terminal_km, cap)
    fallback = result.first_mile_fallback_used
    rail = _priced(result.conventional_rail, access_km=result.first_mile_km, access_listed_km=origin.terminal_km,
                   access_point=None if policy == "user_distance" else origin.terminal_name,
                   access_rule=_access_rule(policy, terminal_km, result.first_mile_km, fallback))
    if policy == "listed_distance" and origin.terminal_km is None:
        rail = {"reason_code": "terminal_distance_missing", "reason": "no road distance to a listed freight terminal"}
    # Without station data the DFC shares the rail truck leg, which must not follow a change of the rail policy.
    source = result if origin.dfc_station_km is not None or policy == "published" else unit(origin.terminal_km, core.MAX_TERMINAL_KM)
    if source.dfc_rail is not None:
        dfc = _priced(source.dfc_rail, access_km=source.dfc_first_mile_km, access_listed_km=origin.dfc_station_km,
                      access_point=origin.dfc_station_name,
                      access_rule="estimated_from_state" if origin.dfc_station_km is None else "station_straight_line_x1.4")
        dfc["estimated"] = origin.dfc_station_km is None
    else:
        dfc = _no_dfc(origin, port)
    return {"road": _priced(result.road), "rail": rail, "dfc": dfc}


def _priced(mode: core.ModeUnitCost, *, access_km=0.0, access_listed_km=None, access_point=None, access_rule="door_to_port"):
    parts = asdict(mode.components)
    return {"cost": mode.cost_per_ton_inr, "hours": mode.transit_time_hours, "linehaul_km": mode.distance_km,
            "co2": mode.co2_kg_per_ton, "parts": parts, "access_km": access_km, "access_listed_km": access_listed_km,
            "access_point": access_point, "access_rule": access_rule}


def _access_rule(policy: str, listed: float | None, priced: float, fallback: bool) -> str:
    if fallback:
        return "missing_priced_as_50_km"
    if policy == "user_distance":
        return "user_distance"
    if policy == "published" and listed is not None and listed > priced:
        return "capped_at_100_km"
    return "listed_distance"


def _no_dfc(origin: Origin, port: Port) -> dict[str, str]:
    if not core.is_dfc_served_port(port.name):
        return {"reason_code": "dfc_port_not_served", "reason": "the port is not on the Western DFC or its Gujarat feeder lines"}
    if origin.dfc_station_km is not None and origin.dfc_station_km > core.DFC_MAX_STATION_FEEDER_KM:
        return {"reason_code": "dfc_station_too_far",
                "reason": f"the nearest DFC station is {origin.dfc_station_km:.0f} km away; the model accepts up to 150 km"}
    return {"reason_code": "dfc_not_available", "reason": "no DFC access under the model's rules"}


# --------------------------------------------------------------------------- #
# One case
# --------------------------------------------------------------------------- #


def _rows(origin: Origin, codes: list[str], modes: list[str], settings: Settings, request: FreightPlanRequest,
          terminal: evidence.Terminal | None, today: date, caveats: dict[str, str]) -> list[dict[str, Any]]:
    """One row per selected port and mode, priced where possible and with every reason for leaving it out."""
    confirmed = {(c.port_code, c.mode): c for c in request.confirmed_services}
    rows = []
    for code in codes:
        port = ports()[code]
        priced = price(origin, port, settings)
        for mode in modes:
            p = priced[mode]
            has_price = "cost" in p
            reasons = [] if has_price else [(p["reason_code"], p["reason"])]
            if code in settings.without_ports:
                reasons.append(("port_excluded_by_you", "you excluded this port"))
            if mode in settings.without_modes:
                reasons.append(("mode_excluded_by_you", "you excluded this mode"))
            if has_price and settings.max_transit_hours is not None and p["hours"] > settings.max_transit_hours:
                reasons.append(("over_time_limit", f"takes {p['hours']:.1f} h, over your limit of {settings.max_transit_hours:g} h"))
            state, note = _evidence(mode, terminal, request.cargo, port.name, today, own_leg=settings.feeder_policy == "user_distance")
            if mode == "dfc" and has_price and origin.dfc_warning:
                note = f"{origin.dfc_warning} {note}"
            if has_price and state == "excluded":
                reasons.append(("terminal_not_usable", note))
            if request.evidence_policy == "documented" and has_price and mode != "road" and state != "excluded":
                if p.get("estimated"):
                    reasons.append(("dfc_estimated", "DFC access is estimated from the state, without a station"))
                elif state != "documented":
                    reasons.append(("evidence_gap", note))
            mine = confirmed.get((code, mode))
            parts = p.get("parts", {})
            rows.append({
                "row_id": f"{code}:{mode}", "port_code": code, "port_name": port.name, "mode": mode, "mode_label": MODE_LABELS[mode],
                "eligible": not reasons, "exclusion_codes": [r[0] for r in reasons], "exclusion_reasons": [r[1] for r in reasons],
                "rank": None, "rank_in_port": None,
                "cost_inr_per_tonne": p.get("cost"),
                "cost_inr_per_month": p["cost"] * request.tonnes_per_month if has_price else None,
                "transit_hours": p.get("hours"), "road_distance_km": origin.links[code][0], "road_drive_hours": origin.links[code][1],
                "linehaul_km": p.get("linehaul_km"),
                **{f"{name}_inr_per_tonne": parts.get(name) for name in
                   ("linehaul", "tolls", "access_haulage", "access_handling", "handling", "inventory_time")},
                "co2_kg_per_tonne": p.get("co2"),
                "co2_kg_per_month": p["co2"] * request.tonnes_per_month if has_price else None,
                "access_point": p.get("access_point"), "access_listed_km": p.get("access_listed_km"),
                "access_priced_km": p.get("access_km") if mode != "road" else None, "access_rule": p.get("access_rule"),
                "evidence": state, "evidence_note": note,
                "your_confirmation": None if mine is None else {"confirmed_on": mine.confirmed_on.isoformat(), "note": mine.note},
                "gap_in_port_inr_per_tonne": None, "near_tie_in_port": False, "equal_cost_access_km": None, "equal_cost_note": None,
                "route_caveat": caveats.get(code),
            })
    return rows


def _evidence(mode: str, terminal: evidence.Terminal | None, cargo: str, destination: str, today: date, own_leg: bool = False) -> tuple[str, str]:
    if mode == "road":
        return "not_needed", "no terminal involved; ask a carrier for the rate"
    if mode == "dfc":
        return "verify_service", "no public document in the register shows a cargo service from this DFC station"
    if own_leg:                       # nobody said that it leads to the listed terminal
        return "verify_service", "the distance is yours, so ask that terminal about cargo, access and trains"
    if terminal is None:
        return "verify_service", "the terminal has no entry in the evidence register"
    state, note = terminal.serves(cargo, destination, today)
    return ("verify_service" if state == "gap" else state), note


def _order(objective: str):
    first, second = (("cost_inr_per_tonne", "transit_hours") if objective == "generalised_cost" else ("transit_hours", "cost_inr_per_tonne"))
    return lambda r: (r[first], r[second], r["port_code"], r["mode"])


def _rank(rows: list[dict[str, Any]], objective: str, rail_rate: float) -> list[dict[str, Any]]:
    """Number the usable rows, mark ties, and return the best usable mode of each port in order."""
    usable = sorted((r for r in rows if r["eligible"]), key=_order(objective))
    best: dict[str, dict[str, Any]] = {}
    for position, row in enumerate(usable, start=1):
        row["rank"] = position
        best.setdefault(row["port_code"], row)
    for code in {r["port_code"] for r in rows}:
        own = [r for r in usable if r["port_code"] == code]
        for position, row in enumerate(own, start=1):
            row["rank_in_port"] = position
            gap = min((abs(row["cost_inr_per_tonne"] - o["cost_inr_per_tonne"]) for o in own if o is not row), default=None)
            row["gap_in_port_inr_per_tonne"], row["near_tie_in_port"] = gap, gap is not None and gap < NEAR_TIE_INR
        rail = next((r for r in own if r["mode"] == "rail"), None)
        if rail is not None:
            rail["equal_cost_access_km"], rail["equal_cost_note"] = _equal_cost_km(rail, own, rail_rate)
    return list(best.values())


def _equal_cost_km(rail: dict[str, Any], own: list[dict[str, Any]], rate: float) -> tuple[float | None, str]:
    """The truck leg at which rail costs as much as the cheapest other mode to the same port."""
    rivals = [r["cost_inr_per_tonne"] for r in own if r["mode"] != "rail"]
    if not rivals:
        return None, "no other usable mode to this port to compare with"
    if rate <= 0:
        return None, "the truck rate to the terminal is zero, so distance does not change the cost"
    km = rail["access_priced_km"] + (min(rivals) - rail["cost_inr_per_tonne"]) / rate
    if km < 0:
        return None, "rail costs more than the cheapest other mode even without a truck leg"
    return km, "rail and the cheapest other mode cost the same with a truck leg of this length"


_SHORT = ("port_code", "port_name", "mode", "mode_label", "cost_inr_per_tonne", "cost_inr_per_month", "transit_hours",
          "road_distance_km", "road_drive_hours", "co2_kg_per_tonne", "access_point", "access_listed_km", "access_priced_km",
          "access_rule", "evidence", "evidence_note")


def _totals(best: list[dict[str, Any]], rows: list[dict[str, Any]], origin: Origin, request: FreightPlanRequest) -> dict[str, Any]:
    shortlist = [{"position": i, **{k: r[k] for k in _SHORT}} for i, r in enumerate(best, start=1)]
    reached = [(origin.links[code][1], code) for code in sorted({r["port_code"] for r in rows}) if origin.links[code][1] is not None]
    fastest = min(reached) if reached else None
    default = next((p.code for p in ports().values() if p.name == origin.published_port), None)
    totals: dict[str, Any] = {
        "shortlist": shortlist,
        "eligible_rows": sum(r["eligible"] for r in rows), "excluded_rows": sum(not r["eligible"] for r in rows),
        "fastest_road_port": None if fastest is None else _road_leg(origin, fastest[1]),
        "published_default_port": None if default is None else {
            **_road_leg(origin, default), "in_selection": default in {r["port_code"] for r in rows}},
        "next_best": None,
    }
    if len(shortlist) > 1:
        a, b = shortlist[0], shortlist[1]
        gap = b["cost_inr_per_tonne"] - a["cost_inr_per_tonne"]
        percent = 100.0 * gap / a["cost_inr_per_tonne"] if a["cost_inr_per_tonne"] > 0 else None
        hours = b["transit_hours"] - a["transit_hours"]
        longer = 100.0 * hours / a["transit_hours"] if a["transit_hours"] > 0 else None
        by_cost = request.objective == "generalised_cost"
        behind = percent if by_cost else longer
        totals["next_best"] = {
            "port_code": b["port_code"], "mode": b["mode"], "cost_gap_inr_per_tonne": gap, "cost_gap_percent": percent, "hours_gap": hours, "hours_gap_percent": longer,
            "tied": (gap if by_cost else hours) == 0, "within_5_percent": behind is not None and behind <= CLOSE_PERCENT,
            "charge_that_erases_the_lead_inr_per_tonne": gap if by_cost else None}
    return totals


def _road_leg(origin: Origin, code: str) -> dict[str, Any]:
    km, hours = origin.links[code]
    return {"port_code": code, "port_name": ports()[code].name, "road_distance_km": km, "road_drive_hours": hours}


# --------------------------------------------------------------------------- #
# The study
# --------------------------------------------------------------------------- #


def case_settings(request: FreightPlanRequest, scenario=None) -> Settings:
    """Baseline settings, or those of a scenario on top of them. An explicit zero is a value; None is not."""
    base = request.baseline
    settings = Settings(rates=dict(base.custom_parameters.given()), feeder_policy=base.feeder_policy or "published",
                        feeder_km=base.feeder_km, max_transit_hours=base.max_transit_hours)
    if scenario is None:
        return settings
    settings = replace(settings, rates={**settings.rates, **scenario.custom_parameters.given()},
                       without_ports=frozenset(scenario.exclude_port_codes), without_modes=frozenset(scenario.exclude_modes))
    if scenario.feeder_policy is not None:
        settings = replace(settings, feeder_policy=scenario.feeder_policy, feeder_km=scenario.feeder_km)
    if scenario.max_transit_hours is not None:
        settings = replace(settings, max_transit_hours=scenario.max_transit_hours)
    return settings


def effective_rates(rates: dict[str, float]) -> dict[str, float]:
    return asdict(core.resolve_parameters(rates))


def _changes(before: Settings, after: Settings, scenario) -> list[dict[str, Any]]:
    old, new = effective_rates(before.rates), effective_rates(after.rates)
    out = [{"field": f"custom_parameters.{k}", "from": old[k], "to": new[k], "note": scenario.rate_note} for k in new if new[k] != old[k]]
    for name in ("feeder_policy", "feeder_km", "max_transit_hours"):
        if getattr(before, name) != getattr(after, name):
            out.append({"field": name, "from": getattr(before, name), "to": getattr(after, name),
                        "note": scenario.feeder_note if name.startswith("feeder") else None})
    for name, field in (("without_ports", "exclude_port_codes"), ("without_modes", "exclude_modes")):
        if getattr(after, name):
            out.append({"field": field, "from": [], "to": sorted(getattr(after, name)), "note": None})
    return out


def _against_baseline(totals: dict[str, Any], base: dict[str, Any] | None) -> dict[str, Any] | None:
    if base is None:
        return None
    first, old = (t["shortlist"][0] if t["shortlist"] else None for t in (totals, base))
    if first is None or old is None:
        return {"port_changed": first is not old, "mode_changed": first is not old, "cost_inr_per_tonne": delta(None, None),
                "cost_inr_per_month": delta(None, None), "transit_hours": delta(None, None)}
    return {"port_changed": first["port_code"] != old["port_code"], "mode_changed": first["mode"] != old["mode"],
            **{k: delta(first[k], old[k]) for k in ("cost_inr_per_tonne", "cost_inr_per_month", "transit_hours")}}


def _case(case_id: str, origin: Origin, codes: list[str], settings: Settings, request: FreightPlanRequest, terminal,
          base: dict[str, Any] | None, changes: list[dict[str, Any]], today: date, caveats: dict[str, str]) -> PlanningCase:
    rows = _rows(origin, codes, list(request.modes), settings, request, terminal, today, caveats)
    best = _rank(rows, request.objective, effective_rates(settings.rates)["rail_first_mile_rate"])
    totals = _totals(best, rows, origin, request)
    totals["against_baseline"] = _against_baseline(totals, base)
    totals["effective_parameters"] = effective_rates(settings.rates)
    totals["feeder_policy"], totals["max_transit_hours"] = settings.feeder_policy, settings.max_transit_hours
    exclusions = [{"row_id": r["row_id"], "codes": r["exclusion_codes"], "reasons": r["exclusion_reasons"]} for r in rows if not r["eligible"]]
    unknown = [r for r in rows if "no_road_route" in r["exclusion_codes"]]
    status = "complete" if not unknown else "unavailable" if len(unknown) == len(rows) else "partial"
    return PlanningCase(case_id=case_id, baseline_case_id=None if base is None else BASELINE, status=status, changes=changes,
                        rows=rows, totals=totals, exclusions=exclusions)


def compare_freight(request: FreightPlanRequest | dict[str, Any], store=None, progress: Progress | None = None) -> PlanningResult:
    """Rank the selected ports and modes for one district, then repeat with each changed case."""
    from server.dependencies import get_data_store

    request, store, progress = validated(FreightPlanRequest, request), store or get_data_store(), progress or Progress()
    request = canonical(request, store)
    codes = request.port_codes or port_codes(store, None)
    origin, point = resolve_origin(store, request.origin)
    inputs = {
        **request.model_dump(mode="json", exclude={"origin", "baseline", "scenarios"}),
        "port_codes": codes,
        "origin": {"name": shown(origin.district), "state": origin.state, "district": origin.district, "district_code": origin.district_code,
                   "latitude": point.latitude, "longitude": point.longitude, "point": "district representative point"},
        "units": {"cost": "INR per tonne", "distance": "km", "time": "hours", "volume": "tonnes per month"},
        "outside_scope": list(OUTSIDE_SCOPE),
    }
    provenance = {"stage4_run_id": stage4_run(store), "sources": [
        "analysis/nh_district_port_matrix.csv", "analysis/nh_district_travel_time_summary.csv", "rail/dfc_stations.csv",
        "rail/freight_terminals.csv", *([evidence.FACILITIES, evidence.EVIDENCE] if evidence.terminals(store) else [])],
        "rate_sources": ["model defaults (docs/model_assumptions.md)"] + sorted(
            {n for n in [request.baseline.rate_note, *(s.rate_note for s in request.scenarios)] if n})}
    limitations = [
        "Rail distance is the highway distance times 1.08; no rail route is traced.",
        "Hours by rail and DFC count the train and its terminals, not the truck to the terminal.",
        "The value of time in transit is a model cost. No carrier invoices it.",
        "Rates are model assumptions, not quotes. Rank decides whom to ask, not whom to book.",
    ]
    if origin.island:
        note = "The district is an island without a road link to the mainland, so no road, rail or DFC price exists."
        cases = [PlanningCase(case_id=c, baseline_case_id=None if c == BASELINE else BASELINE, status="unavailable",
                              totals={"shortlist": [], "next_best": None},
                              exclusions=[{"row_id": f"{code}:{m}", "codes": ["island"], "reasons": [note]} for code in codes for m in request.modes])
                 for c in [BASELINE, *(s.case_id for s in request.scenarios)]]
        return envelope("freight", store, inputs=inputs, cases=cases, provenance=provenance, limitations=limitations, warnings=[
            warning("island_origin", note, "No mainland port can be compared.", "Plan the sea leg to a mainland port first.")])

    terminal = evidence.by_roster_name(store).get(origin.terminal_name)
    caveats = _detours(store, origin, point, codes)
    today, base_settings, cases, total = date.today(), case_settings(request), [], len(request.scenarios) + 1
    for position, scenario in enumerate([None, *request.scenarios]):
        settings = base_settings if scenario is None else case_settings(request, scenario)
        cases.append(_case(BASELINE if scenario is None else scenario.case_id, origin, codes, settings, request, terminal,
                           cases[0].totals if cases else None, [] if scenario is None else _changes(base_settings, settings, scenario),
                           today, caveats))
        progress.step("Comparing ports and modes", position + 1, total)
    return envelope("freight", store, inputs=inputs, cases=cases, provenance=provenance, limitations=limitations,
                    warnings=_warnings(origin, cases, terminal, caveats, request.objective))


def canonical(request: FreightPlanRequest, store) -> FreightPlanRequest:
    """Ports as codes and modes without repeats, before anything is counted."""
    codes = port_codes(store, request.port_codes) if request.port_codes is not None else None
    modes = [m for m in MODE_LABELS if m in request.modes]
    services = [c.model_copy(update={"port_code": port_codes(store, [c.port_code], "confirmed_services")[0]})
                for c in request.confirmed_services]
    scenarios = [s.model_copy(update={"exclude_port_codes": port_codes(store, s.exclude_port_codes, "exclude_port_codes")})
                 for s in request.scenarios]
    for s in scenarios:
        if codes is not None and set(s.exclude_port_codes) - set(codes):
            raise ToolInputError("scenarios: exclude_port_codes names a port that is not in port_codes")
        if set(s.exclude_modes) - set(modes):
            raise ToolInputError("scenarios: exclude_modes names a mode that is not in modes")
    return request.model_copy(update={"port_codes": codes, "modes": modes, "confirmed_services": services, "scenarios": scenarios})


def _detours(store, origin: Origin, point, codes: list[str]) -> dict[str, str]:
    """The long-detour caveat of each port whose modelled road route has one."""
    from server.services.logistics_insights import detour_caveat, geodesic_km

    table = store.hubs_dict.get("ports")
    if table is None or "hub_code" not in table.columns:
        return {}
    out = {}
    for code, latitude, longitude in zip(table["hub_code"], table["latitude"], table["longitude"]):
        if code in codes and pd.notna(latitude) and pd.notna(longitude):
            caveat = detour_caveat(origin.links[code][0], float(geodesic_km(point.longitude, point.latitude, longitude, latitude)))
            if caveat:
                out[code] = caveat
    return out


def _near_ties(rows: list[dict[str, Any]]) -> list[str]:
    """Modes less than a rupee a tonne apart at the same port, with the exact gap."""
    out = []
    tied = sorted((r for r in rows if r["near_tie_in_port"]), key=lambda r: (r["port_code"], r["cost_inr_per_tonne"], r["mode"]))
    for a, b in zip(tied, tied[1:]):
        gap = b["cost_inr_per_tonne"] - a["cost_inr_per_tonne"]
        if a["port_code"] == b["port_code"] and gap < NEAR_TIE_INR:
            both = " and ".join("DFC" if r["mode"] == "dfc" else r["mode"] for r in (a, b))
            out.append(f"At {a['port_name']}, {both} cost " + (f"{rupees_apart(gap)}/t apart." if gap else "exactly the same."))
    return out


def _warnings(origin: Origin, cases: list[PlanningCase], terminal, caveats: dict[str, str], objective: str) -> list[PlanningWarning]:
    out = [warning("long_detour", f"{code}: {text.removeprefix('long_detour: ')}", "Cost and time to this port are indicative.",
                   "Check the route with a carrier.", row_id=code) for code, text in sorted(caveats.items())]
    base = cases[0]
    rail = [r for r in base.rows if r["mode"] == "rail" and r["cost_inr_per_tonne"] is not None]
    own_leg = base.totals["feeder_policy"] == "user_distance"
    if rail:
        name = origin.terminal_name or "no listed terminal"
        status = "has no entry in the evidence register" if terminal is None else f"is recorded as {terminal.status}"
        out.append(warning(
            "verify_rail_service", f"Rail is priced with your own truck leg of {rail[0]['access_priced_km']:g} km." if own_leg
            else f"Rail is priced through the listed terminal {name}, which {status}.",
            "The rail price is a screening estimate, not an offered service.",
            "Ask the terminal about cargo, access, wagon supply and the onward service to your port."))
        if origin.terminal_km is None and not own_leg:
            out.append(warning("terminal_distance_missing", "No road distance to a freight terminal is published for this district.",
                               "The truck leg is priced as 50 km.", "Supply the real distance with feeder_policy user_distance."))
        elif base.totals["feeder_policy"] == "published" and origin.terminal_km > core.MAX_TERMINAL_KM:
            out.append(warning(
                "terminal_beyond_cap", f"The listed terminal is {origin.terminal_km:.1f} road km away; the published model prices 100 km.",
                "Rail can look cheaper than it is.", "Add a case with feeder_policy listed_distance or your own distance."))
    if any(r["mode"] == "dfc" and r["cost_inr_per_tonne"] is not None for r in base.rows):
        if origin.dfc_warning:
            out.append(warning("unconfirmed_dfc_station", origin.dfc_warning,
                               "The DFC price and ranking depend on this station.", "Verify the station and feeder distance before using this price."))
        out.append(warning("verify_dfc_service", "DFC eligibility comes from distance to a station and the port's location.",
                           "It does not show that a terminal there accepts this cargo.", "Confirm loading and train service with DFCCIL or an operator."))
    for case in cases:
        gap = case.totals["next_best"]
        if gap and gap["within_5_percent"]:
            by_cost = objective == "generalised_cost"
            said = (f"The first two ports {'cost' if by_cost else 'take'} exactly the same." if gap["tied"] else
                    f"The second port costs {rupees_apart(gap['cost_gap_inr_per_tonne'])}/t ({gap['cost_gap_percent']:.1f}%) more than the first." if by_cost else
                    f"The second port takes {gap['hours_gap']:.1f} h ({gap['hours_gap_percent']:.1f}%) longer than the first.")
            out.append(warning("close_second", said, f"A small {'change in a quote' if by_cost else 'delay'} can reverse the order.",
                               "Ask for quotes on both.", case_id=case.case_id))
        if not case.totals["shortlist"]:
            out.append(warning("nothing_eligible", "Every port and mode was left out.", "There is no recommendation for this case.",
                               "Read the reasons under exclusions and relax one of them.", case_id=case.case_id))
        for said in _near_ties(case.rows):
            out.append(warning("near_tie", said, "Their order has no practical meaning.", "Choose by service, not by price.", case_id=case.case_id))
    return out


# --------------------------------------------------------------------------- #
# For scenarios built on a saved comparison
# --------------------------------------------------------------------------- #


class SavedChoice:
    """One case of a freight comparison, able to answer again when the road to some ports has changed."""

    def __init__(self, store, request: FreightPlanRequest, case_id: str):
        self.request = canonical(request, store)
        scenario = next((s for s in self.request.scenarios if s.case_id == case_id), None)
        if scenario is None and case_id != BASELINE:
            raise ToolInputError("baseline_run_case_id is not a case of the saved comparison")
        self.settings = case_settings(self.request, scenario)
        self.codes = self.request.port_codes or port_codes(store, None)
        self.origin, self.point = resolve_origin(store, self.request.origin)
        self._terminal = evidence.by_roster_name(store).get(self.origin.terminal_name)
        self._caveats = {} if self.origin.island else _detours(store, self.origin, self.point, self.codes)

    def by_port(self, road: dict[str, tuple[float | None, float | None, float]] | None = None, *,
                old_road_open: bool = False) -> dict[str, dict[str, Any]]:
        """The best usable row of each port, or a row with the reasons why none is.

        ``road`` gives a port another road distance, time and extra cost per tonne; with ``old_road_open`` it is taken only
        where it is better. Rail and DFC keep their distance: the model borrows the road's for them, but no track moves.
        """
        def rows(origin, modes):
            return _rows(origin, self.codes, modes, self.settings, self.request, self._terminal, date.today(), self._caveats)

        found = rows(self.origin, list(self.request.modes))
        if road and "road" in self.request.modes:
            moved = replace(self.origin, links={**self.origin.links, **{code: (km, hours) for code, (km, hours, _) in road.items()}})
            again = {r["port_code"]: r for r in rows(moved, ["road"]) if r["port_code"] in road}
            for code, row in again.items():
                if row["cost_inr_per_tonne"] is not None:
                    row["cost_inr_per_tonne"] += road[code][2]
            better = _order(self.request.objective)
            found = [again[r["port_code"]] if r["mode"] == "road" and r["port_code"] in again
                     and not (old_road_open and r["eligible"] and better(r) < better(again[r["port_code"]])) else r for r in found]
        _rank(found, self.request.objective, effective_rates(self.settings.rates)["rail_first_mile_rate"])
        out = {}
        for code in self.codes:
            own = [r for r in found if r["port_code"] == code]
            out[code] = next((r for r in own if r["rank_in_port"] == 1), None) or {
                "eligible": False, "port_code": code, "reasons": sorted({reason for r in own for reason in r["exclusion_reasons"]})}
        return out
