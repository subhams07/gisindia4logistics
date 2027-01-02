"""The page to print for a study, and the few measures of it that may be shared with anyone.

A brief states the question, today's position, the alternatives, what is not known and what to check. It is one HTML
file with no scripts, fonts or links to other servers, so opening it sends nothing anywhere.
"""
from __future__ import annotations

import base64
from collections import defaultdict
from html import escape
from html.parser import HTMLParser
import re
import textwrap
from typing import Any

from server.models.planning import BASELINE, OPTIMISED, PlanningCase, PlanningResult, RateOverrides, SavedRun
from server.services.planning.contract import BOUNDARY_NOTE, quantity, rupees_apart
from server.services.planning.study_map import OUTCOMES, UNIT, maps, outcome

LISTED = 25                   # rows of a long table that are printed; the CSV has them all
MODE = {"road": "road", "rail": "rail", "dfc": "rail on the freight corridor (DFC)"}
STYLE = """
body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;color:#1e2421;background:#fff;max-width:56rem;margin:2rem auto;padding:0 1.2rem}
h1{font-size:1.55rem;line-height:1.25;margin:0 0 .4rem}h2{font-size:1.1rem;margin:1.8rem 0 .4rem}h3{font-size:.98rem;margin:1.1rem 0 .3rem}
p{margin:.4rem 0}.meta,.note{color:#5a645f;font-size:.86rem}.lead{font-size:1.06rem}
table{border-collapse:collapse;width:100%;margin:.5rem 0;font-size:.88rem}th,td{padding:.32rem .55rem;border-bottom:1px solid #ddd5c6;text-align:left;vertical-align:top}
th{border-bottom:1.5px solid #8b8478;font-weight:600}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.scroll{overflow-x:auto}img{max-width:100%;height:auto;margin:.4rem 0}ul{margin:.3rem 0;padding-left:1.2rem}
.cols{columns:2;column-gap:2rem;font-size:.84rem}.cols li{break-inside:avoid}
@media print{body{margin:0;max-width:none;font-size:10.5pt}h2,h3{break-after:avoid}tr,img{break-inside:avoid}thead{display:table-header-group}.scroll{overflow:visible}@page{size:A4;margin:14mm}}
"""


# --------------------------------------------------------------------------- #
# Pieces of a page
# --------------------------------------------------------------------------- #


class N(str):
    """A figure, set to the right."""


GAP = N("–")                  # explained once at the foot of every page


def num(value: float | None, digits: int = 1, unit: str = "") -> N:
    return GAP if value is None else N(f"{value:,.{digits}f}{unit}")


def money(value: float | None, per: str = "") -> N:
    return GAP if value is None else N(f"{'−' if value < 0 else ''}₹{abs(value):,.0f}{per}")


def amount(value: float | None) -> N:
    """Tonnes, orders or residents: whole from a thousand on, and never a nought that is none."""
    if value is None:
        return GAP
    size = abs(value)
    return N(f"{value:,.0f}" if size >= 1000 or size == round(size) else f"{value:.4g}" if size >= 0.001 else "under 0.001")


def change(value: float | None, digits: int | None = 1, unit: str = "") -> N:
    """A figure with its sign. ``digits`` None writes it as an amount."""
    if value is None:
        return GAP
    return N(f"{'+' if value > 0 else '−' if value < 0 else ''}{amount(abs(value)) if digits is None else format(abs(value), f',.{digits}f')}{unit}")


def text(value: Any) -> str:
    return escape("" if value is None else str(value))


def grid(head: list[str], rows: list[list[Any]], note: str = "") -> str:
    """A table. A column is set to the right when its cells are figures."""
    if not rows:
        return ""
    right = [any(isinstance(r[i], N) for r in rows) for i in range(len(head))]

    def line(cells, tag):
        return "<tr>" + "".join(f'<{tag}{" class=n" if right[i] else ""}{" scope=col" if tag == "th" else ""}>{text(c)}</{tag}>' for i, c in enumerate(cells)) + "</tr>"
    more = f"<p class=note>{text(note)}</p>" if note else ""
    return f"<div class=scroll><table><thead>{line(head, 'th')}</thead><tbody>{''.join(line(r, 'td') for r in rows)}</tbody></table></div>{more}"


def para(*sentences: str, lead: bool = False) -> str:
    said = " ".join(s for s in sentences if s)
    return f"<p{' class=lead' if lead else ''}>{text(said)}</p>" if said else ""


def some(rows: list[Any], total: int | None = None) -> str:
    total = len(rows) if total is None else total
    return f"The first {LISTED} of {total:,} are printed. The tables folder has all of them." if total > LISTED else ""


def _document(title: str, body: str, foot: list[str]) -> str:
    return ("<!DOCTYPE html>\n<html lang=\"en-IN\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:\">"
            f"<title>{text(title)}</title><style>{STYLE}</style></head><body><main>{body}</main><footer>"
            + "".join(f"<p class=meta>{text(line)}</p>" for line in foot) + "</footer></body></html>\n")


def _written(result: PlanningResult) -> tuple[str, str]:
    """The question a study answers, and the answer."""
    question, body = {"freight": _freight, "warehouses": _warehouses, "resilience": _resilience, "network": _network}[result.operation](result)
    status = "" if result.status == "complete" else para("Some parts of this study could not be calculated. They are marked –.")
    return question, status + body


def page(run: SavedRun, store) -> str:
    result = run.result
    question, body = _written(result)
    drawn = maps(run, store)
    pictures = "".join(f'<img alt="{text("Map of case " + case + ". Every place on it is a row in the tables.")}" '
                       f'src="data:image/png;base64,{base64.b64encode(png).decode()}">' for case, png in drawn.items())
    content = "".join([f"<h1>{text(question)}</h1>", f"<p class=meta>{text(_when(result))}</p>", body, f"<h2>Maps</h2>{pictures}" if pictures else "",
                       _checks(result), _assumptions(result)])
    return _document(question, content, _foot(run) + ([BOUNDARY_NOTE] if drawn else []))


