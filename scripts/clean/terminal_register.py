"""Read the freight terminal register: which terminals there are, and what the newest public document says about each.

The two files are made by scripts/fetch/build_terminal_register.py and described in docs/data_standards.md. A statement
is never edited or removed: a correction is a new row whose ``replaces`` holds the ID of the row that no longer counts.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
import csv
from pathlib import Path
import re

FACILITIES = "rail/terminal_facilities.csv"
EVIDENCE = "rail/terminal_evidence.csv"
STATUSES = ("proposed", "approved", "commissioned", "closed", "unknown")
TERMINAL_ID = re.compile(r"GCT-\d{4}")
STATEMENT_ID = re.compile(r"GCE-\d{4}")
Row = dict[str, str | None]


def read_register(data_dir: Path) -> tuple[list[Row], dict[str, list[Row]]] | None:
    """(terminals, the statements that count by terminal ID) with None for blanks; None when this data folder has no register."""
    paths = [Path(data_dir) / rel for rel in (FACILITIES, EVIDENCE)]
    if not all(p.is_file() for p in paths):
        return None
    tables = []
    for path in paths:
        with path.open(encoding="utf-8", newline="") as file:
            tables.append([{k: (v or "").strip() or None for k, v in row.items()} for row in csv.DictReader(file)])
    said, replaced = defaultdict(list), {row.get("replaces") for row in tables[1]} - {None}
    for row in tables[1]:
        if row.get("statement_id") not in replaced:
            said[row["facility_id"]].append(row)
    return tables[0], dict(said)


def correction_problems(statements: Iterable[Row]) -> list[tuple[str, str]]:
    """(problem, ID of the statement or terminal) where the rule for corrections is broken, for the builder and the audit.

    The IDs run from GCE-0001 without a gap, so a statement that was taken out shows. A correction names an earlier
    statement about the same terminal or from the same document, and no statement is replaced twice.
    """
    out, by_id, replaced = [], {}, set()
    for row in statements:
        own = row["statement_id"] or ""
        if not STATEMENT_ID.fullmatch(own):
            out.append(("a statement without an ID of the form GCE-NNNN (leave it blank and run the builder)", own or str(row["facility_id"])))
        elif own in by_id:
            out.append(("two statements with one ID", own))
        else:
            by_id[own] = row
    if missing := {f"GCE-{i:04d}" for i in range(1, max((int(i[4:]) for i in by_id), default=0) + 1)} - set(by_id):
        out.append(("a statement was taken out: its ID is missing", min(missing)))
    for own, row in by_id.items():
        old = row["replaces"]
        if not old:
            continue
        was = by_id.get(old)
        if was is None or old >= own:
            out.append(("replaces a statement that does not exist or came later", own))
        elif was["facility_id"] != row["facility_id"] and was["document_url"] != row["document_url"]:
            out.append(("replaces a statement about another terminal from another document", own))
        elif old in replaced:
            out.append(("a statement is replaced twice; replace the newer one", old))
        replaced.add(old)
    return out


def terminal_status(rows: list[Row]) -> tuple[str, str, str | None]:
    """(status, the status in words, document) from the newest document that states one.

    Two different ones of that date are ``contradictory``. An ``unknown`` row says that a later list, which could have
    named the terminal, does not.
    """
    rows = [r for r in rows if r["kind"] == "status"]
    stated = [r for r in rows if r["status"] != "unknown"]
    if not stated:
        return "unknown", "", None
    newest = max(r["observed_on"] for r in stated)
    latest = [r for r in stated if r["observed_on"] == newest]
    if len({r["status"] for r in latest}) > 1:
        return "contradictory", "", latest[0]["document_url"]
    status, since = latest[0]["status"], latest[0]["effective_date"]
    note = f"{status} on {since}" if since else f"listed as {status} on {newest}"
    unnamed = max((r["observed_on"] for r in rows if r["status"] == "unknown" and r["observed_on"] > newest), default=None)
    return status, note + (f" and not named in a list of open terminals of {unnamed}" if unnamed else ""), latest[0]["document_url"]
