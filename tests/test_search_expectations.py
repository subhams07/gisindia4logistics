"""Expectations-based regression suite for place search (Option B + Option F)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_server.server import handle_rpc_request
from server.models.insight_vocabulary import ToolInputError
from server.services.logistics_insights import search_places

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "search_expectations.json"
EXPECTATIONS = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def store():
    from server.dependencies import DataStore
    return DataStore.get_instance()


@pytest.mark.parametrize("case", EXPECTATIONS, ids=[case["id"] for case in EXPECTATIONS])
def test_search_expectation(store, case):
    if case.get("expect_error"):
        with pytest.raises(ToolInputError):
            search_places(store, case["query"], place_type=case["place_type"], state=case["state"])
        return

    res = search_places(store, case["query"], place_type=case["place_type"], state=case["state"])
    if case.get("expect_empty"):
        assert res["results"] == []
        assert res["returned"] == 0
        assert res["truncated"] is False
        note_sub = case.get("expect_note_contains")
        if note_sub:
            assert any(note_sub in note for note in res["notes"]), res["notes"]
        return

    assert res["results"], f"Expected results for {case['id']}"
    top = res["results"][0]
    for key, expected in case["expect_top"].items():
        assert top.get(key) == expected, f"{case['id']}: top[{key!r}]={top.get(key)!r} != {expected!r}; top={top}"


def test_mcp_search_places_aliases_and_indic_roundtrip(store):
    for query, expected_district in (("Kutch", "KACHCHH"), ("Trichy", "TIRUCHIRAPPALLI")):
        resp = handle_rpc_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "gis_search_places", "arguments": {"query": query}},
        })["result"]
        assert not resp.get("isError"), resp
        data = json.loads(resp["content"][0]["text"])
        assert data["results"][0]["type"] == "district"
        assert data["results"][0]["name"] == expected_district

    indic = handle_rpc_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "gis_search_places", "arguments": {"query": "दिल्ली"}},
    })["result"]
    assert not indic.get("isError"), indic
    payload = json.loads(indic["content"][0]["text"])
    assert payload["results"] == []
    assert any("Latin/English script" in note for note in payload["notes"])
