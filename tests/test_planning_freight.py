"""3.2 freight comparison: published numbers replayed, eligibility, sensitivities and shortlists (F01-F08)."""
from collections import Counter
from datetime import date
import math

import pandas as pd
import pytest

from scripts.analyze import freight_cost_core as core
from scripts.clean.standardize import clean_state_name
from server.dependencies import DataStore
from server.models.insight_vocabulary import ToolInputError
from server.services.exceptions import AmbiguousLocationError
from server.services.planning import evidence, freight
from server.services.planning.contract import Progress, StudyCancelled
from server.services.planning.evidence import Terminal
from server.services.planning.freight import Origin, Settings, compare_freight, port_codes, ports, price

INDORE = {
    "origin": {"type": "district", "state": "Madhya Pradesh", "district": "Indore"},
    "tonnes_per_month": 500, "cargo": "container", "port_codes": ["PRT-003", "PRT-013", "PRT-015", "PRT-016"],
    "scenarios": [
        {"case_id": "truck_up_15", "custom_parameters": {"road_linehaul_rate": 3.795}, "rate_note": "Illustrative stress test on 2026-12-30"},
        {"case_id": "full_listed_leg", "feeder_policy": "listed_distance"},
        {"case_id": "no_dfc", "exclude_modes": ["dfc"]}],
}


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture(scope="module")
def indore(store):
    return compare_freight(INDORE, store)


def _case(result, case_id="baseline"):
    return next(c for c in result.cases if c.case_id == case_id)


def _best(result, case_id="baseline"):
    return _case(result, case_id).totals["shortlist"][0]


# --- F01-F03: the published run, replayed ----------------------------------------------------------------------------


def test_every_published_district_price_is_reproduced(store):
    """776 mainland districts: port, winner and each mode's cost; four islands have no price."""
    table = freight.origins(store)
    split = pd.read_csv(store.data_dir / "analysis" / "district_freight_modal_split.csv")
    by_name = {p.name: p for p in ports().values()}
    pairs = islands = 0
    for row in split.to_dict("records"):
        code = None if pd.isna(row["district_code"]) else int(row["district_code"])
        origin = table[(row["state"], code) if code is not None else (row["state"], row["district"].upper())]
        if origin.island:
            islands += 1
            assert pd.isna(row["target_port"])
            continue
        assert origin.published_port == row["target_port"]
        reachable = [p for p in ports().values() if None not in origin.links[p.code]]
        assert len(reachable) == 22
        fastest = min(origin.links[p.code][1] for p in reachable)
        assert origin.links[by_name[row["target_port"]].code][1] == pytest.approx(fastest)
        pairs += len(reachable)
        modes = price(origin, by_name[row["target_port"]], Settings({}))
        for mode, column in (("road", "road_cost_per_ton_inr"), ("rail", "rail_cost_per_ton_inr"), ("dfc", "dfc_cost_per_ton_inr")):
            if pd.isna(row[column]):
                assert "cost" not in modes[mode], (row["district"], mode)
            else:
                assert modes[mode]["cost"] == pytest.approx(row[column], abs=0.1), (row["district"], mode)
                assert math.fsum(modes[mode]["parts"].values()) == pytest.approx(modes[mode]["cost"], abs=1e-6)
        winner = min((m for m in modes if "cost" in modes[m]), key=lambda m: modes[m]["cost"])
        assert freight.MODE_LABELS[winner] == row["optimal_mode"], row["district"]
    assert (len(split), islands, pairs) == (780, 4, 17072)


def test_unconfirmed_station_warning_follows_the_price(store):
    from server.models.schemas import FreightCostSimulationRequest
    from server.services import freight as live
    from server.services import logistics_insights
    from server.services.planning import exports

    origin = {"type": "district", "district": "Daman", "state": "Dadra and Nagar Haveli and Daman and Diu"}
    request = {"origin": origin, "tonnes_per_month": 100, "port_codes": ["PRT-003"], "modes": ["dfc"]}
    result = compare_freight(request, store)
    message = next(w.message for w in result.warnings if w.code == "unconfirmed_dfc_station")
    assert "New Vapi" in message and message in _best(result)["evidence_note"]
    assert message in exports.tables(exports.run_of(request, result))["rows"]
    assert "New Vapi" not in str(exports.files(exports.run_of(request, result), "shared", store))
    quote = live.simulate_freight_cost(FreightCostSimulationRequest(origin_district_code=463), store)
    assert quote["dfc_station_warnings"] == [message]
    assert message in logistics_insights.port_options(store, "Daman")["notes"]
    other = live.simulate_freight_cost(FreightCostSimulationRequest(origin_district_code=463, target_port="Paradip Port"), store)
    assert other["dfc_rail"] is None and not other["dfc_station_warnings"]


