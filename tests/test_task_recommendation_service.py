"""Integration tests for the Task/Calendar Service -> Priority/Scheduling
Engine -> Recommendation Agent bridge
(app/services/task_recommendation.py). Uses the project's real database
session (like tests/test_task_prioritization_service.py) - no real LLM
involved, no real Google Calendar call (GOOGLE_CALENDAR_DRY_RUN is not
even needed here since this service never calls the Calendar Service)."""

import importlib
import pathlib
import sys
from datetime import datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config

from app.crud.task import create_task, get_tasks_for_user
from app.crud.user import create_user
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.models.calendar_event import CalendarEvent
from app.models.task import TaskImportance, TaskStatus
from app.schemas.recommendation import RecommendationType
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.task_recommendation import TaskRecommendationService


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_task_recommendation.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")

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


def _provider():
    return FakeAIProvider(structured_response={"items": []})


def _types(result):
    return {r.type for r in result.recommendations}


# --- Grounded in real task/calendar context ----------------------------------------------------

def test_focus_next_uses_the_deterministic_priority_engine_not_a_second_algorithm(db_session):
    user = _make_user(db_session)
    urgent = create_task(
        db_session,
        TaskCreate(title="Urgent", importance=TaskImportance.CRITICAL, deadline=datetime.now(timezone.utc) + timedelta(hours=1)),
        user.id,
    )
    create_task(db_session, TaskCreate(title="Minor", importance=TaskImportance.LOW), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider())

    focus = next(r for r in result.recommendations if r.type == RecommendationType.FOCUS_NEXT.value)
    assert focus.task_id == urgent.id
    assert focus.score is not None  # the real Priority Engine score, not an AI-invented number


