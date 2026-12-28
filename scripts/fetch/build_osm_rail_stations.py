"""Build the railway station register from OpenStreetMap without losing any station already in it.

OpenStreetMap (ODbL) gives current positions, names and new lines. It does not hold every station, and it holds
many without a code or mapped as an area, so the register is reconciled instead of replaced. Each station of the
baseline (the committed table) ends up in exactly one of these ways, recorded in ``match_method``:

    osm_code   an OSM station carries its code; the nearest one when OSM repeats the code
    osm_name   an OSM station without a code of its own, with the same name within 3 km
    recoded    Indian Railways changed the code (Aurangabad AWB -> CPSN): the same name within 3 km, or a pair
               in ``RENAMED``. The row has the new code, and ``former_station_code`` keeps the old one
    baseline   OSM has no such station, or has the code at an implausible place: the baseline row is kept

``osm_new`` marks stations that OSM adds. The build stops if a current or former code would disappear,
become ambiguous or point to a different row from its station.
OSM codes found far from a differently named baseline station are written to
docs/review/railway_station_code_conflicts.csv; the baseline position is kept for them.

States come from the Survey of India polygons. Metro, tram and monorail stations are left out. DSN and DHCA, the
two Maitree Express stations in Bangladesh, keep a blank state on purpose (AGENTS.md).

Usage:
    python scripts/fetch/scan_pbf_stations_and_hubs.py --stations-only
    python scripts/fetch/build_osm_rail_stations.py [--baseline <csv>]
"""
from __future__ import annotations

import argparse
import difflib
import pathlib
import re
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Geod

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
from standardize import DATA_DIR  # noqa: E402

SCAN_PARQUET = ROOT / "outputs" / "pbf_scan" / "osm_stations_raw.parquet"
STATES_PARQUET = DATA_DIR / "administrative" / "india_states_lgd.parquet"
CATEGORIES_CSV = DATA_DIR / "rail" / "station_categories.csv"
OUT_CSV = DATA_DIR / "rail" / "railway_stations.csv"
CONFLICTS_CSV = ROOT / "docs" / "review" / "railway_station_code_conflicts.csv"

GEOD = Geod(ellps="WGS84")
INTERNATIONAL = {"DSN", "DHCA"}
CODE_RE = re.compile(r"^[A-Z][A-Z0-9]{0,5}$")
METRO_RE = re.compile(r"\b(?:metro|monorail|tram|rrts|nmrc|dmrc|bmrc|cmrl|hmrl|kmrl|mmrc)\b", re.IGNORECASE)
NAME_KM, RECODE_KM, IMPLAUSIBLE_KM = 3.0, 0.5, 25.0
SAME_NAME = 0.75
# Words that do not tell two stations apart, and those that do (a cabin or yard is not the station beside it).
FILLER = {"jn", "junction", "railway", "station", "halt", "road", "rd", "h"}
OPERATING = re.compile(r"\b(?:cabin|yard|goods|block|outer|satellite|siding|[a-z]cab)\b|cabin$|cab$", re.IGNORECASE)
# Words that make two otherwise equal names different places (New X is usually a freight corridor station).
QUALIFIERS = {"new", "east", "west", "north", "south", "town", "city", "gy", "ng"}
# Stations renamed since 2016 whose old and new names differ: old code -> new code. Being close is not evidence
# enough (Hazrat Nizamuddin and the Sarai Kale Khan station are 470 m apart), so every other such pair stays separate.
RENAMED = {
    "MHOW": "DADN", "GR": "KLBG", "HBJ": "RKMP", "KCVL": "TVCN", "RBGJ": "SBDR", "EPR": "PBHD", "MGS": "DDU",
    "FHT": "DDDM", "SOH": "PDWA", "FD": "AYC", "ALD": "PRYJ", "AWB": "CPSN", "JHS": "VGLJ", "SFM": "SFMU",
    "BIH": "SHRN", "COI": "PCOI", "RAG": "YADD", "MUV": "BSBS",
}
COLUMNS = ["station_name", "station_code", "former_station_code", "zone", "division", "state", "source_state", "address",
           "latitude", "longitude", "osm_node_id", "match_method", "source_url"]


def read_table(path) -> pd.DataFrame:
    """Read text as text: "NA" is a possible code, not a missing value."""
    return pd.read_csv(path, keep_default_na=False, na_values=[""])


def km_to(lat, lon, lats, lons):
    lats, lons = np.asarray(lats, float), np.asarray(lons, float)
    return np.asarray(GEOD.inv(np.full(len(lats), lon), np.full(len(lats), lat), lons, lats)[2]) / 1000


def codes_in(*refs) -> list[str]:
    """Station codes in OSM ref tags, in order."""
    parts = re.split(r"[;,/\s]+", " ".join(str(r) for r in refs if r).upper())
    return list(dict.fromkeys(p for p in parts if CODE_RE.fullmatch(p)))


