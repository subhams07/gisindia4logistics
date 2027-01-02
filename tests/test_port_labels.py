"""One canonical label per major port (ports.csv names); earlier labels stay accepted (decision item 24)."""
import pandas as pd
import pytest

from scripts.analyze import port_hinterland_model as gravity
from scripts.clean.name_words import named_by, similar
from scripts.clean.standardize import PORT_NAME_ALIASES, canonical_port_label
from server.services import freight
from server.services.exceptions import InvalidRequestError, NotFoundError

JNPT = "Jawaharlal Nehru Port (JNPT/Navi Mumbai)"
KOLKATA = "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex"


def test_matrix_labels_are_the_ports_file_names():
    ports = pd.read_csv("data/logistics_hubs/ports.csv")
    majors = set(ports.loc[ports.hub_type == "major_port", "name"])
    assert {name for name, _ in gravity.PORT_MATRIX_DATA.values()} == majors
    assert set(PORT_NAME_ALIASES.values()) <= majors


def test_the_model_uses_the_official_cargo_of_2023_24():
    """Chennai once stood at 54.5 instead of 51.60 and Kamarajar at 48 instead of 45.28, while the manual named this file as the source."""
    table = pd.read_csv("data/freight/port_throughput_annual.csv")
    table = table[(table.metric == "cargo_throughput") & (table.fy == "2023-24")]
    official = table[table.entity_type == "port"].set_index("entity_code").value
    ports = pd.read_csv("data/logistics_hubs/ports.csv").set_index("name").unlocode
    assert {name: volume for name, volume in gravity.PORT_MATRIX_DATA.values()} == {
        name: official[ports[name]] for name, _ in gravity.PORT_MATRIX_DATA.values()}
    assert len(official) == 12 and official.sum() == pytest.approx(table.set_index("entity_code").value["ALL_MAJOR_PORTS"], abs=.03)
    assert freight.COMMERCIAL_PORT_MATRIX_DATA is gravity.COMMERCIAL_PORT_MATRIX_DATA  # one table for the files and the live answers


@pytest.mark.parametrize("alias,label", [("Jawaharlal Nehru Port (JNPT)", JNPT), ("nhava sheva", JNPT),
                                         ("Syama Prasad Mookerjee Port (Kolkata/Haldia)", KOLKATA),
                                         ("MUMBAI", "Mumbai Port"), ("Paradip Port", "Paradip Port")])
def test_aliases_resolve_to_one_label(alias, label):
    assert canonical_port_label(alias) == label


def _route(target):
    cols = {}
    for i, column in enumerate(freight.PORT_MATRIX_DATA):
        cols[column] = [1.0 + i]
        cols[column.replace("drive_hours_to_", "road_km_to_", 1)] = [100.0 + i]
    matrix = pd.DataFrame({"state": ["Maharashtra"], "district": ["Pune"], "district_code": [521], **cols})
    row = pd.Series({"state": "Maharashtra", "district": "Pune", "district_code": 521})
    return freight._requested_port_route(target, row, matrix)[0]


@pytest.mark.parametrize("target,label", [("Jawaharlal Nehru Port (JNPT)", JNPT), ("JNPT", JNPT), (JNPT, JNPT),
                                          ("Mumbai", "Mumbai Port"), ("Mumbai Port", "Mumbai Port"),
                                          ("Syama Prasad Mookerjee Port (Kolkata/Haldia)", KOLKATA), ("Kolkata", KOLKATA)])
def test_freight_cost_target_port_accepts_canonical_and_earlier_labels(target, label):
    assert _route(target) == label


def test_capacity_overrides_take_aliases_but_not_two_keys_for_one_port():
    assert gravity.canonical_port_capacities({"Jawaharlal Nehru Port (JNPT)": 90.0}) == {JNPT: 90.0}
    with pytest.raises(ValueError, match="Duplicate"):
        gravity.canonical_port_capacities({"Jawaharlal Nehru Port (JNPT)": 90.0, JNPT: 95.0})


