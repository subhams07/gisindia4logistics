"""Tests for Parquet village-access conversion and Parquet-first runtime reads (Option C)."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from shapely.geometry import Polygon

from scripts.analyze.convert_village_access_parquet import convert_directory, convert_file
from scripts.analyze.village_access_io import (
    read_village_access,
    read_village_access_csv,
    read_village_access_parquet,
    resolve_village_access_path,
)
from scripts.clean.standardize import DATA_DIR
from server.error_handlers import install_error_handlers
from server.dependencies import get_data_store
from server.routers import admin
from server.services.logistics_insights import locate_point, search_places, underserved_villages


def _write_sample_csv(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "state,district,district_code,village,village_code,unit,latitude,longitude,"
        "dist_rail_station_km,nearest_rail_station\n"
        "Himachal Pradesh,SHIMLA,23,NAN,071955,village,31.1048,77.1734,1.2,Shimla\n"
        "Himachal Pradesh,SHIMLA,23,NONE,804064N003,village,31.2000,77.2000,4.5,NONE\n"
        "Himachal Pradesh,SHIMLA,23,BlankCode,,village,31.3000,77.3000,32.0,Kalka\n",
        encoding="utf-8",
    )
    return path


def test_convert_file_and_parity_with_csv(tmp_path):
    csv_path = _write_sample_csv(tmp_path / "himachal_pradesh_village_access.csv")
    pq_path = convert_file(csv_path, delete_csv=False)
    assert pq_path.is_file() and csv_path.is_file()

    df_csv = read_village_access_csv(csv_path)
    df_pq = read_village_access_parquet(pq_path)
    pd.testing.assert_frame_equal(df_pq, df_csv, check_dtype=True)
    assert df_pq["village_code"].tolist()[:2] == ["071955", "804064N003"]
    assert pd.isna(df_pq["village_code"].iloc[2])
    assert df_pq["village"].tolist()[:2] == ["NAN", "NONE"]
    assert str(df_pq["district_code"].dtype) == "Int64"

    # usecols subset matches CSV
    cols = ["village", "village_code", "district_code", "dist_rail_station_km"]
    pd.testing.assert_frame_equal(
        read_village_access_parquet(pq_path, usecols=cols),
        read_village_access_csv(csv_path, usecols=cols),
        check_dtype=True,
    )


def test_converted_parquet_is_readable_by_other_users(tmp_path):
    """The server image converts as root and serves as an unprivileged user: the file must be world-readable.

    tempfile.mkstemp creates files 0600, so without an explicit chmod every village table is
    'Permission denied' in the image while tests, which run as root, still pass.
    """
    csv_path = _write_sample_csv(tmp_path / "himachal_pradesh_village_access.csv")
    mode = convert_file(csv_path, delete_csv=False).stat().st_mode
    assert mode & 0o044 == 0o044


@pytest.mark.parametrize("state_slug", ["sikkim", "himachal_pradesh"])
def test_real_state_csv_to_parquet_exact_parity(tmp_path, state_slug):
    src = DATA_DIR / "analysis" / f"{state_slug}_village_access.csv"
    if not src.is_file():
        pytest.skip(f"Missing committed dataset: {src}")
    dst = tmp_path / f"{state_slug}_village_access.parquet"
    convert_file(src, dst, delete_csv=False)
    pd.testing.assert_frame_equal(
        read_village_access_parquet(dst),
        read_village_access_csv(src),
        check_dtype=True,
    )


def test_convert_directory_delete_csv_and_mtime_precedence(tmp_path):
    csv_path = _write_sample_csv(tmp_path / "himachal_pradesh_village_access.csv")
    pq_path = convert_file(csv_path, delete_csv=False)

    # Parquet newer/equal -> resolves to Parquet
    assert resolve_village_access_path(csv_path) == pq_path

    # Make CSV newer than Parquet -> resolves to CSV
    old_ns = pq_path.stat().st_mtime_ns - 10_000_000_000
    os.utime(pq_path, ns=(old_ns, old_ns))
    assert resolve_village_access_path(csv_path) == csv_path

    # delete_csv=True removes source CSV and resolves to Parquet
    written = convert_directory(tmp_path, delete_csv=True)
    assert written == [pq_path]
    assert pq_path.is_file() and not csv_path.is_file()
    assert resolve_village_access_path(csv_path) == pq_path
    assert read_village_access(csv_path)["village_code"].iloc[0] == "071955"


def test_parquet_only_runtime_callers_work_without_csv(tmp_path, monkeypatch):
    analysis = tmp_path / "analysis"
    admin_dir = tmp_path / "administrative"
    pq_villages_dir = admin_dir / "villages_parquet"
    pq_villages_dir.mkdir(parents=True)
    analysis.mkdir(parents=True)

    csv_path = _write_sample_csv(analysis / "himachal_pradesh_village_access.csv")
    convert_file(csv_path, delete_csv=True)
    assert not csv_path.exists()

    # Build minimal district/subdistrict/village layers for locate_point, LocationResolver & plot_villages
    poly = Polygon([(77.0, 31.0), (77.5, 31.0), (77.5, 31.5), (77.0, 31.5)])
    districts_gdf = gpd.GeoDataFrame(
        [{"state": "Himachal Pradesh", "district": "SHIMLA", "district_code": 23}],
        geometry=[poly],
        crs=4326,
    )
    districts_gdf.to_parquet(admin_dir / "india_districts_lgd.parquet")
    districts_gdf.to_file(admin_dir / "india_districts_lgd.geojson", driver="GeoJSON")

    gpd.GeoDataFrame(
        [{"state": "Himachal Pradesh", "district": "SHIMLA", "district_code": 23,
          "sub_district": "Shimla Rural", "sub_district_code": "101"}],
        geometry=[poly],
        crs=4326,
    ).to_parquet(admin_dir / "india_subdistricts_lgd.parquet")

    gpd.GeoDataFrame(
        [
            {"state": "Himachal Pradesh", "district": "SHIMLA", "village": "NAN", "village_code": "071955"},
            {"state": "Himachal Pradesh", "district": "SHIMLA", "village": "NONE", "village_code": "804064N003"},
            {"state": "Himachal Pradesh", "district": "SHIMLA", "village": "BlankCode", "village_code": None},
        ],
        geometry=[poly, poly, poly],
        crs=4326,
    ).to_parquet(pq_villages_dir / "himachal_pradesh_soi_villages.parquet")

    # 1. FastAPI /api/v1/admin/villages from Parquet-only dir
    store = SimpleNamespace(
        data_dir=tmp_path,
        states_df=pd.DataFrame([{"state": "Himachal Pradesh"}]),
        districts_df=pd.DataFrame([{"state": "Himachal Pradesh", "district": "SHIMLA", "district_code": 23,
                                    "pop_2011": 100000, "area_sqkm": 5000.0}]),
        travel_time_df=pd.DataFrame([{"state": "Himachal Pradesh", "district": "SHIMLA", "district_code": 23}]),
        district_access_df=pd.DataFrame([{"state": "Himachal Pradesh", "district": "SHIMLA", "district_code": 23}]),
        hubs_dict={},
        rail_stations_df=None,
        toll_plazas_df=None,
        freight_terminals_df=None,
    )
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(admin.router, prefix="/api/v1")
    app.dependency_overrides[get_data_store] = lambda: store
    with TestClient(app) as client:
        resp = client.get("/api/v1/admin/villages", params={"state": "Himachal Pradesh"})
        assert resp.status_code == 200, resp.text
        rows = resp.json()
        assert [r["village_code"] for r in rows] == ["071955", "804064N003", None]
        assert [r["village"] for r in rows] == ["NAN", "NONE", "BlankCode"]

    # 2. logistics_insights: underserved_villages, search_places(village), locate_point
    uv = underserved_villages(store, "Himachal Pradesh", "SHIMLA", facility="rail_station", min_distance_km=25.0)
    assert uv["villages"] == 3 and uv["farthest_villages"][0]["village"] == "BlankCode"

    vs = search_places(store, "071955", place_type="village", state="Himachal Pradesh")
    assert vs["results"][0]["village_code"] == "071955"

    lp = locate_point(store, 31.1048, 77.1734)
    assert lp["nearest_village"]["village_code"] == "071955"

    # 3. plot_villages.load_district_villages_gdf from Parquet-only dir
    from scripts.analyze import plot_villages
    monkeypatch.setattr(plot_villages, "DATA_DIR", tmp_path)
    gdf = plot_villages.load_district_villages_gdf(state="Himachal Pradesh", district="SHIMLA")
    assert len(gdf) == 3 and gdf["dist_rail_station_km"].tolist() == [1.2, 4.5, 32.0]
