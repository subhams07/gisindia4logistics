"""
server/services/hub_optimizer.py
Multi-hub warehouse / distribution-center site selection over the canonical
National Highway routing graph. A heuristic: good sets fast from large pools,
not a proven best. `server.services.planning.warehouses` proves the best set
for a short list of sites and the caller's own demand.

Reuses the exact Stage 4 multi-component 4-nearest-node snapping helpers from
`scripts.analyze.highway_pair_kernel`, the canonical feeder speed from
`scripts.analyze.nh_travel_matrix`, and the thread-safe `GraphSnapshot` capture
from `server.services.graph_snapshot`.

Solver:
- Deterministic greedy initialization starting from any fixed hubs
- Teitz-Bart 1-swap local search (never swaps out fixed hubs; deterministic
  tie-breaking by smallest candidate index)
- Records the gain of each hub in the order the greedy step added them. The
  swaps come later, so that list can name hubs the final set no longer has.

Performance:
- Searches the NH graph from the candidates (far fewer than the 780 districts),
  once per candidate (`_hours_to_nodes`), and keeps only the columns of the nodes
  where districts leave the network.
- Caches snapped candidate-to-district drive-hour vectors on the `store`
  keyed by graph generation/identity and rounded candidate coordinates, so
  repeated optimization runs across objectives, `num_hubs`, `fixed_hubs`, or
  overlapping pools are near-instant.
"""

from __future__ import annotations

import logging
import math
import threading
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze.nh_travel_matrix import ACCESS_SPEED
from scripts.analyze.producer_io import is_island_state
from scripts.clean.graph_builder import PROJ_EPSG
from scripts.clean.name_words import named_by, similar
from scripts.clean.standardize import clean_state_name
from server.services.exceptions import (
    DataIntegrityError,
    DataUnavailableError,
    InvalidRequestError,
)
from server.services.graph_snapshot import graph_for_request

LOGGER = logging.getLogger(__name__)

ALLOWED_CANDIDATE_POOLS = frozenset(
    {"mmlps", "icds", "ports", "industrial_estates", "industrial_nodes"}
)
DEFAULT_CANDIDATE_POOLS = ("mmlps", "icds")
ALLOWED_OBJECTIVES = frozenset({"p_median", "max_coverage"})
ALLOWED_WEIGHT_BY = frozenset({"pop_2026_projected", "pop_2011", "uniform"})
MIN_HUBS = 1
MAX_HUBS = 10
MAX_TARGET_HOURS = 100.0
SAMPLE_DISTRICTS_LIMIT = 8
MAX_TEITZ_BART_PASSES = 50
MAX_CUSTOM_CANDIDATES = 100
MAX_CACHED_SITES = 2000  # Drive-hour vectors kept per store, oldest dropped first (about 6 KB each).
SITES_PER_BATCH = 8  # Hours to every node of the graph are held for this many sites at once (about 5 MB each).
TIE_EPS = 1e-9

_CACHE_LOCK = threading.Lock()
_LOCAL = threading.local()


def _to_proj() -> Transformer:
    if not hasattr(_LOCAL, "to_proj"):
        _LOCAL.to_proj = Transformer.from_crs(4326, PROJ_EPSG, always_xy=True)
    return _LOCAL.to_proj


def _to_lonlat() -> Transformer:
    if not hasattr(_LOCAL, "to_lonlat"):
        _LOCAL.to_lonlat = Transformer.from_crs(PROJ_EPSG, 4326, always_xy=True)
    return _LOCAL.to_lonlat


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return text if text else None


