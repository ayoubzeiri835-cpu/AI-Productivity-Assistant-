import importlib
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _migrate_to_head(database_url: str) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations" / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


def load_app(monkeypatch, db_path: Path):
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

    _migrate_to_head(f"sqlite:///{db_path}")

    import app.main as main_module

    importlib.reload(main_module)
    return TestClient(main_module.app)


def _register_and_login(client, email: str) -> dict:
    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "full_name": "Test User"},
    )
    assert register_response.status_code == 200, register_response.text
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": "secret123"})
    token = login_response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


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


def test_create_task_with_deadline_persists_and_returns_it(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_deadline_create.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "deadline@example.com", "password": "secret123", "full_name": "Deadline User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "deadline@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    task_response = client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "title": "Finish report",
            "start_datetime": "2026-09-01T09:00:00+00:00",
            "deadline": "2026-09-05T17:00:00+00:00",
        },
    )

    assert task_response.status_code == 201, task_response.text
    body = task_response.json()
    assert body["deadline"].startswith("2026-09-05T17:00:00")
    assert body["start_datetime"].startswith("2026-09-01T09:00:00")


def test_create_task_without_deadline_returns_null(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_deadline_absent.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "nodeadline@example.com", "password": "secret123", "full_name": "No Deadline User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "nodeadline@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    task_response = client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Task without deadline"},
    )

    assert task_response.status_code == 201, task_response.text
    assert task_response.json()["deadline"] is None


def test_updating_deadline_does_not_change_start_datetime(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_deadline_update.db")

    register_response = client.post(
        "/api/v1/auth/register",
        json={"email": "deadlineupdate@example.com", "password": "secret123", "full_name": "Deadline Update User"},
    )
    assert register_response.status_code == 200

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "deadlineupdate@example.com", "password": "secret123"},
    )
    token = login_response.json()["access_token"]

    task_response = client.post(
        "/api/v1/tasks/",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Ship feature", "start_datetime": "2026-09-01T09:00:00+00:00"},
    )
    task_id = task_response.json()["id"]
    assert task_response.json()["deadline"] is None

    update_response = client.put(
        f"/api/v1/tasks/{task_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"deadline": "2026-09-10T12:00:00+00:00"},
    )

    assert update_response.status_code == 200, update_response.text
    body = update_response.json()
    assert body["deadline"].startswith("2026-09-10T12:00:00")
    assert body["start_datetime"].startswith("2026-09-01T09:00:00")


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


def test_task_importance_defaults_to_null(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_importance_default.db")
    headers = _register_and_login(client, "importance-default@example.com")

    response = client.post("/api/v1/tasks/", headers=headers, json={"title": "No importance set"})

    assert response.status_code == 201, response.text
    assert response.json()["importance"] is None


def test_task_importance_accepts_all_enum_values(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_importance_values.db")
    headers = _register_and_login(client, "importance-values@example.com")

    for value in ["LOW", "MEDIUM", "HIGH", "CRITICAL"]:
        response = client.post(
            "/api/v1/tasks/",
            headers=headers,
            json={"title": f"Task {value}", "importance": value},
        )
        assert response.status_code == 201, response.text
        assert response.json()["importance"] == value


def test_tags_are_reused_across_tasks_for_the_same_owner(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_tags_reuse.db")
    headers = _register_and_login(client, "tags-reuse@example.com")

    task_a = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task A", "tags": ["work", "backend"]}
    ).json()
    task_b = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task B", "tags": ["work"]}
    ).json()

    assert sorted(t["name"] for t in task_a["tags"]) == ["backend", "work"]
    assert [t["name"] for t in task_b["tags"]] == ["work"]

    work_tag_in_a = next(t for t in task_a["tags"] if t["name"] == "work")
    work_tag_in_b = next(t for t in task_b["tags"] if t["name"] == "work")
    assert work_tag_in_a["id"] == work_tag_in_b["id"]


def test_duplicate_tag_names_in_one_request_are_deduplicated(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_tags_dedupe.db")
    headers = _register_and_login(client, "tags-dedupe@example.com")

    response = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task", "tags": ["work", "work"]}
    )

    assert response.status_code == 201, response.text
    assert len(response.json()["tags"]) == 1


def test_task_dependencies_are_stored_and_readable(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_dependencies_basic.db")
    headers = _register_and_login(client, "deps-basic@example.com")

    task_a = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task A"}).json()
    task_b = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task B", "dependencies": [task_a["id"]]}
    ).json()

    assert task_b["dependencies"] == [task_a["id"]]


def test_task_can_have_multiple_dependencies_and_dependents(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_dependencies_multi.db")
    headers = _register_and_login(client, "deps-multi@example.com")

    task_a = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task A"}).json()
    task_b = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task B"}).json()
    task_c = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Task C", "dependencies": [task_a["id"], task_b["id"]]},
    ).json()

    assert sorted(task_c["dependencies"]) == sorted([task_a["id"], task_b["id"]])

    # Task A also gains a second dependent to confirm multiple dependents are supported.
    task_d = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task D", "dependencies": [task_a["id"]]}
    ).json()
    assert task_d["dependencies"] == [task_a["id"]]


