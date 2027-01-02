"""Logistics hubs, toll plazas, railway stations and cargo terminals, for the REST API, the SDK and the MCP tools."""
from typing import Any, Iterator, Sequence

import numpy as np
import pandas as pd
from pyproj import Geod

from scripts.clean.standardize import clean_state_name
from server.models.insight_vocabulary import FACILITY_TYPES
from server.services.districts import canonical_state, contained_data_path
from server.services.exceptions import DataUnavailableError, InvalidRequestError, NotFoundError

WGS84_GEOD = Geod(ellps="WGS84")
RAIL_STATION_FIELDS = {"name": "station_name", "code": "station_code", "category": "category", "zone": "zone",
                       "division": "division", "state": "state"}
FREIGHT_TERMINAL_FIELDS = {"name": "name", "terminal_type": "terminal_type", "zone": "zone", "division": "division",
                           "state": "state", "city": "city"}
HUB_FILES = frozenset(name for kind, name in (spec["source"] for spec in FACILITY_TYPES.values()) if kind == "hub")
DFC_CORRIDORS = [
    {"corridor_name": "Western Dedicated Freight Corridor (WDFC)", "route": "Dadri (UP) to JNPT (Mumbai)", "length_km": 1506.0, "status": "Operational / Commissioning"},
    {"corridor_name": "Eastern Dedicated Freight Corridor (EDFC)", "route": "Sahnewal/Ludhiana (Punjab) to Sonnagar (Bihar)", "length_km": 1337.0, "status": "Operational"},
    {"corridor_name": "Dadri-Khurja Connecting Link", "route": "New Dadri (WDFC) to New Khurja (EDFC)", "length_km": 46.0, "status": "Operational"},
]


