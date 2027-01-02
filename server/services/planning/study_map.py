"""One map per case of a study: who is served, who is worse off, and where the sites are.

The layers are described once, without a colour or a library: as pictures for the page to print, and as data for the atlas, where every
place can be pointed at.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from server.models.planning import BASELINE, NetworkPlanRequest, PlanningCase, SavedRun
from server.services.planning.contract import BOUNDARY_NOTE, quantity, validated
from server.services.planning.places import shown

NAMED = 12                    # more place names than this hide the map
UNIT = {"tonnes_per_month": "t a month", "orders_per_month": "orders a month", "customers": "customers", "residents_proxy": "residents", "districts": "districts"}


def outcome(row: dict[str, Any]) -> str:
    """What a disruption or a new road means for one record, as a single class for maps and tables."""
    before, after = row["baseline_status"], row["allocation_outcome"]
    if after == "newly_served" or (after == "unserved" and before == "served"):
        return after
    if row["route_outcome"] == "still_disconnected":
        return "still_disconnected"                   # an island did not lose what it never had
    if after == "unserved" and before == "unserved":
        return "still_unserved"
    change = row.get("km_change") if row.get("hours_change") is None else row["hours_change"]
    if after in ("unserved", "unresolved") or change is None:
        return "unknown"
    return "unchanged" if abs(change) < 1e-6 else "slower" if change > 0 else "faster"


OUTCOMES = {"unchanged": "No change", "faster": "Faster than today", "slower": "Slower than today", "newly_served": "Newly served",
            "unserved": "Loses service", "unknown": "Not known", "still_disconnected": "No road link before or after", "still_unserved": "No service before or after"}


@dataclass(frozen=True)
class Spot:
    latitude: float
    longitude: float
    name: str
    about: tuple[str, ...] = ()       # what the atlas says about it
    label: str = ""                   # written beside it


@dataclass(frozen=True)
class Layer:
    """Places drawn alike, with their line in the legend. The shape tells the same as the tone."""
    label: str
    spots: list[Spot]
    tone: str = "neutral"             # better, worse, neutral or dark
    shape: str = "round"              # one of MARKER
    size: float = 34.0                # on paper, in square points
    hollow: bool = False


@dataclass(frozen=True)
class Line:
    """A straight link between two places, or the course of a road."""
    points: list[tuple[float, float]]
    share: float = 1.0                # of the thickest line
    tone: str = "neutral"


MARKER = {"dot": "o", "round": "o", "up": "^", "down": "v", "diamond": "D", "ex": "X", "square": "s", "star": "*", "plus": "P"}


def _spot(place: dict[str, Any], name: str, *about: str, label: str = "") -> Spot:
    return Spot(float(place["latitude"]), float(place["longitude"]), name, tuple(a for a in about if a), label)


def _short(facility: dict[str, Any]) -> str:
    """A name short enough for a map, or the facility's ID when there is none: a place given by coordinates has only these."""
    name = facility["name"]
    return ("" if name.startswith("Coord (") else name.split("(")[0].replace(" Port", "").strip()) or facility["facility_id"]


def _from_to(before: Any, after: Any) -> str:
    return str(after or before) if before == after or before is None or after is None else f"{before} → {after}"


def _measured(row: dict[str, Any], key: str, digits: int) -> str:
    values = [None if row.get(k) is None else f"{row[k]:,.{digits}f} {'h' if key == 'hours' else key}" for k in (f"baseline_{key}", key)]
    return "" if values == [None, None] else _from_to(*values)


