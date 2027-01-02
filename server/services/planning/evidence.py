"""What public documents say about a freight terminal: its status, and which services are on record.

A commissioning notice shows that a terminal opened. It does not show which cargo, customers or destinations it serves,
so rail stays "verify service" until a document covers those too.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import functools
from pathlib import Path

from scripts.clean.terminal_register import EVIDENCE, FACILITIES, read_register, terminal_status


@dataclass(frozen=True)
class Terminal:
    """One facility of the register with its dated observations, newest last."""
    facility_id: str
    name: str
    roster_name: str | None
    state: str
    status: str                       # one of STATUSES, or "contradictory"
    status_note: str = ""             # the status with its date, as the newest document gives it
    document_url: str | None = None
    services: tuple[dict, ...] = field(default=())

    def serves(self, cargo: str, destination: str, on: date) -> tuple[str, str]:
        """(``documented`` | ``gap`` | ``excluded``, reason) for loading this cargo here for this destination.

        The newest document decides: a later "not handled" or "own users only" ends what an earlier one offered. Only an
        open terminal is ``documented``, whatever a document says about the services of one that is planned.
        """
        if self.status == "closed":
            return "excluded", f"terminal {self.status_note or 'reported closed'}"
        if self.status == "contradictory":
            return "gap", "public documents of the same date disagree on whether the terminal is open"
        known = [s for s in self.services if (not s["valid_until"] or s["valid_until"] >= on.isoformat()) and s["direction"] != "unloading"
                 and not (_refuses(s) and s["destination"] and not _same(s["destination"], destination))]
        mine = [s for s in known if _same(s["cargo"], cargo)]
        against, offered = [s for s in mine if _refuses(s)], [s for s in mine if not _refuses(s)]
        refused, newest = _newest(against), _newest(offered)
        if refused > newest:
            said = {s["handled"] for s in against if s["observed_on"] == refused}
            return "excluded", "a public document says this cargo is not handled" if "no" in said else "a public document restricts the terminal to its own users"
        if refused and refused == newest:
            return "gap", "public documents of the same date disagree on this cargo"
        if known and not mine and all(s["access"] == "restricted" for s in known if s["observed_on"] == _newest(known)):
            return "excluded", "a public document restricts the terminal to its own users"
        full = [s for s in offered if s["observed_on"] > refused and s["direction"] in ("loading", "both") and s["access"] == "public" and _same(s["destination"], destination)]
        if full and self.status == "commissioned":
            best = max(full, key=lambda s: s["observed_on"])
            return "documented", f"{best['document_url']} ({best['observed_on']})"
        return "gap", (f"terminal {self.status_note}; " if self.status_note else "") + (
            "no public document says that it is open" if full else "no public document covers this cargo, access and destination")


def _refuses(service: dict) -> bool:
    return service["handled"] == "no" or service["access"] == "restricted"


def _newest(services: list[dict]) -> str:
    return max((s["observed_on"] for s in services), default="")


def _same(a: str | None, b: str | None) -> bool:
    return bool(a and b) and " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


@functools.lru_cache(maxsize=4)
def _load(data_dir: str, stamps: tuple[int, int]) -> dict[str, Terminal]:
    facilities, said = read_register(Path(data_dir))
    out = {}
    for f in facilities:
        rows = said.get(f["facility_id"], [])
        out[f["facility_id"]] = Terminal(f["facility_id"], f["name"], f["roster_name"], f["state"], *terminal_status(rows),
                                         tuple(r for r in rows if r["kind"] == "service"))
    return out


def terminals(store) -> dict[str, Terminal]:
    """The register by facility ID; empty when this data folder has none."""
    paths = [Path(store.data_dir) / rel for rel in (FACILITIES, EVIDENCE)]
    if not all(p.is_file() for p in paths):
        return {}
    return _load(str(store.data_dir), tuple(p.stat().st_mtime_ns for p in paths))


def by_roster_name(store) -> dict[str, Terminal]:
    """Register entries by the name the freight terminal roster (and so the travel table) uses."""
    return {t.roster_name: t for t in terminals(store).values() if t.roster_name}
