"""Write the data files of the web atlas (docs/explorer), which needs no server and no outside service.

Reads the Survey of India boundaries, the Stage 4 outputs, the facility files, the stations and the terminal register.
Calculates what no committed file has: MMLP drive times for every district, and the access of every industrial estate.
Writes GeoJSON and JSON to docs/explorer/data and reads each layer back to check it.

Never imports ``server/`` and never changes ``data/``.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import make_valid, set_precision
from shapely.geometry import GeometryCollection, LineString, MultiLineString, MultiPolygon, Polygon
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.analyze import estate_access
from scripts.analyze.district_metrics import (
    DEFAULT_COMPARISON_WEIGHTS, DETOUR_MIN_EXTRA_KM, DETOUR_RATIO, DRIVE_FACILITIES, metric_definitions,
)
from scripts.analyze.nh_travel_matrix import _district_points
from scripts.analyze.port_hinterland_model import COMMERCIAL_PORT_MATRIX_DATA, PORT_MATRIX_DATA
from scripts.analyze.producer_io import district_dfc_station, is_island_state
from scripts.clean.dfc_quality import DFC_MODE, station_warnings
from scripts.clean.graph_builder import PROJ_EPSG
from scripts.clean.terminal_register import read_register, terminal_status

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


def _outlines(districts: gpd.GeoDataFrame, states: pd.Series) -> tuple[list, list]:
    """Outlines of the districts, and of the states made from them, for a map.

    Neighbours are simplified together, so that their common border stays one line. One by one they leave gaps of up to
    700 m, which show as soon as someone looks closer. Islands have no neighbour and keep more detail.
    """
    if not hasattr(shapely, "coverage_clean"):
        raise RuntimeError(f"The outlines need Shapely 2.2 or newer; this is {shapely.__version__}")
    source = shapely.coverage_clean(np.asarray(districts.geometry.values), gap_width=0.002, snapping_distance=1e-6)
    left, right = shapely.STRtree(source).query(source, predicate="intersects")
    islands = np.setdiff1d(np.arange(len(source)), left[left != right])

    def simplified(tolerance: float) -> np.ndarray:
        # The same corner is rounded in the same way in every district that has it.
        rounded = set_precision(shapely.coverage_simplify(source, tolerance), COORD_PRECISION, mode="pointwise")
        return np.array([_extract_polygonal(make_valid(g)) for g in rounded], dtype=object)

    drawn = simplified(0.02)
    drawn[islands] = simplified(0.004)[islands]
    of = districts["state"].to_numpy()
    return list(drawn), [_extract_polygonal(make_valid(shapely.union_all(drawn[of == s], grid_size=COORD_PRECISION))) for s in states]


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
    """Common, former and English district names from district_aliases.csv, as {a: alias, s: state, d: district}."""
    with path.open(encoding="utf-8") as fh:
        rows = csv.DictReader(line for line in fh if line.strip() and not line.lstrip().startswith("#"))
        aliases = [{"a": (r.get("alias") or "").strip(), "s": (r.get("state") or "").strip(), "d": (r.get("district") or "").strip()} for r in rows]
    return [a for a in aliases if all(a.values())]


def _short_mmlp_name(name: str) -> str:
    return name.replace("MMLP ", "").strip().split(" (", 1)[0]


def _former_names(data_dir: Path, districts: pd.DataFrame) -> list[list]:
    """[district number, Census 2011 name] of the districts that have been renamed since (Gurgaon, Allahabad)."""
    census = pd.read_csv(data_dir / "demographic" / "census2011_district_key_indicators.csv", usecols=["census_district_code", "district"])
    names = {int(c): str(n) for c, n in zip(pd.to_numeric(census["census_district_code"], errors="coerce"), census["district"]) if pd.notna(c)}
    plain = lambda text: re.sub(r"[^a-z0-9]+", " ", str(text).casefold()).strip()        # noqa: E731 - as the API compares names
    found = [(i, names.get(int(c)) if pd.notna(c) else None, n) for i, (c, n) in enumerate(zip(districts["census2011_code"], districts["district"]))]
    return [[i, former] for i, former, now in found if former and plain(former) != plain(now)]


def _district_of(points: pd.DataFrame, districts: gpd.GeoDataFrame) -> list[int | None]:
    """Number of the district each point lies in, within the point's own state; on the coast, the nearest one."""
    out: list[int | None] = [None] * len(points)
    area = districts[["state", "geometry"]].to_crs(PROJ_EPSG)
    rows = points.reset_index(drop=True)
    rows = rows[rows["longitude"].notna() & rows["latitude"].notna()]
    for state, group in rows.groupby("state"):
        mine = area[area["state"] == state]
        if len(mine):
            here = gpd.GeoSeries(gpd.points_from_xy(group["longitude"].astype(float), group["latitude"].astype(float)), crs=4326).to_crs(PROJ_EPSG)
            pairs = mine.sindex.nearest(here, return_all=False)
            for point, district in zip(*pairs):
                out[group.index[point]] = int(mine.index[district])
    return out


