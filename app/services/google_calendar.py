import logging
import os
from datetime import datetime, timedelta, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings
from app.models.calendar_event import CalendarEvent
from app.models.task import Task
from app.models.user import User
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

def _get_calendar_service(user: User, db: Session = None):
    if os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true":
        return None

    if not user.google_connected or not user.google_access_token:
        raise RuntimeError("Google Calendar is not connected")

    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")

    creds = Credentials(
        token=user.google_access_token,
        refresh_token=user.google_refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/calendar.events"]
    )

    expiry = user.google_token_expiry
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)

    if expiry and expiry <= datetime.now(timezone.utc):
        creds.refresh(Request())
        user.google_access_token = creds.token
        user.google_token_expiry = creds.expiry
        if user.google_token_expiry and user.google_token_expiry.tzinfo is None:
            user.google_token_expiry = user.google_token_expiry.replace(tzinfo=timezone.utc)
        if db:
            db.add(user)
            db.commit()

    service = build('calendar', 'v3', credentials=creds)
    return service

def _task_event_window(task: Task) -> tuple[datetime, datetime]:
    if task.start_datetime:
        start_time = task.start_datetime
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)
    else:
        start_time = datetime.now(timezone.utc) + timedelta(hours=1)

    duration = task.duration_minutes or 60
    end_time = start_time + timedelta(minutes=duration)
    return start_time, end_time


def _parse_google_datetime(value: str | None, fallback: datetime | None = None) -> datetime | None:
    if not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return fallback
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _sync_calendar_event_mirror(
    db: Session | None,
    owner_id: int,
    google_event_id: str | None,
    start_datetime: datetime | None,
    end_datetime: datetime | None,
    status: str | None,
    task_id: int | None = None,
) -> None:
    """Write-through the local CalendarEvent mirror after a confirmed Google Calendar change.

    Only called after Google Calendar (or the dry-run stand-in) has already
    confirmed success, so a failure here never fabricates a local event for
    an operation that didn't actually happen. A failure to persist the
    mirror is logged and swallowed rather than raised, since the Google
    Calendar operation itself already succeeded by this point; the local
    cache may end up momentarily stale rather than the whole operation
    being reported as failed to the caller.
    """
    if db is None or not google_event_id:
        return

    try:
        mirror = (
            db.query(CalendarEvent)
            .filter(CalendarEvent.owner_id == owner_id, CalendarEvent.google_event_id == google_event_id)
            .first()
        )
        if mirror is None:
            mirror = CalendarEvent(owner_id=owner_id, google_event_id=google_event_id)
            db.add(mirror)

        if task_id is not None:
            mirror.task_id = task_id
        mirror.start_datetime = start_datetime
        mirror.end_datetime = end_datetime
        mirror.status = status
        mirror.last_synced_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        logger.exception("Failed to synchronize local CalendarEvent mirror for google_event_id=%s", google_event_id)
        db.rollback()


def _delete_calendar_event_mirror(db: Session | None, owner_id: int, google_event_id: str | None) -> None:
    if db is None or not google_event_id:
        return

    try:
        mirror = (
            db.query(CalendarEvent)
            .filter(CalendarEvent.owner_id == owner_id, CalendarEvent.google_event_id == google_event_id)
            .first()
        )
        if mirror is not None:
            db.delete(mirror)
            db.commit()
    except Exception:
        logger.exception("Failed to remove local CalendarEvent mirror for google_event_id=%s", google_event_id)
        db.rollback()