def test_corridor_warning_covers_both_inland_ends(store):
    from server.services.freight import simulate_od_freight_cost
    daman = {"type": "district", "district_code": 463}
    bharuch = {"type": "district", "district_code": 442}
    port = {"type": "hub", "hub_type": "port", "code": "PRT-003"}
    for a, b in [(daman, bharuch), (bharuch, daman)]:
        result = simulate_od_freight_cost(a, b, store=store)
        assert result["dfc_rail"] is not None
        warnings = result["dfc_station_warnings"]
        assert len(warnings) == 2 and all(any(name in w for w in warnings) for name in ("New Vapi", "New Bharuch"))
    for a, b in [(port, daman), (daman, port)]:
        warnings = simulate_od_freight_cost(a, b, store=store)["dfc_station_warnings"]
        assert len(warnings) == 1 and "New Vapi" in warnings[0]


def _cheapest_mode(origin, port, settings):
    modes = price(origin, port, settings)
    return min((v["cost"], mode) for mode, v in modes.items() if "cost" in v)


def test_pilot_port_comparisons(store):
    """Price all 22 ports before comparing their unrounded costs and published drive times."""
    slower = different = close = pairs = 0
    for origin in freight.origins(store).values():
        if origin.island:
            continue
        ranked = sorted((_cheapest_mode(origin, p, Settings({}))[0], p.code) for p in ports().values())
        pairs += len(ranked)
        least_cost, code = ranked[0]
        fastest = min(origin.links[c][1] for _, c in ranked)
        slower += origin.links[code][1] > fastest + 1e-9
        different += ports()[code].name != origin.published_port
        close += ranked[1][0] <= 1.05 * least_cost
    assert (pairs, slower, different, close) == (17072, 48, 53, 363)


def test_pilot_feeder_policies(store):
    """Hold the published port fixed, even when the cheapest port is elsewhere."""
    by_name = {p.name: p for p in ports().values()}
    mp = clean_state_name("Madhya Pradesh")
    counts, changed, changed_mp = Counter(), Counter(), Counter()
    over_cap = 0
    for origin in freight.origins(store).values():
        if origin.island:
            continue
        port = by_name[origin.published_port]
        km = origin.terminal_km
        over_cap += km > 100
        baseline = _cheapest_mode(origin, port, Settings({}))[1]
        counts[100, baseline] += 1
        for cap in (150, 200, None):
            policy = Settings({}, "listed_distance") if cap is None else Settings({}, "user_distance", min(km, cap))
            winner = _cheapest_mode(origin, port, policy)[1]
            counts[cap, winner] += 1
            if winner != baseline:
                changed[cap] += 1
                changed_mp[cap] += origin.state == mp
    assert over_cap == 538
    assert [(counts[c, "road"], counts[c, "rail"], counts[c, "dfc"], changed[c], changed_mp[c])
            for c in (100, 150, 200, None)] == [
        (252, 385, 139, 0, 0),
        (285, 352, 139, 33, 6),
        (312, 325, 139, 60, 11),
        (334, 303, 139, 82, 24),
    ]