# ---- facilities ----

# Facility group -> its file, and the columns it shows besides those every group has (None: text, a number: digits).
HUB_FILES = {
    "icds": ("icds.csv", {}),
    "icps": ("icps.csv", {}),
    "air_cargo": ("air_cargo.csv", {}),
    "iw_terminals": ("inland_waterway_terminals.csv", {}),
    "fci_depots": ("fci_depots.csv", {}),
    "industrial_nodes": ("industrial_nodes.csv", {"corridor": None, "node_type": None, "status": None}),
    "pm_mitra_parks": ("pm_mitra_parks.csv", {"area_acres": 0, "status": None}),
    "cold_chain": ("cold_chain_storages.csv", {"facility_type": None, "capacity_mt": 0, "commodities": None}),
    "enam_mandis": ("enam_mandis.csv", {"market_type": None, "annual_volume_mt": 0, "primary_commodities": None}),
    "industrial_estates": ("industrial_estates.csv", {"estate_type": None, "area_sqkm": 2}),
}


def _facility(row: dict, district: int | None, extra: dict[str, int | None] | None = None) -> dict:
    """One facility as the atlas shows it, with ``dist`` as the number of its district. Blanks are left out."""
    record = {"code": _clean_str(row.get("hub_code")), "name": _clean_str(row.get("name")), "state": _clean_str(row.get("state")),
              "city": _clean_str(row.get("city")), "dist": district, "precision": _clean_str(row.get("coord_precision")),
              "operator": _clean_str(row.get("operator")), "note": _clean_str(row.get("capacity_notes")), "source": _clean_str(row.get("source_url")),
              "lon": _clean_num(row.get("longitude"), 4), "lat": _clean_num(row.get("latitude"), 4)}
    for column, digits in (extra or {}).items():
        record[column] = _clean_str(row.get(column)) if digits is None else _clean_num(row.get(column), digits)
    return {k: v for k, v in record.items() if v is not None}


def _hubs(data_dir: Path, districts: gpd.GeoDataFrame) -> dict[str, list[dict]]:
    """Every facility group of the atlas. Ports keep the order of the port matrix, estates that of their file."""
    def read(name: str) -> tuple[list[dict], list[int | None]]:
        table = pd.read_csv(data_dir / "logistics_hubs" / name)
        return table.to_dict("records"), _district_of(table, districts)

    port_rows, port_districts = read("ports.csv")
    by_name = {str(r["name"]): (r, d) for r, d in zip(port_rows, port_districts)}
    groups = {"ports": [
        {"key": column.replace("drive_hours_to_", "", 1), **_facility(*by_name[name]), "unlocode": _clean_str(by_name[name][0].get("unlocode")),
         "short": PORT_SHORT_NAMES.get(name, name), "hub_type": _clean_str(by_name[name][0].get("hub_type")), "major": name in MAJOR_PORT_NAMES,
         "cap_mt": round(float(capacity), 2)}
        for column, (name, capacity) in COMMERCIAL_PORT_MATRIX_DATA.items()
    ]}
    groups["mmlps"] = [{**_facility(r, d), "short": _short_mmlp_name(str(r["name"]))} for r, d in zip(*read("mmlps.csv"))]
    register = read_register(data_dir)
    if register is None:
        raise FileNotFoundError("The freight terminal register is missing; run scripts/fetch/build_terminal_register.py")
    terminals = pd.DataFrame(register[0])
    terminals[["latitude", "longitude"]] = terminals[["latitude", "longitude"]].apply(pd.to_numeric)
    named = {_district_key(s, d): i for i, (s, d) in enumerate(zip(districts["state"], districts["district"]))}
    groups["freight_terminals"] = []
    for t, inside in zip(terminals.to_dict("records"), _district_of(terminals, districts)):
        status, words, document = terminal_status(register[1].get(t["facility_id"], []))
        record = {**_facility({**t, "hub_code": t["facility_id"], "capacity_notes": t["note"]}, named.get(_district_key(t["state"], t["district"]), inside)),
                  "station": _clean_str(t["serving_station"]), "status": status, "status_note": words or None, "status_source": document}
        groups["freight_terminals"].append({k: v for k, v in record.items() if v is not None})
    for group, (name, extra) in HUB_FILES.items():
        groups[group] = [_facility(r, d, extra) for r, d in zip(*read(name))]
    return groups


