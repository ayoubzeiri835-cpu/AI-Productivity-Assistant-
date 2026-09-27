"""Integration tests for the ProductivityScheduler -> Scheduler Agent
bridge (app/services/task_scheduling.py), plus the underlying
preview_for_user/schedule_for_user split on ProductivityScheduler itself
(app/services/productivity_scheduler.py, extended by TICKET-21). Uses the
project's real database session (like tests/test_productivity_scheduler.py)
- no real LLM involved, calendar writes go through GOOGLE_CALENDAR_DRY_RUN."""

import importlib
import pathlib
import sys
from datetime import date, datetime, time, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config

from app.crud.task import create_task, get_tasks_for_user
from app.crud.user import create_user
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.models.calendar_event import CalendarEvent
from app.schemas.scheduling import SchedulingContext
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.productivity_scheduler import ProductivityScheduler
from app.services.scheduling_engine import EarliestDeadlineFirstStrategy
from app.services.task_scheduling import TaskSchedulingService


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_task_scheduling.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")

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


def _provider(summary="Here is the scheduling result."):
    return FakeAIProvider(structured_response={"summary": summary})


def ctx(start, end, work_start=time(9, 0), work_end=time(17, 0)) -> SchedulingContext:
    return SchedulingContext(start_date=start, end_date=end, working_hours_start=work_start, working_hours_end=work_end)


# --- Delegation to the deterministic Scheduling Engine, not a second algorithm ----------------------------------------------------

def test_scheduler_agent_delegates_slot_allocation_to_the_scheduling_engine(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today + timedelta(days=1)))

    assert result.scheduled_task_ids == [task.id]
    assert result.schedule_result.scheduled[0].task_id == task.id
    assert result.schedule_result.scheduled[0].start_datetime is not None


def test_priority_based_scheduling_uses_the_existing_priority_engine(db_session):
    from app.models.task import TaskImportance

    user = _make_user(db_session)
    urgent = create_task(db_session, TaskCreate(title="Urgent", duration_minutes=60, importance=TaskImportance.CRITICAL), user.id)
    minor = create_task(db_session, TaskCreate(title="Minor", duration_minutes=60, importance=TaskImportance.LOW), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    assert len(result.priority_results) == 2
    urgent_score = next(r.score for r in result.priority_results if r.task_id == urgent.id)
    minor_score = next(r.score for r in result.priority_results if r.task_id == minor.id)
    assert urgent_score > minor_score
    # The higher-priority task should be the one placed first (earlier start).
    starts = {c.task_id: c.start_datetime for c in result.schedule_result.scheduled}
    assert starts[urgent.id] <= starts[minor.id]


def test_earliest_deadline_first_strategy_is_reused_not_reimplemented(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    later = create_task(db_session, TaskCreate(title="Later deadline", duration_minutes=60, deadline=now + timedelta(days=5)), user.id)
    sooner = create_task(db_session, TaskCreate(title="Sooner deadline", duration_minutes=60, deadline=now + timedelta(hours=6)), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(
        db_session, user, _provider(), ctx(today, today), strategy=EarliestDeadlineFirstStrategy()
    )

    starts = {c.task_id: c.start_datetime for c in result.schedule_result.scheduled}
    assert starts[sooner.id] <= starts[later.id]


# --- Calendar busy periods respected ----------------------------------------------------

def test_calendar_busy_periods_are_respected(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()
    busy_start = datetime.combine(today, time(9, 0), tzinfo=timezone.utc)
    busy_end = datetime.combine(today, time(16, 0), tzinfo=timezone.utc)
    db_session.add(CalendarEvent(owner_id=user.id, google_event_id="busy", start_datetime=busy_start, end_datetime=busy_end))
    db_session.commit()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    assert result.scheduled_task_ids == [task.id]
    placed = result.schedule_result.scheduled[0]
    assert placed.start_datetime >= busy_end  # placed after the busy block, not inside it


def test_touching_interval_boundaries_are_not_conflicts(db_session):
    """A calendar event ending exactly when a task's slot would start (or
    vice versa) must not be treated as a conflict - this is the existing
    Conflict Detection half-open-interval rule, reused unchanged."""
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()
    # Busy block ends exactly at 09:00 - the task should be placeable
    # starting exactly at 09:00 without being flagged as a conflict.
    busy_start = datetime.combine(today, time(0, 0), tzinfo=timezone.utc)
    busy_end = datetime.combine(today, time(9, 0), tzinfo=timezone.utc)
    db_session.add(CalendarEvent(owner_id=user.id, google_event_id="busy", start_datetime=busy_start, end_datetime=busy_end))
    db_session.commit()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    assert result.conflicts == []
    assert len(result.schedule_result.scheduled) == 1


# --- Deadline vs start time remain distinct ----------------------------------------------------

def test_deadline_and_proposed_start_time_remain_distinct(db_session):
    user = _make_user(db_session)
    deadline = datetime.now(timezone.utc) + timedelta(days=10)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60, deadline=deadline), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today + timedelta(days=1)))

    placed = result.schedule_result.scheduled[0]
    assert placed.start_datetime != task.deadline
    db_session.refresh(task)
    # SQLite strips tzinfo on round-trip (a known, accepted quirk) - compare
    # the naive value, the point here is the deadline itself was untouched.
    assert task.deadline.replace(tzinfo=timezone.utc) == deadline


# --- Duration respected ----------------------------------------------------

def test_task_duration_determines_the_proposed_slot_length(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=90), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    placed = result.schedule_result.scheduled[0]
    assert (placed.end_datetime - placed.start_datetime) == timedelta(minutes=90)
    assert task.duration_minutes == 90  # unchanged


# --- Dependencies respected ----------------------------------------------------

def test_dependent_task_is_scheduled_after_its_dependency(db_session):
    from app.crud.task import update_task
    from app.schemas.task import TaskUpdate

    user = _make_user(db_session)
    dependency = create_task(db_session, TaskCreate(title="First", duration_minutes=60), user.id)
    dependent = create_task(db_session, TaskCreate(title="Second", duration_minutes=60), user.id)
    update_task(db_session, dependent, TaskUpdate(dependencies=[dependency.id]))
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    starts = {c.task_id: c.start_datetime for c in result.schedule_result.scheduled}
    ends = {c.task_id: c.end_datetime for c in result.schedule_result.scheduled}
    assert starts[dependent.id] >= ends[dependency.id]


# --- Unscheduled / impossible constraints ----------------------------------------------------

def test_task_too_long_for_the_window_is_reported_as_unscheduled(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Huge task", duration_minutes=1000), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today))

    assert task.id in result.unscheduled_task_ids
    assert result.scheduled_task_ids == []


# --- Proposal (commit=False) never mutates ----------------------------------------------------

def test_preview_mode_never_mutates_a_task_or_creates_a_calendar_event(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), commit=False)

    assert result.scheduled_task_ids == [task.id]  # proposal still reports what would happen
    db_session.refresh(task)
    assert task.start_datetime is None
    assert task.google_calendar_event_id is None
    assert db_session.query(CalendarEvent).count() == 0


def test_commit_mode_uses_the_existing_write_through_path(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), commit=True)

    assert result.scheduled_task_ids == [task.id]
    db_session.refresh(task)
    assert task.start_datetime is not None
    # GOOGLE_CALENDAR_DRY_RUN intentionally never persists a dry-run id
    # (existing TICKET-10 behavior) - what matters here is that the write-
    # through path actually ran without error and reported no sync failure.
    assert result.sync_failed_task_ids == []


