"""MCP over HTTP (/mcp): auth, origin, limits, MCP-only mode, warm start, and hosted map handling."""

import base64
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from server.app import app
from server.routers import mcp_http

ALICE = "alice-token-0123456789"
BOB = "bob-token-0123456789ab"
PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

_ENV = ("GIS4LOGISTICS_MCP_API_KEYS", "GIS4LOGISTICS_MCP_API_KEY", "GIS4LOGISTICS_MCP_REQUIRE_AUTH",
        "GIS4LOGISTICS_MCP_ALLOWED_ORIGINS", "GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE",
        "GIS4LOGISTICS_MCP_ONLY", "GIS4LOGISTICS_WARM_START")


@pytest.fixture
def env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIS4LOGISTICS_MCP_API_KEYS", f"alice:{ALICE},bob:{BOB}")

    def set_env(**values):
        for name, value in values.items():
            if value is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, value)
    return set_env


def auth(token=ALICE, **extra):
    return {"Authorization": f"Bearer {token}", **extra}


def test_parse_api_keys_labels_bare_tokens_and_rejects_weak_or_repeated():
    assert mcp_http.parse_api_keys(f"alice:{ALICE}, {BOB}") == {"alice": ALICE, "key2": BOB}
    assert mcp_http.parse_api_keys(None, ALICE) == {"key1": ALICE}
    with pytest.raises(ValueError, match="shorter than 16"):
        mcp_http.parse_api_keys("carol:short")
    with pytest.raises(ValueError, match="repeated"):
        mcp_http.parse_api_keys(f"alice:{ALICE},alice:{BOB}")


def test_required_auth_without_a_key_refuses_to_start(env):
    env(GIS4LOGISTICS_MCP_API_KEYS=None, GIS4LOGISTICS_MCP_REQUIRE_AUTH="true")
    with pytest.raises(RuntimeError, match="no MCP API key"):
        with TestClient(app):
            pass


def test_no_key_configured_disables_mcp_with_503(env):
    env(GIS4LOGISTICS_MCP_API_KEYS=None)
    with TestClient(app) as client:
        response = client.post("/mcp", json=PING)
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "mcp_http_disabled"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token-0123456789"},
                                     {"Authorization": f"Basic {ALICE}"}, {"Authorization": "Bearer "}])
def test_missing_or_wrong_token_is_401(env, headers):
    with TestClient(app) as client:
        response = client.post("/mcp", json=PING, headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert ALICE not in response.text


def test_each_colleague_token_works_and_revoking_one_keeps_the_other(env):
    with TestClient(app) as client:
        assert client.post("/mcp", json=PING, headers=auth(ALICE)).json()["result"] == {}
        assert client.post("/mcp", json=PING, headers=auth(BOB)).json()["result"] == {}
    env(GIS4LOGISTICS_MCP_API_KEYS=f"bob:{BOB}")
    with TestClient(app) as client:
        assert client.post("/mcp", json=PING, headers=auth(ALICE)).status_code == 401
        assert client.post("/mcp", json=PING, headers=auth(BOB)).status_code == 200


def test_origin_absent_passes_listed_passes_other_is_403(env):
    env(GIS4LOGISTICS_MCP_ALLOWED_ORIGINS="https://tools.example.org")
    with TestClient(app) as client:
        assert client.post("/mcp", json=PING, headers=auth()).status_code == 200
        assert client.post("/mcp", json=PING, headers=auth(Origin="https://tools.example.org/")).status_code == 200
        blocked = client.post("/mcp", json=PING, headers=auth(Origin="http://evil.example"))
    assert blocked.status_code == 403


def test_rate_limit_is_per_token_with_retry_after(env):
    env(GIS4LOGISTICS_MCP_RATE_LIMIT_PER_MINUTE="2")
    with TestClient(app) as client:
        assert [client.post("/mcp", json=PING, headers=auth()).status_code for _ in range(2)] == [200, 200]
        limited = client.post("/mcp", json=PING, headers=auth())
        assert client.post("/mcp", json=PING, headers=auth(BOB)).status_code == 200
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["retry-after"]) <= 60


def test_sliding_window_frees_slots_after_the_window():
    now = [0.0]
    limiter = mcp_http.SlidingWindowLimiter(2, window=60, clock=lambda: now[0])
    assert limiter.check("a") is None and limiter.check("a") is None
    assert limiter.check("a") == pytest.approx(60)
    now[0] = 60.5
    assert limiter.check("a") is None