def geodesic_distances_km(longitude: float, latitude: float, coordinates: Sequence[Sequence[float]]) -> np.ndarray:
    """Return WGS84 geodesic distances from one point to ``[lon, lat]`` coordinates."""
    points = np.asarray(coordinates, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError("coordinates must contain [longitude, latitude] pairs")
    if len(points) == 0:
        return np.array([], dtype=float)
    _, _, distance_m = WGS84_GEOD.inv(
        np.full(len(points), longitude), np.full(len(points), latitude), points[:, 0], points[:, 1])
    return np.asarray(distance_m) / 1000.0


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Rows as dicts with blank cells as null."""
    return [{k: (None if pd.isna(v) else v) for k, v in row.items()} for row in frame.to_dict(orient="records")]


def _nearest(frame: pd.DataFrame, latitude: float, longitude: float, top_k: int) -> Iterator[tuple[pd.Series, dict, float]]:
    """(row, its coordinates, distance in km rounded to 0.1) of the closest rows, nearest first."""
    distances = geodesic_distances_km(longitude, latitude, frame[["longitude", "latitude"]].values)
    for i in np.argsort(distances)[:top_k]:
        row = frame.iloc[i]
        yield (row, {"latitude": float(row["latitude"]), "longitude": float(row["longitude"])},
               round(float(distances[i]), 1))


def _clean_val(value: Any) -> Any:
    return None if pd.isna(value) else value


def get_nearest_hubs(latitude: float, longitude: float, top_k: int, store) -> dict[str, list[dict[str, Any]]]:
    """Nearest hubs of every loaded category, toll plazas, railway stations and Gati Shakti cargo terminals.

    The two Bangladesh stations of the Maitree Express (no state) are left out.
    """
    out = {}
    for hub_name, df in store.hubs_dict.items():
        if {"latitude", "longitude"} <= set(df.columns):
            valid = df.dropna(subset=["latitude", "longitude"])
            out[hub_name] = [
                {"name": _clean_val(row.get("name")), "state": _clean_val(row.get("state")),
                 "city": _clean_val(row.get("city")),
                 "distance_straight_line_km": km, **point, "operator": _clean_val(row.get("operator"))}
                for row, point, km in _nearest(valid, latitude, longitude, top_k)]
    if store.toll_plazas_df is not None:
        valid_tolls = store.toll_plazas_df.dropna(subset=["latitude", "longitude"])
        out["toll_plazas"] = [
            {"name": _clean_val(row.get("name")), "nh_number": _clean_val(row.get("nh_number")),
             "toll_type": _clean_val(row.get("toll_type")),
             "distance_km": km, **point}
            for row, point, km in _nearest(valid_tolls, latitude, longitude, top_k)]
    for group, frame, fields in (("rail_stations", store.rail_stations_df, RAIL_STATION_FIELDS),
                                 ("freight_terminals", store.freight_terminals_df, FREIGHT_TERMINAL_FIELDS)):
        if frame is None:
            continue
        frame = frame.dropna(subset=["latitude", "longitude", "state"])
        out[group] = [
            {**{key: _clean_val(row.get(col)) for key, col in fields.items()},
             "distance_straight_line_km": km, **point}
            for row, point, km in _nearest(frame, latitude, longitude, top_k)]
    return out


def list_hubs(store, hub_type: str | None = None, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    if hub_type and hub_type not in store.hubs_dict:
        if hub_type in HUB_FILES:
            raise DataUnavailableError(f"Hub file '{hub_type}' not loaded")
        supported = ", ".join(sorted(store.hubs_dict))
        raise InvalidRequestError(f"Unknown hub_type '{hub_type}'. Supported values: {supported}")
    if state is not None:
        state = canonical_state(state)
    results = []
    for kind in ([hub_type] if hub_type else store.hubs_dict):
        df = store.hubs_dict[kind]
        if "hub_type" not in df.columns:
            df = df.assign(hub_type=kind)
        if state and "state" in df.columns:
            df = df[df.state.map(clean_state_name) == state]
        results.extend(_records(df))
    return results[:limit]


def query_rail_stations(store, search: str | None = None, zone: str | None = None,
                        category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if store.rail_stations_df is None:
        raise DataUnavailableError("Rail stations data not loaded")
    df = store.rail_stations_df
    if search:
        text = search.lower()
        matches = (df.station_name.str.lower().str.contains(text, na=False, regex=False)
                   | df.station_code.str.lower().str.contains(text, na=False, regex=False))
        if "former_station_code" in df:
            matches |= df.former_station_code.astype("string").str.lower().eq(text).fillna(False)
        df = df[matches]
    if zone:
        df = df[df.zone.str.upper() == zone.upper()]
    if category and "category" in df.columns:
        df = df[df.category.str.upper() == category.upper()]
    elif category:
        # Classifications live in a separate roster. Avoid multiplying rows.
        path = contained_data_path(store.data_dir, "rail", "station_categories.csv")
        if not path.exists():
            raise NotFoundError("Rail station categories not available")
        roster = pd.read_csv(path, dtype={"station_code": "string"})
        matched = roster.loc[roster.category.str.upper() == category.upper()].dropna(subset=["station_code"])
        categories = matched.assign(station_code=matched.station_code.str.upper()).drop_duplicates(
            "station_code").set_index("station_code").category
        df = df[df.station_code.str.upper().isin(categories.index)]
        df = df.assign(category=df.station_code.str.upper().map(categories))
    return _records(df.iloc[:limit])


def dfc_roster(store) -> dict[str, Any]:
    if store.dfc_stations_df is None:
        raise DataUnavailableError("DFC stations data not loaded")
    stations = _records(store.dfc_stations_df)
    return {"corridors": DFC_CORRIDORS, "stations_count": len(stations), "stations": stations}


def _nh_key(value: Any) -> str | None:
    """Normalize an NH reference for comparison: 'nh 48', 'NH48' and '48' all become 'NH48'."""
    if not isinstance(value, str):
        return None
    key = "".join(value.split()).upper()
    return f"NH{key}" if key[:1].isdigit() else key


def query_toll_plazas(store, state: str | None = None, nh_number: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    if store.toll_plazas_df is None:
        raise DataUnavailableError("Toll plazas data not loaded")
    df = store.toll_plazas_df
    if state is not None:
        df = df[df.state.map(clean_state_name) == canonical_state(state)]
    if nh_number:
        df = df[df.nh_number.map(_nh_key) == _nh_key(nh_number)]
    return _records(df.iloc[:limit])
