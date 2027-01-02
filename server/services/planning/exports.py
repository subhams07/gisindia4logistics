"""Take a study away: a bundle that reproduces it, tables for a spreadsheet, a page to print, and a summary to share.

The private files hold everything that was entered. The summary to share is built from a short list of permitted
measures, so a private field can never slip into it by being new.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Any
import zipfile

from pydantic import BaseModel

from gisindia4logistics import __version__
from server.models.insight_vocabulary import ToolInputError
from server.models.planning import (
    FreightPlanRequest, NetworkPlanRequest, PlanningResult, ResiliencePlanRequest, SavedRun, WarehousePlanRequest,
)
from server.services.planning.contract import Progress, as_saved, stage4_run, validated

MAX_RUN_BYTES = 64 * 1024 * 1024
RUN, BRIEF, SUMMARY, SUMMARY_PAGE, TABLES = "run.json", "brief.html", "summary.csv", "summary.html", "tables"
KINDS = ("private", "shared")
_FORMULA = tuple("=+-@\t\r\n＝＋－＠")


def _operation(name: str) -> tuple[type[BaseModel], Callable[..., PlanningResult]]:
    from server.services.planning import freight, network, resilience, warehouses

    return {"freight": (FreightPlanRequest, freight.compare_freight), "warehouses": (WarehousePlanRequest, warehouses.plan_warehouses),
            "resilience": (ResiliencePlanRequest, resilience.assess_resilience), "network": (NetworkPlanRequest, network.plan_network)}[name]


def run_of(request: BaseModel | dict[str, Any], result: PlanningResult | dict[str, Any]) -> SavedRun:
    """The study with what was asked for, ready to save."""
    result = result if isinstance(result, PlanningResult) else validated(PlanningResult, result)
    model, _ = _operation(result.operation)
    asked = validated(model, request).model_dump(mode="json", exclude_unset=True)
    return SavedRun(software_version=__version__, saved_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), request=asked, result=result)


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #


def cell(value: Any) -> str:
    """One CSV cell at full precision. Text that a spreadsheet would run as a formula gets an apostrophe in front."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, (list, tuple)):
        value = "; ".join(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v) for v in value)
    text = str(value)
    return "'" + text if text.startswith(_FORMULA) else text


def table(rows: Iterable[dict[str, Any]]) -> str:
    """CSV text with every key that occurs as a column, in the order the keys first appear."""
    rows = list(rows)
    columns = list(dict.fromkeys(k for r in rows for k in r))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(columns)
    writer.writerows([cell(r.get(c)) for c in columns] for r in rows)
    return out.getvalue()


