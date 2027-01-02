"""Assign one month of shipments to lanes and decide which warehouses to open, at the least cost that keeps the service.

The recorded assignment is replayed first, so every saving is measured against a baseline that reconciles. A solve is
exact and bounded in time, its result is checked again from the ledger, and a plan that serves less is never shown as
a saving.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
import math
from typing import Any

import numpy as np
from pydantic import ValidationError
import scipy
from scipy.sparse import coo_matrix, csr_matrix, vstack

from server.models.insight_vocabulary import ToolInputError
from server.models.planning import (
    BASELINE, OPTIMISED, NetworkLane, NetworkPath, NetworkPlanRequest, NetworkScenario, NetworkShipment, NetworkStudy, NetworkWarehouse,
    PlanningCase, PlanningResult, PlanningWarning,
)
from server.services.planning import network_import
from server.services.planning.contract import Progress, envelope, explain, quantity, validated, warning
from server.services.planning.places import refuse
from server.services.planning.solver import Solver

TONNE = 1e-6               # quantities reconcile to this
RUPEE = 0.01               # plans closer than this cost the same
HOUR = 1e-9                # 1.1 h and 2.2 h add up to a hair over 3.3 h in floating point, which is not late
MAX_OPTIONS = 20_000
MAX_EXCLUSION_DETAILS = 20_000
COST_SCALE = 1e6           # what the largest possible cost is scaled to, so that tolerances mean the same in every study
SOLVED = ("optimal", "feasible_limit")


@dataclass(frozen=True)
class Tables:
    """The study as one case sees it."""
    study: NetworkStudy
    lanes: dict[str, NetworkLane]
    sites: dict[str, NetworkWarehouse]
    shipments: dict[str, NetworkShipment]
    paths: dict[str, NetworkPath]
    kinds: dict[str, str]
    alternatives: dict[str, tuple[str, ...]]
    closed: frozenset[tuple[str, str]] = frozenset()       # (lanes | nodes, ID)
    today: bool = False                                    # before any new site opens, even a required one


@dataclass(frozen=True)
class Option:
    """One shipment on one path."""
    shipment: str
    path: str
    lanes: tuple[str, ...]
    site: str | None
    destination: str
    hours: float
    lane_cost: float
    handling: float

    @property
    def cost(self) -> float:
        return self.lane_cost + self.handling


@dataclass(frozen=True)
class Load:
    """Shipments that may use exactly the same paths. Split up, their tonnes are interchangeable and are planned as one."""
    members: tuple[str, ...]               # in ID order
    tonnes: float
    options: tuple[Option, ...]            # those of the first member


@dataclass
class Plan:
    """What a solve returned: tonnes by (shipment, path), new sites, and how sure the solver is."""
    status: str
    tonnes: dict[tuple[str, str], float] = field(default_factory=dict)
    opened: tuple[str, ...] = ()
    objective: float | None = None
    bound: float | None = None
    seconds: float = 0.0
    nodes: int = 0


# --------------------------------------------------------------------------- #
# Changes of a scenario
# --------------------------------------------------------------------------- #

_FIELDS = {"lanes": ("unit_cost_inr_tonne", "hours", "capacity_tonnes"),
           "warehouses": ("status", "capacity_tonnes", "fixed_inr_month", "handling_inr_tonne", "handling_hours"),
           "shipments": ("max_hours",), "study": ("max_new_sites", "allow_split", "require_full_service", "fixed_budget_inr_month")}
_HELD = {"lanes": "lanes", "warehouses": "sites", "shipments": "shipments"}


def changed(tables: Tables, scenario: NetworkScenario, number: int) -> tuple[Tables, list[dict[str, Any]]]:
    """The tables after a scenario's changes, and the changes as before and after."""
    log: list[dict[str, Any]] = []

    def stop(position: int, text: str) -> None:
        raise ToolInputError(f"scenarios row {number}, change {position}: {text}")

    def write(position: int, table: str, key: str | None, name: str, value: Any, record: bool = True) -> None:
        nonlocal tables
        rows = None if table == "study" else getattr(tables, _HELD[table])
        row = tables.study if rows is None else rows[key]
        old = getattr(row, name)
        try:
            new = type(row).model_validate({**row.model_dump(), name: value})
        except ValidationError as error:
            stop(position, explain(error, type(row)).removeprefix("Request input is invalid. "))
        tables = replace(tables, study=new) if rows is None else replace(tables, **{_HELD[table]: {**rows, key: new}})
        if record:
            log.append({"field": f"{table}.{name}" if key is None else f"{table}[{key}].{name}", "from": old, "to": getattr(new, name), "note": scenario.note})

    for position, change in enumerate(scenario.changes, start=1):
        if change.type == "close":
            known = tables.lanes if change.table == "lanes" else {n for n, kind in tables.kinds.items() if kind in ("warehouse", "port")}
            if change.id not in known:
                stop(position, "no lane has this ID" if change.table == "lanes" else "no warehouse or port has this ID")
            tables = replace(tables, closed=tables.closed | {(change.table, change.id)})
            log.append({"field": f"{change.table}[{change.id}]", "from": "open", "to": "closed", "note": scenario.note})
            continue
        if change.field not in _FIELDS[change.table]:
            stop(position, f"{change.table} has no field that can be changed by this name; use {', '.join(_FIELDS[change.table])}")
        if change.table == "lanes" and change.field in ("unit_cost_inr_tonne", "hours") and not scenario.note:
            stop(position, "a changed lane price or time needs a note that says where it comes from")
        if change.type == "set":
            if (change.table == "study") != (change.id is None):
                stop(position, "give an id for a row, and none for the study")
            if change.id is not None and change.id not in getattr(tables, _HELD[change.table]):
                stop(position, "no row has this ID")
            write(position, change.table, change.id, change.field, change.value)
            continue
        if change.mode is not None and change.table != "lanes":
            stop(position, "mode applies to lanes only")
        rows = {key: row for key, row in getattr(tables, _HELD[change.table]).items() if change.mode is None or row.mode == change.mode}
        for key, row in rows.items():
            write(position, change.table, key, change.field, getattr(row, change.field) * change.factor, record=False)
        log.append({"field": f"{change.table}.{change.field}" + (f" ({change.mode})" if change.mode else ""), "from": f"{len(rows)} rows as given",
                    "to": f"times {change.factor:g}", "note": scenario.note})
    return tables, log


# --------------------------------------------------------------------------- #
# Which paths may a shipment use?
# --------------------------------------------------------------------------- #


