"""Read a private network study from the contents of local files, and check that its rows fit together.

Only text comes in, never a path. Every problem names the file, line and field with a remedy, and never the value, so
an error can be shown or logged without giving away a customer or a rate.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
import json
import math
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from server.models.planning import (
    CHARGES, LANE_MODES, MAX_LANES, MAX_NODES, MAX_PATHS, MAX_SHIPMENTS, MAX_WAREHOUSES, NODE_KINDS, SITE_STATUSES, NetworkPlanRequest,
    NetworkStudy,
)
from server.models.insight_vocabulary import ToolInputError
from server.services.planning import places
from server.services.planning.contract import explain
from server.services.planning.places import Issue, Row

MAX_BYTES = 10 * 1024 * 1024
STUDY = "study.json"
#             file              table           required columns, optional columns, most rows
TABLES = {
    "nodes.csv": ("nodes", ("node_id", "kind"), places.LOCATION_FIELDS, MAX_NODES),
    "warehouses.csv": ("warehouses", ("node_id", "status", "capacity_tonnes", "fixed_inr_month", "handling_inr_tonne", "handling_hours"), (),
                       MAX_WAREHOUSES),
    "shipments.csv": ("shipments", ("shipment_id", "origin_id", "destination_id", "cargo", "tonnes", "max_hours", "baseline_path_id"),
                      ("actual_total_inr",), MAX_SHIPMENTS),
    "lanes.csv": ("lanes", ("lane_id", "from_id", "to_id", "mode", "cargo", "capacity_tonnes", "unit_cost_inr_tonne", "hours", "rate_source",
                            "rate_date", "included_charges"), ("valid_until", "service"), MAX_LANES),
    "paths.csv": ("paths", ("path_id", "first_lane_id"), ("second_lane_id",), MAX_PATHS),
    "alternatives.csv": ("alternatives", ("shipment_id", "port_node_id"), (), MAX_SHIPMENTS * 5),
}
OPTIONAL_FILES = ("warehouses.csv", "alternatives.csv")
FILE_OF = {spec[0]: name for name, spec in TABLES.items()}


@dataclass
class NetworkImport:
    """What was read. ``request`` is there only when nothing blocks a solve."""
    request: NetworkPlanRequest | None
    issues: list[Issue]
    notices: list[Issue]
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    tonnes: dict[str, float] = field(default_factory=dict)

    def preview(self) -> dict[str, Any]:
        """Counts, tonnes, column use and every problem, for a person to read before solving."""
        return {"ready": self.request is not None, "files": self.files, "tonnes": self.tonnes, "issues": places.listed(self.issues),
                "notices": places.listed(self.notices)}


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #


def read_network(files: Mapping[str, bytes | str], store=None, *, mapping: Mapping[str, Mapping[str, str]] | None = None,
                 scenarios: Iterable[Any] = (), settings: Mapping[str, Any] | None = None) -> NetworkImport:
    """Parse and check a bundle of file contents. ``mapping`` gives the column of a file that holds a field.

    ``scenarios`` and ``settings`` (``compare_without_sites``, ``solver_seconds``) complete the request.
    """
    from server.dependencies import get_data_store

    _check_bundle(files)
    issues: list[Issue] = []
    data: dict[str, Any] = {"scenarios": list(scenarios), **(settings or {})}
    study = _study(files.get(STUDY), issues)
    lines: dict[str, list[int]] = {}
    states: dict[int, str | None] = {}
    summary: dict[str, dict[str, Any]] = {}
    for name, (table, required, optional, most) in TABLES.items():
        if name not in files:
            if name not in OPTIONAL_FILES:
                issues.append(Issue(name, None, None, "the file is missing", "Add it; see the blank templates"))
            data[table], lines[table] = [], []
            continue
        content = files[name]
        if name in OPTIONAL_FILES and len(places.decode(content, name).strip().splitlines()) <= 1:
            data[table], lines[table] = [], []         # a header without rows is an empty table here
            continue
        parsed, found = places.read_csv(content, file=name, required=required, optional=optional, mapping=dict((mapping or {}).get(name, {})), max_rows=most)
        issues += found
        rows = [] if parsed is None else parsed.rows
        kept = [(r.line, out) for r in rows if (out := _READERS[table](r, name, issues, lines.setdefault(f"_{table}", {}))) is not None]
        lines[table], data[table] = [line for line, _ in kept], [out for _, out in kept]
        summary[name] = {"columns": list(parsed.columns) if parsed else [], "ignored_columns": list(parsed.ignored) if parsed else [],
                         "rows": len(rows), "accepted": len(kept), "rejected": len(rows) - len(kept)}
        if table == "nodes":
            states = {r.line: r.cells.get("state") for r in rows}
        if table == "shipments":
            weights = [_number(r.cells.get("tonnes")) for r in rows]
            data["_all_tonnes"] = math.fsum(w for w in weights if w)
    all_tonnes = data.pop("_all_tonnes", 0.0)
    request = None
    if study is not None and all(spec[0] in data for spec in TABLES.values()):
        data["study"] = study
        try:
            request = NetworkPlanRequest.model_validate(data) if data["nodes"] and data["shipments"] and data["lanes"] and data["paths"] else None
        except ValidationError as error:
            issues.append(Issue("request", None, None, explain(error, NetworkPlanRequest).removesuffix("."), "Correct it and check again"))
    notices: list[Issue] = []
    if request is not None:
        refused = {t: set(lines.get(f"_{t}", ())) for t in _ID_OF}
        for table, name in _ID_OF.items():
            refused[table] -= {getattr(row, name) for row in getattr(request, table)}
        found, notices = check(request, lines, refused)
        issues += found
        issues += locate(request, store or get_data_store(), lines, states)[1]
    bad = {i.row for i in issues if i.file == "shipments.csv" and i.row}
    good = math.fsum(s.tonnes for s, line in zip(request.shipments, lines["shipments"]) if line not in bad) if request else 0.0
    for name, info in summary.items():
        rejected = {i.row for i in issues if i.file == name and i.row and i.row > 1}
        info["accepted"], info["rejected"] = info["rows"] - len(rejected), len(rejected)
    return NetworkImport(None if issues else request, issues, notices, summary, {"accepted": good, "rejected": max(0.0, all_tonnes - good)})


def files_in(folder: Path) -> dict[str, bytes]:
    """The files of a study in a folder of this computer. Other files there are left alone."""
    if not folder.is_dir():
        raise ToolInputError("There is no folder at this place.")
    found = {}
    for name in (STUDY, *TABLES):
        if (folder / name).is_file():
            with open(folder / name, "rb") as f:
                found[name] = f.read(MAX_BYTES + 1)         # enough to see that a file is over the limit
    if not found:
        raise ToolInputError(f"The folder has none of the files of a network study: {STUDY}, {', '.join(TABLES)}.")
    return found


def _check_bundle(files: Mapping[str, bytes | str]) -> None:
    unknown = sum(name not in TABLES and name != STUDY for name in files)
    if unknown:
        raise ToolInputError(f"{unknown} file(s) are not part of a network study. Expected: {STUDY}, {', '.join(TABLES)}.")
    size = sum(len(c) if isinstance(c, bytes) else len(c.encode("utf-8")) for c in files.values())
    if size > MAX_BYTES:
        raise ToolInputError(f"The files are {size / 1048576:.1f} MiB in total; the limit is {MAX_BYTES // 1048576} MiB. "
                             "Remove duplicate lanes, or narrow the study to one region or cargo.")


def _study(content: bytes | str | None, issues: list[Issue]) -> NetworkStudy | None:
    if content is None:
        issues.append(Issue(STUDY, None, None, "the file is missing", "Add it; see the blank templates"))
        return None
    try:
        return NetworkStudy.model_validate(json.loads(places.decode(content, STUDY)))
    except json.JSONDecodeError as error:
        issues.append(Issue(STUDY, error.lineno, None, "this is not valid JSON", "Check commas, quotes and brackets"))
    except ValidationError as error:
        issues.append(Issue(STUDY, None, None, explain(error, NetworkStudy).removeprefix("Request input is invalid. "), "Correct these settings"))
    return None


def _number(text: str | None) -> float | None:
    try:
        value = float(text or "")
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _day(row: Row, name: str, file: str, issues: list[Issue], optional: bool = False) -> date | None:
    text = row.cells.get(name)
    if text is None and optional:
        return None
    try:
        return date.fromisoformat(text or "")
    except ValueError:
        issues.append(Issue(file, row.line, name, "the date is missing or not a calendar date", "Write it as YYYY-MM-DD"))
        return None


def _reference(row: Row, name: str, file: str, issues: list[Issue], optional: bool = False) -> str | None:
    value = row.cells.get(name)
    if value is None and not optional:
        issues.append(Issue(file, row.line, name, "the ID is missing", "Fill in the ID"))
    elif value is not None and len(value) > 64:
        issues.append(Issue(file, row.line, name, "the ID is longer than 64 characters", "Use a shorter ID"))
        return None
    return value


def _complete(row: Row, file: str, issues: list[Issue], read) -> dict[str, Any] | None:
    """The typed row, or None when reading it added a problem."""
    before = len(issues)
    out = read()
    return out if len(issues) == before else None


def _node(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {
        "node_id": places.text_id(row, "node_id", file, seen, issues), "kind": places.choice(row, "kind", file, issues, NODE_KINDS),
        "location": places.location(row, file, issues)})


def _warehouse(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {
        "node_id": places.text_id(row, "node_id", file, seen, issues), "status": places.choice(row, "status", file, issues, SITE_STATUSES),
        "capacity_tonnes": places.number(row, "capacity_tonnes", file, issues, positive=True),
        **{f: places.number(row, f, file, issues) for f in ("fixed_inr_month", "handling_inr_tonne", "handling_hours")}})


def _shipment(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {
        "shipment_id": places.text_id(row, "shipment_id", file, seen, issues),
        **{f: _reference(row, f, file, issues) for f in ("origin_id", "destination_id", "baseline_path_id")}, "cargo": _words(row, "cargo", file, issues, 60),
        **{f: places.number(row, f, file, issues, positive=True) for f in ("tonnes", "max_hours")},
        "actual_total_inr": places.number(row, "actual_total_inr", file, issues, optional=True)})


def _lane(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {
        "lane_id": places.text_id(row, "lane_id", file, seen, issues), **{f: _reference(row, f, file, issues) for f in ("from_id", "to_id")},
        "mode": places.choice(row, "mode", file, issues, LANE_MODES), "cargo": _words(row, "cargo", file, issues, 60),
        "capacity_tonnes": places.number(row, "capacity_tonnes", file, issues, positive=True),
        **{f: places.number(row, f, file, issues) for f in ("unit_cost_inr_tonne", "hours")},
        "rate_source": _words(row, "rate_source", file, issues, 200), "rate_date": _day(row, "rate_date", file, issues),
        "included_charges": _charges(row, file, issues), "valid_until": _day(row, "valid_until", file, issues, optional=True),
        "service": None if row.cells.get("service") is None else places.choice(row, "service", file, issues, ("confirmed", "assumed"))})


def _path(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {
        "path_id": places.text_id(row, "path_id", file, seen, issues), "first_lane_id": _reference(row, "first_lane_id", file, issues),
        "second_lane_id": _reference(row, "second_lane_id", file, issues, optional=True)})


def _alternative(row, file, issues, seen):
    return _complete(row, file, issues, lambda: {f: _reference(row, f, file, issues) for f in ("shipment_id", "port_node_id")})


def _words(row: Row, name: str, file: str, issues: list[Issue], longest: int) -> str | None:
    value = row.cells.get(name)
    if value is None or len(value) > longest:
        issues.append(Issue(file, row.line, name, "the text is missing" if value is None else f"the text is longer than {longest} characters", "Fill it in"
                            if value is None else "Shorten it"))
        return None
    return value


def _charges(row: Row, file: str, issues: list[Issue]) -> list[str]:
    parts = [p.strip().casefold() for p in (row.cells.get("included_charges") or "").split(";") if p.strip()]
    if not parts or not set(parts) <= set(CHARGES):
        issues.append(Issue(file, row.line, "included_charges", "the list is empty or has an unknown charge", f"Use words from: {'; '.join(CHARGES)}"))
    return list(dict.fromkeys(p for p in parts if p in CHARGES))


_ID_OF = {"nodes": "node_id", "warehouses": "node_id", "shipments": "shipment_id", "lanes": "lane_id", "paths": "path_id"}
_READERS = {"nodes": _node, "warehouses": _warehouse, "shipments": _shipment, "lanes": _lane, "paths": _path, "alternatives": _alternative}


# --------------------------------------------------------------------------- #
# Do the rows fit together?
# --------------------------------------------------------------------------- #


def same_cargo(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def is_assumed(lane) -> bool:
    """The lane's service is not confirmed. A lorry can be hired; other modes need someone who runs the service."""
    return lane.service == "assumed" or (lane.service is None and lane.mode != "road")