def test_duplicate_dependency_is_not_duplicated(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_dependencies_dedupe.db")
    headers = _register_and_login(client, "deps-dedupe@example.com")

    task_a = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task A"}).json()
    task_b = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Task B", "dependencies": [task_a["id"], task_a["id"]]},
    ).json()

    assert task_b["dependencies"] == [task_a["id"]]


def test_self_dependency_is_rejected(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_dependencies_self.db")
    headers = _register_and_login(client, "deps-self@example.com")

    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task"}).json()

    response = client.put(
        f"/api/v1/tasks/{task['id']}", headers=headers, json={"dependencies": [task["id"]]}
    )

    assert response.status_code == 400
    assert "itself" in response.json()["detail"].lower()


def test_deleting_tag_does_not_delete_task_and_vice_versa(monkeypatch, tmp_path):
    db_path = tmp_path / "test_tag_task_deletion.db"
    client = load_app(monkeypatch, db_path)
    headers = _register_and_login(client, "deletion@example.com")

    task = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task", "tags": ["work"]}
    ).json()

    import app.database as database_module
    from app.models.tag import Tag
    from app.models.task import Task

    db = database_module.SessionLocal()
    try:
        tag = db.query(Tag).filter(Tag.name == "work").first()
        db.delete(tag)
        db.commit()

        still_there = db.query(Task).filter(Task.id == task["id"]).first()
        assert still_there is not None
        assert still_there.tags == []

        db.delete(still_there)
        db.commit()

        tag_count = db.query(Tag).count()
        assert tag_count == 0  # the only tag was already deleted above; task deletion must not error
    finally:
        db.close()


