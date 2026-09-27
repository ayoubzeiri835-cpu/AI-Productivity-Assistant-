"""Tests for the Smart Prioritization Agent. Uses FakeAIProvider
exclusively - no real LLM call is made anywhere in this file, and no
SQLAlchemy/db is involved: PrioritizedTask inputs are built by hand, the
same plain shape app/services/task_prioritization.py produces."""

import pytest

from app.agents.base import AgentContext
from app.agents.prioritization import SmartPrioritizationAgent
from app.infrastructure.ai.errors import AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.schemas.priority import PriorityBreakdown, PriorityResult, PrioritizedTask


def breakdown(**overrides) -> PriorityBreakdown:
    defaults = dict(deadline=50.0, importance=50.0, effort=50.0, dependencies=50.0, preferences=50.0)
    defaults.update(overrides)
    return PriorityBreakdown(**defaults)


def ranked(task_id, title, rank, score, reasons=None) -> PrioritizedTask:
    return PrioritizedTask(
        task_id=task_id,
        title=title,
        rank=rank,
        result=PriorityResult(task_id=task_id, score=score, breakdown=breakdown(), reasons=reasons or []),
    )


def context() -> AgentContext:
    return AgentContext(user_id=1)


# --- Delegation to the deterministic engine's output ----------------------------------------------------

def test_agent_never_reorders_or_rescoes_the_ranking_it_is_given():
    tasks = [ranked(1, "A", 1, 90.0, ["Overdue"]), ranked(2, "B", 2, 40.0)]
    provider = FakeAIProvider(structured_response={"summary": "A first because it's overdue."})
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context())

    assert result.ranked_tasks == tasks
    assert [t.task_id for t in result.ranked_tasks] == [1, 2]
    assert [t.result.score for t in result.ranked_tasks] == [90.0, 40.0]


def test_agent_sends_system_and_user_messages_reflecting_the_given_ranking():
    tasks = [ranked(1, "Write report", 1, 90.0, ["Due today", "High importance"])]
    provider = FakeAIProvider(structured_response={"summary": "ok"})
    agent = SmartPrioritizationAgent(provider=provider)

    agent.run(tasks, context())

    sent = provider.received_requests[0]
    assert sent.messages[0].role.value == "system"
    assert sent.messages[1].role.value == "user"
    assert "Write report" in sent.messages[1].content
    assert "Due today" in sent.messages[1].content
    assert "Smart Prioritization Agent" in sent.messages[0].content


# --- AI cannot alter the authoritative ranking/score ----------------------------------------------------

def test_ai_supplied_score_or_id_fields_are_ignored_not_applied():
    """PrioritizationExplanation only has a `summary` field, so even if a
    provider tries to smuggle in a score/task_id, it cannot reach the
    ranking - it is simply not part of the validated structured output."""
    tasks = [ranked(1, "A", 1, 42.0)]
    provider = FakeAIProvider(
        structured_response={"summary": "A is fine.", "score": 999, "task_id": 12345, "rank": 1}
    )
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context())

    assert result.ranked_tasks[0].result.score == 42.0
    assert result.ranked_tasks[0].task_id == 1


# --- Focus task / "why is this high priority" ----------------------------------------------------

def test_focus_task_uses_the_actual_breakdown_reasons_in_the_prompt():
    tasks = [
        ranked(1, "A", 1, 90.0, ["Overdue"]),
        ranked(2, "B", 2, 40.0, ["Quick task"]),
    ]
    provider = FakeAIProvider(structured_response={"summary": "B is quick to finish."})
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context(), focus_task_id=2)

    sent_message = provider.received_requests[0].messages[1].content
    assert "specifically asked about" in sent_message
    assert "\"B\"" in sent_message
    assert result.focus_task_id == 2


def test_fallback_explanation_for_focus_task_uses_its_own_reasons_not_the_top_tasks():
    tasks = [
        ranked(1, "A", 1, 90.0, ["Overdue"]),
        ranked(2, "B", 2, 40.0, ["Quick task"]),
    ]
    provider = FakeAIProvider(error=RuntimeError("down"))
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context(), focus_task_id=2)

    assert "B" in result.explanation
    assert "Quick task" in result.explanation
    assert "\"A\"" not in result.explanation  # doesn't just describe the top task instead


# --- Available time budget is explanatory context only ----------------------------------------------------

def test_available_minutes_is_included_in_the_prompt_but_does_not_touch_the_ranking():
    tasks = [ranked(1, "A", 1, 90.0)]
    provider = FakeAIProvider(structured_response={"summary": "You can finish A in your available time."})
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context(), available_minutes=120)

    sent_message = provider.received_requests[0].messages[1].content
    assert "120 minutes" in sent_message
    assert result.ranked_tasks[0].result.score == 90.0


# --- Empty ranking ----------------------------------------------------

def test_empty_ranking_returns_a_clean_result_without_calling_the_provider():
    provider = FakeAIProvider()  # unconfigured - would raise if called
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run([], context())

    assert result.ranked_tasks == []
    assert "no active tasks" in result.explanation.lower()
    assert provider.received_requests == []


# --- Structured output validation ----------------------------------------------------

def test_invalid_structured_output_falls_back_rather_than_raising():
    """An empty summary fails PrioritizationExplanation's min_length - the
    agent must still return the valid deterministic ranking."""
    tasks = [ranked(1, "A", 1, 90.0, ["Overdue"])]
    provider = FakeAIProvider(structured_response={"summary": ""})
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context())

    assert result.ranked_tasks == tasks
    assert result.explanation  # non-empty fallback


# --- Provider failure falls back rather than failing the whole request ----------------------------------------------------

def test_provider_failure_falls_back_to_a_deterministic_explanation():
    tasks = [ranked(1, "Write report", 1, 87.0, ["Due today", "High importance"])]
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context())

    assert result.ranked_tasks == tasks
    assert "Write report" in result.explanation
    assert "87" in result.explanation


def test_structured_output_error_also_falls_back():
    tasks = [ranked(1, "A", 1, 50.0)]
    provider = FakeAIProvider(structured_response={"not_summary": "oops"})
    agent = SmartPrioritizationAgent(provider=provider)

    result = agent.run(tasks, context())

    assert result.ranked_tasks == tasks
    assert result.explanation


# --- Determinism ----------------------------------------------------

def test_ranking_is_stable_for_identical_inputs():
    tasks = [ranked(1, "A", 1, 90.0), ranked(2, "B", 2, 40.0)]
    provider = FakeAIProvider(structured_response={"summary": "same every time"})
    agent = SmartPrioritizationAgent(provider=provider)

    result_a = agent.run(list(tasks), context())
    result_b = agent.run(list(tasks), context())

    assert [t.task_id for t in result_a.ranked_tasks] == [t.task_id for t in result_b.ranked_tasks]
    assert [t.result.score for t in result_a.ranked_tasks] == [t.result.score for t in result_b.ranked_tasks]


# --- No direct db/ORM access from the agent ----------------------------------------------------

def test_prioritization_agent_module_does_not_import_sqlalchemy_or_crud():
    import ast
    import pathlib

    import app.agents.prioritization as prioritization_module

    tree = ast.parse(pathlib.Path(prioritization_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
