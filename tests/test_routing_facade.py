"""Bounded shared facade tests; synthetic helper reused, no source generation."""
import json
import os
import subprocess
import sys
from unittest.mock import patch

import numpy as np
import pytest
from pydantic import ValidationError

from server.config import settings
from server.models.phase1 import CoordinateLocation, HighwayRoutePlanRequest, VehicleType
from server.services import routing_facade as facade
from server.services.routing_service import RoutingService, estimate_tolls
from tests.routing_helpers import graph, location, toll_rate


@pytest.fixture
def synthetic(tmp_path):
    service = RoutingService()
    base = np.array(service.to_proj.transform(78, 22))
    xy = [base, base + (1000, 40), base + (2000, 0), base + (3000, 80), base + (4000, 0)]
    store = graph(xy, [(i, i + 1) for i in range(4)])
    store.data_dir = tmp_path
    points = [location(service, p) for p in (xy[0], xy[-1])]
    refs = [CoordinateLocation(latitude=p.latitude, longitude=p.longitude) for p in points]
    return store, refs


def rich(refs, **kwargs):
    return HighwayRoutePlanRequest(origin=refs[0], destination=refs[1], **kwargs)


def test_exactly_one_engine(synthetic):
    store, refs = synthetic
    original = RoutingService.calculate_highway_route
    calls = []

    def spy(self, *args, **kwargs):
        calls.append(kwargs)
        return original(self, *args, **kwargs)

    with patch.object(RoutingService, "calculate_highway_route", spy):
        facade.plan_highway_route(rich(refs), store)
    assert len(calls) == 1
    assert calls[0]["store"] is store
    assert calls[0]["geometry_detail"] == "none"


@pytest.mark.parametrize("detail,include", [("none", True), ("full", False),
                                           ("simplified", False), ("full", True), ("simplified", True)])
def test_geometry(synthetic, detail, include):
    store, refs = synthetic
    result = facade.plan_highway_route(rich(refs, geometry_detail=detail,
                                             include_route_geometry=include), store)
    assert (result.route_geometry is not None) == (include and detail != "none")
    assert result.route_quality.geometry_simplified == (include and detail == "simplified")
    if result.route_geometry:
        assert result.route_geometry["coordinates"][0] == [round(refs[0].longitude, 5), round(refs[0].latitude, 5)]


def test_vehicle_distance_time_and_rates(synthetic):
    store, refs = synthetic
    service = RoutingService()
    base = np.array(service.to_proj.transform(78, 22))
    # Long enough to distinguish every class after canonical 2dp time rounding.
    longer = graph([base, base + (65000, 0)], [(0, 1)])
    longer.data_dir = store.data_dir
    refs = [CoordinateLocation(latitude=p.latitude, longitude=p.longitude)
            for p in (location(service, base), location(service, base + (65000, 0)))]
    store = longer
    results = [facade.plan_highway_route(rich(refs, vehicle_type=v), store) for v in VehicleType]
    assert len({r.distance_km for r in results}) == 1
    assert all(a.drive_time_hours < b.drive_time_hours for a, b in zip(results, results[1:]))


def test_display_simplification_actual_vertices(synthetic):
    store, refs = synthetic
    full = facade.plan_highway_route(rich(refs, geometry_detail="full"), store)
    simplified = facade.plan_highway_route(rich(refs, geometry_detail="simplified"), store)
    assert len(full.route_geometry["coordinates"]) > len(simplified.route_geometry["coordinates"])
    assert full.distance_km == simplified.distance_km
    assert simplified.route_quality.geometry_tolerance_m == 50
    assert full.route_quality.geometry_tolerance_m is None


@pytest.mark.parametrize("distance,count", [(0, 0), (39, 0), (40, 1), (65, 1), (130, 2)])
@pytest.mark.parametrize("vehicle,rate", [(v.value, toll_rate(v)) for v in VehicleType])
def test_toll_thresholds_and_rates(distance, count, vehicle, rate):
    estimate = estimate_tolls(float(distance), vehicle)
    assert (estimate.plaza_count, estimate.cost_inr) == (count, count * rate)
    assert "not official" in estimate.method and "not route-plaza intersection" in estimate.method


