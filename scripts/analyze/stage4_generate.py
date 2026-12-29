"""Generate the seven Stage 4 outputs in one run and write their manifest last.

    python -m scripts.analyze.stage4_generate --source-root data --stage-root <empty dir> --cache-root <dir> --run-id <id>

Everything goes to ``<stage-root>/analysis``; ``stage4_publication`` compares it with the published run and copies it
to ``data/analysis``. A failed run leaves files without a manifest. About 25 minutes on one core.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import math
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.analyze import generate_isochrones as isochrones
from scripts.analyze import intermodal_cost_engine as freight
from scripts.analyze import nh_travel_matrix as matrix
from scripts.analyze import port_hinterland_model as gravity
from scripts.analyze import producer_manifest as pm
from scripts.analyze.freight_cost_core import FreightCostParameters
from scripts.analyze.highway_pair_kernel import (
    CANDIDATE_K, CANDIDATE_MIN_SEP_M, CANDIDATE_WINDOW_EXTRA_M, MAX_FEEDER_DISTANCE_M,
)
from scripts.clean import graph_builder as builder

REPO_ROOT = Path(__file__).resolve().parents[2]
THRESHOLDS = {"major_port": [4., 8., 12., 24.], "mmlp": [4., 8., 12.]}
SUMMARY, PARQUET, MATRIX, FREIGHT, HINTERLAND, PORTS_ISO, MMLP_ISO = pm.REQUIRED_ARTIFACTS


def _freeze(source) -> tuple[dict, dict]:
    code = {name: REPO_ROOT / name for name in pm.code_closure(REPO_ROOT)}
    return pm.hash_files(pm.input_paths(source)), pm.hash_files(code)


def generate_stage4(*, source_root, stage_root, cache_root, run_id, alpha=0.85, beta=1.65) -> dict:
    """Run the four producers into ``stage_root/analysis`` and return the manifest."""
    started = time.perf_counter()
    source, stage, cache = (Path(root).resolve() for root in (source_root, stage_root, cache_root))
    if not pm.RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must match [A-Za-z0-9._-]{1,64}")
    if not all(math.isfinite(value) and value >= 0 for value in (alpha, beta)):
        raise ValueError("alpha and beta must be finite and not negative")
    if stage.is_relative_to(source) or cache.is_relative_to(source):
        raise ValueError("The stage and cache directories must be outside the source tree")
    if stage.exists() and any(stage.iterdir()):
        raise ValueError("The stage directory must be empty")
    inputs, code = _freeze(source)

    analysis = stage / "analysis"
    analysis.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    nh, highway = builder.load_highway_source(source)
    values = builder.load_or_build_cached_graph(nh, cache_dir=cache)
    builder.validate_graph_metadata(*values)
    graph = {"fingerprint": builder.compute_graph_fingerprint(nh), "selected_source": highway.relative_to(source).as_posix(),
             "node_count": int(values[0].shape[0]), "edge_count": int(values[0].nnz)}
    del nh, values

    parameters = FreightCostParameters()
    capacities = {name: capacity for name, capacity in gravity.COMMERCIAL_PORT_MATRIX_DATA.values()}
    summary, port_matrix, _ = matrix.build_travel_outputs(data_dir=source, cache_dir=cache)
    matrix.write_travel_outputs(summary, port_matrix, summary_csv=analysis / SUMMARY, summary_parquet=analysis / PARQUET,
                                port_matrix_csv=analysis / MATRIX)
    freight.compute_modal_costs(parameters, output_csv=analysis / FREIGHT, data_dir=source,
                                travel_csv=analysis / SUMMARY)
    gravity.run_port_gravity_model(alpha=alpha, beta=beta, custom_capacities=capacities, output_csv=analysis / HINTERLAND,
                                   data_dir=source, matrix_csv=analysis / MATRIX, scope="commercial")
    isochrones.generate_isochrones(data_dir=source, cache_dir=cache, output_dir=analysis,
                                   thresholds_ports=THRESHOLDS["major_port"], thresholds_mmlps=THRESHOLDS["mmlp"])
    if _freeze(source) != (inputs, code):
        raise ValueError("An input or producer file changed during generation")
    config = {"alpha": alpha, "beta": beta, "gravity_scope": "commercial", "capacities": capacities, "freight_parameters": asdict(parameters),
              "speeds": {**builder.SPEEDS, "default": builder.DEFAULT_SPEED}, "feeder_speed_kmh": matrix.ACCESS_SPEED,
              "snap_limit_km": MAX_FEEDER_DISTANCE_M / 1000, "candidate_k": CANDIDATE_K,
              "candidate_min_sep_m": CANDIDATE_MIN_SEP_M, "candidate_window_extra_m": CANDIDATE_WINDOW_EXTRA_M,
              "thresholds_hours": THRESHOLDS, "buffer_m": isochrones.BUFFER_M,
              "simplify_m": isochrones.SIMPLIFY_M, "concave_hull_ratio": isochrones.CONCAVE_HULL_RATIO}
    return pm.write_manifest(analysis / pm.MANIFEST_FILENAME, run_id=run_id, inputs=inputs, code_hashes=code, graph=graph,
                             config=config, elapsed_seconds=time.perf_counter() - started)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--stage-root", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--alpha", type=float, default=0.85)
    parser.add_argument("--beta", type=float, default=1.65)
    manifest = generate_stage4(**vars(parser.parse_args(argv)))
    print(json.dumps({key: manifest[key] for key in ("run_id", "graph", "elapsed_seconds")}, sort_keys=True))


if __name__ == "__main__":
    main()
