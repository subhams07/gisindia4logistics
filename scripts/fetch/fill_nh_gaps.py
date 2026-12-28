"""fill_nh_gaps.py — Close gaps in the National Highway routing graph with real OSM road links.

The NH layer (fetch_nh_network.py) keeps only OSM ways whose `ref` names an NH.
Where a stretch lacks that ref (often a bridge or a new alignment), or an NH
meets another road the layer leaves out, the routing graph breaks and modelled
routes detour for hundreds of kilometres (North Goa to Mormugao was 546 km for
22 km straight: the Zuari bridge of NH66 carries no ref in OSM).

First, the NH-referenced OSM ways of the extract that no row of the layer covers (mapped or
retagged since the layer was fetched, or tagged below primary) are added as they are, stretch by
stretch (missing_nh_stretches). Then, repeated until a round adds nothing:
1. Build the routing graph (graph_builder) from the NH rows plus the links
   added so far, and list its loose ends: nodes with one physical neighbour.
2. For each loose end, the "stranded" graph nodes nearby: those whose graph
   distance from it exceeds max(STRANDED_RATIO x straight line,
   straight line + STRANDED_EXTRA_KM), or that it cannot reach at all.
3. Find the shortest real road path from the loose end to a stranded node,
   trying two tiers in order (TIERS):
   - local: within 5 km, on any main road (motorway to tertiary and slip
     roads), accepted up to max(2 x straight line, straight line + 2 km), 10 km;
   - major: within 30 km, on motorway, trunk and primary roads only, accepted
     up to max(1.5 x straight line, straight line + 3 km), 45 km (an NH that
     OSM maps without its ref, such as Bhalukpong to Bomdila).
   Only roads that really join the two points are added, so nothing crosses a
   river or estuary that has no bridge.
4. Append each OSM way on an accepted path, cut to the stretch the path uses,
   as a row with `gap_fill: true`. `nh` comes only from the way's own ref, so
   a state road is never labelled an NH. Slip roads take their main class.
Both kinds of row carry `gap_fill: true` (the review list's `kind` tells them apart).

Readers that mean "the National Highways" (village distance to an NH, the
expressway layer) skip `gap_fill` rows; the routing graph uses them.
The review list of every link goes to docs/review/nh_gap_links.csv (graph_km_before blank:
no route within NH_LIMIT_KM on the graph before the link).

Source: OpenStreetMap (ODbL), the India extract that osm_extract.py downloads and caches
(download.openstreetmap.fr; Overpass cannot serve the full road network). Needs pyosmium.

Usage:
    python scripts/fetch/fill_nh_gaps.py            # downloads the extract on first use (osm_extract.py)
Re-running replaces the earlier links (rows with gap_fill) rather than adding to them.
"""
from __future__ import annotations

import argparse
import csv
import json
import pathlib
import sys
import time

import numpy as np
import scipy.sparse as sp
from pyproj import Geod, Transformer
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
sys.path.insert(0, str(ROOT / "scripts" / "fetch"))
import graph_builder as gb  # noqa: E402
from fetch_nh_network import foreign_mask, nh_from_ref  # noqa: E402
from standardize import DATA_DIR  # noqa: E402
from osm_extract import ROAD_CLASSES, OsmRoads, road_class  # noqa: E402

MAJOR_CLASSES = ("motorway", "trunk", "primary")
STRANDED_RATIO = 5.0
STRANDED_EXTRA_KM = 5.0
# Two tiers of links, tried in order for each loose end. A target within the tier's radius is
# "stranded" when its graph distance exceeds max(STRANDED_RATIO x straight, straight + STRANDED_EXTRA_KM);
# the path is accepted when at most min(max_km, max(ratio x straight, straight + extra_km)).
#   local: any main road (motorway to tertiary), the short joins (a bridge without a ref, a slip road).
#   major: motorway, trunk and primary only, for longer stretches OSM maps without an NH ref.
TIERS = {
    "local": dict(classes=ROAD_CLASSES, radius_km=5.0, max_km=10.0, ratio=2.0, extra_km=2.0),
    "major": dict(classes=MAJOR_CLASSES, radius_km=30.0, max_km=45.0, ratio=1.5, extra_km=3.0),
}
NH_LIMIT_KM = STRANDED_RATIO * max(t["radius_km"] for t in TIERS.values())  # graph search far enough to tell
MAX_ROUNDS = 6
# Corridor shortcuts: between pairs of origin/destination points (district points as Stage 4 takes them,
# and the logistics hubs) at most max_straight_km apart, the shortest route on motorway, trunk, primary and
# secondary roads (state highways are mostly primary or secondary in OSM) is compared with the graph's; when
# the graph's is over `ratio` times longer and at least min_saving_km longer, the parts of the OSM route the
# graph lacks are added. This reaches gaps no loose end points to (Bhalukpong-Bomdila) and the state roads
# a strategic route needs (Kottayam-Ernakulam). Ratio 2: at 1.3 the step added ~70,600 km (most of the state
# highway grid between district headquarters), at 1.5 ~45,000 km; at 2 it keeps the clear detours.
SHORTCUT_CLASSES = ("motorway", "trunk", "primary", "secondary")
SHORTCUT = dict(max_straight_km=150.0, ratio=2.0, min_saving_km=30.0, graph_limit_km=600.0, osm_limit_km=300.0)
SHORTCUT_POINT_FILES = ("logistics_hubs/ports.csv", "logistics_hubs/icds.csv", "logistics_hubs/icps.csv",
                        "logistics_hubs/mmlps.csv", "logistics_hubs/air_cargo.csv", "rail/freight_terminals.csv")
