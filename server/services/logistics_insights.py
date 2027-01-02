"""
server/services/logistics_insights.py
Read-only analysis over the committed national tables, for the MCP tools.

Everything here reads data that the producers already published (district
access summaries, Stage 4 travel times, port matrix, modal split, hinterland,
isochrones, village access tables, facility registers) or calls the existing
routing engine. Nothing is written and no producer is imported, so this module
is outside the Stage 4 code closure.

- A metric registry (the Phase 1 ``MetricDefinition`` contract) over one
  district table joined on (state, LGD code), else (state, name).
- District ranking and the Phase 1 district comparison contract.
- Port options for a district, port/MMLP catchments, state profiles.
- Place search, point lookup, facility listings, underserved villages.
- Route-matched toll plazas (the Phase 1 ``TollSummary`` contract, with
  modelled tariffs) and a highway distance matrix.

Distances are geodesic (pyproj.Geod). EPSG:7755 is used only to collect
candidates, never to report a distance (AGENTS.md, "Geometry and distances").
"""

from __future__ import annotations

import difflib
import functools
import math
import re
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np
import pandas as pd

from scripts.clean.dfc_quality import DFC_MODE, station_warnings
from scripts.clean.name_words import named_by
from scripts.clean.port_names import port_label
from scripts.clean.standardize import canonical_port_label, clean_state_name
from scripts.clean.terminal_register import TERMINAL_ID, read_register
from server.services.exceptions import AmbiguousError, DataIntegrityError, DataUnavailableError, InvalidLocationError, PlaceNotFoundError

from server.models.insight_vocabulary import (  # noqa: F401  (re-exported for callers and tests)
    DEFAULT_COMPARISON_WEIGHTS, DETOUR_MIN_EXTRA_KM, DETOUR_RATIO, FACILITY_TYPES, ISOCHRONE_HOURS,
    PLACE_TYPES, ToolInputError, metric_registry,
)
from server.models.insight_vocabulary import DRIVE_FACILITIES as _DRIVE_FACILITIES
from server.models.insight_vocabulary import VILLAGE_FACILITIES as _VILLAGE_FACILITIES


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _check_page(limit: Optional[int], offset: int = 0) -> None:
    """A negative number would cut a list from its other end without a word."""
    if limit is not None and limit < 1:
        raise ToolInputError("limit must be 1 or more")
    if offset < 0:
        raise ToolInputError("offset must not be negative")


def _data_dir(store) -> Path:
    return Path(getattr(store, "data_dir"))


def _mtime(path: Path) -> int:
    return path.stat().st_mtime_ns if path.exists() else 0


def _clean(value: Any) -> Any:
    """JSON-safe scalar: NaN/NA -> None, numpy scalars -> Python."""
    if value is None:
        return None
    if isinstance(value, (np.generic,)):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _round(value: Any, digits: int = 2) -> Optional[float]:
    value = _clean(value)
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _code(value: Any) -> Optional[int]:
    value = _clean(value)
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).casefold()).strip()


def _plain(name: Any) -> str:
    """A district's name for comparing, without case, punctuation, "and" and the word "district": "Pune District" is PUNE,
    "Ri Bhoi" is RI-BHOI, "Lahul and Spiti" is LAHUL & SPITI."""
    return "".join(word for word in _norm(name).split() if word not in ("and", "district"))


def _district_key(state: Any, code: Any, name: Any) -> tuple:
    """(state, LGD code), or (state, NAME) for the few uncoded districts. Never name alone."""
    parsed = _code(code)
    if parsed is not None:
        return (str(state), parsed)
    return (str(state), str(name).strip().upper())


def canonical_state(state: Optional[str]) -> Optional[str]:
    if state is None or not str(state).strip():
        return None
    canon = clean_state_name(str(state).strip())
    if canon is None:
        raise PlaceNotFoundError("Unknown state or UT.")
    return canon


