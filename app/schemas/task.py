from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.task import TaskStatus


class TaskBase(BaseModel):
    title: str
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    start_datetime: datetime | None = None
    duration_minutes: int | None = None
    google_calendar_event_id: str | None = None
    category_id: int | None = None

    model_config = ConfigDict(use_enum_values=True)


class TaskCreate(TaskBase):
    pass


class TaskUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    status: TaskStatus | None = None
    start_datetime: datetime | None = None
    duration_minutes: int | None = None
    google_calendar_event_id: str | None = None
    category_id: int | None = None


class TaskRead(TaskBase):
    id: int
    owner_id: int

    model_config = ConfigDict(from_attributes=True, use_enum_values=True)