def create_calendar_event(user: User, task: Task, db: Session = None) -> dict[str, object]:
    logger.info("Creating Google Calendar event for task_id=%s user=%s", task.id, user.email)

    if not task.title or not task.title.strip():
        logger.warning("Calendar event creation rejected because task title is empty")
        raise RuntimeError("Task title is required")

    start_time, end_time = _task_event_window(task)

    if os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true":
        google_event_id = f"dry-run-{task.id}"
        _sync_calendar_event_mirror(
            db, user.id, google_event_id, start_time, end_time, "confirmed", task_id=task.id
        )
        return {
            "id": google_event_id,
            "summary": task.title,
            "description": task.description or "",
            "start": start_time.isoformat(),
            "end": end_time.isoformat(),
            "status": "created",
            "connected_account": user.google_account_email or user.email,
            "htmlLink": "https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + task.title,
        }

    service = _get_calendar_service(user, db)

    event_body = {
        'summary': task.title,
        'description': task.description or "",
        'start': {
            'dateTime': start_time.isoformat(),
            'timeZone': 'UTC',
        },
        'end': {
            'dateTime': end_time.isoformat(),
            'timeZone': 'UTC',
        },
    }

    try:
        event = service.events().insert(calendarId='primary', body=event_body).execute()
        logger.info("Calendar event created for task_id=%s, event_id=%s", task.id, event.get('id'))

        google_event_id = event.get('id')
        confirmed_start = _parse_google_datetime(event.get('start', {}).get('dateTime'), start_time)
        confirmed_end = _parse_google_datetime(event.get('end', {}).get('dateTime'), end_time)
        confirmed_status = event.get('status')

        _sync_calendar_event_mirror(
            db, user.id, google_event_id, confirmed_start, confirmed_end, confirmed_status, task_id=task.id
        )

        return {
            "id": google_event_id,
            "summary": event.get('summary'),
            "description": event.get('description'),
            "start": event.get('start', {}).get('dateTime'),
            "end": event.get('end', {}).get('dateTime'),
            "status": confirmed_status,
            "connected_account": user.google_account_email,
            "htmlLink": event.get('htmlLink')
        }
    except HttpError as error:
        logger.error("An error occurred creating calendar event: %s", error)
        raise RuntimeError(f"Failed to create event in Google Calendar: {error}")

def list_events(user: User, db: Session = None):
    service = _get_calendar_service(user, db)
    try:
        now = datetime.now(timezone.utc).isoformat()
        events_result = service.events().list(
            calendarId='primary', timeMin=now,
            maxResults=10, singleEvents=True,
            orderBy='startTime').execute()
        return events_result.get('items', [])
    except HttpError as error:
        logger.error("An error occurred listing calendar events: %s", error)
        raise RuntimeError(f"Failed to list events: {error}")

def update_event(user: User, event_id: str, updates: dict, db: Session = None):
    if os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true":
        now = datetime.now(timezone.utc)
        start_raw = updates.get('start', {}).get('dateTime') if isinstance(updates.get('start'), dict) else None
        end_raw = updates.get('end', {}).get('dateTime') if isinstance(updates.get('end'), dict) else None
        confirmed_start = _parse_google_datetime(start_raw, now)
        confirmed_end = _parse_google_datetime(end_raw, now + timedelta(hours=1))

        updated_event = {
            "id": event_id,
            "summary": updates.get("summary"),
            "description": updates.get("description"),
            "start": {"dateTime": confirmed_start.isoformat()},
            "end": {"dateTime": confirmed_end.isoformat()},
            "status": "confirmed",
        }
        _sync_calendar_event_mirror(db, user.id, event_id, confirmed_start, confirmed_end, "confirmed")
        return updated_event

    service = _get_calendar_service(user, db)
    try:
        event = service.events().get(calendarId='primary', eventId=event_id).execute()
        for k, v in updates.items():
            event[k] = v
        updated_event = service.events().update(calendarId='primary', eventId=event_id, body=event).execute()

        confirmed_start = _parse_google_datetime(updated_event.get('start', {}).get('dateTime'))
        confirmed_end = _parse_google_datetime(updated_event.get('end', {}).get('dateTime'))
        _sync_calendar_event_mirror(
            db, user.id, event_id, confirmed_start, confirmed_end, updated_event.get('status')
        )

        return updated_event
    except HttpError as error:
        logger.error("An error occurred updating calendar event: %s", error)
        raise RuntimeError(f"Failed to update event: {error}")

def delete_event(user: User, event_id: str, db: Session = None):
    if os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true":
        _delete_calendar_event_mirror(db, user.id, event_id)
        return {"status": "deleted"}

    service = _get_calendar_service(user, db)
    try:
        service.events().delete(calendarId='primary', eventId=event_id).execute()
        _delete_calendar_event_mirror(db, user.id, event_id)
        return {"status": "deleted"}
    except HttpError as error:
        logger.error("An error occurred deleting calendar event: %s", error)
        raise RuntimeError(f"Failed to delete event: {error}")
