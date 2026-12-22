"""The README's headline figures must match the committed data they are computed from."""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
ANALYSIS = ROOT / "data" / "analysis"
README = (ROOT / "README.md").read_text(encoding="utf-8")


def glance(label: str) -> list[float]:
    """The numbers in the value cell of an "India at a Glance" row."""
    rows = [line for line in README.splitlines() if line.startswith(f"| {label}")]
    assert len(rows) == 1, f"expected one README row starting with {label!r}, found {len(rows)}"
    return [float(n) for n in re.findall(r"\d+(?:\.\d+)?", rows[0].split("|")[2])]


@pytest.fixture(scope="module")
def villages() -> pd.DataFrame:
    files = sorted(ANALYSIS.glob("*_village_access.csv"))
    assert len(files) == 36
    return pd.concat([pd.read_csv(f, usecols=["dist_nh_km", "dist_rail_station_km"]) for f in files])


@pytest.fixture(scope="module")
def mainland() -> pd.DataFrame:
    travel = pd.read_csv(ANALYSIS / "nh_district_travel_time_summary.csv")
    return travel[~travel["is_island"]]


@pytest.mark.parametrize("label, column", [
    ("Median distance from a village to the nearest National Highway", "dist_nh_km"),
    ("Median distance from a village to the nearest railway station", "dist_rail_station_km"),
])
def test_village_distances(villages, label, column):
    median, share, limit = glance(label)
    assert limit == 10
    assert median == pytest.approx(villages[column].median(), abs=0.051)
    assert share == pytest.approx(100 * (villages[column] <= 10).mean(), abs=0.051)


@pytest.mark.parametrize("label, column", [
    ("Median district drive time to the nearest Gati Shakti cargo terminal", "freight_terminal_drive_time_hours"),
    ("Median district drive time to the nearest ICD / CFS", "icd_drive_time_hours"),
])
def test_district_drive_times(mainland, label, column):
    assert glance(label) == [pytest.approx(mainland[column].median(), abs=0.051)]


def test_major_port_drive_time(mainland):
    ports = pd.read_csv(ANALYSIS / "nh_district_port_matrix.csv")
    hours = [c for c in ports if c.startswith("drive_hours_to_")]
    assert len(hours) == 12
    joined = mainland[["state", "district"]].merge(ports, on=["state", "district"], validate="1:1")
    assert len(joined) == len(mainland) == 776
    assert glance("Median district drive time to the nearest major port") == [
        pytest.approx(joined[hours].min(axis=1).median(), abs=0.051)]


def test_port_hinterland_counts():
    category = pd.read_csv(ANALYSIS / "district_port_hinterland_catchment.csv")["hinterland_category"]
    assert glance("Districts captive to a single major port") == [
        (category == "Captive Hinterland").sum(), len(category),
        (category == "Highly Contested / Split Hinterland").sum()]


def test_highway_segment_count():
    from scripts.clean.standardize import national_highways_only

    roads = pd.read_parquet(ROOT / "data" / "roads" / "india_nh_network.parquet", columns=["gap_fill"])
    highways = len(national_highways_only(roads))
    assert f"**{highways:,} segments** + {len(roads) - highways:,} routing rows" in README
    assert set(re.findall(r"([\d,]+) NH segments", README)) == {f"{highways:,}"}


def test_audit_check_count_matches_the_committed_report():
    report = (ROOT / "docs" / "audit_report.md").read_text(encoding="utf-8")[:500]
    checks = int(re.search(r"Checks: (\d+)", report).group(1))
    quoted = {int(n.replace(",", "")) for n in re.findall(r"([\d,]+)[- ]check", README)}
    assert quoted == {checks}


def test_citation_version_matches_the_package():
    from gisindia4logistics import __version__
    assert f'version: "{__version__}"' in (ROOT / "CITATION.cff").read_text(encoding="utf-8")
