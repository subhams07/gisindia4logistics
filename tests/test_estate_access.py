"""Access of industrial estates: straight lines on the ground, and drive times by the same rules as a single route."""
from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from scripts.analyze import estate_access
from scripts.analyze.nearest_facility import GEOD
from scripts.clean.terminal_register import EVIDENCE, FACILITIES

DATA = Path(__file__).resolve().parents[1] / "data"


def _line(*points: tuple[float, float]) -> LineString:
    return LineString(points)


@pytest.fixture()
def folder(tmp_path):
    """Two stations, two terminals with a point and one without, a highway and, much nearer, a link that is for routing only."""
    for name in ("rail", "roads"):
        (tmp_path / name).mkdir()
    pd.DataFrame([["Near halt", "NRH", "Goa", 15.0, 74.02], ["Far junction", "FRJ", "Goa", 15.0, 74.5], ["Across the border", "DSN", "", 15.0, 74.0001]],
                 columns=["station_name", "station_code", "state", "latitude", "longitude"]).to_csv(tmp_path / "rail/railway_stations.csv", index=False)
    pd.DataFrame([["GCT-1", "Proposed", "Goa", "15.1", "74.0"], ["GCT-2", "Open", "Goa", "15.3", "74.0"], ["GCT-3", "Open, no point", "Goa", "", ""]],
                 columns=["facility_id", "name", "state", "latitude", "longitude"]).to_csv(tmp_path / FACILITIES, index=False)
    said = dict(kind="status", effective_date="", document_url="https://example.org/list")
    pd.DataFrame([{**said, "facility_id": "GCT-1", "status": "proposed", "observed_on": "2023-03-23"},
                  {**said, "facility_id": "GCT-2", "status": "commissioned", "observed_on": "2026-07-23"},
                  {**said, "facility_id": "GCT-3", "status": "commissioned", "observed_on": "2026-07-23"}]).to_csv(tmp_path / EVIDENCE, index=False)
    roads = gpd.GeoDataFrame({"nh": ["66", "66"], "gap_fill": [True, False], "gap_fill_method": ["osm_link", None], "highway": ["primary", "trunk"]},
                             geometry=[_line((74.01, 14.9), (74.01, 15.1)), _line((74.2, 14.9), (74.2, 15.1))], crs=4326)
    roads.to_parquet(tmp_path / "roads/india_nh_network.parquet")
    return tmp_path


def _km(lon1, lat1, lon2, lat2) -> float:
    return GEOD.inv(lon1, lat1, lon2, lat2)[2] / 1000


def test_nearest_ignores_routing_links_and_places_abroad_and_says_which_terminal_is_open(folder):
    near = estate_access.nearest(folder, pd.DataFrame({"longitude": [74.0], "latitude": [15.0]})).iloc[0]
    assert (near.rail_station_code, near.rail_station_name) == ("NRH", "Near halt")
    assert near.rail_station_km == pytest.approx(_km(74.0, 15.0, 74.02, 15.0), abs=1e-6)
    assert (near.freight_terminal_code, near.open_terminal_code) == ("GCT-1", "GCT-2")
    assert near.freight_terminal_km == pytest.approx(_km(74.0, 15.0, 74.0, 15.1), abs=1e-6)
    # the link passes 1 km away, the National Highway 21 km away
    assert near.highway_name == "NH 66" and near.highway_km == pytest.approx(_km(74.0, 15.0, 74.2, 15.0), abs=0.01)


def test_a_long_detour_is_over_three_times_and_over_100_km():
    here, there = pd.DataFrame({"longitude": [74.0], "latitude": [15.0]}), pd.DataFrame({"longitude": [74.0, 74.0, 75.0], "latitude": [15.1, 15.5, 15.0]})
    straight = [_km(74.0, 15.0, x, y) for x, y in zip(there.longitude, there.latitude)]
    flags = estate_access.long_detours(here, there, np.array([[straight[0] * 9, straight[1] * 3.01, straight[2] * 2.9]]))
    assert flags.tolist() == [[False, True, False]]              # 89 km longer; over both limits; not three times as long
    assert not estate_access.long_detours(here, there, np.array([[np.nan, np.nan, np.nan]])).any()


def test_drive_times_are_those_of_single_routes():
    """The atlas and a single route must give one answer: same entry points, same fastest way, same length."""
    from server.dependencies import DataStore
    from server.models.phase1 import CoordinateLocation, VehicleType
    from server.services.routing_service import RoutingService

    store = DataStore.get_instance()
    store.ensure_highway_graph()
    estates = pd.read_csv(DATA / "logistics_hubs/industrial_estates.csv").iloc[[0, 97, 201, 317]]
    ports = pd.read_csv(DATA / "logistics_hubs/ports.csv").iloc[[2, 11]]
    hours, km = estate_access.drive_matrix(store, estate_access._points(estates), estate_access._points(ports))
    assert np.isfinite(hours).all()
    service = RoutingService()
    for e, estate in enumerate(estates.itertuples()):
        for p, port in enumerate(ports.itertuples()):
            route = service.calculate_highway_route(CoordinateLocation(latitude=estate.latitude, longitude=estate.longitude),
                                                    CoordinateLocation(latitude=port.latitude, longitude=port.longitude), VehicleType.LMV, False, "none", store)
            assert hours[e, p] == pytest.approx(route.drive_time_hours, abs=0.0051), (estate.name, port.name)
            assert km[e, p] == pytest.approx(route.distance_km, abs=0.0501), (estate.name, port.name)
