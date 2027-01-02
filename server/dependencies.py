"""
server/dependencies.py
In-memory data store and spatial indexing for ultra-fast API response times (< 15ms).
"""

import logging
import time
from threading import Lock, RLock

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.spatial import KDTree

from scripts.clean.terminal_register import read_register
from server.config import settings

LOGGER = logging.getLogger(__name__)
EQUAL_AREA_CRS = "ESRI:102028"  # Asia South Albers equal-area; never measure km² in EPSG:7755


def district_attributes(data_dir) -> pd.DataFrame | None:
    """state_code, area_sqkm and subdistrict_count per current district from the LGD layers.

    Keyed by (state, district_code), or by (state, district) for the districts without a code.
    """
    p_dist = data_dir / "administrative" / "india_districts_lgd.parquet"
    if not p_dist.exists():
        return None
    dist = gpd.read_parquet(p_dist, columns=["state", "state_code", "district", "district_code", "geometry"])
    dist["area_sqkm"] = (dist.to_crs(EQUAL_AREA_CRS).area / 1e6).round(1)
    p_sub = data_dir / "administrative" / "india_subdistricts_lgd.parquet"
    if p_sub.exists():
        sub = pd.read_parquet(p_sub, columns=["state", "district", "district_code"])
        coded = sub[sub.district_code.notna()].groupby(["state", "district_code"]).size()
        named = sub[sub.district_code.isna()].groupby(["state", "district"]).size()
        dist["subdistrict_count"] = [
            int(coded.get((s, c), 0)) if pd.notna(c) else int(named.get((s, d), 0))
            for s, d, c in zip(dist.state, dist.district, dist.district_code)]
    return pd.DataFrame(dist.drop(columns="geometry"))


def with_district_attributes(districts: pd.DataFrame, attributes: pd.DataFrame | None) -> pd.DataFrame:
    """Attach the layer attributes to the population table on the same keys the producers use."""
    if attributes is None:
        return districts
    cols = [c for c in ("state_code", "area_sqkm", "subdistrict_count") if c in attributes.columns]
    by_code = {(s, int(c)): row for s, c, row in zip(attributes.state, attributes.district_code,
                                                     attributes[cols].to_dict("records")) if pd.notna(c)}
    by_name = {(s, str(d).lower()): row for s, d, c, row in zip(attributes.state, attributes.district,
               attributes.district_code, attributes[cols].to_dict("records")) if pd.isna(c)}
    rows = [by_code.get((s, int(c))) if pd.notna(c) else by_name.get((s, str(d).lower()))
            for s, d, c in zip(districts.state, districts.district, districts.district_code)]
    out = districts.drop(columns=[c for c in cols if c in districts.columns]).copy()
    for col in cols:
        out[col] = [r[col] if r else None for r in rows]
    if "state_code" in out.columns:
        out["state_code"] = out["state_code"].astype("Int64")
    if "subdistrict_count" in out.columns:
        out["subdistrict_count"] = out["subdistrict_count"].astype("Int64")
    return out


def with_station_categories(stations: pd.DataFrame, data_dir) -> pd.DataFrame:
    """Add the NSG category from the community roster (unique station codes) to the stations table."""
    path = data_dir / "rail" / "station_categories.csv"
    if not path.exists() or "category" in stations.columns:
        return stations
    roster = pd.read_csv(path, dtype={"station_code": "string"}).dropna(subset=["station_code"])
    categories = roster.assign(code=roster.station_code.str.upper()).drop_duplicates("code").set_index("code").category
    out = stations.copy()
    out["category"] = out.station_code.astype("string").str.upper().map(categories)
    if "former_station_code" in out.columns:  # the roster still lists some stations under their old code
        out["category"] = out.category.fillna(out.former_station_code.astype("string").str.upper().map(categories))
    return out


def with_terminal_ids(terminals: pd.DataFrame, data_dir) -> pd.DataFrame:
    """Add the permanent ID that the register gives a cargo terminal (GCT-0001) to the list of 2023."""
    register = read_register(data_dir)
    if register is None or "facility_id" in terminals.columns:
        return terminals
    ids = {(r["roster_name"], r["state"]): r["facility_id"] for r in register[0] if r["roster_name"]}
    return terminals.assign(facility_id=[ids.get(key) for key in zip(terminals["name"], terminals["state"])])


