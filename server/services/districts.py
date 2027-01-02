"""States, districts, scorecards and villages, for the REST API, the SDK and the MCP tools."""
import math
from functools import lru_cache
from numbers import Real
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import ValidationError

from scripts.clean.name_words import similar
from scripts.clean.standardize import clean_state_name
from server.models.schemas import DistrictScorecard, DistrictSummary, VillageItem
from server.services.exceptions import (
    AmbiguousError, DataUnavailableError, InvalidRequestError, NotFoundError, UnknownDistrictError,
)

ISLAND_STATES = frozenset({"Andaman and Nicobar Islands", "Lakshadweep"})
SCORECARD_FACILITIES = ("toll_plaza", "rail_station", "freight_terminal", "port", "icd", "mmlp")


def clean_stored_values(value):
    """Missing observations remain null; corrupt infinities are source failures."""
    if isinstance(value, dict):
        cleaned = {key: clean_stored_values(item) for key, item in value.items()}
        for key, item in cleaned.items():
            numeric_observation = key.endswith(("_km", "_hours", "_pct")) or key.startswith("share_villages_")
            if item is not None and numeric_observation:
                try:
                    number = float(item)
                except (ValueError, TypeError, OverflowError):
                    raise DataUnavailableError("Invalid stored numerical data") from None
                if not math.isfinite(number) or number < 0:
                    raise DataUnavailableError("Invalid stored numerical data")
                cleaned[key] = number
        return cleaned
    if isinstance(value, list):
        return [clean_stored_values(item) for item in value]
    if pd.isna(value):
        return None
    if isinstance(value, Real) and not math.isfinite(value):
        raise DataUnavailableError("Invalid stored numerical data")
    return value


def validated_stored_record(model, record):
    try:
        return model.model_validate(clean_stored_values(record)).model_dump(mode="json")
    except (ValidationError, ValueError, OverflowError, TypeError):
        raise DataUnavailableError("Invalid stored administrative data") from None


def canonical_state(state: str) -> str:
    # Match actual LGD geography, not a sanitized user-controlled filename.
    canonical = clean_state_name(state)
    if canonical is None:
        raise InvalidRequestError("Unknown or invalid state")
    return canonical


def contained_data_path(data_dir: Path, *parts: str) -> Path:
    """Reject symlink/junction escapes too; never include filesystem paths in errors."""
    try:
        root = Path(data_dir).resolve()
        path = root.joinpath(*parts).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Outside data root")
        return path
    except (OSError, ValueError, RuntimeError):
        raise InvalidRequestError("Invalid data path") from None


def _same(series: pd.Series, name: str) -> pd.Series:
    return series.astype("string").str.lower() == name.lower()


def district_candidates(rows: pd.DataFrame) -> list[dict]:
    """Districts to choose from, for an AmbiguousError."""
    candidates = rows.reindex(columns=["state", "district", "district_code"]).astype(object)
    records = candidates.where(pd.notna(candidates), None).to_dict(orient="records")
    # CSV blanks promote codes to floats. Normalize records, not a Series,
    # so pandas cannot promote the restored Python ints back to floats.
    for record in records:
        code = record["district_code"]
        if isinstance(code, float) and math.isfinite(code) and code > 0 and code.is_integer():
            record["district_code"] = int(code)
    return records


def close_districts(rows: pd.DataFrame, name: Any, state: str | None = None) -> str | None:
    """What to say about a name no district has, when some share a word with it: two districts have a part of Kanpur."""
    if state is not None:
        rows = rows[rows.state.map(clean_state_name) == clean_state_name(state)]
    close = similar(name, rows.district, labels=[f"{district} ({of})" for district, of in zip(rows.district, rows.state)])
    return f"No district has exactly this name. Close to it: {', '.join(close)}." if close else None


def unknown_district(rows: pd.DataFrame, name: Any, state: str | None, otherwise: str) -> NotFoundError:
    close = close_districts(rows, name, state)
    return UnknownDistrictError(close) if close else NotFoundError(otherwise)


def _unique_district_row(rows: pd.DataFrame):
    if len(rows) > 1:
        raise AmbiguousError("Ambiguous district data; specify state or correct duplicate records",
                             candidates=district_candidates(rows))
    return rows.iloc[0] if not rows.empty else None


