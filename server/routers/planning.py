"""Planning studies over REST: freight, warehouse locations, resilience and networks.

What is sent here can be private: customers, rates, shipments. So these endpoints answer only this computer, unless
GIS4LOGISTICS_PLANNING_API says otherwise:

- local (default): the request comes from this computer and was made to this computer's own address, carries no header of a
  proxy, and a browser page that sends it was served from here or is listed in GIS4LOGISTICS_CORS_ORIGINS. A proxy on this
  computer that adds no header looks like this computer: behind any proxy, set off
- on: anyone who can reach the server; for a private deployment with its own access control
- off: nobody

Nothing that is sent is stored or logged, and there are no job numbers to guess: a study runs while its request is open
and stops when the client goes away. With ``Accept: application/x-ndjson`` the answer is one JSON object per line:
``progress`` lines, then one ``result`` or ``error``.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
import ipaddress
import json
import threading
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from server.config import settings
from server.dependencies import DataStore
from server.error_handlers import error_body
from server.models.insight_vocabulary import ToolInputError
from server.models.planning import (
    ExportRequest, FreightPlanRequest, NetworkFilesRequest, NetworkPlanRequest, PlacesPreviewRequest, PlanningResult, ResiliencePlanRequest,
    RoadSectionsRequest, SavedRun, WarehousePlanRequest,
)
from server.routers.routing import capture_request_store
from server.services.planning.contract import Progress, validated
from server.services.planning.exports import MAX_RUN_BYTES

NDJSON = "application/x-ndjson"
MAX_BODY_BYTES = MAX_RUN_BYTES + 2**20            # a saved run, and what a request puts around it
_FORWARDED = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip", "via")
_SLOTS = threading.BoundedSemaphore(2)            # studies calculated at the same time; more wait their turn


# --------------------------------------------------------------------------- #
# Who may use it
# --------------------------------------------------------------------------- #


def _this_computer(host: str | None) -> bool:
    if host is None or host.casefold() == "localhost":
        return host is not None
    try:
        address = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def _asked_for(request: Request) -> str | None:
    """The name the client used for this server. A foreign name that points here is not this computer."""
    try:
        return urlsplit("//" + request.headers.get("host", "")).hostname
    except ValueError:
        return None


def allowed(request: Request) -> None:
    """Refuse before the body is read or any data is loaded."""
    if settings.PLANNING_API == "on":
        return
    if settings.PLANNING_API == "off":
        raise HTTPException(403, "Planning studies are switched off on this server.")
    origin = request.headers.get("origin")
    ours = {f"{request.url.scheme}://{request.headers.get('host', '')}", *settings.cors_origins} - {"*"}
    if (request.client is None or not _this_computer(request.client.host) or not _this_computer(_asked_for(request))
            or any(h in request.headers for h in _FORWARDED) or (origin is not None and origin not in ours)):
        raise HTTPException(403, "Planning studies are open only to the computer that runs the server, because their inputs can be private. "
                                 "See GIS4LOGISTICS_PLANNING_API in the manual.")


router = APIRouter(prefix="/planning", tags=["Planning studies"], dependencies=[Depends(allowed), Depends(capture_request_store)])


# --------------------------------------------------------------------------- #
# Reading a request and running a study
# --------------------------------------------------------------------------- #


async def _body(request: Request) -> bytes:
    if request.headers.get("content-type", "").partition(";")[0].strip().casefold() != "application/json":
        raise HTTPException(415, "Send the request as application/json.")
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_BODY_BYTES:
            raise HTTPException(413, f"The request is over {MAX_BODY_BYTES // 2**20} MiB. Narrow the study, or send fewer rows.")
        parts.append(part)
    return b"".join(parts)


def _parsed(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise ToolInputError("The request body is not valid JSON.") from None
    if not isinstance(data, dict):
        raise ToolInputError("The request body must be a JSON object.")
    return data


async def _study(request: Request, calculate: Callable[[bytes, Progress], PlanningResult]) -> Response:
    """Calculate in a worker thread, report progress when it is asked for, and stop when the client goes away."""
    body = await _body(request)
    loop, lines = asyncio.get_running_loop(), asyncio.Queue()
    progress = Progress(lambda stage, done, total: loop.call_soon_threadsafe(
        lines.put_nowait, {"type": "progress", "stage": stage, "done": done, "total": total}))

    def work() -> str:
        while not _SLOTS.acquire(timeout=0.5):
            progress.step("Waiting for another study to finish", 0, 1)
        try:
            result = calculate(body, progress)
            request.state.gis_metadata = result.metadata.model_dump()
            return result.model_dump_json()
        finally:
            _SLOTS.release()

    async def left() -> None:
        # request.is_disconnected() never sees this behind the app's HTTP middleware.
        while (await request.receive())["type"] != "http.disconnect":
            pass
        progress.cancel()

    async def told() -> AsyncIterator[str]:
        try:
            while (line := await lines.get()) is not None:
                yield json.dumps(line, ensure_ascii=False) + "\n"
            try:
                yield f'{{"type":"result","result":{task.result()}}}\n'
            except Exception as error:
                yield json.dumps({"type": "error", "detail": error_body(error)}, ensure_ascii=False) + "\n"
        finally:
            progress.cancel()

    task, watch = asyncio.ensure_future(run_in_threadpool(work)), asyncio.ensure_future(left())

    def ended(done: asyncio.Future) -> None:
        watch.cancel()
        done.cancelled() or done.exception()       # looked at here, so that asyncio does not log it
        lines.put_nowait(None)
    task.add_done_callback(ended)
    if NDJSON in request.headers.get("accept", ""):
        return StreamingResponse(told(), media_type=NDJSON, headers={"Cache-Control": "no-store"})
    return Response(await task, media_type="application/json", headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
# Endpoints
# --------------------------------------------------------------------------- #


def _asks(model: type[BaseModel]) -> dict[str, Any]:
    """The request body for the API documentation. It is checked in the service, whose errors name the fields."""
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})

    def inline(node: Any) -> Any:
        if isinstance(node, list):
            return [inline(x) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(defs[node["$ref"].rpartition("/")[2]])
        return {k: inline(v) for k, v in node.items() if k not in ("$defs", "discriminator")}

    return {"requestBody": {"required": True, "content": {"application/json": {"schema": inline(schema)}}}}


@router.get("/options")
def planning_options(store: DataStore = Depends(capture_request_store)) -> dict[str, Any]:
    """Ports, rates with their defaults, units and limits: what a form needs before a study."""
    from server.services.planning.options import options
    return options(store)


@router.get("/templates")
def planning_templates() -> dict[str, dict[str, str]]:
    """Blank CSV files by name, and a small made-up network study."""
    from server.services.planning.options import templates
    return templates()


@router.post("/freight", response_model=PlanningResult, openapi_extra=_asks(FreightPlanRequest))
async def compare_freight(request: Request, store: DataStore = Depends(capture_request_store)):
    """Ports and modes for the freight of one district, ranked, with up to five changed cases."""
    from server.services.planning.freight import compare_freight
    return await _study(request, lambda body, progress: compare_freight(_parsed(body), store, progress))


@router.post("/warehouses", response_model=PlanningResult, openapi_extra=_asks(WarehousePlanRequest))
async def plan_warehouses(request: Request, store: DataStore = Depends(capture_request_store)):
    """The best one to three warehouse sites from your list for your demand and time limit."""
    from server.services.planning.warehouses import plan_warehouses
    return await _study(request, lambda body, progress: plan_warehouses(_parsed(body), store, progress))


@router.post("/resilience", response_model=PlanningResult, openapi_extra=_asks(ResiliencePlanRequest))
async def assess_resilience(request: Request, store: DataStore = Depends(capture_request_store)):
    """What a closure, a slower road, a new terminal or a new expressway changes, compared with today."""
    from server.services.planning.resilience import assess_resilience
    return await _study(request, lambda body, progress: assess_resilience(_parsed(body), store, progress))


@router.post("/network", response_model=PlanningResult, openapi_extra=_asks(NetworkPlanRequest))
async def plan_network(request: Request, store: DataStore = Depends(capture_request_store)):
    """Today's network rebuilt from your shipments and lanes, and the least-cost plan within your limits."""
    from server.services.planning.network import plan_network
    return await _study(request, lambda body, progress: plan_network(_parsed(body), store, progress))


