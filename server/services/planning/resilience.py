"""The same trips before and after one event: a facility or road is lost, or a terminal or expressway opens.

Every case changes one thing about one baseline. Each record keeps its own before and after, so gains and losses are
never netted into one number. Scenario roads live in a private copy: the shared graph and the published tables stay as
they are.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
import functools
import math
from typing import Any

import numpy as np

from scripts.analyze import freight_cost_core as core
from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import VehicleType
from server.models.planning import BASELINE, MAX_PAIRS, PlanningCase, PlanningResult, PlanningWarning, ResiliencePlanRequest
from server.services.planning import graph_edit, terminal_access, travel
from server.services.planning.contract import Progress, envelope, quantity, stage4_run, validated, warning
from server.services.planning.resilience_inputs import ROUTE_OUTCOMES, SAME_HOURS, TOP, Baseline, RoadEvent, baseline_of, prepare

REVIEW_KM = 2.0            # an assumed link this near a closed road, used only after it closed, needs a look
ALLOCATION_OUTCOMES = ("retained", "diverted", "newly_served", "unserved", "unresolved")


@dataclass(frozen=True)
class Option:
    """What one facility offers one record."""
    status: str                       # usable | unusable | disconnected | unknown | closed
    hours: float | None = None
    km: float | None = None
    cost: float | None = None
    mode: str | None = None
    reason: str | None = None
    route: travel.Route | None = None

    @property
    def usable(self) -> bool:
        return self.status == "usable"


@dataclass
class Effect:
    """How one event changes the options, and what to tell the reader about it."""
    options: dict[tuple[int, int], Option] = field(default_factory=dict)      # only pairs that change
    exposed: dict[tuple[int, int], bool] | None = None                        # None when the event takes nothing away
    review: dict[tuple[int, int], str] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    warnings: list[PlanningWarning] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# The study
# --------------------------------------------------------------------------- #


def assess_resilience(request: ResiliencePlanRequest | dict[str, Any], store=None, progress: Progress | None = None) -> PlanningResult:
    """Exposure, new assignments, extra time and cost, and unmet weight for each event, against one baseline."""
    from server.dependencies import get_data_store

    request, store, progress = validated(ResiliencePlanRequest, request), store or get_data_store(), progress or Progress()
    progress.step("Reading the baseline", 0, 1)
    network = functools.cache(lambda: travel.capture(store))      # loaded by the first route or road event, if there is one
    base = baseline_of(request, store, network)
    if len(base.pairs) > MAX_PAIRS:
        raise ToolInputError(f"The study needs {len(base.pairs):,} routes per case; the limit is {MAX_PAIRS:,}. Use at most "
                             f"{MAX_PAIRS // len(base.records)} facilities for {len(base.records):,} records, or say which facilities each record may use.")
    events = prepare(request, store, network, base)
    progress.step("Reading the baseline", 1, 1)
    study = Study(request, base, store, network, progress, events)
    cases, warnings = [study.baseline_case()], []
    for scenario in request.scenarios:
        case, found = study.case(scenario)
        cases.append(case)
        warnings += found
    limitations = [
        "Diversions have no capacity limit: a facility is taken to serve everything sent to it.",
        "Times are free-flow highway estimates with straight-line access. Roads outside the mapped network are not a way round.",
        "One event at a time. Congestion, the length of an outage and its likelihood are not modelled."]
    if base.saved is not None:
        if base.saved.origin.dfc_warning and any(row.get("mode") == "dfc" for case in cases for row in case.rows):
            warnings.append(warning("unconfirmed_dfc_station", base.saved.origin.dfc_warning,
                                    "The DFC price and ranking depend on this station.", "Check the station and feeder distance."))
        limitations.append("A road event changes truck prices only. Rail and DFC distances and the truck leg to the terminal stay as in the saved study.")
    return envelope(
        "resilience", store, cases=cases, warnings=[*study.warnings(), *warnings], limitations=limitations,
        inputs={"baseline": base.source, "allocation_basis": base.basis, "adaptation": request.adaptation, "objective": base.objective,
                "cost_basis": base.cost_basis, "cargo": base.cargo, "max_hours": base.max_hours, "vehicle_type": base.vehicle.value,
                "weight_unit": base.weight_unit, "records": len(base.records), "total_weight": math.fsum(r.weight for r in base.records),
                "facilities": [{"facility_id": f.id, "name": f.name, "state": f.state,
                                "latitude": f.point[0] if f.point else None, "longitude": f.point[1] if f.point else None}
                               for f in base.facilities],
                "units": {"time": "hours, one way", "distance": "km", "cost": "INR per tonne", "weight": base.weight_unit,
                          "unchanged": f"differences under {SAME_HOURS:g} h"}},
        provenance={"graph_fingerprint": network().fingerprint if network.cache_info().currsize else None, "stage4_run_id": stage4_run(store),
                    "sources": [*(["roads/india_nh_network.parquet"] if network.cache_info().currsize else []),
                                *(["analysis/nh_district_port_matrix.csv"] if base.saved else [])],
                    "rate_sources": [request.rate_note] if request.rate_note else ["model defaults (docs/model_assumptions.md)"]})


def road_price(km: float, light_hours: float, rates: dict[str, float]) -> float:
    """The freight model's truck price per tonne. Like the published prices it uses light-vehicle hours."""
    try:
        return core.calculate_unit_costs(km, light_hours, None, "Gujarat", rates, dfc_eligible=False).road.cost_per_ton_inr   # any state: road only
    except core.FreightCoreError:
        raise ToolInputError("custom_parameters: a rate is outside its allowed range") from None


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Placement:
    """Which facility a record uses in a case. ``facility`` None means it is not served, for ``reason``."""
    facility: int | None
    reason: str | None = None
    unknown: bool = False


