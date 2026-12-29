"""Audit of the seven Stage 4 outputs: provenance, internal consistency and recomputation.

Every rule is one result that names the rows breaking it. The fast part reads only files. The full part also
builds the highway graph and recomputes a sample of districts and every catchment. Entry nodes and the choice among hubs
are worked out here, not with the producers' code; the graph builder and the path kernel are shared. Catchments are
rebuilt with the producer's hull function, and separately tested against the nodes they stand for.
"""
from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import KDTree
from shapely.geometry import MultiPoint

from scripts.analyze import freight_cost_core as freight
from scripts.analyze import generate_isochrones as iso_producer
from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze.nh_travel_matrix import ACCESS_SPEED, HUB_FILES, KINDS, SUMMARY_COLUMNS
from scripts.analyze.port_hinterland_model import PORT_MATRIX_DATA, build_port_hinterland, port_matrix_for_scope
from scripts.analyze.producer_io import (
    MANIFEST_FILENAME, district_dfc_station_km, district_population, is_island_state,
)
from scripts.analyze.producer_manifest import REQUIRED_ARTIFACTS, read_manifest, validate_manifest
from scripts.clean import graph_builder as builder

REPO_ROOT = Path(__file__).resolve().parents[2]
PROJ = builder.PROJ_EPSG
IDENTITY = ["state", "district", "district_code"]
PORT_HOURS = list(PORT_MATRIX_DATA)
PORT_KM = [column.replace("drive_hours_to_", "road_km_to_", 1) for column in PORT_MATRIX_DATA]
COLUMNS = {
    "summary": SUMMARY_COLUMNS,
    "freight": IDENTITY + ["pop_2011", "is_island", "target_port", "road_distance_km", "road_drive_time_hours",
                           "road_cost_per_ton_inr", "rail_cost_per_ton_inr", "dfc_cost_per_ton_inr", "optimal_mode",
                           "modal_shift_savings_inr", "modal_shift_savings_pct", "break_even_distance_km",
                           "road_co2_kg_per_ton", "rail_co2_kg_per_ton", "dfc_co2_kg_per_ton",
                           "co2_savings_kg_per_ton", "co2_savings_pct"],
    "hinterland": IDENTITY + ["pop_2011", "is_island", "primary_port", "primary_port_probability", "primary_port_drive_hours",
                              "secondary_port", "secondary_port_probability", "secondary_port_drive_hours",
                              "hinterland_category", "contestability_index"],
}
ISOCHRONE_STATUS = ("ok", "invalid_coordinates", "no_highway_within_150km", "feeder_exceeds_threshold", "unsupported_threshold")
NORTH_EAST = {"assam", "arunachal pradesh", "manipur", "meghalaya", "mizoram", "nagaland", "sikkim", "tripura"}
SAMPLE_DISTRICTS = 24


def matching_rows(left, right) -> np.ndarray:
    """Per row: the columns of ``right`` hold the same values in ``left`` (numbers within 1e-9, missing equals missing)."""
    if len(left) != len(right) or not set(right) <= set(left):
        return np.zeros(max(len(left), 1), dtype=bool)
    ok = np.ones(len(right), dtype=bool)
    for column in right:
        a, b = left[column].reset_index(drop=True), right[column].reset_index(drop=True)
        if pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b):
            equal = np.isclose(a.astype(float), b.astype(float), rtol=0, atol=1e-9)
        else:
            equal = np.array([type(x) is type(y) and x == y for x, y in zip(a.astype(object), b.astype(object))], dtype=bool)
        ok &= (a.isna() & b.isna()).to_numpy() | equal
    return ok


def valid_routes(km, hours, straight=None, minutes=None) -> pd.Series:
    """Per row: distance and time are missing together, and could be a real 35-90 km/h route before rounding,
    no shorter than the straight line and with minutes equal to 60 x hours."""
    km, hours = pd.to_numeric(km, errors="coerce"), pd.to_numeric(hours, errors="coerce")
    ok = np.isfinite(km) & np.isfinite(hours) & (km >= 0) & (hours >= 0)
    ok &= (km + 0.05 + 1e-9 >= 35 * (hours - 0.005)) & (km - 0.05 - 1e-9 <= 90 * (hours + 0.005))
    missing = km.isna() & hours.isna()
    if straight is not None:
        ok &= (straight >= 0) & (straight <= km + 0.1 + 1e-9)
        missing &= straight.isna()
    if minutes is not None:
        ok &= (minutes - 60 * hours).abs() <= 0.35 + 1e-9
        missing &= minutes.isna()
    return ok | missing


