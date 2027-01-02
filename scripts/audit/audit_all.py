"""Full data audit for GIS4Logistics.

Checks every committed dataset for completeness, counts, schema, geometry,
cross-layer consistency, and analysis reproducibility. Writes a markdown
report to docs/audit_report.md and exits non-zero on any FAIL.

Check severity:
- FAIL  : wrong/incomplete data — must be fixed before shipping
- WARN  : suspicious — documented justification required
- PASS  : clean

The Stage 4 outputs (travel times, freight costs, port hinterlands, catchments) are checked
by scripts/audit/stage4_checks.py, which this script runs.

Usage: python scripts/audit/audit_all.py [--fast] [--fail-on-warn]
"""
from __future__ import annotations

import argparse
import glob
import json
import pathlib
import sys
import traceback

import geopandas as gpd
import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "clean"))
# Direct `python scripts/audit/audit_all.py` runs need the repository root for `scripts.*` imports.
if str(pathlib.Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from standardize import DATA_DIR, REPO_ROOT, clean_state_name  # noqa: E402
from scripts.analyze.village_access_io import read_village_access  # noqa: E402
from scripts.audit.hub_places import LIMIT_KM, compare, corridor_problems  # noqa: E402
from scripts.clean.terminal_register import correction_problems  # noqa: E402
from scripts.fetch.build_industrial_estates import DEFENCE_PATTERN, estate_name_problem  # noqa: E402
from village_files import CODE_COLUMNS as VILLAGE_CODE_COLUMNS  # noqa: E402
from village_files import MISSING_MARKERS as VILLAGE_MISSING_MARKERS  # noqa: E402
from village_files import attribution as village_attribution, village_file, village_files  # noqa: E402

# ---------------------------------------------------------------- reference
# District counts per state/UT in the SoI ABDB layer (incl. 2024-25 formations:
# Arunachal Bichom/Keyi Panyor, Chhattisgarh 2025 batch incl. Khairagarh, Goa
# Kushavati; Maharashtra 36 — the source's Dhule sub-districts carried 598,
# Kerala's Alappuzha in the source's Census 2011 numbering, and were once
# dissolved into a duplicate "Malegaon" DHULE). Codes are now official LGD codes
# (scripts/clean/apply_lgd_codes.py). Documented gaps against the LGD directory:
# Ladakh predates the 2025 split (2 of 8); Delhi predates its 2025 reorganisation
# (11 coded + Shahdara and Nazul without LGD codes); J&K = 20 coded + Mirpur and Muzaffarabad (no LGD code).
EXPECTED_DISTRICTS = {
    "Andhra Pradesh": 26, "Arunachal Pradesh": 27, "Assam": 35, "Bihar": 38,
    "Chhattisgarh": 33, "Goa": 3, "Gujarat": 33, "Haryana": 22,
    "Himachal Pradesh": 12, "Jharkhand": 24, "Karnataka": 31,
    "Kerala": 14, "Madhya Pradesh": 55, "Maharashtra": 36, "Manipur": 16,
    "Meghalaya": 12, "Mizoram": 11, "Nagaland": 16, "Odisha": 30,
    "Punjab": 23, "Rajasthan": 41, "Sikkim": 6, "Tamil Nadu": 38,
    "Telangana": 33, "Tripura": 8, "Uttar Pradesh": 75, "Uttarakhand": 13,
    "West Bengal": 23, "Andaman and Nicobar Islands": 3, "Chandigarh": 1,
    "Dadra and Nagar Haveli and Daman and Diu": 3, "Delhi": 12,
    "Jammu and Kashmir": 22, "Ladakh": 2, "Lakshadweep": 1, "Puducherry": 2,
}

# SoI's village portal publishes these 27; the other 9 come from SoI's own
# files on the National Water Data Portal (fetch_village_boundaries_nwdp.py)
NWDP_VILLAGE_STATES = [
    "Arunachal Pradesh", "Assam", "Himachal Pradesh", "Jammu and Kashmir", "Ladakh",
    "Manipur", "Meghalaya", "Mizoram", "Nagaland",
]
SOI_PUBLISHED_STATES = [
    "Andaman and Nicobar Islands", "Andhra Pradesh", "Bihar", "Chandigarh",
    "Chhattisgarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi",
    "Goa", "Gujarat", "Haryana", "Jharkhand", "Karnataka", "Kerala",
    "Lakshadweep", "Madhya Pradesh", "Maharashtra", "Odisha", "Puducherry",
    "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal",
]

# Census 2011 total villages (incl. uninhabited) — SOFT reference only:
# SoI revenue-village definitions differ from Census; tolerance is -25% / +30%
CENSUS_VILLAGES_2011 = {
    "Uttar Pradesh": 107276, "Madhya Pradesh": 55266, "Bihar": 45103,
    "Rajasthan": 44673, "Odisha": 51749, "Maharashtra": 43664,
    "West Bengal": 40852, "Jharkhand": 32616, "Karnataka": 30383,
    "Chhattisgarh": 20126, "Gujarat": 18283, "Tamil Nadu": 16317,
    "Punjab": 12618, "Haryana": 7356, "Uttarakhand": 16793,
    "Tripura": 870, "Sikkim": 452, "Andaman and Nicobar Islands": 550,
    "Goa": 384, "Chandigarh": 24, "Delhi": 112, "Puducherry": 140,
    "Lakshadweep": 26, "Dadra and Nagar Haveli and Daman and Diu": 106,
    # AP/Telangana excluded: no reliable post-split (2022 districts) baseline
}

# Documented genuine raw SoI ABDB cross-state numeric sub_district_code collisions
# (all three pair a Jammu & Kashmir sub-district with another state; 6479 pairs raw
# "6479" Khoie J&K with raw "06479" Keonjhar Sadar Odisha after leading-zero strip):
#   3606: Bari Pattan (J&K) / Khirkiya (MP)
#   6148: Ramkot (J&K) / Narwal (UP)
#   6479: Khoie (J&K) / Keonjhar Sadar (Odisha)
EXPECTED_SUBDISTRICT_CROSS_STATE_DUP_CODES = frozenset({"3606", "6148", "6479"})

RESULTS: list[dict] = []


def check(dataset: str, name: str, severity: str, ok: bool | None, detail: str = "") -> None:
    status = "PASS" if ok else ("FAIL" if severity == "FAIL" else "WARN")
    RESULTS.append({"dataset": dataset, "check": name, "status": status, "severity": severity, "detail": detail})
    print(f"  [{status}] {name}" + (f" — {detail}" if detail else ""))


# India's official political map (Survey of India) is the reference: these points
# must fall inside the named state (operator ruling 2026-11-14).
POLITICAL_MAP_POINTS = {
    "Aksai Chin": (79.0, 35.0, "ladakh"),
    "Gilgit": (74.31, 35.92, "ladakh"),
    "Muzaffarabad": (73.47, 34.37, "jammu and kashmir"),
    "Mirpur": (73.75, 33.15, "jammu and kashmir"),
    "Tawang": (91.86, 27.59, "arunachal pradesh"),
}


def _political_map_checks(dataset, states):
    from shapely.geometry import Point
    for place, (lon, lat, expected) in POLITICAL_MAP_POINTS.items():
        hits = states[states.geometry.contains(Point(lon, lat))]["state"].astype(str)
        found = [h.strip().lower().replace("&", "and") for h in hits]
        label = {"ladakh": "Ladakh", "jammu and kashmir": "Jammu and Kashmir",
                 "arunachal pradesh": "Arunachal Pradesh"}[expected]
        check(dataset, f"official map: {place} in {label}", "FAIL",
              found == [expected], ", ".join(hits) or "no state")


def audit_boundaries(source_root=DATA_DIR):
    print("\n== LGD boundaries (states/districts/subdistricts) ==")
    states = gpd.read_file(source_root / "administrative" / "india_states_lgd.geojson")
    check("states_lgd", "36 states/UTs", "FAIL", len(states) == 36, f"{len(states)}")
    check("states_lgd", "valid geometries", "FAIL", states.geometry.is_valid.all())
    check("states_lgd", "no null state names", "FAIL", states.state.notna().all())
    _political_map_checks("states_lgd", states)
    states_2011 = source_root / "administrative" / "india_states.geojson"
    if states_2011.exists():
        _political_map_checks("states_2011", gpd.read_file(states_2011))

    dist = gpd.read_file(source_root / "administrative" / "india_districts_lgd.geojson")
    check("districts_lgd", "valid geometries", "FAIL", dist.geometry.is_valid.all())
    check("districts_lgd", "no CR/LF in names", "FAIL",
          not dist.district.str.contains(r"[\r\n]", regex=True).any())
    counts = dist.groupby("state")["district"].count()
    mismatches = {s: (int(counts.get(s, 0)), exp)
                  for s, exp in EXPECTED_DISTRICTS.items()
                  if counts.get(s, 0) != exp}
    check("districts_lgd", "per-state counts == verified reference", "FAIL",
          not mismatches, str(mismatches) if mismatches else "all 36 match")
    jk = dist[dist.state == "Jammu and Kashmir"]
    check("districts_lgd", "J&K = 20 coded + Mirpur and Muzaffarabad (null code)", "FAIL",
          len(jk) == 22 and jk.district_code.isna().sum() == 2,
          f"{len(jk)} rows, {int(jk.district_code.isna().sum())} null-coded")

    sub = gpd.read_file(source_root / "administrative" / "india_subdistricts_lgd.gpkg")
    check("subdistricts_lgd", ">=6,500 features", "FAIL", len(sub) >= 6500, f"{len(sub)}")
    check("subdistricts_lgd", "valid geometries", "FAIL", sub.geometry.is_valid.all())
    check("subdistricts_lgd", "no CR/LF in names", "FAIL",
          not sub.sub_district.str.contains(r"[\r\n]", regex=True).any())
    # cross-layer: every sub-district-layer district_code must exist in districts
    sub_codes = set(zip(dist.state, dist.district_code.astype("Float64")))
    bad = [(s, c) for s, c in zip(sub.state, sub.district_code.astype("Float64"))
           if (s, c) not in sub_codes]
    check("subdistricts_lgd", "district codes join to districts layer", "FAIL",
          not bad, f"{len(bad)} orphans, e.g. {bad[:3]}" if bad else "")
    # Full ABDB sub_district_code strings preserve alphanumeric carveouts (e.g. 00285N001):
    # every state must have 0 within-state duplicates, and national cross-state duplicates
    # must be strictly limited to the documented raw ABDB collisions (null codes excluded).
    base = sub.dropna(subset=["sub_district_code"])
    base_codes = base["sub_district_code"].astype("string")
    within_dups = int(base.assign(_code=base_codes).duplicated(["state", "_code"], keep=False).sum())
    check("subdistricts_lgd", "no within-state duplicate sub_district_code", "FAIL",
          within_dups == 0, f"{within_dups} within-state dup rows")
    nat_dup_codes = set(base_codes[base_codes.duplicated(keep=False)].tolist())
    check("subdistricts_lgd", "national duplicate sub_district_code limited to documented raw ABDB collisions", "FAIL",
          nat_dup_codes == EXPECTED_SUBDISTRICT_CROSS_STATE_DUP_CODES,
          f"codes={sorted(nat_dup_codes)}")
    sub_pq_path = source_root / "administrative" / "india_subdistricts_lgd.parquet"
    if sub_pq_path.exists():
        sub_pq = pd.read_parquet(sub_pq_path, columns=["sub_district_code"])
        g_codes = sub["sub_district_code"].astype("string")
        p_codes = sub_pq["sub_district_code"].astype("string")
        codes_match = (
            len(sub_pq) == len(sub)
            and bool(((g_codes == p_codes) | (g_codes.isna() & p_codes.isna())).all())
        )
        check("subdistricts_lgd", "parquet sub_district_code matches gpkg", "FAIL",
              codes_match, f"gpkg={len(sub)}, parquet={len(sub_pq)}")

    # district_code is the official LGD code (lgd_districts.csv snapshot of
    # lgdirectory.gov.in); census2011_code is LGD's own Census 2011 code for it
    lgd = pd.read_csv(source_root / "administrative" / "lgd_districts.csv")
    official = {(s, c): (n, c11) for s, c, n, c11 in
                zip(lgd.state_code, lgd.district_code, lgd.district_name, lgd.census2011_code)}
    coded = dist.dropna(subset=["district_code"])
    wrong = [(st, d, c) for st, d, s, c in zip(coded.state, coded.district, coded.state_code, coded.district_code)
             if (int(s), int(c)) not in official]
    check("districts_lgd", "district_code is an official LGD code of the same state", "FAIL",
          not wrong, f"{len(wrong)} not in the LGD directory, e.g. {wrong[:3]}" if wrong else f"{len(coded)} coded")
    c11 = [(d, c, x) for d, s, c, x in zip(coded.district, coded.state_code, coded.district_code, coded.census2011_code)
           if (int(s), int(c)) in official and not (pd.isna(x) and pd.isna(official[(int(s), int(c))][1]))
           and x != official[(int(s), int(c))][1]]
    check("districts_lgd", "census2011_code matches the LGD directory", "FAIL", not c11, str(c11[:3]))
    check("districts_lgd", "LGD district codes unique nationally", "FAIL",
          not coded.district_code.duplicated().any())
    uncoded = sorted(dist[dist.district_code.isna()].district)
    check("districts_lgd", "only Nazul, Shahdara, Mirpur and Muzaffarabad lack an LGD code", "FAIL",
          uncoded == ["MIRPUR", "MUZAFFARABAD", "NAZUL", "SHAHDARA"], str(uncoded))


def _parquet_rows(path) -> int:
    import pyarrow.parquet as pq
    return pq.read_metadata(path).num_rows


def audit_villages(source_root=DATA_DIR):
    print("\n== SoI village files ==")
    files = village_files(source_root)
    expected_slugs = {s.lower().replace(" ", "_") for s in SOI_PUBLISHED_STATES + NWDP_VILLAGE_STATES}
    missing = expected_slugs - set(files)
    extra = set(files) - expected_slugs
    check("villages", "village files for all 36 states/UTs", "FAIL",
          not missing and not extra, f"missing={sorted(missing)} extra={sorted(extra)}")
    # NWDP files carry village-level Census 2011 population: state sums must
    # match the census table (J&K's 2011 total includes Ladakh)
    census = pd.read_csv(source_root / "demographic" / "census2011_district_key_indicators.csv")
    census_tot = census.groupby(census.state.str.lower()).Population.sum()
    pops = {}
    for st in NWDP_VILLAGE_STATES:
        f = village_file(st, source_root)
        if f.exists():
            pops[st] = pd.read_parquet(f, columns=["population_2011"]).population_2011.sum()
    pops["Jammu and Kashmir"] = pops.get("Jammu and Kashmir", 0) + pops.pop("Ladakh", 0)
    off = {st: (int(v), int(census_tot.get(st.lower(), 0))) for st, v in pops.items()
           if abs(v - census_tot.get(st.lower(), 0)) > 0.0005 * census_tot.get(st.lower(), 1)}
    check("villages", "NWDP village population sums == Census 2011 state totals (±0.05%)", "FAIL",
          len(pops) == 8 and not off, str(off) if off else f"{len(pops)} states (J&K incl. Ladakh)")

    dist = gpd.read_file(source_root / "administrative" / "india_districts_lgd.geojson")
    dist_counts = dist.groupby("state")["district"].count()

    for slug, f in files.items():
        g = gpd.read_parquet(f)
        state = clean_state_name(slug.replace("_", " "))
        has = {"village", "village_code", "district", "district_code",
               "sub_district", "sub_district_code"} <= set(g.columns)
        check("villages", f"{slug}: full schema", "FAIL", has,
              "" if has else f"missing { {'village','village_code','district','district_code','sub_district','sub_district_code'} - set(g.columns) }")
        check("villages", f"{slug}: village names present", "WARN",
              g["village"].notna().all() if "village" in g else False,
              f"{int(g['village'].isna().sum())} blank in SoI source" if "village" in g else "no col")
        check("villages", f"{slug}: geometries valid+non-empty", "FAIL",
              bool(g.geometry.is_valid.all()) and not g.geometry.is_empty.any())
        check("villages", f"{slug}: file names its source", "FAIL",
              "Survey of India" in village_attribution(f), village_attribution(f))
        _village_schema_check(slug, state, g, f)
        ref = CENSUS_VILLAGES_2011.get(state)
        if ref:
            ratio = len(g) / ref
            check("villages", f"{slug}: count vs census-2011 soft ref", "WARN",
                  0.75 <= ratio <= 1.3, f"{len(g)} vs {ref} (x{ratio:.2f})")
        # districts covered = current districts the villages fall in (the access
        # table's spatial assignment); source district names predate new districts
        access = source_root / "analysis" / f"{slug}_village_access.csv"
        if access.exists():
            nd = read_village_access(access, usecols=["district"]).district.nunique()
        else:
            nd = g.district.nunique() if "district" in g else 0
        exp = dist_counts.get(state)
        if exp:
            check("villages", f"{slug}: districts covered == districts layer", "WARN",
                  nd >= exp - 1, f"{nd}/{exp}")


def _village_schema_check(slug, state, frame, path):
    """One attribute schema for all 36 village files (scripts/clean/village_files.py):
    `state` is the file's LGD state spelling on every row, codes are text, and no
    text value has line breaks or repeated spaces."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    values = set(frame["state"].dropna()) if "state" in frame else set()
    ok = "state" in frame and frame["state"].notna().all() and values == {state}
    check("villages", f"{slug}: state column == '{state}' on every row", "FAIL", bool(ok),
          "no state column" if "state" not in frame else f"values {sorted(map(repr, values))[:4]}")
    schema = pq.read_schema(path)
    not_text = [c for c in VILLAGE_CODE_COLUMNS if c in schema.names
                and not (pa.types.is_string(schema.field(c).type) or pa.types.is_large_string(schema.field(c).type))]
    check("villages", f"{slug}: code columns are text", "FAIL", not not_text,
          ", ".join(not_text))
    text = [c for c in frame.columns if c != "geometry"
            and (frame[c].dtype == object or pd.api.types.is_string_dtype(frame[c]))]
    dirty = {c: int(frame[c].map(lambda v: isinstance(v, str) and v != " ".join(v.split())).sum()) for c in text}
    dirty = {c: n for c, n in dirty.items() if n}
    check("villages", f"{slug}: no line breaks or repeated spaces in text", "FAIL", not dirty, str(dirty))
    markers = {c: int(frame[c].map(lambda v: isinstance(v, str) and v.casefold() in VILLAGE_MISSING_MARKERS).sum())
               for c in text}
    markers = {c: n for c, n in markers.items() if n}
    check("villages", f"{slug}: no 'not available' markers stored as text (NA, Null, <Null>)", "FAIL",
          not markers, str(markers))


def _node_district_mismatches(table, source_root, districts=None):
    """Rows of a node file whose district/district_code differ from the LGD polygon
    containing the point (assign_node_districts.py), or that lie outside their state."""
    if "district_code" not in table.columns:
        return ["no district_code column"]
    lon = pd.to_numeric(table.longitude, errors="coerce")
    lat = pd.to_numeric(table.latitude, errors="coerce")
    bad_xy = table.index[lon.isna() | lat.isna()]
    if len(bad_xy):
        return [f"{table.loc[i, 'name']}: invalid coordinates" for i in bad_xy]
    if districts is None:
        districts = gpd.read_parquet(source_root / "administrative" / "india_districts_lgd.parquet",
                                     columns=["state", "district", "district_code", "geometry"])
    points = gpd.GeoDataFrame(table[["name", "state", "district", "district_code"]], crs=4326,
                              geometry=gpd.points_from_xy(lon, lat))
    hit = gpd.sjoin(points, districts.rename(columns={"state": "ps", "district": "pd_", "district_code": "pc"}),
                    predicate="within", how="left")
    hit = hit[~hit.index.duplicated(keep="first")]
    bad = []
    for r in hit.itertuples():
        code = "" if pd.isna(r.pc) else str(int(r.pc))
        if r.ps != r.state or r.pd_ != r.district or code != r.district_code:
            bad.append(f"{r.name}: {r.state}/{r.district}/{r.district_code} vs {r.ps}/{r.pd_}/{code}")
    return bad


def audit_analysis(source_root=DATA_DIR):
    artifact_root = source_root / "analysis"
    print("\n== analysis outputs ==")
    summaries = [f for f in glob.glob(str(artifact_root / "*_district_access_summary.csv"))
                 if "india_district" not in f]
    check("analysis", "36 state summaries", "FAIL", len(summaries) == 36, f"{len(summaries)}")

    roll = pd.read_csv(artifact_root / "india_district_access_summary.csv")
    check("analysis", "rollup has 36 states + 36 __STATE__ rows", "FAIL",
          roll.state.nunique() == 36 and (roll.district == "__STATE__").sum() == 36,
          f"{roll.state.nunique()} states, {(roll.district=='__STATE__').sum()} state rows")

    # per-state: village_access row count == source village file count
    for slug, vf in village_files(source_root).items():
        av = artifact_root / f"{slug}_village_access.csv"
        if not av.exists():
            check("analysis", f"{slug}: village access table exists", "FAIL", False)
            continue
        n_src = _parquet_rows(vf)
        n_out = len(read_village_access(av, usecols=["unit"]))
        check("analysis", f"{slug}: row count matches source", "FAIL",
              n_src == n_out, f"{n_out} vs {n_src}")

    # reproducibility: brute-force geodesic distance (WGS84 ellipsoid) from 40
    # sample villages per state, spanning ~8-28°N, to every station and port.
    # Access rows are written in village-file order (district names differ:
    # the access table carries the current LGD district).
    import pyproj
    geod = pyproj.Geod(ellps="WGS84")
    targets = {"rail_station": pd.read_csv(source_root / "rail" / "railway_stations.csv"),
               "port": pd.read_csv(source_root / "logistics_hubs" / "ports.csv")}
    for slug in ("haryana", "kerala", "andaman_and_nicobar_islands", "sikkim"):
        av = read_village_access(artifact_root / f"{slug}_village_access.csv",
                                 usecols=["dist_rail_station_km", "dist_port_km"])
        vill = gpd.read_parquet(village_file(slug, source_root), columns=["geometry"])
        sample = vill.geometry.representative_point().sample(40, random_state=42)
        for kind, fac in targets.items():
            fac = fac.dropna(subset=["latitude", "longitude"])
            n = len(fac)
            _, _, d = geod.inv(np.repeat(sample.x.values, n), np.repeat(sample.y.values, n),
                               np.tile(fac.longitude.values, len(sample)), np.tile(fac.latitude.values, len(sample)))
            recomputed = d.reshape(len(sample), n).min(axis=1) / 1000
            stored = av[f"dist_{kind}_km"].to_numpy()[sample.index.to_numpy()]
            delta = np.abs(recomputed - stored).max() if len(av) == len(vill) else np.inf
            check("analysis", f"geodesic distances match stored ({slug} {kind} sample)", "FAIL",
                  bool(delta <= 0.006), f"max delta {delta:.4f} km")

    audit_access_districts(source_root, artifact_root, roll)

    # national rollup arithmetic: state row villages == sum(district villages)
    bad = []
    for st_name, grp in roll.groupby("state"):
        s = grp[grp.district == "__STATE__"]
        if len(s) and s.villages.iloc[0] != grp[grp.district != "__STATE__"].villages.sum():
            bad.append(st_name)
    check("analysis", "state rows == sum of district rows", "FAIL", not bad, str(bad))


def audit_access_districts(source_root, artifact_root, roll):
    """Access tables carry current LGD districts: each village row's (district,
    district_code) is a same-state polygon containing its representative point
    (or, flagged "nearest", no same-state polygon contains it), and every
    summary has one row per current district."""
    districts = gpd.read_parquet(source_root / "administrative" / "india_districts_lgd.parquet")
    # (state, code, name) triples: codes are state-scoped and null for NAZUL / MIRPUR / MUZAFFARABAD
    lgd = {(s, None if pd.isna(c) else int(c), d)
           for s, d, c in zip(districts.state, districts.district, districts.district_code)}
    states = sorted(districts.state.unique())
    bad_states, n_rows, n_near, broken_text = [], 0, 0, []
    for st in states:
        slug = st.lower().replace(" ", "_")
        src = village_file(slug, source_root)
        av_path = artifact_root / f"{slug}_village_access.csv"
        if not src.exists() or not av_path.exists():
            continue
        av = read_village_access(av_path,
                                 usecols=["village", "village_code", "district", "district_code", "district_assignment"])
        multiline = av[["village", "village_code"]].apply(lambda col: col.str.contains(r"[\r\n]|\s{2}", regex=True, na=False)).any(axis=1)
        if multiline.any():
            broken_text.append(f"{slug}: {int(multiline.sum())}")
        vill = gpd.read_parquet(src, columns=["geometry"])
        if len(av) != len(vill):
            bad_states.append(f"{slug}: row count")
            continue
        own = districts[districts.state == st].reset_index(drop=True)
        pts = gpd.GeoDataFrame(geometry=vill.geometry.representative_point(), crs=4326)
        hit = gpd.sjoin(pts, own[["geometry"]], how="inner", predicate="within")
        cand = {i: set() for i in range(len(av))}
        for i, j in zip(hit.index, hit.index_right):
            code = own.district_code.iloc[j]
            cand[i].add((own.district.iloc[j], None if pd.isna(code) else int(code)))
        wrong = 0
        for i, (d, c, how) in enumerate(zip(av.district, av.district_code, av.district_assignment)):
            key = (d, None if pd.isna(c) else int(c))
            if how == "within":
                wrong += key not in cand[i]
            else:  # "nearest": allowed only when no same-state polygon contains the point
                wrong += bool(cand[i]) or (st, key[1], d) not in lgd
                n_near += 1
        n_rows += len(av)
        if wrong:
            bad_states.append(f"{slug}: {wrong}")
    check("analysis", "village names and codes carry no line breaks or repeated spaces", "FAIL",
          not broken_text, "; ".join(broken_text[:5]))
    check("analysis", "village district_code == containing current-district polygon", "FAIL",
          not bad_states and n_rows > 0,
          f"{n_rows} rows checked, {n_near} nearest-polygon fallbacks; bad: {bad_states[:5]}")

    def identity_issues(frame, label):
        rows = frame[frame.district != "__STATE__"]
        keys = [(s, None if pd.isna(c) else int(c), d) for s, c, d in zip(rows.state, rows.district_code, rows.district)]
        unknown = [k for k in keys if k not in lgd]
        ids = [(s, c if c is not None else d) for s, c, d in keys]
        dups = len(ids) - len(set(ids))
        return [f"{label}: {len(unknown)} not in LGD layer e.g. {unknown[:2]}"] * bool(unknown) + \
               [f"{label}: {dups} duplicate districts"] * bool(dups)

    issues = []
    for st in states:
        sp = artifact_root / f"{st.lower().replace(' ', '_')}_district_access_summary.csv"
        if sp.exists():
            issues += identity_issues(pd.read_csv(sp).assign(state=st), sp.stem)
    issues += identity_issues(roll, "india_district_access_summary")
    check("analysis", "district summaries: one row per current LGD district", "FAIL", not issues, "; ".join(issues[:5]))

    pq = artifact_root / "india_district_access_summary.parquet"
    if pq.exists():
        rp = pd.read_parquet(pq)
        same = list(rp.columns) == list(roll.columns) and len(rp) == len(roll)
        for c in roll.columns if same else []:
            a, b = rp[c], roll[c]
            if pd.api.types.is_numeric_dtype(b):  # CSV float parsing may differ in the last ulp
                same &= bool(np.allclose(a.astype(float), b.astype(float), rtol=1e-12, atol=0, equal_nan=True))
            else:
                same &= bool((a.astype(object).where(a.notna(), None) == b.astype(object).where(b.notna(), None)).all())
        check("analysis", "national summary parquet == csv", "FAIL", same)

    sub_path = artifact_root / "india_subdistrict_access.csv"
    if sub_path.exists():
        sub = pd.read_csv(sub_path, dtype={"sub_district_code": "string"})
        keys = [(s, None if pd.isna(c) else int(c), d) for s, c, d in zip(sub.state, sub.district_code, sub.district)] \
            if "district_code" in sub else []
        bad = sum(k not in lgd for k in keys) if keys else len(sub)
        check("analysis", "subdistrict access: districts are current LGD (state, code, name)", "FAIL",
              bad == 0, f"{bad} of {len(sub)} rows")


def _terminal_register_problems(source_root) -> list[str]:
    """What is wrong with the terminal register and its dated statements (scripts/fetch/build_terminal_register.py)."""
    files = [source_root / "rail" / name for name in ("terminal_facilities.csv", "terminal_evidence.csv", "freight_terminals.csv", "railway_stations.csv")]
    if missing := [path.name for path in files if not path.is_file()]:
        return [f"missing: {', '.join(missing)}"]
    f, e, roster, stations = (pd.read_csv(path, dtype=str, keep_default_na=False) for path in files)
    layer = pd.read_parquet(source_root / "administrative" / "india_districts_lgd.parquet", columns=["state", "district", "district_code"])
    districts = {(s, d, "" if pd.isna(c) else str(int(c))) for s, d, c in zip(layer["state"], layer["district"], layer["district_code"])}
    day = lambda s: s.str.fullmatch(r"\d{4}-\d\d-\d\d") & pd.to_datetime(s, format="%Y-%m-%d", errors="coerce").notna()  # noqa: E731
    address = lambda s: s.str.fullmatch(r"https?://\S+")  # noqa: E731
    place = [(s, d, c) in districts or (not d and not c and s in set(layer["state"])) for s, d, c in zip(f["state"], f["district"], f["district_code"])]
    listed = f[f["roster_name"] != ""].merge(roster, left_on="roster_name", right_on="name", suffixes=("", "_roster"))
    same_point = (listed[["state", "latitude", "longitude", "coord_precision"]].to_numpy()
                  == listed[[f"{c}_roster" for c in ("state", "latitude", "longitude", "coord_precision")]].to_numpy()).all()
    blank = (f["latitude"] == "") & (f["longitude"] == "")
    pending = f["note"].str.contains("coordinate pending") & (f["coord_precision"] == "pending")
    status, service = e["kind"] == "status", e["kind"] == "service"
    rows = [
        ("not a unique GCT-NNNN code", f, ~f["facility_id"].str.fullmatch(r"GCT-\d{4}") | f["facility_id"].duplicated(keep=False)),
        ("two terminals of one name in a state", f, f.duplicated(["name", "state"], keep=False)),
        ("district not in the boundary layer of its state", f, ~pd.Series(place, index=f.index)),
        ("station code not in the station register", f, (f["station_code"] != "") & ~f["station_code"].isin(stations["station_code"])),
        ("no coordinate and not marked coordinate pending, or marked and has one", f, blank != pending),
        ("a defence, space or nuclear site", f, f["name"].str.contains(DEFENCE_PATTERN)),
        ("no address of a document", f, ~address(f["source_url"])),
        ("belongs to no terminal", e, ~e["facility_id"].isin(f["facility_id"])),
        ("status is none of proposed, approved, commissioned, closed, unknown", e,
         ~(status | service) | (status & ~e["status"].isin(["proposed", "approved", "commissioned", "closed", "unknown"]))),
        ("a service row without a cargo or yes/no", e, service & ((e["cargo"] == "") | ~e["handled"].isin(["yes", "no"]) | (e["status"] != ""))),
        ("unknown word for direction or access of a service", e,
         ~e["direction"].isin(["", "loading", "unloading", "both"]) | ~e["access"].isin(["", "public", "restricted"])),
        ("a date that is not YYYY-MM-DD, or a document dated after it was read", e,
         ~day(e["observed_on"]) | ~day(e["checked"]) | (e["observed_on"] > e["checked"])
         | ((e["effective_date"] != "") & ~day(e["effective_date"])) | ((e["valid_until"] != "") & ~day(e["valid_until"]))),
        ("no address of a document or no words from it", e, ~address(e["document_url"]) | (e["evidence"] == "")),
    ]
    out = [f"{problem}: {', '.join(table.loc[bad, 'facility_id'].unique()[:5])}" for problem, table, bad in rows if bad.any()]
    out += [f"{problem}: {where}" for problem, where in correction_problems(e.to_dict("records"))[:5]]
    if sorted(listed["roster_name"]) != sorted(roster["name"]) or not same_point:
        out.append("the terminals of freight_terminals.csv are not all there, once, with the same coordinate")
    return out


def audit_rail(source_root=DATA_DIR):
    print("\n== rail ==")
    st = pd.read_csv(source_root / "rail" / "railway_stations.csv")
    # DSN (Darsana) and DHCA (Dhaka Cantt.) are the Bangladesh Maitree Express stations
    # (INTERNATIONAL_STATIONS in scripts/clean/assign_station_states.py): kept in the table
    # with a blank state, and excluded from the India bbox / polygon checks.
    international = {"DSN", "DHCA"}
    is_intl = st.station_code.isin(international)
    st_in = st[~is_intl]
    check("rail_stations", "international stations DSN + DHCA present with blank state", "FAIL",
          set(st[is_intl].station_code) == international
          and bool(st[is_intl].state.fillna("").astype(str).str.strip().eq("").all()),
          f"{int(is_intl.sum())} found")
    check("rail_stations", "coords in India bbox (international stations excluded)", "FAIL",
          bool(st_in.longitude.between(68, 97.5).all() and st_in.latitude.between(6, 37.5).all()))
    check("rail_stations", "every non-international station has a polygon state", "FAIL",
          bool(st_in.state.notna().all() and (st_in.state.astype(str).str.strip() != "").all()),
          f"{int(st_in.state.isna().sum())} blank")
    dup_xy = st.duplicated(subset=["latitude", "longitude"], keep=False)
    check("rail_stations", "no two stations share identical (latitude, longitude)", "FAIL",
          not dup_xy.any(),
          ", ".join(sorted(st[dup_xy].station_code.astype(str))[:10]))
    check("rail_stations", "unique station codes", "WARN",
          st.station_code.duplicated().sum() == 0,
          f"{int(st.station_code.duplicated().sum())} dup codes")
    cat = pd.read_csv(source_root / "rail" / "station_categories.csv")
    nsg1 = (cat.category == "NSG1").sum()
    check("station_categories", "NSG1 count sane (15-30)", "WARN", 15 <= nsg1 <= 30, f"{nsg1}")
    codes = set(st.station_code)
    if "former_station_code" in st:
        codes |= set(st.former_station_code.dropna())
    found = cat.station_code.isin(codes)
    check("station_categories", ">=90% codes join to stations", "FAIL", found.mean() >= 0.9, f"{found.mean():.1%}")
    # A share hides which stations are missing: Varanasi, Madurai and Coimbatore once were, at 95.9%.
    absent = cat[~found & cat.category.isin(["NSG1", "NSG2", "NSG3", "NSG4"])]
    check("station_categories", "every NSG1-NSG4 station is in the station register", "FAIL", absent.empty,
          f"{len(absent)} missing: {', '.join(absent.station_code.astype(str)[:10])}")
    ft = pd.read_csv(source_root / "rail" / "freight_terminals.csv")
    have = ft[pd.to_numeric(ft.latitude, errors="coerce").notna()]
    check("freight_terminals", "84 GCT rows", "FAIL", len(ft) == 84, f"{len(ft)}")
    check("freight_terminals", "84/84 geocoded (0 coordinate-pending)", "FAIL", len(have) == 84,
          f"{len(have)} geocoded")
    check("freight_terminals", "geocoded coords in bbox", "FAIL",
          bool(have.longitude.astype(float).between(68, 97.5).all()
               and have.latitude.astype(float).between(6, 37.5).all()))
    states_path = source_root / "administrative" / "india_states_lgd.geojson"
    if states_path.exists() and len(have):
        states = gpd.read_file(states_path)[["state", "geometry"]].rename(columns={"state": "polygon_state"})
        points = gpd.GeoDataFrame(have, geometry=gpd.points_from_xy(have.longitude.astype(float),
                                                                     have.latitude.astype(float)), crs=4326)
        joined = gpd.sjoin(points, states, how="left", predicate="within")
        key = lambda v: " ".join(str(v).lower().replace("&", " and ").split())  # noqa: E731
        wrong = joined[joined.state.map(key) != joined.polygon_state.map(key)]
        check("freight_terminals", "each coordinate lies in its own state", "FAIL", wrong.empty,
              "; ".join(f"{r.name}: {r.state} vs {r.polygon_state}" for r in wrong.itertuples()))
    problems = _terminal_register_problems(source_root)
    check("terminal_register", "facilities and dated statements follow the rules of the register", "FAIL", not problems, "; ".join(problems[:5]))

    # DFC Network & Stations
    dfc_p = source_root / "rail" / "dfc_network.geojson"
    check("dfc_network", "exists", "FAIL", dfc_p.exists())
    if dfc_p.exists():
        gdf_dfc = gpd.read_file(dfc_p)
        check("dfc_network", "valid geometries", "FAIL", bool(gdf_dfc.geometry.is_valid.all()))
        check("dfc_network", "3 corridors (WDFC, EDFC, Dadri-Khurja link)", "FAIL", len(gdf_dfc) == 3, f"{len(gdf_dfc)}")
        dfc_pq = source_root / "rail" / "dfc_network.parquet"
        if dfc_pq.exists():
            gdf_dfc_pq = gpd.read_parquet(dfc_pq)
            check("dfc_network", "parquet row count matches GeoJSON", "FAIL",
                  len(gdf_dfc_pq) == len(gdf_dfc), f"{len(gdf_dfc_pq)} vs {len(gdf_dfc)}")
            check("dfc_network", "parquet valid geometries", "FAIL", bool(gdf_dfc_pq.geometry.is_valid.all()))

    dfc_st_p = source_root / "rail" / "dfc_stations.csv"
    check("dfc_stations", "exists", "FAIL", dfc_st_p.exists())
    if dfc_st_p.exists():
        df_dfc_st = pd.read_csv(dfc_st_p)
        check("dfc_stations", ">= 40 stations", "FAIL", len(df_dfc_st) >= 40, f"{len(df_dfc_st)}")
        pending = df_dfc_st.coord_precision.eq("pending")
        missing = df_dfc_st[["latitude", "longitude"]].isna()
        check("dfc_stations", "coordinates or a reason for both being pending", "FAIL",
              bool((pending == missing.all(axis=1)).all() and (pending == missing.any(axis=1)).all()
                   and (pending == df_dfc_st.note.str.contains("coordinate pending", na=False)).all()
                   and df_dfc_st.coord_precision.isin(["pending", "site", "unverified"]).all()
                   and df_dfc_st.loc[df_dfc_st.coord_precision == "site", "source_url"].notna().all()),
              f"{len(df_dfc_st) - pending.sum()} located, {pending.sum()} pending")
        bad = corridor_problems(df_dfc_st, source_root)
        check("dfc_stations", "each point in its own state and district, near its named place", "FAIL",
              not bad, "; ".join(bad[:5]))


def _hubs_outside_own_state(points: pd.DataFrame, source_root, tolerance_m=5000.0):
    """Hub rows whose point is not inside, or within tolerance_m (geodesic) of, their state's polygon."""
    from pyproj import Geod
    from shapely.geometry import Point
    from shapely.ops import nearest_points
    states_path = source_root / "administrative" / "india_states_lgd.geojson"
    if not states_path.exists() or points.empty:
        return []
    key = lambda v: " ".join(str(v).lower().replace("&", " and ").split())  # noqa: E731
    states = gpd.read_file(states_path)
    shapes = {key(s): g for s, g in zip(states.state, states.geometry)}
    geod, bad = Geod(ellps="WGS84"), []
    for row in points.itertuples():
        shape, pt = shapes.get(key(row.state)), Point(float(row.longitude), float(row.latitude))
        if shape is None:
            bad.append(f"{row.name}: unknown state {row.state}")
        elif not shape.contains(pt):
            near = nearest_points(shape, pt)[0]
            if geod.inv(pt.x, pt.y, near.x, near.y)[2] > tolerance_m:
                bad.append(f"{row.name} ({row.state})")
    return bad


