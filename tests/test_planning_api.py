"""Planning studies over REST: who may use them, what they answer, progress, cancellation, and that nothing private leaks."""
import io
import json
import logging
import socket
import threading
import time
import zipfile

from fastapi.testclient import TestClient
import pytest
import uvicorn

from server.app import app
from server.config import settings
from server.dependencies import DataStore
from server.models.planning import PlanningResult
from server.routers import mcp_http
from server.services.planning import freight
from server.services.planning.network_import import example

BASE = "/api/v1/planning"
SENTINEL = "Zubrowka-Imports"


def district(state, name):
    return {"type": "district", "state": state, "district": name}


INDORE = {"origin": district("Madhya Pradesh", "Indore"), "tonnes_per_month": 500, "port_codes": ["PRT-004", "PRT-016"],
          "scenarios": [{"case_id": "diesel", "custom_parameters": {"road_linehaul_rate": 4.6}, "rate_note": f"{SENTINEL} quote, 2026-12-01"}]}


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture
def local():
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50123))


def refused(response):
    assert response.status_code == 403 and response.json()["detail"]["code"] == "forbidden"
    return True


# ---------------------------------------------------------------- who may use it


@pytest.mark.parametrize("client,base,headers", [
    (("203.0.113.9", 4000), "http://127.0.0.1:8000", {}),                                     # another computer
    (("127.0.0.1", 4000), "http://planner.example:8000", {}),                                 # a foreign name that points here
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"X-Forwarded-For": "203.0.113.9"}),       # a proxy on this computer
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"Forwarded": "for=203.0.113.9"}),
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"Origin": "https://evil.example"}),       # another site's page in this browser
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"Origin": "null"}),
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"Host": "[broken"}),
])
def test_only_this_computer_may_plan(client, base, headers, monkeypatch):
    monkeypatch.setattr(DataStore, "get_instance", lambda: pytest.fail("data was loaded for a refused request"))
    caller = TestClient(app, base_url=base, client=client)
    assert refused(caller.post(f"{BASE}/freight", json=INDORE, headers=headers)) and refused(caller.get(f"{BASE}/options", headers=headers))


@pytest.mark.parametrize("client,base,headers", [
    (("127.0.0.1", 4000), "http://localhost:8000", {}), (("::1", 4000), "http://[::1]:8000", {}), (("::ffff:127.0.0.1", 4000), "http://127.0.0.1:8000", {}),
    (("127.0.0.1", 4000), "http://127.0.0.1:8017", {"Origin": "http://127.0.0.1:8017"}),
    (("127.0.0.1", 4000), "http://127.0.0.1:8000", {"Origin": "http://localhost:3000"}),      # listed in GIS4LOGISTICS_CORS_ORIGINS
])
def test_this_computer_may_plan(client, base, headers, store):
    assert TestClient(app, base_url=base, client=client).get(f"{BASE}/options", headers=headers).status_code == 200


def test_the_setting_opens_or_closes_planning(monkeypatch, local, store):
    away = TestClient(app, base_url="http://planner.example", client=("203.0.113.9", 4000))
    monkeypatch.setattr(settings, "PLANNING_API", "on")
    assert away.get(f"{BASE}/options").status_code == 200
    monkeypatch.setattr(settings, "PLANNING_API", "off")
    assert refused(local.get(f"{BASE}/options")) and refused(away.get(f"{BASE}/options"))


def test_a_wildcard_origin_does_not_open_planning(monkeypatch, local):
    monkeypatch.setattr(settings, "CORS_ORIGINS", "*")
    assert refused(local.get(f"{BASE}/options", headers={"Origin": "https://evil.example"}))


def test_an_mcp_only_server_does_not_show_it(monkeypatch, local):
    monkeypatch.setattr(app.state, "mcp_http_config", mcp_http.McpHttpConfig(mcp_only=True), raising=False)
    assert local.get(f"{BASE}/options").status_code == 404 and local.post(f"{BASE}/freight", json=INDORE).status_code == 404


# ---------------------------------------------------------------- answers


def _same(a, b):
    """Equal apart from the run ID and the time of calculation."""
    for r in (a, b):
        r["run_id"], r["metadata"]["generated_at_utc"] = None, None
    return a == b