@pytest.mark.parametrize("state,code,port_code,km,published,full", [
    ("Madhya Pradesh", 396, "PRT-016", 363.8, "rail", "road"),
    ("Madhya Pradesh", 410, "PRT-016", 357.9, "road", "road"),
    ("Madhya Pradesh", 407, "PRT-016", 241.0, "dfc", "dfc"),
    ("Madhya Pradesh", 411, "PRT-016", 302.6, "rail", "rail"),
    ("Madhya Pradesh", 424, "PRT-012", 223.0, "rail", "rail"),
    ("Maharashtra", 490, "PRT-003", 56.3, "road", "road"),
    ("Bihar", 196, "PRT-012", 105.5, "road", "road"),
    ("Punjab", 36, "PRT-001", 25.8, "dfc", "dfc"),
    ("Uttar Pradesh", 157, "PRT-012", 110.2, "rail", "rail"),
    ("Telangana", 507, "PRT-019", 129.1, "rail", "rail"),
], ids=[f"P{i:02d}" for i in range(1, 11)])
def test_pilot_cases(store, state, code, port_code, km, published, full):
    origin = freight.origins(store)[clean_state_name(state), code]
    port = ports()[port_code]
    assert port.name == origin.published_port
    assert round(origin.terminal_km, 1) == km
    assert _cheapest_mode(origin, port, Settings({}))[1] == published
    assert _cheapest_mode(origin, port, Settings({}, "listed_distance"))[1] == full


def test_the_indore_example(indore):
    assert indore.status == "complete" and indore.operation == "freight" and indore.schema_version == "planning.v1"
    expected = {"baseline": ("road", 1808.67, 904334.23), "truck_up_15": ("rail", 1874.66, 937328.31),
                "full_listed_leg": ("road", 1808.67, 904334.23), "no_dfc": ("road", 1808.67, 904334.23)}
    for case_id, (mode, per_tonne, per_month) in expected.items():
        best = _best(indore, case_id)
        assert (best["port_code"], best["mode"]) == ("PRT-016", mode)
        assert round(best["cost_inr_per_tonne"], 2) == per_tonne and round(best["cost_inr_per_month"], 2) == per_month
    rail = next(r for r in _case(indore).rows if r["row_id"] == "PRT-016:rail")
    assert rail["access_listed_km"] == 357.9 and rail["access_priced_km"] == 100.0 and rail["access_rule"] == "capped_at_100_km"
    assert indore.provenance["stage4_run_id"] and indore.inputs["origin"]["district_code"] == 410
    assert "verify_rail_service" in {w.code for w in indore.warnings}


def test_only_the_changed_input_moves(store, indore):
    case = _case(indore, "truck_up_15")
    assert [(c["field"], c["from"], c["to"]) for c in case.changes] == [("custom_parameters.road_linehaul_rate", 3.3, 3.795)]
    base = {r["row_id"]: r for r in _case(indore).rows}
    for row in case.rows:
        if row["mode"] != "road":
            assert row["cost_inr_per_tonne"] == base[row["row_id"]]["cost_inr_per_tonne"]
    change = case.totals["against_baseline"]
    assert change["mode_changed"] and not change["port_changed"]
    assert change["cost_inr_per_tonne"]["absolute"] == pytest.approx(65.988, abs=0.001)
    doubled = compare_freight({**INDORE, "tonnes_per_month": 1000}, store)
    assert _best(doubled)["cost_inr_per_tonne"] == _best(indore)["cost_inr_per_tonne"]
    assert _best(doubled)["cost_inr_per_month"] == 2 * _best(indore)["cost_inr_per_month"]
    assert [r["cost_inr_per_tonne"] for r in _case(doubled).rows] == [r["cost_inr_per_tonne"] for r in _case(indore).rows]


def test_an_explicit_zero_is_a_value(store):
    result = compare_freight({**INDORE, "scenarios": [], "baseline": {
        "custom_parameters": {"toll_cost_per_plaza": 0}, "rate_note": "Toll holiday assumed on 2026-12-01"}}, store)
    case = _case(result)
    assert case.totals["effective_parameters"]["toll_cost_per_plaza"] == 0
    assert all(r["tolls_inr_per_tonne"] == 0 for r in case.rows if r["mode"] == "road")


def test_all_ports_and_modes_are_the_default(store):
    result = compare_freight({"origin": INDORE["origin"], "tonnes_per_month": 1}, store)
    assert len(result.inputs["port_codes"]) == 22 and len(_case(result).rows) == 66
    assert len(_case(result).totals["shortlist"]) == 22


# --- F01: inputs -----------------------------------------------------------------------------------------------------


