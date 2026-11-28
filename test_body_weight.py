import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import fetch


def history(*items):
    return [{'type': 'WEIGHT_KG', 'history': list(items)}]


def test_normalize_dates_values_and_corrected_measurements():
    old = history({'date': '2026-07-02', 'value': 100}, {'date': '2026-07-01', 'value': 101})
    fresh = history({'date': '2026-07-02', 'value': 99},
                    {'date': 'invalid', 'value': 100}, {'date': '2026-07-03', 'value': 0},
                    {'date': '2026-07-04', 'value': float('nan')})
    merged = fetch.merge_body_weight(old, fresh)
    assert fetch.flatten_body_weight(merged) == [
        {'date': '2026-07-01', 'weight_kg': 101}, {'date': '2026-07-02', 'weight_kg': 99}]
    assert fetch.flatten_body_weight([{'type': 'BMI', 'history': [{'date': '2026-07-01', 'value': 25}]}]) == []


def test_request_uses_daily_local_dates_and_reports_failure():
    now = datetime(2026, 7, 21, tzinfo=timezone.utc)
    session = fetch.make_session()
    with patch.object(fetch, 'fetch', return_value=[]) as request:
        assert fetch.get_body_weight_history(session, 'user', now, now, 'America/New_York') == []
        sess_arg, url = request.call_args.args
        assert sess_arg is session
        assert '/body/history?' in url
        assert 'types=WEIGHT_KG' in url
        assert 'granularity=ONE_ITEM_PER_DAY' in url
        assert 'timezone=America%2FNew_York' in url
        request.side_effect = RuntimeError('offline')
        assert fetch.get_body_weight_history(session, 'user', now, now, 'UTC') is None


def test_failed_refresh_retains_weights_and_reflatten_preserves_them(tmp_path):
    with patch.object(fetch, 'DATA_DIR', tmp_path):
        prior = history({'date': '2026-07-01', 'value': 100})
        raw = {'workouts': [{'code': 'w1', 'completedAt': datetime.now(timezone.utc).isoformat(),
                              'timezone': 'America/New_York'}],
               'body_weight': prior, 'body_weight_timezone': 'America/New_York'}
        args = argparse.Namespace(reflatten=False, full=False, years=10, timezone=None)
        with patch.object(fetch, 'parse_args', return_value=args), \
             patch.object(fetch, 'resolve_credentials', return_value=('brand', 'user', 'secret')), \
             patch.object(fetch, 'login', return_value={'uuid': 'uid'}), \
             patch.object(fetch, 'load_existing_raw', return_value=raw), \
             patch.object(fetch, 'get_workouts', return_value={'workouts': []}), \
             patch.object(fetch, 'get_strength_history', return_value={}), \
             patch.object(fetch, 'get_bio_age', return_value={}), \
             patch.object(fetch, 'get_extra_metrics', return_value={}), \
             patch.object(fetch, 'get_body_weight_history', return_value=None), \
             patch.object(fetch, 'HERE', tmp_path.parent):
            fetch.main()
            saved = json.loads((tmp_path / 'workouts.json').read_text())
            assert saved['body_weight'] == [{'date': '2026-07-01', 'weight_kg': 100}]
            assert saved['body_weight_timezone'] == 'America/New_York'
            fetch.reflatten()
            assert json.loads((tmp_path / 'workouts.json').read_text())['body_weight'] == saved['body_weight']