def _flat(values: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Nested figures as single columns: {"solver": {"status": …}} becomes solver_status. Lists of records are left out."""
    out: dict[str, Any] = {}
    for key, value in values.items():
        if isinstance(value, dict):
            out.update(_flat(value, f"{prefix}{key}_"))
        elif not (isinstance(value, list) and value and isinstance(value[0], dict)):
            out[prefix + key] = value
    return out


def _records(values: dict[str, Any], prefix: str = "") -> Iterable[tuple[str, list[dict[str, Any]]]]:
    for key, value in values.items():
        if isinstance(value, dict):
            yield from _records(value, f"{prefix}{key}_")
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            yield prefix + key, value


def tables(run: SavedRun) -> dict[str, str]:
    """Flat tables by name. Every line carries the run and case it belongs to; units are in the column names."""
    result, out, lists = run.result, {}, {}

    def of(case) -> dict[str, Any]:
        return {"run_id": result.run_id, "case_id": case.case_id, "baseline_case_id": case.baseline_case_id}

    def codes(case, row: dict[str, Any] | None) -> list[str]:
        keys = {None} if row is None else {row.get("row_id"), row.get("port_code")} - {None}
        return sorted({w.code for w in result.warnings if w.case_id in (None, case.case_id) and w.row_id in keys})

    rows, cases, changes, exclusions = [], [], [], []
    for c in result.cases:
        rows += [{**of(c), **r, "warning_codes": codes(c, r), "case_warning_codes": codes(c, None)} for r in c.rows]
        cases.append({**of(c), "status": c.status, **_flat(c.totals), "warning_codes": codes(c, None)})
        changes += [{**of(c), **change} for change in c.changes]
        exclusions += [{**of(c), **x} for x in c.exclusions]
        for name, records in _records(c.totals):
            lists.setdefault(name, []).extend({**of(c), **r} for r in records)
    out["rows"], out["cases"] = table(rows), table(cases)
    out.update((name, table(found)) for name, found in (("changes", changes), ("exclusions", exclusions), *lists.items()) if found)
    if result.warnings:
        out["warnings"] = table({"run_id": result.run_id, **w.model_dump()} for w in result.warnings)
    out["about"] = table(about(run))
    return out


def about(run: SavedRun) -> list[dict[str, Any]]:
    """What the tables were made from, as name and value."""
    r = run.result
    facts = {"operation": r.operation, "run_id": r.run_id, "status": r.status, "saved_at": run.saved_at, "software_version": run.software_version,
             **_flat({"metadata": r.metadata.model_dump(mode="json"), "provenance": r.provenance, "inputs": r.inputs}),
             "blank_cells": "not available; never zero",
             "text_starting_with_an_apostrophe": "a spreadsheet would run the text after it as a formula; run.json has the exact text"}
    return [{"name": k, "value": v} for k, v in facts.items()]


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #


def files(run: SavedRun, kind: str, store=None) -> dict[str, bytes]:
    """File contents by relative path. ``private`` holds every input; ``shared`` only the permitted summary."""
    from server.dependencies import get_data_store
    from server.services.planning import brief

    if kind not in KINDS:
        raise ToolInputError("kind must be private (everything, for you) or shared (a summary without rates, IDs or places)")
    if kind == "shared":
        measures = brief.permitted(run.result)
        return {SUMMARY: _text(table(measures), bom=True), SUMMARY_PAGE: _text(brief.summary_page(run, measures))}
    return {RUN: _text(run.model_dump_json(indent=1)), BRIEF: _text(brief.page(run, store or get_data_store())),
            **{f"{TABLES}/{name}.csv": _text(text, bom=True) for name, text in tables(run).items()}}


def _text(text: str, *, bom: bool = False) -> bytes:
    return ("\ufeff" + text if bom else text).encode("utf-8")       # spreadsheets need the mark to read UTF-8


def archive(content: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in content.items():
            z.writestr(name, data)
    return out.getvalue()


MANIFEST = ".gisindia4logistics-export.json"


def _linked(path: Path) -> bool:
    # Windows junctions are reparse points too. Do not follow them when checking a folder.
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _ours(folder: Path) -> bool:
    """Only an intact export made by save() may be replaced, including its exact directory tree."""
    try:
        manifest = folder / MANIFEST
        if _linked(folder) or _linked(manifest) or not manifest.is_file():
            return False
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(saved, dict) or saved.get("format") != "gisindia4logistics-export-1":
            return False
        expected = saved.get("files")
        if not isinstance(expected, dict) or not expected:
            return False
        found = {}
        directories = set()
        pending = [folder]
        while pending:
            for path in pending.pop().iterdir():
                if _linked(path):
                    return False
                name = path.relative_to(folder).as_posix()
                if path.is_dir():
                    directories.add(name)
                    pending.append(path)
                elif path != manifest:
                    if name not in expected or not path.is_file():
                        return False
                    with path.open("rb") as stream:
                        digest = hashlib.sha256()
                        for chunk in iter(lambda: stream.read(65536), b""):
                            digest.update(chunk)
                        found[name] = digest.hexdigest()
        return found == expected and directories == {p.as_posix() for name in found for p in Path(name).parents if p != Path(".")}
    except (OSError, ValueError, RecursionError):
        return False


def save(content: dict[str, bytes], folder: str | os.PathLike, *, overwrite: bool = False) -> Path:
    """Write an export as a new folder in one step: it is there in full or not at all."""
    target = Path(folder).expanduser().absolute()
    if target.is_symlink() or (target.exists() and _linked(target)):
        raise ToolInputError("Choose a folder that is not a link.")
    if target.exists() and not (target.is_dir() and not any(target.iterdir())):
        if not overwrite:
            raise ToolInputError("There is already something at this place. Choose a new folder, or allow overwriting an earlier export.")
        if not (target.is_dir() and _ours(target)):
            raise ToolInputError("The folder holds other files too, so it is not replaced. Choose a new folder.")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".export-", dir=target.parent))
    installed = False
    try:
        for name, data in content.items():
            path = staging / "new" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest = {"format": "gisindia4logistics-export-1",
                    "files": {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}}
        (staging / "new" / MANIFEST).write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        if target.exists():
            os.replace(target, staging / "old")
            # Check again after the move in case something changed while the new files were written.
            old = staging / "old"
            if _linked(old) or not old.is_dir() or (any(old.iterdir()) and not (overwrite and _ours(old))):
                raise ToolInputError("The destination changed during export. Choose another folder.")
        os.replace(staging / "new", target)
        installed = True
    except BaseException:
        if (staging / "old").exists() and not target.exists():
            os.replace(staging / "old", target)
        raise
    finally:
        # Preserve the old copy if restoring it failed.
        if installed or not os.path.lexists(staging / "old"):
            shutil.rmtree(staging, ignore_errors=True)
    return target


# --------------------------------------------------------------------------- #
# Opening a saved study again
# --------------------------------------------------------------------------- #


def read_run(content: bytes | str | dict[str, Any]) -> SavedRun:
    """A saved study from the text of its run.json."""
    if not isinstance(content, dict):
        if len(content) > MAX_RUN_BYTES:
            raise ToolInputError(f"The file is over {MAX_RUN_BYTES // 2**20} MiB, which no saved study needs.")
        try:
            content = json.loads(content.decode("utf-8-sig") if isinstance(content, bytes) else content.removeprefix("\ufeff"))
        except (ValueError, RecursionError):
            content = None
    if not isinstance(content, dict) or content.get("format") != SavedRun.model_fields["format"].default:
        raise ToolInputError(f"This is not a saved study. Use the {RUN} of an export.")
    if content.get("format_version") != 1:
        raise ToolInputError("The study was saved by a newer version of the software. Update, then open it.")
    return validated(SavedRun, content)


def checked(run: SavedRun, store) -> SavedRun:
    """A study from outside, after everything that can be asked of it was made once. Otherwise a missing field would end in an internal error."""
    from server.services.planning import brief, study_map

    with as_saved():
        json.dumps(run.request, allow_nan=False)
        brief.plain(run.result), brief.permitted(run.result), tables(run), study_map.map_data(run, store)
    return run


def differences(run: SavedRun, store) -> list[dict[str, Any]]:
    """What changed since the study was saved. An empty list means that a rerun reads the same data and code."""
    from server.services import routing_facade
    from server.services.planning import travel

    now, saved = routing_facade.metadata_for_store(store), run.result
    seen = [("software version", run.software_version, __version__), ("data version", saved.metadata.data_version, now.data_version),
            ("model version", saved.metadata.model_version, now.model_version)]
    if saved.provenance.get("stage4_run_id"):
        seen.append(("published analysis run", saved.provenance["stage4_run_id"], stage4_run(store)))
    network = travel.loaded_fingerprint(store)       # known without waiting only when the road graph is in memory
    if saved.provenance.get("graph_fingerprint") and network:
        seen.append(("road network", saved.provenance["graph_fingerprint"], network))
    return [{"what": what, "saved": old, "now": new} for what, old, new in seen if old != new]


def opened(run: SavedRun, store) -> dict[str, Any]:
    """The saved result, marked historical when data or software have moved on since."""
    changed = differences(checked(run, store), store)
    return {"historical": bool(changed), "differences": changed, "saved_at": run.saved_at, "operation": run.result.operation,
            "request": run.request, "result": run.result.model_dump(mode="json")}


def rerun(run: SavedRun, store=None, progress: Progress | None = None) -> PlanningResult:
    """The same question asked again of today's data, as a new run. The saved one is not touched."""
    _, operation = _operation(run.result.operation)
    result = operation(run.request, store, progress)
    result.provenance["rerun_of"] = run.result.run_id
    return result