class Rules:
    """Reports row masks as audit results that name the first offenders."""

    def __init__(self, check, labels):
        self.check, self.labels = check, list(labels)

    def __call__(self, dataset, name, ok, labels=None):
        labels = self.labels if labels is None else list(labels)
        ok = np.asarray(ok, dtype=bool)
        bad = np.flatnonzero(~ok)
        named = "; ".join(str(labels[i]) if i < len(labels) else f"row {i}" for i in bad[:5])
        self.check(dataset, name, "FAIL", not len(bad), f"{len(ok)} rows" if not len(bad) else f"{len(bad)} of {len(ok)} rows: {named}")


# ---- fast checks ----------------------------------------------------------------------------------

def freight_costs(summary, parameters, source_root=None) -> pd.DataFrame:
    """Every row of the freight table, from the summary and the shared cost model."""
    dfc_km = district_dfc_station_km(summary, source_root) if source_root is not None else None
    rows = []
    for idx, row in summary.iterrows():
        out = dict.fromkeys(COLUMNS["freight"][5:])
        out.update(target_port=row["nearest_port_name"], optimal_mode="N/A (Island / Isolated)")
        if not is_island_state(row["state"]) and pd.notna(row["port_road_distance_km"]):
            terminal = row["freight_terminal_road_distance_km"]
            station_km = None if dfc_km is None or pd.isna(dfc_km.loc[idx]) else float(dfc_km.loc[idx])
            unit = freight.calculate_unit_costs(
                row["port_road_distance_km"], row["port_drive_time_hours"],
                None if pd.isna(terminal) else terminal,
                freight.normalize_freight_state(row["state"]), parameters,
                dfc_station_km=station_km,
                dfc_eligible=None if dfc_km is None else freight.is_dfc_corridor_eligible(station_km, row["nearest_port_name"]),
            )
            out.update(road_distance_km=round(unit.road.distance_km, 1), road_drive_time_hours=round(unit.road.transit_time_hours, 2),
                       road_cost_per_ton_inr=round(unit.road.cost_per_ton_inr, 1),
                       rail_cost_per_ton_inr=round(unit.conventional_rail.cost_per_ton_inr, 1),
                       dfc_cost_per_ton_inr=round(unit.dfc_rail.cost_per_ton_inr, 1) if unit.dfc_rail else None,
                       optimal_mode=unit.optimal_mode, modal_shift_savings_inr=round(unit.modal_shift_savings_per_ton_inr, 1),
                       modal_shift_savings_pct=round(unit.modal_shift_savings_pct, 1),
                       break_even_distance_km=unit.break_even_distance_km,
                       road_co2_kg_per_ton=round(unit.road.co2_kg_per_ton, 2),
                       rail_co2_kg_per_ton=round(unit.conventional_rail.co2_kg_per_ton, 2),
                       dfc_co2_kg_per_ton=round(unit.dfc_rail.co2_kg_per_ton, 2) if unit.dfc_rail else None,
                       co2_savings_kg_per_ton=round(unit.co2_savings_kg_per_ton, 2),
                       co2_savings_pct=round(unit.co2_savings_pct, 1))
        rows.append(out)
    return as_read(pd.DataFrame(rows))


def as_read(frame) -> pd.DataFrame:
    """A frame as it comes back from its CSV file ("N/A" and None both become missing)."""
    return pd.read_csv(io.StringIO(frame.to_csv(index=False)))