def _round_finite(value: float | int | np.number | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    val = float(value)
    if not math.isfinite(val):
        return None
    return round(val, digits) + 0.0     # -0.0 is 0.0


def _norm_name(name: str) -> str:
    return " ".join(name.strip().casefold().split())


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(
        value, (bool, np.bool_)
    )


def _district_key(state: Any, code: Any, district: Any) -> tuple[str, Any]:
    s = (_clean_text(state) or "").casefold()
    if code is not None:
        try:
            if not pd.isna(code):
                return (s, int(float(code)))
        except (TypeError, ValueError):
            pass
    return (s, (_clean_text(district) or "").casefold())


def _normalize_state_filter(states: list[str] | None, param_name: str) -> set[str] | None:
    if states is None:
        return None
    if not isinstance(states, (list, tuple, set)):
        raise InvalidRequestError(f"{param_name} must be a list of Indian state or UT names.")
    normalized: set[str] = set()
    for idx, raw in enumerate(states):
        if not isinstance(raw, str) or not raw.strip():
            raise InvalidRequestError(f"Each entry in {param_name} must be a non-empty state name.")
        canon = clean_state_name(raw)
        if canon is None:
            raise InvalidRequestError(f"{param_name}[{idx}] is not an Indian state or union territory.")
        normalized.add(canon)
    return normalized if normalized else None


def _validate_inputs(
    *,
    num_hubs: int,
    candidate_pools: list[str] | None,
    custom_candidates: list[dict[str, Any]] | None,
    objective: str,
    target_hours: float,
    weight_by: str,
    demand_states: list[str] | None,
    candidate_states: list[str] | None,
    fixed_hubs: list[str] | None,
) -> tuple[int, list[str], list[dict[str, Any]], str, float, str, set[str] | None, set[str] | None, list[str]]:
    if isinstance(num_hubs, (bool, np.bool_)) or not isinstance(num_hubs, (int, np.integer)):
        raise InvalidRequestError(f"num_hubs must be an integer between {MIN_HUBS} and {MAX_HUBS}.")
    k = int(num_hubs)
    if k < MIN_HUBS or k > MAX_HUBS:
        raise InvalidRequestError(f"num_hubs must be between {MIN_HUBS} and {MAX_HUBS}.")

    if candidate_pools is None:
        # Who names sites of their own asks about these; naming pools as well adds them.
        pools = [] if custom_candidates else list(DEFAULT_CANDIDATE_POOLS)
    else:
        if not isinstance(candidate_pools, (list, tuple)):
            raise InvalidRequestError("candidate_pools must be a list of pool names.")
        pools = []
        seen_pools: set[str] = set()
        for idx, raw in enumerate(candidate_pools):
            if not isinstance(raw, str):
                raise InvalidRequestError("Each entry in candidate_pools must be a string.")
            pool = raw.strip().lower()
            if pool not in ALLOWED_CANDIDATE_POOLS:
                allowed = ", ".join(sorted(ALLOWED_CANDIDATE_POOLS))
                raise InvalidRequestError(f"candidate_pools[{idx}] is not a candidate pool. Use: {allowed}.")
            if pool not in seen_pools:
                seen_pools.add(pool)
                pools.append(pool)

    validated_custom: list[dict[str, Any]] = []
    if custom_candidates is not None:
        if not isinstance(custom_candidates, (list, tuple)):
            raise InvalidRequestError("custom_candidates must be a list of dicts.")
        if len(custom_candidates) > MAX_CUSTOM_CANDIDATES:
            raise InvalidRequestError(f"custom_candidates has {len(custom_candidates)} sites; the limit is {MAX_CUSTOM_CANDIDATES}.")
        for idx, item in enumerate(custom_candidates):
            if not isinstance(item, dict):
                raise InvalidRequestError(f"custom_candidates[{idx}] must be a dict.")
            name = _clean_text(item.get("name"))
            if not name:
                raise InvalidRequestError(f"custom_candidates[{idx}] requires a non-empty 'name'.")
            lat = item.get("latitude")
            lon = item.get("longitude")
            if not _is_real_number(lat) or not _is_real_number(lon):
                raise InvalidRequestError(f"custom_candidates[{idx}] requires numeric 'latitude' and 'longitude'.")
            lat_f, lon_f = float(lat), float(lon)
            if not (math.isfinite(lat_f) and math.isfinite(lon_f)):
                raise InvalidRequestError(f"custom_candidates[{idx}] coordinates must be finite numbers.")
            if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
                raise InvalidRequestError(f"custom_candidates[{idx}] coordinates are out of valid lat/lon bounds.")
            raw_state = _clean_text(item.get("state"))
            norm_state = clean_state_name(raw_state) if raw_state is not None else None
            if raw_state is not None and norm_state is None:
                raise InvalidRequestError(f"custom_candidates[{idx}] 'state' is not an Indian state or union territory.")
            validated_custom.append(
                {
                    "name": name,
                    "hub_type": "custom",
                    "state": norm_state,
                    "latitude": lat_f,
                    "longitude": lon_f,
                }
            )

    if not pools and not validated_custom:
        raise InvalidRequestError("Provide at least one candidate pool or custom candidate.")

    if not isinstance(objective, str):
        raise InvalidRequestError("objective must be 'p_median' or 'max_coverage'.")
    obj = objective.strip().lower()
    if obj not in ALLOWED_OBJECTIVES:
        raise InvalidRequestError("objective must be 'p_median' or 'max_coverage'.")

    if not _is_real_number(target_hours):
        raise InvalidRequestError("target_hours must be a finite number in (0, 100].")
    tgt = float(target_hours)
    if not math.isfinite(tgt) or tgt <= 0.0 or tgt > MAX_TARGET_HOURS:
        raise InvalidRequestError(f"target_hours must be finite, > 0, and <= {MAX_TARGET_HOURS:g}.")

    if not isinstance(weight_by, str):
        raise InvalidRequestError("weight_by must be 'pop_2026_projected', 'pop_2011', or 'uniform'.")
    wb = weight_by.strip().lower()
    if wb not in ALLOWED_WEIGHT_BY:
        raise InvalidRequestError("weight_by must be 'pop_2026_projected', 'pop_2011', or 'uniform'.")

    norm_demand_states = _normalize_state_filter(demand_states, "demand_states")
    norm_cand_states = _normalize_state_filter(candidate_states, "candidate_states")

    norm_fixed: list[str] = []
    if fixed_hubs is not None:
        if not isinstance(fixed_hubs, (list, tuple)):
            raise InvalidRequestError("fixed_hubs must be a list of candidate names.")
        seen_fixed: set[str] = set()
        for raw in fixed_hubs:
            name = _clean_text(raw) if isinstance(raw, str) else None
            if not name:
                raise InvalidRequestError("Each entry in fixed_hubs must be a non-empty hub name.")
            key = _norm_name(name)
            if key not in seen_fixed:
                seen_fixed.add(key)
                norm_fixed.append(name)

    return k, pools, validated_custom, obj, tgt, wb, norm_demand_states, norm_cand_states, norm_fixed


def _check_own_sites(store, sites: list[dict[str, Any]]) -> None:
    """A site outside India, or outside the state given with it, is a slip of the keyboard: say which one, never where it is."""
    from server.services.logistics_insights import misplaced
    for idx, site in enumerate(sites):
        if wrong := misplaced(store, site["latitude"], site["longitude"], site["state"]):
            raise InvalidRequestError(f"custom_candidates[{idx}]: {wrong}.")


def _load_districts_with_points(store) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray, str]:
    """Return (df, xy_7755, lats, lons, cache_token) for all districts in store."""
    districts_df = getattr(store, "districts_df", None)
    if districts_df is None or len(districts_df) == 0:
        raise DataUnavailableError("District demand dataset is not available in the store.")

    data_dir = getattr(store, "data_dir", None)
    geom_path: Path | None = None
    if isinstance(districts_df, gpd.GeoDataFrame) and "geometry" in districts_df.columns:
        source_token = f"gdf:{id(districts_df)}:{len(districts_df)}"
    elif "geometry" in districts_df.columns and isinstance(districts_df["geometry"], gpd.GeoSeries):
        source_token = f"geos:{id(districts_df)}:{len(districts_df)}"
    elif data_dir is not None:
        root = Path(data_dir)
        p_pq = root / "administrative" / "india_districts_lgd.parquet"
        p_gj = root / "administrative" / "india_districts_lgd.geojson"
        if p_pq.is_file():
            geom_path = p_pq
        elif p_gj.is_file():
            geom_path = p_gj
        if geom_path is not None:
            source_token = f"file:{geom_path}:{geom_path.stat().st_mtime_ns}:{id(districts_df)}:{len(districts_df)}"
        else:
            source_token = f"nogeom:{id(districts_df)}:{len(districts_df)}"
    else:
        source_token = f"nogeom:{id(districts_df)}:{len(districts_df)}"

    df = districts_df.copy()
    if "state" not in df.columns or "district" not in df.columns:
        raise DataUnavailableError("District dataset is missing required 'state'/'district' columns.")

    xy = np.full((len(df), 2), np.nan, dtype=np.float64)
    if isinstance(df, gpd.GeoDataFrame) and "geometry" in df.columns:
        proj = df.to_crs(PROJ_EPSG)
        valid = proj.geometry.notna() & ~proj.geometry.is_empty & proj.geometry.is_valid
        if valid.any():
            rep = proj.loc[valid].geometry.representative_point()
            xy[np.flatnonzero(valid)] = np.column_stack((rep.x.to_numpy(dtype=np.float64), rep.y.to_numpy(dtype=np.float64)))
        df = pd.DataFrame(df.drop(columns="geometry"))
    elif geom_path is not None:
        cols = ["state", "district", "district_code", "geometry"]
        gdf = gpd.read_parquet(geom_path, columns=cols) if geom_path.suffix == ".parquet" else gpd.read_file(geom_path)
        proj = gdf.to_crs(PROJ_EPSG)
        valid = proj.geometry.notna() & ~proj.geometry.is_empty & proj.geometry.is_valid
        by_code: dict[tuple[str, int], tuple[float, float]] = {}
        by_name: dict[tuple[str, str], tuple[float, float]] = {}
        if valid.any():
            rep = proj.loc[valid].geometry.representative_point()
            xs = rep.x.to_numpy(dtype=np.float64)
            ys = rep.y.to_numpy(dtype=np.float64)
            states_v = gdf.loc[valid, "state"].to_numpy()
            dists_v = gdf.loc[valid, "district"].to_numpy()
            codes_v = (
                gdf.loc[valid, "district_code"].to_numpy()
                if "district_code" in gdf.columns
                else np.full(len(xs), np.nan)
            )
            for s, d, c, x, y in zip(states_v, dists_v, codes_v, xs, ys):
                pt = (float(x), float(y))
                s_key = (_clean_text(s) or "").casefold()
                d_key = (_clean_text(d) or "").casefold()
                by_name[(s_key, d_key)] = pt
                k = _district_key(s, c, d)
                if isinstance(k[1], int):
                    by_code[k] = pt
        states_arr = df["state"].to_numpy()
        dists_arr = df["district"].to_numpy()
        codes_arr = (
            df["district_code"].to_numpy()
            if "district_code" in df.columns
            else np.full(len(df), np.nan)
        )
        for pos, (s, d, c) in enumerate(zip(states_arr, dists_arr, codes_arr)):
            k = _district_key(s, c, d)
            pt = by_code.get(k) if isinstance(k[1], int) else None
            if pt is None:
                pt = by_name.get(((_clean_text(s) or "").casefold(), (_clean_text(d) or "").casefold()))
            if pt is not None:
                xy[pos, 0] = pt[0]
                xy[pos, 1] = pt[1]
    elif "latitude" in df.columns and "longitude" in df.columns:
        lat_num = pd.to_numeric(df["latitude"], errors="coerce").to_numpy(dtype=np.float64)
        lon_num = pd.to_numeric(df["longitude"], errors="coerce").to_numpy(dtype=np.float64)
        valid = np.isfinite(lat_num) & np.isfinite(lon_num)
        if valid.any():
            px, py = _to_proj().transform(lon_num[valid], lat_num[valid])
            xy[valid, 0] = px
            xy[valid, 1] = py
    else:
        raise DataUnavailableError(
            "District geometries are unavailable; expected geometry column, india_districts_lgd layer, or latitude/longitude."
        )

    lats = np.full(len(df), np.nan, dtype=np.float64)
    lons = np.full(len(df), np.nan, dtype=np.float64)
    finite_xy = np.isfinite(xy).all(axis=1)
    if finite_xy.any():
        lon_v, lat_v = _to_lonlat().transform(xy[finite_xy, 0], xy[finite_xy, 1])
        lons[finite_xy] = lon_v
        lats[finite_xy] = lat_v

    return df.reset_index(drop=True), xy, lats, lons, source_token


