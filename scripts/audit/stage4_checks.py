"""Audit of the seven Stage 4 outputs: provenance, internal consistency and recomputation.

Every rule is one result that names the rows breaking it. The fast part reads only files. The full part also
builds the highway graph and recomputes a sample of districts and catchments without using the producers' own
selection code (it shares the graph builder and the pair kernel with them).
"""
from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import KDTree
from shapely.geometry import MultiPoint

from scripts.analyze import freight_cost_core as freight
from scripts.analyze import highway_pair_kernel as kernel
from scripts.analyze.nh_travel_matrix import ACCESS_SPEED, HUB_FILES, KINDS, SUMMARY_COLUMNS
from scripts.analyze.port_hinterland_model import PORT_MATRIX_DATA, build_port_hinterland
from scripts.analyze.producer_io import MANIFEST_FILENAME, district_population, is_island_state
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
                           "modal_shift_savings_inr", "modal_shift_savings_pct", "break_even_distance_km"],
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

def freight_costs(summary, parameters) -> pd.DataFrame:
    """Every row of the freight table, from the summary and the shared cost model."""
    rows = []
    for row in summary.to_dict("records"):
        out = dict.fromkeys(COLUMNS["freight"][5:])
        out.update(target_port=row["nearest_port_name"], optimal_mode="N/A (Island / Isolated)")
        if not is_island_state(row["state"]) and pd.notna(row["port_road_distance_km"]):
            terminal = row["freight_terminal_road_distance_km"]
            unit = freight.calculate_unit_costs(row["port_road_distance_km"], row["port_drive_time_hours"],
                                                None if pd.isna(terminal) else terminal,
                                                freight.normalize_freight_state(row["state"]), parameters)
            out.update(road_distance_km=round(unit.road.distance_km, 1), road_drive_time_hours=round(unit.road.transit_time_hours, 2),
                       road_cost_per_ton_inr=round(unit.road.cost_per_ton_inr, 1),
                       rail_cost_per_ton_inr=round(unit.conventional_rail.cost_per_ton_inr, 1),
                       dfc_cost_per_ton_inr=round(unit.dfc_rail.cost_per_ton_inr, 1) if unit.dfc_rail else None,
                       optimal_mode=unit.optimal_mode, modal_shift_savings_inr=round(unit.modal_shift_savings_per_ton_inr, 1),
                       modal_shift_savings_pct=round(unit.modal_shift_savings_pct, 1),
                       break_even_distance_km=unit.break_even_distance_km)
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
    hours_to = {port_column(name): name for name in ports.loc[ports.hub_type == "major_port", "name"]}
    columns = {**COLUMNS, "matrix": IDENTITY + [c for hours in hours_to for c in (hours, km_column(hours))]}
    check("matrix", "ports.csv and the gravity model list the same major ports", "FAIL", set(hours_to) == set(PORT_HOURS))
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
    for hours, km in zip(PORT_HOURS, PORT_KM):
        rule("matrix", f"plausible route to {hours.removeprefix('drive_hours_to_')}", valid_routes(matrix[km], matrix[hours]))
    rule("matrix", "no mainland port route from an island", ~islands | matrix[PORT_HOURS + PORT_KM].isna().all(axis=1))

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
    # No major port may be faster than the nearest port, and a nearest major port must repeat its matrix values.
    nearest = summary.nearest_port_name
    rule("summary", "no major port is faster than the nearest port",
         matrix[PORT_HOURS].min(axis=1).isna() | (summary.port_drive_time_hours <= matrix[PORT_HOURS].min(axis=1) + 1e-9))
    major = nearest.isin(hours_to.values())
    in_matrix = pd.DataFrame({"port_road_distance_km": np.nan, "port_drive_time_hours": np.nan}, index=summary.index)
    for hours, km in zip(PORT_HOURS, PORT_KM):
        here = nearest == hours_to.get(hours)
        in_matrix.loc[here, "port_road_distance_km"], in_matrix.loc[here, "port_drive_time_hours"] = matrix.loc[here, km], matrix.loc[here, hours]
    rule("summary", "a nearest major port repeats the matrix values", ~major | matching_rows(summary, in_matrix))

    rule("freight", "costs recomputed from the summary", matching_rows(tables["freight"], freight_costs(summary, config["freight_parameters"])))
    capacities = {column: config["capacities"][name] for column, (name, _) in PORT_MATRIX_DATA.items()}
    name = "gravity shares recomputed from the matrix"
    try:
        expected = build_port_hinterland(matrix, pd.read_csv(source_root / "demographic/district_population_estimates.csv"),
                                         port_data=capacities, alpha=config["alpha"], beta=config["beta"])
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
    return hubs[hubs.hub_type == kind].reset_index(drop=True) if kind == "major_port" else hubs


def isochrone_checks(check, source_root, frames, config):
    for kind, iso in frames.items():
        dataset, thresholds = f"isochrones_{kind}", config["thresholds_hours"][kind]
        labels = iso.hub_name.astype(str) + " " + iso.time_threshold_hours.map("{:g}h".format)
        rule = Rules(check, labels)
        wanted = [(name, kind, hours) for name in source_hubs(source_root, kind).name for hours in thresholds]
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
        major = frame.hub_type.eq("major_port") if kind == "port" else False
        parts.append(pd.DataFrame({"kind": kind, "name": frame[name], "x": x, "y": y, "major": major, "order": np.arange(len(frame))}))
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