def audit_hubs(source_root=DATA_DIR):
    print("\n== logistics hubs ==")
    expected = {"ports.csv": (12, {"major_port", "minor_port"}), "icps.csv": (15, {"icp"}),
                "icds.csv": (30, {"icd", "cfs"}), "air_cargo.csv": (15, {"air_cargo"}),
                "mmlps.csv": (15, {"mmlp"}), "inland_waterway_terminals.csv": (30, {"iw_terminal"}),
                "fci_depots.csv": (40, {"foodgodown"})}
    cols = ["hub_code", "name", "hub_type", "state", "city", "latitude", "longitude",
            "coord_precision", "operator", "capacity_notes", "source_url"]
    prefixes = {"ports.csv": "PRT", "icps.csv": "ICP", "icds.csv": "ICD", "air_cargo.csv": "AIR",
                "mmlps.csv": "MMLP", "inland_waterway_terminals.csv": "IWT", "fci_depots.csv": "FCI"}
    precision_values = {"site", "station", "village", "town", "city", "unverified", "pending"}
    for f, (min_rows, allowed_types) in expected.items():
        p = source_root / "logistics_hubs" / f
        df = pd.read_csv(p)
        expected_cols = cols[:1] + ["unlocode"] + cols[1:] if f == "ports.csv" else cols
        check("hubs", f"{f}: schema", "FAIL", list(df.columns) == expected_cols)
        if "hub_code" in df.columns:
            codes = df.hub_code.astype("string")
            check("hubs", f"{f}: hub_code unique, {prefixes[f]}-NNN", "FAIL",
                  bool(codes.str.fullmatch(rf"{prefixes[f]}-\d{{3}}").fillna(False).all()) and codes.is_unique)
        if "coord_precision" in df.columns:
            no_xy = df.latitude.isna() | df.longitude.isna()
            values = set(df.coord_precision.dropna().astype(str))
            check("hubs", f"{f}: coord_precision values; pending exactly where coordinates are missing", "FAIL",
                  values <= precision_values and bool(((df.coord_precision == "pending") == no_xy).all()),
                  f"values {sorted(values - precision_values)}" if values - precision_values else "")
        if "hub_type" in df.columns:
            unexpected = sorted(set(df.hub_type.dropna().astype(str)) - allowed_types)
            check("hubs", f"{f}: hub_type values", "FAIL",
                  not unexpected and bool(df.hub_type.notna().all()),
                  f"unexpected {unexpected}" if unexpected else "")
        check("hubs", f"{f}: >= {min_rows} rows", "FAIL", len(df) >= min_rows, f"{len(df)}")
        have = df.dropna(subset=["latitude", "longitude"])
        pending = df[df.latitude.isna() | df.longitude.isna()]
        check("hubs", f"{f}: coords in bbox + per-row source", "FAIL",
              bool(have.longitude.between(68, 97.5).all() and have.latitude.between(6, 37.5).all()
                   and df.source_url.notna().all()))
        check("hubs", f"{f}: rows without coordinates are marked coordinate pending", "FAIL",
              bool(pending.capacity_notes.astype("string").str.contains("coordinate pending").fillna(False).all()),
              f"{len(pending)} pending")
        outside = _hubs_outside_own_state(have, source_root)
        check("hubs", f"{f}: each point in its own state (5 km coastal tolerance)", "FAIL",
              not outside, "; ".join(outside[:5]))
        if f == "ports.csv" and "unlocode" in df.columns:
            unl = df.unlocode.astype("string")
            check("hubs", "ports.csv: unlocode filled for every port, unique, INXXX", "FAIL",
                  bool(unl.str.fullmatch(r"IN[A-Z0-9]{3}").fillna(False).all()) and unl.is_unique,
                  f"{int(unl.isna().sum())} blank")
        if f in ("ports.csv", "air_cargo.csv") and "source_url" in df.columns:
            wiki = df.source_url.astype("string").str.contains("wikipedia.org", case=False).fillna(False)
            check("hubs", f"{f}: no Wikipedia source_url (official sources only)", "FAIL",
                  not wiki.any(), f"{int(wiki.sum())} Wikipedia URLs")

    named = [pd.read_csv(source_root / "logistics_hubs" / f) for f in expected]
    gct = pd.read_csv(source_root / "rail" / "freight_terminals.csv")
    far, unmatched = compare(pd.concat([*named, gct.assign(hub_code=gct["name"])], ignore_index=True), source_root)
    check("hubs", f"points match the site review or lie within {LIMIT_KM:g} km of the place they name, where that is known", "FAIL",
          not far, "; ".join(far[:5]))
    check("hubs", "every other point has a place of its name to compare it with", "WARN", not unmatched,
          f"{len(unmatched)} checked for their state only: " + "; ".join(unmatched))

    sources = pd.read_csv(REPO_ROOT / "docs" / "review" / "hub_source_check.csv")
    tables = pd.concat([pd.read_csv(source_root / "logistics_hubs" / f).assign(file=f) for f in sorted(set(sources["file"]))])
    cited = sources.merge(tables, on=["file", "hub_code", "name"], how="left", suffixes=("", "_table"))
    off = cited[cited["source_url"] != cited["source_url_table"]]
    check("hubs", "source_url as recorded in hub_source_check.csv", "FAIL", off.empty, "; ".join(off["name"][:5]))
    unsourced = sources[sources["result"] != "named in source"]
    check("hubs", "every checked row has a document that names the facility", "WARN", unsourced.empty,
          f"{len(unsourced)} rows without one: " + "; ".join(unsourced["name"]))
    defence = [f"{p.name}: {name}" for p in sorted((source_root / "logistics_hubs").glob("*.csv"))
               for name in pd.read_csv(p, usecols=["name"], dtype=str)["name"].dropna() if DEFENCE_PATTERN.search(name)]
    check("hubs", "no defence, space or nuclear site in any hub file", "FAIL", not defence, "; ".join(defence[:5]))

    # NICDC Industrial Nodes & PM MITRA
    lgd_districts_path = source_root / "administrative" / "india_districts_lgd.parquet"
    node_districts = (
        gpd.read_parquet(lgd_districts_path, columns=["state", "district", "district_code", "geometry"])
        if lgd_districts_path.exists() else None
    )
    for stem in ("industrial_nodes", "pm_mitra_parks", "cold_chain_storages", "enam_mandis"):
        path = source_root / "logistics_hubs" / f"{stem}.csv"
        if path.exists():
            bad = _node_district_mismatches(
                pd.read_csv(path, dtype=str, keep_default_na=False), source_root, districts=node_districts
            )
            check(stem, "district and LGD district_code = the polygon containing the point, in its own state", "FAIL",
                  not bad, "; ".join(bad[:4]))

    ind_p = source_root / "logistics_hubs" / "industrial_nodes.csv"
    check("industrial_nodes", "exists", "FAIL", ind_p.exists())
    if ind_p.exists():
        df_ind = pd.read_csv(ind_p)
        check("industrial_nodes", ">= 20 nodes", "FAIL", len(df_ind) >= 20, f"{len(df_ind)}")
        check("industrial_nodes", "coords in bbox", "FAIL",
              bool(df_ind.longitude.between(68, 97.5).all() and df_ind.latitude.between(6, 37.5).all()))

    mitra_p = source_root / "logistics_hubs" / "pm_mitra_parks.csv"
    check("pm_mitra_parks", "exists", "FAIL", mitra_p.exists())
    if mitra_p.exists():
        df_mitra = pd.read_csv(mitra_p)
        check("pm_mitra_parks", "7 parks", "FAIL", len(df_mitra) == 7, f"{len(df_mitra)}")
        check("pm_mitra_parks", "coords in bbox", "FAIL",
              bool(df_mitra.longitude.between(68, 97.5).all() and df_mitra.latitude.between(6, 37.5).all()))

    # Cold Chain & e-NAM Mandis
    cold_p = source_root / "logistics_hubs" / "cold_chain_storages.csv"
    check("cold_chain_storages", "exists", "FAIL", cold_p.exists())
    if cold_p.exists():
        df_cold = pd.read_csv(cold_p)
        check("cold_chain_storages", ">= 10 storages", "FAIL", len(df_cold) >= 10, f"{len(df_cold)}")
        check("cold_chain_storages", "coords in bbox", "FAIL",
              bool(df_cold.longitude.between(68, 97.5).all() and df_cold.latitude.between(6, 37.5).all()))

    enam_p = source_root / "logistics_hubs" / "enam_mandis.csv"
    check("enam_mandis", "exists", "FAIL", enam_p.exists())
    if enam_p.exists():
        df_enam = pd.read_csv(enam_p)
        check("enam_mandis", ">= 15 mandis", "FAIL", len(df_enam) >= 15, f"{len(df_enam)}")
        check("enam_mandis", "coords in bbox", "FAIL",
              bool(df_enam.longitude.between(68, 97.5).all() and df_enam.latitude.between(6, 37.5).all()))

    estates_p = source_root / "logistics_hubs" / "industrial_estates.csv"
    if estates_p.exists():
        df_est = pd.read_csv(estates_p)
        check("industrial_estates", ">= 300 named estates", "FAIL", len(df_est) >= 300, f"{len(df_est)}")
        problems = df_est["name"].map(estate_name_problem)
        bad = df_est["name"][problems.notna()] + ": " + problems.dropna()
        check("industrial_estates", "every name is an estate; no defence, space or nuclear site", "FAIL",
              bad.empty, "; ".join(bad[:5]))
        codes = df_est["hub_code"].astype("string")
        check("industrial_estates", "hub_code unique, EST-NNNN", "FAIL",
              codes.is_unique and bool(codes.str.fullmatch(r"EST-\d{4}").fillna(False).all()))
        check("industrial_estates", "coords in bbox", "FAIL",
              bool(df_est.longitude.between(68, 97.5).all() and df_est.latitude.between(6, 37.5).all()))
        estates_pq = estates_p.with_suffix(".parquet")
        if estates_pq.exists():
            df_est_pq = pd.read_parquet(estates_pq)
            check("industrial_estates", "parquet row count matches CSV", "FAIL",
                  len(df_est_pq) == len(df_est), f"{len(df_est_pq)} vs {len(df_est)}")


