"""Convert `<state>_village_access.csv` tables to Parquet during server image builds.

Preserves exact schema and dtypes via ``village_access_io.read_village_access_csv``
(zero-padded and alphanumeric village codes, literal ``NAN``/``NONE`` names,
nullable ``Int64`` district codes) and verifies row/column counts on re-read.
"""
from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path

import pyarrow.parquet as pq

from scripts.analyze.village_access_io import read_village_access_csv


def convert_file(
    csv_path: Path | str,
    parquet_path: Path | str | None = None,
    *,
    delete_csv: bool = False,
    compression: str = "zstd",
) -> Path:
    """Convert one village-access CSV to Parquet atomically and verify row/column parity."""
    src = Path(csv_path)
    dst = src.with_suffix(".parquet") if parquet_path is None else Path(parquet_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    df = read_village_access_csv(src)
    fd, tmp_name = tempfile.mkstemp(dir=dst.parent, prefix="." + dst.name + ".", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        df.to_parquet(tmp_path, index=False, compression=compression)
        meta = pq.ParquetFile(tmp_path).metadata
        if meta.num_rows != len(df) or meta.num_columns != len(df.columns):
            raise ValueError(
                f"Parquet verification mismatch for {src.name}: "
                f"expected ({len(df)}, {len(df.columns)}), got ({meta.num_rows}, {meta.num_columns})"
            )
        # mkstemp creates the file 0600; the server image runs as an unprivileged user.
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, dst)
    finally:
        tmp_path.unlink(missing_ok=True)

    if delete_csv:
        src.unlink()
    return dst


def convert_directory(
    analysis_dir: Path | str,
    *,
    delete_csv: bool = False,
    compression: str = "zstd",
) -> list[Path]:
    """Convert all ``*_village_access.csv`` files in ``analysis_dir`` to Parquet."""
    root = Path(analysis_dir)
    csv_files = sorted(root.glob("*_village_access.csv"))
    return [
        convert_file(csv_path, delete_csv=delete_csv, compression=compression)
        for csv_path in csv_files
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--analysis-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "data" / "analysis",
        help="Directory containing *_village_access.csv files (default: data/analysis).",
    )
    parser.add_argument(
        "--delete-csv",
        action="store_true",
        help="Delete each source CSV after Parquet verification succeeds.",
    )
    parser.add_argument(
        "--compression",
        default="zstd",
        help="Parquet compression codec (default: zstd).",
    )
    args = parser.parse_args(argv)
    written = convert_directory(
        args.analysis_dir,
        delete_csv=args.delete_csv,
        compression=args.compression,
    )
    if not written:
        raise SystemExit(f"No *_village_access.csv files found in {args.analysis_dir}")
    print(f"Converted {len(written)} village access tables to Parquet in {args.analysis_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
