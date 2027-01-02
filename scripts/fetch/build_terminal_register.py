"""Build the register of freight terminals and the dated statements of public documents about them.

    data/rail/terminal_facilities.csv   one row per terminal, with an ID that never changes
    data/rail/terminal_evidence.csv     one row per dated statement: a status, or a service (cargo, direction, access)

freight_terminals.csv lists 84 places where Gati Shakti Cargo Terminals (GCTs) were proposed in March 2023. Later
documents name terminals that have opened, most of them elsewhere. The register keeps every place of that list and adds
the terminals named since. A commissioning notice shows that a terminal opened; it does not show whom it serves.

Rules:
- A row that is already in a file stays as it is. New terminals and statements get the next ID, so what was added by hand
  survives a rerun, and an ID is never given twice. To add a statement, append a row with a blank ``statement_id``.
- A statement is corrected by a new row with the ID of the old one in ``replaces``. The old row stays and no longer counts.
- A place in a later document is linked to a station of railway_stations.csv only when the document's district is the
  district that contains the station or, where the document gives just the state, when a station of that state has exactly
  that name. Everything else stays text, with the reason in ``note``. The stations of the 84 places of 2023 are those
  matched in freight_terminals.csv.
- A new terminal has no coordinate until a document or a map shows the terminal itself: a serving station is not it.

Usage: python -m scripts.fetch.build_terminal_register [--out-dir DIR]
"""
from __future__ import annotations

import argparse
from itertools import count
from pathlib import Path

import geopandas as gpd
import pandas as pd

from scripts.clean.standardize import DATA_DIR
from scripts.clean.terminal_register import EVIDENCE, FACILITIES, correction_problems
from scripts.errors import DataIntegrityError

CHECKED = "2026-12-30"                    # when the documents below were read, unless a statement says otherwise
FACILITY_COLUMNS = ["facility_id", "name", "facility_type", "serving_station", "station_code", "state", "district", "district_code", "latitude",
                    "longitude", "coord_precision", "roster_name", "source_url", "vintage", "note"]
EVIDENCE_COLUMNS = ["statement_id", "replaces", "facility_id", "kind", "status", "effective_date", "observed_on", "cargo", "handled", "direction", "access", "destination",
                    "valid_until", "document_url", "evidence", "checked"]
PENDING = "coordinate pending"

# (date, address) of each document
PROPOSALS = ("2023-03-23", "https://www.pib.gov.in/PressReleasePage.aspx?PRID=1910049")     # PIB: annexure of locations identified for GCTs
EXPLAINER = ("2026-01-13", "https://static.pib.gov.in/WriteReadData/specificdocs/documents/2026/jan/doc2026113755701.pdf")    # PIB explainer on GCTs
STATE_LISTS = ("2026-07-23", "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2288380")   # PIB: GCTs commissioned in four states, by name
CORRIDOR = ("2026-07-28", "https://www.psuconnect.in/psu-news/dfccil-lists-commissioned-gati-shakti-cargo-terminals-across-seven-locations")
OPENINGS = ("2026-09-15", "https://www.pib.gov.in/PressReleasePage.aspx?PRID=2310608")      # PIB: five GCTs in Gujarat

