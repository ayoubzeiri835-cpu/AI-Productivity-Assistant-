import enum

from pydantic import BaseModel, Field


class Recommendation(BaseModel):
    """A single surfaced suggestion (e.g. a stale task, a deep-work slot).

    `type` is a free-form string rather than a fixed enum so future
    recommendation kinds don't require a contract change; the Service
    producing recommendations owns the set of values it emits. As of
    TICKET-20, that service (app/services/task_recommendation.py) only
    ever emits values from RecommendationType below - the string field
    itself is left as-is to avoid breaking existing callers/tests that
    predate that constraint.
    """

    type: str
    title: str
    description: str | None = None
    task_id: int | None = None
    score: float | None = None


class RecommendationResult(BaseModel):
    """Output contract for a recommendation run. No recommendation logic
    lives here - this only describes the shape of the result."""

    recommendations: list[Recommendation] = []


# --- TICKET-20: Recommendation Agent ---------------------------------------
# The agent never invents facts or scores - app/services/task_recommendation.py
# computes every candidate deterministically (from the Task/Calendar Service
# and the existing Priority/Scheduling Engines) before the agent ever runs.
# Its only job is to phrase a title/explanation for a candidate the service
# already produced, referenced strictly by position - never by task id -
# so a model response has no id/score/date field it could invent or alter.


class RecommendationType(str, enum.Enum):
    """The small, explicit set of recommendation categories the service is
    allowed to emit. Kept separate from `Recommendation.type` (still a
    plain str) so existing/older callers passing an arbitrary string are
    unaffected; app/services/task_recommendation.py only ever uses these
    values."""

    FOCUS_NEXT = "FOCUS_NEXT"
    DEEP_WORK = "DEEP_WORK"
    POSTPONED_TASK = "POSTPONED_TASK"
    SCHEDULING_OPPORTUNITY = "SCHEDULING_OPPORTUNITY"
    PRODUCTIVITY_TREND = "PRODUCTIVITY_TREND"
    GENERAL = "GENERAL"


class RecommendationExplanationItem(BaseModel):
    """One phrased explanation for a single candidate, referenced only by
    its position in the candidate list the agent was given - never by
    task_id, so the model has no id field to invent or misuse."""

    candidate_index: int = Field(ge=0)
    title: str = Field(min_length=1)
    explanation: str = Field(min_length=1)


class RecommendationExplanations(BaseModel):
    """The only thing requested from the AIProvider for this ticket: a
    short, human-readable title/explanation per candidate. Carries no
    score/id/date/statistic field, so a response has nothing authoritative
    left to alter even if it tried."""

    items: list[RecommendationExplanationItem] = []
