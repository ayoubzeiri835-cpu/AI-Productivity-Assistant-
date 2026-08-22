import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.crud.task import create_task, get_tasks_for_user, update_task, delete_task
from app.database import get_db
from app.models.task import Task
from app.models.user import User
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate
from app.services.google_calendar import create_calendar_event, update_event, delete_event
from datetime import timedelta, timezone

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
def create_new_task(task_in: TaskCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> TaskRead:
    logger.info("Create task request received for user=%s", current_user.email)
    if not task_in.title or not task_in.title.strip():
        logger.warning("Create task rejected because title is missing")
        raise HTTPException(status_code=400, detail="Task title is required")

    try:
        created_task = create_task(db, task_in, current_user.id)
    except ValueError as exc:
        logger.warning("Create task rejected for user=%s: %s", current_user.email, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Failed to create task for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to create task") from None

    logger.info("Task created successfully for user=%s task_id=%s", current_user.email, created_task.id)
    return created_task


@router.get("/", response_model=list[TaskRead])
def list_tasks(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> list[TaskRead]:
    logger.info("List tasks request received for user=%s", current_user.email)
    try:
        tasks = get_tasks_for_user(db, current_user.id)
    except Exception:
        logger.exception("Failed to list tasks for user=%s", current_user.email)
        raise HTTPException(status_code=500, detail="Failed to list tasks") from None

    logger.info("Listed %s tasks for user=%s", len(tasks), current_user.email)
    return tasks


@router.put("/{task_id}", response_model=TaskRead)
def update_existing_task(task_id: int, task_in: TaskUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> TaskRead:
    logger.info("Update task request received for user=%s task_id=%s", current_user.email, task_id)
    try:
        task = db.query(Task).filter(Task.id == task_id, Task.owner_id == current_user.id).first()
    except Exception as exc:
        logger.exception("Failed to query task during update for task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Database query failed") from exc

    if not task:
        logger.warning("Task not found for update task_id=%s user=%s", task_id, current_user.email)
        raise HTTPException(status_code=404, detail="Task not found")

    try:
        updated_task = update_task(db, task, task_in)
    except ValueError as exc:
        logger.warning("Update task rejected for task_id=%s: %s", task_id, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Failed to update task task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Failed to update task") from None

    logger.info("Task updated successfully task_id=%s", task_id)
    
    if updated_task.google_calendar_event_id and updated_task.start_datetime:
        try:
            start_time = updated_task.start_datetime
            if start_time.tzinfo is None:
                start_time = start_time.replace(tzinfo=timezone.utc)
            duration = updated_task.duration_minutes or 60
            end_time = start_time + timedelta(minutes=duration)
            updates = {
                'summary': updated_task.title,
                'description': updated_task.description or "",
                'start': {'dateTime': start_time.isoformat()},
                'end': {'dateTime': end_time.isoformat()}
            }
            update_event(current_user, updated_task.google_calendar_event_id, updates, db)
        except Exception as exc:
            logger.warning("Failed to update Google Calendar event for task_id=%s: %s", task_id, exc)

    return updated_task


@router.post("/{task_id}/calendar")
def create_task_calendar_event(task_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> dict[str, object]:
    logger.info("Create calendar event request received for user=%s task_id=%s", current_user.email, task_id)
    try:
        task = db.query(Task).filter(Task.id == task_id, Task.owner_id == current_user.id).first()
    except Exception as exc:
        logger.exception("Failed to query task during calendar event creation task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Database query failed") from exc

    if not task:
        logger.warning("Task not found for calendar creation task_id=%s user=%s", task_id, current_user.email)
        raise HTTPException(status_code=404, detail="Task not found")

    try:
        event = create_calendar_event(current_user, task, db)
        if event.get("id") and not event.get("id").startswith("dry-run"):
            task.google_calendar_event_id = event["id"]
            db.commit()
    except RuntimeError as exc:
        logger.exception("Calendar event creation failed for task_id=%s", task_id)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Unexpected error while creating calendar event for task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Failed to create calendar event") from None

    logger.info("Calendar event created for task_id=%s", task_id)
    return event


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_existing_task(task_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    logger.info("Delete task request received for user=%s task_id=%s", current_user.email, task_id)
    try:
        task = db.query(Task).filter(Task.id == task_id, Task.owner_id == current_user.id).first()
    except Exception as exc:
        logger.exception("Failed to query task during delete task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Database query failed") from exc

    if not task:
        logger.warning("Task not found for delete task_id=%s user=%s", task_id, current_user.email)
        raise HTTPException(status_code=404, detail="Task not found")

    if task.google_calendar_event_id:
        try:
            delete_event(current_user, task.google_calendar_event_id, db)
        except Exception as exc:
            logger.warning("Failed to delete Google Calendar event for task_id=%s: %s", task_id, exc)

    try:
        delete_task(db, task)
    except Exception:
        logger.exception("Failed to delete task_id=%s", task_id)
        raise HTTPException(status_code=500, detail="Failed to delete task") from None

    logger.info("Task deleted successfully task_id=%s", task_id)
    return None