# STATE_LISTS: (number, place as printed, district as printed, name in freight_terminals.csv, station code)
COMMISSIONED = {
    "Andhra Pradesh": [(1, "Nakanadooddi", "Nakanadooddi", None, None), (2, "Tummalacheruvu", "Guntur", None, "TMLU"),
                       (3, "Krishnapatnam", "Nellore", "Krishnapatnam", None), (4, "Jaggayyapet", "Krishna", "Jaggayyapet", None),
                       (5, "Sanjamala", "Nandyal", None, "SJMA")],
    "Rajasthan": [(1, "Kairla", "Pali", None, "KAI"), (2, "Marwar Mundawa", "Nagaur", None, "MDW"), (3, "Khemli", "Udaipur", None, "KLH"),
                  (4, "Bhupal Sagar", "Chittorgarh", None, "BSJ"), (5, "Sonu", "Jaisalmer", None, "SONU"), (6, "Hanwant", "Jodhpur", None, "HWT"),
                  (7, "Sundlak", "Baran", None, "SDLK"), (8, "Mandalgarh", "Bhilwara", None, "MLGH"), (9, "New Saradhana", "Ajmer", None, None),
                  (10, "Hirnoda", "Jaipur", None, "HDA")],
    "Odisha": [(1, "Paradeep", "Jagatsinghapur", "Paradeep", None), (2, "Paradeep", "Jagatsinghapur", None, "PRDP"),
               (3, "Between Kechobahal-Laikera", "Jharsuguda", None, None), (4, "Jajpur keonjhar Road", "Jajpur", "Jaipur Keonjhar Road", None),
               (5, "Brajrajnagar", "Jharsuguda", None, "BRJN"), (6, "Machapar", "Cuttack", "Machhapur", None), (7, "Barpali Road", "Sundargarh", None, None),
               (8, "Sogra", "Sambalpur", None, "SOGR"), (9, "Brundamal", "Jharsuguda", None, "BXQ"), (10, "Jakhpura", "Jajpur", None, "JKPR"),
               (11, "Bondamunda Jn.", "Sundargarh", None, "BNDM"), (12, "Paradeep", "Jagatsinghpur", None, "PRDP")],
    "Bihar": [(1, "Barauni-Garhara", "Begusarai", None, None), (2, "Khudiram Bose Pusa", "Samastipur", "Khudiram Bose Pusa", None),
              (3, "Jogiyara", "Darbhanga", None, "JGA"), (4, "Pashraha", "Khagaria", "Pasraha", None), (5, "Chausa", "Buxar", None, "CSA")],
}
# CORRIDOR: (place, district, state)
ON_CORRIDOR = [("New Daudkhan", "Aligarh", "Uttar Pradesh"), ("New Sanjali", "Bharuch", "Gujarat"), ("New Saradhana", "Ajmer", "Rajasthan"),
               ("New Bhaupur", "Kanpur Dehat", "Uttar Pradesh"), ("New Gothangam", "Surat", "Gujarat"), ("New Gulaothi", "Bulandshahr", "Uttar Pradesh"),
               ("New Rewari", "Rewari", "Haryana")]
# OPENINGS: (place, district as printed, station code, status, when it took effect, what the release says)
IN_GUJARAT = [("Shivlakha", "Kachchh", None, "commissioned", "2026-09-15", "Inaugurated by the railway minister on 15 September 2026."),
              ("Bhimasar", "Kachchh", None, "commissioned", "", "Dedicated to the nation by the railway minister on 15 September 2026."),
              ("Devaliya", "Morbi", "DVY", "commissioned", "", "Dedicated to the nation by the railway minister on 15 September 2026."),
              ("Chandisar", "Banaskantha", "CDS", "commissioned", "", "Dedicated to the nation by the railway minister on 15 September 2026."),
              ("Linch", "Mahesana", "LCH", "approved", "", "The railway minister laid the foundation stone on 15 September 2026.")]
# Districts as the boundary layer spells them. Tummalacheruvu is in Palnadu, which was cut from Guntur in 2022.
DISTRICT = {"Nellore": "Sri Potti Sriramulu Nellore", "Chittorgarh": "Chittaurgarh", "Jagatsinghapur": "Jagatsinghpur", "Jajpur": "Jajapur",
            "Banaskantha": "Banas Kantha"}