def _load_candidates(
    store,
    pools: list[str],
    custom_candidates: list[dict[str, Any]],
    candidate_states: set[str] | None,
    notes: list[str],
) -> list[dict[str, Any]]:
    hubs_dict = getattr(store, "hubs_dict", None) or {}
    candidates: list[dict[str, Any]] = []
    skipped_invalid = 0

    for pool in pools:
        df = hubs_dict.get(pool)
        if df is None:
            raise DataUnavailableError(f"Candidate pool '{pool}' is not loaded in the store.")
        if len(df) == 0:
            continue
        if not {"latitude", "longitude"}.issubset(df.columns):
            raise DataUnavailableError(f"Candidate pool '{pool}' is missing coordinate columns.")
        name_col = "name" if "name" in df.columns else ("station_name" if "station_name" in df.columns else None)
        if name_col is None:
            raise DataUnavailableError(f"Candidate pool '{pool}' is missing a name column.")
        lat_series = pd.to_numeric(df["latitude"], errors="coerce")
        lon_series = pd.to_numeric(df["longitude"], errors="coerce")
        has_state = "state" in df.columns
        has_hub_type = "hub_type" in df.columns
        for row_idx in range(len(df)):
            lat = float(lat_series.iloc[row_idx])
            lon = float(lon_series.iloc[row_idx])
            name = _clean_text(df[name_col].iloc[row_idx])
            if not name or not (math.isfinite(lat) and math.isfinite(lon)):
                skipped_invalid += 1
                continue
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                skipped_invalid += 1
                continue
            raw_state = _clean_text(df["state"].iloc[row_idx]) if has_state else None
            norm_state = (clean_state_name(raw_state) or raw_state) if raw_state is not None else None
            if candidate_states is not None and norm_state not in candidate_states:
                continue
            htype = _clean_text(df["hub_type"].iloc[row_idx]) if has_hub_type else None
            candidates.append(
                {
                    "name": name,
                    "hub_type": htype or pool.rstrip("s"),
                    "pool": pool,
                    "state": norm_state,
                    "latitude": lat,
                    "longitude": lon,
                }
            )

    if skipped_invalid:
        notes.append(f"Skipped {skipped_invalid} candidate row(s) with missing or invalid coordinates.")

    left_out = []
    for idx, item in enumerate(custom_candidates):
        # A site without a state cannot be filtered by state: keep it rather than drop it without a word.
        if candidate_states is not None and item["state"] is not None and item["state"] not in candidate_states:
            left_out.append(idx)
            continue
        candidates.append({**item, "pool": "custom", "position": idx})
    if left_out:
        notes.append(f"candidate_states leaves out {_own(left_out)}.")

    return candidates


