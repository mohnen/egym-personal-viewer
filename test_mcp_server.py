import json
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import mcp_server as mcp
import serve


def row(index):
    return {'workout_completed_at': '2026-07-21T01:30:00Z',
            'exercise_completed_at': '2026-07-21T01:30:00Z',
            'workout_timezone': 'America/New_York', 'exercise_name': 'Leg Press',
            'workout_code': 'w1', 'exercise_code': 'ex1', 'weight': 10,
            'reps': 5, 'set_index': index, 'activity_points': 7}


def strength(name, kg, day):
    return {'exercise_name': name, 'one_rep_max_kg': kg, 'measured_at': f'2026-07-{day:02d}T12:00:00Z'}


@pytest.fixture
def fx(tmp_path, monkeypatch):
    data_path = tmp_path / 'workouts.json'
    monkeypatch.setattr(serve, 'DATA', data_path)
    monkeypatch.setattr(mcp, '_now', lambda: datetime(2026, 7, 21, 12, tzinfo=timezone.utc))
    data = {
        'generated_at': '2026-07-21T10:00:00Z', 'workout_count': 2,
        'rows': [row(1), row(2)],
        'strength': [strength('Leg Press', 100, 1), strength('Leg Press', 150, 2),
                     strength('Leg Press', 120, 3), strength('Chest Press', 50, 1)],
        'bio_age': {
            'totalDetails': {'totalBioAge': {'value': 30, 'progress': 'down', 'createdAt': '2026-07-21T01:30:00Z', 'timezone': 'America/New_York'}},
            'cardioDetails': {'restingHeartRate': {'value': 55}, 'vo2max': {'value': 42}, 'cardioAge': None},
            'metabolicDetails': {'bmi': {'value': 24}, 'bodyFat': {'value': 20}},
            'flexibilityDetails': None,
        },
    }
    ns = SimpleNamespace(data=data)
    ns.write = lambda: data_path.write_text(json.dumps(ns.data))
    return ns


def test_all_read_tools_missing_file(fx):
    for tool, args in [(mcp.get_summary, ()), (mcp.get_gym_days, ()), (mcp.get_day, ('2026-07-20',)),
                       (mcp.get_strength, ()), (mcp.get_machine_history, ('leg',)), (mcp.get_bio_age, ())]:
        assert tool(*args) == mcp.NO_DATA, tool.__name__


def test_timezone_weights_volume_and_points(fx):
    fx.write()
    days = mcp.get_gym_days()
    assert '2026-07-20' in days
    assert '2026-07-21' not in days
    assert '100.0 kg' in days
    assert '| 2 | 100.0 kg | 7 |' in days
    assert '220.5 lb' in mcp.get_gym_days(unit='lb')
    assert '10.0 kg' in mcp.get_day('2026-07-20')
    assert '22.0 lb' in mcp.get_day('2026-07-20', 'lb')
    assert 'No workout' in mcp.get_day('2026-07-21')


def test_summary_and_reload(fx):
    fx.write()
    summary = mcp.get_summary()
    assert 'synced 2.0 h ago' in summary
    assert '| Gym days in last 7 days | 1 |' in summary
    fx.data['workout_count'] = 99
    fx.write()
    assert '| Total workouts | 99 |' in mcp.get_summary()


def test_strength_latest_best_change_single_test_and_sort(fx):
    fx.write()
    result = mcp.get_strength(unit='kg')
    assert '| Leg Press | 120.0 kg | 2026-07-03 | 150.0 kg | 2026-07-02 | -30.0 kg (-20.0%) | 3 |' in result
    assert '| Chest Press | 50.0 kg | 2026-07-01 | 50.0 kg | 2026-07-01 | — | 1 |' in result
    assert result.index('Leg Press') < result.index('Chest Press')
    assert '264.6 lb' in mcp.get_strength(unit='lb')
    fx.data['strength'].append(strength('Zero', 0, 1))
    fx.data['strength'].append(strength('Zero', 10, 2))
    fx.write()
    assert '+10.0 kg (—%)' in mcp.get_strength(unit='kg')