def audit_roads(source_root=DATA_DIR, *, fast=False):
    print("\n== roads ==")
    parquet = source_root / "roads" / "india_nh_network.parquet"
    if parquet.exists():
        if fast:
            import pyarrow.parquet as pq
            present = set(pq.read_schema(parquet).names)
            nh = pd.read_parquet(parquet, columns=[c for c in ("nh", "highway", "osm_id", "gap_fill") if c in present])
        else:
            nh = gpd.read_parquet(parquet)
    else:
        nh = gpd.read_file(source_root / "roads" / "india_nh_network.geojson", ignore_geometry=fast)
    if not fast:
        check("nh_network", "valid geometries", "FAIL", bool(nh.geometry.is_valid.all()))
    links = nh["gap_fill"].eq(True).fillna(False).astype(bool) if "gap_fill" in nh.columns else pd.Series(False, index=nh.index)
    nh_pattern = r"(NE\d{1,2}|\d{1,4}[A-Z]?)(;(NE\d{1,2}|\d{1,4}[A-Z]?))*"  # NH numbers, National Expressways
    bad_nh = (~nh.nh[~links].str.fullmatch(nh_pattern, na=False)).sum()
    check("nh_network", "NH numbers clean", "FAIL", bad_nh == 0, f"{int(bad_nh)} odd values")
    # Routing links from fill_nh_gaps.py: real OSM roads; nh only from their own ref (may be blank).
    link_rows = nh[links]
    if len(link_rows):
        check("nh_network", "gap-fill links come with the reviewed long-detour list", "FAIL",
              detour_review_path(source_root).exists(), str(detour_review_path(source_root).name))
    bad_link_nh = (~(link_rows.nh.fillna("").eq("") | link_rows.nh.str.fullmatch(nh_pattern, na=False))).sum()
    if len(link_rows):
        bad_link_class = (~link_rows.highway.isin(["motorway", "trunk", "primary", "secondary", "tertiary"])).sum()
        bad_link_osm = (~(pd.to_numeric(link_rows.osm_id, errors="coerce") > 0)).sum()
        check("nh_network", "gap-fill links: NH from own ref, main road class, OSM way id", "FAIL",
              bad_link_nh + bad_link_class + bad_link_osm == 0,
              f"{len(link_rows)} links; {int(bad_link_nh)} odd nh, {int(bad_link_class)} odd class, {int(bad_link_osm)} bad osm_id")
    n_routes = nh.nh[~links].str.split(";").explode().replace("", None).dropna().nunique()
    check("nh_network", "500-800 distinct routes", "WARN", 500 <= n_routes <= 800, f"{n_routes}")
    pune = source_root / "roads" / "pune_sample_roads.geojson"
    check("pune_sample", "exists", "FAIL", pune.exists())
    
    # Toll Plazas
    t_path = source_root / "roads" / "toll_plazas.csv"
    check("toll_plazas", "exists", "FAIL", t_path.exists())
    if t_path.exists():
        tp = pd.read_csv(t_path)
        t_cols = ["toll_id", "osm_node_id", "name", "toll_type", "nh_number", "state", "district",
                  "district_code", "latitude", "longitude", "booth_count", "source_url"]
        check("toll_plazas", "schema", "FAIL", list(tp.columns) == t_cols)
        check("toll_plazas", ">= 1,500 rows", "FAIL", len(tp) >= 1500, f"{len(tp)}")
        if "toll_id" in tp.columns:
            tid = tp.toll_id.astype("string")
            check("toll_plazas", "toll_id unique, TPL-NNNN", "FAIL",
                  bool(tid.str.fullmatch(r"TPL-\d{4}").fillna(False).all()) and tid.is_unique)
        if "osm_node_id" in tp.columns:
            osm = pd.to_numeric(tp.osm_node_id, errors="coerce")
            check("toll_plazas", "osm_node_id unique and positive", "FAIL",
                  bool(osm.notna().all() and (osm > 0).all() and osm.is_unique))
            if "source_url" in tp.columns:
                osm_ok = osm.notna()
                expect_url = pd.Series("", index=tp.index, dtype="string")
                expect_url[osm_ok] = osm[osm_ok].astype("int64").astype(str)
                url_ok = tp.source_url.astype("string").str.extract(r"^https://www\.openstreetmap\.org/(?:node|way)/(\d+)$")[0]
                check("toll_plazas", "source_url = https://www.openstreetmap.org/(node|way)/<osm_node_id>", "FAIL",
                      bool((url_ok == expect_url).fillna(False).all()))
        check("toll_plazas", "coords in India bbox", "FAIL",
              bool(tp.longitude.between(68, 97.5).all() and tp.latitude.between(6, 37.5).all()))


