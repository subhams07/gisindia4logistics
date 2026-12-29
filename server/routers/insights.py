"""REST API endpoints over server/services/logistics_insights.py (parity with MCP analysis tools)."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from server.dependencies import DataStore, get_data_store
from server.models.insight_vocabulary import (
    FACILITY_TYPES, PLACE_TYPES, VILLAGE_FACILITIES, metric_registry,
)
from server.models.phase1 import DistrictComparisonRequest, LocationReference, VehicleType
from server.models.schemas import CatchmentMapRequest, RouteMapRequest
from server.services import logistics_insights as insights
from server.services.exceptions import DataUnavailableError, GISIndia4LogisticsError, InvalidRequestError

router = APIRouter(tags=["Logistics Insights & Spatial Analytics"])


class RouteTollPlazasRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: LocationReference
    destination: LocationReference
    vehicle_type: VehicleType = VehicleType.MAV_20T
    buffer_m: float = Field(200.0, ge=25.0, le=500.0, allow_inf_nan=False)


class DistanceMatrixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origins: List[LocationReference] = Field(..., min_length=1, max_length=10)
    destinations: List[LocationReference] = Field(..., min_length=1, max_length=10)
    vehicle_type: VehicleType = VehicleType.MAV_20T


@router.get("/places/search")
def search_places(
    query: Optional[str] = Query(None, max_length=200, description="Name, alias, former 2011 name or code"),
    place_type: str = Query("any", description=f"One of: {', '.join(PLACE_TYPES)}"),
    state: Optional[str] = Query(None, max_length=200, description="State/UT filter (required for villages)"),
    limit: int = Query(10, ge=1, le=50),
    store: DataStore = Depends(get_data_store),
):
    """Search states, districts, sub-districts, villages, industrial estates, hubs, stations and toll plazas."""
    return insights.search_places(store, query=query, place_type=place_type, state=state, limit=limit)


@router.get("/places/locate")
def locate_point(
    latitude: float = Query(..., ge=-90.0, le=90.0),
    longitude: float = Query(..., ge=-180.0, le=180.0),
    store: DataStore = Depends(get_data_store),
):
    """Reverse-geocode a WGS84 point onto Survey of India state, district (LGD), sub-district and nearest village."""
    return insights.locate_point(store, latitude=latitude, longitude=longitude)


@router.get("/insights/metrics")
def list_metrics():
    """List all registered district logistics metrics and their units, directions and sources."""
    reg = metric_registry()
    return {"count": len(reg), "metrics": list(reg.values())}


@router.get("/insights/facilities")
def list_facilities(
    facility_type: str = Query(..., description=f"One of: {', '.join(FACILITY_TYPES)}"),
    state: Optional[str] = Query(None, max_length=200),
    query: Optional[str] = Query(None, max_length=200),
    category: Optional[str] = Query(None, max_length=200),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0, le=100000),
    store: DataStore = Depends(get_data_store),
):
    """List facilities of one type with state, text, and category/NH filtering and pagination."""
    return insights.list_facilities(
        store, facility_type=facility_type, state=state, query=query, category=category, limit=limit, offset=offset
    )


@router.get("/insights/states/{state}")
def get_state_profile(state: str, store: DataStore = Depends(get_data_store)):
    """State/UT logistics profile: demographics, facility counts, village access, and best/worst districts."""
    return insights.state_profile(store, state=state)


@router.get("/insights/districts/rank")
def rank_districts(
    metric: str = Query(..., description="Registered metric key (see GET /api/v1/insights/metrics)"),
    state: Optional[str] = Query(None, max_length=200),
    order: str = Query("best", pattern="^(best|worst)$"),
    limit: int = Query(10, ge=1, le=100),
    store: DataStore = Depends(get_data_store),
):
    """Rank districts nationally or within a state by a registered metric."""
    return insights.rank_districts(store, metric=metric, state=state, order=order, limit=limit)


@router.post("/insights/districts/compare")
def compare_districts(req: DistrictComparisonRequest, store: DataStore = Depends(get_data_store)):
    """Score and rank 2-50 districts across registered metrics with optional custom weights."""
    return insights.compare_districts(store, req.model_dump(mode="python"))


@router.get("/insights/districts/{district}/ports")
def get_port_options(
    district: str,
    state: Optional[str] = Query(None, max_length=200),
    store: DataStore = Depends(get_data_store),
):
    """Port drive times, hinterland contestability, and intermodal freight split for a district."""
    return insights.port_options(store, district=district, state=state)


@router.get("/insights/catchment")
def get_facility_catchment(
    facility: str = Query(..., max_length=200),
    max_hours: float = Query(..., gt=0.0, le=48.0),
    facility_type: str = Query("port", pattern="^(port|mmlp)$"),
    limit: int = Query(50, ge=1, le=200),
    store: DataStore = Depends(get_data_store),
):
    """Districts and population within a drive time of a port or MMLP."""
    return insights.facility_catchment(
        store, facility=facility, max_hours=max_hours, facility_type=facility_type, limit=limit
    )


@router.get("/insights/villages/underserved")
def find_underserved_villages(
    state: str = Query(..., max_length=200),
    district: str = Query(..., max_length=200),
    facility: str = Query("rail_station", description=f"One of: {', '.join(VILLAGE_FACILITIES)}"),
    min_distance_km: float = Query(25.0, gt=0.0, le=2000.0),
    limit: int = Query(20, ge=1, le=100),
    store: DataStore = Depends(get_data_store),
):
    """Find villages in a district farthest from a facility type (geodesic straight-line)."""
    return insights.underserved_villages(
        store, state=state, district=district, facility=facility, min_distance_km=min_distance_km, limit=limit
    )


@router.post("/route/toll-plazas")
def route_toll_plazas(req: RouteTollPlazasRequest, store: DataStore = Depends(get_data_store)):
    """Highway route plus OpenStreetMap toll plazas within buffer_m along the route (modelled tariffs)."""
    return insights.route_toll_plazas(
        store,
        origin=req.origin.model_dump(mode="python"),
        destination=req.destination.model_dump(mode="python"),
        vehicle_type=req.vehicle_type.value,
        buffer_m=req.buffer_m,
    )


@router.post("/route/distance-matrix")
def distance_matrix(req: DistanceMatrixRequest, store: DataStore = Depends(get_data_store)):
    """Origin-destination drive time and road distance matrix (up to 10x10, max 50 pairs)."""
    return insights.distance_matrix(
        store,
        origins=[o.model_dump(mode="python") for o in req.origins],
        destinations=[d.model_dump(mode="python") for d in req.destinations],
        vehicle_type=req.vehicle_type.value,
    )


@router.get("/insights/districts/map.png")
def plot_district_map_png(
    metric: str = Query(..., description="Registered metric key"),
    state: Optional[str] = Query(None, max_length=200),
    store: DataStore = Depends(get_data_store),
):
    """Render a PNG choropleth map of a district metric for a state or all India."""
    import tempfile
    from pathlib import Path
    from scripts.analyze.plot_districts import render_district_map

    with tempfile.TemporaryDirectory(prefix="gis4l-distmap-") as tmp:
        result = render_district_map(store, metric=metric, state=state, output_dir=Path(tmp))
        png_bytes = Path(result["png_map_path"]).read_bytes()
    return Response(content=png_bytes, media_type="image/png")


@router.post("/insights/maps/route")
def plot_route_map_png(req: RouteMapRequest, store: DataStore = Depends(get_data_store)):
    """Render a static PNG highway route map with optional OSM toll plaza and DFC overlays."""
    import tempfile
    from pathlib import Path
    from scripts.analyze.plot_logistics_maps import render_route_map

    with tempfile.TemporaryDirectory(prefix="gis4l-routemap-") as tmp:
        try:
            result = render_route_map(
                store,
                origin=req.origin.model_dump(mode="python"),
                destination=req.destination.model_dump(mode="python"),
                include_tolls=req.include_tolls,
                include_dfc=req.include_dfc,
                output_dir=Path(tmp),
            )
        except GISIndia4LogisticsError:
            raise
        except FileNotFoundError:
            raise DataUnavailableError("Required map boundary layer is unavailable.") from None
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from None
        png_bytes = Path(result["output_path"]).read_bytes()
    return Response(content=png_bytes, media_type="image/png")


@router.post("/insights/maps/catchment")
def plot_catchment_map_png(req: CatchmentMapRequest, store: DataStore = Depends(get_data_store)):
    """Render a PNG drive-time isochrone map (port/MMLP) or live Huff port hinterland catchment map."""
    import tempfile
    from pathlib import Path
    from scripts.analyze.plot_logistics_maps import render_isochrone_map, render_port_catchment_map
    from server.services.freight import resolve_port_capacity_aliases

    with tempfile.TemporaryDirectory(prefix="gis4l-catchmap-") as tmp:
        try:
            if req.mode == "isochrone":
                result = render_isochrone_map(
                    store,
                    hub_name=req.hub_name or "",
                    hub_kind=req.hub_kind,
                    output_dir=Path(tmp),
                )
            else:
                capacities = resolve_port_capacity_aliases(req.custom_port_capacities)
                result = render_port_catchment_map(
                    store,
                    scope=req.scope,
                    alpha=req.alpha,
                    beta=req.beta,
                    custom_port_capacities=capacities,
                    state=req.state,
                    output_dir=Path(tmp),
                )
        except GISIndia4LogisticsError:
            raise
        except FileNotFoundError:
            raise DataUnavailableError("Required catchment or boundary layer is unavailable.") from None
        except ValueError as exc:
            raise InvalidRequestError(str(exc)) from None
        png_bytes = Path(result["output_path"]).read_bytes()
    return Response(content=png_bytes, media_type="image/png")


@router.get("/insights/datasets")
def get_dataset_info(
    query: Optional[str] = Query(None, max_length=200),
    category: Optional[str] = Query(None, max_length=200),
    limit: int = Query(20, ge=1, le=50),
    store: DataStore = Depends(get_data_store),
):
    """Query catalog.yaml entries (source, licence, vintage, quality status)."""
    return insights.dataset_info(store, query=query, category=category, limit=limit)
