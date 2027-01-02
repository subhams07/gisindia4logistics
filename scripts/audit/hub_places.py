"""Facilities that stand far from the place their own row names.

A point can lie in the right state and still be wrong. Until January 2027 the border post at Attari stood 55 km from Attari,
because one digit of its latitude was mistyped, and the tables named it as the nearest border post of 137 districts.

The places in ``name`` and ``city`` are looked up among the villages and towns of the Survey of India layer and the stations of
the same state. Words in brackets after a town ("Bogibeel (Dibrugarh)") are its district and only count where nothing else is
found. A name found nowhere cannot by itself establish a distance. For a reviewed site the
reference is the recorded facility point, since an airport can be well outside its city.
"""
from __future__ import annotations

import pathlib
import re

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Geod
from shapely.geometry import Point
from shapely.ops import nearest_points

from scripts.analyze.village_access_io import read_village_access
from scripts.clean.standardize import REPO_ROOT

LIMIT_KM = 10.0
# Facilities whose point is kept although the only place of that name is another one: the point that was looked at, and why.
# A point that moves away from it has to be looked at again.
OTHER_PLACE = {
    "ICD-022": (21.11, 72.88, "the point is by the industrial estate at Sachin, in the south of Surat, 11 km from the station"),
    "ICD-025": (26.78, 75.85, "Sitapura is in the south of Jaipur, 17 km from the station"),
    "FCI-006": (30.9253, 74.607, "Ferozepur is FIROZPUR on the map; the village Ferozepur is in Ludhiana district"),
    "IWT-017": (26.62, 93.71, "no Panbari is mapped on this bank of the Brahmaputra; the point is unverified"),
    "IWT-019": (10.2, 76.2, "the terminal is at Kottapuram near Kodungallur, not at the village Kottapuram in the north of the district"),
    "IWT-040": (24.7833, 93.0, "Lakhipur in Cachar is not among the towns of the layer; the one found is in Golaghat"),
}
GEOD = Geod(ellps="WGS84")
KIND = re.compile(r"\b(?:icd|cfs|icp|mmlp|gct|fci|fsd|depot|terminals?|district|taluk|port|new|hub|integrated|check|post|ro|gidc|multi|modal|intermodal|container)\b")
TOWN = re.compile(r"\s*\([a-z ]+\)\s*$|\s+(?:municipal corporation|nagar panchayat|nagar palika|np|npp|ct)\s*$")
STATION = re.compile(r"\s+(?:junction|jn|road|town|city|cantt|central|terminus)$")


def words(text: object) -> str:
    return " ".join(re.findall(r"[a-z]+", str(text).casefold()))


def _names(text: str) -> set[str]:
    parts = (" ".join(KIND.sub(" ", words(part)).split()) for part in re.split(r"[/,()–-]", text))
    return {name for name in parts if len(name) >= 4}


def named_places(name: str, city: object) -> tuple[set[str], set[str]]:
    """The places a row names, and the districts in brackets after its town."""
    city = city if isinstance(city, str) else ""
    return _names(name) | _names(re.sub(r"\(.*?\)", " ", city)), _names(" / ".join(re.findall(r"\((.*?)\)", city)))


def _places(source_root: pathlib.Path, state: str, stations: pd.DataFrame) -> pd.DataFrame:
    path = source_root / "analysis" / f"{state.lower().replace(' ', '_')}_village_access.csv"
    villages = read_village_access(path, usecols=["village", "latitude", "longitude"]).dropna()
    here = stations[stations["state"] == state]
    # Keep both Lar Road and Lar. Normalise Jn on both sides so Andal Jn
    # can be compared with Andal Junction without dropping the suffix.
    keys = here["station_name"].map(words).str.replace(r"\s+jn$", " junction", regex=True)
    return pd.concat([villages.assign(key=villages["village"].str.casefold().str.replace(TOWN, "", regex=True).map(words)),
                      here.assign(key=keys), here.assign(key=keys.str.replace(STATION, "", regex=True))], ignore_index=True)