def option(tables: Tables, shipment: NetworkShipment, path_id: str) -> Option:
    path = tables.paths[path_id]
    legs = [tables.lanes[x] for x in (path.first_lane_id, path.second_lane_id) if x]
    site = legs[0].to_id if len(legs) == 2 else None
    transfer = tables.sites[site] if site else None
    return Option(shipment.shipment_id, path_id, tuple(x.lane_id for x in legs), site, legs[-1].to_id,
                  math.fsum([*(x.hours for x in legs), transfer.handling_hours if transfer else 0.0]),
                  math.fsum(x.unit_cost_inr_tonne for x in legs), transfer.handling_inr_tonne if transfer else 0.0)


def refusals(tables: Tables, shipment: NetworkShipment, o: Option) -> dict[str, str]:
    """The rules that keep a shipment off a path, each with its reason in words; empty when it may use the path."""
    lanes, out = [tables.lanes[x] for x in o.lanes], {}
    if any(("lanes", x) in tables.closed for x in o.lanes):
        out["lane_closed"] = "a lane is closed in this case"
    if any(("nodes", n) in tables.closed for n in (shipment.origin_id, o.site, o.destination)):
        out["node_closed"] = "a warehouse or port is closed in this case"
    if o.site and tables.sites[o.site].status == "excluded":
        out["site_excluded"] = "the warehouse is excluded"
    if not tables.study.accept_assumed_services and any(network_import.is_assumed(x) for x in lanes):
        out["service"] = "the service of a lane is not confirmed"
    if o.hours > shipment.max_hours + HOUR:
        out["hours"] = f"takes {o.hours:g} h, over the shipment's limit of {shipment.max_hours:g} h"
    if not tables.study.allow_split:
        if any(not fits(shipment.tonnes, x.capacity_tonnes) for x in lanes):
            out["whole_lane"] = "a lane cannot carry the whole shipment, and splitting is off"
        if o.site and not fits(shipment.tonnes, tables.sites[o.site].capacity_tonnes):
            out["whole_site"] = "the warehouse cannot take the whole shipment, and splitting is off"
    return out


def fits(tonnes: float, capacity: float) -> bool:
    return tonnes <= capacity * (1 + 1e-9) + TONNE


@dataclass
class _Exclusions:
    """Count each rejected path once by its first failed rule, even after the detail budget runs out."""
    details: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    examples: dict[str, str] = field(default_factory=dict)

    def record(self, path: str, why: dict[str, str], keep: bool) -> None:
        rule, reason = next(iter(why.items()))
        self.counts[rule] = self.counts.get(rule, 0) + 1
        self.examples.setdefault(rule, reason)
        if keep:
            self.details.append(f"{path}: {reason}")

    def export(self, key: str) -> dict[str, Any]:
        total = sum(self.counts.values())
        return {"row_id": key, "codes": ["path_not_usable"], "reasons": self.details,
                "excluded_paths": total, "omitted_details": total - len(self.details), "counts_by_rule": self.counts}


def eligible(tables: Tables, progress: Progress | None = None) -> tuple[list[Option], dict[str, _Exclusions]]:
    """Every usable pair, with bounded exclusion details and complete counts for each shipment."""
    ends = defaultdict(list)
    for path_id in sorted(tables.paths):
        path = tables.paths[path_id]
        first, last = tables.lanes[path.first_lane_id], tables.lanes[path.second_lane_id or path.first_lane_id]
        ends[first.from_id, last.to_id, _cargo(first.cargo)].append(path_id)
    options, left_out = [], {}
    rejected = 0
    for i, key in enumerate(sorted(tables.shipments)):
        if progress and i % 10 == 0:
            progress.step("Checking shipment paths", i, len(tables.shipments))
        s, refused = tables.shipments[key], _Exclusions()
        for destination in (s.destination_id, *tables.alternatives.get(key, ())):
            for path_id in ends.get((s.origin_id, destination, _cargo(s.cargo)), ()):
                o = option(tables, s, path_id)
                why = refusals(tables, s, o)
                if why:
                    refused.record(path_id, why, rejected < MAX_EXCLUSION_DETAILS)
                    rejected += 1
                else:
                    if len(options) >= MAX_OPTIONS:
                        raise ToolInputError(f"A case has at least {len(options) + 1:,} combinations of shipment and path. "
                                             f"The limit is {MAX_OPTIONS:,}. Remove duplicate lanes or narrow the study. "
                                             "Splitting a study with shared capacity changes the answer.")
                    options.append(o)
        if refused.counts:
            left_out[key] = refused
    return options, left_out


def _cargo(text: str) -> str:
    return " ".join(text.split()).casefold()


# --------------------------------------------------------------------------- #
# The mixed-integer model
# --------------------------------------------------------------------------- #


def loads(tables: Tables, options: list[Option], *, merge: bool) -> list[Load]:
    usable, groups = defaultdict(list), defaultdict(list)
    for o in options:
        usable[o.shipment].append(o)
    for key in sorted(tables.shipments):
        groups[tuple(o.path for o in usable[key]) if merge else key].append(key)
    return [Load(tuple(ids), math.fsum(tables.shipments[i].tonnes for i in ids), tuple(usable[ids[0]])) for ids in groups.values()]


