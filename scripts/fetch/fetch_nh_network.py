"""Fetch the National Highway network of India (numbered NH routes) from OSM.

Takes the ways whose ref names an NH (NH44, NH48, old-style NH4 ...) and classifies
each segment by NH number. Two sources:

  extract (default)  the OSM India extract cached by osm_extract.py: motorway, trunk,
                     primary, secondary and tertiary ways (no slip roads). Needs pyosmium.
  overpass           one India-bbox Overpass query for motorway, trunk and primary ways,
                     falling back to per-state queries (the 2026-08 snapshot came this way;
                     Overpass was not reachable from the cloud session later).

Writes data/roads/india_nh_network.geojson and its Parquet twin. It replaces the whole
layer, so run scripts/fetch/fill_nh_gaps.py afterwards to add the routing rows back.

Source: OpenStreetMap (ODbL).

Usage:
    python scripts/fetch/fetch_nh_network.py                      # whole India, from the extract
    python scripts/fetch/fetch_nh_network.py --source overpass --state Maharashtra
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

import numpy as np
import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "clean"))
from standardize import DATA_DIR, load_states, http_session, write_geojson  # noqa: E402

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
INDIA_BBOX = (6.0, 68.0, 37.5, 97.5)  # minlat, minlon, maxlat, maxlon
OUT = DATA_DIR / "roads" / "india_nh_network.geojson"


def overpass(query: str, timeout_s: int = 600) -> dict:
    import time
    last_err = None
    sess = http_session()
    for url in OVERPASS_URLS:
        for attempt in range(3):
            try:
                r = sess.post(url, data={"data": query}, timeout=timeout_s + 60)
                if r.status_code in (429, 502, 503):
                    last_err = f"HTTP {r.status_code} from {url}"
                    time.sleep(20 * (attempt + 1))
                    continue
                r.raise_for_status()
                return r.json()
            except requests.RequestException as e:
                last_err = e
                time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"Overpass failed: {last_err}")


def bbox_query(bbox, timeout_s=600):
    minlat, minlon, maxlat, maxlon = bbox
    return f"""
    [out:json][timeout:{timeout_s}];
    (
      way["highway"~"^(motorway|trunk|primary)$"]["ref"~"NH",i]({minlat},{minlon},{maxlat},{maxlon});
    );
    out body geom;
    """


def nh_from_ref(ref) -> str:
    """Extract clean NH route numbers from an OSM ref tag.

    Accepts 'NH44', 'old NH7', 'NH544;SH60' — returns '44;7;544' style. National Expressways
    ('NE-4', 'NE 8') are part of the national highway system and come back as 'NE4', 'NE8'.
    Tokens that don't parse as NH or NE routes are dropped."""
    if not ref:
        return ""
    parts = []
    for tok in re.split(r"[;,]", str(ref)):
        tok = tok.strip().upper().replace("OLD NH", "NH").replace("OLDNH", "NH")
        m = re.fullmatch(r"NH\s*-?(\d{1,4}[A-Z]?)", tok)
        if m and m.group(1):
            parts.append(m.group(1))
            continue
        m = re.fullmatch(r"NE\s*-?(\d{1,2})", tok)
        if m:
            parts.append(f"NE{int(m.group(1))}")
    return ";".join(dict.fromkeys(parts))


def to_features(data: dict) -> list[dict]:
    features = []
    for el in data.get("elements", []):
        if el.get("type") != "way" or "geometry" not in el:
            continue
        tags = el.get("tags", {})
        nh = nh_from_ref(tags.get("ref"))
        if not nh:
            continue
        coords = [[p["lon"], p["lat"]] for p in el["geometry"]]
        if len(coords) < 2:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "osm_id": el["id"],
                "name": tags.get("name"),
                "ref": tags.get("ref"),
                "nh": nh,
                "highway": tags.get("highway"),
            },
        })
    return features


EXTRACT_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary")


def features_from_extract(pbf=None, work=None) -> list[dict]:
    """NH-referenced ways of the cached OSM extract (osm_extract.py), unsimplified."""
    from osm_extract import OsmRoads

    osm = OsmRoads.from_pbf(pbf, work)
    features = []
    for k, (highway, name, ref) in enumerate(osm.way_tags):
        nh = nh_from_ref(ref)
        if not nh or highway not in EXTRACT_CLASSES:  # slip roads stay out, as with Overpass
            continue
        coords = osm.way_coords(k)
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords.tolist()},
            "properties": {"osm_id": int(osm.way_ids[k]), "name": name, "ref": ref, "nh": nh, "highway": highway},
        })
    return features


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=("extract", "overpass"), default="extract")
    ap.add_argument("--pbf", type=pathlib.Path, default=None, help="extract path (default: osm_extract.py's cache)")
    ap.add_argument("--state", help="overpass only: restrict to one state (uses committed state boundaries)")
    ap.add_argument("--simplify", type=float, default=0.0005, metavar="TOL",
                    help="line simplification tolerance, degrees (0.0005 ~ 50 m; 0 disables)")
    args = ap.parse_args()

    if args.source == "extract":
        if args.state:
            raise SystemExit("--state works with --source overpass only")
        write_layer(features_from_extract(args.pbf), args.simplify, OUT, "india")
        return

    if args.state:
        states = load_states()
        row = states[states["state"].str.lower() == args.state.lower()]
        if not len(row):
            raise SystemExit(f"state not found: {args.state}")
        bbox = tuple(row.total_bounds[i] for i in (1, 0, 3, 2))
        bboxes = [bbox]
        label = args.state.lower().replace(" ", "_")
    else:
        bboxes = [INDIA_BBOX]
        label = "india"

    all_features = []
    for bbox in bboxes:
        print(f"Querying Overpass for NH refs in {bbox} ...")
        try:
            data = overpass(bbox_query(bbox))
        except RuntimeError:
            if args.state:
                raise
            print("India-wide query failed; falling back to per-state queries ...")
            states = load_states()
            failed = []
            for _, row in states.iterrows():
                b = row.geometry.bounds  # (minx, miny, maxx, maxy)
                bbox_s = (b[1], b[0], b[3], b[2])
                print(f"  state query: {row['state']} {bbox_s}")
                try:
                    all_features.extend(to_features(overpass(bbox_query(bbox_s, 300))))
                except RuntimeError as e:
                    print(f"  WARN {row['state']}: {e}")
                    failed.append(row["state"])
            if failed:
                raise SystemExit(f"per-state fallback failed for {len(failed)} state(s): "
                                 f"{', '.join(failed)} — nothing written")
            data = None
        if data:
            all_features.extend(to_features(data))

    out = OUT if not args.state else OUT.with_name(f"{label}_nh_network.geojson")
    write_layer(all_features, args.simplify, out, label)