def _read_table_prefer_parquet(data_dir, rel_csv: str) -> pd.DataFrame | None:
    """Read the Parquet twin when present and at least as new as the CSV, else CSV."""
    p_csv = data_dir / rel_csv
    p_pq = p_csv.with_suffix(".parquet")
    if p_pq.is_file() and (not p_csv.is_file() or p_pq.stat().st_mtime_ns >= p_csv.stat().st_mtime_ns):
        return pd.read_parquet(p_pq)
    if p_csv.is_file():
        return pd.read_csv(p_csv)
    return None


class DataStore:
    _instance = None
    _instance_lock = Lock()

    def __init__(self):
        self._graph_lock = RLock()
        self._highway_snapshot = None
        self._graph_deferred: bool = False
        self.data_dir = settings.DATA_PATH
        self.districts_df: pd.DataFrame | None = None
        self.states_df: pd.DataFrame | None = None
        self.district_access_df: pd.DataFrame | None = None
        self.travel_time_df: pd.DataFrame | None = None
        self.port_matrix_df: pd.DataFrame | None = None
        
        # Hubs cache
        self.hubs_dict: dict[str, pd.DataFrame] = {}
        self.rail_stations_df: pd.DataFrame | None = None
        self.dfc_stations_df: pd.DataFrame | None = None
        self.freight_terminals_df: pd.DataFrame | None = None
        self.toll_plazas_df: pd.DataFrame | None = None
        
        # Highway graph for routing
        self.nh_graph: csr_matrix | None = None
        self.nh_distance_graph: csr_matrix | None = None
        self.nh_bridge_mask: csr_matrix | None = None
        self.nh_tree: KDTree | None = None
        self.nh_node_xy: np.ndarray | None = None
        self.nh_comp_labels: np.ndarray | None = None

    def __setattr__(self, name, value):
        # Legacy assignments remain possible but invalidate request acquisition.
        # Publication and request capture share this lock, preventing torn reads.
        lock = self.__dict__.get('_graph_lock')
        if lock is not None and name.startswith('nh_'):
            with lock:
                object.__setattr__(self, name, value)
        else:
            object.__setattr__(self, name, value)

    def publish_highway_graph(self, graph_time, graph_dist, coords, labels, tree, bridge_mask):
        """Validate/detach a complete reload and atomically publish its generation.

        Caller must not mutate builder inputs concurrently with publication.
        Failed validation leaves the previous publication intact. Individual nh_*
        replacement is not a reload: use this method with all six graph fields.
        """
        from server.services.graph_snapshot import GRAPH_FIELDS, GraphSnapshot

        with self._graph_lock:
            generation = 1 if self._highway_snapshot is None else self._highway_snapshot.generation + 1
            snapshot = GraphSnapshot(graph_time, graph_dist, coords, labels, tree,
                                     bridge_mask, generation=generation)
            component_labels, counts = np.unique(snapshot.nh_comp_labels, return_counts=True)
            # Sorted unique labels retain bincount's smallest-label tie break
            # without allocating storage proportional to the largest label.
            main_label = int(component_labels[np.argmax(counts)])
            for name in GRAPH_FIELDS:
                object.__setattr__(self, name, getattr(snapshot, name))
            self.main_comp_label = main_label
            self._highway_snapshot = snapshot
            self._graph_deferred = False
            return snapshot

    def ensure_highway_graph(self) -> None:
        """Build and publish the highway graph on first routing use if deferred."""
        with self._graph_lock:
            # The flag clears only when publish_highway_graph succeeds, so a
            # failed build (corrupt cache, low memory) is retried next time.
            if self._highway_snapshot is None and self._graph_deferred:
                self._build_highway_graph()

    def get_highway_snapshot(self):
        """O(1) coherence check; builds deferred graph on first routing access."""
        from server.services.exceptions import DataIntegrityError
        from server.services.graph_snapshot import GRAPH_FIELDS

        with self._graph_lock:
            self.ensure_highway_graph()
            snapshot = self._highway_snapshot
            if snapshot is None or any(getattr(self, name, None) is not getattr(snapshot, name)
                                       for name in GRAPH_FIELDS):
                raise DataIntegrityError('Invalid highway graph metadata: unpublished or replaced generation')
            snapshot.check_integrity()
            return snapshot

    @classmethod
    def get_instance(cls) -> "DataStore":
        instance = cls._instance
        if instance is None:
            with cls._instance_lock:
                instance = cls._instance
                if instance is None:
                    instance = cls()
                    instance.initialize_store()
                    cls._instance = instance
        return instance

    def initialize_store(self, *, load_graph: bool = False):
        t0 = time.time()
        LOGGER.info("Initializing GIS4Logistics in-memory store...")

        # 1. Load Districts with Population Estimates
        p_pop = self.data_dir / "demographic" / "district_population_estimates.csv"
        if p_pop.exists():
            self.districts_df = with_district_attributes(pd.read_csv(p_pop), district_attributes(self.data_dir))
        else:
            p_dist = self.data_dir / "administrative" / "india_districts_lgd.geojson"
            if p_dist.exists():
                self.districts_df = gpd.read_file(p_dist)[["state", "district", "district_code", "state_code"]]

        # 2. Load Accessibility and Travel Time Rollups (Parquet-first when fresh)
        self.district_access_df = _read_table_prefer_parquet(
            self.data_dir, "analysis/india_district_access_summary.csv"
        )
        self.travel_time_df = _read_table_prefer_parquet(
            self.data_dir, "analysis/nh_district_travel_time_summary.csv"
        )

        p_matrix = self.data_dir / "analysis" / "nh_district_port_matrix.csv"
        if p_matrix.exists():
            self.port_matrix_df = pd.read_csv(p_matrix)

        # 3. Load Hubs (Parquet-first when a Parquet twin exists)
        hub_files = {
            "ports": "ports.csv",
            "icds": "icds.csv",
            "mmlps": "mmlps.csv",
            "air_cargo": "air_cargo.csv",
            "icps": "icps.csv",
            "iw_terminals": "inland_waterway_terminals.csv",
            "fci_depots": "fci_depots.csv",
            "industrial_nodes": "industrial_nodes.csv",
            "industrial_estates": "industrial_estates.csv",
            "pm_mitra_parks": "pm_mitra_parks.csv",
            "cold_chain": "cold_chain_storages.csv",
            "enam_mandis": "enam_mandis.csv",
        }
        for k, fname in hub_files.items():
            df_hub = _read_table_prefer_parquet(self.data_dir, f"logistics_hubs/{fname}")
            if df_hub is not None:
                self.hubs_dict[k] = df_hub

        # 4. Load Rail & Tolls (Parquet-first when fresh)
        rail_df = _read_table_prefer_parquet(self.data_dir, "rail/railway_stations.csv")
        if rail_df is not None:
            self.rail_stations_df = with_station_categories(rail_df, self.data_dir)

        p_dfc = self.data_dir / "rail" / "dfc_stations.csv"
        if p_dfc.exists():
            self.dfc_stations_df = pd.read_csv(p_dfc)

        p_gct = self.data_dir / "rail" / "freight_terminals.csv"
        if p_gct.exists():
            self.freight_terminals_df = with_terminal_ids(pd.read_csv(p_gct), self.data_dir)

        self.toll_plazas_df = _read_table_prefer_parquet(self.data_dir, "roads/toll_plazas.csv")

        # 5. Build States Aggregate Summary
        if self.districts_df is not None:
            agg_dict = {"district_count": ("district", "count")}
            if "pop_2011" in self.districts_df.columns:
                agg_dict["pop_2011_total"] = ("pop_2011", "sum")
            if "pop_2026_projected" in self.districts_df.columns:
                agg_dict["pop_2026_projected_total"] = ("pop_2026_projected", "sum")
            states_grp = self.districts_df.groupby("state").agg(**agg_dict).reset_index()
            from scripts.clean.standardize import LGD_STATE_CODES, clean_state_name
            states_grp["state_code"] = [LGD_STATE_CODES.get(str(clean_state_name(s) or "").lower())
                                        for s in states_grp.state]

            # Join village counts from district access rollup if present
            if self.district_access_df is not None and "villages" in self.district_access_df.columns:
                st_rows = self.district_access_df[self.district_access_df.district == "__STATE__"]
                st_vills = st_rows.set_index("state")["villages"].to_dict()
                states_grp["village_count"] = states_grp["state"].map(st_vills).fillna(0).astype(int)
            else:
                states_grp["village_count"] = 0
            self.states_df = states_grp

        # 6. Build or Defer Highway Graph (built on demand for routing calls)
        if load_graph:
            self._graph_deferred = False
            self._build_highway_graph()
        else:
            self._graph_deferred = True
        LOGGER.info("DataStore initialized in %.2fs", time.time() - t0)

    def _build_highway_graph(self):
        from scripts.clean.graph_builder import load_highway_source, load_or_build_cached_graph

        source = load_highway_source(self.data_dir)
        if source is None:
            return
        gdf_nh, _selected_path = source

        cache_dir = settings.CACHE_PATH
        graph = load_or_build_cached_graph(
            gdf_nh, cache_dir=cache_dir
        )
        self.publish_highway_graph(*graph)


def get_data_store() -> DataStore:
    return DataStore.get_instance()