class _Model:
    """Shares f of each option, open flags y of candidate sites and unserved shares u, in ID order."""

    def __init__(self, tables: Tables, options: list[Option], *, whole: bool):
        """``whole`` keeps every shipment on one path. Otherwise like shipments are merged, which changes no cost or limit."""
        self.tables, self.whole = tables, whole
        self.loads = loads(tables, options, merge=not whole)
        self.options = [o for load in self.loads for o in load.options]
        self.candidates = sorted(i for i, w in tables.sites.items() if w.status == "candidate" and ("nodes", i) not in tables.closed)
        self.k, self.w, self.s = len(self.options), len(self.candidates), len(self.loads)
        self.of = np.array([r for r, load in enumerate(self.loads) for _ in load.options], dtype=int)
        tonnes = np.array([load.tonnes for load in self.loads])
        self.load = tonnes[self.of]
        self.short = np.concatenate([np.zeros(self.k + self.w), tonnes])
        self.cost = np.concatenate([self.load * np.array([o.cost for o in self.options], dtype=float),
                                    [tables.sites[i].fixed_inr_month for i in self.candidates], np.zeros(self.s)])
        order = np.array([n for load in self.loads for n in range(len(load.options))], dtype=float)
        self.order = np.concatenate([self.load * order, np.zeros(self.w + self.s)])
        self.rows, self.low, self.high = self._constraints()

    def sites(self, x: np.ndarray) -> np.ndarray:
        return np.round(x[self.k:self.k + self.w])

    def _constraints(self):
        tables, n = self.tables, self.k + self.w + self.s
        entries, low, high = [], [], []

        def row(cells: list[tuple[int, float]], lowest: float, highest: float) -> None:
            entries.extend((len(low), column, value) for column, value in cells)
            low.append(lowest)
            high.append(highest)

        for r in range(self.s):
            row([*((int(j), 1.0) for j in np.flatnonzero(self.of == r)), (self.k + self.w + r, 1.0)], 1.0, 1.0)
        by_lane, by_site = defaultdict(list), defaultdict(list)
        for j, o in enumerate(self.options):
            for lane in o.lanes:
                by_lane[lane].append(j)
            if o.site:
                by_site[o.site].append(j)
        for lane, used in sorted(by_lane.items()):
            capacity = tables.lanes[lane].capacity_tonnes
            if self._most(used) > capacity:           # otherwise the lane can never be full
                row([(j, self.load[j] / capacity) for j in used], -np.inf, 1.0)
        flag = {site: self.k + c for c, site in enumerate(self.candidates)}
        for site, used in sorted(by_site.items()):
            capacity = tables.sites[site].capacity_tonnes
            if site in flag:
                row([*((j, self.load[j] / capacity) for j in used), (flag[site], -1.0)], -np.inf, 0.0)
                through = defaultdict(list)           # nothing passes a closed site, stated per load for a tighter bound
                for j in used:
                    through[int(self.of[j])].append(j)
                for group in through.values():
                    row([*((j, 1.0) for j in group), (flag[site], -1.0)], -np.inf, 0.0)
            elif self._most(used) > capacity:
                row([(j, self.load[j] / capacity) for j in used], -np.inf, 1.0)
        if self.candidates:
            row([(j, 1.0) for j in flag.values()], -np.inf, float(tables.study.max_new_sites - len(required(tables))))
        if tables.study.fixed_budget_inr_month is not None:
            budget = max(tables.study.fixed_budget_inr_month, 1.0)
            row([(j, tables.sites[site].fixed_inr_month / budget) for site, j in flag.items()], -np.inf,
                max(tables.study.fixed_budget_inr_month - fixed_cost(tables, ()), 0.0) / budget)
        if not entries:
            return csr_matrix((0, n)), np.zeros(0), np.zeros(0)
        r, c, v = zip(*entries)
        return coo_matrix((v, (r, c)), shape=(len(low), n)).tocsr(), np.array(low), np.array(high)

    def _most(self, used: list[int]) -> float:
        """The tonnes that could meet on a lane or in a site, counting each load once."""
        return math.fsum(self.loads[r].tonnes for r in {int(self.of[j]) for j in used})

    def problem(self, objective: np.ndarray, *, shortfall: bool, caps: list[tuple[np.ndarray, float]] = (), sites: np.ndarray | None = None) -> dict:
        """The model with an objective, upper limits on other sums (``caps``) and, if given, the open sites settled."""
        lb, ub = np.zeros(self.k + self.w + self.s), np.ones(self.k + self.w + self.s)
        ub[self.k + self.w:] = 1.0 if shortfall else 0.0
        if sites is not None:
            lb[self.k:self.k + self.w] = ub[self.k:self.k + self.w] = sites
        whole = np.zeros(len(lb))
        whole[self.k:self.k + self.w] = 1
        if self.whole:
            whole[:self.k] = 1
        rows, low, high = self.rows, self.low, self.high
        for vector, most in caps:
            rows, low, high = vstack([rows, csr_matrix(vector)]).tocsr(), np.append(low, -np.inf), np.append(high, most)
        return {"c": objective, "A": rows, "low": low, "high": high, "lb": lb, "ub": ub, "integer": whole}


def required(tables: Tables) -> list[str]:
    """New sites that open whatever the plan says. None of them is there today."""
    return [] if tables.today else sorted(i for i, w in tables.sites.items() if w.status == "required_new" and ("nodes", i) not in tables.closed)


def is_open(tables: Tables, site: str, opened: tuple[str, ...]) -> bool:
    """Existing and required sites are open, and so are the new ones chosen, unless the case closes them."""
    status = tables.sites[site].status
    return ("nodes", site) not in tables.closed and (status == "existing" or (status == "required_new" and not tables.today) or site in opened)


def fixed_cost(tables: Tables, opened: tuple[str, ...]) -> float:
    """Monthly fixed cost of the sites that are open."""
    return math.fsum(w.fixed_inr_month for i, w in tables.sites.items() if is_open(tables, i, opened))


def contradiction(tables: Tables) -> str | None:
    """Why no plan can exist, whatever it ships: the sites that are open in any case are over a limit of the study."""
    must, study = len(required(tables)), tables.study
    if must > study.max_new_sites:
        return f"the study requires more new sites ({must}) than max_new_sites allows ({study.max_new_sites})"
    if study.fixed_budget_inr_month is not None and fixed_cost(tables, ()) > study.fixed_budget_inr_month + RUPEE:
        return "the fixed cost of the existing and the required sites alone is over fixed_budget_inr_month"
    return None


