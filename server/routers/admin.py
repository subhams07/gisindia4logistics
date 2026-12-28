"""States, districts, scorecards and villages (logic in server/services/districts.py)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse

from server.dependencies import DataStore, get_data_store
from server.models.schemas import DistrictScorecard, DistrictSummary, StateSummary, VillageItem
from server.services import districts

router = APIRouter(prefix="/admin", tags=["Administrative & Demographics"])


@router.get("/states", response_model=List[StateSummary])
def list_states(store: DataStore = Depends(get_data_store)):
    """List all 36 Indian States/UTs with LGD code, district count, and village counts."""
    return districts.list_states(store)


@router.get("/districts", response_model=List[DistrictSummary])
def list_districts(
    state: Optional[str] = Query(None, description="Filter by state name"),
    search: Optional[str] = Query(None, description="Search by district name prefix/substring"),
    store: DataStore = Depends(get_data_store),
):
    """List all 780 current LGD districts with population estimates."""
    return districts.list_districts(store, state, search)


@router.get("/districts/{code_or_name}", response_model=DistrictScorecard)
def get_district_scorecard(code_or_name: str, state: str | None = None,
                           store: DataStore = Depends(get_data_store)):
    """Get a comprehensive logistics and accessibility scorecard for a specific district."""
    return districts.get_district_scorecard(code_or_name, store, state)


@router.get("/villages", response_model=List[VillageItem])
def query_villages(
    state: str = Query(..., description="State name, e.g. 'Haryana' or 'Sikkim'"),
    district: Optional[str] = Query(None, description="District name"),
    limit: int = Query(50, ge=1, le=500, description="Max records to return"),
    offset: int = Query(0, ge=0, description="Offset for pagination"),
    store: DataStore = Depends(get_data_store),
):
    """Query settlement and village accessibility tables with pagination."""
    return districts.query_villages(store, state, district, limit, offset)


@router.get("/villages/geojson")
def get_villages_geojson(
    state: str = Query(..., description="State name, e.g. 'Haryana', 'Maharashtra'"),
    district: str = Query(..., description="District name, e.g. 'Ambala', 'Pune'"),
    store: DataStore = Depends(get_data_store),
):
    """Get GeoJSON FeatureCollection of all village polygons/points in a district with pre-joined accessibility metrics."""
    return districts.district_villages(state, district, store=store)[1].__geo_interface__


@router.get("/villages/map.html")
def get_villages_interactive_map(
    state: str = Query(..., description="State name, e.g. 'Haryana', 'Maharashtra'"),
    district: str = Query(..., description="District name, e.g. 'Ambala', 'Pune'"),
    metric: str = Query("dist_rail_station_km", description="Metric to visualize: dist_rail_station_km, dist_nh_km, dist_icd_km, dist_freight_terminal_km, dist_port_km, dist_air_cargo_km, dist_mmlp_km, dist_toll_plaza_km"),
    store: DataStore = Depends(get_data_store),
):
    """Renders a standalone, responsive Leaflet.js interactive choropleth map directly in the browser."""
    return HTMLResponse(content=districts.village_map_html(state, district, metric, store=store))