class Study:
    def __init__(self, request: ResiliencePlanRequest, base: Baseline, store, network: Callable[[], travel.Network], progress: Progress,
                 events: dict[str, Any]):
        self.request, self.base, self.store, self._network, self.progress, self.events = request, base, store, network, progress, events
        self.roads = {case: event for case, event in events.items() if isinstance(event, RoadEvent)}
        self.where = {f.id: j for j, f in enumerate(base.facilities)}
        self.points = [r.point for r in base.records]
        self.sites = [f.point for f in base.facilities]
        self.routes: dict[tuple[int, int], travel.Route] = {}
        self.touched: dict[str, set[tuple[int, int]]] = {case: set() for case in self.roads}
        self.links_used: dict[tuple[int, int], set[graph_edit.Edge]] = {}
        needs_roads = base.saved is None or any(s.event.type in ("road_closed", "road_slowed", "expressway_opened") for s in request.scenarios)
        if needs_roads and base.pairs:
            self._baseline_routes()
        self.before = self._baseline_options()
        self.placed = [self._first_choice(i) for i in range(len(base.records))]

    @property
    def network(self) -> travel.Network:
        return self._network()

    # -- baseline ---------------------------------------------------------- #

    def _baseline_routes(self) -> None:
        """Routes of every permitted pair. With road events each path is checked for the affected edges on the way."""
        by_ends: dict[travel.Ends, list[tuple[int, int]]] = {}
        for i, j in self.base.pairs:
            by_ends.setdefault((self.points[i], self.sites[j]), []).append((i, j))

        def look(ends: travel.Ends, nodes: np.ndarray) -> None:
            for case, event in self.roads.items():
                if event.on(nodes):
                    self.touched[case].update(by_ends[ends])
                    for pair in by_ends[ends]:
                        self.links_used[pair] = _assumed_links(self.network.graph, nodes)

        self.routes = travel.routes(self.network, self.points, self.sites, self.base.pairs, progress=self.progress,
                                    stage="Calculating baseline routes", visit=look if self.roads else None)

    def _baseline_options(self) -> dict[tuple[int, int], Option]:
        base = self.base
        if base.saved is not None:
            return {(0, self.where[code]): _from_row(row) for code, row in base.saved.by_port().items()}
        out = {pair: self._road_option(route) for pair, route in self.routes.items()}
        for i, record in enumerate(base.records):
            for facility, given in record.supplied.items():
                out[i, self.where[facility]] = Option("usable", given.hours, None, given.cost_inr_per_tonne, "supplied")
        return out

    def _road_option(self, route: travel.Route, extra_cost: float | None = 0.0) -> Option:
        if not route.reachable:
            return Option(route.status, reason=route.reason, route=route)
        cost = None
        if self.base.cost_basis == "road_model" and extra_cost is not None:
            cost = road_price(route.km, route.hours(VehicleType.LMV), self.base.rates) + extra_cost
        return Option("usable", route.hours(self.base.vehicle), route.km, cost, "road", route=route)

    def _first_choice(self, i: int) -> Placement:
        record = self.base.records[i]
        if self.base.basis == "model_selected":
            return self._best(i, self.before)
        if record.assigned is None:
            return Placement(None, "no baseline assignment was given", unknown=True)
        return Placement(self.where[record.assigned])

    # -- choosing ---------------------------------------------------------- #

    def _refusal(self, option: Option) -> str | None:
        """Why a facility cannot be chosen under the study's own rules; None when it can."""
        if not option.usable:
            return {"closed": "closed", "disconnected": "no road connection", "unknown": "unknown"}.get(option.status, option.reason or "not usable")
        if self.base.max_hours is not None and option.hours > self.base.max_hours:
            return f"over the limit of {self.base.max_hours:g} h"
        if self.base.objective == "generalised_cost" and option.cost is None:
            return "no price"
        return None

    def _best(self, i: int, options: dict[tuple[int, int], Option]) -> Placement:
        first, second = (("cost", "hours") if self.base.objective == "generalised_cost" else ("hours", "cost"))
        good, refused = [], []
        for name in self.base.records[i].permitted:
            option = options[i, self.where[name]]
            refusal = self._refusal(option)
            if refusal is None:
                other = getattr(option, second)
                good.append((getattr(option, first), math.inf if other is None else other, name))
            else:
                refused.append(refusal)
        if good:
            return Placement(self.where[min(good)[2]])
        if not refused:
            return Placement(None, "no facility is permitted")
        return Placement(None, "; ".join(f"{r} ({refused.count(r)})" if len(set(refused)) > 1 else r for r in sorted(set(refused))),
                         unknown=any(r in ("unknown", "no price") for r in refused))

    def _after(self, i: int, options: dict[tuple[int, int], Option], changed: dict[tuple[int, int], Option]) -> Placement:
        """Where the record goes in a scenario. What the event does not touch stays exactly as it was."""
        now = self.placed[i]
        if now.facility is None:
            return now if now.unknown and self.base.basis != "model_selected" else self._best(i, options)
        if self.base.basis == "model_selected" and self.request.adaptation == "best_permitted":
            best = self._best(i, options)
            kept = changed.get((i, now.facility)) is None and best.facility is not None and self._equal(options[i, best.facility], options[i, now.facility])
            return now if kept else best
        if (i, now.facility) not in changed or self._holds(self.before[i, now.facility], options[i, now.facility]):
            return now
        if self.request.adaptation == "fixed":
            return Placement(None, self._lost(options[i, now.facility]), unknown=options[i, now.facility].status == "unknown")
        best = self._best(i, options)
        return best if best.facility is not None else replace(best, reason=f"{self._lost(options[i, now.facility])}; others: {best.reason}")

    def _holds(self, was: Option, now: Option) -> bool:
        """The facility in use can stay: the study's rules allow it, or it broke them before and the trip is no longer now."""
        return self._refusal(now) is None or (was.usable and now.usable and self._refusal(was) is not None and now.hours <= was.hours + SAME_HOURS)

    def _equal(self, a: Option, b: Option) -> bool:
        key = "cost" if self.base.objective == "generalised_cost" else "hours"
        return getattr(a, key) == getattr(b, key)

    def _lost(self, option: Option) -> str:
        refusal = self._refusal(option)
        return {"closed": "the assigned facility is closed", "no road connection": "the assigned facility has no road connection"}.get(refusal, refusal)

    # -- cases ------------------------------------------------------------- #

    def baseline_case(self) -> PlanningCase:
        if not self.base.facilities:
            rows = [{**self.who(i), "status": "not_compared", "reason": "each case shows today's nearest terminal"} for i in range(len(self.placed))]
            return PlanningCase(case_id=BASELINE, status="complete", rows=rows, totals={
                "total_weight": math.fsum(r["weight"] for r in rows), "served_weight": None, "unserved_weight": None, "unresolved_weight": None, "facilities": []})
        rows = []
        for i, placed in enumerate(self.placed):
            option = None if placed.facility is None else self.before[i, placed.facility]
            rows.append({**self.who(i), "facility_id": None if option is None else self.base.facilities[placed.facility].id,
                         **self._offer(option), "status": _status(placed), "reason": placed.reason if option is None else option.reason,
                         **_route_notes(option)})
        by = {s: math.fsum(r["weight"] for r in rows if r["status"] == s) for s in ("served", "unserved", "unresolved")}
        totals = {"total_weight": math.fsum(r["weight"] for r in rows), "served_weight": by["served"], "unserved_weight": by["unserved"],
                  "unresolved_weight": by["unresolved"],
                  "facilities": [{"facility_id": f.id, "name": f.name, "records": sum(r["facility_id"] == f.id for r in rows),
                                  "weight": math.fsum(r["weight"] for r in rows if r["facility_id"] == f.id)} for f in self.base.facilities]}
        return PlanningCase(case_id=BASELINE, status="partial" if by["unresolved"] else "complete", rows=rows, totals=totals)

    def case(self, scenario) -> tuple[PlanningCase, list[PlanningWarning]]:
        event = scenario.event
        self.progress.step(f"Preparing case {scenario.case_id}", 0, 1)
        if event.type == "terminal_opened":
            return terminal_access.compare(self, scenario)
        effect = {"facility_closed": self._facility_closed, "road_closed": self._road, "road_slowed": self._road,
                  "expressway_opened": self._expressway}[event.type](scenario)
        options = {**self.before, **effect.options}
        rows = [self._row(i, options, effect) for i in range(len(self.base.records))]
        totals = {"event": {"type": event.type, **effect.summary}, **_totals(rows, self.base, effect.exposed is not None)}
        unresolved = totals["by_allocation_outcome"]["unresolved"]["records"]
        changes = [{"field": "event", "from": None, "to": event.model_dump(mode="json", exclude={"alignment", "section_ids"}), "note": None}]
        case = PlanningCase(case_id=scenario.case_id, baseline_case_id=BASELINE, changes=changes, rows=rows, totals=totals,
                            status="complete" if not unresolved else "unavailable" if unresolved == len(rows) else "partial")
        return case, [*(w.model_copy(update={"case_id": scenario.case_id}) for w in effect.warnings), *_case_warnings(case, self.base)]

    def who(self, i: int) -> dict[str, Any]:
        r = self.base.records[i]
        return {"row_id": r.id, "record_id": r.id, "place": r.name, "state": r.state, "district": r.district, "district_code": r.district_code,
                "latitude": r.point[0] if r.point else None, "longitude": r.point[1] if r.point else None, "weight": r.weight}

    @staticmethod
    def _offer(option: Option | None, prefix: str = "") -> dict[str, Any]:
        o = option or Option("unusable")
        return {f"{prefix}hours": o.hours, f"{prefix}km": o.km, f"{prefix}cost_inr_per_tonne": o.cost, f"{prefix}mode": o.mode}

    def _row(self, i: int, options: dict[tuple[int, int], Option], effect: Effect) -> dict[str, Any]:
        names = self.base.facilities
        was, now = self.placed[i], self._after(i, options, effect.options)
        old = None if was.facility is None else self.before[i, was.facility]
        new = None if now.facility is None else options[i, now.facility]
        # The route outcome is about one fixed destination: the baseline facility or, without one, the nearest ever reached.
        fixed = was.facility if was.facility is not None else self._nearest(i, options)
        exposed = None
        if effect.exposed is not None and not was.unknown:
            exposed = was.facility is not None and effect.exposed.get((i, was.facility), False)
        if now.facility is None:
            outcome = "unresolved" if now.unknown else "unserved"
        elif was.facility is None:
            outcome = "newly_served"
        else:
            outcome = "retained" if now.facility == was.facility else "diverted"
        review = [effect.review[i, j] for j in sorted({j for j in (fixed, now.facility) if j is not None}) if (i, j) in effect.review]
        return {
            **self.who(i), "baseline_status": _status(was),
            "baseline_facility_id": None if old is None else names[was.facility].id, **self._offer(old, "baseline_"),
            "facility_id": None if new is None else names[now.facility].id, **self._offer(new),
            "hours_change": _minus(new and new.hours, old and old.hours), "km_change": _minus(new and new.km, old and old.km),
            "cost_change_inr_per_tonne": _minus(new and new.cost, old and old.cost),
            "exposed": exposed, "allocation_outcome": outcome,
            "route_outcome": "unknown" if fixed is None and was.unknown else _route_outcome(
                None if fixed is None else self.before[i, fixed], None if fixed is None else options[i, fixed]),
            "route_facility_id": None if fixed is None else names[fixed].id,
            "route_hours_after": None if fixed is None else options[i, fixed].hours,
            "reason": now.reason, "needs_review": bool(review), "review_note": "; ".join(review) or None, **_route_notes(new)}

    def _nearest(self, i: int, options: dict[tuple[int, int], Option]) -> int | None:
        for table in (self.before, options):
            reached = [(table[i, j].hours, name, j) for name in self.base.records[i].permitted
                       for j in [self.where[name]] if table[i, j].usable]
            if reached:
                return min(reached)[2]
        return next((self.where[name] for name in self.base.records[i].permitted), None)

    # -- events ------------------------------------------------------------ #

    def _facility_closed(self, scenario) -> Effect:
        j = self.events[scenario.case_id]
        pairs = [pair for pair in self.before if pair[1] == j]
        site = self.base.facilities[j]
        return Effect({p: Option("closed", reason="closed in this case") for p in pairs}, {p: True for p in pairs},
                      summary={"facility_id": site.id, "name": site.name})

    def _road(self, scenario) -> Effect:
        """Recalculate only trips whose own path uses the road, entering the network where they did before.

        Letting such a trip join the network somewhere else would jump over the closure in a straight line. Where only
        that helps, the trip counts as lost and is marked for review with the time it would take.
        """
        road = self.roads[scenario.case_id]
        touched = sorted(self.touched[scenario.case_id])
        effect = Effect(summary={**road.summary, "routes_affected": len(touched)}, exposed=dict.fromkeys(touched, True))
        for other in road.summary["left_open_beside"]:
            effect.warnings.append(warning(
                "road_beside_stays_open", f"{other['road']} runs beside the chosen stretch for {other['km']:.1f} km and is not restricted.",
                "Trips may simply change to it.", "If the event blocks it too, choose its sections as well."))
        if self.base.saved is not None and touched:
            truck = {p for p in touched if self.before[p].mode == "road"}
            effect.exposed = {p: p in truck for p in touched}
        if not touched:
            return effect
        network = graph_edit.restricted(self.network, road.affected, road.factor)
        middle = _middle_points(network.graph, road)
        found_links: dict[travel.Ends, set[graph_edit.Edge]] = {}
        pinned = {(self.points[i], self.sites[j]): self.routes[i, j].doors for i, j in touched}
        after = travel.routes(network, self.points, self.sites, touched, progress=self.progress, stage=f"Rerouting case {scenario.case_id}",
                              doors=lambda ends: pinned[ends],
                              visit=lambda ends, nodes: found_links.__setitem__(ends, _assumed_links(network.graph, nodes)))
        free = travel.routes(network, self.points, self.sites, touched, progress=self.progress,
                             stage=f"Checking other ways in for case {scenario.case_id}", doors=lambda ends: tuple(self.network.entries(p) for p in ends))
        for pair in touched:
            i, j = pair
            other, vehicle = free[pair], self.base.vehicle
            if other.reachable and (not after[pair].reachable or other.hours(vehicle) < after[pair].hours(vehicle) - SAME_HOURS):
                effect.review[pair] = (f"{other.hours(vehicle):.2f} h if local roads lead to another highway entry point; "
                                       "the model has no road for that link")
            fresh = found_links.get((self.points[i], self.sites[j]), set()) - self.links_used.get(pair, set())
            if fresh and _near(network.graph, fresh, middle):
                effect.review[pair] = "; ".join([*([effect.review[pair]] if pair in effect.review else []),
                                                 "the way round uses an assumed junction near the closed road"])
        effect.options = self._changed({p: (after[p], 0.0) for p in touched})
        return effect

    def _expressway(self, scenario) -> Effect:
        event, proposal = scenario.event, self.events[scenario.case_id]
        effect = Effect(summary={
            "name": event.name, "hypothetical": True, "km": proposal.km, "speed_kmh_light_vehicle": event.speed_kmh,
            "interchanges": list(proposal.interchanges), "toll_inr_per_truck_km": event.toll_inr_per_km,
            "allowed_vehicles": [v.value for v in event.allowed_vehicles] if event.allowed_vehicles else None,
            "alignment": [list(p) for p in event.alignment]})
        truck = self.base.vehicle if self.base.saved is None else VehicleType.MAV_20T    # the freight model prices a 20 t truck
        if event.allowed_vehicles and truck not in event.allowed_vehicles:
            effect.warnings.append(warning("vehicle_not_allowed", "The vehicle of this study may not use the proposed road.",
                                           "Every trip stays as it was.", "Change vehicle_type, or the vehicles the road allows."))
            return effect
        ways_in = functools.cache(lambda point: proposal.entries(self.network, point))
        after = self._on_proposal(scenario, proposal, proposal.network, self.base.pairs, self.network.entries)
        beside = {p for p in {*self.points, *self.sites} if len(ways_in(p)) > len(self.network.entries(p))}
        pairs = [(i, j) for i, j in after if self.points[i] in beside or self.sites[j] in beside]
        if pairs:
            # Such a trip may also enter at the interchange. That is a way onto the old road too, which it does not have today and which is no
            # gain from the new road: the trip is compared with itself without the new road, and what that saves is taken off today's trip.
            direct = self._on_proposal(scenario, proposal, proposal.network, pairs, ways_in)
            without = self._on_proposal(scenario, proposal, proposal.without_road(), pairs, ways_in)
            for pair in pairs:
                (new, km), (same, _), today = direct[pair], without[pair], self.routes[pair]
                if not new.reachable or same.reachable and not today.reachable:
                    continue
                if same.reachable:
                    new = replace(new, network_hours=new.network_hours + today.hours(VehicleType.LMV) - same.hours(VehicleType.LMV),
                                  network_km=new.network_km + today.km - same.km)
                if not after[pair][0].reachable or new.hours(VehicleType.LMV) < after[pair][0].hours(VehicleType.LMV) - SAME_HOURS:
                    after[pair] = new, km
        moved = {(i, j): (route, self._toll(event.toll_inr_per_km, km)) for (i, j), (route, km) in after.items() if route.reachable and not (
            self.routes[i, j].reachable and route.hours(VehicleType.LMV) >= self.routes[i, j].hours(VehicleType.LMV) - SAME_HOURS)}
        effect.summary["routes_changed"] = len(moved)
        effect.options = self._changed(moved, opening=True)
        if event.toll_inr_per_km is None and self.base.cost_basis != "none":
            effect.warnings.append(warning(
                "toll_unknown", "The toll of the proposed road is not known.",
                "Truck prices cannot be recalculated, so the saved ranking stays as it was." if self.base.saved is not None
                else "Times change, but trips that use it have no price.", "Give toll_inr_per_km to compare costs."))
        return effect

    def _on_proposal(self, scenario, proposal, network, pairs, ways_in) -> dict[tuple[int, int], tuple[travel.Route, float]]:
        """Each pair's route on a network with the interchanges, entering where ``ways_in`` says, and its km on the new road."""
        km: dict[travel.Ends, float] = {}
        found = travel.routes(network, self.points, self.sites, pairs, progress=self.progress, stage=f"Rerouting case {scenario.case_id}",
                              doors=lambda ends: tuple(map(ways_in, ends)), visit=lambda ends, nodes: km.__setitem__(ends, proposal.km_on_link(nodes)))
        return {(i, j): (route, km.get((self.points[i], self.sites[j]), 0.0)) for (i, j), route in found.items()}

    def _toll(self, per_truck_km: float | None, km: float) -> float | None:
        """Extra cost per tonne: the new road's toll in place of the model's average toll on the same kilometres."""
        if per_truck_km is None:
            return None
        p = core.resolve_parameters(self.base.rates)
        return km * (per_truck_km - p.toll_cost_per_plaza / p.toll_spacing_km) / p.truck_payload_tons

    def _changed(self, moved: dict[tuple[int, int], tuple[travel.Route, float | None]], opening: bool = False) -> dict[tuple[int, int], Option]:
        """New options of the pairs whose route changed. Under a cost objective a dearer new road is simply not taken."""
        if self.base.saved is None:
            out = {pair: self._road_option(route, extra) for pair, (route, extra) in moved.items()}
            if opening and self.base.objective == "generalised_cost":
                out = {p: o for p, o in out.items() if not _cheaper(self.before[p], o)}
            return out
        links = {}
        for (i, j), (route, extra) in moved.items():
            code, old = self.base.facilities[j].id, self.routes[i, j]
            km, hours = self.base.saved.origin.links[code]
            if not route.reachable or km is None:
                links[code] = (None, None, 0.0)
            elif extra is not None:   # published tables are rounded, so the change is added to them
                links[code] = (km + route.km - old.km, hours + route.hours(VehicleType.LMV) - old.hours(VehicleType.LMV), extra)
        rows = self.base.saved.by_port(links, old_road_open=opening)
        return {(0, self.where[code]): _from_row(rows[code]) for code in links
                if _from_row(rows[code]) != self.before[0, self.where[code]]}

    def warnings(self) -> list[PlanningWarning]:
        out = []
        if self.base.weight_unit == "residents_proxy":
            out.append(warning("population_proxy", "Weights are residents, not tonnes or orders.",
                               "Results show how many people live where access changes, not freight.", "Replace them with shipment weights."))
        missing = [r.id for r, p in zip(self.base.records, self.placed) if p.unknown]
        if missing:
            out.append(warning("baseline_unknown", f"{len(missing)} records have no known baseline facility.",
                               "They are left out of exposure and shown as unresolved.", "Give their assigned_facility_id."))
        apart = sum(bool(r.permitted) and all(self.before[i, self.where[f]].status == "disconnected" for f in r.permitted)
                    for i, r in enumerate(self.base.records))
        if apart:
            out.append(warning("disconnected_records", f"{apart} records have no mapped road to any facility, for example islands.",
                               "They appear as still disconnected and in no time or cost change.", "Plan them separately, for example by sea."))
        return out


