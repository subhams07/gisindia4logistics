"""
server/routers/hubs.py
Infrastructure and Logistics Hubs endpoints.
"""

from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pyproj import Geod

from server.dependencies import DataStore, get_data_store
from server.models.schemas import HubItem, RailStationItem, TollPlazaItem
from scripts.clean.standardize import clean_state_name
from server.routers.admin import canonical_state, contained_data_path

router = APIRouter(prefix="/hubs", tags=["Infrastructure & Logistics Hubs"])
WGS84_GEOD = Geod(ellps="WGS84")


def geodesic_distances_km(longitude: float, latitude: float, coordinates: Sequence[Sequence[float]]) -> np.ndarray:
    """Return WGS84 geodesic distances from one point to ``[lon, lat]`` coordinates."""
    points = np.asarray(coordinates, dtype=float)
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError("coordinates must contain [longitude, latitude] pairs")
    if len(points) == 0:
        return np.array([], dtype=float)
    _, _, distance_m = WGS84_GEOD.inv(
        np.full(len(points), longitude),
        np.full(len(points), latitude),
        points[:, 0],
        points[:, 1],
    )
    return np.asarray(distance_m) / 1000.0


@router.get("", response_model=List[HubItem])
def list_hubs(
    hub_type: Optional[str] = Query(None, description="Filter by hub category: ports, icds, mmlps, air_cargo, icps, iw_terminals, fci_depots, industrial_nodes, pm_mitra_parks, cold_chain, enam_mandis"),
    state: Optional[str] = Query(None, description="Filter by state"),
    limit: int = Query(100, ge=1, le=1000),
    store: DataStore = Depends(get_data_store)
):
    """List multi-modal logistics hubs across India with filtering."""
    results = []
    
    if hub_type and hub_type not in store.hubs_dict:
        supported = ", ".join(sorted(store.hubs_dict))
        raise HTTPException(status_code=422, detail=f"Unknown hub_type '{hub_type}'. Supported values: {supported}")
    if state is not None:
        state = canonical_state(state)
    types_to_scan = [hub_type] if hub_type else store.hubs_dict.keys()
    
    for k in types_to_scan:
        df = store.hubs_dict[k].copy()
        if "hub_type" not in df.columns:
            df["hub_type"] = k
        if state and "state" in df.columns:
            df = df[df.state.map(clean_state_name) == state]
        # blank optional cells (e.g. unlocode for non-major ports) are NaN: return null
        results.extend(sanitize_records(df.to_dict(orient="records")))

    return results[:limit]


@router.get("/nearest")
def get_nearest_hubs(
    latitude: float = Query(..., ge=-90, le=90, description="Latitude of query location"),
    longitude: float = Query(..., ge=-180, le=180, description="Longitude of query location"),
    top_k: int = Query(3, ge=1, le=10, description="Number of nearest facilities per category"),
    store: DataStore = Depends(get_data_store)
):
    """Find the nearest logistics hubs (every loaded hub category, e.g. Ports, ICDs, MMLPs), toll plazas,
    railway stations (Indian Railways; the two Bangladesh stations of the Maitree Express are left out) and
    Gati Shakti cargo terminals to any coordinate."""
    out = {}

    # 1. Hubs search
    for hub_name, df in store.hubs_dict.items():
        if "latitude" in df.columns and "longitude" in df.columns:
            coords = df[["longitude", "latitude"]].values
            dists_km = geodesic_distances_km(longitude, latitude, coords)
            idx_sorted = np.argsort(dists_km)[:top_k]
            
            items = []
            for idx in idx_sorted:
                row = df.iloc[idx]
                items.append({
                    "name": row.get("name"),
                    "state": row.get("state"),
                    "city": row.get("city"),
                    "distance_straight_line_km": round(float(dists_km[idx]), 1),
                    "latitude": float(row.get("latitude")),
                    "longitude": float(row.get("longitude")),
                    "operator": row.get("operator", None)
                })
            out[hub_name] = items

    # 2. Nearest Toll Plazas
    if store.toll_plazas_df is not None:
        t_df = store.toll_plazas_df
        t_coords = t_df[["longitude", "latitude"]].values
        dists_km = geodesic_distances_km(longitude, latitude, t_coords)
        t_sorted = np.argsort(dists_km)[:top_k]
        toll_items = []
        for idx in t_sorted:
            r = t_df.iloc[idx]
            toll_items.append({
                "name": r.get("name"),
                "nh_number": r.get("nh_number"),
                "toll_type": r.get("toll_type"),
                "distance_km": round(float(dists_km[idx]), 1),
                "latitude": float(r.get("latitude")),
                "longitude": float(r.get("longitude"))
            })
        out["toll_plazas"] = toll_items

    # 3. Railway stations and Gati Shakti cargo terminals
    point_groups = (
        ("rail_stations", store.rail_stations_df,
         {"name": "station_name", "code": "station_code", "category": "category", "zone": "zone",
          "division": "division", "state": "state"}),
        ("freight_terminals", store.freight_terminals_df,
         {"name": "name", "terminal_type": "terminal_type", "zone": "zone", "division": "division",
          "state": "state", "city": "city"}),
    )
    for group, frame, columns in point_groups:
        if frame is None:
            continue
        frame = frame.dropna(subset=["latitude", "longitude"])
        frame = frame[frame["state"].notna()]  # stations outside India (DSN, DHCA) carry no state
        dists_km = geodesic_distances_km(longitude, latitude, frame[["longitude", "latitude"]].values)
        items = []
        for idx in np.argsort(dists_km)[:top_k]:
            row = frame.iloc[idx]
            item = {key: (None if pd.isna(row.get(col)) else row.get(col)) for key, col in columns.items()}
            item.update(distance_straight_line_km=round(float(dists_km[idx]), 1),
                        latitude=float(row["latitude"]), longitude=float(row["longitude"]))
            items.append(item)
        out[group] = items

    return out