def test_ports_are_resolved_before_they_are_counted(store):
    assert port_codes(store, ["JNPT", "INNSA", "prt-003", "PRT003", "Nhava Sheva"]) == ["PRT-003"]
    for unclear in ("Nehr", "Port"):  # part of a word, and a word of many
        with pytest.raises(ToolInputError, match=r"port_codes\[0\] is not one of the 22 commercial ports"):
            port_codes(store, [unclear])
    result = compare_freight({**INDORE, "scenarios": [], "port_codes": ["JNPT", "INNSA", "PRT-003"]}, store)
    assert result.inputs["port_codes"] == ["PRT-003"] and len(_case(result).totals["shortlist"]) == 1


@pytest.mark.parametrize("change", [
    {"tonnes_per_month": 0}, {"tonnes_per_month": float("inf")}, {"tonnes_per_month": True}, {"port_codes": []}, {"modes": []},
    {"port_codes": ["ZZTOPSECRET"]}, {"surprise": 1}, {"origin": {"type": "coordinate", "latitude": 1.0, "longitude": 1.0}},
    {"baseline": {"custom_parameters": {"road_linehaul_rate": -1}, "rate_note": "x 2026-12-01"}},
    {"baseline": {"custom_parameters": {"rail_commercial_speed_kmh": 0}, "rate_note": "x 2026-12-01"}},
    {"baseline": {"custom_parameters": {"road_linehaul_rate": 4}}}, {"baseline": {"feeder_policy": "user_distance", "feeder_km": 5}},
    {"scenarios": [{"case_id": "a"}, {"case_id": "A"}]}, {"scenarios": [{"case_id": "baseline"}]},
    {"scenarios": [{"case_id": "a", "exclude_port_codes": ["PRT-001"]}]}, {"modes": ["road"], "scenarios": [{"case_id": "a", "exclude_modes": ["dfc"]}]},
    {"scenarios": [{"case_id": str(i)} for i in range(6)]},
])
def test_bad_requests_are_refused_without_repeating_them(store, change):
    with pytest.raises(ToolInputError) as error:
        compare_freight({**INDORE, **change}, store)
    assert "ZZTOPSECRET" not in str(error.value) and "surprise" not in str(error.value)


def test_a_shared_district_name_needs_a_state(store):
    with pytest.raises(AmbiguousLocationError):
        compare_freight({"origin": {"type": "district", "district": "Bilaspur"}, "tonnes_per_month": 1}, store)


def test_a_district_without_a_code_works(store):
    result = compare_freight({"origin": {"type": "district", "state": "Delhi", "district": "Nazul"}, "tonnes_per_month": 1}, store)
    assert result.status == "complete" and result.inputs["origin"]["district_code"] is None


def test_an_island_gets_an_explanation_and_no_price(store):
    result = compare_freight({**INDORE, "origin": {"type": "district", "state": "Andaman and Nicobar Islands", "district": "Nicobars"}}, store)
    assert result.status == "unavailable" and [c.status for c in result.cases] == ["unavailable"] * 4
    assert _case(result).rows == [] and _case(result).exclusions[0]["codes"] == ["island"]


# --- F04-F06: eligibility, evidence and the truck leg ------------------------------------------------------------------


def test_dfc_is_left_out_with_a_reason(store):
    result = compare_freight({"origin": {"type": "district", "state": "Bihar", "district": "Gaya"}, "tonnes_per_month": 1,
                              "port_codes": ["PRT-012", "PRT-013"]}, store)
    rows = {r["row_id"]: r for r in _case(result).rows}
    assert rows["PRT-012:dfc"]["exclusion_codes"] == ["dfc_port_not_served"] and rows["PRT-012:dfc"]["cost_inr_per_tonne"] is None
    assert rows["PRT-012:rail"]["eligible"]


def _origin(**changes):
    links = {code: (500.0, 10.0) for code in ports()}
    return Origin(**{**dict(state="Gujarat", district="X", district_code=1, island=False, terminal_name="T", terminal_km=40.0,
                            dfc_station_name="S", dfc_station_km=10.0, published_port="Dahej Port", links=links), **changes})


