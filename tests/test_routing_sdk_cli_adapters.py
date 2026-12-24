"""Public SDK/CLI routing and safe legacy bridge regressions."""
import json
import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from gisindia4logistics import cli, sdk
from server.models.phase1 import CoordinateLocation, DistrictLocation, HubLocation, VehicleType
from server.services import routing_facade as facade
from server.services.error_contract import route_error_contract
from server.services.exceptions import (
    AmbiguousError, AmbiguousLocationError, DataIntegrityError, DataUnavailableError, InvalidLocationError,
    InvalidRequestError, LocationNotFoundError, NotFoundError, RouteNotAvailableError,
)
from server.services.routing_service import RoutingService
from tests import test_routing_facade as facade_tests

synthetic = facade_tests.synthetic


def coords(ref):
    return (ref.latitude, ref.longitude)


@pytest.mark.parametrize('vehicle', [v.value for v in VehicleType])
@pytest.mark.parametrize('detail,include', [('none', True), ('full', True), ('simplified', True), ('full', False)])
def test_one_engine_and_geometry(synthetic, vehicle, detail, include):
    store, refs = synthetic
    original = RoutingService.calculate_highway_route
    calls = []
    def spy(self, **kwargs):
        calls.append(kwargs)
        return original(self, **kwargs)
    with patch.object(facade, 'get_data_store', return_value=store), patch.object(RoutingService, 'calculate_highway_route', spy):
        rich = sdk.plan_highway_route(refs[0], refs[1].model_dump(), vehicle, include_route_geometry=include, geometry_detail=detail)
        assert len(calls) == 1
        assert calls[0]['include_route_geometry'] is include
        pairs = sdk.plan_highway_route(coords(refs[0]), coords(refs[1]), vehicle, include_route_geometry=include, geometry_detail=detail)
        assert len(calls) == 2
    assert (rich['route_geometry'] is not None) == (include and detail != 'none')
    for result in (rich, pairs):
        result['metadata'].pop('generated_at_utc')
    assert pairs == rich  # (lat, lon) pairs are coordinate references
    json.dumps(rich, allow_nan=False)


@pytest.mark.parametrize('bad', ['string', 'bool', 'unknown', 'mutated', 'nested_mutated'])
def test_strict_before_store(bad):
    ref = CoordinateLocation(latitude=22, longitude=78)
    origin = ref.model_dump()
    if bad == 'string':
        origin['latitude'] = '22'
    if bad == 'bool':
        origin['latitude'] = True
    if bad == 'unknown':
        origin['extra'] = 0
    if bad == 'mutated':
        ref.latitude = '22'
        origin = ref
    if bad == 'nested_mutated':
        ref.latitude = True
        origin = {'type': 'coordinate', 'latitude': ref.latitude, 'longitude': 78}
    with patch.object(facade, 'get_data_store', side_effect=AssertionError('store acquired')):
        with pytest.raises(ValidationError):
            sdk.plan_highway_route(origin, {'type': 'coordinate', 'latitude': 22, 'longitude': 78})


@pytest.mark.parametrize('error', [InvalidRequestError, NotFoundError, AmbiguousError, DataUnavailableError])
@pytest.mark.parametrize('name,args,target', [
    ('get_district', ('Pune',), 'get_district_scorecard'),
    ('calculate_freight_cost', ('Pune',), 'simulate_freight_cost'),
    ('find_nearest', (22, 78), 'get_nearest_hubs'),
    ('simulate_port_catchment', (), 'simulate_port_gravity'),
])
def test_service_errors_reach_the_caller_unchanged(error, name, args, target):
    raised = error('what was wrong')
    with patch.object(sdk, 'get_data_store', return_value=object()), patch.object(sdk, target, side_effect=raised):
        with pytest.raises(error, match='what was wrong') as exc:
            getattr(sdk, name)(*args)
    assert exc.value is raised


def test_sdk_does_not_load_the_rest_routes():
    code = 'import sys, gisindia4logistics.sdk; assert not [m for m in sys.modules if m.startswith("server.routers")]'
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('field', ['distance_km', 'latitude'])
def test_nearest_calculated_nonfinite(field):
    with patch.object(sdk, 'get_data_store', return_value=object()), patch.object(sdk, 'get_nearest_hubs', return_value={'ports': [{field: float('nan')}]}):
        with pytest.raises(ValueError):
            sdk.find_nearest(22, 78)


def test_committed_nearest_strict_json():
    json.dumps(sdk.find_nearest(28.6139, 77.2090, 2), allow_nan=False)