def state_slug(state: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", state.lower()).strip("_")


@functools.lru_cache(maxsize=16)
def _read_csv_cached(path_str: str, mtime_ns: int, str_cols: tuple) -> pd.DataFrame:
    dtype = {col: "string" for col in str_cols}
    return pd.read_csv(path_str, dtype=dtype or None, keep_default_na=False, na_values=[""])


def read_table(data_dir: Path, rel_path: str, str_cols: tuple = ()) -> pd.DataFrame:
    path = Path(data_dir) / rel_path
    if not path.is_file():
        from gisindia4logistics.data_root import DataNotFoundError
        raise DataNotFoundError(path)
    return _read_csv_cached(str(path), _mtime(path), tuple(str_cols))


_GEOD = None


def _geod():
    global _GEOD
    if _GEOD is None:
        from pyproj import Geod
        _GEOD = Geod(ellps="WGS84")
    return _GEOD


def geodesic_km(lon1, lat1, lon2, lat2) -> np.ndarray:
    """WGS84 geodesic distance in km; scalars or broadcastable arrays."""
    arrays = np.broadcast_arrays(*(np.asarray(a, dtype=float) for a in (lon1, lat1, lon2, lat2)))
    _, _, metres = _geod().inv(*(a.ravel() for a in arrays))
    return (np.asarray(metres, dtype=float) / 1000.0).reshape(arrays[0].shape)


# --------------------------------------------------------------------------- #
# Facilities
# --------------------------------------------------------------------------- #

_CODE_COLUMNS = ("hub_code", "station_code", "toll_id", "facility_id")
_NAME_COLUMNS = ("name", "station_name")
_PLACE_COLUMNS = ("city", "district")
_CATEGORY_COLUMNS = ("category", "nh_number", "terminal_type", "status", "node_type", "market_type",
                     "facility_type", "corridor", "toll_type", "hub_type", "zone")
_SKIP_DETAIL = {"latitude", "longitude", "state", "source_url", "coord_precision", "operator",
                *_CODE_COLUMNS, *_NAME_COLUMNS}

_FACILITY_CACHE: dict[tuple, pd.DataFrame] = {}
_FACILITY_LOCK = threading.Lock()


def _register(store, facility_type: str) -> Optional[pd.DataFrame]:
    """The table behind a facility type; None when its file is not in the loaded data."""
    kind, name = FACILITY_TYPES[facility_type]["source"]
    return (getattr(store, "hubs_dict", None) or {}).get(name) if kind == "hub" else getattr(store, name, None)


def _need_register(store, facility_type: str) -> None:
    """A missing file must not read as "there are none"."""
    if _register(store, facility_type) is None:
        raise DataUnavailableError(f"The loaded data has no file for this facility type: {FACILITY_TYPES[facility_type]['label']}.")


def _facility_frame(store) -> pd.DataFrame:
    """All facility registers in one frame (type, code, name, state, place, lat, lon, ...)."""
    hubs = getattr(store, "hubs_dict", {}) or {}
    key = (id(store), id(hubs), id(getattr(store, "rail_stations_df", None)),
           id(getattr(store, "toll_plazas_df", None)), id(getattr(store, "freight_terminals_df", None)))
    with _FACILITY_LOCK:
        if key in _FACILITY_CACHE:
            return _FACILITY_CACHE[key]
    parts = []
    for ftype in FACILITY_TYPES:
        df = _register(store, ftype)
        if df is None or len(df) == 0:
            continue
        cols = list(df.columns)
        code_col = next((c for c in _CODE_COLUMNS if c in cols), None)
        name_col = next((c for c in _NAME_COLUMNS if c in cols), None)
        place_col = next((c for c in _PLACE_COLUMNS if c in cols), None)
        frame = pd.DataFrame({
            "type": ftype,
            "code": df[code_col].astype("string") if code_col else pd.Series(pd.NA, index=df.index, dtype="string"),
            "name": df[name_col].astype("string") if name_col else "",
            "state": df["state"].astype("string") if "state" in cols else pd.NA,
            "place": df[place_col].astype("string") if place_col else pd.NA,
            "latitude": pd.to_numeric(df["latitude"], errors="coerce") if "latitude" in cols else np.nan,
            "longitude": pd.to_numeric(df["longitude"], errors="coerce") if "longitude" in cols else np.nan,
            "coord_precision": df["coord_precision"].astype("string") if "coord_precision" in cols else pd.NA,
            "operator": df["operator"].astype("string") if "operator" in cols else pd.NA,
            "source_url": df["source_url"].astype("string") if "source_url" in cols else pd.NA,
        })
        category_cols = [c for c in _CATEGORY_COLUMNS if c in cols]
        frame["category_text"] = (df[category_cols].astype("string").fillna("").agg(" ".join, axis=1)
                                  if category_cols else "")
        detail_cols = [c for c in cols if c not in _SKIP_DETAIL and c not in _PLACE_COLUMNS]
        frame["details"] = [
            {c: _clean(v) for c, v in zip(detail_cols, row) if _clean(v) not in (None, "")}
            for row in df[detail_cols].itertuples(index=False, name=None)
        ] if detail_cols else [{} for _ in range(len(df))]
        if "unlocode" in cols:
            frame["alt_code"] = df["unlocode"].astype("string")
        elif "former_station_code" in cols:  # AWB still finds Chhatrapati Sambhajinagar (CPSN)
            frame["alt_code"] = df["former_station_code"].astype("string")
        else:
            frame["alt_code"] = pd.Series(pd.NA, index=df.index, dtype="string")
        parts.append(frame)
    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    if len(out):
        out["name_norm"] = out["name"].fillna("").map(_norm)
        out["code_norm"] = out["code"].fillna("").map(_norm)
        out["alt_norm"] = out["alt_code"].fillna("").map(_norm)
    with _FACILITY_LOCK:
        if len(_FACILITY_CACHE) > 4:
            _FACILITY_CACHE.clear()
        _FACILITY_CACHE[key] = out
    return out


def _facility_record(row: pd.Series) -> dict[str, Any]:
    record = {
        "type": row["type"],
        "type_label": FACILITY_TYPES[row["type"]]["label"],
        "code": _clean(row["code"]),
        "name": _clean(row["name"]),
        "state": _clean(row["state"]),
        "place": _clean(row["place"]),
        "latitude": _round(row["latitude"], 5),
        "longitude": _round(row["longitude"], 5),
        "coord_precision": _clean(row["coord_precision"]),
        "operator": _clean(row["operator"]),
        "details": row["details"],
        "source_url": _clean(row["source_url"]),
    }
    if _clean(row.get("alt_code")):
        record["former_code" if row["type"] == "rail_station" else "unlocode"] = _clean(row["alt_code"])
    return {k: v for k, v in record.items() if v not in (None, {}, "")}


def _nh_keys(text: Any) -> set[str]:
    """{'48', '44'} for 'NH48;NH 44' - NH numbers without the prefix, for matching."""
    keys = set()
    for part in re.split(r"[;,/|]+", str(text or "")):
        key = re.sub(r"[^0-9a-z]", "", part.casefold())
        key = key[2:] if key.startswith("nh") else key
        if key:
            keys.add(key)
    return keys


def list_facilities(store, facility_type: str, state: Optional[str] = None, query: Optional[str] = None,
                    category: Optional[str] = None, limit: int = 25, offset: int = 0) -> dict[str, Any]:
    """Facilities of one type, filtered by state, name/code/place text and category."""
    if facility_type not in FACILITY_TYPES:
        raise ToolInputError(f"facility_type must be one of: {', '.join(FACILITY_TYPES)}")
    _check_page(limit, offset)
    _need_register(store, facility_type)
    frame = _facility_frame(store)
    rows = frame[frame["type"] == facility_type]
    canon = canonical_state(state)
    if canon:
        rows = rows[rows["state"].fillna("") == canon]
    if query and query.strip():
        q = _norm(query)
        hay = rows["name_norm"] + " " + rows["code_norm"] + " " + rows["alt_norm"] + " " + rows["place"].fillna("").map(_norm)
        rows = rows[hay.str.contains(re.escape(q), regex=True)]
    if category and category.strip():
        if facility_type == "toll_plaza":
            want = _nh_keys(category)
            rows = rows[rows["details"].map(lambda d: bool(want & _nh_keys(d.get("nh_number"))))]
        else:
            rows = rows[rows["category_text"].map(_norm).str.contains(re.escape(_norm(category)), regex=True)]
    rows = rows.sort_values(["state", "name"], kind="mergesort", na_position="last")
    total = len(rows)
    page = rows.iloc[offset:offset + limit]
    items = [_facility_record(r) for _, r in page.iterrows()]
    return {
        "facility_type": facility_type,
        "facility_label": FACILITY_TYPES[facility_type]["label"],
        "state": canon,
        "total_matches": total,
        "returned": len(items),
        "offset": offset,
        "truncated": offset + len(items) < total,
        "facilities": items,
        "notes": _facility_notes(facility_type),
    }


def _facility_notes(facility_type: str) -> list[str]:
    notes = []
    if facility_type in ("icd", "icp", "fci_depot", "mmlp", "iw_terminal"):
        notes.append("coord_precision says what a point represents: site, station, village, town, city "
                     "(approximate) or unverified. Treat city-level points as approximate.")
    if facility_type == "toll_plaza":
        notes.append("Toll plazas are clustered OpenStreetMap toll booths (ODbL); names may be synthesised "
                     "from the district; no tariffs.")
    if facility_type == "rail_station":
        notes.append("Station register: OpenStreetMap 2026 (ODbL), with stations OpenStreetMap lacks kept from the "
                     "2016 DataMeet table (match_method baseline); states from Survey of India polygons; "
                     "NSG categories from a community roster.")
    return notes


# --------------------------------------------------------------------------- #
# Districts: master table and metric registry
# --------------------------------------------------------------------------- #

_TABLE_CACHE: dict[tuple, pd.DataFrame] = {}
_TABLE_LOCK = threading.Lock()


def _with_key(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["_key"] = [_district_key(s, c, d) for s, c, d in zip(df["state"], df["district_code"], df["district"])]
    duplicated = df["_key"].duplicated(keep=False)
    if duplicated.any():
        raise DataIntegrityError(f"duplicate district keys: {df.loc[duplicated, '_key'].tolist()[:5]}")
    return df


def district_table(store) -> pd.DataFrame:
    """One row per current district: population, area, access, drive times, ports, modal split."""
    data_dir = _data_dir(store)
    key = (id(store), str(data_dir), id(getattr(store, "districts_df", None)),
           id(getattr(store, "district_access_df", None)), id(getattr(store, "travel_time_df", None)))
    with _TABLE_LOCK:
        if key in _TABLE_CACHE:
            return _TABLE_CACHE[key]
    base = store.districts_df
    if base is None or base.empty:
        raise DataIntegrityError("District table is unavailable")
    keep = [c for c in ("state", "district", "district_code", "pop_2011", "pop_2026_projected",
                        "villages", "area_sqkm", "subdistrict_count", "method") if c in base.columns]
    table = _with_key(base[keep].rename(columns={"pop_2011": "population", "method": "population_method"}))
    area = pd.to_numeric(table.get("area_sqkm"), errors="coerce")
    pop = pd.to_numeric(table.get("population"), errors="coerce") if "population" in table.columns else pd.Series(np.nan, index=table.index)
    table["population_density_per_sqkm"] = (pop / area).where(area > 0)

    joins = []
    access = getattr(store, "district_access_df", None)
    if access is not None:
        access = access[access["district"] != "__STATE__"].drop(
            columns=[c for c in ("census2011_population",) if c in access.columns])
        if "villages" in access.columns:  # the population file leaves out those just outside the outline (islets)
            table = table.drop(columns="villages", errors="ignore")
        joins.append(access)
    travel = getattr(store, "travel_time_df", None)
    if travel is not None:
        joins.append(travel.drop(columns=[c for c in ("pop_2011",) if c in travel.columns]))
    matrix = getattr(store, "port_matrix_df", None)
    if matrix is not None:
        joins.append(matrix)
    for rel in ("analysis/district_freight_modal_split.csv", "analysis/district_port_hinterland_catchment.csv"):
        path = data_dir / rel
        if path.is_file():
            extra = read_table(data_dir, rel)
            joins.append(extra.drop(columns=[c for c in ("pop_2011", "is_island") if c in extra.columns]))
    for frame in joins:
        frame = _with_key(frame)
        new_cols = [c for c in frame.columns if c not in table.columns or c == "_key"]
        table = table.merge(frame[new_cols], on="_key", how="left", validate="one_to_one")
    with _TABLE_LOCK:
        if len(_TABLE_CACHE) > 4:
            _TABLE_CACHE.clear()
        _TABLE_CACHE[key] = table
    return table


def _need_columns(table: pd.DataFrame, what: str, *columns: str) -> None:
    """Columns come from published files. Without the file they are missing, which is not the same as blank."""
    if any(column not in table.columns for column in columns):
        raise DataUnavailableError(f"The loaded data has no file with these figures: {what}.")


def _metric(key: str) -> dict[str, Any]:
    registry = metric_registry()
    if key not in registry:
        raise ToolInputError(f"Unknown metric. Registered metrics: {', '.join(registry)}")
    return registry[key]


def detour_caveat(road_km: Any, straight_km: Any) -> Optional[str]:
    """Caveat text when a modelled road distance is implausibly long against the straight line, else None."""
    road, straight = _clean(road_km), _clean(straight_km)
    if road is None or straight is None or float(straight) <= 0:
        return None
    road, straight = float(road), float(straight)
    if road > DETOUR_RATIO * straight and road - straight > DETOUR_MIN_EXTRA_KM:
        return (f"long_detour: the modelled road route ({road:,.0f} km) is {road / straight:.1f}x the straight "
                f"line ({straight:,.0f} km); terrain, water, a border or a road missing from the strategic highway graph. "
                "Treat as indicative.")
    return None


@functools.lru_cache(maxsize=4)
def _dfc_warnings_cached(data_dir: Path, stamp: tuple) -> dict[tuple, str]:
    """Only a winning DFC price affects the published savings, emissions and mode counts."""
    from scripts.analyze.producer_io import district_dfc_station

    modal = read_table(data_dir, "analysis/district_freight_modal_split.csv")
    winners = modal.loc[modal["optimal_mode"] == DFC_MODE]
    if winners.empty:
        return {}
    nearest = district_dfc_station(winners, data_dir)
    if nearest is None:
        return {}
    warnings = station_warnings(read_table(data_dir, "rail/dfc_stations.csv"))
    return {_district_key(row.state, row.district_code, row.district): warnings[name]
            for row, name in zip(winners.itertuples(), nearest["dfc_station_name"]) if name in warnings}


def _dfc_caveats(store, table: pd.DataFrame) -> pd.Series:
    root = _data_dir(store)
    stamp = tuple(_mtime(root / path) for path in ("analysis/district_freight_modal_split.csv", "rail/dfc_stations.csv",
                                                   "administrative/india_districts_lgd.parquet", "administrative/india_districts_lgd.geojson"))
    warnings = _dfc_warnings_cached(root, stamp) if stamp[0] and stamp[1] else {}
    return pd.Series([warnings.get(k) for k in table["_key"]], index=table.index, dtype=object)


def _metric_caveats(store, table: pd.DataFrame, metric: dict[str, Any]) -> pd.Series:
    """One caveat per district when the selected figure depends on uncertain evidence."""
    if metric["key"] == "modal_shift_savings_pct":
        return _dfc_caveats(store, table)
    none = pd.Series([None] * len(table), index=table.index, dtype=object)
    for suffix in ("_drive_time_hours", "_road_distance_km"):
        if metric["key"].endswith(suffix):
            facility = metric["key"][: -len(suffix)]
            road, straight = f"{facility}_road_distance_km", f"{facility}_straight_km"
            if facility not in _DRIVE_FACILITIES or road not in table or straight not in table:
                return none
            return pd.Series([detour_caveat(r, s) for r, s in zip(table[road], table[straight])],
                             index=table.index, dtype=object)
    return none


def _metric_values(table: pd.DataFrame, metric: dict[str, Any]) -> pd.Series:
    column = metric["source_column"]
    _need_columns(table, metric["label"], column)
    return pd.to_numeric(table[column], errors="coerce")


def _percentile_of(values: Iterable[float], reference: pd.Series, higher_is_better: bool) -> list[Optional[float]]:
    """Direction-adjusted mid-rank percentile of each value within the reference distribution."""
    ref = np.sort(reference.dropna().to_numpy(dtype=float))
    if not higher_is_better:
        ref = np.sort(-ref)
    n = len(ref)
    out = []
    for value in values:
        if value is None or n == 0 or (isinstance(value, float) and math.isnan(value)):
            out.append(None)
            continue
        x = float(value) if higher_is_better else -float(value)
        below = np.searchsorted(ref, x, side="left")
        equal = np.searchsorted(ref, x, side="right") - below
        out.append(round(100.0 * (below + 0.5 * equal) / n, 1))
    return out


def _district_identity(row: pd.Series) -> dict[str, Any]:
    return {"state": _clean(row["state"]), "district": _clean(row["district"]),
            "district_code": _code(row["district_code"])}


@functools.lru_cache(maxsize=2)
def _district_aliases_cached(path_str: str, mtime_ns: int) -> dict[str, list[tuple[str, str]]]:
    frame = pd.read_csv(path_str, comment="#", dtype=str)
    out: dict[str, list[tuple[str, str]]] = {}
    for alias, state, district in zip(frame["alias"], frame["state"], frame["district"]):
        out.setdefault(_plain(alias), []).append((str(state), str(district)))
    return out


@functools.lru_cache(maxsize=2)
def _district_aliases_frame_cached(path_str: str, mtime_ns: int) -> pd.DataFrame:
    frame = pd.read_csv(path_str, comment="#", dtype=str)
    return pd.DataFrame({
        "alias": frame["alias"].astype(str).str.strip(),
        "alias_norm": frame["alias"].map(_norm),
        "state": frame["state"].astype(str).str.strip(),
        "district_upper": frame["district"].astype(str).str.strip().str.upper(),
    })


def _district_aliases_frame(store) -> pd.DataFrame:
    path = _data_dir(store) / "aliases" / "district_aliases.csv"
    if not path.is_file():
        return pd.DataFrame(columns=["alias", "alias_norm", "state", "district_upper"])
    return _district_aliases_frame_cached(str(path), _mtime(path))


def _district_name_targets(store, name: str) -> list[tuple[str, str]]:
    """(state, LGD district) pairs a common or former name stands for: the alias table and Census 2011 names."""
    q = _plain(name)
    targets = []
    path = _data_dir(store) / "aliases" / "district_aliases.csv"
    if path.is_file():
        targets += _district_aliases_cached(str(path), _mtime(path)).get(q, [])
    base = getattr(store, "districts_df", None)
    if base is not None and not base.empty and {"state", "district", "district_code"}.issubset(base.columns):
        names = {
            _district_key(state, code, district): (str(state), str(district))
            for state, code, district in zip(base["state"], base["district_code"], base["district"])
        }
        targets += [names[key] for key, former in _former_district_names(store).items()
                    if _plain(former) == q and key in names]
    return list(dict.fromkeys(targets))


def canonical_district(store, district: Any, state: Optional[str] = None) -> tuple[Any, Optional[str]]:
    """(district, state) with a common or former name replaced by the LGD one ('Kutch' -> 'KACHCHH').

    A name that already is a district (of the state, when one is given) comes back as LGD spells it if more than its
    capitals differ ("Bengaluru Urban"); a code, or a name standing for several districts, is returned unchanged. The
    state is filled in when the name settles it. A name that is one district's and was another's needs the state (see
    ``refuse_shared_name``).
    """
    if not isinstance(district, str) or not district.strip() or district.strip().isdigit():
        return district, state
    base = getattr(store, "districts_df", None)
    if base is None or base.empty or not hasattr(store, "data_dir") or not {"state", "district"}.issubset(base.columns):
        return district, state  # a partial store (tests, a store still loading): names go through as given
    canon = canonical_state(state)
    q = _plain(district)
    rows = base if canon is None else base[base["state"].map(clean_state_name) == canon]
    named = rows[rows["district"].fillna("").map(_plain) == q] if q else ()
    if len(named):
        if canon is None:
            refuse_shared_name(store, district)
        lgd = str(named["district"].iloc[0]).strip()
        if lgd.casefold() == district.strip().casefold():
            return district.strip(), state
        return lgd, state if canon or len(named) > 1 else str(named["state"].iloc[0])
    targets = [t for t in _district_name_targets(store, district) if canon is None or t[0] == canon]
    if len(targets) != 1:
        return district, state
    return targets[0][1], state if canon else targets[0][0]


def refuse_shared_name(store, district: str) -> None:
    """Stop for a name without a state that is a district's and also the common or former name of another one.

    Aurangabad is a district of Bihar, and the one in Maharashtra had this name until 2023: taking the first would answer
    for the wrong end of the country without a word. Namchi in Sikkim was the South District, and Delhi has a district South.
    """
    base = getattr(store, "districts_df", None)
    if base is None or base.empty or not hasattr(store, "data_dir") or not {"state", "district"}.issubset(base.columns):
        return
    now = [(str(s), str(d)) for s, d in zip(base["state"], base["district"]) if _plain(d) == _plain(district)]
    before = [t for t in _district_name_targets(store, district) if t not in now]
    if len(now) == 1 and before:
        codes = {(str(s), str(d)): _code(c) for s, d, c in zip(base["state"], base["district"], base.get("district_code", pd.Series(index=base.index)))}
        raise AmbiguousError("Two districts have or had this name. Give the state.", candidates=[
            {"district": d, "state": s, "district_code": codes.get((s, d))} for s, d in (*now, *before)])


def district_anywhere(store, district: str) -> str:
    """The LGD name this is in any state, or the name itself: tells a wrong state from an unknown name."""
    try:
        return str(canonical_district(store, district)[0])
    except AmbiguousError as shared:
        return str(shared.candidates[0]["district"])


def canonical_location(store, ref: Any) -> Any:
    """A route location object with a district's common or former name replaced (see canonical_district)."""
    if isinstance(ref, dict) and ref.get("type") == "district" and ref.get("district"):
        district, state = canonical_district(store, ref["district"], ref.get("state"))
        return {**ref, "district": district, **({"state": state} if state else {})}
    return ref


def resolve_district(store, district: Optional[str] = None, state: Optional[str] = None,
                     district_code: Optional[int] = None) -> pd.Series:
    """The district-table row for a name/code (+ state), via the shared LGD resolver."""
    from server.models.phase1 import DistrictLocation
    from server.services.location_resolver import get_location_resolver

    if isinstance(district, str) and district.strip().isdigit() and district_code is None:
        district_code, district = int(district.strip()), None
    if district_code is None:
        district, state = canonical_district(store, district, state)
    canon = canonical_state(state)
    try:
        loc = DistrictLocation(district=district, district_code=district_code, state=canon)
    except ValueError:                  # the text of the model would repeat the values
        raise InvalidLocationError("Give the name of a district or its LGD code") from None
    table = district_table(store)
    resolved = get_location_resolver().resolve(loc, store)
    key = _district_key(resolved.state, resolved.district_code, resolved.district)
    match = table[table["_key"] == key]
    if match.empty:
        raise PlaceNotFoundError(f"District '{resolved.district}' has no row in the district table.")
    return match.iloc[0]


def rank_districts(store, metric: str, state: Optional[str] = None, order: str = "best",
                   limit: int = 10) -> dict[str, Any]:
    """Districts ranked by one registered metric, nationally or within a state."""
    definition = _metric(metric)
    if order not in ("best", "worst"):
        raise ToolInputError("order must be 'best' or 'worst'")
    _check_page(limit)
    table = district_table(store)
    values = _metric_values(table, definition)
    higher = definition["direction"] == "higher_is_better"
    national = pd.Series(_percentile_of(values, values, higher), index=table.index, dtype="float64")
    canon = canonical_state(state)
    scope = table if canon is None else table[table["state"] == canon]
    if canon and scope.empty:
        raise PlaceNotFoundError(f"No districts found for state '{canon}'.")
    scope_values = values.loc[scope.index]
    state_pct = {}
    for st, idx in scope.groupby("state").groups.items():
        state_pct.update(dict(zip(idx, _percentile_of(values.loc[idx], values.loc[idx], higher))))
    ranked = scope_values.dropna().sort_values(ascending=not higher if order == "best" else higher, kind="mergesort")
    caveats = _metric_caveats(store, table, definition)
    rows = []
    for position, idx in enumerate(ranked.index[:limit], start=1):
        row = table.loc[idx]
        item = {
            "rank": position, **_district_identity(row),
            "value": _round(values.loc[idx], 2), "unit": definition["unit"],
            "national_percentile": _clean(national.loc[idx]), "state_percentile": _clean(state_pct.get(idx)),
            "population": _code(row.get("population")),
        }
        if caveats.loc[idx]:
            item["caveat"] = caveats.loc[idx]
        rows.append(item)
    notes = ["Percentiles are direction-adjusted: 100 is best nationally (or within the state)."]
    flagged = int(caveats.loc[scope.index].notna().sum())
    if flagged and metric == "modal_shift_savings_pct":
        notes.append(f"Savings in {flagged} district(s) in scope depend on unconfirmed DFC stations. Check the station named in each caveat.")
    elif flagged:
        notes.append(f"{flagged} district(s) in scope have a modelled route over {DETOUR_RATIO:g}x the straight line; "
                     "their rows carry a 'caveat'.")
    return {
        "metric": definition, "scope": canon or "India", "order": order,
        "districts_with_values": int(scope_values.notna().sum()), "districts_without_values": int(scope_values.isna().sum()),
        "districts": rows, "notes": notes,
    }


def compare_districts(store, request: dict[str, Any]) -> dict[str, Any]:
    """The Phase 1 district comparison contract over the metric registry."""
    from server.models.phase1 import DistrictComparisonRequest, DistrictComparisonResponse
    from server.services.routing_facade import metadata_for_store

    req = DistrictComparisonRequest.model_validate(request)
    metrics = req.metrics or list(DEFAULT_COMPARISON_WEIGHTS)
    definitions = [_metric(m) for m in metrics]
    if len(set(metrics)) != len(metrics):
        raise ToolInputError("metrics are repeated")
    weights = dict(req.weights) if req.weights else {m: _metric(m)["default_weight"] for m in metrics}
    unknown = set(weights) - set(metrics)
    if unknown:
        raise ToolInputError("weights may only name metrics that are compared (listed in metrics)")
    if any(not math.isfinite(w) or w < 0 for w in weights.values()) or sum(weights.values()) <= 0:
        raise ToolInputError("weights must be non-negative and not all zero")
    total = sum(weights.get(m, 0.0) for m in metrics)
    weights = {m: weights.get(m, 0.0) / total for m in metrics}

    table = district_table(store)
    rows, seen = [], set()
    for ref in req.districts:
        row = resolve_district(store, ref.district, ref.state, ref.district_code)
        if row["_key"] in seen:
            raise ToolInputError(f"District '{row['district']}' ({row['state']}) is listed twice")
        seen.add(row["_key"])
        rows.append(row)

    caveats = {d["key"]: _metric_caveats(store, table, d) for d in definitions}
    items = []
    for row in rows:
        metric_results, available = [], {}
        for definition in definitions:
            values = _metric_values(table, definition)
            higher = definition["direction"] == "higher_is_better"
            raw = _clean(values.loc[row.name])
            in_state = values[table["state"] == row["state"]]
            effective = raw
            if raw is None and req.missing_value_policy in ("state_median", "national_median"):
                pool = in_state if req.missing_value_policy == "state_median" else values
                effective = _clean(pool.median())
            national_pct = _percentile_of([effective], values, higher)[0] if effective is not None else None
            state_pct = _percentile_of([effective], in_state, higher)[0] if effective is not None else None
            score = national_pct
            if raw is None and req.missing_value_policy == "worst_score":
                score = 0.0
            if score is not None:
                available[definition["key"]] = score
            metric_results.append({
                "metric": definition["key"], "label": definition["label"], "raw_value": _round(raw, 3),
                "unit": definition["unit"], "national_percentile": national_pct, "state_percentile": state_pct,
                "score": _round(score, 1), "caveat": caveats[definition["key"]].loc[row.name],
            })
        used = {k: weights[k] for k in available if weights[k] > 0}
        overall = (sum(available[k] * w for k, w in used.items()) / sum(used.values())) if used else None
        scored = [m for m in metric_results if m["score"] is not None]
        strengths = [_describe(m) for m in sorted(scored, key=lambda m: -m["score"]) if m["score"] >= 70][:3]
        gaps = [_describe(m) for m in sorted(scored, key=lambda m: m["score"]) if m["score"] <= 30][:3]
        items.append({**_district_identity(row), "overall_score": _round(overall, 1), "rank": None,
                      "metrics": metric_results, "strengths": strengths, "gaps": gaps})
    order = sorted(range(len(items)), key=lambda i: (items[i]["overall_score"] is None, -(items[i]["overall_score"] or 0)))
    ranked = []
    for position, i in enumerate(order, start=1):
        items[i]["rank"] = position if items[i]["overall_score"] is not None else None
        ranked.append(items[i])
    response = DistrictComparisonResponse(
        districts=ranked, weights_used={k: round(v, 4) for k, v in weights.items()},
        missing_value_policy=req.missing_value_policy, cohort_size=len(ranked),
        metadata=metadata_for_store(store).model_copy(update={"model_version": "district-comparison-v1"}),
    )
    return response.model_dump(mode="json")


def _describe(metric: dict[str, Any]) -> str:
    value = metric["raw_value"]
    shown = "no data" if value is None else (f"{value:,.0f}" if abs(value) >= 1000 else f"{value:g}")
    return f"{metric['label']}: {shown} {metric['unit']} (score {metric['score']:.0f}/100)"


# --------------------------------------------------------------------------- #
# Ports and catchments
# --------------------------------------------------------------------------- #

def _major_ports() -> dict[str, str]:
    """Matrix column slug -> canonical port name, for the 12 IPA major ports."""
    from scripts.analyze.port_hinterland_model import PORT_MATRIX_DATA
    return {column[len("drive_hours_to_"):]: name for column, (name, _) in PORT_MATRIX_DATA.items()}


def _commercial_ports() -> dict[str, str]:
    """Matrix column slug -> canonical port name, for all 22 commercial ports."""
    from scripts.analyze.port_hinterland_model import ALL_COMMERCIAL_PORT_COLUMNS
    return {column[len("drive_hours_to_"):]: name for column, name in ALL_COMMERCIAL_PORT_COLUMNS.items()}


def _resolve_port_in(store, port: str, catalog: dict[str, str], label_desc: str) -> tuple[str, str]:
    by_name = {_norm(name): slug for slug, name in catalog.items()}
    label = port_label(port, _data_dir(store))
    if _norm(label) in by_name:
        slug = by_name[_norm(label)]
        return slug, catalog[slug]
    frame = _facility_frame(store)
    ports = frame[frame["type"] == "port"]
    q, slugs = _norm(port), list(catalog)
    hit = ports[(ports["code_norm"] == q) | (ports["alt_norm"] == q)] if q else ports.iloc[:0]
    found = {by_name[_norm(name)] for name in hit["name"] if _norm(name) in by_name} or {
        slugs[i] for i in named_by(port, catalog.values())}
    if len(found) == 1:
        slug = found.pop()
        return slug, catalog[slug]
    raise PlaceNotFoundError(
        f"{'The name fits several' if found else 'Not one'} of the {label_desc} in the drive-time matrix: "
        f"{', '.join(name for slug, name in catalog.items() if not found or slug in found)}.")


def resolve_major_port(store, port: str) -> tuple[str, str]:
    """(slug, canonical name) of a major port from a name, alias, UN/LOCODE or hub code."""
    return _resolve_port_in(store, port, _major_ports(), "12 major ports")


def resolve_commercial_port(store, port: str) -> tuple[str, str]:
    """(slug, canonical name) of any of the 22 commercial ports from name, alias, UN/LOCODE or hub code."""
    return _resolve_port_in(store, port, _commercial_ports(), "22 commercial ports")


def port_options(store, district: str, state: Optional[str] = None) -> dict[str, Any]:
    """All 12 major ports and 22 commercial ports by drive time from a district, plus hinterland and modal split."""
    row = resolve_district(store, district, state)
    _need_columns(district_table(store), "drive times to the ports, hinterland and modal split", "port_drive_time_hours",
                  *(f"drive_hours_to_{slug}" for slug in _major_ports()), "primary_port", "optimal_mode")
    majors = _major_ports()
    all_ports = _commercial_ports()
    frame = _facility_frame(store)
    port_rows = frame[frame["type"] == "port"]
    port_points = {_norm(r["name"]): (r["longitude"], r["latitude"]) for _, r in port_rows.iterrows()}
    points = _district_points(store)
    origin = points[points["_key"] == row["_key"]]

    def _port_entry(slug: str, name: str) -> dict[str, Any]:
        hours = _round(row.get(f"drive_hours_to_{slug}"), 2)
        km = _round(row.get(f"road_km_to_{slug}"), 1)
        option = {"port": name, "drive_time_hours": hours, "road_distance_km": km}
        target = port_points.get(_norm(name))
        if target is not None and not origin.empty and pd.notna(target[0]):
            straight = float(geodesic_km(origin["longitude"].iloc[0], origin["latitude"].iloc[0], *target))
            option["straight_line_km"] = round(straight, 1)
            if detour_caveat(km, straight):
                option["caveat"] = detour_caveat(km, straight)
        return option

    ports = [_port_entry(slug, name) for slug, name in majors.items()]
    ports.sort(key=lambda p: (p["drive_time_hours"] is None, p["drive_time_hours"] or 0))
    commercial = [
        _port_entry(slug, name) for slug, name in all_ports.items()
        if f"drive_hours_to_{slug}" in row.index
    ]
    commercial.sort(key=lambda p: (p["drive_time_hours"] is None, p["drive_time_hours"] or 0))
    island = bool(_clean(row.get("is_island")))
    nearest_any = {
        "port": _clean(row.get("nearest_port_name")),
        "drive_time_hours": _round(row.get("port_drive_time_hours")),
        "road_distance_km": _round(row.get("port_road_distance_km"), 1),
        "straight_line_km": _round(row.get("port_straight_km"), 1),
    }
    if detour_caveat(row.get("port_road_distance_km"), row.get("port_straight_km")):
        nearest_any["caveat"] = detour_caveat(row.get("port_road_distance_km"), row.get("port_straight_km"))
    result = {
        **_district_identity(row),
        "population": _code(row.get("population")),
        "is_island": island,
        "major_ports_by_drive_time": ports,
        "all_commercial_ports_by_drive_time": commercial,
        "nearest_port_any": nearest_any,
        "hinterland": {
            "primary_port": _clean(row.get("primary_port")),
            "primary_probability": _round(row.get("primary_port_probability"), 3),
            "secondary_port": _clean(row.get("secondary_port")),
            "secondary_probability": _round(row.get("secondary_port_probability"), 3),
            "category": _clean(row.get("hinterland_category")),
            "contestability_index": _round(row.get("contestability_index"), 3),
        },
        "modal_split_to_target_port": {
            "target_port": _clean(row.get("target_port")),
            "optimal_mode": _clean(row.get("optimal_mode")),
            "road_cost_per_ton_inr": _round(row.get("road_cost_per_ton_inr"), 1),
            "rail_cost_per_ton_inr": _round(row.get("rail_cost_per_ton_inr"), 1),
            "dfc_cost_per_ton_inr": _round(row.get("dfc_cost_per_ton_inr"), 1),
            "modal_shift_savings_pct": _round(row.get("modal_shift_savings_pct"), 1),
        },
        "notes": [
            "Drive times are modelled National Highway times (no congestion, port gates or border waits).",
            "Hinterland probabilities come from an uncalibrated Huff gravity model (alpha 0.85, beta 1.65).",
            "Freight costs use illustrative parameters, not tariffs; use gis_calculate_intermodal_freight_cost to "
            "change them.",
        ],
    }
    if result["modal_split_to_target_port"]["dfc_cost_per_ton_inr"] is not None and not origin.empty:
        from server.services.freight import dfc_access
        _, caution = dfc_access(store, float(origin["longitude"].iloc[0]), float(origin["latitude"].iloc[0]))
        if caution:
            result["notes"].append(caution)
    if island:
        result["notes"].insert(0, "Island district: mainland road routes do not apply.")
    return result


@functools.lru_cache(maxsize=2)
def _district_points_cached(path_str: str, mtime_ns: int):
    import geopandas as gpd
    gdf = gpd.read_parquet(path_str, columns=["state", "district", "district_code", "geometry"])
    # Compute representative points in EPSG:7755 and transform back to WGS84 so
    # district coordinates match LocationResolver and Stage 4 identically.
    points = gdf.to_crs(7755).geometry.representative_point().to_crs(4326)
    return pd.DataFrame({
        "_key": [_district_key(s, c, d) for s, c, d in zip(gdf["state"], gdf["district_code"], gdf["district"])],
        "longitude": points.x.to_numpy(), "latitude": points.y.to_numpy(),
    })


def _district_points(store) -> pd.DataFrame:
    path = _data_dir(store) / "administrative" / "india_districts_lgd.parquet"
    return _district_points_cached(str(path), _mtime(path))


def facility_catchment(store, facility: str, max_hours: float, facility_type: str = "port",
                       limit: int = 50) -> dict[str, Any]:
    """Districts within a drive time of a commercial port (matrix) or an MMLP (precomputed isochrones)."""
    if facility_type not in ("port", "mmlp"):
        raise ToolInputError("facility_type must be 'port' or 'mmlp'")
    if not (0 < max_hours <= 48):
        raise ToolInputError("max_hours must be greater than 0 and at most 48")
    _check_page(limit)
    table = district_table(store)
    if facility_type == "port":
        slug, name = resolve_commercial_port(store, facility)
        col = f"drive_hours_to_{slug}"
        _need_columns(table, f"drive times to {name}", col)
        hours = pd.to_numeric(table[col], errors="coerce")
        inside = table[hours <= max_hours].assign(_hours=hours[hours <= max_hours]).sort_values("_hours")
        method = "Modelled National Highway drive time from each district's representative point (port matrix)."
    else:
        if float(max_hours) not in ISOCHRONE_HOURS:
            raise ToolInputError(f"For MMLPs max_hours must be one of {', '.join(f'{h:g}' for h in ISOCHRONE_HOURS)} "
                             "(precomputed isochrones)")
        name, polygon = _mmlp_isochrone(store, facility, float(max_hours))
        import shapely
        points = _district_points(store)
        within = shapely.contains_xy(polygon, points["longitude"].to_numpy(), points["latitude"].to_numpy())
        keys = set(points.loc[within, "_key"])
        inside = table[table["_key"].isin(keys)].assign(_hours=np.nan).sort_values(["state", "district"])
        method = ("District representative point inside the precomputed approximate highway catchment "
                  "(land-clipped concave hull + 8 km buffer); an approximation, not door-to-door reachability.")
    population = pd.to_numeric(inside["population"], errors="coerce")
    pop_2026 = (pd.to_numeric(inside["pop_2026_projected"], errors="coerce")
                if "pop_2026_projected" in inside.columns else pd.Series(np.nan, index=inside.index))
    by_state = (inside.assign(population=population).groupby("state")
                .agg(districts=("district", "count"), population=("population", "sum"))
                .sort_values("population", ascending=False).reset_index())
    districts = [{**_district_identity(r), "drive_time_hours": _round(r["_hours"]),
                  "population": _code(r.get("population"))} for _, r in inside.head(limit).iterrows()]
    out = {
        "facility": name, "facility_type": facility_type, "max_hours": max_hours, "method": method,
        "district_count": len(inside), "population_total": int(population.sum()) if len(inside) else 0,
        "by_state": [{"state": r["state"], "districts": int(r["districts"]), "population": int(r["population"])}
                     for _, r in by_state.iterrows()],
        "districts": districts, "truncated": len(inside) > len(districts),
        "notes": ["population_total is Census 2011 allocated to current districts; population_2026_projected_total "
                  "is from the MoHFW Technical Group on Population Projections (2011-2036, Table 21)."],
    }
    if pop_2026.notna().any():
        out["population_2026_projected_total"] = int(pop_2026.sum())
    return out


@functools.lru_cache(maxsize=2)
def _isochrones_cached(path_str: str, mtime_ns: int):
    import json
    from shapely.geometry import shape
    data = json.loads(Path(path_str).read_text(encoding="utf-8"))
    out = {}
    for feature in data["features"]:
        props = feature["properties"]
        out[(props.get("hub_name") or props.get("name"), float(props["time_threshold_hours"]))] = (
            props, shape(feature["geometry"]))
    return out


def _mmlp_isochrone(store, facility: str, hours: float):
    path = _data_dir(store) / "analysis" / "mmlp_isochrones.geojson"
    if not path.is_file():
        from gisindia4logistics.data_root import DataNotFoundError
        raise DataNotFoundError(path)
    features = _isochrones_cached(str(path), _mtime(path))
    q = _norm(facility)
    names = sorted({name for name, _ in features})
    codes = {name: _norm(props.get("hub_code") or "") for (name, _), (props, _) in features.items()}
    hits = [n for n in names if q and q in (_norm(n), codes.get(n))] or [names[i] for i in named_by(facility, names)]
    if len(hits) != 1:
        raise PlaceNotFoundError(f"No single MMLP matches. MMLPs with isochrones: {', '.join(names)}")
    props, polygon = features[(hits[0], hours)]
    return hits[0], polygon


# --------------------------------------------------------------------------- #
# State profile
# --------------------------------------------------------------------------- #

_PROFILE_FACILITIES = ("rail_station", "nh", "freight_terminal", "icd", "port", "mmlp", "air_cargo")


def state_profile(store, state: str) -> dict[str, Any]:
    canon = canonical_state(state)
    if canon is None:
        raise ToolInputError("state is required")
    table = district_table(store)
    rows = table[table["state"] == canon]
    if rows.empty:
        raise PlaceNotFoundError(f"No districts found for '{canon}'.")
    access = getattr(store, "district_access_df", None)
    state_row = None
    if access is not None:
        match = access[(access["district"] == "__STATE__") & (access["state"] == canon)]
        state_row = match.iloc[0] if len(match) else None
    access_summary = {}
    for fac in _PROFILE_FACILITIES:
        if state_row is None:
            break
        figures = {
            "mean_km": _round(state_row.get(f"{fac}_mean_km"), 1),
            "median_km": _round(state_row.get(f"{fac}_median_km"), 1),
            "villages_within_10km_pct": _round(state_row.get(f"{fac}_within_10km_pct"), 1),
            "villages_within_25km_pct": _round(state_row.get(f"{fac}_within_25km_pct"), 1),
        }
        access_summary[fac] = {k: v for k, v in figures.items() if v is not None}
    frame = _facility_frame(store)
    counts = frame[frame["state"].fillna("") == canon]["type"].value_counts()
    facility_counts = {ftype: None if _register(store, ftype) is None else int(counts.get(ftype, 0)) for ftype in FACILITY_TYPES}
    modes = rows["optimal_mode"].value_counts().to_dict() if "optimal_mode" in rows else {}
    primary = rows["primary_port"].value_counts().head(3).to_dict() if "primary_port" in rows else {}

    def top(metric, order):
        return [{"district": r["district"], "value": r["value"]}
                for r in rank_districts(store, metric, canon, order, 3)["districts"]]

    out_profile = {
        "state": canon,
        "districts": len(rows),
        "population": int(pd.to_numeric(rows["population"], errors="coerce").sum()),
        "area_sqkm": _round(pd.to_numeric(rows.get("area_sqkm"), errors="coerce").sum(), 0),
        "villages": int(pd.to_numeric(rows.get("villages"), errors="coerce").sum()),
        "sub_districts": int(pd.to_numeric(rows.get("subdistrict_count"), errors="coerce").sum()),
        "village_access": access_summary,
        "facility_counts": facility_counts,
        "district_optimal_freight_mode_counts": {str(k): int(v) for k, v in modes.items()},
        "most_common_primary_ports": {str(k): int(v) for k, v in primary.items()},
        "best_port_access": top("port_drive_time_hours", "best"),
        "worst_port_access": top("port_drive_time_hours", "worst"),
        "best_rail_village_coverage_10km": top("rail_village_share_10km", "best"),
        "worst_rail_village_coverage_10km": top("rail_village_share_10km", "worst"),
        "notes": [
            "village_access: the mean distances are weighted by residents, the shares within 10 and 25 km are shares of villages "
            "(geodesic straight-line distances from village points, district access summary).",
            "Facility counts are from this repository's registers (e.g. 84 GCTs from the 2023 PIB annexure), "
            "not complete national inventories." + (" null: the loaded data has no file for this type." if None in facility_counts.values() else ""),
        ],
    }
    if modes.get(DFC_MODE):
        affected = _dfc_caveats(store, rows).dropna()
        if not affected.empty:
            out_profile["notes"].append(f"Of {modes[DFC_MODE]} districts where DFC is cheapest, {len(affected)} rely on unconfirmed stations.")
            out_profile["dfc_station_warnings"] = [
                {**_district_identity(rows.loc[i]), "caveat": caution} for i, caution in affected.items()]
    if "pop_2026_projected" in rows.columns and rows["pop_2026_projected"].notna().any():
        out_profile["population_2026_projected"] = int(pd.to_numeric(rows["pop_2026_projected"], errors="coerce").sum())
    return out_profile


# --------------------------------------------------------------------------- #
# Villages
# --------------------------------------------------------------------------- #

@functools.lru_cache(maxsize=4)
def _villages_cached(path_str: str, mtime_ns: int, columns: tuple) -> pd.DataFrame:
    from scripts.analyze.village_access_io import read_village_access
    return read_village_access(path_str, usecols=list(columns))


def _village_frame(store, state: str, columns: tuple) -> pd.DataFrame:
    from scripts.analyze.village_access_io import resolve_village_access_path
    path = resolve_village_access_path(_data_dir(store) / "analysis" / f"{state_slug(state)}_village_access.csv")
    if not path.is_file():
        from gisindia4logistics.data_root import DataNotFoundError
        raise DataNotFoundError(path)
    return _villages_cached(str(path), _mtime(path), tuple(columns))


def underserved_villages(store, state: str, district: str, facility: str = "rail_station",
                         min_distance_km: float = 25.0, limit: int = 20) -> dict[str, Any]:
    """Villages of a district farther than a threshold from a facility type, farthest first."""
    if facility not in _VILLAGE_FACILITIES:
        raise ToolInputError(f"facility must be one of: {', '.join(_VILLAGE_FACILITIES)}")
    if not (0 < min_distance_km <= 2000):
        raise ToolInputError("min_distance_km must be greater than 0 and at most 2000")
    _check_page(limit)
    row = resolve_district(store, district, state)
    dist_col, near_col = f"dist_{facility}_km", f"nearest_{facility}"
    villages = _village_frame(store, row["state"], ("village", "village_code", "district", "district_code",
                                                    "latitude", "longitude", dist_col, near_col))
    code = _code(row["district_code"])
    if code is not None:
        sel = villages[villages["district_code"].eq(code).fillna(False).astype(bool)]
    else:
        sel = villages[villages["district"].fillna("").str.upper() == str(row["district"]).upper()]
    distances = pd.to_numeric(sel[dist_col], errors="coerce")
    known = distances.dropna()
    far = sel[distances > min_distance_km].assign(_d=distances[distances > min_distance_km]).sort_values(
        "_d", ascending=False, kind="mergesort")
    share = (lambda km: _round(100.0 * (known <= km).mean(), 1) if len(known) else None)
    items = [{
        "village": _clean(r["village"]), "village_code": _clean(r["village_code"]),
        "distance_km": _round(r["_d"], 1), "nearest_facility": _clean(r[near_col]),
        "latitude": _round(r["latitude"], 5), "longitude": _round(r["longitude"], 5),
    } for _, r in far.head(limit).iterrows()]
    return {
        **_district_identity(row), "facility": facility, "facility_label": _VILLAGE_FACILITIES[facility][1],
        "min_distance_km": min_distance_km,
        "villages": int(len(sel)), "villages_with_distance": int(len(known)),
        "villages_beyond_threshold": int(len(far)),
        "share_beyond_threshold_pct": _round(100.0 * len(far) / len(known), 1) if len(known) else None,
        "distance_km": {
            "median": _round(known.median(), 1), "p75": _round(known.quantile(0.75), 1),
            "p90": _round(known.quantile(0.9), 1), "max": _round(known.max(), 1),
        },
        "share_within_km_pct": {"5": share(5), "10": share(10), "25": share(25), "50": share(50)},
        "farthest_villages": items, "truncated": len(far) > len(items),
        "notes": ["Geodesic straight-line distance from each village's representative point; road distance is "
                  "longer. Some facility points are city-level approximations (see gis_list_facilities)."],
    }


# --------------------------------------------------------------------------- #
# Place search and point lookup
# --------------------------------------------------------------------------- #


NO_POINT = "This cargo terminal is in the register, but no public document gives its coordinate yet. Use its serving station, or coordinates of your own."


def pending_terminal(store, code: Any) -> Optional[dict[str, Any]]:
    """The cargo terminal with this ID of the register, if it is one of those without a coordinate (``NO_POINT``)."""
    register = read_register(_data_dir(store)) if is_terminal_id(code) else None
    wanted = str(code or "").strip().upper()
    return next((t for t in register[0] if t["facility_id"] == wanted and not t["latitude"]), None) if register else None


def is_terminal_id(code: Any) -> bool:
    return bool(TERMINAL_ID.fullmatch(str(code or "").strip().upper()))


def _code_key(value: Any) -> str:
    """Comparable form of a code: lower case, no separators, no leading zeros on all-digit codes."""
    value = _clean(value)
    if value is None:
        return ""
    key = re.sub(r"[^a-z0-9]", "", str(value).casefold())
    if key.isdigit():
        return key.lstrip("0") or "0"
    return key


@functools.lru_cache(maxsize=2)
def _aliases_cached(path_str: str, mtime_ns: int) -> dict[str, tuple[str, str]]:
    import yaml
    data = yaml.safe_load(Path(path_str).read_text(encoding="utf-8")) or {}
    out = {}
    for alias, entry in data.items() if isinstance(data, dict) else ():
        if isinstance(entry, dict) and entry.get("type") and entry.get("canonical_name"):
            out[_norm(alias)] = (str(entry["type"]), _norm(entry["canonical_name"]))
    return out


def _alias_targets(store, query: str) -> set[tuple[str, str]]:
    """(facility type, normalised canonical name) for a known alias such as 'Nhava Sheva' or 'Kandla'."""
    targets = set()
    path = _data_dir(store) / "aliases" / "location_aliases.yaml"
    if path.is_file():
        hit = _aliases_cached(str(path), _mtime(path)).get(_norm(query))
        if hit:
            targets.add(hit)
    label = canonical_port_label(query.strip())
    if label != query.strip():
        targets.add(("port", _norm(label)))
    return targets


@functools.lru_cache(maxsize=2)
def _former_names_cached(districts_path: str, d_mtime: int, census_path: str, c_mtime: int) -> dict[tuple, str]:
    districts = pd.read_parquet(districts_path, columns=["state", "district", "district_code", "census2011_code"])
    census = pd.read_csv(census_path, usecols=["census_district_code", "district"])
    names = {int(c): str(n) for c, n in zip(pd.to_numeric(census["census_district_code"], errors="coerce"),
                                            census["district"]) if pd.notna(c)}
    out = {}
    for state, name, code, census_code in zip(districts["state"], districts["district"], districts["district_code"],
                                              districts["census2011_code"]):
        former = names.get(int(census_code)) if pd.notna(census_code) else None
        if former and _norm(former) != _norm(name):
            out[_district_key(state, code, name)] = former
    return out


def _former_district_names(store) -> dict[tuple, str]:
    """Census 2011 names of current districts that have since been renamed (Gurgaon -> GURUGRAM), by district key."""
    data_dir = _data_dir(store)
    districts = data_dir / "administrative" / "india_districts_lgd.parquet"
    census = data_dir / "demographic" / "census2011_district_key_indicators.csv"
    if not (districts.is_file() and census.is_file()):
        return {}
    return _former_names_cached(str(districts), _mtime(districts), str(census), _mtime(census))


def _match_score(q: str, names: pd.Series) -> pd.Series:
    exact = names == q
    prefix = names.str.startswith(q)
    word = (" " + names).str.contains(" " + re.escape(q), regex=True)
    sub = names.str.contains(re.escape(q), regex=True)
    score = np.select([exact, prefix, word, sub], [100, 90, 80, 70], default=0)
    return pd.Series(score, index=names.index)


def _fuzzy(q: str, names: pd.Series, cutoff: float = 0.82, n: int = 25) -> pd.Series:
    unique = list(dict.fromkeys(n_ for n_ in names.tolist() if n_))
    if not q or len(unique) > 60000:
        return pd.Series(0, index=names.index)
    close = difflib.get_close_matches(q, unique, n=n, cutoff=cutoff)
    ratios = {c: round(60 * difflib.SequenceMatcher(None, q, c).ratio()) for c in close}
    return names.map(lambda v: ratios.get(v, 0))


@functools.lru_cache(maxsize=2)
def _subdistrict_points_cached(path_str: str, mtime_ns: int) -> pd.DataFrame:
    import geopandas as gpd
    gdf = gpd.read_parquet(path_str)
    points = gdf.geometry.representative_point()
    keep = [c for c in ("state", "district", "district_code", "sub_district", "sub_district_code") if c in gdf]
    frame = pd.DataFrame(gdf[keep])
    frame["longitude"], frame["latitude"] = points.x.to_numpy(), points.y.to_numpy()
    frame["name_norm"] = frame["sub_district"].fillna("").map(_norm)
    frame["code_key"] = frame["sub_district_code"].map(_code_key) if "sub_district_code" in frame else ""
    return frame


def _subdistrict_points(store) -> pd.DataFrame:
    path = _data_dir(store) / "administrative" / "india_subdistricts_lgd.parquet"
    return _subdistrict_points_cached(str(path), _mtime(path))


# search_places scores from here up are the asked name, alias, former name or code itself; lower ones are partial or
# similar names (prefix 90, word 80, part 70, spelling at most 60; each type subtracts up to 5).
EXACT_SCORE = 95


def search_places(store, query: Optional[str], place_type: str = "any", state: Optional[str] = None,
                  limit: int = 10, *, with_match: bool = False) -> dict[str, Any]:
    """Find states, districts, sub-districts, villages (with a state), facilities, stations and toll plazas.

    ``with_match`` adds ``exact`` to each result: the query is the place's name, alias, former name or code.
    """
    if place_type not in PLACE_TYPES:
        raise ToolInputError(f"place_type must be one of: {', '.join(PLACE_TYPES)}")
    _check_page(limit)
    canon = canonical_state(state)
    raw_query = (query or "").strip()
    q = _norm(raw_query)
    notes: list[str] = []
    if not q:
        if place_type == "district" and canon and not raw_query:
            return _list_state_districts(store, canon)
        if any(ch.isalpha() for ch in raw_query):
            return {
                "query": query,
                "place_type": place_type,
                "state": canon,
                "results": [],
                "returned": 0,
                "truncated": False,
                "notes": [
                    "Place names are indexed in Latin/English script only; retry with an English spelling "
                    "(for example 'Delhi', 'Mumbai', or 'Chakan')."
                ],
            }
        raise ToolInputError("query is required (except place_type='district' with a state, which lists its districts)")
    want = (lambda t: place_type in ("any", t))
    candidates: list[dict[str, Any]] = []
    qcode = _code_key(query) if any(ch.isdigit() for ch in q) else ""

    if want("state"):
        states = pd.Series(sorted(getattr(store, "states_df")["state"].tolist()))
        norm = states.map(_norm)
        score = _match_score(q, norm).where(lambda s: s > 0, _fuzzy(q, norm))
        for i in score[score > 0].index:
            candidates.append({"type": "state", "name": states[i], "score": int(score[i])})

    if want("district"):
        table = district_table(store)
        rows = table if canon is None else table[table["state"] == canon]
        norm = rows["district"].fillna("").map(_norm)
        bare = " ".join(word for word in q.split() if word != "district") or q        # "Pune district"

        def likeness(names: pd.Series) -> pd.Series:
            return np.maximum(_match_score(q, names), _match_score(bare, names))

        score = likeness(norm)
        if plain := _plain(raw_query):                                                # "YSR" is Y.S.R.
            score = score.where(rows["district"].fillna("").map(_plain) != plain, 100)
        if qcode.isdigit() and len(qcode) <= 9:
            score = score.where(pd.to_numeric(rows["district_code"], errors="coerce").ne(int(qcode)), 100)
        former = rows["_key"].map(_former_district_names(store)).fillna("")
        # A Census 2011 name (Gurgaon, Allahabad) ranks just below the same match on a current name.
        score = np.maximum(score, (likeness(former.map(_norm)) - 5).clip(lower=0))

        al_df = _district_aliases_frame(store)
        sub_al = al_df if (canon is None or al_df.empty) else al_df[al_df["state"] == canon]
        matched_alias: dict[Any, str] = {}
        alias_score_map: dict[Any, int] = {}
        if not sub_al.empty:
            al_scores = (likeness(sub_al["alias_norm"]) - 5).clip(lower=0)
            hits = al_scores[al_scores > 0]
            if not hits.empty:
                target_to_idx: dict[tuple[str, str], list[Any]] = {}
                for idx, st, dt in zip(rows.index, rows["state"], rows["district"]):
                    target_to_idx.setdefault((str(st).strip(), str(dt).strip().upper()), []).append(idx)
                for hi in hits.index:
                    val = int(hits.at[hi])
                    raw_alias = sub_al.at[hi, "alias"]
                    key = (sub_al.at[hi, "state"], sub_al.at[hi, "district_upper"])
                    for idx in target_to_idx.get(key, ()):
                        if val > alias_score_map.get(idx, 0):
                            alias_score_map[idx] = val
                            matched_alias[idx] = raw_alias
                            if val > int(score.at[idx]):
                                score.at[idx] = val

        if not (score > 0).any():
            score = _fuzzy(q, norm)
            if not (score > 0).any() and not sub_al.empty:
                close_al = difflib.get_close_matches(
                    q, list(dict.fromkeys(sub_al["alias_norm"].tolist())), n=10, cutoff=0.82
                )
                if close_al:
                    target_to_idx = {}
                    for idx, st, dt in zip(rows.index, rows["state"], rows["district"]):
                        target_to_idx.setdefault((str(st).strip(), str(dt).strip().upper()), []).append(idx)
                    al_lookup: dict[str, list[tuple[tuple[str, str], str]]] = {}
                    for al_n, raw_a, st, dt_u in zip(
                        sub_al["alias_norm"], sub_al["alias"], sub_al["state"], sub_al["district_upper"]
                    ):
                        al_lookup.setdefault(al_n, []).append(((st, dt_u), raw_a))
                    for cal in close_al:
                        ratio_score = max(round(60 * difflib.SequenceMatcher(None, q, cal).ratio()) - 5, 0)
                        if ratio_score > 0:
                            for key, raw_a in al_lookup.get(cal, ()):
                                for idx in target_to_idx.get(key, ()):
                                    if ratio_score > int(score.at[idx]):
                                        score.at[idx] = ratio_score
                                        alias_score_map[idx] = ratio_score
                                        matched_alias[idx] = raw_a

        pts = _district_points(store)
        points = dict(zip(pts["_key"], zip(pts["latitude"], pts["longitude"])))
        for i in score[score > 0].index:
            r = rows.loc[i]
            lat, lon = points.get(r["_key"], (None, None))
            item = {"type": "district", "name": r["district"], "state": r["state"],
                    "district_code": _code(r["district_code"]),
                    "population": _code(r.get("population")),
                    "latitude": _round(lat, 5), "longitude": _round(lon, 5),
                    "score": int(score[i])}
            if former[i]:
                item["census2011_name"] = former[i]
            if i in matched_alias and alias_score_map.get(i, 0) >= int(score[i]):
                item["matched_alias"] = matched_alias[i]
            candidates.append(item)

    if want("sub_district"):
        sub = _subdistrict_points(store)
        if canon:
            sub = sub[sub["state"] == canon]
        score = _match_score(q, sub["name_norm"])
        if qcode:
            score = score.where(sub["code_key"] != qcode, 100)
        if not (score > 0).any():
            score = _fuzzy(q, sub["name_norm"])
        for i in score[score > 0].index:
            r = sub.loc[i]
            candidates.append({"type": "sub_district", "name": r["sub_district"], "state": r["state"],
                               "district": _clean(r.get("district")), "district_code": _code(r.get("district_code")),
                               "sub_district_code": _clean(r.get("sub_district_code")),
                               "latitude": _round(r["latitude"], 5), "longitude": _round(r["longitude"], 5),
                               "score": int(score[i]) - 2})

    if want("village"):
        if canon is None:
            if place_type == "village":
                raise ToolInputError("Village search needs a state (658,248 villages).")
            notes.append("Villages are searched only when a state is given.")
        else:
            villages = _village_frame(store, canon, ("village", "village_code", "district", "district_code",
                                                     "latitude", "longitude"))
            names = villages["village"].fillna("").map(_norm)
            score = _match_score(q, names)
            if qcode:
                score = score.where(villages["village_code"].map(_code_key) != qcode, 100)
            if not (score > 0).any():
                score = _fuzzy(q, names)
            hits = score[score > 0].sort_values(ascending=False).index[: max(limit * 3, 30)]
            for i in hits:
                r = villages.loc[i]
                candidates.append({"type": "village", "name": r["village"], "state": canon,
                                   "district": _clean(r["district"]), "district_code": _code(r["district_code"]),
                                   "village_code": _clean(r["village_code"]),
                                   "latitude": _round(r["latitude"], 5), "longitude": _round(r["longitude"], 5),
                                   "score": int(score[i]) - 5})

    facility_types = {"facility": [t for t in FACILITY_TYPES if t not in ("rail_station", "toll_plaza")],
                      "industrial_estate": ["industrial_estate"],
                      "rail_station": ["rail_station"], "toll_plaza": ["toll_plaza"],
                      "any": list(FACILITY_TYPES)}.get(place_type, [])
    if facility_types:
        if place_type in FACILITY_TYPES:
            _need_register(store, place_type)
        if absent := [FACILITY_TYPES[t]["label"] for t in facility_types if _register(store, t) is None]:
            notes.append(f"Not searched, because the loaded data has no file for them: {', '.join(absent)}.")
        frame = _facility_frame(store)
        rows = frame[frame["type"].isin(facility_types)]
        if canon:
            rows = rows[rows["state"].fillna("") == canon]
        code_hit = (rows["code_norm"] == q) | (rows["alt_norm"] == q)
        for ftype, name_norm in _alias_targets(store, query):
            code_hit |= (rows["type"] == ftype) & (rows["name_norm"] == name_norm)
        score = _match_score(q, rows["name_norm"]).where(~code_hit, 100)
        # Multi-token AND match (e.g. "Chakan MIDC" matches "MIDC Chakan Industrial Area")
        tokens = [t for t in q.split() if len(t) >= 2]
        if len(tokens) >= 2:
            all_tok = pd.Series(True, index=rows.index)
            for tok in tokens:
                all_tok &= rows["name_norm"].str.contains(r"\b" + re.escape(tok) + r"\b", regex=True)
            score = score.where(~(all_tok & (score < 85)), 85)
        if not (score > 0).any():
            score = _fuzzy(q, rows["name_norm"])
        for i in score[score > 0].index:
            record = _facility_record(rows.loc[i])
            record.pop("details", None)
            record.pop("source_url", None)
            candidates.append({**record, "type": record["type"], "score": int(score[i]) - 1})
        pending = None
        if "freight_terminal" in facility_types and not code_hit.any():
            pending = pending_terminal(store, query)
            if pending is None and is_terminal_id(query) and read_register(_data_dir(store)) is None:
                notes.append("The loaded data has no register of cargo terminals, so their numbers cannot be looked up.")
        if pending and canon in (None, pending["state"]):
            candidates.append({"type": "freight_terminal", "type_label": FACILITY_TYPES["freight_terminal"]["label"], "code": pending["facility_id"],
                               "name": pending["name"], "state": pending["state"], **({"place": pending["district"]} if pending["district"] else {}),
                               "coord_precision": "pending", "score": 99})
            notes.append(NO_POINT)

    # If still no results and query contains generic estate/hub qualifiers, retry stripped base term
    if not candidates and place_type in ("any", "facility", "industrial_estate", "district", "sub_district"):
        stripped = re.sub(
            r"\b(midc|gidc|sipcot|riico|kiadb|hsiidc|hsidc|industrial\s+area|industrial\s+estate|"
            r"industrial\s+park|logistics\s+park|sez|port|icd|cfs|mmlp)\b",
            " ",
            q,
        )
        stripped = " ".join(stripped.split())
        if stripped and stripped != q and len(stripped) >= 3:
            fallback = search_places(store, query=stripped, place_type=place_type, state=state, limit=limit,
                                     with_match=with_match)
            if fallback.get("results"):
                if with_match:  # part of the query was ignored
                    for item in fallback["results"]:
                        item["exact"] = False
                fallback["query"] = query
                fallback["notes"] = list(fallback.get("notes", [])) + [
                    f"Matched after relaxing qualifier words to '{stripped}'."
                ]
                return fallback

    candidates.sort(key=lambda c: (-c["score"], -(c.get("population") or 0), str(c.get("name"))))
    results = candidates[:limit]
    for item in results:
        score = item.pop("score", None)
        if with_match:
            item["exact"] = score >= EXACT_SCORE
    if not results:
        notes.append("No match. Check the spelling, try a shorter query, or give a state.")
    return {"query": query, "place_type": place_type, "state": canon, "results": results,
            "returned": len(results), "truncated": len(candidates) > len(results), "notes": notes}


def _list_state_districts(store, state: str) -> dict[str, Any]:
    table = district_table(store)
    rows = table[table["state"] == state].sort_values("district")
    return {"query": None, "place_type": "district", "state": state, "returned": len(rows), "truncated": False,
            "results": [{"type": "district", **_district_identity(r), "name": r["district"],
                         "population": _code(r.get("population")), "area_sqkm": _round(r.get("area_sqkm"), 1),
                         "villages": _code(r.get("villages"))} for _, r in rows.iterrows()],
            "notes": []}


@functools.lru_cache(maxsize=2)
def _polygons_cached(path_str: str, mtime_ns: int, columns: tuple):
    import geopandas as gpd
    gdf = gpd.read_parquet(path_str, columns=list(columns) + ["geometry"])
    gdf.sindex  # build the spatial index once
    return gdf


def _point_lookup(path: Path, columns: tuple, lon: float, lat: float, nearest_km: float):
    """(row, distance_km or 0.0) of the polygon containing the point, else the nearest within nearest_km."""
    import shapely
    from shapely.ops import nearest_points
    gdf = _polygons_cached(str(path), _mtime(path), columns)
    point = shapely.points(lon, lat)
    hits = gdf.sindex.query(point, predicate="intersects")
    if len(hits):
        return gdf.iloc[sorted(hits)[0]], 0.0
    nearest = gdf.sindex.nearest(point, return_all=False)[1]
    if not len(nearest):
        return None, None
    row = gdf.iloc[int(nearest[0])]
    near_point = nearest_points(row.geometry, point)[0]
    km = float(geodesic_km(lon, lat, near_point.x, near_point.y))
    return (row, km) if km <= nearest_km else (None, km)


@functools.lru_cache(maxsize=2)
def _district_tree(path_str: str, mtime_ns: int):
    import shapely
    gdf = _polygons_cached(path_str, mtime_ns, ("state", "district", "district_code"))
    return shapely.STRtree(gdf.geometry.to_numpy()), gdf["state"].to_numpy()


def states_near(store, points: Iterable[tuple[float, float]]) -> Optional[list[set[str]]]:
    """For each (latitude, longitude), the states it lies in or within about 10 km of (a port built out into the sea).

    An empty set is a point outside the districts of the Survey of India layer. None when this data folder has no such layer.
    """
    import shapely
    folder = getattr(store, "data_dir", None)
    path = Path(folder or "") / "administrative" / "india_districts_lgd.parquet"
    if folder is None or not path.is_file():
        return None
    points = list(points)
    tree, states = _district_tree(str(path), _mtime(path))
    near: list[set[str]] = [set() for _ in points]
    if points:
        at, polygon = tree.query(shapely.points([(lon, lat) for lat, lon in points]), predicate="dwithin", distance=0.1)
        for i, j in zip(at, polygon):
            near[i].add(str(states[j]))
    return near


def misplaced(store, latitude: float, longitude: float, state: Optional[str] = None) -> Optional[str]:
    """What is wrong with a point somebody typed, in words that do not repeat it; None when nothing is."""
    found = states_near(store, [(latitude, longitude), (longitude, latitude)] if abs(longitude) <= 90 else [(latitude, longitude)])
    if found is None:
        return None
    if not found[0]:
        return "latitude and longitude look swapped" if len(found) > 1 and found[1] else "the point is not in India or near its coast"
    if state is not None and state not in found[0]:
        return "the point is not in the state given with it"
    return None


def district_at(store, latitude: float, longitude: float) -> Optional[tuple[str, str]]:
    """(state, district) a point lies in, or the nearest one within 25 km; None if there is none or the data has no district layer."""
    path = _data_dir(store) / "administrative" / "india_districts_lgd.parquet"
    row = _point_lookup(path, ("state", "district", "district_code"), longitude, latitude, nearest_km=25.0)[0] if path.is_file() else None
    return None if row is None else (str(row["state"]), str(row["district"]))


def locate_point(store, latitude: float, longitude: float) -> dict[str, Any]:
    """State, district (LGD), sub-district and nearest village point for a coordinate."""
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ToolInputError("latitude/longitude out of range")
    data_dir = _data_dir(store)
    district, km = _point_lookup(data_dir / "administrative" / "india_districts_lgd.parquet",
                                 ("state", "district", "district_code"), longitude, latitude, nearest_km=25.0)
    if district is None:
        return {"latitude": latitude, "longitude": longitude, "inside_india": False,
                "nearest_boundary_km": _round(km, 1),
                "notes": ["The point is not inside, or within 25 km of, India's district boundaries."]}
    result = {
        "latitude": latitude, "longitude": longitude, "inside_india": km == 0.0,
        "match": "within" if km == 0.0 else f"nearest district boundary, {km:.1f} km away",
        "state": district["state"], "district": district["district"], "district_code": _code(district["district_code"]),
    }
    sub_path = data_dir / "administrative" / "india_subdistricts_lgd.parquet"
    if sub_path.is_file():
        sub, sub_km = _point_lookup(sub_path, ("sub_district", "sub_district_code"), longitude, latitude,
                                    nearest_km=2.0)
        if sub is not None:
            result["sub_district"] = _clean(sub["sub_district"])
            result["sub_district_code"] = _clean(sub["sub_district_code"])
    try:
        villages = _village_frame(store, district["state"], ("village", "village_code", "district_code",
                                                             "latitude", "longitude"))
        code = _code(district["district_code"])
        pool = (villages[villages["district_code"].eq(code).fillna(False).astype(bool)]
                if code is not None else villages)
        pool = pool.dropna(subset=["latitude", "longitude"])
        if len(pool):
            dists = geodesic_km(longitude, latitude, pool["longitude"].to_numpy(), pool["latitude"].to_numpy())
            best = int(np.argmin(dists))
            village = pool.iloc[best]
            result["nearest_village"] = {"village": _clean(village["village"]),
                                         "village_code": _clean(village["village_code"]),
                                         "distance_km": _round(dists[best], 2)}
    except FileNotFoundError:
        pass
    result["notes"] = ["Boundaries are Survey of India ABDB layers (indicative); the nearest village is the nearest "
                       "village representative point in the district, not polygon containment."]
    return result


# --------------------------------------------------------------------------- #
# Routes: toll plazas along a route, distance matrix
# --------------------------------------------------------------------------- #

def _route_request(store, origin, destination, vehicle_type, include_geometry, detail):
    from server.models.phase1 import HighwayRoutePlanRequest
    return HighwayRoutePlanRequest.model_validate({
        "origin": canonical_location(store, origin), "destination": canonical_location(store, destination), "vehicle_type": vehicle_type,
        "include_route_geometry": include_geometry, "geometry_detail": detail,
    })


def match_toll_plazas(coords: list, tolls: pd.DataFrame, buffer_m: float) -> list[dict[str, Any]]:
    """Plazas within buffer_m (geodesic) of a WGS84 route polyline, ordered along the route."""
    import shapely
    from pyproj import Transformer

    coords = np.asarray(coords, dtype=float)
    if len(coords) < 2 or tolls is None or tolls.empty:
        return []
    forward = Transformer.from_crs(4326, 7755, always_xy=True)
    back = Transformer.from_crs(7755, 4326, always_xy=True)
    xs, ys = forward.transform(coords[:, 0], coords[:, 1])
    line = shapely.linestrings(np.column_stack([xs, ys]))
    valid = tolls.dropna(subset=["latitude", "longitude"])
    tx, ty = forward.transform(valid["longitude"].to_numpy(dtype=float), valid["latitude"].to_numpy(dtype=float))
    points = shapely.points(tx, ty)
    # EPSG:7755 only selects candidates (scale <= ~1.03 over India); distances below are geodesic.
    candidate = shapely.distance(line, points) <= buffer_m * 1.06 + 1.0
    if not candidate.any():
        return []
    seg_proj = np.hypot(np.diff(xs), np.diff(ys))
    cum_proj = np.concatenate([[0.0], np.cumsum(seg_proj)])
    seg_geo = geodesic_km(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])
    cum_geo = np.concatenate([[0.0], np.cumsum(seg_geo)])
    matched = []
    for i in np.flatnonzero(candidate):
        along = float(shapely.line_locate_point(line, points[i]))
        near = shapely.line_interpolate_point(line, along)
        nlon, nlat = back.transform(shapely.get_x(near), shapely.get_y(near))
        row = valid.iloc[int(i)]
        metres = float(geodesic_km(row["longitude"], row["latitude"], nlon, nlat)) * 1000.0
        if metres > buffer_m:
            continue
        seg = int(min(max(np.searchsorted(cum_proj, along, side="right") - 1, 0), len(seg_proj) - 1))
        frac = 0.0 if seg_proj[seg] == 0 else (along - cum_proj[seg]) / seg_proj[seg]
        along_km = cum_geo[seg] + frac * seg_geo[seg]
        confidence = "high" if metres <= 60 else ("medium" if metres <= 120 else "low")
        matched.append({
            "toll_plaza_id": str(_clean(row.get("toll_id")) or f"OSM-{_clean(row.get('osm_node_id'))}"),
            "name": str(_clean(row.get("name")) or "Unnamed toll plaza"),
            "state": _clean(row.get("state")), "district": _clean(row.get("district")),
            "nh_number": _clean(row.get("nh_number")),
            "latitude": float(row["latitude"]), "longitude": float(row["longitude"]),
            "distance_from_route_m": round(metres, 1), "distance_along_route_km": round(float(along_km), 2),
            "match_confidence": confidence, "match_score": round(max(0.0, 100.0 * (1 - metres / buffer_m)), 1),
            "source_url": _clean(row.get("source_url")),
        })
    matched.sort(key=lambda m: m["distance_along_route_km"])
    return merge_nearby_plazas(matched)


PLAZA_MERGE_KM = 1.5


def merge_nearby_plazas(matched: list[dict[str, Any]], window_km: float = PLAZA_MERGE_KM) -> list[dict[str, Any]]:
    """One plaza per physical site: OSM often maps a plaza as several clusters (one per carriageway, or
    split at a district line). Matches within window_km along the route merge into the one closest to it."""
    groups: list[list[dict[str, Any]]] = []
    for match in matched:
        if groups and match["distance_along_route_km"] - groups[-1][0]["distance_along_route_km"] <= window_km:
            groups[-1].append(match)
        else:
            groups.append([match])
    merged = []
    for group in groups:
        best = dict(min(group, key=lambda m: m["distance_from_route_m"]))
        best["also_matched"] = [m["toll_plaza_id"] for m in group if m is not min(group, key=lambda m: m["distance_from_route_m"])]
        merged.append(best)
    return merged


def route_toll_plazas(store, origin: dict, destination: dict, vehicle_type: str = "MAV_20T",
                      buffer_m: float = 200.0) -> dict[str, Any]:
    """Highway route plus the OpenStreetMap toll plazas it passes (Phase 1 TollSummary, modelled tariffs)."""
    from server.models.phase1 import RouteTollPlaza, TollSummary
    from server.services.routing_facade import plan_highway_route
    from server.services.routing_service import TOLL_RATE_PER_PLAZA_INR

    if not (25 <= buffer_m <= 500):
        raise ToolInputError("buffer_m must be between 25 and 500")
    _need_register(store, "toll_plaza")
    request = _route_request(store, origin, destination, vehicle_type, True, "full")
    route = plan_highway_route(request, store=store)
    coords = (route.route_geometry or {}).get("coordinates") or []
    vehicle = getattr(request.vehicle_type, "value", request.vehicle_type)
    rate = TOLL_RATE_PER_PLAZA_INR[vehicle]
    matched = match_toll_plazas(coords, getattr(store, "toll_plazas_df", None), buffer_m)
    plazas = [RouteTollPlaza(**{k: v for k, v in m.items() if k not in ("source_url", "also_matched")}, tariff_inr=rate,
                             tariff_status="modelled", tariff_source_url=None).model_dump(mode="json")
              for m in matched]
    warnings = [
        f"Plazas are OpenStreetMap toll points within {buffer_m:g} m of the modelled route; a plaza on a road that "
        "crosses or runs beside the route can match, and unmapped plazas are missed. Points within "
        f"{PLAZA_MERGE_KM:g} km of each other along the route count as one plaza.",
        f"Each plaza is priced at the modelled {vehicle} rate of INR {rate:g}, not an NHAI tariff.",
    ]
    warnings += [f"Route: {w}" for w in route.route_quality.warnings]
    summary = TollSummary(
        matched_plaza_count=len(plazas), matched_plazas=plazas, estimated_total_inr=round(rate * len(plazas), 2),
        official_total_inr=None, unmatched_tariff_count=len(plazas), warnings=warnings,
        tariff_method="route-matched OpenStreetMap toll plazas x modelled per-plaza vehicle-class rate; "
                      "not an official quotation",
    ).model_dump(mode="json")
    for plaza, m in zip(summary["matched_plazas"], matched):  # not in the contract: OSM link, merged clusters
        plaza["osm_url"] = m["source_url"]
        if m["also_matched"]:
            plaza["also_matched"] = m["also_matched"]
    return {
        "origin": route.origin.model_dump(mode="json"), "destination": route.destination.model_dump(mode="json"),
        "vehicle_type": vehicle, "distance_km": round(route.distance_km, 1),
        "drive_time_hours": round(route.drive_time_hours, 2), "drive_time_formatted": route.drive_time_formatted,
        "route_quality": route.route_quality.quality, "buffer_m": buffer_m,
        "tolls": summary,
        "distance_based_estimate": {"plaza_count": route.toll_estimate.plaza_count,
                                    "estimated_toll_inr": route.toll_estimate.cost_inr,
                                    "method": "one plaza per 65 km"},
    }


def _label(ref: Any) -> str:
    if isinstance(ref, dict):
        if ref.get("type") == "coordinate":
            return ref.get("label") or f"({ref.get('latitude')}, {ref.get('longitude')})"
        if ref.get("type") == "district":
            return ", ".join(str(x) for x in (ref.get("district") or ref.get("district_code"), ref.get("state")) if x)
        return str(ref.get("name") or ref.get("code") or ref)
    return str(ref)


def distance_matrix(store, origins: list, destinations: list, vehicle_type: str = "MAV_20T") -> dict[str, Any]:
    """Highway drive time and distance for every origin-destination pair (at most 50 pairs)."""
    from server.services.error_contract import caller_error_contract
    from server.services.routing_facade import plan_highway_route

    if not (1 <= len(origins) <= 10 and 1 <= len(destinations) <= 10):
        raise ToolInputError("origins and destinations take 1 to 10 locations each")
    if len(origins) * len(destinations) > 50:
        raise ToolInputError("at most 50 origin-destination pairs per call")
    cells, labels_o, labels_d = [], {}, {}
    for oi, origin in enumerate(origins):
        for di, destination in enumerate(destinations):
            cell = {"origin_index": oi, "destination_index": di}
            try:
                route = plan_highway_route(_route_request(store, origin, destination, vehicle_type, False, "none"),
                                           store=store)
                labels_o.setdefault(oi, route.origin.canonical_name)
                labels_d.setdefault(di, route.destination.canonical_name)
                straight = float(geodesic_km(route.origin.longitude, route.origin.latitude,
                                             route.destination.longitude, route.destination.latitude))
                cell.update(distance_km=round(route.distance_km, 1), drive_time_hours=round(route.drive_time_hours, 2),
                            straight_line_km=round(straight, 1), route_quality=route.route_quality.quality)
                if detour_caveat(route.distance_km, straight):
                    cell["caveat"] = detour_caveat(route.distance_km, straight)
            except Exception as exc:  # one failed pair must not sink the matrix
                cell["error"] = caller_error_contract(exc)
            cells.append(cell)
    for cell in cells:
        cell["origin"] = labels_o.get(cell["origin_index"], _label(origins[cell["origin_index"]]))
        cell["destination"] = labels_d.get(cell["destination_index"], _label(destinations[cell["destination_index"]]))
    best = {}
    for cell in cells:
        if "drive_time_hours" in cell:
            current = best.get(cell["destination_index"])
            if current is None or cell["drive_time_hours"] < current["drive_time_hours"]:
                best[cell["destination_index"]] = cell
    return {
        "vehicle_type": vehicle_type, "pairs": cells,
        "nearest_origin_by_destination": [
            {"destination": c["destination"], "origin": c["origin"], "drive_time_hours": c["drive_time_hours"]}
            for _, c in sorted(best.items())],
        "notes": ["Modelled National Highway drive times (no congestion); island locations are not routable."],
    }


# --------------------------------------------------------------------------- #
# Catalogue and resources
# --------------------------------------------------------------------------- #

def _catalog_path(store_or_dir) -> Path:
    data_dir = store_or_dir if isinstance(store_or_dir, Path) else _data_dir(store_or_dir)
    return Path(data_dir).resolve().parent / "catalog.yaml"


@functools.lru_cache(maxsize=2)
def _catalog_cached(path_str: str, mtime_ns: int) -> list[dict[str, Any]]:
    import yaml
    data = yaml.safe_load(Path(path_str).read_text(encoding="utf-8")) or {}
    return list(data.get("datasets", []))


def catalog_entries(store_or_dir) -> list[dict[str, Any]]:
    path = _catalog_path(store_or_dir)
    if not path.is_file():
        return []
    return _catalog_cached(str(path), _mtime(path))


def dataset_info(store, query: Optional[str] = None, category: Optional[str] = None, limit: int = 20) -> dict[str, Any]:
    _check_page(limit)
    entries = catalog_entries(store)
    if not entries:
        return {"datasets": [], "returned": 0, "notes": ["catalog.yaml is not available in this installation."]}
    rows = entries
    if category and category.strip():
        rows = [e for e in rows if _norm(e.get("category", "")) == _norm(category)]
    if query and query.strip():
        q = _norm(query)
        rows = [e for e in rows if q in _norm(" ".join(str(e.get(k, "")) for k in ("name", "description", "path")))]
    fields = ("name", "category", "description", "path", "provider", "source_url", "license", "vintage",
              "resolution", "quality_status", "quality_notes")
    out = []
    for entry in rows[:limit]:
        item = {k: entry[k] for k in fields if entry.get(k) not in (None, "")}
        if isinstance(item.get("quality_notes"), str) and len(item["quality_notes"]) > 700:
            item["quality_notes"] = item["quality_notes"][:700] + "..."
        out.append(item)
    categories = sorted({str(e.get("category")) for e in entries if e.get("category")})
    return {"datasets": out, "returned": len(out), "total_matches": len(rows), "categories": categories,
            "truncated": len(rows) > len(out)}
