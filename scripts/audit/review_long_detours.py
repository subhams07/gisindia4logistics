"""review_long_detours.py — Evidence for every long modelled detour in the Stage 4 travel summary.

A district's route to its nearest facility is a long detour when the modelled road
distance is over 3x the straight line and more than 100 km longer (the MCP tools'
long_detour caveat; audit_all.long_detours). Each one is either real (terrain,
water, a border, the Siliguri corridor) or a limitation of the strategic NH graph.

For each, this measures the shortest route on the full OpenStreetMap road network
of motorway, trunk, primary, secondary and tertiary roads (and their slip roads),
from the same district point (representative point of the LGD polygon) to the
same facility, and writes docs/review/nh_long_detours.csv:

    state, district, facility, facility_name, straight_km, road_km, osm_road_km, reason

reason starts with
  "real"       when the full road network is no more than 20% shorter than the modelled
               route: no road avoids the detour;
  "network"    when it is shorter: the route needs roads below the strategic network
               (state and district roads) for long stretches;
  "unverified" when the full network gives no route within the modelled distance (the
               district point may snap to a disconnected road, or the route crosses a border).
audit_all.audit_route_detours fails on any long detour missing from the list.

Usage (after stage4_generate; reads the extract fill_nh_gaps.py used, cached by osm_extract.py):
    python scripts/audit/review_long_detours.py
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse.csgraph import dijkstra

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "fetch"))
from scripts.analyze.nh_travel_matrix import HUB_FILES  # noqa: E402
from scripts.audit.audit_all import DETOUR_REVIEW, long_detours  # noqa: E402
from scripts.clean import graph_builder as gb  # noqa: E402
from scripts.clean.standardize import DATA_DIR, national_highways_only  # noqa: E402
from osm_extract import OsmRoads  # noqa: E402

REAL_SHARE = 0.8  # the full network within 20% of the modelled route: the detour is real
SNAP_KM = 25.0  # a point further than this from any OSM road gets no figure


def district_points(data_dir: pathlib.Path) -> dict:
    """(state, district) -> representative point in EPSG:7755, as Stage 4 computes it."""
    districts = gpd.read_parquet(data_dir / "administrative" / "india_districts_lgd.parquet").to_crs(gb.PROJ_EPSG)
    points = districts.geometry.representative_point()
    return {(s, d): (p.x, p.y) for s, d, p in zip(districts["state"], districts["district"], points)}


def facility_points(data_dir: pathlib.Path, kind: str) -> pd.DataFrame:
    """name -> candidate points (EPSG:7755) for one facility kind."""
    if kind == "expressway":
        nh = national_highways_only(gpd.read_parquet(data_dir / "roads" / "india_nh_network.parquet"))
        nh = nh[nh.highway == "motorway"].to_crs(gb.PROJ_EPSG)
        mid = nh.geometry.interpolate(0.5, normalized=True)
        label = nh["nh"].astype(str)
        names = nh["name"].where(nh["name"].notna(), label.where(label.str.startswith("NE"), "NE " + label))
        return pd.DataFrame({"name": names.to_numpy(), "x": mid.x.to_numpy(), "y": mid.y.to_numpy()})
    relative, name_col = HUB_FILES[kind]
    frame = pd.read_csv(data_dir / relative).dropna(subset=["latitude", "longitude"])
    pts = gpd.points_from_xy(frame.longitude, frame.latitude, crs=4326).to_crs(gb.PROJ_EPSG)
    return pd.DataFrame({"name": frame[name_col].to_numpy(), "x": pts.x, "y": pts.y})


def reason_for(row) -> str:
    """The review reason from the full-network figure (see the module docstring)."""
    if not np.isfinite(row.osm_road_km):
        return ("unverified: no route on the full road network within the modelled distance from the district "
                "point (it may snap to a disconnected road, or the shorter route crosses a border); treat as real")
    if row.osm_road_km >= REAL_SHARE * row.road_km:
        return (f"real: the full road network (motorway to tertiary) gives {row.osm_road_km:,.0f} km against "
                f"{row.road_km:,.0f} km modelled; terrain, water or a border")
    return (f"network: the full road network gives {row.osm_road_km:,.0f} km against {row.road_km:,.0f} km "
            f"modelled; the shorter route runs on state or district roads outside the strategic graph")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pbf", type=pathlib.Path, default=None, help="OSM extract (default: osm_extract.py's cache)")
    ap.add_argument("--work-dir", type=pathlib.Path, default=None)
    ap.add_argument("--analysis-dir", type=pathlib.Path, default=DATA_DIR / "analysis")
    ap.add_argument("--output", type=pathlib.Path, default=DETOUR_REVIEW)
    args = ap.parse_args()

    summary = pd.read_csv(args.analysis_dir / "nh_district_travel_time_summary.csv")
    flagged = long_detours(summary)
    names = summary.set_index(["state", "district"])
    flagged["facility_name"] = [names.at[(s, d), f"nearest_{f}_name"]
                                for s, d, f in zip(flagged.state, flagged.district, flagged.facility)]
    print(f"{len(flagged)} long detours in {flagged[['state', 'district']].drop_duplicates().shape[0]} districts")

    osm = OsmRoads.from_pbf(args.pbf, args.work_dir)
    origins = district_points(DATA_DIR)
    facilities = {kind: facility_points(DATA_DIR, kind) for kind in flagged.facility.unique()}
    osm_km = np.full(len(flagged), np.nan)
    for (state, district), group in flagged.groupby(["state", "district"], sort=False):
        origin = np.array(origins[(state, district)])
        snap_o, src = osm.tree.query(origin)
        if snap_o / 1000 > SNAP_KM:
            continue
        targets = []
        for idx, row in group.iterrows():
            cands = facilities[row.facility]
            cands = cands[cands.name == row.facility_name]
            if cands.empty:
                continue
            xy = cands[["x", "y"]].to_numpy()
            point = xy[np.argmin(np.hypot(*(xy - origin).T))]  # the same-named one nearest the district
            snap_t, dst = osm.tree.query(point)
            if snap_t / 1000 <= SNAP_KM:
                targets.append((idx, int(dst), snap_t / 1000))
        if not targets:
            continue
        limit = float(group.road_km.max()) * 1.05
        dist = dijkstra(osm.graph, indices=int(src), limit=limit)
        for idx, dst, snap_t in targets:
            if np.isfinite(dist[dst]):
                osm_km[flagged.index.get_loc(idx)] = dist[dst] + snap_o / 1000 + snap_t
        print(f"  {state} / {district}: {len(targets)} facilities")
    flagged["osm_road_km"] = np.round(osm_km, 1)

    flagged["reason"] = flagged.apply(reason_for, axis=1)
    cols = ["state", "district", "facility", "facility_name", "straight_km", "road_km", "osm_road_km", "reason"]
    flagged = flagged.sort_values(["state", "district", "facility"])[cols]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    flagged.to_csv(args.output, index=False, lineterminator="\n")
    print(f"Wrote {len(flagged)} rows -> {args.output.relative_to(ROOT)}; "
          + ", ".join(f"{n} {k}" for k, n in flagged.reason.str.split(":").str[0].value_counts().items()))


if __name__ == "__main__":
    main()