@pytest.mark.parametrize('error,code', [
    (RouteNotAvailableError('C:/private'), 2), (DataIntegrityError('C:/private'), 1),
    (ValueError('C:/private'), 1), (RuntimeError('C:/private'), 1),
    (InvalidLocationError('C:/private'), 2), (LocationNotFoundError('C:/private'), 2),
    (AmbiguousLocationError('C:/private'), 2),
    (ValidationError.from_exception_data('C:/private', []), 2),
])
@pytest.mark.parametrize('command', ['route', 'cost', 'district'])
def test_cli_error_matrix(monkeypatch, capsys, error, code, command):
    target, args = {
        'route': ('plan_highway_route', ['--origin', '22,78', '--dest', '{"type":"hub","hub_type":"port","name":"JNPT"}']),
        'cost': ('calculate_freight_cost', ['--origin', 'Pune']),
        'district': ('get_district', ['Pune']),
    }[command]
    monkeypatch.setattr(sys, 'argv', ['gisindia4logistics', command, *args])
    with patch.object(sdk, target, side_effect=error), pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == code
    captured = capsys.readouterr()
    assert route_error_contract(error)['message'] in captured.err
    assert not captured.out
    assert 'Traceback' not in captured.err and 'C:/' not in captured.err


@pytest.mark.parametrize('vehicle', [v.value for v in VehicleType])
@pytest.mark.parametrize('detail', ['none', 'full', 'simplified'])
def test_cli_json_exact_payload(synthetic, monkeypatch, capsys, vehicle, detail):
    store, refs = synthetic
    args = ['gisindia4logistics', 'route', '--json', '--origin', json.dumps(refs[0].model_dump()), '--dest', json.dumps(refs[1].model_dump()), '--vehicle', vehicle, '--geometry', detail]
    monkeypatch.setattr(sys, 'argv', args)
    with patch.object(facade, 'get_data_store', return_value=store):
        expected = sdk.plan_highway_route(*refs, vehicle, geometry_detail=detail)
        cli.main()
    actual = json.loads(capsys.readouterr().out)
    for result in (actual, expected):
        result['metadata'].pop('generated_at_utc')
    assert actual == expected


@pytest.mark.parametrize('origin', ['{bad', '22', '22,78,1', 'a,b', 'nan,78', '91,78', '{"type":"coordinate","latitude":NaN,"longitude":78}', '{"type":"coordinate","latitude":"22","longitude":78}', '{"type":"coordinate","latitude":true,"longitude":78}'])
def test_subprocess_invalid_input(origin):
    env = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'PYTHONHOME'}}
    result = subprocess.run([sys.executable, '-m', 'gisindia4logistics.cli', 'route', '--origin', origin, '--dest', '{"type":"coordinate","latitude":22,"longitude":78}'], capture_output=True, text=True, env=env)
    assert result.returncode == 2
    assert 'Request input is invalid.' in result.stderr
    assert not result.stdout and 'Traceback' not in result.stderr and 'C:/' not in result.stderr


@pytest.mark.parametrize('vehicle', [v.value for v in VehicleType])
def test_cli_summary_from_coordinates_with_truthful_labels(synthetic, monkeypatch, capsys, vehicle):
    store, refs = synthetic
    monkeypatch.setattr(sys, 'argv', ['gisindia4logistics', 'route', '--origin',
        ','.join(map(str, coords(refs[0]))), '--dest', ','.join(map(str, coords(refs[0]))), '--vehicle', vehicle])
    with patch.object(facade, 'get_data_store', return_value=store):
        cli.main()
    output = capsys.readouterr().out
    assert 'distance-based heuristic' in output
    assert 'plazas encountered' not in output and 'FASTag' not in output
    assert 'Routing Scope' in output and 'Route Quality' in output
    assert 'Zero movement' in output and vehicle in output


def test_sdk_defaults_and_no_http_or_calculation_reclassification(synthetic):
    store, refs = synthetic
    with patch.object(facade, 'get_data_store', return_value=store), patch.object(
        RoutingService, 'calculate_highway_route', wraps=facade._service_for_store(store).calculate_highway_route
    ) as engine:
        result = sdk.plan_highway_route(*refs)
    assert engine.call_count == 1
    assert engine.call_args.kwargs['include_route_geometry'] is True
    assert engine.call_args.kwargs['geometry_detail'] == 'none'
    assert engine.call_args.kwargs['vehicle_type'] == VehicleType.MAV_20T
    assert result['route_geometry'] is None
    for error in [DataIntegrityError('private'), RouteNotAvailableError('private'), ValueError('private')]:
        with patch.object(facade, 'plan_highway_route', side_effect=error), pytest.raises(type(error)) as exc:
            sdk.plan_highway_route(*refs)
        assert exc.value is error


@pytest.mark.parametrize('error,code', [('InvalidRequestError', 2), ('AmbiguousError', 2), ('NotFoundError', 2),
                                        ('DataUnavailableError', 1)])
def test_subprocess_exit_matrix(error, code):
    script = (
        'import sys; from unittest.mock import patch; '
        'from gisindia4logistics import cli, sdk; from server.services import exceptions; '
        'sys.argv=["gisindia4logistics","district","Pune"]; '
        f'patch.object(sdk,"get_district_scorecard",side_effect=exceptions.{error}("what was wrong")).start(); '
        'patch.object(sdk,"get_data_store",return_value=object()).start(); cli.main()'
    )
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
    assert result.returncode == code
    assert result.stderr.strip().endswith('error: what was wrong')
    assert not result.stdout and 'Traceback' not in result.stderr


