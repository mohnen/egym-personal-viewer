from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from filelock import FileLock

import serve

NOW = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def data_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "workouts.json"
    monkeypatch.setattr(serve, "DATA", path)
    return path


def write_data(path: Path, generated_at: str, rows: list[dict] | None = None) -> None:
    path.write_text(json.dumps({"generated_at": generated_at, "rows": rows or []}))


def test_no_today_exercise_refetches_when_last_fetch_is_old(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T09:30:00+00:00")

    should_fetch, reason = serve.should_refetch(NOW)

    assert should_fetch
    assert "no exercise recorded today yet" in reason


def test_no_today_exercise_waits_when_last_fetch_is_recent(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T11:30:00+00:00")

    should_fetch, reason = serve.should_refetch(NOW)

    assert not should_fetch
    assert "last fetch was only 30m ago" in reason


def test_today_workout_waits_when_retry_interval_has_not_elapsed(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T11:30:00+00:00", [{
        "exercise_completed_at": "2026-07-20T11:20:00+00:00",
    }])

    should_fetch, reason = serve.should_refetch(NOW)

    assert not should_fetch
    assert "last fetch was only 30m ago" in reason


def test_today_workout_refetches_after_retry_interval(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T09:30:00+00:00", [{
        "exercise_completed_at": "2026-07-20T09:20:00+00:00",
    }])

    should_fetch, reason = serve.should_refetch(NOW)

    assert should_fetch
    assert "workout may still be syncing" in reason


def test_today_workout_complete_when_fetch_was_after_full_interval(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T11:30:00+00:00", [{
        "exercise_completed_at": "2026-07-20T09:20:00+00:00",
    }])

    should_fetch, reason = serve.should_refetch(NOW)

    assert not should_fetch
    assert "today's workout looks complete" in reason


def test_startup_checks_retry_logic_after_fresh_date_check(data_path: Path) -> None:
    write_data(data_path, "2026-07-20T09:30:00+00:00")

    should_fetch, reason = serve.should_fetch_on_start(now=NOW)

    assert should_fetch
    assert "no exercise recorded today yet" in reason


def test_fetch_skips_lock_held_by_another_lock(data_path: Path) -> None:
    held = FileLock(str(data_path.parent / ".fetch.lock"), timeout=0)
    with held:
        with patch.object(serve.subprocess, "run") as fetch_run:
            assert serve.run_fetch() == "A fetch is already running"
            fetch_run.assert_not_called()


def test_fetch_reports_failure_and_releases_file_lock(data_path: Path) -> None:
    with patch.object(serve.subprocess, "run") as fetch_run:
        fetch_run.return_value.returncode = 1
        assert "exit code 1" in serve.run_fetch()
        fetch_run.return_value.returncode = 0
        assert serve.run_fetch() is None
        assert fetch_run.call_count == 2
    # The file lock was released — acquiring it now must not block.
    FileLock(str(data_path.parent / ".fetch.lock"), timeout=0).acquire()


def test_refresh_endpoint(data_path: Path) -> None:
    from starlette.testclient import TestClient

    client = TestClient(serve.create_app())

    assert client.get("/").status_code == 200
    assert client.post("/wrong").status_code == 405  # static files only serve GET/HEAD

    with patch.object(serve, "run_fetch", return_value=None):
        assert client.post("/refresh").json() == {"status": "ok"}

    with patch.object(serve, "run_fetch", return_value="Fetch failed (exit code 1)"):
        response = client.post("/refresh")
        assert response.status_code == 500
        assert "exit code 1" in response.json()["message"]

    serve.FETCH_LOCK.acquire()
    try:
        with patch.object(serve, "run_fetch") as fetch_run:
            assert client.post("/refresh").status_code == 409
            fetch_run.assert_not_called()
    finally:
        serve.FETCH_LOCK.release()
