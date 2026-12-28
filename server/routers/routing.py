"""Highway routing and precomputed isochrones."""
from functools import lru_cache
from fastapi import APIRouter, Depends, Request
import geopandas as gpd

from server.dependencies import DataStore, get_data_store
from server.models.phase1 import HighwayRoutePlanRequest, HighwayRouteResult
from server.services import routing_facade
from server.services.exceptions import NotFoundError
from server.services.serialization import serialize_result

router = APIRouter(prefix="/route", tags=["Highway Routing & Isochrones"])


def capture_request_store(request: Request, store: DataStore = Depends(get_data_store)):
    """Capture the dependency-resolved store, including caller overrides."""
    request.state.gis_store = store
    return store


@router.post("/highway", response_model=HighwayRouteResult)
def plan_highway_route(req: HighwayRoutePlanRequest, request: Request,
                       store: DataStore = Depends(capture_request_store)):
    """Highway route between coordinates, districts or hubs: distance, drive time, toll estimate, quality.

    A strategic model on the National Highway network, not navigation; tolls are modelled, not tariffs."""
    result = serialize_result(routing_facade.plan_highway_route(req, store))
    request.state.gis_metadata = result.get("metadata")
    return result


@lru_cache(maxsize=8)
def _read_isochrones_cached(path_str: str, mtime_ns: int):
    return serialize_result(gpd.read_file(path_str).__geo_interface__, missing_nan=True)


def _isochrones(store: DataStore, filename: str, label: str):
    path = store.data_dir / "analysis" / filename
    if not path.exists():
        raise NotFoundError(f"{label} isochrones not generated")
    return _read_isochrones_cached(str(path), path.stat().st_mtime_ns)


@router.get("/isochrones/ports")
def get_port_isochrones(store: DataStore = Depends(get_data_store)):
    """Read approximate highway catchments (4/8/12/24h), not navigation polygons."""
    return _isochrones(store, "major_ports_isochrones.geojson", "Port")


@router.get("/isochrones/mmlps")
def get_mmlp_isochrones(store: DataStore = Depends(get_data_store)):
    """Read approximate MMLP highway catchments (4/8/12h), including null geometries."""
    return _isochrones(store, "mmlp_isochrones.geojson", "MMLP")