def test_the_truck_leg_policies():
    port = ports()["PRT-016"]
    far = _origin(terminal_km=357.9)
    published = price(far, port, Settings({}))["rail"]
    full = price(far, port, Settings({}, "listed_distance"))["rail"]
    mine = price(far, port, Settings({}, "user_distance", 12.5))["rail"]
    assert full["cost"] - published["cost"] == pytest.approx(4.2 * 257.9)
    assert published["cost"] - mine["cost"] == pytest.approx(4.2 * 87.5)
    assert (published["access_rule"], full["access_rule"], mine["access_rule"]) == ("capped_at_100_km", "listed_distance", "user_distance")
    for mode in ("road", "dfc"):
        assert len({price(far, port, s)[mode]["cost"] for s in (Settings({}), Settings({}, "listed_distance"))}) == 1
    missing = _origin(terminal_km=None)
    assert price(missing, port, Settings({}))["rail"]["access_rule"] == "missing_priced_as_50_km"
    assert price(missing, port, Settings({}, "listed_distance"))["rail"]["reason_code"] == "terminal_distance_missing"
    # Without station data the model estimates DFC from the state; a change of the rail policy must not move it.
    guess = _origin(dfc_station_km=None, dfc_station_name=None, terminal_km=300.0)
    costs = {price(guess, port, s)["dfc"]["cost"] for s in (Settings({}), Settings({}, "listed_distance"))}
    assert len(costs) == 1 and price(guess, port, Settings({}))["dfc"]["estimated"]


def _run(monkeypatch, terminal, origin=None, **changes):
    """One study of a made-up district with a made-up terminal record."""
    origin = origin or _origin()

    class Point:
        latitude, longitude = 22.0, 72.0
    monkeypatch.setattr(freight, "resolve_origin", lambda store, ref: (origin, Point))
    monkeypatch.setattr(freight.evidence, "by_roster_name", lambda store: {} if terminal is None else {"T": terminal})
    return compare_freight({**INDORE, "scenarios": [], "port_codes": ["PRT-016"], **changes}, DataStore.get_instance())


def _service(**changes):
    return {"cargo": "container", "handled": "yes", "direction": "loading", "access": "public", "destination": "Dahej Port",
            "observed_on": "2026-07-01", "valid_until": None, "document_url": "https://example.org/a", **changes}


def _rail(result):
    return next(r for r in _case(result).rows if r["mode"] == "rail")


def _terminal(*statuses, services=()):
    """A terminal with these statements: (status, date of the document[, date it took effect])."""
    rows = [{"kind": "status", "status": s, "observed_on": seen, "effective_date": (since or [None])[0], "document_url": "https://example.org/p"}
            for s, seen, *since in statuses]
    return Terminal("GCT-1", "T", "T", "Gujarat", *evidence.terminal_status(rows), tuple(services))


def test_evidence_decides_what_is_documented(monkeypatch):
    proposed = _terminal(("proposed", "2023-03-24"))
    row = _rail(_run(monkeypatch, proposed))
    assert row["eligible"] and row["evidence"] == "verify_service" and "listed as proposed on 2023-03-24" in row["evidence_note"]
    row = _rail(_run(monkeypatch, proposed, evidence_policy="documented"))
    assert row["exclusion_codes"] == ["evidence_gap"]
    opened = _terminal(("commissioned", "2026-07-23"), services=[_service()])
    assert _rail(_run(monkeypatch, opened, evidence_policy="documented"))["evidence"] == "documented"
    for change in ({"destination": None}, {"access": None}, {"direction": "unloading"}, {"cargo": "cement"}, {"valid_until": "2020-01-01"}):
        partial = _terminal(("commissioned", "2026-07-23"), services=[_service(**change)])
        assert _rail(_run(monkeypatch, partial, evidence_policy="documented"))["exclusion_codes"] == ["evidence_gap"], change
    for terminal in (_terminal(("commissioned", "2025-01-01"), ("closed", "2026-01-01"), services=[_service()]),
                     _terminal(("commissioned", "2026-01-01"), services=[_service(handled="no")]),
                     _terminal(("commissioned", "2026-01-01"), services=[_service(access="restricted")])):
        assert _rail(_run(monkeypatch, terminal))["exclusion_codes"] == ["terminal_not_usable"]