@router.post("/rerun", response_model=PlanningResult, openapi_extra=_asks(SavedRun))
async def rerun(request: Request, store: DataStore = Depends(capture_request_store)):
    """Ask a saved study's question again of today's data. Send its run.json."""
    from server.services.planning import exports
    return await _study(request, lambda body, progress: exports.rerun(exports.read_run(body), store, progress))


@router.post("/open", openapi_extra=_asks(SavedRun))
async def open_run(request: Request, store: DataStore = Depends(capture_request_store)) -> dict[str, Any]:
    """The result of a saved run.json, and what has changed in the data and software since."""
    from server.services.planning import exports
    body = await _body(request)
    return await run_in_threadpool(lambda: exports.opened(exports.read_run(body), store))


@router.post("/export", openapi_extra=_asks(ExportRequest), response_class=Response,
             responses={200: {"content": {"application/zip": {}, "text/html": {}, "application/json": {}}}})
async def export(request: Request, store: DataStore = Depends(capture_request_store)) -> Response:
    """A study as files: everything for yourself, or a summary without names, places and rates to share. Its maps also come as data."""
    from server.services.planning import exports
    from server.services.planning.study_map import map_data
    body = await _body(request)

    def work() -> Response:
        asked = validated(ExportRequest, _parsed(body))
        run = exports.checked(asked.run or exports.run_of(asked.request, asked.result), store)
        if asked.format == "map":
            return JSONResponse(map_data(run, store))
        content = exports.files(run, asked.kind, store)
        if asked.format == "page":
            return Response(content[exports.BRIEF if asked.kind == "private" else exports.SUMMARY_PAGE], media_type="text/html; charset=utf-8")
        name = f"{run.result.operation}-{run.result.run_id[:8]}-{asked.kind}.zip"
        return Response(exports.archive(content), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
    answer = await run_in_threadpool(work)
    answer.headers["Cache-Control"] = "no-store"
    return answer


@router.post("/places/preview", openapi_extra=_asks(PlacesPreviewRequest))
async def preview_places(request: Request, store: DataStore = Depends(capture_request_store)) -> dict[str, Any]:
    """Check a CSV file of sites, demand, facilities or records. ``records`` fits into a study once nothing is wrong."""
    from server.services.planning.place_import import read_places
    body = await _body(request)

    def work() -> dict[str, Any]:
        asked = validated(PlacesPreviewRequest, _parsed(body))
        found = read_places(asked.kind, asked.content, store, mapping=asked.mapping)
        return {**found.preview(), "records": found.rows}
    return await run_in_threadpool(work)


@router.post("/network/preview", openapi_extra=_asks(NetworkFilesRequest))
async def preview_network(request: Request, store: DataStore = Depends(capture_request_store)) -> dict[str, Any]:
    """Check the files of a network study. ``request`` can be sent to /planning/network once nothing is wrong."""
    from server.services.planning.network_import import read_network
    body = await _body(request)

    def work() -> dict[str, Any]:
        asked = validated(NetworkFilesRequest, _parsed(body))
        found = read_network(asked.files, store, mapping=asked.mapping, scenarios=asked.scenarios,
                             settings={"compare_without_sites": asked.compare_without_sites, "solver_seconds": asked.solver_seconds})
        return {**found.preview(), "request": found.request.model_dump(mode="json", exclude_unset=True) if found.request else None}
    return await run_in_threadpool(work)


@router.post("/roads/sections", openapi_extra=_asks(RoadSectionsRequest))
async def road_sections(request: Request, store: DataStore = Depends(capture_request_store)) -> dict[str, Any]:
    """Mapped road sections around a place or along a route, to choose a closure or a slowdown from."""
    from server.services.planning.graph_edit import road_sections
    body = await _body(request)
    return await run_in_threadpool(lambda: road_sections(_parsed(body), store))
