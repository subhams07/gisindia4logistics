"""Framework-independent safe routing errors; no HTTP handlers installed here."""
import json
import math
from typing import Any

from pydantic import ValidationError

from server.services.exceptions import (
    AmbiguousLocationError, DataIntegrityError, InvalidLocationError,
    LocationNotFoundError, PlaceNotFoundError, RouteNotAvailableError, UnsupportedScenarioError,
)

_ERROR_RULES = (
    (ValidationError, 422, "invalid_request", "Request input is invalid."),
    (AmbiguousLocationError, 409, "ambiguous_location", "Location is ambiguous; supply distinguishing identifiers."),
    (InvalidLocationError, 422, "invalid_location", "Location input is invalid or conflicting."),
    (RouteNotAvailableError, 422, "route_not_available", "No supported highway route is available between these locations."),
    (LocationNotFoundError, 404, "location_not_found", "Location was not found."),
    (DataIntegrityError, 503, "data_integrity", "Routing data is unavailable or invalid."),
    (UnsupportedScenarioError, 422, "unsupported_scenario", "The requested scenario is unsupported."),
)
_CANDIDATE_TEXT_FIELDS = frozenset({
    "name", "canonical_name", "type", "district", "state", "code", "hub_type", "source_dataset",
})


def _safe_candidates(candidates: Any) -> list[dict[str, Any]]:
    """Allowlisted scalar candidates only; malformed candidates are withheld."""
    output = []
    if not isinstance(candidates, list):
        return output
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        safe = {}
        valid = True
        for field, value in candidate.items():
            if field in _CANDIDATE_TEXT_FIELDS:
                valid = valid and (value is None or isinstance(value, str))
                safe[field] = value
            elif field == "district_code":
                valid = valid and (value is None or type(value) is int and value >= 1)
                safe[field] = value
            elif field in ("latitude", "longitude"):
                bound = 90 if field == "latitude" else 180
                valid = valid and (value is None or type(value) in (float, int)
                                   and -bound <= value <= bound and math.isfinite(value))
                safe[field] = value
        if valid and safe:
            # A final strict-JSON check protects future allowlist changes.
            json.dumps(safe, allow_nan=False)
            output.append(safe)
    return output


def route_error_contract(error: Exception) -> dict[str, Any]:
    """Return status/code/fixed safe message, classifying solely by domain type."""
    result = dict(status=500, code="internal_error", message="An internal routing error occurred.")
    for cls, status, code, message in _ERROR_RULES:
        if isinstance(error, cls):
            result = dict(status=status, code=code, message=message)
            break
    if isinstance(error, AmbiguousLocationError):
        result["candidates"] = _safe_candidates(error.candidates)
    return result


def caller_error_contract(error: Exception) -> dict[str, Any]:
    """The same with the message of a PlaceNotFoundError, which is written for the caller (MCP puts it into its hint)."""
    contract = route_error_contract(error)
    return {**contract, "message": str(error)} if isinstance(error, PlaceNotFoundError) else contract


_HTTP_CODES = {400: "bad_request", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 409: "ambiguous_location",
               413: "payload_too_large", 415: "unsupported_media_type", 422: "invalid_request", 503: "data_unavailable"}


def http_error_contract(status: int, message: Any = None, candidates: Any = None) -> dict[str, Any]:
    """The same error body for a refusal that carries its own message: a ServiceError or an HTTP error."""
    if not isinstance(message, str) or not message:
        message = "Request failed." if status < 500 else "The service is unavailable."
    result = dict(status=status, code=_HTTP_CODES.get(status, "http_error" if status < 500 else "internal_error"),
                  message=message)
    if candidates:
        result["candidates"] = _safe_candidates(candidates)
    return result
