"""Tests for scripts/analyze/plot_logistics_maps.py against real repository data."""
from __future__ import annotations

import ast
from pathlib import Path
import threading
from unittest.mock import patch

import geopandas as gpd
from matplotlib.text import Text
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
    # Part of one hub's name is a suggestion, not an answer, and errors never repeat the input.
    with pytest.raises(ValueError, match="full names or codes: .*Vizhinjam") as error:
        plm.render_isochrone_map(store, "zhinjam", output_dir=tmp_path)
    assert "zhinjam'" not in str(error.value)
    _assert_lock_released()
    # A port and a logistics park in one town are two places. A name that only the port has is clear.
    folder = Path(store.data_dir)
    hubs = plm._load_isochrone_catalog(folder, "auto")
    for town in ("Kolkata", "Chennai", "Surat"):
        with pytest.raises(ValueError, match="Ambiguous hub. Specify hub_kind or the full name: .*\\[port\\].*\\[mmlp\\]|.*\\[mmlp\\].*\\[port\\]"):
            plm._resolve_isochrone_hub(hubs, town, folder)
    for name, port in (("Vizag", "Visakhapatnam Port"), ("Madras", "Chennai Port"), ("Goa", "Mormugao Port"), ("Kochi", "Cochin Port")):
        assert plm._resolve_isochrone_hub(hubs, name, folder)[:2] == (port, "port")


def test_a_map_of_most_of_india_shows_all_of_it(store: DataStore) -> None:
    analysis = Path(store.data_dir) / "analysis"
    west, south, east, north = plm.INDIA_VIEW
    x0, y0, x1, y1 = plm._load_admin_layer(Path(store.data_dir), "india_states_lgd", ["state"]).to_crs(plm.DISPLAY_CRS).total_bounds
    assert west < x0 and south < y0 and east > x1 and north > y1, "India does not fit into INDIA_VIEW"

    whole = 0
    for layer in ("major_ports_isochrones", "mmlp_isochrones"):
        for _, bands in gpd.read_file(analysis / f"{layer}.geojson").groupby("hub_code"):
            view = plm._viewport_display_bounds(*bands.total_bounds, pad_fraction=0.14, min_pad_deg=0.7)
            whole += view == plm.INDIA_VIEW
            assert view == plm.INDIA_VIEW or max((view[2] - view[0]) / (east - west), (view[3] - view[1]) / (north - south)) <= 0.6
    assert whole > 20, "24 hours from a port reach most of the country"
    small = plm._viewport_display_bounds(73, 18, 75, 20)
    assert small != plm.INDIA_VIEW and small[2] - small[0] < 0.2 * (east - west)
    # A legend hides nothing: the other corners of a map of India hold Kerala and the Nicobars.
    assert plm._legend_corner(plm.INDIA_VIEW, "lower left") == "upper right" and plm._legend_corner(small, "lower left") == "lower left"


def test_every_map_footer_carries_the_date_and_the_boundary_note() -> None:
    from datetime import date

    fig, _ = map_figure(figsize=(4, 3), dpi=80)
    plm._add_footer(fig, (plm.SOI_FOOTER, plm.OSM_FOOTER))
    texts = [text.get_text() for text in fig.texts]
    assert "indicative" in texts[0] and texts[-1].endswith(f"Drawn {date.today():%d %B %Y}.")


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


def test_render_port_catchment_map_errors(store: DataStore, tmp_path: Path) -> None:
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

    _assert_lock_released()


def test_the_map_uses_the_published_gravity_model(store: DataStore) -> None:
    """One formula: the map's winners are those of the published 22-port run, and of the live model's 12-port scope."""
    data = Path(store.data_dir)
    matrix = pd.read_csv(data / "analysis" / "nh_district_port_matrix.csv")
    population = pd.read_csv(data / "demographic" / "district_population_estimates.csv")
    published = pd.read_csv(data / "analysis" / "district_port_hinterland_catchment.csv")
    settings = {"alpha": 0.85, "beta": 1.65, "custom_port_capacities": None}
    frame, label = plm._compute_port_catchments(matrix, population, scope="commercial", **settings)
    assert label == "22 commercial ports" and frame.primary_port.tolist() == published.primary_port.tolist()
    major, label = plm._compute_port_catchments(matrix, population, scope="major", **settings)
    assert label == "12 major ports" and "Mundra Port" not in set(major.primary_port)


