"""Rows of places: resolve them all before any work starts, and read them from the user's own CSV text."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
import csv
from dataclasses import dataclass
import io
import math
from typing import Any

from scripts.clean.standardize import clean_state_name
from server.models.insight_vocabulary import ToolInputError
from server.models.phase1 import ResolvedLocation
from server.services.exceptions import AmbiguousLocationError, GISIndia4LogisticsError, InvalidLocationError, LocationNotFoundError

MAX_LISTED = 12


@dataclass(frozen=True)
class Issue:
    """One problem in an imported file. It names the place in the file, never the value found there."""
    file: str
    row: int | None               # line number in the file; the header is line 1
    field: str | None
    reason: str
    remedy: str

    def text(self) -> str:
        where = self.file + (f" line {self.row}" if self.row else "") + (f", {self.field}" if self.field else "")
        return f"{where}: {self.reason}. {self.remedy}"


def listed(issues: Iterable[Issue]) -> list[dict[str, Any]]:
    """The problems as plain records, for a preview."""
    return [{"file": i.file, "line": i.row, "field": i.field, "reason": i.reason, "remedy": i.remedy} for i in issues]


def refuse(issues: Sequence[Issue]) -> None:
    """Stop with every problem listed, up to a readable number."""
    if issues:
        more = len(issues) - MAX_LISTED
        raise ToolInputError(" ".join(i.text() for i in issues[:MAX_LISTED]) + (f" {more} more problems." if more > 0 else ""))


def resolve_rows(store, rows: Iterable[tuple[str, Any]]) -> list[ResolvedLocation]:
    """The place of each (label, location reference) row, or one error that names every row that failed."""
    found, problems = [], []
    for label, location in rows:
        place, problem = resolve_one(store, location)
        found.append(place)
        if problem:
            problems.append(f"{label}: {problem}")
    if problems:
        more = len(problems) - MAX_LISTED
        raise ToolInputError("; ".join(problems[:MAX_LISTED]) + (f"; and {more} more rows" if more > 0 else ""))
    return found


def resolve_one(store, location, state: str | None = None) -> tuple[ResolvedLocation | None, str | None]:
    """(place, None) or (None, what is wrong) for one reference. Candidates come from public registers only.

    ``state`` is a state typed beside a code or a point, which says nothing of it: the two have to agree.
    """
    from server.services import routing_facade
    from server.services.logistics_insights import misplaced

    if state is not None and (state := clean_state_name(state)) is None:
        return None, "the state is not a state or union territory of India"
    try:
        place = routing_facade._service_for_store(store).resolver.resolve(location, store)
    except AmbiguousLocationError as error:
        options = [", ".join([*(str(c[k]) for k in ("name", "canonical_name", "district", "state") if c.get(k)),
                              *([c["type"].replace("_", " ")] if c.get("type") else [])]) for c in error.candidates[:4]]
        return None, "the location fits more than one place" + (f" ({'; '.join(o for o in options if o)})" if any(options) else "")
    except InvalidLocationError:
        return None, "the location's name, code and state do not agree"
    except LocationNotFoundError:
        return None, "the location was not found"
    except GISIndia4LogisticsError:
        return None, "the location could not be looked up"
    wrong = None
    if place.type == "coordinate":
        wrong = misplaced(store, place.latitude, place.longitude, state)
    elif state is not None and place.state and clean_state_name(place.state) != state:
        wrong = "the place is in another state than the one given with it"
    return (None, wrong) if wrong else (place, None)


# --------------------------------------------------------------------------- #
# CSV text
# --------------------------------------------------------------------------- #

LOCATION_FIELDS = ("state", "district", "district_code", "hub_type", "hub_code", "latitude", "longitude", "place")


@dataclass(frozen=True)
class Row:
    """A data line with its line number and trimmed text cells; an empty cell is None."""
    line: int
    cells: dict[str, str | None]


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    ignored: tuple[str, ...]
    rows: list[Row]


def shown(name: str) -> str:
    """A place name for people. The official layers write most districts in capitals."""
    return name.title() if name.isupper() and len(name) > 3 and "." not in name else name


def decode(data: bytes | str, file: str) -> str:
    if isinstance(data, str):
        return data.removeprefix("\ufeff")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ToolInputError(f"{file}: the file is not UTF-8 text. Save it as CSV UTF-8.") from None


def read_csv(data: bytes | str, *, file: str, required: Sequence[str], optional: Sequence[str] = (),
             mapping: dict[str, str] | None = None, max_rows: int) -> tuple[Table | None, list[Issue]]:
    """Text cells by field name. ``mapping`` says which column of the file holds a field; other columns are ignored."""
    text = decode(data, file)
    if "\x00" in text:
        return None, [Issue(file, None, None, "the file has binary content", "Export it again as CSV UTF-8")]
    try:
        lines = [(reader.line_num, cells) for reader in [csv.reader(io.StringIO(text), strict=True)] for cells in reader]
    except csv.Error:
        return None, [Issue(file, None, None, "a quoted cell is not closed or a line is broken", "Export it again as CSV UTF-8")]
    lines = [(n, [c.strip() for c in cells]) for n, cells in lines if any(c.strip() for c in cells)]
    if not lines:
        return None, [Issue(file, None, None, "the file is empty", "Add a header line and at least one row")]
    header = lines[0][1]
    issues = []
    if len(set(header)) != len(header):
        issues.append(Issue(file, 1, None, "two columns have the same name", "Give every column its own name"))
    source = {f: (mapping or {}).get(f, f) for f in (*required, *optional)}
    for name in source:
        if mapping and name in mapping and source[name] not in header:
            issues.append(Issue(file, 1, name, "the file has no column with the name given for this field", "Write the name as it stands in the header"))
        elif name in required and source[name] not in header:
            issues.append(Issue(file, 1, name, "the column is missing", "Add it, or map one of your columns to it"))
    if len(lines) - 1 > max_rows:
        issues.append(Issue(file, None, None, f"{len(lines) - 1:,} rows, over the limit of {max_rows:,}", "Narrow the study"))
    if len(lines) == 1:
        issues.append(Issue(file, None, None, "there are no rows under the header", "Add at least one row"))
    if issues:
        return None, issues
    where = {name: header.index(column) for name, column in source.items() if column in header}
    rows = []
    for line, cells in lines[1:]:
        if len(cells) != len(header):
            issues.append(Issue(file, line, None, f"{len(cells)} cells under {len(header)} columns", "Quote cells that contain commas"))
            continue
        rows.append(Row(line, {name: cells[i] or None for name, i in where.items()}))
    used = set(where.values())
    return Table(tuple(where), tuple(h for i, h in enumerate(header) if i not in used), rows), issues


def text_id(row: Row, field: str, file: str, seen: dict[str, int], issues: list[Issue]) -> str | None:
    """A required ID, kept exactly as typed (letter case and leading zeros), that no earlier row used."""
    value = row.cells.get(field)
    if value is None:
        issues.append(Issue(file, row.line, field, "the ID is blank", "Give the row an ID"))
    elif len(value) > 64 or any(ord(c) < 32 for c in value):
        issues.append(Issue(file, row.line, field, "the ID is longer than 64 characters or has control characters", "Use a shorter ID"))
    elif value in seen:
        issues.append(Issue(file, row.line, field, f"the ID is already used on line {seen[value]}", "Make every ID unique"))
    else:
        seen[value] = row.line
        return value
    return None


def number(row: Row, field: str, file: str, issues: list[Issue], *, positive: bool = False, optional: bool = False) -> float | None:
    """A plain decimal number. A blank is only fine where the field is optional; it never becomes zero."""
    text = row.cells.get(field)
    if text is None:
        if not optional:
            issues.append(Issue(file, row.line, field, "the number is missing", "Fill it in; a blank is not read as zero"))
        return None
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0 or (positive and value == 0) or "_" in text:
        kind = "greater than zero" if positive else "zero or more"
        issues.append(Issue(file, row.line, field, f"this is not a number {kind}", "Write it without commas or units, for example 1250.5"))
        return None
    return value


def choice(row: Row, field: str, file: str, issues: list[Issue], allowed: Sequence[str], default: str | None = None) -> str | None:
    value = row.cells.get(field)
    if value is None and default is not None:
        return default
    if value is None or value.casefold() not in allowed:
        issues.append(Issue(file, row.line, field, "the value is missing or not allowed", f"Use one of: {', '.join(allowed)}"))
        return None
    return value.casefold()


def location(row: Row, file: str, issues: list[Issue]) -> dict[str, Any] | None:
    """The row's one location: district, hub code, coordinates or place name. None or two of them is an error."""
    c = {k: row.cells.get(k) for k in LOCATION_FIELDS}
    kinds = []
    if c["district"] or c["district_code"]:
        kinds.append("district")
    if c["hub_type"] or c["hub_code"]:
        kinds.append("hub")
    if c["latitude"] or c["longitude"]:
        kinds.append("coordinate")
    if c["place"]:
        kinds.append("place")
    remedy = "Give exactly one of: state and district; hub_type and hub_code; latitude and longitude; place"
    if len(kinds) != 1:
        issues.append(Issue(file, row.line, "location", "no location" if not kinds else "more than one kind of location", remedy))
        return None
    kind = kinds[0]
    if kind == "district":
        out: dict[str, Any] = {"type": "district", "district": c["district"], "state": c["state"]}
        if c["district_code"]:
            if not c["district_code"].isdecimal():
                issues.append(Issue(file, row.line, "district_code", "the LGD code is not a whole number", "Check the code"))
                return None
            out["district_code"] = int(c["district_code"])
        return {k: v for k, v in out.items() if v is not None}
    if kind == "place":
        return {k: v for k, v in (("type", "place"), ("query", c["place"]), ("state", c["state"])) if v is not None}
    pair = ("hub_type", "hub_code") if kind == "hub" else ("latitude", "longitude")
    if not (c[pair[0]] and c[pair[1]]):
        issues.append(Issue(file, row.line, pair[0] if not c[pair[0]] else pair[1], "half of the location is missing", remedy))
        return None
    if kind == "hub":
        return {"type": "hub", "hub_type": c["hub_type"].casefold(), "code": c["hub_code"]}
    try:
        latitude, longitude = float(c["latitude"]), float(c["longitude"])
    except ValueError:
        latitude = longitude = math.nan
    if not (6.0 <= latitude <= 38.0 and 68.0 <= longitude <= 98.0):
        swapped = 6.0 <= longitude <= 38.0 and 68.0 <= latitude <= 98.0
        issues.append(Issue(file, row.line, "latitude", "latitude and longitude look swapped" if swapped else "the point is not in India",
                            "Use WGS84 decimal degrees, latitude first"))
        return None
    return {"type": "coordinate", "latitude": latitude, "longitude": longitude}