def test_the_answer_is_the_one_of_the_service(local, store):
    answer = local.post(f"{BASE}/freight", json=INDORE)
    assert answer.status_code == 200 and answer.headers["cache-control"] == "no-store"
    assert answer.headers["x-gis4l-data-version"] == answer.json()["metadata"]["data_version"]
    assert _same(answer.json(), freight.compare_freight(INDORE, store).model_dump(mode="json"))


def test_progress_lines_end_with_the_result(local, store):
    with local.stream("POST", f"{BASE}/freight", json=INDORE, headers={"Accept": "application/x-ndjson"}) as answer:
        assert answer.headers["content-type"].startswith("application/x-ndjson")
        lines = [json.loads(line) for line in answer.iter_lines()]
    assert [x["type"] for x in lines[:-1]] == ["progress"] * (len(lines) - 1) and len(lines) > 1
    assert {"stage", "done", "total"} <= set(lines[0])
    assert _same(lines[-1]["result"], freight.compare_freight(INDORE, store).model_dump(mode="json"))


@pytest.mark.parametrize("accept", ["application/json", "application/x-ndjson"])
def test_errors_name_the_field_and_never_the_value(local, store, accept):
    bad = INDORE | {"tonnes_per_month": -5, SENTINEL: 1, "scenarios": [{"case_id": "x", "exclude_modes": [SENTINEL]}]}
    answer = local.post(f"{BASE}/freight", json=bad, headers={"Accept": accept})
    detail = json.loads(answer.text.splitlines()[-1])["detail"]
    assert (answer.status_code, detail["status"], detail["code"]) == (200 if "ndjson" in accept else 422, 422, "invalid_request")
    assert "tonnes_per_month" in detail["message"] and "scenarios.0.exclude_modes.0" in detail["message"] and "field that is not known" in detail["message"]
    assert SENTINEL not in answer.text


@pytest.mark.parametrize("content,kind,status", [(b"{", "application/json", 422), (b"[1]", "application/json", 422), (b"[" * 200_000, "application/json", 422),
                                                 (b"{}", "text/plain", 415), (b"{}", None, 415)])
def test_a_body_that_is_not_a_json_object_is_refused(local, store, content, kind, status):
    answer = local.post(f"{BASE}/freight", content=content, headers={"Content-Type": kind} if kind else {})
    assert answer.status_code == status and answer.json()["detail"]["status"] == status


def test_an_oversize_body_is_refused_while_it_arrives(local, store, monkeypatch):
    from server.routers import planning
    monkeypatch.setattr(planning, "MAX_BODY_BYTES", 2**20)
    answer = local.post(f"{BASE}/open", content=(b" " * 2**16 for _ in range(40)), headers={"Content-Type": "application/json"})
    assert answer.status_code == 413 and answer.json()["detail"]["code"] == "payload_too_large" and "1 MiB" in answer.json()["detail"]["message"]


def test_a_failure_inside_a_study_says_nothing_about_it(local, store, monkeypatch, caplog):
    def broken(*_):
        raise KeyError(SENTINEL)
    monkeypatch.setattr(freight, "compare_freight", broken)
    with caplog.at_level(logging.DEBUG):
        plain = local.post(f"{BASE}/freight", json=INDORE)
        told = local.post(f"{BASE}/freight", json=INDORE, headers={"Accept": "application/x-ndjson"})
    assert plain.status_code == 500 and plain.json()["detail"]["code"] == json.loads(told.text.splitlines()[-1])["detail"]["code"] == "internal_error"
    assert SENTINEL not in plain.text + told.text + caplog.text


# ---------------------------------------------------------------- files in and out