def solve(tables: Tables, options: list[Option], solver: Solver, seconds: float, tick, *, shortfall: bool) -> Plan:
    """Least cost, then fewest new sites, then lowest IDs. With ``shortfall`` the unserved tonnes come first of all."""
    if contradiction(tables):
        return Plan("infeasible")
    model = _Model(tables, options, whole=not tables.study.allow_split)
    spent, nodes = 0.0, 0
    dearest = np.zeros(model.s)
    np.maximum.at(dearest, model.of, model.cost[:model.k])
    scale = COST_SCALE / max(float(dearest.sum() + model.cost[model.k:].sum()), 1.0)
    size = COST_SCALE / max(float(model.short.sum()), 1.0)
    tie = max(RUPEE * scale / 2, 1e-6)
    least_short: float | None = None

    def run(m: _Model, objective: np.ndarray, part: float = 1.0, most_cost: float | None = None, sites: np.ndarray | None = None) -> dict[str, Any]:
        """One solve within ``part`` of the time that is left."""
        nonlocal spent, nodes
        caps = [(m.short * size, least_short)] if least_short is not None else []
        if most_cost is not None:
            caps.append((m.cost * scale, most_cost))
        before = spent
        found = solver(m.problem(objective, shortfall=shortfall, caps=caps, sites=sites), max((seconds - spent) * part, 0.05),
                       lambda s: tick(before + s, seconds))
        spent += found["seconds"]
        nodes += found["nodes"]
        return found

    if shortfall:
        first = run(model, model.short * size)
        if first["status"] != 0:
            return _unsolved(first, spent, nodes)
        least_short = first["objective"]
    if model.whole:
        main = _whole(model, _Model(tables, options, whole=False), run, scale, tie)
    else:
        main = run(model, model.cost * scale)
    if main["x"] is None:
        return _unsolved(main, spent, nodes)
    status, best = ("optimal" if main["status"] == 0 else "feasible_limit"), main
    if status == "optimal":
        if model.sites(main["x"]).any():
            weights = np.zeros(len(model.cost))
            weights[model.k:model.k + model.w] = 1000.0 * (1.0 + np.arange(model.w) / max(model.w, 1) ** 2)
            fewer = run(model, weights, most_cost=main["objective"] + tie)
            if fewer["status"] == 0:
                best = fewer
        # With the sites settled, a weight worth half a paisa in all decides between paths of equal cost.
        tidy = run(model, model.cost * scale + model.order * (tie / max(float(model.order.sum()), 1.0)), sites=model.sites(best["x"]))
        if tidy["status"] == 0:
            best = tidy
    return Plan(status, _tonnes(model, best["x"]), tuple(i for i, y in zip(model.candidates, model.sites(best["x"])) if y > 0.5),
                main["objective"] / scale, None if main["bound"] is None else main["bound"] / scale, spent, nodes)


def _whole(model: _Model, split: _Model, run, scale: float, tie: float) -> dict[str, Any]:
    """Least cost with whole shipments. Large studies rarely finish, so a good plan and a bound come first: the plan with
    splitting allowed gives both the bound and a set of sites, and whole shipments are then fitted to those sites."""
    relaxed = run(split, split.cost * scale, part=0.5)
    if relaxed["status"] == 2:
        return relaxed
    fitted = run(model, model.cost * scale, part=0.5, sites=split.sites(relaxed["x"])) if relaxed["x"] is not None else None
    tries = [f for f in (fitted,) if f is not None and f["x"] is not None]
    if not (tries and relaxed["bound"] is not None and fitted["objective"] <= relaxed["bound"] + tie):
        full = run(model, model.cost * scale)
        if full["status"] == 0 or not (tries or full["x"] is not None):
            return full
        tries += [full] if full["x"] is not None else []
        bound = max((f["bound"] for f in (relaxed, full) if f["bound"] is not None), default=None)
    else:
        bound = relaxed["bound"]
    best = min(tries, key=lambda f: f["objective"])
    return {**best, "status": 0 if bound is not None and best["objective"] <= bound + tie else 1, "bound": bound}


def _unsolved(found: dict[str, Any], spent: float, nodes: int) -> Plan:
    return Plan({1: "no_solution_limit", 2: "infeasible"}.get(found["status"], "error"), seconds=spent, nodes=nodes)


def _tonnes(model: _Model, x: np.ndarray) -> dict[tuple[str, str], float]:
    """Tonnes per shipment and path. Solver noise is removed, and each load's largest part absorbs what that leaves."""
    out: dict[tuple[str, str], float] = {}
    first = 0
    for r, load in enumerate(model.loads):
        used = range(first, first + len(load.options))
        first += len(load.options)
        if model.whole:            # a share is "whole" to the solver within a millionth, which for a large shipment is kilograms
            parts = {j: load.tonnes for j in used if x[j] > 0.5}
        else:
            unserved = load.tonnes * float(x[model.k + model.w + r])
            parts = {j: load.tonnes * float(x[j]) for j in used if load.tonnes * float(x[j]) > TONNE}
            if parts:
                largest = max(parts, key=lambda j: (parts[j], -j))
                served = load.tonnes - (unserved if unserved > TONNE else 0.0)
                parts[largest] = served - math.fsum(v for j, v in parts.items() if j != largest)
        if parts:
            out.update(_share_out(model.tables, load, [(model.options[j].path, v) for j, v in parts.items()]))
    return out


def _share_out(tables: Tables, load: Load, parts: list[tuple[str, float]]) -> dict[tuple[str, str], float]:
    """A load's tonnes given back to its shipments: the lowest shipment ID fills the lowest path ID first."""
    out: dict[tuple[str, str], float] = {}
    parts = parts[::-1]
    for member in load.members:
        need = tables.shipments[member].tonnes
        while parts and need > TONNE:
            path, left = parts.pop()
            amount = need if need <= left + TONNE else left
            out[member, path] = amount
            need -= amount
            if left - amount > TONNE:
                parts.append((path, left - amount))
    return out


def broken(tables: Tables, tonnes: dict[tuple[str, str], float], opened: tuple[str, ...], *, full_service: bool) -> list[dict[str, Any]]:
    """Every rule an assignment breaks, worked out from the ledger alone and not from the model that produced it."""
    out: list[dict[str, Any]] = []

    def found(rule: str, key: str, value: float, limit: float) -> None:
        out.append({"rule": rule, "id": key, "value": value, "limit": limit})

    lanes, sites, served = defaultdict(list), defaultdict(list), defaultdict(list)
    for (shipment, path), amount in tonnes.items():
        s = tables.shipments[shipment]
        o = option(tables, s, path)
        served[shipment].append(amount)
        for lane in o.lanes:
            lanes[lane].append(amount)
        if o.site:
            sites[o.site].append(amount)
        if o.hours > s.max_hours + HOUR:
            found("time_limit", shipment, o.hours, s.max_hours)
        if amount < 0:
            found("negative_tonnes", shipment, amount, 0.0)
    for key, s in tables.shipments.items():
        total = math.fsum(served[key])
        if total > s.tonnes + TONNE or (full_service and total < s.tonnes - TONNE):
            found("shipment_tonnes", key, total, s.tonnes)
        if not tables.study.allow_split and len(served[key]) > 1:
            found("splitting", key, float(len(served[key])), 1.0)
    for key, amounts in lanes.items():
        if ("lanes", key) in tables.closed:
            found("closed_lane", key, math.fsum(amounts), 0.0)
        elif not fits(math.fsum(amounts), tables.lanes[key].capacity_tonnes):
            found("lane_capacity", key, math.fsum(amounts), tables.lanes[key].capacity_tonnes)
    for key, amounts in sites.items():
        if not is_open(tables, key, opened):
            found("closed_site", key, math.fsum(amounts), 0.0)
        elif not fits(math.fsum(amounts), tables.sites[key].capacity_tonnes):
            found("site_capacity", key, math.fsum(amounts), tables.sites[key].capacity_tonnes)
    new = len(opened) + len(required(tables))
    if new > tables.study.max_new_sites:
        found("new_sites", "study", float(new), float(tables.study.max_new_sites))
    budget = tables.study.fixed_budget_inr_month
    if budget is not None and fixed_cost(tables, opened) > budget + RUPEE:
        found("fixed_budget", "study", fixed_cost(tables, opened), budget)
    return sorted(out, key=lambda b: (b["rule"], b["id"]))


