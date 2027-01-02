"""Choose up to three warehouse sites that reach the most demand within a time limit, by checking every combination.

This is maximum coverage without capacities: a site inside the limit serves all of a customer's demand. At most 20
candidates and three openings give 1,140 combinations, so the best set is found by looking at all of them, not by a
heuristic (hub_optimizer.py handles larger, approximate questions).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
import math
from typing import Any

import numpy as np

from server.models.insight_vocabulary import ToolInputError
from server.models.planning import (
    BASELINE, MAX_PAIRS, PlanningCase, PlanningResult, PlanningWarning, WarehousePlanRequest,
)
from server.services.planning import places, travel
from server.services.planning.contract import Progress, envelope, stage4_run, validated, warning

ALTERNATIVES = 2
SAME_SITE_M = 100.0


@dataclass(frozen=True)
class SiteSet:
    """New sites opened together with the existing ones, scored with unknown travel times counted as out of reach."""
    new: tuple[int, ...]
    covered: Fraction
    weighted_hours: Fraction
    best_case: Fraction           # coverage if unknown trips take zero hours
    minimum_hours: Fraction       # corresponding lower bound for the weighted-time tie-break


def _whole(values: np.ndarray) -> tuple[np.ndarray, int]:
    """Decimal figures as whole numbers, and how many of these make 1."""
    exact = [Fraction(repr(v)) for v in values.ravel().tolist()]
    one = math.lcm(*(f.denominator for f in exact))
    return np.array([int(f * one) for f in exact], dtype=object).reshape(values.shape), one


class Coverage:
    """The travel table of a study: rows are sites in ID order, columns are demand records.

    ``hours`` holds infinity for a proven disconnection and NaN for a time that could not be calculated. Weights are added up
    exactly: as floats, 0.1 + 0.2 is more than 0.3, and that would decide between two sets that serve the same.
    """

    def __init__(self, site_ids: Sequence[str], hours: np.ndarray, weights: Sequence[float], limit: float):
        if list(site_ids) != sorted(site_ids):
            raise ValueError("sites must be in ID order, so that ties go to the first ID")
        self.ids, self.hours, self.weights, self.limit = tuple(site_ids), np.asarray(hours, dtype=float), np.asarray(weights, dtype=float), limit
        self._known = np.where(np.isnan(self.hours), np.inf, self.hours)
        self._weights, self._one = _whole(self.weights)
        inside, self._hour = _whole(np.where(self._known <= limit, self._known, 0.0))       # no other time is ever added up
        self._time = inside * self._weights

    def weight(self, rows: np.ndarray | Sequence[int] | slice) -> Fraction:
        """What some demand records weigh together. ``rows`` are their numbers, or a mark for each record."""
        return Fraction(sum(self._weights[rows].tolist()), self._one)

    def total(self) -> Fraction:
        return self.weight(slice(None))

    def assign(self, sites: Sequence[int]) -> tuple[np.ndarray, np.ndarray]:
        """(site index or -1, hours) of the fastest open site for every demand record, whatever the limit."""
        if not len(sites):
            return np.full(len(self.weights), -1), np.full(len(self.weights), np.inf)
        rows = np.array(sorted(sites))
        table = self._known[rows]
        nearest = table.argmin(axis=0)            # the first of equal times, so the lowest ID
        hours = table[nearest, np.arange(table.shape[1])]
        return np.where(np.isfinite(hours), rows[nearest], -1), hours

    def score(self, new: Sequence[int], existing: Sequence[int]) -> SiteSet:
        opened = [*existing, *new]
        nearest, hours = self.assign(opened)
        inside = hours <= self.limit
        unknown = np.isnan(self.hours[opened]).any(axis=0) if opened else np.zeros(len(self.weights), dtype=bool)

        def weighted(mask):
            return Fraction(sum(self._time[nearest[mask], mask].tolist()), self._one * self._hour)

        return SiteSet(tuple(new), self.weight(inside), weighted(inside), self.weight(inside | unknown), weighted(inside & ~unknown))

    def search(self, count: int, candidates: Sequence[int], mandatory: Sequence[int], existing: Sequence[int]) -> list[SiteSet]:
        """Every way to open ``count`` new sites, best first: most weight, then least weighted time, then lowest IDs."""
        found = [self.score(sorted([*mandatory, *extra]), existing) for extra in combinations(sorted(candidates), count - len(mandatory))]
        return sorted(found, key=lambda s: (-s.covered, s.weighted_hours, [self.ids[i] for i in s.new]))


def proven(ranked: Sequence[SiteSet]) -> bool:
    """Even the most optimistic alternative must lose on coverage, weighted time or sorted site IDs."""
    first = ranked[0]
    winner = (-first.covered, first.weighted_hours, first.new)
    return all(winner < (-s.best_case, s.minimum_hours, s.new) for s in ranked[1:])


def plan_warehouses(request: WarehousePlanRequest | dict[str, Any], store=None, progress: Progress | None = None) -> PlanningResult:
    """The best one, two and three openings, what each adds, who stays outside the limit, and the next-best sets."""
    from server.dependencies import get_data_store

    request, store, progress = validated(WarehousePlanRequest, request), store or get_data_store(), progress or Progress()
    sites = sorted((s for s in request.sites if s.role != "excluded"), key=lambda s: s.site_id)
    excluded = sorted(s.site_id for s in request.sites if s.role == "excluded")
    roles = {role: [i for i, s in enumerate(sites) if s.role == role] for role in ("existing", "candidate", "mandatory")}
    _check_counts(request, sites, roles)
    pairs = len(sites) * len(request.demand)
    if pairs > MAX_PAIRS:
        raise ToolInputError(f"{len(sites)} sites with {len(request.demand)} demand rows are {pairs:,} routes; the limit is {MAX_PAIRS:,}. "
                             "Remove sites or merge customers at the same place.")
    progress.step("Finding places", 0, 1)
    number = {s.site_id: i for i, s in enumerate(request.sites, start=1)}
    found = places.resolve_rows(store, [*((f"sites row {number[s.site_id]}", s.location) for s in sites),
                                        *((f"demand row {i}", d.location) for i, d in enumerate(request.demand, start=1))])
    site_places, demand_places = found[:len(sites)], found[len(sites):]
    _check_distinct(sites, site_places, number)
    progress.step("Finding places", 1, 1)

    network = travel.capture(store)
    routes = travel.routes(network, [(p.latitude, p.longitude) for p in site_places],
                           [(p.latitude, p.longitude) for p in demand_places], progress=progress,
                           public_districts=all(row.location.type == "district" for row in [*sites, *request.demand]))
    hours = np.full((len(sites), len(request.demand)), np.nan)
    for (i, j), route in routes.items():
        hours[i, j] = route.hours(request.vehicle_type) if route.reachable else math.inf if route.status == "disconnected" else math.nan
    table = Coverage([s.site_id for s in sites], hours, [d.weight for d in request.demand], request.max_hours)
    study = _Study(request, sites, site_places, demand_places, routes, table, roles)

    cases = [study.case(BASELINE, table.score((), roles["existing"]), None, None)]
    if request.locked_site_ids is not None:
        chosen = [table.ids.index(i) for i in sorted(request.locked_site_ids)]
        cases.append(study.case("locked", table.score(chosen, roles["existing"]), None, cases[0]))
    else:
        counts = range(max(1, len(roles["mandatory"])), request.new_site_count + 1)
        for position, count in enumerate(counts):
            progress.step("Comparing site sets", position, len(counts))
            ranked = table.search(count, roles["candidate"], roles["mandatory"], roles["existing"])
            cases.append(study.case(f"open_{count}", ranked[0], ranked, cases[-1], first=cases[0]))
        progress.step("Comparing site sets", len(counts), len(counts))
    unknown = int(np.isnan(hours).sum())
    inputs = {
        "weight_unit": request.weight_unit, "weight_vintage": request.weight_vintage, "new_site_count": request.new_site_count,
        "max_hours": request.max_hours, "vehicle_type": request.vehicle_type.value, "locked_site_ids": request.locked_site_ids,
        "sites": [{"site_id": s.site_id, "role": s.role, **_place(p)} for s, p in zip(sites, site_places)],
        "excluded_site_ids": excluded, "demand_rows": len(request.demand), "demand_weight": float(table.total()), "planned_routes": pairs,
        "units": {"time": "hours, one way, driving only", "distance": "km", "weight": request.weight_unit},
    }
    return envelope(
        "warehouses", store, inputs=inputs, cases=cases, status="partial" if unknown else "complete",
        provenance={"graph_fingerprint": network.fingerprint, "stage4_run_id": stage4_run(store), "search": "locked set" if request.locked_site_ids else "every combination",
                    "sources": ["roads/india_nh_network.parquet"], "unknown_routes": unknown},
        warnings=_warnings(request, cases, routes, unknown),
        limitations=["Coverage has no capacities: a site inside the limit is taken to serve all of a customer's demand.",
                     "Times are free-flow National Highway estimates with straight-line access; a vehicle class changes speed only and "
                     "does not show that a truck may use every road.",
                     "Land, leases, stock and opening hours are not considered."])


def _check_counts(request: WarehousePlanRequest, sites, roles) -> None:
    openable, mandatory = len(roles["candidate"]) + len(roles["mandatory"]), len(roles["mandatory"])
    if request.locked_site_ids is not None:
        known = {s.site_id for s in sites if s.role != "existing"}
        if len(set(request.locked_site_ids)) != len(request.locked_site_ids) or not set(request.locked_site_ids) <= known:
            raise ToolInputError("locked_site_ids must name distinct candidate or mandatory sites of this study")
        if not {s.site_id for s in sites if s.role == "mandatory"} <= set(request.locked_site_ids):
            raise ToolInputError("locked_site_ids must include every mandatory site")
        return
    if mandatory > request.new_site_count:
        raise ToolInputError(f"{mandatory} sites are mandatory but new_site_count is {request.new_site_count}. Raise the count or relax a role.")
    if openable < request.new_site_count:
        raise ToolInputError(f"new_site_count is {request.new_site_count} but only {openable} sites may be opened. Add candidates or lower the count.")


def _check_distinct(sites, found, number) -> None:
    from server.services.logistics_insights import geodesic_km

    for (a, p), (b, q) in combinations(zip(sites, found), 2):
        if float(geodesic_km(p.longitude, p.latitude, q.longitude, q.latitude)) * 1000 <= SAME_SITE_M:
            raise ToolInputError(f"sites rows {number[a.site_id]} and {number[b.site_id]} are the same place. Keep one of them.")


def _place(p) -> dict[str, Any]:
    return {"name": p.canonical_name, "state": p.state, "district": p.district, "latitude": p.latitude, "longitude": p.longitude,
            "point": {"district": "district representative point", "coordinate": "your coordinate"}.get(p.type, "registered facility or place")}


class _Study:
    """Turns a scored set into the rows and totals of one case."""

    def __init__(self, request, sites, site_places, demand_places, routes, table: Coverage, roles):
        self.request, self.sites, self.site_places, self.demand_places = request, sites, site_places, demand_places
        self.routes, self.table, self.roles = routes, table, roles
        self.covered: dict[str, Fraction] = {}        # by case ID

    def _rows(self, opened: list[int]) -> list[dict[str, Any]]:
        table = self.table
        nearest, hours = table.assign(opened)
        rows = []
        for j, demand in enumerate(self.request.demand):
            i = int(nearest[j])
            route = self.routes[i, j] if i >= 0 else None
            unknown = any(np.isnan(table.hours[k, j]) for k in opened)
            inside = i >= 0 and hours[j] <= table.limit
            if inside:
                status, reason = "covered", None
            elif unknown:
                status, reason = "unknown", "a travel time could not be calculated"
            elif i >= 0:
                status, reason = "beyond_limit", f"the nearest open site is {hours[j]:.2f} h away, over {table.limit:g} h"
            elif opened:
                status, reason = "disconnected", self.routes[opened[0], j].reason
            else:
                status, reason = "no_site", "no site is open"
            place = self.demand_places[j]
            rows.append({
                "row_id": demand.demand_id, "demand_id": demand.demand_id, "place": place.canonical_name, "state": place.state,
                "latitude": place.latitude, "longitude": place.longitude, "weight": demand.weight, "status": status,
                "assigned_site_id": table.ids[i] if inside else None,
                "nearest_site_id": table.ids[i] if i >= 0 else None,
                "hours": float(hours[j]) if i >= 0 else None, "km": route.km if route else None, "reason": reason,
                "sites_in_reach": [table.ids[k] for k in sorted(opened) if table._known[k, j] <= table.limit],
                "route_quality": route.quality if route else None, "route_caveats": route.caveats() if route else []})
        return rows

    def case(self, case_id: str, chosen: SiteSet, ranked: list[SiteSet] | None, previous: PlanningCase | None,
             first: PlanningCase | None = None) -> PlanningCase:
        table, existing = self.table, self.roles["existing"]
        opened = [*existing, *chosen.new]
        rows, total = self._rows(opened), table.total()
        by_status = {s: self._weight(rows, lambda r: r["status"] == s) for s in ("covered", "beyond_limit", "disconnected", "unknown", "no_site")}
        base = first or previous
        self.covered[case_id] = chosen.covered

        def gain(case: PlanningCase | None) -> float | None:
            return None if case is None else float(chosen.covered - self.covered[case.case_id])
        totals: dict[str, Any] = {
            "new_site_ids": [table.ids[i] for i in chosen.new], "open_site_ids": [table.ids[i] for i in sorted(opened)],
            **self._reach(chosen),
            "covered_customers": sum(r["status"] == "covered" for r in rows), "customers": len(rows), "total_weight": float(total),
            "weight_by_status": by_status, "gain_over_existing": gain(base), "gain_over_previous_count": gain(previous),
            "sites_changed_from_previous": None if previous is None else sorted(
                set(previous.totals["new_site_ids"]) - {table.ids[i] for i in chosen.new}),
            "sites": self._sites(opened, rows, chosen),
            "gaps": [r["demand_id"] for r in sorted((r for r in rows if r["status"] != "covered"), key=lambda r: (-r["weight"], r["demand_id"]))],
        }
        if ranked is not None:
            certain = proven(ranked)
            totals["proven_best"] = certain
            totals["sets_checked"] = len(ranked)
            totals["alternatives"] = [self._alternative(s, chosen) for s in ranked[1:1 + ALTERNATIVES]]
        changes = [] if previous is None else [{"field": "new_site_ids", "from": [], "to": totals["new_site_ids"], "note": None}]
        return PlanningCase(case_id=case_id, baseline_case_id=None if previous is None else BASELINE,
                            status="partial" if by_status["unknown"] else "complete", changes=changes, rows=rows, totals=totals)

    def _weight(self, rows: list[dict[str, Any]], which) -> float:
        return float(self.table.weight([j for j, r in enumerate(rows) if which(r)]))

    def _reach(self, found: SiteSet) -> dict[str, float | None]:
        return {"covered_weight": float(found.covered), "covered_percent": float(100 * found.covered / self.table.total()),
                "mean_hours_covered": float(found.weighted_hours / found.covered) if found.covered else None}

    def _alternative(self, other: SiteSet, chosen: SiteSet) -> dict[str, Any]:
        return {"new_site_ids": [self.table.ids[i] for i in other.new], **self._reach(other),
                "weight_less_than_best": float(chosen.covered - other.covered)}

    def _sites(self, opened: list[int], rows: list[dict[str, Any]], chosen: SiteSet) -> list[dict[str, Any]]:
        """What each open site serves, and what would be lost without it while the others stay."""
        out = []
        for i in sorted(opened):
            own = self.table.ids[i]
            rest = self.table.score([k for k in opened if k != i], ())
            out.append({"site_id": own, "place": self.site_places[i].canonical_name, "latitude": self.site_places[i].latitude,
                        "longitude": self.site_places[i].longitude, "role": self.sites[i].role,
                        "assigned_weight": self._weight(rows, lambda r: r["assigned_site_id"] == own),
                        "assigned_customers": sum(r["assigned_site_id"] == own for r in rows),
                        "weight_in_reach": self._weight(rows, lambda r: own in r["sites_in_reach"]),
                        "lost_without_it": float(chosen.covered - rest.covered)})
        return out


def _warnings(request: WarehousePlanRequest, cases: list[PlanningCase], routes, unknown: int) -> list[PlanningWarning]:
    out = []
    if unknown:
        out.append(warning("unknown_routes", f"{unknown} travel times could not be calculated.",
                           "The study is partial. A set is only called best where no unknown time could change that.",
                           "Rerun; if it repeats, check the highway layer."))
    if request.weight_unit == "residents_proxy":
        out.append(warning("population_proxy", "Weights are residents, not orders or tonnes.",
                           "Results show how many people live within reach, not demand served.", "Replace them with real shipment weights."))
    last = cases[-1]
    weak = [r["demand_id"] for r in last.rows if r["status"] == "covered" and r["route_quality"] == "low_confidence"]
    if weak:
        out.append(warning("low_confidence_routes", f"{len(weak)} covered customer{' has' if len(weak) == 1 else 's have'} a low-confidence route.",
                           "Their travel time may be wrong by more than the margin to the limit.", "Check these roads locally.",
                           case_id=last.case_id))
    apart = [r["demand_id"] for r in last.rows if r["status"] == "disconnected"]
    if apart:
        out.append(warning("disconnected_demand", f"{len(apart)} customer{' has' if len(apart) == 1 else 's have'} no road connection to an open site.",
                           "They count as unserved in every percentage.", "Plan them separately, for example by sea.", case_id=last.case_id))
    return out
