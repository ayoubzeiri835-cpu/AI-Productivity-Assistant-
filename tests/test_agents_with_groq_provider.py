"""TICKET-23 — agent/provider compatibility.

Confirms that every existing agent works identically whether it is given
a FakeAIProvider or a (mocked, offline) GroqProvider - the whole point of
the AIProvider abstraction is that agents cannot tell the difference. No
real network call or API key is used anywhere in this file; the `groq.Groq`
client is always replaced with the same stub used in test_groq_provider.py.
"""

import json
from datetime import datetime, timezone

from app.agents.base import AgentContext
from app.agents.conversation import ConversationAgent
from app.agents.planner import PlannerAgent
from app.agents.prioritization import SmartPrioritizationAgent
from app.agents.recommendation import RecommendationAgent
from app.agents.router import IntentRouter
from app.agents.scheduler import SchedulerAgent
from app.infrastructure.ai.groq_provider import GroqProvider
from app.schemas.conflict import ConflictResult
from app.schemas.conversation import ConversationRequest, ConversationResult, Intent
from app.schemas.planner import PlannerRequest
from app.schemas.priority import PriorityBreakdown, PriorityResult, PrioritizedTask
from app.schemas.productivity_scheduling import ProductivitySchedulingResult
from app.schemas.recommendation import Recommendation, RecommendationType
from app.schemas.scheduling import ScheduleResult
from tests.test_groq_provider import _StubCompletion, _StubCompletionsResource, make_provider


def context() -> AgentContext:
    return AgentContext(user_id=1, now=datetime(2026, 6, 15, tzinfo=timezone.utc))


def groq_provider_returning(monkeypatch, payload: dict) -> GroqProvider:
    completions = _StubCompletionsResource(response=_StubCompletion(json.dumps(payload)))
    return make_provider(monkeypatch, completions)


# --- ConversationAgent ----------------------------------------------------

def test_conversation_agent_classifies_and_routes_via_groq_provider(monkeypatch):
    provider = groq_provider_returning(
        monkeypatch, {"intent": "LIST_TASKS", "confidence": 0.9, "parameters": {}}
    )
    router = IntentRouter()
    router.register(Intent.LIST_TASKS, lambda params, ctx: ConversationResult(response="here are your tasks"))
    agent = ConversationAgent(provider=provider, router=router)

    result = agent.run(ConversationRequest(message="what are my tasks?"), context())

    assert result.response == "here are your tasks"


# --- PlannerAgent ----------------------------------------------------

def test_planner_agent_produces_a_valid_plan_via_groq_provider(monkeypatch):
    provider = groq_provider_returning(
        monkeypatch, {"tasks": [{"title": "Outline presentation", "duration_minutes": 30}]}
    )
    agent = PlannerAgent(provider=provider)

    result = agent.run(PlannerRequest(goal="Prepare my presentation"), context())

    assert [t.title for t in result.tasks] == ["Outline presentation"]


# --- SmartPrioritizationAgent ----------------------------------------------------

def test_smart_prioritization_agent_explains_via_groq_provider_without_altering_the_ranking(monkeypatch):
    provider = groq_provider_returning(monkeypatch, {"summary": "Focus on the report first."})
    agent = SmartPrioritizationAgent(provider=provider)
    breakdown = PriorityBreakdown(deadline=90, importance=80, effort=50, dependencies=20, preferences=30)
    ranked = [PrioritizedTask(task_id=1, title="Write report", rank=1, result=PriorityResult(task_id=1, score=87.0, breakdown=breakdown, reasons=["Due today"]))]

    result = agent.run(ranked, context())

    assert result.explanation == "Focus on the report first."
    assert result.ranked_tasks[0].result.score == 87.0  # untouched


# --- RecommendationAgent ----------------------------------------------------

def test_recommendation_agent_phrases_candidates_via_groq_provider_without_altering_facts(monkeypatch):
    provider = groq_provider_returning(
        monkeypatch, {"items": [{"candidate_index": 0, "title": "Focus here", "explanation": "It's overdue."}]}
    )
    agent = RecommendationAgent(provider=provider)
    candidates = [
        Recommendation(type=RecommendationType.POSTPONED_TASK.value, title="Old task", description="reason", task_id=5, score=60.0)
    ]

    result = agent.run(candidates, context())

    assert result.recommendations[0].title == "Focus here"
    assert result.recommendations[0].task_id == 5  # untouched
    assert result.recommendations[0].score == 60.0  # untouched


# --- SchedulerAgent ----------------------------------------------------

def test_scheduler_agent_explains_via_groq_provider_without_altering_the_schedule(monkeypatch):
    provider = groq_provider_returning(monkeypatch, {"summary": "One task was scheduled this morning."})
    agent = SchedulerAgent(provider=provider)
    schedule = ProductivitySchedulingResult(
        schedule_result=ScheduleResult(),
        conflicts=[],
        scheduled_task_ids=[1],
        unscheduled_task_ids=[2],
        sync_failed_task_ids=[],
    )

    result = agent.run(schedule, context())

    assert result.explanation == "One task was scheduled this morning."
    assert result.scheduled_task_ids == [1]  # untouched
    assert result.unscheduled_task_ids == [2]  # untouched
