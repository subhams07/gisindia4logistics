"""A facility stands near the place its own row names (scripts/audit/hub_places.py)."""
from pathlib import Path

import pandas as pd
import pytest

from scripts.audit.hub_places import OTHER_PLACE, compare, corridor_problems, misplaced, named_places
from scripts.fetch.build_dfc_network import station_table

DATA = Path(__file__).resolve().parents[1] / "data"
HUBS = ("icps", "icds", "mmlps", "inland_waterway_terminals", "fci_depots", "ports", "air_cargo")


def _facilities() -> pd.DataFrame:
    terminals = pd.read_csv(DATA / "rail" / "freight_terminals.csv")
    return pd.concat([*(pd.read_csv(DATA / "logistics_hubs" / f"{h}.csv") for h in HUBS), terminals.assign(hub_code=terminals["name"])], ignore_index=True)


def test_every_facility_stands_near_the_place_it_names():
    rows = _facilities()
    assert misplaced(rows, DATA) == []
    assert set(OTHER_PLACE) <= set(rows["hub_code"])


@pytest.mark.parametrize("code, latitude, longitude, where", [
    ("ICP-001", 31.1050, 74.6030, "Attari ICP"),                  # 31.60 typed as 31.10: the nearest border post of 137 districts
    ("ICP-015", 26.5500, 92.1000, "Darranga ICP"),                # no village is called just Darranga: its district tells
    ("FCI-077", 27.3389, 88.2663, "FCI Depot Gangtok"),           # in the next district but one
    ("ICD-014", 13.0800, 79.4200, "ICD Melpakkam"),
    ("Mappedu", 12.88855, 80.13753, "Mappedu"),                   # a suburb of Chennai has the same name
])
def test_a_point_far_from_its_place_is_found(code, latitude, longitude, where):
    """These were the points until January 2027. All of them lie in the right state."""
    row = _facilities().query("hub_code == @code").assign(latitude=latitude, longitude=longitude)
    found, = misplaced(row, DATA)
    assert found.startswith(f"{where}: ")


def test_every_checked_site_has_a_fixed_reference_even_outside_its_city():
    rows = _facilities().query("coord_precision == 'site'")
    checks = pd.read_csv(DATA.parent / "docs/review/hub_site_check.csv")
    assert set(checks.loc[checks.result == "site", "hub_code"]) == set(rows.hub_code)
    assert len(misplaced(rows.assign(latitude=rows.latitude + 0.15), DATA)) == len(rows)
    assert len(misplaced(rows.assign(coord_precision="city"), DATA)) == len(rows)
    assert "no site check" in misplaced(rows.iloc[:1].assign(hub_code="AIR-999"), DATA)[0]


def test_an_exception_holds_for_its_point_only():
    """Sitapura was let through wherever it stood, even 440 km away at Jaisalmer."""
    row = _facilities().query("hub_code == 'ICD-025'")
    assert misplaced(row, DATA) == []
    assert misplaced(row.assign(latitude=26.9, longitude=70.9), DATA)[0].startswith(f"{row.name.iloc[0]}: moved ")


def test_a_facility_without_a_place_to_compare_with_is_named():
    """A name found nowhere gives no distance, which counted as near."""
    rows = _facilities().query("hub_code in ['FCI-066', 'ICP-001']")
    assert compare(rows, DATA) == ([], rows.loc[rows.hub_code == "FCI-066", "name"].tolist())


def test_station_suffixes_do_not_prevent_a_check():
    rows = _facilities().query("name in ['Lar Road', 'Andal Jn']")
    assert len(misplaced(rows.assign(latitude=rows.latitude + 0.4), DATA)) == 2


def test_corridor_stations_keep_their_identity_and_lie_in_their_own_district():
    rows = pd.read_csv(DATA / "rail/dfc_stations.csv")
    pd.testing.assert_frame_equal(rows, station_table(), check_dtype=False)
    assert rows.station_code.is_unique and len(rows) == 54
    assert set(rows.dropna(subset=["latitude", "longitude"]).station_code) == set(rows.station_code) - {"NBUR", "NPRM"}
    assert rows.note.str.startswith("Not in DFCCIL's station list", na=False).sum() == 21
    assert not corridor_problems(rows, DATA)
    dabla = rows[rows.station_code == "NDBL"].assign(state="Rajasthan", district="Sikar", latitude=27.893, longitude=75.981)
    assert any("outside" in p for p in corridor_problems(dabla, DATA))
    bhabua = rows[rows.station_code == "NBUR"].assign(latitude=25.045, longitude=83.612)
    assert any("Bhabua Road: 14." in p for p in corridor_problems(bhabua, DATA))


def test_what_a_row_names():
    assert named_places("ICD Kanjikode (Palakkad)", "Palakkad") == ({"kanjikode", "palakkad"}, set())
    assert named_places("Bogibeel Terminal", "Bogibeel (Dibrugarh)") == ({"bogibeel"}, {"dibrugarh"})
    assert named_places("Darranga ICP", "Darranga (Tamulpur/Baksa)") == ({"darranga"}, {"tamulpur", "baksa"})
    assert named_places("MMLP Chennai (Mappedu)", "Mappedu (Thiruvallur district)") == ({"chennai", "mappedu"}, {"thiruvallur"})
    assert named_places("Zorinpui ICP", float("nan")) == ({"zorinpui"}, set())