# --------------------------------------------------------------------------- #
# The study
# --------------------------------------------------------------------------- #


def plan_network(request: NetworkPlanRequest | dict[str, Any], store=None, progress: Progress | None = None) -> PlanningResult:
    """Replay today's assignment, find the least-cost plan, then repeat the plan under each named change."""
    from server.dependencies import get_data_store

    request, store, progress = validated(NetworkPlanRequest, request), store or get_data_store(), progress or Progress()
    progress.step("Checking the study", 0, 1)
    issues, notices = network_import.check(request)
    refuse([*issues, *network_import.locate(request, store)[1]])
    tables = _tables(request)
    for site in request.compare_without_sites:
        if site not in tables.sites or tables.sites[site].status != "candidate":
            raise ToolInputError("compare_without_sites: name candidate warehouses of this study")
    cases = [(OPTIMISED, tables, [])] + [(s.case_id, *changed(tables, s, n)) for n, s in enumerate(request.scenarios, start=1)]
    choices = [eligible(seen, progress) for _, seen, _ in cases]
    progress.step("Checking the study", 1, 1)
    with Solver() as solver:
        study = _Study(request, tables, solver, progress)
        out = [study.baseline()]
        for (case_id, seen, log), (options, left_out) in zip(cases, choices):
            out.append(study.case(case_id, seen, log, options, left_out))
    s = request.study
    return envelope(
        "network", store, cases=out, warnings=[*_notices(notices), *study.warnings],
        inputs={**s.model_dump(mode="json"), "nodes": len(request.nodes), "warehouses": len(request.warehouses), "shipments": len(request.shipments),
                "lanes": len(request.lanes), "paths": len(request.paths), "alternatives": len(request.alternatives),
                "tonnes": math.fsum(x.tonnes for x in request.shipments), "compare_without_sites": request.compare_without_sites,
                "units": {"cost": "INR per month", "rate": "INR per tonne", "weight": "tonnes per month", "time": "hours"}},
        provenance={"solver": f"HiGHS through SciPy {scipy.__version__}", "time_limit_seconds_per_case": request.solver_seconds,
                    "tolerances": {"tonnes": TONNE, "inr_tie": RUPEE, "relative_gap": 0.0},
                    "rates_dated": [min(x.rate_date for x in request.lanes).isoformat(), max(x.rate_date for x in request.lanes).isoformat()]},
        limitations=["One month with known demand. Stock, vehicle schedules, multi-stop tours and forecasts are not modelled.",
                     "Rates, capacities, times and services are the ones you supplied; nothing here confirms them.",
                     "A saving is the change in modelled monthly cost for the same shipments. Investment and one-off costs are not included."])


def _tables(request: NetworkPlanRequest) -> Tables:
    alternatives = defaultdict(list)
    for a in request.alternatives:
        alternatives[a.shipment_id].append(a.port_node_id)
    return Tables(request.study, {x.lane_id: x for x in request.lanes}, {w.node_id: w for w in request.warehouses},
                  {s.shipment_id: s for s in request.shipments}, {p.path_id: p for p in request.paths}, {n.node_id: n.kind for n in request.nodes},
                  {k: tuple(sorted(v)) for k, v in alternatives.items()})


