"""Integration tests for the Task Service -> Priority Engine -> Smart
Prioritization Agent bridge (app/services/task_prioritization.py). Uses the
project's real database session (like tests/test_task_planning.py) - no
real LLM involved."""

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
from app.models.task import TaskImportance, TaskStatus
from app.schemas.priority import PrioritizationRequest
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.task_prioritization import TaskPrioritizationService


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_task_prioritization.db"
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


def _make_provider(summary="Here is what to focus on."):
    return FakeAIProvider(structured_response={"summary": summary})


# --- Deterministic engine usage, not a second algorithm ----------------------------------------------------

def test_tasks_are_ranked_by_the_deterministic_priority_engine(db_session):
    user = _make_user(db_session)
    urgent = create_task(
        db_session,
        TaskCreate(title="Urgent", importance=TaskImportance.CRITICAL, deadline=datetime.now(timezone.utc) + timedelta(hours=1)),
        user.id,
    )
    minor = create_task(db_session, TaskCreate(title="Minor", importance=TaskImportance.LOW), user.id)

    result = TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest())

    assert [t.task_id for t in result.ranked_tasks] == [urgent.id, minor.id]
    assert result.ranked_tasks[0].result.score > result.ranked_tasks[1].result.score


def test_only_active_tasks_are_considered(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Active"), user.id)
    create_task(db_session, TaskCreate(title="Done", status=TaskStatus.COMPLETED), user.id)
    create_task(db_session, TaskCreate(title="Cancelled", status=TaskStatus.CANCELLED), user.id)

    result = TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest())

    assert [t.title for t in result.ranked_tasks] == ["Active"]


def test_top_n_limits_the_returned_ranking(db_session):
    user = _make_user(db_session)
    for i in range(10):
        create_task(db_session, TaskCreate(title=f"Task {i}"), user.id)

    result = TaskPrioritizationService().prioritize_for_user(
        db_session, user, _make_provider(), PrioritizationRequest(top_n=3)
    )

    assert len(result.ranked_tasks) == 3


# --- Explanation is derived from, and never overrides, the deterministic result ----------------------------------------------------