def _own(positions: list[int]) -> str:
    """The caller's own sites by their place in the request: a note must not repeat their names."""
    return ", ".join(f"custom_candidates[{i}]" for i in positions[:10]) + (f" and {len(positions) - 10} more" if len(positions) > 10 else "")


def _resolve_fixed_indices(fixed_hubs: list[str], candidates: list[dict[str, Any]]) -> list[int]:
    names = [cand["name"] for cand in candidates]
    resolved: list[int] = []
    for position, raw_name in enumerate(fixed_hubs):
        matches = [i for i, name in enumerate(names) if _norm_name(name) == _norm_name(raw_name)] or named_by(raw_name, names)
        # A message may name facilities of the public pools, never the caller's own sites.
        public = [cand["name"] for i, cand in enumerate(candidates) if cand["pool"] != "custom" and (not matches or i in matches)]
        if not matches:
            close = similar(raw_name, public)
            raise InvalidRequestError(
                f"fixed_hubs[{position}] is not in the active candidate set. Use the name of a candidate"
                + (f" (close: {', '.join(close)})" if close else "") + " or add its pool to candidate_pools."
            )
        if len(matches) > 1:
            raise InvalidRequestError(
                f"fixed_hubs[{position}] matches multiple active candidates"
                + (f" ({', '.join(public[:8])})" if public else "")
                + ". Use the full name of one, or narrow candidate_pools or candidate_states."
            )
        if matches[0] not in resolved:
            resolved.append(matches[0])
    return resolved


def _graph_cache_key(store, graph) -> tuple:
    return (
        id(store),
        id(graph.nh_graph),
        int(graph.nh_graph.shape[0]),
        int(graph.nh_graph.nnz),
        getattr(graph, "generation", None),
    )


def _get_or_init_cache(store, graph_key: tuple, dist_token: str, districts_xy: np.ndarray, graph) -> dict[str, Any]:
    with _CACHE_LOCK:
        cache = getattr(store, "_hub_opt_cache", None)
        if cache is None or cache.get("graph_key") != graph_key or cache.get("dist_token") != dist_token:
            # Build district snapped-node index once per (graph, district layer).
            d_cands = [
                kernel.candidates_for_point(
                    pt,
                    graph,
                    k=kernel.CANDIDATE_K,
                    min_sep_m=kernel.CANDIDATE_MIN_SEP_M,
                    window_extra_m=kernel.CANDIDATE_WINDOW_EXTRA_M,
                    max_distance_m=kernel.MAX_FEEDER_DISTANCE_M,
                )
                for pt in districts_xy
            ]
            # Every way from the network to a district: its row, the hours of the last leg, the node.
            legs = [
                (d_pos, float(d_dist_m) / 1000.0 / ACCESS_SPEED, int(d_node))
                for d_pos, comp_map in enumerate(d_cands)
                for entries in comp_map.values()
                for d_dist_m, d_node in entries
            ]
            cache = {
                "graph_key": graph_key,
                "dist_token": dist_token,
                "n_districts": len(districts_xy),
                "districts_xy": districts_xy,
                "legs": (
                    np.array([leg[0] for leg in legs], dtype=np.int64),
                    np.array([leg[1] for leg in legs], dtype=np.float64),
                    np.array([leg[2] for leg in legs], dtype=np.int64),
                ),
                "cand_vectors": {},
            }
            setattr(store, "_hub_opt_cache", cache)
        return cache


def _hours_to_nodes(graph, doors: list[list[tuple[float, int]]], nodes: np.ndarray) -> np.ndarray:
    """Hours from each site to ``nodes`` through the best of its ``doors``: (hours, access node) pairs.

    A site becomes a node of its own with one-way links to its access nodes, so one search does the work of one
    from each of them. The graph holds every road in both directions (checked when it is loaded), so a directed
    search is exact.
    """
    network, size = graph.nh_graph, graph.nh_graph.shape[0]
    links = [link for site in doors for link in site]
    ends = network.indptr[-1] + np.cumsum([len(site) for site in doors])
    with_sites = csr_matrix(
        (
            np.concatenate([network.data, np.array([hours for hours, _ in links], dtype=np.float64)]),
            np.concatenate([network.indices, np.array([node for _, node in links], dtype=network.indices.dtype)]),
            np.concatenate([network.indptr, ends.astype(network.indptr.dtype)]),
        ),
        shape=(size + len(doors), size + len(doors)),
    )

    sites = np.arange(size, size + len(doors))
    return np.vstack([
        dijkstra(with_sites, directed=True, indices=sites[first : first + SITES_PER_BATCH])[:, nodes]
        for first in range(0, len(sites), SITES_PER_BATCH)
    ])


