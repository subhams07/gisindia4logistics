"""A new freight terminal: the truck trip to each record's nearest terminal, before and after it opens.

A location shows access only. Whether trains run, for whom and at what price is evidence the person has to bring.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from server.models.insight_vocabulary import ToolInputError
from server.models.planning import BASELINE, MAX_PAIRS, PlanningCase, PlanningWarning
from server.services.planning import travel
from server.services.planning.contract import warning
from server.services.planning.resilience_inputs import ROUTE_OUTCOMES, SAME_HOURS, TOP, same_words
from server.services.routing_service import VEHICLE_SPEED_FACTORS

NEAREST_LISTED = 6         # listed terminals routed to for a point that has no published nearest one
ROUNDED_HOURS = 0.005      # the published hours have two decimals


def compare(study, scenario) -> tuple[PlanningCase, list[PlanningWarning]]:
    """The case of one new terminal for the records of a resilience study."""
    return _Terminals(study, scenario).case()


class _Terminals:
    """Each record's nearest usable terminal by truck time, with and without the new one."""

    def __init__(self, study, scenario):
        self.study, self.scenario, self.event, self.new = study, scenario, scenario.event, study.events[scenario.case_id]
        self.same = SAME_HOURS       # a smaller gain is arithmetic

    def case(self) -> tuple[PlanningCase, list[PlanningWarning]]:
        study, event = self.study, self.event
        records, place = study.base.records, self.new.place
        refusal = self._refusal()
        before = self._today()
        new = {}
        if refusal is None:
            new = travel.routes(study.network, study.points, [(place.latitude, place.longitude)], progress=study.progress,
                                stage=f"Routing to the new terminal in case {self.scenario.case_id}")
        rows = [self._row(i, before[i], new.get((i, 0))) for i in range(len(records))]
        nearer = [r for r in rows if r["allocation_outcome"] == "diverted"]
        weight = math.fsum(r["weight"] for r in nearer)
        onward = event.onward_service
        totals = {
            "event": {"type": event.type, "terminal_id": event.terminal_id, "name": place.canonical_name, "state": place.state,
                      "latitude": place.latitude, "longitude": place.longitude, "hypothetical": True, "cargo": event.cargo,
                      "direction": event.direction, "access": event.access, "handling_inr_per_tonne": event.handling_inr_per_tonne,
                      "onward_service": onward.model_dump() if onward else None, "not_usable_because": refusal},
            "total_weight": math.fsum(r["weight"] for r in rows),
            "records_nearer": len(nearer), "weight_nearer": weight,
            "records_newly_reachable": sum(r["route_outcome"] == "newly_reachable" for r in rows),
            "mean_km_before": math.fsum(r["weight"] * r["baseline_km"] for r in nearer) / weight if nearer else None,     # of those it is nearer for
            "mean_km_after": math.fsum(r["weight"] * r["km"] for r in nearer) / weight if nearer else None,
            "by_route_outcome": {v: {"records": sum(r["route_outcome"] == v for r in rows),
                                     "weight": math.fsum(r["weight"] for r in rows if r["route_outcome"] == v)} for v in ROUTE_OUTCOMES},
            "truck_leg_change_inr_per_month": math.fsum(r["weight"] * r["truck_leg_change_inr_per_tonne"] for r in nearer)
            if onward and study.base.weight_unit == "tonnes_per_month" else None,
            "most_saved": [{k: r[k] for k in ("record_id", "place", "state", "weight", "baseline_km", "km", "km_change")}
                           for r in sorted(nearer, key=lambda r: (r["km_change"], r["row_id"]))[:TOP]],
            "needs_review": 0}
        found = [warning("terminal_access_only", "Only the truck trip to the terminal is compared.",
                         "Rail or DFC service, wagons and onward price are not shown by a location.",
                         "Confirm the service, then compare it with a freight study.", case_id=self.scenario.case_id)]
        if refusal:
            found.append(warning("terminal_not_usable", f"The new terminal does not serve this study: {refusal}.",
                                 "No record changes.", "Change the cargo, direction or access of the case.", case_id=self.scenario.case_id))
        change = {"field": "event", "from": None, "to": event.model_dump(mode="json", exclude={"existing"}), "note": onward.note if onward else None}
        unknown = sum(r["route_outcome"] == "unknown" for r in rows)
        return PlanningCase(case_id=self.scenario.case_id, baseline_case_id=BASELINE, changes=[change], rows=rows, totals=totals,
                            status="complete" if not unknown else "unavailable" if unknown == len(rows) else "partial"), found

    def _refusal(self) -> str | None:
        """Freight leaves from the records, so the terminal must load this cargo for the public."""
        if same_words(self.study.base.cargo) not in {same_words(c) for c in self.event.cargo}:
            return "it does not handle this cargo"
        if self.event.direction == "unloading":
            return "it only unloads"
        if self.event.access == "restricted":
            return "it is restricted to its own users"
        return None

    def _today(self) -> list[tuple[str, float, float] | None]:
        """(terminal, km, hours) of the nearest terminal of each record; None where no road leads to one."""
        study = self.study
        if self.new.existing is not None:
            return self._nearest([(f.id, f.point) for f in self.new.existing], None)
        if study.base.source["kind"] in ("all_districts", "freight"):
            published, factor = _published_terminals(study.store), VEHICLE_SPEED_FACTORS[study.base.vehicle]
            self.same = ROUNDED_HOURS / factor + SAME_HOURS
            found = [published.get((r.state, r.district_code, r.district)) for r in study.base.records]
            return [f and (f[0], f[1], f[2] / factor) for f in found]
        table = study.store.freight_terminals_df
        table = table[table["latitude"].notna() & table["longitude"].notna()]
        listed = [(str(n), (float(y), float(x))) for n, y, x in zip(table["name"], table["latitude"], table["longitude"])]
        return self._nearest(listed, NEAREST_LISTED)

    def _nearest(self, listed: list[tuple[str, travel.Point]], limit: int | None) -> list[tuple[str, float, float] | None]:
        study = self.study
        sites = [p for _, p in listed]
        pairs = [(i, j) for i in range(len(study.points)) for j in range(len(sites))]
        if limit is not None:
            from server.services.logistics_insights import geodesic_km
            lat, lon = np.array(sites).T
            pairs = [(i, int(j)) for i, (y, x) in enumerate(study.points) for j in np.argsort(geodesic_km(x, y, lon, lat), kind="stable")[:limit]]
        if len(pairs) > MAX_PAIRS:
            raise ToolInputError(f"The terminal case needs {len(pairs):,} routes; the limit is {MAX_PAIRS:,}. Use fewer records or terminals.")
        found = travel.routes(study.network, study.points, sites, pairs, progress=study.progress, stage="Finding today's nearest terminals")
        best: dict[int, tuple] = {}
        for (i, j), route in found.items():
            if route.reachable:
                key = (route.hours(study.base.vehicle), listed[j][0], route.km)
                best[i] = min(best.get(i, key), key)
        return [(best[i][1], best[i][2], best[i][0]) if i in best else None for i in range(len(study.points))]

    def _row(self, i: int, old: tuple[str, float, float] | None, route: travel.Route | None) -> dict[str, Any]:
        study, onward = self.study, self.event.onward_service
        hours = route.hours(study.base.vehicle) if route is not None and route.reachable else None
        wins = hours is not None and (old is None or hours < old[2] - self.same)
        name, km, time = (self.event.terminal_id, route.km, hours) if wins else old or (None, None, None)
        km_change = None if old is None or km is None else km - old[1]
        if route is not None and route.status == "unknown":
            outcome = "unknown"
        elif old is None:
            outcome = "newly_reachable" if wins else "still_disconnected"
        else:
            outcome = "improved" if wins else "unchanged"
        return {
            **study.who(i), "baseline_status": "served" if old else "unserved", "baseline_facility_id": old[0] if old else None, "baseline_hours": old[2] if old else None, "baseline_km": old[1] if old else None,
            "facility_id": name, "hours": time, "km": km, "hours_change": None if old is None or time is None else time - old[2], "km_change": km_change,
            "truck_leg_change_inr_per_tonne": None if onward is None or km_change is None else km_change * onward.truck_rate_inr_per_tonne_km,
            "new_terminal_handling_inr_per_tonne": self.event.handling_inr_per_tonne if wins else None,
            "exposed": None, "route_outcome": outcome,
            "allocation_outcome": "unresolved" if outcome == "unknown" else "unserved" if name is None else "newly_served" if old is None
            else "diverted" if wins else "retained",
            "reason": None if name else "no mapped road to a terminal", "needs_review": False, "review_note": None,
            "route_quality": route.quality if wins else None, "route_caveats": route.caveats() if wins else []}


def _published_terminals(store) -> dict[tuple, tuple[str, float, float]]:
    """Nearest listed terminal of each district as published, with light-vehicle hours like the rest of that table."""
    from server.services.logistics_insights import district_table

    out = {}
    for row in district_table(store).to_dict("records"):
        km, hours = row.get("freight_terminal_road_distance_km"), row.get("freight_terminal_drive_time_hours")
        if pd.notna(row.get("nearest_freight_terminal_name")) and pd.notna(km) and pd.notna(hours):
            code = None if pd.isna(row["district_code"]) else int(row["district_code"])
            out[str(row["state"]), code, str(row["district"])] = (str(row["nearest_freight_terminal_name"]), float(km), float(hours))
    return out