def _resilience(run: SavedRun, case: PlanningCase) -> tuple[list[Layer], list[Line]]:
    style = {"unchanged": ("neutral", "dot", 14), "faster": ("better", "up", 34), "slower": ("worse", "down", 34), "newly_served": ("better", "diamond", 34),
             "unserved": ("worse", "ex", 56), "unknown": ("dark", "square", 28, True), "still_disconnected": ("neutral", "round", 28, True), "still_unserved": ("neutral", "ex", 40, True)}
    given, event = run.result.inputs, case.totals["event"]
    facilities = [f for f in given["facilities"] if f.get("latitude") is not None]
    names = {f["facility_id"]: _short(f) for f in given["facilities"]} | ({event["terminal_id"]: event["name"]} if event["type"] == "terminal_opened" else {})
    everywhere, unit = given["weight_unit"] == "districts", UNIT[given["weight_unit"]]
    seen = defaultdict(list)
    for r in case.rows:
        if r.get("latitude") is not None:
            before, after = (names.get(r[k], r[k]) for k in ("baseline_facility_id", "facility_id"))
            seen[outcome(r)].append(_spot(
                r, ("" if everywhere else f"{r['record_id']}: ") + f"{r['place']}, {r['state']}", "" if everywhere else f"{quantity(r['weight'])} {unit}",
                f"{before} → no service" if before and not after else _from_to(before, after) if after else "", _measured(r, "hours", 1), _measured(r, "km", 0), r["reason"] or ""))
    layers = [Layer(label, seen[key], *style[key]) for key, label in OUTCOMES.items()]
    if event["type"] == "terminal_opened":
        layers.append(Layer("New terminal", [_spot(event, event["name"], "Hypothetical", label=event["name"])], "better", "star", 200))
    else:
        used = [f for f in facilities if f["facility_id"] != event.get("facility_id")]
        layers.append(Layer("Facility", [_spot(f, f["name"], label=_short(f) if len(used) <= NAMED else "") for f in used], "dark", "star", 170))
        layers.append(Layer("Closed facility", [_spot(f, f["name"], label=_short(f)) for f in facilities if f["facility_id"] == event.get("facility_id")], "worse", "plus", 90))
    if event.get("alignment"):
        return layers, [Line([(float(y), float(x)) for x, y in event["alignment"]], tone="better")]
    return layers, [Line([(float(y), float(x)) for y, x in s["line"]], tone="worse") for s in event.get("sections", [])]


def _warehouses(run: SavedRun, case: PlanningCase) -> tuple[list[Layer], list[Line]]:
    style = {"covered": ("Inside the time limit", "better", "round", 40), "beyond_limit": ("Beyond the time limit", "worse", "down", 44),
             "disconnected": ("No road link", "worse", "ex", 56), "unknown": ("Not known", "dark", "square", 28, True), "no_site": ("No open site", "neutral", "round", 28, True)}
    unit, sites = UNIT[run.result.inputs["weight_unit"]], {s["site_id"]: s for s in case.totals["sites"]}
    seen = defaultdict(list)
    for r in case.rows:
        seen[r["status"]].append(_spot(r, f"{r['demand_id']}: {r['place']}, {r['state']}", f"{quantity(r['weight'])} {unit}",
                                       f"{r['hours']:.1f} h from {r['assigned_site_id']}" if r["assigned_site_id"] else (r["reason"] or "")))
    layers = [Layer(label, seen[key], *how) for key, (label, *how) in style.items()]
    for label, tone, new in (("Existing warehouse", "dark", False), ("New warehouse", "better", True)):
        layers.append(Layer(label, [_spot(s, f"{s['site_id']}: {s['place']}", f"{quantity(s['assigned_weight'])} {unit} from {s['assigned_customers']} place{'' if s['assigned_customers'] == 1 else 's'}", label=s["place"])
                                    for s in sites.values() if (s["role"] != "existing") == new], tone, "star", 200))
    most = max((r["weight"] for r in case.rows), default=1.0)
    return layers, [Line([(sites[r["assigned_site_id"]]["latitude"], sites[r["assigned_site_id"]]["longitude"]), (r["latitude"], r["longitude"])], r["weight"] / most)
                    for r in case.rows if r["assigned_site_id"] in sites]