def test_a_study_can_be_taken_away_opened_and_asked_again(local, store, caplog):
    with caplog.at_level(logging.DEBUG):
        result = local.post(f"{BASE}/freight", json=INDORE).json()
        private = local.post(f"{BASE}/export", json={"kind": "private", "request": INDORE, "result": result})
        files = zipfile.ZipFile(io.BytesIO(private.content))
        assert {"run.json", "brief.html", "tables/rows.csv", "tables/about.csv"} <= set(files.namelist())
        assert private.headers["content-disposition"] == f'attachment; filename="freight-{result["run_id"][:8]}-private.zip"'
        opened = local.post(f"{BASE}/open", content=files.read("run.json"), headers={"Content-Type": "application/json"}).json()
        again = local.post(f"{BASE}/rerun", content=files.read("run.json"), headers={"Content-Type": "application/json"}).json()
    assert opened["result"] == result and not opened["historical"] and opened["request"]["scenarios"] == INDORE["scenarios"]
    assert again["provenance"].pop("rerun_of") == result["run_id"] != again["run_id"] and _same(again, result)
    assert SENTINEL in files.read("run.json").decode() and SENTINEL not in caplog.text


def test_a_damaged_study_is_refused_without_an_internal_error(local, store):
    result = local.post(f"{BASE}/freight", json=INDORE).json()
    del result["inputs"]["tonnes_per_month"]
    run = {"format": "gisindia4logistics.planning-run", "format_version": 1, "software_version": "3.2.0", "saved_at": "2026-12-30T00:00:00+00:00",
           "request": INDORE, "result": result}
    for path, body in (("open", run), ("export", {"kind": "private", "run": run}), ("export", {"kind": "private", "format": "page", "request": INDORE, "result": result})):
        answer = local.post(f"{BASE}/{path}", json=body)
        assert answer.status_code == 422 and answer.json()["detail"]["message"].startswith("This saved study is damaged"), path
    assert local.post(f"{BASE}/rerun", json=run).status_code == 200


def test_a_shared_export_has_no_private_text(local, store):
    result = local.post(f"{BASE}/freight", json=INDORE).json()
    run = {"format": "gisindia4logistics.planning-run", "format_version": 1, "software_version": "3.2.0", "saved_at": "2026-12-30T00:00:00+00:00",
           "request": INDORE, "result": result}
    page = local.post(f"{BASE}/export", json={"kind": "shared", "format": "page", "run": run})
    shared = zipfile.ZipFile(io.BytesIO(local.post(f"{BASE}/export", json={"kind": "shared", "run": run}).content))
    assert page.headers["content-type"].startswith("text/html") and set(shared.namelist()) == {"summary.csv", "summary.html"}
    everything = page.text + "".join(shared.read(n).decode() for n in shared.namelist())
    assert SENTINEL not in everything and "Indore" not in everything and "4.6" not in everything


def test_the_maps_come_as_data_for_this_computer_only(local, store, caplog):
    network = {"files": {k: v.replace("0007", SENTINEL) for k, v in example().items()}}
    with caplog.at_level(logging.DEBUG):
        request = local.post(f"{BASE}/network/preview", json=network).json()["request"]
        study = {"request": request, "result": local.post(f"{BASE}/network", json=request).json()}
        answer = local.post(f"{BASE}/export", json={"kind": "private", "format": "map", **study})
    assert answer.headers["content-type"] == "application/json" and answer.headers["cache-control"] == "no-store"
    drawn, = answer.json()["cases"]
    assert drawn["case_id"] == "optimised" and "Indicative boundaries" in answer.json()["boundary_note"]
    assert {(g["label"], g["tone"], g["shape"], g["spots"][0]["name"]) for g in drawn["layers"]} == {
        ("Customer", "neutral", "round", "C"), ("Source", "dark", "square", "S"), ("New warehouse", "better", "star", "W")}
    assert next(g["spots"][0]["about"] for g in drawn["layers"] if g["label"] == "New warehouse") == ["Warehouse: Dewas", "60 t of 60 t possible"]
    assert sorted(line["share"] for line in drawn["lines"]) == pytest.approx([40 / 60, 1, 1])
    assert SENTINEL not in caplog.text
    # A map names every place, so there is none to share. A freight study has one origin and no map.
    refusal = local.post(f"{BASE}/export", json={"kind": "shared", "format": "map", **study})
    assert refusal.status_code == 422 and "cannot be shared" in refusal.text and SENTINEL not in refusal.text
    freight_study = {"request": INDORE, "result": local.post(f"{BASE}/freight", json=INDORE).json()}
    assert local.post(f"{BASE}/export", json={"kind": "private", "format": "map", **freight_study}).json()["cases"] == []


