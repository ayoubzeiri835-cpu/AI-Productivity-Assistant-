"""Pure priority-scoring engine.

Given a Task (and optional user context/preferences), computes a
deterministic, explainable 0-100 priority score. This module never reads
from or writes to the database and never mutates a Task - it is a pure
calculation component:

    Task + PriorityContext -> PriorityEngine -> PriorityResult

Ranking and any UI/scheduling decisions based on the result are the
caller's responsibility.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.models.preference import Preference
from app.models.task import Task, TaskImportance
from app.schemas.priority import PriorityBreakdown, PriorityResult, PriorityWeights

DEFAULT_WEIGHTS = PriorityWeights()

_IMPORTANCE_SCORES = {
    TaskImportance.LOW: 20.0,
    TaskImportance.MEDIUM: 50.0,
    TaskImportance.HIGH: 75.0,
    TaskImportance.CRITICAL: 100.0,
}


@dataclass
class PriorityContext:
    """Everything the engine needs beyond the task itself.

    now: injected (rather than always datetime.now()) so deadline scoring
    is deterministic and testable.
    """

    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    preferred_tags: frozenset[str] = frozenset()
    preferred_categories: frozenset[str] = frozenset()


def build_context_from_preferences(preferences: list[Preference], now: datetime | None = None) -> PriorityContext:
    """Reads the minimal preference convention this engine understands.

    Preference is a flat (user_id, key) -> value store, so "preferred tags"
    and "preferred categories" are each a single comma-separated value under
    a well-known key rather than one row per tag/category.
    """
    preferred_tags: set[str] = set()
    preferred_categories: set[str] = set()

    for pref in preferences:
        if pref.key == "preferred_tags":
            preferred_tags = {v.strip() for v in pref.value.split(",") if v.strip()}
        elif pref.key == "preferred_categories":
            preferred_categories = {v.strip() for v in pref.value.split(",") if v.strip()}

    kwargs = {"preferred_tags": frozenset(preferred_tags), "preferred_categories": frozenset(preferred_categories)}
    if now is not None:
        kwargs["now"] = now
    return PriorityContext(**kwargs)


def _as_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _importance_value(importance) -> TaskImportance | None:
    if importance is None:
        return None
    if isinstance(importance, TaskImportance):
        return importance
    try:
        return TaskImportance(importance)
    except ValueError:
        return None


class PriorityEngine:
    def __init__(self, weights: PriorityWeights | None = None):
        self.weights = weights or DEFAULT_WEIGHTS

    def calculate_deadline_score(self, task: Task, context: PriorityContext) -> tuple[float, str | None]:
        if not task.deadline:
            return 20.0, None

        deadline = _as_aware(task.deadline)
        delta_hours = (deadline - context.now).total_seconds() / 3600.0

        if delta_hours < 0:
            return 100.0, "Overdue"
        if delta_hours <= 24:
            return 95.0, "Due today"
        if delta_hours <= 48:
            return 85.0, "Due tomorrow"

        days = delta_hours / 24.0
        if days <= 7:
            score = 80.0 - ((days - 2) / 5.0) * 30.0
            return round(score, 1), "Due this week"
        if days <= 30:
            score = 50.0 - ((days - 7) / 23.0) * 35.0
            return round(max(score, 15.0), 1), None
        return 10.0, None

    def calculate_importance_score(self, task: Task) -> tuple[float, str | None]:
        importance = _importance_value(task.importance)
        if importance is None:
            return 40.0, None

        score = _IMPORTANCE_SCORES[importance]
        if importance == TaskImportance.CRITICAL:
            return score, "Critical importance"
        if importance == TaskImportance.HIGH:
            return score, "High importance"
        return score, None

    def calculate_effort_score(self, task: Task) -> tuple[float, str | None]:
        duration = task.duration_minutes
        if not duration or duration <= 0:
            return 50.0, None
        if duration <= 15:
            return 100.0, "Quick task"
        if duration <= 30:
            return 85.0, None
        if duration <= 60:
            return 65.0, None
        if duration <= 120:
            return 45.0, None
        if duration <= 240:
            return 30.0, None
        return 15.0, "Large time investment"

    def calculate_dependency_score(self, task: Task) -> tuple[float, str | None]:
        dependents_count = len(task.dependents or [])
        if dependents_count == 0:
            return 20.0, None
        if dependents_count == 1:
            return 55.0, "Unlocks 1 other task"
        if dependents_count <= 3:
            return 80.0, f"Unlocks {dependents_count} other tasks"
        return 100.0, f"Unlocks {dependents_count} other tasks"

    def calculate_preference_score(self, task: Task, context: PriorityContext) -> tuple[float, str | None]:
        score = 30.0
        reason = None

        task_tag_names = {t.name for t in (task.tags or [])}
        if context.preferred_tags and task_tag_names & context.preferred_tags:
            score += 40.0
            reason = "Matches a preferred tag"

        category_name = task.category.name if task.category else None
        if category_name and context.preferred_categories and category_name in context.preferred_categories:
            score += 30.0
            reason = reason or "Preferred category"

        return min(score, 100.0), reason

    def calculate_score(self, task: Task, context: PriorityContext | None = None) -> PriorityResult:
        context = context or PriorityContext()

        deadline_score, deadline_reason = self.calculate_deadline_score(task, context)
        importance_score, importance_reason = self.calculate_importance_score(task)
        effort_score, effort_reason = self.calculate_effort_score(task)
        dependency_score, dependency_reason = self.calculate_dependency_score(task)
        preference_score, preference_reason = self.calculate_preference_score(task, context)

        breakdown = PriorityBreakdown(
            deadline=deadline_score,
            importance=importance_score,
            effort=effort_score,
            dependencies=dependency_score,
            preferences=preference_score,
        )

        composite = (
            self.weights.deadline * deadline_score
            + self.weights.importance * importance_score
            + self.weights.effort * effort_score
            + self.weights.dependencies * dependency_score
            + self.weights.preferences * preference_score
        )

        reasons = [
            r
            for r in (deadline_reason, importance_reason, dependency_reason, effort_reason, preference_reason)
            if r
        ]

        return PriorityResult(
            task_id=task.id,
            score=round(composite, 1),
            breakdown=breakdown,
            reasons=reasons,
        )

    def rank_tasks(self, tasks: list[Task], context: PriorityContext | None = None) -> list[PriorityResult]:
        context = context or PriorityContext()
        results = [self.calculate_score(task, context) for task in tasks]
        results.sort(key=lambda result: result.score, reverse=True)
        return results
