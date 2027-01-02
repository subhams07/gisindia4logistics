"""Tests for the sealed/held-out MCP tool evaluation split (Option F)."""
from __future__ import annotations

from scripts.audit import eval_mcp_tools


def test_heldout_cases_are_deterministic_disjoint_and_cover_all_tools():
    first = eval_mcp_tools.build_heldout_cases(seed=202612)
    second = eval_mcp_tools.build_heldout_cases(seed=202612)
    other = eval_mcp_tools.build_heldout_cases(seed=999999)

    assert first == second
    assert [c["args"] for c in first] != [c["args"] for c in other]

    _, tools = eval_mcp_tools.catalogue()
    tool_names = {t["name"] for t in tools}
    covered = {c["expect"][0] for c in first}
    assert covered == tool_names
    assert len({c["id"] for c in first}) == len(first)

    # Disjointness from tuning district/state/port entities
    for c in first:
        args = c["args"]
        if "state" in args and c["expect"][0] in ("gis_rank_districts", "gis_get_state_profile"):
            assert args["state"].upper() not in eval_mcp_tools._TUNING_STATES
        for key in ("district", "origin_district", "district_name_or_code"):
            if key in args and isinstance(args[key], str):
                assert args[key].upper() not in eval_mcp_tools._TUNING_DISTRICTS


def test_the_neighbour_questions_run_and_do_not_name_their_tool():
    """Tools close in purpose compete here, so a question that used a tool's own words would test nothing."""
    cases = eval_mcp_tools.get_cases("neighbours")
    others = [c["id"] for split in ("tuning", "heldout") for c in eval_mcp_tools.get_cases(split)]
    assert len({c["id"] for c in cases} | set(others)) == len(cases) + len(others)
    for case in cases:
        assert not {"isochrone", "catchment", "hinterland", "optimize", "p-median", "gravity"} & set(case["query"].lower().split())
        res = eval_mcp_tools.call(case["expect"][0], case["args"])
        assert res["ok"], f"{case['id']} ({case['expect'][0]}) failed: {res['error']}"


def test_heldout_canonical_calls_all_succeed():
    cases = eval_mcp_tools.build_heldout_cases(seed=202612)
    for case in cases:
        res = eval_mcp_tools.call(case["expect"][0], case["args"])
        assert res["ok"], f"{case['id']} ({case['expect'][0]}) failed: {res['error']}"
