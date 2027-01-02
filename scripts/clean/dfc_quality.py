"""Station evidence carried alongside DFC prices, without changing the published cost model."""
from __future__ import annotations

import pandas as pd

DFC_MODE = "Dedicated Freight Corridor (DFC)"


def station_warnings(stations: pd.DataFrame) -> dict[str, str]:
    """The register explicitly flags stations missing from the cited DFCCIL list.

    A station can also be approximate without being absent from that list. Keep the two distinct.
    """
    if not {"station_name", "note"} <= set(stations.columns):
        return {}
    flagged = stations["note"].astype("string").str.contains("Not in DFCCIL", regex=False, na=False)
    return {row.station_name: f"DFC access via {row.station_name} is unconfirmed. {row.note}"
            for row in stations.loc[flagged].itertuples() if pd.notna(row.station_name)}
