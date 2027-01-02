"""Saving, sharing and reopening a study: nothing private is shared, no formula runs, and a rerun gives the same answer."""
from collections import Counter, defaultdict
import csv
import io
import json
import re
from types import SimpleNamespace
import zipfile

import pytest

from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.services.planning import brief, exports
from server.services.planning.contract import quantity
from server.services.planning.freight import Settings, compare_freight, origins, ports, price
from server.services.planning.network import plan_network
from server.services.planning.network_import import example, read_network
from server.services.planning.place_import import read_places, template
from server.services.planning.resilience import assess_resilience
from server.services.planning.study_map import MARKER, map_data
from server.services.planning.warehouses import plan_warehouses

MP = "Madhya Pradesh"
SECRET = "SENTINEL"


def _at(name, state=MP):
    return {"type": "district", "state": state, "district": name}


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture(scope="module")
def runs(store):
    """One saved study of each kind, with a sentinel wherever a person can type text."""
    freight = {"origin": _at("Bhopal"), "tonnes_per_month": 512.5, "port_codes": ["JNPT", "PRT-013", "PRT-004"],
               "scenarios": [{"case_id": f"{SECRET}-case", "custom_parameters": {"road_linehaul_rate": 4.6123}, "rate_note": f"{SECRET} quote, 2026-12-01"},
                             {"case_id": "own-leg", "feeder_policy": "user_distance", "feeder_km": 43.21, "feeder_note": f"{SECRET} survey"}],
               "confirmed_services": [{"port_code": "PRT-013", "mode": "rail", "confirmed_on": "2026-12-01", "note": f"{SECRET} terminal manager"}]}
    options = [{"facility_id": f"{SECRET}-A", "hours": 4.0, "cost_inr_per_tonne": 777.7}, {"facility_id": f"{SECRET}-B", "hours": 6.0, "cost_inr_per_tonne": 888.8}]
    resilience = {"records": [{"record_id": f"{SECRET}-{i}", "weight": 45.5, "options": options} for i in range(3)],
                  "facilities": [{"facility_id": f"{SECRET}-{x}", "location": _at(d)} for x, d in (("A", "Indore"), ("B", "Bhopal"))], "cost_basis": "supplied",
                  "rate_note": f"{SECRET} 2026-12-01", "scenarios": [{"case_id": f"{SECRET}-closed", "event": {"type": "facility_closed", "facility_id": f"{SECRET}-A"}}]}
    typed = {"0007": f"{SECRET}-7", "fixture": f"{SECRET} rate", "W": f"{SECRET}-W", "direct": f"{SECRET}-direct"}
    files = {k: re.sub(r"\b(0007|fixture|W|direct)\b", lambda m: typed[m[0]], v) for k, v in example().items()}
    network = read_network(files, store, scenarios=[{"case_id": f"{SECRET}-up", "note": f"{SECRET} 2026-12-01", "changes": [
        {"type": "scale", "table": "lanes", "field": "unit_cost_inr_tonne", "factor": 1.1}]}])
    assert network.issues == []
    out = {"freight": (freight, compare_freight(freight, store)), "resilience": (resilience, assess_resilience(resilience, store)),
           "network": (network.request, plan_network(network.request, store))}
    return {name: exports.run_of(*pair) for name, pair in out.items()}


def _lines(data: bytes):
    assert data.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


@pytest.mark.parametrize("name", ["freight", "resilience", "network"])
def test_the_shared_summary_holds_nothing_the_person_typed(runs, store, name):
    run = runs[name]
    shared = b"".join(exports.files(run, "shared", store).values()).decode("utf-8")
    assert SECRET not in shared and "Indore" not in shared and "Bhopal" not in shared
    for private in ("4.6123", "43.21", "777.7", "888.8", "512.5", "45.5", "500", "44,000", "44000", "37000", "50,000"):
        assert private not in shared, private
    assert SECRET in b"".join(exports.files(run, "private", store).values()).decode("utf-8", "ignore")


