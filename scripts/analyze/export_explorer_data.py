"""Export compact, zero-dependency static assets for the GitHub Pages Web Map Explorer.

Reads Survey of India LGD boundaries, Stage 4 ``data/analysis/`` outputs, hub CSVs,
DFC alignments, and district aliases; computes the 780 x 20 MMLP highway drive-time
matrix using the exact Stage 4 multi-component 4-nearest-node snapping kernel and
undirected time Dijkstra; and writes validated GeoJSON/JSON files to
``docs/explorer/data/``.

Never imports ``server/`` and never modifies ``data/``.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse.csgraph import dijkstra
from shapely import make_valid, set_precision
from shapely.geometry import GeometryCollection, LineString, MultiLineString, MultiPolygon, Polygon

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze.nh_travel_matrix import ACCESS_SPEED, _district_points
from scripts.analyze.port_hinterland_model import COMMERCIAL_PORT_MATRIX_DATA, PORT_MATRIX_DATA
from scripts.analyze.producer_io import is_island_state
from scripts.clean.graph_builder import PROJ_EPSG, load_highway_source, load_or_build_cached_graph, validate_graph_metadata

DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_OUT_DIR = PROJECT_ROOT / "docs" / "explorer" / "data"
COORD_PRECISION = 1e-4

MAJOR_PORT_NAMES = {name for name, _ in PORT_MATRIX_DATA.values()}
PORT_SHORT_NAMES = {
    "Deendayal Port (Kandla)": "Kandla",
    "Mumbai Port": "Mumbai",
    "Jawaharlal Nehru Port (JNPT/Navi Mumbai)": "JNPT",
    "Mormugao Port": "Mormugao",
    "New Mangalore Port": "New Mangalore",
    "Cochin Port": "Cochin",
    "V.O. Chidambaranar Port (Tuticorin)": "Tuticorin",
    "Chennai Port": "Chennai",
    "Kamarajar Port (Ennore)": "Ennore",
    "Visakhapatnam Port": "Visakhapatnam",
    "Paradip Port": "Paradip",
    "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex": "Kolkata/Haldia",
    "Mundra Port": "Mundra",
    "Pipavav Port": "Pipavav",
    "Hazira Port": "Hazira",
    "Dahej Port": "Dahej",
    "Dhamra Port": "Dhamra",
    "Gangavaram Port": "Gangavaram",
    "Krishnapatnam Port": "Krishnapatnam",
    "Karaikal Port": "Karaikal",
    "Vizhinjam International Seaport": "Vizhinjam",
    "Kattupalli Port": "Kattupalli",
}


def _district_key(state: object, district: object) -> tuple[str, str]:
    return (str(state).strip().casefold(), str(district).strip().casefold())


def _clean_num(val: object, digits: int = 2) -> float | int | None:
    if val is None or val is pd.NA:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    if digits == 0:
        return int(round(f))
    return round(f, digits)


def _clean_str(val: object) -> str | None:
    if val is None or val is pd.NA:
        return None
    if isinstance(val, float) and math.isnan(val):
        return None
    s = str(val).strip()
    return s if s and s.casefold() not in {"nan", "none", "null", "na"} else None


def _extract_polygonal(geom):
    """Return only polygonal parts of a geometry after make_valid."""
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    if isinstance(geom, GeometryCollection):
        polys = []
        for part in geom.geoms:
            if isinstance(part, Polygon) and not part.is_empty and part.area > 0:
                polys.append(part)
            elif isinstance(part, MultiPolygon):
                polys.extend(p for p in part.geoms if not p.is_empty and p.area > 0)
        if not polys:
            return None
        return polys[0] if len(polys) == 1 else MultiPolygon(polys)
    return None


def _extract_linear(geom):
    """Return only linear parts of a geometry after make_valid."""
    if geom is None or geom.is_empty:
        return None
    if isinstance(geom, (LineString, MultiLineString)):
        return geom
    if isinstance(geom, GeometryCollection):
        lines = []
        for part in geom.geoms:
            if isinstance(part, LineString) and not part.is_empty:
                lines.append(part)
            elif isinstance(part, MultiLineString):
                lines.extend(l for l in part.geoms if not l.is_empty)
        if not lines:
            return None
        return lines[0] if len(lines) == 1 else MultiLineString(lines)
    return None


def _simplify_and_validate(geom, tolerance: float, *, linear: bool = False):
    """Simplify with topology preservation, round to 1e-4 deg, make_valid, and re-extract."""
    raw = make_valid(geom)
    simp = make_valid(raw.simplify(tolerance, preserve_topology=True))
    if simp.is_empty:
        simp = raw
    try:
        prec = set_precision(simp, grid_size=COORD_PRECISION)
    except Exception:
        prec = set_precision(simp, grid_size=COORD_PRECISION, mode="pointwise")
    valid = make_valid(prec)
    extracted = _extract_linear(valid) if linear else _extract_polygonal(valid)
    if extracted is None or extracted.is_empty:
        try:
            prec_fb = set_precision(raw, grid_size=COORD_PRECISION)
        except Exception:
            prec_fb = set_precision(raw, grid_size=COORD_PRECISION, mode="pointwise")
        valid_fb = make_valid(prec_fb)
        extracted = _extract_linear(valid_fb) if linear else _extract_polygonal(valid_fb)
    if extracted is None or extracted.is_empty:
        raise ValueError(f"Geometry collapsed to empty after simplification/precision rounding: {geom.geom_type}")
    return extracted


def _round_coords_obj(coords):
    """Recursively round GeoJSON coordinates to 4 decimal places."""
    if not coords:
        return coords
    if isinstance(coords[0], (int, float)):
        return [round(float(coords[0]), 4), round(float(coords[1]), 4)]
    return [_round_coords_obj(c) for c in coords]


def _write_compact_geojson(gdf: gpd.GeoDataFrame, path: Path, *, expected_count: int, linear: bool = False) -> int:
    """Write a compact 4-decimal GeoJSON, re-read from disk, and verify validity on every feature."""
    fc_dict = json.loads(gdf.to_json(na="null", drop_id=True))
    # Ensure exact 4-decimal coordinate formatting and remove unnecessary whitespace
    for feat in fc_dict["features"]:
        geom = feat.get("geometry")
        if geom and "coordinates" in geom:
            geom["coordinates"] = _round_coords_obj(geom["coordinates"])
        # Convert any float NaN defensively
        props = feat.get("properties") or {}
        for k, v in list(props.items()):
            if isinstance(v, float) and not math.isfinite(v):
                props[k] = None
    fc_dict.pop("crs", None)
    text = json.dumps(fc_dict, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    path.write_text(text, encoding="utf-8")

    # Mandatory AGENTS.md post-write re-read validation
    reloaded = gpd.read_file(path)
    if len(reloaded) != expected_count:
        raise ValueError(f"{path.name}: expected {expected_count} features, got {len(reloaded)}")
    if reloaded.geometry.isna().any() or reloaded.geometry.is_empty.any():
        raise ValueError(f"{path.name}: null or empty geometry after write")
    invalid = ~reloaded.geometry.is_valid
    if invalid.any():
        # Repair only invalid features once with buffer(0) / make_valid and retry
        raise ValueError(f"{path.name}: {int(invalid.sum())} invalid geometries after GeoJSON round-trip")
    minx, miny, maxx, maxy = reloaded.total_bounds
    if not (66.0 <= minx and maxx <= 99.0 and 5.0 <= miny and maxy <= 39.0):
        raise ValueError(f"{path.name}: bounds out of India EPSG:4326 range: {(minx, miny, maxx, maxy)}")
    if linear:
        bad = ~reloaded.geometry.geom_type.isin(["LineString", "MultiLineString"])
    else:
        bad = ~reloaded.geometry.geom_type.isin(["Polygon", "MultiPolygon"])
    if bad.any():
        raise ValueError(f"{path.name}: unexpected geometry types: {reloaded.geometry.geom_type[bad].value_counts().to_dict()}")
    return path.stat().st_size


def _write_compact_json(payload: object, path: Path) -> int:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    path.write_text(text, encoding="utf-8")
    return path.stat().st_size


def _load_aliases(path: Path) -> list[dict[str, str]]:
    """Parse district_aliases.csv skipping comment lines."""
    aliases: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8") as fh:
        lines = [line for line in fh if line.strip() and not line.lstrip().startswith("#")]
    reader = csv.DictReader(lines)
    for row in reader:
        alias = (row.get("alias") or "").strip()
        state = (row.get("state") or "").strip()
        district = (row.get("district") or "").strip()
        if alias and state and district:
            aliases.append({"a": alias, "s": state, "d": district})
    return aliases


def _short_mmlp_name(name: str) -> str:
    s = name.replace("MMLP ", "").strip()
    if " (" in s:
        s = s.split(" (", 1)[0]
    return s


def _compute_mmlp_matrix(
    data_dir: Path,
    districts_gdf: gpd.GeoDataFrame,
    mmlps_df: pd.DataFrame,
    summary_df: pd.DataFrame,
    cache_dir: Path,
) -> tuple[list[list[float | None]], float]:
    """Compute exact 780 x 20 MMLP drive-hour matrix using Stage 4 multi-component snapping.

    Because the highway graph is undirected, running Dijkstra from the ~80 snapped
    MMLP candidate nodes is mathematically identical to running from the ~3,000
    district candidate nodes, and roughly 10x faster.
    """
    t0 = time.perf_counter()
    loaded = load_highway_source(data_dir)
    if loaded is None:
        raise FileNotFoundError(f"No highway source found under {data_dir / 'roads'}")
    nh, _ = loaded
    fields = load_or_build_cached_graph(nh, cache_dir=cache_dir)
    validate_graph_metadata(*fields)
    graph = SimpleNamespace(**dict(zip(
        ("nh_graph", "nh_distance_graph", "nh_node_xy", "nh_comp_labels", "nh_tree", "nh_bridge_mask"),
        fields,
    )))

    # Project districts and MMLPs to EPSG:7755 exactly as nh_travel_matrix.py does
    dist_pts = _district_points(districts_gdf)
    mmlp_gs = gpd.GeoSeries(
        gpd.points_from_xy(mmlps_df["longitude"].astype(float), mmlps_df["latitude"].astype(float)),
        crs=4326,
    ).to_crs(PROJ_EPSG)
    mmlp_pts = np.column_stack((mmlp_gs.x.to_numpy(dtype=float), mmlp_gs.y.to_numpy(dtype=float)))

    n_dist = len(districts_gdf)
    n_mmlp = len(mmlps_df)
    print(f"[export_explorer_data] Snapping {n_dist} districts and {n_mmlp} MMLPs...", flush=True)
    origin_cands = [kernel.candidates_for_point(p, graph) for p in dist_pts]
    mmlp_cands = [kernel.candidates_for_point(p, graph) for p in mmlp_pts]

    # Collect unique MMLP candidate source nodes
    source_nodes_set: set[int] = set()
    for cdict in mmlp_cands:
        for entries in cdict.values():
            for _, node_id in entries:
                source_nodes_set.add(int(node_id))
    source_nodes = sorted(source_nodes_set)
    node_to_row = {nid: idx for idx, nid in enumerate(source_nodes)}
    print(f"[export_explorer_data] Running batched Dijkstra from {len(source_nodes)} MMLP candidate nodes...", flush=True)

    # Batched Dijkstra from all unique MMLP source nodes (chunks of 16)
    node_hours_rows: dict[int, np.ndarray] = {}
    for offset in range(0, len(source_nodes), 16):
        batch = source_nodes[offset:offset + 16]
        dist_mat = dijkstra(graph.nh_graph, directed=False, indices=batch)
        for j, nid in enumerate(batch):
            node_hours_rows[nid] = dist_mat[j]

    # Group hub entries by component for fast lookup
    hub_by_comp: dict[int, list[tuple[int, float, int]]] = {}
    for h_idx, cdict in enumerate(mmlp_cands):
        for comp, entries in cdict.items():
            lst = hub_by_comp.setdefault(comp, [])
            for h_dist, h_node in entries:
                lst.append((h_idx, float(h_dist), int(h_node)))

    matrix = np.full((n_dist, n_mmlp), np.inf, dtype=np.float64)
    for d_idx in range(n_dist):
        oc = origin_cands[d_idx]
        if not oc:
            continue
        for comp, o_entries in oc.items():
            h_entries = hub_by_comp.get(comp)
            if not h_entries:
                continue
            o_nodes = np.array([int(n) for _, n in o_entries], dtype=np.int64)
            o_hrs = np.array([float(d) / 1000.0 / ACCESS_SPEED for d, _ in o_entries], dtype=np.float64)
            for h_idx, h_dist, h_node in h_entries:
                net = node_hours_rows[h_node][o_nodes]
                if not np.isfinite(net).all():
                    raise kernel.DataIntegrityError("Same-component MMLP pair unreachable on highway graph")
                tot = net + o_hrs + (h_dist / 1000.0 / ACCESS_SPEED)
                best = float(np.min(tot))
                if best < matrix[d_idx, h_idx]:
                    matrix[d_idx, h_idx] = best

    # Same exact point check (consistent with nh_travel_matrix.py)
    for d_idx in range(n_dist):
        for h_idx in range(n_mmlp):
            if np.isfinite(matrix[d_idx, h_idx]) and np.all(mmlp_pts[h_idx] == dist_pts[d_idx]):
                matrix[d_idx, h_idx] = 0.0

    # Cross-check min MMLP time per district against Stage 4 nh_district_travel_time_summary.csv
    summary_lookup = {
        _district_key(r["state"], r["district"]): r
        for r in summary_df.to_dict("records")
    }
    max_diff = 0.0
    mismatches = 0
    rows_out: list[list[float | None]] = []
    for d_idx, d_row in enumerate(districts_gdf[["state", "district"]].to_dict("records")):
        island = is_island_state(d_row["state"])
        vals: list[float | None] = []
        for h_idx in range(n_mmlp):
            v = matrix[d_idx, h_idx]
            if island or not np.isfinite(v):
                vals.append(None)
            else:
                vals.append(round(float(v), 2))
        rows_out.append(vals)

        s_row = summary_lookup[_district_key(d_row["state"], d_row["district"])]
        expected = s_row.get("mmlp_drive_time_hours")
        valid_vals = [x for x in vals if x is not None]
        if valid_vals and expected is not None and math.isfinite(float(expected)):
            diff = abs(min(valid_vals) - float(expected))
            max_diff = max(max_diff, diff)
            if diff > 0.02:
                mismatches += 1
        elif bool(valid_vals) != (expected is not None and math.isfinite(float(expected)) and not island):
            mismatches += 1

    elapsed = time.perf_counter() - t0
    print(
        f"[export_explorer_data] MMLP matrix complete in {elapsed:.1f}s "
        f"(Stage 4 min-time max_diff={max_diff:.3f}h, mismatches={mismatches})",
        flush=True,
    )
    if mismatches > 0:
        raise ValueError(f"MMLP matrix diverges from Stage 4 summary on {mismatches} districts (max_diff={max_diff:.3f}h)")
    return rows_out, elapsed


def export_all(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    out_dir: Path = DEFAULT_OUT_DIR,
    cache_dir: Path | None = None,
) -> dict[str, int]:
    """Generate all compact static assets in ``out_dir`` and return {filename: bytes}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = json.loads((data_dir / "analysis" / "producer_manifest.json").read_text(encoding="utf-8"))
    version_manifest = json.loads((data_dir / "version_manifest.json").read_text(encoding="utf-8"))
    run_id = manifest["run_id"]
    print(f"[export_explorer_data] Exporting for Stage 4 run_id={run_id}", flush=True)

    # Load authoritative source layers
    states_gdf = gpd.read_parquet(data_dir / "administrative" / "india_states_lgd.parquet").to_crs(4326)
    districts_gdf = gpd.read_parquet(data_dir / "administrative" / "india_districts_lgd.parquet").to_crs(4326)
    summary_df = pd.read_csv(data_dir / "analysis" / "nh_district_travel_time_summary.csv")
    modal_df = pd.read_csv(data_dir / "analysis" / "district_freight_modal_split.csv")
    hinterland_df = pd.read_csv(data_dir / "analysis" / "district_port_hinterland_catchment.csv")
    port_matrix_df = pd.read_csv(data_dir / "analysis" / "nh_district_port_matrix.csv")
    access_df = pd.read_csv(data_dir / "analysis" / "india_district_access_summary.csv")
    access_df = access_df[access_df["district"] != "__STATE__"].copy()
    pop_df = pd.read_csv(data_dir / "demographic" / "district_population_estimates.csv")

    ports_df = pd.read_csv(data_dir / "logistics_hubs" / "ports.csv")
    mmlps_df = pd.read_csv(data_dir / "logistics_hubs" / "mmlps.csv")
    icds_df = pd.read_csv(data_dir / "logistics_hubs" / "icds.csv")
    icps_df = pd.read_csv(data_dir / "logistics_hubs" / "icps.csv")
    air_cargo_df = pd.read_csv(data_dir / "logistics_hubs" / "air_cargo.csv")
    ind_nodes_df = pd.read_csv(data_dir / "logistics_hubs" / "industrial_nodes.csv")
    pm_mitra_df = pd.read_csv(data_dir / "logistics_hubs" / "pm_mitra_parks.csv")
    ind_estates_df = pd.read_csv(data_dir / "logistics_hubs" / "industrial_estates.csv")

    # Lookup maps keyed by (state.casefold(), district.casefold())
    def make_map(df: pd.DataFrame) -> dict[tuple[str, str], dict]:
        return {_district_key(r["state"], r["district"]): r for r in df.to_dict("records")}

    sum_map = make_map(summary_df)
    mod_map = make_map(modal_df)
    hin_map = make_map(hinterland_df)
    pm_map = make_map(port_matrix_df)
    acc_map = make_map(access_df)
    pop_map = make_map(pop_df)

    # Sort districts deterministically by (state, district)
    districts_gdf = districts_gdf.sort_values(["state", "district"], kind="mergesort").reset_index(drop=True)
    states_gdf = states_gdf.sort_values(["state"], kind="mergesort").reset_index(drop=True)

    sizes: dict[str, int] = {}

    # 1. states.geojson
    states_out = gpd.GeoDataFrame(
        {"state": states_gdf["state"].astype(str)},
        geometry=[_simplify_and_validate(g, tolerance=0.01) for g in states_gdf.geometry],
        crs=4326,
    )
    sizes["states.geojson"] = _write_compact_geojson(states_out, out_dir / "states.geojson", expected_count=36)

    # 2. districts.geojson (with scorecard attributes)
    dist_records = []
    dist_geoms = []
    pop26_list: list[int | None] = []
    pop11_list: list[int | None] = []
    island_list: list[int] = []

    for row in districts_gdf.itertuples(index=False):
        k = _district_key(row.state, row.district)
        s = sum_map[k]
        m = mod_map[k]
        h = hin_map[k]
        a = acc_map[k]
        p = pop_map[k]

        code = _clean_num(row.district_code, 0)
        pop11 = _clean_num(p.get("pop_2011"), 0)
        pop26 = _clean_num(p.get("pop_2026_projected"), 0)
        island = bool(s.get("is_island") or is_island_state(row.state))

        pop11_list.append(pop11)
        pop26_list.append(pop26)
        island_list.append(1 if island else 0)

        dist_records.append({
            "state": str(row.state),
            "district": str(row.district),
            "code": code,
            "pop11": pop11,
            "pop26": pop26,
            "is_island": island,
            "nh_km": _clean_num(s.get("highway_access_dist_km"), 1),
            "port_h": _clean_num(s.get("port_drive_time_hours"), 2),
            "port_km": _clean_num(s.get("port_road_distance_km"), 1),
            "port_name": _clean_str(s.get("nearest_port_name")),
            "gct_h": _clean_num(s.get("freight_terminal_drive_time_hours"), 2),
            "icd_h": _clean_num(s.get("icd_drive_time_hours"), 2),
            "mmlp_h": _clean_num(s.get("mmlp_drive_time_hours"), 2),
            "rail_10pct": _clean_num(a.get("rail_station_within_10km_pct"), 1),
            "nh_10pct": _clean_num(a.get("nh_within_10km_pct"), 1),
            "opt_mode": _clean_str(m.get("optimal_mode")),
            "road_cost": _clean_num(m.get("road_cost_per_ton_inr"), 0),
            "rail_cost": _clean_num(m.get("rail_cost_per_ton_inr"), 0),
            "dfc_cost": _clean_num(m.get("dfc_cost_per_ton_inr"), 0),
            "cost_save_pct": _clean_num(m.get("modal_shift_savings_pct"), 1),
            "co2_save_pct": _clean_num(m.get("co2_savings_pct"), 1),
            "co2_save_kg": _clean_num(m.get("co2_savings_kg_per_ton"), 1),
            "road_co2": _clean_num(m.get("road_co2_kg_per_ton"), 1),
            "rail_co2": _clean_num(m.get("rail_co2_kg_per_ton"), 1),
            "dfc_co2": _clean_num(m.get("dfc_co2_kg_per_ton"), 1),
            "prim_port": _clean_str(h.get("primary_port")),
            "prim_prob": _clean_num(h.get("primary_port_probability"), 1),
            "sec_port": _clean_str(h.get("secondary_port")),
            "sec_prob": _clean_num(h.get("secondary_port_probability"), 1),
            "hinterland": _clean_str(h.get("hinterland_category")),
            "contest": _clean_num(h.get("contestability_index"), 3),
        })
        dist_geoms.append(_simplify_and_validate(row.geometry, tolerance=0.015))

    districts_out = gpd.GeoDataFrame(dist_records, geometry=dist_geoms, crs=4326)
    sizes["districts.geojson"] = _write_compact_geojson(
        districts_out, out_dir / "districts.geojson", expected_count=780
    )

    # 3. hubs.json
    cap_by_name = {name: float(cap) for name, cap in COMMERCIAL_PORT_MATRIX_DATA.values()}
    ports_meta = []
    ports_by_name = {str(r["name"]): r for r in ports_df.to_dict("records")}
    for col, (name, cap_mt) in COMMERCIAL_PORT_MATRIX_DATA.items():
        pr = ports_by_name[name]
        ports_meta.append({
            "key": col.replace("drive_hours_to_", "", 1),
            "code": _clean_str(pr.get("hub_code")),
            "unlocode": _clean_str(pr.get("unlocode")),
            "name": name,
            "short": PORT_SHORT_NAMES.get(name, name),
            "hub_type": _clean_str(pr.get("hub_type")),
            "major": name in MAJOR_PORT_NAMES,
            "cap_mt": round(float(cap_mt), 2),
            "state": _clean_str(pr.get("state")),
            "city": _clean_str(pr.get("city")),
            "precision": _clean_str(pr.get("coord_precision")),
            "lon": _clean_num(pr.get("longitude"), 4),
            "lat": _clean_num(pr.get("latitude"), 4),
        })

    hubs_payload = {
        "ports": ports_meta,
        "mmlps": [
            {
                "code": _clean_str(r.get("hub_code")),
                "name": _clean_str(r.get("name")),
                "short": _short_mmlp_name(str(r.get("name"))),
                "state": _clean_str(r.get("state")),
                "city": _clean_str(r.get("city")),
                "precision": _clean_str(r.get("coord_precision")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in mmlps_df.to_dict("records")
        ],
        "icds": [
            {
                "code": _clean_str(r.get("hub_code")),
                "name": _clean_str(r.get("name")),
                "state": _clean_str(r.get("state")),
                "city": _clean_str(r.get("city")),
                "precision": _clean_str(r.get("coord_precision")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in icds_df.to_dict("records")
        ],
        "icps": [
            {
                "code": _clean_str(r.get("hub_code")),
                "name": _clean_str(r.get("name")),
                "state": _clean_str(r.get("state")),
                "city": _clean_str(r.get("city")),
                "precision": _clean_str(r.get("coord_precision")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in icps_df.to_dict("records")
        ],
        "air_cargo": [
            {
                "code": _clean_str(r.get("hub_code")),
                "name": _clean_str(r.get("name")),
                "state": _clean_str(r.get("state")),
                "city": _clean_str(r.get("city")),
                "precision": _clean_str(r.get("coord_precision")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in air_cargo_df.to_dict("records")
        ],
        "industrial_nodes": [
            {
                "name": _clean_str(r.get("name")),
                "corridor": _clean_str(r.get("corridor")),
                "node_type": _clean_str(r.get("node_type")),
                "state": _clean_str(r.get("state")),
                "status": _clean_str(r.get("status")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in ind_nodes_df.to_dict("records")
        ],
        "pm_mitra_parks": [
            {
                "name": _clean_str(r.get("name")),
                "state": _clean_str(r.get("state")),
                "city": _clean_str(r.get("city")),
                "area_acres": _clean_num(r.get("area_acres"), 0),
                "status": _clean_str(r.get("status")),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in pm_mitra_df.to_dict("records")
        ],
        "industrial_estates": [
            {
                "code": _clean_str(r.get("hub_code")),
                "name": _clean_str(r.get("name")),
                "estate_type": _clean_str(r.get("estate_type")),
                "state": _clean_str(r.get("state")),
                "district": _clean_str(r.get("district")),
                "area_sqkm": _clean_num(r.get("area_sqkm"), 2),
                "lon": _clean_num(r.get("longitude"), 4),
                "lat": _clean_num(r.get("latitude"), 4),
            }
            for r in ind_estates_df.to_dict("records")
        ],
    }
    sizes["hubs.json"] = _write_compact_json(hubs_payload, out_dir / "hubs.json")

    # 4. dfc.geojson
    dfc_gdf = gpd.read_file(data_dir / "rail" / "dfc_network.geojson").to_crs(4326)
    dfc_out = gpd.GeoDataFrame(
        {
            "name": dfc_gdf["name"].astype(str),
            "corridor": dfc_gdf["corridor"].astype(str),
            "length_km": [_clean_num(x, 1) for x in dfc_gdf["length_km"]],
            "official_km": [_clean_num(x, 0) for x in dfc_gdf["official_length_km"]],
            "status": dfc_gdf["status"].astype(str),
        },
        geometry=[_simplify_and_validate(g, tolerance=0.005, linear=True) for g in dfc_gdf.geometry],
        crs=4326,
    )
    sizes["dfc.geojson"] = _write_compact_geojson(dfc_out, out_dir / "dfc.geojson", expected_count=3, linear=True)

    # 5. isochrones_ports.geojson
    p_iso = gpd.read_file(data_dir / "analysis" / "major_ports_isochrones.geojson").to_crs(4326)
    p_iso_out = gpd.GeoDataFrame(
        {
            "hub": p_iso["hub_name"].astype(str),
            "short": [PORT_SHORT_NAMES.get(str(n), str(n)) for n in p_iso["hub_name"]],
            "code": p_iso["hub_code"].astype(str),
            "h": [_clean_num(x, 0) for x in p_iso["time_threshold_hours"]],
        },
        geometry=[_simplify_and_validate(g, tolerance=0.025) for g in p_iso.geometry],
        crs=4326,
    )
    sizes["isochrones_ports.geojson"] = _write_compact_geojson(
        p_iso_out, out_dir / "isochrones_ports.geojson", expected_count=len(p_iso)
    )

    # 6. isochrones_mmlps.geojson
    m_iso = gpd.read_file(data_dir / "analysis" / "mmlp_isochrones.geojson").to_crs(4326)
    m_iso_out = gpd.GeoDataFrame(
        {
            "hub": m_iso["hub_name"].astype(str),
            "short": [_short_mmlp_name(str(n)) for n in m_iso["hub_name"]],
            "code": m_iso["hub_code"].astype(str),
            "h": [_clean_num(x, 0) for x in m_iso["time_threshold_hours"]],
        },
        geometry=[_simplify_and_validate(g, tolerance=0.025) for g in m_iso.geometry],
        crs=4326,
    )
    sizes["isochrones_mmlps.geojson"] = _write_compact_geojson(
        m_iso_out, out_dir / "isochrones_mmlps.geojson", expected_count=len(m_iso)
    )

    # 7. port_matrix_compact.json (780 x 22)
    port_cols = list(COMMERCIAL_PORT_MATRIX_DATA.keys())
    pm_times: list[list[float | None]] = []
    for row in districts_gdf[["state", "district"]].itertuples(index=False):
        k = _district_key(row.state, row.district)
        pm_r = pm_map[k]
        island = is_island_state(row.state)
        if island:
            pm_times.append([None] * len(port_cols))
        else:
            pm_times.append([_clean_num(pm_r.get(col), 2) for col in port_cols])

    port_matrix_payload = {
        "alpha": float(manifest["config"]["alpha"]),
        "beta": float(manifest["config"]["beta"]),
        "ports": [
            {
                "key": pm["key"],
                "name": pm["name"],
                "short": pm["short"],
                "major": pm["major"],
                "cap_mt": pm["cap_mt"],
                "unlocode": pm["unlocode"],
                "lon": pm["lon"],
                "lat": pm["lat"],
            }
            for pm in ports_meta
        ],
        "t": pm_times,
    }
    sizes["port_matrix_compact.json"] = _write_compact_json(port_matrix_payload, out_dir / "port_matrix_compact.json")

    # 8. mmlp_matrix_compact.json (780 x 20 computed on canonical highway graph)
    if cache_dir is not None:
        resolved_cache = Path(cache_dir)
        resolved_cache.mkdir(parents=True, exist_ok=True)
        mmlp_times, _ = _compute_mmlp_matrix(data_dir, districts_gdf, mmlps_df, summary_df, resolved_cache)
    else:
        with tempfile.TemporaryDirectory(prefix="gis4l_mmlp_cache_") as tmp:
            mmlp_times, _ = _compute_mmlp_matrix(data_dir, districts_gdf, mmlps_df, summary_df, Path(tmp))

    mmlp_matrix_payload = {
        "mmlps": [
            {
                "code": m["code"],
                "name": m["name"],
                "short": m["short"],
                "state": m["state"],
                "city": m["city"],
                "lon": m["lon"],
                "lat": m["lat"],
            }
            for m in hubs_payload["mmlps"]
        ],
        "pop26": pop26_list,
        "pop11": pop11_list,
        "is_island": island_list,
        "t": mmlp_times,
    }
    sizes["mmlp_matrix_compact.json"] = _write_compact_json(mmlp_matrix_payload, out_dir / "mmlp_matrix_compact.json")

    # 9. meta.json
    fp = manifest["config"]["freight_parameters"]
    meta_payload = {
        "data_version": version_manifest.get("data_version"),
        "stage4_run_id": run_id,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "district_count": len(districts_out),
        "state_count": len(states_out),
        "port_count": len(ports_meta),
        "major_port_count": sum(1 for p in ports_meta if p["major"]),
        "mmlp_count": len(mmlps_df),
        "graph_nodes": manifest["graph"]["node_count"],
        "graph_edges": manifest["graph"]["edge_count"],
        "gravity_defaults": {
            "alpha": float(manifest["config"]["alpha"]),
            "beta": float(manifest["config"]["beta"]),
            "scope": manifest["config"]["gravity_scope"],
        },
        "co2_factors": {
            "road": float(fp["road_co2_g_per_tkm"]),
            "rail": float(fp["rail_co2_g_per_tkm"]),
            "dfc": float(fp["dfc_co2_g_per_tkm"]),
        },
        "aliases": _load_aliases(data_dir / "aliases" / "district_aliases.csv"),
    }
    sizes["meta.json"] = _write_compact_json(meta_payload, out_dir / "meta.json")

    total = sum(sizes.values())
    print("\n[export_explorer_data] Export summary:")
    for fname, nbytes in sizes.items():
        print(f"  {fname:28s} {nbytes / 1024:8.1f} KB")
    print(f"  {'TOTAL':28s} {total / (1024 * 1024):8.2f} MB")
    return sizes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--cache-dir", type=Path, default=None, help="Optional directory for highway graph cache")
    args = parser.parse_args()
    export_all(data_dir=args.data_dir, out_dir=args.out_dir, cache_dir=args.cache_dir)


if __name__ == "__main__":
    main()
