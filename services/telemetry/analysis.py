from datetime import datetime
import json

import pandas as pd
from sqlalchemy import bindparam, text

from api.db import _get_engine


def _load_events(start_date: datetime, end_date: datetime, event_types: tuple[str, ...]) -> pd.DataFrame:
    query = text(
        'SELECT timestamp, event_type, tags FROM telemetry_events '
        'WHERE timestamp >= :start AND timestamp < :end AND event_type IN :types'
    ).bindparams(bindparam('types', expanding=True))
    with _get_engine().connect() as connection:
        if connection.dialect.name == 'sqlite':
            start_date = start_date.replace(tzinfo=None)
            end_date = end_date.replace(tzinfo=None)
        return pd.read_sql_query(query, connection, params={
            'start': start_date, 'end': end_date, 'types': event_types,
        })


def events_per_day(start_date: datetime, end_date: datetime) -> list[dict]:
    frame = _load_events(start_date, end_date, ('http_request', 'user_login_failed', 'user_login_succeeded', 'business_action'))
    if frame.empty:
        return []
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
    frame['date'] = frame['timestamp'].dt.strftime('%Y-%m-%d')
    return frame.groupby(['date', 'event_type']).size().reset_index(name='count').to_dict(orient='records')


def error_rate_by_type(start_date: datetime, end_date: datetime) -> list[dict]:
    frame = _load_events(start_date, end_date, ('http_request',))
    if frame.empty:
        return []
    tags = pd.json_normalize(frame['tags'].map(lambda value: json.loads(value) if isinstance(value, str) else value))
    frame['endpoint'] = tags.get('endpoint', pd.Series(dtype='object'))
    frame['status_code'] = pd.to_numeric(tags.get('status_code', pd.Series(dtype='object')), errors='coerce')
    frame = frame.dropna(subset=['endpoint', 'status_code'])
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
    frame['is_error'] = frame['status_code'] >= 400
    return frame.groupby('endpoint').agg(requests=('is_error', 'count'), error_rate=('is_error', 'mean')).reset_index().to_dict(orient='records')


def auth_failure_rate(start_date: datetime, end_date: datetime) -> list[dict]:
    frame = _load_events(start_date, end_date, ('user_login_failed', 'user_login_succeeded'))
    if frame.empty:
        return []
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
    frame['date'] = frame['timestamp'].dt.strftime('%Y-%m-%d')
    frame['failed'] = frame['event_type'].eq('user_login_failed')
    return frame.groupby('date').agg(attempts=('failed', 'count'), failure_rate=('failed', 'mean')).reset_index().to_dict(orient='records')