def similarity(a, b) -> float:
    """0 to 1; 0 when a qualifier such as New or West is in one name only."""
    words = [set(re.findall(r"[a-z]+", str(x).lower())) & QUALIFIERS for x in (a, b)]
    if words[0] != words[1]:
        return 0.0
    key = [" ".join(w for w in re.findall(r"[a-z]+", str(x).lower()) if w not in FILLER).replace(" ", "") for x in (a, b)]
    return difflib.SequenceMatcher(None, *key).ratio() if all(key) else 0.0


def load_osm(raw: pd.DataFrame, states: gpd.GeoDataFrame, known_codes: set[str]) -> pd.DataFrame:
    """Railway stations inside India, with their state and candidate codes."""
    text = raw.operator.fillna("") + " " + raw.network.fillna("")
    metro = raw.station_tag.isin(["subway", "light_rail", "monorail", "tram"]) | text.str.contains(METRO_RE)
    osm = raw[~metro].copy()
    osm["codes"] = [codes_in(a, b) for a, b in zip(osm.ref, osm.railway_ref)]
    # A public_transport=station without a railway tag is mostly a bus station: only a known code makes it a railway station.
    railway = osm.railway.isin(["station", "halt"]) | osm.codes.map(lambda c: bool(known_codes & set(c)))
    osm = osm[railway]
    points = gpd.GeoDataFrame(osm, geometry=gpd.points_from_xy(osm.longitude, osm.latitude), crs=4326)
    joined = gpd.sjoin(points, states[["state", "geometry"]], how="inner", predicate="within")
    joined = joined[~joined.index.duplicated()].drop(columns=["geometry", "index_right"])
    # Nodes and railway=station first: the usual representative point of a station.
    order = joined.assign(a=joined.railway.ne("station"), b=joined.osm_type.ne("node"))
    return joined.loc[order.sort_values(["a", "b", "osm_id"], kind="mergesort").index].reset_index(drop=True)