def residents_placed_differently(source_root, estimates: pd.DataFrame) -> dict[str, float]:
    """For each state with residents per village: the share of them that the access table puts in another district than
    `estimates` does.

    The two place the villages on a border by different rules (one point against most of the land), which makes up to
    1.2% of a state. More means that villages were lost: a state's total hides it, because its districts are scaled to it.
    """
    shares = {}
    for state, rows in estimates[estimates.method == "village_census"].groupby("state"):
        residents = pd.read_parquet(village_file(state, source_root), columns=["population_2011"]).population_2011.fillna(0)
        table = source_root / "analysis" / f"{state.lower().replace(' ', '_')}_village_access.csv"
        here = residents.groupby(read_village_access(table, usecols=["district"]).district.to_numpy()).sum()
        published = rows.set_index("district").pop_2011
        shares[state] = float(published.sub(here, fill_value=0).abs().sum() / 2 / published.sum())
    return shares


def audit_demographics(source_root=DATA_DIR):
    print("\n== demographics ==")
    c = pd.read_csv(source_root / "demographic" / "census2011_district_key_indicators.csv")
    check("census", "640 districts", "FAIL", len(c) == 640, f"{len(c)}")
    check("census", "population total exact", "FAIL",
          c.Population.sum() == 1_210_854_977, f"{c.Population.sum():,}")
    d11 = gpd.read_file(source_root / "administrative" / "india_districts.geojson")
    census_pairs = set(zip(c.state.str.lower(), c.district.str.lower().str.strip()))
    b_pairs = set(zip(d11.state.str.lower(), d11.district_key))
    unmatched = census_pairs - b_pairs
    check("census", "district keys join to 2011 boundaries", "WARN",
          len(unmatched) <= 20, f"{len(unmatched)} unmatched, e.g. {sorted(unmatched)[:5]}")

    est_p = source_root / "demographic" / "district_population_estimates.csv"
    if est_p.exists():
        est = pd.read_csv(est_p)
        check("population_estimates", "780 current districts", "FAIL", len(est) == 780, f"{len(est)}")
        check("population_estimates", "total equals the Census", "FAIL",
              est.pop_2011.sum() == 1_210_854_977, f"{est.pop_2011.sum():,}")
        # States that were one state in 2011, or two then and one now, share a total.
        joined = {"Telangana": "Andhra Pradesh", "Ladakh": "Jammu and Kashmir",
                  "Dadra and Nagar Haveli": "Dadra and Nagar Haveli and Daman and Diu",
                  "Daman and Diu": "Dadra and Nagar Haveli and Daman and Diu"}
        counted = c.Population.groupby(c.state.replace(joined)).sum()
        published = est.pop_2011.groupby(est.state.replace(joined)).sum()
        differs = sorted(set(counted.index) ^ set(published.index)) or [
            state for state in counted.index if counted[state] != published[state]]
        check("population_estimates", "every state's districts add up to its Census total", "FAIL",
              not differs, f"{len(counted)} states and groups compared" if not differs else f"different: {differs[:5]}")
        figures = set(zip(c.state.replace(joined), c.Population))
        taken = est[est.method == "census2011"]
        no_source = taken[[pair not in figures for pair in zip(taken.state.replace(joined), taken.pop_2011)]]
        check("population_estimates", "census2011 districts carry a figure of the Census", "FAIL",
              no_source.empty, f"{len(taken)} districts" if no_source.empty else f"{no_source.district.tolist()[:5]}")
        valid_methods = set(est.method.unique()) <= {"census2011", "village_census", "subdistrict_census", "land_share"}
        check("population_estimates", "valid allocation methods", "FAIL", valid_methods,
              str(est.method.value_counts().to_dict()))
        moved = residents_placed_differently(source_root, est)
        check("population_estimates", "residents of villages are in the district of their village (up to 2% of a state on borders)", "FAIL",
              len(moved) == 9 and max(moved.values()) <= 0.02, ", ".join(f"{state} {share:.2%}" for state, share in moved.items()))
        nobody = set(zip(est.state[est.pop_2011 <= 0], est.district[est.pop_2011 <= 0]))
        check("population_estimates", "only Nazul, Mirpur and Muzaffarabad have no counted residents", "FAIL",
              nobody == {("Delhi", "NAZUL"), ("Jammu and Kashmir", "MIRPUR"), ("Jammu and Kashmir", "MUZAFFARABAD")},
              str(sorted(nobody)))
        proj_p = source_root / "demographic" / "state_population_projections.csv"
        if proj_p.exists() and "pop_2026_projected" in est.columns:
            proj = pd.read_csv(proj_p)
            check("population_projections", "36 states/UTs", "FAIL", len(proj) == 36, f"{len(proj)}")
            exp_tot = int(round(proj["pop_2026_projected_k"].sum() * 1000))
            got_tot = int(est["pop_2026_projected"].sum())
            check("population_projections", "district 2026 projection conserves MoHFW state total", "FAIL",
                  got_tot == exp_tot, f"{got_tot:,} vs {exp_tot:,}")

    sub_p = source_root / "demographic" / "census2011_subdistrict_key_indicators.csv"
    if sub_p.exists():
        from scripts.fetch.fetch_subdistrict_census2011 import (
            COMPOSITE_KEY,
            read_subdistrict_csv,
            validation_checks as subdist_validation_checks,
        )
        sub = read_subdistrict_csv(sub_p)
        for cname, ok in subdist_validation_checks(sub, c).items():
            check("census_subdistricts", cname, "FAIL", ok)
        check(
            "census_subdistricts",
            "zero-padded composite keys (2/3/5 digits)",
            "FAIL",
            bool(
                (sub[COMPOSITE_KEY[0]].str.len() == 2).all()
                and (sub[COMPOSITE_KEY[1]].str.len() == 3).all()
                and (sub[COMPOSITE_KEY[2]].str.len() == 5).all()
            ),
        )

    lgd_sub_p = source_root / "administrative" / "lgd_subdistricts.csv"
    if lgd_sub_p.exists():
        lgd_sub = pd.read_csv(lgd_sub_p, dtype={"census2011_code": "string"})
        expected_cols = [
            "state_code", "state", "district_code", "district",
            "sub_district_code", "sub_district_name", "census2011_code",
        ]
        check("lgd_subdistricts", "schema", "FAIL",
              list(lgd_sub.columns) == expected_cols, str(list(lgd_sub.columns)))
        check("lgd_subdistricts", ">= 6,500 sub-districts across 36 states", "FAIL",
              len(lgd_sub) >= 6500 and lgd_sub["state_code"].nunique() == 36,
              f"{len(lgd_sub)} rows, {lgd_sub['state_code'].nunique()} states")
        check("lgd_subdistricts", "sub_district_code non-null and unique", "FAIL",
              bool(lgd_sub["sub_district_code"].notna().all()
                   and not lgd_sub["sub_district_code"].duplicated().any()))
        c11_codes = lgd_sub["census2011_code"].dropna()
        c11_codes = c11_codes[c11_codes.str.strip() != ""]
        check("lgd_subdistricts", "census2011_code values are 5-digit zero-padded strings", "FAIL",
              bool(c11_codes.str.fullmatch(r"\d{5}").all()), f"{len(c11_codes)} populated")
        if sub_p.exists():
            pca_codes = set(sub["census_subdistrict_code"].dropna())
            matched = int(c11_codes.isin(pca_codes).sum())
            rate = matched / len(c11_codes) if len(c11_codes) else 0.0
            check("lgd_subdistricts", "census2011_code joins to Census 2011 sub-district PCA (>= 99%)", "FAIL",
                  rate >= 0.99, f"{matched}/{len(c11_codes)} ({rate:.2%})")