def table_checks(check, source_root, tables, parquet, config) -> bool:
    """The rules for the four district tables; False (after reporting it) if a table lacks its columns."""
    layer = gpd.read_file(source_root / "administrative/india_districts_lgd.geojson")
    districts, points = layer[IDENTITY], district_points(layer)
    population = district_population(districts, pd.read_csv(source_root / "demographic/district_population_estimates.csv"))
    islands = districts.state.map(is_island_state)
    ports = pd.read_csv(source_root / HUB_FILES["port"][0])
    major_hours_to = {port_column(name): name for name in ports.loc[ports.hub_type == "major_port", "name"]}
    hours_to = {port_column(name): name for name in ports.loc[ports.hub_type.isin(["major_port", "minor_port"]), "name"]}
    all_port_hours = list(hours_to)
    all_port_km = [km_column(c) for c in all_port_hours]
    columns = {**COLUMNS, "matrix": IDENTITY + [c for hours in all_port_hours for c in (hours, km_column(hours))]}
    gravity_scope = config.get("gravity_scope", "major")
    gravity_ports = port_matrix_for_scope(gravity_scope)
    if gravity_scope == "commercial":
        check("matrix", "ports.csv and the gravity model list the same commercial ports", "FAIL",
              set(hours_to) == set(gravity_ports))
    check("matrix", "ports.csv and the gravity model list the same major ports", "FAIL", set(major_hours_to) == set(PORT_HOURS))
    wrong = {name for name, frame in tables.items() if list(frame) != columns[name]}
    for name, frame in tables.items():
        check(name, "expected columns", "FAIL", name not in wrong,
              f"differ: {sorted(set(frame) ^ set(columns[name]))}" if name in wrong else "")
    if wrong:
        return False
    rule = Rules(check, districts.district + " (" + districts.state + ")")
    for name, frame in tables.items():
        rule(name, "same districts and codes as the district layer, in order", matching_rows(frame, districts))
        if "pop_2011" in columns[name]:
            rule(name, "population from the estimates file", matching_rows(frame, population.to_frame()))
            rule(name, "island flag", matching_rows(frame, islands.rename("is_island").to_frame()))
    summary, matrix = tables["summary"], tables["matrix"]
    rule("summary", "Parquet equals CSV", matching_rows(parquet, summary) & (list(parquet) == list(summary)))
    for kind in KINDS:
        rule("summary", f"plausible route to the nearest {kind}",
             valid_routes(summary[f"{kind}_road_distance_km"], summary[f"{kind}_drive_time_hours"],
                          summary[f"{kind}_straight_km"], summary[f"{kind}_drive_time_min"])
             & (summary[f"nearest_{kind}_name"].notna() == summary[f"{kind}_road_distance_km"].notna()))
    for hours, km in zip(all_port_hours, all_port_km):
        rule("matrix", f"plausible route to {hours.removeprefix('drive_hours_to_')}", valid_routes(matrix[km], matrix[hours]))
    rule("matrix", "no mainland port route from an island", ~islands | matrix[all_port_hours + all_port_km].isna().all(axis=1))

    rule("summary", "minutes to the highway follow from the distance",
         ((summary.highway_access_time_min - summary.highway_access_dist_km / ACCESS_SPEED * 60).abs() <= 0.14)
         | summary.highway_access_dist_km.isna() & summary.highway_access_time_min.isna())
    for kind, (path, name) in HUB_FILES.items():
        hubs = pd.read_csv(source_root / path)
        hubs = pd.DataFrame({"name": hubs[name], "x": projected_points(hubs)[:, 0], "y": projected_points(hubs)[:, 1]})
        nearest = summary[f"nearest_{kind}_name"]
        pairs = pd.DataFrame({"row": summary.index, "name": nearest, "x0": points[:, 0], "y0": points[:, 1],
                              "km": summary[f"{kind}_straight_km"]}).merge(hubs.dropna(), on="name")
        km = builder.geodesic_m(pairs[["x0", "y0"]], pairs[["x", "y"]]) / 1000
        rule("summary", f"nearest {kind} is in its source file, at the stated straight-line distance",
             nearest.isna() | summary.index.isin(pairs.row[(km - pairs.km).abs() <= 0.05 + 1e-6]))
    # No commercial port may be faster than the nearest port, and a nearest port in the matrix repeats its values.
    nearest = summary.nearest_port_name
    rule("summary", "no major port is faster than the nearest port",
         matrix[all_port_hours].min(axis=1).isna() | (summary.port_drive_time_hours <= matrix[all_port_hours].min(axis=1) + 1e-9))
    in_set = nearest.isin(hours_to.values())
    in_matrix = pd.DataFrame({"port_road_distance_km": np.nan, "port_drive_time_hours": np.nan}, index=summary.index)
    for hours, km in zip(all_port_hours, all_port_km):
        here = nearest == hours_to.get(hours)
        in_matrix.loc[here, "port_road_distance_km"], in_matrix.loc[here, "port_drive_time_hours"] = matrix.loc[here, km], matrix.loc[here, hours]
    rule("summary", "a nearest major port repeats the matrix values", ~in_set | matching_rows(summary, in_matrix))

    rule("freight", "costs recomputed from the summary", matching_rows(tables["freight"], freight_costs(summary, config["freight_parameters"], source_root)))
    capacities = {column: config["capacities"][name] for column, (name, _) in gravity_ports.items()}
    name = "gravity shares recomputed from the matrix"
    try:
        expected = build_port_hinterland(matrix, pd.read_csv(source_root / "demographic/district_population_estimates.csv"),
                                         port_data=capacities, alpha=config["alpha"], beta=config["beta"], scope=gravity_scope)
        rule("hinterland", name, matching_rows(tables["hinterland"], as_read(expected)))
    except ValueError as error:  # The gravity model refuses a malformed matrix.
        check("hinterland", name, "FAIL", False, str(error))
    return True


