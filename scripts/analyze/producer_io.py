"""Identity-safe producer enrichment and single-file atomic publication."""
from __future__ import annotations

import hashlib
import math
import numbers
import os
from pathlib import Path
import tempfile

import pandas as pd

MANIFEST_FILENAME = "producer_manifest.json"
STANDALONE_OUTPUT_DIR = Path(__file__).resolve().parents[2] / "outputs"


def standalone_output_dir(path=None, *, allow_manifest_dir=False) -> Path:
    """Destination for a standalone producer CLI run.

    Defaults to $GIS4LOGISTICS_OUTPUT_PATH or outputs/, never data/analysis. A directory
    holding producer_manifest.json is the published, manifest-validated set: writing one
    file there with other parameters would silently break it, so that needs
    allow_manifest_dir (the full regeneration is scripts/analyze/stage4_generate.py).
    """
    directory = Path(path) if path is not None else Path(os.environ.get("GIS4LOGISTICS_OUTPUT_PATH", STANDALONE_OUTPUT_DIR))
    if (directory / MANIFEST_FILENAME).exists() and not allow_manifest_dir:
        raise SystemExit(f"{directory} holds {MANIFEST_FILENAME} (published, manifest-validated outputs); "
                         "write elsewhere, regenerate everything with stage4_generate.py, "
                         "or pass --allow-manifest-dir")
    return directory


ISLAND_STATES = frozenset({"andaman and nicobar islands", "lakshadweep"})


def is_island_state(state):
    return isinstance(state, str) and state.strip().casefold() in ISLAND_STATES


def _code(value):
    if value is None or value is pd.NA or (isinstance(value, numbers.Real) and math.isnan(value)):
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError("Invalid stored district code")
    if not math.isfinite(value) or value <= 0 or int(value) != value:
        raise ValueError("Invalid stored district code")
    return int(value)


def _pair(row):
    state, district = row["state"], row["district"]
    if not isinstance(state, str) or not isinstance(district, str) or not state.strip() or not district.strip():
        raise ValueError("Invalid stored district identity")
    return state.strip().casefold(), district.strip().casefold()


def _population(value):
    if value is None or value is pd.NA or (isinstance(value, numbers.Real) and math.isnan(value)):
        return float("nan")
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid stored population")
    return float(value)


def district_population(districts, population):
    """Code first, state-qualified for cross-state stored-code collisions.

    Same-state duplicate codes fail. Unique state/name fallback applies only to
    uncoded primary rows; missing matches stay null. Source codes are not fixed
    or reassigned here (the former Alappuzha/Dhule 598 collision was a source
    coding error, corrected upstream in process_panindia_boundaries.py).
    """
    for frame in (districts, population):
        if not {"district_code", "state", "district"}.issubset(frame.columns):
            raise ValueError("Missing district identity columns")
    if "pop_2011" not in population.columns:
        raise ValueError("Missing population column")
    primary_records = districts.to_dict("records")
    primary_states = {}
    for row in primary_records:
        code, pair = _code(row["district_code"]), _pair(row)
        if code is not None:
            states = primary_states.setdefault(code, set())
            if pair[0] in states:
                raise ValueError("Duplicate primary district code")
            states.add(pair[0])
    by_code, by_pair = {}, {}
    for row in population.to_dict("records"):
        code, pair, value = _code(row["district_code"]), _pair(row), _population(row["pop_2011"])
        if code is not None:
            states = by_code.setdefault(code, {})
            if pair[0] in states:
                raise ValueError("Duplicate population district code")
            states[pair[0]] = value
        by_pair.setdefault(pair, []).append(value)
    result = []
    for row in primary_records:
        code, pair = _code(row["district_code"]), _pair(row)
        if code is not None:
            states = by_code.get(code, {})
            result.append(next(iter(states.values())) if len(states) == 1 and len(primary_states[code]) == 1
                          else states.get(pair[0], float("nan")))
        else:
            matches = by_pair.get(pair, [])
            if len(matches) > 1:
                raise ValueError("Ambiguous uncoded district population")
            result.append(matches[0] if matches else float("nan"))
    return pd.Series(result, index=districts.index, name="pop_2011", dtype=float)


def district_dfc_station_km(districts, data_dir):
    """WGS84 geodesic km from each district's representative point to the nearest DFC station, or None without the layers."""
    nearest = district_dfc_station(districts, data_dir)
    return None if nearest is None else nearest["dfc_station_km"]