# ---- metrics ----

REPOSITORY = "https://github.com/subhams07/gisindia4logistics/blob/main"
# Speed of each vehicle against a light vehicle, as in server/services/routing_service.py (a test compares them).
VEHICLES = [("LMV", "Car or van", 1.0), ("LCV", "Light truck", 0.95), ("2_AXLE_TRUCK", "Two-axle truck", 0.85),
            ("MAV_20T", "Multi-axle truck (20 t)", 0.80), ("7_AXLE_OVERSIZED", "Seven-axle, oversized load", 0.65)]


def _basis(sources: dict[str, dict], roads: str) -> dict[str, dict]:
    """How each family of metrics is measured: method, date, what it is a share of, what a blank means, and where it is explained."""
    model, stations = f"{REPOSITORY}/docs/model_assumptions.md", "Stations: OpenStreetMap 2026, with 693 of 2016. Freight terminals: the 2023 list."
    highway = "No value for island districts, or where no highway in the network links the two."
    return {
        "drive": {"title": "Highway drive time and distance", "link": f"{model}#2-national-highway-routing",
                  "method": "Fastest way for a car or van along National Highways, from one representative point of the district. The way to the highway is a straight line at 35 km/h. "
                            "State roads, traffic and one-way rules are not in the network. A truck takes longer.",
                  "date": f"Highways: OpenStreetMap of {roads}. {stations}", "denominator": "One representative point for each of the 780 districts.", "missing": highway},
        "straight": {"title": "Distance to the National Highway network", "link": f"{model}#2-national-highway-routing",
                     "method": "Straight line from the district's representative point to the nearest point where the routing network can be entered.",
                     "date": f"Highways: OpenStreetMap of {roads}.", "denominator": "One representative point for each of the 780 districts.",
                     "missing": "No value where no highway lies within 150 km."},
        "village": {"title": "Village access", "link": f"{model}#1-nearest-facility-proximity",
                    "method": "Straight line on the ground from a point inside each village to the nearest facility. The road is longer.",
                    "date": f"Villages: Survey of India. Highways: OpenStreetMap of {roads}. {stations}",
                    "denominator": "All villages mapped in the district. The number of villages is shown with the district.",
                    "missing": "No value where no village of the district is mapped."},
        "population": {"title": "Population", "link": f"{model}#5-population-and-accessibility",
                       "method": "The Census 2011 figure where a district has not changed since. For the others, the residents of its 2011 sub-districts or villages are added up; "
                                 "in a few, marked as partly an estimate, residents are shared out by land. Every state adds up to its Census total.",
                       "date": sources["district_population_estimates"]["vintage"] + ".", "denominator": "Residents of the district; density uses its land area on the map.", "missing": "Every district has a value."},
        "cost": {"title": "Modelled freight cost", "link": f"{model}#3-freight-cost-scenarios",
                 "method": "Cost per tonne to the port with the shortest drive time, by road, by rail and by freight corridor. The rates are illustrative, not quotes, and rail distance is estimated from the road.",
                 "date": f"Highways: OpenStreetMap of {roads}. Rates: scenario values, not of a date.", "denominator": "One representative point for each of the 780 districts.", "missing": highway},
        "gravity": {"title": "Port choice", "link": f"{model}#4-port-hinterland-model",
                    "method": "A gravity model that weighs the cargo each port handles against the drive time to it. It is not fitted to real cargo flows.",
                    "date": f"Highways: OpenStreetMap of {roads}. Port cargo is from 2023–24 except for the APSEZ terminal at Dahej (2024–25). Vizhinjam uses design capacity.", "denominator": "All 22 commercial ports.", "missing": highway},
    }