ISLAND_STATES = ("Andaman and Nicobar Islands", "Lakshadweep")
WORKERS = 4
SHORTCUT_PASSES = 4
MATCH_M = 12.0  # graph node to OSM node
SAMPLE_M = 50.0  # NH-referenced OSM ways are sampled this often ...
COVER_M = 30.0  # ... and a sample further than this from every layer line is uncovered
MIN_STRETCH_M = 200.0  # shorter uncovered runs are left to the link rounds
FAR_M = 150.0  # an uncovered run counts only if its samples lie this far from the layer (median): nearer
               # ones are the other carriageway or a redrawn line of a road the layer already has
SIMPLIFY_DEG = 0.0005  # as fetch_nh_network.py
GEOJSON = DATA_DIR / "roads" / "india_nh_network.geojson"
PARQUET = DATA_DIR / "roads" / "india_nh_network.parquet"
REVIEW = ROOT / "docs" / "review" / "nh_gap_links.csv"
GEOD = Geod(ellps="WGS84")


# --------------------------------------------------------------------------- one round
def missing_nh_stretches(nh_gdf, osm: OsmRoads, next_id: int):
    """Stretches of NH-referenced OSM ways that no row of the layer covers (mapped or retagged since the
    layer was fetched, or tagged below primary). nh_gdf: the layer in EPSG:7755.

    Each way is sampled every SAMPLE_M; a run of samples further than COVER_M from every layer line, at
    least MIN_STRETCH_M long and with its samples a median FAR_M or more from the layer (nearer runs are
    the other carriageway or a redrawn line of a road the layer has), becomes one row, extended one sample
    into the covered part at each end so it reaches the layer, and simplified like the layer.
    """
    import shapely
    from shapely.geometry import LineString
    from shapely.ops import substring

    tree = shapely.STRtree(nh_gdf.geometry.values)
    to_lonlat = gb._to_lonlat()
    features, rows = [], []
    for k, (highway, name, ref) in enumerate(osm.way_tags):
        nh = nh_from_ref(ref)
        if not nh or highway not in ROAD_CLASSES:  # slip roads stay out, as in the NH layer
            continue
        nodes = osm.way_node_index[osm.way_starts[k]:osm.way_starts[k + 1]]
        line = LineString(osm.xy[nodes])
        if line.length < MIN_STRETCH_M:
            continue
        d = np.linspace(0.0, line.length, int(line.length // SAMPLE_M) + 2)
        points = shapely.line_interpolate_point(line, d)
        covered = np.zeros(len(d), dtype=bool)
        covered[np.unique(tree.query(points, predicate="dwithin", distance=COVER_M)[0])] = True
        if covered.all():
            continue
        edges = np.flatnonzero(np.diff(np.concatenate([[0], (~covered).astype(int), [0]])))
        for i0, i1 in zip(edges[::2], edges[1::2] - 1):  # inclusive runs of uncovered samples
            start, end = d[max(i0 - 1, 0)], d[min(i1 + 1, len(d) - 1)]
            if end - start < MIN_STRETCH_M:
                continue
            run = points[i0:i1 + 1]
            nearest = tree.nearest(run)
            if np.median(shapely.distance(run, tree.geometries[nearest])) < FAR_M:
                continue
            piece = substring(line, start, end)
            lon, lat = to_lonlat.transform(*np.asarray(piece.coords).T)
            geom = shapely.set_precision(LineString(np.column_stack([lon, lat])).simplify(SIMPLIFY_DEG), 1e-5)
            if geom.is_empty or geom.length == 0:
                continue
            coords = [[round(x, 5), round(y, 5)] for x, y in geom.coords]
            features.append({
                "id": str(next_id), "type": "Feature",
                "properties": {"id": str(next_id), "osm_id": int(osm.way_ids[k]), "name": name, "ref": ref,
                               "nh": nh, "highway": road_class(highway), "gap_fill": True},
                "geometry": {"type": "LineString", "coordinates": coords},
            })
            next_id += 1
            rows.append({"kind": "nh_stretch", "round": 0,
                         "from_lat": coords[0][1], "from_lon": coords[0][0],
                         "to_lat": coords[-1][1], "to_lon": coords[-1][0],
                         "straight_km": "", "graph_km_before": "", "link_km": round((end - start) / 1000, 3),
                         "osm_way_ids": str(int(osm.way_ids[k])), "road_classes": road_class(highway),
                         "names": name or ""})
    return features, rows, next_id


def simplify_coords(coords: list) -> list:
    """Simplify a piece like the NH layer (SIMPLIFY_DEG, 1e-5 grid); its two ends stay exactly where they are."""
    import shapely
    from shapely.geometry import LineString

    if len(coords) <= 2:
        return coords
    line = shapely.set_precision(LineString(coords).simplify(SIMPLIFY_DEG, preserve_topology=False), 1e-5)
    out = [[round(x, 5), round(y, 5)] for x, y in line.coords] if not line.is_empty else []
    if len(out) < 2:
        out = [coords[0], coords[-1]]
    out[0], out[-1] = coords[0], coords[-1]
    return [c for k, c in enumerate(out) if k == 0 or c != out[k - 1]]


def find_links(nh_gdf, networks: dict, round_no: int):
    """Accepted OSM paths for the loose ends of the graph built from nh_gdf.

    networks: tier name -> OsmRoads of that tier's road classes (see TIERS).
    """
    graph_time, graph_dist, xy, labels, _, bridge_mask = gb.build_canonical_highway_graph(nh_gdf)
    physical = (graph_dist - graph_dist.multiply(bridge_mask.astype(bool))).tocsr()
    physical.eliminate_zeros()
    ends = np.where(np.diff(physical.indptr) == 1)[0]

    # graph node -> nearest OSM node of each tier's network: a graph node is the centre of a 15 m
    # snapping cell, so the OSM node it came from lies within ~11 m of it (1 m rounding included).
    nh_to_osm = {}
    for tier, osm in networks.items():
        dist_m, nearest = osm.tree.query(xy, distance_upper_bound=MATCH_M)
        nh_to_osm[tier] = np.where(np.isfinite(dist_m), nearest, -1).astype(np.int64)
    print(f"round {round_no}: {len(xy):,} graph nodes, {len(ends):,} loose ends, "
          f"{(nh_to_osm['local'] >= 0).mean():.1%} of graph nodes found in the OSM extract")

    nh_tree = cKDTree(xy)
    links, seen = [], set()
    widest_m = max(t["radius_km"] for t in TIERS.values()) * 1000 * gb.SCALE_MARGIN
    for b0 in range(0, len(ends), 100):
        batch = ends[b0:b0 + 100]
        dist = dijkstra(graph_dist, indices=batch, limit=NH_LIMIT_KM)
        for i, e in enumerate(batch):
            near = np.array([n for n in nh_tree.query_ball_point(xy[e], widest_m) if n != e], dtype=np.int64)
            if not len(near):
                continue
            sep = gb.geodesic_m(xy[e], xy[near]) / 1000.0
            nd = dist[i, near]
            stranded_all = nd > np.maximum(STRANDED_RATIO * sep, sep + STRANDED_EXTRA_KM)
            for tier, rule in TIERS.items():
                osm, to_osm = networks[tier], nh_to_osm[tier]
                e_osm = to_osm[e]
                stranded = stranded_all & (sep <= rule["radius_km"]) & (to_osm[near] >= 0)
                if e_osm < 0 or not stranded.any():
                    continue
                found = _best_path(osm, int(e_osm), near[stranded], sep[stranded], nd[stranded], to_osm, rule)
                if found is None:
                    continue
                path, t, s_km, before, path_km = found
                key = (tier, min(path[0], path[-1]), max(path[0], path[-1]))
                if key not in seen:
                    seen.add(key)
                    links.append({"round": round_no, "tier": tier, "osm": osm, "end_xy": xy[e],
                                  "target_xy": xy[t], "path": path, "straight_km": s_km,
                                  "graph_km_before": before, "link_km": path_km})
                break
    return links, xy


def _best_path(osm: OsmRoads, src_osm: int, targets, t_sep, t_nd, to_osm, rule):
    """Shortest accepted OSM path from a loose end to one of its stranded targets, or None."""
    local = np.array(osm.tree.query_ball_point(osm.xy[src_osm], rule["max_km"] * 1000 * gb.SCALE_MARGIN))
    index = {int(n): k for k, n in enumerate(local)}
    sub = osm.graph[local][:, local]
    src = index[src_osm]
    d_osm, pred = dijkstra(sub, indices=src, limit=rule["max_km"], return_predecessors=True)
    best = None
    for t, s, before in zip(targets, t_sep, t_nd):
        k = index.get(int(to_osm[t]))
        if k is None or not np.isfinite(d_osm[k]):
            continue
        allowed = min(rule["max_km"], max(rule["ratio"] * s, s + rule["extra_km"]))
        if d_osm[k] <= allowed and (best is None or d_osm[k] < best[0]):
            best = (float(d_osm[k]), int(t), float(s), float(before), k)
    if best is None:
        return None
    path_km, t, s, before, k = best
    path = [k]
    while path[-1] != src:
        path.append(pred[path[-1]])
    return [int(local[p]) for p in reversed(path)], t, s, before, path_km


def link_features(links, next_id: int, used: set | None = None):
    """GeoJSON features (one per run of a way along a path) and review rows."""
    features, rows = [], []
    used = set() if used is None else used  # (way, coordinates) already written, across rounds
    for link in links:
        path, osm = link["path"], link["osm"]
        runs = []  # [way index, [node indices]]
        for a, b in zip(path[:-1], path[1:]):
            w = osm.way_between(a, b)
            if runs and runs[-1][0] == w:
                runs[-1][1].append(b)
            else:
                runs.append([w, [a, b]])
        # end on the graph's own nodes (cell centres), so the link always attaches when snapped
        to_lonlat = gb._to_lonlat()
        ends = [to_lonlat.transform(*link["end_xy"]), to_lonlat.transform(*link["target_xy"])]
        ways = []
        for r, (w, nodes) in enumerate(runs):
            ways.append(int(osm.way_ids[w]))
            highway, name, ref = osm.way_tags[w]
            coords = [[round(float(osm.lon[n]), 5), round(float(osm.lat[n]), 5)] for n in nodes]
            if r == 0:
                coords[0] = [round(ends[0][0], 5), round(ends[0][1], 5)]
            if r == len(runs) - 1:
                coords[-1] = [round(ends[1][0], 5), round(ends[1][1], 5)]
            coords = [c for i, c in enumerate(coords) if i == 0 or c != coords[i - 1]]
            if len(coords) < 2:  # both nodes fell on the same graph node: nothing to add
                continue
            coords = simplify_coords(coords)
            key = (int(osm.way_ids[w]), tuple(map(tuple, coords)))
            if key in used or (key[0], tuple(map(tuple, coords[::-1]))) in used:
                continue
            used.add(key)
            features.append({
                "id": str(next_id), "type": "Feature",
                "properties": {"id": str(next_id), "osm_id": int(osm.way_ids[w]), "name": name, "ref": ref,
                               "nh": nh_from_ref(ref), "highway": road_class(highway), "gap_fill": True},
                "geometry": {"type": "LineString", "coordinates": coords},
                "_nodes": [int(osm.osm_node_ids[n]) for n in nodes],  # OSM node ids, for keep_junctions()
            })
            next_id += 1
        a, b = path[0], path[-1]
        rows.append({
            "kind": f"{link['tier']}_link", "round": link["round"],
            "from_lat": round(float(osm.lat[a]), 5), "from_lon": round(float(osm.lon[a]), 5),
            "to_lat": round(float(osm.lat[b]), 5), "to_lon": round(float(osm.lon[b]), 5),
            "straight_km": round(link["straight_km"], 3),
            "graph_km_before": "" if not np.isfinite(link["graph_km_before"]) else round(link["graph_km_before"], 1),
            "link_km": round(link["link_km"], 3),
            "osm_way_ids": ";".join(str(x) for x in dict.fromkeys(ways)),
            "road_classes": ";".join(dict.fromkeys(road_class(osm.way_tags[w][0]) for w, _ in runs)),
            "names": ";".join(dict.fromkeys(str(osm.way_tags[w][1]) for w, _ in runs if osm.way_tags[w][1])),
        })
    return features, rows, next_id


def od_points(data_dir: pathlib.Path = DATA_DIR):
    """Origin/destination points for the shortcut search: (n, 2) EPSG:7755 coordinates and labels.

    District points are the representative points of the LGD polygons (as Stage 4 takes them); hubs come
    from SHORTCUT_POINT_FILES. Island UTs are left out (no road reaches them).
    """
    import geopandas as gpd
    import pandas as pd

    districts = gpd.read_parquet(data_dir / "administrative" / "india_districts_lgd.parquet")
    districts = districts[~districts["state"].isin(ISLAND_STATES)]
    rep = districts.to_crs(gb.PROJ_EPSG).geometry.representative_point()
    xy = [np.column_stack([rep.x, rep.y])]
    labels = [f"{s} / {d}" for s, d in zip(districts["state"], districts["district"])]
    to_proj = Transformer.from_crs(4326, gb.PROJ_EPSG, always_xy=True)
    for relative in SHORTCUT_POINT_FILES:
        frame = pd.read_csv(data_dir / relative).dropna(subset=["latitude", "longitude"])
        if "state" in frame:
            frame = frame[~frame["state"].isin(ISLAND_STATES)]
        x, y = to_proj.transform(frame["longitude"].to_numpy(), frame["latitude"].to_numpy())
        xy.append(np.column_stack([x, y]))
        labels += [f"{pathlib.Path(relative).stem}: {n}" for n in frame["name"]]
    return np.vstack(xy), labels


_SC = {}  # shortcut network for the worker processes (set before the fork)


def _shortcut_worker(task):
    """One source point: OSM distances to its targets and, for those the graph detours, the path."""
    src, targets = task
    osm = _SC["osm"]
    dist, pred = dijkstra(osm.graph, indices=src, limit=SHORTCUT["osm_limit_km"], return_predecessors=True)
    out = []
    for j, dst, g_total, snaps in targets:
        o_total = float(dist[dst]) + snaps
        if not np.isfinite(o_total):
            continue
        if g_total > SHORTCUT["ratio"] * o_total and g_total - o_total >= SHORTCUT["min_saving_km"]:
            path = [dst]
            while path[-1] != src:
                path.append(int(pred[path[-1]]))
            out.append((j, o_total, path[::-1]))
    return src, out


def corridor_shortcuts(nh_gdf, osm_sc: OsmRoads, points_xy, labels, round_no: int):
    """Shortcut paths (OSM node lists on osm_sc) between point pairs the graph detours; see SHORTCUT."""
    from concurrent.futures import ProcessPoolExecutor
    import multiprocessing

    graph_time, graph_dist, xy, labels_cc, tree, bridge_mask = gb.build_canonical_highway_graph(nh_gdf)
    g_snap, g_node = tree.query(points_xy)
    o_snap, o_node = osm_sc.tree.query(points_xy)
    g_snap_km = gb.geodesic_m(points_xy, xy[g_node]) / 1000
    o_snap_km = gb.geodesic_m(points_xy, osm_sc.xy[o_node]) / 1000
    pair_tree = cKDTree(points_xy)
    pairs = pair_tree.query_pairs(SHORTCUT["max_straight_km"] * 1000 * gb.SCALE_MARGIN, output_type="ndarray")
    straight = gb.geodesic_m(points_xy[pairs[:, 0]], points_xy[pairs[:, 1]]) / 1000
    pairs = pairs[straight <= SHORTCUT["max_straight_km"]]
    sources = np.unique(pairs[:, 0])
    g = {}
    for b0 in range(0, len(sources), 50):
        batch = sources[b0:b0 + 50]
        dist = dijkstra(graph_dist, indices=g_node[batch], limit=SHORTCUT["graph_limit_km"])
        for k, i in enumerate(batch):
            for j in pairs[pairs[:, 0] == i, 1]:
                g[(i, j)] = float(dist[k, g_node[j]]) + g_snap_km[i] + g_snap_km[j]
    tasks = {}
    for i, j in pairs:
        tasks.setdefault(int(i), []).append((int(j), int(o_node[j]), g[(i, j)], o_snap_km[i] + o_snap_km[j]))
    print(f"round {round_no}: shortcut search over {len(pairs):,} pairs from {len(tasks)} points")
    _SC["osm"] = osm_sc
    found = []
    work = [(i, (int(o_node[i]), targets)) for i, targets in sorted(tasks.items())]
    if "fork" in multiprocessing.get_all_start_methods() and len(work) > 1:
        with ProcessPoolExecutor(WORKERS, mp_context=multiprocessing.get_context("fork")) as pool:
            results = list(pool.map(_shortcut_worker, [w[1] for w in work], chunksize=4))
    else:
        results = [_shortcut_worker(w[1]) for w in work]
    for i, (src, out) in zip([w[0] for w in work], results):
        for j, o_total, path in out:
            found.append({"i": i, "j": j, "path": path, "o_km": o_total, "g_km": g[(i, j)],
                          "straight_km": float(gb.geodesic_m(points_xy[i], points_xy[j]) / 1000)})
    print(f"round {round_no}: {len(found)} pairs where the graph is over {SHORTCUT['ratio']}x the road network")
    return found


def shortcut_features(found, osm: OsmRoads, nh_gdf, labels, next_id: int, used: set):
    """Features for the stretches of the shortcut paths the layer does not cover, and review rows.

    An edge is covered when its midpoint lies within COVER_M of a layer line; each run of uncovered
    edges is extended by one edge at each end so it reaches the layer, and split by OSM way.
    """
    import shapely

    tree = shapely.STRtree(nh_gdf.geometry.values)
    features, rows = [], []
    for item in sorted(found, key=lambda f: f["g_km"] - f["o_km"], reverse=True):
        path = item["path"]
        mids = (osm.xy[path[:-1]] + osm.xy[path[1:]]) / 2
        covered = np.zeros(len(mids), dtype=bool)
        covered[np.unique(tree.query(shapely.points(mids), predicate="dwithin", distance=COVER_M)[0])] = True
        edges = np.flatnonzero(np.diff(np.concatenate([[0], (~covered).astype(int), [0]])))
        added_km, ways, classes = 0.0, [], []
        for e0, e1 in zip(edges[::2], edges[1::2] - 1):  # inclusive runs of uncovered edges
            lo, hi = max(e0 - 1, 0), min(e1 + 1, len(mids) - 1)
            nodes = path[lo:hi + 2]
            run = []
            for a, b in zip(nodes[:-1], nodes[1:]):
                w = osm.way_between(a, b)
                if run and run[-1][0] == w:
                    run[-1][1].append(b)
                else:
                    run.append([w, [a, b]])
            for w, piece in run:
                coords = [[round(float(osm.lon[n]), 5), round(float(osm.lat[n]), 5)] for n in piece]
                coords = [c for k, c in enumerate(coords) if k == 0 or c != coords[k - 1]]
                if len(coords) < 2:
                    continue
                coords = simplify_coords(coords)
                key = (int(osm.way_ids[w]), tuple(map(tuple, coords)))
                highway, name, ref = osm.way_tags[w]
                ways.append(int(osm.way_ids[w]))
                classes.append(road_class(highway))
                if key in used or (key[0], tuple(map(tuple, coords[::-1]))) in used:
                    continue
                used.add(key)
                features.append({
                    "id": str(next_id), "type": "Feature",
                    "properties": {"id": str(next_id), "osm_id": int(osm.way_ids[w]), "name": name, "ref": ref,
                                   "nh": nh_from_ref(ref), "highway": road_class(highway), "gap_fill": True},
                    "geometry": {"type": "LineString", "coordinates": coords},
                    "_nodes": [int(osm.osm_node_ids[n]) for n in piece],  # OSM node ids, for keep_junctions()
                })
                next_id += 1
                added_km += float(GEOD.line_length([c[0] for c in coords], [c[1] for c in coords])) / 1000
        item["added_km"] = added_km
        if not ways:
            continue
        a, b = path[0], path[-1]
        rows.append({
            "kind": "shortcut", "round": 0,
            "from_lat": round(float(osm.lat[a]), 5), "from_lon": round(float(osm.lon[a]), 5),
            "to_lat": round(float(osm.lat[b]), 5), "to_lon": round(float(osm.lon[b]), 5),
            "straight_km": round(item["straight_km"], 3), "graph_km_before": round(item["g_km"], 1),
            "link_km": round(item["o_km"], 3), "osm_way_ids": ";".join(str(x) for x in dict.fromkeys(ways)),
            "road_classes": ";".join(dict.fromkeys(classes)),
            "names": f"{labels[item['i']]} -> {labels[item['j']]}",
        })
    return features, rows, next_id


def keep_junctions(base: list, added: list, osm: OsmRoads) -> int:
    """Re-simplify NH rows and added pieces so that every OSM node two of them share stays a vertex of both.

    Simplification (SIMPLIFY_DEG) drops interior vertices, and the graph joins lines only at shared
    vertices: a junction in the middle of a line was lost wherever the simplified line skipped it (an
    added road beside Cochin airport met NH544 only ~130 km away). Here each line is rebuilt from its OSM
    nodes, simplified between junction nodes only. NH rows come from their way (osm_id) in the extract,
    pieces from the nodes their path used, all at exact OSM node coordinates (a link's end becomes the OSM
    node it was matched to, which its NH row now keeps as a vertex); lines without either (a stretch, or a
    way no longer in the extract) keep their geometry. Edits the features in place; returns the number of
    junction nodes.
    """
    order = np.argsort(osm.way_ids)
    sorted_ids = osm.way_ids[order]

    def base_nodes(feature):
        osm_id = int(feature["properties"]["osm_id"])
        pos = np.searchsorted(sorted_ids, osm_id)
        if pos >= len(sorted_ids) or sorted_ids[pos] != osm_id:
            return None
        k = order[pos]
        return osm.way_node_index[osm.way_starts[k]:osm.way_starts[k + 1]]

    def piece_nodes(feature):
        ids = np.asarray(feature.get("_nodes", []), dtype=np.int64)
        if len(ids) < 2:
            return None
        pos = np.searchsorted(osm.osm_node_ids, ids)
        ok = (pos < len(osm.osm_node_ids)) & (osm.osm_node_ids[np.minimum(pos, len(osm.osm_node_ids) - 1)] == ids)
        return pos if ok.all() else None

    lines = [(f, base_nodes(f)) for f in base] + [(f, piece_nodes(f)) for f in added]
    count = np.zeros(len(osm.osm_node_ids), dtype=np.int32)
    for _, nodes in lines:
        if nodes is not None:
            count[np.unique(nodes)] += 1
    junction = count >= 2
    for feature, nodes in lines:
        if nodes is None:
            continue
        keep = junction[nodes].copy()
        keep[0] = keep[-1] = True
        full = [[float(osm.lon[n]), float(osm.lat[n])] for n in nodes]
        cuts = np.flatnonzero(keep)
        out = []
        for c0, c1 in zip(cuts[:-1], cuts[1:]):
            part = simplify_coords([[round(x, 5), round(y, 5)] for x, y in full[c0:c1 + 1]])
            out.extend(part if not out else part[1:])
        out = [c for k, c in enumerate(out) if k == 0 or c != out[k - 1]]
        if len(out) >= 2:
            feature["geometry"] = {"type": "LineString", "coordinates": out}
    return int(junction.sum())


def prune_spurs(base: list, added: list):
    """Trim added rows that dead-end: peel loose ends of the graph (one node at a time) for as long as the
    edge being removed is not part of an NH row; drop networks of added roads that meet the NH rows at one
    node at most; then keep each added row's surviving stretch.

    A shortcut or link piece whose far end never joined the graph is a spur; Stage 4 connects a district
    to the nearest node of each network piece, and a spur's free end near a district point drew its
    routes the whole length of the spur (Dhamtari's nearest station became one 167 km away).
    Returns (kept added features, removed piece count, trimmed piece count).
    """
    import geopandas as gpd

    def keys(features):
        projected = gpd.GeoDataFrame.from_features(features, crs=4326).to_crs(gb.PROJ_EPSG).geometry
        out = []
        for geom in projected:
            parts = [geom] if geom.geom_type == "LineString" else list(getattr(geom, "geoms", []))
            out.append([[gb.snap_pt(x, y) for x, y in part.coords] for part in parts])
        return out

    nh = gpd.GeoDataFrame.from_features(base + added, crs=4326).to_crs(gb.PROJ_EPSG)
    _, graph_dist, xy, _, _, bridge_mask = gb.build_canonical_highway_graph(nh)
    node = {(float(x), float(y)): i for i, (x, y) in enumerate(xy)}
    base_edges = set()
    for parts in keys(base):
        for part in parts:
            ids = [node[k] for k in part]
            base_edges.update((min(a, b), max(a, b)) for a, b in zip(ids[:-1], ids[1:]) if a != b)
    on_nh = np.zeros(len(xy), dtype=bool)
    for a, b in base_edges:
        on_nh[a] = on_nh[b] = True
    # A synthetic junction bridge (line ends within 350 m) between two added roads can close a small loop at
    # a free end and hide it from the peeling: drop those; a bridge to an NH row is a real attachment.
    bridges = sp.triu(bridge_mask, k=1).tocoo()
    added_only = ~on_nh[bridges.row] & ~on_nh[bridges.col]
    drop = sp.csr_matrix((np.ones(int(added_only.sum())), (bridges.row[added_only], bridges.col[added_only])),
                         shape=graph_dist.shape)
    drop = (drop + drop.T).astype(bool)
    graph_dist = (graph_dist - graph_dist.multiply(drop)).tocsr()
    graph_dist.eliminate_zeros()
    graph = graph_dist.tolil()
    neighbours = [set(r) for r in graph.rows]
    alive = np.ones(len(xy), dtype=bool)
    queue = [i for i in range(len(xy)) if len(neighbours[i]) == 1]
    while queue:
        i = queue.pop()
        if not alive[i] or len(neighbours[i]) != 1:
            continue
        j = next(iter(neighbours[i]))
        if (min(i, j), max(i, j)) in base_edges:
            continue
        alive[i] = False
        neighbours[i].clear()
        neighbours[j].discard(i)
        if len(neighbours[j]) == 1:
            queue.append(j)
    # Dead-end networks: added roads that meet the NH rows at one node at most, loops inside them or not
    # (overlapping pieces can close a small loop at a free end, which the peeling above cannot open).
    seen = np.zeros(len(xy), dtype=bool)
    for start in np.flatnonzero(alive & ~on_nh):
        if seen[start]:
            continue
        component, stack, attachments = [], [int(start)], set()
        seen[start] = True
        while stack:
            i = stack.pop()
            component.append(i)
            for j in neighbours[i]:
                if (min(i, j), max(i, j)) in base_edges:
                    continue
                if on_nh[j]:
                    attachments.add(j)
                elif not seen[j]:
                    seen[j] = True
                    stack.append(j)
        if len(attachments) <= 1:
            alive[component] = False
    kept, removed, trimmed = [], 0, 0
    for feature, parts in zip(added, keys(added)):
        coords = feature["geometry"]["coordinates"]
        part = parts[0] if parts else []
        ok = [alive[node[k]] for k in part] if len(part) == len(coords) else [True] * len(coords)
        runs, run = [], []
        for c, good in zip(coords, ok):
            if good:
                run.append(c)
            else:
                if len(run) >= 2:
                    runs.append(run)
                run = []
        if len(run) >= 2:
            runs.append(run)
        if not runs:
            removed += 1
            continue
        best = max(runs, key=len)  # a piece keeps one stretch: the longest that survived
        if len(best) < len(coords):
            trimmed += 1
            feature = {**feature, "geometry": {"type": "LineString", "coordinates": best}}
        kept.append(feature)
    return kept, removed, trimmed


def write_parquet() -> None:
    """The Parquet twin of the GeoJSON, with gap_fill as a boolean (false for NH rows)."""
    import geopandas as gpd

    gdf = gpd.read_file(GEOJSON)
    gdf["gap_fill"] = gdf["gap_fill"].eq(True) if "gap_fill" in gdf else False
    gdf.to_parquet(PARQUET, engine="pyarrow", compression="snappy", index=False)


# --------------------------------------------------------------------------- main
def main() -> None:
    import geopandas as gpd

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pbf", type=pathlib.Path, default=None,
                    help="OSM extract of India (.osm.pbf); default: downloaded and cached by osm_extract.py")
    ap.add_argument("--work-dir", type=pathlib.Path, default=None,
                    help="where to keep the filtered road extract (default: next to the PBF)")
    ap.add_argument("--no-shortcuts", action="store_true", help="loose-end links only (no corridor shortcuts)")
    ap.add_argument("--shortcut-report", type=pathlib.Path, default=None,
                    help="write every shortcut pair found (straight, graph and road km, road added) to this CSV")
    args = ap.parse_args()
    t0 = time.time()
    osm = OsmRoads.from_pbf(args.pbf, args.work_dir)
    foreign = foreign_mask(*osm.way_midpoints())  # the extract reaches a few km into Nepal and Myanmar
    osm = osm.select(~foreign)
    print(f"Left out {int(foreign.sum()):,} OSM ways across a land border")

    collection = json.loads(GEOJSON.read_text())
    base = [f for f in collection["features"] if not f["properties"].get("gap_fill")]
    next_id = max(int(f["properties"]["id"]) for f in base) + 1
    # Start from the NH rows as their OSM ways give them, junctions between NH roads kept: the result then
    # does not depend on what an earlier run left in the file.
    junctions = keep_junctions(base, [], osm)
    print(f"NH rows rebuilt from the extract with {junctions:,} junction nodes kept")
    stretches, review, next_id = missing_nh_stretches(
        gpd.GeoDataFrame.from_features(base, crs=4326).to_crs(gb.PROJ_EPSG), osm, next_id)
    print(f"NH stretches missing from the layer: {len(stretches)} pieces, "
          f"{sum(r['link_km'] for r in review):.1f} km")
    networks = {tier: osm if set(rule["classes"]) == set(ROAD_CLASSES) else osm.subset(rule["classes"])
                for tier, rule in TIERS.items()}
    added, used = list(stretches), set()

    def link_rounds(first_round: int) -> int:
        nonlocal next_id
        round_no = first_round
        for round_no in range(first_round, first_round + MAX_ROUNDS):
            nh = gpd.GeoDataFrame.from_features(base + added, crs=4326).to_crs(gb.PROJ_EPSG)
            links, _ = find_links(nh, networks, round_no)
            if not links:
                break
            features, rows, next_id = link_features(links, next_id, used)
            if not features:  # every path is already in the layer (attachment needs no new road): done
                break
            added.extend(features)
            review.extend(rows)
            tiers = ", ".join(f"{t} {sum(1 for x in links if x['tier'] == t)}" for t in TIERS)
            print(f"round {round_no}: {len(links)} links ({tiers}), {len(features)} way pieces, "
                  f"{sum(r['link_km'] for r in rows):.1f} km")
        return round_no + 1

    next_round = link_rounds(1)
    if not args.no_shortcuts:
        osm_sc = osm.subset(SHORTCUT_CLASSES)
        points_xy, labels = od_points()
        report = []
        # Repeated until a pass adds nothing: each pass's roads (and the links attaching them) can become the
        # nearest road to a district point or hub without meeting the NH where that point needs it.
        for shortcut_pass in range(1, SHORTCUT_PASSES + 1):
            nh = gpd.GeoDataFrame.from_features(base + added, crs=4326).to_crs(gb.PROJ_EPSG)
            found = corridor_shortcuts(nh, osm_sc, points_xy, labels, next_round)
            features, rows, next_id = shortcut_features(found, osm_sc, nh, labels, next_id, used)
            added.extend(features)
            review.extend(rows)
            report.extend((shortcut_pass, f) for f in found)
            km = sum(GEOD.line_length([c[0] for c in f["geometry"]["coordinates"]],
                                      [c[1] for c in f["geometry"]["coordinates"]]) for f in features) / 1000
            print(f"shortcuts, pass {shortcut_pass}: {len(rows)} pairs, {len(features)} way pieces, {km:,.0f} km of road added")
            next_round = link_rounds(next_round + 1)  # attach the shortcuts' ends
            if not features:
                break
        if args.shortcut_report:  # every pair found, with the road each would add (to set SHORTCUT's limits)
            with open(args.shortcut_report, "w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh, lineterminator="\n")
                w.writerow(["pass", "from", "to", "straight_km", "graph_km", "road_km", "added_km"])
                for shortcut_pass, f in report:
                    w.writerow([shortcut_pass, labels[f["i"]], labels[f["j"]], round(f["straight_km"], 1),
                                round(f["g_km"], 1), round(f["o_km"], 1), round(f.get("added_km", 0.0), 1)])
    junctions = keep_junctions(base, added, osm)
    print(f"Kept {junctions:,} junction nodes as vertices")
    for f in added:
        f.pop("_nodes", None)
    added, removed, trimmed = prune_spurs(base, added)
    print(f"Pruned spurs: {removed} pieces removed, {trimmed} trimmed")
    collection["features"] = base + added
    GEOJSON.write_text(json.dumps(collection, separators=(",", ":")))
    write_parquet()
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    with REVIEW.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(review[0]) if review else ["round"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(review)
    kinds = {k: sum(1 for r in review if r["kind"] == k) for k in dict.fromkeys(r["kind"] for r in review)}
    print(f"Added {len(added)} rows ({', '.join(f'{n} {k}' for k, n in kinds.items())}) "
          f"in {time.time() - t0:.0f}s -> "
          f"{GEOJSON.name}, {PARQUET.name}, {REVIEW.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