def plain(result: PlanningResult, width: int = 110) -> str:
    """The page without its maps, as text for a terminal."""
    question, body = _written(result)
    reader = _Plain(width)
    reader.feed(f"<h1>{text(question)}</h1><p>{text(_when(result))}</p>{body}{_checks(result)}{_assumptions(result)}<p>– means not available, never zero.</p>")
    return "\n".join(reader.lines).strip() + "\n"


class _Plain(HTMLParser):
    """Reads the few elements that this module writes."""

    def __init__(self, width: int):
        super().__init__()
        self.width, self.lines, self.said = width, [], ""
        self.rows: list[list[tuple[str, bool]]] = []
        self.figure = False

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "h3", "p", "li", "td", "th"):
            self.said, self.figure = "", ("class", "n") in attrs
        elif tag == "table":
            self.rows = []
        elif tag == "tr":
            self.rows.append([])

    def handle_data(self, data):
        self.said += data

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.rows[-1].append((self.said, self.figure))
        elif tag == "table":
            self.lines += self._table()
        elif tag == "h2":
            title = textwrap.wrap(self.said, self.width)
            self.lines += ["", *title, "=" * max(map(len, title))]
        elif tag in ("h1", "h3", "p"):
            self.lines += [*([""] if tag == "h3" else []), *textwrap.wrap(self.said, self.width)]
        elif tag == "li":
            self.lines += textwrap.wrap(self.said, self.width, initial_indent="- ", subsequent_indent="  ")

    def _table(self) -> list[str]:
        """Columns as wide as their content. When that is too wide, the widest text columns wrap."""
        columns = list(zip(*self.rows))
        widths = [max(len(cell) for cell, _ in column) for column in columns]
        while sum(widths) + 2 * len(widths) > self.width and max(widths) > 12:
            widths[widths.index(max(widths))] -= 1
        out = []
        for number, row in enumerate(self.rows):
            cells = [textwrap.wrap(cell, w) or [""] for (cell, _), w in zip(row, widths)]
            for i in range(max(map(len, cells))):
                shown = [c[i] if i < len(c) else "" for c in cells]
                out.append("  ".join(s.rjust(w) if figure else s.ljust(w) for s, w, (_, figure) in zip(shown, widths, row)).rstrip())
            if number == 0:
                out.append("  ".join("-" * w for w in widths))
        return out


def _when(result: PlanningResult) -> str:
    return f"Calculated {result.provenance.get('reference_date', '')} · data {result.metadata.data_version} · run {result.run_id}"


def _foot(run: SavedRun) -> list[str]:
    return ["– means not available. It is never counted as zero.",
            f"GISIndia4Logistics {run.software_version}. Model estimates from public data and the inputs of this study; not a quote or an offer of service.",
            "Road data © OpenStreetMap contributors (ODbL)."]


def _checks(result: PlanningResult) -> str:
    """Warnings with the same meaning are one line with the cases they concern."""
    seen: dict[tuple, list[str]] = defaultdict(list)
    for w in result.warnings:
        seen[w.message, w.effect, w.check].append(w.case_id or "all")
    rows = [[m, e, c, ", ".join(dict.fromkeys(cases))] for (m, e, c), cases in seen.items()]
    return "<h2>Check before deciding</h2>" + grid(["What was found", "What it means", "What to do", "Case"], rows) if rows else ""


def _assumptions(result: PlanningResult) -> str:
    units = result.inputs.get("units", {})
    lines = [f"Units: {', '.join(f'{k} in {v}' for k, v in units.items()).replace('_', ' ')}."] if units else []
    if result.provenance.get("rate_sources"):
        lines.append("Rates: " + "; ".join(result.provenance["rate_sources"]) + ".")
    if result.provenance.get("sources"):
        lines.append("Public data: " + ", ".join(result.provenance["sources"]) + ".")
    lines += [f"Outside this study: {', '.join(result.inputs['outside_scope'])}."] if result.inputs.get("outside_scope") else []
    return "<h2>Assumptions and limits</h2><ul>" + "".join(f"<li>{text(x)}</li>" for x in [*lines, *result.metadata.limitations]) + "</ul>"


WORDS = {
    "unit_cost_inr_tonne": "price, ₹ a tonne", "hours": "hours", "capacity_tonnes": "capacity, t", "status": "status", "fixed_inr_month": "fixed cost, ₹ a month",
    "handling_inr_tonne": "handling, ₹ a tonne", "handling_hours": "handling hours", "max_hours": "time limit, h", "max_new_sites": "new sites allowed",
    "allow_split": "splitting a shipment", "require_full_service": "serving everything", "fixed_budget_inr_month": "fixed-cost budget, ₹ a month",
    "exclude_port_codes": "ports left out", "exclude_modes": "modes left out", "feeder_policy": "truck leg to the terminal", "feeder_km": "truck leg, km",
    "max_transit_hours": "time limit, h", "new_site_ids": "new sites", "rail_circuity_factor": "Rail km for each road km", "dfc_circuity_factor": "DFC km for each road km"}
ONE = {"lanes": "lane", "nodes": "site or port", "warehouses": "warehouse", "shipments": "shipment", "study": ""}


def words(name: str) -> str:
    """An input as a person would call it; the description of a rate says its unit."""
    field = RateOverrides.model_fields.get(name)
    return field.description.split(";")[0].split(" (")[0] if field is not None else WORDS.get(name, name.replace("_", " "))