LATER_DISTRICT = {"Tummalacheruvu": "Palnadu"}
NOTES = {
    "Nakanadooddi": "The document prints the place name as the district. The station register has Nakkanadoddi (NKDO, Ananthapuramu); not confirmed to be the same place.",
    "Marwar Mundawa": "The station register spells it Marwar Mundwa.", "Jakhpura": "The station register spells it Jakhapura Junction.",
    "Bhupal Sagar": "The station register spells it Bhupalsagar.", "Sonu": "The station register spells it Sanu.",
    "Brajrajnagar": "The station register spells it Brajarajnagar.", "Jogiyara": "The station register spells it Jogiara.",
    "New Saradhana": "On a Dedicated Freight Corridor. The station register has Saradhna (SDH); not confirmed to be the same place.",
    "Chayagaon": "The document gives only the state. The station register has Chaygaon (CGON, Kamrup Rural), spelt differently.",
    "Barpali Road": "Not Barpali station (BRPL), which is in Bargarh district.", "Barauni-Garhara": "Two stations are named: Barauni (BJU) and Garhara (GHX).",
    "Between Kechobahal-Laikera": "Between two stations: Kechobahal (KOBL) and Laikera.", "Shivlakha": "The station register has no station of this name.",
    "Bhimasar": "Two places of the district have a station of this name, near Anjar (BMSB) and near Rapar (BMSR, BUBR); the document does not say which."}


