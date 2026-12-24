"""The village polygon files: where they are, what they look like, how they are written.

data/administrative/villages_parquet/<state>_soi_villages.parquet, one GeoParquet
file per state/UT (36), EPSG:4326, zstd-compressed. The source is named in the
Parquet key-value metadata (`attribution`). For a GeoJSON copy:

    import geopandas as gpd
    gpd.read_parquet("data/administrative/villages_parquet/goa_soi_villages.parquet").to_file("goa.geojson")

Every file has one attribute schema (`normalise`):

- `state` is the LGD spelling of the file's state on every row;
- the four code columns are text, as the source pads them;
- text has no line breaks or repeated spaces;
- "not available" markers (NA, Null, <Null>, Not available) are null. Real village
  names that look similar (Punjab's 'NAN', 'NONE', Uttar Pradesh's 'Nan') are kept.
"""
from __future__ import annotations

import pathlib

import geopandas as gpd
import pandas as pd
import pyarrow.parquet as pq

DATA_DIR = pathlib.Path(__file__).resolve().parents[2] / "data"
SUFFIX = "_soi_villages.parquet"
CODE_COLUMNS = ("state_code", "district_code", "sub_district_code", "village_code")
MISSING_MARKERS = frozenset({"na", "null", "<null>", "not available"})  # compared casefolded


def village_dir(data_dir: pathlib.Path = DATA_DIR) -> pathlib.Path:
    return pathlib.Path(data_dir) / "administrative" / "villages_parquet"


def village_file(state: str, data_dir: pathlib.Path = DATA_DIR) -> pathlib.Path:
    """The village file of a state (name or slug); it need not exist."""
    return village_dir(data_dir) / f"{state.strip().lower().replace(' ', '_')}{SUFFIX}"


def village_files(data_dir: pathlib.Path = DATA_DIR) -> dict[str, pathlib.Path]:
    """Every village file, by state slug."""
    return {p.name.removesuffix(SUFFIX): p for p in sorted(village_dir(data_dir).glob(f"*{SUFFIX}"))}


def _clean(value):
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str):
        value = " ".join(value.split())
        return None if value.casefold() in MISSING_MARKERS else value
    return value


def normalise(frame: gpd.GeoDataFrame, state: str) -> gpd.GeoDataFrame:
    """The frame with the shared attribute schema; geometry and row order untouched."""
    out = frame.copy()
    if "state" not in out:
        out.insert(0, "state", state)
    out["state"] = state
    for column in out.columns.drop("geometry"):
        if column in CODE_COLUMNS and pd.api.types.is_numeric_dtype(out[column]):
            out[column] = out[column].astype("Int64").astype("string")
        if out[column].dtype == object or pd.api.types.is_string_dtype(out[column]):
            out[column] = pd.array([_clean(v) for v in out[column]], dtype="string")
    return out


def write_village_file(frame: gpd.GeoDataFrame, state: str, attribution: str,
                       data_dir: pathlib.Path = DATA_DIR) -> pathlib.Path:
    """Normalise and write one state's file; refuse invalid or empty geometry."""
    frame = normalise(frame, state)
    if frame.crs != "EPSG:4326" or not frame.geometry.is_valid.all() or frame.geometry.is_empty.any():
        raise ValueError(f"{state}: village polygons must be valid, non-empty and in EPSG:4326")
    path = village_file(state, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    frame.to_parquet(tmp, index=False)
    compress(tmp, attribution)
    tmp.replace(path)
    return path


def compress(path: pathlib.Path, attribution: str) -> None:
    """Rewrite a Parquet file with zstd and the source's attribution in its metadata."""
    table = pq.read_table(path)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}), b"attribution": attribution.encode()})
    pq.write_table(table, path, compression="zstd", compression_level=19)


def attribution(path: pathlib.Path) -> str:
    return (pq.read_schema(path).metadata or {}).get(b"attribution", b"").decode()
