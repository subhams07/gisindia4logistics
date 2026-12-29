"""Tests for the standalone zero-dependency Interactive Web Map Explorer (docs/explorer/)."""
from __future__ import annotations

import ast
import json
import math
from pathlib import Path
import re

import geopandas as gpd
import pytest
from shapely.geometry import Point

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPLORER_DIR = REPO_ROOT / "docs" / "explorer"
DATA_DIR = EXPLORER_DIR / "data"
EXPORT_SCRIPT = REPO_ROOT / "scripts" / "analyze" / "export_explorer_data.py"

EXPECTED_APP_FILES = ("index.html", "styles.css", "app.js")
EXPECTED_DATA_FILES = (
    "states.geojson",
    "districts.geojson",
    "hubs.json",
    "dfc.geojson",
    "isochrones_ports.geojson",
    "isochrones_mmlps.geojson",
    "port_matrix_compact.json",
    "mmlp_matrix_compact.json",
    "meta.json",
)
MAX_DATA_BYTES = 8 * 1024 * 1024  # 8 MB hard ceiling

FORBIDDEN_CDN_PATTERNS = (
    "tile.openstreetmap",
    "cartocdn",
    "mapbox",
    "googleapis",
    "unpkg",
    "jsdelivr",
    "leaflet",
    "fonts.gstatic",
    "cdnjs.cloudflare",
)


def test_explorer_files_exist_and_under_size_budget():
    for fname in EXPECTED_APP_FILES:
        path = EXPLORER_DIR / fname
        assert path.is_file(), f"Missing explorer app file: {path}"
        assert path.stat().st_size > 0, f"Empty explorer app file: {path}"

    total_bytes = 0
    for fname in EXPECTED_DATA_FILES:
        path = DATA_DIR / fname
        assert path.is_file(), f"Missing explorer data file: {path}"
        size = path.stat().st_size
        assert size > 0, f"Empty explorer data file: {path}"
        total_bytes += size

    print(f"Total docs/explorer/data/ size: {total_bytes / (1024 * 1024):.2f} MB ({total_bytes:,} bytes)")
    assert total_bytes < MAX_DATA_BYTES, f"Explorer data exceeds 8 MB budget: {total_bytes:,} bytes"


@pytest.mark.parametrize(
    ("fname", "expected_count"),
    [
        ("states.geojson", 36),
        ("districts.geojson", 780),
        ("dfc.geojson", 3),
        ("isochrones_ports.geojson", 88),
        ("isochrones_mmlps.geojson", 60),
    ],
)
def test_geojson_validity_and_india_bounds(fname: str, expected_count: int):
    gdf = gpd.read_file(DATA_DIR / fname)
    assert len(gdf) == expected_count, f"{fname}: expected {expected_count} features, got {len(gdf)}"
    assert not gdf.geometry.isna().any(), f"{fname}: contains null geometry"
    assert not gdf.geometry.is_empty.any(), f"{fname}: contains empty geometry"
    invalid = ~gdf.geometry.is_valid
    assert not invalid.any(), f"{fname}: {int(invalid.sum())} invalid geometries"
    minx, miny, maxx, maxy = gdf.total_bounds
    assert 67.0 <= minx and maxx <= 98.0, f"{fname}: longitude out of range ({minx}, {maxx})"
    assert 6.0 <= miny and maxy <= 38.0, f"{fname}: latitude out of range ({miny}, {maxy})"


@pytest.mark.parametrize(
    ("label", "lon", "lat", "expected_state"),
    [
        ("Aksai Chin", 79.0, 35.0, "Ladakh"),
        ("Gilgit-Baltistan", 74.8, 35.9, "Ladakh"),
        ("Mirpur", 73.75, 33.15, "Jammu and Kashmir"),
        ("Muzaffarabad", 73.47, 34.37, "Jammu and Kashmir"),
        ("Tawang", 91.86, 27.59, "Arunachal Pradesh"),
    ],
)
def test_survey_of_india_boundaries(label: str, lon: float, lat: float, expected_state: str):
    states = gpd.read_file(DATA_DIR / "states.geojson")
    row = states.loc[states["state"] == expected_state]
    assert len(row) == 1, f"Missing state {expected_state!r} in states.geojson"
    pt = Point(lon, lat)
    assert bool(row.geometry.iloc[0].contains(pt)), (
        f"SoI check failed: {label} ({lon}, {lat}) is not inside {expected_state}"
    )