def _changes(case: PlanningCase, names: dict[str, str] | None = None) -> str:
    """What sets a case apart from the baseline, with the user's note."""
    def shown(value: Any) -> str:
        if isinstance(value, list):
            return ", ".join((names or {}).get(v, str(v)) for v in value) or "none"
        return "none" if value in (None, "") else ("yes" if value else "no") if isinstance(value, bool) else str(value).replace("_", " ")

    out = []
    for c in case.changes:
        if c["field"] == "event":
            continue
        table, key, name = re.fullmatch(r"(?:(\w+)(?:\[(.*)\])?\.?)?(\w+(?: \(\w+\))?)?", c["field"].removeprefix("custom_parameters."), re.S).groups()
        if name is None and key is None:               # one plain input
            table, name = None, table
        what = " ".join(x for x in (ONE.get(table, table), key) if x)
        if name is not None:
            field, _, only = name.partition(" ")
            what = (f"{what}: " if what else "") + words(field) + (f" {only}" if only else "")
        if c["to"] == "closed":
            said = f"{what} closed"
        elif str(c["to"]).startswith("times "):
            said = f"{what} × {c['to'][6:]}"
        elif c["from"] in (None, "", []):
            said = f"{what}: {shown(c['to'])}"
        else:
            said = f"{what} {shown(c['from'])} → {shown(c['to'])}"
        out.append(said + (f" ({c['note']})" if c.get("note") else ""))
    return "; ".join(out)


# --------------------------------------------------------------------------- #
# 3.2 · Freight comparison
# --------------------------------------------------------------------------- #


def _way(row: dict[str, Any]) -> str:
    return f"{row['port_name']} by {MODE[row['mode']]}"


def _freight(result: PlanningResult) -> tuple[str, str]:
    given, base = result.inputs, result.cases[0]
    where = f"{given['origin']['name']}, {given['origin']['state']}"
    question = f"Which ports and modes should quote for {quantity(given['tonnes_per_month'])} t a month of {given['cargo']} cargo from {where}?"
    short, near, fast = base.totals["shortlist"], base.totals.get("next_best"), base.totals.get("fastest_road_port")
    if not short:
        body = [para("No port and mode qualifies, so there is nobody to ask for a quote yet. The reasons are listed below.", lead=True)]
    else:
        said = " and ".join(f"{_way(r)} ({money(r['cost_inr_per_tonne'], ' a tonne')}, {num(r['transit_hours'])} h)" for r in short[:2])
        body = [para(f"Ask for quotes on {said}." + ("" if len(short) > 1 else " No second port qualifies."), lead=True)]
        if near:
            dearer, slower = near["cost_gap_inr_per_tonne"], near["hours_gap"]
            part = "" if near["cost_gap_percent"] is None else f" ({num(abs(near['cost_gap_percent']))}%)"
            body.append(para("The second port costs " + (f"{rupees_apart(dearer)} a tonne {'more' if dearer > 0 else 'less'}{part}" if dearer else "exactly the same") + " and takes "
                             + (f"{num(abs(slower))} h {'longer' if slower > 0 else 'less'}." if abs(slower) >= 0.05 else "the same time."),
                             "A quote that moves the first port up by that much reverses the order." if dearer > 0 and given["objective"] != "transit_time" else ""))
    if fast:
        body.append(para(f"The fastest port by road is {fast['port_name']} ({num(fast['road_drive_hours'])} h, {num(fast['road_distance_km'], 0)} km)."))
    names = {r["row_id"]: _way(r) for r in base.rows}
    yours = {f"{s['port_code']}:{s['mode']}": s for s in given["confirmed_services"]}

    def service(row: dict[str, Any]) -> str:
        mine = yours.get(f"{row['port_code']}:{row['mode']}")
        return row["evidence_note"] + (f"; you confirmed it on {mine['confirmed_on']}" if mine else "")
    body.append("<h2>Shortlist today</h2>" + grid(
        ["", "Port", "Mode", "₹ a tonne", "₹ a month", "Hours", "Road km", "Service"],
        [[N(r["position"]), r["port_name"], MODE[r["mode"]], money(r["cost_inr_per_tonne"]), money(r["cost_inr_per_month"]), num(r["transit_hours"]),
          num(r["road_distance_km"], 0), service(r)] for r in short], "One line per port, with its best mode that qualifies. " + _rank_rule(given)))
    parts = [("Main haul", "linehaul_inr_per_tonne"), ("Tolls", "tolls_inr_per_tonne"), ("Truck to terminal", "access_haulage_inr_per_tonne"),
             ("Handling there", "access_handling_inr_per_tonne"), ("Other handling", "handling_inr_per_tonne"), ("Value of time", "inventory_time_inr_per_tonne")]
    best = [next(r for r in base.rows if (r["port_code"], r["mode"]) == (s["port_code"], s["mode"])) for s in short[:2]]
    body.append("<h2>What the price is made of</h2>" + grid(["₹ a tonne", *(_way(r) for r in best)], [
        [name, *(money(r[key]) for r in best)] for name, key in parts] + [["Total", *(money(r["cost_inr_per_tonne"]) for r in best)]],
        "The value of time is a model cost. No carrier invoices it.") if best else "")
    if len(result.cases) > 1:
        rows, ports = [], {r["port_code"]: r["port_name"] for r in base.rows}
        for c in result.cases[1:]:
            first, versus = (c.totals["shortlist"] or [None])[0], c.totals.get("against_baseline") or {}
            turned = "Yes" if versus.get("port_changed") or versus.get("mode_changed") else "No"
            rows.append([c.case_id, _changes(c, ports), _way(first) if first else "nothing qualifies", money(first and first["cost_inr_per_tonne"]),
                         change((versus.get("cost_inr_per_tonne") or {}).get("absolute"), 0), turned if first else "Yes"])
        body.append("<h2>What would change the answer</h2>" + grid(["Case", "What differs from today", "First choice", "₹ a tonne", "Against today", "Choice changes"], rows))
    used = [r for r in best if r["mode"] != "road"]
    body.append("<h2>Ask the terminal and the carrier</h2><ul>" + "".join(f"<li>{text(x)}</li>" for x in [
        *(f"{_way(r)}: {_truck_leg(r)}; {service(r)}." for r in used),
        *(["Does the terminal handle this cargo, who may use it, and which trains go on to the port?"] if any(r["row_id"] not in yours for r in used) else []),
        "Is the rate valid for this volume, which charges does it include, and until when?"]) + "</ul>")
    body.append("<h2>Services you confirmed yourself</h2>" + grid(["Port and mode", "Confirmed on", "Your note"], [
        [names.get(row, f"{s['port_code']} by {MODE[s['mode']]}, not compared here"), s["confirmed_on"], s["note"]] for row, s in yours.items()],
        "This is your own information, not a public source. It changes no price and no rank.") if yours else "")
    reasons: dict[str, list[str]] = defaultdict(list)
    for x in base.exclusions:
        for reason in x["reasons"]:
            reasons[reason].append(names.get(x["row_id"], x["row_id"]))
    body.append("<h2>Left out today</h2>" + grid(["Reason", "Port and mode"], [[k, ", ".join(v)] for k, v in reasons.items()]) if reasons else "")
    rates = base.totals.get("effective_parameters")
    if rates:
        policy = {"published": "priced up to 100 km, as in the published tables", "listed_distance": "priced over the listed distance", "user_distance": "priced over your distance"}
        body.append("<h2>Model inputs of today's case</h2><ul class=cols>" + "".join(f"<li>{text(words(k))}: {quantity(v)}</li>" for k, v in rates.items())
                    + f"<li>Truck leg to the terminal: {policy[base.totals['feeder_policy']]}</li></ul>")
    return question, "".join(body)


