"""Focused tests for v3.2.0 Phase 3 REST, SDK, CLI, and MCP wiring."""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import gisindia4logistics as gis
from gisindia4logistics import cli
from mcp_server.server import handle_rpc_request
from server.app import app

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as tc:
        yield tc


def _rpc_call(name: str, arguments: dict, *, transport: str = "stdio") -> dict:
    return handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        transport=transport,
    )


def test_mcp_server_imports_without_heavy_deps():
    script = """
import sys
for mod in ("pandas", "geopandas", "matplotlib", "fastapi"):
    sys.modules[mod] = None
import mcp_server.server as srv
res = srv.handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
tools = res["result"]["tools"]
assert len(tools) == 25, len(tools)
names = {t["name"] for t in tools}
for required in ("gis_optimize_hub_locations", "gis_plot_route_map", "gis_plot_catchment_map"):
    assert required in names, required
assert "pandas" not in sys.modules or sys.modules["pandas"] is None
print("OK_25_NO_HEAVY")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert "OK_25_NO_HEAVY" in proc.stdout


def test_port_gravity_scope_and_co2_overrides_parity(client):
    comm_rest = client.post("/api/v1/simulate/port-gravity", json={})
    assert comm_rest.status_code == 200
    assert len(comm_rest.json()) == 22

    major_rest = client.post("/api/v1/simulate/port-gravity", json={"scope": "major"})
    assert major_rest.status_code == 200
    assert len(major_rest.json()) == 12

    assert gis.simulate_port_catchment() == comm_rest.json()
    assert gis.simulate_port_catchment(scope="major") == major_rest.json()

    mcp_comm = json.loads(_rpc_call("gis_simulate_port_catchment", {})["result"]["content"][0]["text"])
    mcp_major = json.loads(_rpc_call("gis_simulate_port_catchment", {"scope": "major"})["result"]["content"][0]["text"])
    assert len(mcp_comm) == 22
    assert len(mcp_major) == 12

    bad_scope = _rpc_call("gis_simulate_port_catchment", {"scope": "invalid"})
    assert bad_scope["result"]["isError"] is True

    # CO2 overrides parity across REST, SDK, and MCP
    co2_overrides = {"road_co2_g_per_tkm": 120.0, "rail_co2_g_per_tkm": 15.0, "dfc_co2_g_per_tkm": 8.0}
    rest_cost = client.post(
        "/api/v1/simulate/freight-cost",
        json={"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Kandla", "custom_parameters": co2_overrides},
    )
    assert rest_cost.status_code == 200
    sdk_cost = gis.calculate_freight_cost("Ludhiana", origin_state="Punjab", target_port="Kandla", **co2_overrides)
    mcp_cost = json.loads(
        _rpc_call(
            "gis_calculate_intermodal_freight_cost",
            {"origin_district": "Ludhiana", "origin_state": "Punjab", "target_port": "Kandla", **co2_overrides},
        )["result"]["content"][0]["text"]
    )
    assert sdk_cost == rest_cost.json()
    assert mcp_cost == rest_cost.json()
    assert mcp_cost["road"]["co2_kg_per_ton"] > 0
    assert "co2_savings_kg_per_ton" in mcp_cost


def test_hub_optimizer_rest_sdk_cli_mcp(client, monkeypatch, capsys):
    body = {
        "num_hubs": 2,
        "candidate_pools": ["mmlps"],
        "objective": "p_median",
        "demand_states": ["Maharashtra"],
    }
    rest = client.post("/api/v1/simulate/hub-locations", json=body)
    assert rest.status_code == 200, rest.text
    rest_data = rest.json()
    assert len(rest_data["selected_hubs"]) == 2
    assert "assignments" not in rest_data

    sdk_data = gis.optimize_hub_locations(
        num_hubs=2,
        candidate_pools=["mmlps"],
        objective="p_median",
        demand_states=["Maharashtra"],
    )
    assert sdk_data == rest_data

    mcp_res = _rpc_call("gis_optimize_hub_locations", body)
    assert not mcp_res["result"].get("isError"), mcp_res
    mcp_text = mcp_res["result"]["content"][0]["text"]
    assert len(mcp_text.encode("utf-8")) < 80_000  # well under 25k tokens
    mcp_data = json.loads(mcp_text)
    assert mcp_data == rest_data
    assert "assignments" not in mcp_data

    # include_assignments rejected on MCP schema
    bad_mcp = _rpc_call("gis_optimize_hub_locations", {**body, "include_assignments": True})
    assert bad_mcp["result"]["isError"] is True

    # CLI
    monkeypatch.setattr(
        "sys.argv",
        [
            "gisindia4logistics", "optimize-hubs",
            "--num-hubs", "2", "--pools", "mmlps",
            "--objective", "p_median", "--demand-states", "Maharashtra",
        ],
    )
    cli.main()
    cli_data = json.loads(capsys.readouterr().out)
    assert cli_data == rest_data

    # Validation error -> 422 on REST
    assert client.post("/api/v1/simulate/hub-locations", json={"num_hubs": 99}).status_code == 422


def test_route_map_rest_sdk_cli_mcp(client, tmp_path, monkeypatch, capsys):
    from server.config import settings
    monkeypatch.setattr(settings, "OUTPUT_PATH", tmp_path)

    body = {
        "origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
        "destination": {"type": "hub", "hub_type": "port", "name": "JNPT"},
        "include_tolls": True,
        "include_dfc": True,
    }
    rest = client.post("/api/v1/insights/maps/route", json=body)
    assert rest.status_code == 200, rest.text
    assert rest.headers["content-type"] == "image/png"
    assert rest.content.startswith(PNG_MAGIC)
    assert len(rest.content) < 1_000_000

    out_png = tmp_path / "sdk_route.png"
    sdk_res = gis.plot_route_map(
        body["origin"], body["destination"], output_path=out_png
    )
    assert out_png.is_file() and out_png.read_bytes().startswith(PNG_MAGIC)
    assert sdk_res["bytes"] < 1_000_000

    # MCP HTTP transport: inline PNG < 1 MB, no server file path leaked
    mcp_http = _rpc_call("gis_plot_route_map", body, transport="http")
    assert not mcp_http["result"].get("isError"), mcp_http
    content = mcp_http["result"]["content"]
    assert len(content) == 2
    assert content[1]["type"] == "image" and content[1]["mimeType"] == "image/png"
    decoded = base64.b64decode(content[1]["data"])
    assert decoded.startswith(PNG_MAGIC) and len(decoded) < 1_000_000
    assert str(tmp_path) not in content[0]["text"]
    assert "outputs" in json.loads(content[0]["text"])

    # CLI
    cli_png = tmp_path / "cli_route.png"
    monkeypatch.setattr(
        "sys.argv",
        [
            "gisindia4logistics", "plot-route",
            "--origin", json.dumps(body["origin"]),
            "--dest", json.dumps(body["destination"]),
            "--output", str(cli_png),
        ],
    )
    cli.main()
    cli_out = json.loads(capsys.readouterr().out)
    assert Path(cli_out["output_path"]) == cli_png and cli_png.is_file()

    # Unknown location -> 404
    bad_rest = client.post(
        "/api/v1/insights/maps/route",
        json={"origin": {"type": "place", "query": "Nonexistent Place XYZ"}, "destination": body["destination"]},
    )
    assert bad_rest.status_code == 404


def test_catchment_map_isochrone_and_hinterland(client, tmp_path, monkeypatch, capsys):
    from server.config import settings
    monkeypatch.setattr(settings, "OUTPUT_PATH", tmp_path)

    # Isochrone mode (REST)
    iso_rest = client.post("/api/v1/insights/maps/catchment", json={"mode": "isochrone", "hub_name": "Mundra"})
    assert iso_rest.status_code == 200, iso_rest.text
    assert iso_rest.headers["content-type"] == "image/png"
    assert iso_rest.content.startswith(PNG_MAGIC) and len(iso_rest.content) < 1_000_000

    # Missing hub_name in isochrone mode -> 422
    assert client.post("/api/v1/insights/maps/catchment", json={"mode": "isochrone"}).status_code == 422
    assert _rpc_call("gis_plot_catchment_map", {"mode": "isochrone"})["result"]["isError"] is True

    # Hinterland mode with UN/LOCODE override & state zoom (REST)
    hint_rest = client.post(
        "/api/v1/insights/maps/catchment",
        json={
            "mode": "hinterland",
            "scope": "commercial",
            "state": "Gujarat",
            "custom_port_capacities": {"INMUN": 220},
        },
    )
    assert hint_rest.status_code == 200, hint_rest.text
    assert hint_rest.content.startswith(PNG_MAGIC) and len(hint_rest.content) < 1_000_000

    # SDK
    sdk_png = tmp_path / "sdk_iso.png"
    sdk_iso = gis.plot_catchment_map(mode="isochrone", hub_name="INMUN", output_path=sdk_png)
    assert sdk_png.is_file() and sdk_png.read_bytes().startswith(PNG_MAGIC)
    assert sdk_iso["hub_kind"] == "port"

    # MCP HTTP transport
    mcp_res = _rpc_call("gis_plot_catchment_map", {"mode": "hinterland", "scope": "major", "state": "Odisha"}, transport="http")
    assert not mcp_res["result"].get("isError"), mcp_res
    content = mcp_res["result"]["content"]
    assert len(content) == 2 and content[1]["mimeType"] == "image/png"
    raw_img = base64.b64decode(content[1]["data"])
    assert raw_img.startswith(PNG_MAGIC) and len(raw_img) < 1_000_000
    assert str(tmp_path) not in content[0]["text"]

    # CLI
    cli_png = tmp_path / "cli_catch.png"
    monkeypatch.setattr(
        "sys.argv",
        ["gisindia4logistics", "plot-catchment", "--mode", "isochrone", "--hub", "Mundra", "--output", str(cli_png)],
    )
    cli.main()
    cli_out = json.loads(capsys.readouterr().out)
    assert Path(cli_out["output_path"]) == cli_png and cli_png.is_file()


def test_the_sdk_compares_districts_with_its_own_defaults():
    """The default for missing values was a word that the service refuses, so the shortest call failed."""
    answer = gis.compare_districts([{"district": "Bhopal"}, {"district": "Indore"}])
    assert answer["missing_value_policy"] == "exclude_metric" and [d["rank"] for d in answer["districts"]] == [1, 2]