COASTAL_STATES = {"Andaman and Nicobar Islands", "Andhra Pradesh", "Dadra and Nagar Haveli and Daman and Diu", "Goa",
                  "Gujarat", "Karnataka", "Kerala", "Lakshadweep", "Maharashtra", "Odisha", "Puducherry",
                  "Tamil Nadu", "West Bengal"}
FOREIGN_MARGIN_KM = 1.0


def foreign_mask(lon, lat):
    """True where a point is across a land border: more than FOREIGN_MARGIN_KM outside the Survey of India
    outline of India, next to a state without a coast (or north of 25N in West Bengal, which borders Nepal,
    Bhutan and Bangladesh there). Nepal also numbers its highways NH01..NH80 (the extract's polygon reaches a
    few km past the border, and the 2026-08 Overpass box took ~19,900 km of them). Coastal points a
    simplified outline leaves out (NH27 in the Rann of Kutch) are not foreign."""
    import geopandas as gpd
    import shapely

    states = gpd.read_parquet(DATA_DIR / "administrative" / "india_states_lgd.parquet").to_crs(7755)
    india = states.union_all()
    shapely.prepare(india)
    points = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=4326).to_crs(7755)
    lat = np.asarray(lat)
    foreign = np.zeros(len(points), dtype=bool)
    out = np.flatnonzero(~shapely.contains_xy(india, points.x.to_numpy(), points.y.to_numpy()))
    if len(out):  # only the few points outside need a distance and a nearest state
        outside = points.values[out]
        outside_km = shapely.distance(india, outside) / 1000
        nearest = states["state"].to_numpy()[states.sindex.nearest(outside, return_all=False)[1]]
        land_border = ~np.isin(nearest, list(COASTAL_STATES)) | ((nearest == "West Bengal") & (lat[out] > 25))
        foreign[out] = (outside_km > FOREIGN_MARGIN_KM) & land_border
    return foreign


def drop_foreign(gdf):
    """The rows whose midpoint is across a land border (foreign_mask) removed."""
    mid = gdf.to_crs(7755).geometry.interpolate(0.5, normalized=True).to_crs(4326)
    foreign = foreign_mask(mid.x.to_numpy(), mid.y.to_numpy())
    print(f"Dropped {int(foreign.sum())} rows across a land border")
    return gdf[~foreign]


def write_layer(all_features: list[dict], simplify: float, out: pathlib.Path, label: str) -> None:
    """Dedupe by way, simplify like every NH layer so far, write the GeoJSON and its Parquet twin."""
    # dedupe ways (state fallback overlaps borders)
    seen = {}
    for f in all_features:
        seen[f["properties"]["osm_id"]] = f
    features = list(seen.values())
    print(f"NH segments: {len(features)} | distinct NH numbers: "
          f"{len({n for f in features for n in f['properties']['nh'].split(';') if n})}")

    import geopandas as gpd
    import shapely
    gdf = gpd.GeoDataFrame.from_features(features, crs=4326)
    if simplify > 0:
        gdf.geometry = gdf.geometry.simplify(simplify)
        gdf.geometry = shapely.set_precision(gdf.geometry, 1e-5)
        gdf.geometry = gdf.geometry.make_valid()
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty & (shapely.length(gdf.geometry.values) > 0)]
    gdf = drop_foreign(gdf).reset_index(drop=True)
    gdf.insert(0, "id", [str(i) for i in range(len(gdf))])
    features = json.loads(gdf.to_json())["features"]
    for f in features:
        f["id"] = f["properties"]["id"]
    fc = {"type": "FeatureCollection", "features": features, "name": f"{label}_nh_network",
          "attribution": "(c) OpenStreetMap contributors (ODbL)"}
    out.parent.mkdir(parents=True, exist_ok=True)
    write_geojson(out, fc)
    gpd.read_file(out).to_parquet(out.with_suffix(".parquet"), engine="pyarrow", compression="snappy", index=False)
    print(f"Wrote -> {out} ({len(features)} segments) and its Parquet twin")


if __name__ == "__main__":
    main()