def test_subprocess_rich_committed_payload():
    origin = {'type': 'district', 'district_code': 521}
    destination = {'type': 'hub', 'hub_type': 'port', 'name': 'JNPT'}
    result = subprocess.run([sys.executable, '-m', 'gisindia4logistics.cli', 'route',
        '--json', '--origin', json.dumps(origin), '--dest', json.dumps(destination)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    actual = json.loads(result.stdout)
    expected = sdk.plan_highway_route(origin, destination)
    for payload in (actual, expected):
        payload['metadata'].pop('generated_at_utc')
    assert actual == expected


def test_nearest_observations_and_errors_untouched():
    with patch.object(sdk, 'get_data_store', return_value=object()), patch.object(
        sdk, 'get_nearest_hubs', return_value={'ports': [{'name': float('nan'), 'distance_km': 1.2}]}
    ):
        assert sdk.find_nearest(22, 78) == {'ports': [{'name': None, 'distance_km': 1.2}]}
    error = ValueError('calculated failure')
    with patch.object(sdk, 'get_data_store', return_value=object()), patch.object(
        sdk, 'simulate_freight_cost', side_effect=error
    ), pytest.raises(ValueError) as exc:
        sdk.calculate_freight_cost('Pune')
    assert exc.value is error


def test_no_router_engine_import_and_mcp_command_stays_lazy():
    import ast
    from pathlib import Path
    sdk_tree = ast.parse(Path(sdk.__file__).read_text(encoding='utf-8'))
    assert not any(isinstance(node, ast.ImportFrom) and node.module in {
        'server.services.routing_service'
    } or isinstance(node, ast.ImportFrom) and (node.module or '').startswith('server.routers')
        for node in ast.walk(sdk_tree))
    tree = ast.parse(Path(cli.__file__).read_text(encoding='utf-8'))
    command = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'cmd_mcp')
    imports = [node.module for node in ast.walk(command) if isinstance(node, ast.ImportFrom)]
    assert imports == ['mcp_server.server']


def test_mcp_cli_handshake_does_not_import_sdk():
    script = (
        'import sys, types, runpy; '
        'fake=types.ModuleType("mcp_server.server"); '
        'fake.run_stdio_server=lambda: print("handshake sentinel"); '
        'sys.modules["mcp_server.server"]=fake; '
        'sys.argv=["gisindia4logistics","mcp"]; runpy.run_module("gisindia4logistics.cli",run_name="__main__"); '
        'assert "gisindia4logistics.sdk" not in sys.modules'
    )
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == 'handshake sentinel\n'


@pytest.mark.parametrize('overrides', [
    {'include_route_geometry': 1}, {'include_route_geometry': 'false'},
    {'geometry_detail': 'invalid'}, {'vehicle_type': 'invalid'},
])
def test_rich_controls_strict_before_store(overrides):
    ref = {'type': 'coordinate', 'latitude': 22, 'longitude': 78}
    with patch.object(facade, 'get_data_store', side_effect=AssertionError('early store')):
        with pytest.raises(ValidationError):
            sdk.plan_highway_route(ref, ref, **overrides)


@pytest.mark.parametrize('kind', ['district', 'hub', 'coordinate'])
@pytest.mark.parametrize('value', [True, '521', float('nan')])
def test_mutable_typed_nested_revalidation(kind, value):
    if kind == 'district':
        ref = DistrictLocation(district_code=521)
        ref.district_code = value
    elif kind == 'hub':
        ref = HubLocation(hub_type='port', name='JNPT')
        if isinstance(value, str):
            ref.hub_type = value
        else:
            ref.name = value
    else:
        ref = CoordinateLocation(latitude=22, longitude=78)
        ref.latitude = value
    with patch.object(facade, 'get_data_store', side_effect=AssertionError('early store')):
        with pytest.raises(ValidationError):
            sdk.plan_highway_route(ref, {'type': 'coordinate', 'latitude': 22, 'longitude': 78})


@pytest.mark.parametrize('origin', [(22, 78, 0), (True, 78), ('22', 78), (float('inf'), 78)])
def test_coordinate_pairs_strict_before_store(origin):
    with patch.object(facade, 'get_data_store', side_effect=AssertionError('early store')):
        with pytest.raises(ValidationError):
            sdk.plan_highway_route(origin, (22, 78))


def test_calculated_route_nonfinite_not_success(synthetic):
    store, refs = synthetic
    result = facade.plan_highway_route({'origin': refs[0], 'destination': refs[1]}, store)
    result.distance_km = float('nan')
    with patch.object(facade, 'get_data_store', return_value=store), patch.object(
        RoutingService, 'calculate_highway_route', return_value=result
    ), pytest.raises(ValueError):
        sdk.plan_highway_route(*refs)