def audit_freight(source_root=DATA_DIR):
    print("\n== freight & transport demand ==")
    # Rail freight
    rf_p = source_root / "freight" / "rail_freight_annual.csv"
    if rf_p.exists():
        rf = pd.read_csv(rf_p)
        check("rail_freight", "schema", "FAIL", list(rf.columns) == [
            "metric", "fy", "entity_type", "entity_code", "commodity_group", "value", "unit", "source_url", "license"])
        check("rail_freight", ">= 50 series", "FAIL", len(rf) >= 50, f"{len(rf)}")
        fy24_all = rf[(rf.fy == "2023-24") & (rf.entity_code == "ALL_INDIA") & (rf.commodity_group == "all")]
        check("rail_freight", "FY23-24 anchor matches Economic Survey Table 1.27A (1,588.06 MT excl. KRCL)", "FAIL",
              len(fy24_all) == 1 and abs(fy24_all.value.iloc[0] - 1588.06) < 1.0,
              f"{fy24_all.value.iloc[0] if len(fy24_all) else 'missing'} MT")
        fy25_all = rf[(rf.fy == "2024-25") & (rf.entity_code == "ALL_INDIA") & (rf.commodity_group == "all")]
        check("rail_freight", "FY24-25 anchor matches Economic Survey Table 1.27A (1,614.9 MT excl. KRCL)", "FAIL",
              len(fy25_all) == 1 and abs(fy25_all.value.iloc[0] - 1614.9) < 1.0,
              f"{fy25_all.value.iloc[0] if len(fy25_all) else 'missing'} MT")

    # Port throughput
    pt_p = source_root / "freight" / "port_throughput_annual.csv"
    if pt_p.exists():
        pt = pd.read_csv(pt_p)
        check("port_throughput", "schema", "FAIL", list(pt.columns) == [
            "metric", "fy", "entity_type", "entity_code", "commodity_group", "value", "unit", "source_url", "license"])
        check("port_throughput", ">= 60 series", "FAIL", len(pt) >= 60, f"{len(pt)}")
        fy24_ports = pt[(pt.fy == "2023-24") & (pt.entity_code == "ALL_MAJOR_PORTS")]
        check("port_throughput", "FY23-24 anchor matches IPA (819.23 MT)", "FAIL",
              len(fy24_ports) == 1 and abs(fy24_ports.value.iloc[0] - 819.23) < 1.0,
              f"{fy24_ports.value.iloc[0] if len(fy24_ports) else 'missing'} MT")
        paradip_24 = pt[(pt.fy == "2023-24") & (pt.entity_code == "INPRT")].value.iloc[0]
        check("port_throughput", "Paradip is #1 major port (>= 140 MT)", "FAIL",
              paradip_24 >= 140.0, f"{paradip_24} MT")
        if rf_p.exists():
            sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "fetch"))
            from build_freight_tables import consistency_issues
            issues = consistency_issues(rf, pt)
            check("freight", "parts add up to national rows (<1%)", "FAIL",
                  not issues, "; ".join(issues))

    # Road indicators
    rd_p = source_root / "freight" / "road_indicators_annual.csv"
    if rd_p.exists():
        rd = pd.read_csv(rd_p)
        check("road_indicators", "schema", "FAIL", list(rd.columns) == [
            "metric", "fy", "entity_type", "entity_code", "commodity_group", "value", "unit", "source_url", "license"])
        check("road_indicators", ">= 10 series", "FAIL", len(rd) >= 10, f"{len(rd)}")


