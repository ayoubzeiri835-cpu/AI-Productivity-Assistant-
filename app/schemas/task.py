from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.models.task import TaskImportance, TaskStatus
from app.schemas.tag import TagRead


class TaskBase(BaseModel):
    title: str
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    start_datetime: datetime | None = None
    deadline: datetime | None = None
    duration_minutes: int | None = None
    importance: TaskImportance | None = None
    recurrence_rule: str | None = None
    recurrence_parent_id: int | None = None
    category_id: int | None = None

    model_config = ConfigDict(use_enum_values=True)


class TaskCreate(TaskBase):
    tags: list[str] | None = None
    dependencies: list[int] | None = None


class TaskUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    status: TaskStatus | None = None
    start_datetime: datetime | None = None
    deadline: datetime | None = None
    duration_minutes: int | None = None
    importance: TaskImportance | None = None
    recurrence_rule: str | None = None
    recurrence_parent_id: int | None = None
    category_id: int | None = None
    tags: list[str] | None = None
    dependencies: list[int] | None = None


class TaskRead(TaskBase):
    id: int
    owner_id: int
    google_calendar_event_id: str | None = None  # read-only; set server-side only
    tags: list[TagRead] = []
    dependencies: list[int] = []

    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    @field_validator("dependencies", mode="before")
    @classmethod
    def _dependency_ids(cls, value):
        if value is None:
            return []
        return [item.id if hasattr(item, "id") else item for item in value]