def test_zero_external_tiles_or_cdn_dependencies():
    allowed_namespaces = {"http://www.w3.org/2000/svg"}
    for fname in EXPECTED_APP_FILES:
        text = (EXPLORER_DIR / fname).read_text(encoding="utf-8")
        low = text.lower()
        for pat in FORBIDDEN_CDN_PATTERNS:
            assert pat not in low, f"Forbidden external dependency {pat!r} found in {fname}"
        # Reject any remote http(s) URLs except the W3C SVG XML namespace identifier
        urls = [u for u in re.findall(r"https?://[^\s'\"<>)]+", text) if u not in allowed_namespaces]
        assert not urls, f"Unexpected external URLs in {fname}: {urls}"


def test_index_html_has_mandatory_soi_disclaimer():
    html = (EXPLORER_DIR / "index.html").read_text(encoding="utf-8").lower()
    assert "survey of india" in html
    assert "indicative" in html
    assert "aksai chin" in html
    assert "gilgit-baltistan" in html
    assert "mirpur" in html
    assert "muzaffarabad" in html
    assert "arunachal pradesh" in html


def _assert_matrix_clean(matrix: list[list[float | None]], rows: int, cols: int, name: str):
    assert len(matrix) == rows, f"{name}: expected {rows} rows, got {len(matrix)}"
    for i, row in enumerate(matrix):
        assert len(row) == cols, f"{name} row {i}: expected {cols} cols, got {len(row)}"
        for j, val in enumerate(row):
            if val is not None:
                assert isinstance(val, (int, float)) and not isinstance(val, bool)
                assert math.isfinite(val) and val >= 0.0, f"{name}[{i}][{j}] invalid: {val!r}"


def test_port_and_mmlp_matrices_and_metadata():
    meta = json.loads((DATA_DIR / "meta.json").read_text(encoding="utf-8"))
    assert meta["stage4_run_id"] == "win-2026-12-30-run23"
    assert meta["district_count"] == 780
    assert meta["port_count"] == 22
    assert meta["major_port_count"] == 12
    assert meta["mmlp_count"] == 20
    alias_names = {a["a"] for a in meta["aliases"]}
    assert {"Kutch", "Trichy", "Vizag", "Bombay"}.issubset(alias_names)

    pm = json.loads((DATA_DIR / "port_matrix_compact.json").read_text(encoding="utf-8"))
    assert len(pm["ports"]) == 22
    assert sum(1 for p in pm["ports"] if p["major"]) == 12
    _assert_matrix_clean(pm["t"], 780, 22, "port_matrix_compact")

    mm = json.loads((DATA_DIR / "mmlp_matrix_compact.json").read_text(encoding="utf-8"))
    assert len(mm["mmlps"]) == 20
    assert len(mm["pop26"]) == 780
    assert len(mm["pop11"]) == 780
    _assert_matrix_clean(mm["t"], 780, 20, "mmlp_matrix_compact")

    # Sanity check: mainland districts have finite routes; islands are null
    non_null_ports = sum(1 for row in pm["t"] if any(v is not None for v in row))
    non_null_mmlps = sum(1 for row in mm["t"] if any(v is not None for v in row))
    assert non_null_ports >= 770
    assert non_null_mmlps >= 770

    hubs = json.loads((DATA_DIR / "hubs.json").read_text(encoding="utf-8"))
    assert len(hubs["ports"]) == 22
    assert len(hubs["mmlps"]) == 20
    assert len(hubs["icds"]) == 44
    assert len(hubs["icps"]) == 19
    assert len(hubs["air_cargo"]) == 25
    assert len(hubs["industrial_nodes"]) == 20
    assert len(hubs["pm_mitra_parks"]) == 7
    assert len(hubs["industrial_estates"]) == 318


def test_export_script_does_not_import_server():
    tree = ast.parse(EXPORT_SCRIPT.read_text(encoding="utf-8"), filename=str(EXPORT_SCRIPT))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("server"), f"Forbidden import {alias.name!r}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("server"), f"Forbidden import from {node.module!r}"
