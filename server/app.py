"""
server/app.py
Main FastAPI application entrypoint for GIS4Logistics API Server.
"""

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from server.config import settings
from server.dependencies import DataStore
from server.error_handlers import install_error_handlers, safe_error_response
from server.routers.admin import router as admin_router
from server.routers.atlas import router as atlas_router
from server.routers.hubs import router as hubs_router
from server.routers.insights import router as insights_router
from server.routers.planning import router as planning_router
from server.routers.routing import router as routing_router, capture_request_store
from server.routers.simulation import router as simulation_router
from server.routers import mcp_http
from server.services.metadata_service import MetadataService
from server.services import routing_facade


@asynccontextmanager
async def lifespan(app: FastAPI):
    # MCP-over-HTTP settings are read at startup; a hosted deployment that
    # requires auth but has no key configured refuses to start.
    mcp_http.configure(app, mcp_http.load_mcp_http_config())
    # Data requests initialize the store; liveness and docs remain data-lazy,
    # unless GIS4LOGISTICS_WARM_START asks for data and the highway graph now
    # (a hosted server should be warm before it takes traffic).
    if mcp_http.env_flag("GIS4LOGISTICS_WARM_START"):
        store = DataStore.get_instance()
        store.ensure_highway_graph()
    yield


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description=settings.DESCRIPTION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc"
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
    allow_methods=["*"],
    allow_headers=["*"],
)


# /favicon.ico stays reachable: Claude shows a custom connector with its server's favicon.
MCP_ONLY_PATHS = frozenset({"/mcp", "/health/live", "/health/ready", "/favicon.ico"})
FAVICON = Path(__file__).resolve().parent / "static" / "favicon.ico"


@app.middleware("http")
async def mcp_only_middleware(request, call_next):
    # GIS4LOGISTICS_MCP_ONLY: a private hosted MCP server exposes only /mcp and
    # the health checks, not the REST API or its docs.
    config = getattr(request.app.state, "mcp_http_config", None)
    if config is not None and config.mcp_only and request.url.path.rstrip("/") not in MCP_ONLY_PATHS:
        return JSONResponse(status_code=404, content={"detail": {
            "status": 404, "code": "not_found", "message": "Not found."}})
    return await call_next(request)


@app.middleware("http")
async def add_version_headers_middleware(request, call_next):
    try:
        response = await call_next(request)
    except Exception as exc:
        # Generic failures are never client errors, even ordinary ValueError.
        response = safe_error_response(exc)
    metadata = getattr(request.state, "gis_metadata", None)
    if metadata is None:
        store = getattr(request.state, "gis_store", None)
        if store is not None:
            metadata = routing_facade.metadata_for_store(store).model_dump()
        else:
            # Read configured provenance only; never acquire a store for headers.
            metadata = MetadataService.get_instance(
                settings.DATA_PATH / "version_manifest.json").get_metadata().model_dump()
    for field, header in (("api_version", "X-GIS4L-API-Version"),
                          ("data_version", "X-GIS4L-Data-Version"),
                          ("model_version", "X-GIS4L-Model-Version")):
        response.headers[header] = metadata[field]
    return response


install_error_handlers(app)

# Mount API Routers
app.include_router(admin_router, prefix=settings.API_V1_PREFIX, dependencies=[Depends(capture_request_store)])
app.include_router(hubs_router, prefix=settings.API_V1_PREFIX, dependencies=[Depends(capture_request_store)])
app.include_router(insights_router, prefix=settings.API_V1_PREFIX, dependencies=[Depends(capture_request_store)])
app.include_router(routing_router, prefix=settings.API_V1_PREFIX, dependencies=[Depends(capture_request_store)])
app.include_router(simulation_router, prefix=settings.API_V1_PREFIX, dependencies=[Depends(capture_request_store)])
app.include_router(planning_router, prefix=settings.API_V1_PREFIX)  # checks who asks before it loads data
app.include_router(atlas_router)
app.include_router(mcp_http.router)


def _missing_core_components(store: DataStore) -> list[str]:
    components = {
        "districts": store.districts_df,
        "district_access": store.district_access_df,
        "travel_time": store.travel_time_df,
        "port_matrix": store.port_matrix_df,
        "highway_graph": store.nh_graph,
    }
    return [name for name, value in components.items() if value is None]


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """The project logo, for browsers and for MCP clients that show a server's icon."""
    return FileResponse(FAVICON, media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/health/live", tags=["Health & Status"])
def liveness():
    """Confirm that the API process is running."""
    return {"status": "alive", "service": settings.PROJECT_NAME, "version": settings.VERSION}


@app.get("/health/ready", tags=["Health & Status"])
def readiness(request: Request):
    """Confirm that core data and routing components are loaded."""
    store = DataStore.get_instance()
    store.ensure_highway_graph()
    request.state.gis_store = store
    missing = _missing_core_components(store)
    payload = {
        "status": "ready" if not missing else "degraded",
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "missing_components": missing,
    }
    return payload if not missing else JSONResponse(status_code=503, content=payload)


@app.get("/", tags=["Health & Status"])
def root_info(request: Request):
    store = DataStore.get_instance()
    store.ensure_highway_graph()
    request.state.gis_store = store
    missing = _missing_core_components(store)
    return {
        "service": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "operational" if not missing else "degraded",
        "missing_components": missing,
        "documentation_url": "/docs",
        "redoc_url": "/redoc",
        "datasets_online": {
            "states_count": len(store.states_df) if store.states_df is not None else 0,
            "districts_count": len(store.districts_df) if store.districts_df is not None else 0,
            "rail_stations_count": len(store.rail_stations_df) if store.rail_stations_df is not None else 0,
            "dfc_stations_count": len(store.dfc_stations_df) if store.dfc_stations_df is not None else 0,
            "toll_plazas_count": len(store.toll_plazas_df) if store.toll_plazas_df is not None else 0,
            "logistics_hubs_categories": list(store.hubs_dict.keys()),
            "highway_network_nodes": len(store.nh_node_xy) if store.nh_node_xy is not None else 0
        }
    }
