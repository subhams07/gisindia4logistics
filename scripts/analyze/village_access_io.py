"""village_access_io.py — Read a `<state>_village_access.{parquet,csv}` with explicit dtypes.

pandas' defaults are wrong for these tables, and differently so across pandas
versions:

- village codes are text, often zero-padded ('071955' in Rajasthan, Himachal,
  Uttarakhand, J&K...) or alphanumeric ('804064N003'); a default read parses an
  all-digit column as integers and drops the leading zeros;
- `.astype(str)` turns a missing value into the text 'nan' on pandas 2 but keeps
  it missing on pandas 3;
- the default NA tokens ('NA', 'None', 'null', ...) turn real text into missing
  values.

So text columns are read as the nullable "string" dtype, the district codes as
"Int64", distances and coordinates as float, and only an empty cell is missing.
The result is the same on pandas 2 and 3, and Parquet reads enforce identical
dtypes to CSV reads.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

TEXT_COLUMNS = frozenset({"village", "village_code", "unit", "district", "district_assignment", "source_district"})
INTEGER_COLUMNS = frozenset({"district_code", "source_district_code"})


def village_access_dtypes(columns) -> dict:
    dtypes = {}
    for column in columns:
        if column in TEXT_COLUMNS or column.startswith("nearest_"):
            dtypes[column] = "string"
        elif column in INTEGER_COLUMNS:
            dtypes[column] = "Int64"
        elif column.startswith("dist_") or column in ("latitude", "longitude"):
            dtypes[column] = "float64"
    return dtypes


def resolve_village_access_path(path) -> Path:
    """Return the Parquet sibling when present and at least as new as the CSV, else the CSV."""
    p = Path(path)
    pq_path = p.with_suffix(".parquet")
    csv_path = p.with_suffix(".csv")
    if pq_path.is_file() and (not csv_path.is_file() or pq_path.stat().st_mtime_ns >= csv_path.stat().st_mtime_ns):
        return pq_path
    return csv_path


def _coerce_village_access_dtypes(df: pd.DataFrame) -> pd.DataFrame:
    for col, dtype in village_access_dtypes(df.columns).items():
        if str(df[col].dtype) == dtype:
            continue
        if dtype == "string":
            df[col] = df[col].astype("string")
        elif dtype == "Int64":
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("Int64")
        elif dtype == "float64":
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
    return df


def read_village_access_csv(path, usecols=None) -> pd.DataFrame:
    """A village access CSV table with version-independent dtypes (see the module docstring)."""
    path = Path(path)
    header = pd.read_csv(path, nrows=0).columns
    columns = header if usecols is None else [c for c in header if c in set(usecols)]
    return pd.read_csv(path, usecols=usecols, dtype=village_access_dtypes(columns),
                       keep_default_na=False, na_values=[""])


def read_village_access_parquet(path, usecols=None) -> pd.DataFrame:
    """A village access Parquet table with dtypes matching read_village_access_csv."""
    import pyarrow.parquet as pq

    path = Path(path)
    schema_cols = pq.ParquetFile(path).schema_arrow.names
    if usecols is None:
        columns = None
    else:
        wanted = set(usecols)
        columns = [col for col in schema_cols if col in wanted]
        if not columns:
            return pd.DataFrame()
    df = pd.read_parquet(path, columns=columns)
    return _coerce_village_access_dtypes(df)


def read_village_access(path, usecols=None) -> pd.DataFrame:
    """Read a village access table, preferring Parquet over CSV when present and current."""
    resolved = resolve_village_access_path(path)
    if resolved.suffix.lower() == ".parquet":
        return read_village_access_parquet(resolved, usecols=usecols)
    return read_village_access_csv(resolved, usecols=usecols)
