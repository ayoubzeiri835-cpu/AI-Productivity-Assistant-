"""Integration tests for the Conversation Agent's db-backed handlers
(app/services/conversation_routing.py). Uses the project's real database
session (like tests/test_task_planning.py) - no real LLM involved, the
FakeAIProvider passed to PLAN_GOAL is pre-configured with a plan."""

import importlib
import pathlib
import sys
from datetime import date, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config

from app.agents.base import AgentContext
from app.crud.category import create_category
from app.crud.task import create_task, get_tasks_for_user
from app.crud.user import create_user
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.models.task import TaskImportance, TaskStatus
from app.schemas.category import CategoryCreate
from app.schemas.conversation import ConversationIntentParameters, Intent
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.conversation_routing import build_default_router


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_conversation_routing.db"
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


def context() -> AgentContext:
    return AgentContext(user_id=1)


# --- CREATE_TASK ----------------------------------------------------

def test_create_task_persists_a_task_owned_by_the_current_user(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(
        Intent.CREATE_TASK,
        ConversationIntentParameters(title="Write report", duration_minutes=60),
        context(),
    )

    assert result.action == "task_created"
    tasks = get_tasks_for_user(db_session, user.id)
    assert [t.title for t in tasks] == ["Write report"]
    assert tasks[0].owner_id == user.id


def test_create_task_without_a_title_asks_for_clarification_and_persists_nothing(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.CREATE_TASK, ConversationIntentParameters(), context())

    assert result.action != "task_created"
    assert get_tasks_for_user(db_session, user.id) == []


def test_create_task_with_own_category_is_applied(db_session):
    user = _make_user(db_session)
    category = create_category(db_session, CategoryCreate(name="Work"), user.id)
    router = build_default_router(db_session, user, FakeAIProvider())

    router.route(
        Intent.CREATE_TASK,
        ConversationIntentParameters(title="Task", category_id=category.id),
        context(),
    )

    tasks = get_tasks_for_user(db_session, user.id)
    assert tasks[0].category_id == category.id


def test_create_task_with_another_users_category_is_ignored_not_rejected(db_session):
    """The LLM-provided category_id is untrusted: an invalid guess should
    not block task creation, it should just be dropped."""
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    other_category = create_category(db_session, CategoryCreate(name="Personal"), user_b.id)
    router = build_default_router(db_session, user_a, FakeAIProvider())

    result = router.route(
        Intent.CREATE_TASK,
        ConversationIntentParameters(title="Sneaky task", category_id=other_category.id),
        context(),
    )

    tasks = get_tasks_for_user(db_session, user_a.id)
    assert len(tasks) == 1
    assert tasks[0].category_id is None
    assert result.action == "task_created"


def test_create_task_with_nonexistent_category_is_ignored_not_rejected(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    router.route(
        Intent.CREATE_TASK,
        ConversationIntentParameters(title="Task", category_id=999),
        context(),
    )

    tasks = get_tasks_for_user(db_session, user.id)
    assert tasks[0].category_id is None


# --- LIST_TASKS ----------------------------------------------------

def test_list_tasks_returns_only_the_current_users_tasks(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    create_task(db_session, TaskCreate(title="A's task"), user_a.id)
    create_task(db_session, TaskCreate(title="B's task"), user_b.id)
    router = build_default_router(db_session, user_a, FakeAIProvider())

    result = router.route(Intent.LIST_TASKS, ConversationIntentParameters(), context())

    assert "A's task" in result.response
    assert "B's task" not in result.response


def test_list_tasks_with_no_tasks_says_so(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.LIST_TASKS, ConversationIntentParameters(), context())

    assert "no tasks" in result.response.lower()


# --- PLAN_GOAL ----------------------------------------------------

def test_plan_goal_proposes_tasks_without_persisting_them(db_session):
    user = _make_user(db_session)
    provider = FakeAIProvider(
        structured_response={"tasks": [{"title": "Outline presentation", "duration_minutes": 30}]}
    )
    router = build_default_router(db_session, user, provider)

    result = router.route(Intent.PLAN_GOAL, ConversationIntentParameters(goal="Prepare my presentation"), context())

    assert result.action == "plan_proposed"
    assert "Outline presentation" in result.response
    assert get_tasks_for_user(db_session, user.id) == []


def test_plan_goal_without_a_goal_asks_for_clarification(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.PLAN_GOAL, ConversationIntentParameters(), context())

    assert result.action != "plan_proposed"


def test_plan_goal_surfaces_a_provider_failure_as_a_conversation_result_not_an_exception(db_session):
    user = _make_user(db_session)
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    router = build_default_router(db_session, user, provider)

    result = router.route(Intent.PLAN_GOAL, ConversationIntentParameters(goal="Launch my website"), context())

    assert result.action == "failed"


# --- PRIORITIZE_TASKS ----------------------------------------------------

def test_prioritize_tasks_ranks_active_tasks_only(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Active", importance=TaskImportance.HIGH), user.id)
    done = create_task(db_session, TaskCreate(title="Done", status=TaskStatus.COMPLETED), user.id)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.PRIORITIZE_TASKS, ConversationIntentParameters(), context())

    assert "Active" in result.response
    assert "Done" not in result.response
    assert done.status == TaskStatus.COMPLETED


def test_prioritize_tasks_with_no_active_tasks_says_so(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.PRIORITIZE_TASKS, ConversationIntentParameters(), context())

    assert "no active tasks" in result.response.lower()


def test_prioritize_tasks_includes_the_ai_explanation_when_the_provider_succeeds(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Write report", importance=TaskImportance.HIGH), user.id)
    provider = FakeAIProvider(structured_response={"summary": "Focus on the report - it's important."})
    router = build_default_router(db_session, user, provider)

    result = router.route(Intent.PRIORITIZE_TASKS, ConversationIntentParameters(), context())

    assert "Focus on the report - it's important." in result.response
    assert "Write report" in result.response
    assert result.action == "prioritized"


def test_prioritize_tasks_resolves_a_focus_task_title_end_to_end(db_session):
    user = _make_user(db_session)
    create_task(db_session, TaskCreate(title="Write report", importance=TaskImportance.HIGH), user.id)
    create_task(db_session, TaskCreate(title="Clean desk", importance=TaskImportance.LOW), user.id)
    provider = FakeAIProvider(structured_response={"summary": "It's due soon and important."})
    router = build_default_router(db_session, user, provider)

    result = router.route(
        Intent.PRIORITIZE_TASKS,
        ConversationIntentParameters(focus_task_title="write report"),
        context(),
    )

    sent_message = provider.received_requests[0].messages[1].content
    assert "specifically asked about" in sent_message
    assert "Write report" in sent_message


def test_prioritize_tasks_available_minutes_reaches_the_agent_without_mutating_tasks(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="Task", duration_minutes=45), user.id)
    provider = FakeAIProvider(structured_response={"summary": "That fits your time."})
    router = build_default_router(db_session, user, provider)

    router.route(
        Intent.PRIORITIZE_TASKS,
        ConversationIntentParameters(available_minutes=120),
        context(),
    )

    sent_message = provider.received_requests[0].messages[1].content
    assert "120 minutes" in sent_message
    db_session.refresh(task)
    assert task.duration_minutes == 45


# --- SCHEDULE_TASKS ----------------------------------------------------

def test_schedule_tasks_without_a_date_range_asks_for_clarification(db_session):
    user = _make_user(db_session)
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(Intent.SCHEDULE_TASKS, ConversationIntentParameters(), context())

    assert result.action != "scheduled"


def test_schedule_tasks_without_commit_proposes_without_mutating(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="To schedule", duration_minutes=60), user.id)
    today = date.today()
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(
        Intent.SCHEDULE_TASKS,
        ConversationIntentParameters(start_date=today, end_date=today + timedelta(days=3)),
        context(),
    )

    assert result.action == "schedule_proposed"
    db_session.refresh(task)
    assert task.start_datetime is None  # a proposal never mutates the task


def test_schedule_tasks_with_commit_schedules_active_tasks(db_session):
    user = _make_user(db_session)
    task = create_task(db_session, TaskCreate(title="To schedule", duration_minutes=60), user.id)
    today = date.today()
    router = build_default_router(db_session, user, FakeAIProvider())

    result = router.route(
        Intent.SCHEDULE_TASKS,
        ConversationIntentParameters(start_date=today, end_date=today + timedelta(days=3), commit_schedule=True),
        context(),
    )

    assert result.action == "scheduled"
    db_session.refresh(task)
    assert task.start_datetime is not None