def test_task_recurrence_rule_is_persisted(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_recurrence_rule.db")
    headers = _register_and_login(client, "recurrence-rule@example.com")

    response = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Daily standup", "recurrence_rule": "FREQ=DAILY"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["recurrence_rule"] == "FREQ=DAILY"

    response = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Team sync", "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO,WE,FR"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["recurrence_rule"] == "FREQ=WEEKLY;BYDAY=MO,WE,FR"


def test_task_recurrence_fields_default_to_null(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_recurrence_default.db")
    headers = _register_and_login(client, "recurrence-default@example.com")

    response = client.post("/api/v1/tasks/", headers=headers, json={"title": "Plain task"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["recurrence_rule"] is None
    assert body["recurrence_parent_id"] is None


def test_task_recurrence_parent_is_stored_and_readable(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_recurrence_parent.db")
    headers = _register_and_login(client, "recurrence-parent@example.com")

    template = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Weekly team meeting", "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO"},
    ).json()

    instance = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={
            "title": "Weekly team meeting",
            "recurrence_rule": "FREQ=WEEKLY;BYDAY=MO",
            "recurrence_parent_id": template["id"],
        },
    ).json()

    assert instance["recurrence_parent_id"] == template["id"]

    import app.database as database_module
    from app.models.task import Task

    db = database_module.SessionLocal()
    try:
        db_instance = db.query(Task).filter(Task.id == instance["id"]).first()
        assert db_instance.recurrence_parent_id == template["id"]
        assert db_instance.recurrence_parent.id == template["id"]
    finally:
        db.close()


def test_self_recurrence_parent_is_rejected(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_recurrence_self.db")
    headers = _register_and_login(client, "recurrence-self@example.com")

    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Task"}).json()

    response = client.put(
        f"/api/v1/tasks/{task['id']}", headers=headers, json={"recurrence_parent_id": task["id"]}
    )

    assert response.status_code == 400
    assert "recurrence parent" in response.json()["detail"].lower()


def test_ticket6_and_ticket7_fields_still_work_alongside_recurrence(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_full_regression.db")
    headers = _register_and_login(client, "full-regression@example.com")

    response = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={
            "title": "Full featured task",
            "start_datetime": "2026-09-01T09:00:00+00:00",
            "deadline": "2026-09-05T17:00:00+00:00",
            "duration_minutes": 45,
            "importance": "HIGH",
            "tags": ["work"],
            "recurrence_rule": "FREQ=MONTHLY;BYMONTHDAY=1",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["start_datetime"].startswith("2026-09-01T09:00:00")
    assert body["deadline"].startswith("2026-09-05T17:00:00")
    assert body["duration_minutes"] == 45
    assert body["importance"] == "HIGH"
    assert [t["name"] for t in body["tags"]] == ["work"]
    assert body["dependencies"] == []
    assert body["recurrence_rule"] == "FREQ=MONTHLY;BYMONTHDAY=1"
    assert body["recurrence_parent_id"] is None


def test_same_category_name_is_allowed_across_different_users(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_same_name.db")
    headers_a = _register_and_login(client, "category-a@example.com")
    headers_b = _register_and_login(client, "category-b@example.com")

    response_a = client.post("/api/v1/categories/", headers=headers_a, json={"name": "Work"})
    response_b = client.post("/api/v1/categories/", headers=headers_b, json={"name": "Work"})

    assert response_a.status_code == 201, response_a.text
    assert response_b.status_code == 201, response_b.text
    assert response_a.json()["owner_id"] != response_b.json()["owner_id"]


def test_duplicate_category_for_same_user_is_rejected(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_duplicate.db")
    headers = _register_and_login(client, "category-dup@example.com")

    first = client.post("/api/v1/categories/", headers=headers, json={"name": "Work"})
    second = client.post("/api/v1/categories/", headers=headers, json={"name": "Work"})

    assert first.status_code == 201
    assert second.status_code == 400


def test_category_listing_is_isolated_per_user(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_isolation.db")
    headers_a = _register_and_login(client, "category-iso-a@example.com")
    headers_b = _register_and_login(client, "category-iso-b@example.com")

    client.post("/api/v1/categories/", headers=headers_a, json={"name": "Work"})
    client.post("/api/v1/categories/", headers=headers_b, json={"name": "Personal"})

    list_a = client.get("/api/v1/categories/", headers=headers_a).json()
    list_b = client.get("/api/v1/categories/", headers=headers_b).json()

    assert [c["name"] for c in list_a] == ["Work"]
    assert [c["name"] for c in list_b] == ["Personal"]


def test_category_owner_id_cannot_be_spoofed_by_the_client(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_no_spoof.db")
    headers = _register_and_login(client, "category-spoof@example.com")

    response = client.post(
        "/api/v1/categories/", headers=headers, json={"name": "Spoofed", "owner_id": 999}
    )

    assert response.status_code == 201, response.text
    assert response.json()["owner_id"] != 999


def test_category_listing_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_requires_auth.db")

    response = client.get("/api/v1/categories/")

    assert response.status_code == 401


def test_task_category_association_still_works(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_task_association.db")
    headers = _register_and_login(client, "category-task@example.com")

    category = client.post("/api/v1/categories/", headers=headers, json={"name": "Work"}).json()
    task = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task", "category_id": category["id"]}
    ).json()

    assert task["category_id"] == category["id"]


def test_create_calendar_event_creates_local_mirror(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_create.db")
    headers = _register_and_login(client, "mirror-create@example.com")

    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Meeting"}).json()
    response = client.post(f"/api/v1/tasks/{task['id']}/calendar", headers=headers)
    assert response.status_code == 200, response.text
    event = response.json()

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent

    db = database_module.SessionLocal()
    try:
        mirrors = db.query(CalendarEvent).all()
        assert len(mirrors) == 1
        mirror = mirrors[0]
        assert mirror.owner_id == task["owner_id"]
        assert mirror.task_id == task["id"]
        assert mirror.google_event_id == event["id"]
        assert mirror.start_datetime is not None
        assert mirror.end_datetime is not None
        assert mirror.status == "confirmed"
        assert mirror.last_synced_at is not None
    finally:
        db.close()


def test_calendar_event_mirror_allows_null_task_id(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_no_task.db")
    _register_and_login(client, "mirror-no-task@example.com")

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent
    from app.models.user import User
    from datetime import datetime, timezone

    db = database_module.SessionLocal()
    try:
        user = db.query(User).first()
        standalone = CalendarEvent(
            owner_id=user.id,
            task_id=None,
            google_event_id="independent-event-1",
            status="confirmed",
            last_synced_at=datetime.now(timezone.utc),
        )
        db.add(standalone)
        db.commit()
        db.refresh(standalone)

        assert standalone.task_id is None
        assert standalone.id is not None
    finally:
        db.close()


def test_update_event_updates_existing_mirror_without_duplicating(monkeypatch, tmp_path):
    # Exercised at the service layer directly: the /tasks/{id} PUT endpoint only
    # forwards to update_event when task.google_calendar_event_id is set, and the
    # existing (pre-TICKET-10) dry-run guard in create_task_calendar_event
    # deliberately skips setting that field for dry-run ids, so the endpoint path
    # can't exercise update_event under dry-run. This isolates the write-through
    # behavior under test from that unrelated, pre-existing guard.
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_update.db")
    headers = _register_and_login(client, "mirror-update@example.com")
    task = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Meeting", "start_datetime": "2026-09-01T09:00:00+00:00", "duration_minutes": 30},
    ).json()

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent
    from app.models.task import Task as TaskModel
    from app.models.user import User
    from app.services.google_calendar import create_calendar_event, update_event

    db = database_module.SessionLocal()
    try:
        user = db.query(User).first()
        db_task = db.query(TaskModel).filter(TaskModel.id == task["id"]).first()
        event = create_calendar_event(user, db_task, db)

        updates = {"start": {"dateTime": "2026-09-02T10:00:00+00:00"}, "end": {"dateTime": "2026-09-02T10:30:00+00:00"}}
        update_event(user, event["id"], updates, db)

        mirrors = db.query(CalendarEvent).filter(CalendarEvent.google_event_id == event["id"]).all()
        assert len(mirrors) == 1  # updated in place, not duplicated
        assert mirrors[0].start_datetime.isoformat().startswith("2026-09-02T10:00:00")
    finally:
        db.close()


def test_delete_event_removes_local_calendar_mirror(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_delete.db")
    headers = _register_and_login(client, "mirror-delete@example.com")
    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Meeting"}).json()

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent
    from app.models.task import Task as TaskModel
    from app.models.user import User
    from app.services.google_calendar import create_calendar_event, delete_event

    db = database_module.SessionLocal()
    try:
        user = db.query(User).first()
        db_task = db.query(TaskModel).filter(TaskModel.id == task["id"]).first()
        event = create_calendar_event(user, db_task, db)
        assert db.query(CalendarEvent).count() == 1

        delete_event(user, event["id"], db)

        assert db.query(CalendarEvent).count() == 0
    finally:
        db.close()


def test_calendar_event_creation_failure_does_not_create_mirror(monkeypatch, tmp_path):
    monkeypatch.delenv("GOOGLE_CALENDAR_DRY_RUN", raising=False)
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_failure.db")
    headers = _register_and_login(client, "mirror-failure@example.com")

    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Meeting"}).json()
    response = client.post(f"/api/v1/tasks/{task['id']}/calendar", headers=headers)

    assert response.status_code == 400  # Google Calendar is not connected for this user

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent

    db = database_module.SessionLocal()
    try:
        assert db.query(CalendarEvent).count() == 0
    finally:
        db.close()


def test_task_and_calendar_event_google_ids_stay_consistent(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_calendar_mirror_consistency.db")
    headers = _register_and_login(client, "mirror-consistency@example.com")
    task = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Meeting", "start_datetime": "2026-09-01T09:00:00+00:00"}
    ).json()

    import app.database as database_module
    from app.models.calendar_event import CalendarEvent
    from app.models.task import Task as TaskModel
    from app.models.user import User
    from app.services.google_calendar import create_calendar_event, update_event

    db = database_module.SessionLocal()
    try:
        user = db.query(User).first()
        db_task = db.query(TaskModel).filter(TaskModel.id == task["id"]).first()
        event = create_calendar_event(user, db_task, db)

        # Mirrors what the API layer does for a real (non dry-run) Google id.
        db_task.google_calendar_event_id = event["id"]
        db.commit()

        update_event(
            user, event["id"], {"start": {"dateTime": "2026-09-03T11:00:00+00:00"}}, db
        )

        db.refresh(db_task)
        mirror = db.query(CalendarEvent).filter(CalendarEvent.google_event_id == event["id"]).first()
        assert mirror is not None
        assert db_task.google_calendar_event_id == mirror.google_event_id == event["id"]
    finally:
        db.close()


def test_duplicate_preference_key_for_same_user_is_rejected(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_duplicate.db")
    headers = _register_and_login(client, "pref-dup@example.com")

    first = client.post("/api/v1/preferences/", headers=headers, json={"key": "deep_work_time", "value": "morning"})
    second = client.post("/api/v1/preferences/", headers=headers, json={"key": "deep_work_time", "value": "evening"})

    assert first.status_code == 201
    assert second.status_code == 400


def test_same_preference_key_is_allowed_across_different_users(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_same_key_diff_users.db")
    headers_a = _register_and_login(client, "pref-a@example.com")
    headers_b = _register_and_login(client, "pref-b@example.com")

    response_a = client.post("/api/v1/preferences/", headers=headers_a, json={"key": "deep_work_time", "value": "morning"})
    response_b = client.post("/api/v1/preferences/", headers=headers_b, json={"key": "deep_work_time", "value": "evening"})

    assert response_a.status_code == 201
    assert response_b.status_code == 201


def test_update_preference_by_key_changes_value_without_duplicating(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_update.db")
    headers = _register_and_login(client, "pref-update@example.com")

    client.post("/api/v1/preferences/", headers=headers, json={"key": "deep_work_time", "value": "morning"})
    response = client.put("/api/v1/preferences/deep_work_time", headers=headers, json={"value": "evening"})

    assert response.status_code == 200, response.text
    assert response.json()["value"] == "evening"

    listing = client.get("/api/v1/preferences/", headers=headers).json()
    assert len(listing) == 1
    assert listing[0]["value"] == "evening"


def test_update_nonexistent_preference_returns_404(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_update_missing.db")
    headers = _register_and_login(client, "pref-update-missing@example.com")

    response = client.put("/api/v1/preferences/does_not_exist", headers=headers, json={"value": "x"})

    assert response.status_code == 404


def test_delete_preference_removes_it(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_delete.db")
    headers = _register_and_login(client, "pref-delete@example.com")

    created = client.post(
        "/api/v1/preferences/", headers=headers, json={"key": "deep_work_time", "value": "morning"}
    ).json()

    response = client.delete(f"/api/v1/preferences/{created['id']}", headers=headers)
    assert response.status_code == 204

    listing = client.get("/api/v1/preferences/", headers=headers).json()
    assert listing == []


def test_delete_nonexistent_preference_returns_404(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_delete_missing.db")
    headers = _register_and_login(client, "pref-delete-missing@example.com")

    response = client.delete("/api/v1/preferences/999", headers=headers)

    assert response.status_code == 404


def test_user_cannot_update_or_delete_another_users_preference(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_preference_cross_user.db")
    headers_a = _register_and_login(client, "pref-cross-a@example.com")
    headers_b = _register_and_login(client, "pref-cross-b@example.com")

    created = client.post(
        "/api/v1/preferences/", headers=headers_a, json={"key": "deep_work_time", "value": "morning"}
    ).json()

    # User B has no "deep_work_time" preference of their own, so the key-scoped
    # update must not find/touch User A's row.
    update_response = client.put(
        "/api/v1/preferences/deep_work_time", headers=headers_b, json={"value": "hijacked"}
    )
    assert update_response.status_code == 404

    delete_response = client.delete(f"/api/v1/preferences/{created['id']}", headers=headers_b)
    assert delete_response.status_code == 404

    listing_a = client.get("/api/v1/preferences/", headers=headers_a).json()
    assert listing_a[0]["value"] == "morning"


def test_update_category_renames_it(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_update.db")
    headers = _register_and_login(client, "category-update@example.com")

    category = client.post("/api/v1/categories/", headers=headers, json={"name": "Work"}).json()
    response = client.put(f"/api/v1/categories/{category['id']}", headers=headers, json={"name": "Job"})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Job"

    listing = client.get("/api/v1/categories/", headers=headers).json()
    assert [c["name"] for c in listing] == ["Job"]


def test_update_category_to_existing_name_is_rejected(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_update_dup.db")
    headers = _register_and_login(client, "category-update-dup@example.com")

    client.post("/api/v1/categories/", headers=headers, json={"name": "Work"})
    personal = client.post("/api/v1/categories/", headers=headers, json={"name": "Personal"}).json()

    response = client.put(f"/api/v1/categories/{personal['id']}", headers=headers, json={"name": "Work"})

    assert response.status_code == 400


def test_update_nonexistent_category_returns_404(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_update_missing.db")
    headers = _register_and_login(client, "category-update-missing@example.com")

    response = client.put("/api/v1/categories/999", headers=headers, json={"name": "Work"})

    assert response.status_code == 404


def test_delete_category_uncategorizes_referencing_tasks(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_delete_uncategorize.db")
    headers = _register_and_login(client, "category-delete@example.com")

    category = client.post("/api/v1/categories/", headers=headers, json={"name": "Work"}).json()
    task = client.post(
        "/api/v1/tasks/", headers=headers, json={"title": "Task", "category_id": category["id"]}
    ).json()
    assert task["category_id"] == category["id"]

    response = client.delete(f"/api/v1/categories/{category['id']}", headers=headers)
    assert response.status_code == 204

    tasks_after = client.get("/api/v1/tasks/", headers=headers).json()
    assert tasks_after[0]["category_id"] is None


def test_delete_nonexistent_category_returns_404(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_delete_missing.db")
    headers = _register_and_login(client, "category-delete-missing@example.com")

    response = client.delete("/api/v1/categories/999", headers=headers)

    assert response.status_code == 404


def test_user_cannot_update_or_delete_another_users_category(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_category_cross_user.db")
    headers_a = _register_and_login(client, "category-cross-a@example.com")
    headers_b = _register_and_login(client, "category-cross-b@example.com")

    category = client.post("/api/v1/categories/", headers=headers_a, json={"name": "Work"}).json()

    update_response = client.put(
        f"/api/v1/categories/{category['id']}", headers=headers_b, json={"name": "Hijacked"}
    )
    assert update_response.status_code == 404

    delete_response = client.delete(f"/api/v1/categories/{category['id']}", headers=headers_b)
    assert delete_response.status_code == 404

    listing_a = client.get("/api/v1/categories/", headers=headers_a).json()
    assert listing_a[0]["name"] == "Work"


def test_priorities_endpoint_ranks_active_tasks_and_excludes_completed(monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone

    client = load_app(monkeypatch, tmp_path / "test_priorities_ranking.db")
    headers = _register_and_login(client, "priorities@example.com")

    soon = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    far = (datetime.now(timezone.utc) + timedelta(days=60)).isoformat()

    urgent = client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Urgent critical", "deadline": soon, "importance": "CRITICAL", "duration_minutes": 15},
    ).json()
    client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Low priority far", "deadline": far, "importance": "LOW", "duration_minutes": 240},
    )
    client.post("/api/v1/tasks/", headers=headers, json={"title": "Done already", "status": "COMPLETED"})

    response = client.get("/api/v1/priorities/", headers=headers)

    assert response.status_code == 200, response.text
    results = response.json()
    assert len(results) == 2  # the COMPLETED task must not be ranked
    assert results[0]["task_id"] == urgent["id"]
    assert results[0]["score"] > results[1]["score"]
    assert "breakdown" in results[0]
    assert set(results[0]["breakdown"].keys()) == {"deadline", "importance", "effort", "dependencies", "preferences"}
    assert "Critical importance" in results[0]["reasons"]


def test_priorities_endpoint_is_scoped_to_the_current_user(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_priorities_isolation.db")
    headers_a = _register_and_login(client, "priorities-a@example.com")
    headers_b = _register_and_login(client, "priorities-b@example.com")

    client.post("/api/v1/tasks/", headers=headers_a, json={"title": "A's task"})
    client.post("/api/v1/tasks/", headers=headers_b, json={"title": "B's task"})

    results_a = client.get("/api/v1/priorities/", headers=headers_a).json()
    assert len(results_a) == 1

    task_a = client.get("/api/v1/tasks/", headers=headers_a).json()[0]
    assert results_a[0]["task_id"] == task_a["id"]


def test_priorities_endpoint_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_priorities_auth.db")

    response = client.get("/api/v1/priorities/")

    assert response.status_code == 401


def test_priorities_endpoint_does_not_mutate_tasks(monkeypatch, tmp_path):
    """The engine is documented as read-only: calling the endpoint must not
    change task status, order, or any other stored field."""
    client = load_app(monkeypatch, tmp_path / "test_priorities_readonly.db")
    headers = _register_and_login(client, "priorities-readonly@example.com")

    created = client.post("/api/v1/tasks/", headers=headers, json={"title": "Untouched"}).json()

    client.get("/api/v1/priorities/", headers=headers)
    client.get("/api/v1/priorities/", headers=headers)

    after = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert after == created


def test_schedule_endpoint_happy_path(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_schedule_happy.db")
    headers = _register_and_login(client, "schedule-happy@example.com")

    task = client.post("/api/v1/tasks/", headers=headers, json={"title": "Write report", "duration_minutes": 60}).json()

    request = {
        "context": {
            "start_date": "2026-06-15",
            "end_date": "2026-06-15",
            "working_hours_start": "09:00:00",
            "working_hours_end": "17:00:00",
        }
    }
    response = client.post("/api/v1/tasks/schedule", headers=headers, json=request)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scheduled_task_ids"] == [task["id"]]
    assert body["unscheduled_task_ids"] == []
    assert body["conflicts"] == []
    assert len(body["priority_results"]) == 1

    updated_task = client.get("/api/v1/tasks/", headers=headers).json()[0]
    assert updated_task["start_datetime"] is not None


def test_schedule_endpoint_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_schedule_auth.db")

    response = client.post(
        "/api/v1/tasks/schedule",
        json={
            "context": {
                "start_date": "2026-06-15",
                "end_date": "2026-06-15",
                "working_hours_start": "09:00:00",
                "working_hours_end": "17:00:00",
            }
        },
    )

    assert response.status_code == 401


def test_schedule_endpoint_unknown_strategy_returns_400(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_schedule_bad_strategy.db")
    headers = _register_and_login(client, "schedule-strategy@example.com")

    response = client.post(
        "/api/v1/tasks/schedule",
        headers=headers,
        json={
            "context": {
                "start_date": "2026-06-15",
                "end_date": "2026-06-15",
                "working_hours_start": "09:00:00",
                "working_hours_end": "17:00:00",
            },
            "strategy": "not_a_real_strategy",
        },
    )

    assert response.status_code == 400


def test_schedule_endpoint_scopes_task_ids_to_current_user(monkeypatch, tmp_path):
    monkeypatch.setenv("GOOGLE_CALENDAR_DRY_RUN", "true")
    client = load_app(monkeypatch, tmp_path / "test_schedule_isolation.db")
    headers_a = _register_and_login(client, "schedule-a@example.com")
    headers_b = _register_and_login(client, "schedule-b@example.com")

    task_b = client.post("/api/v1/tasks/", headers=headers_b, json={"title": "B's task", "duration_minutes": 60}).json()

    request = {
        "context": {
            "start_date": "2026-06-15",
            "end_date": "2026-06-15",
            "working_hours_start": "09:00:00",
            "working_hours_end": "17:00:00",
        },
        "task_ids": [task_b["id"]],
    }
    response = client.post("/api/v1/tasks/schedule", headers=headers_a, json=request)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scheduled_task_ids"] == []
    assert body["priority_results"] == []

    # User B's task must remain untouched by user A's scheduling request.
    task_b_after = client.get("/api/v1/tasks/", headers=headers_b).json()[0]
    assert task_b_after["start_datetime"] is None


def test_plan_endpoint_happy_path(monkeypatch, tmp_path):
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.fake_provider import FakeAIProvider

    client = load_app(monkeypatch, tmp_path / "test_plan_happy.db")
    headers = _register_and_login(client, "plan-happy@example.com")

    fake_provider = FakeAIProvider(
        structured_response={"tasks": [{"title": "Outline presentation", "duration_minutes": 30}]}
    )
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        response = client.post(
            "/api/v1/tasks/plan", headers=headers, json={"goal": "Prepare my presentation for Monday"}
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tasks"] == [
        {
            "title": "Outline presentation",
            "description": None,
            "deadline": None,
            "duration_minutes": 30,
            "category_id": None,
            "importance": None,
            "depends_on_index": [],
        }
    ]

    # Proposal only - nothing was persisted.
    assert client.get("/api/v1/tasks/", headers=headers).json() == []


def test_plan_endpoint_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_plan_auth.db")

    response = client.post("/api/v1/tasks/plan", json={"goal": "Prepare my presentation"})

    assert response.status_code == 401


def test_plan_endpoint_surfaces_ai_failure_as_502(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_plan_failure.db")
    headers = _register_and_login(client, "plan-failure@example.com")

    # Default AI_PROVIDER is "fake" with no configured response, so the
    # planner's structured-output call fails deterministically.
    response = client.post("/api/v1/tasks/plan", headers=headers, json={"goal": "Prepare my presentation"})

    assert response.status_code == 502


def test_conversation_endpoint_happy_path_creates_a_task(monkeypatch, tmp_path):
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.fake_provider import FakeAIProvider

    client = load_app(monkeypatch, tmp_path / "test_conversation_happy.db")
    headers = _register_and_login(client, "conversation-happy@example.com")

    fake_provider = FakeAIProvider(
        structured_response={
            "intent": "CREATE_TASK",
            "confidence": 0.9,
            "parameters": {"title": "Write report", "duration_minutes": 60},
        }
    )
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        response = client.post(
            "/api/v1/conversation/", headers=headers, json={"message": "add a task to write a report"}
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["intent"] == "CREATE_TASK"
    assert body["action"] == "task_created"
    assert "Write report" in body["response"]

    tasks = client.get("/api/v1/tasks/", headers=headers).json()
    assert [t["title"] for t in tasks] == ["Write report"]


def test_conversation_endpoint_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_conversation_auth.db")

    response = client.post("/api/v1/conversation/", json={"message": "list my tasks"})

    assert response.status_code == 401


def test_conversation_endpoint_surfaces_ai_failure_as_502(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_conversation_failure.db")
    headers = _register_and_login(client, "conversation-failure@example.com")

    # Default AI_PROVIDER is "fake" with no configured response, so the
    # classification call fails deterministically.
    response = client.post("/api/v1/conversation/", headers=headers, json={"message": "list my tasks"})

    assert response.status_code == 502


def test_conversation_endpoint_get_recommendations_returns_recommendations(monkeypatch, tmp_path):
    # TICKET-20: GET_RECOMMENDATIONS is now wired to the Recommendation
    # Agent (it used to fall back to the router's "unavailable" response
    # before that agent existed).
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.fake_provider import FakeAIProvider

    client = load_app(monkeypatch, tmp_path / "test_conversation_recommendations.db")
    headers = _register_and_login(client, "conversation-recommendations@example.com")

    fake_provider = FakeAIProvider(
        structured_response={"intent": "GET_RECOMMENDATIONS", "confidence": 0.8, "parameters": {}}
    )
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        response = client.post(
            "/api/v1/conversation/", headers=headers, json={"message": "any advice for me?"}
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["intent"] == "GET_RECOMMENDATIONS"
    assert body["action"] == "recommended"
    # No history exists yet, so the always-present, never-AI-touched trend
    # note is guaranteed to show up honestly rather than a fabricated stat.
    assert "not enough history" in body["response"].lower()


def test_explain_priorities_endpoint_happy_path(monkeypatch, tmp_path):
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.fake_provider import FakeAIProvider

    client = load_app(monkeypatch, tmp_path / "test_explain_priorities_happy.db")
    headers = _register_and_login(client, "explain-happy@example.com")
    client.post(
        "/api/v1/tasks/",
        headers=headers,
        json={"title": "Write report", "importance": "HIGH"},
    )

    fake_provider = FakeAIProvider(structured_response={"summary": "Write report is most important."})
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        response = client.post("/api/v1/priorities/explain", headers=headers, json={})
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["explanation"] == "Write report is most important."
    assert body["ranked_tasks"][0]["title"] == "Write report"
    assert body["ranked_tasks"][0]["result"]["task_id"] == body["ranked_tasks"][0]["task_id"]


def test_explain_priorities_endpoint_requires_authentication(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_explain_priorities_auth.db")

    response = client.post("/api/v1/priorities/explain", json={})

    assert response.status_code == 401


def test_explain_priorities_endpoint_falls_back_when_ai_is_unconfigured(monkeypatch, tmp_path):
    client = load_app(monkeypatch, tmp_path / "test_explain_priorities_fallback.db")
    headers = _register_and_login(client, "explain-fallback@example.com")
    client.post("/api/v1/tasks/", headers=headers, json={"title": "Write report", "importance": "HIGH"})

    # Default AI_PROVIDER is "fake" with no configured response - the agent
    # must fall back to a deterministic explanation rather than failing
    # the whole request with a 502.
    response = client.post("/api/v1/priorities/explain", headers=headers, json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert "Write report" in body["explanation"]


def test_explain_priorities_endpoint_never_leaks_another_users_tasks(monkeypatch, tmp_path):
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.fake_provider import FakeAIProvider

    client = load_app(monkeypatch, tmp_path / "test_explain_priorities_isolation.db")
    headers_a = _register_and_login(client, "explain-a@example.com")
    headers_b = _register_and_login(client, "explain-b@example.com")
    client.post("/api/v1/tasks/", headers=headers_b, json={"title": "B's secret task"})

    fake_provider = FakeAIProvider(structured_response={"summary": "You have no tasks to prioritize yet."})
    client.app.dependency_overrides[get_ai_provider] = lambda: fake_provider
    try:
        response = client.post("/api/v1/priorities/explain", headers=headers_a, json={})
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ranked_tasks"] == []