def test_shared_freight_names_no_port_and_shared_network_cost_is_an_index(runs, store):
    found = brief.permitted(runs["freight"].result)
    shared = b"".join(exports.files(runs["freight"], "shared", store).values()).decode("utf-8")
    assert not [p.name for code, p in ports().items() if p.name in shared or code in shared]
    told = {m["measure"]: m["value"] for m in found}
    assert list(told) == ["status", "first choice", "cost of the second port against the first", "changed cases", "first choice in the changed cases"]
    assert told["cost of the second port against the first"] in {f"{size} more" for size in ("up to 5%", "5 to 20%", "over 20%")}
    assert told["changed cases"] == 2 and told["first choice in the changed cases"] in ("always the same", "another one in at least one of them")
    index = {m["case"]: m["value"] for m in brief.permitted(runs["network"].result) if m["measure"] == "cost index"}
    assert index == {"baseline": 100.0, "optimised": 88.0, "case 2": 95.4}


def test_every_shared_freight_summary_fits_several_districts(store):
    """The published tables hold each district's costs and hours, so an exact figure would say which district it is. The cases are those of
    docs/roadmap/3.2-freight.md, and one more."""
    rates = {"today": Settings({}), "up": Settings({"road_linehaul_rate": 3.795}), "down": Settings({"road_linehaul_rate": 2.805}),
             "whole leg": Settings({}, feeder_policy="listed_distance")}
    cases = [("today", None), ("up", None), ("whole leg", None), ("today", "dfc"), ("down", None)]
    said = defaultdict(Counter)
    for origin in origins(store).values():
        if origin.island:
            continue
        offers = {name: [{"port_code": code, "mode": mode, "cost_inr_per_tonne": p["cost"], "transit_hours": p["hours"]}
                         for code, port in ports().items() for mode, p in price(origin, port, s).items() if "cost" in p] for name, s in rates.items()}
        for objective, key in (("generalised_cost", "cost_inr_per_tonne"), ("transit_time", "transit_hours")):
            found = []
            for name, without in cases:
                best = {}
                for o in offers[name]:
                    if o["mode"] != without and (o["port_code"] not in best or o[key] < best[o["port_code"]][key]):
                        best[o["port_code"]] = o
                found.append(SimpleNamespace(totals={"shortlist": sorted(best.values(), key=lambda o: o[key])}))
            for count in (4, 5):
                lines = []
                brief._share_freight(SimpleNamespace(inputs={"objective": objective}, cases=found[:count]), found[0], lambda *line: lines.append(line))
                said[objective, count][tuple(lines)] += 1
    assert len(said) == 4 and all(sum(n.values()) == 776 and min(n.values()) >= 5 for n in said.values()), said


def test_a_step_says_how_much_and_which_way():
    assert [brief._step(v, 100.0) for v in (100.0, 103.0, 105.0, 105.1, 120.0, 121.0, 97.0, 90.0, 70.0)] == [
        "up to 5% more", "up to 5% more", "up to 5% more", "5 to 20% more", "5 to 20% more", "over 20% more", "up to 5% less", "5 to 20% less", "over 20% less"]
    assert brief._step(1.0, 0.0) is None


@pytest.mark.parametrize("name", ["freight", "resilience", "network"])
def test_tables_carry_run_case_and_row_keys_and_reconcile_with_the_result(runs, store, name):
    run = runs[name]
    files = exports.files(run, "private", store)
    rows = _lines(files["tables/rows.csv"])
    assert [(r["case_id"], r["row_id"]) for r in rows] == [(c.case_id, r["row_id"]) for c in run.result.cases for r in c.rows]
    assert {r["run_id"] for r in rows} == {run.result.run_id} and {"warning_codes", "case_warning_codes"} <= set(rows[0])
    cases = {r["case_id"]: r for r in _lines(files["tables/cases.csv"])}
    if name == "network":
        for case in ("baseline", "optimised"):
            spent = sum(float(r["variable_cost_inr_per_month"]) for r in rows if r["case_id"] == case)
            assert spent + float(cases[case]["fixed_inr_per_month"]) == pytest.approx(float(cases[case]["total_inr_per_month"]), abs=0.01)
    about = {r["name"]: r["value"] for r in _lines(files["tables/about.csv"])}
    assert about["run_id"] == run.result.run_id and about["metadata_data_version"] == run.result.metadata.data_version
    assert json.loads(files["run.json"])["result"]["cases"] == json.loads(run.result.model_dump_json())["cases"]