def _compute_drive_hour_matrix(
    store,
    graph,
    candidates: list[dict[str, Any]],
    districts_xy: np.ndarray,
    dist_token: str,
) -> np.ndarray:
    """Return (C, D_all) float64 drive-hour matrix using Stage 4 snapping and one search per site."""
    gkey = _graph_cache_key(store, graph)
    cache = _get_or_init_cache(store, gkey, dist_token, districts_xy, graph)
    n_cands = len(candidates)
    n_dists = cache["n_districts"]
    leg_pos, leg_hours, leg_nodes = cache["legs"]
    cand_vectors: dict[tuple[float, float], np.ndarray] = cache["cand_vectors"]
    vectors: dict[tuple[float, float], np.ndarray] = {}  # This request's own references: eviction cannot remove them.
    matrix = np.full((n_cands, n_dists), np.inf, dtype=np.float64)

    missing_keys: dict[tuple[float, float], tuple[float, float]] = {}
    cand_keys: list[tuple[float, float]] = []
    for cand in candidates:
        ck = (round(float(cand["latitude"]), 6), round(float(cand["longitude"]), 6))
        cand_keys.append(ck)
        if ck in vectors or ck in missing_keys:
            continue
        known = cand_vectors.get(ck)
        if known is None:
            missing_keys[ck] = (float(cand["latitude"]), float(cand["longitude"]))
        else:
            vectors[ck] = known

    if missing_keys:
        keys_list = list(missing_keys.keys())
        lons = np.array([missing_keys[k][1] for k in keys_list], dtype=np.float64)
        lats = np.array([missing_keys[k][0] for k in keys_list], dtype=np.float64)
        px, py = _to_proj().transform(lons, lats)
        cand_xy = np.column_stack((px, py))

        doors = []
        for pt in cand_xy:
            c_cands = kernel.candidates_for_point(
                pt,
                graph,
                k=kernel.CANDIDATE_K,
                min_sep_m=kernel.CANDIDATE_MIN_SEP_M,
                window_extra_m=kernel.CANDIDATE_WINDOW_EXTRA_M,
                max_distance_m=kernel.MAX_FEEDER_DISTANCE_M,
            )
            doors.append([(float(m) / 1000.0 / ACCESS_SPEED, int(node)) for entries in c_cands.values() for m, node in entries])

        new_vecs: dict[tuple[float, float], np.ndarray] = {}
        for ck, pt, hours in zip(keys_list, cand_xy, _hours_to_nodes(graph, doors, leg_nodes)):
            vec = np.full(n_dists, np.inf, dtype=np.float64)
            np.minimum.at(vec, leg_pos, hours + leg_hours)  # the best of a district's last legs
            # Exact same-coordinate hub/district has 0.0 drive hours (matching nh_travel_matrix).
            vec[leg_pos[(districts_xy[leg_pos] == pt).all(axis=1) & np.isfinite(hours)]] = 0.0
            new_vecs[ck] = vec

        vectors.update(new_vecs)
        with _CACHE_LOCK:
            cand_vectors.update(new_vecs)
            for oldest in list(cand_vectors)[:max(len(cand_vectors) - MAX_CACHED_SITES, 0)]:
                del cand_vectors[oldest]

    for idx, ck in enumerate(cand_keys):
        matrix[idx] = vectors[ck]
    return matrix


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    valid = np.isfinite(values) & np.isfinite(weights) & (weights > 0)
    if not valid.any():
        return math.nan
    v = values[valid]
    w = weights[valid]
    order = np.argsort(v, kind="mergesort")
    v = v[order]
    w = w[order]
    cdf = np.cumsum(w) / float(w.sum())
    idx = int(np.searchsorted(cdf, 0.5))
    return float(v[min(idx, len(v) - 1)])


def _eval_best(
    best_d: np.ndarray,
    weights: np.ndarray,
    total_w: float,
    objective: str,
    target_hours: float,
) -> tuple[tuple[float, ...], float, float, float]:
    """Return (minimization_score_tuple, mean_hours, within_target_pct, unserved_w)."""
    finite = np.isfinite(best_d)
    if finite.all():
        unserved_w = 0.0
        mean_h = float(np.dot(weights, best_d) / total_w)
    else:
        unserved_w = float(weights[~finite].sum())
        served_w = total_w - unserved_w
        mean_h = float(np.dot(weights[finite], best_d[finite]) / served_w) if served_w > 0 else float("inf")
    covered_w = float(np.dot(weights, best_d <= target_hours))
    covered_pct = 100.0 * covered_w / total_w
    if objective == "p_median":
        score: tuple[float, ...] = (unserved_w, mean_h)
    else:
        score = (-covered_w, unserved_w, mean_h)
    return score, mean_h, covered_pct, unserved_w


def _is_better(cand: tuple[float, ...], best: tuple[float, ...], eps: float = TIE_EPS) -> bool:
    for a, b in zip(cand, best):
        if math.isfinite(a) and math.isfinite(b):
            if abs(a - b) <= eps:
                continue
            return a < b
        if a == b:
            continue
        return a < b
    return False


def _objective_value(mean_h: float, covered_pct: float, objective: str) -> float:
    return covered_pct if objective == "max_coverage" else mean_h


