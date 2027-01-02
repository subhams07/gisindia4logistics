"""One name, one place: names that two districts share, codes that look like names, and words inside other words."""
from __future__ import annotations

import pytest

import gisindia4logistics as gis
from scripts.clean.terminal_register import read_register
from server.dependencies import DataStore
from server.models.phase1 import CoordinateLocation, DistrictLocation, HubLocation, PlaceLocation
from server.services import logistics_insights as insights
from server.services.districts import get_district_scorecard, query_villages
from server.services.error_contract import route_error_contract
from server.services.exceptions import AmbiguousLocationError, InvalidLocationError, LocationNotFoundError, NotFoundError
from server.services.freight import resolve_port_capacity_aliases
from server.services.location_resolver import LocationResolver


@pytest.fixture(scope="module")
def store():
    return DataStore.get_instance()


@pytest.fixture(scope="module")
def resolve(store):
    resolver = LocationResolver()
    return lambda location: resolver.resolve(location, store)


# The name of one district today, and until a few years ago of another.
SHARED = {"Aurangabad": {"Bihar": "aurangabad", "Maharashtra": "chhatrapati sambhaji nagar"}, "Bijapur": {"Chhattisgarh": "bijapur", "Karnataka": "vijayapura"},
          "Raigarh": {"Chhattisgarh": "raigarh", "Maharashtra": "raigad"}, "North": {"Delhi": "north", "Sikkim": "mangan"}, "South": {"Delhi": "south", "Sikkim": "namchi"},
          "East": {"Delhi": "east", "Sikkim": "gangtok"}, "West": {"Delhi": "west", "Sikkim": "gyalshing"}, "South District": {"Delhi": "south", "Sikkim": "namchi"}}


@pytest.mark.parametrize("name", SHARED)
def test_a_name_of_two_districts_needs_its_state_everywhere(store, resolve, name):
    def freight(state):
        return gis.calculate_freight_cost(origin_district=name, origin_state=state)["origin_district"]
    asked = {"resolver": lambda state: resolve(DistrictLocation(district=name, state=state)).canonical_name, "freight": freight,
             "scorecard": lambda state: get_district_scorecard(name, store, state)["district"], "insights": lambda state: insights.canonical_district(store, name, state)[0]}
    for who, answer in asked.items():
        with pytest.raises(AmbiguousLocationError) as refused:
            answer(None)
        assert {c["state"] for c in refused.value.candidates} == set(SHARED[name]), who
        for state, district in SHARED[name].items():
            assert answer(state).casefold() == district, (who, state)


def test_no_other_name_is_shared(store):
    """A new alias or a renamed district may add one. It belongs in SHARED then, and people have to give the state."""
    found = set()
    for name in {str(d) for d in store.districts_df["district"]}:
        try:
            insights.refuse_shared_name(store, name)
        except AmbiguousLocationError:
            found.add(name.casefold())
    assert found == {n.casefold() for n in SHARED if not n.endswith(" District")}


@pytest.mark.parametrize("part, whole", [("Patna", "Krishnapatnam"), ("Krishna", "Krishnapatnam"), ("Baran", "Chidambaranar"), ("Zira", "Hazira"), ("  ", "")])
def test_a_part_of_a_word_is_not_a_port(store, part, whole):
    for answer in (lambda name: insights.resolve_commercial_port(store, name)[1],
                   lambda name: gis.calculate_freight_cost(origin_district="Indore", target_port=name)["target_port"]):
        with pytest.raises((LocationNotFoundError, ValueError)):
            answer(part)
        assert not whole or whole in answer(whole)


@pytest.mark.parametrize("name, port", [("Chennai", "Chennai Port"), ("Madras", "Chennai Port"), ("Vizag", "Visakhapatnam Port"), ("Mangalore", "New Mangalore Port"),
                                        ("Kolkata", "Kolkata Port (Syama Prasad Mookerjee Port) incl. Haldia Dock Complex"), ("INMAA", "Chennai Port"),
                                        ("Port of Mundra", "Mundra Port"), ("JNPT", "Jawaharlal Nehru Port (JNPT/Navi Mumbai)")])
def test_a_port_has_the_same_names_everywhere(store, resolve, name, port):
    """A route once refused "Chennai" and "Vizag" as a port, which every other question took."""
    assert resolve(HubLocation(hub_type="port", **({"code": name} if name == "INMAA" else {"name": name}))).canonical_name == port
    assert insights.resolve_commercial_port(store, name)[1] == port and resolve_port_capacity_aliases({name: 1}) == {port: 1}
    assert gis.calculate_freight_cost(origin_district="Indore", target_port=name)["target_port"] == port


