"""Tests for the TICKET-15 orchestration layer (ProductivityScheduler).

Uses the project's real database session/models (matching the existing
test conventions) but fakes the Scheduling Engine where a test needs to
force a specific proposed slot that the real engine's own busy-period
avoidance would otherwise never produce - this isolates and proves the
Conflict Detection safety-net path independently of TICKET-13's own
(already tested) conflict-avoidance behavior. Google Calendar is always
exercised through GOOGLE_CALENDAR_DRY_RUN, never a real API call.
"""

from datetime import date, datetime, time, timezone

import pytest

from app.crud.task import create_task
from app.crud.user import create_user
from app.models.calendar_event import CalendarEvent
from app.schemas.scheduling import ScheduleCandidate, ScheduleResult, SchedulingContext
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.productivity_scheduler import ProductivityScheduler


class _FixedScheduleEngine:
    """A stub SchedulingEngine that always returns a pre-baked ScheduleResult,
    regardless of the tasks/busy_slots it's given - used to force a
    proposal that overlaps an existing busy period, so the test exercises
    ProductivityScheduler's own Conflict Detection safety net rather than
    re-testing the real engine's (already covered) avoidance behavior."""

    def __init__(self, result: ScheduleResult):
        self._result = result

    def schedule(self, tasks, context, busy_slots=None):
        return self._result


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    import importlib
    import sys

    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_productivity_scheduler.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")

    import pathlib

    from alembic import command
    from alembic.config import Config

    root = pathlib.Path(__file__).resolve().parent.parent
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations" / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(config, "head")

    import app.database as database_module

    importlib.reload(database_module)

    db = database_module.SessionLocal()
    yield db
    db.close()


def _make_user(db, email="user@example.com"):
    return create_user(db, UserCreate(email=email, password="secret123", full_name="Test User"))


def _make_task(db, owner_id, title="Task", duration_minutes=60, importance=None, deadline=None):
    return create_task(
        db,
        TaskCreate(title=title, duration_minutes=duration_minutes, importance=importance, deadline=deadline),
        owner_id,
    )


def ctx(start=date(2026, 6, 15), end=date(2026, 6, 15), work_start=time(9, 0), work_end=time(17, 0)):
    return SchedulingContext(start_date=start, end_date=end, working_hours_start=work_start, working_hours_end=work_end)


def dt(hour, minute=0, day=15):
    return datetime(2026, 6, day, hour, minute, tzinfo=timezone.utc)


# --- Happy path ----------------------------------------------------

def test_happy_path_schedules_and_syncs(db_session):
    user = _make_user(db_session)
    task = _make_task(db_session, user.id, duration_minutes=60)

    result = ProductivityScheduler().schedule_for_user(db_session, user, ctx())

    assert result.unscheduled_task_ids == []
    assert result.sync_failed_task_ids == []
    assert result.scheduled_task_ids == [task.id]
    assert len(result.priority_results) == 1
    assert result.schedule_result.scheduled[0].task_id == task.id

    mirror = db_session.query(CalendarEvent).filter(CalendarEvent.task_id == task.id).first()
    assert mirror is not None
    assert mirror.start_datetime is not None


# --- Existing calendar conflict ----------------------------------------------------

def test_existing_calendar_conflict_is_not_persisted(db_session):
    user = _make_user(db_session)
    task = _make_task(db_session, user.id, duration_minutes=60)

    db_session.add(
        CalendarEvent(
            owner_id=user.id,
            google_event_id="ext-1",
            start_datetime=dt(10),
            end_datetime=dt(11),
            status="confirmed",
        )
    )
    db_session.commit()

    # Force the scheduler to (incorrectly, on purpose) propose 10:30-11:30,
    # overlapping the existing 10:00-11:00 event, to prove Conflict
    # Detection - not the Scheduling Engine's own avoidance - is what
    # blocks it here.
    fake_result = ScheduleResult(
        scheduled=[ScheduleCandidate(task_id=task.id, start_datetime=dt(10, 30), end_datetime=dt(11, 30), score=50.0)],
        unscheduled_task_ids=[],
    )
    scheduler = ProductivityScheduler(scheduling_engine=_FixedScheduleEngine(fake_result))

    result = scheduler.schedule_for_user(db_session, user, ctx())

    assert result.scheduled_task_ids == []
    assert task.id in result.unscheduled_task_ids
    assert len(result.conflicts) == 1
    assert result.conflicts[0].task_id == task.id
    assert result.conflicts[0].conflicting_event_id is not None

    db_session.refresh(task)
    assert task.google_calendar_event_id is None
    mirror = db_session.query(CalendarEvent).filter(CalendarEvent.task_id == task.id).first()
    assert mirror is None  # never synced


def test_non_conflicting_boundary_is_scheduled(db_session):
    user = _make_user(db_session)
    task = _make_task(db_session, user.id, duration_minutes=60)

    db_session.add(
        CalendarEvent(owner_id=user.id, google_event_id="ext-1", start_datetime=dt(10), end_datetime=dt(11), status="confirmed")
    )
    db_session.commit()

    fake_result = ScheduleResult(
        scheduled=[ScheduleCandidate(task_id=task.id, start_datetime=dt(11), end_datetime=dt(12), score=50.0)],
        unscheduled_task_ids=[],
    )
    scheduler = ProductivityScheduler(scheduling_engine=_FixedScheduleEngine(fake_result))

    result = scheduler.schedule_for_user(db_session, user, ctx())

    assert result.scheduled_task_ids == [task.id]
    assert result.conflicts == []


# --- Task-task conflict ----------------------------------------------------