class _Study:
    def __init__(self, request: NetworkPlanRequest, tables: Tables, solver: Solver, progress: Progress):
        self.request, self.tables, self.solver, self.progress = request, tables, solver, progress
        self.today = {(s.shipment_id, s.baseline_path_id): s.tonnes for s in tables.shipments.values()}
        self.warnings: list[PlanningWarning] = []
        self.violations: list[dict[str, Any]] = []
        self.base: dict[str, Any] = {}

    # -- today -------------------------------------------------------------- #

    def baseline(self) -> PlanningCase:
        """The recorded path of every shipment, with whatever limits it breaks left standing for review."""
        tables = replace(self.tables, today=True)
        rows = _ledger(tables, self.today)
        totals = _totals(tables, self.today, (), rows)
        self.violations = broken(tables, self.today, (), full_service=True)
        observed = [s for s in tables.shipments.values() if s.actual_total_inr is not None]
        paid = math.fsum(s.actual_total_inr for s in observed)
        modelled = math.fsum(s.tonnes * option(tables, s, s.baseline_path_id).cost for s in observed)
        seen = math.fsum(s.tonnes for s in observed)
        totals |= {"violations": self.violations, "observed": {
            "tonnes_with_a_recorded_charge": seen, "percent_of_tonnes": 100.0 * seen / totals["required_tonnes"], "recorded_inr_per_month": paid if observed else None,
            "modelled_inr_per_month": modelled if observed else None, "recorded_minus_modelled_inr": paid - modelled if observed else None}}
        self.base = totals
        if self.violations:
            self.warnings.append(warning("baseline_breaks_limits", f"Today's assignment breaks {len(self.violations)} limits of the study.",
                                         "A plan that keeps them can cost more than today.", "Check the capacities, the time limits and the fixed-cost budget.",
                                         case_id=BASELINE))
        if observed and abs(paid - modelled) > max(RUPEE, 0.01 * modelled):
            self.warnings.append(warning("recorded_differs_from_rates", "The recorded charges differ from the lane rates by more than 1%.",
                                         "This gap is in the prices, not in the network, and is not part of any saving.",
                                         "Reconcile the rates with the invoices.", case_id=BASELINE))
        return PlanningCase(case_id=BASELINE, status="complete", rows=rows, totals=totals)

    # -- plans -------------------------------------------------------------- #

    def _solve(self, label: str, tables: Tables, options: list[Option], *, shortfall: bool) -> Plan:
        plan = solve(tables, options, self.solver, self.request.solver_seconds,
                     lambda spent, limit: self.progress.step(f"Solving {label}", int(spent), int(math.ceil(limit))), shortfall=shortfall)
        if plan.status in SOLVED and broken(tables, plan.tonnes, plan.opened, full_service=not shortfall):
            return Plan("error", seconds=plan.seconds, nodes=plan.nodes)        # never show an answer that fails the check
        return plan

    def case(self, case_id: str, tables: Tables, log: list[dict[str, Any]], options: list[Option], left_out) -> PlanningCase:
        soft = not tables.study.require_full_service
        plan = self._solve(f"case {case_id}", tables, options, shortfall=soft)
        solved = plan.status in SOLVED
        rows = _ledger(tables, plan.tonnes, _Reasons(tables, plan, options, left_out)) if solved else []
        totals: dict[str, Any] = _totals(tables, plan.tonnes, plan.opened, rows) if solved else {}
        totals["solver"] = _solver_notes(plan, self.request.solver_seconds, totals.get("total_inr_per_month"))
        if case_id != OPTIMISED:
            totals["before_adapting"] = self._staying(tables)
        exclusions = [refused.export(key) for key, refused in left_out.items()]
        omitted = sum(e["omitted_details"] for e in exclusions)
        if omitted:
            self.warnings.append(warning("exclusion_details_limited", f"Details of {omitted:,} excluded paths were omitted.",
                                         "All eligible paths were considered. Counts include every excluded path.",
                                         "See exclusions for counts by shipment and first failed rule.", case_id=case_id))
        if solved:
            totals["against_baseline"] = self._against(plan.tonnes, totals)
            if case_id == OPTIMISED:
                totals["like_for_like"] = self._existing_only(tables, options, totals) if self.violations and totals["opened_site_ids"] else None
                totals["without_sites"] = [self._without(tables, options, plan, site) for site in self.request.compare_without_sites]
        elif plan.status == "infeasible":
            totals["diagnostic"] = self._diagnostic(case_id, tables, options, left_out)
        self._explain(case_id, plan, totals)
        return PlanningCase(case_id=case_id, baseline_case_id=BASELINE, changes=log, rows=rows, totals=totals, exclusions=exclusions,
                            status="complete" if plan.status in (*SOLVED, "infeasible") else "unavailable")

    def _staying(self, tables: Tables) -> dict[str, Any]:
        """Today's assignment under a scenario's conditions, before anything moves. What breaks a limit today already is not put down to the change."""
        now, lost = replace(tables, today=True), {}
        for (key, path), amount in self.today.items():
            before, after = (refusals(t, t.shipments[key], option(t, t.shipments[key], path)) for t in (self.tables, tables))
            why = [text for rule, text in after.items() if rule not in before and rule not in ("whole_lane", "whole_site")]
            if why:
                lost[key] = (amount, why[0])
        known = {(b["rule"], b["id"], b["limit"]) for b in self.violations}
        in_use = tuple(i for i, w in self.tables.sites.items() if w.status == "existing")
        over = [b for b in broken(now, self.today, in_use, full_service=True)
                if b["rule"] in ("lane_capacity", "site_capacity") and (b["rule"], b["id"], b["limit"]) not in known]
        tonnes = math.fsum(a for a, _ in lost.values())
        return {"exposed_tonnes": tonnes, "exposed_percent": 100.0 * tonnes / self.base["required_tonnes"], "exposed_shipments": sorted(lost),
                "reasons": sorted({why for _, why in lost.values()}), "over_capacity": over,
                "cost_if_nothing_moves_inr_per_month": None if lost or over else _total(now, Plan("today", self.today, in_use))}

    def _against(self, tonnes: dict[tuple[str, str], float], totals: dict[str, Any]) -> dict[str, Any]:
        """Costs side by side. A headline saving appears only when every shipment is served as fully as today."""
        matched = _served(tonnes)
        same = all(abs(matched.get(key, 0.0) - s.tonnes) <= TONNE for key, s in self.tables.shipments.items())
        before = math.fsum(amount * option(self.tables, self.tables.shipments[key], self.tables.shipments[key].baseline_path_id).cost
                           for key, amount in matched.items())
        saving = self.base["total_inr_per_month"] - totals["total_inr_per_month"] if same else None
        return {"same_service": same, "service_change_tonnes": totals["served_tonnes"] - self.base["served_tonnes"], "matched_tonnes": math.fsum(matched.values()),
                "variable_change_on_matched_inr_per_month": totals["variable_inr_per_month"] - before,
                "fixed_change_inr_per_month": totals["fixed_inr_per_month"] - self.base["fixed_inr_per_month"], "saving_inr_per_month": saving,
                "saving_percent": 100.0 * saving / self.base["total_inr_per_month"] if saving is not None and self.base["total_inr_per_month"] else None,
                "baseline_breaks_limits": bool(self.violations)}

    def _existing_only(self, tables: Tables, options: list[Option], best: dict[str, Any]) -> dict[str, Any]:
        """The best plan that serves everything and opens nothing new: a fair reference when today's assignment breaks the study's limits."""
        closed = replace(tables, sites={i: w if w.status == "existing" else w.model_copy(update={"status": "excluded"}) for i, w in tables.sites.items()})
        kept = [o for o in options if o.site is None or closed.sites[o.site].status == "existing"]
        plan = self._solve("the plan without new sites", closed, kept, shortfall=False)
        total = _total(closed, plan) if plan.status in SOLVED else None
        return {"solver_status": plan.status, "total_inr_per_month": total,
                "saving_of_the_plan_inr_per_month": None if total is None or best["unserved_tonnes"] > TONNE else total - best["total_inr_per_month"]}

    def _without(self, tables: Tables, options: list[Option], best: Plan, site: str) -> dict[str, Any]:
        """The plan again with one site forbidden, under the study's own rule on service. Costs are compared only for the same tonnes."""
        out = {"site_id": site, "opened_in_plan": site in best.opened, "solver_status": None, "total_inr_per_month": None, "unserved_tonnes": None,
               "extra_inr_per_month": None}
        if site not in best.opened:
            return out
        without = replace(tables, sites={**tables.sites, site: tables.sites[site].model_copy(update={"status": "excluded"})})
        plan = self._solve(f"the plan without site {self.request.compare_without_sites.index(site) + 1}", without, [o for o in options if o.site != site],
                           shortfall=not tables.study.require_full_service)
        out["solver_status"] = plan.status
        if plan.status in SOLVED:
            total, mine, other = _total(without, plan), _served(best.tonnes), _served(plan.tonnes)
            gaps = [s.tonnes - other.get(key, 0.0) for key, s in tables.shipments.items()]
            same = all(abs(mine.get(key, 0.0) - other.get(key, 0.0)) <= TONNE for key in tables.shipments)
            out |= {"total_inr_per_month": total, "unserved_tonnes": math.fsum(g for g in gaps if g > TONNE),
                    "extra_inr_per_month": total - _total(tables, best) if same else None}
        return out

    def _diagnostic(self, case_id: str, tables: Tables, options: list[Option], left_out) -> dict[str, Any]:
        """How much could be served at most. This is a check of the limits, not a plan."""
        out = {"label": "Diagnostic, not a plan", "solver_status": "infeasible", "reason": contradiction(tables), "served_tonnes": None, "unserved_tonnes": None}
        if out["reason"]:
            return out
        plan = self._solve(f"what case {case_id} can serve at most", tables, options, shortfall=True)
        out["solver_status"] = plan.status
        if plan.status not in SOLVED:
            return out | {"reason": "the search ended before it was known how much can be served"}
        rows = _ledger(tables, plan.tonnes, _Reasons(tables, plan, options, left_out))
        totals = _totals(tables, plan.tonnes, plan.opened, rows)
        return out | {k: totals[k] for k in ("served_tonnes", "unserved_tonnes", "variable_inr_per_month", "fixed_inr_per_month", "opened_site_ids", "binding")} | {"rows": rows}

    def _explain(self, case_id: str, plan: Plan, totals: dict[str, Any]) -> None:
        add = self.warnings.append
        if plan.status == "infeasible":
            shown = totals["diagnostic"]
            add(warning("full_service_impossible", "No assignment serves every shipment within the limits of this case.",
                        f"There is no plan: {shown['reason']}." if shown["served_tonnes"] is None else
                        f"There is no plan. At most {quantity(shown['served_tonnes'])} t can be served; {quantity(shown['unserved_tonnes'])} t cannot.",
                        "Read the diagnostic, then add capacity or relax a limit yourself.", case_id=case_id))
        elif plan.status == "feasible_limit":
            add(warning("not_proven_best", "The time limit ended the search before the plan was proven best.",
                        "A cheaper plan may exist; see the bound and the gap.", "Raise solver_seconds and run again.", case_id=case_id))
        elif plan.status not in SOLVED:
            add(warning("no_plan_found", "The search ended without a plan.", "It is not known whether one exists.",
                        "Raise solver_seconds, or narrow the study.", case_id=case_id))
        elif totals["unserved_tonnes"] > TONNE:
            add(warning("unserved_tonnes", f"{quantity(totals['unserved_tonnes'])} t are not served.", "Costs are not compared as a saving, because the service differs.",
                        "Read the reason on each unserved row.", case_id=case_id))


