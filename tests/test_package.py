"""
tests/test_package.py
Comprehensive test suite for the GISIndia4Logistics Python SDK and CLI tool.
"""

import subprocess
import sys
from pathlib import Path
import gisindia4logistics as gis


def test_version_is_written_in_one_place():
    """gisindia4logistics.__version__ is the only version literal; everything else reads it."""
    import re
    import tomllib
    from server.config import settings
    root = Path(__file__).resolve().parents[1]
    assert re.fullmatch(r"\d+\.\d+\.\d+", gis.__version__)
    project = tomllib.loads((root / "pyproject.toml").read_text())
    assert project["project"]["dynamic"] == ["version"] and "version" not in project["project"]
    assert project["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "gisindia4logistics.__version__"}
    assert settings.VERSION == gis.__version__
    for path in ("server/config.py", "CITATION.cff", "plugins/gisindia4logistics/plugin.json", "README.md",
                 "SECURITY.md", "data/version_manifest.json", "docs/USER_MANUAL.md"):
        assert gis.__version__ not in (root / path).read_text(encoding="utf-8"), path


def test_get_district_sdk():
    """Verify get_district SDK function returns valid district scorecard."""
    pune = gis.get_district("Pune")
    assert pune["district"].lower() == "pune"
    assert pune["state"].lower() == "maharashtra"
    assert pune["pop_2011"] > 9_000_000
    assert "nearest_highway_km" in pune
    assert "nearest_port" in pune


def test_plan_highway_route_sdk():
    """Verify plan_highway_route SDK calculates distance, duration, and tolls."""
    route = gis.plan_highway_route(
        origin=(18.5204, 73.8567),      # Pune
        destination=(18.9500, 72.9500), # JNPT
        vehicle_type="MAV_20T"
    )
    assert route["distance_km"] > 100.0
    assert route["drive_time_hours"] > 1.0
    assert route["toll_estimate"]["plaza_count"] >= 1
    assert route["toll_estimate"]["cost_inr"] > 0.0


def test_calculate_freight_cost_sdk():
    """Verify calculate_freight_cost SDK performs multimodal optimization."""
    cost = gis.calculate_freight_cost(
        origin_district="Indore",
        payload_tons=24.0,
        road_linehaul_rate=3.80
    )
    assert cost["origin_district"].lower() == "indore"
    assert "road" in cost
    assert "conventional_rail" in cost
    assert cost["road"]["cost_per_ton_inr"] > 0
    assert any(m in cost["optimal_mode"].lower() for m in ["road", "rail", "dfc"])


def test_find_nearest_sdk():
    """Verify find_nearest SDK performs spatial KDTree lookups."""
    nearest = gis.find_nearest(latitude=28.6139, longitude=77.2090, top_k=2)
    assert "ports" in nearest
    assert "icds" in nearest
    assert "toll_plazas" in nearest
    assert len(nearest["icds"]) <= 2


def test_simulate_port_catchment_sdk():
    """Verify simulate_port_catchment SDK computes port market shares."""
    res = gis.simulate_port_catchment(alpha=0.85, beta=1.65)
    assert len(res) >= 10
    total_share = sum(item["market_share_districts_pct"] for item in res)
    assert 99.0 <= total_share <= 101.0


def test_cli_execution():
    """The console script runs."""
    bin_dir = Path(sys.executable).parent  # console scripts live beside the interpreter; PATH may not include it
    res1 = subprocess.run([str(bin_dir / "gisindia4logistics"), "--help"], capture_output=True, text=True)
    assert res1.returncode == 0
    assert "GISIndia4Logistics" in res1.stdout
    assert "serve" in res1.stdout

