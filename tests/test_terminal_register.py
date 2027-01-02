"""The register of freight terminals: every proposed place stays, later documents add to it, and nothing is claimed that no document says."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import shutil
from types import SimpleNamespace

import pandas as pd
import pytest

from scripts.audit.audit_all import _terminal_register_problems
from scripts.clean.terminal_register import correction_problems
from scripts.errors import DataIntegrityError
from scripts.fetch.build_terminal_register import EVIDENCE, FACILITIES, Register
from server.services.planning import evidence

DATA = Path(__file__).resolve().parents[1] / "data"


def _read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


@pytest.fixture()
def folder(tmp_path):
    """A data folder with what the builder reads."""
    for rel in ("rail/freight_terminals.csv", "rail/railway_stations.csv", FACILITIES, EVIDENCE, "administrative/india_districts_lgd.parquet"):
        (tmp_path / rel).parent.mkdir(exist_ok=True)
        shutil.copyfile(DATA / rel, tmp_path / rel)
    return tmp_path


def _build(folder: Path) -> None:
    Register(folder).build().write(folder)


def _say(folder: Path, **row: str) -> str:
    """Add one statement by hand, run the builder, and give the statement's ID."""
    said = _read(folder / EVIDENCE)
    new = {**dict.fromkeys(said.columns, ""), "facility_id": "GCT-0001", "kind": "status", "observed_on": "2026-12-01", "evidence": "By hand.",
           "document_url": "https://example.org/list", "checked": "2026-12-30", **row}
    pd.concat([said, pd.DataFrame([new])]).to_csv(folder / EVIDENCE, index=False)
    _build(folder)
    return (set(_read(folder / EVIDENCE)["statement_id"]) - set(said["statement_id"])).pop()


def _first(folder: Path) -> evidence.Terminal:
    return evidence.terminals(SimpleNamespace(data_dir=folder))["GCT-0001"]


def test_every_proposed_terminal_is_kept_as_it_was():
    roster, register = _read(DATA / "rail" / "freight_terminals.csv"), _read(DATA / FACILITIES)
    kept = register[register["roster_name"] != ""].set_index("roster_name")
    assert sorted(kept.index) == sorted(roster["name"]) and len(roster) == 84
    columns = ["state", "latitude", "longitude", "coord_precision"]
    assert (kept.loc[roster["name"], columns].to_numpy() == roster[columns].to_numpy()).all()


def test_the_committed_register_is_what_the_builder_makes_and_passes_the_audit(folder):
    before = [(folder / name).read_bytes() for name in (FACILITIES, EVIDENCE)]
    _build(folder)
    assert [(folder / name).read_bytes() for name in (FACILITIES, EVIDENCE)] == before      # a rerun changes nothing
    assert not _terminal_register_problems(folder)
    for name in (FACILITIES, EVIDENCE):
        (folder / name).unlink()
    _build(folder)
    assert [(folder / name).read_bytes() for name in (FACILITIES, EVIDENCE)] == before


def test_a_statement_and_a_terminal_added_by_hand_survive_a_rerun(folder):
    terminals, statements = _read(folder / FACILITIES), _read(folder / EVIDENCE)
    mine = {**dict.fromkeys(terminals.columns, ""), "facility_id": "GCT-0500", "name": "Hand-made", "state": "Goa"}
    closed = {**statements.iloc[0], "statement_id": "", "facility_id": "GCT-0001", "status": "closed", "observed_on": "2026-12-01", "document_url": "https://example.org/closed"}
    pd.concat([terminals.iloc[:-1], pd.DataFrame([mine])]).to_csv(folder / FACILITIES, index=False)
    pd.concat([statements[statements["facility_id"] != terminals.iloc[-1]["facility_id"]], pd.DataFrame([closed])]).to_csv(folder / EVIDENCE, index=False)
    _build(folder)
    now = _read(folder / FACILITIES).set_index("facility_id")
    assert now.loc["GCT-0500", "name"] == "Hand-made"
    assert now.loc["GCT-0501", "name"] == terminals.iloc[-1]["name"]                                # the next number, not one that is taken
    register = evidence.terminals(SimpleNamespace(data_dir=folder))
    assert register["GCT-0001"].status == "closed"
    assert register["GCT-0001"].serves("container", "Dahej Port", date(2026, 12, 30)) == ("excluded", "terminal listed as closed on 2026-12-01")