def district_dfc_station(districts, data_dir):
    """The nearest DFC station of each district: ``dfc_station_name`` and geodesic ``dfc_station_km``.

    Returns None when either rail/dfc_stations.csv or the LGD districts geometry layer is absent
    (allowing minimal synthetic tests to fall back cleanly to state-level DFC membership).
    """
    if data_dir is None:
        return None
    root = Path(data_dir)
    dfc_path = root / "rail" / "dfc_stations.csv"
    if not dfc_path.is_file():
        return None
    dist_path = next(
        (root / rel for rel in ("administrative/india_districts_lgd.parquet", "administrative/india_districts_lgd.geojson")
         if (root / rel).is_file()),
        None,
    )
    if dist_path is None:
        return None
    dfc = pd.read_csv(dfc_path)
    if not {"latitude", "longitude"}.issubset(dfc.columns):
        return None
    dfc_lat = pd.to_numeric(dfc["latitude"], errors="coerce")
    dfc_lon = pd.to_numeric(dfc["longitude"], errors="coerce")
    valid_dfc = dfc_lat.notna() & dfc_lon.notna() & dfc_lat.between(-90, 90) & dfc_lon.between(-180, 180)
    if not valid_dfc.any():
        return None
    dfc_lons = dfc_lon[valid_dfc].to_numpy(dtype=float)
    dfc_lats = dfc_lat[valid_dfc].to_numpy(dtype=float)
    dfc_names = (dfc.loc[valid_dfc, "station_name"].tolist() if "station_name" in dfc.columns
                 else [None] * len(dfc_lons))

    import geopandas as gpd
    import numpy as np
    from pyproj import Geod

    gdf = (gpd.read_parquet(dist_path, columns=["state", "district", "district_code", "geometry"])
           if dist_path.suffix == ".parquet" else gpd.read_file(dist_path))
    if not {"state", "district", "district_code", "geometry"}.issubset(gdf.columns):
        return None
    proj = gdf.to_crs(7755)
    valid_geom = proj.geometry.notna() & ~proj.geometry.is_empty & proj.geometry.is_valid
    by_code, by_pair = {}, {}
    if valid_geom.any():
        pts = proj.loc[valid_geom].geometry.representative_point().to_crs(4326)
        for idx, pt in zip(gdf.index[valid_geom], pts):
            row = gdf.loc[idx]
            code = _code(row["district_code"])
            pair = _pair(row)
            xy = (float(pt.x), float(pt.y))
            if code is not None:
                by_code[(pair[0], code)] = xy
            by_pair[pair] = xy

    geod = Geod(ellps="WGS84")
    out = np.full(len(districts), np.nan, dtype=float)
    names = [None] * len(districts)
    for pos, row in enumerate(districts.to_dict("records")):
        code = _code(row.get("district_code"))
        try:
            pair = _pair(row)
        except ValueError:
            continue
        xy = by_code.get((pair[0], code)) if code is not None else by_pair.get(pair)
        if xy is None:
            xy = by_pair.get(pair)
        if xy is None:
            continue
        lon_d, lat_d = xy
        _, _, metres = geod.inv(
            np.full(len(dfc_lons), lon_d, dtype=float),
            np.full(len(dfc_lats), lat_d, dtype=float),
            dfc_lons,
            dfc_lats,
        )
        nearest = int(np.argmin(metres))
        out[pos] = float(metres[nearest]) / 1000.0
        names[pos] = dfc_names[nearest]
    return pd.DataFrame({"dfc_station_name": names, "dfc_station_km": out}, index=districts.index)


def _atomic_frame(frame, path, method, **kwargs):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=path.suffix)
    os.close(fd)
    temporary = Path(name)
    try:
        getattr(frame, method)(temporary, **kwargs)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_csv(frame, path):
    _atomic_frame(frame, path, "to_csv", index=False, lineterminator="\n")


def atomic_write_parquet(frame, path):
    _atomic_frame(frame, path, "to_parquet", index=False)


def atomic_write_geojson(frame, path):
    import geopandas as gpd

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Drivers may refuse an already-existing zero-byte file.
    with tempfile.TemporaryDirectory(dir=path.parent, prefix="." + path.name + ".") as directory:
        temporary = Path(directory) / path.name
        frame.to_file(temporary, driver="GeoJSON")
        saved = gpd.read_file(temporary).geometry
        if (saved.isna().tolist() != frame.geometry.isna().tolist()
                or not saved.dropna().is_valid.all() or saved.is_empty.any()):
            raise ValueError(f"Invalid or missing geometry after writing {path.name}")
        os.replace(temporary, path)


def sha256_file(path):
    """SHA-256 of the file's bytes as they are."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