def _truck_leg(row: dict[str, Any]) -> str:
    """What was priced for the way to the terminal, and how far it is if anybody knows."""
    to, listed, priced = row["access_point"] or "the terminal", num(row["access_listed_km"]), num(row["access_priced_km"])
    return {"listed_distance": f"the truck leg to {to} is {listed} km by road",
            "capped_at_100_km": f"the truck leg to {to} is {listed} km by road, and only {priced} km are priced",
            "user_distance": f"the truck leg is priced over your {priced} km",
            "missing_priced_as_50_km": f"no road distance to a terminal is published, so {priced} km are priced",
            "station_straight_line_x1.4": f"{to} is {listed} km away in a straight line, and {priced} km are priced",
            "estimated_from_state": f"the distance to a station is not known, so {priced} km are priced"}[row["access_rule"]]


def _rank_rule(given: dict[str, Any]) -> str:
    return "Ranked by hours." if given["objective"] == "transit_time" else "Ranked by cost with the value of time included."


# --------------------------------------------------------------------------- #
# 3.4 · Warehouse location
# --------------------------------------------------------------------------- #


def _warehouses(result: PlanningResult) -> tuple[str, str]:
    given, last, base = result.inputs, result.cases[-1], result.cases[0]
    unit, t = UNIT[given["weight_unit"]], last.totals
    places = {s["site_id"]: s for s in given["sites"]}

    def names(ids: list[str]) -> str:
        return ", ".join(f"{i} ({places[i]['name']})" if i in places else i for i in ids) or "none"
    locked = given.get("locked_site_ids") is not None
    question = (f"What do these new warehouses reach within {given['max_hours']:g} hours?" if locked else
                f"Where should {'a new warehouse' if given['new_site_count'] == 1 else 'up to ' + str(given['new_site_count']) + ' new warehouses'} open to reach the most demand "
                f"within {given['max_hours']:g} hours?")
    body = [para(f"With {names(t['new_site_ids'])}, {num(t['covered_percent'])}% of the demand is inside the limit "
                 f"({amount(t['covered_weight'])} of {amount(t['total_weight'])} {unit}).",
                 f"Today's sites reach {num(base.totals['covered_percent'])}%." if base.totals["open_site_ids"] else "No site is open today.", lead=True)]
    if locked:
        body.append(para("These sites were fixed for this run, not chosen by it."))
    elif t.get("proven_best"):
        body.append(para(f"Every set of this size was compared ({t['sets_checked']:,}), and none serves more."))
    else:
        body.append(para("Some travel times are unknown, so another set could be better. This is not a proven best answer."))
    body.append("<h2>Each number of new sites</h2>" + grid(
        ["Case", "New sites", "Demand inside", "Share", "Customers", "Mean hours", "Gain on today", "Gain on one fewer"],
        [[c.case_id, names(c.totals["new_site_ids"]), amount(c.totals["covered_weight"]), num(c.totals["covered_percent"], 1, "%"),
          N(f"{c.totals['covered_customers']} of {c.totals['customers']}"), num(c.totals["mean_hours_covered"]), change(c.totals.get("gain_over_existing"), None) if c is not base else N(""),
          change(c.totals.get("gain_over_previous_count"), None) if c is not base else N("")] for c in result.cases],
        "Each case is the best for its own number of sites." if all(c.totals.get("proven_best") for c in result.cases[1:]) else ""))
    if t.get("alternatives"):
        label = "Next-best sets" if t.get("proven_best") else "Other sets"
        body.append(f"<h2>{label}</h2>" + grid(["New sites", "Demand inside", "Less than the selected set"], [
            [names(a["new_site_ids"]), amount(a["covered_weight"]), amount(a["weight_less_than_best"])] for a in t["alternatives"]]))
    body.append("<h2>What each open site does</h2>" + grid(["Site", "Role", "Demand assigned", "Customers", "Demand lost without it"], [
        [f"{s['site_id']} ({s['place']})", s["role"], amount(s["assigned_weight"]), N(s["assigned_customers"]), amount(s["lost_without_it"])] for s in t["sites"]]))
    outside = [r for r in last.rows if r["status"] != "covered"]
    body.append("<h2>Customers outside the limit</h2>" + (grid(["Customer", "Place", "Demand", "Nearest open site", "Hours", "Why"], [
        [r["demand_id"], f"{r['place']}, {r['state']}", amount(r["weight"]), r["nearest_site_id"] or "none", num(r["hours"]), (r["reason"] or r["status"]).replace("_", " ")]
        for r in sorted(outside, key=lambda r: -r["weight"])[:LISTED]], some(outside)) or para("None.")))
    return question, "".join(body)


