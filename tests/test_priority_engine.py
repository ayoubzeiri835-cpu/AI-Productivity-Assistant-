"""Pure unit tests for the Priority Engine.

These build plain (unpersisted) Task/Tag/Category ORM instances directly -
no database, no HTTP client - since PriorityEngine only ever reads
attributes off the objects it's given and never touches the DB.
"""

from datetime import datetime, timedelta, timezone

from app.models.category import Category
from app.models.tag import Tag
from app.models.task import Task, TaskImportance
from app.schemas.priority import PriorityWeights
from app.services.priority_engine import PriorityContext, PriorityEngine, build_context_from_preferences


def make_task(**overrides) -> Task:
    defaults = {"id": 1, "title": "Task", "duration_minutes": None, "importance": None, "deadline": None}
    defaults.update(overrides)
    return Task(**defaults)


NOW = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)


def context(**overrides) -> PriorityContext:
    kwargs = {"now": NOW}
    kwargs.update(overrides)
    return PriorityContext(**kwargs)


# --- Phase 2: deadline ------------------------------------------------

def test_deadline_score_no_deadline():
    engine = PriorityEngine()
    score, reason = engine.calculate_deadline_score(make_task(deadline=None), context())
    assert score == 20.0
    assert reason is None


def test_deadline_score_overdue():
    engine = PriorityEngine()
    task = make_task(deadline=NOW - timedelta(hours=2))
    score, reason = engine.calculate_deadline_score(task, context())
    assert score == 100.0
    assert reason == "Overdue"


def test_deadline_score_today():
    engine = PriorityEngine()
    task = make_task(deadline=NOW + timedelta(hours=6))
    score, reason = engine.calculate_deadline_score(task, context())
    assert score == 95.0
    assert reason == "Due today"


def test_deadline_score_tomorrow():
    engine = PriorityEngine()
    task = make_task(deadline=NOW + timedelta(hours=30))
    score, reason = engine.calculate_deadline_score(task, context())
    assert score == 85.0
    assert reason == "Due tomorrow"


def test_deadline_score_next_week():
    engine = PriorityEngine()
    task = make_task(deadline=NOW + timedelta(days=5))
    score, reason = engine.calculate_deadline_score(task, context())
    assert 50.0 <= score <= 80.0
    assert reason == "Due this week"


def test_deadline_score_far_future():
    engine = PriorityEngine()
    task = make_task(deadline=NOW + timedelta(days=90))
    score, reason = engine.calculate_deadline_score(task, context())
    assert score == 10.0


def test_deadline_score_is_monotonically_decreasing_with_distance():
    engine = PriorityEngine()
    horizons = [1, 6, 20, 30, 44, 3 * 24, 6 * 24, 20 * 24, 60 * 24]
    scores = [engine.calculate_deadline_score(make_task(deadline=NOW + timedelta(hours=h)), context())[0] for h in horizons]
    assert scores == sorted(scores, reverse=True)


# --- Phase 3: importance ------------------------------------------------

def test_importance_score_unset():
    engine = PriorityEngine()
    score, reason = engine.calculate_importance_score(make_task(importance=None))
    assert score == 40.0
    assert reason is None


def test_importance_score_all_values_are_ordered():
    engine = PriorityEngine()
    low, _ = engine.calculate_importance_score(make_task(importance=TaskImportance.LOW))
    medium, _ = engine.calculate_importance_score(make_task(importance=TaskImportance.MEDIUM))
    high, reason_high = engine.calculate_importance_score(make_task(importance=TaskImportance.HIGH))
    critical, reason_critical = engine.calculate_importance_score(make_task(importance=TaskImportance.CRITICAL))

    assert low < medium < high < critical
    assert reason_high == "High importance"
    assert reason_critical == "Critical importance"


# --- Phase 4: effort -----------------------------------------------------

def test_effort_score_unset_or_zero_is_neutral():
    engine = PriorityEngine()
    assert engine.calculate_effort_score(make_task(duration_minutes=None))[0] == 50.0
    assert engine.calculate_effort_score(make_task(duration_minutes=0))[0] == 50.0


def test_effort_score_decreases_as_duration_grows():
    engine = PriorityEngine()
    durations = [15, 30, 60, 240]
    scores = [engine.calculate_effort_score(make_task(duration_minutes=d))[0] for d in durations]
    assert scores == sorted(scores, reverse=True)
    assert engine.calculate_effort_score(make_task(duration_minutes=15))[1] == "Quick task"


def test_effort_and_deadline_interaction_favors_quick_urgent_task():
    """A short task due today should outscore a long task due today on
    both dimensions individually - the composite should reflect that too."""
    engine = PriorityEngine()
    urgent_quick = make_task(id=1, deadline=NOW + timedelta(hours=2), duration_minutes=15)
    urgent_long = make_task(id=2, deadline=NOW + timedelta(hours=2), duration_minutes=240)

    result_quick = engine.calculate_score(urgent_quick, context())
    result_long = engine.calculate_score(urgent_long, context())

    assert result_quick.breakdown.deadline == result_long.breakdown.deadline
    assert result_quick.breakdown.effort > result_long.breakdown.effort
    assert result_quick.score > result_long.score