def test_preview_and_commit_produce_the_same_schedule(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()
    now = datetime(2026, 6, 15, 8, 0, tzinfo=timezone.utc)

    preview = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), commit=False, now=now)
    committed = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), commit=True, now=now)

    assert preview.schedule_result.scheduled == committed.schedule_result.scheduled


# --- Current-user isolation ----------------------------------------------------

def test_another_users_tasks_and_calendar_never_leak_into_the_schedule(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    create_task(db_session, TaskCreate(title="A's task", duration_minutes=60), user_a.id)
    secret_task = create_task(db_session, TaskCreate(title="B's secret task", duration_minutes=60), user_b.id)
    today = date.today()
    db_session.add(
        CalendarEvent(
            owner_id=user_b.id,
            google_event_id="b-event",
            start_datetime=datetime.combine(today, time(9, 0), tzinfo=timezone.utc),
            end_datetime=datetime.combine(today, time(17, 0), tzinfo=timezone.utc),
        )
    )
    db_session.commit()

    result = TaskSchedulingService().schedule_for_user(db_session, user_a, _provider(), ctx(today, today))

    assert secret_task.id not in result.scheduled_task_ids
    assert secret_task.id not in result.unscheduled_task_ids
    # B's all-day busy block must not have blocked A's own scheduling.
    assert len(result.schedule_result.scheduled) == 1


def test_task_ids_belonging_to_another_user_are_ignored_not_scheduled(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    other_task = create_task(db_session, TaskCreate(title="B's task", duration_minutes=60), user_b.id)
    today = date.today()

    result = TaskSchedulingService().schedule_for_user(
        db_session, user_a, _provider(), ctx(today, today), task_ids=[other_task.id]
    )

    assert result.scheduled_task_ids == []
    assert result.schedule_result.scheduled == []


# --- Scheduling Engine / Priority Engine failure ----------------------------------------------------

def test_scheduler_failure_is_wrapped_as_a_runtime_error(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()

    class BrokenScheduler:
        def preview_for_user(self, *args, **kwargs):
            raise ValueError("boom")

        def schedule_for_user(self, *args, **kwargs):
            raise ValueError("boom")

    service = TaskSchedulingService(scheduler=BrokenScheduler())

    with pytest.raises(RuntimeError):
        service.schedule_for_user(db_session, user, _provider(), ctx(today, today))


# --- AI provider failure survives with a valid deterministic schedule ----------------------------------------------------

def test_ai_provider_failure_still_returns_a_valid_deterministic_schedule(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=60), user.id)
    today = date.today()
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))

    result = TaskSchedulingService().schedule_for_user(db_session, user, provider, ctx(today, today))

    assert result.scheduled_task_ids == [task.id]
    assert result.explanation  # a fallback explanation, not empty/missing


# --- Determinism ----------------------------------------------------

def test_identical_inputs_produce_the_same_schedule(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="A", duration_minutes=60), user.id)
    create_task(db_session, TaskCreate(title="B", duration_minutes=30), user.id)
    today = date.today()
    now = datetime(2026, 6, 15, 8, 0, tzinfo=timezone.utc)

    result_1 = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), now=now)
    result_2 = TaskSchedulingService().schedule_for_user(db_session, user, _provider(), ctx(today, today), now=now)

    assert result_1.schedule_result.scheduled == result_2.schedule_result.scheduled
    assert result_1.scheduled_task_ids == result_2.scheduled_task_ids


# --- No direct SQLAlchemy/Google Calendar access from the agent ----------------------------------------------------

def test_scheduler_agent_module_has_no_sqlalchemy_or_google_import():
    import ast

    import app.agents.scheduler as scheduler_module

    tree = ast.parse(pathlib.Path(scheduler_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any("google" in name.lower() for name in imported_names)