@pytest.mark.parametrize("vehicle", list(VehicleType))
def test_result_carries_the_toll_estimate_of_its_distance_and_vehicle(synthetic, vehicle):
    store, _ = synthetic
    service = RoutingService()
    base = np.array(service.to_proj.transform(78, 22))
    longer = graph([base, base + (130000, 0)], [(0, 1)])
    longer.data_dir = store.data_dir
    refs = [CoordinateLocation(latitude=p.latitude, longitude=p.longitude)
            for p in (location(service, base), location(service, base + (130000, 0)))]
    result = facade.plan_highway_route(rich(refs, vehicle_type=vehicle), longer)
    assert result.toll_estimate.plaza_count == 2
    assert result.toll_estimate == estimate_tolls(result.distance_km, vehicle)


def test_zero_and_same_snap_warnings(synthetic):
    store, refs = synthetic
    zero = facade.plan_highway_route(rich([refs[0], refs[0]]), store)
    assert zero.distance_km == zero.drive_time_hours == zero.toll_estimate.cost_inr == 0
    assert any("Zero movement" in w for w in zero.route_quality.warnings)
    nearby = refs[0].model_copy(update={"latitude": refs[0].latitude + .00001})
    result = facade.plan_highway_route(rich([refs[0], nearby]), store)
    assert result.route_quality.quality == "low_confidence"
    assert any("same snap node" in w for w in result.route_quality.warnings)


def test_actual_roots_and_refresh(synthetic, tmp_path, monkeypatch):
    store, refs = synthetic
    root_a, root_b = tmp_path / "a", tmp_path / "b"
    for root, version in [(root_a, "A"), (root_b, "B")]:
        root.mkdir()
        (root / "version_manifest.json").write_text(json.dumps({"data_version": version}))
    monkeypatch.setattr(settings, "DATA_PATH", tmp_path / "wrong")
    for root, version in [(root_a, "A"), (root_b, "B"), (root_a, "A")]:
        store.data_dir = root
        result = facade.plan_highway_route(rich(refs), store)
        assert result.metadata.data_version == version
        assert facade.metadata_for_store(store).data_version == version
    (root_a / "version_manifest.json").write_text('{"data_version": 17}')
    assert facade.metadata_for_store(store).data_version == "A"
    facade.clear_routing_facade_cache()
    metadata = facade.metadata_for_store(store)
    assert metadata.data_version == "unknown"
    assert any("unavailable or invalid" in line for line in metadata.limitations)


def test_no_explicit_store_creation_or_error_reclassification(synthetic):
    store, refs = synthetic
    with patch.object(facade, "get_data_store", side_effect=AssertionError("not lazy")):
        facade.metadata_for_store(store)
        facade.plan_highway_route(rich(refs), store)
    with patch.object(RoutingService, "calculate_highway_route", side_effect=ValueError("invalid location")):
        with pytest.raises(ValueError, match="invalid location"):
            facade.plan_highway_route(rich(refs), store)


@pytest.mark.parametrize("field,value", [("vehicle_type", "NOT_A_VEHICLE"),
                                         ("include_route_geometry", 1),
                                         ("geometry_detail", "unknown")])
def test_mutated_typed_request_rejected_before_loading(synthetic, field, value):
    _, refs = synthetic
    request = rich(refs)
    setattr(request, field, value)
    with patch.object(facade, "get_data_store", side_effect=AssertionError("data loaded")), \
            patch.object(RoutingService, "calculate_highway_route") as engine:
        with pytest.raises(ValidationError):
            facade.plan_highway_route(request)
    engine.assert_not_called()


@pytest.mark.parametrize("transport", ["typed", "mapping"])
@pytest.mark.parametrize("reference,field,value", [
    (dict(type="coordinate", latitude=22, longitude=78), "latitude", True),
    (dict(type="coordinate", latitude=22, longitude=78), "longitude", "78"),
    (dict(type="district", district_code=521), "district_code", True),
    (dict(type="district", district_code=521), "district_code", 521.0),
    (dict(type="hub", hub_type="port", name="JNPT"), "hub_type", "unknown"),
])
def test_mutated_nested_reference_rejected_before_loading(synthetic, reference, field, value, transport):
    _, refs = synthetic
    request = HighwayRoutePlanRequest(origin=reference, destination=refs[1])
    setattr(request.origin, field, value)
    if transport == "mapping":
        request = {"origin": request.origin, "destination": request.destination}
    with patch.object(facade, "get_data_store", side_effect=AssertionError("data loaded")), \
            patch.object(RoutingService, "calculate_highway_route") as engine:
        with pytest.raises(ValidationError):
            facade.plan_highway_route(request)
    engine.assert_not_called()


