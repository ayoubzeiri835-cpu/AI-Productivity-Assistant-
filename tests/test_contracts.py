"""Tests for the Service/Agent contract layer (app/schemas/*).

These test the contracts themselves - construction, defaults, and
validation - not any business logic. No engine, service, or business
logic is implemented or exercised here.
"""

from datetime import date, datetime, time, timezone

import pytest
from pydantic import ValidationError

from app.schemas.conversation import ConversationRequest, ConversationResult
from app.schemas.planner import PlannedTask, PlannerResult
from app.schemas.priority import (
    PriorityBreakdown,
    PriorityContext,
    PriorityRankingResult,
    PriorityResult,
    RankedTask,
)
from app.schemas.recommendation import Recommendation, RecommendationResult
from app.schemas.scheduling import ScheduleCandidate, ScheduleResult, SchedulingContext


def make_breakdown(**overrides) -> dict:
    values = {"deadline": 90.0, "importance": 75.0, "effort": 60.0, "dependencies": 80.0, "preferences": 50.0}
    values.update(overrides)
    return values


# --- Priority --------------------------------------------------------------

def test_valid_priority_breakdown():
    breakdown = PriorityBreakdown(**make_breakdown())
    assert breakdown.deadline == 90.0
    assert breakdown.preferences == 50.0


def test_priority_breakdown_component_outside_range_is_rejected():
    with pytest.raises(ValidationError):
        PriorityBreakdown(**make_breakdown(deadline=150.0))
    with pytest.raises(ValidationError):
        PriorityBreakdown(**make_breakdown(effort=-1.0))


def test_valid_priority_result():
    result = PriorityResult(task_id=1, score=76.5, breakdown=PriorityBreakdown(**make_breakdown()))
    assert result.task_id == 1
    assert result.score == 76.5
    assert result.reasons == []


def test_priority_result_score_outside_range_is_rejected():
    with pytest.raises(ValidationError):
        PriorityResult(task_id=1, score=101.0, breakdown=PriorityBreakdown(**make_breakdown()))
    with pytest.raises(ValidationError):
        PriorityResult(task_id=1, score=-5.0, breakdown=PriorityBreakdown(**make_breakdown()))


def test_valid_priority_context_with_defaults():
    ctx = PriorityContext(now=datetime(2026, 6, 15, tzinfo=timezone.utc))
    assert ctx.available_minutes_today is None
    assert ctx.preferred_tags == []
    assert ctx.preferred_categories == []


def test_priority_context_negative_available_minutes_is_rejected():
    with pytest.raises(ValidationError):
        PriorityContext(now=datetime(2026, 6, 15, tzinfo=timezone.utc), available_minutes_today=-10)


def test_valid_priority_ranking_result():
    ranked = RankedTask(task_id=1, score=90.0, breakdown=PriorityBreakdown(**make_breakdown()))
    result = PriorityRankingResult(tasks=[ranked])
    assert len(result.tasks) == 1
    assert result.tasks[0].task_id == 1


def test_priority_ranking_result_defaults_to_empty():
    assert PriorityRankingResult().tasks == []


# --- Scheduling --------------------------------------------------------------

def test_valid_scheduling_context():
    ctx = SchedulingContext(
        start_date=date(2026, 6, 15),
        end_date=date(2026, 6, 20),
        working_hours_start=time(9, 0),
        working_hours_end=time(17, 0),
    )
    assert ctx.end_date > ctx.start_date


def test_scheduling_context_end_date_before_start_date_is_rejected():
    with pytest.raises(ValidationError):
        SchedulingContext(
            start_date=date(2026, 6, 20),
            end_date=date(2026, 6, 15),
            working_hours_start=time(9, 0),
            working_hours_end=time(17, 0),
        )


def test_scheduling_context_working_hours_end_before_start_is_rejected():
    with pytest.raises(ValidationError):
        SchedulingContext(
            start_date=date(2026, 6, 15),
            end_date=date(2026, 6, 20),
            working_hours_start=time(17, 0),
            working_hours_end=time(9, 0),
        )