# --- Phase 5: dependencies -------------------------------------------------

def test_dependency_score_no_dependents():
    engine = PriorityEngine()
    score, reason = engine.calculate_dependency_score(make_task())
    assert score == 20.0
    assert reason is None


def test_dependency_score_one_dependent():
    engine = PriorityEngine()
    task = make_task()
    task.dependents = [make_task(id=2)]
    score, reason = engine.calculate_dependency_score(task)
    assert score == 55.0
    assert reason == "Unlocks 1 other task"


def test_dependency_score_many_dependents():
    engine = PriorityEngine()
    task = make_task()
    task.dependents = [make_task(id=i) for i in range(2, 7)]
    score, reason = engine.calculate_dependency_score(task)
    assert score == 100.0
    assert "5" in reason


def test_dependency_score_chain_uses_direct_dependents_only():
    """B depends on A (A.dependents = [B]); C depends on B (B.dependents = [C]).
    A's score should reflect only its own direct dependents (1), regardless
    of the rest of the chain."""
    engine = PriorityEngine()
    task_a = make_task(id=1)
    task_b = make_task(id=2)
    task_c = make_task(id=3)
    task_b.dependents = [task_c]
    task_a.dependents = [task_b]

    score_a, _ = engine.calculate_dependency_score(task_a)
    score_b, _ = engine.calculate_dependency_score(task_b)
    score_c, _ = engine.calculate_dependency_score(task_c)

    assert score_a == 55.0
    assert score_b == 55.0
    assert score_c == 20.0


# --- Phase 6: preferences -------------------------------------------------

def test_preference_score_no_match_is_baseline():
    engine = PriorityEngine()
    score, reason = engine.calculate_preference_score(make_task(), context())
    assert score == 30.0
    assert reason is None


def test_preference_score_matching_tag():
    engine = PriorityEngine()
    task = make_task()
    task.tags = [Tag(id=1, name="backend", owner_id=1)]
    score, reason = engine.calculate_preference_score(task, context(preferred_tags=frozenset({"backend"})))
    assert score == 70.0
    assert reason == "Matches a preferred tag"


def test_preference_score_matching_category():
    engine = PriorityEngine()
    task = make_task()
    task.category = Category(id=1, name="Work", owner_id=1)
    score, reason = engine.calculate_preference_score(task, context(preferred_categories=frozenset({"Work"})))
    assert score == 60.0
    assert reason == "Preferred category"


def test_build_context_from_preferences_parses_comma_separated_values():
    from app.models.preference import Preference

    prefs = [
        Preference(id=1, key="preferred_tags", value="backend, urgent", user_id=1),
        Preference(id=2, key="preferred_categories", value="Work", user_id=1),
        Preference(id=3, key="unrelated_key", value="ignored", user_id=1),
    ]
    ctx = build_context_from_preferences(prefs, now=NOW)
    assert ctx.preferred_tags == frozenset({"backend", "urgent"})
    assert ctx.preferred_categories == frozenset({"Work"})
    assert ctx.now == NOW


# --- Phase 7: composite score ----------------------------------------------

def test_composite_score_matches_weighted_sum():
    weights = PriorityWeights(deadline=0.35, importance=0.30, effort=0.10, dependencies=0.15, preferences=0.10)
    engine = PriorityEngine(weights=weights)
    task = make_task(deadline=NOW + timedelta(hours=30), importance=TaskImportance.HIGH, duration_minutes=60)

    result = engine.calculate_score(task, context())

    expected = (
        weights.deadline * result.breakdown.deadline
        + weights.importance * result.breakdown.importance
        + weights.effort * result.breakdown.effort
        + weights.dependencies * result.breakdown.dependencies
        + weights.preferences * result.breakdown.preferences
    )
    assert result.score == round(expected, 1)
    assert 0 <= result.score <= 100
    assert result.task_id == task.id


def test_composite_score_reasons_are_human_readable_and_relevant():
    engine = PriorityEngine()
    task = make_task(deadline=NOW - timedelta(hours=1), importance=TaskImportance.CRITICAL)
    result = engine.calculate_score(task, context())
    assert "Overdue" in result.reasons
    assert "Critical importance" in result.reasons


# --- Phase 8: ranking --------------------------------------------------

def test_rank_tasks_sorts_descending_by_score():
    engine = PriorityEngine()
    low = make_task(id=1, importance=TaskImportance.LOW)
    high = make_task(id=2, importance=TaskImportance.CRITICAL, deadline=NOW - timedelta(hours=1))
    medium = make_task(id=3, importance=TaskImportance.MEDIUM)

    ranked = engine.rank_tasks([low, high, medium], context())

    assert [r.task_id for r in ranked] == [2, 3, 1]
    assert ranked[0].score >= ranked[1].score >= ranked[2].score
