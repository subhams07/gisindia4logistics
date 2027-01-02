"""Read sites, customers, facilities or records from the user's own CSV text, with every problem named by line."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import Any

from pydantic import TypeAdapter, ValidationError

from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import LocationReference
from server.models.planning import MAX_CANDIDATES, MAX_DEMAND, MAX_EXISTING, MAX_FACILITIES, MAX_RECORDS
from server.services.planning import places
from server.services.planning.places import Issue

MAX_BYTES = 10 * 1024 * 1024
_LOCATION = TypeAdapter(LocationReference)


@dataclass(frozen=True)
class Kind:
    """One sort of table: its ID column, which other columns it reads, and how many rows fit."""
    id: str
    most: int
    role: bool = False
    weight: bool = False
    assigned: bool = False
    location_optional: bool = False      # a commercial port is found by its code


KINDS = {
    "sites": Kind("site_id", MAX_CANDIDATES + MAX_EXISTING, role=True),
    "demand": Kind("demand_id", MAX_DEMAND, weight=True),
    "facilities": Kind("facility_id", MAX_FACILITIES, location_optional=True),
    "records": Kind("record_id", MAX_RECORDS, weight=True, assigned=True),
}


@dataclass
class PlaceImport:
    """``rows`` fit straight into a study request; they are there only when nothing is wrong."""
    kind: str
    rows: list[dict[str, Any]] | None
    issues: list[Issue]
    summary: dict[str, Any]

    def preview(self) -> dict[str, Any]:
        return {"ready": self.rows is not None, **self.summary, "issues": places.listed(self.issues)}


def columns(kind: str) -> list[str]:
    k = _kind(kind)
    return [k.id, *(["role"] if k.role else []), *(["weight"] if k.weight else []), *(["assigned_facility_id"] if k.assigned else []), *places.LOCATION_FIELDS]


def template(kind: str) -> str:
    return ",".join(columns(kind)) + "\r\n"


def _kind(kind: str) -> Kind:
    if kind not in KINDS:
        raise ToolInputError(f"kind must be one of: {', '.join(KINDS)}")
    return KINDS[kind]


def read_places(kind: str, content: bytes | str, store=None, *, mapping: Mapping[str, str] | None = None) -> PlaceImport:
    """The rows of one table. ``mapping`` says which column of the file holds a field, e.g. {"weight": "MT per month"}."""
    from server.dependencies import get_data_store

    spec, file = _kind(kind), f"{kind}.csv"
    size = len(content if isinstance(content, bytes) else content.encode("utf-8"))
    if size > MAX_BYTES:
        raise ToolInputError(f"{file}: {size / 2**20:.1f} MiB; the limit is {MAX_BYTES // 2**20} MiB. Narrow the study.")
    unknown = set(mapping or {}) - set(columns(kind))
    if unknown:
        raise ToolInputError(f"mapping: use the fields {', '.join(columns(kind))}")
    required = [spec.id, *(["weight"] if spec.weight else [])]
    table, issues = places.read_csv(content, file=file, required=required, optional=[c for c in columns(kind) if c not in required],
                                    mapping=dict(mapping or {}), max_rows=spec.most)
    if table is None:
        return PlaceImport(kind, None, issues, {"kind": kind, "rows": 0, "accepted": 0, "columns_read": [], "columns_ignored": []})
    store, rows, seen, weight = store or get_data_store(), [], {}, []
    for row in table.rows:
        found: list[Issue] = []
        out = {spec.id: places.text_id(row, spec.id, file, seen, found)}
        if spec.role:
            out["role"] = places.choice(row, "role", file, found, ("existing", "candidate", "mandatory", "excluded"), default="candidate")
        if spec.weight:
            out["weight"] = places.number(row, "weight", file, found, positive=True)
        if spec.assigned and row.cells.get("assigned_facility_id"):
            out["assigned_facility_id"] = row.cells["assigned_facility_id"]
        if not (spec.location_optional and not any(row.cells.get(f) for f in places.LOCATION_FIELDS)):
            where = places.location(row, file, found)
            problem = _problem(store, where, row.cells.get("state")) if where else None
            if problem:
                found.append(Issue(file, row.line, "location", problem, "Correct it, or give latitude and longitude"))
            out["location"] = where
        issues.extend(found)
        if not found:
            rows.append(out)
            weight.append(out.get("weight") or 0.0)
    summary = {"kind": kind, "rows": len(table.rows), "accepted": len(rows), "columns_read": list(table.columns), "columns_ignored": list(table.ignored),
               **({"total_weight": math.fsum(weight)} if spec.weight else {})}
    return PlaceImport(kind, None if issues else rows, issues, summary)


def _problem(store, where: dict[str, Any], state: str | None) -> str | None:
    try:
        return places.resolve_one(store, _LOCATION.validate_python(where), state)[1]
    except ValidationError:
        return "the location is not complete"
