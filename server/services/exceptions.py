"""
server/services/exceptions.py
Domain exceptions for GISIndia4Logistics Decision Workbench services.
"""

from typing import Optional, List, Dict, Any

from scripts.errors import DataIntegrityError as DataIntegrityError, GISIndia4LogisticsError


class LocationNotFoundError(GISIndia4LogisticsError):
    """Raised when an origin, destination, or facility cannot be resolved."""
    def __init__(self, message: str, location_query: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.location_query = location_query or {}


class PlaceNotFoundError(LocationNotFoundError):
    """A name or code that was not found. The message is written for the caller and never repeats what was asked: every
    interface shows it."""


class InvalidLocationError(GISIndia4LogisticsError):
    """Raised when a location query is malformed or out of valid bounds."""
    pass


class AmbiguousLocationError(GISIndia4LogisticsError):
    """Raised when a location query matches multiple entities across different states or categories."""
    def __init__(self, message: str, candidates: Optional[List[Dict[str, Any]]] = None):
        super().__init__(message)
        self.candidates = candidates or []


class RouteNotAvailableError(GISIndia4LogisticsError):
    """Raised when no connected highway route can be computed between origin and destination."""
    def __init__(self, message: str, origin_info: Optional[str] = None, destination_info: Optional[str] = None):
        super().__init__(message)
        self.origin_info = origin_info
        self.destination_info = destination_info


class UnsupportedScenarioError(GISIndia4LogisticsError):
    """Raised when an unsupported operational scenario (e.g. island-to-mainland freight) is requested."""
    pass


class ServiceError(GISIndia4LogisticsError):
    """A refusal whose message is written for the caller: every interface may show it.

    The subclasses are also the matching domain error, so `except LocationNotFoundError`
    catches a missing district as well as a missing route end.
    """
    status_code = 500


class NotFoundError(ServiceError, LocationNotFoundError):
    status_code = 404


class UnknownDistrictError(NotFoundError, PlaceNotFoundError):
    """No district has the name, and some have a word of it."""


class AmbiguousError(ServiceError, AmbiguousLocationError):
    status_code = 409


class InvalidRequestError(ServiceError, InvalidLocationError):
    status_code = 422


class DataUnavailableError(ServiceError, DataIntegrityError):
    status_code = 503