# --------------------------------------------------------------------------- #
# 3.5 · Resilience
# --------------------------------------------------------------------------- #


def event_title(event: dict[str, Any], *, named: bool = True) -> str:
    kind = event["type"]
    if kind == "facility_closed":
        return f"{event['name']} closes" if named else "One facility closes"
    if kind in ("road_closed", "road_slowed"):
        roads = ", ".join(dict.fromkeys(s["road"] or "a road" for s in event["sections"]))
        what = f"{num(event['km_chosen'])} km of {roads}" if named else "Road sections"
        s = "s" if named else ""
        return f"{what} close{s}" if kind == "road_closed" else f"{what} slow{s} to {100 * event['speed_factor']:.0f}% of the usual speed"
    if kind == "terminal_opened":
        return f"A terminal opens at {event['name']} (hypothetical)" if named else "A new terminal opens (hypothetical)"
    return f"{event['name']} opens, {num(event['km'], 0)} km (hypothetical)" if named else "A new road opens (hypothetical)"


def _resilience(result: PlanningResult) -> tuple[str, str]:
    given, unit = result.inputs, UNIT[result.inputs["weight_unit"]]
    events = [event_title(c.totals["event"]) for c in result.cases[1:]]
    question = f"What happens if {_small(events[0])}?" if len(events) == 1 else f"What would each of {len(events)} events change?"
    body = [] if len(events) == 1 else ["<ul>" + "".join(f"<li>{text(c.case_id)}: {text(e)}</li>" for c, e in zip(result.cases[1:], events)) + "</ul>"]
    for c in result.cases[1:]:
        t, event = c.totals, c.totals["event"]
        body.append(f"<h2>{text(c.case_id)}: {text(event_title(event))}</h2>")
        counts = defaultdict(lambda: [0, 0.0])
        for r in c.rows:
            counts[outcome(r)][0] += 1
            counts[outcome(r)][1] += r["weight"]
        if event["type"] == "terminal_opened":
            body.append(para(f"The terminal is nearer by road for {t['records_nearer']:,} of {len(c.rows):,} records ({amount(t['weight_nearer'])} {unit}).",
                             f"For them the truck trip falls from {num(t['mean_km_before'], 0)} to {num(t['mean_km_after'], 0)} km on average." if t["records_nearer"] else "",
                             f"It cannot be used here: {event['not_usable_because']}." if event.get("not_usable_because") else "", lead=True))
        else:
            said = [f"{amount(t['served_weight'])} of {amount(t['total_weight'])} {unit} {'is' if unit.startswith('t ') else 'are'} still served."]
            if t.get("exposed_weight") is not None:
                said.insert(0, f"The event touches {amount(t['exposed_weight'])} {unit} ({num(t['exposed_percent_of_served'])}% of what is served today).")
            time = t["time"]
            slower, faster = time["records_slower"], time["records_faster"]
            said.append(f"{slower:,} {'record takes' if slower == 1 else 'records take'} longer and {faster:,} {'takes' if faster == 1 else 'take'} less time.")
            body.append(para(*said, lead=True))
            cost = t["comparable"]["cost_change_inr_per_month"]
            if cost is not None:
                body.append(para(f"The {amount(t['comparable']['priced_weight'])} {unit} that can be priced both ways would cost {money(abs(cost))} a month {'less' if cost < 0 else 'more'}."
                                 if round(cost) else f"The {amount(t['comparable']['priced_weight'])} {unit} that can be priced both ways would cost the same.",
                                 "The model takes the fastest way, which can be shorter and so cheaper than today's." if cost < 0 < time["records_slower"] else ""))
        body.append(grid(["Outcome", "Records", f"Weight ({unit})"], [[label, N(f"{counts[key][0]:,}"), amount(counts[key][1])] for key, label in OUTCOMES.items() if key in counts]))
        if t.get("diverted_to"):
            body.append("<h3>Where the diverted volume goes</h3>" + grid(["Facility", "Records", f"Weight ({unit})"], [
                [f["name"], N(f"{f['records']:,}"), amount(f["weight"])] for f in t["diverted_to"]], "It was not checked whether these facilities can take the volume."))
        for title, rows in (("Most time added", t.get("time", {}).get("most_added")), ("Most time saved", t.get("time", {}).get("most_saved"))):
            if rows:
                body.append(f"<h3>{title}</h3>" + grid(["Record", "Place", "Hours before", "Hours after", "Change"], [
                    [r["record_id"], f"{r['place']}, {r['state']}" if r.get("place") else "", num(r["baseline_hours"]), num(r["hours"]), change(r["hours_change"], 2)] for r in rows]))
        if t.get("most_saved"):
            body.append("<h3>Most distance saved</h3>" + grid(["Record", "Place", "Km before", "Km after"], [
                [r["record_id"], f"{r['place']}, {r['state']}" if r.get("place") else "", num(r["baseline_km"], 0), num(r["km"], 0)] for r in t["most_saved"]]))
    basis = {"observed": "Their facilities are your record of what happens today.", "user_assigned": "You assigned their facilities.", "model_selected": "The model chose a facility for each, so these are not observed flows."}
    used, count = result.cases[0].totals["facilities"], f"{given['records']:,} record{'' if given['records'] == 1 else 's'} with {amount(given['total_weight'])} {unit}."
    body.append("<h2>Today</h2>" + (para(count, basis.get(given["allocation_basis"], "")) + grid(
        ["Facility", "Records", f"Weight ({unit})"], [[f["name"], N(f"{f['records']:,}"), amount(f["weight"])] for f in used if f["records"]]) if used
        else para(count, "Each is compared with the terminal that is nearest to it today.")))
    return question, "".join(body)


