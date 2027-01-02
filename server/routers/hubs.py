"""Infrastructure and logistics hubs (logic in server/services/facilities.py)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query

from server.dependencies import DataStore, get_data_store
from server.models.schemas import HubItem, RailStationItem, TollPlazaItem
from server.services import facilities

router = APIRouter(prefix="/hubs", tags=["Infrastructure & Logistics Hubs"])


@router.get("", response_model=List[HubItem])
def list_hubs(
    hub_type: Optional[str] = Query(None, description="Filter by hub category: ports, icds, mmlps, air_cargo, icps, iw_terminals, fci_depots, industrial_nodes, industrial_estates, pm_mitra_parks, cold_chain, enam_mandis"),
    state: Optional[str] = Query(None, description="Filter by state"),
    limit: int = Query(100, ge=1, le=1000),
    store: DataStore = Depends(get_data_store),
):
    """List multi-modal logistics hubs across India with filtering."""
    return facilities.list_hubs(store, hub_type, state, limit)


@router.get("/nearest")
def get_nearest_hubs(
    latitude: float = Query(..., ge=-90, le=90, description="Latitude of query location"),
    longitude: float = Query(..., ge=-180, le=180, description="Longitude of query location"),
    top_k: int = Query(3, ge=1, le=10, description="Number of nearest facilities per category"),
    store: DataStore = Depends(get_data_store),
):
    """Find the nearest logistics hubs (every loaded hub category, e.g. Ports, ICDs, MMLPs), toll plazas,
    railway stations (Indian Railways; the two Bangladesh stations of the Maitree Express are left out) and
    Gati Shakti cargo terminals to any coordinate."""
    return facilities.get_nearest_hubs(latitude, longitude, top_k, store)


@router.get("/rail/stations", response_model=List[RailStationItem])
def query_rail_stations(
    search: Optional[str] = Query(None, description="Station name, current code or exact former code"),
    zone: Optional[str] = Query(None, description="Railway zone, e.g. 'CR', 'WR', 'NR'"),
    category: Optional[str] = Query(None, description="NSG category, e.g. 'NSG1', 'NSG2'"),
    limit: int = Query(50, ge=1, le=500),
    store: DataStore = Depends(get_data_store),
):
    """Query the railway station register with classifications and coordinates."""
    return facilities.query_rail_stations(store, search, zone, category, limit)


@router.get("/rail/dfc")
def get_dfc_roster(store: DataStore = Depends(get_data_store)):
    """Get Dedicated Freight Corridor alignments and the sample of 54 locations, including pending points."""
    return facilities.dfc_roster(store)


@router.get("/roads/toll-plazas", response_model=List[TollPlazaItem])
def query_toll_plazas(
    state: Optional[str] = Query(None, description="Filter by state"),
    nh_number: Optional[str] = Query(None, description="Filter by NH number, e.g. 'NH48'"),
    limit: int = Query(50, ge=1, le=500),
    store: DataStore = Depends(get_data_store),
):
    """Query 1,585 clustered National Toll Plazas and FASTag points."""
    return facilities.query_toll_plazas(store, state, nh_number, limit)
