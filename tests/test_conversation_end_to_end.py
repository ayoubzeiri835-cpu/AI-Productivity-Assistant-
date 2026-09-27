"""TICKET-22 — End-to-end coverage of the full conversational pipeline:

    HTTP request -> current user -> ConversationAgent -> IntentRouter
        -> service/agent for the classified intent -> ConversationResult

Unlike the unit/service-level tests in test_conversation_agent.py,
test_conversation_routing.py, test_task_planning.py,
test_task_prioritization_service.py, test_task_recommendation_service.py
and test_task_scheduling_service.py (which each test one layer in
isolation), this file drives the real FastAPI app end-to-end through
`POST /api/v1/conversation/` with a real (Alembic-migrated) database, for
every supported intent. No real LLM/Google Calendar call is ever made -
FakeAIProvider is injected per request via dependency_overrides, and
GOOGLE_CALENDAR_DRY_RUN=true is set wherever a schedule might commit.

This file intentionally duplicates the small app-bootstrap fixture used by
tests/test_auth_and_tasks.py (load_app/_register_and_login) rather than
importing it, matching this project's existing convention of each test
file owning its own fixture (see test_task_planning.py,
test_task_prioritization_service.py, etc.) instead of a shared conftest.
"""

import importlib
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.infrastructure.ai.factory import get_ai_provider
from app.infrastructure.ai.fake_provider import FakeAIProvider

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _migrate_to_head(database_url: str) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations" / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def load_app(monkeypatch, db_path: Path) -> TestClient:
    for module in [
        "app.config",
        "app.database",
        "app.core.security",
        "app.core.dependencies",
        "app.api.v1.auth",
        "app.api.v1.tasks",
        "app.api.v1.preferences",
        "app.api.v1.tags",
        "app.api.v1.categories",
        "app.api.v1.priorities",
        "app.api.v1.conversation",
        "app.api.v1",
        "app.main",
    ]:
        sys.modules.pop(module, None)

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("ALGORITHM", "HS256")
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")

    _migrate_to_head(f"sqlite:///{db_path}")

    import app.main as main_module

    importlib.reload(main_module)
    return TestClient(main_module.app)


