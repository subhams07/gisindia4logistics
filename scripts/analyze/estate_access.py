"""How each industrial estate is connected, measured from the estate's own point.

- Straight line: geodesic km to the nearest railway station, freight terminal and National Highway, as for villages.
  Routing links are not National Highways and are left out.
- Road: highway hours to every port, MMLP, ICD and freight terminal, by the entry points a single route would use.

The point stands for the estate; it is not its gate. A railway station nearby does not show that it takes freight.

Usage: python -m scripts.analyze.estate_access --out estates.csv
"""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze.district_metrics import DETOUR_MIN_EXTRA_KM, DETOUR_RATIO
from scripts.analyze.nearest_facility import GEOD, nearest_geodesic
from scripts.clean.graph_builder import PROJ_EPSG, load_highway_source, load_or_build_cached_graph, validate_graph_metadata
from scripts.clean.standardize import DATA_DIR, national_highways_only
from scripts.clean.terminal_register import read_register, terminal_status

ACCESS_KMH = 35.0
ROUTABLE = {"port": "logistics_hubs/ports.csv", "mmlp": "logistics_hubs/mmlps.csv", "icd": "logistics_hubs/icds.csv"}
OPEN = "commissioned"


def highway_graph(data_dir: Path, cache_dir: Path) -> SimpleNamespace:
    """The routing graph, built from the highway layer or read from the cache folder."""
    source = load_highway_source(data_dir)
    if source is None:
        raise FileNotFoundError(f"No highway layer under {data_dir / 'roads'}")
    fields = load_or_build_cached_graph(source[0], cache_dir=cache_dir)
    validate_graph_metadata(*fields)
    return SimpleNamespace(**dict(zip(("nh_graph", "nh_distance_graph", "nh_node_xy", "nh_comp_labels", "nh_tree", "nh_bridge_mask"), fields)))


def drive_matrix(graph, origins: gpd.GeoSeries, targets: gpd.GeoSeries, *, batch: int = 16) -> tuple[np.ndarray, np.ndarray]:
    """(hours for a light vehicle, road km) from every origin to every target; NaN where no road links them.

    Each place enters the network at up to four nodes of each piece, and the fastest pair of entries wins, as in a single
    route. One search per target is enough: it starts from a node of its own that leads to the target's entries.
    """
    n, entries = graph.nh_graph.shape[0], []
    for places in (origins, targets):
        xy = places.to_crs(PROJ_EPSG)
        entries.append([[(m / 1000.0, node) for piece in kernel.candidates_for_point(np.array([p.x, p.y]), graph).values() for m, node in piece] for p in xy])
    doors, exits = entries
    owner = np.repeat(np.arange(len(exits)), [len(e) for e in exits])
    feeder = np.array([km for e in exits for km, _ in e])
    nodes = np.array([node for e in exits for _, node in e], dtype=np.int64)
    both = graph.nh_graph.maximum(graph.nh_graph.T).tocoo()
    size = n + len(exits)
    network = csr_matrix((np.r_[both.data, feeder / ACCESS_KMH], (np.r_[both.row, n + owner], np.r_[both.col, nodes])), shape=(size, size))
    lengths = graph.nh_distance_graph.maximum(graph.nh_distance_graph.T).tocsr()
    hours, km = np.full((len(doors), len(exits)), np.nan), np.full((len(doors), len(exits)), np.nan)
    for first in range(0, len(exits), batch):
        found, before = dijkstra(network, directed=True, indices=np.arange(first, min(first + batch, len(exits))) + n, return_predecessors=True)
        for row in range(len(found)):
            target = first + row
            length = _tree_km(before[row], lengths, n, dict(zip(nodes[owner == target].tolist(), feeder[owner == target])))
            for o, door in enumerate(doors):
                best = min(((found[row, node] + far / ACCESS_KMH, far, node) for far, node in door), default=(np.inf,))
                if np.isfinite(best[0]):
                    hours[o, target], km[o, target] = best[0], length[best[2]] + best[1]
    return hours, km


def _tree_km(before: np.ndarray, lengths: csr_matrix, n: int, feeder: dict[int, float]) -> np.ndarray:
    """Road km from the start of a search to every node along its fastest paths."""
    step, total = before[:n].astype(np.int64), np.zeros(n + 1)
    inner = np.flatnonzero((step >= 0) & (step < n))
    total[inner] = np.asarray(lengths[step[inner], inner]).ravel()
    for node, km in feeder.items():
        if step[node] >= n:
            total[node] = km
    step = np.where((step >= 0) & (step < n), step, n)          # n: the end of the line, at 0 km
    step = np.append(step, n)
    while (step != n).any():                                    # each round doubles the stretch that is summed up
        total, step = total + total[step], step[step]
    return total[:n]


def _points(table: pd.DataFrame) -> gpd.GeoSeries:
    return gpd.GeoSeries(gpd.points_from_xy(table["longitude"].astype(float), table["latitude"].astype(float)), crs=4326)