def _from_row(row: dict[str, Any]) -> Option:
    """A port's best mode in a freight comparison as an option."""
    if not row["eligible"]:
        return Option("unusable", reason="; ".join(row["reasons"]))
    return Option("usable", row["transit_hours"], row["road_distance_km"], row["cost_inr_per_tonne"], row["mode"])


def _cheaper(old: Option, new: Option) -> bool:
    """The old way still exists and costs less than the new road, or the new road has no price."""
    return old.usable and old.cost is not None and (new.cost is None or old.cost < new.cost)


def _status(placed: Placement) -> str:
    return "served" if placed.facility is not None else "unresolved" if placed.unknown else "unserved"


def _minus(after: float | None, before: float | None) -> float | None:
    return None if after is None or before is None else after - before


def _route_notes(option: Option | None) -> dict[str, Any]:
    route = option.route if option else None
    return {"route_quality": route.quality if route else None, "route_caveats": route.caveats() if route else []}


def _route_outcome(before: Option | None, after: Option | None) -> str:
    if before is None or after is None:
        return "still_disconnected"
    if "unknown" in (before.status, after.status):
        return "unknown"
    if not before.usable:
        return "newly_reachable" if after.usable else "still_disconnected"
    if not after.usable:
        return "lost_access"
    change = after.hours - before.hours
    return "unchanged" if abs(change) <= SAME_HOURS else "worsened" if change > 0 else "improved"


