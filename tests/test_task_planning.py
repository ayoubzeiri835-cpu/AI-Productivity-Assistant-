"""Task Service integration tests for the Planner -> Task Service bridge
(app/services/task_planning.py). Uses the project's real database session
(like tests/test_productivity_scheduler.py) - no real LLM involved, since
these tests start from an already-built PlannerResult."""

import importlib
import pathlib
import sys

import pytest
from alembic import command
from alembic.config import Config

from app.crud.category import create_category
from app.crud.task import create_task
from app.crud.user import create_user
from app.schemas.category import CategoryCreate
from app.schemas.planner import PlannedTask, PlannerResult
from app.schemas.task import TaskCreate
from app.schemas.user import UserCreate
from app.services.task_planning import create_tasks_from_plan


@pytest.fixture
def db_session(monkeypatch, tmp_path):
    for module in ["app.config", "app.database"]:
        sys.modules.pop(module, None)

    db_path = tmp_path / "test_task_planning.db"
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


# --- Happy path ----------------------------------------------------

def test_creates_a_task_per_planned_task_with_server_side_ownership(db_session):
    user = _make_user(db_session)
    plan = PlannerResult(
        tasks=[
            PlannedTask(title="Outline", duration_minutes=30),
            PlannedTask(title="Slides", duration_minutes=90),
        ]
    )

    created = create_tasks_from_plan(db_session, user.id, plan)

    assert len(created) == 2
    assert {t.title for t in created} == {"Outline", "Slides"}
    assert all(t.owner_id == user.id for t in created)


def test_dependency_indices_resolve_to_real_task_ids(db_session):
    user = _make_user(db_session)
    plan = PlannerResult(
        tasks=[
            PlannedTask(title="Outline", duration_minutes=30),
            PlannedTask(title="Slides", duration_minutes=90, depends_on_index=[0]),
        ]
    )

    created = create_tasks_from_plan(db_session, user.id, plan)

    outline, slides = created
    db_session.refresh(slides)
    assert [d.id for d in slides.dependencies] == [outline.id]


def test_deadline_and_importance_are_persisted(db_session):
    from datetime import datetime, timezone

    from app.models.task import TaskImportance

    user = _make_user(db_session)
    deadline = datetime(2026, 6, 19, 17, 0, tzinfo=timezone.utc)
    plan = PlannerResult(
        tasks=[PlannedTask(title="Finish report", duration_minutes=60, deadline=deadline, importance=TaskImportance.HIGH)]
    )

    created = create_tasks_from_plan(db_session, user.id, plan)

    assert created[0].deadline is not None
    assert created[0].importance == TaskImportance.HIGH


# --- Category ownership ----------------------------------------------------

def test_own_category_is_applied(db_session):
    user = _make_user(db_session)
    category = create_category(db_session, CategoryCreate(name="Work"), user.id)
    plan = PlannerResult(tasks=[PlannedTask(title="Task", duration_minutes=30, category_id=category.id)])

    created = create_tasks_from_plan(db_session, user.id, plan)

    assert created[0].category_id == category.id


def test_another_users_category_is_rejected_and_nothing_is_created(db_session):
    user_a = _make_user(db_session, "a@example.com")
    user_b = _make_user(db_session, "b@example.com")
    other_category = create_category(db_session, CategoryCreate(name="Personal"), user_b.id)

    plan = PlannerResult(
        tasks=[
            PlannedTask(title="Legit task", duration_minutes=30),
            PlannedTask(title="Sneaky task", duration_minutes=30, category_id=other_category.id),
        ]
    )

    with pytest.raises(ValueError):
        create_tasks_from_plan(db_session, user_a.id, plan)

    from app.crud.task import get_tasks_for_user

    assert get_tasks_for_user(db_session, user_a.id) == []


def test_nonexistent_category_is_rejected(db_session):
    user = _make_user(db_session)
    plan = PlannerResult(tasks=[PlannedTask(title="Task", duration_minutes=30, category_id=999)])

    with pytest.raises(ValueError):
        create_tasks_from_plan(db_session, user.id, plan)


# --- No direct ORM access from the agent ----------------------------------------------------

def test_planner_agent_module_does_not_import_sqlalchemy():
    import ast

    import app.agents.planner as planner_module

    tree = ast.parse(pathlib.Path(planner_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