def test_valid_schedule_candidate():
    candidate = ScheduleCandidate(
        task_id=1,
        start_datetime=datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc),
        end_datetime=datetime(2026, 6, 15, 11, 0, tzinfo=timezone.utc),
        score=80.0,
    )
    assert candidate.end_datetime > candidate.start_datetime


def test_schedule_candidate_end_before_or_equal_start_is_rejected():
    with pytest.raises(ValidationError):
        ScheduleCandidate(
            task_id=1,
            start_datetime=datetime(2026, 6, 15, 11, 0, tzinfo=timezone.utc),
            end_datetime=datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc),
            score=80.0,
        )
    with pytest.raises(ValidationError):
        same = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
        ScheduleCandidate(task_id=1, start_datetime=same, end_datetime=same, score=80.0)


def test_valid_schedule_result():
    candidate = ScheduleCandidate(
        task_id=1,
        start_datetime=datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc),
        end_datetime=datetime(2026, 6, 15, 11, 0, tzinfo=timezone.utc),
        score=80.0,
    )
    result = ScheduleResult(scheduled=[candidate], unscheduled_task_ids=[2, 3])
    assert len(result.scheduled) == 1
    assert result.unscheduled_task_ids == [2, 3]


def test_schedule_result_defaults_to_empty():
    result = ScheduleResult()
    assert result.scheduled == []
    assert result.unscheduled_task_ids == []


# --- Planner --------------------------------------------------------------

def test_valid_planned_task():
    task = PlannedTask(title="Finish API authentication", duration_minutes=60)
    assert task.title == "Finish API authentication"
    assert task.duration_minutes == 60


def test_planned_task_optional_metadata_defaults_to_none():
    task = PlannedTask(title="Minimal task")
    assert task.description is None
    assert task.deadline is None
    assert task.duration_minutes is None
    assert task.category_id is None
    assert task.importance is None


def test_planned_task_invalid_duration_is_rejected():
    with pytest.raises(ValidationError):
        PlannedTask(title="Bad duration", duration_minutes=0)
    with pytest.raises(ValidationError):
        PlannedTask(title="Bad duration", duration_minutes=-15)


def test_planned_task_reuses_existing_importance_enum():
    from app.models.task import TaskImportance

    task = PlannedTask(title="Important task", importance=TaskImportance.HIGH)
    assert task.importance == TaskImportance.HIGH


def test_valid_planner_result():
    result = PlannerResult(tasks=[PlannedTask(title="A"), PlannedTask(title="B")])
    assert len(result.tasks) == 2


# --- Recommendation --------------------------------------------------------------

def test_valid_recommendation():
    rec = Recommendation(type="stale_task", title="Follow up on proposal", task_id=5, score=42.0)
    assert rec.type == "stale_task"
    assert rec.task_id == 5


def test_recommendation_optional_fields_default_to_none():
    rec = Recommendation(type="deep_work", title="Block 2 hours for deep work")
    assert rec.description is None
    assert rec.task_id is None
    assert rec.score is None


def test_valid_recommendation_result():
    result = RecommendationResult(
        recommendations=[Recommendation(type="stale_task", title="Old task")],
    )
    assert len(result.recommendations) == 1


def test_recommendation_result_defaults_to_empty():
    assert RecommendationResult().recommendations == []


# --- Conversation --------------------------------------------------------------

def test_valid_conversation_request():
    req = ConversationRequest(message="What should I work on today?", conversation_id="abc-123")
    assert req.message == "What should I work on today?"
    assert req.conversation_id == "abc-123"


def test_conversation_request_conversation_id_is_optional():
    req = ConversationRequest(message="Hello")
    assert req.conversation_id is None


def test_valid_conversation_result():
    result = ConversationResult(response="Here are your top priorities.", intent="list_priorities", action=None)
    assert result.response == "Here are your top priorities."
    assert result.intent == "list_priorities"
    assert result.action is None


def test_conversation_result_intent_and_action_are_optional():
    result = ConversationResult(response="Just a reply.")
    assert result.intent is None
    assert result.action is None
