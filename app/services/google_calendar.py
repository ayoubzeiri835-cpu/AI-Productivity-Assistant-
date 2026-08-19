import logging
import os
from datetime import datetime, timedelta, timezone

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings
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

def create_calendar_event(user: User, task: Task, db: Session = None) -> dict[str, object]:
    logger.info("Creating Google Calendar event for task_id=%s user=%s", task.id, user.email)

    if not task.title or not task.title.strip():
        logger.warning("Calendar event creation rejected because task title is empty")
        raise RuntimeError("Task title is required")

    if os.getenv("GOOGLE_CALENDAR_DRY_RUN", "false").lower() == "true":
        start_time = datetime.now(timezone.utc) + timedelta(hours=1)
        end_time = start_time + timedelta(hours=1)
        return {
            "id": f"dry-run-{task.id}",
            "summary": task.title,
            "description": task.description or "",
            "start": start_time.isoformat(),
            "end": end_time.isoformat(),
            "status": "created",
            "connected_account": user.google_account_email or user.email,
            "htmlLink": "https://calendar.google.com/calendar/render?action=TEMPLATE&text=" + task.title,
        }

    service = _get_calendar_service(user, db)

    start_time = datetime.now(timezone.utc) + timedelta(hours=1)
    end_time = start_time + timedelta(hours=1)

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

        return {
            "id": event.get('id'),
            "summary": event.get('summary'),
            "description": event.get('description'),
            "start": event.get('start', {}).get('dateTime'),
            "end": event.get('end', {}).get('dateTime'),
            "status": event.get('status'),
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
    service = _get_calendar_service(user, db)
    try:
        event = service.events().get(calendarId='primary', eventId=event_id).execute()
        for k, v in updates.items():
            event[k] = v
        updated_event = service.events().update(calendarId='primary', eventId=event_id, body=event).execute()
        return updated_event
    except HttpError as error:
        logger.error("An error occurred updating calendar event: %s", error)
        raise RuntimeError(f"Failed to update event: {error}")

def delete_event(user: User, event_id: str, db: Session = None):
    service = _get_calendar_service(user, db)
    try:
        service.events().delete(calendarId='primary', eventId=event_id).execute()
        return {"status": "deleted"}
    except HttpError as error:
        logger.error("An error occurred deleting calendar event: %s", error)
        raise RuntimeError(f"Failed to delete event: {error}")