def port_column(name):
    return "drive_hours_to_" + name.replace("Port of ", "").replace(" Port", "").replace(" ", "_").lower()


def km_column(hours_column):
    return hours_column.replace("drive_hours_to_", "road_km_to_", 1)


def source_hubs(source_root, kind):
    hubs = pd.read_csv(source_root / ("logistics_hubs/ports.csv" if kind == "major_port" else "logistics_hubs/mmlps.csv"))
    return hubs[hubs.hub_type.isin(["major_port", "minor_port"])].reset_index(drop=True) if kind == "major_port" else hubs


def isochrone_checks(check, source_root, frames, config):
    for kind, iso in frames.items():
        dataset, thresholds = f"isochrones_{kind}", config["thresholds_hours"][kind]
        labels = iso.hub_name.astype(str) + " " + iso.time_threshold_hours.map("{:g}h".format)
        rule = Rules(check, labels)
        hubs = source_hubs(source_root, kind)
        wanted = [(name, hub_type, hours) for name, hub_type in zip(hubs.name, hubs.get("hub_type", [kind] * len(hubs))) for hours in thresholds]
        found = list(zip(iso.hub_name, iso.hub_type, iso.time_threshold_hours))
        check(dataset, "every source hub and threshold, in order", "FAIL", found == wanted, f"{len(found)} of {len(wanted)}")
        ok, shapes = iso.status == "ok", iso.geometry
        bounds = shapes.bounds
        inside = (bounds.minx >= -180) & (bounds.maxx <= 180) & (bounds.miny >= -90) & (bounds.maxy <= 90)
        polygon = shapes.notna() & shapes.is_valid & ~shapes.is_empty & shapes.geom_type.isin(["Polygon", "MultiPolygon"]) & inside
        rule(dataset, "known status; a valid polygon exactly when the status is ok",
             iso.status.isin(ISOCHRONE_STATUS) & np.where(ok, polygon, shapes.isna()))
        snap, nodes, size = iso.snap_feeder_km, iso.reachable_node_count, iso.snap_component_node_count
        rule(dataset, "snap distance, feeder time and node counts agree with the status",
             np.where(ok, snap.between(0, config["snap_limit_km"]) & ((snap / config["feeder_speed_kmh"] - iso.feeder_time_hours).abs() < 1e-6)
                      & (iso.feeder_time_hours <= iso.time_threshold_hours) & (nodes >= 3) & (nodes <= size), nodes < 3))
        projected, nested = shapes.to_crs(PROJ), np.ones(len(iso), dtype=bool)
        for i in range(1, len(iso)):
            if iso.hub_name[i] == iso.hub_name[i - 1] and ok[i] and ok[i - 1] and polygon[i] and polygon[i - 1]:
                # Simplification moves each boundary by at most simplify_m.
                larger = projected[i].buffer(2 * config["simplify_m"] + 1)
                nested[i] = nodes[i] >= nodes[i - 1] and projected[i - 1].difference(larger).area <= 1
        rule(dataset, "a longer drive reaches more nodes and contains the shorter catchment", nested)
        bounded = labels[ok & (nodes == size)]
        check(dataset, "no catchment stops at the edge of a separate network piece", "WARN", bounded.empty, "; ".join(bounded))