def _family(key: str) -> str:
    """The part of ``_basis`` that explains a metric."""
    if "_village_" in key:
        return "village"
    if key.startswith("population"):
        return "population"
    return {"highway_access_distance_km": "straight", "modal_shift_savings_pct": "cost", "port_contestability_index": "gravity"}.get(key, "drive")


def _metrics(data_dir: Path, districts: gpd.GeoDataFrame, basis: dict[str, dict]) -> dict:
    """The registered metrics of every district, with the national percentile the API gives, in the order of the districts."""
    keys = pd.MultiIndex.from_tuples([_district_key(s, d) for s, d in zip(districts["state"], districts["district"])])
    parts = []
    for rel in ("demographic/district_population_estimates", "analysis/india_district_access_summary", "analysis/nh_district_travel_time_summary",
                "analysis/district_freight_modal_split", "analysis/district_port_hinterland_catchment"):
        part = pd.read_csv(data_dir / f"{rel}.csv")
        part = part[part["district"] != "__STATE__"]
        if rel.startswith("demographic/"):
            part = part.drop(columns="villages")               # it leaves out those just outside the outline (islets); the shares are of all villages
        part.index = pd.MultiIndex.from_tuples([_district_key(s, d) for s, d in zip(part["state"], part["district"])])
        parts.append(part.reindex(keys).reset_index(drop=True))
    area = (districts.to_crs("ESRI:102028").area / 1e6).round(1).to_numpy()
    parts.append(pd.DataFrame({"population_density_per_sqkm": parts[0]["pop_2011"].to_numpy(float) / area}))
    table = pd.concat(parts, axis=1)
    table = table.loc[:, ~table.columns.duplicated()].rename(columns={"pop_2011": "population"})        # a column in two tables: the first one counts, as in the API
    metrics = []
    for spec in metric_definitions():
        values = pd.to_numeric(table[spec["source_column"]], errors="coerce")
        rank, n = (values if spec["direction"] == "higher_is_better" else -values).rank(), int(values.notna().sum())
        metrics.append({**{k: spec[k] for k in ("key", "label", "unit", "direction", "default_weight", "description")}, "basis": _family(spec["key"]),
                        "v": [_clean_num(x, 3) for x in values], "pct": [None if pd.isna(r) else round(100.0 * (r - 0.5) / n, 1) for r in rank]})
    modes = [_clean_str(m) for m in table["optimal_mode"]]
    more = [                                                    # for the map only; not in the registry, so a comparison cannot use them
        {"key": "pop_2026_projected", "label": "Population, projected for 2026", "unit": "persons", "direction": "higher_is_better", "basis": "population",
         "description": "The 2011 population of the district, scaled to the official projection of its state for 2026.", "v": [_clean_num(x, 0) for x in table["pop_2026_projected"]]},
        {"key": "co2_savings_pct", "label": "CO₂ saved by the cheapest mode against road", "unit": "%", "direction": "higher_is_better", "basis": "cost",
         "description": "Emissions per tonne of the cheapest mode to the nearest port compared with a truck; 0 where the truck is cheapest.", "v": [_clean_num(x, 3) for x in table["co2_savings_pct"]]},
        {"key": "optimal_mode", "label": "Cheapest mode in the cost model", "unit": "", "direction": "none", "basis": "cost",
         "description": "The mode with the lowest modelled cost per tonne to the port with the shortest drive time.", "categories": ["Road Trucking", "Conventional Rail", "Dedicated Freight Corridor (DFC)"],
         "v": [None if is_island_state(s) else m for s, m in zip(districts["state"], modes)]},
    ]
    nearest = {}
    for facility in DRIVE_FACILITIES:                          # which one is nearest by road, and how far by road and in a straight line
        names = [_clean_str(n) for n in table[f"nearest_{facility}_name"]]
        listed = sorted({n for n in names if n})
        nearest[facility] = {"names": listed, "i": [listed.index(n) if n else None for n in names],
                             "road": [_clean_num(x, 1) for x in table[f"{facility}_road_distance_km"]],
                             "straight": [_clean_num(x, 1) for x in table[f"{facility}_straight_km"]],
                             "detour": [i for i, (road, line) in enumerate(zip(table[f"{facility}_road_distance_km"], table[f"{facility}_straight_km"]))
                                        if road > DETOUR_RATIO * line and road - line > DETOUR_MIN_EXTRA_KM and line > 0]}
    points = gpd.GeoSeries(gpd.points_from_xy(*_district_points(districts).T), crs=PROJ_EPSG).to_crs(4326)
    return {
        "districts": [[str(s), str(d), _clean_num(code, 0), int(is_island_state(s)), _clean_num(p11, 0), _clean_num(p26, 0), _clean_num(v, 0), _clean_num(a, 0), round(p.x, 4), round(p.y, 4)]
                      for s, d, code, p11, p26, v, a, p in zip(districts["state"], districts["district"], districts["district_code"], table["population"],
                                                               table["pop_2026_projected"], table["villages"], area, points)],
        "columns": ["state", "district", "code", "island", "pop11", "pop26", "villages", "area_sqkm", "lon", "lat"],
        "population_method": [_clean_str(m) for m in table["method"]],
        "metrics": metrics, "standard": list(DEFAULT_COMPARISON_WEIGHTS), "more": more, "nearest": nearest, "basis": basis,
    }