def reconcile(baseline: pd.DataFrame, osm: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(register, code conflicts). Every baseline station_code is in station_code or former_station_code of the register."""
    known = set(baseline.station_code)
    by_code: dict[str, list[int]] = {}
    for i, codes in enumerate(osm.codes):
        for code in codes:
            by_code.setdefault(code, []).append(i)
    lats, lons, names = osm.latitude.to_numpy(), osm.longitude.to_numpy(), osm.name.fillna("").tolist()
    used, rows, conflicts, waiting = set(), [], [], []

    def osm_row(i, code, method, old=None, former=None):
        used.add(i)
        o, get = osm.iloc[i], (old or {}).get
        name = o["name"] or get("station_name") or code
        return {"station_name": name, "station_code": code, "former_station_code": former, "zone": get("zone"),
                "division": get("division"), "state": o.state, "source_state": get("source_state"),
                "address": get("address"), "latitude": o.latitude, "longitude": o.longitude,
                "osm_node_id": o.osm_id, "match_method": method,
                "source_url": f"https://www.openstreetmap.org/{o.osm_type}/{o.osm_id}"}

    def kept(old):
        return {**old, "former_station_code": old.get("former_station_code"), "match_method": "baseline",
                "osm_node_id": old.get("osm_node_id"), "source_url": old.get("source_url")}

    # 1. Stations whose code is in OSM.
    for old in baseline.to_dict("records"):
        code = old["station_code"]
        hits = [i for i in by_code.get(code, []) if i not in used]
        if code in INTERNATIONAL:
            rows.append(kept(old))
            continue
        if not hits:
            waiting.append(old)
            continue
        km = km_to(old["latitude"], old["longitude"], lats[hits], lons[hits])
        best = int(np.argmin(km))
        # The same code far away is a mapping error unless the name agrees within the state.
        far = km[best] > IMPLAUSIBLE_KM
        if far and not (similarity(old["station_name"], names[hits[best]]) >= SAME_NAME and osm.state[hits[best]] == old["state"]):
            o = osm.iloc[hits[best]]
            conflicts.append({"station_code": code, "station_name": old["station_name"], "state": old["state"],
                              "osm_name": o["name"], "osm_state": o.state, "distance_km": round(float(km[best]), 1),
                              "source_url": f"https://www.openstreetmap.org/{o.osm_type}/{o.osm_id}"})
            used.update(hits)
            waiting.append(old)
            continue
        # A rebuild on its own output keeps how the station first came in.
        method = old.get("match_method") if old.get("match_method") in ("osm_new", "recoded") else "osm_code"
        rows.append(osm_row(hits[best], code, method, old, old.get("former_station_code")))
        used.update(hits)
    # 2. Stations whose code is not in OSM. Closest pairs first, so that a neighbour cannot take a station's match.
    pairs = []
    for n, old in enumerate(waiting):
        if OPERATING.search(old["station_name"]):
            continue
        km = km_to(old["latitude"], old["longitude"], lats, lons)
        for i in np.flatnonzero(km <= NAME_KM):
            if i in used or set(osm.codes[i]) & known:
                continue
            same = similarity(old["station_name"], names[i]) >= SAME_NAME
            renamed = RENAMED.get(old["station_code"]) in osm.codes[i] and km[i] <= RECODE_KM
            if same or renamed:
                pairs.append((not same, float(km[i]), n, int(i)))
    matched = set()
    for _, _, n, i in sorted(pairs):
        if n in matched or i in used:
            continue
        old, codes = waiting[n], osm.codes[i]
        matched.add(n)
        if codes:
            rows.append(osm_row(i, codes[0], "recoded", old, old["station_code"]))
            used.update(by_code[codes[0]])
        else:
            rows.append(osm_row(i, old["station_code"], "osm_name", old, old.get("former_station_code")))
    rows += [kept(old) for n, old in enumerate(waiting) if n not in matched]
    # 3. Stations OSM adds: a code nobody has.
    have = {r["station_code"] for r in rows} | {r["former_station_code"] for r in rows if isinstance(r["former_station_code"], str)}
    for i, codes in enumerate(osm.codes):
        if i not in used and codes and codes[0] not in have:
            rows.append(osm_row(i, codes[0], "osm_new"))
            have.add(codes[0])
    return pd.DataFrame(rows), pd.DataFrame(conflicts, columns=["station_code", "station_name", "state", "osm_name", "osm_state",
                                                                "distance_km", "source_url"])


def separate_shared_points(table: pd.DataFrame) -> pd.DataFrame:
    """Two codes at one OSM point: a station OSM adds gives way to the one already registered."""
    order = table.assign(new=table.match_method.eq("osm_new")).sort_values("new", kind="mergesort")
    shared = order.duplicated(["latitude", "longitude"])
    return table.drop(index=order.index[shared & order.new])


def check_nothing_lost(baseline: pd.DataFrame, table: pd.DataFrame) -> None:
    # The next rebuild starts with this register, including previously retired codes.
    owners = {}
    for row, station in enumerate(table.itertuples(index=False)):
        for code in (station.station_code, station.former_station_code):
            if pd.isna(code):
                continue
            if code in owners:
                raise ValueError(f"Duplicate station code or alias: {code}")
            owners[code] = row
    expected = set(baseline.station_code)
    if "former_station_code" in baseline:
        expected.update(baseline.former_station_code.dropna())
    lost = expected - owners.keys()
    if lost:
        raise ValueError(f"{len(lost)} stations of the baseline are missing: {', '.join(sorted(lost)[:20])}")
    if len({owners[code] for code in baseline.station_code}) != len(baseline):
        raise ValueError("Two baseline stations would be merged")
    if "former_station_code" in baseline:
        for code, alias in zip(baseline.station_code, baseline.former_station_code):
            if pd.notna(alias) and owners[alias] != owners[code]:
                raise ValueError(f"Former code {alias} no longer resolves to {code}")


def build_stations(baseline_path=OUT_CSV) -> pd.DataFrame:
    if not SCAN_PARQUET.is_file():
        raise FileNotFoundError(f"Run scripts/fetch/scan_pbf_stations_and_hubs.py --stations-only first: {SCAN_PARQUET}")
    baseline = read_table(baseline_path)
    baseline = baseline.astype(object).where(baseline.notna(), None)
    states = gpd.read_parquet(STATES_PARQUET, columns=["state", "geometry"])
    osm = load_osm(pd.read_parquet(SCAN_PARQUET), states, set(baseline.station_code))
    table, conflicts = reconcile(baseline, osm)
    table = separate_shared_points(table)

    roster = read_table(CATEGORIES_CSV).drop_duplicates("station_code").set_index("station_code")
    for column in ("zone", "division"):
        table[column] = table[column].where(table[column].notna(), table.station_code.map(roster[column]))
    table["source_state"] = table.source_state.where(table.source_state.notna(), table.state)
    table["address"] = table.address.where(table.address.notna(), table.station_name + ", " + table.state)
    table["osm_node_id"] = pd.to_numeric(table.osm_node_id).astype("Int64")
    table = table[COLUMNS].sort_values(["state", "station_code"], na_position="last", kind="mergesort").reset_index(drop=True)

    check_nothing_lost(baseline, table)
    if table.duplicated(["latitude", "longitude"]).any():
        raise ValueError("Duplicate station coordinates")
    table.to_csv(OUT_CSV, index=False, lineterminator="\n")
    # The twin is written from the CSV, so that both have the same types.
    pd.read_csv(OUT_CSV).to_parquet(OUT_CSV.with_suffix(".parquet"), index=False, compression="zstd")
    conflicts.sort_values("station_code").to_csv(CONFLICTS_CSV, index=False, lineterminator="\n")
    joined = roster.index.isin(set(table.station_code) | set(table.former_station_code.dropna())).mean()
    print(f"{len(baseline):,} baseline -> {len(table):,} stations {table.match_method.value_counts().to_dict()}; "
          f"{len(conflicts)} code conflicts; {joined:.1%} of the category roster found")
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=pathlib.Path, default=OUT_CSV, help="table whose stations must all survive")
    build_stations(parser.parse_args().baseline)