def test_a_logistics_park_is_found_by_whole_words(store):
    def found(name):
        return insights.facility_catchment(store, name, 4.0, "mmlp")["facility"]
    assert found("Nagpur") == found("sindi") == found("MMLP Nagpur (Sindi)") == "MMLP Nagpur (Sindi)"
    for name in ("Hapa", "Indi", "Nag", "a", "MMLP"):             # inside "Visakhapatnam", "Sindi", "Nagpur"; in nearly all; in all
        with pytest.raises(LocationNotFoundError):
            found(name)


def test_a_code_does_not_win_over_places_of_that_name(resolve):
    """MORA is the code of Moraiya station, and the name of several villages and of a station elsewhere."""
    for query, state in (("Mora", None), ("Mora", "Gujarat"), ("Sape", "Maharashtra")):
        with pytest.raises(AmbiguousLocationError) as refused:
            resolve(PlaceLocation(query=query, state=state))
        assert len(refused.value.candidates) > 1
    for code, name in (("INNSA", "Jawaharlal Nehru Port"), ("BRC", "Vadodara Junction"), ("NDLS", "New Delhi")):
        assert resolve(PlaceLocation(query=code)).canonical_name.startswith(name)


def test_a_terminal_without_a_coordinate_says_so(store, resolve):
    pending = [t["facility_id"] for t in read_register(store.data_dir)[0] if not t["latitude"]]
    assert pending
    for code in pending:
        for where in (PlaceLocation(query=code), HubLocation(hub_type="freight_terminal", code=code)):
            with pytest.raises(LocationNotFoundError, match="no public document gives its coordinate"):
                resolve(where)
    found = insights.search_places(store, pending[0])
    assert found["results"][0]["code"] == pending[0] and "latitude" not in found["results"][0] and insights.NO_POINT in found["notes"]
    with pytest.raises(LocationNotFoundError, match="not found"):
        resolve(HubLocation(hub_type="freight_terminal", code="GCT-9999"))


def test_a_point_without_a_label_is_named_by_its_coordinates(resolve):
    for label in (None, "", "  "):
        assert resolve(CoordinateLocation(latitude=18.95, longitude=72.95, label=label)).canonical_name == "Coord (18.9500, 72.9500)"


@pytest.mark.parametrize("point, state, wrong", [
    ((19.0, 72.85), None, None), ((19.0, 72.85), "Maharashtra", None), ((19.0, 72.85), "Gujarat", "not in the state"), ((72.85, 19.0), None, "swapped"),
    ((18.9, 72.75), "Maharashtra", None),                                              # off the coast, where a port may be built
    ((10.0, 90.0), None, "not in India"), ((31.55, 74.34), None, "not in India"), ((23.81, 90.41), None, "not in India"), ((27.72, 85.32), None, "not in India"),
    ((6.93, 79.85), None, "not in India"), ((51.5, -0.1), None, "not in India"), ((0.0, 0.0), None, "not in India"),
    ((35.92, 74.31), "Ladakh", None), ((35.2, 79.3), "Ladakh", None), ((34.37, 73.47), "Jammu and Kashmir", None),       # the map of the Survey of India
    ((28.2, 95.9), "Arunachal Pradesh", None), ((6.76, 93.83), "Andaman and Nicobar Islands", None), ((8.28, 73.05), "Lakshadweep", None)])
def test_where_a_typed_point_is(store, point, state, wrong):
    found = insights.misplaced(store, *point, state)
    assert (wrong in found) if wrong else found is None, found


# A sub-district of one state, and a station of another or of another district. "Bandra" once meant the one in Bihar.
@pytest.mark.parametrize("name, state, kinds", [("Bandra", None, {"Bihar", "Maharashtra"}), ("Dwarka", None, {"Delhi", "Gujarat"}), ("Manali", None, {"Himachal Pradesh", "Tamil Nadu"}),
                                                ("Songadh", "Gujarat", {"Gujarat"})])
def test_a_sub_district_does_not_hide_a_town_elsewhere(resolve, name, state, kinds):
    with pytest.raises(AmbiguousLocationError) as refused:
        resolve(PlaceLocation(query=name, state=state))
    found = refused.value.candidates
    assert {c["state"] for c in found} == kinds and {"sub_district", "rail_station"} <= {c["type"] for c in found}
    assert all(c["latitude"] and c["longitude"] for c in found)                         # each can be chosen by its point
    shown = route_error_contract(refused.value)["candidates"]
    assert [c["type"] for c in shown] == [c["type"] for c in found] and "latitude" in shown[0]