def _assumed_links(graph, nodes: np.ndarray) -> set[graph_edit.Edge]:
    a, b = nodes[:-1], nodes[1:]
    if not a.size:
        return set()
    marked = np.asarray(graph.nh_bridge_mask[a, b]).ravel() != 0
    return {graph_edit.edge(u, v) for u, v in zip(a[marked].tolist(), b[marked].tolist())}


def _middle_points(graph, road: RoadEvent) -> np.ndarray:
    return np.asarray(graph.nh_node_xy)[np.unique([n for e in road.affected.chosen for n in e])]


def _near(graph, edges: set[graph_edit.Edge], points: np.ndarray) -> bool:
    xy = np.asarray(graph.nh_node_xy)[np.unique([n for e in edges for n in e])]
    return bool((np.hypot(*(xy[:, None, :] - points[None, :, :]).transpose(2, 0, 1)).min(axis=1) <= REVIEW_KM * 1000).any())


def _totals(rows: list[dict[str, Any]], base: Baseline, takes_away: bool) -> dict[str, Any]:
    """Weights before and after, exposure, and time and cost changes over records served in both cases."""
    def weigh(chosen: Iterable[dict[str, Any]]) -> float:
        return math.fsum(r["weight"] for r in chosen)

    def grouped(name: str, values: tuple[str, ...]) -> dict[str, dict[str, float]]:
        return {v: {"records": sum(r[name] == v for r in rows), "weight": weigh(r for r in rows if r[name] == v)} for v in values}

    served = [r for r in rows if r["baseline_facility_id"] is not None]
    exposed = [r for r in served if r["exposed"]]
    both = [r for r in served if r["facility_id"] is not None]
    priced = [r for r in both if r["cost_change_inr_per_tonne"] is not None]
    timed = [r for r in both if r["hours_change"] is not None]
    faster = sorted((r for r in timed if r["hours_change"] < -SAME_HOURS), key=lambda r: (r["hours_change"], r["row_id"]))
    slower = sorted((r for r in timed if r["hours_change"] > SAME_HOURS), key=lambda r: (-r["hours_change"], r["row_id"]))
    diverted = [r for r in rows if r["allocation_outcome"] == "diverted"]
    before = weigh(served)
    return {
        "total_weight": weigh(rows), "baseline_served_weight": before, "served_weight": weigh(r for r in rows if r["facility_id"] is not None),
        "weight_without_known_baseline": weigh(r for r in rows if r["baseline_status"] == "unresolved"),
        "exposed_weight": weigh(exposed) if takes_away else None, "exposed_records": len(exposed) if takes_away else None,
        "exposed_percent_of_served": 100.0 * weigh(exposed) / before if takes_away and before else None,
        "by_allocation_outcome": grouped("allocation_outcome", ALLOCATION_OUTCOMES), "by_route_outcome": grouped("route_outcome", ROUTE_OUTCOMES),
        "diverted_to": [{"facility_id": f.id, "name": f.name, "records": sum(r["facility_id"] == f.id for r in diverted),
                         "weight": weigh(r for r in diverted if r["facility_id"] == f.id)}
                        for f in base.facilities if any(r["facility_id"] == f.id for r in diverted)],
        "comparable": {
            "weight": weigh(both), **({"priced_weight": None, "unpriced_weight": None} if base.cost_basis == "none" else
                                      {"priced_weight": weigh(priced), "unpriced_weight": weigh(r for r in both if r["cost_change_inr_per_tonne"] is None)}),
            "cost_change_inr_per_month": math.fsum(r["weight"] * r["cost_change_inr_per_tonne"] for r in priced)
            if priced and base.weight_unit == "tonnes_per_month" else None},
        "time": {"weight_unit": f"{base.weight_unit} x hours", "saved": -math.fsum(r["weight"] * r["hours_change"] for r in faster) + 0.0,
                 "added": math.fsum(r["weight"] * r["hours_change"] for r in slower), "records_faster": len(faster), "records_slower": len(slower),
                 "most_saved": [_brief(r) for r in faster[:TOP]], "most_added": [_brief(r) for r in slower[:TOP]]},
        "needs_review": sum(r["needs_review"] for r in rows)}


