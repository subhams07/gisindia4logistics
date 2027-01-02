"""
server/routers/mcp_http.py
MCP over HTTP: one JSON-RPC message per POST to /mcp (the "Streamable HTTP"
transport, answered with plain JSON; no SSE stream and no sessions).

The same `mcp_server.server.handle_rpc_request` serves stdio and HTTP. This
module only adds what a shared, hosted server needs:

- Bearer tokens, one per colleague: GIS4LOGISTICS_MCP_API_KEYS="alice:tok1,bob:tok2"
  (or bare tokens, labelled key1, key2, ...), or a single GIS4LOGISTICS_MCP_API_KEY.
  Tokens are compared in constant time and never logged; the label is.
  With no token configured /mcp answers 503, and with
  GIS4LOGISTICS_MCP_REQUIRE_AUTH=true the app refuses to start.
- Origin check: a request that carries an Origin header must name one listed
  in GIS4LOGISTICS_MCP_ALLOWED_ORIGINS (browsers send it; MCP clients do not).
- Body cap (256 KiB) and a per-token sliding-window rate limit
  (GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE, default 120; 0 disables). The limit
  is kept in memory, so it applies per server instance.
- GIS4LOGISTICS_MCP_ONLY=true: everything except /mcp and the health checks
  answers 404 (see server/app.py).

Configuration is read when the app starts (`load_mcp_http_config`), so the
same code runs on a laptop and on Cloud Run with different environment values.
"""

from __future__ import annotations

import collections
import hmac
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

LOGGER = logging.getLogger(__name__)

MAX_BODY_BYTES = 256 * 1024
DEFAULT_RATE_LIMIT_PER_MINUTE = 120
_LABEL_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
_TRUE = {"1", "true", "yes", "on"}

router = APIRouter()


def env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in _TRUE


def parse_api_keys(spec: str | None, single: str | None = None) -> dict[str, str]:
    """Return {label: token}. Entries are 'label:token' or a bare token."""
    keys: dict[str, str] = {}
    entries = [e.strip() for e in (spec or "").split(",") if e.strip()]
    if single and single.strip():
        entries.append(single.strip())
    for i, entry in enumerate(entries, start=1):
        label, sep, token = entry.partition(":")
        if not sep or not _LABEL_RE.match(label) or not token:
            label, token = f"key{i}", entry
        if len(token) < 16:
            raise ValueError(f"MCP API key '{label}' is shorter than 16 characters")
        if label in keys:
            raise ValueError(f"MCP API key label '{label}' is repeated")
        keys[label] = token
    return keys


@dataclass
class McpHttpConfig:
    api_keys: dict[str, str] = field(default_factory=dict)
    allowed_origins: frozenset[str] = frozenset()
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT_PER_MINUTE
    mcp_only: bool = False


def load_mcp_http_config(environ=None) -> McpHttpConfig:
    """Read the MCP-over-HTTP settings; raise if auth is required but no key is set."""
    env = os.environ if environ is None else environ
    keys = parse_api_keys(env.get("GIS4LOGISTICS_MCP_API_KEYS"), env.get("GIS4LOGISTICS_MCP_API_KEY"))
    require = (env.get("GIS4LOGISTICS_MCP_REQUIRE_AUTH") or "").strip().lower() in _TRUE
    if require and not keys:
        raise RuntimeError("GIS4LOGISTICS_MCP_REQUIRE_AUTH is set but no MCP API key is configured "
                           "(GIS4LOGISTICS_MCP_API_KEYS or GIS4LOGISTICS_MCP_API_KEY)")
    origins = frozenset(o.strip().rstrip("/") for o in (env.get("GIS4LOGISTICS_MCP_ALLOWED_ORIGINS") or "").split(",")
                        if o.strip())
    raw_limit = (env.get("GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE") or "").strip()
    limit = int(raw_limit) if raw_limit else DEFAULT_RATE_LIMIT_PER_MINUTE
    if limit < 0:
        raise ValueError("GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE must be >= 0")
    mcp_only = (env.get("GIS4LOGISTICS_MCP_ONLY") or "").strip().lower() in _TRUE
    return McpHttpConfig(api_keys=keys, allowed_origins=origins, rate_limit_per_minute=limit, mcp_only=mcp_only)