@pytest.mark.parametrize("name, state, answer", [("Bandra", "Maharashtra", "rail_station"), ("Manali", "Himachal Pradesh", "sub_district"),
                                                 ("Bhuj", None, "sub_district"), ("Pokaran", None, "sub_district"),        # the station is 29 to 33 km from the middle of its own large sub-district
                                                 ("Nagpur", None, "district")])                                         # the district, whatever smaller places have its name
def test_a_name_that_is_one_place_is_taken(resolve, name, state, answer):
    assert resolve(PlaceLocation(query=name, state=state)).source_dataset == f"place_search:{answer}"


def test_no_sub_district_hides_a_place_of_its_name(store):
    """All names at once: where a station or facility has the name of a sub-district and lies in another district, more than 25 km away,
    the search finds both, so that the resolver can refuse."""
    subs, places = insights._subdistrict_points(store), insights._facility_frame(store).dropna(subset=["latitude", "longitude"])
    pairs = subs.merge(places, on="name_norm", suffixes=("", "_other"))
    km = insights.geodesic_km(pairs["longitude"], pairs["latitude"], pairs["longitude_other"], pairs["latitude_other"])
    assert pairs[km > 25]["name_norm"].nunique() > 150
    for name in ("loni", "badlapur", "tala", "belur", "palam"):
        found = [r["type"] for r in insights.search_places(store, name, limit=50, with_match=True)["results"] if r["exact"]]
        assert {"sub_district", "rail_station"} <= set(found), name


@pytest.mark.parametrize("asked, lgd", [("Pune District", "PUNE"), ("district Pune", "PUNE"), ("Bengaluru Urban", "Bengaluru (Urban)"), ("Ri Bhoi", "RI-BHOI"), ("Janjgir Champa", "JANJGIR - CHAMPA"),
                                        ("YSR", "Y.S.R."), ("Lahul and Spiti", "LAHUL & SPITI"), ("Gurgaon District", "GURUGRAM"), ("Bengaluru Urban District", "Bengaluru (Urban)")])
def test_punctuation_and_the_word_district_make_no_difference(store, resolve, asked, lgd):
    name, state = insights.canonical_district(store, asked)
    assert name == lgd and state
    assert resolve(DistrictLocation(district=asked)).canonical_name.casefold() == lgd.casefold() == resolve(PlaceLocation(query=asked)).canonical_name.casefold()
    assert get_district_scorecard(asked, store)["district"] == lgd == gis.calculate_freight_cost(origin_district=asked)["origin_district"]
    assert query_villages(store, state, asked, limit=1)[0]["district"] == lgd


def test_no_two_districts_of_a_state_differ_in_punctuation_only(store):
    """Names are compared without it, so two such districts could not be told apart."""
    plain = store.districts_df.assign(plain=store.districts_df["district"].map(insights._plain))
    assert plain["plain"].str.len().min() > 2 and not plain.duplicated(["state", "plain"]).any()
    spelled = plain.groupby("plain")["district"].agg(lambda names: len({n.casefold() for n in names}))
    assert (spelled == 1).all()


@pytest.mark.parametrize("state, asked, district", [("Gujarat", "Kutch", "KACHCHH"), ("Haryana", "Gurgaon", "GURUGRAM"), ("Maharashtra", "Aurangabad", "CHHATRAPATI SAMBHAJI NAGAR"), ("Karnataka", "Belgaum", "Belagavi")])
def test_villages_are_found_by_a_common_or_former_district_name(store, state, asked, district):
    """This question once got an empty list, as if the district had no villages."""
    page = query_villages(store, state, asked, limit=3)
    assert len(page) == 3 and {v["district"] for v in page} == {district}


@pytest.mark.parametrize("state, asked", [("Gujarat", "Nosuchplace"), ("Gujarat", "Pune"), ("Uttar Pradesh", "Kanpur"), ("Haryana", "  ")])
def test_villages_of_a_district_that_is_not_there_are_an_error(store, state, asked):
    with pytest.raises(NotFoundError, match="KANPUR NAGAR" if asked == "Kanpur" else f"No district of {state}"):
        query_villages(store, state, asked)


@pytest.mark.parametrize("kind, asked, name", [("icd", "Tughlakabad ICD", "ICD Tughlakabad"), ("mmlp", "Nagpur MMLP", "MMLP Nagpur (Sindi)"), ("icp", "Petrapole", "Petrapole ICP"), ("icd", "Pune", "ICD Pune"),
                                               ("mmlp", "Visakhapatnam", "MMLP Visakhapatnam"), ("iw_terminal", "Haldia", "Haldia Multi-Modal Terminal"), ("fci_depot", "Whitefield", "FCI FSD Whitefield"),
                                               ("rail_station", "Pune", "Pune Junction (PUNE)")])