def _brief(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r[k] for k in ("record_id", "place", "state", "weight", "baseline_hours", "hours", "hours_change")}


def _case_warnings(case: PlanningCase, base: Baseline) -> list[PlanningWarning]:
    totals, out = case.totals, []
    if totals["diverted_to"]:
        out.append(warning("no_capacity_check", "Diverted volume is not checked against what the other facilities can take.",
                           "The new assignment shows where trips would go, not that they fit.", "Ask the receiving facility.", case_id=case.case_id))
    if totals["needs_review"]:
        out.append(warning("needs_review", f"{totals['needs_review']} records have a way round that the road data cannot confirm.",
                           "Their extra time or lost access may be overstated or understated.", "Read review_note and check these roads locally.",
                           case_id=case.case_id))
    if totals["comparable"]["unpriced_weight"]:
        out.append(warning("unpriced_weight", f"{quantity(totals['comparable']['unpriced_weight'])} of the comparable weight has no price.",
                           "The cost change covers the priced weight only.", "Supply the missing price.", case_id=case.case_id))
    unserved = totals["by_allocation_outcome"]["unserved"]
    lost = [r for r in case.rows if r["allocation_outcome"] == "unserved" and r["baseline_facility_id"] is not None]
    if lost:
        out.append(warning("newly_unserved", f"{len(lost)} records lose their service in this case ({unserved['records']} are unserved in all).",
                           "Their cost is not counted as a saving.", "Read the reason of each row.", case_id=case.case_id))
    return out
