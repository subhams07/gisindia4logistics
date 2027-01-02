"""`gisindia4logistics plan …`: planning studies on this computer, from files or a few options."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys
from typing import Any


def _refuse(message: str) -> None:
    from server.models.insight_vocabulary import ToolInputError
    raise ToolInputError(message)


def _json_file(source: str) -> Any:
    """The JSON in a file, or on standard input for ``-``."""
    try:
        text = sys.stdin.read().removeprefix("\ufeff") if source == "-" else Path(source).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        _refuse(f"Cannot read {source}.")
    try:
        return json.loads(text)
    except ValueError as error:
        _refuse(f"{'Standard input' if source == '-' else source} is not valid JSON (line {getattr(error, 'lineno', '?')}).")


def _request(args, **given: Any) -> dict[str, Any]:
    """The request file with the options on top. Options that were not used leave the file's value."""
    data = _json_file(args.request) if args.request else {}
    if not isinstance(data, dict):
        _refuse("The request must be a JSON object.")
    return {**data, **{k: v for k, v in given.items() if v is not None}}


def _listed(text: str | None) -> list[str] | None:
    return None if text is None else [part.strip() for part in text.split(",") if part.strip()]


def _place(text: str) -> Any:
    """'lat,lon', a location reference as JSON, or the name of a place."""
    if text.lstrip().startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            _refuse("The location is not valid JSON.")
    try:
        latitude, longitude = map(float, text.split(","))
        return {"type": "coordinate", "latitude": latitude, "longitude": longitude}
    except ValueError:
        return {"type": "place", "query": text}


def _tables(args, *kinds: str) -> dict[str, list[dict[str, Any]]]:
    """Rows of the CSV files given for a study, by kind. Any problem in them stops the study."""
    from gisindia4logistics import sdk
    fields, rows, used = sdk.planning_options()["place_columns"], {}, set()
    for kind in kinds:
        if (source := getattr(args, kind)) is None:
            continue
        header = _header(source)
        mapping = {}
        for given in args.column:           # one --column serves every file that has this column
            field, _, column = given.partition("=")
            if field in fields[kind] and column in header:
                mapping[field] = column
                used.add(given)
        found = sdk.read_places(kind, source, mapping=mapping)
        _show_issues(found["issues"])
        if found["columns_ignored"]:
            print(f"{source}: columns not used: {', '.join(found['columns_ignored'])}", file=sys.stderr)
        rows[kind] = found["records"]
    for given in args.column:
        if given not in used:
            _refuse(f"--column {given}: write FIELD=COLUMN, with one of these fields and a column of your file: "
                    + ", ".join(dict.fromkeys(f for kind in kinds for f in fields[kind])))
    return rows


def _header(source: str) -> list[str]:
    try:
        with open(source, encoding="utf-8-sig", newline="") as file:
            return [c.strip() for c in next((row for row in csv.reader(file) if any(c.strip() for c in row)), [])]
    except OSError:
        _refuse(f"Cannot read {source}.")
    except (UnicodeDecodeError, csv.Error):
        return []                           # reading the rows says what is wrong


def _show_issues(issues: list[dict[str, Any]]) -> None:
    if issues:
        for i in issues:
            where = i["file"] + (f" line {i['line']}" if i["line"] else "") + (f", {i['field']}" if i["field"] else "")
            print(f"{where}: {i['reason']}. {i['remedy']}.", file=sys.stderr)
        _refuse(f"{len(issues)} problem{'s' if len(issues) != 1 else ''} to correct first.")