def test_a_formula_becomes_text_in_tables_and_stays_exact_in_the_bundle():
    for text in ("=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "＝1"):
        assert exports.cell(text) == "'" + text
    assert [exports.cell(v) for v in (-5.5, 7, True, None, "a-b", ["x", "y"], {"a": 1})] == ["-5.5", "7", "true", "", "a-b", "x; y", '{"a": 1}']
    assert list(csv.reader(io.StringIO(exports.table([{"a": 'say "hi", ok', "b": 1}, {"c": 2}])))) == [["a", "b", "c"], ['say "hi", ok', "1", ""], ["", "", "2"]]


def test_the_brief_escapes_text_and_calls_nobody(store):
    files = {k: v.replace("0007", "<img src=x onerror=alert(1)>") for k, v in example().items()}
    request = read_network(files, store).request
    page = exports.files(exports.run_of(request, plan_network(request, store)), "private", store)["brief.html"].decode("utf-8")
    assert "<img src=x" not in page and "&lt;img src=x onerror=alert(1)&gt;" in page
    assert "default-src 'none'" in page and "<script" not in page
    assert set(re.findall(r'(?:src|href)="([a-z]+:)', page)) == {"data:"} and "http" not in page.replace("http-equiv", "")
    assert "Indicative boundaries" in page and "The plan costs ₹44,000 a month, ₹6,000 (12.0%) less than today for the same work." in page


def test_the_brief_never_pads_a_shortlist_and_says_what_to_ask(store):
    island = {"origin": _at("Nicobars", "Andaman and Nicobar Islands"), "tonnes_per_month": 10.0}
    page = brief.page(exports.run_of(island, compare_freight(island, store)), store)
    assert "No port and mode qualifies" in page and "Ask for quotes on" not in page
    one = {"origin": _at("Bhopal"), "tonnes_per_month": 500.0, "port_codes": ["PRT-013"], "baseline": {"feeder_policy": "published"}}
    page = brief.page(exports.run_of(one, compare_freight(one, store)), store)
    assert "No second port qualifies." in page and "Does the terminal handle this cargo" in page and "Rail distance is the highway distance times 1.08" in page


def test_the_network_page_shows_flows_limits_and_what_a_change_touches(store):
    """N06 and N07: exposure before adapting next to what stays unserved, flows by mode and port, and what is full."""
    from tests.test_planning_network import PORTS, _request, _set
    close = {"type": "close", "table": "nodes", "id": "P"}
    request = _request(store, {"case_id": "P closed", "changes": [close, _set("study", None, "require_full_service", False)]},
                       {"case_id": "nothing else", "changes": [close]}, {"case_id": "small lane", "changes": [_set("lanes", "SP", "capacity_tonnes", 80)]}, files=PORTS)
    text = brief.plain(plan_network(request, store), width=240)
    rows = [re.split(r" {2,}", line.strip()) for line in text.split("What each change touches")[1].split("What limits the plan")[0].splitlines()]
    assert [r for r in rows if r[0] in ("P closed", "nothing else", "small lane")] == [
        ["P closed", "100", "100.0%", "a warehouse or port is closed in this case", "–", "30"],
        ["nothing else", "100", "100.0%", "a warehouse or port is closed in this case", "–", "30"],
        ["small lane", "0", "0.0%", "lane SP would carry 100 t and has room for 80 t", "–", "0"]]
    assert "Nothing: no lane or warehouse is full" in text
    assert re.search(r"road +100 +100 +₹200,000 +₹200,000", text) and re.search(r"\nP +100 +100\n", text)
    example_page = brief.plain(plan_network(_request(store), store), width=200)
    assert "Full: warehouse W." in example_page and re.search(r"road +100 +160 +₹50,000 +₹3\d,\d{3}", example_page) and "No shipment passes a port." in example_page
    assert "What each change touches" not in example_page


# --- files -------------------------------------------------------------------------------------------------------------


def test_an_export_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    content = {"run.json": b"{}", "brief.html": b"x", "tables/rows.csv": b"a\r\n", "tables/old.csv": b"b\r\n"}
    out = exports.save(content, tmp_path / "study")
    assert {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} == set(content) | {exports.MANIFEST}
    with pytest.raises(ToolInputError, match="already something"):
        exports.save(content, tmp_path / "study")
    exports.save({"run.json": b"new", "tables/rows.csv": b"c"}, tmp_path / "study", overwrite=True)
    assert (out / "run.json").read_bytes() == b"new" and not (out / "tables" / "old.csv").exists()

    def fails(source, target, _real=exports.os.replace):
        if str(source).endswith("new"):
            raise OSError("disk full")
        return _real(source, target)
    monkeypatch.setattr(exports.os, "replace", fails)
    with pytest.raises(OSError):
        exports.save(content, tmp_path / "study", overwrite=True)
    assert (out / "run.json").read_bytes() == b"new" and [p.name for p in tmp_path.iterdir()] == ["study"]


def test_overwrite_restores_a_folder_changed_during_save(tmp_path, monkeypatch):
    folder = exports.save({"run.json": b"previous"}, tmp_path / "study")
    replace = exports.os.replace

    def add_file(source, target):
        if source == folder:
            (folder / "my.csv").write_bytes(b"mine")
        return replace(source, target)

    monkeypatch.setattr(exports.os, "replace", add_file)
    with pytest.raises(ToolInputError, match="destination changed"):
        exports.save({"run.json": b"next"}, folder, overwrite=True)
    assert (folder / "my.csv").read_bytes() == b"mine"
    assert (folder / "run.json").read_bytes() == b"previous"


def test_a_folder_with_other_files_is_never_replaced(tmp_path):
    (tmp_path / "study").mkdir()
    (tmp_path / "study" / "thesis.docx").write_bytes(b"mine")
    with pytest.raises(ToolInputError, match="other files"):
        exports.save({"run.json": b"{}"}, tmp_path / "study", overwrite=True)
    assert (tmp_path / "study" / "thesis.docx").read_bytes() == b"mine"


@pytest.mark.parametrize("extra", ["tables/my-own.csv", "summary.csv", "run.json", "empty", exports.MANIFEST])
def test_overwrite_preserves_unrelated_or_modified_files(tmp_path, extra):
    content = {"run.json": b"{}", "tables/rows.csv": b"a"}
    folder = exports.save(content, tmp_path / "study")
    path = folder / extra
    if extra == "empty":
        path.mkdir()
    else:
        path.write_bytes(b"mine")
    with pytest.raises(ToolInputError, match="other files"):
        exports.save(content, folder, overwrite=True)
    assert path.is_dir() if extra == "empty" else path.read_bytes() == b"mine"


@pytest.mark.parametrize("name", ["summary.csv", "tables/user.csv"])
def test_names_alone_never_identify_an_export(tmp_path, name):
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"mine")
    with pytest.raises(ToolInputError):
        exports.save({"summary.csv": b"new"}, tmp_path, overwrite=True)
    assert path.read_bytes() == b"mine"


