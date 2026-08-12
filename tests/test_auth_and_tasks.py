import importlib
import sys
from pathlib import Path

from fastapi.testclient import TestClient


def load_app(monkeypatch, db_path: Path):
    for module in [
        "app.config",
        "app.database",
        "app.core.security",
        "app.core.dependencies",
        "app.api.v1.auth",
        "app.api.v1.tasks",
        "app.api.v1.preferences",
        "app.main",
    ]:
        sys.modules.pop(module, None)

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("ALGORITHM", "HS256")

    import app.main as main_module

    importlib.reload(main_module)
    return TestClient(main_module.app)


def test_register_login_and_create_task(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_app.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={
            "email": "user@example.com",
            "password": "secret123",
            "full_name": "Test User",
        },
    )
    assert register_response.status_code == 200, register_response.text

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": "secret123"},
    )
    assert login_response.status_code == 200, login_response.text
    token = login_response.json()["access_token"]
    assert token

    task_response = client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Write plan", "description": "Draft implementation notes"},
    )

    assert task_response.status_code == 201, task_response.text
    body = task_response.json()
    assert body["title"] == "Write plan"
    assert body["owner_id"] == 1


def test_tasks_are_scoped_to_the_authenticated_user(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_scope.db")

    first_user = client.post(
        "/api/v1/auth/register",
        json={"email": "first@example.com", "password": "secret123", "full_name": "First User"},
    )
    second_user = client.post(
        "/api/v1/auth/register",
        json={"email": "second@example.com", "password": "secret123", "full_name": "Second User"},
    )
    assert first_user.status_code == 200
    assert second_user.status_code == 200

    first_login = client.post(
        "/api/v1/auth/login",
        json={"email": "first@example.com", "password": "secret123"},
    )
    second_login = client.post(
        "/api/v1/auth/login",
        json={"email": "second@example.com", "password": "secret123"},
    )

    first_token = first_login.json()["access_token"]
    second_token = second_login.json()["access_token"]

    client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {first_token}"},
        json={"title": "User one task"},
    )

    second_list = client.get(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {second_token}"},
    )

    assert second_list.status_code == 200
    assert second_list.json() == []


def test_google_login_endpoint_returns_authorization_url(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_google_login.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "google@example.com", "password": "secret123", "full_name": "Google User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "google@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    response = client.get(
        "/api/v1/auth/google/login",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert "authorization_url" in response.json()
    assert "accounts.google.com" in response.json()["authorization_url"]


def test_google_login_returns_400_when_oauth_is_not_configured(monkeypatch, tmp_path):
    monkeypatch.delenv("GOOGLE_CALENDAR_DRY_RUN", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    client = load_app(monkeypatch, tmp_path / "test_google_login_error.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "oauth-error@example.com", "password": "secret123", "full_name": "OAuth Error User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "oauth-error@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    response = client.get(
        "/api/v1/auth/google/login",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 400
    assert "configured" in response.json()["detail"].lower()


def test_calendar_event_creation_uses_dry_run_when_not_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_calendar_event.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "calendar@example.com", "password": "secret123", "full_name": "Calendar User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "calendar@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    task_response = client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Plan sprint", "description": "Discuss roadmap"},
    )
    assert task_response.status_code == 201
    task_id = task_response.json()["id"]

    connection_response = client.get(
        "/api/v1/auth/google/status",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert connection_response.status_code == 200

    calendar_response = client.post(
        f"/api/v1/tasks/{task_id}/calendar",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert calendar_response.status_code == 200
    body = calendar_response.json()
    assert body["summary"] == "Plan sprint"
    assert body["status"] == "created"


def test_google_callback_returns_400_when_oauth_is_not_configured(monkeypatch, tmp_path):
    monkeypatch.delenv("GOOGLE_CALENDAR_DRY_RUN", raising=False)
    client = load_app(monkeypatch, tmp_path / "test_callback_error.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "callback@example.com", "password": "secret123", "full_name": "Callback User"},
    )
    assert register_response.status_code == 200

    response = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "test-code", "state": "callback@example.com"},
    )

    assert response.status_code == 400
    assert "configured" in response.json()["detail"].lower()