@pytest.mark.parametrize("body", [{"kind": "private"}, {"kind": "private", "request": INDORE}, {"kind": "secret", "request": INDORE, "result": {}}])
def test_an_incomplete_export_is_refused(local, store, body):
    assert local.post(f"{BASE}/export", json=body).status_code == 422


def test_tables_are_checked_before_a_study(local, store):
    good = local.post(f"{BASE}/places/preview", json={"kind": "demand", "mapping": {"weight": "MT"},
                                                      "content": "demand_id,MT,state,district\n007,40,Madhya Pradesh,Ujjain\n"}).json()
    assert good["ready"] and good["rows"] == 1 and good["records"] == [{"demand_id": "007", "weight": 40.0, "location": district("Madhya Pradesh", "Ujjain")}]
    bad = local.post(f"{BASE}/places/preview", json={"kind": "demand", "content": f"demand_id,weight,state,district\n1,x{SENTINEL},Madhya Pradesh,{SENTINEL}\n"})
    assert not bad.json()["ready"] and bad.json()["records"] is None and SENTINEL not in bad.text
    assert {(i["line"], i["field"]) for i in bad.json()["issues"]} == {(2, "weight"), (2, "location")}


def test_a_network_study_from_files(local, store):
    seen = local.post(f"{BASE}/network/preview", json={"files": example(), "solver_seconds": 20}).json()
    assert seen["ready"] and seen["tonnes"] == {"accepted": 100.0, "rejected": 0.0} and seen["request"]["shipments"][0]["shipment_id"] == "0007"
    result = local.post(f"{BASE}/network", json=seen["request"]).json()
    assert PlanningResult.model_validate(result).operation == "network" and result["cases"][1]["totals"]["solver"]["status"] == "optimal"
    wrong = local.post(f"{BASE}/network/preview", json={"files": example() | {f"{SENTINEL}.csv": ""}})
    assert wrong.status_code == 422 and SENTINEL not in wrong.text


def test_what_a_form_needs(local, store):
    offered, blank = local.get(f"{BASE}/options").json(), local.get(f"{BASE}/templates").json()
    assert len(offered["ports"]) == 22 and offered["limits"]["scenarios"] == 5
    assert offered["limits"]["eligible_combinations"] == offered["limits"]["excluded_combinations"] == 20_000
    assert {r["name"]: r["default"] for r in offered["rates"]}["road_linehaul_rate"] == 3.3
    assert blank["places"]["sites.csv"].startswith("site_id,role,") and "study.json" in blank["network"] and blank["network_example"] == example()


def test_the_documentation_shows_every_request_field():
    paths = app.openapi()["paths"]
    body = paths[f"{BASE}/freight"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert {"origin", "tonnes_per_month", "scenarios"} <= set(body["properties"]) and "$ref" not in json.dumps(body)


# ---------------------------------------------------------------- a real server: progress as it happens, and stopping


@pytest.fixture
def server(store, monkeypatch):
    """The app behind a real HTTP server, with a study that runs until it is stopped."""
    ended = threading.Event()

    def endless(request, store, progress):
        try:
            for i in range(600):
                progress.step("Working", i, 600)
                time.sleep(0.05)
        finally:
            ended.set()
    monkeypatch.setattr(freight, "compare_freight", endless)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    running = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=running.run, daemon=True)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    yield port, ended
    running.should_exit = True
    thread.join(10)


@pytest.mark.parametrize("accept", ["application/json", "application/x-ndjson"])
def test_a_study_stops_when_the_client_leaves(server, accept):
    port, ended = server
    body = json.dumps(INDORE).encode()
    with socket.create_connection(("127.0.0.1", port), timeout=20) as client:
        client.sendall(f"POST {BASE}/freight HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\nAccept: {accept}\r\n"
                       f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        if "ndjson" in accept:
            got = b""
            while got.count(b'"stage": "Working"') < 3:            # progress arrives while the study is still running
                got += client.recv(4096)
            assert not ended.is_set()
        else:
            time.sleep(1.0)
            assert not ended.is_set()
    assert ended.wait(5), "the study went on after the client had gone"
