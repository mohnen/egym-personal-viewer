import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest

import fetch
import mcp_server
import serve


@pytest.fixture
def snapshots():
    return {
        'muscle_imbalances': {'muscleImbalances': [
            {'agonistMuscle': 'CHEST', 'position': 0.6, 'optimalRangeStartPosition': 0.4}]},
        'flexibility': [{'type': 'HIP_DEG', 'value': 80, 'valueInterpretation': 'GOOD'}],
        'activity_level': {'points': 0, 'daysLeft': 10, 'level': 'BRONZE', 'goal': 100},
        'body_measurements': [{'type': 'BODY_FAT_PERCENT', 'value': 20, 'source': 'scale'},
                              {'type': 'NEW_METRIC', 'value': 42}],
    }


def test_requests_preserve_all_fields_and_measurement_types(snapshots):
    session = fetch.make_session()
    with patch.object(fetch, 'fetch', side_effect=list(snapshots.values())) as request:
        assert fetch.get_extra_metrics(session, 'uid', {}) == snapshots
    assert [call.args[1] for call in request.call_args_list] == [
        f'{fetch.EGYM_API}/analysis/api/v1.0/exercisers/uid/muscleimbalances',
        f'{fetch.EGYM_API}/measurements/api/v1.0/exercisers/uid/flexibility/latest',
        f'{fetch.EGYM_API}/analysis/api/v1.0/exercisers/uid/activitylevels',
        f'{fetch.EGYM_API}/measurements/api/v1.0/exercisers/uid/body/latest',
    ]


def test_failure_and_malformed_payloads_retain_cache_but_empty_success_clears(snapshots):
    session = fetch.make_session()
    with patch.object(fetch, 'fetch', side_effect=[RuntimeError('403'), [], {}, []]):
        result = fetch.get_extra_metrics(session, 'uid', snapshots)
    assert result['muscle_imbalances'] == snapshots['muscle_imbalances']
    assert result['flexibility'] == []
    assert result['activity_level'] == {}
    assert result['body_measurements'] == []
    with patch.object(fetch, 'fetch', side_effect=[{}, {}, [], {'error': 'unauthorized'}]):
        assert fetch.get_extra_metrics(session, 'uid', snapshots) == snapshots


def test_sync_reflatten_and_mcp_roundtrip_with_partial_failure(snapshots, tmp_path):
    with ExitStack() as stack:
        stack.enter_context(patch.object(fetch, 'DATA_DIR', tmp_path))
        stack.enter_context(patch.object(fetch, 'HERE', tmp_path.parent))
        stack.enter_context(patch.object(serve, 'DATA', tmp_path / 'workouts.json'))
        args = argparse.Namespace(reflatten=False, full=False, years=1, timezone='UTC')
        mocks = {
            'parse_args': args, 'resolve_credentials': ('brand', 'user', 'secret'),
            'login': {'uuid': 'uid', 'firstName': 'Demo', 'lastName': 'User',
                      'homeClubName': 'Demo Gym', 'chainName': 'Demo Chain',
                      'homeClubUuid': 'club-1', 'chainUuid': 'chain-1'},
            'load_existing_raw': {'workouts': [{'code': 'w1'}], **snapshots},
            'get_workouts': {'workouts': []}, 'get_strength_history': {},
            'get_bio_age': {}, 'get_body_weight_history': [],
        }
        for name, result in mocks.items():
            stack.enter_context(patch.object(fetch, name, return_value=result))
        with patch.object(fetch, 'fetch', side_effect=[
                snapshots['muscle_imbalances'], RuntimeError('offline'),
                snapshots['activity_level'], snapshots['body_measurements']]):
            fetch.main()
        for filename in ('workouts_raw.json', 'workouts.json'):
            saved = json.loads((tmp_path / filename).read_text())
            assert {key: saved[key] for key in snapshots} == snapshots
            assert saved['member_name'] == 'Demo User'
            assert saved['member_gym'] == {'home_club_name': 'Demo Gym', 'chain_name': 'Demo Chain',
                                           'home_club_uuid': 'club-1', 'chain_uuid': 'chain-1'}
        # Use the real cache loader when rebuilding outputs.
        cached = json.loads((tmp_path / 'workouts_raw.json').read_text())
        with patch.object(fetch, 'load_existing_raw', return_value=cached):
            fetch.reflatten()
        reflattened = json.loads((tmp_path / 'workouts.json').read_text())
        assert reflattened['member_name'] == 'Demo User'
        assert reflattened['member_gym']['home_club_name'] == 'Demo Gym'
        assert json.loads(mcp_server.get_extra_metrics()) == snapshots
        assert json.loads(mcp_server.get_extra_metrics('body_measurements')) == \
            {'body_measurements': snapshots['body_measurements']}
        assert 'Unknown metric' in mcp_server.get_extra_metrics('unknown')


def test_old_cache_and_missing_file(snapshots, tmp_path):
    path = tmp_path / 'workouts.json'
    with patch.object(serve, 'DATA', path):
        assert mcp_server.get_extra_metrics() == mcp_server.NO_DATA
        path.write_text('{}')
        assert json.loads(mcp_server.get_extra_metrics()) == {key: None for key in snapshots}