def test_a_correction_takes_the_place_of_the_statement_it_names(folder):
    last = int(_read(folder / EVIDENCE)["statement_id"].max().removeprefix("GCE-"))
    wrong = _say(folder, status="closed")
    assert wrong == f"GCE-{last + 1:04d}" and _first(folder).status == "closed"
    other = _say(folder, status="commissioned", document_url="https://example.org/other")
    assert _first(folder).status == "contradictory"                     # two documents of one date
    corrected = _say(folder, status="commissioned", replaces=wrong)
    assert corrected == f"GCE-{last + 3:04d}" and _first(folder).status == "commissioned"
    again = _say(folder, status="closed", replaces=corrected, observed_on="2026-12-15")         # a correction can be corrected
    assert _first(folder).status_note == "listed as closed on 2026-12-15"
    said = _read(folder / EVIDENCE).set_index("statement_id")
    assert said.loc[wrong, "status"] == "closed" and {wrong, other, again} <= set(said.index)     # what was wrong stays on record
    assert not _terminal_register_problems(folder)


def test_the_rules_for_corrections():
    def rows(*given):
        return [dict(zip(("statement_id", "facility_id", "document_url", "replaces"), row)) for row in given]
    first, second = ("GCE-0001", "GCT-0001", "a", None), ("GCE-0002", "GCT-0002", "b", None)
    for third, problem in [
            (("GCE-0003", "GCT-0001", "c", "GCE-0001"), None), (("GCE-0003", "GCT-0005", "b", "GCE-0002"), None),     # the same terminal, or the same document
            (("GCE-0003", "GCT-0005", "c", "GCE-0002"), "another terminal"), (("GCE-0003", "GCT-0001", "a", "GCE-0009"), "does not exist"),
            (("GCE-0004", "GCT-0001", "a", None), "taken out"), (("GCE-0002", "GCT-0001", "a", None), "one ID"), ((None, "GCT-0001", "a", None), "without an ID")]:
        found = [text for text, _ in correction_problems(rows(first, second, third))]
        assert (len(found) == 1 and problem in found[0]) if problem else not found, (third, found)
    twice = rows(first, ("GCE-0002", "GCT-0001", "a", "GCE-0001"), ("GCE-0003", "GCT-0001", "a", "GCE-0001"))
    assert [text for text, _ in correction_problems(twice)] == ["a statement is replaced twice; replace the newer one"]


def _terminal(status: str, *services: dict) -> evidence.Terminal:
    usual = {"observed_on": "2026-06-01", "valid_until": None, "cargo": "container", "handled": "yes", "direction": "loading", "access": "public",
             "destination": "Dahej Port", "document_url": "https://example.org/a"}
    return evidence.Terminal("GCT-0001", "T", None, "Goa", status, f"listed as {status} on 2026-06-01", None, tuple({**usual, **s} for s in services))


@pytest.mark.parametrize("status, services, answer, reason", [
    ("commissioned", [{}], "documented", "https://example.org/a (2026-06-01)"),
    ("commissioned", [{}, {"observed_on": "2026-09-01", "handled": "no"}], "excluded", "not handled"),             # the newest document decides
    ("commissioned", [{"handled": "no"}, {"observed_on": "2026-09-01"}], "documented", "2026-09-01"),
    ("commissioned", [{}, {"observed_on": "2026-09-01", "access": "restricted"}], "excluded", "own users"),
    ("commissioned", [{}, {"handled": "no"}], "gap", "disagree on this cargo"),
    ("commissioned", [{}, {"observed_on": "2026-09-01", "handled": "no", "destination": "Mundra Port"}], "documented", "2026-06-01"),        # refused elsewhere only
    ("commissioned", [{}, {"observed_on": "2026-09-01", "handled": "no", "direction": "unloading"}], "documented", "2026-06-01"),
    ("commissioned", [{"valid_until": "2026-07-01"}], "gap", "no public document covers"),
    ("commissioned", [{"cargo": "cement", "access": "restricted"}], "excluded", "own users"),                       # all it says: for its own users
    ("proposed", [{}], "gap", "listed as proposed on 2026-06-01; no public document says that it is open"),
    ("contradictory", [{}], "gap", "disagree on whether the terminal is open"), ("closed", [{}], "excluded", "closed")])
