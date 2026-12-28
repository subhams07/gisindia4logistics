"""Official MoHFW / Technical Group on Population Projections (2011-2036) state & district table.

Source:
    Report of the Technical Group on Population Projections, National Commission on Population,
    Ministry of Health and Family Welfare (MoHFW), Government of India (July 2020),
    Table 21 ("Projected Total Population As on 1st March - India, States, Union Territories:
    2011-2036 ('000)", pp. 259-260).
    URL: https://nhm.gov.in/New_Updates_2018/Report_Population_Projection_2019.pdf
    License: GODL-India / Government of India open report.

Writes:
    data/demographic/state_population_projections.csv
    and adds ``pop_2026_projected`` alongside ``pop_2011`` (unchanged) in
    data/demographic/district_population_estimates.csv via exact state-conserving
    proportional largest-remainder allocation.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "clean"))
from standardize import DATA_DIR, clean_state_name  # noqa: E402

SOURCE_URL = "https://nhm.gov.in/New_Updates_2018/Report_Population_Projection_2019.pdf"
OFFICIAL_INDIA_2026_THOUSANDS = 1423435

# Exact values from MoHFW Report Table 21 (pp. 259-260), in thousands ('000) as on 1st March.
# Dadra & Nagar Haveli (836) + Daman & Diu (705) combined into the merged UT (1,541).
STATE_PROJECTIONS_THOUSANDS: dict[str, tuple[int, int, int, int, int, int]] = {
    # state: (2011, 2016, 2021, 2026, 2031, 2036)
    "Andaman and Nicobar Islands": (381, 392, 400, 406, 411, 414),
    "Andhra Pradesh": (49577, 51371, 52787, 53709, 54175, 54252),
    "Arunachal Pradesh": (1384, 1459, 1533, 1604, 1668, 1719),
    "Assam": (31206, 33168, 35043, 36717, 38196, 39399),
    "Bihar": (104099, 114176, 123083, 132265, 141041, 148576),
    "Chandigarh": (1056, 1136, 1208, 1267, 1318, 1360),
    "Chhattisgarh": (25545, 27571, 29493, 31211, 32719, 34081),
    "Dadra and Nagar Haveli and Daman and Diu": (344 + 243, 452 + 329, 608 + 470, 836 + 705, 1178 + 1137, 1702 + 1968),
    "Delhi": (16788, 18677, 20571, 22540, 24552, 26591),
    "Goa": (1458, 1512, 1559, 1598, 1634, 1663),
    "Gujarat": (60440, 65158, 69788, 74086, 77931, 81316),
    "Haryana": (25351, 27455, 29483, 31299, 32946, 34469),
    "Himachal Pradesh": (6865, 7158, 7394, 7579, 7712, 7785),
    "Jammu and Kashmir": (12267, 12897, 13408, 13896, 14361, 14747),
    "Jharkhand": (32988, 35800, 38471, 40958, 43209, 45155),
    "Karnataka": (61095, 64229, 66845, 68962, 70652, 71948),
    "Kerala": (33406, 34578, 35489, 36207, 36695, 36949),
    "Ladakh": (274, 287, 297, 305, 312, 316),
    "Lakshadweep": (64, 66, 68, 70, 70, 72),
    "Madhya Pradesh": (72627, 78806, 84516, 89673, 94057, 97804),
    "Maharashtra": (112374, 118727, 124437, 129308, 133451, 136764),
    "Manipur": (2856, 3012, 3165, 3311, 3444, 3549),
    "Meghalaya": (2967, 3129, 3288, 3440, 3578, 3687),
    "Mizoram": (1097, 1157, 1216, 1272, 1323, 1363),
    "Nagaland": (1979, 2086, 2192, 2294, 2385, 2458),
    "Odisha": (41974, 43128, 44033, 44677, 45008, 45025),
    "Puducherry": (1248, 1402, 1572, 1757, 1961, 2184),
    "Punjab": (27743, 29140, 30339, 31318, 32087, 32658),
    "Rajasthan": (68548, 74240, 79281, 83642, 87198, 90563),
    "Sikkim": (611, 644, 677, 708, 736, 758),
    "Tamil Nadu": (72147, 74635, 76402, 77546, 78082, 78067),
    "Telangana": (35004, 36462, 37725, 38636, 39207, 39467),
    "Tripura": (3674, 3874, 4071, 4260, 4430, 4565),
    "Uttar Pradesh": (199812, 216087, 230907, 242859, 251963, 258990),
    "Uttarakhand": (10086, 10755, 11399, 11993, 12524, 12974),
    "West Bengal": (91276, 95079, 98125, 100522, 102167, 102931),
}


def _largest_remainder(shares: np.ndarray, target_total: int) -> np.ndarray:
    exact = shares * float(target_total)
    floors = np.floor(exact).astype(np.int64)
    remainder = int(target_total - floors.sum())
    if remainder > 0:
        order = np.argsort(-(exact - floors), kind="mergesort")
        floors[order[:remainder]] += 1
    return floors


def build_population_projections() -> None:
    assert len(STATE_PROJECTIONS_THOUSANDS) == 36
    sum_2026 = sum(v[3] for v in STATE_PROJECTIONS_THOUSANDS.values())
    # Report sums rounded state '000 values (India total 1,423,435 vs sum of rounded states)
    delta_k = sum_2026 - OFFICIAL_INDIA_2026_THOUSANDS
    print(f"36 states sum (2026, '000): {sum_2026:,} vs Table-21 India total {OFFICIAL_INDIA_2026_THOUSANDS:,} (rounding delta {delta_k:+d}k)")
    assert abs(delta_k) <= 10, f"Unexpected sum delta: {delta_k}"

    state_rows = []
    for state, (p11, p16, p21, p26, p31, p36) in sorted(STATE_PROJECTIONS_THOUSANDS.items()):
        canon = clean_state_name(state)
        assert canon == state, f"Non-canonical state name: {state}"
        state_rows.append({
            "state": state,
            "pop_2011_census_k": p11,
            "pop_2016_projected_k": p16,
            "pop_2021_projected_k": p21,
            "pop_2026_projected_k": p26,
            "pop_2031_projected_k": p31,
            "pop_2036_projected_k": p36,
            "growth_2011_2026_pct": round((p26 / p11 - 1.0) * 100.0, 2),
            "source_url": SOURCE_URL,
        })
    state_df = pd.DataFrame(state_rows)
    state_out = DATA_DIR / "demographic" / "state_population_projections.csv"
    state_df.to_csv(state_out, index=False, lineterminator="\n")
    print(f"Wrote {len(state_df)} state rows -> {state_out}")

    # Allocate 2026 projections to the 780 current districts proportionally to pop_2011 within each state
    dist_path = DATA_DIR / "demographic" / "district_population_estimates.csv"
    dist_df = pd.read_csv(dist_path)
    assert len(dist_df) == 780
    orig_pop_sum = int(dist_df["pop_2011"].sum())

    projected = np.zeros(len(dist_df), dtype=np.int64)
    for state, grp in dist_df.groupby("state"):
        canon = clean_state_name(state)
        target = int(STATE_PROJECTIONS_THOUSANDS[canon][3]) * 1000
        pop11 = grp["pop_2011"].to_numpy(dtype=np.float64)
        shares = pop11 / pop11.sum()
        projected[grp.index.to_numpy()] = _largest_remainder(shares, target)

    dist_df["pop_2026_projected"] = projected
    assert int(dist_df["pop_2011"].sum()) == orig_pop_sum  # pop_2011 untouched
    assert int(dist_df["pop_2026_projected"].sum()) == sum_2026 * 1000
    dist_df.to_csv(dist_path, index=False, lineterminator="\n")
    print(f"Updated {dist_path}: pop_2011={orig_pop_sum:,} (unchanged), pop_2026_projected={int(projected.sum()):,}")


if __name__ == "__main__":
    build_population_projections()