def test_capacity_overrides_take_the_names_people_use():
    """REST, SDK, MCP and the maps share this: "Visakhapatnam" once worked over MCP only."""
    taken = freight.resolve_port_capacity_aliases({"Visakhapatnam": 1, "kandla": 2, "INMUN": 3, "Nhava Sheva": 4, "Mumbai": 5, "Haldia": 6})
    assert taken == {"Visakhapatnam Port": 1, "Deendayal Port (Kandla)": 2, "Mundra Port": 3, JNPT: 4, "Mumbai Port": 5, KOLKATA: 6}
    for keys, text in (({"Paradip": 1, "Atlantis": 1}, "Key 2 of custom_port_capacities is not one of the 22"), ({"Port": 1}, "fits several ports"),
                       ({"Paradip": 1, "INPRT": 1}, "the same port twice")):
        with pytest.raises(InvalidRequestError) as error:
            freight.resolve_port_capacity_aliases(keys)
        assert text in str(error.value) and "Atlantis" not in str(error.value)


HUBS = ["ICD Dadri", "ICD Nagpur (MIHAN)", "MMLP Nagpur (Sindi)", "Kolkata Port (Syama Prasad Mookerjee Port)", "MMLP Kolkata"]


@pytest.mark.parametrize("asked,found", [("Dadri ICD", [0]), ("dadri", [0]), ("Nagpur logistics park", [2]), ("Multi-Modal Logistics Park, Nagpur", [2]),
                                         ("the inland container depot at Nagpur", [1]), ("Port of Kolkata", [3]), ("Nagpur", [1, 2]),
                                         ("Nag", []), ("Nagpur Airport", []), ("the", []), ("", []), (None, [])])
def test_names_match_by_whole_words_in_any_order(asked, found):
    assert named_by(asked, HUBS) == found


def test_suggestions_share_a_word_that_is_not_the_kind_of_place():
    assert similar("Nagpur yard", HUBS) == HUBS[1:3] and similar("Some ICD", HUBS) == []
    assert similar("Sindi yard at Nagpur", HUBS) == [HUBS[2], HUBS[1]]                      # the one with most words in common first
    assert similar("Nagpur yard", HUBS, labels=["a", "b", "c", "d", "e"]) == ["b", "c"] and similar("Nagpur", HUBS, limit=1) == HUBS[1:2]


def test_unknown_port_still_404():
    with pytest.raises(NotFoundError) as exc:
        _route("Atlantis Port")
    assert exc.value.status_code == 404


def test_sdk_and_mcp_pass_custom_port_capacities(monkeypatch):
    """Decision item 25: the SDK and the MCP tool expose the REST endpoint's capacity overrides."""
    from gisindia4logistics import sdk
    from mcp_server import server, tools

    seen = []
    fake = lambda req, store: seen.append(req.custom_port_capacities) or []  # noqa: E731
    monkeypatch.setattr(sdk, "simulate_port_gravity", fake)
    monkeypatch.setattr(sdk, "get_data_store", lambda: None)
    monkeypatch.setattr(tools, "simulate_port_gravity", fake)
    monkeypatch.setattr(tools, "_get_store", lambda: None)
    sdk.simulate_port_catchment(custom_port_capacities={"Paradip Port": 160.0})
    tools.tool_simulate_port_catchment(custom_port_capacities={"Paradip Port": 150.0})
    assert seen == [{"Paradip Port": 160.0}, {"Paradip Port": 150.0}]
    schema = next(t for t in server.TOOLS_METADATA if t["name"] == "gis_simulate_port_catchment")["inputSchema"]
    assert "custom_port_capacities" in schema["properties"]
    server._validate_input("gis_simulate_port_catchment", schema, {"custom_port_capacities": {"Paradip Port": 160}})
    for bad in ({"Paradip Port": 0}, {"Paradip Port": "160"}, ["Paradip Port"]):
        with pytest.raises(Exception):
            server._validate_input("gis_simulate_port_catchment", schema, {"custom_port_capacities": bad})