def test_matching_and_chronological_history(fx):
    fx.write()
    for name in ['Leg Press', 'LEG PRESS', 'lEg']:
        result = mcp.get_strength(name)
        assert '1RM history' in result
        assert result.index('2026-07-01') < result.index('2026-07-03')
    ambiguous = mcp.get_strength('press')
    assert 'Ambiguous' in ambiguous
    assert 'Chest Press' in ambiguous
    assert 'Leg Press' in ambiguous
    assert 'Available machines' in mcp.get_strength('missing')
    assert 'Available machines' in mcp.get_strength('')


def test_machine_history_and_window(fx):
    fx.write()
    result = mcp.get_machine_history('LEG', unit='kg')
    assert '2 × 5 @ 10.0 kg' in result
    assert '| 10.0 kg | 100.0 kg |' in result
    assert '2026-07-20' not in mcp.get_machine_history('leg', days=1)
    fx.data['rows'].append({**row(1), 'exercise_name': 'Leg Curl'})
    fx.write()
    assert 'Ambiguous' in mcp.get_machine_history('leg')


def test_bio_age_skips_nulls(fx):
    fx.write()
    result = mcp.get_bio_age()
    assert '| Total bio age | 30 years | down | 2026-07-20 |' in result
    for name in ['RHR', 'VO₂max', 'BMI', 'Body fat']:
        assert name in result
    assert 'Flexibility' not in result
    assert 'None' not in result


def test_body_weight_history_calendar_window_and_units(fx):
    fx.data['body_weight'] = [
        {'date': '2026-07-21', 'weight_kg': 90},
        {'date': '2026-07-01', 'weight_kg': 100},
    ]
    fx.data['body_weight_timezone'] = 'America/New_York'
    fx.write()
    result = mcp.get_body_weight(unit='kg')
    assert 'change: -10.0 kg (-10.0%)' in result
    assert result.index('| 2026-07-01') < result.index('| 2026-07-21')
    assert '90.0 kg' in mcp.get_body_weight(days=1)
    assert '198.4 lb' in mcp.get_body_weight(days=1, unit='lb')
    assert '2026-07-01' not in mcp.get_body_weight(days=1)
    assert 'positive integer' in mcp.get_body_weight(days=0)
    assert 'unit must' in mcp.get_body_weight(unit='oz')
    fx.data.pop('body_weight')
    fx.write()
    assert 'No body-weight' in mcp.get_body_weight()


def test_strength_pairs_prior_weights_with_age_limit_and_recorded_timezone(fx):
    fx.data['body_weight_timezone'] = 'America/New_York'
    fx.data['body_weight'] = [
        {'date': '2026-06-23', 'weight_kg': 110},
        {'date': '2026-07-02', 'weight_kg': 100},
        {'date': '2026-07-04', 'weight_kg': 80},
    ]
    fx.write()
    result = mcp.get_strength('leg', unit='kg')
    assert '| 2026-07-01T12:00:00Z | 100.0 kg | — | — | — |' in result
    assert '| 2026-07-03T12:00:00Z | 120.0 kg | 100.0 kg | 2026-07-02 | 1.20× |' in result
    assert '| 100.0 kg | 2026-07-02 | 1.20× |' in mcp.get_strength(unit='kg')
    test = {'measured_at': '2026-07-04T01:00:00Z', 'one_rep_max_kg': 120}
    assert mcp._relative_strength_cells(fx.data, test, 'kg') == ['100.0 kg', '2026-07-02', '1.20×']
    assert mcp._body_weight_at(fx.data, '2026-07-11T12:00:00Z') is not None
    assert mcp._body_weight_at(fx.data, '2026-07-12T12:00:00Z') is None


def test_bad_inputs_and_empty_data(fx):
    fx.write()
    assert 'YYYY-MM-DD' in mcp.get_day('bad')
    assert 'valid date' in mcp.get_day('2026-02-30')
    assert 'positive integer' in mcp.get_gym_days(0)
    assert 'unit must' in mcp.get_gym_days(unit='oz')
    fx.data = {}
    fx.write()
    assert 'none' in mcp.get_summary()
    assert 'No bio-age' in mcp.get_bio_age()
    assert 'No matching' in mcp.get_strength('leg')