def test_the_newest_document_gives_the_status_of_a_terminal():
    def status(*rows):
        return _terminal(*rows).status, _terminal(*rows).status_note
    assert status() == ("unknown", "")
    assert status(("proposed", "2023-03-23"), ("commissioned", "2026-07-23")) == ("commissioned", "listed as commissioned on 2026-07-23")
    # The date it opened is older than the document that says so, and is what the reader is told.
    assert status(("approved", "2025-01-01"), ("commissioned", "2026-07-23", "2023-01-31")) == ("commissioned", "commissioned on 2023-01-31")
    # A later list that does not name it says nothing new, but it is worth knowing.
    assert status(("proposed", "2023-03-23"), ("unknown", "2026-07-23")) == (
        "proposed", "listed as proposed on 2023-03-23 and not named in a list of open terminals of 2026-07-23")
    unclear = _terminal(("commissioned", "2026-01-01"), ("closed", "2026-01-01"), services=[_service()])
    assert unclear.status == "contradictory"
    assert unclear.serves("container", "Dahej Port", date(2026, 12, 30)) == (
        "gap", "public documents of the same date disagree on whether the terminal is open")


def test_what_you_confirmed_is_shown_but_is_not_public_evidence(monkeypatch):
    mine = [{"port_code": "Dahej", "mode": "rail", "confirmed_on": "2026-12-20", "note": "Called the terminal"}]
    row = _rail(_run(monkeypatch, None, confirmed_services=mine))
    assert row["your_confirmation"]["confirmed_on"] == "2026-12-20" and row["evidence"] == "verify_service"
    assert _rail(_run(monkeypatch, None, confirmed_services=mine, evidence_policy="documented"))["exclusion_codes"] == ["evidence_gap"]


def test_the_page_lists_what_you_confirmed_as_your_own_information(store):
    from server.services.planning.brief import plain

    mine = [{"port_code": "PRT-013", "mode": "rail", "confirmed_on": "2026-12-20", "note": "Called the terminal"},
            {"port_code": "PRT-001", "mode": "rail", "confirmed_on": "2026-12-21", "note": "Another port"}]
    said, without = (plain(compare_freight({**INDORE, "tonnes_per_month": 1_250_000, "scenarios": [], "confirmed_services": given}, store), width=400) for given in (mine, []))
    name = freight.ports()["PRT-013"].name
    assert "should quote for 1,250,000 t a month" in said
    assert "; you confirmed it on 2026-12-20" in said.split("What the price is made of")[0]                    # beside the service in the shortlist
    listed = said.split("Services you confirmed yourself")[1].split("Left out today")[0]
    assert f"{name} by rail" in listed and "Called the terminal" in listed and "PRT-001 by rail, not compared here" in listed
    assert "not a public source" in listed and "confirmed" not in without


def test_your_own_truck_leg_is_not_ascribed_to_the_listed_terminal(store):
    """Who gives a distance of their own has another terminal in mind, perhaps: its name, distance and papers stay out."""
    from server.services.planning.brief import plain

    own = {"feeder_policy": "user_distance", "feeder_km": 12.0, "feeder_note": "Weighbridge survey, 2026-12-01"}
    result = compare_freight({**INDORE, "baseline": own, "scenarios": []}, store)
    rail = next(r for r in _case(result).rows if r["row_id"] == "PRT-013:rail")
    assert (rail["access_point"], rail["access_priced_km"], rail["evidence"]) == (None, 12.0, "verify_service")
    assert "the distance is yours" in rail["evidence_note"]
    said, listed = plain(result, width=400), freight.resolve_origin(store, freight.validated(freight.FreightPlanRequest, INDORE).origin)[0].terminal_name
    assert _best(result)["mode"] == "rail" and "the truck leg is priced over your 12.0 km" in said
    assert listed not in said and "357.9" not in said
    assert [w.message for w in result.warnings if w.code == "verify_rail_service"] == ["Rail is priced with your own truck leg of 12 km."]
    assert "terminal_beyond_cap" not in {w.code for w in result.warnings}


