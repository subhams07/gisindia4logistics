"""Fast C++-filtered PBF scan for (1) 2026 OSM Indian Railway stations (ODbL) and (2) logistics hub sites.

Uses osmium.FileProcessor with C++ TagFilter/KeyFilter so only matching entities cross into Python.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

import numpy as np
import osmium
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
from standardize import DATA_DIR  # noqa: E402

PBF = DATA_DIR / "raw" / "osm" / "india-latest.osm.pbf"
OUT_DIR = ROOT / "outputs" / "pbf_scan"

HUB_KEYWORDS = re.compile(
    r"\b(concor|icd|inland\s+container|container\s+depot|container\s+freight|cfs|mmlp|"
    r"multi[\s-]*modal\s+logistics|dhamra\s+port|karaikal\s+port|mundra\s+port|pipavav|"
    r"chidambaranar|tuticorin\s+port|iwai|inland\s+waterway|waterway\s+terminal|"
    r"integrated\s+check\s+post|land\s+port|icp\b|fci\s+depot|fci\s+godown|food\s+corporation)\b",
    re.IGNORECASE,
)


STATION_VALUES = ("station", "halt")
STATION_TAGS = ("railway", "public_transport", "train", "ref", "railway:ref", "operator", "network", "station")


def _station_record(osm_type: str, osm_id: int, tags, lat: float, lon: float) -> dict:
    record = {key.replace(":", "_"): (tags.get(key) or "").strip() for key in STATION_TAGS}
    record["station_tag"] = record.pop("station")
    record.update(osm_type=osm_type, osm_id=int(osm_id),
                  name=" ".join((tags.get("name:en") or tags.get("name") or "").split()),
                  latitude=round(float(lat), 6), longitude=round(float(lon), 6))
    return record


def _is_station(tags) -> bool:
    return tags.get("railway") in STATION_VALUES or tags.get("public_transport") == "station"


def scan_stations(pbf: pathlib.Path = PBF, out_dir: pathlib.Path = OUT_DIR) -> pd.DataFrame:
    """Every station and halt, whether mapped as a node, a way (building, area) or a relation, with or without a code.

    Major junctions (Varanasi, Madurai, Coimbatore) are mapped as areas, so nodes alone are not enough.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = osmium.filter.TagFilter(*(("railway", v) for v in STATION_VALUES), ("public_transport", "station"))
    records = [_station_record("node", n.id, n.tags, n.location.lat, n.location.lon)
               for n in osmium.FileProcessor(str(pbf), osmium.osm.NODE).with_filter(keep) if n.location.valid()]
    small = out_dir / "station_areas.osm.pbf"
    with osmium.BackReferenceWriter(str(small), ref_src=str(pbf), overwrite=True, relation_depth=1) as writer:
        for obj in osmium.FileProcessor(str(pbf), osmium.osm.WAY | osmium.osm.RELATION).with_filter(keep):
            (writer.add_way if obj.is_way() else writer.add_relation)(obj)
    centres: dict[int, tuple[float, float]] = {}
    for obj in osmium.FileProcessor(str(small)).with_locations():
        if obj.is_way():
            points = [(n.lat, n.lon) for n in obj.nodes if n.location.valid()]
            if not points:
                continue
            lats, lons = zip(*points)
            centres[obj.id] = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
            if _is_station(obj.tags):
                records.append(_station_record("way", obj.id, obj.tags, *centres[obj.id]))
        elif obj.is_relation() and _is_station(obj.tags):
            members = [centres[m.ref] for m in obj.members if m.type == "w" and m.ref in centres]
            if members:
                records.append(_station_record("relation", obj.id, obj.tags, *np.mean(members, axis=0)))
    stations = pd.DataFrame(records)
    stations.to_parquet(out_dir / "osm_stations_raw.parquet", index=False)
    print(f"  stations and halts: {stations.osm_type.value_counts().to_dict()}")
    return stations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stations-only", action="store_true", help="skip the logistics hub candidates")
    args = parser.parse_args()
    print(f"Pass 1: extracting stations and halts from {PBF.name} ...")
    st_df = scan_stations()
    if args.stations_only:
        return

    print(f"Pass 2: extracting logistics hub candidate nodes from {PBF.name} ...")
    # C++ KeyFilter skips 99% of untagged nodes before Python sees them
    name_filter = osmium.filter.KeyFilter("name", "name:en")
    hub_rows: list[dict] = []
    for n in osmium.FileProcessor(str(PBF), osmium.osm.NODE).with_filter(name_filter):
        if not n.location.valid():
            continue
        tags = n.tags
        name = " ".join((tags.get("name:en") or tags.get("name") or "").split())
        if not name:
            continue
        if (
            HUB_KEYWORDS.search(name)
            or tags.get("industrial") in ("port", "logistics", "depot", "warehouse")
            or tags.get("seamark:type") == "harbour"
            or tags.get("landuse") == "harbour"
        ):
            hub_rows.append({
                "osm_type": "node",
                "osm_id": int(n.id),
                "name": name,
                "tags": json.dumps({k: tags[k] for k in ("industrial", "landuse", "seamark:type", "amenity", "operator", "man_made", "building") if k in tags}),
                "latitude": round(float(n.location.lat), 6),
                "longitude": round(float(n.location.lon), 6),
            })
    print(f"  found {len(hub_rows):,} hub candidate nodes")

    print(f"Pass 3: extracting logistics hub candidate ways from {PBF.name} ...")
    # BackReferenceWriter filters ways first in C++ so only matching ways get node locations!
    hub_ways_pbf = OUT_DIR / "hub_ways.osm.pbf"
    with osmium.BackReferenceWriter(str(hub_ways_pbf), ref_src=str(PBF), overwrite=True) as writer:
        for w in osmium.FileProcessor(str(PBF), osmium.osm.WAY).with_filter(name_filter):
            tags = w.tags
            name = tags.get("name:en") or tags.get("name") or ""
            if (
                HUB_KEYWORDS.search(name)
                or tags.get("industrial") in ("port", "logistics", "depot")
                or tags.get("landuse") == "harbour"
                or tags.get("seamark:type") == "harbour"
            ):
                writer.add_way(w)
    way_count = 0
    for obj in osmium.FileProcessor(str(hub_ways_pbf)).with_locations():
        if obj.is_way():
            pts = [(n.lon, n.lat) for n in obj.nodes if n.location.valid()]
            if not pts:
                continue
            tags = obj.tags
            name = " ".join((tags.get("name:en") or tags.get("name") or "").split())
            hub_rows.append({
                "osm_type": "way",
                "osm_id": int(obj.id),
                "name": name,
                "tags": json.dumps({k: tags[k] for k in ("industrial", "landuse", "seamark:type", "amenity", "operator", "man_made", "building") if k in tags}),
                "latitude": round(float(np.mean([p[1] for p in pts])), 6),
                "longitude": round(float(np.mean([p[0] for p in pts])), 6),
            })
            way_count += 1
    print(f"  found {way_count:,} hub candidate ways")

    hub_df = pd.DataFrame(hub_rows)
    hub_df.to_parquet(OUT_DIR / "osm_hub_candidates.parquet", index=False)

    with_ref = st_df[st_df["ref"].str.len() > 0]
    ir_like = with_ref[~with_ref["station_tag"].isin(["subway", "light_rail", "monorail", "tram"])]
    cats = pd.read_csv(DATA_DIR / "rail" / "station_categories.csv", dtype={"station_code": "string"})
    cat_codes = set(cats["station_code"].dropna().str.strip().str.upper())
    osm_codes = set(ir_like["ref"].str.strip().str.upper())
    old_st = pd.read_csv(DATA_DIR / "rail" / "railway_stations.csv", dtype={"station_code": "string"})
    old_codes = set(old_st["station_code"].dropna().str.strip().str.upper())

    summary = {
        "total_osm_stations_and_halts": len(st_df),
        "with_ref": len(with_ref),
        "ir_like_with_ref": len(ir_like),
        "unique_osm_ir_codes": len(osm_codes),
        "category_codes_total": len(cat_codes),
        "category_codes_in_osm": len(cat_codes & osm_codes),
        "category_join_pct_osm_only": round(100.0 * len(cat_codes & osm_codes) / max(len(cat_codes), 1), 2),
        "old_codes_in_osm": len(old_codes & osm_codes),
        "new_codes_in_osm_not_in_old": len(osm_codes - old_codes),
        "hub_candidates_total": len(hub_df),
    }
    (OUT_DIR / "scan_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