def terminals(data_dir: Path) -> pd.DataFrame:
    """The freight terminals that have a coordinate, with what the newest document says about each."""
    register = read_register(data_dir)
    if register is None:
        raise FileNotFoundError("The freight terminal register is missing; run scripts/fetch/build_terminal_register.py")
    rows = []
    for t in register[0]:
        if t["latitude"]:
            status, words, url = terminal_status(register[1].get(t["facility_id"], []))
            rows.append({"code": t["facility_id"], "name": t["name"], "state": t["state"], "latitude": float(t["latitude"]), "longitude": float(t["longitude"]),
                         "status": status, "status_note": words, "status_url": url})
    return pd.DataFrame(rows)


def routable(data_dir: Path) -> pd.DataFrame:
    """The facilities a drive time can be asked for: kind, code, name, state and point."""
    tables = [pd.read_csv(data_dir / rel, dtype={"hub_code": str}).rename(columns={"hub_code": "code"}).assign(kind=kind) for kind, rel in ROUTABLE.items()]
    tables.append(terminals(data_dir).assign(kind="freight_terminal"))
    every = pd.concat([t[["kind", "code", "name", "state", "latitude", "longitude"]] for t in tables], ignore_index=True)
    return every[every["latitude"].notna() & every["longitude"].notna()].reset_index(drop=True)


def nearest(data_dir: Path, estates: pd.DataFrame) -> pd.DataFrame:
    """Straight-line km from each estate to the nearest of each kind, with its name; row order as ``estates``."""
    here, out = _points(estates), pd.DataFrame(index=range(len(estates)))
    stations = pd.read_csv(data_dir / "rail" / "railway_stations.csv", dtype={"station_code": str}, keep_default_na=False)
    stations = stations[(stations["latitude"].astype(str) != "") & (stations["state"] != "")].reset_index(drop=True)      # two stations are in Bangladesh
    listed = terminals(data_dir)
    kinds = [("rail_station", stations.rename(columns={"station_name": "name", "station_code": "code"})), ("freight_terminal", listed),
             ("open_terminal", listed[listed["status"] == OPEN].reset_index(drop=True))]
    for kind, table in kinds:
        best, km = nearest_geodesic(here, _points(table))
        out[f"{kind}_km"], out[f"{kind}_code"], out[f"{kind}_name"] = km, table["code"].to_numpy()[best], table["name"].to_numpy()[best]
    roads = national_highways_only(gpd.read_parquet(data_dir / "roads" / "india_nh_network.parquet", columns=["nh", "gap_fill", "geometry"])).reset_index(drop=True)
    best, km = nearest_geodesic(here, roads.geometry)
    out["highway_km"], out["highway_name"] = km, [f"NH {n}" if str(n)[:1].isdigit() else str(n) for n in roads["nh"].to_numpy()[best]]
    return out


def long_detours(origins: pd.DataFrame, targets: pd.DataFrame, km: np.ndarray) -> np.ndarray:
    """True where the road is over 3 times the straight line and over 100 km longer: real terrain, or a road the graph lacks."""
    o, t = np.meshgrid(np.arange(len(origins)), np.arange(len(targets)), indexing="ij")
    _, _, metres = GEOD.inv(*(origins[c].to_numpy(float)[o.ravel()] for c in ("longitude", "latitude")),
                            *(targets[c].to_numpy(float)[t.ravel()] for c in ("longitude", "latitude")))
    straight = metres.reshape(km.shape) / 1000.0
    return (km > DETOUR_RATIO * straight) & (km - straight > DETOUR_MIN_EXTRA_KM)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--cache-dir", type=Path, help="Folder that keeps the routing graph between runs")
    parser.add_argument("--out", type=Path, required=True, help="CSV file to write")
    args = parser.parse_args()
    estates = pd.read_csv(args.data_dir / "logistics_hubs" / "industrial_estates.csv")
    table = pd.concat([estates[["hub_code", "name", "state", "district", "latitude", "longitude"]], nearest(args.data_dir, estates).round(2)], axis=1)
    with tempfile.TemporaryDirectory() as scratch:
        graph = highway_graph(args.data_dir, args.cache_dir or Path(scratch))
        targets = routable(args.data_dir)
        hours, km = drive_matrix(graph, _points(estates), _points(targets))
    for kind in targets["kind"].unique():
        mine = np.flatnonzero(targets["kind"] == kind)
        some = np.isfinite(hours[:, mine]).any(axis=1)
        best = mine[np.where(np.isfinite(hours[:, mine]), hours[:, mine], np.inf).argmin(axis=1)]
        for column, values in ((f"{kind}_drive_hours", hours[range(len(best)), best].round(2)), (f"{kind}_road_km", km[range(len(best)), best].round(1)),
                               (f"{kind}_by_road", targets["name"].to_numpy()[best])):
            table[column] = np.where(some, values, None)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False)
    print(f"{len(table)} estates -> {args.out}")


if __name__ == "__main__":
    main()
