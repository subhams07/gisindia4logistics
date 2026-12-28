"""osm_extract.py — The OpenStreetMap extract of India that the road scripts read.

fetch_nh_network.py (the NH layer) and fill_nh_gaps.py (gap links and shortcuts) read the full
OSM road network of India. Overpass, which the older fetchers used, cannot serve that much and
was not reachable from the cloud session; a country extract in PBF format can be downloaded in
one go. Everything here is cached under data/raw/osm/ (gitignored):

    india-latest.osm.pbf            the extract (~2 GB), downloaded by ensure_extract()
    india-latest.osm.roads.osm.pbf  only the main roads (motorway to tertiary, with slip roads)
    india-latest.osm.roads.npz      those roads parsed into arrays (OsmRoads)

Needs pyosmium (`pip install osmium`, in requirements.txt; the server image leaves it out).

    python scripts/fetch/osm_extract.py            # download (or reuse) and print the extract date
    python scripts/fetch/osm_extract.py --refresh  # download a fresh copy
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

import numpy as np
import scipy.sparse as sp
from pyproj import Geod, Transformer
from scipy.spatial import cKDTree

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
import graph_builder as gb  # noqa: E402
from standardize import DATA_DIR, http_session  # noqa: E402

EXTRACT_URL = "https://download.openstreetmap.fr/extracts/asia/india-latest.osm.pbf"
RAW_DIR = DATA_DIR / "raw" / "osm"
DEFAULT_EXTRACT = RAW_DIR / "india-latest.osm.pbf"
ROAD_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary")
GEOD = Geod(ellps="WGS84")


def road_class(highway: str) -> str:
    """'trunk_link' -> 'trunk'; slip roads take their road's class."""
    return highway[:-5] if highway.endswith("_link") else highway


def ensure_extract(path: pathlib.Path | None = None, url: str = EXTRACT_URL, refresh: bool = False) -> pathlib.Path:
    """The extract at `path` (default data/raw/osm/india-latest.osm.pbf), downloaded if missing or asked.

    Resumes a partial download, retries with backoff, checks the size against the server's and that
    pyosmium can read the header before the file takes its final name.
    """
    import requests

    path = pathlib.Path(path) if path else DEFAULT_EXTRACT
    if path.exists() and not refresh:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    session = http_session()
    total = int(session.head(url, timeout=60, allow_redirects=True).headers.get("content-length", 0))
    print(f"Downloading {url} ({total / 1e9:.2f} GB) -> {path}")
    for attempt in range(6):
        have = part.stat().st_size if part.exists() else 0
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with session.get(url, headers=headers, stream=True, timeout=120) as response:
                if have and response.status_code == 200:  # the server ignored the range: start over
                    part.unlink()
                response.raise_for_status()
                with part.open("ab") as fh:
                    for chunk in response.iter_content(1 << 20):
                        fh.write(chunk)
            if total and part.stat().st_size != total:
                raise OSError(f"incomplete download: {part.stat().st_size} of {total} bytes")
            break
        except (requests.RequestException, OSError) as exc:
            print(f"  attempt {attempt + 1}: {exc}; retrying")
            time.sleep(15 * (attempt + 1))
    else:
        raise RuntimeError(f"could not download {url}")
    extract_date(part)  # raises if pyosmium cannot read it
    part.replace(path)
    return path


def extract_date(pbf: pathlib.Path) -> str:
    """The extract's replication timestamp (YYYY-MM-DD), or the file date when the header has none."""
    import osmium

    # Pass explicit "pbf" format so partial filenames like *.osm.pbf.part still parse cleanly.
    reader = osmium.io.Reader(osmium.io.File(str(pbf), "pbf"), osmium.osm.osm_entity_bits.NOTHING)
    try:
        stamp = reader.header().get("osmosis_replication_timestamp", "")
    finally:
        reader.close()
    if stamp:
        return stamp[:10]
    return time.strftime("%Y-%m-%d", time.gmtime(pathlib.Path(pbf).stat().st_mtime))


class OsmRoads:
    """Undirected OSM road graph: nodes are OSM nodes, edges consecutive way nodes (geodesic km)."""

    @classmethod
    def from_pbf(cls, pbf: pathlib.Path | None = None, work: pathlib.Path | None = None) -> "OsmRoads":
        """The main roads of an extract (default: ensure_extract()), with both caches next to it."""
        import osmium

        pbf = ensure_extract(pbf)
        work = pathlib.Path(work) if work else pbf.parent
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
        return self.select(np.array([road_class(t[0]) in classes for t in self._arrays[1]], dtype=bool))

    def way_midpoints(self) -> tuple[np.ndarray, np.ndarray]:
        """lon, lat of each way's middle node."""
        starts = self.way_starts
        nodes = self.way_node_index[starts[:-1] + (starts[1:] - starts[:-1]) // 2]
        return self.lon[nodes], self.lat[nodes]

    def select(self, keep) -> "OsmRoads":
        """The same network restricted to the ways where `keep` (one bool per way) is true."""
        way_ids, way_tags, starts, node_ids, lons, lats = self._arrays
        starts = np.asarray(starts)
        keep = np.asarray(keep, dtype=bool)
        lengths = np.diff(starts)
        pos = np.repeat(keep, lengths)
        new_starts = np.concatenate([[0], np.cumsum(lengths[keep])])
        return OsmRoads(np.asarray(way_ids)[keep], [t for t, k in zip(way_tags, keep) if k], new_starts,
                        np.asarray(node_ids)[pos], np.asarray(lons)[pos], np.asarray(lats)[pos])

    def way_between(self, a: int, b: int) -> int:
        return int(self.edge_way[a, b]) - 1

    def way_coords(self, k: int) -> np.ndarray:
        """(n, 2) lon/lat of way k's nodes in order."""
        nodes = self.way_node_index[self.way_starts[k]:self.way_starts[k + 1]]
        return np.column_stack([self.lon[nodes], self.lat[nodes]])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pbf", type=pathlib.Path, default=None, help=f"extract path (default {DEFAULT_EXTRACT})")
    ap.add_argument("--refresh", action="store_true", help="download a fresh copy")
    args = ap.parse_args()
    pbf = ensure_extract(args.pbf, refresh=args.refresh)
    print(f"{pbf}: {pbf.stat().st_size / 1e9:.2f} GB, extract date {extract_date(pbf)}")


if __name__ == "__main__":
    main()
