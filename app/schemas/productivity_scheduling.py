from pydantic import BaseModel, Field

from app.schemas.conflict import Conflict
from app.schemas.priority import PriorityResult
from app.schemas.scheduling import ScheduleResult, SchedulingContext


class ScheduleRequest(BaseModel):
    """API request body for POST /tasks/schedule. Reuses SchedulingContext
    (and its validation) rather than redefining the window/working-hours
    fields; adds only what's specific to invoking the workflow."""

    context: SchedulingContext
    task_ids: list[int] | None = None
    strategy: str | None = None  # "weighted_priority" (default) | "earliest_deadline_first"


class ProductivitySchedulingResult(BaseModel):
    """Result of running the full Priority -> Scheduling -> Conflict
    Detection -> Calendar Sync pipeline for one user's tasks.

    Machine-readable only (no UI strings), so a future Conversation Agent
    can explain what happened: scheduled_task_ids succeeded end-to-end;
    unscheduled_task_ids either didn't fit (see schedule_result) or
    conflicted (see conflicts); sync_failed_task_ids were placed and
    conflict-free but the Calendar Service could not confirm the write.
    """

    priority_results: list[PriorityResult] = []
    schedule_result: ScheduleResult
    conflicts: list[Conflict] = []
    scheduled_task_ids: list[int] = []
    unscheduled_task_ids: list[int] = []
    sync_failed_task_ids: list[int] = []
    # TICKET-21: filled in only by the Scheduler Agent (never by the plain
    # POST /tasks/schedule path, which leaves this None) - a natural-
    # language summary of the fields above. Optional and additive so this
    # contract's existing callers/tests are unaffected.
    explanation: str | None = None


class SchedulingExplanation(BaseModel):
    """The only thing requested from the AIProvider for TICKET-21: a short,
    human-readable summary of an already-computed ProductivitySchedulingResult.
    Carries no schedule/id/time/conflict field, so a response has nothing
    authoritative left to alter even if it tried."""

    summary: str = Field(min_length=1)
