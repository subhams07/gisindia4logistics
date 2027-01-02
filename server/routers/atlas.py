"""The atlas at /atlas: the static page of docs/explorer, told where the REST API of this server is.

The same files work from any plain file server. Served from here, the page can also calculate routes, list villages and run planning studies.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from server.config import settings

FOLDER = Path(__file__).resolve().parents[2] / "docs" / "explorer"
# A saved study or other local file beside the page is private, even if it has a public file type.
APP_FILES = ("index.html", "styles.css", "core.js", "map.js", "app.js", "plan.js")
DATA_FILES = (
    "meta.json", "metrics.json", "states.geojson", "districts.geojson", "hubs.json", "places.json",
    "estate_access.json", "dfc.geojson", "isochrones_ports.geojson", "isochrones_mmlps.geojson",
    "port_matrix_compact.json", "mmlp_matrix_compact.json",
)
ASSETS = {name: Path(name) for name in APP_FILES}
ASSETS.update({f"data/{name}": Path("data", name) for name in DATA_FILES})
# Windows takes these from the registry, which other programs change, so they are fixed here.
MEDIA = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json",
         ".geojson": "application/geo+json"}
HEADERS = {
    # The page asks nothing of any other server. A study is shown in a frame without scripts, which takes over this policy.
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",                    # the files change with the data
}

router = APIRouter(prefix="/atlas", include_in_schema=False)


def _asset(name: str) -> Path | None:
    """Look up the exact public URL before touching the filesystem, including on Windows."""
    relative = ASSETS.get(name)
    if relative is None:
        return None
    path = FOLDER
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_file() else None


@router.get("")
def without_slash() -> Response:
    return RedirectResponse("/atlas/", status_code=308)


@router.get("/")
def page() -> Response:
    index = _asset("index.html")
    if index is None:
        raise HTTPException(404, "The atlas is not part of this installation. It is in docs/explorer of the project's repository.")
    text = index.read_text(encoding="utf-8")
    api = f'<meta name="gis4l-api" content="{settings.API_V1_PREFIX}">'
    return HTMLResponse(text.replace('<meta charset="utf-8">', f'<meta charset="utf-8">\n  {api}', 1), headers=HEADERS)


@router.get("/{path:path}")
def file(path: str) -> Response:
    if path == "index.html":
        return page()
    found = _asset(path)
    if found is None:
        raise HTTPException(404, "Not found.")
    return FileResponse(found, media_type=MEDIA[found.suffix], headers=HEADERS)