def test_what_the_truck_leg_is_said_to_be(indore, store):
    """A DFC station's distance is a straight line, and hours by rail leave the truck out."""
    from server.services.planning.brief import _truck_leg

    dfc = next(r for c in (indore, compare_freight({**INDORE, "origin": {"type": "district", "state": "Gujarat", "district": "Ahmedabad"}, "scenarios": []}, store))
               for r in _case(c).rows if r["mode"] == "dfc" and r["access_rule"] == "station_straight_line_x1.4")
    assert dfc["access_priced_km"] == pytest.approx(1.4 * dfc["access_listed_km"], abs=0.1)
    assert _truck_leg(dfc) == f"{dfc['access_point']} is {dfc['access_listed_km']:.1f} km away in a straight line, and {dfc['access_priced_km']:.1f} km are priced"
    rail = next(r for r in _case(indore).rows if r["row_id"] == "PRT-016:rail")
    assert _truck_leg(rail) == f"the truck leg to {rail['access_point']} is 357.9 km by road, and only 100.0 km are priced"
    full = next(r for r in _case(indore, "full_listed_leg").rows if r["row_id"] == "PRT-016:rail")
    assert full["access_priced_km"] == 357.9 and full["transit_hours"] == rail["transit_hours"]
    assert "Hours by rail and DFC count the train and its terminals, not the truck to the terminal." in indore.metadata.limitations


def test_an_estimated_dfc_price_is_not_documented(monkeypatch):
    guess = _origin(dfc_station_km=None, dfc_station_name=None)
    row = next(r for r in _case(_run(monkeypatch, None, guess, evidence_policy="documented")).rows if r["mode"] == "dfc")
    assert row["exclusion_codes"] == ["dfc_estimated"]


# --- F06-F07: reversals, ties and shortlists ---------------------------------------------------------------------------


def test_the_bhopal_reversal(store):
    result = compare_freight({
        "origin": {"type": "district", "state": "Madhya Pradesh", "district": "Bhopal"}, "tonnes_per_month": 100, "port_codes": ["Dahej"],
        "scenarios": [{"case_id": "full", "feeder_policy": "listed_distance"}]}, store)
    rail = next(r for r in _case(result).rows if r["mode"] == "rail")
    assert _best(result)["mode"] == "rail" and rail["cost_inr_per_tonne"] == pytest.approx(2348.2, abs=0.1)
    assert _best(result, "full")["mode"] == "road" and _best(result, "full")["cost_inr_per_tonne"] == pytest.approx(2756.0, abs=0.1)
    assert rail["equal_cost_access_km"] == pytest.approx(197.1, abs=0.1)


def test_equal_cost_distance_says_when_there_is_none(monkeypatch):
    zero = {"custom_parameters": {"rail_first_mile_rate": 0}, "rate_note": "Free collection assumed 2026-12-01"}
    row = _rail(_run(monkeypatch, None, baseline=zero))
    assert row["equal_cost_access_km"] is None and "zero" in row["equal_cost_note"]
    row = _rail(_run(monkeypatch, None, modes=["rail"]))
    assert row["equal_cost_access_km"] is None and "no other usable mode" in row["equal_cost_note"]
    dear = {"custom_parameters": {"rail_handling_and_siding": 90000}, "rate_note": "Extreme case, 2026-12-01"}
    assert "even without a truck leg" in _rail(_run(monkeypatch, None, baseline=dear))["equal_cost_note"]


def test_the_shortlist_lists_distinct_ports_and_never_pads(store):
    two_modes = compare_freight({**INDORE, "scenarios": [
        {"case_id": "one_port", "exclude_port_codes": ["PRT-003", "PRT-013", "PRT-015"]},
        {"case_id": "nothing", "exclude_port_codes": ["PRT-003", "PRT-013", "PRT-015", "PRT-016"]},
        {"case_id": "too_fast", "max_transit_hours": 0.5}]}, store)
    short = _case(two_modes).totals["shortlist"]
    assert len({s["port_code"] for s in short}) == len(short) == 4
    assert [s["port_code"] for s in _case(two_modes, "one_port").totals["shortlist"]] == ["PRT-016"]
    assert _case(two_modes, "one_port").totals["next_best"] is None
    empty = _case(two_modes, "nothing")
    assert empty.status == "complete" and empty.totals["shortlist"] == [] and len(empty.exclusions) == 12
    assert empty.totals["against_baseline"]["cost_inr_per_tonne"] == {"absolute": None, "percent": None}
    assert {c for e in _case(two_modes, "too_fast").exclusions for c in e["codes"]} >= {"over_time_limit"}
    assert {"nothing_eligible"} <= {w.code for w in two_modes.warnings}


