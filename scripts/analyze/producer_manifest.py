"""Provenance of the seven Stage 4 outputs: one JSON file with the hash of every output, input and code file.

``stage4_generate`` writes it last, so a directory with a valid manifest holds one complete run. The audit and
the tests recompute the hashes: an edited output, input or producer file is reported until Stage 4 is rerun.
"""
from __future__ import annotations

import ast
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile

import pandas as pd

from scripts.analyze.highway_pair_kernel import MIN_SUPPORTED_COMPONENT_NODES
from scripts.analyze.producer_io import MANIFEST_FILENAME, sha256_file

SCHEMA_VERSION = 2
CODE_ENTRY = "scripts/analyze/stage4_generate.py"
REQUIRED_ARTIFACTS = (
    "nh_district_travel_time_summary.csv",
    "nh_district_travel_time_summary.parquet",
    "nh_district_port_matrix.csv",
    "district_freight_modal_split.csv",
    "district_port_hinterland_catchment.csv",
    "major_ports_isochrones.geojson",
    "mmlp_isochrones.geojson",
)
FIXED_INPUTS = (
    "administrative/india_districts_lgd.geojson",
    "demographic/district_population_estimates.csv",
    "rail/railway_stations.csv",
    "rail/freight_terminals.csv",
    "logistics_hubs/ports.csv",
    "logistics_hubs/icds.csv",
    "logistics_hubs/mmlps.csv",
    "logistics_hubs/air_cargo.csv",
    "logistics_hubs/icps.csv",
    "roads/toll_plazas.csv",
)
HIGHWAY_SOURCES = ("roads/india_nh_network.parquet", "roads/india_nh_network.geojson")
RUN_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
LIMITATIONS = (
    "Strategic highway estimates, not navigation: no door-to-door routes, one-way rules or congestion.",
    "Freight costs and tolls are modelled; they are not official tariffs, and no rail network is routed.",
    "District populations are Census 2011 figures estimated for the current districts.",
    "The gravity parameters alpha and beta are uncalibrated (the values used are under config).",
    "Isochrones are approximate coverage: the convex hull of the highway nodes reached plus 8 km, on the piece of the "
    f"network nearest the hub (within 150 km, at least {MIN_SUPPORTED_COMPONENT_NODES} nodes).",
    "Recomputing the outputs does not make their sources newer or change their licences.",
)


def input_paths(source_root) -> dict[str, Path]:
    """The ten fixed inputs and the highway layer (Parquet if present, as in graph_builder), by logical path."""
    root = Path(source_root)
    highway = next((name for name in HIGHWAY_SOURCES if (root / name).is_file()), HIGHWAY_SOURCES[0])
    paths = {name: root / name for name in (*FIXED_INPUTS, highway)}
    missing = [name for name, path in paths.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing Stage 4 inputs: " + ", ".join(missing))
    return paths


def code_closure(repo_root, entry=CODE_ENTRY) -> list[str]:
    """Repository .py files the entry imports, directly or not (parsed from source, nothing is executed)."""
    root = Path(repo_root)
    script_names = {path.stem for path in (root / "scripts").rglob("*.py")}
    packages = {path.name for path in root.iterdir() if path.is_dir()}
    found, pending = set(), [entry]
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found.add(name)
        for node in ast.walk(ast.parse((root / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    raise ImportError(f"{name}: use absolute imports in the Stage 4 code")
                modules = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            else:
                continue
            for module in modules:
                top = module.split(".")[0]
                if top not in packages:
                    if top in script_names:
                        raise ImportError(f"{name}: import {top} through its package")
                    continue
                path = PurePosixPath(*module.split("."))
                candidates = [f"{path}.py", *(f"{p}/__init__.py" for p in (path, *path.parents))]
                pending += [c for c in candidates if (root / c).is_file()]
    return sorted(found)


def _describe(path) -> dict:
    path = Path(path)
    entry = {"sha256": sha256_file(path), "bytes": path.stat().st_size}
    if path.suffix == ".geojson":
        entry["features"] = len(json.loads(path.read_text(encoding="utf-8"))["features"])
    else:
        frame = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
        entry.update(rows=len(frame), columns=list(frame.columns))
    return entry


def hash_files(paths) -> dict[str, str]:
    return {name: sha256_file(path) for name, path in sorted(paths.items())}


def write_manifest(path, *, run_id, inputs, code_hashes, graph, config, elapsed_seconds) -> dict:
    """Describe the seven outputs next to ``path`` and write the manifest atomically."""
    path = Path(path)
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must match [A-Za-z0-9._-]{1,64}")
    manifest = {
        "schema_version": SCHEMA_VERSION, "run_id": run_id,
        "artifacts": {name: _describe(path.parent / name) for name in REQUIRED_ARTIFACTS},
        "inputs": inputs, "code_hashes": code_hashes, "graph": graph, "config": config,
        "limitations": list(LIMITATIONS), "elapsed_seconds": round(elapsed_seconds, 1),
        "library_versions": {name: importlib.metadata.version(name)
                             for name in ("pandas", "numpy", "scipy", "geopandas", "pyproj", "shapely")},
    }
    text = json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n"
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)
    return manifest


def read_manifest(path) -> dict:
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Not a schema {SCHEMA_VERSION} producer manifest")
    return manifest


def _changed(recorded, actual) -> list[str]:
    return sorted(name for name in {*recorded, *actual} if recorded.get(name) != actual.get(name))


def validate_manifest(artifact_root, *, source_root=None, code_root=None) -> list[str]:
    """Differences between the manifest and the files as they are now; an empty list means they match.

    Outputs are always checked; inputs and code only when their roots are given.
    """
    root = Path(artifact_root)
    try:
        manifest = read_manifest(root / MANIFEST_FILENAME)
        recorded, inputs, code = (manifest[key] for key in ("artifacts", "inputs", "code_hashes"))
    except (OSError, ValueError, KeyError) as error:
        return [f"manifest unreadable: {type(error).__name__}"]
    issues = []
    if set(recorded) != set(REQUIRED_ARTIFACTS):
        issues.append("the manifest does not list exactly the seven outputs")
    for name in REQUIRED_ARTIFACTS:
        try:
            if recorded.get(name) != _describe(root / name):
                issues.append(f"output changed: {name}")
        except Exception as error:  # Missing or unreadable as its format.
            issues.append(f"output unreadable: {name} ({type(error).__name__})")
    if source_root is not None:
        try:
            issues += [f"input changed: {name}" for name in _changed(inputs, hash_files(input_paths(source_root)))]
        except OSError as error:
            issues.append(str(error))
    if code_root is not None:
        actual = hash_files({name: Path(code_root) / name for name in code_closure(code_root)})
        issues += [f"code changed: {name}" for name in _changed(code, actual)]
    return issues