def _small(title: str) -> str:
    return title[0].lower() + title[1:] if title.startswith(("A ", "One ", "Road ")) else title


# --------------------------------------------------------------------------- #
# 4.0 · Network
# --------------------------------------------------------------------------- #

STATUS = {"optimal": "best plan, proven", "feasible_limit": "best plan found in the time limit, not proven", "infeasible": "no plan is possible",
          "no_solution_limit": "no plan found in the time limit", "error": "the solver failed"}


def _network(result: PlanningResult) -> tuple[str, str]:
    given, base = result.inputs, result.cases[0]
    plan = next(c for c in result.cases if c.case_id == OPTIMISED)
    t, solver, versus = plan.totals, plan.totals["solver"]["status"], plan.totals.get("against_baseline")
    question = f"What is the least-cost way to move {amount(given['tonnes'])} t in {given['period']}, and which warehouses should open?"
    if versus is None:
        why = (t.get("diagnostic") or {}).get("reason")
        body = [para(f"There is no plan to show: {STATUS[solver]}." + (f" {_sentence(why)}" if why else ""), lead=True)]
    else:
        opened = f"It opens {', '.join(t['opened_site_ids'])}." if t["opened_site_ids"] else "It opens no new warehouse."
        if versus["saving_inr_per_month"] is not None:
            saved = versus["saving_inr_per_month"]
            percent = versus["saving_percent"]
            relative = "" if percent is None else f" ({num(abs(percent))}%)"
            said = (f"{money(abs(saved))}{relative} {'less' if saved > 0 else 'more'} than today for the same work"
                    if abs(saved) >= 0.01 else "the same as today")
        else:
            said = "which is not compared with today as a saving, because the service differs"
        body = [para(f"The plan costs {money(t['total_inr_per_month'])} a month, {said}.", opened, lead=True),
                para(f"Status: {STATUS[solver]}." + ("" if solver != "feasible_limit" else " It is not known how much cheaper a plan could be." if t["solver"]["gap_percent"] is None else
                                                      f" The best possible plan could cost up to {num(t['solver']['gap_percent'], 2)}% less."))]
        if versus["baseline_breaks_limits"]:
            body.append(para("Today's assignment breaks some of the study's own limits, so part of the difference pays for keeping them.", _fair(t.get("like_for_like"))))
    rows = []
    for c in result.cases:
        x = c.totals
        state = STATUS.get(x.get("solver", {}).get("status"), "as recorded")
        rows.append([c.case_id, "; ".join(s for s in (_changes(c), state) if s), money(x.get("haulage_inr_per_month")), money(x.get("handling_inr_per_month")),
                     money(x.get("fixed_inr_per_month")), money(x.get("total_inr_per_month")),
                     GAP if x.get("served_tonnes") is None else N(f"{amount(x['served_tonnes'])} of {amount(x['required_tonnes'])}"), ", ".join(x.get("opened_site_ids", [])) or "none"])
    body.append("<h2>Cost by component, ₹ a month</h2>" + grid(["Case", "What differs, and how sure the plan is", "Haulage", "Handling", "Fixed", "Total", "Tonnes served", "New sites"], rows,
                "A case that serves fewer tonnes is never shown as a saving."))
    for c in result.cases[1:]:
        if found := c.totals.get("diagnostic"):
            why = sorted({r["reason"] for r in found.get("rows", []) if r["status"] == "unserved" and r["reason"]})
            body.append(f"<h3>{text(c.case_id)}: {text(found['label'].lower())}</h3>" + (para(_sentence(found["reason"])) if found["served_tonnes"] is None else para(
                f"At most {amount(found['served_tonnes'])} t can be served and {amount(found['unserved_tonnes'])} t cannot.", f"Reasons: {'; '.join(why)}." if why else "")))
    body.append(_touched(result.cases[2:]))
    if versus is not None:
        body.append("<h2>What limits the plan</h2>" + _limits(t["binding"]) + _flows(base.totals, t))
        if t.get("without_sites"):
            body.append("<h2>If a site stayed closed</h2>" + grid(["Site", "Cost without it, ₹ a month", "More than the plan", "Tonnes left unserved"], [
                [w["site_id"], "the plan does not open it" if not w["opened_in_plan"] else money(w["total_inr_per_month"]) if w["total_inr_per_month"] is not None else STATUS[w["solver_status"]],
                 money(w["extra_inr_per_month"]), amount(w["unserved_tonnes"])] for w in t["without_sites"]], "Costs are compared only where the same tonnes are served."))
        body.append("<h2>Warehouses in the plan</h2>" + grid(["Site", "Status", "Open", "Tonnes", "Capacity", "Used", "Handling, ₹", "Fixed, ₹"], [
            [w["site_id"], w["status"].replace("_", " "), "yes" if w["open"] else "no", amount(w["tonnes"]), amount(w["capacity_tonnes"]), num(w["used_percent"], 1, "%"),
             money(w["handling_inr_per_month"]), money(w["fixed_inr_per_month"])] for w in t["warehouses"]]) if t["warehouses"] else "")
        lanes = sorted(t["lanes"], key=lambda x: (-x["used_percent"], x["lane_id"]))
        body.append("<h2>Lanes in the plan</h2>" + grid(["Lane", "Mode", "Tonnes", "Capacity", "Used", "Cost, ₹"], [
            [x["lane_id"], x["mode"], amount(x["tonnes"]), amount(x["capacity_tonnes"]), num(x["used_percent"], 1, "%"), money(x["cost_inr_per_month"])] for x in lanes[:LISTED]], some(lanes)))
        moved = [r for r in plan.rows if r["path_changed"] or r["status"] == "unserved"]
        body.append("<h2>Shipments that change</h2>" + (grid(["Shipment", "Today's path", "New path", "Tonnes", "Hours", "₹ a month"], [
            [r["shipment_id"], r["baseline_path_id"], r["path_id"] or "not served", amount(r["tonnes"]), num(r["hours"]) if r["path_id"] else N(""), money(r["variable_cost_inr_per_month"])]
            for r in moved[:LISTED]], some(moved)) or para("None.")))
    seen = base.totals.get("observed")
    if seen and seen["percent_of_tonnes"]:
        body.append("<h2>Does today's bill agree with the rates?</h2>" + para(
            f"{num(seen['percent_of_tonnes'], 0)}% of the tonnes have a recorded charge. They add up to {money(seen['recorded_inr_per_month'])}; the lane rates give "
            f"{money(seen['modelled_inr_per_month'])}, a difference of {money(seen['recorded_minus_modelled_inr'])}."))
    return question, "".join(body)