def test_body_cap_parse_errors_batches_and_protocol_header(env):
    with TestClient(app) as client:
        too_big = client.post("/mcp", content=b"{" + b" " * mcp_http.MAX_BODY_BYTES + b"}",
                              headers=auth(**{"Content-Type": "application/json"}))
        not_json = client.post("/mcp", content=b"{not json", headers=auth(**{"Content-Type": "application/json"}))
        batch = client.post("/mcp", json=[PING], headers=auth())
        old = client.post("/mcp", json=PING, headers=auth(**{"MCP-Protocol-Version": "2025-06-18"}))
        bad = client.post("/mcp", json=PING, headers=auth(**{"MCP-Protocol-Version": "1999-01-01"}))
    assert too_big.status_code == 413
    assert not_json.status_code == 400 and not_json.json()["error"]["code"] == -32700
    assert batch.status_code == 400 and batch.json()["error"]["code"] == -32600
    assert old.status_code == 200
    assert bad.status_code == 400


@pytest.mark.parametrize("body, status, code", [
    ('{"jsonrpc":"2.0","id":1,"method":"ping","params":' + "[" * 50_000 + "]" * 50_000 + "}", 400, -32700),
    ('{"jsonrpc":"2.0","id":1e400,"method":"ping"}', 400, -32600), ('{"jsonrpc":"2.0","id":true,"method":"ping"}', 400, -32600),
    ('{"jsonrpc":"2.0","id":1,"method":"\\ud800"}', 200, -32601), ('{"jsonrpc":"2.0","id":1,"method":"resources/read","params":{"uri":"\\ud800"}}', 200, -32002),
    ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"\\ud800","arguments":{}}}', 200, -32601)])
def test_odd_json_gets_an_error_of_the_protocol(env, body, status, code):
    """Nested without end, a number beyond every limit, half of a surrogate pair: each was an internal error once."""
    with TestClient(app, raise_server_exceptions=False) as client:
        answer = client.post("/mcp", headers=auth(), content=body)
        half = client.post("/mcp", headers=auth(), content='{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}')
        deep = client.post("/mcp", headers=auth(), content='{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"gis_plan_highway_route",'
                                                           '"arguments":{"origin":' + '{"a":' * 900 + "1" + "}" * 900 + "}}}")
    assert (answer.status_code, answer.json()["error"]["code"]) == (status, code) and "ud800" not in answer.json()["error"]["message"]
    assert half.status_code == 200 and half.json() == {"jsonrpc": "2.0", "id": "\ud800", "result": {}}
    told = deep.json()
    assert told["id"] == 7 and told["result"]["isError"] and json.loads(told["result"]["content"][0]["text"])["code"] == "invalid_request"


def test_lifecycle_notifications_get_202_and_get_is_405(env):
    with TestClient(app) as client:
        init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                         "params": {"protocolVersion": "2025-06-18"}}, headers=auth())
        note = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=auth())
        reply = client.post("/mcp", json={"jsonrpc": "2.0", "id": 9, "result": {}}, headers=auth())
        listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers=auth())
        get = client.get("/mcp", headers=auth())
    assert init.json()["result"]["protocolVersion"] == "2025-06-18"
    assert note.status_code == 202 and note.content == b""
    assert reply.status_code == 202
    assert len(listed.json()["result"]["tools"]) == 25
    assert get.status_code == 405 and get.headers["allow"] == "POST"


def test_mcp_only_mode_hides_rest_api_and_docs(env):
    env(GIS4LOGISTICS_MCP_ONLY="true")
    with TestClient(app) as client:
        assert client.get("/api/v1/hubs/ports").status_code == 404
        assert client.get("/docs").status_code == 404
        assert client.get("/").status_code == 404
        assert client.get("/health/live").status_code == 200
        assert client.post("/mcp", json=PING, headers=auth()).status_code == 200
        icon = client.get("/favicon.ico")  # Claude shows a custom connector with its server's favicon
        assert icon.status_code == 200 and icon.headers["content-type"] == "image/x-icon"
        assert icon.content[:4] == b"\x00\x00\x01\x00"


def _fake_map_tool(calls):
    def fake(state, district, metric="dist_rail_station_km", output_format="html", output_dir=None):
        calls.append({"output_format": output_format, "output_dir": output_dir})
        png = Path(output_dir) / "map.png"
        Image.new("RGB", (8, 8), "white").save(png)
        return {"status": "success", "state": state, "district": district, "metric": metric,
                "villages_count": 3, "outputs": {"png_map_path": str(png)}}
    return fake