def component_snaps(graph, points):
    """label -> (node, metres) of the nearest node of that network piece for every point; metres is inf beyond 150 km."""
    done = {}

    def snaps(label):
        if label not in done:
            ids = np.flatnonzero(graph.nh_comp_labels == label)
            tree, node, metres = KDTree(graph.nh_node_xy[ids]), np.full(len(points), -1), np.full(len(points), np.inf)
            projected = tree.query(np.where(np.isfinite(points), points, 1e12))[0]
            near = np.flatnonzero(projected <= kernel.MAX_FEEDER_DISTANCE_M * builder.SCALE_MARGIN)
            for i, ball in zip(near, tree.query_ball_point(points[near], projected[near] * builder.SCALE_MARGIN + 1e-6)):
                ball = ids[np.sort(ball)]
                distance = builder.geodesic_m(graph.nh_node_xy[ball], points[i])
                if distance.min() <= kernel.MAX_FEEDER_DISTANCE_M:
                    node[i], metres[i] = ball[distance.argmin()], distance.min()
            done[label] = node, metres
        return done[label]
    return snaps


def expected_district(graph, point, hubs, snaps) -> tuple[dict, dict]:
    """The summary and matrix values of one district, choosing among all hubs in the country."""
    summary, matrix = dict.fromkeys(SUMMARY_COLUMNS[5:]), dict.fromkeys([*PORT_HOURS, *PORT_KM])
    if not np.isfinite(point).all():
        return summary, matrix
    metres = builder.geodesic_m(graph.nh_node_xy, point)
    access = float(metres.min()) / 1000
    summary.update(highway_access_dist_km=round(access, 1), highway_access_time_min=round(access / ACCESS_SPEED * 60, 1))
    # On each piece of the network: the district's and the hub's nearest node. The piece with the shortest feeders wins.
    size = len(hubs)
    start, end, first, last = np.full(size, -1), np.full(size, -1), np.full(size, np.inf), np.full(size, np.inf)
    for label in np.unique(graph.nh_comp_labels[metres <= kernel.MAX_FEEDER_DISTANCE_M]):
        members = np.flatnonzero(graph.nh_comp_labels == label)
        node = members[metres[members].argmin()]
        hub_node, hub_metres = snaps(label)
        better = metres[node] + hub_metres < first + last
        start[better], end[better], first[better], last[better] = node, hub_node[better], metres[node], hub_metres[better]
    total = np.full(size, np.inf)
    for node in np.unique(start[start >= 0]):
        here = start == node
        total[here] = dijkstra(graph.nh_graph, directed=False, indices=node)[end[here]] + (first[here] + last[here]) / 1000 / ACCESS_SPEED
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


def expected_catchments(graph, snap, thresholds, config) -> list[tuple]:
    """(node count, polygon or None) per threshold from one Dijkstra run at the snapped node."""
    metres, node = snap
    feeder = metres / 1000 / config["feeder_speed_kmh"]
    hours = dijkstra(graph.nh_graph, directed=False, indices=node, limit=max(max(thresholds) - feeder, 0) + 1e-9) + feeder
    result = []
    for threshold in thresholds:
        reached = hours <= threshold
        shape = (MultiPoint(graph.nh_node_xy[reached]).convex_hull.buffer(config["buffer_m"]).simplify(config["simplify_m"])
                 if reached.sum() >= 3 else None)
        result.append((int(reached.sum()), shape))
    return result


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
    snaps = component_snaps(graph, hubs[["x", "y"]].to_numpy())
    expected = [expected_district(graph, points[i], hubs, snaps) for i in rows]
    rule = Rules(check, (districts.district + " (" + districts.state + ")").iloc[rows])
    for part, name in enumerate(("summary", "matrix")):
        rule(name, f"sampled districts recomputed on the graph ({len(rows)})",
             matching_rows(tables[name].iloc[rows], as_read(pd.DataFrame([pair[part] for pair in expected]))))

    sizes = np.bincount(graph.nh_comp_labels)
    supported = sizes[graph.nh_comp_labels] >= kernel.MIN_SUPPORTED_COMPONENT_NODES
    for kind, iso in isochrones.items():
        thresholds, hubs, iso = config["thresholds_hours"][kind], source_hubs(source_root, kind), iso.to_crs(PROJ)
        snaps, catchments = [], []
        for i, point in enumerate(projected_points(hubs)):
            stored = iso.iloc[i * len(thresholds):(i + 1) * len(thresholds)]
            ids, metres = kernel.radius_candidates(point, graph) if np.isfinite(point).all() else ([], [])
            near = min(((float(m), int(n)) for m, n in zip(metres, ids) if supported[n]), default=None)
            if near is None:
                snaps.append(bool(stored.snap_feeder_km.isna().all()))
                catchments += (stored.status != "ok").tolist()
                continue
            snaps.append(bool(np.allclose(stored.snap_feeder_km.astype(float), near[0] / 1000, rtol=0, atol=1e-6)
                              and (stored.snap_component_node_count == sizes[graph.nh_comp_labels[near[1]]]).all()))
            for (count, shape), row in zip(expected_catchments(graph, near, thresholds, config), stored.itertuples()):
                same = row.reachable_node_count == count and (shape is None) == (row.geometry is None)
                catchments.append(same and (shape is None or row.geometry.hausdorff_distance(shape) <= 0.1))
        rule(f"isochrones_{kind}", "road snaps recomputed on the graph", snaps, hubs.name)
        rule(f"isochrones_{kind}", "catchments recomputed on the graph", catchments,
             [f"{name} {hours:g}h" for name in hubs.name for hours in thresholds])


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
