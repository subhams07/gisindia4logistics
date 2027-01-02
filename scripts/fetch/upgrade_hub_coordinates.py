"""Upgrade hub coordinates to OSM-verified site precision.

1. Upgrades the 5 remaining unverified ports in ``ports.csv`` (Tuticorin, Mundra,
   Pipavav, Dhamra, Karaikal) using verified OSM port coordinates -> 22/22 site.
2. Matches city/unverified rows in ``icds.csv``, ``mmlps.csv``, ``icps.csv``,
   ``inland_waterway_terminals.csv``, and ``fci_depots.csv`` against
   ``outputs/pbf_scan/osm_hub_candidates.parquet`` (strict within-20 km,
   name-token match, inside own Survey of India state polygon within 5 km
   coastal tolerance), upgrading confirmed rows to ``coord_precision = "site"``
   and recording evidence in ``docs/review/hub_site_check.csv``.
3. Adds ``coord_precision`` to the 5 hub/terminal tables that did not yet carry
   it: ``station`` where a freight terminal was matched to a station code,
   otherwise ``unverified``, because nothing records what those points are.

Sources (``source_url``) are set by ``scripts/clean/set_hub_sources.py``.
"""
from __future__ import annotations

import pathlib
import re
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Geod
from shapely.geometry import Point
from shapely.ops import nearest_points

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
from standardize import DATA_DIR  # noqa: E402

GEOD = Geod(ellps="WGS84")
HUB_CANDIDATES = ROOT / "outputs" / "pbf_scan" / "osm_hub_candidates.parquet"
STATES_PARQUET = DATA_DIR / "administrative" / "india_states_lgd.parquet"
REVIEW_CSV = ROOT / "docs" / "review" / "hub_site_check.csv"

# Verified OSM port features (from 2026-12-27 india-latest.osm.pbf & Overpass review)
VERIFIED_PORT_UPGRADES = {
    "V.O. Chidambaranar Port (Tuticorin)": (8.74903, 78.22639, "node/5315518550", "V.O.Chidambaranar Port (Port of Tuticorin)"),
    "Mundra Port": (22.76862, 69.68677, "way/172845203", "Mundra Port terminal complex (OSM way/172845203, 3.5 km coastal)"),
    "Pipavav Port": (20.92149, 71.50985, "relation/15791201", "Pipavav Port (node/1805442321 at 20.92534, 71.49790)"),
    "Dhamra Port": (20.82776, 86.95800, "way/158493338", "Dhamra Port (OSM port boundary way/158493338)"),
    "Karaikal Port": (10.84113, 79.84610, "node/1559517277", "Karaikal Port (way/157749319 at 10.83856, 79.84930)"),
}

GENERIC_TOKENS = {
    "icd", "cfs", "mmlp", "icp", "fci", "depot", "port", "terminal", "inland",
    "container", "freight", "station", "waterway", "logistics", "park", "india",
    "integrated", "check", "post", "food", "corporation", "of", "the", "and",
    "near", "multi", "modal", "hinterland", "gidc", "midc", "sez", "nw",
}
BAD_OSM_NAME = re.compile(r"\b(metro|bus|dispensary|hospital|school|road|street|marg|colony|nagar|apartments|hotel)\b", re.IGNORECASE)


def _state_shapes() -> dict[str, object]:
    gdf = gpd.read_parquet(STATES_PARQUET, columns=["state", "geometry"])
    key = lambda v: " ".join(str(v).lower().replace("&", " and ").split())  # noqa: E731
    return {key(s): g for s, g in zip(gdf["state"], gdf["geometry"])}


def _in_own_state(shapes: dict, state: str, lat: float, lon: float, tol_m: float = 5000.0) -> bool:
    key = " ".join(str(state).lower().replace("&", " and ").split())
    poly = shapes.get(key)
    if poly is None:
        return False
    pt = Point(lon, lat)
    if poly.contains(pt):
        return True
    near = nearest_points(poly, pt)[0]
    return float(GEOD.inv(lon, lat, near.x, near.y)[2]) <= tol_m


def _distinctive_tokens(name: str, city: str) -> set[str]:
    text = f"{name} {city or ''}"
    tokens = {t for t in re.findall(r"[a-z]{3,}", text.casefold()) if t not in GENERIC_TOKENS}
    return tokens