def audit_geoparquet(source_root=DATA_DIR):
    print("\n== geoparquet hybrid integrity ==")
    # 1. NH Parquet vs GeoJSON
    nh_pq = source_root / "roads" / "india_nh_network.parquet"
    nh_gj = source_root / "roads" / "india_nh_network.geojson"
    if nh_pq.exists() and nh_gj.exists():
        gdf_pq = gpd.read_parquet(nh_pq)
        gdf_gj = gpd.read_file(nh_gj)
        check("geoparquet", "NH parquet row count matches GeoJSON", "FAIL", len(gdf_pq) == len(gdf_gj), f"{len(gdf_pq)} vs {len(gdf_gj)}")
        check("geoparquet", "NH parquet valid geometries", "FAIL", gdf_pq.geometry.is_valid.all())

    # 2. Districts Parquet
    d_pq = source_root / "administrative" / "india_districts_lgd.parquet"
    if d_pq.exists():
        gdf_dpq = gpd.read_parquet(d_pq)
        check("geoparquet", "districts parquet has 780 rows", "FAIL", len(gdf_dpq) == 780, f"{len(gdf_dpq)}")
        check("geoparquet", "districts parquet valid geometries", "FAIL", gdf_dpq.geometry.is_valid.all())

    # 3. Subdistricts Parquet
    sd_pq = source_root / "administrative" / "india_subdistricts_lgd.parquet"
    if sd_pq.exists():
        gdf_sdpq = gpd.read_parquet(sd_pq)
        check("geoparquet", "subdistricts parquet >= 6,500 features", "FAIL", len(gdf_sdpq) >= 6500, f"{len(gdf_sdpq)}")