# --------------------------------------------------------------------------- #
# Ledger and totals
# --------------------------------------------------------------------------- #


class _Reasons:
    """Why a shipment stays unserved: no usable path, or every one of its paths is full."""

    def __init__(self, tables: Tables, plan: Plan, options: list[Option], left_out):
        self.tables, self.plan, self.left_out = tables, plan, left_out
        self.options = defaultdict(list)
        for o in options:
            self.options[o.shipment].append(o)
        self.lanes, self.sites = _loads(tables, plan.tonnes)

    def __call__(self, key: str) -> str:
        if not self.options[key]:
            refused = self.left_out.get(key)
            if not refused:
                return "no path runs from its origin to its destination with this cargo"
            return "; ".join(sorted(refused.examples.values()))
        limits = set()
        for o in self.options[key]:
            limits |= {f"lane {x} is full" for x in o.lanes if self.lanes.get(x, 0.0) >= self.tables.lanes[x].capacity_tonnes - TONNE}
            if o.site:
                site = self.tables.sites[o.site]
                if site.status == "candidate" and o.site not in self.plan.opened:
                    limits.add(f"warehouse {o.site} is not opened (limit on new sites or fixed cost)")
                elif self.sites.get(o.site, 0.0) >= site.capacity_tonnes - TONNE:
                    limits.add(f"warehouse {o.site} is full")
        return "; ".join(sorted(limits)) or "the remaining capacity cannot take the whole shipment"


def _loads(tables: Tables, tonnes: dict[tuple[str, str], float]) -> tuple[dict[str, float], dict[str, float]]:
    lanes, sites = defaultdict(list), defaultdict(list)
    for (key, path), amount in tonnes.items():
        o = option(tables, tables.shipments[key], path)
        for lane in o.lanes:
            lanes[lane].append(amount)
        if o.site:
            sites[o.site].append(amount)
    return {k: math.fsum(v) for k, v in lanes.items()}, {k: math.fsum(v) for k, v in sites.items()}


def _ledger(tables: Tables, tonnes: dict[tuple[str, str], float], why=None) -> list[dict[str, Any]]:
    """One row per shipment and path in use, and one for what is left unserved."""
    used = defaultdict(list)
    for (key, path), amount in tonnes.items():
        used[key].append((path, amount))
    rows = []
    for key in sorted(tables.shipments):
        s = tables.shipments[key]
        shared = {"shipment_id": key, "origin_id": s.origin_id, "destination_id": s.destination_id, "cargo": s.cargo, "baseline_path_id": s.baseline_path_id,
                  "max_hours": s.max_hours}
        for path, amount in sorted(used[key]):
            o = option(tables, s, path)
            rows.append({"row_id": f"{key}|{path}", **shared, "status": "served", "tonnes": amount, "path_id": path, "path_changed": path != s.baseline_path_id,
                         "delivered_to_id": o.destination, "first_lane_id": o.lanes[0], "second_lane_id": o.lanes[1] if len(o.lanes) == 2 else None,
                         "warehouse_id": o.site, "modes": "+".join(tables.lanes[x].mode for x in o.lanes), "hours": o.hours,
                         "within_time_limit": o.hours <= s.max_hours + HOUR, "lane_cost_inr_per_tonne": o.lane_cost, "handling_inr_per_tonne": o.handling,
                         "path_cost_inr_per_tonne": o.cost, "variable_cost_inr_per_month": amount * o.cost, "reason": None})
        missing = s.tonnes - math.fsum(a for _, a in used[key])
        if missing > TONNE:
            rows.append({"row_id": f"{key}|unserved", **shared, "status": "unserved", "tonnes": missing, "path_id": None, "path_changed": None,
                         "delivered_to_id": None, "first_lane_id": None, "second_lane_id": None, "warehouse_id": None, "modes": None, "hours": None,
                         "within_time_limit": None, "lane_cost_inr_per_tonne": None, "handling_inr_per_tonne": None, "path_cost_inr_per_tonne": None,
                         "variable_cost_inr_per_month": None, "reason": why(key) if why else None})
    return rows


