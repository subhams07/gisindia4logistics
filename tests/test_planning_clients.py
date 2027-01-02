"""The SDK and `gisindia4logistics plan` give the answers of the service, and write private files only when told to."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import pandas as pd
import pytest

import gisindia4logistics as gis
from gisindia4logistics import cli
from server.app import app
from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.services.planning import freight, network, resilience, warehouses
from server.services.planning.network_import import example, read_network

SENTINEL = "Zubrowka-Imports"


def district(name, state="Madhya Pradesh"):
    return {"type": "district", "state": state, "district": name}


INDORE = {"origin": district("Indore"), "tonnes_per_month": 500.0, "port_codes": ["PRT-004", "PRT-016"],
          "scenarios": [{"case_id": "diesel", "custom_parameters": {"road_linehaul_rate": 4.6}, "rate_note": f"{SENTINEL} quote, 2026-12-01"}]}
SITES = {"sites": [{"site_id": "IND", "location": district("Indore"), "role": "existing"}, {"site_id": "BPL", "location": district("Bhopal")},
                   {"site_id": "JBP", "location": district("Jabalpur")}],
         "demand": [{"demand_id": f"00{i}", "location": district(d), "weight": w} for i, (d, w) in enumerate([("Ujjain", 40.0), ("Sagar", 25.0), ("Rewa", 30.0)])],
         "weight_unit": "tonnes_per_month", "max_hours": 6.0}
CLOSED = {"facilities": [{"facility_id": "PRT-016"}, {"facility_id": "PRT-004"}], "records": [{"record_id": "R1", "location": district("Ujjain"), "weight": 40.0}],
          "scenarios": [{"case_id": "dahej", "event": {"type": "facility_closed", "facility_id": "PRT-016"}}]}


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture
def plan(store, monkeypatch, capsys):
    """Run `gisindia4logistics plan …`: (exit code, standard output, standard error)."""
    def run(*args, stdin=None):
        monkeypatch.setattr(sys, "argv", ["gisindia4logistics", "plan", *map(str, args)])
        if stdin is not None:
            monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
        code = 0
        try:
            cli.main()
        except SystemExit as stop:
            code = stop.code or 0
        out = capsys.readouterr()
        return code, out.out, out.err
    return run


def _same(*results):
    for r in results:
        r["run_id"], r["metadata"]["generated_at_utc"] = None, None
    times = [_timeless(r) for r in results]
    return all(t == times[0] for t in times[1:])


def _timeless(value):
    """Without the seconds a solver took, the only other thing that differs between two runs."""
    if isinstance(value, dict):
        return {k: _timeless(v) for k, v in value.items() if k != "seconds"}
    return [_timeless(v) for v in value] if isinstance(value, list) else value


@pytest.mark.parametrize("name,service,sdk,request_of", [
    ("freight", freight.compare_freight, "compare_freight", lambda: INDORE),
    ("warehouses", warehouses.plan_warehouses, "plan_warehouses", lambda: SITES),
    ("resilience", resilience.assess_resilience, "assess_resilience", lambda: CLOSED),
    ("network", network.plan_network, "plan_network", lambda: read_network(example()).request.model_dump(mode="json", exclude_unset=True)),
])
def test_every_client_gives_the_same_answer(plan, store, tmp_path, name, service, sdk, request_of):
    request = request_of()
    rest = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)).post(f"/api/v1/planning/{name}", json=request).json()
    if name == "network":
        _write(tmp_path, example())
        code, out, err = plan("network", tmp_path, "--json")
    else:
        code, out, err = plan(name, "-", "--json", stdin=json.dumps(request))
    assert code == 0, err
    assert _same(service(request, store).model_dump(mode="json"), getattr(gis, sdk)(request), rest, json.loads(out))


def _write(folder, files):
    for name, text in files.items():
        (Path(folder) / name).write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- SDK


def test_a_request_can_be_given_as_keywords_or_changed_by_one(store):
    seen = []
    whole = gis.compare_freight(**INDORE, progress=lambda *step: seen.append(step))
    more = gis.compare_freight(INDORE, tonnes_per_month=800.0)
    assert _same(whole, gis.compare_freight(INDORE)) and seen and more["inputs"]["tonnes_per_month"] == 800
    assert INDORE["tonnes_per_month"] == 500
    with pytest.raises(ToolInputError, match="tonnes_per_month"):
        gis.compare_freight(INDORE, tonnes_per_month=-1)


def test_a_study_is_saved_opened_shared_and_asked_again(store, tmp_path):
    result = gis.compare_freight(INDORE)
    folder = gis.export_study(tmp_path / "indore", kind="private", request=INDORE, result=result)
    for source in (folder, Path(folder) / "run.json", json.loads((Path(folder) / "run.json").read_text(encoding="utf-8"))):
        opened = gis.open_study(source)
        assert opened["result"] == result and opened["request"]["scenarios"] == INDORE["scenarios"] and not opened["historical"]
    shared = gis.export_study(tmp_path / "shared", kind="shared", run=folder)
    assert sorted(os.listdir(shared)) == [".gisindia4logistics-export.json", "summary.csv", "summary.html"]
    assert not any(SENTINEL in p.read_text(encoding="utf-8") for p in Path(shared).iterdir())
    again = gis.rerun_study(folder)
    assert again["provenance"].pop("rerun_of") == result["run_id"] and _same(again, dict(result))
    with pytest.raises(ToolInputError):
        gis.export_study(tmp_path / "x", kind="private", request=INDORE)
    with pytest.raises(ToolInputError):
        gis.export_study(folder, kind="private", request=INDORE, result=result)      # never over an earlier export unless asked


def test_tables_come_from_a_file_or_a_dataframe(store, tmp_path):
    text = "demand_id,MT,state,district\n007,40,Madhya Pradesh,Ujjain\n"
    (tmp_path / "customers.csv").write_text(text, encoding="utf-8")
    from_file = gis.read_places("demand", tmp_path / "customers.csv", mapping={"weight": "MT"})
    from_frame = gis.read_places("demand", pd.read_csv(io.StringIO(text), dtype={"demand_id": str}), mapping={"weight": "MT"})
    assert from_file == from_frame and from_file["records"] == [{"demand_id": "007", "weight": 40.0, "location": district("Ujjain")}]


def test_a_network_comes_from_a_folder_or_texts(store, tmp_path):
    _write(tmp_path, example())
    (tmp_path / "notes.txt").write_text("not part of the study", encoding="utf-8")
    assert gis.read_network(tmp_path) == gis.read_network(example()) and gis.read_network(tmp_path)["ready"]
    with pytest.raises(ToolInputError, match="none of the files"):
        gis.read_network(tmp_path.parent)
    with pytest.raises(ToolInputError, match="no folder"):
        gis.read_network(tmp_path / "missing")


def test_options_and_blank_files(store):
    assert len(gis.planning_options()["ports"]) == 22 and gis.planning_templates()["network_example"] == example()
    assert {"compare_freight", "plan_warehouses", "assess_resilience", "plan_network", "export_study"} <= set(gis.__all__)


# ---------------------------------------------------------------- command line


def test_a_question_without_a_file(plan):
    code, out, err = plan("freight", "--origin", "Indore", "--state", "Madhya Pradesh", "--tonnes", 500, "--ports", "PRT-016, Mormugao Port", "--modes", "road, rail")
    assert code == 0, err
    assert out.startswith("Which ports and modes should quote for 500 t a month of general cargo from Indore, Madhya Pradesh?")
    assert "Dahej Port" in out and "Check before deciding" in out and "– means not available, never zero." in out


def test_options_go_on_top_of_a_file(plan, tmp_path):
    (tmp_path / "ask.json").write_text(json.dumps(INDORE), encoding="utf-8")
    code, out, _ = plan("freight", tmp_path / "ask.json", "--tonnes", 800, "--json")
    assert code == 0 and json.loads(out)["inputs"]["tonnes_per_month"] == 800 and len(json.loads(out)["cases"]) == 2


@pytest.mark.parametrize("args,stdin,said", [
    (["freight", "--origin", "Indore"], None, "tonnes_per_month: is required"),
    (["freight", "-"], "{", "Standard input is not valid JSON"),
    (["freight", "-"], "[]", "must be a JSON object"),
    (["freight", "missing.json"], None, "Cannot read missing.json"),
    (["network"], None, "--example DIR"),
    (["open", "missing"], None, "Cannot read missing"),
    (["warehouses", "--demand", "missing.csv"], None, "Cannot read missing.csv"),
])
def test_a_wrong_command_says_what_to_do(plan, args, stdin, said):
    code, out, err = plan(*args, stdin=stdin)
    assert code == 2 and said in err and not out


def test_a_private_export_needs_a_yes(plan, tmp_path, monkeypatch):
    target, ask = tmp_path / "study", json.dumps(INDORE)
    monkeypatch.setattr(freight, "compare_freight", lambda *_: pytest.fail("the study ran before the question was settled"))
    code, _, err = plan("freight", "-", "--save", target, stdin=ask)
    assert code == 2 and "--yes" in err and "--share" in err and not target.exists()
    monkeypatch.undo()


@pytest.mark.parametrize("answer,written", [("y", True), ("", False)])
def test_a_private_export_asks_at_a_terminal(plan, tmp_path, monkeypatch, answer, written):
    (tmp_path / "ask.json").write_text(json.dumps(INDORE), encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda _: answer)
    terminal = io.StringIO()
    terminal.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", terminal)
    code, _, _ = plan("freight", tmp_path / "ask.json", "--save", tmp_path / "study")
    assert (code == 0) == written == (tmp_path / "study" / "run.json").exists()


def test_save_share_open_and_rerun(plan, tmp_path):
    ask, private, shared = json.dumps(INDORE), tmp_path / "private", tmp_path / "shared"
    assert plan("freight", "-", "--save", private, "--yes", stdin=ask)[0] == 0
    assert plan("freight", "-", "--save", private, "--yes", stdin=ask)[0] == 2                      # it is there already
    assert plan("freight", "-", "--save", private, "--yes", "--overwrite", stdin=ask)[0] == 0
    code, out, err = plan("open", private)
    assert code == 0 and out.startswith("Which ports and modes") and "have changed" not in err
    assert plan("open", private, "--save", shared, "--share")[0] == 0 and not any(SENTINEL in p.read_text(encoding="utf-8") for p in shared.iterdir())
    code, out, _ = plan("rerun", private, "--json")
    assert code == 0 and json.loads(out)["provenance"]["rerun_of"] == json.loads((private / "run.json").read_text(encoding="utf-8"))["result"]["run_id"]
    run = json.loads((private / "run.json").read_text(encoding="utf-8"))
    run["result"]["metadata"]["data_version"] = "2025.01"
    (private / "run.json").write_text(json.dumps(run), encoding="utf-8")
    assert "data version" in plan("open", private)[2]
    del run["result"]["inputs"]["cargo"]
    (private / "run.json").write_text(json.dumps(run), encoding="utf-8")
    code, _, err = plan("open", private)
    assert code == 2 and "damaged or was changed" in err and plan("rerun", private)[0] == 0


def test_a_closure_starts_from_a_saved_study(plan, tmp_path):
    assert plan("freight", "-", "--save", tmp_path / "f", "--yes", stdin=json.dumps(INDORE | {"scenarios": []}))[0] == 0
    code, out, err = plan("resilience", "--baseline", tmp_path / "f", "--close", "PRT-016")
    assert code == 0, err
    assert out.startswith("What happens if Dahej Port closes?") and "Mormugao Port" in out


def test_warehouses_from_spreadsheets(plan, tmp_path):
    (tmp_path / "sites.csv").write_text("site_id,role,state,district\nIND,existing,Madhya Pradesh,Indore\nBPL,,Madhya Pradesh,Bhopal\n", encoding="utf-8")
    (tmp_path / "customers.csv").write_text("demand_id,MT per month,state,district,phone\n001,40,Madhya Pradesh,Ujjain,1\n", encoding="utf-8")
    code, out, err = plan("warehouses", "--sites", tmp_path / "sites.csv", "--demand", tmp_path / "customers.csv", "--column", "weight=MT per month",
                          "--unit", "tonnes_per_month", "--open", 1, "--max-hours", 6)
    assert code == 0, err
    assert "Where should a new warehouse open" in out and "columns not used: phone" in err
    (tmp_path / "customers.csv").write_text(f"demand_id,weight,state,district\n001,{SENTINEL},Madhya Pradesh,Ujjain\n", encoding="utf-8")
    code, out, err = plan("warehouses", "--sites", tmp_path / "sites.csv", "--demand", tmp_path / "customers.csv")
    assert code == 2 and "demand.csv line 2, weight" in err and "1 problem to correct first" in err and SENTINEL not in err


def test_one_column_option_serves_the_files_that_have_it(plan, tmp_path):
    sites, customers = tmp_path / "sites.csv", tmp_path / "customers.csv"
    sites.write_text("site_id,state,district\nIND,Madhya Pradesh,Indore\nBPL,Madhya Pradesh,Bhopal\n", encoding="utf-8")
    customers.write_text("demand_id,MT,City\n001,40,Ujjain\n", encoding="utf-8")
    ask = ["warehouses", "--sites", sites, "--demand", customers, "--unit", "tonnes_per_month", "--open", 1, "--max-hours", 6, "--column", "weight=MT"]
    code, out, err = plan(*ask, "--column", "place=City")
    assert code == 0 and "100.0% of the demand" in out, err
    for wrong in ("place=Town", "wieght=MT", "City"):                    # no such column, no such field, no column given
        code, out, err = plan(*ask, "--column", "place=City", "--column", wrong)
        assert code == 2 and f"--column {wrong}: write FIELD=COLUMN" in err and not out


def test_facilities_used_today_make_an_observed_baseline(plan, tmp_path):
    (tmp_path / "f.csv").write_text("facility_id\nPRT-016\nPRT-004\n", encoding="utf-8")
    (tmp_path / "r.csv").write_text("record_id,weight,state,district,assigned_facility_id\nR1,40,Madhya Pradesh,Ujjain,PRT-004\n", encoding="utf-8")
    code, out, err = plan("resilience", "--facilities", tmp_path / "f.csv", "--records", tmp_path / "r.csv", "--close", "PRT-004", "--json")
    assert code == 0, err
    found = json.loads(out)
    assert found["inputs"]["allocation_basis"] == "observed" and found["cases"][0]["rows"][0]["facility_id"] == "PRT-004"


def test_a_study_is_saved_in_a_folder_that_is_not_there_yet(plan, tmp_path):
    target = tmp_path / "studies" / "indore"
    assert plan("freight", "-", "--save", target, "--yes", stdin=json.dumps(INDORE))[0] == 0 and (target / "run.json").exists()
    code, _, err = plan("freight", "-", "--save", target / "run.json" / "deeper", "--yes", stdin=json.dumps(INDORE))
    assert code == 2 and "Cannot write to" in err


def test_the_worked_example_from_start_to_finish(plan, tmp_path):
    folder = tmp_path / "example"
    assert plan("network", "--example", folder)[0] == 0 and plan("network", "--example", folder)[0] == 2      # nothing is written over
    code, out, err = plan("network", folder, "--check")
    assert code == 0 and "shipments.csv: 1 of 1 rows accepted" in err and "Tonnes accepted: 100" in err and "Nothing blocks a solve" in err and not out
    code, out, err = plan("network", folder, "--without", "W")
    assert code == 0 and "What is the least-cost way to move 100 t in 2026-12" in out and "If a site stayed closed" in out
    assert plan("network", "--template", tmp_path / "blank")[0] == 0 and (tmp_path / "blank" / "alternatives.csv").exists()
    assert plan("templates", tmp_path / "blank")[0] == 0 and (tmp_path / "blank" / "sites.csv").read_text().startswith("site_id,")


def test_road_sections_to_choose_from(plan):
    code, out, err = plan("sections", "--near", "22.72,75.86", "--radius-km", 15, "--json")
    found = json.loads(out)
    assert code == 0 and found["sections"] and len(found["graph_fingerprint"]) == 64
    code, out, _ = plan("sections", "--near", "22.72,75.86", "--radius-km", 15)
    assert code == 0 and found["sections"][0]["section_id"] in out and found["graph_fingerprint"] in out


def test_text_from_and_for_another_program_is_utf8():
    """Redirected text on Windows would otherwise use a code page without the rupee sign or Hindi."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")} | {"PYTHONUTF8": "0"}
    ask = {**INDORE, "scenarios": [{**INDORE["scenarios"][0], "case_id": "डीज़ल"}]}
    done = subprocess.run([sys.executable, "-m", "gisindia4logistics.cli", "plan", "freight", "-"], input=json.dumps(ask, ensure_ascii=False).encode("utf-8"),
                          capture_output=True, env=env)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "₹" in done.stdout.decode("utf-8") and "डीज़ल" in done.stdout.decode("utf-8")
