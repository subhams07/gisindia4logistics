"""Tests for scripts/analyze/plot_logistics_maps.py against real repository data."""
from __future__ import annotations

import ast
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import pandas as pd
from PIL import Image
import pytest

from scripts.analyze import plot_logistics_maps as plm
from scripts.analyze.plot_villages import RENDER_LOCK, map_figure
from server.dependencies import DataStore

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_CLIENT_BYTES = 1_000_000


@pytest.fixture(scope="module")
def store() -> DataStore:
    return DataStore.get_instance()


def _assert_valid_png(path_str: str, reported_bytes: int) -> tuple[int, int]:
    path = Path(path_str)
    assert path.is_file(), f"Expected PNG file at {path}"
    data = path.read_bytes()
    assert data.startswith(PNG_MAGIC), "Output does not begin with PNG magic bytes"
    assert len(data) == reported_bytes
    assert len(data) < MAX_CLIENT_BYTES, f"PNG exceeds 1 MB: {len(data):,} bytes"
    with Image.open(path) as img:
        img.verify()
    with Image.open(path) as img:
        assert img.format == "PNG"
        assert img.size[0] >= 400 and img.size[1] >= 300
        return img.size


def _assert_lock_released() -> None:
    acquired = RENDER_LOCK.acquire(blocking=False)
    assert acquired, "RENDER_LOCK was left acquired after render call!"
    RENDER_LOCK.release()