# ---- recomputation on the graph ---------------------------------------------------------------------

def sample_districts(districts) -> list[int]:
    """Pune, the first North-East, island and uncoded district, then rows spread evenly over the layer."""
    state = districts.state.str.casefold()
    masks = [districts.district.str.casefold() == "pune", state.isin(NORTH_EAST), districts.state.map(is_island_state),
             districts.district_code.isna()]
    rows = [int(np.flatnonzero(mask)[0]) for mask in masks if mask.any()]
    rows += [int(i) for i in np.linspace(0, len(districts) - 1, SAMPLE_DISTRICTS)]
    return list(dict.fromkeys(rows))[:SAMPLE_DISTRICTS]


def projected_points(frame) -> np.ndarray:
    lon, lat = (pd.to_numeric(frame[c], errors="coerce").astype(float) for c in ("longitude", "latitude"))
    points = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs=4326).to_crs(PROJ)
    return np.where((lon.between(-180, 180) & lat.between(-90, 90)).to_numpy()[:, None], np.column_stack([points.x, points.y]), np.nan)


def district_points(layer) -> np.ndarray:
    """Projected representative point per district; NaN where the geometry is missing or invalid."""
    shapes = layer.geometry.to_crs(PROJ)
    points = shapes.where(shapes.notna() & shapes.is_valid & ~shapes.is_empty).representative_point()
    return np.column_stack([points.x, points.y])


def all_hubs(source_root, nh) -> pd.DataFrame:
    """Every facility the travel tables route to: kind, name, projected point and its order in the source."""
    parts = []
    for kind, (path, name) in HUB_FILES.items():
        frame = pd.read_csv(source_root / path)
        x, y = projected_points(frame).T
        in_matrix = frame.hub_type.isin(["major_port", "minor_port"]) if kind == "port" else False
        parts.append(pd.DataFrame({"kind": kind, "name": frame[name], "x": x, "y": y, "major": in_matrix, "order": np.arange(len(frame))}))
    motorways = nh[nh.highway == "motorway"]
    if "gap_fill" in motorways:
        motorways = motorways[~motorways.gap_fill.eq(True).fillna(False).astype(bool)]
    middle = motorways.geometry.interpolate(0.5, normalized=True)
    ref = motorways.nh.astype("string")
    name = motorways["name"].astype("string") if "name" in motorways else pd.Series(pd.NA, index=motorways.index, dtype="string")
    name = name.fillna(ref.where(ref.str.startswith("NE"), "NE " + ref)).fillna("Expressway")
    parts.append(pd.DataFrame({"kind": "expressway", "name": name.astype(object), "x": middle.x, "y": middle.y, "major": False,
                               "order": np.arange(len(motorways))}))
    return pd.concat(parts, ignore_index=True)