def test_equal_costs_keep_a_fixed_order(monkeypatch):
    result = _run(monkeypatch, None, port_codes=["PRT-016", "PRT-015", "PRT-014"], modes=["road"])
    short = _case(result).totals["shortlist"]
    assert [s["port_code"] for s in short] == ["PRT-014", "PRT-015", "PRT-016"]
    assert _case(result).totals["next_best"]["tied"] and _case(result).totals["next_best"]["within_5_percent"]
    again = _run(monkeypatch, None, port_codes=["PRT-014", "PRT-016", "PRT-015"], modes=["road"])
    assert [s["port_code"] for s in _case(again).totals["shortlist"]] == [s["port_code"] for s in short]


def test_near_ties_say_the_gap(store, monkeypatch):
    """Pilot case P10: with the whole truck leg, road and rail from Hyderabad to Krishnapatnam differ by ten paise a tonne."""
    result = compare_freight({
        "origin": {"type": "district", "state": "Telangana", "district": "Hyderabad"}, "tonnes_per_month": 100, "port_codes": ["Krishnapatnam"],
        "scenarios": [{"case_id": "full", "feeder_policy": "listed_distance"}]}, store)
    gaps = {r["mode"]: r["gap_in_port_inr_per_tonne"] for r in _case(result, "full").rows if r["eligible"]}
    assert gaps["road"] == gaps["rail"] == pytest.approx(0.0956, abs=0.0001)
    assert [(w.case_id, w.message) for w in result.warnings if w.code == "near_tie"] == [("full", "At Krishnapatnam Port, rail and road cost ₹0.10/t apart.")]
    # The same words for a smaller gap and for none, whatever the three modes cost.
    for prices, said in (((100.0, 100.004, 250.0), ["At X, road and rail cost less than ₹0.01/t apart."]), ((100.0, 100.0, 100.5), ["At X, rail and road cost exactly the same.", "At X, road and DFC cost ₹0.50/t apart."]),
                         ((100.0, 101.0, 102.0), []), ((100.0, None, 100.2), ["At X, road and DFC cost ₹0.20/t apart."])):
        rows = [{"port_code": "X", "port_name": "X", "mode": m, "eligible": c is not None, "cost_inr_per_tonne": c, "transit_hours": 1.0, "near_tie_in_port": False, "access_priced_km": 0.0}
                for m, c in zip(("road", "rail", "dfc"), prices)]
        freight._rank(rows, "generalised_cost", 1.0)
        assert freight._near_ties(rows) == said, prices


def test_the_time_objective_orders_by_hours(store):
    result = compare_freight({**INDORE, "scenarios": [], "objective": "transit_time"}, store)
    hours = [s["transit_hours"] for s in _case(result).totals["shortlist"]]
    assert hours == sorted(hours) and {s["mode"] for s in _case(result).totals["shortlist"]} == {"road"}
    near = _case(result).totals["next_best"]
    assert near["charge_that_erases_the_lead_inr_per_tonne"] is None and near["hours_gap_percent"] == pytest.approx(100 * (hours[1] / hours[0] - 1))
    assert near["within_5_percent"] == (near["hours_gap_percent"] <= 5)
    # The price does not decide this order, so no sentence may say that a quote would turn it.
    from server.services.planning.brief import plain
    assert "reverses the order" not in plain(result) and "change in a quote" not in plain(result)
    assert "reverses the order" in plain(compare_freight({**INDORE, "scenarios": []}, store))


def test_a_published_default_outside_the_selection_is_still_shown(store):
    result = compare_freight({**INDORE, "scenarios": [], "port_codes": ["PRT-003"]}, store)
    assert _case(result).totals["published_default_port"]["in_selection"] is False
    assert _case(result).totals["fastest_road_port"]["port_code"] == "PRT-003"


def test_a_cancelled_comparison_returns_nothing(store):
    progress = Progress()
    progress.cancel()
    with pytest.raises(StudyCancelled):
        compare_freight(INDORE, store, progress)


def test_the_published_defaults_are_untouched():
    assert core.MAX_TERMINAL_KM == 100.0 and core.FreightCostParameters().road_linehaul_rate == 3.30