def _solve_greedy_and_teitz_bart(
    dist_matrix: np.ndarray,
    weights: np.ndarray,
    num_hubs: int,
    fixed_indices: list[int],
    objective: str,
    target_hours: float,
    candidates: list[dict[str, Any]],
) -> tuple[list[int], list[dict[str, Any]], int]:
    """Run deterministic greedy initialization + Teitz-Bart 1-swap local search."""
    n_cands, n_dists = dist_matrix.shape
    total_w = float(weights.sum())
    fixed_set = set(fixed_indices)
    selected: list[int] = []
    marginal: list[dict[str, Any]] = []
    curr_best = np.full(n_dists, np.inf, dtype=np.float64)
    prev_obj: float | None = None

    def _record_step(step_idx: int, added_idx: int, best_arr: np.ndarray) -> None:
        nonlocal prev_obj
        _, mean_h, cov_pct, _ = _eval_best(best_arr, weights, total_w, objective, target_hours)
        within_12_pct = 100.0 * float(np.dot(weights, best_arr <= 12.0)) / total_w
        obj_val = _objective_value(mean_h, cov_pct, objective)
        if prev_obj is None or not math.isfinite(prev_obj) or not math.isfinite(obj_val):
            improvement = None
        elif objective == "p_median":
            improvement = _round_finite(prev_obj - obj_val, 2)
        else:
            improvement = _round_finite(obj_val - prev_obj, 2)
        prev_obj = obj_val
        cand = candidates[added_idx]
        marginal.append(
            {
                "k": step_idx,
                "hub_name": cand["name"],
                "hub_type": cand["hub_type"],
                "state": cand["state"],
                "objective_value": _round_finite(obj_val, 2),
                "weighted_mean_drive_hours": _round_finite(mean_h, 2),
                "within_12h_pct": _round_finite(within_12_pct, 2),
                "within_target_hours_pct": _round_finite(cov_pct, 2),
                "improvement_vs_prev": improvement,
            }
        )

    # 1a. Add fixed hubs first so elbow curve starts with them.
    for idx in fixed_indices:
        selected.append(idx)
        curr_best = np.minimum(curr_best, dist_matrix[idx])
        _record_step(len(selected), idx, curr_best)

    # 1b. Deterministic greedy additions up to num_hubs.
    selected_set = set(selected)
    while len(selected) < num_hubs:
        best_cand: int | None = None
        best_score: tuple[float, ...] | None = None
        best_arr_for_cand: np.ndarray | None = None
        for cand_idx in range(n_cands):
            if cand_idx in selected_set:
                continue
            trial = np.minimum(curr_best, dist_matrix[cand_idx])
            score, _, _, _ = _eval_best(trial, weights, total_w, objective, target_hours)
            if best_score is None or _is_better(score, best_score):
                best_score = score
                best_cand = cand_idx
                best_arr_for_cand = trial
        if best_cand is None or best_arr_for_cand is None:
            break
        selected.append(best_cand)
        selected_set.add(best_cand)
        curr_best = best_arr_for_cand
        _record_step(len(selected), best_cand, curr_best)

    # 2. Teitz-Bart 1-swap local search (best-improvement; never swaps fixed hubs).
    swappable_positions = [pos for pos, idx in enumerate(selected) if idx not in fixed_set]
    curr_score, _, _, _ = _eval_best(curr_best, weights, total_w, objective, target_hours)
    swaps_applied = 0

    if swappable_positions and len(selected) < n_cands:
        for _ in range(MAX_TEITZ_BART_PASSES):
            remaining = [i for i in range(n_cands) if i not in selected_set]
            if not remaining:
                break
            rem_arr = np.asarray(remaining, dtype=np.int64)
            rem_d = dist_matrix[rem_arr]  # (R, M)

            best_swap_score = curr_score
            best_pos: int | None = None
            best_in: int | None = None

            for pos in swappable_positions:
                if len(selected) == 1:
                    other_best = np.full(n_dists, np.inf, dtype=np.float64)
                else:
                    others = [selected[j] for j in range(len(selected)) if j != pos]
                    other_best = np.min(dist_matrix[others], axis=0)

                # Vectorized evaluation of all R candidate replacements for slot `pos`.
                trials = np.minimum(other_best[None, :], rem_d)
                finite = np.isfinite(trials)
                all_finite = finite.all(axis=1)
                unserved_ws = np.where(all_finite, 0.0, (~finite * weights[None, :]).sum(axis=1))
                served_ws = total_w - unserved_ws
                safe_trials = np.where(finite, trials, 0.0)
                weighted_sums = safe_trials @ weights
                mean_hs = np.where(served_ws > 0.0, weighted_sums / np.where(served_ws > 0.0, served_ws, 1.0), np.inf)
                if objective == "p_median":
                    for r_i, cand_idx in enumerate(remaining):
                        score = (float(unserved_ws[r_i]), float(mean_hs[r_i]))
                        if _is_better(score, best_swap_score):
                            best_swap_score = score
                            best_pos = pos
                            best_in = cand_idx
                else:
                    covered_ws = (trials <= target_hours) @ weights
                    for r_i, cand_idx in enumerate(remaining):
                        score = (-float(covered_ws[r_i]), float(unserved_ws[r_i]), float(mean_hs[r_i]))
                        if _is_better(score, best_swap_score):
                            best_swap_score = score
                            best_pos = pos
                            best_in = cand_idx

            if best_pos is None or best_in is None:
                break
            old_idx = selected[best_pos]
            selected_set.remove(old_idx)
            selected_set.add(best_in)
            selected[best_pos] = best_in
            curr_score = best_swap_score
            swaps_applied += 1

    return selected, marginal, swaps_applied


