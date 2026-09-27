import enum
from datetime import date, datetime, time

from pydantic import BaseModel, Field

from app.models.task import TaskImportance


class ConversationRequest(BaseModel):
    """A single message sent to the Conversation Agent."""

    message: str
    conversation_id: str | None = None


class ConversationResult(BaseModel):
    """The Conversation Agent's reply. `intent`/`action` are optional since
    not every turn results in a routed action (e.g. a clarification)."""

    response: str
    intent: str | None = None
    action: str | None = None


class Intent(str, enum.Enum):
    """Every intent the Conversation Agent can classify a message as.
    UNKNOWN covers anything ambiguous or unsupported - it is never omitted
    so the classifier always has a safe fallback instead of guessing."""

    CREATE_TASK = "CREATE_TASK"
    PLAN_GOAL = "PLAN_GOAL"
    LIST_TASKS = "LIST_TASKS"
    PRIORITIZE_TASKS = "PRIORITIZE_TASKS"
    SCHEDULE_TASKS = "SCHEDULE_TASKS"
    GET_RECOMMENDATIONS = "GET_RECOMMENDATIONS"
    UNKNOWN = "UNKNOWN"


class ConversationIntentParameters(BaseModel):
    """Structured, per-field parameters the classifier may extract from the
    message. Every field is optional and only the ones relevant to the
    classified intent are expected to be set - the model is intentionally
    flat (rather than a discriminated union per intent) so a single
    generate_structured() call can classify and extract in one round trip.
    Values here are LLM-supplied and untrusted: a handler must still apply
    its own ownership/validation rules before acting on them."""

    title: str | None = None
    description: str | None = None
    goal: str | None = None
    deadline: datetime | None = None
    duration_minutes: int | None = Field(default=None, gt=0)
    importance: TaskImportance | None = None
    category_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    strategy: str | None = None
    # PRIORITIZE_TASKS only: an availability constraint (e.g. "I have two
    # hours") for the explanation, and/or a task referenced by title (e.g.
    # "why is 'Write report' high priority?"). Never an id - a title is
    # resolved to an owned task by the service layer, never trusted as-is.
    available_minutes: int | None = Field(default=None, gt=0)
    focus_task_title: str | None = None
    # SCHEDULE_TASKS only: a concrete time-of-day window (e.g. "between
    # 14:00 and 17:00", "this afternoon" -> a reasonable afternoon range).
    # Falls back to the Scheduling Engine's existing default working hours
    # when not stated - never invented beyond what the message implies.
    time_window_start: time | None = None
    time_window_end: time | None = None
    # True only when the user explicitly wants tasks actually scheduled/
    # booked now (e.g. "schedule my tasks"). False/absent for a
    # hypothetical/exploratory question (e.g. "what would my schedule look
    # like") - defaults to a read-only proposal when unclear, since
    # committing is the riskier action.
    commit_schedule: bool | None = None


class ConversationIntent(BaseModel):
    """The Conversation Agent's structured classification of one message."""

    intent: Intent
    confidence: float | None = Field(default=None, ge=0, le=1)
    parameters: ConversationIntentParameters = ConversationIntentParameters()