def test_only_active_tasks_are_considered_for_focus_next(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Done", status=TaskStatus.COMPLETED, importance=TaskImportance.CRITICAL), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider())

    assert RecommendationType.FOCUS_NEXT.value not in _types(result)
    assert RecommendationType.GENERAL.value in _types(result)


# --- Postponed/overdue tasks ----------------------------------------------------

def test_overdue_tasks_are_surfaced_as_postponed(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    overdue = create_task(db_session, TaskCreate(title="Late report", deadline=now - timedelta(days=3)), user.id)
    create_task(db_session, TaskCreate(title="Not due yet", deadline=now + timedelta(days=10)), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    postponed = [r for r in result.recommendations if r.type == RecommendationType.POSTPONED_TASK.value]
    assert [r.task_id for r in postponed] == [overdue.id]
    assert "3 day" in postponed[0].description


def test_postponed_tasks_are_capped_and_ordered_by_most_overdue_first(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    for i in range(5):
        create_task(db_session, TaskCreate(title=f"Overdue {i}", deadline=now - timedelta(days=i + 1)), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    postponed = [r for r in result.recommendations if r.type == RecommendationType.POSTPONED_TASK.value]
    assert len(postponed) == 3
    assert "Overdue 4" in postponed[0].title  # most overdue (5 days) first


# --- Deep work respects actual scheduling/calendar context ----------------------------------------------------

def test_deep_work_is_proposed_when_a_real_open_slot_exists(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Write chapter", duration_minutes=120), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider())

    deep_work = [r for r in result.recommendations if r.type == RecommendationType.DEEP_WORK.value]
    assert len(deep_work) == 1
    assert deep_work[0].task_id == task.id


def test_deep_work_is_not_proposed_when_the_calendar_is_fully_booked(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Write chapter", duration_minutes=120), user.id)
    now = datetime.now(timezone.utc)
    today = now.date()
    # Block the entire working day (09:00-17:00 UTC) with a calendar event.
    busy_start = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc).replace(hour=0)
    busy_end = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc).replace(hour=23, minute=59)
    db_session.add(
        CalendarEvent(owner_id=user.id, google_event_id="busy-all-day", start_datetime=busy_start, end_datetime=busy_end)
    )
    db_session.commit()

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    # Must not claim an opportunity exists when the engine found no slot.
    assert RecommendationType.DEEP_WORK.value not in _types(result)


def test_deep_work_is_not_proposed_for_tasks_below_the_duration_threshold(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Quick task", duration_minutes=15), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider())

    assert RecommendationType.DEEP_WORK.value not in _types(result)


# --- Scheduling opportunity ----------------------------------------------------

def test_scheduling_opportunity_flags_unscheduled_near_term_deadlines(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    soon = create_task(db_session, TaskCreate(title="Prep slides", deadline=now + timedelta(hours=20)), user.id)
    create_task(db_session, TaskCreate(title="Already scheduled", deadline=now + timedelta(hours=20), start_datetime=now + timedelta(hours=2)), user.id)
    create_task(db_session, TaskCreate(title="Far out", deadline=now + timedelta(days=30)), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    opportunities = [r for r in result.recommendations if r.type == RecommendationType.SCHEDULING_OPPORTUNITY.value]
    assert [r.task_id for r in opportunities] == [soon.id]


# --- Productivity trend: no fabricated statistics ----------------------------------------------------

def test_productivity_trend_is_always_the_honest_no_history_message(db_session):
    user = _make_user(db_session)
    for i in range(20):
        create_task(db_session, TaskCreate(title=f"Task {i}", status=TaskStatus.COMPLETED), user.id)

    result = TaskRecommendationService().recommend_for_user(db_session, user, _provider())

    trend = next(r for r in result.recommendations if r.type == RecommendationType.PRODUCTIVITY_TREND.value)
    assert trend.description == "There isn't enough history yet to identify a reliable productivity trend."
    assert "%" not in trend.description
    assert not any(char.isdigit() for char in trend.description)


# --- Empty data ----------------------------------------------------

def test_no_tasks_returns_general_and_trend_candidates_only(db_session):
    user = _make_user(db_session)

    result = TaskRecommendationService().recommend_for_user(db_session, user, FakeAIProvider())

    assert _types(result) == {RecommendationType.GENERAL.value, RecommendationType.PRODUCTIVITY_TREND.value}
    assert FakeAIProvider  # no LLM call needed for a general/trend-only result


def test_no_tasks_does_not_call_the_provider(db_session):
    user = _make_user(db_session)
    provider = FakeAIProvider()  # unconfigured - would raise if called

    TaskRecommendationService().recommend_for_user(db_session, user, provider)

    assert provider.received_requests == []


# --- Current-user isolation ----------------------------------------------------

def test_another_users_tasks_and_calendar_never_leak_into_recommendations(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    create_task(db_session, TaskCreate(title="A's task"), user_a.id)
    now = datetime.now(timezone.utc)
    secret_task = create_task(db_session, TaskCreate(title="B's secret overdue task", deadline=now - timedelta(days=1)), user_b.id)
    db_session.add(
        CalendarEvent(
            owner_id=user_b.id,
            google_event_id="b-event",
            start_datetime=now,
            end_datetime=now + timedelta(hours=1),
        )
    )
    db_session.commit()

    result = TaskRecommendationService().recommend_for_user(db_session, user_a, _provider(), now=now)

    assert not any(r.task_id == secret_task.id for r in result.recommendations)
    assert not any("secret" in (r.title + (r.description or "")).lower() for r in result.recommendations)


# --- Priority Engine failure ----------------------------------------------------

def test_priority_engine_failure_is_wrapped_as_a_runtime_error(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task"), user.id)

    class BrokenEngine:
        def rank_tasks(self, tasks, context):
            raise ValueError("boom")

    service = TaskRecommendationService(priority_engine=BrokenEngine())

    with pytest.raises(RuntimeError):
        service.recommend_for_user(db_session, user, _provider())


# --- Read-only ----------------------------------------------------

def test_recommendations_never_mutate_tasks_or_calendar_events(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    create_task(db_session, TaskCreate(title="Overdue", deadline=now - timedelta(days=1)), user.id)
    create_task(db_session, TaskCreate(title="Deep work candidate", duration_minutes=120), user.id)
    before_tasks = [(t.id, t.status, t.deadline, t.start_datetime, t.google_calendar_event_id) for t in get_tasks_for_user(db_session, user.id)]
    before_events = db_session.query(CalendarEvent).count()

    TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    after_tasks = [(t.id, t.status, t.deadline, t.start_datetime, t.google_calendar_event_id) for t in get_tasks_for_user(db_session, user.id)]
    after_events = db_session.query(CalendarEvent).count()
    assert before_tasks == after_tasks
    assert before_events == after_events == 0


# --- Determinism ----------------------------------------------------

def test_deterministic_candidates_are_stable_across_repeated_calls(db_session):
    user = _make_user(db_session)
    now = datetime.now(timezone.utc)
    create_task(db_session, TaskCreate(title="A", importance=TaskImportance.HIGH, deadline=now - timedelta(days=1)), user.id)
    create_task(db_session, TaskCreate(title="B", duration_minutes=120), user.id)

    result_1 = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)
    result_2 = TaskRecommendationService().recommend_for_user(db_session, user, _provider(), now=now)

    facts_1 = [(r.type, r.task_id, r.score) for r in result_1.recommendations]
    facts_2 = [(r.type, r.task_id, r.score) for r in result_2.recommendations]
    assert facts_1 == facts_2


# --- Application-service failure ----------------------------------------------------

def test_task_service_failure_is_wrapped_as_a_runtime_error(db_session, monkeypatch):
    user = _make_user(db_session)

    def broken_get_tasks_for_user(db, owner_id):
        raise RuntimeError("db exploded")

    monkeypatch.setattr("app.services.task_recommendation.get_tasks_for_user", broken_get_tasks_for_user)

    with pytest.raises(RuntimeError):
        TaskRecommendationService().recommend_for_user(db_session, user, _provider())


# --- No direct SQLAlchemy access from the agent ----------------------------------------------------

def test_recommendation_agent_module_has_no_sqlalchemy_import():
    import ast

    import app.agents.recommendation as recommendation_module

    tree = ast.parse(pathlib.Path(recommendation_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