def test_http_map_is_inline_png_only_and_leaves_no_files(env, monkeypatch):
    from mcp_server import tools

    calls = []
    monkeypatch.setattr(tools, "tool_plot_villages_map", _fake_map_tool(calls))
    call = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "gis_plot_villages_map", "arguments": {"state": "Sikkim", "district": "Gangtok"}}}
    with TestClient(app) as client:
        response = client.post("/mcp", json=call, headers=auth())
        call["params"]["arguments"]["output_format"] = "html"
        refused = client.post("/mcp", json=call, headers=auth())

    content = response.json()["result"]["content"]
    assert [block["type"] for block in content] == ["text", "image"]
    assert base64.b64decode(content[1]["data"]).startswith(b"\x89PNG")
    summary = json.loads(content[0]["text"])
    assert summary["villages_count"] == 3 and "png_map_path" not in json.dumps(summary)
    assert calls[0]["output_format"] == "png"          # PNG is the HTTP default
    assert not Path(calls[0]["output_dir"]).exists()   # temporary directory removed
    assert len(calls) == 1                             # html refused before rendering
    assert refused.json()["result"]["isError"] is True


def test_stdio_map_path_is_unchanged(monkeypatch, tmp_path):
    from mcp_server import server, tools

    seen = {}

    def fake(state, district, metric="dist_rail_station_km", output_format="html"):
        seen["args"] = (state, district, output_format)
        return {"status": "success", "outputs": {}}

    monkeypatch.setattr(tools, "tool_plot_villages_map", fake)
    result = server.handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "gis_plot_villages_map", "arguments": {"state": "Sikkim", "district": "Gangtok"}}})
    assert seen["args"] == ("Sikkim", "Gangtok", "html")
    assert [block["type"] for block in result["result"]["content"]] == ["text"]


def test_village_maps_render_one_at_a_time(monkeypatch):
    from scripts.analyze import plot_villages

    active, peak = [0], [0]
    guard = threading.Lock()

    def slow(*args, **kwargs):
        with guard:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with guard:
            active[0] -= 1
        return {}

    monkeypatch.setattr(plot_villages, "_render_village_map", slow)
    threads = [threading.Thread(target=plot_villages.render_village_map, args=("Sikkim", "Gangtok"),
                                kwargs={"output_dir": Path(".")}) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == 1


def test_failed_graph_build_is_retried(monkeypatch):
    from server.dependencies import DataStore

    store = DataStore()
    store._graph_deferred = True
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("cache unreadable")
        store._graph_deferred = False  # what a successful publish_highway_graph does

    monkeypatch.setattr(store, "_build_highway_graph", flaky)
    with pytest.raises(OSError):
        store.ensure_highway_graph()
    store.ensure_highway_graph()
    assert len(attempts) == 2


def test_warm_start_loads_data_and_graph_before_serving(env, monkeypatch):
    from server import app as app_module

    events = []

    class FakeStore:
        def ensure_highway_graph(self):
            events.append("graph")

    def get_instance():
        events.append("data")
        return FakeStore()

    env(GIS4LOGISTICS_WARM_START="true")
    monkeypatch.setattr(app_module.DataStore, "get_instance", staticmethod(get_instance))
    with TestClient(app):
        assert events == ["data", "graph"]


def test_smoke_script_skips_proxies_only_for_loopback(monkeypatch):
    import urllib.request

    from scripts.audit import smoke_mcp_http as smoke

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://proxy.example:3128")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)

    def proxies(opener):
        # An empty ProxyHandler is left out of the opener entirely: no proxy at all.
        handler = next((h for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler)), None)
        return {} if handler is None else handler.proxies

    for url in ("http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"):
        assert proxies(smoke.opener_for(url)) == {}
    assert proxies(smoke.opener_for("https://gis.example.run.app"))["https"] == "http://proxy.example:3128"


def test_serve_env_file_loads_settings_and_environment_wins(tmp_path, monkeypatch):
    import os

    from gisindia4logistics import cli

    env_file = tmp_path / ".env"
    env_file.write_text("GIS4LOGISTICS_TEST_FROM_FILE=file\nGIS4LOGISTICS_TEST_BOTH=file\n", encoding="utf-8")
    monkeypatch.delenv("GIS4LOGISTICS_TEST_FROM_FILE", raising=False)
    monkeypatch.setenv("GIS4LOGISTICS_TEST_BOTH", "environment")
    cli._load_env_file(str(env_file))
    try:
        assert os.environ["GIS4LOGISTICS_TEST_FROM_FILE"] == "file"
        assert os.environ["GIS4LOGISTICS_TEST_BOTH"] == "environment"
    finally:
        os.environ.pop("GIS4LOGISTICS_TEST_FROM_FILE", None)
    with pytest.raises(SystemExit):
        cli._load_env_file(str(tmp_path / "missing.env"))