def _sentence(said: str) -> str:
    return f"{said[0].upper()}{said[1:]}."


def _fair(found: dict[str, Any] | None) -> str:
    """The cost of keeping the limits without new sites, next to which the new sites can be judged."""
    if found is None:
        return ""
    if found["total_inr_per_month"] is None:
        return "Without new sites, no plan keeps them." if found["solver_status"] == "infeasible" else ""
    saved = found["saving_of_the_plan_inr_per_month"]
    label = "the best plan" if found["solver_status"] == "optimal" else "a plan found within the time limit"
    return f"Without new sites, {label} that keeps them costs {money(found['total_inr_per_month'])} a month" + (
        "." if saved is None else f", {money(abs(saved))} {'more' if saved > 0 else 'less'} than this plan." if abs(saved) >= 0.5 else ", as much as this plan.")


def _touched(changed: list[PlanningCase]) -> str:
    """Each change on today's flows, before anything moves, next to what no plan can serve afterwards."""
    rows = []
    for c in changed:
        before, after = c.totals["before_adapting"], c.totals.get("diagnostic") or c.totals
        why = [*before["reasons"], *(f"{'lane' if x['rule'] == 'lane_capacity' else 'warehouse'} {x['id']} would carry {amount(x['value'])} t and has room for {amount(x['limit'])} t"
                                     for x in before["over_capacity"])]
        rows.append([c.case_id, amount(before["exposed_tonnes"]), num(before["exposed_percent"], 1, "%"), "; ".join(why) or "today's flows can go on as before",
                     money(before["cost_if_nothing_moves_inr_per_month"]), amount(after.get("unserved_tonnes"))])
    return "<h2>What each change touches</h2>" + grid(["Case", "Tonnes that lose their path", "Share of all", "Why", "Cost if nothing moves, ₹ a month", "Tonnes left unserved"], rows,
                                                      "The first three columns look at today's flows before anything moves, the last one at the new plan.") if rows else ""


def _limits(binding: list[dict[str, str]]) -> str:
    full, kinds = [f"{x['kind']} {x['id']}" for x in binding if x["kind"] in ("lane", "warehouse")], {x["kind"] for x in binding}
    if not binding:
        return para("Nothing: no lane or warehouse is full, and no limit on new sites or on fixed cost keeps a candidate closed.")
    return para(f"Full: {', '.join(full)}." if full else "No lane or warehouse is full.", "It may not open another new site." if "max_new_sites" in kinds else "",
                "What is left of the fixed-cost budget is too little for at least one candidate that stays closed." if "fixed_budget" in kinds else "",
                "More room there could lower the cost.")


def _flows(today: dict[str, Any], plan: dict[str, Any]) -> str:
    """Tonnes by mode and by port, today and in the plan."""
    modes, ports = ([{x[key]: x for x in t[table]} for t in (today, plan)] for table, key in (("by_mode", "mode"), ("by_port", "port_node_id")))
    zero = {"lane_tonnes": 0.0, "cost_inr_per_month": 0.0, "tonnes": 0.0}
    by_mode = grid(["Mode", "Tonnes on its lanes today", "In the plan", "Haulage today, ₹ a month", "In the plan"], [
        [MODE.get(m, m), *(amount(side.get(m, zero)["lane_tonnes"]) for side in modes), *(money(side.get(m, zero)["cost_inr_per_month"]) for side in modes)]
        for m in sorted({*modes[0], *modes[1]})], "A tonne that passes a warehouse counts on both of its lanes.")
    by_port = grid(["Port", "Tonnes today", "In the plan"], [[p, *(amount(side.get(p, zero)["tonnes"]) for side in ports)] for p in sorted({*ports[0], *ports[1]})])
    return "<h2>Tonnes by mode and port</h2>" + by_mode + (by_port or para("No shipment passes a port."))


