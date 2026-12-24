"""Village codes and text survive reading on pandas 2 and 3 (explicit dtypes, no default NA tokens)."""
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from scripts.analyze.village_access_io import read_village_access_csv
from scripts.clean import village_files

ROOT = Path(__file__).resolve().parents[1]


def test_codes_keep_leading_zeros_and_text_is_not_parsed_as_missing(tmp_path):
    path = tmp_path / "x_village_access.csv"
    path.write_text("village,district,district_code,village_code,source_district_code,nearest_port,dist_port_km\n"
                    "NAN,Jaipur,110,071955,99,Mumbai Port,10.5\n"
                    "None,Jaipur,110,,99,Mumbai Port,\n", encoding="utf-8")
    frame = read_village_access_csv(path)
    assert frame.village_code.tolist()[0] == "071955"
    assert pd.isna(frame.village_code.iloc[1])
    assert frame.village.tolist() == ["NAN", "None"]  # real names, not missing values
    assert str(frame.district_code.dtype) == "Int64" and frame.district_code.tolist() == [110, 110]
    assert frame.dist_port_km.dtype == "float64" and pd.isna(frame.dist_port_km.iloc[1])


def test_committed_zero_padded_codes_survive_the_api_reader():
    raw = pd.read_csv(ROOT / "data/analysis/himachal_pradesh_village_access.csv", dtype=str, keep_default_na=False)
    padded = raw.village_code.str.match(r"^0\d").sum()
    assert padded > 0
    frame = read_village_access_csv(ROOT / "data/analysis/himachal_pradesh_village_access.csv")
    assert frame.village_code.fillna("").tolist() == raw.village_code.tolist()


def _frame(**columns):
    return gpd.GeoDataFrame(columns, geometry=[Point(75, 31).buffer(0.01)] * len(next(iter(columns.values()))), crs=4326)


def test_not_available_markers_become_null_but_similar_names_stay():
    out = village_files.normalise(_frame(
        state=["PUNJAB"], village=["NONE"], village_code=["Not available"], village_category=["NA"],
        sub_district_code=["<Null>"], district=[" Tarn  Taran\r\n"], district_code=[37]), "Punjab")
    row = out.drop(columns="geometry").astype(object).where(lambda f: f.notna(), None).iloc[0].to_dict()
    assert row == {"state": "Punjab", "village": "NONE", "village_code": None, "village_category": None,
                   "sub_district_code": None, "district": "Tarn Taran", "district_code": "37"}


def test_a_written_village_file_keeps_rows_codes_and_names_its_source(tmp_path):
    frame = _frame(village=["A", "B"], village_code=["055", None])
    path = village_files.write_village_file(frame, "Punjab", "Village boundaries: Survey of India", tmp_path)
    assert path == village_files.village_file("punjab", tmp_path) and village_files.village_files(tmp_path) == {"punjab": path}
    back = gpd.read_parquet(path)
    assert back.columns.tolist() == ["state", "village", "village_code", "geometry"]
    assert back.village.tolist() == ["A", "B"] and back.village_code.iloc[0] == "055" and pd.isna(back.village_code.iloc[1])
    assert back.geometry.geom_equals(frame.geometry).all()
    assert village_files.attribution(path) == "Village boundaries: Survey of India"
    with pytest.raises(ValueError, match="valid"):
        village_files.write_village_file(frame.to_crs(7755), "Punjab", "x", tmp_path)