def optimize_hub_locations(
    store,
    *,
    num_hubs: int = 3,
    candidate_pools: list[str] | None = None,
    custom_candidates: list[dict[str, Any]] | None = None,
    objective: str = "p_median",
    target_hours: float = 12.0,
    weight_by: str = "pop_2026_projected",
    demand_states: list[str] | None = None,
    candidate_states: list[str] | None = None,
    fixed_hubs: list[str] | None = None,
    include_assignments: bool = False,
) -> dict[str, Any]:
    """Select logistics hub locations across India's NH network.

    Uses deterministic greedy initialization (seeded with `fixed_hubs`) followed
    by Teitz-Bart 1-swap local search over Stage 4 multi-component highway
    drive-hour estimates. The result is a good set, not a proven best one.
    Without `candidate_pools`, the candidates are the `custom_candidates` if
    there are any, and otherwise the logistics parks and container depots.
    Shares are of the demand that at least one candidate can reach by road.
    """
    (
        k,
        pools,
        validated_custom,
        obj,
        tgt_hours,
        req_weight_by,
        norm_demand_states,
        norm_cand_states,
        norm_fixed,
    ) = _validate_inputs(
        num_hubs=num_hubs,
        candidate_pools=candidate_pools,
        custom_candidates=custom_candidates,
        objective=objective,
        target_hours=target_hours,
        weight_by=weight_by,
        demand_states=demand_states,
        candidate_states=candidate_states,
        fixed_hubs=fixed_hubs,
    )

    notes: list[str] = []
    _check_own_sites(store, validated_custom)

    # 1. Acquire coherent highway graph snapshot (builds deferred graph if needed).
    try:
        graph = graph_for_request(store)
    except DataIntegrityError as exc:
        raise DataUnavailableError("Highway routing graph is unavailable or invalid.") from exc

    # 2. Load demand districts + representative points.
    districts_df, districts_xy, dist_lats, dist_lons, dist_token = _load_districts_with_points(store)

    # 3. Determine effective weighting column with clean pop_2026 -> pop_2011 fallback.
    effective_weight_by = req_weight_by
    if req_weight_by == "pop_2026_projected":
        col = districts_df.get("pop_2026_projected")
        if col is None or pd.to_numeric(col, errors="coerce").notna().sum() == 0:
            col_2011 = districts_df.get("pop_2011")
            if col_2011 is not None and pd.to_numeric(col_2011, errors="coerce").notna().sum() > 0:
                effective_weight_by = "pop_2011"
                notes.append(
                    "Requested weight_by='pop_2026_projected' was unavailable; fell back to 'pop_2011'."
                )
            else:
                raise DataUnavailableError(
                    "Neither 'pop_2026_projected' nor 'pop_2011' is available in the districts table."
                )
    elif req_weight_by == "pop_2011":
        col_2011 = districts_df.get("pop_2011")
        if col_2011 is None or pd.to_numeric(col_2011, errors="coerce").notna().sum() == 0:
            raise DataUnavailableError("'pop_2011' is not available in the districts table.")

    # Track population series for assigned_population_cr even when weight_by='uniform'.
    pop_series: np.ndarray | None = None
    if "pop_2026_projected" in districts_df.columns:
        p26 = pd.to_numeric(districts_df["pop_2026_projected"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        if np.any(p26 > 0):
            pop_series = np.maximum(p26, 0.0)
    if pop_series is None and "pop_2011" in districts_df.columns:
        p11 = pd.to_numeric(districts_df["pop_2011"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float64)
        if np.any(p11 > 0):
            pop_series = np.maximum(p11, 0.0)

    # 4. Load and filter candidates.
    candidates = _load_candidates(store, pools, validated_custom, norm_cand_states, notes)
    if not candidates:
        raise InvalidRequestError("No valid candidate hubs remain after applying pool and state filters.")

    fixed_indices = _resolve_fixed_indices(norm_fixed, candidates)
    if len(fixed_indices) > k:
        raise InvalidRequestError(
            f"fixed_hubs has {len(fixed_indices)} hub(s), which exceeds num_hubs={k}."
        )
    if k > len(candidates):
        raise InvalidRequestError(
            f"num_hubs={k} exceeds the {len(candidates)} available candidate hub(s). Ask for fewer hubs or add candidate_pools."
        )

    # 5. Compute/retrieve cached (C, D_all) drive-hour matrix.
    full_matrix = _compute_drive_hour_matrix(store, graph, candidates, districts_xy, dist_token)

    # 6. Apply demand_states filter and separate island/unreachable districts.
    norm_states_all = [clean_state_name(s) or (_clean_text(s) or "") for s in districts_df["state"].tolist()]
    demand_mask = np.ones(len(districts_df), dtype=bool)
    if norm_demand_states is not None:
        demand_mask = np.array([s in norm_demand_states for s in norm_states_all], dtype=bool)
        if not demand_mask.any():
            raise InvalidRequestError("No demand districts matched the requested demand_states filter.")

    is_island = np.array([is_island_state(s) for s in norm_states_all], dtype=bool)
    min_any_cand = np.min(full_matrix, axis=0)
    reachable_mask = demand_mask & ~is_island & np.isfinite(min_any_cand)
    unreachable_mask = demand_mask & ~reachable_mask

    unreachable_indices = np.flatnonzero(unreachable_mask)
    unreachable_names = [
        f"{_clean_text(districts_df['district'].iloc[i]) or 'Unknown'} ({norm_states_all[i]})"
        for i in unreachable_indices
    ]

    if not reachable_mask.any():
        raise InvalidRequestError(
            "No demand district can be reached by road from these candidates. Islands have no road link to the mainland."
        )

    reach_indices = np.flatnonzero(reachable_mask)
    dist_matrix = full_matrix[:, reach_indices]
    stranded = [c["position"] for c, hours in zip(candidates, dist_matrix) if c["pool"] == "custom" and not np.isfinite(hours).any()]
    if stranded:
        notes.append(f"No demand district has a road link to {_own(stranded)}.")

    if effective_weight_by == "uniform":
        weights = np.ones(len(reach_indices), dtype=np.float64)
    else:
        raw_w = pd.to_numeric(districts_df[effective_weight_by].iloc[reach_indices], errors="coerce").to_numpy(
            dtype=np.float64
        )
        missing_w = int((~np.isfinite(raw_w) | (raw_w < 0)).sum())
        if missing_w:
            notes.append(f"{missing_w} reachable district(s) had missing/negative '{effective_weight_by}'; treated as 0.")
        weights = np.where(np.isfinite(raw_w) & (raw_w > 0), raw_w, 0.0)

    total_weight = float(weights.sum())
    if total_weight <= 0.0:
        raise DataUnavailableError(
            f"Total demand weight across reachable districts is zero for weight_by='{effective_weight_by}'."
        )

    # 7. Solve: deterministic Greedy + Teitz-Bart 1-swap local search.
    selected_indices, marginal_gain, swaps_applied = _solve_greedy_and_teitz_bart(
        dist_matrix=dist_matrix,
        weights=weights,
        num_hubs=k,
        fixed_indices=fixed_indices,
        objective=obj,
        target_hours=tgt_hours,
        candidates=candidates,
    )

    if swaps_applied:
        notes.append(
            f"Teitz-Bart local search applied {swaps_applied} improving 1-swap(s) over greedy, so marginal_gain_by_hub "
            "(the greedy order) can name hubs that are not in selected_hubs."
        )

    # 8. Build assignments & summary statistics (deterministic tie-break by candidate index).
    selected_sorted = sorted(selected_indices)
    sel_d = dist_matrix[selected_sorted]  # (K, M)
    best_slot = np.argmin(sel_d, axis=0)
    best_hours = sel_d[best_slot, np.arange(len(reach_indices))]

    # Times are of the districts that are served; with none there is no time, which is not the same as 0 hours.
    served = np.isfinite(best_hours)
    served_weight = float(weights[served].sum())
    weighted_mean = float(np.dot(weights[served], best_hours[served]) / served_weight) if served_weight > 0 else math.nan
    weighted_median = _weighted_median(best_hours, weights)
    max_hours = float(best_hours[served].max()) if served.any() else math.nan
    if not served.all():
        notes.append(
            f"{int((~served).sum())} demand district(s) with {100.0 * (1.0 - served_weight / total_weight):.1f}% of the demand have no "
            "road link to the selected hubs: the drive times leave them out, the shares within a time count them as not served."
        )

    within_4 = 100.0 * float(np.dot(weights, best_hours <= 4.0)) / total_weight
    within_8 = 100.0 * float(np.dot(weights, best_hours <= 8.0)) / total_weight
    within_12 = 100.0 * float(np.dot(weights, best_hours <= 12.0)) / total_weight
    within_24 = 100.0 * float(np.dot(weights, best_hours <= 24.0)) / total_weight
    within_tgt = 100.0 * float(np.dot(weights, best_hours <= tgt_hours)) / total_weight
    obj_val = within_tgt if obj == "max_coverage" else weighted_mean

    fixed_set = set(fixed_indices)
    selected_hubs_out: list[dict[str, Any]] = []
    reach_pop = pop_series[reach_indices] if pop_series is not None else None
    has_code_col = "district_code" in districts_df.columns

    for slot, cand_idx in enumerate(selected_sorted):
        cand = candidates[cand_idx]
        assigned_mask = (best_slot == slot) & np.isfinite(best_hours)
        assigned_pos = np.flatnonzero(assigned_mask)
        a_w = weights[assigned_pos]
        a_h = best_hours[assigned_pos]
        a_w_sum = float(a_w.sum())
        a_pop_cr = _round_finite(float(reach_pop[assigned_pos].sum()) / 1e7, 2) if reach_pop is not None else None
        a_mean_h = _round_finite(float(np.dot(a_w, a_h) / a_w_sum), 2) if a_w_sum > 0 else None
        a_max_h = _round_finite(float(np.max(a_h)), 2) if len(a_h) else None

        # Top assigned districts by weight (tie-broken by district name, state).
        order = sorted(
            assigned_pos.tolist(),
            key=lambda p: (
                -float(weights[p]),
                (_clean_text(districts_df["district"].iloc[reach_indices[p]]) or "").casefold(),
                norm_states_all[reach_indices[p]].casefold(),
            ),
        )
        sample_districts = [
            f"{_clean_text(districts_df['district'].iloc[reach_indices[p]]) or 'Unknown'} ({norm_states_all[reach_indices[p]]})"
            for p in order[:SAMPLE_DISTRICTS_LIMIT]
        ]

        selected_hubs_out.append(
            {
                "name": cand["name"],
                "hub_type": cand["hub_type"],
                "state": cand["state"],
                "latitude": _round_finite(cand["latitude"], 5),
                "longitude": _round_finite(cand["longitude"], 5),
                "is_fixed": cand_idx in fixed_set,
                "assigned_districts_count": int(len(assigned_pos)),
                "assigned_weight": _round_finite(a_w_sum, 2),
                "assigned_population_cr": a_pop_cr,
                "weighted_mean_drive_hours": a_mean_h,
                "max_drive_hours": a_max_h,
                "sample_districts": sample_districts,
            }
        )

    # Order hubs by assigned weight descending (fixed/alphabetical tie-break) for readability.
    rank_order = sorted(
        range(len(selected_hubs_out)),
        key=lambda i: (-(selected_hubs_out[i]["assigned_weight"] or 0.0), selected_hubs_out[i]["name"].casefold()),
    )
    selected_hubs_out = [selected_hubs_out[i] for i in rank_order]
    slot_to_rank = {old_slot: new_rank for new_rank, old_slot in enumerate(rank_order)}

    if unreachable_indices.size:
        notes.append(
            f"Excluded {int(unreachable_indices.size)} unreachable/island district(s) from the mainland objective."
        )

    result: dict[str, Any] = {
        "objective": obj,
        "target_hours": _round_finite(tgt_hours, 2),
        "weight_by": effective_weight_by,
        "num_hubs": k,
        "candidate_count": int(len(candidates)),
        "candidate_pools": pools,
        "demand_districts_count": int(len(reach_indices)),
        "total_weight": _round_finite(total_weight, 2),
        "fixed_hubs_used": [candidates[i]["name"] for i in fixed_indices],
        "solver": "greedy+teitz_bart",
        "teitz_bart_swaps": int(swaps_applied),
        "selected_hubs": selected_hubs_out,
        "network_summary": {
            "weighted_mean_drive_hours": _round_finite(weighted_mean, 2),
            "weighted_median_drive_hours": _round_finite(weighted_median, 2),
            "max_drive_hours": _round_finite(max_hours, 2),
            "within_4h_pct": _round_finite(within_4, 2),
            "within_8h_pct": _round_finite(within_8, 2),
            "within_12h_pct": _round_finite(within_12, 2),
            "within_24h_pct": _round_finite(within_24, 2),
            "within_target_hours_pct": _round_finite(within_tgt, 2),
            "unreachable_districts_count": int(len(unreachable_indices)),
            "unreachable_district_names": unreachable_names,
            "objective_value": _round_finite(obj_val, 2),
        },
        "marginal_gain_by_hub": marginal_gain,
        "caveat": (
            "Drive times are strategic free-flow LMV estimates over India's National Highway "
            "routing graph with 35 km/h geodesic feeders (up to 150 km) and exclude congestion, "
            "mandatory rest breaks, and unmapped state/local roads. Island districts "
            "(Andaman and Nicobar Islands, Lakshadweep) and disconnected fragments are excluded "
            "from the mainland objective."
        ),
        "notes": notes,
    }

    if include_assignments:
        assignments_out: list[dict[str, Any]] = []
        for pos, d_idx in enumerate(reach_indices):
            h_val = float(best_hours[pos])
            if not math.isfinite(h_val):
                continue
            r_idx = slot_to_rank[int(best_slot[pos])]
            hub_info = selected_hubs_out[r_idx]
            raw_code = districts_df["district_code"].iloc[d_idx] if has_code_col else None
            d_code: int | None = None
            if raw_code is not None:
                try:
                    if not pd.isna(raw_code):
                        d_code = int(float(raw_code))
                except (TypeError, ValueError):
                    d_code = None
            assignments_out.append(
                {
                    "state": norm_states_all[d_idx],
                    "district": _clean_text(districts_df["district"].iloc[d_idx]) or "",
                    "district_code": d_code,
                    "latitude": _round_finite(dist_lats[d_idx], 5),
                    "longitude": _round_finite(dist_lons[d_idx], 5),
                    "assigned_hub_name": hub_info["name"],
                    "assigned_hub_index": r_idx,
                    "drive_time_hours": _round_finite(h_val, 2),
                    "weight": _round_finite(float(weights[pos]), 2),
                }
            )
        result["assignments"] = assignments_out

    return result