def register_and_login(client: TestClient, email: str) -> dict:
    client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "full_name": "E2E User"},
    )
    response = client.post("/api/v1/auth/login", json={"email": email, "password": "secret123"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def converse(client: TestClient, headers: dict, message: str, structured_response: dict):
    """Sends one conversation message with a FakeAIProvider pre-configured
    to return `structured_response` for every generate_structured() call
    the request makes (classification, and - for intents that make a
    second, explanation-only call - that second call too, validated
    against whatever response_model that call uses)."""
    fake_provider = FakeAIProvider(structured_response=structured_response)
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        return client.post("/api/v1/conversation/", headers=headers, json={"message": message})
    finally:
        client.app.dependency_overrides.clear()


def create_task_via_api(client: TestClient, headers: dict, **overrides) -> dict:
    payload = {"title": "Task"}
    payload.update(overrides)
    response = client.post("/api/v1/tasks/", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


# --- CREATE_TASK end-to-end ----------------------------------------------------

def test_create_task_end_to_end_persists_and_is_owned_by_the_current_user(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_create_task.db")
    headers = register_and_login(client, "create@example.com")

    response = converse(
        client, headers, "add a task to write the Q4 report, it should take an hour",
        {"intent": "CREATE_TASK", "confidence": 0.95, "parameters": {"title": "Write Q4 report", "duration_minutes": 60}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["action"] == "task_created"
    assert "Write Q4 report" in body["response"]

    tasks = client.get("/api/v1/tasks/", headers=headers).json()
    assert [t["title"] for t in tasks] == ["Write Q4 report"]
    assert tasks[0]["duration_minutes"] == 60


def test_create_task_with_another_users_category_is_dropped_not_leaked(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_create_task_category.db")
    headers_a = register_and_login(client, "cat-a@example.com")
    headers_b = register_and_login(client, "cat-b@example.com")
    other_category = client.post("/api/v1/categories/", headers=headers_b, json={"name": "B's category"}).json()

    response = converse(
        client, headers_a, "add a task to write a report in that category",
        {"intent": "CREATE_TASK", "confidence": 0.9, "parameters": {"title": "Write report", "category_id": other_category["id"]}},
    )

    assert response.status_code == 200
    tasks = client.get("/api/v1/tasks/", headers=headers_a).json()
    assert tasks[0]["category_id"] is None  # the LLM-supplied foreign category id was never trusted


# --- LIST_TASKS end-to-end + isolation ----------------------------------------------------

def test_list_tasks_end_to_end_shows_only_the_current_users_tasks(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_list_tasks.db")
    headers_a = register_and_login(client, "list-a@example.com")
    headers_b = register_and_login(client, "list-b@example.com")
    create_task_via_api(client, headers_a, title="A's task")
    create_task_via_api(client, headers_b, title="B's secret task")

    response = converse(client, headers_a, "what are my tasks?", {"intent": "LIST_TASKS", "confidence": 0.9, "parameters": {}})

    assert response.status_code == 200
    body = response.json()
    assert "A's task" in body["response"]
    assert "B's secret task" not in body["response"]


# --- PLAN_GOAL end-to-end - proposal only ----------------------------------------------------

def test_plan_goal_end_to_end_proposes_without_persisting(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_plan_goal.db")
    headers = register_and_login(client, "plan@example.com")

    response = converse(
        client, headers, "help me plan launching my website",
        {"intent": "PLAN_GOAL", "confidence": 0.9, "parameters": {"goal": "Launch my website"}},
    )

    assert response.status_code == 200
    assert client.get("/api/v1/tasks/", headers=headers).json() == []  # PlannerAgent proposes, never persists


def test_plan_goal_end_to_end_optional_planner_call_failing_still_returns_200(monkeypatch, tmp_path):
    """Classification succeeds (has intent/parameters, which ConversationIntent
    needs); the SAME payload is then reused for PlannerAgent's own
    generate_structured(..., PlannerResult) call, where an invalid `tasks`
    type fails validation - proving a downstream agent's AI failure is
    handled gracefully rather than surfacing as a 502."""
    client = load_app(monkeypatch, tmp_path / "e2e_plan_goal_failure.db")
    headers = register_and_login(client, "plan-fail@example.com")

    response = converse(
        client, headers, "help me plan launching my website",
        {
            "intent": "PLAN_GOAL",
            "confidence": 0.9,
            "parameters": {"goal": "Launch my website"},
            "tasks": "not-a-list",  # ignored by ConversationIntent, fatal to PlannerResult
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "failed"


# --- PRIORITIZE_TASKS end-to-end - grounded, deterministic, isolated ----------------------------------------------------

def test_prioritize_tasks_end_to_end_reflects_the_real_priority_engine_score(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_prioritize.db")
    headers = register_and_login(client, "prioritize@example.com")
    create_task_via_api(client, headers, title="Critical task", importance="CRITICAL")

    response = converse(
        client, headers, "what should I focus on today?",
        {"intent": "PRIORITIZE_TASKS", "confidence": 0.9, "parameters": {}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "prioritized"
    assert "Critical task" in body["response"]


def test_prioritize_tasks_end_to_end_never_leaks_another_users_tasks(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_prioritize_isolation.db")
    headers_a = register_and_login(client, "prio-a@example.com")
    headers_b = register_and_login(client, "prio-b@example.com")
    create_task_via_api(client, headers_b, title="B's secret task", importance="CRITICAL")

    response = converse(
        client, headers_a, "what should I focus on today?",
        {"intent": "PRIORITIZE_TASKS", "confidence": 0.9, "parameters": {}},
    )

    assert "B's secret task" not in response.json()["response"]


def test_prioritize_tasks_optional_explanation_failure_still_returns_200(monkeypatch, tmp_path):
    """PrioritizationExplanation.summary is required - omitting it from the
    payload fails only the SmartPrioritizationAgent's own call, which
    catches AIError internally and falls back deterministically."""
    client = load_app(monkeypatch, tmp_path / "e2e_prioritize_failure.db")
    headers = register_and_login(client, "prio-fail@example.com")
    create_task_via_api(client, headers, title="Some task", importance="HIGH")

    response = converse(
        client, headers, "what should I focus on today?",
        {"intent": "PRIORITIZE_TASKS", "confidence": 0.9, "parameters": {}},  # no "summary" key
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "prioritized"
    assert "Some task" in response.json()["response"]


# --- GET_RECOMMENDATIONS end-to-end ----------------------------------------------------

def test_get_recommendations_end_to_end_is_honest_about_insufficient_history(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_recommendations.db")
    headers = register_and_login(client, "recommend@example.com")

    response = converse(
        client, headers, "any recommendations for me?",
        {"intent": "GET_RECOMMENDATIONS", "confidence": 0.9, "parameters": {}},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["action"] == "recommended"
    assert "not enough history" in body["response"].lower()


def test_get_recommendations_optional_explanation_failure_still_returns_200(monkeypatch, tmp_path):
    """RecommendationExplanations.items must be a list - an invalid type
    fails only the RecommendationAgent's own call; the deterministic
    candidates (including the always-present trend note) still come back."""
    client = load_app(monkeypatch, tmp_path / "e2e_recommendations_failure.db")
    headers = register_and_login(client, "recommend-fail@example.com")

    response = converse(
        client, headers, "any recommendations for me?",
        {"intent": "GET_RECOMMENDATIONS", "confidence": 0.9, "parameters": {}, "items": "not-a-list"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "recommended"
    assert "not enough history" in response.json()["response"].lower()


# --- SCHEDULE_TASKS end-to-end - proposal vs commit ----------------------------------------------------

def test_schedule_tasks_preview_end_to_end_never_mutates(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_schedule_preview.db")
    headers = register_and_login(client, "schedule-preview@example.com")
    create_task_via_api(client, headers, title="To schedule", duration_minutes=60)

    response = converse(
        client, headers, "when should I work on my tasks tomorrow?",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16"},
        },
    )

    assert response.status_code == 200
    assert response.json()["action"] == "schedule_proposed"
    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is None


def test_schedule_tasks_explicit_commit_false_still_never_mutates(monkeypatch, tmp_path):
    """commit_schedule explicitly set to False must behave identically to
    it being absent - both are the safe, read-only path."""
    client = load_app(monkeypatch, tmp_path / "e2e_schedule_commit_false.db")
    headers = register_and_login(client, "schedule-false@example.com")
    create_task_via_api(client, headers, title="To schedule", duration_minutes=60)

    response = converse(
        client, headers, "what would my schedule look like tomorrow?",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16", "commit_schedule": False},
        },
    )

    assert response.json()["action"] == "schedule_proposed"
    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is None


def test_schedule_tasks_explicit_commit_end_to_end_uses_the_existing_write_path(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_schedule_commit.db")
    headers = register_and_login(client, "schedule-commit@example.com")
    create_task_via_api(client, headers, title="To schedule", duration_minutes=60)

    response = converse(
        client, headers, "schedule my tasks for tomorrow",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16", "commit_schedule": True},
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "scheduled"
    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is not None


def test_schedule_tasks_optional_explanation_failure_still_returns_a_valid_schedule(monkeypatch, tmp_path):
    """SchedulingExplanation.summary is required - omitting it fails only
    SchedulerAgent's own call, which catches AIError internally and falls
    back; the deterministic scheduling proposal still comes back intact."""
    client = load_app(monkeypatch, tmp_path / "e2e_schedule_failure.db")
    headers = register_and_login(client, "schedule-fail@example.com")
    create_task_via_api(client, headers, title="To schedule", duration_minutes=60)

    response = converse(
        client, headers, "when should I work on my tasks tomorrow?",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16"},  # no "summary" key
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["action"] == "schedule_proposed"
    assert "scheduled" in response.json()["response"].lower()
    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is None  # still just a proposal


def test_schedule_tasks_isolation_another_users_task_id_is_ignored(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_schedule_isolation.db")
    headers_a = register_and_login(client, "sched-a@example.com")
    headers_b = register_and_login(client, "sched-b@example.com")
    create_task_via_api(client, headers_b, title="B's task", duration_minutes=60)

    response = converse(
        client, headers_a, "schedule my tasks for tomorrow",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16", "commit_schedule": True},
        },
    )

    assert response.status_code == 200
    b_task = client.get("/api/v1/tasks/", headers=headers_b).json()[0]
    assert b_task["start_datetime"] is None  # A's conversation must never touch B's task


# --- UNKNOWN / low-confidence safety, end-to-end ----------------------------------------------------

def test_unknown_intent_end_to_end_returns_clarification_and_mutates_nothing(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_unknown.db")
    headers = register_and_login(client, "unknown@example.com")

    response = converse(client, headers, "asdkjaslkdj", {"intent": "UNKNOWN", "confidence": 0.1, "parameters": {}})

    assert response.status_code == 200
    assert response.json()["intent"] == "UNKNOWN"
    assert client.get("/api/v1/tasks/", headers=headers).json() == []


def test_low_confidence_create_task_end_to_end_does_not_create_a_task(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_low_confidence_create.db")
    headers = register_and_login(client, "low-create@example.com")

    response = converse(
        client, headers, "maybe I should add something",
        {"intent": "CREATE_TASK", "confidence": 0.2, "parameters": {"title": "Sneaky task"}},
    )

    assert response.status_code == 200
    assert response.json()["action"] != "task_created"
    assert client.get("/api/v1/tasks/", headers=headers).json() == []


def test_low_confidence_schedule_tasks_end_to_end_does_not_mutate(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "e2e_low_confidence_schedule.db")
    headers = register_and_login(client, "low-schedule@example.com")
    create_task_via_api(client, headers, title="Task", duration_minutes=60)

    response = converse(
        client, headers, "maybe schedule stuff",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.2,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16", "commit_schedule": True},
        },
    )

    assert response.status_code == 200
    assert response.json()["action"] != "scheduled"
    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is None


# --- Full coherent multi-turn story ----------------------------------------------------

def test_full_pipeline_create_then_list_then_prioritize_then_schedule(monkeypatch, tmp_path):
    """One user, one running conversation, exercising the whole pipeline as
    a single coherent story - the acceptance-criteria scenario."""
    client = load_app(monkeypatch, tmp_path / "e2e_full_pipeline.db")
    headers = register_and_login(client, "story@example.com")

    create_response = converse(
        client, headers, "add a task to write the Q4 report, takes an hour, high importance",
        {
            "intent": "CREATE_TASK", "confidence": 0.95,
            "parameters": {"title": "Write Q4 report", "duration_minutes": 60, "importance": "HIGH"},
        },
    )
    assert create_response.json()["action"] == "task_created"

    list_response = converse(client, headers, "what are my tasks?", {"intent": "LIST_TASKS", "confidence": 0.9, "parameters": {}})
    assert "Write Q4 report" in list_response.json()["response"]

    prioritize_response = converse(
        client, headers, "what should I focus on?", {"intent": "PRIORITIZE_TASKS", "confidence": 0.9, "parameters": {}}
    )
    assert "Write Q4 report" in prioritize_response.json()["response"]

    schedule_response = converse(
        client, headers, "schedule my tasks for tomorrow",
        {
            "intent": "SCHEDULE_TASKS", "confidence": 0.9,
            "parameters": {"start_date": "2026-06-15", "end_date": "2026-06-16", "commit_schedule": True},
        },
    )
    assert schedule_response.json()["action"] == "scheduled"

    task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert task["start_datetime"] is not None