def _enrichment_row(df: pd.DataFrame | None, state: str, district: str, code, district_rows: pd.DataFrame):
    """The one row of a per-district table for this district, or None."""
    if df is None:
        return None
    rows = df[_same(df.district, str(district)) & (df.state.map(clean_state_name) == state)]
    if code is not None and pd.notna(code) and "district_code" in rows.columns:
        rows = rows[pd.to_numeric(rows.district_code, errors="coerce") == code]
    else:
        # A single unkeyed rollup can still refer to several primary identities.
        # Missing codes may use name/state only when that pair is unique there.
        identities = _same(district_rows.district, str(district)) & (district_rows.state.map(clean_state_name) == state)
        if identities.sum() != 1:
            return None
    if len(rows) > 1:
        raise AmbiguousError("Ambiguous district enrichment data")
    return rows.iloc[0] if len(rows) else None


def list_states(store) -> list[dict[str, Any]]:
    if store.states_df is None:
        raise DataUnavailableError("States data not loaded")
    return store.states_df.to_dict(orient="records")


def list_districts(store, state: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
    if store.districts_df is None:
        raise DataUnavailableError("Districts data not loaded")
    df = store.districts_df
    if state is not None:
        df = df[df.state.map(clean_state_name) == canonical_state(state)]
    if search:
        df = df[df.district.astype("string").str.lower().str.contains(search.lower(), na=False, regex=False)]
    clean_df = df.astype(object).where(pd.notna(df), None)
    return [validated_stored_record(DistrictSummary, row) for row in clean_df.to_dict(orient="records")]


def _district_code(text: str) -> int:
    if not text.isascii():
        raise InvalidRequestError("District code must contain ASCII digits")
    try:
        code = int(text)
    except ValueError:
        raise InvalidRequestError("Invalid district code") from None
    if code <= 0:
        raise InvalidRequestError("District code must be positive")
    return code


def get_district_scorecard(code_or_name: str, store, state: str | None = None) -> dict[str, Any]:
    """Logistics and accessibility scorecard of one district, by LGD code or name."""
    if store.districts_df is None:
        raise DataUnavailableError("Districts data not loaded")
    if state is not None:
        state = canonical_state(state)
    if not code_or_name.strip():
        raise InvalidRequestError("District identifier must not be blank")
    # Scorecards need rows, not routing centroids: the routing resolver requires
    # boundary data and still selects first rows for some duplicates.
    df = store.districts_df
    lookup_name = code_or_name
    lookup_state = state
    if code_or_name.isdigit():  # explicit codes never fall back to names when missing
        named = pd.to_numeric(df.district_code, errors="coerce") == _district_code(code_or_name)
    else:
        from server.services.logistics_insights import canonical_district, district_anywhere
        named = _same(df.district, lookup_name)
        canon_name, canon_state = canonical_district(store, lookup_name, lookup_state)
        if str(canon_name).lower() != lookup_name.lower():
            lookup_name = str(canon_name)
            if lookup_state is None and canon_state is not None:
                lookup_state = canonical_state(canon_state)
            named = _same(df.district, lookup_name)
        elif not named.fillna(False).any():
            if lookup_state is not None:
                named = _same(df.district, district_anywhere(store, lookup_name))
    named = named.fillna(False).astype(bool)
    wanted = named if lookup_state is None else named & (df.state.map(clean_state_name) == lookup_state)
    match = _unique_district_row(df[wanted])
    if match is None:
        if named.any():
            raise InvalidRequestError("Conflicting district and state identifiers")
        raise unknown_district(df, code_or_name, state, f"District '{code_or_name}' not found")

    d_name = match["district"] if pd.notna(match["district"]) else None
    st_name = clean_state_name(match["state"]) or match["state"]
    code = match.get("district_code")
    scorecard = {
        "state": st_name, "district": d_name, "district_code": code,
        "pop_2011": match.get("pop_2011"),
        "pop_2026_projected": match.get("pop_2026_projected"),
        "is_island": st_name in ISLAND_STATES,
    }
    travel = _enrichment_row(store.travel_time_df, st_name, d_name, code, df)
    if travel is not None:
        scorecard["nearest_highway_km"] = travel.get("highway_access_dist_km")
        for facility in SCORECARD_FACILITIES:
            scorecard[f"nearest_{facility}"] = {
                "name": travel.get(f"nearest_{facility}_name"),
                "road_distance_km": travel.get(f"{facility}_road_distance_km"),
                "drive_time_hours": travel.get(f"{facility}_drive_time_hours"),
            }
    access = _enrichment_row(store.district_access_df, st_name, d_name, code, df)
    if access is not None:
        scorecard["share_villages_within_10km_rail"] = access.get("rail_station_within_10km_pct")
        scorecard["share_villages_within_25km_rail"] = access.get("rail_station_within_25km_pct")
        scorecard["share_villages_within_50km_icd"] = access.get("icd_within_50km_pct")
    return validated_stored_record(DistrictScorecard, scorecard)


# --- Villages ----------------------------------------------------------------

@lru_cache(maxsize=4)
def _read_village_access_cached(path: str, mtime_ns: int, size: int) -> pd.DataFrame:
    # Explicit dtypes: village codes stay text (zero-padded, alphanumeric) on pandas 2 and 3.
    from scripts.analyze.village_access_io import read_village_access as read
    return read(path)


def read_village_access(path: Path) -> pd.DataFrame:
    """A state's village access table, cached per (path, mtime, size); callers get a copy.

    Parquet loads in ~0.05 s for Uttar Pradesh vs ~0.6 s from CSV; a rewritten file has
    a new mtime and is read again.
    """
    stat = path.stat()
    return _read_village_access_cached(str(path), stat.st_mtime_ns, stat.st_size).copy()


def query_villages(store, state: str, district: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """One page of a state's village accessibility table."""
    state = canonical_state(state)
    slug = state.lower().replace(" ", "_")
    parquet = contained_data_path(store.data_dir, "analysis", f"{slug}_village_access.parquet")
    csv = contained_data_path(store.data_dir, "analysis", f"{slug}_village_access.csv")
    if parquet.is_file() and (not csv.is_file() or parquet.stat().st_mtime_ns >= csv.stat().st_mtime_ns):
        df = read_village_access(parquet)
    elif csv.is_file():
        df = read_village_access(csv)
    else:
        raise NotFoundError(f"No village access data found for state '{state}'")
    # State-specific access tables historically omit this required API field.
    df["state"] = state
    if district:
        from server.services.logistics_insights import canonical_district
        name, known = str(canonical_district(store, district, state)[0]), store.districts_df
        df = df[_same(df.district, name)]
        if df.empty and known is not None and not _same(known[known.state.map(clean_state_name) == state].district, name).any():
            raise unknown_district(known, district, state, f"No district of {state} has this name")
    page = df.iloc[offset:offset + limit]
    page = page.astype(object).where(pd.notna(page), None)
    return [validated_stored_record(VillageItem, row) for row in page.to_dict(orient="records")]


def validate_village_map_paths(data_dir: Path, state: str) -> None:
    slug = state.lower().replace(" ", "_")
    contained_data_path(data_dir, "administrative", "villages_parquet", f"{slug}_soi_villages.parquet")
    contained_data_path(data_dir, "analysis", f"{slug}_village_access.parquet")
    contained_data_path(data_dir, "analysis", f"{slug}_village_access.csv")
    contained_data_path(data_dir, "rail", "railway_stations.csv")


def _village_map_data_dir(plot_villages, store) -> Path:
    """Honor store.data_dir, while also respecting an explicit plot_villages.DATA_DIR override in tests."""
    from scripts.clean import standardize
    if plot_villages.DATA_DIR != standardize.DATA_DIR:
        return Path(plot_villages.DATA_DIR)
    if store is not None and hasattr(store, "data_dir"):
        return Path(store.data_dir)
    return Path(plot_villages.DATA_DIR)


def district_villages(state: str, district: str, metric: str | None = None, *, store=None):
    """(LGD state name, village polygons of a district with their accessibility columns)."""
    from scripts.analyze import plot_villages
    state = canonical_state(state)
    if not district.strip():
        raise InvalidRequestError("District must not be blank")
    if metric is not None:
        try:
            plot_villages.validate_metric(metric)
        except ValueError:
            raise InvalidRequestError("Unsupported accessibility metric") from None
    data_dir = _village_map_data_dir(plot_villages, store)
    if store is not None and getattr(store, "districts_df", None) is not None:
        from server.services.logistics_insights import canonical_district
        district, _ = canonical_district(store, district, state)
    validate_village_map_paths(data_dir, state)
    try:
        return state, plot_villages.load_district_villages_gdf(state=state, district=district, data_dir=data_dir)
    except FileNotFoundError:
        raise NotFoundError("Village geometry or district not found") from None
    except ValueError:
        known = getattr(store, "districts_df", None)
        if known is None or _same(known.district, district).any():
            raise NotFoundError("Village geometry or district not found") from None
        raise unknown_district(known, district, state, "Village geometry or district not found") from None


def village_map_html(state: str, district: str, metric: str, *, store=None) -> str:
    from scripts.analyze import plot_villages
    state, villages = district_villages(state, district, metric, store=store)
    data_dir = _village_map_data_dir(plot_villages, store)
    try:
        return plot_villages.generate_leaflet_html(
            gdf=villages, state=state, district=district, metric=metric, data_dir=data_dir)
    except ValueError:
        raise NotFoundError("Village geometry or district not found") from None