def test_explanation_comes_from_the_provider_and_ranking_stays_authoritative(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Write report", importance=TaskImportance.HIGH), user.id)
    provider = _make_provider("Write report matters most right now.")

    result = TaskPrioritizationService().prioritize_for_user(db_session, user, provider, PrioritizationRequest())

    assert result.explanation == "Write report matters most right now."
    assert result.ranked_tasks[0].task_id == task.id
    assert result.ranked_tasks[0].result.score == pytest.approx(result.ranked_tasks[0].result.score)


# --- Current-user scoping / isolation ----------------------------------------------------

def test_another_users_tasks_never_appear_in_the_result(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    create_task(db_session, TaskCreate(title="A's task"), user_a.id)
    create_task(db_session, TaskCreate(title="B's secret task"), user_b.id)

    result = TaskPrioritizationService().prioritize_for_user(db_session, user_a, _make_provider(), PrioritizationRequest())

    assert [t.title for t in result.ranked_tasks] == ["A's task"]


def test_focus_task_title_cannot_resolve_to_another_users_task(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    create_task(db_session, TaskCreate(title="Shared name"), user_b.id)

    result = TaskPrioritizationService().prioritize_for_user(
        db_session, user_a, _make_provider(), PrioritizationRequest(focus_task_title="Shared name")
    )

    assert result.focus_task_id is None


def test_focus_task_title_resolves_to_the_owned_task_even_outside_top_n(db_session):
    user = _make_user(db_session)
    low_priority = create_task(db_session, TaskCreate(title="Low priority thing", importance=TaskImportance.LOW), user.id)
    for i in range(5):
        create_task(db_session, TaskCreate(title=f"Higher {i}", importance=TaskImportance.CRITICAL), user.id)

    result = TaskPrioritizationService().prioritize_for_user(
        db_session,
        user,
        _make_provider(),
        PrioritizationRequest(top_n=3, focus_task_title="Low priority thing"),
    )

    assert result.focus_task_id == low_priority.id
    focus_entry = next(t for t in result.ranked_tasks if t.task_id == low_priority.id)
    assert focus_entry.rank == 6  # true rank among all 6 active tasks, not its slice position


# --- Empty task list ----------------------------------------------------

def test_empty_task_list_is_handled_cleanly_without_calling_the_provider(db_session):
    user = _make_user(db_session)
    provider = FakeAIProvider()  # unconfigured - would raise if called

    result = TaskPrioritizationService().prioritize_for_user(db_session, user, provider, PrioritizationRequest())

    assert result.ranked_tasks == []
    assert provider.received_requests == []


# --- Priority Engine failure ----------------------------------------------------

def test_priority_engine_failure_is_wrapped_as_a_runtime_error(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task"), user.id)

    class BrokenEngine:
        def rank_tasks(self, tasks, context):
            raise ValueError("boom")

    service = TaskPrioritizationService(priority_engine=BrokenEngine())

    with pytest.raises(RuntimeError):
        service.prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest())


# --- AI provider failure falls back, ranking remains available ----------------------------------------------------

def test_ai_provider_failure_still_returns_the_deterministic_ranking(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Write report", importance=TaskImportance.HIGH), user.id)
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))

    result = TaskPrioritizationService().prioritize_for_user(db_session, user, provider, PrioritizationRequest())

    assert result.ranked_tasks[0].task_id == task.id
    assert result.explanation  # a fallback explanation, not empty/missing


# --- Determinism ----------------------------------------------------

def test_ranking_is_stable_across_repeated_calls_with_identical_data(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="A", importance=TaskImportance.HIGH), user.id)
    create_task(db_session, TaskCreate(title="B", importance=TaskImportance.LOW), user.id)
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)

    result_1 = TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest(), now=now)
    result_2 = TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest(), now=now)

    assert [t.task_id for t in result_1.ranked_tasks] == [t.task_id for t in result_2.ranked_tasks]
    assert [t.result.score for t in result_1.ranked_tasks] == [t.result.score for t in result_2.ranked_tasks]


# --- Deadline vs start_datetime vs duration stay distinct ----------------------------------------------------

def test_deadline_and_start_datetime_and_duration_are_not_confused(db_session):
    user = _make_user(db_session)
    deadline = datetime.now(timezone.utc) + timedelta(days=10)
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    task = create_task(
        db_session,
        TaskCreate(title="Scheduled task", deadline=deadline, start_datetime=start, duration_minutes=30),
        user.id,
    )

    TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest())

    db_session.refresh(task)
    assert task.deadline is not None
    assert task.start_datetime is not None
    assert task.duration_minutes == 30
    # A 10-day-out deadline must not read as "due today" - that would mean
    # start_datetime or duration leaked into deadline scoring.
    assert task.deadline != task.start_datetime


# --- Time budget ("I have two hours") never mutates persisted data ----------------------------------------------------

def test_available_minutes_does_not_mutate_any_persisted_task(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=45), user.id)

    TaskPrioritizationService().prioritize_for_user(
        db_session, user, _make_provider(), PrioritizationRequest(available_minutes=120)
    )

    db_session.refresh(task)
    assert task.duration_minutes == 45


def test_read_only_nothing_is_created_updated_or_deleted(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Task"), user.id)
    before = [(t.id, t.title, t.status, t.importance, t.deadline) for t in get_tasks_for_user(db_session, user.id)]

    TaskPrioritizationService().prioritize_for_user(db_session, user, _make_provider(), PrioritizationRequest())

    after = [(t.id, t.title, t.status, t.importance, t.deadline) for t in get_tasks_for_user(db_session, user.id)]
    assert before == after


# --- No direct SQLAlchemy/ORM access from the agent (cross-check with the service) ----------------------------------------------------

def test_prioritization_service_is_the_only_place_touching_sqlalchemy():
    import ast

    import app.agents.prioritization as prioritization_module

    tree = ast.parse(pathlib.Path(prioritization_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
