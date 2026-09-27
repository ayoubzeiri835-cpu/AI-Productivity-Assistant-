"""Tests for the Scheduler Agent. Uses FakeAIProvider exclusively - no real
LLM call is made anywhere in this file, and no SQLAlchemy/db is involved:
ProductivitySchedulingResult inputs are built by hand, the same plain
shape app/services/task_scheduling.py produces."""

from datetime import datetime, timezone

from app.agents.base import AgentContext
from app.agents.scheduler import SchedulerAgent
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.schemas.conflict import Conflict, ConflictType
from app.schemas.productivity_scheduling import ProductivitySchedulingResult
from app.schemas.scheduling import ScheduleCandidate, ScheduleResult


def context() -> AgentContext:
    return AgentContext(user_id=1)


def dt(hour, minute=0):
    return datetime(2026, 6, 15, hour, minute, tzinfo=timezone.utc)


def make_result(scheduled=None, unscheduled=None, conflicts=None, sync_failed=None) -> ProductivitySchedulingResult:
    return ProductivitySchedulingResult(
        schedule_result=ScheduleResult(scheduled=scheduled or [], unscheduled_task_ids=[]),
        conflicts=conflicts or [],
        scheduled_task_ids=[c.task_id for c in (scheduled or [])],
        unscheduled_task_ids=unscheduled or [],
        sync_failed_task_ids=sync_failed or [],
    )


# --- Explanation reflects the given deterministic result, never alters it ----------------------------------------------------

def test_agent_never_changes_the_schedule_it_is_given():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result = make_result(scheduled=scheduled, unscheduled=[2])
    provider = FakeAIProvider(structured_response={"summary": "Task 1 was scheduled first."})
    agent = SchedulerAgent(provider=provider)

    explained = agent.run(result, context())

    assert explained.schedule_result.scheduled == scheduled
    assert explained.scheduled_task_ids == [1]
    assert explained.unscheduled_task_ids == [2]
    assert explained.explanation == "Task 1 was scheduled first."


def test_agent_sends_the_actual_schedule_facts_to_the_provider():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result = make_result(scheduled=scheduled, unscheduled=[2])
    provider = FakeAIProvider(structured_response={"summary": "ok"})
    agent = SchedulerAgent(provider=provider)

    agent.run(result, context())

    sent = provider.received_requests[0]
    assert sent.messages[0].role.value == "system"
    assert "Scheduler Agent" in sent.messages[0].content
    assert "Task 1" in sent.messages[1].content
    assert "[2]" in sent.messages[1].content  # unscheduled ids


def test_conflicts_are_reflected_in_the_prompt():
    conflict = Conflict(
        task_id=1, conflicting_task_id=2, start_datetime=dt(9), end_datetime=dt(10), conflict_type=ConflictType.SCHEDULED_TASK
    )
    result = make_result(conflicts=[conflict])
    provider = FakeAIProvider(structured_response={"summary": "There is a conflict."})
    agent = SchedulerAgent(provider=provider)

    agent.run(result, context())

    sent_message = provider.received_requests[0].messages[1].content
    assert "conflict" in sent_message.lower()


# --- Nothing to schedule ----------------------------------------------------

def test_nothing_to_schedule_returns_a_clean_result_without_calling_the_provider():
    result = make_result()
    provider = FakeAIProvider()  # unconfigured - would raise if called
    agent = SchedulerAgent(provider=provider)

    explained = agent.run(result, context())

    assert "nothing to schedule" in explained.explanation.lower()
    assert provider.received_requests == []


# --- Provider / structured-output failure falls back rather than failing ----------------------------------------------------

def test_provider_failure_falls_back_to_a_deterministic_explanation():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result = make_result(scheduled=scheduled)
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    agent = SchedulerAgent(provider=provider)

    explained = agent.run(result, context())

    assert explained.schedule_result.scheduled == scheduled  # schedule survives
    assert "1" in explained.explanation


def test_invalid_structured_output_falls_back_rather_than_raising():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result = make_result(scheduled=scheduled)
    provider = FakeAIProvider(structured_response={"summary": ""})  # violates min_length
    agent = SchedulerAgent(provider=provider)

    explained = agent.run(result, context())

    assert explained.schedule_result.scheduled == scheduled
    assert explained.explanation


# --- AI cannot invent schedule facts (structured contract carries no such fields) ----------------------------------------------------

def test_ai_supplied_extra_fields_cannot_alter_the_schedule():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result = make_result(scheduled=scheduled)
    provider = FakeAIProvider(
        structured_response={"summary": "ok", "scheduled_task_ids": [999], "conflicts": ["fake"]}
    )
    agent = SchedulerAgent(provider=provider)

    explained = agent.run(result, context())

    assert explained.scheduled_task_ids == [1]
    assert explained.conflicts == []


# --- Determinism ----------------------------------------------------

def test_schedule_facts_are_stable_regardless_of_ai_text():
    scheduled = [ScheduleCandidate(task_id=1, start_datetime=dt(9), end_datetime=dt(10), score=80.0)]
    result_a = make_result(scheduled=scheduled)
    result_b = make_result(scheduled=scheduled)
    provider_a = FakeAIProvider(structured_response={"summary": "X"})
    provider_b = FakeAIProvider(structured_response={"summary": "Y"})

    explained_a = SchedulerAgent(provider=provider_a).run(result_a, context())
    explained_b = SchedulerAgent(provider=provider_b).run(result_b, context())

    assert explained_a.scheduled_task_ids == explained_b.scheduled_task_ids
    assert explained_a.schedule_result.scheduled == explained_b.schedule_result.scheduled


# --- No direct db/ORM/Google Calendar access from the agent ----------------------------------------------------

def test_scheduler_agent_module_does_not_import_sqlalchemy_or_google_calendar():
    import ast
    import pathlib

    import app.agents.scheduler as scheduler_module

    tree = ast.parse(pathlib.Path(scheduler_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
    assert not any("google" in name.lower() for name in imported_names)