def test_import_is_data_lazy():
    code = '''import sys
from unittest.mock import patch
import server.dependencies as deps
with patch.object(deps.DataStore, "get_instance", side_effect=AssertionError("data loaded")), patch.object(deps.DataStore, "__init__", side_effect=AssertionError("store created")):
 import server.services.routing_facade
assert "matplotlib.pyplot" not in sys.modules
'''
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    completed = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr


def test_root_scoped_collaborators_and_cache_bound(synthetic, tmp_path):
    store, refs = synthetic
    facade.clear_routing_facade_cache()
    for number in range(10):
        store.data_dir = tmp_path / str(number)
        facade.metadata_for_store(store)
        service = facade._service_for_store(store)
        assert service.resolver.data_dir == store.data_dir.resolve()
        assert service.metadata_service.manifest_path == store.data_dir.resolve() / "version_manifest.json"
    assert facade._service_for_root.cache_info().currsize == 8
    facade.plan_highway_route(rich(refs), store)


def test_raw_fixture_compatibility_and_graph_revalidation(synthetic):
    from server.services.exceptions import DataIntegrityError

    store, refs = synthetic
    del store.data_dir
    assert facade._service_for_store(store).resolver.data_dir == settings.DATA_PATH.resolve()
    facade.plan_highway_route(rich(refs), store)
    store.nh_distance_graph.data[0] = float("nan")
    with pytest.raises(DataIntegrityError):
        facade.plan_highway_route(rich(refs), store)


def test_engine_model_validation_is_data_integrity(synthetic):
    from server.models.phase1 import RoutePoint
    from server.services.error_contract import route_error_contract
    from server.services.exceptions import DataIntegrityError

    store, refs = synthetic

    def invalid_calculation(*args, **kwargs):
        return RoutePoint(latitude=999, longitude=0)

    with patch.object(RoutingService, "calculate_highway_route", side_effect=invalid_calculation):
        with pytest.raises(DataIntegrityError) as caught:
            facade.plan_highway_route(rich(refs), store)
    assert route_error_contract(caught.value)["status"] == 503


def test_stored_invalid_station_code_is_data_integrity(synthetic):
    import pandas as pd

    from server.services.exceptions import DataIntegrityError

    store, refs = synthetic
    store.rail_stations_df = pd.DataFrame([dict(
        station_name="Synthetic validation station", station_code="TEST_BAD_CODE", district_code=0,
        latitude=refs[0].latitude, longitude=refs[0].longitude)])
    request = HighwayRoutePlanRequest(
        origin=dict(type="hub", hub_type="rail_station", code="TEST_BAD_CODE"), destination=refs[1])
    with pytest.raises(DataIntegrityError):
        facade.plan_highway_route(request, store)


def test_committed_corridor_metadata():
    from server.dependencies import get_data_store

    store = get_data_store()
    request = HighwayRoutePlanRequest.model_validate(dict(
        origin=dict(type="district", district_code=521),
        destination=dict(type="hub", hub_type="port", name="JNPT")))
    result = facade.plan_highway_route(request, store)
    assert result.route_geometry is None
    assert result.metadata.data_version == facade.metadata_for_store(store).data_version
    assert result.metadata.road_network_vintage is not None


def test_toll_rates_rise_strictly_with_vehicle_class():
    from server.models.phase1 import VehicleType
    from server.services.routing_service import TOLL_RATE_PER_PLAZA_INR
    order = [VehicleType.LMV, VehicleType.LCV, VehicleType.TRUCK_2AXLE, VehicleType.MAV_20T, VehicleType.OVERSIZED_7AXLE]
    rates = [TOLL_RATE_PER_PLAZA_INR[v.value] for v in order]
    assert set(TOLL_RATE_PER_PLAZA_INR) == {v.value for v in VehicleType}
    assert rates == sorted(rates) and len(set(rates)) == len(rates)