def audit_catalog(source_root=DATA_DIR):
    print("\n== catalog vs disk ==")
    import yaml
    try:
        with open(REPO_ROOT / "catalog.yaml", encoding="utf-8") as fh:
            cat = yaml.safe_load(fh)
        if not isinstance(cat, dict) or not isinstance(cat.get("datasets"), list):
            raise ValueError("catalog.yaml has no 'datasets' list")
    except (OSError, ValueError, yaml.YAMLError) as exc:
        check("catalog", "parses", "FAIL", False, f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}")
        return
    check("catalog", "parses", "FAIL", True)
    n_missing = 0
    for ds in cat["datasets"]:
        p = ds.get("path")
        if p and "(generated" not in p and "data/analysis" not in p:
            target = source_root / p[5:] if p.startswith("data/") else REPO_ROOT / p
            matches = glob.glob(str(target))
            if not matches:
                n_missing += 1
                check("catalog", f"{ds['name']}: path exists", "FAIL", False, p)
    check("catalog", "all committed paths exist", "FAIL", n_missing == 0)


def collect_counts(source_root=DATA_DIR) -> dict:
    """Cheap counts for baseline drift (CSV row counts; geojson counts read
    only in deep mode and cached here)."""
    artifact_root = source_root / "analysis"
    counts = {}
    for f in glob.glob(str(source_root / "logistics_hubs" / "*.csv")):
        counts[f"hubs:{pathlib.Path(f).stem}"] = len(pd.read_csv(f))
    for f in glob.glob(str(source_root / "freight" / "*.csv")):
        counts[f"freight:{pathlib.Path(f).stem}"] = len(pd.read_csv(f))
    for key, f in [("rail:stations", "rail/railway_stations.csv"),
                   ("rail:categories", "rail/station_categories.csv"),
                   ("rail:freight", "rail/freight_terminals.csv"),
                   ("rail:terminal_facilities", "rail/terminal_facilities.csv"),
                   ("rail:terminal_evidence", "rail/terminal_evidence.csv"),
                   ("census:districts", "demographic/census2011_district_key_indicators.csv"),
                   ("demographic:estimates", "demographic/district_population_estimates.csv"),
                   ("demographic:subdistricts", "demographic/census2011_subdistrict_key_indicators.csv"),
                   ("rail:dfc_stations", "rail/dfc_stations.csv"),
                   ("roads:toll_plazas", "roads/toll_plazas.csv"),
                   ("analysis:nh_summary", "analysis/nh_district_travel_time_summary.csv"),
                   ("analysis:nh_port_matrix", "analysis/nh_district_port_matrix.csv"),
                   ("analysis:freight_modal_split", "analysis/district_freight_modal_split.csv"),
                   ("analysis:port_hinterland", "analysis/district_port_hinterland_catchment.csv"),
                   ("analysis:india_district_access_summary", "analysis/india_district_access_summary.csv"),
                   ("analysis:india_subdistrict_access", "analysis/india_subdistrict_access.csv")]:
        p = artifact_root / f[9:] if f.startswith("analysis/") else source_root / f
        if p.exists():
            counts[key] = len(pd.read_csv(p, usecols=[0]))
    # feature counts from file metadata (no geometry is read)
    import pyarrow.parquet as pq
    import pyogrio
    for key, f in [("rail:dfc_network", "rail/dfc_network.parquet"),
                   ("roads:nh_network", "roads/india_nh_network.parquet")]:
        if (source_root / f).exists():
            counts[key] = pq.read_metadata(source_root / f).num_rows
    for f in ("major_ports_isochrones.geojson", "mmlp_isochrones.geojson"):
        if (artifact_root / f).exists():
            counts[f"analysis:{pathlib.Path(f).stem}"] = pyogrio.read_info(artifact_root / f)["features"]
    for f in glob.glob(str(artifact_root / "*_village_access.csv")):
        counts[f"analysis:{pathlib.Path(f).stem}"] = len(read_village_access(f, usecols=["unit"]))
    for f in glob.glob(str(artifact_root / "*_district_access_summary.csv")):
        if "india_district" not in f:
            counts[f"analysis:{pathlib.Path(f).stem}"] = len(pd.read_csv(f, usecols=[0]))
    return counts