def test_module_safety_and_footer_constants() -> None:
    src = Path(plm.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    top_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_imports.append(node.module)
    assert not any(m == "matplotlib.pyplot" or m.startswith("matplotlib.pyplot.") for m in top_imports)
    assert not any("pyplot" in m for m in top_imports)
    assert not any(m == "server" or m.startswith("server.") for m in top_imports)
    assert "Survey of India" in plm.SOI_FOOTER
    assert "indicative" in plm.SOI_FOOTER.lower()
    assert "OpenStreetMap" in plm.OSM_FOOTER
    assert plm.EQUAL_AREA_CRS == "ESRI:102028"


def test_save_under_limit_compresses_large_png(tmp_path: Path) -> None:
    import numpy as np

    rng = np.random.default_rng(42)
    noise = rng.integers(0, 256, size=(900, 1200, 3), dtype=np.uint8)
    fig, ax = map_figure(figsize=(8, 6), dpi=150)
    ax.imshow(noise)
    ax.set_axis_off()
    out = tmp_path / "compressed.png"
    size = plm._save_under_limit(fig, out, max_bytes=350_000, initial_dpi=150)
    assert size <= 350_000
    assert out.read_bytes().startswith(PNG_MAGIC)
    with Image.open(out) as img:
        img.verify()
    # Figure should have been cleared
    assert len(fig.axes) == 0


def test_render_route_map_pune_to_jnpt(store: DataStore, tmp_path: Path) -> None:
    footers_seen: list[tuple[str, ...]] = []
    real_add_footer = plm._add_footer

    def spy_footer(fig, lines):
        footers_seen.append(lines)
        return real_add_footer(fig, lines)

    with patch.object(plm, "_add_footer", side_effect=spy_footer):
        res = plm.render_route_map(
            store, "Pune", "JNPT", include_tolls=True, include_dfc=True, output_dir=tmp_path
        )

    assert res["status"] == "success"
    assert set(res) >= {
        "status", "output_path", "bytes", "origin", "destination",
        "distance_km", "drive_time_hours", "toll_plazas_on_route", "route_quality_caveat",
    }
    assert res["distance_km"] > 80.0
    assert res["drive_time_hours"] > 1.0
    assert isinstance(res["toll_plazas_on_route"], int)
    assert res["toll_plazas_on_route"] >= 0
    _assert_valid_png(res["output_path"], res["bytes"])
    _assert_lock_released()
    assert footers_seen and any("Survey of India" in line for line in footers_seen[-1])


def test_render_route_map_without_overlays(store: DataStore, tmp_path: Path) -> None:
    out = tmp_path / "plain_route.png"
    res = plm.render_route_map(
        store,
        {"type": "district", "district": "Pune", "state": "Maharashtra"},
        {"type": "hub", "hub_type": "port", "code": "INNSA"},
        include_tolls=False,
        include_dfc=False,
        output_dir=tmp_path,
        output_path=out,
    )
    assert res["output_path"] == str(out)
    assert res["toll_plazas_on_route"] == 0
    _assert_valid_png(res["output_path"], res["bytes"])
    _assert_lock_released()


def test_render_isochrone_map_port_and_mmlp(store: DataStore, tmp_path: Path) -> None:
    # 1. Commercial port: Mundra (4/8/12/24h bands)
    res_port = plm.render_isochrone_map(store, "Mundra", output_dir=tmp_path)
    assert res_port["status"] == "success"
    assert res_port["hub_kind"] == "port"
    assert "Mundra" in res_port["hub_name"]
    hours = [b["hours"] for b in res_port["bands"]]
    assert hours == [4.0, 8.0, 12.0, 24.0]
    areas = [b["area_sqkm"] for b in res_port["bands"]]
    assert all(a > 0 for a in areas) and areas == sorted(areas)
    _assert_valid_png(res_port["output_path"], res_port["bytes"])

    # Verify area matches ESRI:102028 (not EPSG:7755)
    gdf_p = gpd.read_file(Path(store.data_dir) / "analysis" / "major_ports_isochrones.geojson")
    b4 = gdf_p[(gdf_p["name"] == res_port["hub_name"]) & (gdf_p["time_threshold_hours"] == 4.0)]
    expected_ea = round(float(b4.to_crs("ESRI:102028").area.iloc[0] / 1e6), 1)
    assert res_port["bands"][0]["area_sqkm"] == pytest.approx(expected_ea, abs=0.2)

    # 2. MMLP: Nagpur (4/8/12h bands)
    res_mmlp = plm.render_isochrone_map(store, "Nagpur", hub_kind="auto", output_dir=tmp_path)
    assert res_mmlp["status"] == "success"
    assert res_mmlp["hub_kind"] == "mmlp"
    assert "Nagpur" in res_mmlp["hub_name"]
    assert [b["hours"] for b in res_mmlp["bands"]] == [4.0, 8.0, 12.0]
    _assert_valid_png(res_mmlp["output_path"], res_mmlp["bytes"])

    # 3. UN/LOCODE lookup for JNPT
    res_code = plm.render_isochrone_map(store, "INNSA", hub_kind="port", output_dir=tmp_path)
    assert "JNPT" in res_code["hub_name"]
    _assert_valid_png(res_code["output_path"], res_code["bytes"])
    _assert_lock_released()


def test_render_isochrone_map_errors(store: DataStore, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not found"):
        plm.render_isochrone_map(store, "NonExistentHubXYZ", output_dir=tmp_path)
    with pytest.raises(ValueError, match="Ambiguous"):
        plm.render_isochrone_map(store, "Visakhapatnam", hub_kind="auto", output_dir=tmp_path)
    with pytest.raises(ValueError, match="hub_kind"):
        plm.render_isochrone_map(store, "Mundra", hub_kind="airport", output_dir=tmp_path)
    _assert_lock_released()


def test_render_port_catchment_map_national_and_state(store: DataStore, tmp_path: Path) -> None:
    # National commercial scope (graceful before & after models-core merge)
    res_nat = plm.render_port_catchment_map(
        store, scope="commercial", alpha=0.85, beta=1.65, output_dir=tmp_path
    )
    assert res_nat["status"] == "success"
    assert res_nat["scope"] == "commercial"
    assert res_nat["state"] is None
    assert res_nat["ports_winning_count"] >= 5
    assert sum(p["districts"] for p in res_nat["top_ports"]) >= 600
    _assert_valid_png(res_nat["output_path"], res_nat["bytes"])

    # State crop with major scope and custom capacity
    res_gj = plm.render_port_catchment_map(
        store,
        scope="major",
        alpha=0.85,
        beta=1.65,
        custom_port_capacities={"Deendayal Port (Kandla)": 180.0},
        state="Gujarat",
        output_dir=tmp_path,
    )
    assert res_gj["status"] == "success"
    assert res_gj["scope"] == "major"
    assert res_gj["state"] == "Gujarat"
    assert sum(p["districts"] for p in res_gj["top_ports"]) >= 30
    _assert_valid_png(res_gj["output_path"], res_gj["bytes"])
    _assert_lock_released()


def test_render_port_catchment_map_errors_and_post_merge_hook(store: DataStore, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="scope"):
        plm.render_port_catchment_map(store, scope="inland", output_dir=tmp_path)
    with pytest.raises(ValueError, match="Unknown state"):
        plm.render_port_catchment_map(store, state="Atlantis", output_dir=tmp_path)
    with pytest.raises(ValueError, match="alpha"):
        plm.render_port_catchment_map(store, alpha=-0.5, output_dir=tmp_path)
    with pytest.raises(ValueError, match="Unknown port capacity"):
        plm.render_port_catchment_map(
            store, scope="major", custom_port_capacities={"Fake Port": 50.0}, output_dir=tmp_path
        )

    # Verify post-merge compatibility when NON_MAJOR_PORT_DATA exists on port_hinterland_model
    from scripts.analyze import port_hinterland_model as phm

    fake_non_major = {"drive_hours_to_mundra": ("Mundra Port", 180.0)}
    with patch.object(phm, "NON_MAJOR_PORT_DATA", fake_non_major, create=True):
        res_comm = plm.render_port_catchment_map(
            store, scope="commercial", state="Gujarat", output_dir=tmp_path,
            output_path=tmp_path / "gj_comm_hook.png",
        )
    assert any("Mundra" in p["port_name"] for p in res_comm["top_ports"])
    _assert_valid_png(res_comm["output_path"], res_comm["bytes"])
    _assert_lock_released()


def test_render_hub_network_map_with_and_without_assignments(store: DataStore, tmp_path: Path) -> None:
    hubs = [
        {"name": "Nagpur", "state": "Maharashtra", "latitude": 21.1458, "longitude": 79.0882},
        {"name": "Delhi NCR", "state": "Delhi", "latitude": 28.6139, "longitude": 77.2090},
        {"name": "Bengaluru", "state": "Karnataka", "latitude": 12.9716, "longitude": 77.5946},
        {"name": "Kolkata", "state": "West Bengal", "latitude": 22.5726, "longitude": 88.3639},
    ]

    # Build deterministic explicit assignments from real district table
    dist_df = pd.read_parquet(
        Path(store.data_dir) / "administrative" / "india_districts_lgd.parquet",
        columns=["state", "district", "district_code"],
    )
    assignments = []
    for idx, row in dist_df.iterrows():
        assignments.append({
            "state": row["state"],
            "district": row["district"],
            "district_code": None if pd.isna(row["district_code"]) else int(row["district_code"]),
            "hub_index": int(idx) % len(hubs),
        })

    res_assigned = plm.render_hub_network_map(
        store,
        {"title": "Synthetic 4-Hub Test Network", "selected_hubs": hubs, "assignments": assignments},
        output_dir=tmp_path,
        output_path=tmp_path / "hubs_assigned.png",
    )
    assert res_assigned["status"] == "success"
    assert res_assigned["num_hubs"] == 4
    assert sum(h["assigned_districts"] for h in res_assigned["hubs_plotted"]) == len(dist_df)
    assert sum(h["pop_2026_share_pct"] for h in res_assigned["hubs_plotted"]) == pytest.approx(100.0, abs=1.5)
    _assert_valid_png(res_assigned["output_path"], res_assigned["bytes"])

    # Fallback without assignments (nearest straight-line hub)
    res_auto = plm.render_hub_network_map(
        store,
        {"selected_hubs": hubs[:3]},
        output_dir=tmp_path,
        output_path=tmp_path / "hubs_auto.png",
    )
    assert res_auto["num_hubs"] == 3
    assert sum(h["assigned_districts"] for h in res_auto["hubs_plotted"]) >= 700
    assert sum(h["pop_2026_share_pct"] for h in res_auto["hubs_plotted"]) == pytest.approx(100.0, abs=1.5)
    _assert_valid_png(res_auto["output_path"], res_auto["bytes"])

    with pytest.raises(ValueError, match="selected_hubs"):
        plm.render_hub_network_map(store, {}, output_dir=tmp_path)
    _assert_lock_released()


def test_render_hub_network_map_hub_optimizer_assignment_schema(store: DataStore, tmp_path: Path) -> None:
    """Verify exact hub_optimizer.optimize_hub_locations assignment keys (incl. index 0 & name fallback)."""
    hubs = [
        {"name": "Nagpur", "state": "Maharashtra", "latitude": 21.1458, "longitude": 79.0882},
        {"name": "Delhi NCR", "state": "Delhi", "latitude": 28.6139, "longitude": 77.2090},
        {"name": "Bengaluru", "state": "Karnataka", "latitude": 12.9716, "longitude": 77.5946},
    ]
    dist_df = pd.read_parquet(
        Path(store.data_dir) / "administrative" / "india_districts_lgd.parquet",
        columns=["state", "district", "district_code"],
    )
    assignments = []
    for idx, row in dist_df.iterrows():
        target = int(idx) % len(hubs)
        rec = {
            "state": str(row["state"]).upper(),  # exercise casefolded _district_key matching
            "district": row["district"],
            "district_code": None if pd.isna(row["district_code"]) else int(row["district_code"]),
        }
        if idx % 2 == 0:
            rec["assigned_hub_index"] = target  # explicitly includes 0
            rec["assigned_hub_name"] = hubs[target]["name"]
        else:
            rec["assigned_hub_name"] = hubs[target]["name"]  # name-only fallback
        assignments.append(rec)

    res = plm.render_hub_network_map(
        store,
        {"title": "Optimizer Schema Test", "selected_hubs": hubs, "assignments": assignments},
        output_dir=tmp_path,
        output_path=tmp_path / "hubs_optimizer_schema.png",
    )
    assert res["status"] == "success"
    assert res["num_hubs"] == 3
    counts = [h["assigned_districts"] for h in res["hubs_plotted"]]
    assert all(c > 200 for c in counts), f"Expected all hubs populated (incl. index 0), got {counts}"
    assert sum(counts) == len(dist_df)
    _assert_valid_png(res["output_path"], res["bytes"])
    _assert_lock_released()
