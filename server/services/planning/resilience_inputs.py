"""What a resilience study starts from: records, facilities and events, all checked before any route is calculated."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import VehicleType
from server.models.planning import BASELINE, FreightPlanRequest, PlanningCase, ResiliencePlanRequest, SavedRun
from server.services.planning import freight, graph_edit, places, travel
from server.services.planning.contract import as_saved, stage4_run, validated

SAME_HOURS = 1e-6          # hours; smaller differences are arithmetic, not a change
TOP = 10                   # records named in a list of largest changes
ROUTE_OUTCOMES = ("improved", "worsened", "unchanged", "newly_reachable", "lost_access", "still_disconnected", "unknown")


@dataclass(frozen=True)
class Facility:
    id: str
    name: str
    state: str | None
    point: travel.Point | None


@dataclass(frozen=True)
class Record:
    """One origin or customer: where it is, how much it stands for, and which facilities it may use."""
    id: str
    name: str | None
    state: str | None
    district: str | None
    district_code: int | None
    point: travel.Point | None
    weight: float
    assigned: str | None
    permitted: tuple[str, ...]
    supplied: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Baseline:
    """What every case is compared with, whichever way the study was given."""
    records: tuple[Record, ...]
    facilities: tuple[Facility, ...]
    basis: str
    objective: str
    cost_basis: str
    max_hours: float | None
    vehicle: VehicleType
    weight_unit: str
    rates: dict[str, float]
    source: dict[str, Any]
    cargo: str = "general"
    saved: freight.SavedChoice | None = None

    @property
    def pairs(self) -> list[tuple[int, int]]:
        """(record, facility) positions that need a road route."""
        where = {f.id: j for j, f in enumerate(self.facilities)}
        return [(i, where[f]) for i, r in enumerate(self.records) for f in r.permitted if f not in r.supplied]


# --------------------------------------------------------------------------- #
# Where the baseline comes from
# --------------------------------------------------------------------------- #


def baseline_of(request: ResiliencePlanRequest, store, network: Callable[[], travel.Network]) -> Baseline:
    if request.baseline_run is not None:
        run = request.baseline_run
        if run.result.operation == "freight":
            return _settled(request, _from_freight(request, run, store))
        if run.result.operation == "warehouses":
            roads = network()
            with as_saved():
                return _settled(request, _from_warehouses(request, run, roads))
        raise ToolInputError("baseline_run must be a saved freight or warehouse study")
    facilities = facilities_of(store, request.facilities, "facilities")
    ids = tuple(f.id for f in facilities)
    if request.all_districts:
        records = _districts(store, ids)
        source = {"kind": "all_districts"}
    else:
        records = _records(request, store, ids)
        source = {"kind": "records"}
    return Baseline(tuple(records), tuple(facilities), "model_selected" if request.all_districts else request.allocation_basis,
                    request.objective, request.cost_basis, request.max_hours, request.vehicle_type, request.weight_unit,
                    request.custom_parameters.given(), source, request.cargo)


def same_words(name: str) -> str:
    """A kind of cargo however it is typed."""
    return " ".join(name.split()).casefold()


def _settled(request: ResiliencePlanRequest, base: Baseline) -> Baseline:
    """A setting of the saved study cannot be another one here: the cases would be compared with a baseline that nobody calculated."""
    saved = {"allocation_basis": base.basis, "objective": base.objective, "max_hours": base.max_hours, "vehicle_type": base.vehicle,
             "weight_unit": base.weight_unit}
    other = [name for name, value in saved.items() if name in request.model_fields_set and getattr(request, name) != value]
    if "cargo" in request.model_fields_set and same_words(request.cargo) != same_words(base.cargo):
        other.append("cargo")
    if other:
        raise ToolInputError(f"{', '.join(other)}: the saved study was made with another value. Leave {'it' if len(other) == 1 else 'them'} out, "
                             "or run that study again with the value you want.")
    return base


def facilities_of(store, given, name: str) -> list[Facility]:
    """Named places, or commercial ports by their code alone."""
    out: list[Facility | None] = []
    located, ports = [], set()
    table = store.hubs_dict.get("ports")
    for position, item in enumerate(given, start=1):
        if item.location is not None:
            located.append((len(out), f"{name} row {position}", item.location))
            out.append(None)
            continue
        code = freight.port_codes(store, [item.facility_id], f"{name}.facility_id")[0]
        if code in ports:
            raise ToolInputError(f"{name} row {position} names a port that another row has too")
        ports.add(code)
        out.append(Facility(item.facility_id, freight.ports()[code].name, *_port_place(table, code)))
    for (slot, _, _), place in zip(located, places.resolve_rows(store, [(label, where) for _, label, where in located])):
        out[slot] = Facility(given[slot].facility_id, place.canonical_name, place.state, (place.latitude, place.longitude))
    return out


def _port_place(table: pd.DataFrame, code: str) -> tuple[str, travel.Point]:
    row = table.loc[table["hub_code"] == code].iloc[0]
    return str(row["state"]), (float(row["latitude"]), float(row["longitude"]))


def _records(request: ResiliencePlanRequest, store, ids: tuple[str, ...]) -> list[Record]:
    known = set(ids)
    located = [(i, r) for i, r in enumerate(request.records, start=1) if r.location is not None]
    found = dict(zip((r.record_id for _, r in located), places.resolve_rows(store, [(f"records row {i}", r.location) for i, r in located])))
    out = []
    for i, r in enumerate(request.records, start=1):
        supplied = {o.facility_id: o for o in r.options or ()}
        only_supplied = r.options and (r.location is None or request.cost_basis == "supplied")      # nothing could be calculated for the others
        permitted = tuple(sorted(set(r.permitted_facility_ids or (supplied if only_supplied else ids))))
        if not known >= {*permitted, *supplied, *([r.assigned_facility_id] if r.assigned_facility_id else [])}:
            raise ToolInputError(f"records row {i} names a facility that is not in facilities")
        if len(supplied) != len(r.options or ()):
            raise ToolInputError(f"records row {i} gives two options for one facility")
        if request.cost_basis != "supplied" and any(o.cost_inr_per_tonne is not None for o in supplied.values()):
            raise ToolInputError(f"records row {i} gives a cost, but cost_basis is not supplied. Use cost_basis supplied, or give the hours only.")
        if r.assigned_facility_id is not None and r.assigned_facility_id not in permitted:
            raise ToolInputError(f"records row {i} is assigned to a facility it is not permitted to use")
        if r.location is None and set(permitted) - set(supplied):
            raise ToolInputError(f"records row {i} needs a location, or an option with hours for every permitted facility")
        if r.assigned_facility_id is not None and request.allocation_basis == "model_selected":
            raise ToolInputError(f"records row {i} has an assigned facility, but allocation_basis is model_selected")
        if request.cost_basis == "supplied" and set(permitted) - set(supplied):
            raise ToolInputError(f"records row {i} needs an option for every permitted facility when cost_basis is supplied")
        place = found.get(r.record_id)
        out.append(Record(r.record_id, place.canonical_name if place else None, place.state if place else None,
                          place.district if place else None, place.district_code if place else None,
                          (place.latitude, place.longitude) if place else None, r.weight, r.assigned_facility_id, permitted, supplied))
    if request.allocation_basis != "model_selected" and all(r.assigned is None for r in out):
        raise ToolInputError("records: no row has an assigned_facility_id. Add them, or use allocation_basis model_selected.")
    return out


def _districts(store, ids: tuple[str, ...]) -> list[Record]:
    """All current districts, including the four without an LGD code, each counted once."""
    from server.services.logistics_insights import _district_points, district_table

    points = {k: (float(y), float(x)) for k, x, y in _district_points(store).itertuples(index=False)}
    out = []
    for row in district_table(store).to_dict("records"):
        code = None if pd.isna(row["district_code"]) else int(row["district_code"])
        out.append(Record(str(code) if code is not None else f"{row['state']}/{row['district']}", places.shown(str(row["district"])), str(row["state"]),
                          str(row["district"]), code, points[row["_key"]], 1.0, None, ids))
    return out


def _case_of(run: SavedRun, case_id: str | None) -> PlanningCase:
    cases = {c.case_id: c for c in run.result.cases}
    if case_id is None and len(cases) == 1:
        return next(iter(cases.values()))
    if case_id not in cases:
        raise ToolInputError("baseline_run_case_id: name one case of the saved run")
    return cases[case_id]


def _from_warehouses(request: ResiliencePlanRequest, run: SavedRun, network: travel.Network) -> Baseline:
    """Open sites and customers of a warehouse study. Nothing is optimised again and no other site is opened."""
    result = run.result
    if result.provenance.get("graph_fingerprint") != network.fingerprint:
        raise ToolInputError("baseline_run was made with another road network. Rerun the warehouse study, then use the new run.")
    case = _case_of(run, request.baseline_run_case_id)
    given = result.inputs
    opened = case.totals["open_site_ids"]
    if not opened:
        raise ToolInputError("baseline_run_case_id: no site is open in this case")
    sites = {s["site_id"]: s for s in given["sites"]}

    def point(place: dict[str, Any]) -> travel.Point:
        return float(place["latitude"]), float(place["longitude"])
    facilities = [Facility(i, sites[i]["name"], sites[i]["state"], point(sites[i])) for i in opened]
    records = [Record(r["demand_id"], r["place"], r["state"], None, None, point(r), float(r["weight"]), None, tuple(opened)) for r in case.rows]
    return Baseline(tuple(records), tuple(facilities), "model_selected", "transit_time", request.cost_basis, float(given["max_hours"]),
                    VehicleType(given["vehicle_type"]), given["weight_unit"], request.custom_parameters.given(),
                    {"kind": "warehouses", "run_id": result.run_id, "case_id": case.case_id}, request.cargo)


def _from_freight(request: ResiliencePlanRequest, run: SavedRun, store) -> Baseline:
    """One district's tonnage with the ports of a freight comparison, priced again under the same settings."""
    if run.result.provenance.get("stage4_run_id") != stage4_run(store):
        raise ToolInputError("baseline_run was made with other published tables. Rerun the freight study, then use the new run.")
    if request.custom_parameters.given() or request.cost_basis != "none":
        raise ToolInputError("custom_parameters and cost_basis come from the saved freight study; leave them out")
    asked = validated(FreightPlanRequest, run.request)
    case = _case_of(run, request.baseline_run_case_id or BASELINE)
    saved = freight.SavedChoice(store, asked, case.case_id)
    if saved.origin.island:
        raise ToolInputError("baseline_run: the district is an island without a road, rail or DFC route")
    table = store.hubs_dict["ports"]
    facilities = [Facility(code, freight.ports()[code].name, *_port_place(table, code)) for code in saved.codes]
    o, p = saved.origin, saved.point
    record = Record("origin", places.shown(o.district), o.state, o.district, o.district_code, (p.latitude, p.longitude), asked.tonnes_per_month, None,
                    tuple(saved.codes))
    return Baseline((record,), tuple(facilities), "model_selected", asked.objective, "freight_study", saved.settings.max_transit_hours,
                    VehicleType.LMV, "tonnes_per_month", dict(saved.settings.rates),
                    {"kind": "freight", "run_id": run.result.run_id, "case_id": case.case_id}, asked.cargo, saved)