def test_the_folders_above_an_export_are_made(tmp_path):
    """`--save studies/indore` is in the manual, and a new user has no folder studies."""
    assert (exports.save({"run.json": b"{}"}, tmp_path / "studies" / "indore") / "run.json").read_bytes() == b"{}"
    with pytest.raises(OSError):
        exports.save({"run.json": b"{}"}, tmp_path / "studies" / "indore" / "run.json" / "deeper")


@pytest.mark.parametrize("name", ['ab"\r\nX-E: 1', "पुणे", "../../x", "", "a" * 65, "two words"])
def test_the_number_of_a_study_can_be_part_of_a_file_name(runs, name):
    """A saved study comes from a file, and its number goes into file names and into a header of the answer."""
    saved = runs["network"].model_dump(mode="json")
    saved["result"]["run_id"] = name
    with pytest.raises(ToolInputError, match="run_id") as refused:
        exports.read_run(json.dumps(saved))
    assert not name or name not in str(refused.value)


def test_the_archive_holds_the_same_files(runs, store):
    files = exports.files(runs["freight"], "shared", store)
    with zipfile.ZipFile(io.BytesIO(exports.archive(files))) as z:
        assert {n: z.read(n) for n in z.namelist()} == files
    with pytest.raises(ToolInputError, match="private .* or shared"):
        exports.files(runs["freight"], SECRET, store)


# --- reopening ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["freight", "resilience", "network"])
def test_a_second_analyst_reproduces_the_answer_under_a_new_id(runs, store, name):
    saved = exports.files(runs[name], "private", store)["run.json"]
    run = exports.read_run(saved)
    assert run == runs[name] and exports.opened(run, store)["historical"] is False
    again = exports.rerun(run, store)
    assert again.run_id != run.result.run_id and again.provenance["rerun_of"] == run.result.run_id

    def answer(result):
        cases = json.loads(result.model_dump_json())["cases"]
        for c in cases:
            c["totals"].get("solver", {}).pop("seconds", None)
        return cases
    assert answer(again) == answer(run.result)