# --------------------------------------------------------------------------- #
# What may be shared
# --------------------------------------------------------------------------- #


def permitted(result: PlanningResult) -> list[dict[str, Any]]:
    """Measures without names, places, notes, volumes or rates. Cost is an index, because a total divided by tonnes is a rate."""
    out: list[dict[str, Any]] = []
    names = {c.case_id: c.case_id if c.case_id in (BASELINE, OPTIMISED) else f"case {i}" for i, c in enumerate(result.cases)}

    def add(case: PlanningCase, measure: str, value: Any, unit: str) -> None:
        out.append({"case": names[case.case_id], "measure": measure, "value": value, "unit": unit})

    for c in result.cases[:1] if result.operation == "freight" else result.cases:
        add(c, "status", c.status, "")
        {"freight": _share_freight, "warehouses": _share_warehouses, "resilience": _share_resilience, "network": _share_network}[result.operation](result, c, lambda *a, c=c: add(c, *a))
    return out


def _percent(part: float | None, whole: float | None) -> float | None:
    return None if part is None or not whole else round(100 * part / whole, 1)


def _share_freight(result: PlanningResult, case: PlanningCase, add) -> None:
    """No port is named, cost or time is given in steps, and all changed cases are one line. With more, anybody could find the district in
    the published tables: a line for each of three cases was enough to single out 19 districts."""
    short, changed = case.totals["shortlist"], result.cases[1:]
    if not short:
        add("first choice", "nothing qualifies", "")
        return
    first, (key, what) = short[0], ("transit_hours", "time") if result.inputs["objective"] == "transit_time" else ("cost_inr_per_tonne", "cost")
    add("first choice", f"by {MODE[first['mode']]}", "")
    add(f"{what} of the second port against the first", _step(short[1][key], first[key]) if len(short) > 1 else "no second port", "")
    if changed:
        kept = all(t and (t[0]["port_code"], t[0]["mode"]) == (first["port_code"], first["mode"]) for t in (c.totals["shortlist"] for c in changed))
        add("changed cases", len(changed), "cases")
        add("first choice in the changed cases", "always the same" if kept else "another one in at least one of them", "")


def _step(value: float, against: float) -> str | None:
    """In three sizes. Two ports that cost the same are "up to 5% more" too: only four districts have such a pair."""
    if not against:
        return None
    percent = 100.0 * (value - against) / against
    return f"{'up to 5%' if abs(percent) <= 5 else '5 to 20%' if abs(percent) <= 20 else 'over 20%'} {'less' if percent < 0 else 'more'}"


def _share_warehouses(result: PlanningResult, case: PlanningCase, add) -> None:
    t = case.totals
    add("new sites", len(t["new_site_ids"]), "sites")
    add("demand inside the time limit", None if t["covered_percent"] is None else round(t["covered_percent"], 1), "percent")
    add("customers inside the time limit", _percent(t["covered_customers"], t["customers"]), "percent")
    add("mean time to them", None if t["mean_hours_covered"] is None else round(t["mean_hours_covered"], 1), "hours")
    if "proven_best" in t:
        add("best set proven", "yes" if t["proven_best"] else "no", "")


def _share_resilience(result: PlanningResult, case: PlanningCase, add) -> None:
    if case.case_id == BASELINE:
        if case.totals["facilities"]:
            add("weight served", _percent(case.totals["served_weight"], case.totals["total_weight"]), "percent")
        return
    add("event", event_title(case.totals["event"], named=False), "")
    whole, found = sum(r["weight"] for r in case.rows), defaultdict(float)
    for r in case.rows:
        found[outcome(r)] += r["weight"]
    for key, label in OUTCOMES.items():
        if key in found:
            add(label.lower(), _percent(found[key], whole), "percent of weight")


def _share_network(result: PlanningResult, case: PlanningCase, add) -> None:
    base, t = result.cases[0].totals["total_inr_per_month"], case.totals
    if "solver" in t:
        add("solver status", t["solver"]["status"], "")
    if t.get("total_inr_per_month") is None:
        return
    add("cost index", _percent(t["total_inr_per_month"], base), "today = 100")
    for name, key in (("haulage", "haulage_inr_per_month"), ("handling", "handling_inr_per_month"), ("fixed", "fixed_inr_per_month")):
        add(f"{name} share of cost", _percent(t[key], t["total_inr_per_month"]), "percent")
    add("tonnes served", _percent(t["served_tonnes"], t["required_tonnes"]), "percent")
    add("new warehouses", len(t["opened_site_ids"]), "sites")
    versus = t.get("against_baseline")
    if versus:
        add("same service as today", "yes" if versus["same_service"] else "no, so the cost index is not a saving", "")


def summary_page(run: SavedRun, measures: list[dict[str, Any]]) -> str:
    title = {"freight": "Freight comparison", "warehouses": "Warehouse location study", "resilience": "Resilience study", "network": "Network study"}[run.result.operation]
    body = f"<h1>{title}: summary to share</h1><p class=meta>{text(_when(run.result))}</p>" + para(
        "Names, places, notes, volumes and the study's own rates are left out.",
        "No port is named, cost is given in steps, and the changed cases are summed up in one line, because more would lead to the district in the published tables."
        if run.result.operation == "freight" else
        "Cost is an index, because a total divided by tonnes would give a rate away." if run.result.operation == "network" else "") + grid(
        ["Case", "Measure", "Value", "Unit"], [[m["case"], m["measure"], N(m["value"]) if isinstance(m["value"], (int, float)) else ("not available" if m["value"] is None else m["value"]), m["unit"]]
                                               for m in measures])
    return _document(title, body, _foot(run))
