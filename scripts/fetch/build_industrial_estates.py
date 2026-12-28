"""Named industrial estates and parks from the India OpenStreetMap extract.

Step 1 scans ``data/raw/osm/india-latest.osm.pbf`` (ODbL) for named industrial areas and estate nodes and keeps the
raw rows in ``outputs/pbf_scan/osm_industrial_raw.parquet`` (about 20 minutes; reused with ``--reuse-scan``).
Step 2 decides which of them are estates and writes

    data/logistics_hubs/industrial_estates.csv and .parquet

The name decides. OSM tags a single factory, a power station, a port and an estate all as ``landuse=industrial``, so
size says nothing. A row is kept only if its name says it is an estate, park, zone or industrial township, or carries a
state agency's name (MIDC, GIDC, SIPCOT ...). Left out:
- defence, space and nuclear sites (DST Guidelines 2021; ``DEFENCE_PATTERN``, which the audit also applies);
- single plants, companies and depots;
- names that do not say which estate it is ("Industrial Area", "MIDC", "Phase 1");
- areas under 0.05 km2, which are mostly single buildings of small units.

State and district come from the Survey of India polygons, never from OSM. ``hub_code`` is kept for a known OSM object.
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
from standardize import DATA_DIR  # noqa: E402

EQUAL_AREA_CRS = "ESRI:102028"
DEFAULT_PBF = DATA_DIR / "raw" / "osm" / "india-latest.osm.pbf"
RAW_SCAN = ROOT / "outputs" / "pbf_scan" / "osm_industrial_raw.parquet"
OUT_CSV = DATA_DIR / "logistics_hubs" / "industrial_estates.csv"
OUT_PARQUET = OUT_CSV.with_suffix(".parquet")
MIN_AREA_SQKM = 0.05
SCAN_TAGS = ("name", "name:en", "landuse", "industrial", "place", "military", "operator", "owner")

AGENCIES = ("midc", "gidc", "sipcot", "riico", "kiadb", "hsiidc", "hsidc", "upsidc", "upsida", "apiic", "tsiic", "tgiic",
            "idco", "wbiidc", "sidco", "sidcul", "kinfra", "mpidc", "akvn", "biada", "jiada", "csidc", "psiec", "dsiidc")
_INDUSTRIAL = r"(?:indus?tr?(?:y|ial|ies)|indl\.?|industiral)"
ESTATE_PATTERN = re.compile(
    rf"\b(?:{'|'.join(AGENCIES)}|sez|special\s+economic\s+zone|export\s+processing\s+zone|export\s+promotion|imt|epip|"
    rf"focal\s+point|udh?yog\s*(?:nagar|vihar|puri)|"
    rf"{_INDUSTRIAL}\s+(?:model\s+|modern\s+|development\s+|growth\s+|co-?op(?:erative)?\s+)?"
    r"(?:areas?|estates?|parks?|zone|corridor|cluster|belt|town(?:ship)?|city|cent(?:re|er)|complex|sector|phase|layout|"
    r"colony|suburb|hub|region)|"
    r"growth\s+cent(?:re|er)|logistics?\s+(?:park|hub|zone|city)|"
    r"(?:textile|apparel|(?:mega\s+)?food|pharma|software|leather|plastics?|auto(?:motive)?|electronics?|hardware|msme|"
    r"technology|aerospace)\s+park|auto\s+cluster|pharma\s+city|electronics?\s+(?:city|manufacturing\s+cluster)|"
    r"leather\s+complex|medtech\s+zone|okhla\s+ph(?:ase)?[\s-]+i{1,3}|ida\s+jeedimetla)\b",
    re.IGNORECASE,
)
DEFENCE_PATTERN = re.compile(
    r"\b(?:defen[cs]e|ordnance|ordinance|naval|navy|army|military|air\s*force|armou?red|ammunition|explosives?|missiles?|"
    r"cantonment|cantt|garrison|bsf|crpf|cisf|itbp|drdo|vrde|nstl|dockyard|dock\s+yard|shipyard|shipbuilders|"
    r"hal|hindustan\s+aeronautics|sukhoi|tejas|bharat\s+dynamics|bharat\s+electronics|bdl|beml|earth\s+movers|midhani|"
    r"mazagon|cordite|rifle|gun\s+(?:factory|carriage)|small\s+arms|tank\s+factory|heavy\s+vehicles\s+factory|penetrator|"
    r"aeronautical\s+development|aerospace\s+laborator(?:y|ies)|radar|"
    r"barc|bhabha|atomic|nuclear|npcil|igcar|heavy\s+water|rare\s+earths?|kudankulam|"
    r"isro|iprc|space\s+(?:research|cent(?:re|er)|network)|propulsion|sriharikota)\b",
    re.IGNORECASE,
)
SINGLE_SITE_PATTERN = re.compile(
    r"\b(?:plant|power|thermal|refinery|factory|mills?|works|limited|ltd|pvt|llp|company|godown|workshop|unit|quarry|mines?|"
    r"kiln|solar|substation|sub\s+station|sewage|stp|etp|treatment|landfill|depot|foundry|smelter|bus|metro|glsr|chowk|junction|"
    r"gate|parking|school|hospital|temple|police|canteen|quarters?|colony|slums?)\b",
    re.IGNORECASE,
)
# What is left of a name after these words says which estate it is.
GENERIC_WORDS = re.compile(
    rf"\b(?:{'|'.join(AGENCIES)}|ricco|{_INDUSTRIAL}|areas?|estates?|parks?|zone|sez|special|economic|corridor|cluster|town(?:ship)?|"
    r"complex|sector|phase|ph|layout|new|old|additional|integrated|smart|hub|nagar|cooperative|coop|municipal|muncipal|"
    r"government|general|mega|mini|it|food|textile|logistics?|epip|focal|point|growth|cent(?:re|er)|i{1,3}|iv|vi{0,3}|"
    r"north|south|east|west|the|and|of|[a-z]|\d+)\b",
    re.IGNORECASE,
)


def estate_name_problem(name: str) -> str | None:
    """Why a name is not a named industrial estate; None when it is one."""
    if not any("a" <= ch <= "z" for ch in name.casefold()):
        return "no Latin name"
    if DEFENCE_PATTERN.search(name):
        return "defence, space or nuclear"
    if not ESTATE_PATTERN.search(name):
        return "name does not say estate"
    if SINGLE_SITE_PATTERN.search(name) or name.count(",") >= 2:
        return "single site"
    if not re.search(r"[a-z]", GENERIC_WORDS.sub(" ", name.casefold())):
        return "generic name"
    return None


def same_estate_key(name: str) -> str:
    """Spellings of one estate share a key: "SIPCOT Perundurai" and "Perundurai SIPCOT", "Area - I" and "Area 1"."""
    words = re.sub(r"[^a-z0-9]+", " ", re.sub(r"[()]", " ", name.casefold())).split()
    numbers = {"i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6"}
    kept = {numbers.get(w, w) for w in words if w.isdigit() or len(w) == 1 or w in numbers or not GENERIC_WORDS.fullmatch(w)}
    return " ".join(sorted(kept)) if kept else " ".join(sorted(words))


def classify_estate(name: str) -> str:
    low = name.casefold()
    if re.search(r"\bsez\b|special\s+economic|export\s+processing", low):
        return "sez"
    if "logistic" in low:
        return "logistics_park"
    for agency in AGENCIES:
        if re.search(rf"\b{agency}\b", low):
            return f"state_industrial_estate ({agency.upper()})"
    if re.search(r"\bimt\b|industrial\s+(?:model|modern)\s+township", low):
        return "industrial_model_township"
    return "industrial_estate"


def scan_pbf(pbf_path: pathlib.Path) -> pd.DataFrame:
    """Every named industrial area, and every named place or industrial node whose name says estate."""
    import osmium
    from shapely import wkb

    if not pbf_path.is_file():
        raise FileNotFoundError(f"OSM extract not found: {pbf_path}")
    factory, rows = osmium.geom.WKBFactory(), []
    objects = (osmium.FileProcessor(str(pbf_path))
               .with_areas(osmium.filter.KeyFilter("landuse", "industrial"))
               .with_filter(osmium.filter.KeyFilter("name", "name:en"))
               .with_filter(osmium.filter.KeyFilter("landuse", "industrial", "place")))
    for obj in objects:
        tags = obj.tags
        industrial = tags.get("landuse") == "industrial" or "industrial" in tags
        if obj.is_area() and industrial:
            try:
                geometry = wkb.loads(factory.create_multipolygon(obj), hex=True)
            except RuntimeError:  # an area OSM has not closed
                continue
            kind, osm_id = ("way" if obj.from_way() else "relation"), obj.orig_id()
        elif obj.is_node() and obj.location.valid():
            if not (industrial or "place" in tags) or not ESTATE_PATTERN.search(tags.get("name:en") or tags.get("name")):
                continue
            geometry, kind, osm_id = shapely.Point(obj.location.lon, obj.location.lat), "node", obj.id
        else:
            continue
        rows.append({"osm_kind": kind, "osm_id": int(osm_id), "wkb": geometry.wkb, **{t: tags.get(t) for t in SCAN_TAGS}})
    raw = pd.DataFrame(rows)
    RAW_SCAN.parent.mkdir(parents=True, exist_ok=True)
    raw.to_parquet(RAW_SCAN)
    return raw


def select_estates(raw: pd.DataFrame, districts: gpd.GeoDataFrame, known_codes: dict[str, str]) -> pd.DataFrame:
    english, local = raw["name:en"].astype("string"), raw["name"].astype("string")
    frame = gpd.GeoDataFrame(
        {"name": english.fillna(local).fillna("").str.split().str.join(" "), "osm_kind": raw["osm_kind"],
         "osm_id": raw["osm_id"].astype("int64"), "operator": raw["operator"].astype("string").str.split().str.join(" ")},
        geometry=shapely.make_valid(shapely.from_wkb(raw["wkb"])), crs=4326)
    # A defence operator or a military tag rules a row out whatever its name says.
    frame["problem"] = frame["name"].map(estate_name_problem)
    closed = raw["military"].notna() | frame["operator"].fillna("").str.contains(DEFENCE_PATTERN)
    frame.loc[closed.to_numpy(), "problem"] = "defence, space or nuclear"
    node = frame["osm_kind"] == "node"
    frame["area_sqkm"] = (frame.to_crs(EQUAL_AREA_CRS).area / 1e6).round(3).where(~node)
    frame.loc[frame["problem"].isna() & (frame["area_sqkm"] < MIN_AREA_SQKM), "problem"] = "too small"
    print(frame["problem"].fillna("kept").value_counts().to_string())

    frame = frame[frame["problem"].isna()].copy()
    frame["geometry"] = frame.to_crs(7755).geometry.representative_point().to_crs(4326)
    frame["longitude"], frame["latitude"] = frame.geometry.x.round(5), frame.geometry.y.round(5)
    frame = gpd.sjoin(frame, districts, how="inner", predicate="within")
    frame = frame[~frame.index.duplicated()].copy()

    # One row per estate in a district: the largest polygon, else the node.
    frame["_name"] = frame["name"].map(same_estate_key)
    frame = (frame.sort_values(["area_sqkm", "osm_id"], ascending=[False, True], kind="mergesort")
             .drop_duplicates(["state", "district", "_name"])
             .sort_values(["state", "district", "name", "osm_id"], kind="mergesort").reset_index(drop=True))
    frame["source_url"] = "https://www.openstreetmap.org/" + frame["osm_kind"] + "/" + frame["osm_id"].astype("string")
    number = max((int(code.split("-")[1]) for code in known_codes.values()), default=0)
    codes = []
    for url in frame["source_url"]:
        if url not in known_codes:
            number += 1
        codes.append(known_codes.get(url, f"EST-{number:04d}"))
    frame["hub_code"], frame["hub_type"], frame["coord_precision"] = codes, "industrial_estate", "site"
    frame["estate_type"] = frame["name"].map(classify_estate)
    frame["district_code"] = frame["district_code"].astype("Int64")
    return pd.DataFrame(frame[["hub_code", "name", "hub_type", "estate_type", "state", "district", "district_code", "latitude",
                               "longitude", "area_sqkm", "coord_precision", "operator", "osm_id", "source_url"]])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pbf", type=pathlib.Path, default=DEFAULT_PBF)
    parser.add_argument("--reuse-scan", action="store_true", help=f"start from {RAW_SCAN.relative_to(ROOT).as_posix()}")
    args = parser.parse_args()
    raw = pd.read_parquet(RAW_SCAN) if args.reuse_scan else scan_pbf(args.pbf)
    districts = gpd.read_parquet(DATA_DIR / "administrative" / "india_districts_lgd.parquet",
                                 columns=["state", "district", "district_code", "geometry"])
    known = {}
    if OUT_CSV.is_file():
        before = pd.read_csv(OUT_CSV)
        known = dict(zip(before["source_url"], before["hub_code"]))
    estates = select_estates(raw, districts, known)
    if estates["hub_code"].duplicated().any():
        raise SystemExit("duplicate hub_code")
    estates.to_csv(OUT_CSV, index=False, lineterminator="\n")
    estates.to_parquet(OUT_PARQUET, index=False, compression="zstd")
    print(f"{len(estates)} estates -> {OUT_CSV}")


if __name__ == "__main__":
    main()
