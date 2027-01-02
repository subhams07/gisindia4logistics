"""A question that cannot be answered as asked: REST, SDK, MCP and the command line say so, and none of them guesses."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

import gisindia4logistics as gis
from gisindia4logistics import cli
from mcp_server.server import handle_rpc_request
from server.app import app
from server.dependencies import DataStore
from server.models.insight_vocabulary import FACILITY_TYPES, ToolInputError
from server.services import facilities, freight
from server.services import logistics_insights as insights
from server.services.exceptions import DataUnavailableError, PlaceNotFoundError

PUNE, NASHIK = ({"type": "district", "state": "Maharashtra", "district": name} for name in ("Pune", "Nashik"))


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as started:
        yield started


@pytest.mark.parametrize("path, body", [
    ("simulate/freight-cost", {"origin_district": "Pune", "road_rate": 3}),
    ("simulate/freight-cost", {"origin_district": "Pune", "custom_parameters": {"road_rate": 3}}),
    ("simulate/port-gravity", {"alfa": 0.9}),
    ("insights/districts/compare", {"districts": [{"district": "Pune"}, {"district": "Nashik", "sate": "Maharashtra"}]}),
    ("insights/districts/compare", {"districts": [{"district": "Pune"}, {"district": "Nashik"}], "metric": ["population"]})])
def test_a_field_with_a_slip_in_its_name_is_refused(client, path, body):
    """Each of these once answered with the default, as if the field had been taken."""
    answer = client.post(f"/api/v1/{path}", json=body)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "invalid_request"


def test_the_sdk_refuses_a_rate_it_does_not_know():
    with pytest.raises(ValueError, match="road_rate"):
        gis.calculate_od_freight_cost(PUNE, NASHIK, custom_parameters={"road_rate": 3})


@pytest.mark.parametrize("limit", [0, -1])
def test_a_list_is_never_cut_from_its_other_end(store, limit):
    for call in (lambda: insights.list_facilities(store, "port", limit=limit), lambda: insights.rank_districts(store, "population", limit=limit),
                 lambda: insights.facility_catchment(store, "JNPT", 6, limit=limit), lambda: insights.search_places(store, "Pune", limit=limit),
                 lambda: insights.underserved_villages(store, "Goa", "North Goa", limit=limit), lambda: insights.dataset_info(store, limit=limit)):
        with pytest.raises(ToolInputError, match="limit must be 1 or more"):
            call()
    with pytest.raises(ToolInputError, match="offset must not be negative"):
        insights.list_facilities(store, "port", offset=-5)


KANPUR = ("KANPUR DEHAT", "KANPUR NAGAR")


def test_a_name_that_two_districts_have_a_word_of_names_both(client, capsys):
    """"Kanpur" is no district. Saying only "not found" leaves the user to guess how the two are called."""
    place = {"type": "district", "district": "Kanpur"}
    answers = {"scorecard": client.get("/api/v1/admin/districts/Kanpur"), "freight": client.post("/api/v1/simulate/freight-cost", json={"origin_district": "Kanpur"}),
               "ports": client.get("/api/v1/insights/districts/Kanpur/ports"), "route": client.post("/api/v1/route/highway", json={"origin": place, "destination": PUNE}),
               "map": client.get("/api/v1/admin/villages/geojson", params={"state": "Uttar Pradesh", "district": "Kanpur"})}
    for who, answer in answers.items():
        detail = answer.json()["detail"]
        assert answer.status_code == 404 and detail["code"] in ("not_found", "location_not_found"), (who, detail)
        assert all(name in detail["message"] for name in KANPUR), (who, detail)
    assert "Atlantis" not in client.get("/api/v1/admin/districts/Kanpur Atlantis").json()["detail"]["message"]

    for tool, arguments in (("gis_get_district_scorecard", {"district_name_or_code": "Kanpur"}), ("gis_calculate_intermodal_freight_cost", {"origin_district": "Kanpur"}),
                            ("gis_get_port_options", {"district": "Kanpur"}), ("gis_plan_highway_route", {"origin": place, "destination": PUNE})):
        told = handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})["result"]
        assert told["isError"] and all(name in told["content"][1]["text"] for name in KANPUR), (tool, told)

    for command in (["district", "Kanpur"], ["ports", "Kanpur"]):
        with pytest.raises(SystemExit) as left:
            _command(command)
        said = capsys.readouterr().err
        assert left.value.code == 2 and all(name in said for name in KANPUR), (command, said)


def _command(arguments):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["gisindia4logistics", *arguments])
        cli.main()


def test_an_answer_in_another_script_reaches_a_file_on_every_system(tmp_path):
    """Windows gives a pipe its own code page, which has no Hindi. The command used to stop with a traceback."""
    environment = {**os.environ, "PYTHONIOENCODING": "ascii", "PYTHONUTF8": "0"}
    done = subprocess.run([sys.executable, "-m", "gisindia4logistics.cli", "search", "पुणे"], capture_output=True, env=environment, timeout=180)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")[-500:]
    assert json.loads(done.stdout.decode("utf-8"))["query"] == "पुणे"


@pytest.mark.parametrize("given", ["{Mundra:220}", "[1]", '{"Mundra": "220"}', '{"Mundra": true}', '{"Mundra": NaN}', "220"])
def test_capacities_that_the_shell_has_spoilt_are_explained(capsys, given):
    with pytest.raises(SystemExit) as left:
        _command(["plot-catchment", "--mode", "hinterland", "--custom-capacities", given])
    said = capsys.readouterr().err
    assert left.value.code == 2 and 'takes a JSON object of ports and their MT a year, such as {"Mundra": 220}' in said and "Traceback" not in said


# --------------------------------------------------------------------------- #
# A file that is missing: "not known here" is not "there are none"
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def without(store):
    """The store as it is when files were missing at the start. Kept until the end: tables are remembered by the identity of their store."""
    made = []

    def build(*names, hubs=()):
        other = copy.copy(store)
        other.hubs_dict = {k: v for k, v in store.hubs_dict.items() if k not in hubs}
        for name in names:
            setattr(other, name, None)
        made.append(other)
        return other
    return build


@pytest.mark.parametrize("kind", FACILITY_TYPES)
def test_facilities_without_their_file_are_not_zero(without, kind):
    source, name = FACILITY_TYPES[kind]["source"]
    lacking = without(hubs=[name]) if source == "hub" else without(name)
    with pytest.raises(DataUnavailableError, match="has no file for this facility type") as refused:
        insights.list_facilities(lacking, kind)
    assert FACILITY_TYPES[kind]["label"] in str(refused.value)
    found = insights.search_places(lacking, "Nagpur")
    assert any(FACILITY_TYPES[kind]["label"] in note and "Not searched" in note for note in found["notes"])
    counted = insights.state_profile(lacking, "Goa")
    assert [k for k, v in counted["facility_counts"].items() if v is None] == [kind] and "null" in counted["notes"][-1]


def test_drive_times_without_their_file_are_not_blank(store, without):
    lacking = without("port_matrix_df")
    for call in (lambda: insights.port_options(lacking, "Pune"), lambda: insights.facility_catchment(lacking, "JNPT", 8)):
        with pytest.raises(DataUnavailableError, match="no file with these figures: drive times"):
            call()
    for call in (lambda: insights.rank_districts(without("travel_time_df"), "port_drive_time_hours"),
                 lambda: insights.compare_districts(without("travel_time_df"), {"districts": [{"district": "Pune"}, {"district": "Nashik"}]})):
        with pytest.raises(DataUnavailableError, match="no file with these figures"):
            call()


def test_rail_without_its_lists_is_not_out_of_reach(store, without):
    for name in ("dfc_stations_df", "freight_terminals_df"):
        with pytest.raises(DataUnavailableError, match="no list of DFC stations or cargo terminals"):
            freight.simulate_od_freight_cost(PUNE, NASHIK, store=without(name))
    with pytest.raises(DataUnavailableError, match="DFC stations"):
        facilities.dfc_roster(without("dfc_stations_df"))
    with pytest.raises(DataUnavailableError, match="Toll plaza"):
        insights.route_toll_plazas(without("toll_plazas_df"), PUNE, NASHIK)
    with pytest.raises(DataUnavailableError, match="Hub file 'mmlps' not loaded"):
        facilities.list_hubs(without(hubs=["mmlps"]), "mmlps")
    with pytest.raises(DataUnavailableError, match="railway|Railway"):
        insights.search_places(without("rail_stations_df"), "Nagpur", "rail_station")


def test_a_terminal_number_without_the_register_is_not_a_slip(store, without, monkeypatch):
    lacking = without()
    lacking.freight_terminals_df = store.freight_terminals_df.drop(columns="facility_id")
    monkeypatch.setattr(insights, "read_register", lambda folder: None)
    assert any("no register of cargo terminals" in note for note in insights.search_places(lacking, "GCT-0001")["notes"])


def test_errors_of_a_place_never_repeat_it(store):
    for call in (lambda: insights.resolve_district(store, "Kanpur Atlantis"), lambda: insights.resolve_commercial_port(store, "Atlantis")):
        with pytest.raises(PlaceNotFoundError) as refused:
            call()
        assert "Atlantis" not in str(refused.value)