class Register:
    def __init__(self, data_dir: Path):
        rail = data_dir / "rail"
        self.roster = _read(rail / "freight_terminals.csv")
        self.facilities = _read(data_dir / FACILITIES, FACILITY_COLUMNS)
        self.evidence = _read(data_dir / EVIDENCE, EVIDENCE_COLUMNS)
        self.districts = gpd.read_parquet(data_dir / "administrative" / "india_districts_lgd.parquet")[["state", "district", "district_code", "geometry"]]
        self.stations = _read(rail / "railway_stations.csv").set_index("station_code")
        recoded = self.stations[self.stations["former_station_code"] != ""]
        self.current_code = dict(zip(recoded["former_station_code"], recoded.index))      # the 2023 list has a few codes that changed since

    # ---- facilities

    def _district_at(self, latitude: str, longitude: str, state: str) -> tuple[str, str]:
        point = gpd.points_from_xy([float(longitude)], [float(latitude)])[0]
        inside = self.districts[self.districts.contains(point) & (self.districts["state"] == state)]
        if len(inside) != 1:
            raise DataIntegrityError(f"a terminal of {state} lies in {len(inside)} districts of that state")
        return _named(inside.iloc[0])

    def _district_called(self, printed: str, state: str) -> tuple[str, str]:
        """The current district a document names; blank when no district of the state has that name."""
        name = DISTRICT.get(printed, printed)
        found = self.districts[(self.districts["state"] == state) & (self.districts["district"].str.casefold() == name.casefold())]
        return _named(found.iloc[0]) if len(found) else ("", "")

    def add(self, key: tuple[str, str], **row: str) -> str:
        """The ID of a terminal, by the name and state it has in the register. A new terminal gets the next one."""
        known = self.facilities[(self.facilities["name"] == key[0]) & (self.facilities["state"] == key[1])]
        if len(known):
            return known.iloc[0]["facility_id"]
        last = max((int(i.removeprefix("GCT-")) for i in self.facilities["facility_id"]), default=0)
        row = {**dict.fromkeys(FACILITY_COLUMNS, ""), "facility_id": f"GCT-{last + 1:04d}", "name": key[0], "facility_type": "gct", "state": key[1], **row}
        self.facilities = pd.concat([self.facilities, pd.DataFrame([row])], ignore_index=True)
        return row["facility_id"]

    def from_roster(self, name: str, state: str) -> str:
        r = self.roster[(self.roster["name"] == name) & (self.roster["state"] == state)]
        if len(r) != 1:
            raise DataIntegrityError(f"freight_terminals.csv has {len(r)} rows for {name}, {state}")
        r = r.iloc[0]
        district, code = self._district_at(r["latitude"], r["longitude"], state)
        station = r["matched_station_code"]
        station = station if station in self.stations.index else self.current_code.get(station, "")
        return self.add((name, state), serving_station=name, station_code=station, district=district, district_code=code,
                        latitude=r["latitude"], longitude=r["longitude"], coord_precision=r["coord_precision"], roster_name=name,
                        source_url=PROPOSALS[1], vintage=PROPOSALS[0])

    def named(self, name: str, state: str, document: tuple[str, str], *, place: str | None = None, printed: str = "", station: str | None = None,
              note: str = "") -> str:
        """A terminal that a later document names."""
        place = place or name
        district = self._district_called(LATER_DISTRICT.get(place, printed), state) if printed else ("", "")
        if station:
            s = self.stations.loc[station]
            around = self._district_at(s["latitude"], s["longitude"], state)
            if printed and around != district:
                raise DataIntegrityError(f"station {station} is not in the district the document names for {name}")
            district = around
        return self.add((name, state), serving_station=place, station_code=station or "", district=district[0], district_code=district[1],
                        coord_precision="pending", source_url=document[1], vintage=document[0], note=" ".join(x for x in (note, f"{PENDING}.") if x))

    # ---- evidence

    def say(self, facility_id: str, document: tuple[str, str], evidence: str, **row: str) -> None:
        """Add a statement unless the register has it already."""
        row = {**dict.fromkeys(EVIDENCE_COLUMNS, ""), "facility_id": facility_id, "observed_on": document[0], "document_url": document[1],
               "evidence": evidence, "checked": CHECKED, **row}
        same = (self.evidence[["facility_id", "kind", "document_url", "cargo"]] == [row["facility_id"], row["kind"], row["document_url"], row["cargo"]]).all(axis=1)
        if not same.any():
            self.evidence = pd.concat([self.evidence, pd.DataFrame([row])], ignore_index=True)

    # ---- everything

    def build(self) -> "Register":
        listed: set[str] = set()
        ids = {(r["name"], r["state"]): self.from_roster(r["name"], r["state"]) for _, r in self.roster.iterrows()}
        for facility in ids.values():
            self.say(facility, PROPOSALS, "In the list of locations identified for GCTs (tentative data).", kind="status", status="proposed")
        for state, rows in COMMISSIONED.items():
            paradeep = sum(place == "Paradeep" for _, place, *_ in rows)
            for number, place, district, roster_name, station in rows:
                text = f"No. {number} of the GCTs commissioned in {state}: {place}, district {district}."
                if roster_name:
                    facility = ids[roster_name, state]
                    if place == "Paradeep":
                        text += f" The list names Paradeep {paradeep} times and does not say which of them the 2023 proposal became."
                else:
                    name = place if place != "Paradeep" else f"Paradeep (no. {number} of the 2026 list)"
                    facility = self.named(name, state, STATE_LISTS, place=place, printed=district, station=station, note=NOTES.get(place, ""))
                since = "2023-01-31" if place == "Tummalacheruvu" else ""
                if since:
                    text += " The release says that it was commissioned on 31.01.2023 and handled 1.214 MT in 2025-26, and places it in Palnadu district."
                self.say(facility, STATE_LISTS, text, kind="status", status="commissioned", effective_date=since)
                listed.add(facility)
        for (name, state), facility in ids.items():
            if state in COMMISSIONED and facility not in listed:
                self.say(facility, STATE_LISTS, f"The list of the {len(COMMISSIONED[state])} GCTs commissioned in {state} does not name it.", kind="status", status="unknown")
        for place, district, state in ON_CORRIDOR:
            facility = self.named(place, state, CORRIDOR, printed=district, note="On a Dedicated Freight Corridor, whose stations the station register does not have.")
            self.say(facility, CORRIDOR, f"News report of a DFCCIL statement that lists it among commissioned GCTs: {place}, {district} ({state}).",
                     kind="status", status="commissioned")
        self._explainer(ids)
        for place, district, station, status, since, text in IN_GUJARAT:
            facility = self.named(place, "Gujarat", OPENINGS, printed=district, station=station, note=NOTES.get(place, ""))
            self.say(facility, OPENINGS, text, kind="status", status=status, effective_date=since, checked="2027-01-02")
            if place == "Shivlakha":
                self.say(facility, OPENINGS, "The minister flagged off a train loaded with salt from Shivlakha to Mithapur. Who else may use the terminal is not said.",
                         kind="service", cargo="salt", handled="yes", direction="loading", destination="Mithapur", checked="2027-01-02")
        return self

    def _explainer(self, ids: dict[tuple[str, str], str]) -> None:
        plant = self.named("Manesar", "Haryana", EXPLAINER, place="Patli", station="PT", note="At the Maruti Suzuki plant in Manesar; 10 km rail link to Patli station.")
        self.say(plant, EXPLAINER, "Largest automobile GCT, at Maruti Suzuki's Manesar plant; can handle 4.5 lakh automobiles a year.", kind="status", status="commissioned")
        self.say(plant, EXPLAINER, "Automobile terminal at a car plant. Who else may use it is not said.", kind="service", cargo="automobiles", handled="yes")
        for place, station, cargoes, why in (
                ("Moinarband", "MRBD", ["petroleum products"], "Closely associated with petroleum and oil movement, particularly Indian Oil products."),
                ("Cinnamara", "CMA", ["food grains", "fertilizers"], "Linked to food grains and fertilizers through its Food Corporation of India siding.")):
            facility = self.named(place, "Assam", EXPLAINER, station=station)
            self.say(facility, EXPLAINER, "Named as a GCT that already works. For Moinarband and Cinnamara together the text lists coal, containers, food grains, fertilizers, "
                     "cement, petroleum products, automobiles and general cargo.", kind="status", status="commissioned")
            for cargo in cargoes:
                self.say(facility, EXPLAINER, why, kind="service", cargo=cargo, handled="yes")
        for place, station in (("Baihata", None), ("Jogighopa", None), ("Habaipur", "HWX"), ("Kendukona", "KDKN"), ("Basugaon", "BSGN"), ("Chayagaon", None)):
            facility = ids.get((place, "Assam")) or self.named(place, "Assam", EXPLAINER, station=station, note=NOTES.get(place, ""))
            self.say(facility, EXPLAINER, "One of six terminals under construction in Assam" + (", nearing completion." if place == "Baihata" else "."), kind="status", status="approved")

    def check(self) -> None:
        f, e = self.facilities, self.evidence
        if f["facility_id"].duplicated().any() or f.duplicated(["name", "state"]).any():
            raise DataIntegrityError("a terminal is in the register twice")
        if set(e["facility_id"]) - set(f["facility_id"]):
            raise DataIntegrityError("a statement belongs to no terminal of the register")
        if sorted(f.loc[f["roster_name"] != "", "roster_name"]) != sorted(self.roster["name"]):
            raise DataIntegrityError("a terminal of freight_terminals.csv is missing from the register")
        if problems := correction_problems(e.to_dict("records")):
            raise DataIntegrityError("; ".join(f"{problem}: {statement}" for problem, statement in problems))

    def write(self, data_dir: Path) -> None:
        order = self.evidence.sort_values(["facility_id", "kind", "observed_on"], ascending=[True, False, True], kind="stable")     # status before service
        following = count(1 + max((int(i.removeprefix("GCE-")) for i in order["statement_id"] if i), default=0))
        self.evidence = order.assign(statement_id=[i or f"GCE-{next(following):04d}" for i in order["statement_id"]])
        self.check()
        for rel, table in ((FACILITIES, self.facilities[FACILITY_COLUMNS]), (EVIDENCE, self.evidence[EVIDENCE_COLUMNS])):
            (data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            table.to_csv(data_dir / rel, index=False, lineterminator="\n")


def _read(path: Path, columns: list[str] | None = None) -> pd.DataFrame:
    if columns is not None and not path.is_file():
        return pd.DataFrame(columns=columns, dtype="object")
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _named(row: pd.Series) -> tuple[str, str]:
    return str(row["district"]), "" if pd.isna(row["district_code"]) else str(int(row["district_code"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--out-dir", type=Path, help="A data folder to write to instead")
    args = parser.parse_args()
    register = Register(args.data_dir).build()
    register.write(args.out_dir or args.data_dir)
    open_now = register.evidence[register.evidence["status"] == "commissioned"]["facility_id"].nunique()
    print(f"{len(register.facilities)} terminals, {len(register.evidence)} statements; {open_now} terminals named as commissioned")


if __name__ == "__main__":
    main()