# --------------------------------------------------------------------------- #
# Events
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RoadEvent:
    """Checked sections and every edge the restriction touches, before any route is calculated."""
    sections: tuple[graph_edit.Section, ...]
    affected: graph_edit.Affected
    factor: float | None
    summary: dict[str, Any]
    marked: np.ndarray            # node -> lies on an affected edge
    keys: np.ndarray              # affected edges as lower * nodes + higher, sorted
    size: int

    def on(self, nodes: np.ndarray) -> bool:
        """The path uses an affected edge."""
        hit = self.marked[nodes]
        both = np.flatnonzero(hit[:-1] & hit[1:])
        if not both.size:
            return False
        a, b = nodes[both], nodes[both + 1]
        return bool(np.isin(np.minimum(a, b) * self.size + np.maximum(a, b), self.keys).any())


@dataclass(frozen=True)
class NewTerminal:
    place: Any
    existing: list[Facility] | None


def prepare(request: ResiliencePlanRequest, store, network: Callable[[], travel.Network], base: Baseline) -> dict[str, Any]:
    """Every event checked and ready, by case: a facility position, a RoadEvent, a Proposal or a NewTerminal."""
    out: dict[str, Any] = {}
    for number, scenario in enumerate(request.scenarios, start=1):
        try:
            out[scenario.case_id] = _prepared(scenario.event, store, network, base)
        except ToolInputError as error:
            raise ToolInputError(f"scenarios row {number}: {error}") from None
    return out