# ---- search and industrial estates ----

def _places(data_dir: Path, districts: gpd.GeoDataFrame) -> dict:
    """Stations and sub-districts for the search, each with the number of its district. Two stations in Bangladesh are left out."""
    stations = pd.read_csv(data_dir / "rail" / "railway_stations.csv", dtype=str, keep_default_na=False)
    stations = stations[(stations["latitude"] != "") & (stations["state"] != "")].reset_index(drop=True)
    stations[["latitude", "longitude"]] = stations[["latitude", "longitude"]].astype(float)
    subs = gpd.read_parquet(data_dir / "administrative" / "india_subdistricts_lgd.parquet")
    subs = subs[subs["sub_district"].notna()]               # seven areas are a lake, forest or open land, not sub-districts
    points = subs.geometry.representative_point()
    named = {_district_key(s, d): i for i, (s, d) in enumerate(zip(districts["state"], districts["district"]))}
    return {
        "station_columns": ["name", "code", "former_code", "district", "lon", "lat", "from_2016_list"],
        "stations": [[r.station_name, r.station_code, r.former_station_code or None, d, round(r.longitude, 4), round(r.latitude, 4), int(r.match_method == "baseline")]
                     for r, d in zip(stations.itertuples(index=False), _district_of(stations, districts))],
        "subdistrict_columns": ["name", "code", "district", "lon", "lat"],
        "subdistricts": [[str(n), _clean_str(c), named[_district_key(s, d)], round(p.x, 4), round(p.y, 4)]
                         for n, c, s, d, p in zip(subs["sub_district"], subs["sub_district_code"], subs["state"], subs["district"], points)],
    }


def _estate_access(data_dir: Path, graph) -> dict:
    """Estate by facility: hours for a light vehicle, long detours, and the nearest of each kind in a straight line."""
    estates = pd.read_csv(data_dir / "logistics_hubs" / "industrial_estates.csv")
    targets, near = estate_access.routable(data_dir), estate_access.nearest(data_dir, estates)
    hours, km = estate_access.drive_matrix(graph, estate_access._points(estates), estate_access._points(targets))
    detour = estate_access.long_detours(estates, targets, km)
    register = read_register(data_dir)
    every = [terminal_status(register[1].get(t["facility_id"], []))[0] for t in register[0]]
    mapped = [terminal_status(register[1].get(t["facility_id"], []))[0] for t in register[0] if t["latitude"]]
    return {
        "facilities": [[t.kind, _clean_str(t.code), t.name, t.state, round(t.longitude, 4), round(t.latitude, 4)] for t in targets.itertuples(index=False)],
        "hours": [[_clean_num(h, 4) for h in row] for row in hours],
        "detours": [[int(e), int(f)] for e, f in zip(*np.nonzero(detour))],
        # to a millimetre: "more than 25 km" is decided on these numbers, not on rounded ones
        "nearest": {kind: {"km": [_clean_num(x, 6) for x in near[f"{kind}_km"]], "name": near[f"{kind}_name"].tolist(),
                           "code": [_clean_str(c) for c in near[f"{kind}_code"]] if f"{kind}_code" in near else None}
                    for kind in ("rail_station", "freight_terminal", "open_terminal", "highway")},
        "terminals": {"listed": len(every), "with_point": len(mapped), "open": every.count("commissioned"), "open_with_point": mapped.count("commissioned")},
    }