def test_each_set_of_settings_has_a_file_of_its_own(store: DataStore, tmp_path: Path) -> None:
    """A what-if map once replaced the map it was to be compared with, under the same path."""
    from server.services.logistics_maps import catchment_map

    base = catchment_map(store, "hinterland", state="Goa", output_dir=tmp_path)["output_path"]
    before = Path(base).read_bytes()
    what_if = catchment_map(store, "hinterland", state="Goa", custom_port_capacities={"Mormugao": 500}, output_dir=tmp_path)["output_path"]
    assert Path(base).name == "goa_port_catchment_commercial.png" and what_if != base
    assert Path(base).read_bytes() == before
    ends = [{"type": "district", "district": "Bilaspur", "state": s} for s in ("Chhattisgarh", "Himachal Pradesh")]
    raipur = {"type": "district", "district": "Raipur", "state": "Chhattisgarh"}
    names = {plm.render_route_map(store, end, raipur, output_dir=tmp_path)["output_path"] for end in ends}
    assert len(names) == 2  # two districts of one name


def test_somebody_elses_names_on_a_map(store: DataStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hindi has no letters in the font of the maps, $ starts a formula, and an endless name makes an endless picture."""
    assert plm._legible("Plot 7,\n Bhiwandi", "x") == "Plot 7, Bhiwandi" and plm._legible("पुणे", "x") == plm._legible(" ", "x") == "x"
    assert plm._legible("₹ → “é”", "x") == "₹ → “é”" and len(plm._legible("yard " * 999, "x")) <= 80
    drawn: list[str] = []
    save = plm._save_under_limit

    def look(fig, *args, **kwargs):
        drawn[:] = [t.get_text() for t in fig.findobj(Text)]
        return save(fig, *args, **kwargs)
    monkeypatch.setattr(plm, "_save_under_limit", look)
    pune, mumbai = {"type": "coordinate", "latitude": 18.52, "longitude": 73.86}, {"type": "coordinate", "latitude": 18.95, "longitude": 72.95}
    one = plm.render_route_map(store, {**pune, "label": "पुणे"}, {**mumbai, "label": "$a$ b"}, output_dir=tmp_path)
    assert "18.5200, 73.8600 → $a$ b" in drawn and not any("पु" in t for t in drawn) and one["origin"] == "पुणे"
    other = plm.render_route_map(store, {**pune, "label": "Gate 2"}, {**mumbai, "label": "$a$ b"}, output_dir=tmp_path)
    assert one["output_path"] != other["output_path"] and Path(one["output_path"]).name.startswith("route_place_to_a_b_")
    hubs = [{"name": "पुणे", "latitude": 18.52, "longitude": 73.86}, {"name": "a$b$c", "latitude": 28.6, "longitude": 77.2}]
    plm.render_hub_network_map(store, {"selected_hubs": hubs}, output_dir=tmp_path)
    assert {"1. Own site", "2. a$b$c"} <= set(drawn)


def test_every_public_name_can_be_drawn(store: DataStore) -> None:
    for table in store.hubs_dict.values():
        for name in table[next(c for c in ("name", "station_name") if c in table)].dropna():
            assert plm._legible(name, "") == " ".join(name.split())


def test_a_picture_appears_only_when_it_is_complete(tmp_path: Path) -> None:
    """Two programs may draw the same map at once; a reader must find the old picture or the new one, never half of one."""
    from scripts.analyze.plot_villages import write_whole

    path, stop, seen = tmp_path / "map.png", threading.Event(), set()
    pictures = [bytes([i]) * 400_000 for i in (1, 2)]
    write_whole(path, pictures[0])

    def read():
        while not stop.is_set():
            try:
                data = path.read_bytes()
            except PermissionError:  # Windows, in the moment of the exchange
                continue
            seen.add((len(data), len(set(data))))

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for i in range(40):
            write_whole(path, pictures[i % 2])
    finally:
        stop.set()
        reader.join()
    assert seen == {(400_000, 1)} and [p.name for p in tmp_path.iterdir()] == ["map.png"]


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
