import logging
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import JSON, bindparam, text
from starlette.concurrency import run_in_threadpool

from api.db import _get_engine
from api.dependencies import get_current_user

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from telemetry import analysis

router = APIRouter(prefix="/telemetry", tags=["telemetry"])
logger = logging.getLogger(__name__)
_reports: dict[tuple[datetime, datetime], tuple[float, dict]] = {}
_report_lock = Lock()


def _record(event_type: str, tags: dict) -> None:
    status = tags.get('status_code', 0)
    level = 'error' if status >= 500 else 'warn' if status >= 400 else 'info'
    statement = text(
        'INSERT INTO telemetry_events (timestamp, service, event_type, level, value, message, tags) '
        'VALUES (:timestamp, :service, :event_type, :level, :value, :message, :tags)'
    ).bindparams(bindparam('tags', type_=JSON))
    try:
        with _get_engine().begin() as connection:
            connection.execute(statement, {
                'timestamp': datetime.now(timezone.utc), 'service': 'backend', 'event_type': event_type,
                'level': level, 'value': tags.get('duration_ms'),
                'message': f"{tags.get('method', '-')} {tags.get('endpoint', '-')} -> {status}", 'tags': tags,
            })
    except Exception:
        logger.warning('Could not write telemetry event')


async def telemetry_middleware(request: Request, call_next):
    if os.environ.get('TELEMETRY_ENABLED', '').lower() != 'true' or request.url.path.startswith('/telemetry'):
        return await call_next(request)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        await run_in_threadpool(_record, 'http_request', {'endpoint': 'unhandled', 'status_code': 500})
        raise
    route = request.scope.get('route')
    endpoint = getattr(route, 'path', 'unmatched')
    tags = {'endpoint': endpoint, 'method': request.method, 'status_code': response.status_code,
            'duration_ms': round((time.perf_counter() - started) * 1000, 2)}
    await run_in_threadpool(_record, 'http_request', tags)
    if endpoint == '/auth/login' and request.method == 'POST':
        event_type = 'user_login_succeeded' if response.status_code == 200 else 'user_login_failed'
        await run_in_threadpool(_record, event_type, tags)
    if request.method in {'POST', 'PATCH', 'PUT', 'DELETE'} and 200 <= response.status_code < 300 and endpoint.startswith(('/inventory/', '/suppliers', '/candidates', '/clients', '/vacancies', '/interviews', '/evaluations')):
        await run_in_threadpool(_record, 'business_action', tags)
    return response


@router.get('/report')
def report(start_date: datetime | None = None, end_date: datetime | None = None,
           current_user: dict = Depends(get_current_user)) -> dict:
    if current_user.get('role') != 'admin':
        raise HTTPException(status_code=403, detail='Admin access required')
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    end = end_date or now
    start = start_date or end - timedelta(days=7)
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(status_code=422, detail='Dates must include a UTC offset')
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if start >= end:
        raise HTTPException(status_code=422, detail='start_date must be earlier than end_date')
    key = (start, end)
    with _report_lock:
        cached = _reports.get(key)
        if cached and time.monotonic() < cached[0]:
            return cached[1]
        try:
            result = {'period': {'from': start.isoformat(), 'to': end.isoformat()}, 'metrics': {
                'events_per_day': analysis.events_per_day(start, end),
                'error_rate_by_type': analysis.error_rate_by_type(start, end),
                'auth_failure_rate': analysis.auth_failure_rate(start, end),
            }}
        except Exception as error:
            logger.warning('Could not generate telemetry report')
            raise HTTPException(status_code=503, detail='Telemetry report unavailable') from error
        if len(_reports) >= 128:
            _reports.pop(next(iter(_reports)))
        _reports[key] = (time.monotonic() + 60, result)
        return result