def sanitize_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    clean = []
    for r in records:
        clean.append({k: (None if pd.isna(v) else v) for k, v in r.items()})
    return clean


@router.get("/rail/stations", response_model=List[RailStationItem])
def query_rail_stations(
    search: Optional[str] = Query(None, description="Station name or code search"),
    zone: Optional[str] = Query(None, description="Railway zone, e.g. 'CR', 'WR', 'NR'"),
    category: Optional[str] = Query(None, description="NSG category, e.g. 'NSG1', 'NSG2'"),
    limit: int = Query(50, ge=1, le=500),
    store: DataStore = Depends(get_data_store)
):
    """Query 8,697 Indian Railways stations with NSG classification and coordinates."""
    if store.rail_stations_df is None:
        raise HTTPException(status_code=503, detail="Rail stations data not loaded")

    df = store.rail_stations_df.copy()
    if search:
        df = df[
            df.station_name.str.lower().str.contains(search.lower(), na=False, regex=False) |
            df.station_code.str.lower().str.contains(search.lower(), na=False, regex=False)
        ]
    if zone:
        df = df[df.zone.str.upper() == zone.upper()]
    if category:
        if "category" in df.columns:
            df = df[df.category.str.upper() == category.upper()]
        else:
            # Classifications live in a separate roster. Avoid multiplying rows.
            path = contained_data_path(store.data_dir, "rail", "station_categories.csv")
            if not path.exists():
                raise HTTPException(status_code=404, detail="Rail station categories not available")
            roster = pd.read_csv(path, dtype={"station_code": "string"})
            matched = roster.loc[roster.category.str.upper() == category.upper()].dropna(subset=["station_code"])
            categories = matched.assign(station_code=matched.station_code.str.upper()).drop_duplicates("station_code").set_index("station_code").category
            df = df[df.station_code.str.upper().isin(categories.index)]
            df["category"] = df.station_code.str.upper().map(categories)

    raw_records = df.iloc[:limit].to_dict(orient="records")
    return sanitize_records(raw_records)


@router.get("/rail/dfc")
def get_dfc_roster(store: DataStore = Depends(get_data_store)):
    """Get roster of Dedicated Freight Corridor alignments and 54 junction stations."""
    if store.dfc_stations_df is not None:
        stations = sanitize_records(store.dfc_stations_df.to_dict(orient="records"))
    else:
        stations = []
    return {
        "corridors": [
            {"corridor_name": "Western Dedicated Freight Corridor (WDFC)", "route": "Dadri (UP) to JNPT (Mumbai)", "length_km": 1506.0, "status": "Operational / Commissioning"},
            {"corridor_name": "Eastern Dedicated Freight Corridor (EDFC)", "route": "Sahnewal/Ludhiana (Punjab) to Sonnagar (Bihar)", "length_km": 1337.0, "status": "Operational"},
            {"corridor_name": "Dadri-Khurja Connecting Link", "route": "New Dadri (WDFC) to New Khurja (EDFC)", "length_km": 46.0, "status": "Operational"}
        ],
        "stations_count": len(stations),
        "stations": stations
    }


def _nh_key(value: Any) -> Optional[str]:
    """Normalize an NH reference for comparison: 'nh 48', 'NH48' and '48' all become 'NH48'."""
    if not isinstance(value, str):
        return None
    key = "".join(value.split()).upper()
    return f"NH{key}" if key[:1].isdigit() else key


@router.get("/roads/toll-plazas", response_model=List[TollPlazaItem])
def query_toll_plazas(
    state: Optional[str] = Query(None, description="Filter by state"),
    nh_number: Optional[str] = Query(None, description="Filter by NH number, e.g. 'NH48'"),
    limit: int = Query(50, ge=1, le=500),
    store: DataStore = Depends(get_data_store)
):
    """Query 1,536 clustered National Toll Plazas and FASTag points."""
    if store.toll_plazas_df is None:
        raise HTTPException(status_code=503, detail="Toll plazas data not loaded")

    df = store.toll_plazas_df.copy()
    if state is not None:
        df = df[df.state.map(clean_state_name) == canonical_state(state)]
    if nh_number:
        df = df[df.nh_number.map(_nh_key) == _nh_key(nh_number)]

    raw_records = df.iloc[:limit].to_dict(orient="records")
    return sanitize_records(raw_records)
