"""Set ``source_url`` of the ICD, ICP, MMLP and waterway rows from docs/review/hub_source_check.csv.

That table is the evidence: per row, the document that names the facility, what it says there, and the date it was
read. A row without such a document keeps the source it was compiled from, even when that is Wikipedia: a page that
does not mention the facility is not a source for it. Idempotent.

Usage: python scripts/clean/set_hub_sources.py
"""
from __future__ import annotations

import pathlib
import sys

import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from standardize import DATA_DIR, REPO_ROOT  # noqa: E402

CHECKS = REPO_ROOT / "docs" / "review" / "hub_source_check.csv"


def main() -> None:
    checks = pd.read_csv(CHECKS, dtype=str, keep_default_na=False)
    for file, rows in checks.groupby("file"):
        path = DATA_DIR / "logistics_hubs" / file
        table = pd.read_csv(path, dtype=str, keep_default_na=False)
        urls = dict(zip(rows["hub_code"], rows["source_url"]))
        names = dict(zip(table["hub_code"], table["name"]))
        wrong = [code for code, name in zip(rows["hub_code"], rows["name"]) if names.get(code) != name]
        if wrong:
            raise SystemExit(f"{file}: hub_code and name do not match for {wrong}")
        table["source_url"] = [urls.get(code, url) for code, url in zip(table["hub_code"], table["source_url"])]
        table.to_csv(path, index=False, lineterminator="\n")
        print(f"{file}: {len(urls)} rows, results {rows['result'].value_counts().to_dict()}")


if __name__ == "__main__":
    main()