def check_baseline(source_root=DATA_DIR):
    print("== baseline drift ==")
    baseline_path = source_root / "audit_baseline.json"
    if not baseline_path.exists():
        check("baseline", "baseline file exists", "FAIL", False,
              "run audit_all.py --update-baseline")
        return
    base = json.loads(baseline_path.read_text())
    current = collect_counts(source_root)
    # A baseline series that is no longer produced is drift too. Only the prefixes
    # collect_counts emits are compared (admin:/villages: are full-mode-only baseline keys).
    prefixes = ("hubs:", "freight:", "rail:", "roads:", "census:", "demographic:", "analysis:")
    vanished = {k for k in base if k not in current and k.startswith(prefixes)}
    drift = {k: (base.get(k), current.get(k)) for k in sorted(set(current) | vanished)
             if base.get(k) != current.get(k)}
    check("baseline", "counts match baseline", "FAIL", not drift,
          f"{len(drift)} drifted, e.g. {dict(list(drift.items())[:3])}" if drift
          else f"{len(current)} series stable")


DETOUR_REVIEW = REPO_ROOT / "docs" / "review" / "nh_long_detours.csv"


DETOUR_FACILITIES = ("rail_station", "freight_terminal", "port", "icd", "mmlp", "air_cargo", "icp",
                     "toll_plaza", "expressway")


def detour_review_path(source_root) -> pathlib.Path:
    """The reviewed long-detour list of a source tree (data/ -> docs/review/nh_long_detours.csv)."""
    return pathlib.Path(source_root).parent / "docs" / "review" / DETOUR_REVIEW.name


def long_detours(summary: pd.DataFrame) -> pd.DataFrame:
    """Districts whose modelled route to the nearest facility is over DETOUR_RATIO x the straight line
    and more than DETOUR_MIN_EXTRA_KM longer: the rule behind the MCP tools' long_detour caveat."""
    from server.models.insight_vocabulary import DETOUR_MIN_EXTRA_KM, DETOUR_RATIO
    rows = []
    for fac in DETOUR_FACILITIES:
        road_col, straight_col = f"{fac}_road_distance_km", f"{fac}_straight_km"
        if road_col not in summary.columns or straight_col not in summary.columns:
            continue
        road = pd.to_numeric(summary[road_col], errors="coerce")
        straight = pd.to_numeric(summary[straight_col], errors="coerce")
        hit = (straight > 0) & (road > DETOUR_RATIO * straight) & (road - straight > DETOUR_MIN_EXTRA_KM)
        part = summary.loc[hit, ["state", "district"]].copy()
        part["facility"] = fac
        part["road_km"], part["straight_km"] = road[hit].round(1), straight[hit].round(1)
        rows.append(part)
    cols = ["state", "district", "facility", "road_km", "straight_km"]
    return pd.concat(rows, ignore_index=True)[cols] if rows else pd.DataFrame(columns=cols)


def audit_route_detours(source_root=DATA_DIR):
    """A long modelled detour is either real (terrain, water, a border) or a limit of the strategic graph:
    every one must be in docs/review/nh_long_detours.csv with a reason (scripts/audit/review_long_detours.py).
    A source tree without the list (test fixtures) is skipped; audit_roads requires it once the network
    carries gap-fill links."""
    summary_path = pathlib.Path(source_root) / "analysis" / "nh_district_travel_time_summary.csv"
    review_path = detour_review_path(source_root)
    if not summary_path.exists() or not review_path.exists():
        return
    flagged = long_detours(pd.read_csv(summary_path))
    review = pd.read_csv(review_path, dtype=str, keep_default_na=False)
    key = ["state", "district", "facility"]
    listed = set(map(tuple, review[key].to_numpy()))
    reasons_ok = bool(review["reason"].str.strip().ne("").all()) if "reason" in review else False
    check("route_detours", "every reviewed detour has a reason", "FAIL", reasons_ok)
    unreviewed = [k for k in map(tuple, flagged[key].astype(str).to_numpy()) if k not in listed]
    check("route_detours", "long detours (road > 3x straight, > 100 km longer) are all reviewed", "FAIL",
          not unreviewed, f"{len(flagged)} flagged; unreviewed: " + "; ".join(" / ".join(k) for k in unreviewed[:5]))
    current = set(map(tuple, flagged[key].astype(str).to_numpy()))
    stale = [k for k in listed if k not in current]
    check("route_detours", "reviewed list has no resolved entries", "WARN", not stale,
          f"{len(stale)} no longer flagged" + (": " + "; ".join(" / ".join(k) for k in stale[:5]) if stale else ""))


def _markdown_table(frame: pd.DataFrame) -> str:
    """A Markdown table without padding: aligned columns made the committed report 7.5 MB."""
    def cell(value):
        return "" if value is None else " ".join(str(value).split()).replace("|", "\\|")
    rows = [list(frame.columns), ["---"] * len(frame.columns), *frame.itertuples(index=False)]
    return "\n".join("| " + " | ".join(cell(v) for v in row) + " |" for row in rows) + "\n"


def run_audit(source_root=DATA_DIR, *, fast=False, cache_dir=REPO_ROOT / "outputs" / "cache") -> list[dict]:
    """Run every section; one that raises is reported as a FAIL and the rest still run."""
    from scripts.audit import stage4_checks
    source_root, start = pathlib.Path(source_root), len(RESULTS)

    def audit_stage4(root):
        print("\n== Stage 4 outputs ==")
        stage4_checks.run(check, root, root / "analysis", None if fast else cache_dir)

    sections = [audit_boundaries, audit_rail, audit_hubs, audit_freight, audit_demographics, audit_geoparquet, audit_catalog,
                check_baseline, lambda root: audit_roads(root, fast=fast), audit_stage4, audit_route_detours]
    if not fast:
        sections += [audit_villages, audit_analysis]
    for section in sections:
        try:
            section(source_root)
        except Exception as error:
            traceback.print_exc()  # The report gets the type only: messages can hold local paths.
            check(section.__name__, "AUDIT CRASHED", "FAIL", False, type(error).__name__)
    return RESULTS[start:]


def write_report(results, directory, *, fast=False) -> pathlib.Path:
    frame = pd.DataFrame(results, columns=["dataset", "check", "status", "severity", "detail"])
    counts = frame.status.value_counts()
    summary = f"Checks: {len(frame)} — PASS {counts.get('PASS', 0)} / WARN {counts.get('WARN', 0)} / FAIL {counts.get('FAIL', 0)}"
    stage = "Stage: fast metadata/semantics" if fast else "Stage: full geometry/recomputation"
    report = pathlib.Path(directory) / ("audit_report_fast.md" if fast else "audit_report.md")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(f"# Data Audit Report\n\n{summary}\n\n{stage}\n\n{_markdown_table(frame)}", encoding="utf-8")
    return report


def update_baseline(source_root):
    counts = {"admin:states": len(gpd.read_file(source_root / "administrative" / "india_states_lgd.geojson")),
              "admin:districts": len(gpd.read_file(source_root / "administrative" / "india_districts_lgd.geojson")),
              "admin:subdistricts": len(gpd.read_file(source_root / "administrative" / "india_subdistricts_lgd.gpkg"))}
    counts.update({f"villages:{slug}_soi_villages": _parquet_rows(path) for slug, path in village_files(source_root).items()})
    counts.update(collect_counts(source_root))
    path = source_root / "audit_baseline.json"
    path.write_text(json.dumps(counts, indent=1, sort_keys=True))
    print(f"baseline written: {len(counts)} series -> {path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fast", action="store_true", help="only the checks that take seconds (no village files, no highway graph)")
    ap.add_argument("--fail-on-warn", action="store_true")
    ap.add_argument("--update-baseline", action="store_true", help="rewrite data/audit_baseline.json from the current data")
    ap.add_argument("--data-dir", type=pathlib.Path, default=DATA_DIR)
    ap.add_argument("--cache-dir", type=pathlib.Path, default=REPO_ROOT / "outputs" / "cache", help="highway-graph cache")
    ap.add_argument("--report-dir", type=pathlib.Path, default=REPO_ROOT / "docs")
    args = ap.parse_args()
    if args.update_baseline:
        update_baseline(args.data_dir)
        return
    results = run_audit(args.data_dir, fast=args.fast, cache_dir=args.cache_dir)
    n_fail, n_warn = (sum(r["status"] == status for r in results) for status in ("FAIL", "WARN"))
    print(f"\n==== AUDIT: {len(results)} checks | {len(results) - n_fail - n_warn} PASS | {n_warn} WARN | {n_fail} FAIL ====")
    print(f"report -> {write_report(results, args.report_dir, fast=args.fast)}")
    if n_fail or (args.fail_on_warn and n_warn):
        sys.exit(1)


if __name__ == "__main__":
    main()