class SlidingWindowLimiter:
    """At most `limit` requests per `window` seconds per key; thread-safe, in memory."""

    def __init__(self, limit: int, window: float = 60.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, collections.deque] = collections.defaultdict(collections.deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> float | None:
        """Record a hit and return None, or return the seconds to wait if over the limit."""
        if self.limit <= 0:
            return None
        now = self.clock()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(hits[0] + self.window - now, 0.0)
            hits.append(now)
            return None


def configure(app, config: McpHttpConfig) -> None:
    app.state.mcp_http_config = config
    app.state.mcp_http_limiter = SlidingWindowLimiter(config.rate_limit_per_minute)


def _config(request: Request) -> McpHttpConfig:
    config = getattr(request.app.state, "mcp_http_config", None)
    if config is None:  # app used without its lifespan (e.g. a bare import)
        config = load_mcp_http_config()
        configure(request.app, config)
    return config


def _authenticate(config: McpHttpConfig, header: str | None) -> str | None:
    scheme, _, presented = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not presented.strip():
        return None
    presented = presented.strip().encode()
    match = None
    for label, token in config.api_keys.items():  # compare against every key: constant time overall
        if hmac.compare_digest(presented, token.encode()):
            match = label
    return match


def _http_error(status: int, code: str, message: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, headers=headers,
                        content={"detail": {"status": status, "code": code, "message": message}})


def _rpc_error(status: int, req_id, code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status,
                        content={"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _rpc_answer(answer: dict) -> Response:
    """ASCII with escapes, like the answers over stdio: an id or address can hold half of a surrogate pair, which UTF-8 cannot."""
    refused = answer.get("error", {}).get("code") == -32600
    return Response(json.dumps(answer, allow_nan=False, separators=(",", ":")), status_code=400 if refused else 200, media_type="application/json")


@router.post("/mcp", include_in_schema=False)
async def mcp_post(request: Request):
    from mcp_server.server import SUPPORTED_PROTOCOL_VERSIONS, TOOLS_METADATA, _reject_json_constant, handle_rpc_request

    config = _config(request)
    if not config.api_keys:
        return _http_error(503, "mcp_http_disabled", "MCP over HTTP is disabled: no API key is configured.")

    origin = request.headers.get("origin")
    if origin is not None and origin.rstrip("/") not in config.allowed_origins:
        return _http_error(403, "origin_not_allowed", "Origin not allowed.")

    label = _authenticate(config, request.headers.get("authorization"))
    if label is None:
        return _http_error(401, "unauthorized", "A valid Bearer token is required.",
                           headers={"WWW-Authenticate": 'Bearer realm="gisindia4logistics"'})

    wait = request.app.state.mcp_http_limiter.check(label)
    if wait is not None:
        return _http_error(429, "rate_limited", "Too many requests; retry later.",
                           headers={"Retry-After": str(max(1, int(wait + 0.999)))})

    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        return _http_error(413, "payload_too_large", f"Request body exceeds {MAX_BODY_BYTES} bytes.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return _http_error(413, "payload_too_large", f"Request body exceeds {MAX_BODY_BYTES} bytes.")

    version = request.headers.get("mcp-protocol-version")
    if version is not None and version not in SUPPORTED_PROTOCOL_VERSIONS:
        return _http_error(400, "unsupported_protocol_version", "Unsupported MCP-Protocol-Version.")

    try:
        message = json.loads(body, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        return _rpc_error(400, None, -32700, "Parse error")
    if not isinstance(message, dict):
        return _rpc_error(400, None, -32600, "Invalid Request: send one JSON-RPC message per POST")

    # Notifications and client responses get 202 Accepted with no body.
    if "method" not in message or "id" not in message:
        if "method" in message:
            await run_in_threadpool(handle_rpc_request, message, transport="http")
        return Response(status_code=202)

    if message.get("method") == "tools/call":
        asked = message["params"].get("name") if isinstance(message.get("params"), dict) else None
        LOGGER.info("MCP HTTP tools/call %s by %s", next((t["name"] for t in TOOLS_METADATA if t["name"] == asked), "(unknown tool)"), label)
    return _rpc_answer(await run_in_threadpool(handle_rpc_request, message, transport="http"))


@router.api_route("/mcp", methods=["GET", "DELETE", "PUT", "PATCH"], include_in_schema=False)
async def mcp_other_methods():
    # No server-initiated SSE stream and no sessions to delete.
    return Response(status_code=405, headers={"Allow": "POST"})