def _progress(stage: str, done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r\033[K{stage} {done:,}/{total:,}", end="" if done < total else "\n", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# What is shown and saved
# --------------------------------------------------------------------------- #


def _agreed(args) -> None:
    """A private export holds everything that was entered, so writing one is confirmed, before the study runs."""
    if not args.save or args.share or args.yes:
        return
    if not sys.stdin.isatty():
        _refuse("--save writes everything you entered. Add --yes to confirm, or --share for a summary without names, places and rates.")
    if input(f"Write everything you entered to {args.save}? [y/N] ").strip().casefold() not in ("y", "yes"):
        _refuse("Nothing was written.")


def _finish(args, result: dict[str, Any], *, request: dict[str, Any] | None = None, run: Any = None) -> None:
    from gisindia4logistics import sdk
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        from server.models.planning import PlanningResult
        from server.services.planning.brief import plain
        print(plain(PlanningResult.model_validate(result)), end="")
    if args.save:
        study = {"run": run} if run is not None else {"request": request, "result": result}
        try:
            folder = sdk.export_study(args.save, kind="shared" if args.share else "private", overwrite=args.overwrite, **study)
        except OSError:
            _refuse(f"Cannot write to {args.save}.")
        print(f"Saved to {folder}", file=sys.stderr)


def _study(args, calculate, request: dict[str, Any]) -> None:
    _agreed(args)
    _finish(args, calculate(request, progress=_progress), request=request)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_freight(args) -> None:
    from gisindia4logistics import sdk
    origin = {"type": "district", "district": args.origin, **({"state": args.state} if args.state else {})} if args.origin else None
    _study(args, sdk.compare_freight, _request(
        args, origin=origin, tonnes_per_month=args.tonnes, cargo=args.cargo, port_codes=_listed(args.ports), modes=_listed(args.modes),
        evidence_policy="documented" if args.documented else None))


def cmd_warehouses(args) -> None:
    from gisindia4logistics import sdk
    request = _request(args, new_site_count=args.open, max_hours=args.max_hours, weight_unit=args.unit, weight_vintage=args.vintage)
    request |= _tables(args, "sites", "demand")
    _study(args, sdk.plan_warehouses, request)


def cmd_resilience(args) -> None:
    from gisindia4logistics import sdk
    from server.services.planning import exports
    request = _request(args, max_hours=args.max_hours)
    request |= _tables(args, "facilities", "records")
    if args.records and any(r.get("assigned_facility_id") for r in request["records"]):
        request.setdefault("allocation_basis", "observed")      # the facility used today
    if args.baseline:
        path = Path(args.baseline)
        request["baseline_run"] = _json_file(str(path / exports.RUN if path.is_dir() else path))
        if args.case:
            request["baseline_run_case_id"] = args.case
    closed = [{"case_id": f"{i} closed", "event": {"type": "facility_closed", "facility_id": i}} for i in args.close]
    if closed:
        request["scenarios"] = [*request.get("scenarios", []), *closed]
    _study(args, sdk.assess_resilience, request)


def cmd_network(args) -> None:
    from gisindia4logistics import sdk
    from server.services.planning.contract import quantity
    if args.template or args.example:
        return _write_files(args.template or args.example, sdk.planning_templates()["network" if args.template else "network_example"])
    if not args.folder:
        _refuse("Name the folder with study.json and the CSV files, or start with --example DIR.")
    found = sdk.read_network(args.folder, scenarios=_json_file(args.scenarios) if args.scenarios else (), compare_without_sites=args.without,
                             solver_seconds=args.seconds)
    for name, info in found["files"].items():
        print(f"{name}: {info['accepted']:,} of {info['rows']:,} rows accepted" + (f"; columns not used: {', '.join(info['ignored_columns'])}" if info["ignored_columns"] else ""),
              file=sys.stderr)
    print(f"Tonnes accepted: {quantity(found['tonnes']['accepted'])}, rejected: {quantity(found['tonnes']['rejected'])}", file=sys.stderr)
    for reason in dict.fromkeys(f"{n['file']}: {n['reason']}. {n['remedy']}." for n in found["notices"]):
        print(f"note: {reason}", file=sys.stderr)
    _show_issues(found["issues"])
    if args.check:
        print("Nothing blocks a solve.", file=sys.stderr)
        return
    _study(args, sdk.plan_network, found["request"])


def cmd_sections(args) -> None:
    from gisindia4logistics import sdk
    given = {"near": args.near and _place(args.near), "origin": args.start and _place(args.start), "destination": args.end and _place(args.end),
             "radius_km": args.radius_km, "limit": args.limit}
    found = sdk.list_road_sections({k: v for k, v in given.items() if v is not None})
    if args.json:
        print(json.dumps(found, ensure_ascii=False, indent=2, allow_nan=False))
        return
    for s in found["sections"]:
        print(f"{s['section_id']:>12}  {s['km']:7.1f} km  {s['road'] or 'unnumbered road'}")
    print(f"{found['sections_found']:,} sections. {found['note_on_selection']}\nNetwork: {found['graph_fingerprint']}")


def cmd_open(args) -> None:
    from gisindia4logistics import sdk
    _agreed(args)
    try:
        found = sdk.open_study(args.run)
    except OSError:
        _refuse(f"Cannot read {args.run}.")
    if found["historical"]:
        print("This is a saved result. Since then these have changed: " + ", ".join(d["what"] for d in found["differences"])
              + ". `plan rerun` asks the same question again of today's data.", file=sys.stderr)
    _finish(args, found["result"], run=args.run)


def cmd_rerun(args) -> None:
    from gisindia4logistics import sdk
    _agreed(args)
    try:
        asked = sdk._saved_run(args.run).request         # the question is enough: a damaged result can still be made again
    except OSError:
        _refuse(f"Cannot read {args.run}.")
    _finish(args, sdk.rerun_study(args.run, progress=_progress), request=asked)


def cmd_templates(args) -> None:
    from gisindia4logistics import sdk
    _write_files(args.folder, sdk.planning_templates()["places"])


def _write_files(folder: str, files: dict[str, str]) -> None:
    """New files only: a file that is there already may be someone's work."""
    target = Path(folder)
    if taken := [name for name in files if (target / name).exists()]:
        _refuse(f"{folder} already has {', '.join(taken)}. Choose another folder.")
    target.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (target / name).write_text(text, encoding="utf-8", newline="")
    print(f"Wrote {', '.join(files)} to {target}")


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #


def add_commands(subparsers) -> None:
    plan = subparsers.add_parser("plan", help="Planning studies: freight, warehouse locations, resilience and networks",
                                 description="Studies run on this computer. Nothing you enter is sent anywhere, and nothing is written unless you add --save.")
    plan.set_defaults(func=lambda args: plan.print_help())
    commands = plan.add_subparsers(dest="plan_command", metavar="STUDY")

    def study(name: str, function, help: str, request: bool = True) -> argparse.ArgumentParser:
        p = commands.add_parser(name, help=help, description=help)
        if request:
            p.add_argument("request", nargs="?", metavar="REQUEST.json", help="The request as a JSON file, or - for standard input; the options below replace its fields")
        p.add_argument("--json", action="store_true", help="Print the full result as JSON")
        p.add_argument("--save", metavar="DIR", help="Write the study to a new folder: run.json, tables and a page to print")
        p.add_argument("--share", action="store_true", help="With --save: write only a summary without names, places and rates")
        p.add_argument("--yes", action="store_true", help="With --save: write everything you entered without asking")
        p.add_argument("--overwrite", action="store_true", help="With --save: replace an earlier export")
        p.set_defaults(func=function)
        return p

    p = study("freight", cmd_freight, "Rank ports and modes for the freight of one district")
    p.add_argument("--origin", metavar="DISTRICT")
    p.add_argument("--state", help="State of the origin; needed for names such as Bilaspur")
    p.add_argument("--tonnes", type=float, help="Tonnes a month")
    p.add_argument("--cargo", help="Kind of cargo (default: general)")
    p.add_argument("--ports", metavar="A,B", help="Port codes or names (default: all 22)")
    p.add_argument("--modes", metavar="road,rail,dfc")
    p.add_argument("--documented", action="store_true", help="Leave out rail and DFC services that no public document shows")

    column = dict(action="append", default=[], metavar="FIELD=COLUMN", help="Which column of your file holds a field, e.g. weight='MT per month'")
    p = study("warehouses", cmd_warehouses, "Find the best 1-3 warehouse sites of your list")
    p.add_argument("--sites", metavar="CSV", help="Your sites: site_id, role and a location")
    p.add_argument("--demand", metavar="CSV", help="Your customers: demand_id, weight and a location")
    p.add_argument("--column", **column)
    p.add_argument("--unit", choices=["tonnes_per_month", "orders_per_month", "customers", "residents_proxy"], help="What the weights count")
    p.add_argument("--vintage", help="Year or source of the weights")
    p.add_argument("--open", type=int, metavar="N", help="New sites to open, 1-3")
    p.add_argument("--max-hours", type=float, help="Drive time limit in hours (default: 4)")

    p = study("resilience", cmd_resilience, "Compare today with a closure, a slower road, a new terminal or a new expressway")
    p.add_argument("--baseline", metavar="RUN", help="A saved freight or warehouse study: its folder or run.json")
    p.add_argument("--case", help="Case of the saved study to start from (default: baseline)")
    p.add_argument("--facilities", metavar="CSV")
    p.add_argument("--records", metavar="CSV", help="Your shipments or customers: record_id, weight, a location and the facility used today")
    p.add_argument("--column", **column)
    p.add_argument("--close", action="append", default=[], metavar="FACILITY", help="Add a case in which this facility is closed; may be repeated")
    p.add_argument("--max-hours", type=float, help="Service limit in hours")

    p = study("network", cmd_network, "Rebuild today's network from your files and find the least-cost plan", request=False)
    p.add_argument("folder", nargs="?", metavar="FOLDER", help="Folder with study.json, nodes.csv, warehouses.csv, shipments.csv, lanes.csv and paths.csv")
    p.add_argument("--scenarios", metavar="JSON", help="File with a list of changed cases")
    p.add_argument("--without", action="append", default=[], metavar="SITE", help="Also solve without this site; may be repeated")
    p.add_argument("--seconds", type=float, default=120.0, help="Time limit for each case (default: 120)")
    p.add_argument("--check", action="store_true", help="Only check the files")
    p.add_argument("--template", metavar="DIR", help="Write blank files to a folder")
    p.add_argument("--example", metavar="DIR", help="Write a small made-up study to a folder")

    p = commands.add_parser("sections", help="List road sections to close or slow down in a resilience study")
    p.add_argument("--near", metavar="PLACE", help="'lat,lon', a place name, or a location reference as JSON")
    p.add_argument("--radius-km", type=float)
    p.add_argument("--from", dest="start", metavar="PLACE")
    p.add_argument("--to", dest="end", metavar="PLACE")
    p.add_argument("--limit", type=int)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sections)

    study("open", cmd_open, "Show a saved study and say what has changed since", request=False).add_argument("run", metavar="RUN", help="Folder of the export, or its run.json")
    study("rerun", cmd_rerun, "Ask a saved study's question again of today's data", request=False).add_argument("run", metavar="RUN", help="Folder of the export, or its run.json")
    p = commands.add_parser("templates", help="Write blank CSV files for sites, demand, facilities and records")
    p.add_argument("folder", metavar="DIR")
    p.set_defaults(func=cmd_templates)
