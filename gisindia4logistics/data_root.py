"""
gisindia4logistics.data_root
Detection of the (non-packaged) data directory and the user-facing error for
installs that do not ship it.

Deliberately imports only the standard library, ``server.config`` and
``server.services.exceptions`` so MCP paths can use it without importing the SDK.
"""

import os
from pathlib import Path

from server.config import settings
from server.services.exceptions import DataIntegrityError

REQUIRED_MARKER = Path("administrative/india_districts_lgd.geojson")
DISTRICT_LAYERS = (REQUIRED_MARKER.with_suffix(".parquet"), REQUIRED_MARKER)
ENV_VAR = "GIS4LOGISTICS_DATA_PATH"
REPO_URL = "https://github.com/subhams07/gisindia4logistics"
PUBLIC_MESSAGE = (
    f"GISIndia4Logistics data not found. The installed package does not include the ~480 MB data "
    f"directory. Clone {REPO_URL} and set {ENV_VAR}=/path/to/gisindia4logistics/data before starting."
)


class DataNotFoundError(DataIntegrityError):
    """The data directory is missing; adapters map this to 503 ``data_not_found``."""

    def __init__(self, data_path):
        self.data_path = Path(data_path)
        super().__init__(
            f"GISIndia4Logistics data not found at {self.data_path} (missing both district layers, "
            f"{DISTRICT_LAYERS[0].as_posix()} and {REQUIRED_MARKER.as_posix()}). "
            f"The pip/wheel package does not ship the ~480 MB data directory. "
            f"Clone {REPO_URL} and set {ENV_VAR}=/path/to/gisindia4logistics/data"
        )


def _resolve(path=None) -> Path:
    return Path(os.fspath(path if path is not None else settings.DATA_PATH))


def data_root_available(path=None) -> bool:
    """The server image ships only the Parquet twin. Older roots may have only GeoJSON."""
    root = _resolve(path)
    return any((root / layer).is_file() for layer in DISTRICT_LAYERS)


def require_data_root(path=None) -> Path:
    """Return the data root, or raise DataNotFoundError if the marker file is missing."""
    root = _resolve(path)
    if not data_root_available(root):
        try:
            shown = root.resolve()
        except OSError:
            shown = root
        raise DataNotFoundError(shown)
    return root


def data_not_found_contract() -> dict:
    """Fixed public error contract; never contains a local path."""
    return {"status": 503, "code": "data_not_found", "message": PUBLIC_MESSAGE}