def test_task_task_conflict_rejects_both(db_session):
    user = _make_user(db_session)
    task_a = _make_task(db_session, user.id, title="A", duration_minutes=60)
    task_b = _make_task(db_session, user.id, title="B", duration_minutes=60)

    fake_result = ScheduleResult(
        scheduled=[
            ScheduleCandidate(task_id=task_a.id, start_datetime=dt(9), end_datetime=dt(10), score=50.0),
            ScheduleCandidate(task_id=task_b.id, start_datetime=dt(9, 30), end_datetime=dt(10, 30), score=40.0),
        ],
        unscheduled_task_ids=[],
    )
    scheduler = ProductivityScheduler(scheduling_engine=_FixedScheduleEngine(fake_result))

    result = scheduler.schedule_for_user(db_session, user, ctx())

    assert result.scheduled_task_ids == []
    assert set(result.unscheduled_task_ids) == {task_a.id, task_b.id}
    assert len(result.conflicts) == 1


# --- User isolation ----------------------------------------------------

def test_other_users_calendar_event_does_not_affect_scheduling(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    task_a = _make_task(db_session, user_a.id, duration_minutes=60)

    # User B has a busy period at the exact time user A's task would need.
    db_session.add(
        CalendarEvent(owner_id=user_b.id, google_event_id="b-1", start_datetime=dt(9), end_datetime=dt(10), status="confirmed")
    )
    db_session.commit()

    result = ProductivityScheduler().schedule_for_user(db_session, user_a, ctx())

    assert result.scheduled_task_ids == [task_a.id]
    assert result.schedule_result.scheduled[0].start_datetime == dt(9)


def test_other_users_tasks_are_never_candidates(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    _make_task(db_session, user_a.id, title="A's task", duration_minutes=60)
    task_b = _make_task(db_session, user_b.id, title="B's task", duration_minutes=60)

    result = ProductivityScheduler().schedule_for_user(db_session, user_a, ctx())

    scheduled_ids = {c.task_id for c in result.schedule_result.scheduled}
    assert task_b.id not in scheduled_ids


def test_requesting_another_users_task_id_is_silently_excluded(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    task_b = _make_task(db_session, user_b.id, title="B's task", duration_minutes=60)

    result = ProductivityScheduler().schedule_for_user(db_session, user_a, ctx(), task_ids=[task_b.id])

    assert result.scheduled_task_ids == []
    assert result.unscheduled_task_ids == []
    assert result.priority_results == []


# --- Google Calendar failure ----------------------------------------------------

def test_google_calendar_failure_does_not_claim_success(db_session, monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "false")
    user = _make_user(db_session)
    task = _make_task(db_session, user.id, duration_minutes=60)
    # user.google_connected defaults to falsy -> create_calendar_event raises RuntimeError

    result = ProductivityScheduler().schedule_for_user(db_session, user, ctx())

    assert result.scheduled_task_ids == []
    assert result.sync_failed_task_ids == [task.id]
    db_session.refresh(task)
    assert task.google_calendar_event_id is None
    mirror = db_session.query(CalendarEvent).filter(CalendarEvent.task_id == task.id).first()
    assert mirror is None


# --- Unscheduled task ----------------------------------------------------

def test_task_beyond_horizon_is_unscheduled(db_session):
    user = _make_user(db_session)
    task = _make_task(db_session, user.id, duration_minutes=60)

    db_session.add(
        CalendarEvent(owner_id=user.id, google_event_id="ext-1", start_datetime=dt(9), end_datetime=dt(17), status="confirmed")
    )
    db_session.commit()

    result = ProductivityScheduler().schedule_for_user(db_session, user, ctx(start=date(2026, 6, 15), end=date(2026, 6, 15)))

    assert result.scheduled_task_ids == []
    assert task.id in result.unscheduled_task_ids


# --- Empty candidate set ----------------------------------------------------

def test_no_candidate_tasks_returns_empty_result(db_session):
    user = _make_user(db_session)
    result = ProductivityScheduler().schedule_for_user(db_session, user, ctx())
    assert result.scheduled_task_ids == []
    assert result.unscheduled_task_ids == []
    assert result.priority_results == []
    assert result.schedule_result.scheduled == []


# --- Determinism ----------------------------------------------------

def test_determinism_across_identical_independent_runs(monkeypatch, tmp_path):
    def build_result(db_path):
        import importlib
        import sys

        for module in ["app.config", "app.database"]:
            sys.modules.pop(module, None)
        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
        monkeypatch.setenv("SECRET_KEY", "test-secret-key")
        monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")

        import pathlib

        from alembic import command
        from alembic.config import Config

        root = pathlib.Path(__file__).resolve().parent.parent
        config = Config(str(root / "alembic.ini"))
        config.set_main_option("script_location", str(root / "migrations" / "alembic"))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        command.upgrade(config, "head")

        import app.database as database_module

        importlib.reload(database_module)
        db = database_module.SessionLocal()

        user = _make_user(db, "det@example.com")
        _make_task(db, user.id, title="A", duration_minutes=60, importance="HIGH")
        _make_task(db, user.id, title="B", duration_minutes=30, importance="LOW")

        result = ProductivityScheduler().schedule_for_user(db, user, ctx(), now=dt(8, day=15))
        db.close()
        return result

    result1 = build_result(tmp_path / "det1.db")
    result2 = build_result(tmp_path / "det2.db")

    assert [r.score for r in result1.priority_results] == [r.score for r in result2.priority_results]
    assert [(c.start_datetime, c.end_datetime) for c in result1.schedule_result.scheduled] == [
        (c.start_datetime, c.end_datetime) for c in result2.schedule_result.scheduled
    ]
    assert result1.scheduled_task_ids == result2.scheduled_task_ids
