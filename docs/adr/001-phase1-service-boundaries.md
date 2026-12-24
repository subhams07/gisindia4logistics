# ADR 001: Service boundaries

## Status
Accepted. Fully implemented in 3.0.0.

## Context
Analytical logic (route search, toll estimates, freight costs, district lookups) used to sit in the FastAPI router
functions. The Python SDK, the command line and the MCP server then had to import router functions and translate
HTTP errors back into domain errors.

## Decision
All logic lives in plain Python modules under `server/services/`, which do not know about HTTP:

| Module | Holds |
|---|---|
| `districts` | states, districts, scorecards, villages and village maps |
| `facilities` | hubs, stations, terminals, toll plazas, nearest facilities |
| `freight` | freight cost by mode, port gravity simulation |
| `routing_facade`, `routing_service`, `location_resolver`, `graph_snapshot` | the one highway route operation |
| `logistics_insights` | the MCP analysis tools (ranking, comparison, catchments, ...) |
| `metadata_service`, `serialization`, `exceptions`, `error_contract` | provenance, JSON encoding, errors |

- **Routers, SDK, CLI and MCP tools are thin**: they validate input, call a service and encode the result.
- **Services raise domain errors.** A `ServiceError` (`NotFoundError`, `AmbiguousError`, `InvalidRequestError`,
  `DataUnavailableError`) carries a message written for the caller and its HTTP status. REST, the SDK and the CLI show
  that message; MCP clients get the fixed message of the error type, so submitted values are never echoed.
- `server/error_handlers.py` is the only place that turns errors into HTTP responses.

## Consequences
- The same call gives the same answer in every interface.
- Services are tested without HTTP.
- The data pipeline (`scripts/`) does not import `server/`, so a server change does not make Stage 4 outputs stale.