def snap_candidates(graph, points, config) -> list[dict[int, list[tuple[float, int]]]]:
    """Per point: {network piece: [(metres, node), ...]}, worked out here from the rule in the manifest config.

    The nearest node of each piece within the snap limit, then the next nearest ones that lie within the window beyond
    it and at least the minimum separation (projected) from those already taken, up to k.
    """
    k, apart, extra = (config[key] for key in ("candidate_k", "candidate_min_sep_m", "candidate_window_extra_m"))
    limit, margin = config["snap_limit_km"] * 1000, builder.SCALE_MARGIN
    usable = np.flatnonzero(np.isfinite(points).all(axis=1))
    result = [{} for _ in points]
    for label in np.unique(graph.nh_comp_labels):
        members = np.flatnonzero(graph.nh_comp_labels == label)
        tree = KDTree(graph.nh_node_xy[members])
        nearest, _ = tree.query(points[usable], distance_upper_bound=limit * margin)
        for index in usable[np.isfinite(nearest)]:
            # Projected radius that certainly holds the window measured on the ellipsoid.
            radius = (tree.query(points[index])[0] * margin + extra) * margin + 1
            nodes = members[tree.query_ball_point(points[index], min(radius, limit * margin))]
            metres = builder.geodesic_m(graph.nh_node_xy[nodes], points[index])
            order = [n for n in np.lexsort((nodes, metres)) if metres[n] <= limit]
            taken = []
            for n in order:
                if metres[n] > metres[order[0]] + extra or len(taken) == k:
                    break
                if all(np.linalg.norm(graph.nh_node_xy[nodes[n]] - graph.nh_node_xy[node]) >= apart for _, node in taken):
                    taken.append((float(metres[n]), int(nodes[n])))
            if taken:
                result[index][int(label)] = taken
    return result


def pairs_by_piece(candidates) -> dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """{network piece: (hub index, metres, node)}, one entry per hub candidate."""
    rows = {}
    for hub, pieces in enumerate(candidates):
        for piece, entries in pieces.items():
            rows.setdefault(piece, []).extend((hub, metres, node) for metres, node in entries)
    return {piece: tuple(np.array(column) for column in zip(*entries)) for piece, entries in rows.items()}


def expected_district(graph, point, hubs, hub_nodes, config) -> tuple[dict, dict]:
    """The summary and matrix values of one district, choosing among all hubs in the country."""
    matrix_cols = []
    for name in hubs.loc[hubs.major, "name"]:
        col = port_column(name)
        matrix_cols.extend([col, km_column(col)])
    summary, matrix = dict.fromkeys(SUMMARY_COLUMNS[5:]), dict.fromkeys(matrix_cols)
    if not np.isfinite(point).all():
        return summary, matrix
    access = float(builder.geodesic_m(graph.nh_node_xy, point).min()) / 1000
    summary.update(highway_access_dist_km=round(access, 1), highway_access_time_min=round(access / ACCESS_SPEED * 60, 1))

    # Every pair of an entry node of the district and one of the hub on the same piece; the least total time wins,
    # ties go to the shorter feeders and then the lower node numbers.
    options = []
    for piece, entries in snap_candidates(graph, point[None, :], config)[0].items():
        if piece in hub_nodes:
            hub, hub_metres, hub_node = hub_nodes[piece]
            for metres, node in entries:
                network = dijkstra(graph.nh_graph, directed=False, indices=node)[hub_node]
                options.append(pd.DataFrame({
                    "hub": hub, "total": network + metres / 1000.0 / ACCESS_SPEED + hub_metres / 1000.0 / ACCESS_SPEED,
                    "feeders": metres + hub_metres, "start": node, "end": hub_node, "first": metres, "last": hub_metres}))
    size = len(hubs)
    start, end = np.full(size, -1), np.full(size, -1)
    first, last, total = np.full(size, np.inf), np.full(size, np.inf), np.full(size, np.inf)
    if options:
        won = (pd.concat(options).sort_values(["hub", "total", "feeders", "start", "end"], kind="mergesort")
               .drop_duplicates("hub"))
        at = won.hub.to_numpy()
        start[at], end[at], first[at], last[at], total[at] = won.start, won.end, won["first"], won["last"], won.total

    same = (hubs[["x", "y"]].to_numpy() == point).all(axis=1) & np.isfinite(total)
    total[same] = 0.0
    slots = {kind: np.flatnonzero(hubs.kind == kind) for kind in KINDS}
    best = {kind: int(rows[total[rows].argmin()]) for kind, rows in slots.items() if len(rows) and np.isfinite(total[rows]).any()}
    chosen = sorted({*best.values(), *np.flatnonzero(hubs.major & np.isfinite(total)).tolist()})
    paths = kernel.pair_network_metrics(graph, [(int(start[i]), int(end[i])) for i in chosen])
    km = {i: 0.0 if same[i] else path.network_distance_km + (first[i] + last[i]) / 1000 for i, path in zip(chosen, paths)}
    for kind, i in best.items():
        straight = float(builder.geodesic_m(hubs.loc[i, ["x", "y"]].to_numpy(dtype=float), point)) / 1000
        summary.update({f"nearest_{kind}_name": hubs.name[i], f"{kind}_straight_km": round(straight, 1),
                        f"{kind}_road_distance_km": round(float(km[i]), 1), f"{kind}_drive_time_hours": round(float(total[i]), 2),
                        f"{kind}_drive_time_min": round(float(total[i]) * 60, 1)})
    for i in chosen:
        if hubs.major[i]:
            column = port_column(hubs.name[i])
            matrix[column] = round(float(total[i]), 2)
            matrix[km_column(column)] = round(float(km[i]), 1)
    return summary, matrix


