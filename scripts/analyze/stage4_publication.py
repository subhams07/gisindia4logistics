"""Compare a staged Stage 4 run with the published one, audit it, then copy it to data/analysis.

    python -m scripts.analyze.stage4_publication <stage>/analysis --compare-only
    python -m scripts.analyze.stage4_publication <stage>/analysis

Read the comparison before publishing: a road change can make some districts slower. The previous run stays in git.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.analyze.producer_io import MANIFEST_FILENAME, sha256_file
from scripts.analyze.producer_manifest import REQUIRED_ARTIFACTS, validate_manifest
from scripts.audit import stage4_checks

REPO_ROOT = Path(__file__).resolve().parents[2]
SUMMARY, _, MATRIX, FREIGHT, HINTERLAND, *ISOCHRONES = REQUIRED_ARTIFACTS
KEY = ["state", "district"]


def _paired(new, old):
    """Rows of two district tables side by side (suffixes _new, _old), districts in both only."""
    return new.merge(old, on=KEY, suffixes=("_new", "_old"))


def compare_runs(new_dir, old_dir) -> list[str]:
    """What a new run changes for users, one line per finding."""
    new_dir, old_dir = Path(new_dir), Path(old_dir)
    changed = [name for name in REQUIRED_ARTIFACTS
               if not (old_dir / name).exists() or sha256_file(new_dir / name) != sha256_file(old_dir / name)]
    if not changed:
        return ["all seven outputs are identical to the published run"]
    lines = ["changed files: " + ", ".join(changed)]
    for name in (SUMMARY, MATRIX):
        if name not in changed or not (old_dir / name).exists():
            continue
        new, old = pd.read_csv(new_dir / name), pd.read_csv(old_dir / name)
        pairs = _paired(new, old)
        if len(pairs) != len(new) or len(new) != len(old):
            lines.append(f"{name}: {len(old)} districts before, {len(new)} now, {len(pairs)} in both")
        for column in [c for c in new if "drive" in c and "hours" in c and c in old]:
            delta = pairs[f"{column}_new"] - pairs[f"{column}_old"]
            lost = int((pairs[f"{column}_new"].isna() & pairs[f"{column}_old"].notna()).sum())
            slower, faster = delta > 0.05, delta < -0.05
            if lost or slower.any() or faster.any():
                worst = f"; most slower: {pairs.loc[delta.idxmax(), 'district']} +{delta.max():.1f} h" if slower.any() else ""
                lines.append(f"{column}: {int(slower.sum())} slower, {int(faster.sum())} faster, {lost} lost{worst}")
    for name, column in ((FREIGHT, "optimal_mode"), (HINTERLAND, "primary_port")):
        if name in changed and (old_dir / name).exists():
            pairs = _paired(pd.read_csv(new_dir / name, keep_default_na=False), pd.read_csv(old_dir / name, keep_default_na=False))
            moved = pairs[pairs[f"{column}_new"] != pairs[f"{column}_old"]]
            lines.append(f"{column}: {len(moved)} districts changed" + (", e.g. " + ", ".join(moved.district.head(5)) if len(moved) else ""))
    return lines


def publish(stage_dir, target_dir, *, source_root, cache_dir) -> None:
    """Copy a run that passes every Stage 4 check over the published one, manifest last."""
    stage, target, failed = Path(stage_dir), Path(target_dir), []

    def check(dataset, name, severity, ok, detail=""):
        if not ok and severity == "FAIL":
            failed.append(f"{dataset}: {name} ({detail})")
    stage4_checks.run(check, source_root, stage, cache_dir)
    if failed:
        raise ValueError("The staged run is not publishable: " + "; ".join(failed))
    target.mkdir(parents=True, exist_ok=True)
    for name in (*REQUIRED_ARTIFACTS, MANIFEST_FILENAME):
        temporary = target / f".{name}.new"
        shutil.copyfile(stage / name, temporary)
        os.replace(temporary, target / name)
    issues = validate_manifest(target, source_root=source_root, code_root=REPO_ROOT)
    if issues:
        raise ValueError("Published files do not match the staged run: " + "; ".join(issues))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--data-dir", type=Path, default=REPO_ROOT / "data")
    parser.add_argument("--cache-dir", type=Path, default=REPO_ROOT / "outputs" / "cache", help="highway-graph cache")
    parser.add_argument("--compare-only", action="store_true")
    args = parser.parse_args(argv)
    target = args.data_dir / "analysis"
    print("\n".join(compare_runs(args.stage, target)))
    if not args.compare_only:
        publish(args.stage, target, source_root=args.data_dir, cache_dir=args.cache_dir)
        print(f"published to {target}")


if __name__ == "__main__":
    main()
