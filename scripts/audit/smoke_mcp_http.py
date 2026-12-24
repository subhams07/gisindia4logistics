"""smoke_mcp_http.py — End-to-end check of a running MCP-over-HTTP server.

Runs the same checks against a laptop (docker compose / uvicorn) or a hosted
URL (Cloud Run): auth is enforced, the MCP handshake works, every kind of tool
answers, and a village map comes back as an inline PNG.

Usage:
    GIS4LOGISTICS_MCP_TOKEN=<your token> python scripts/audit/smoke_mcp_http.py http://localhost:8080
Exits non-zero on the first failed check. The token is read from the
environment so it does not appear in the process list.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def opener_for(base_url: str):
    """No proxy for a local server; the environment's proxy settings for anything else.

    A machine-wide HTTP(S)_PROXY without NO_PROXY would otherwise send requests
    for localhost to the proxy, which answers 400 instead of reaching the server.
    """
    host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    if host in LOOPBACK_HOSTS:
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()

CALLS = [
    ("gis_get_district_scorecard", {"district_name_or_code": "Pune"}, "text"),
    ("gis_plan_highway_route", {"origin": {"type": "coordinate", "latitude": 18.52, "longitude": 73.86},
                                "destination": {"type": "coordinate", "latitude": 21.15, "longitude": 79.09}}, "text"),
    ("gis_get_subdistrict_profile", {"sub_district_code": "05330N001"}, "text"),
    ("gis_get_freight_statistics", {"series": "port", "fy": "2023-24", "limit": 3}, "text"),
    ("gis_plot_villages_map", {"state": "Sikkim", "district": "Gangtok"}, "image"),
    ("gis_search_places", {"query": "Gaya"}, "text"),
    ("gis_compare_districts", {"districts": [{"district": "Pune", "state": "Maharashtra"},
                                             {"district": "Nagpur", "state": "Maharashtra"}]}, "text"),
    ("gis_route_toll_plazas", {"origin": {"type": "district", "district": "Pune", "state": "Maharashtra"},
                               "destination": {"type": "hub", "hub_type": "port", "code": "INNSA"}}, "text"),
    ("gis_plot_district_map", {"metric": "port_drive_time_hours", "state": "Goa"}, "image"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base_url", help="e.g. http://localhost:8080 or https://<service>.run.app")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    opener = opener_for(base)
    token = os.environ.get("GIS4LOGISTICS_MCP_TOKEN", "")
    if not token:
        raise SystemExit("set GIS4LOGISTICS_MCP_TOKEN")

    def post(message, bearer=token, headers=None):
        hdrs = {"Content-Type": "application/json", "MCP-Protocol-Version": "2025-06-18", **(headers or {})}
        if bearer:
            hdrs["Authorization"] = f"Bearer {bearer}"
        request = urllib.request.Request(base + "/mcp", data=json.dumps(message).encode(), headers=hdrs,
                                         method="POST")
        started = time.time()
        try:
            with opener.open(request, timeout=180) as response:
                body = response.read()
                return response.status, json.loads(body) if body else None, time.time() - started
        except urllib.error.HTTPError as error:
            return error.code, None, time.time() - started

    failures = []

    def check(label, ok, detail=""):
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {detail}")
        if not ok:
            failures.append(label)

    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    check("no token is rejected (401)", post(ping, bearer=None)[0] == 401)
    check("wrong token is rejected (401)", post(ping, bearer="not-a-valid-token-0123")[0] == 401)
    status, reply, took = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "0"}}})
    check("initialize", status == 200 and reply["result"]["protocolVersion"] == "2025-06-18",
          f"{took:.2f}s {reply and reply['result']['serverInfo']}")
    check("initialized notification (202)", post({"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202)
    status, reply, took = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    listed = {tool["name"] for tool in reply["result"]["tools"]} if status == 200 else set()
    check("tools/list", {name for name, _, _ in CALLS} <= listed, f"{took:.3f}s {len(listed)} tools")
    status, reply, took = post({"jsonrpc": "2.0", "id": 2, "method": "resources/read",
                                "params": {"uri": "gis4l://version"}})
    contents = ((reply or {}).get("result") or {}).get("contents") or [{}]
    check("resources/read gis4l://version", status == 200 and "server_version" in contents[0].get("text", ""),
          f"{took:.3f}s")
    status, reply, took = post({"jsonrpc": "2.0", "id": 2, "method": "prompts/get",
                                "params": {"name": "route_check", "arguments": {"origin": "Pune", "destination": "JNPT"}}})
    check("prompts/get route_check", status == 200 and "result" in (reply or {}), f"{took:.3f}s")
    for i, (name, arguments, expect) in enumerate(CALLS, start=3):
        status, reply, took = post({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                    "params": {"name": name, "arguments": arguments}})
        result = (reply or {}).get("result", {})
        kinds = [block["type"] for block in result.get("content", [])]
        size = len(json.dumps(reply))  # Claude Desktop reportedly rejects results over about 1 MB
        check(name, status == 200 and not result.get("isError") and expect in kinds and size < 1_000_000,
              f"{took:.2f}s {size / 1024:.0f} KiB {kinds}")
    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
