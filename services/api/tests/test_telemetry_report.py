import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, text

from api.dependencies import get_current_user
from api.main import app
from api import telemetry
from telemetry import analysis


@pytest.fixture
def telemetry_db(tmp_path, monkeypatch):
    engine = create_engine(f'sqlite:///{tmp_path / "telemetry.db"}')
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE telemetry_events (timestamp DATETIME, service TEXT NOT NULL DEFAULT 'backend', "
            "event_type TEXT, level TEXT NOT NULL DEFAULT 'info', value NUMERIC, message TEXT, tags JSON)"
        ))
        connection.execute(text('INSERT INTO telemetry_events (timestamp, event_type, tags) VALUES (:timestamp, :event_type, :tags)'), [
            {'timestamp': '2026-01-01 01:00:00', 'event_type': 'http_request', 'tags': json.dumps({'endpoint': '/auth/login', 'status_code': 401})},
            {'timestamp': '2026-01-01 01:00:00', 'event_type': 'user_login_failed', 'tags': '{}'},
            {'timestamp': '2026-01-01 02:00:00', 'event_type': 'user_login_succeeded', 'tags': '{}'},
            {'timestamp': '2026-01-02 00:00:00', 'event_type': 'user_login_failed', 'tags': '{}'},
        ])
    monkeypatch.setattr(analysis, '_get_engine', lambda: engine)
    telemetry._reports.clear()
    yield engine
    telemetry._reports.clear()
    engine.dispose()


def test_metrics_filter_and_group(telemetry_db):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert analysis.auth_failure_rate(start, end) == [{'date': '2026-01-01', 'attempts': 2, 'failure_rate': 0.5}]
    assert analysis.error_rate_by_type(start, end) == [{'endpoint': '/auth/login', 'requests': 1, 'error_rate': 1.0}]
    assert sum(row['count'] for row in analysis.events_per_day(start, end)) == 3
    json.dumps(analysis.events_per_day(start, end))


def test_report_auth_cache_and_dates(client, telemetry_db, monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: {'id': 'admin', 'role': 'admin'}
    try:
        params = {'start_date': '2026-01-01T00:00:00Z', 'end_date': '2026-01-02T00:00:00Z'}
        first = client.get('/telemetry/report', params=params)
        assert first.status_code == 200
        assert first.json()['metrics']['auth_failure_rate'][0]['failure_rate'] == 0.5
        monkeypatch.setattr(analysis, 'events_per_day', lambda *args: pytest.fail('cache miss'))
        assert client.get('/telemetry/report', params=params).json() == first.json()
        assert client.get('/telemetry/report', params={'start_date': '2026-01-02T00:00:00Z', 'end_date': '2026-01-01T00:00:00Z'}).status_code == 422
        app.dependency_overrides[get_current_user] = lambda: {'id': 'user', 'role': 'user'}
        assert client.get('/telemetry/report', params=params).status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_login_emits_safe_events(client, monkeypatch):
    events = []
    monkeypatch.setenv('TELEMETRY_ENABLED', 'true')
    monkeypatch.setattr(telemetry, '_record', lambda event_type, tags: events.append((event_type, tags)))
    response = client.post('/auth/login', data={'username': 'nobody@example.com', 'password': 'wrong-password'})
    assert response.status_code == 401
    assert [event[0] for event in events] == ['http_request', 'user_login_failed']
    assert events[0][1]['endpoint'] == '/auth/login'
    assert 'nobody@example.com' not in str(events)
    assert 'wrong-password' not in str(events)


def test_login_persists_events(client, telemetry_db, monkeypatch):
    monkeypatch.setenv('TELEMETRY_ENABLED', 'true')
    monkeypatch.setattr(telemetry, '_get_engine', lambda: telemetry_db)
    response = client.post('/auth/login', data={'username': 'nobody@example.com', 'password': 'wrong-password'})
    assert response.status_code == 401
    with telemetry_db.connect() as connection:
        events = connection.execute(text("SELECT event_type, tags FROM telemetry_events WHERE event_type = 'user_login_failed' ORDER BY timestamp DESC")).all()
    assert len(events) == 3
    assert json.loads(events[0].tags)['endpoint'] == '/auth/login'


def test_default_period_and_cache_expiry(client, telemetry_db, monkeypatch):
    app.dependency_overrides[get_current_user] = lambda: {'id': 'admin', 'role': 'admin'}
    clock = [100.0]
    monkeypatch.setattr(telemetry.time, 'monotonic', lambda: clock[0])
    try:
        response = client.get('/telemetry/report')
        assert response.status_code == 200
        period = response.json()['period']
        assert (datetime.fromisoformat(period['to']) - datetime.fromisoformat(period['from'])).days == 7
        params = {'start_date': '2026-01-01T00:00:00Z', 'end_date': '2026-01-02T00:00:00Z'}
        assert client.get('/telemetry/report', params=params).status_code == 200
        monkeypatch.setattr(analysis, 'events_per_day', lambda *args: [{'count': 123}])
        assert client.get('/telemetry/report', params=params).json()['metrics']['events_per_day'] != [{'count': 123}]
        clock[0] += 60
        assert client.get('/telemetry/report', params=params).json()['metrics']['events_per_day'] == [{'count': 123}]
    finally:
        app.dependency_overrides.clear()