def test_which_service_is_documented(status, services, answer, reason):
    found = _terminal(status, *services).serves("Container", "dahej port", date(2026, 12, 30))
    assert found[0] == answer and reason in found[1], found


def test_a_station_outside_the_district_the_document_names_stops_the_build(folder):
    stations = _read(folder / "rail" / "railway_stations.csv")
    stations.loc[stations["station_code"] == "SOGR", ["latitude", "longitude"]] = ["20.27", "85.84"]      # Bhubaneswar, not Sambalpur
    stations.to_csv(folder / "rail" / "railway_stations.csv", index=False)
    (folder / FACILITIES).unlink()
    with pytest.raises(DataIntegrityError, match="SOGR"):
        _build(folder)


def test_what_the_documents_say_about_a_few_terminals():
    register = {(t.name, t.state): t for t in evidence.terminals(SimpleNamespace(data_dir=DATA)).values()}
    assert register["Krishnapatnam", "Andhra Pradesh"].status_note == "listed as commissioned on 2026-07-23"
    assert register["Tummalacheruvu", "Andhra Pradesh"].status_note == "commissioned on 2023-01-31"
    # Bhopal's nearest terminal: nothing newer than the proposal of 2023, and no list for Madhya Pradesh names terminals.
    assert register["Kalmeshwar", "Maharashtra"].status_note == "listed as proposed on 2023-03-23"
    assert register["Vadalapudi", "Andhra Pradesh"].status_note.endswith("not named in a list of open terminals of 2026-07-23")
    # A document that names a cargo but not the users or the destination does not make a service "documented".
    grain = register["Cinnamara", "Assam"]
    assert grain.serves("food grains", "Haldia Dock Complex", date(2026, 12, 30))[0] == "gap"
    assert not any(t.serves(cargo, "Dahej Port", date(2026, 12, 30))[0] == "documented" for t in register.values() for cargo in ("container", "cement"))


@pytest.mark.parametrize("change, problem", [
    ({"file": FACILITIES, "facility_id": "GCT-0002"}, "unique GCT-NNNN"), ({"file": FACILITIES, "district": "Atlantis"}, "district"),
    ({"file": FACILITIES, "latitude": ""}, "coordinate"), ({"file": FACILITIES, "name": "Naval Dockyard"}, "defence"),
    ({"file": FACILITIES, "source_url": ""}, "address"), ({"file": FACILITIES, "station_code": "NOPE"}, "station"),
    ({"file": EVIDENCE, "status": "open"}, "status"), ({"file": EVIDENCE, "observed_on": "23/03/2023"}, "date"),
    ({"file": EVIDENCE, "observed_on": "2030-01-01"}, "date"), ({"file": EVIDENCE, "kind": "service"}, "service"),
    ({"file": EVIDENCE, "document_url": "PIB"}, "address"), ({"file": EVIDENCE, "facility_id": "GCT-9999"}, "terminal"),
    ({"file": EVIDENCE, "statement_id": "GCE-0002"}, "one ID"), ({"file": EVIDENCE, "statement_id": "GCE-0999"}, "taken out"),
    ({"file": EVIDENCE, "statement_id": ""}, "without an ID"), ({"file": EVIDENCE, "replaces": "GCE-0002"}, "came later"),
])
def test_the_audit_finds_a_bad_row(folder, change, problem):
    change = dict(change)
    path = folder / change.pop("file")
    table = _read(path)
    for column, value in change.items():
        table.loc[0, column] = value
    table.to_csv(path, index=False)
    assert any(problem in p for p in _terminal_register_problems(folder)), _terminal_register_problems(folder)