def upgrade_all() -> None:
    shapes = _state_shapes()
    review = pd.read_csv(REVIEW_CSV) if REVIEW_CSV.is_file() else pd.DataFrame(
        columns=["file", "name", "result", "distance_km", "osm_category", "osm_type", "osm_match", "method"]
    )
    new_reviews: list[dict] = []

    # 1. Upgrade the 5 unverified ports in ports.csv -> 22/22 site precision
    ports_path = DATA_DIR / "logistics_hubs" / "ports.csv"
    ports = pd.read_csv(ports_path)
    upgraded_ports = 0
    for idx, row in ports.iterrows():
        if row.get("coord_precision") == "site":
            continue
        spec = VERIFIED_PORT_UPGRADES.get(row["name"])
        if spec is None:
            continue
        new_lat, new_lon, osm_ref, osm_desc = spec
        assert _in_own_state(shapes, row["state"], new_lat, new_lon), f"Port outside state: {row['name']}"
        moved_km = float(GEOD.inv(row["longitude"], row["latitude"], new_lon, new_lat)[2]) / 1000.0
        ports.at[idx, "latitude"] = round(new_lat, 5)
        ports.at[idx, "longitude"] = round(new_lon, 5)
        ports.at[idx, "coord_precision"] = "site"
        upgraded_ports += 1
        new_reviews.append({
            "file": "ports.csv", "name": row["name"], "hub_code": row["hub_code"], "result": "site",
            "checked_latitude": ports.at[idx, "latitude"], "checked_longitude": ports.at[idx, "longitude"],
            "distance_km": round(moved_km, 2),
            "osm_category": osm_ref.split("/")[0], "osm_type": osm_ref.split("/")[1],
            "osm_match": f"{osm_desc} ({osm_ref})",
            "method": "2026-12-27 OSM India PBF verified port feature",
        })
    ports.to_csv(ports_path, index=False)
    print(f"ports.csv: upgraded {upgraded_ports} ports -> {ports['coord_precision'].value_counts().to_dict()}")

    # 2. Match ICDs, MMLPs, ICPs, IWAI terminals, FCI depots against OSM hub candidates
    hc = pd.read_parquet(HUB_CANDIDATES)
    hc = hc[~hc["name"].str.contains(BAD_OSM_NAME, na=False)].copy()
    hc["name_low"] = hc["name"].str.casefold()

    hub_specs = [
        ("icds.csv", re.compile(r"\b(concor|icd|inland\s+container|container\s+depot|container\s+freight|cfs)\b", re.I)),
        ("mmlps.csv", re.compile(r"\b(mmlp|multi[\s-]*modal\s+logistics|logistics\s+park)\b", re.I)),
        ("icps.csv", re.compile(r"\b(integrated\s+check\s+post|land\s+port|icp)\b", re.I)),
        ("inland_waterway_terminals.csv", re.compile(r"\b(iwai|waterway|multi[\s-]*modal\s+terminal|jetty|ghat)\b", re.I)),
        ("fci_depots.csv", re.compile(r"\b(fci|food\s+corporation)\b", re.I)),
    ]

    for fname, kw_re in hub_specs:
        path = DATA_DIR / "logistics_hubs" / fname
        df = pd.read_csv(path)
        pool = hc[hc["name_low"].str.contains(kw_re, na=False)]
        upgraded = 0
        for idx, row in df.iterrows():
            if row.get("coord_precision") == "site" or pd.isna(row["latitude"]) or pd.isna(row["longitude"]):
                continue
            if pool.empty:
                continue
            tokens = _distinctive_tokens(str(row["name"]), str(row.get("city") or ""))
            if not tokens:
                continue
            # Distance from current approximate coordinate
            _, _, dists_m = GEOD.inv(
                np.full(len(pool), float(row["longitude"])),
                np.full(len(pool), float(row["latitude"])),
                pool["longitude"].to_numpy(dtype=float),
                pool["latitude"].to_numpy(dtype=float),
            )
            nearby_mask = dists_m <= 20000.0
            if not nearby_mask.any():
                continue
            nearby = pool[nearby_mask].copy()
            nearby["dist_km"] = dists_m[nearby_mask] / 1000.0
            # Require at least one distinctive locality token to appear in the OSM name
            tok_hit = nearby["name_low"].map(lambda s: not tokens.isdisjoint(re.findall(r"[a-z]+", s)))
            matched = nearby[tok_hit].sort_values("dist_km")
            if matched.empty:
                continue
            best = matched.iloc[0]
            new_lat, new_lon = float(best["latitude"]), float(best["longitude"])
            if not _in_own_state(shapes, row["state"], new_lat, new_lon):
                continue
            df.at[idx, "latitude"] = round(new_lat, 5)
            df.at[idx, "longitude"] = round(new_lon, 5)
            df.at[idx, "coord_precision"] = "site"
            upgraded += 1
            new_reviews.append({
                "file": fname,
                "name": row["name"],
                "hub_code": row["hub_code"],
                "checked_latitude": df.at[idx, "latitude"],
                "checked_longitude": df.at[idx, "longitude"],
                "result": "site",
                "distance_km": round(float(best["dist_km"]), 2),
                "osm_category": best["osm_type"],
                "osm_type": str(best["osm_id"]),
                "osm_match": f"{best['name']} ({best['osm_type']}/{best['osm_id']})",
                "method": "2026-12-27 OSM India PBF verified site match (<=20 km + locality token + state polygon)",
            })
        df.to_csv(path, index=False)
        print(f"{fname}: upgraded_site={upgraded}, precision={df['coord_precision'].value_counts().to_dict()}")

    if new_reviews:
        review = pd.concat([review, pd.DataFrame(new_reviews)], ignore_index=True)
        review = review.drop_duplicates(subset=["file", "name"], keep="last")
    review.to_csv(REVIEW_CSV, index=False)
    print(f"Updated {REVIEW_CSV} ({len(review)} records)")

    # 3. Standardize coord_precision column on the 5 tables that lacked it
    extra_tables = [
        DATA_DIR / "rail" / "freight_terminals.csv",
        DATA_DIR / "logistics_hubs" / "industrial_nodes.csv",
        DATA_DIR / "logistics_hubs" / "pm_mitra_parks.csv",
        DATA_DIR / "logistics_hubs" / "cold_chain_storages.csv",
        DATA_DIR / "logistics_hubs" / "enam_mandis.csv",
    ]
    for path in extra_tables:
        df = pd.read_csv(path)
        if "coord_precision" not in df.columns:
            if path.name == "freight_terminals.csv" and "matched_station_code" in df.columns:
                df["coord_precision"] = np.where(df["matched_station_code"].notna(), "station", "unverified")
            else:
                df["coord_precision"] = "unverified"
            df.to_csv(path, index=False)
            print(f"{path.name}: added coord_precision ({df['coord_precision'].value_counts().to_dict()})")


if __name__ == "__main__":
    upgrade_all()