def test_refresh_busy_failure_success_and_lock_release(fx):
    with patch.object(serve, 'run_fetch') as fetch:
        serve.FETCH_LOCK.acquire()
        try:
            assert mcp.refresh() == 'A fetch is already running'
            fetch.assert_not_called()
        finally:
            serve.FETCH_LOCK.release()
        fetch.return_value = 'Fetch failed (exit code 1)'
        assert 'Fetch failed' in mcp.refresh()
        fetch.side_effect = OSError('offline')
        assert 'offline' in mcp.refresh()
        assert not serve.FETCH_LOCK.locked()
        fetch.side_effect = None
        fetch.return_value = 'A fetch is already running'
        assert mcp.refresh() == 'A fetch is already running'
        fetch.return_value = None
        fx.write()
        assert mcp.refresh() == 'Refreshed — synced at 2026-07-21T10:00:00Z'


def test_streamable_http_tools_and_security(fx):
    try:
        from starlette.testclient import TestClient
    except ImportError:
        pytest.skip('Run with uv sync to get the dev group for HTTP integration checks')
    fx.write()
    path = '/' + 'a' * 43 + '/mcp'
    headers = {'accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-06-18'}
    with patch.dict(os.environ, {'EGYM_MCP_ALLOWED_HOSTS': 'egym-server.example.ts.net'}):
        app = mcp.create_app(path)
    with TestClient(app, base_url='http://127.0.0.1:8000') as client:
        def rpc(method, params):
            response = client.post(path, headers=headers, json={
                'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})
            assert response.status_code == 200, response.text
            return response.json()['result']

        assert client.post('/wrong/mcp', headers=headers).status_code == 404
        assert client.post('/mcp', headers=headers).status_code == 404
        assert client.post(path + '/', headers=headers).status_code == 404
        request = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {}}
        assert client.post(path, headers={**headers, 'host': 'evil.example'}, json=request).status_code == 421
        assert client.post(path, headers={**headers, 'origin': 'https://evil.example'}, json=request).status_code == 403
        init = rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                                  'clientInfo': {'name': 'egym-test', 'version': '1'}})
        assert init['serverInfo']['name'] == 'eGym'
        tools = rpc('tools/list', {})['tools']
        assert len(tools) == 9
        for tool in tools:
            assert tool['annotations']['readOnlyHint'] == (tool['name'] != 'refresh')
        with patch.object(serve, 'run_fetch', return_value=None):
            for name, args in [('get_summary', {}), ('get_gym_days', {}),
                               ('get_day', {'date': '2026-07-20'}), ('get_strength', {'machine': 'leg'}),
                               ('get_machine_history', {'machine': 'leg'}), ('get_bio_age', {}),
                               ('get_body_weight', {}), ('get_extra_metrics', {}), ('refresh', {})]:
                result = rpc('tools/call', {'name': name, 'arguments': args})
                assert not result.get('isError'), (name, result)
                assert result['content'][0]['type'] == 'text'
                assert 'structuredContent' not in result
        for extra in [{'host': 'egym-server.example.ts.net'}, {'origin': 'https://egym-server.example.ts.net'}]:
            response = client.post(path, headers={**headers, **extra}, json={
                'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}})
            assert response.status_code == 200


def test_token_and_loopback_validation():
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(ValueError):
            mcp.endpoint_path('127.0.0.1', False)
        assert mcp.endpoint_path('127.0.0.1', True) == '/mcp'
        for host in ['0.0.0.0', '192.168.1.2']:
            with pytest.raises(ValueError):
                mcp.endpoint_path(host, True)
        os.environ['EGYM_MCP_TOKEN'] = 'secret/path'
        with pytest.raises(ValueError):
            mcp.endpoint_path('127.0.0.1', False)
        os.environ['EGYM_MCP_TOKEN'] = 'a' * 43
        assert mcp.endpoint_path('127.0.0.1', False) == '/' + 'a' * 43 + '/mcp'