def reached_nodes(graph, snap, thresholds, config) -> list[np.ndarray]:
    """Mask of the highway nodes reached per threshold, from one Dijkstra run at the snapped node."""
    metres, node = snap
    feeder = metres / 1000 / config["feeder_speed_kmh"]
    hours = dijkstra(graph.nh_graph, directed=False, indices=node, limit=max(max(thresholds) - feeder, 0) + 1e-9) + feeder
    return [hours <= threshold for threshold in thresholds]


def catchment_slack(config) -> float:
    """Metres allowed for the 500 m simplification of the shape and of the coast and the 1 km grid of large node sets."""
    return 2 * config["simplify_m"] + 1000


def fits_nodes(shape, xy, land, coast, config) -> bool:
    """A catchment holds the nodes it stands for, without using the producer's hull code.

    It must contain every reached node on land, stay within the buffer around their convex hull, and stay on land.
    ``coast`` is the land grown by the 2 km coastal margin and the slack; the caller makes it once (it takes seconds).
    """
    slack = catchment_slack(config)
    nodes = shapely.points(xy)
    on_land = shapely.contains(land, nodes)
    grown = shape.buffer(slack)
    shapely.prepare(grown)
    if not shapely.contains(grown, nodes[on_land]).all():
        return False
    if not MultiPoint(xy).convex_hull.buffer(config["buffer_m"] + slack).contains(shape):
        return False
    return shape.difference(coast).area <= 0.001 * shape.area


