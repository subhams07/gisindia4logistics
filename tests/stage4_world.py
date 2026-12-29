"""A five-district synthetic source tree that every Stage 4 producer accepts."""
import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point

from scripts.analyze.port_hinterland_model import NON_MAJOR_PORT_DATA, PORT_MATRIX_DATA


def write_source(root):
    """A 30 km road near 73E 19N, a separate road 2,000 km east, and the odd rows the producers must survive:
    no geometry, no district code, one code in two states, hubs without coordinates or out of road reach."""
    for directory in ("roads", "administrative", "logistics_hubs", "rail", "demographic"):
        (root / directory).mkdir(parents=True)
    center = gpd.GeoSeries([Point(73., 19.)], crs=4326).to_crs(7755).iloc[0]

    def at(*offsets):
        return [Point(center.x + x, center.y + y) for x, y in offsets]
    road = at((0, 0), (10000, 0), (10000, 10000), (20000, 10000))
    far = at((2000000, 0), (2010000, 0))
    nh = gpd.GeoDataFrame(
        {"highway": ["motorway", "primary", "primary"], "nh": ["1", "2", "3"]},
        geometry=[LineString(road), LineString(far), LineString([road[0], road[3]])], crs=7755).to_crs(4326)
    nh.to_parquet(root / "roads/india_nh_network.parquet", index=False)

    unreachable = at((3000000, 0))[0]
    points = gpd.GeoSeries([road[0], road[3], far[0], unreachable, None], crs=7755).to_crs(4326)
    districts = gpd.GeoDataFrame(
        {"state": ["Maharashtra", "Assam", "Lakshadweep", "Delhi", "Delhi"], "district": ["Pune", "NE", "Island", "Nazul", "Invalid"],
         "district_code": [1., 2., 3., None, 1.]}, geometry=points, crs=4326)
    districts.to_file(root / "administrative/india_districts_lgd.geojson", driver="GeoJSON")
    states = gpd.GeoDataFrame(
        {"state": ["Maharashtra", "Assam"]},
        geometry=[LineString(road).buffer(50000), LineString(far).buffer(50000)],
        crs=7755,
    ).to_crs(4326)
    states.to_parquet(root / "administrative/india_states_lgd.parquet", index=False)
    districts.drop(columns="geometry").assign(pop_2011=[1000. * (i + 1) for i in range(5)]).to_csv(
        root / "demographic/district_population_estimates.csv", index=False)

    near, middle, east, nowhere = ({"longitude": p.x, "latitude": p.y} for p in
                                   gpd.GeoSeries([road[3], road[1], far[0], unreachable], crs=7755).to_crs(4326))
    broken = {"longitude": 73., "latitude": np.nan}
    major_keys = [column.replace("drive_hours_to_", "", 1) for column in PORT_MATRIX_DATA]
    major_places = [near] * 10 + [nowhere, broken]
    minor_keys = [column.replace("drive_hours_to_", "", 1) for column in NON_MAJOR_PORT_DATA]
    minor_places = [near] * len(minor_keys)
    port_rows = (
        [{"name": "Port of " + key.replace("_", " ") + " Port", "hub_type": "major_port", **place}
         for key, place in zip(major_keys, major_places)]
        + [{"name": "Port of " + key.replace("_", " ") + " Port", "hub_type": "minor_port", **place}
           for key, place in zip(minor_keys, minor_places)]
    )
    tables = {
        "logistics_hubs/ports.csv": port_rows,
        "rail/freight_terminals.csv": [{"name": "Terminal", **middle}, {"name": "Tie", **middle}, {"name": "Invalid", **broken}],
        "rail/railway_stations.csv": [{"station_name": "RailA", **near}, {"station_name": "RailB", **middle}],
        "rail/dfc_stations.csv": [{"station_name": "New Synthetic DFC", "corridor": "WDFC", "state": "Maharashtra", **near}],
        "logistics_hubs/icds.csv": [{"name": "IcdA", **middle}],
        "logistics_hubs/mmlps.csv": [{"name": "M1", **near}, {"name": "M2", **middle}, {"name": "NoSnap", **nowhere}, {"name": "Bad", **broken}],
        "logistics_hubs/air_cargo.csv": [{"name": "AirIsland", **east}],
        "logistics_hubs/icps.csv": [{"name": "IcpA", **near}],
        "roads/toll_plazas.csv": [{"name": "TollA", **near}],
    }
    for name, rows in tables.items():
        pd.DataFrame(rows).to_csv(root / name, index=False)
