"""The station register is reconciled with OpenStreetMap: a rebuild may move or recode a station, never drop one."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from server.dependencies import with_station_categories
from server.models.phase1 import HubLocation
from server.services.location_resolver import LocationResolver

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_osm_rail_stations", ROOT / "scripts/fetch/build_osm_rail_stations.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


def old(code, name, lat, lon, state="Bihar"):
    return {"station_name": name, "station_code": code, "zone": "ER", "division": None, "state": state,
            "source_state": state, "address": None, "latitude": lat, "longitude": lon}


def osm(rows):
    frame = pd.DataFrame(rows, columns=["osm_type", "osm_id", "name", "codes", "latitude", "longitude", "state"])
    return frame


def rebuild(baseline, features):
    table, conflicts = builder.reconcile(pd.DataFrame(baseline).astype(object), osm(features))
    builder.check_nothing_lost(pd.DataFrame(baseline), table)
    return table.set_index("station_code"), conflicts


def test_every_way_a_station_can_survive():
    table, conflicts = rebuild(
        [old("AAA", "Alpha Jn", 25, 85), old("BBB", "Beta", 25, 86), old("AWB", "Aurangabad", 25, 87),
         old("CCC", "Gamma", 25, 88), old("DDD", "Delta", 26, 85), old("HNZM", "Hazrat Nizamuddin", 26, 86)],
        [("way", 1, "Alpha Junction", ["AAA"], 25.001, 85, "Bihar"),                     # mapped as an area
         ("node", 2, "Beta", [], 25.001, 86, "Bihar"),                                   # no code in OSM
         ("node", 3, "Chhatrapati Sambhajinagar", ["CPSN"], 25.001, 87, "Bihar"),        # renamed, on the list
         ("node", 4, "Elsewhere", ["DDD"], 12, 78, "Tamil Nadu"),                        # wrong code in OSM
         ("node", 5, "Sarai Kale Khan", ["SKK"], 26.002, 86, "Bihar"),                   # another station close by
         ("node", 6, "New Line", ["NEWL"], 27, 85, "Bihar")])
    assert table.match_method.to_dict() == {"AAA": "osm_code", "BBB": "osm_name", "CPSN": "recoded", "CCC": "baseline",
                                            "DDD": "baseline", "HNZM": "baseline", "SKK": "osm_new", "NEWL": "osm_new"}
    assert table.former_station_code["CPSN"] == "AWB"
    assert (table.latitude["DDD"], conflicts.station_code.tolist()) == (26, ["DDD"])
    assert table.source_url["AAA"].endswith("/way/1")


def test_a_repeated_code_takes_the_nearest_station_not_the_lowest_osm_id():
    table, _ = rebuild([old("BBK", "Barabanki Jn", 26.93, 81.18, "Uttar Pradesh")],
                       [("node", 1, "Barabanki Junction", ["BBK"], 23.74, 87.02, "West Bengal"),
                        ("way", 9, "Barabanki Junction", ["BBK"], 26.932, 81.18, "Uttar Pradesh")])
    assert table.state["BBK"] == "Uttar Pradesh"


@pytest.mark.parametrize("a,b,same", [("Mysore Jn", "Mysore Junction", True), ("Bamour Gaon", "New Bamour Gaon", False),
                                      ("Asansol East", "Asansol Junction", False)])
def test_names(a, b, same):
    assert (builder.similarity(a, b) >= builder.SAME_NAME) is same


def test_a_lost_station_stops_the_build():
    with pytest.raises(ValueError, match="1 stations of the baseline are missing: BSB"):
        builder.check_nothing_lost(pd.DataFrame({"station_code": ["BSB"]}),
                                   pd.DataFrame({"station_code": ["BCY"], "former_station_code": [None]}))


@pytest.mark.parametrize("codes, aliases, error", [
    (["CPSN", "BSB"], [None, None], "missing: AWB"),
    (["CPSN", "BSB"], ["AWB", "AWB"], "Duplicate station code or alias: AWB"),
    (["CPSN", "BSB"], [None, "AWB"], "Former code AWB no longer resolves to CPSN"),
    (["CPSN", "AWB"], ["BSB", None], "Two baseline stations would be merged"),
])
def test_another_rebuild_preserves_station_identities_and_aliases(codes, aliases, error):
    baseline = pd.DataFrame({"station_code": ["CPSN", "BSB"], "former_station_code": ["AWB", None]})
    rebuilt = pd.DataFrame({"station_code": codes, "former_station_code": aliases})
    with pytest.raises(ValueError, match=error):
        builder.check_nothing_lost(baseline, rebuilt)


def test_committed_register_has_every_major_station_and_old_codes_still_work():
    register = pd.read_csv(ROOT / "data/rail/railway_stations.csv")
    assert {"BSB", "MDU", "CBE", "MYS", "KPD", "MMR", "BDTS", "SV", "BZU", "MCI"} <= set(register.station_code)
    assert register.set_index("station_code").state["BBK"] == "Uttar Pradesh"
    roster = pd.read_csv(ROOT / "data/rail/station_categories.csv")
    # Indian Railways station_name.pdf, row 2602. The old baseline called PMPR "Pampore".
    pmpr = register.set_index("station_code").loc["PMPR"]
    assert pmpr.station_name.upper() == roster.set_index("station_code").at["PMPR", "station_name"] == "PREMPUR"
    assert pmpr.state == "Uttar Pradesh" and pmpr.division == "PRYJ"
    major = set(roster.station_code[roster.category.isin(["NSG1", "NSG2", "NSG3", "NSG4"])])
    assert major <= set(register.station_code) | set(register.former_station_code.dropna())

    stations = with_station_categories(register, ROOT / "data")
    assert stations.set_index("station_code").category["CPSN"] == "NSG2"  # listed as AWB in the roster
    store = SimpleNamespace(data_dir=ROOT / "data", rail_stations_df=stations, hubs_dict={})
    place = LocationResolver(data_dir=ROOT / "data").resolve(HubLocation(type="hub", hub_type="rail_station", code="AWB"), store)
    assert "Sambhajinagar" in place.canonical_name