class _Checks:
    def __init__(self, request: NetworkPlanRequest, lines: Mapping[str, list[int]] | None, refused: Mapping[str, set[str]] | None = None):
        self.request, self.lines, self.refused = request, lines, refused or {}
        self.issues: list[Issue] = []
        self.notices: list[Issue] = []

    def where(self, table: str, position: int) -> tuple[str, int]:
        """File and line of a row; for a request that did not come from files, the table and its row number."""
        if self.lines is None:
            return table, position + 1
        return FILE_OF[table], self.lines[table][position]

    def issue(self, table: str, position: int, name: str | None, reason: str, remedy: str) -> None:
        self.issues.append(Issue(*self.where(table, position), name, reason, remedy))

    def notice(self, table: str, position: int, name: str | None, reason: str, remedy: str) -> None:
        self.notices.append(Issue(*self.where(table, position), name, reason, remedy))

    def missing(self, table: str, known: Mapping[str, Any], key: str) -> bool:
        """No row has this ID, not even one that was refused for another problem and is reported there."""
        return key not in known and key not in self.refused.get(table, ())

    def unique(self, table: str, name: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for position, row in enumerate(getattr(self.request, table)):
            key = getattr(row, name)
            if key in out:
                self.issue(table, position, name, "the ID is already used in this table", "Make every ID unique")
            out.setdefault(key, row)
        return out


def check(request: NetworkPlanRequest, lines: Mapping[str, list[int]] | None = None,
          refused: Mapping[str, set[str]] | None = None) -> tuple[list[Issue], list[Issue]]:
    """(problems that block a solve, things to know). Needs no data beyond the study itself."""
    c = _Checks(request, lines, refused)
    nodes, sites = c.unique("nodes", "node_id"), c.unique("warehouses", "node_id")
    lanes, paths, shipments = c.unique("lanes", "lane_id"), c.unique("paths", "path_id"), c.unique("shipments", "shipment_id")
    if sum(n.kind == "warehouse" for n in request.nodes) > MAX_WAREHOUSES:
        c.issue("nodes", 0, "kind", f"there are more than {MAX_WAREHOUSES} warehouses", "Narrow the study")
    _check_sites(c, nodes, sites)
    _check_lanes(c, nodes, sites)
    # A scenario can introduce a second handling charge even when the baseline is consistent.
    # Only "set" can turn a zero charge positive. Positive scale factors preserve it.
    for number, scenario in enumerate(request.scenarios, 1):
        handling = {key for key, w in sites.items() if w.handling_inr_tonne > 0}
        for change in scenario.changes:
            if change.type == "set" and change.table == "warehouses" and change.field == "handling_inr_tonne":
                if isinstance(change.value, (int, float)) and change.value > 0:
                    handling.add(change.id)
                else:
                    handling.discard(change.id)
        for i, lane in enumerate(request.lanes):
            if _includes_handling(lane, handling):
                c.issue("lanes", i, "included_charges", f"scenarios row {number}: handling is charged on the lane and at the warehouse",
                        "Charge it once, at the warehouse")

    _check_paths(c, nodes, lanes)
    _check_shipments(c, nodes, sites, lanes, paths)
    seen = set()
    for i, a in enumerate(request.alternatives):
        shipment, port = shipments.get(a.shipment_id), nodes.get(a.port_node_id)
        if shipment is None:
            if c.missing("shipments", shipments, a.shipment_id):
                c.issue("alternatives", i, "shipment_id", "no shipment has this ID", "Use an ID from the shipments")
        elif port is None or port.kind != "port":
            if port is not None or c.missing("nodes", nodes, a.port_node_id):
                c.issue("alternatives", i, "port_node_id", "this is not a port of the study", "Use the node_id of a port")
        elif shipment.destination_id in nodes and nodes[shipment.destination_id].kind != "port":
            c.issue("alternatives", i, "shipment_id", "the shipment does not go to a port", "Only a port can be replaced by an equivalent port")
        elif (a.shipment_id, a.port_node_id) in seen or a.port_node_id == shipment.destination_id:
            c.issue("alternatives", i, "port_node_id", "the shipment already goes to this port", "Remove the row")
        seen.add((a.shipment_id, a.port_node_id))
    return c.issues, c.notices


def _check_sites(c: _Checks, nodes, sites) -> None:
    for i, w in enumerate(c.request.warehouses):
        if c.missing("nodes", nodes, w.node_id) or (w.node_id in nodes and nodes[w.node_id].kind != "warehouse"):
            c.issue("warehouses", i, "node_id", "no node of kind warehouse has this ID", "Add the node, or correct the ID")
    for i, n in enumerate(c.request.nodes):
        if n.kind == "warehouse" and c.missing("warehouses", sites, n.node_id):
            c.issue("nodes", i, "node_id", "the warehouse has no row with its capacity and costs", "Add it to the warehouses")


def _includes_handling(lane, charged_sites: set[str]) -> bool:
    return "handling" in lane.included_charges and (lane.from_id in charged_sites or lane.to_id in charged_sites)


def _check_lanes(c: _Checks, nodes, sites) -> None:
    handling = {key for key, w in sites.items() if w.handling_inr_tonne > 0}
    study = c.request.study
    day, basis = study.assessment_date, study.cost_basis
    scopes: Counter = Counter(frozenset(x.included_charges) for x in c.request.lanes)
    usual = scopes.most_common(1)[0][0]
    for i, lane in enumerate(c.request.lanes):
        ends = [nodes.get(lane.from_id), nodes.get(lane.to_id)]
        for name, node, allowed in (("from_id", ends[0], ("source", "warehouse", "port")), ("to_id", ends[1], ("warehouse", "customer", "port"))):
            if node is None:
                if c.missing("nodes", nodes, getattr(lane, name)):
                    c.issue("lanes", i, name, "no node has this ID", "Use a node_id from the nodes")
            elif node.kind not in allowed:
                c.issue("lanes", i, name, f"a lane cannot {'start' if name == 'from_id' else 'end'} at a {node.kind}", "Check the direction of the lane")
        if lane.from_id == lane.to_id:
            c.issue("lanes", i, "to_id", "the lane starts and ends at the same node", "Correct one end")
        if lane.rate_date > day:
            c.issue("lanes", i, "rate_date", "the rate is dated after the assessment date", "Correct the date, or assess the study later")
        if lane.valid_until is None:
            c.notice("lanes", i, "valid_until", "no end date is given, so it is not known how long the rate holds", "Ask the carrier")
        elif lane.valid_until < day:
            report = c.notice if study.accept_expired_rates else c.issue
            report("lanes", i, "valid_until", "the rate ran out before the assessment date", "Get a new rate, or set accept_expired_rates in the study")
        charges = set(lane.included_charges)
        if _includes_handling(lane, handling):
            c.issue("lanes", i, "included_charges", "handling is charged on the lane and at the warehouse", "Charge it once, at the warehouse")
        if basis == "quoted" and "inventory_time" in charges:
            c.issue("lanes", i, "included_charges", "the value of time is not part of a quoted price", "Remove it, or use the generalised cost basis")
        if basis == "generalised" and "inventory_time" not in charges:
            c.issue("lanes", i, "included_charges", "a generalised cost includes the value of time", "Add inventory_time to every lane, or use the quoted basis")
        if charges != usual:
            c.notice("lanes", i, "included_charges", "the price covers other charges than most lanes do", "Make sure compared paths cover the same service")
        if is_assumed(lane):
            c.notice("lanes", i, "service", "the service is not confirmed" + ("" if study.accept_assumed_services else ", so the lane is left out"),
                     "Confirm it, or set accept_assumed_services in the study after a review")


def _check_paths(c: _Checks, nodes, lanes) -> None:
    seen: dict[tuple, int] = {}
    for i, p in enumerate(c.request.paths):
        key = (p.first_lane_id, p.second_lane_id)
        if key in seen:
            c.issue("paths", i, "first_lane_id", "another path uses the same lanes", "Remove one; a copy does not add capacity")
            continue
        seen[key] = i
        first, second = lanes.get(p.first_lane_id), lanes.get(p.second_lane_id) if p.second_lane_id else None
        if first is None or (p.second_lane_id and second is None):
            for name, key in (("first_lane_id", p.first_lane_id), ("second_lane_id", p.second_lane_id)):
                if key and c.missing("lanes", lanes, key):
                    c.issue("paths", i, name, "no lane has this ID", "Use a lane_id from the lanes")
            continue
        def kind(node_id):
            return nodes[node_id].kind if node_id in nodes else None
        if second is None:
            if kind(first.from_id) == "warehouse" or kind(first.to_id) == "warehouse":
                c.issue("paths", i, "second_lane_id", "the path stops at a warehouse", "Add the second lane, or use a direct lane")
        elif first.to_id != second.from_id:
            c.issue("paths", i, "second_lane_id", "the second lane does not start where the first one ends", "Join the two lanes at one warehouse")
        elif kind(first.to_id) != "warehouse":
            c.issue("paths", i, "second_lane_id", "the transfer is not at a warehouse", "Only a warehouse can transfer goods")
        elif kind(first.from_id) == "warehouse" or kind(second.to_id) == "warehouse" or first.from_id == second.to_id:
            c.issue("paths", i, "second_lane_id", "the path has more than one transfer or returns to its start", "Use one transfer between two other nodes")
        elif "handling" in first.included_charges and "handling" in second.included_charges:
            c.issue("paths", i, "second_lane_id", "both lanes include handling for the same transfer",
                    "Count handling once, preferably in the warehouse row")
        elif not same_cargo(first.cargo, second.cargo):
            c.issue("paths", i, "second_lane_id", "the two lanes carry different cargo", "Use lanes for the same cargo")


def _check_shipments(c: _Checks, nodes, sites, lanes, paths) -> None:
    for i, s in enumerate(c.request.shipments):
        before = len(c.issues)
        for name, node_id, allowed in (("origin_id", s.origin_id, ("source", "port")), ("destination_id", s.destination_id, ("customer", "port"))):
            if node_id not in nodes:
                if c.missing("nodes", nodes, node_id):
                    c.issue("shipments", i, name, "no node has this ID", "Use a node_id from the nodes")
            elif nodes[node_id].kind not in allowed:
                c.issue("shipments", i, name, f"the node is a {nodes[node_id].kind}", f"Use a {' or a '.join(allowed)}")
        path = paths.get(s.baseline_path_id)
        legs = [] if path is None else [lanes.get(x) for x in (path.first_lane_id, path.second_lane_id) if x]
        if path is None:
            if c.missing("paths", paths, s.baseline_path_id):
                c.issue("shipments", i, "baseline_path_id", "no path has this ID", "Use a path_id from the paths")
        elif len(c.issues) > before or None in legs:
            continue
        elif legs[0].from_id != s.origin_id or legs[-1].to_id != s.destination_id:
            c.issue("shipments", i, "baseline_path_id", "the path does not run from the shipment's origin to its destination", "Use the path it takes today")
        elif not all(same_cargo(x.cargo, s.cargo) for x in legs):
            c.issue("shipments", i, "cargo", "the baseline path carries another cargo", "Correct the cargo, or the path it takes today")
        elif len(legs) == 2 and legs[0].to_id in sites and sites[legs[0].to_id].status != "existing":
            c.issue("shipments", i, "baseline_path_id", "today's path uses a warehouse that is not marked existing",
                    "Mark it existing; to test closing it, add a scenario")


def locate(request: NetworkPlanRequest, store, lines: Mapping[str, list[int]] | None = None,
           states: Mapping[int, str | None] | None = None) -> tuple[list[Any], list[Issue]]:
    """The registered place of every node, and problems with the locations. ``states`` has the state typed on a line of the nodes."""
    c = _Checks(request, lines)
    found = []
    ports = set()
    for i, node in enumerate(request.nodes):
        place, problem = places.resolve_one(store, node.location, states.get(lines["nodes"][i]) if lines and states else None)
        found.append(place)
        if problem:
            c.issue("nodes", i, "location", problem, "Correct it, or give latitude and longitude")
        elif node.kind == "port" and (node.location.type != "hub" or node.location.hub_type != "port" or not (node.location.code or "").strip()):
            c.issue("nodes", i, "location", "a port needs its registered code", "Use hub_type port and its hub_code")
        elif node.kind == "port":
            # All accepted identifiers resolve to the register name, including external codes.
            if place.canonical_name in ports:
                c.issue("nodes", i, "location", "this registered port already has a node",
                        "Use one node for the port in all lanes, alternatives and closures")
            ports.add(place.canonical_name)
    return found, c.issues


# --------------------------------------------------------------------------- #
# Templates and the worked example
# --------------------------------------------------------------------------- #

_EXAMPLE_STUDY = {"period": "2026-12", "assessment_date": "2026-12-01", "currency": "INR", "cost_basis": "quoted", "max_new_sites": 1,
                  "allow_split": True, "require_full_service": True}
_EXAMPLE_ROWS = {
    "nodes.csv": ("node_id,kind,state,district", ["S,source,Madhya Pradesh,Indore", "W,warehouse,Madhya Pradesh,Dewas", "C,customer,Madhya Pradesh,Bhopal"]),
    "warehouses.csv": (None, ["W,candidate,60,6000,20,1"]),
    "shipments.csv": (None, ["0007,S,C,packaged,100,8,direct,50000"]),
    "lanes.csv": ("lane_id,from_id,to_id,mode,cargo,capacity_tonnes,unit_cost_inr_tonne,hours,rate_source,rate_date,included_charges,valid_until", [
        "SC,S,C,road,packaged,100,500,5,fixture,2026-12-01,linehaul,2026-12-31", "SW,S,W,road,packaged,100,100,2,fixture,2026-12-01,linehaul,2026-12-31",
        "WC,W,C,road,packaged,100,180,2,fixture,2026-12-01,linehaul,2026-12-31"]),
    "paths.csv": (None, ["direct,SC,", "via_W,SW,WC"]),
}


def templates() -> dict[str, str]:
    """A blank file of every kind: headers only, and a study with the usual settings."""
    out = {STUDY: json.dumps({**_EXAMPLE_STUDY, "period": "YYYY-MM", "assessment_date": "YYYY-MM-DD"}, indent=2) + "\n"}
    for name, (_, required, optional, _) in TABLES.items():
        out[name] = ",".join((*required, *optional)) + "\n"
    return out


def example() -> dict[str, str]:
    """A small made-up study: one customer, one possible warehouse. Every price and time is fictional."""
    blank = templates()
    return {STUDY: json.dumps(_EXAMPLE_STUDY, indent=2) + "\n",
            **{name: "\n".join([header or blank[name].strip(), *rows]) + "\n" for name, (header, rows) in _EXAMPLE_ROWS.items()}}