def test_a_study_from_other_data_opens_as_historical(runs, store):
    old = json.loads(runs["freight"].model_dump_json())
    old["result"]["metadata"]["data_version"], old["result"]["provenance"]["stage4_run_id"] = "2025.01", "earlier"
    found = exports.opened(exports.read_run(json.dumps(old)), store)
    assert found["historical"] and [d["what"] for d in found["differences"]] == ["data version", "published analysis run"]
    assert found["result"]["run_id"] == runs["freight"].result.run_id


@pytest.mark.parametrize("name, way, value", [
    ("freight", ("inputs", "tonnes_per_month"), None), ("freight", ("inputs", "units"), "x"), ("freight", ("cases", 0, "rows"), []),
    ("resilience", ("inputs", "allocation_basis"), None), ("resilience", ("inputs", "facilities"), 3),
    ("network", ("cases", 1, "totals", "solver"), None), ("network", ("cases", 0, "totals", "by_mode"), "x")])
def test_a_damaged_study_says_so_and_its_question_can_still_be_asked(runs, store, name, way, value):
    """Rows and totals are free tables, so the file still reads as a study. ``None`` takes the field away."""
    tree = json.loads(runs[name].model_dump_json())
    here = tree["result"]
    for key in way[:-1]:
        here = here[key]
    here[way[-1]] = value
    if value is None:
        del here[way[-1]]
    run = exports.read_run(json.dumps(tree))
    with pytest.raises(ToolInputError, match="^This saved study is damaged or was changed. Run the study again.$"):
        exports.opened(run, store)
    if name == "freight":
        assert exports.rerun(run, store).cases[0].totals == runs[name].result.cases[0].totals
    with pytest.raises(ToolInputError, match="damaged"):
        exports.opened(runs[name].model_copy(update={"request": {"SENTINEL": float("inf")}}), store)           # 1e999 in the file


@pytest.mark.parametrize("value, said", [(500.0, "500"), (512.5, "512.5"), (1e6, "1,000,000"), (1234567.0, "1,234,567"), (250000.5, "250,000.5"), (1e9, "1,000,000,000"),
                                         (0.1 + 0.2, "0.3"), (3.795, "3.795")])
def test_a_quantity_is_printed_as_it_was_entered(value, said):
    assert quantity(value) == said


@pytest.mark.parametrize("value, said", [(0.0, "0"), (0.4, "0.4"), (1.3, "1.3"), (512.5, "512.5"), (0.1 + 0.2, "0.3"), (999.0, "999"), (1234.56, "1,235"), (2e6, "2,000,000"),
                                         (0.0004, "under 0.001"), (None, "–")])
def test_an_amount_on_the_page_is_never_a_nought_that_is_none(value, said):
    assert brief.amount(value) == said
    assert brief.change(value, None) == (said if not value else "+" + said)


@pytest.mark.parametrize("content, text", [(b"\xff\xfe", "not a saved study"), ("[" * 100_000, "not a saved study"), ("[1]", "not a saved study"), ('{"format": "SENTINEL"}', "not a saved study"),
                                           ('{"format": "gisindia4logistics.planning-run", "format_version": 9}', "newer version"),
                                           ('{"format": "gisindia4logistics.planning-run", "format_version": 1, "SENTINEL": 1}', "is required")])
def test_a_file_that_is_no_saved_study_is_refused_without_repeating_it(content, text):
    with pytest.raises(ToolInputError, match=text) as caught:
        exports.read_run(content)
    assert SECRET not in str(caught.value)


# --- reading places -----------------------------------------------------------------------------------------------------


