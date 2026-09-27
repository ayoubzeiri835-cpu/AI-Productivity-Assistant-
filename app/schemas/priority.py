from datetime import datetime

from pydantic import BaseModel, Field


class PriorityWeights(BaseModel):
    """Configurable weights for combining the five score components.

    Values are expected to sum to 1.0 but this is not enforced, so callers
    can experiment with custom weightings without the API rejecting them.
    """

    deadline: float = 0.35
    importance: float = 0.30
    effort: float = 0.10
    dependencies: float = 0.15
    preferences: float = 0.10


class PriorityBreakdown(BaseModel):
    """Each component score, 0-100, before weighting.

    Kept on a 0-100 scale (rather than 0.0-1.0) to match the already
    implemented Priority Engine (app/services/priority_engine.py), which
    was built and tested before this contract-only ticket. Reconciling to
    a 0.0-1.0 scale would require changing that already-working engine,
    which is out of scope here.
    """

    deadline: float = Field(ge=0, le=100)
    importance: float = Field(ge=0, le=100)
    effort: float = Field(ge=0, le=100)
    dependencies: float = Field(ge=0, le=100)
    preferences: float = Field(ge=0, le=100)


class PriorityResult(BaseModel):
    """Explainable priority score for a single task, as returned by the
    Priority Engine today (includes task_id and human-readable reasons)."""

    task_id: int
    score: float = Field(ge=0, le=100)
    breakdown: PriorityBreakdown
    reasons: list[str] = []


class PriorityContext(BaseModel):
    """Contextual information needed to score a task without coupling the
    engine/contract layer to the database.

    This is the formal, validated contract for future callers (agents,
    API clients). It is intentionally separate from the lightweight
    dataclass of the same purpose used internally by the current engine
    implementation (app.services.priority_engine.PriorityContext) -
    unifying the two is a future refactor, not part of this ticket.
    """

    now: datetime
    available_minutes_today: int | None = Field(default=None, ge=0)
    preferred_tags: list[str] = []
    preferred_categories: list[int] = []


class RankedTask(BaseModel):
    """A single task's position within a priority ranking."""

    task_id: int
    score: float = Field(ge=0, le=100)
    breakdown: PriorityBreakdown


class PriorityRankingResult(BaseModel):
    """Output contract for ranking multiple tasks. No ranking logic lives
    here - this only describes the shape of the result."""

    tasks: list[RankedTask] = []


# --- TICKET-19: Smart Prioritization Agent ---------------------------------
# The agent never scores or ranks anything itself - `PriorityResult` above
# (task_id, score, breakdown, reasons) is still the deterministic Priority
# Engine's own output and remains authoritative. The contracts below only
# add a request shape and a place to attach the agent's natural-language
# explanation next to that untouched deterministic data.


class PrioritizationRequest(BaseModel):
    """A request to rank and explain the current user's tasks. Never
    carries a user id - current-user scope always comes from the
    authenticated dependency/AgentContext, never from this request."""

    top_n: int = Field(default=5, gt=0, le=20)
    # An availability constraint for the explanation only (e.g. "I have two
    # hours") - never used to change a task's stored duration_minutes.
    available_minutes: int | None = Field(default=None, gt=0)
    # A task referenced by its title (e.g. "why is 'Write report' high
    # priority?"). Resolved to an owned task id by the service layer -
    # never trusted as an id directly, since it may come from an LLM.
    focus_task_title: str | None = None


class PrioritizedTask(BaseModel):
    """One ranked task: its true rank among all of the user's active
    tasks, plus the deterministic Priority Engine result for it, unchanged."""

    task_id: int
    title: str
    rank: int
    result: PriorityResult


class PrioritizationExplanation(BaseModel):
    """The only thing requested from the AIProvider for this ticket: a
    short, human-readable summary of an already-computed ranking. It
    intentionally carries no score/id/task fields, so a model response
    has nothing ranking-relevant left to alter even if it tried."""

    summary: str = Field(min_length=1)


class PrioritizationResult(BaseModel):
    """Structured, explainable prioritization output. `ranked_tasks` is the
    deterministic Priority Engine output (untouched by the agent);
    `explanation` is the agent's natural-language summary of it."""

    ranked_tasks: list[PrioritizedTask] = []
    explanation: str
    focus_task_id: int | None = None