def distances(rows: pd.DataFrame, source_root: pathlib.Path) -> pd.Series:
    """km from each facility to the nearest place of a name in its row; missing where the state has no place of such a name."""
    districts = gpd.read_parquet(source_root / "administrative" / "india_districts_lgd.parquet", columns=["state", "district", "geometry"])
    districts["key"] = districts["district"].map(words)
    stations = pd.read_csv(source_root / "rail" / "railway_stations.csv",
                           usecols=["station_name", "station_code", "state", "latitude", "longitude"]).dropna()
    # SNL is Sanehwal in the map and Sahnewal Jn in the category roster.
    roster = pd.read_csv(source_root / "rail" / "station_categories.csv", usecols=["state", "station_code", "station_name"])
    aliases = stations.drop(columns="station_name").merge(roster, on=["state", "station_code"])
    stations = pd.concat([stations, aliases.dropna()], ignore_index=True)
    out = pd.Series(np.nan, index=rows.index, dtype="float64")
    for state, here in rows.groupby("state"):
        places = _places(source_root, state, stations)
        for row in here.itertuples():
            own, around = named_places(row.name, row.city)
            own = {re.sub(r"\s+jn$", " junction", key) for key in own}
            near = places[places["key"].isin(own)]
            if len(near):
                x, y = np.full(len(near), row.longitude), np.full(len(near), row.latitude)
                out[row.Index] = GEOD.inv(x, y, near["longitude"].to_numpy(float), near["latitude"].to_numpy(float))[2].min() / 1000
                continue
            areas = districts[(districts["state"] == state) & districts["key"].isin(own | around)]
            if len(areas):
                point = Point(row.longitude, row.latitude)
                closest = (nearest_points(area, point)[0] for area in areas.geometry)
                out[row.Index] = min(GEOD.inv(point.x, point.y, p.x, p.y)[2] for p in closest) / 1000
    return out


def misplaced(rows: pd.DataFrame, source_root: pathlib.Path) -> list[str]:
    return compare(rows, source_root)[0]


def compare(rows: pd.DataFrame, source_root: pathlib.Path) -> tuple[list[str], list[str]]:
    """Check a site against its reviewed point, and other facilities against the places they name.
    The second list names the facilities that nothing could be compared with."""
    review = pd.read_csv(REPO_ROOT / "docs/review/hub_site_check.csv")
    sites = review[review.result == "site"].set_index("hub_code")
    if not sites.index.is_unique:
        return ["duplicate hub code in the site review"], []
    checked = rows["hub_code"].isin(sites.index) | rows["coord_precision"].eq("site").fillna(False)
    problems = []
    for row in rows[checked].itertuples():
        if row.hub_code not in sites.index:
            problems.append(f"{row.name}: no site check")
            continue
        site = sites.loc[row.hub_code]
        if row.name != site["name"] or pd.isna(row.coord_precision) or row.coord_precision != "site":
            problems.append(f"{row.name}: site identity or precision changed")
        elif (pd.isna(row.latitude) or pd.isna(row.longitude)
              or (row.latitude, row.longitude) != (site.checked_latitude, site.checked_longitude)):
            problems.append(f"{row.name}: coordinates differ from the site check")
    far, unmatched = _far_from_place(rows[~checked].dropna(subset=["latitude", "longitude"]), source_root)
    return problems + far, unmatched


def _far_from_place(rows: pd.DataFrame, source_root: pathlib.Path) -> tuple[list[str], list[str]]:
    if rows.empty:
        return [], []
    listed = rows["hub_code"].isin(OTHER_PLACE)
    moved = [f"{row.name}: moved {km:.1f} km from the point its exception is for" for row in rows[listed].itertuples()
             if (km := GEOD.inv(row.longitude, row.latitude, *OTHER_PLACE[row.hub_code][1::-1])[2] / 1000) > 0.1]
    rows = rows[~listed]
    far = distances(rows, source_root)
    return (moved + [f"{rows.at[i, 'name']}: {km:.1f} km" for i, km in far[far > LIMIT_KM].sort_values(ascending=False).items()],
            rows.loc[far.isna(), "name"].tolist())


def corridor_problems(stations: pd.DataFrame, source_root: pathlib.Path) -> list[str]:
    """A DFC point must be in its own district, including at inland state borders."""
    rows = stations.rename(columns={"station_name": "name", "station_code": "hub_code"}).assign(city="")
    have = rows.dropna(subset=["latitude", "longitude"])
    polygons = gpd.read_parquet(source_root / "administrative" / "india_districts_lgd.parquet",
                                columns=["state", "district", "geometry"])
    shapes = {(r.state, words(r.district)): r.geometry for r in polygons.itertuples()}
    bad = []
    for row in have.itertuples():
        area = shapes.get((row.state, words(row.district)))
        if area is None or not area.covers(Point(row.longitude, row.latitude)):
            bad.append(f"{row.name}: outside {row.district}, {row.state}")
    return bad + _far_from_place(have, source_root)[0]
