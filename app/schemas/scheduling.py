from datetime import date, datetime, time

from pydantic import BaseModel, Field, field_validator, model_validator


class SchedulingContext(BaseModel):
    """Time window and working-hours constraints for a future Scheduling
    Engine run. Strategy-independent: does not encode which scheduling
    algorithm (greedy, EDF, weighted priority, slot search...) is used."""

    start_date: date
    end_date: date
    working_hours_start: time
    working_hours_end: time

    @model_validator(mode="after")
    def _check_ranges(self) -> "SchedulingContext":
        if self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date")
        if self.working_hours_end <= self.working_hours_start:
            raise ValueError("working_hours_end must be after working_hours_start")
        return self


class ScheduleCandidate(BaseModel):
    """A proposed placement of a single task on the calendar. Independent
    of Google Calendar - no external API objects belong here."""

    task_id: int
    start_datetime: datetime
    end_datetime: datetime
    score: float

    @field_validator("end_datetime")
    @classmethod
    def _end_after_start(cls, end_datetime: datetime, info) -> datetime:
        start_datetime = info.data.get("start_datetime")
        if start_datetime is not None and end_datetime <= start_datetime:
            raise ValueError("end_datetime must be after start_datetime")
        return end_datetime


class ScheduleResult(BaseModel):
    """Output contract for a scheduling run: what got placed, and what
    could not be. Contains no scheduling logic itself."""

    scheduled: list[ScheduleCandidate] = []
    unscheduled_task_ids: list[int] = []


class BusySlot(BaseModel):
    """An already-occupied period the Scheduling Engine must work around
    (e.g. derived from CalendarEvent rows by a future caller - composing
    it from CalendarEvent is out of scope for the engine itself).

    `source`/`event_id`/`task_id` are optional attribution metadata, added
    for TICKET-14's Conflict Detection so a conflict can be traced back to
    the CalendarEvent or already-scheduled task that caused it. They are
    unused by the Scheduling Engine itself and default to None so existing
    callers that only care about the time interval are unaffected.
    """

    start_datetime: datetime
    end_datetime: datetime
    source: str | None = None
    event_id: int | None = None
    task_id: int | None = None

    @field_validator("end_datetime")
    @classmethod
    def _end_after_start(cls, end_datetime: datetime, info) -> datetime:
        start_datetime = info.data.get("start_datetime")
        if start_datetime is not None and end_datetime <= start_datetime:
            raise ValueError("end_datetime must be after start_datetime")
        return end_datetime


class SchedulableTask(BaseModel):
    """A task ready to be considered by the Scheduling Engine: a Priority
    Engine score plus the task metadata (duration, deadline, dependencies)
    that `RankedTask` (TICKET-11/12) does not carry.

    RankedTask is intentionally left unchanged - it is the Priority
    Engine's pure ranking output and is already used/tested. Callers build
    a SchedulableTask per task by combining a RankedTask's `score` with
    that task's own duration_minutes/deadline/dependency ids; the
    Scheduling Engine never recomputes a priority score itself.
    """

    task_id: int
    score: float = Field(ge=0, le=100)
    duration_minutes: int | None = Field(default=None, gt=0)
    deadline: datetime | None = None
    dependencies: list[int] = []