def test_places_are_read_by_column_and_every_bad_row_is_named(store):
    good = "Customer,MT per month,state,district\n007,40,Madhya Pradesh,Dewas\nd2,25,Madhya Pradesh,Sagar\n"
    read = read_places("demand", good, store, mapping={"demand_id": "Customer", "weight": "MT per month"})
    assert read.rows == [{"demand_id": "007", "weight": 40.0, "location": {"type": "district", "district": "Dewas", "state": MP}},
                         {"demand_id": "d2", "weight": 25.0, "location": {"type": "district", "district": "Sagar", "state": MP}}]
    assert read.preview()["total_weight"] == 65 and read.preview()["ready"]
    bad = template("demand") + "a,0,,Dewas,,,,,,\na,5,Madhya Pradesh,SENTINEL,,,,,,\nb,5,,,,,,72.8,19.0,\nc,5,Madhya Pradesh,Sagar,,,,20,77,\n"
    read = read_places("demand", bad, store)
    text = " ".join(i.text() for i in read.issues)
    assert read.rows is None and SECRET not in text and read.preview()["accepted"] == 0
    assert {(i.row, i.field) for i in read.issues} >= {(2, "weight"), (3, "demand_id"), (3, "location"), (4, "latitude"), (5, "location")}
    ports = read_places("facilities", "facility_id\nPRT-013\nPRT-003\n", store)
    assert ports.rows == [{"facility_id": "PRT-013"}, {"facility_id": "PRT-003"}]


@pytest.mark.parametrize("field", ["weight", "place"])
def test_a_column_that_is_not_there_is_named_even_for_an_optional_field(store, field):
    """A place read from no column would be "no location" in every row, or nothing at all where it is optional."""
    read = read_places("demand", "demand_id,weight,City\n1,5,Pune\n", store, mapping={"place": "City", field: "SENTINEL"})
    assert read.rows is None and [(i.row, i.field) for i in read.issues] == [(1, field)] and SECRET not in read.issues[0].text()


def test_a_point_or_code_must_agree_with_the_state_beside_it(store):
    head = "facility_id,state,hub_type,hub_code,latitude,longitude\n"
    good = "a,Gujarat,port,PRT-013,,\nb,maharashtra,,,18.95,72.95\nc,,,,18.95,72.95\nd,Ladakh,,,35.2,79.3\n"
    assert len(read_places("facilities", head + good, store).rows) == 4
    bad = {"a,Maharashtra,port,PRT-013,,": "another state", "b,Gujarat,,,18.95,72.95": "not in the state", "c,SENTINEL,port,PRT-013,,": "not a state",
           "d,,,,31.55,74.34": "not in India", "e,,,,10.0,90.0": "not in India", "f,,,,72.95,18.95": "swapped"}
    read = read_places("facilities", head + "\n".join(bad) + "\n", store)
    assert [i.row for i in read.issues] == [2, 3, 4, 5, 6, 7] and SECRET not in " ".join(i.text() for i in read.issues)
    assert all(reason in i.reason for reason, i in zip(bad.values(), read.issues)), [i.reason for i in read.issues]


def test_rows_from_a_file_go_straight_into_a_study(store):
    sites = read_places("sites", "site_id,role,state,district\nI,candidate,Madhya Pradesh,Indore\nB,,Madhya Pradesh,Bhopal\n", store).rows
    demand = read_places("demand", "demand_id,weight,state,district\n1,40,Madhya Pradesh,Dewas\n2,25,Madhya Pradesh,Sehore\n", store).rows
    request = {"sites": sites, "demand": demand, "weight_unit": "tonnes_per_month", "max_hours": 4.0, "new_site_count": 2}
    result = plan_warehouses(request, store)
    run = exports.run_of(request, result)
    files = exports.files(run, "private", store)
    assert result.cases[-1].totals["covered_customers"] == 2 and "Maps" in files["brief.html"].decode("utf-8")
    # The map in the atlas has each customer once, in the class of the table, and a line to its site.
    drawn = map_data(run, store)["cases"]
    assert [d["case_id"] for d in drawn] == [c.case_id for c in result.cases]
    for case, found in zip(result.cases, drawn):
        count = {g["label"]: len(g["spots"]) for g in found["layers"]}
        assert count.get("Inside the time limit", 0) == len(found["lines"]) == case.totals["covered_customers"]
        assert sum(n for label, n in count.items() if "warehouse" not in label) == len(case.rows) and count.get("New warehouse", 0) == len(case.totals["new_site_ids"])
        assert {g["tone"] for g in found["layers"]} <= {"better", "worse", "neutral", "dark"} and {g["shape"] for g in found["layers"]} <= set(MARKER)
    best = {s["name"]: s["about"] for g in drawn[-1]["layers"] for s in g["spots"]}
    assert best["1: Dewas, Madhya Pradesh"][0] == "40 t a month" and best["I: Indore"] == ("40 t a month from 1 place",)
    assert "tables/sites.csv" in files and SECRET not in files["run.json"].decode("utf-8")