def _prepared(event, store, network: Callable[[], travel.Network], base: Baseline) -> Any:
    if event.type == "facility_closed":
        name = event.facility_id
        if base.saved is not None:      # ports may be named as in the freight study
            name = freight.port_codes(store, [name], "facility_id")[0]
        position = next((j for j, f in enumerate(base.facilities) if f.id == name), None)
        if position is None:
            raise ToolInputError("facility_id is not a facility of this study")
        return position
    if event.type == "terminal_opened":
        if any(r.point is None for r in base.records):
            raise ToolInputError("a terminal case needs a location for every record")
        place = places.resolve_rows(store, [("location", event.location)])[0]
        return NewTerminal(place, None if event.existing is None else facilities_of(store, event.existing, "existing"))
    if not base.pairs:
        raise ToolInputError("supplied hours are not tied to roads, so a road event cannot change them")
    if event.type == "expressway_opened":
        ends = []
        for name, points in (("alignment", event.alignment), ("interchanges", event.interchanges)):
            for position, (longitude, latitude) in enumerate(points, start=1):
                if not (6.0 <= latitude <= 38.0 and 68.0 <= longitude <= 98.0):
                    raise ToolInputError(f"{name}: point {position} is not in India. Points are [longitude, latitude].")
            ends.append([(latitude, longitude) for longitude, latitude in points])
        from server.services.logistics_insights import states_near
        for position, states in enumerate(states_near(store, ends[1]) or [], start=1):
            if not states:          # the line itself may cross a gulf
                raise ToolInputError(f"interchanges: point {position} is not in India or near its coast. Points are [longitude, latitude].")
        return graph_edit.with_expressway(network(), *ends, event.speed_kmh)
    if event.graph_fingerprint != network().fingerprint:
        raise ToolInputError("the road network changed since these sections were listed. List them again.")
    return road_event(store, network(), event.section_ids, getattr(event, "speed_factor", None))


def road_event(store, network: travel.Network, section_ids: Iterable[str], factor: float | None) -> RoadEvent:
    graph = network.graph
    sections = list({s.id: s for s in (graph_edit.parse_section(graph, i) for i in dict.fromkeys(section_ids))}.values())
    affected = graph_edit.affected_edges(store, graph, sections)
    size = graph.nh_graph.shape[0]
    pairs = np.array(sorted(affected.all), dtype=np.int64)
    marked = np.zeros(size, dtype=bool)
    marked[pairs.ravel()] = True

    def km(edges) -> float:
        u, v = np.array(sorted(edges)).T if edges else (np.zeros(0, int), np.zeros(0, int))
        return float(np.asarray(graph.nh_distance_graph[u, v]).sum()) if len(u) else 0.0

    summary = {"sections": [graph_edit.describe(store, graph, s) for s in sections],
               "km_chosen": km(affected.chosen), "km_other_carriageway": km(affected.beside), "left_open_beside": graph_edit.roads_left_open(store, graph, affected),
               "assumed_links_included": len(affected.links), "both_directions": True, "speed_factor": factor}
    return RoadEvent(tuple(sections), affected, factor, summary, marked, np.sort(pairs[:, 0] * size + pairs[:, 1]), size)