def _mmlp_hours(graph, districts: gpd.GeoDataFrame, mmlps: list[dict], data_dir: Path, summary: pd.DataFrame) -> list[list[float | None]]:
    """Hours from every district to every MMLP. The nearest one must agree with the Stage 4 table, or the export stops."""
    table = pd.read_csv(data_dir / "logistics_hubs" / "mmlps.csv")
    points = gpd.GeoSeries(gpd.points_from_xy(*_district_points(districts).T), crs=PROJ_EPSG)
    hours, _ = estate_access.drive_matrix(graph, points, estate_access._points(table))
    hours[[is_island_state(s) for s in districts["state"]]] = np.nan
    expected = pd.to_numeric(summary["mmlp_drive_time_hours"], errors="coerce").to_numpy()
    nearest = np.where(np.isfinite(hours).any(axis=1), np.where(np.isfinite(hours), hours, np.inf).min(axis=1), np.nan)
    if (np.isnan(nearest) != np.isnan(expected)).any() or np.nanmax(np.abs(nearest - expected)) > 0.02:
        raise ValueError("The MMLP drive times differ from the Stage 4 table: export again after Stage 4 has been published")
    assert len(mmlps) == hours.shape[1]
    return [[_clean_num(h, 2) for h in row] for row in hours]


# ---- the export ----

def _district_records(data_dir: Path, districts: gpd.GeoDataFrame, summary: pd.DataFrame) -> list[dict]:
    """What the map needs of every district beside the metrics: names, modelled costs and the likely ports."""
    def by_district(rel: str) -> dict:
        table = pd.read_csv(data_dir / rel)
        return {_district_key(r["state"], r["district"]): r for r in table.to_dict("records")}

    modal, ports = by_district("analysis/district_freight_modal_split.csv"), by_district("analysis/district_port_hinterland_catchment.csv")
    access, people = by_district("analysis/india_district_access_summary.csv"), by_district("demographic/district_population_estimates.csv")
    nearest = district_dfc_station(summary, data_dir)
    if nearest is None:
        raise ValueError("Cannot check DFC station evidence for the atlas")
    warnings = station_warnings(pd.read_csv(data_dir / "rail/dfc_stations.csv"))
    records = []
    for row, s, station in zip(districts.itertuples(index=False), summary.to_dict("records"), nearest["dfc_station_name"]):
        m, h, a, p = (table[_district_key(row.state, row.district)] for table in (modal, ports, access, people))
        records.append({
            "state": str(row.state), "district": str(row.district), "code": _clean_num(row.district_code, 0),
            "pop11": _clean_num(p["pop_2011"], 0), "pop26": _clean_num(p["pop_2026_projected"], 0), "is_island": is_island_state(row.state),
            "nh_km": _clean_num(s["highway_access_dist_km"], 1), "port_h": _clean_num(s["port_drive_time_hours"], 2),
            "port_km": _clean_num(s["port_road_distance_km"], 1), "port_name": _clean_str(s["nearest_port_name"]),
            "gct_h": _clean_num(s["freight_terminal_drive_time_hours"], 2), "icd_h": _clean_num(s["icd_drive_time_hours"], 2),
            "mmlp_h": _clean_num(s["mmlp_drive_time_hours"], 2),
            "rail_10pct": _clean_num(a["rail_station_within_10km_pct"], 1), "nh_10pct": _clean_num(a["nh_within_10km_pct"], 1),
            "dfc_warning": warnings.get(station) if pd.notna(m["dfc_cost_per_ton_inr"]) else None,
            "opt_mode": _clean_str(m["optimal_mode"]), "road_cost": _clean_num(m["road_cost_per_ton_inr"], 0),
            "rail_cost": _clean_num(m["rail_cost_per_ton_inr"], 0), "dfc_cost": _clean_num(m["dfc_cost_per_ton_inr"], 0),
            "cost_save_pct": _clean_num(m["modal_shift_savings_pct"], 1), "co2_save_pct": _clean_num(m["co2_savings_pct"], 1),
            "co2_save_kg": _clean_num(m["co2_savings_kg_per_ton"], 1), "road_co2": _clean_num(m["road_co2_kg_per_ton"], 1),
            "rail_co2": _clean_num(m["rail_co2_kg_per_ton"], 1), "dfc_co2": _clean_num(m["dfc_co2_kg_per_ton"], 1),
            "prim_port": _clean_str(h["primary_port"]), "prim_prob": _clean_num(h["primary_port_probability"], 1),
            "sec_port": _clean_str(h["secondary_port"]), "sec_prob": _clean_num(h["secondary_port_probability"], 1),
            "hinterland": _clean_str(h["hinterland_category"]), "contest": _clean_num(h["contestability_index"], 3),
        })
    return records


