"""Tests for the Planner Agent. Uses FakeAIProvider exclusively - no real
LLM call is made anywhere in this file."""

from datetime import datetime, timezone

import pytest

from app.agents.base import AgentContext
from app.agents.planner import PlannerAgent
from app.infrastructure.ai.errors import AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.models.task import TaskImportance
from app.schemas.planner import PlannerRequest, PlannerResult


def make_request(**overrides) -> PlannerRequest:
    defaults = {"goal": "Prepare my presentation for Monday."}
    defaults.update(overrides)
    return PlannerRequest(**defaults)


def context() -> AgentContext:
    return AgentContext(user_id=1)


# --- Basic planning ----------------------------------------------------

def test_basic_planning_returns_the_validated_structured_result():
    plan = {
        "tasks": [
            {"title": "Outline presentation", "duration_minutes": 30},
            {"title": "Build slides", "duration_minutes": 90},
            {"title": "Rehearse delivery", "duration_minutes": 30},
        ]
    }
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    result = agent.run(make_request(), context())

    assert isinstance(result, PlannerResult)
    assert [t.title for t in result.tasks] == ["Outline presentation", "Build slides", "Rehearse delivery"]


def test_agent_sends_system_and_user_messages_to_the_provider():
    provider = FakeAIProvider(structured_response={"tasks": []})
    agent = PlannerAgent(provider=provider)

    agent.run(make_request(goal="Launch my website"), context())

    assert len(provider.received_requests) == 1
    sent = provider.received_requests[0]
    assert sent.messages[0].role.value == "system"
    assert sent.messages[1].role.value == "user"
    assert "Launch my website" in sent.messages[1].content
    # the system prompt must not be leaked as coming from the user
    assert "Planner Agent" in sent.messages[0].content


# --- Structured output validation ----------------------------------------------------

def test_invalid_structured_output_raises_application_error():
    provider = FakeAIProvider(structured_response={"tasks": [{"title": "Missing nothing but bad type", "duration_minutes": "soon"}]})
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIStructuredOutputError):
        agent.run(make_request(), context())


def test_negative_duration_is_rejected():
    provider = FakeAIProvider(structured_response={"tasks": [{"title": "Bad duration", "duration_minutes": -30}]})
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIStructuredOutputError):
        agent.run(make_request(), context())


def test_self_dependency_is_rejected():
    provider = FakeAIProvider(
        structured_response={"tasks": [{"title": "A", "duration_minutes": 30, "depends_on_index": [0]}]}
    )
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIStructuredOutputError):
        agent.run(make_request(), context())


def test_out_of_range_dependency_index_is_rejected():
    provider = FakeAIProvider(
        structured_response={"tasks": [{"title": "A", "duration_minutes": 30, "depends_on_index": [5]}]}
    )
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIStructuredOutputError):
        agent.run(make_request(), context())


# --- Deadline preservation ----------------------------------------------------

def test_deadline_is_preserved_in_the_result():
    deadline = datetime(2026, 6, 19, 17, 0, tzinfo=timezone.utc)
    plan = {"tasks": [{"title": "Finish presentation", "duration_minutes": 60, "deadline": deadline.isoformat()}]}
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    result = agent.run(make_request(deadline=deadline), context())

    assert result.tasks[0].deadline == deadline


def test_request_deadline_is_included_in_the_prompt_sent_to_the_provider():
    deadline = datetime(2026, 6, 19, 17, 0, tzinfo=timezone.utc)
    provider = FakeAIProvider(structured_response={"tasks": []})
    agent = PlannerAgent(provider=provider)

    agent.run(make_request(deadline=deadline), context())

    user_message = provider.received_requests[0].messages[1].content
    assert deadline.isoformat() in user_message


# --- Importance ----------------------------------------------------

def test_importance_uses_the_existing_task_importance_enum():
    plan = {"tasks": [{"title": "Critical task", "duration_minutes": 60, "importance": "CRITICAL"}]}
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    result = agent.run(make_request(), context())

    assert result.tasks[0].importance == TaskImportance.CRITICAL


def test_invalid_importance_value_is_rejected():
    plan = {"tasks": [{"title": "Bad importance", "duration_minutes": 60, "importance": "SUPER_URGENT"}]}
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIStructuredOutputError):
        agent.run(make_request(), context())


# --- Dependency-safe behavior ----------------------------------------------------

def test_valid_dependency_indices_are_passed_through():
    plan = {
        "tasks": [
            {"title": "Outline", "duration_minutes": 30},
            {"title": "Slides", "duration_minutes": 90, "depends_on_index": [0]},
            {"title": "Review", "duration_minutes": 30, "depends_on_index": [1]},
        ]
    }
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    result = agent.run(make_request(), context())

    assert result.tasks[1].depends_on_index == [0]
    assert result.tasks[2].depends_on_index == [1]


# --- Provider failure ----------------------------------------------------

def test_provider_failure_surfaces_as_normalized_ai_provider_error():
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    agent = PlannerAgent(provider=provider)

    with pytest.raises(AIProviderError):
        agent.run(make_request(), context())


# --- Category handling ----------------------------------------------------

def test_category_id_is_preserved_when_explicitly_provided():
    plan = {"tasks": [{"title": "Task", "duration_minutes": 30, "category_id": 7}]}
    provider = FakeAIProvider(structured_response=plan)
    agent = PlannerAgent(provider=provider)

    result = agent.run(make_request(category_id=7), context())

    assert result.tasks[0].category_id == 7
