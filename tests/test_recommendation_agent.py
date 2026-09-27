"""Tests for the Recommendation Agent. Uses FakeAIProvider exclusively - no
real LLM call is made anywhere in this file, and no SQLAlchemy/db is
involved: Recommendation candidates are built by hand, the same plain
shape app/services/task_recommendation.py produces."""

from app.agents.base import AgentContext
from app.agents.recommendation import RecommendationAgent
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.schemas.recommendation import Recommendation, RecommendationType


def context() -> AgentContext:
    return AgentContext(user_id=1)


def candidate(rtype: RecommendationType, title, description, task_id=None, score=None) -> Recommendation:
    return Recommendation(type=rtype.value, title=title, description=description, task_id=task_id, score=score)


# --- Structured recommendations returned ----------------------------------------------------

def test_agent_returns_structured_recommendations():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "highest score", task_id=1, score=80.0)]
    provider = FakeAIProvider(structured_response={"items": []})
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert len(result.recommendations) == 1
    assert result.recommendations[0].type == RecommendationType.FOCUS_NEXT.value


def test_agent_sends_all_candidates_to_the_provider():
    candidates = [
        candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason A", task_id=1, score=80.0),
        candidate(RecommendationType.POSTPONED_TASK, "B overdue", "reason B", task_id=2, score=40.0),
    ]
    provider = FakeAIProvider(structured_response={"items": []})
    agent = RecommendationAgent(provider=provider)

    agent.run(candidates, context())

    sent = provider.received_requests[0]
    assert sent.messages[0].role.value == "system"
    assert "Recommendation Agent" in sent.messages[0].content
    assert "Focus on A" in sent.messages[1].content
    assert "B overdue" in sent.messages[1].content


# --- AI phrasing applied by index, never by id ----------------------------------------------------

def test_ai_explanation_is_applied_to_the_referenced_candidate_by_index():
    candidates = [
        candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason A", task_id=1, score=80.0),
        candidate(RecommendationType.POSTPONED_TASK, "B overdue", "reason B", task_id=2, score=40.0),
    ]
    provider = FakeAIProvider(
        structured_response={"items": [{"candidate_index": 1, "title": "B needs attention", "explanation": "It's overdue."}]}
    )
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations[0].title == "Focus on A"  # untouched
    assert result.recommendations[1].title == "B needs attention"
    assert result.recommendations[1].description == "It's overdue."
    # Facts are preserved even when the text changes.
    assert result.recommendations[1].task_id == 2
    assert result.recommendations[1].score == 40.0


def test_out_of_range_candidate_index_is_ignored():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason", task_id=1, score=80.0)]
    provider = FakeAIProvider(
        structured_response={"items": [{"candidate_index": 99, "title": "ghost", "explanation": "ghost"}]}
    )
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations[0].title == "Focus on A"


def test_duplicate_candidate_index_only_applies_once():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason", task_id=1, score=80.0)]
    provider = FakeAIProvider(
        structured_response={
            "items": [
                {"candidate_index": 0, "title": "First", "explanation": "first"},
                {"candidate_index": 0, "title": "Second", "explanation": "second"},
            ]
        }
    )
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations[0].title == "First"


# --- AI cannot invent/alter facts (id/score/type never change) ----------------------------------------------------

def test_ai_cannot_change_task_id_score_or_type_even_via_extra_fields():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason", task_id=1, score=80.0)]
    provider = FakeAIProvider(
        structured_response={
            "items": [
                {
                    "candidate_index": 0,
                    "title": "New title",
                    "explanation": "New explanation",
                    "task_id": 999,
                    "score": 1.0,
                    "type": "GENERAL",
                }
            ]
        }
    )
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations[0].task_id == 1
    assert result.recommendations[0].score == 80.0
    assert result.recommendations[0].type == RecommendationType.FOCUS_NEXT.value


def test_locked_candidate_type_is_never_rephrased_even_if_referenced_by_index():
    """PRODUCTIVITY_TREND must never be touched by the AI, even if a
    provider tries to target its index directly."""
    candidates = [
        candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason", task_id=1, score=80.0),
        candidate(RecommendationType.PRODUCTIVITY_TREND, "Not enough history yet", "There isn't enough history yet to identify a reliable productivity trend."),
    ]
    provider = FakeAIProvider(
        structured_response={
            "items": [{"candidate_index": 1, "title": "You improved 300%!", "explanation": "Fabricated stat"}]
        }
    )
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    trend = result.recommendations[1]
    assert trend.title == "Not enough history yet"
    assert "300%" not in (trend.description or "")


def test_general_and_trend_only_result_never_calls_the_provider():
    """No AI-explainable candidate exists, so there is nothing useful an
    LLM call could add - it must not be made at all."""
    candidates = [
        candidate(RecommendationType.GENERAL, "You're all caught up", "Nothing urgent."),
        candidate(RecommendationType.PRODUCTIVITY_TREND, "Not enough history yet", "There isn't enough history yet."),
    ]
    provider = FakeAIProvider()  # unconfigured - would raise if called
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert provider.received_requests == []
    assert result.recommendations == candidates


# --- Empty candidates ----------------------------------------------------

def test_empty_candidates_returns_empty_result_without_calling_the_provider():
    provider = FakeAIProvider()  # unconfigured - would raise if called
    agent = RecommendationAgent(provider=provider)

    result = agent.run([], context())

    assert result.recommendations == []
    assert provider.received_requests == []


# --- Provider / structured-output failure falls back rather than failing ----------------------------------------------------

def test_provider_failure_falls_back_to_the_deterministic_candidates():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason A", task_id=1, score=80.0)]
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations == candidates


def test_invalid_structured_output_falls_back_to_the_deterministic_candidates():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason A", task_id=1, score=80.0)]
    provider = FakeAIProvider(structured_response={"items": [{"candidate_index": 0, "title": ""}]})  # missing explanation, empty title
    agent = RecommendationAgent(provider=provider)

    result = agent.run(candidates, context())

    assert result.recommendations == candidates


# --- Determinism of the candidate structure ----------------------------------------------------

def test_facts_are_stable_across_repeated_runs_regardless_of_ai_text():
    candidates = [candidate(RecommendationType.FOCUS_NEXT, "Focus on A", "reason A", task_id=1, score=80.0)]
    provider_a = FakeAIProvider(structured_response={"items": [{"candidate_index": 0, "title": "X", "explanation": "y"}]})
    provider_b = FakeAIProvider(structured_response={"items": [{"candidate_index": 0, "title": "Z", "explanation": "w"}]})
    agent_a = RecommendationAgent(provider=provider_a)
    agent_b = RecommendationAgent(provider=provider_b)

    result_a = agent_a.run(list(candidates), context())
    result_b = agent_b.run(list(candidates), context())

    assert result_a.recommendations[0].task_id == result_b.recommendations[0].task_id
    assert result_a.recommendations[0].score == result_b.recommendations[0].score
    assert result_a.recommendations[0].type == result_b.recommendations[0].type


# --- No direct db/ORM access from the agent ----------------------------------------------------

def test_recommendation_agent_module_does_not_import_sqlalchemy_or_crud():
    import ast
    import pathlib

    import app.agents.recommendation as recommendation_module

    tree = ast.parse(pathlib.Path(recommendation_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