def _catchments(path: Path, short) -> gpd.GeoDataFrame:
    """Drive-time areas, simplified for a map of the country."""
    areas = gpd.read_file(path).to_crs(4326)
    return gpd.GeoDataFrame(
        {"hub": areas["hub_name"].astype(str), "short": [short(str(n)) for n in areas["hub_name"]], "code": areas["hub_code"].astype(str),
         "h": [_clean_num(x, 0) for x in areas["time_threshold_hours"]]},
        geometry=[_simplify_and_validate(g, tolerance=0.025) for g in areas.geometry], crs=4326)


def _sources(data_dir: Path) -> list[dict]:
    """The datasets of the catalogue with their provider, licence, date and quality, for the list of sources."""
    catalogue = yaml.safe_load((data_dir.parent / "catalog.yaml").read_text(encoding="utf-8"))["datasets"]
    return [{"name": d["name"], "provider": d["provider"], "url": d["source_url"] if str(d["source_url"]).startswith("http") else None,
             "licence": d["license"], "date": str(d["vintage"]), "quality": d["quality_status"], "file": d["path"]} for d in catalogue]


def export_all(*, data_dir: Path = DEFAULT_DATA_DIR, out_dir: Path = DEFAULT_OUT_DIR, cache_dir: Path | None = None) -> dict[str, int]:
    """Write every data file of the atlas to ``out_dir`` and return {file name: bytes}."""
    data_dir, out_dir, started = Path(data_dir), Path(out_dir), time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((data_dir / "analysis" / "producer_manifest.json").read_text(encoding="utf-8"))
    versions = json.loads((data_dir / "version_manifest.json").read_text(encoding="utf-8"))
    roads = re.search(r"\d{4}-\d{2}-\d{2}", versions["datasets"]["national_highway_network"]["source"]).group()
    print(f"[export_explorer_data] Stage 4 run {manifest['run_id']}", flush=True)

    admin, analysis = data_dir / "administrative", data_dir / "analysis"
    states = gpd.read_parquet(admin / "india_states_lgd.parquet").to_crs(4326).sort_values("state", kind="mergesort").reset_index(drop=True)
    districts = gpd.read_parquet(admin / "india_districts_lgd.parquet").to_crs(4326).sort_values(["state", "district"], kind="mergesort").reset_index(drop=True)
    keys = [_district_key(s, d) for s, d in zip(districts["state"], districts["district"])]

    def in_order(rel: str) -> pd.DataFrame:
        table = pd.read_csv(data_dir / rel)
        table.index = [_district_key(s, d) for s, d in zip(table["state"], table["district"])]
        return table.loc[keys]

    summary, port_hours = in_order("analysis/nh_district_travel_time_summary.csv"), in_order("analysis/nh_district_port_matrix.csv")
    hubs, sizes = _hubs(data_dir, districts), {}

    def layer(name: str, table: gpd.GeoDataFrame, count: int, **kind) -> None:
        sizes[name] = _write_compact_geojson(table, out_dir / name, expected_count=count, **kind)

    def document(name: str, payload: object) -> None:
        sizes[name] = _write_compact_json(payload, out_dir / name)

    of_districts, of_states = _outlines(districts, states["state"])
    layer("states.geojson", gpd.GeoDataFrame({"state": states["state"].astype(str)}, geometry=of_states, crs=4326), 36)
    records = _district_records(data_dir, districts, summary)
    layer("districts.geojson", gpd.GeoDataFrame(records, geometry=of_districts, crs=4326), 780)
    dfc = gpd.read_file(data_dir / "rail" / "dfc_network.geojson").to_crs(4326)
    layer("dfc.geojson", gpd.GeoDataFrame(
        {"name": dfc["name"].astype(str), "corridor": dfc["corridor"].astype(str), "length_km": [_clean_num(x, 1) for x in dfc["length_km"]],
         "official_km": [_clean_num(x, 0) for x in dfc["official_length_km"]], "status": dfc["status"].astype(str)},
        geometry=[_simplify_and_validate(g, 0.005, linear=True) for g in dfc.geometry], crs=4326), 3, linear=True)
    layer("isochrones_ports.geojson", _catchments(analysis / "major_ports_isochrones.geojson", lambda n: PORT_SHORT_NAMES.get(n, n)), 88)
    layer("isochrones_mmlps.geojson", _catchments(analysis / "mmlp_isochrones.geojson", _short_mmlp_name), 60)

    document("hubs.json", hubs)
    gravity = {"alpha": float(manifest["config"]["alpha"]), "beta": float(manifest["config"]["beta"])}
    island = [is_island_state(s) for s in districts["state"]]
    hours = port_hours[list(COMMERCIAL_PORT_MATRIX_DATA)].to_numpy(float)
    document("port_matrix_compact.json", {
        **gravity, "ports": [{k: p.get(k) for k in ("key", "name", "short", "major", "cap_mt", "unlocode", "lon", "lat")} for p in hubs["ports"]],
        "t": [[None if away else _clean_num(h, 2) for h in row] for row, away in zip(hours, island)]})
    metrics = _metrics(data_dir, districts, _basis(versions["datasets"], roads))
    # The comparison and CSV work even if the separate geometry download fails.
    metrics["dfc_warnings"] = {str(i): r["dfc_warning"] for i, r in enumerate(records) if r["opt_mode"] == DFC_MODE and r["dfc_warning"]}
    document("metrics.json", metrics)
    document("places.json", _places(data_dir, districts))
    with tempfile.TemporaryDirectory(prefix="gis4l_atlas_") as scratch:
        graph = estate_access.highway_graph(data_dir, Path(cache_dir or scratch))
        document("estate_access.json", _estate_access(data_dir, graph))
        people = in_order("demographic/district_population_estimates.csv")
        document("mmlp_matrix_compact.json", {
            "mmlps": [{k: m.get(k) for k in ("code", "name", "short", "state", "city", "lon", "lat")} for m in hubs["mmlps"]],
            "pop26": [_clean_num(x, 0) for x in people["pop_2026_projected"]], "pop11": [_clean_num(x, 0) for x in people["pop_2011"]],
            "is_island": [int(x) for x in island], "t": _mmlp_hours(graph, districts, hubs["mmlps"], data_dir, summary)})

    rates = manifest["config"]["freight_parameters"]
    names = yaml.safe_load((data_dir / "aliases" / "location_aliases.yaml").read_text(encoding="utf-8"))
    document("meta.json", {
        "data_version": versions.get("data_version"), "stage4_run_id": manifest["run_id"], "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "roads_date": roads, "district_count": len(districts), "state_count": len(states), "port_count": len(hubs["ports"]),
        "major_port_count": sum(p["major"] for p in hubs["ports"]), "mmlp_count": len(hubs["mmlps"]),
        "graph_nodes": manifest["graph"]["node_count"], "graph_edges": manifest["graph"]["edge_count"],
        "gravity_defaults": {**gravity, "scope": manifest["config"]["gravity_scope"]},
        "co2_factors": {mode: float(rates[f"{mode}_co2_g_per_tkm"]) for mode in ("road", "rail", "dfc")},
        "vehicles": [{"id": i, "label": label, "speed": speed} for i, label, speed in VEHICLES],
        "detour": {"ratio": DETOUR_RATIO, "extra_km": DETOUR_MIN_EXTRA_KM},
        "aliases": _load_aliases(data_dir / "aliases" / "district_aliases.csv"),
        "former_names": _former_names(data_dir, districts),
        "facility_aliases": [{"a": str(a), "t": v["type"], "n": v["canonical_name"]} for a, v in names.items()],
        "links": {"repository": REPOSITORY.removesuffix("/blob/main"), "assumptions": f"{REPOSITORY}/docs/model_assumptions.md", "standards": f"{REPOSITORY}/docs/data_standards.md",
                  "sources": f"{REPOSITORY}/docs/sources.md", "licence": f"{REPOSITORY}/DATA_LICENSE.md", "manual": f"{REPOSITORY}/docs/USER_MANUAL.md"},
        "sources": _sources(data_dir),
    })
    for name, size in sizes.items():
        print(f"  {name:28s} {size / 1024:8.1f} KB")
    print(f"  {'total':28s} {sum(sizes.values()) / 1048576:8.2f} MB in {time.perf_counter() - started:.0f} s")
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