def graph_checks(check, source_root, tables, isochrones, manifest, cache_dir):
    config = manifest["config"]
    nh, selected = builder.load_highway_source(source_root)
    values = builder.load_or_build_cached_graph(nh, cache_dir=Path(cache_dir))
    builder.validate_graph_metadata(*values)
    graph = SimpleNamespace(**dict(zip(("nh_graph", "nh_distance_graph", "nh_node_xy", "nh_comp_labels", "nh_tree", "nh_bridge_mask"), values)))
    actual = {"fingerprint": builder.compute_graph_fingerprint(nh), "selected_source": selected.relative_to(source_root).as_posix(),
              "node_count": graph.nh_graph.shape[0], "edge_count": graph.nh_graph.nnz}
    check("graph", "the manifest describes the graph built from the source", "FAIL", manifest["graph"] == actual,
          f"{actual['node_count']} nodes, {actual['edge_count']} edges")

    districts = gpd.read_file(source_root / "administrative/india_districts_lgd.geojson")
    points = district_points(districts)
    hubs, rows = all_hubs(source_root, nh), sample_districts(districts)
    hub_nodes = pairs_by_piece(snap_candidates(graph, hubs[["x", "y"]].to_numpy(dtype=float), config))
    expected = [expected_district(graph, points[i], hubs, hub_nodes, config) for i in rows]
    rule = Rules(check, (districts.district + " (" + districts.state + ")").iloc[rows])
    for part, name in enumerate(("summary", "matrix")):
        rule(name, f"sampled districts recomputed on the graph ({len(rows)})",
             matching_rows(tables[name].iloc[rows], as_read(pd.DataFrame([pair[part] for pair in expected]))))

    sizes = np.bincount(graph.nh_comp_labels)
    supported = sizes[graph.nh_comp_labels] >= kernel.MIN_SUPPORTED_COMPONENT_NODES
    land = gpd.read_parquet(source_root / "administrative/india_states_lgd.parquet").to_crs(PROJ).geometry.union_all()
    shapely.prepare(land)
    coast = land.buffer(2000 + catchment_slack(config))
    land_mask = iso_producer.load_land_mask(source_root)
    for kind, iso in isochrones.items():
        thresholds, hubs, iso = config["thresholds_hours"][kind], source_hubs(source_root, kind), iso.to_crs(PROJ)
        snaps, catchments, fitting = [], [], []
        for i, point in enumerate(projected_points(hubs)):
            stored = iso.iloc[i * len(thresholds):(i + 1) * len(thresholds)]
            ids, metres = kernel.radius_candidates(point, graph) if np.isfinite(point).all() else ([], [])
            near = min(((float(m), int(n)) for m, n in zip(metres, ids) if supported[n]), default=None)
            if near is None:
                snaps.append(bool(stored.snap_feeder_km.isna().all()))
                catchments += (stored.status != "ok").tolist()
                fitting += [True] * len(thresholds)
                continue
            snaps.append(bool(np.allclose(stored.snap_feeder_km.astype(float), near[0] / 1000, rtol=0, atol=1e-6)
                              and (stored.snap_component_node_count == sizes[graph.nh_comp_labels[near[1]]]).all()))
            previous = None
            for reached, row in zip(reached_nodes(graph, near, thresholds, config), stored.itertuples()):
                count, xy, shape = int(reached.sum()), graph.nh_node_xy[reached], None
                if count >= 3:
                    shape = previous = iso_producer.build_catchment_polygon(
                        xy, buffer_m=config["buffer_m"], simplify_m=config["simplify_m"],
                        concave_ratio=config["concave_hull_ratio"], land_mask=land_mask, previous_polygon=previous)
                    # Compare the published grid, retaining the unrounded hull for the next threshold.
                    degrees = gpd.GeoSeries([shape], crs=PROJ).to_crs(4326).iloc[0]
                    rounded = shapely.make_valid(shapely.set_precision(degrees, 1e-5))
                    shape = gpd.GeoSeries([rounded], crs=4326).to_crs(PROJ).iloc[0]
                same = row.reachable_node_count == count and (shape is None) == (row.geometry is None)
                catchments.append(same and (shape is None or row.geometry.hausdorff_distance(shape) <= 0.1))
                fitting.append(shape is None or row.geometry is None or fits_nodes(row.geometry, xy, land, coast, config))
        rule(f"isochrones_{kind}", "road snaps recomputed on the graph", snaps, hubs.name)
        labels = [f"{name} {hours:g}h" for name in hubs.name for hours in thresholds]
        rule(f"isochrones_{kind}", "catchments recomputed on the graph", catchments, labels)
        rule(f"isochrones_{kind}", "catchments hold the nodes reached and stay on land (not using the producer's hull)", fitting, labels)


def run(check, source_root, artifact_root, cache_dir=None):
    """All Stage 4 checks; the graph recomputation runs only with a ``cache_dir``."""
    source_root, artifact_root = Path(source_root), Path(artifact_root)
    issues = validate_manifest(artifact_root, source_root=source_root, code_root=REPO_ROOT)
    check("stage4", "manifest matches the outputs, inputs and code", "FAIL", not issues, "; ".join(issues))
    manifest = read_manifest(artifact_root / MANIFEST_FILENAME)
    summary, parquet, matrix, costs, hinterland, *isochrones = (artifact_root / name for name in REQUIRED_ARTIFACTS)
    tables = {"summary": pd.read_csv(summary), "matrix": pd.read_csv(matrix), "freight": pd.read_csv(costs),
              "hinterland": pd.read_csv(hinterland)}
    frames = {kind: gpd.read_file(path) for kind, path in zip(("major_port", "mmlp"), isochrones)}
    complete = table_checks(check, source_root, tables, pd.read_parquet(parquet), manifest["config"])
    isochrone_checks(check, source_root, frames, manifest["config"])
    if complete and cache_dir is not None:
        graph_checks(check, source_root, tables, frames, manifest, cache_dir)