def _network(run: SavedRun, case: PlanningCase, store) -> tuple[list[Layer], list[Line]]:
    from server.services.planning import network_import

    request = validated(NetworkPlanRequest, run.request)
    found, _ = network_import.locate(request, store)
    where = {n.node_id: p for n, p in zip(request.nodes, found) if p is not None}
    kinds, sites = {n.node_id: n.kind for n in request.nodes}, {w.node_id: w for w in request.warehouses}
    diagnostic = case.totals.get("diagnostic") or {}
    ledger = case.rows or diagnostic.get("rows", [])
    opened = {*case.totals.get("opened_site_ids", []), *diagnostic.get("opened_site_ids", [])}
    load, lacking, flows = defaultdict(float), defaultdict(float), defaultdict(float)
    lanes = {x.lane_id: x for x in request.lanes}
    for r in ledger:
        if r["status"] == "unserved":
            lacking[r["destination_id"]] += r["tonnes"]
            continue
        for node in {r["origin_id"], r["warehouse_id"], r["delivered_to_id"]} - {None}:
            load[node] += r["tonnes"]
        for lane in (r["first_lane_id"], r["second_lane_id"]):
            if lane in lanes and r["tonnes"]:
                flows[lanes[lane].from_id, lanes[lane].to_id] += r["tonnes"]

    def spots(test) -> list[Spot]:
        return [Spot(p.latitude, p.longitude, n, tuple(a for a in (
            f"{kinds[n].capitalize()}: {shown(p.canonical_name)}", f"{load[n]:,.0f} t" + (f" of {sites[n].capacity_tonnes:,.0f} t possible" if n in sites else ""),
            f"{lacking[n]:,.0f} t not served" if n in lacking else "") if a)) for n, p in sorted(where.items()) if test(n)]

    def status(n: str) -> str | None:
        return sites[n].status if n in sites else None
    layers = [
        Layer("Customer", spots(lambda n: kinds[n] == "customer" and n not in lacking), "neutral", "round", 34),
        Layer("Port", spots(lambda n: kinds[n] == "port" and n not in lacking), "dark", "diamond", 44),
        Layer("Not fully served", spots(lambda n: n in lacking), "worse", "ex", 60),
        Layer("Source", spots(lambda n: kinds[n] == "source"), "dark", "square", 44),
        Layer("Warehouse in use today", spots(lambda n: status(n) == "existing"), "dark", "star", 200),
        Layer("New warehouse", spots(lambda n: n in opened or status(n) == "required_new"), "better", "star", 200),
        Layer("Candidate left closed", spots(lambda n: status(n) == "candidate" and n not in opened), "neutral", "star", 120, True)]
    most = max(flows.values(), default=1.0)
    return layers, [Line([(where[a].latitude, where[a].longitude), (where[b].latitude, where[b].longitude)], t / most)
                    for (a, b), t in sorted(flows.items()) if a in where and b in where]


def _drawn(run: SavedRun, store) -> Iterator[tuple[str, str, list[Layer], list[Line]]]:
    """Case ID, a line about the map, layers and lines. A freight study has one origin and needs no map; a case without places gets none."""
    result = run.result
    for case in result.cases:
        if result.operation == "freight" or (case.case_id == BASELINE and result.operation != "warehouses"):
            continue
        if result.operation == "resilience":
            layers, lines = _resilience(run, case)
            about = f"{len(case.rows):,} records · each is compared with today"
        elif result.operation == "warehouses":
            layers, lines = _warehouses(run, case)
            about = f"{len(case.rows):,} customers · limit {result.inputs['max_hours']:g} h one way · lines join customers to their site"
        else:
            layers, lines = _network(run, case, store)
            about = f"Tonnes in {result.inputs['period']} · thicker lines carry more · straight lines, not routes"
        if any(layer.spots for layer in layers):
            yield case.case_id, about, [layer for layer in layers if layer.spots], lines


def maps(run: SavedRun, store) -> dict[str, bytes]:
    """PNG bytes by case ID, for the page to print."""
    from scripts.analyze.plot_logistics_maps import BETTER, DARK, NEUTRAL, WORSE, MapGroup, render_study_map

    color = {"better": BETTER, "worse": WORSE, "neutral": NEUTRAL, "dark": DARK}
    return {case: render_study_map(
        Path(store.data_dir), title=f"Case: {case}", subtitle=about,
        groups=[MapGroup(g.label, [(s.latitude, s.longitude) for s in g.spots], color[g.tone], MARKER[g.shape], g.size, g.hollow, [s.label for s in g.spots]) for g in layers],
        links=[(a, b, line.share) for line in lines for a, b in zip(line.points, line.points[1:])]) for case, about, layers, lines in _drawn(run, store)}


def map_data(run: SavedRun, store) -> dict[str, Any]:
    """The same maps as data, for the atlas. They name every place, so they are as private as the study."""
    return {"boundary_note": BOUNDARY_NOTE, "cases": [
        {"case_id": case, "about": about, "layers": [{k: v for k, v in asdict(g).items() if k != "size"} for g in groups], "lines": [asdict(line) for line in lines]}
        for case, about, groups, lines in _drawn(run, store)]}