def _totals(tables: Tables, tonnes: dict[tuple[str, str], float], opened: tuple[str, ...], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Costs by part, and the load of every lane, warehouse, mode and port, added up from the ledger."""
    served = [r for r in rows if r["status"] == "served"]
    lanes, sites = _loads(tables, tonnes)
    handling = math.fsum(r["tonnes"] * r["handling_inr_per_tonne"] for r in served)
    haulage = math.fsum(r["tonnes"] * r["lane_cost_inr_per_tonne"] for r in served)
    fixed, required = fixed_cost(tables, opened), math.fsum(s.tonnes for s in tables.shipments.values())
    moved, port = defaultdict(list), defaultdict(list)
    for key, load in lanes.items():
        moved[tables.lanes[key].mode].append((load, load * tables.lanes[key].unit_cost_inr_tonne))
    for r in served:
        for node in {r["origin_id"], r["delivered_to_id"]}:
            if tables.kinds[node] == "port":
                port[node].append(r["tonnes"])
    lane_rows = [{"lane_id": k, "mode": tables.lanes[k].mode, "tonnes": lanes[k], "capacity_tonnes": tables.lanes[k].capacity_tonnes,
                  "used_percent": 100.0 * lanes[k] / tables.lanes[k].capacity_tonnes, "full": lanes[k] >= tables.lanes[k].capacity_tonnes - TONNE,
                  "cost_inr_per_month": lanes[k] * tables.lanes[k].unit_cost_inr_tonne} for k in sorted(lanes)]
    site_rows = []
    for k in sorted(tables.sites):
        w, load, usable = tables.sites[k], sites.get(k, 0.0), is_open(tables, k, opened)
        site_rows.append({"site_id": k, "status": w.status, "open": usable, "new": usable and w.status != "existing", "tonnes": load,
                          "capacity_tonnes": w.capacity_tonnes, "used_percent": 100.0 * load / w.capacity_tonnes, "full": load >= w.capacity_tonnes - TONNE,
                          "handling_inr_per_month": load * w.handling_inr_tonne, "fixed_inr_per_month": w.fixed_inr_month if usable else 0.0})
    new = [r["site_id"] for r in site_rows if r["new"]]
    binding = [*({"kind": "lane", "id": r["lane_id"]} for r in lane_rows if r["full"]), *({"kind": "warehouse", "id": r["site_id"]} for r in site_rows if r["full"])]
    idle = [] if tables.today else [w.fixed_inr_month for k, w in tables.sites.items() if w.status == "candidate" and k not in opened and ("nodes", k) not in tables.closed]
    if idle and len(new) >= tables.study.max_new_sites:
        binding.append({"kind": "max_new_sites", "id": "study"})
    if idle and tables.study.fixed_budget_inr_month is not None and fixed + max(idle) > tables.study.fixed_budget_inr_month + RUPEE:
        binding.append({"kind": "fixed_budget", "id": "study"})
    return {"required_tonnes": required, "served_tonnes": math.fsum(r["tonnes"] for r in served),
            "unserved_tonnes": math.fsum(r["tonnes"] for r in rows if r["status"] == "unserved"),
            "haulage_inr_per_month": haulage, "handling_inr_per_month": handling, "variable_inr_per_month": haulage + handling, "fixed_inr_per_month": fixed,
            "total_inr_per_month": haulage + handling + fixed, "opened_site_ids": new, "shipments": len(tables.shipments),
            "shipments_on_another_path": len({r["shipment_id"] for r in served if r["path_changed"]}),
            "lanes": lane_rows, "warehouses": site_rows, "binding": binding,
            "by_mode": [{"mode": m, "lane_tonnes": math.fsum(t for t, _ in v), "cost_inr_per_month": math.fsum(c for _, c in v)} for m, v in sorted(moved.items())],
            "by_port": [{"port_node_id": p, "tonnes": math.fsum(v)} for p, v in sorted(port.items())]}


def _total(tables: Tables, plan: Plan) -> float:
    return math.fsum([fixed_cost(tables, plan.opened), *(a * option(tables, tables.shipments[k], p).cost for (k, p), a in plan.tonnes.items())])


def _served(tonnes: dict[tuple[str, str], float]) -> dict[str, float]:
    """The tonnes of each shipment that move, over all of its paths."""
    parts = defaultdict(list)
    for (key, _), amount in tonnes.items():
        parts[key].append(amount)
    return {key: math.fsum(amounts) for key, amounts in parts.items()}


def _solver_notes(plan: Plan, limit: float, total: float | None) -> dict[str, Any]:
    """The objective covers haulage, handling and the fixed cost of the sites chosen, because the others cost the same in every plan.
    The gap is given as a share of the whole monthly cost."""
    gap = None if plan.objective is None or plan.bound is None else max(0.0, plan.objective - plan.bound)
    return {"status": plan.status, "objective_inr_per_month": plan.objective, "bound_inr_per_month": plan.bound, "gap_inr_per_month": gap,
            "gap_percent": 100.0 * gap / total if gap is not None and total else None, "seconds": plan.seconds, "time_limit_seconds": limit,
            "branch_nodes": plan.nodes}


_NOTICES = {"valid_until": ("rate_validity", "Some lane rates have run out or give no end date.", "The plan may rest on prices that no longer hold.", "Confirm these rates."),
            "included_charges": ("charges_differ", "Some lane prices cover other charges than most lanes do.", "A path can look cheaper because its price leaves something out.",
                                 "Bring the prices to the same scope."),
            "service": ("service_not_confirmed", "Some lanes have a service that nobody confirmed.", "They are left out unless the study accepts assumed services.",
                        "Confirm them with the operator.")}


def _notices(found) -> list[PlanningWarning]:
    out = []
    for name, (code, message, effect, check) in _NOTICES.items():
        count = sum(i.field == name for i in found)
        if count:
            out.append(warning(code, f"{message} ({count} lanes)", effect, check))
    return out