def test_every_kind_of_hub_is_found_by_words_of_its_name(resolve, kind, asked, name):
    """Only ports were. "Pune" is also the common name of its station, which once kept ICD Pune from being found."""
    assert resolve(HubLocation(hub_type=kind, name=asked)).canonical_name == name


@pytest.mark.parametrize("kind, asked, error, says", [
    ("icd", "Delhi", LocationNotFoundError, "Close to it: ICD Tughlakabad, ICD Patparganj"), ("icd", "Atlantis", LocationNotFoundError, "No facility of this kind has this name"),
    ("icd", "JNPT", InvalidLocationError, "category 'port'"), ("icd", "ICD", AmbiguousLocationError, "multiple"), ("icp", "Petra", LocationNotFoundError, "No facility")])
def test_a_hub_that_is_not_certain_is_refused(resolve, kind, asked, error, says):
    with pytest.raises(error, match=says) as refused:
        resolve(HubLocation(hub_type=kind, name=asked))
    assert len(getattr(refused.value, "candidates", [])) <= 10


@pytest.mark.parametrize("kind, asked, full, state", [
    ("rail_station", "Tonk", "Bhanwar Tonk", "Chhattisgarh"),
    ("rail_station", "Sirsi", "Sirsi Mukhdampur", "Uttar Pradesh"),
    ("freight_terminal", "Jaipur", "Jaipur Keonjhar Road", "Odisha"),
])
def test_a_unique_word_of_a_railway_name_can_be_another_town(resolve, kind, asked, full, state):
    with pytest.raises(LocationNotFoundError) as refused:
        resolve(HubLocation(hub_type=kind, name=asked))
    assert f"{full} ({state})" in str(refused.value)
    backwards = " ".join(reversed(full.split()))
    assert resolve(HubLocation(hub_type=kind, name=backwards)).state == state


@pytest.mark.parametrize("kind, asked, name", [
    ("rail_station", "Bhopal", "Bhopal Junction (BPL)"), ("rail_station", "Varanasi Jn", "Varanasi Junction Railway Station (BSB)"),
    ("rail_station", "New Delhi Railway Station", "New Delhi (NDLS)"), ("rail_station", "Nagpur Junction", "Nagpur Junction railway station (NGP)"),
    ("rail_station", "Akola", "Akola (AK)"), ("rail_station", "Akola Junction", "Akola Junction (AKLA)"),
    ("rail_station", "Srinagar Railway Station", "Srinagar Railway Station (SINA)"), ("freight_terminal", "Andal Junction", "Andal Jn")])
def test_junction_and_railway_station_are_not_part_of_the_name(resolve, kind, asked, name):
    assert resolve(HubLocation(hub_type=kind, name=asked)).canonical_name == name


@pytest.mark.parametrize("asked, codes", [("Srinagar", {"SNAR", "SINA"}), ("Shivpur", {"SVPO", "SOP"}), ("Khanapur", {"KNP", "KHNP"})])
def test_two_towns_of_one_station_name_are_refused_with_both(resolve, asked, codes):
    """"Srinagar" gave the station in Rajasthan, because the other one is written "Srinagar Railway Station"."""
    with pytest.raises(AmbiguousLocationError) as refused:
        resolve(HubLocation(hub_type="rail_station", name=asked))
    assert {c["code"] for c in refused.value.candidates} == codes


def test_no_station_is_out_of_reach_by_its_own_name(store, resolve):
    """Every name that one station alone has finds that station; the rest are refused, never answered with another one."""
    stations = store.rail_stations_df.sample(300, random_state=1)
    for row in stations.itertuples():
        try:
            found = resolve(HubLocation(hub_type="rail_station", name=row.station_name))
        except AmbiguousLocationError as error:
            assert row.station_code in {c["code"] for c in error.candidates} or len(error.candidates) == 10
        else:
            assert found.canonical_name == f"{row.station_name} ({row.station_code})"


def test_a_code_and_words_of_the_name_may_come_together(resolve):
    assert resolve(HubLocation(hub_type="port", name="Chennai", code="INMAA")).canonical_name == "Chennai Port"
    with pytest.raises(InvalidLocationError, match="conflict"):
        resolve(HubLocation(hub_type="port", name="Mumbai", code="INMAA"))
