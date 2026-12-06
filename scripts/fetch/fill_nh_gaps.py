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

Source: OpenStreetMap (ODbL), a country extract in PBF format, e.g.
https://download.openstreetmap.fr/extracts/asia/india-latest.osm.pbf
(Overpass, which fetch_nh_network.py uses, is too slow for the full road net).
Needs pyosmium (`pip install osmium`), for this script only.

Usage:
    python scripts/fetch/fill_nh_gaps.py --pbf data/raw/osm/india-latest.osm.pbf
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
from fetch_nh_network import nh_from_ref  # noqa: E402
from standardize import DATA_DIR  # noqa: E402

ROAD_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary")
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


def road_class(highway: str) -> str:
    """'trunk_link' -> 'trunk'; slip roads take their road's class."""
    return highway[:-5] if highway.endswith("_link") else highway


# --------------------------------------------------------------------------- OSM road network
class OsmRoads:
    """Undirected OSM road graph: nodes are OSM nodes, edges consecutive way nodes."""

    @classmethod
    def from_pbf(cls, pbf: pathlib.Path, work: pathlib.Path) -> "OsmRoads":
        import osmium

        filtered = work / f"{pbf.stem}.roads.osm.pbf"
        wanted = [c + s for c in ROAD_CLASSES for s in ("", "_link")]
        if not filtered.exists() or filtered.stat().st_mtime < pbf.stat().st_mtime:
            print(f"Filtering {pbf.name} to {', '.join(ROAD_CLASSES)} roads ...")
            tmp = filtered.with_suffix(".tmp.pbf")
            with osmium.BackReferenceWriter(str(tmp), ref_src=str(pbf), overwrite=True) as writer:
                tag_filter = osmium.filter.TagFilter(*[("highway", c) for c in wanted])
                for way in osmium.FileProcessor(str(pbf), osmium.osm.WAY).with_filter(tag_filter):
                    writer.add_way(way)
            tmp.replace(filtered)
        cache = work / f"{pbf.stem}.roads.npz"
        if cache.exists() and cache.stat().st_mtime >= filtered.stat().st_mtime:
            with np.load(cache, allow_pickle=False) as data:
                return cls(data["way_ids"], json.loads(str(data["way_tags"])), data["starts"],
                           data["node_ids"], data["lons"], data["lats"])
        print(f"Reading {filtered.name} ...")
        ways = []
        for obj in osmium.FileProcessor(str(filtered)).with_locations():
            if obj.is_way():
                nodes = [(n.ref, n.lon, n.lat) for n in obj.nodes if n.location.valid()]
                ways.append((obj.id, (obj.tags.get("highway", ""), obj.tags.get("name"), obj.tags.get("ref")), nodes))
        roads = cls.from_ways(ways)
        np.savez(cache, way_ids=roads._arrays[0], way_tags=json.dumps(roads._arrays[1]), starts=roads._arrays[2],
                 node_ids=roads._arrays[3], lons=roads._arrays[4], lats=roads._arrays[5])
        return roads

    @classmethod
    def from_ways(cls, ways) -> "OsmRoads":
        """ways: iterable of (way id, (highway, name, ref), [(node id, lon, lat), ...])."""
        way_ids, way_tags, starts, node_ids, lons, lats = [], [], [0], [], [], []
        for way_id, tags, nodes in ways:
            if len(nodes) < 2:
                continue
            way_ids.append(way_id)
            way_tags.append(list(tags))
            for ref, lon, lat in nodes:
                node_ids.append(ref)
                lons.append(lon)
                lats.append(lat)
            starts.append(len(node_ids))
        return cls(np.array(way_ids, dtype=np.int64), way_tags, np.array(starts, dtype=np.int64),
                   np.array(node_ids, dtype=np.int64), np.array(lons), np.array(lats))

    def __init__(self, way_ids, way_tags, starts, node_ids, lons, lats):
        """Arrays: one entry per way (ids, [highway, name, ref]); node ids/lon/lat of all ways
        concatenated, way k holding positions starts[k]:starts[k + 1]."""
        self._arrays = (way_ids, way_tags, starts, node_ids, lons, lats)
        self.way_ids = np.asarray(way_ids, dtype=np.int64)
        self.way_tags = [tuple(t) for t in way_tags]
        node_ids = np.asarray(node_ids, dtype=np.int64)
        lons, lats = np.asarray(lons, dtype=np.float64), np.asarray(lats, dtype=np.float64)
        self.osm_node_ids, first, inverse = np.unique(node_ids, return_index=True, return_inverse=True)
        self.lon = lons[first]
        self.lat = lats[first]
        starts = np.asarray(starts, dtype=np.int64)
        self.way_starts, self.way_node_index = starts, inverse  # way k: way_node_index[starts[k]:starts[k + 1]]
        # consecutive node pairs within each way
        pos = np.arange(len(node_ids) - 1)
        way_of_pos = np.searchsorted(starts, pos, side="right") - 1
        same_way = pos + 1 < starts[way_of_pos + 1]
        u, v, w = inverse[pos[same_way]], inverse[pos[same_way] + 1], way_of_pos[same_way]
        keep = u != v
        u, v, w = u[keep], v[keep], w[keep]
        length = GEOD.inv(self.lon[u], self.lat[u], self.lon[v], self.lat[v])[2] / 1000.0
        lo, hi = np.minimum(u, v), np.maximum(u, v)
        # one edge per node pair: the shortest (they are equal for a shared segment)
        order = np.lexsort((length, hi, lo))
        lo, hi, w, length = lo[order], hi[order], w[order], length[order]
        first_of_pair = np.ones(len(lo), dtype=bool)
        first_of_pair[1:] = (lo[1:] != lo[:-1]) | (hi[1:] != hi[:-1])
        lo, hi, w, length = lo[first_of_pair], hi[first_of_pair], w[first_of_pair], length[first_of_pair]
        n = len(self.osm_node_ids)
        rows, cols = np.concatenate([lo, hi]), np.concatenate([hi, lo])
        self.graph = sp.csr_matrix((np.concatenate([length, length]), (rows, cols)), shape=(n, n))
        self.edge_way = sp.csr_matrix((np.concatenate([w, w]) + 1, (rows, cols)), shape=(n, n))
        to_proj = Transformer.from_crs(4326, gb.PROJ_EPSG, always_xy=True)
        x, y = to_proj.transform(self.lon, self.lat)
        self.xy = np.column_stack([x, y])
        self.tree = cKDTree(self.xy)
        print(f"OSM roads: {len(self.way_ids):,} ways, {n:,} nodes, {len(lo):,} segments")

    def subset(self, classes) -> "OsmRoads":
        """The same network restricted to ways of these road classes (slip roads included)."""
        way_ids, way_tags, starts, node_ids, lons, lats = self._arrays
        starts = np.asarray(starts)
        keep = np.array([road_class(t[0]) in classes for t in way_tags])
        lengths = np.diff(starts)
        pos = np.repeat(keep, lengths)
        new_starts = np.concatenate([[0], np.cumsum(lengths[keep])])
        return OsmRoads(np.asarray(way_ids)[keep], [t for t, k in zip(way_tags, keep) if k], new_starts,
                        np.asarray(node_ids)[pos], np.asarray(lons)[pos], np.asarray(lats)[pos])

    def way_between(self, a: int, b: int) -> int:
        return int(self.edge_way[a, b]) - 1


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
        if not nh or road_class(highway) not in ROAD_CLASSES:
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
            key = (int(osm.way_ids[w]), tuple(map(tuple, coords)))
            if key in used or (key[0], tuple(map(tuple, coords[::-1]))) in used:
                continue
            used.add(key)
            features.append({
                "id": str(next_id), "type": "Feature",
                "properties": {"id": str(next_id), "osm_id": int(osm.way_ids[w]), "name": name, "ref": ref,
                               "nh": nh_from_ref(ref), "highway": road_class(highway), "gap_fill": True},
                "geometry": {"type": "LineString", "coordinates": coords},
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
    ap.add_argument("--pbf", required=True, type=pathlib.Path, help="OSM extract of India (.osm.pbf)")
    ap.add_argument("--work-dir", type=pathlib.Path, default=None,
                    help="where to keep the filtered road extract (default: next to the PBF)")
    args = ap.parse_args()
    t0 = time.time()
    osm = OsmRoads.from_pbf(args.pbf, args.work_dir or args.pbf.parent)

    collection = json.loads(GEOJSON.read_text())
    base = [f for f in collection["features"] if not f["properties"].get("gap_fill")]
    next_id = max(int(f["properties"]["id"]) for f in base) + 1
    stretches, review, next_id = missing_nh_stretches(
        gpd.GeoDataFrame.from_features(base, crs=4326).to_crs(gb.PROJ_EPSG), osm, next_id)
    print(f"NH stretches missing from the layer: {len(stretches)} pieces, "
          f"{sum(r['link_km'] for r in review):.1f} km")
    networks = {tier: osm if set(rule["classes"]) == set(ROAD_CLASSES) else osm.subset(rule["classes"])
                for tier, rule in TIERS.items()}
    added, used = list(stretches), set()
    for round_no in range(1, MAX_ROUNDS + 1):
        nh = gpd.GeoDataFrame.from_features(base + added, crs=4326).to_crs(gb.PROJ_EPSG)
        links, _ = find_links(nh, networks, round_no)
        if not links:
            break
        features, rows, next_id = link_features(links, next_id, used)
        if not features:  # every path is already in the layer (attachment needs no new road): done
            break
        added += features
        review += rows
        tiers = ", ".join(f"{t} {sum(1 for x in links if x['tier'] == t)}" for t in TIERS)
        print(f"round {round_no}: {len(links)} links ({tiers}), {len(features)} way pieces, "
              f"{sum(r['link_km'] for r in rows):.1f} km")
    collection["features"] = base + added
    GEOJSON.write_text(json.dumps(collection, separators=(",", ":")))
    write_parquet()
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    with REVIEW.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(review[0]) if review else ["round"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(review)
    print(f"Added {len(added)} rows ({len(stretches)} NH stretches, {len(review) - len(stretches)} links) "
          f"in {time.time() - t0:.0f}s -> "
          f"{GEOJSON.name}, {PARQUET.name}, {REVIEW.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
