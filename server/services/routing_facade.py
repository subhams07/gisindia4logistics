"""The one highway route operation, shared by the REST API, the SDK and the MCP tools.

Only resolver/provenance service instances are cached (at most eight roots), never
stores or graph generations. Same-root alias/boundary/manifest file changes require
clear_routing_facade_cache() or process recreation. RoutingService acquires the
coherent graph snapshot separately on every request. Explicit stores never trigger
DataStore creation; raw historical fixtures without data_dir use settings only.
"""
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError

from server.config import settings
from server.dependencies import DataStore, get_data_store
from server.models.phase1 import (
    HighwayRoutePlanRequest, HighwayRouteResult, ResponseMetadata,
)
from server.services.location_resolver import LocationResolver
from server.services.exceptions import DataIntegrityError
from server.services.metadata_service import MetadataService
from server.services.routing_service import RoutingService



@lru_cache(maxsize=8)
def _service_for_root(root: Path) -> RoutingService:
    return RoutingService(resolver=LocationResolver(data_dir=root),
                          metadata_service=MetadataService(manifest_path=root / "version_manifest.json"))


def _service_for_store(store: DataStore) -> RoutingService:
    root = Path(getattr(store, "data_dir", settings.DATA_PATH)).resolve()
    return _service_for_root(root)


def clear_routing_facade_cache() -> None:
    """Recreate root-scoped resolver/provenance snapshots on next use."""
    _service_for_root.cache_clear()


def metadata_for_store(store: DataStore | None = None) -> ResponseMetadata:
    """Fresh metadata from the same root-scoped provider used in route payloads."""
    if store is None:
        store = get_data_store()
    return _service_for_store(store).metadata_service.get_metadata()


def plan_highway_route(
    request: HighwayRoutePlanRequest, store: DataStore | None = None,
) -> HighwayRouteResult:
    """Delegate once; resolution, graph lifecycle and provenance belong to engine."""
    if not isinstance(request, HighwayRoutePlanRequest):
        request = HighwayRoutePlanRequest.model_validate(request)
    # Pydantic trusts existing model instances, including mutated nested fields.
    request = HighwayRoutePlanRequest.model_validate(request.model_dump(mode="python", warnings=False))
    if store is None:
        store = get_data_store()
    try:
        return _service_for_store(store).calculate_highway_route(
            origin=request.origin, destination=request.destination, vehicle_type=request.vehicle_type,
            include_route_geometry=request.include_route_geometry,
            geometry_detail=request.geometry_detail, store=store,
        )
    except ValidationError:
        raise DataIntegrityError("Calculated highway route is invalid.") from None

