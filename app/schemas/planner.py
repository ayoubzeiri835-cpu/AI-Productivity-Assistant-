from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.task import TaskImportance


class PlannedTask(BaseModel):
    """A single task proposed by the Planner Agent from a natural-language
    goal. Data only - never persisted directly; a Service is responsible
    for turning this into a Task row.

    depends_on_index: 0-based positions into the *same* PlannerResult.tasks
    list, added for TICKET-17. Planned tasks don't have a real database id
    yet, so a dependency can only be expressed as a position within the
    proposed batch - the service that persists the plan is responsible for
    resolving these into real Task ids via the existing dependency
    mechanism (TICKET-7).
    """

    title: str
    description: str | None = None
    deadline: datetime | None = None
    duration_minutes: int | None = Field(default=None, gt=0)
    category_id: int | None = None
    importance: TaskImportance | None = None
    depends_on_index: list[int] = []


class PlannerRequest(BaseModel):
    """Input to the Planner Agent. Data only - no database objects, no
    SQLAlchemy session. `category_id`/`importance` are optional hints the
    caller already knows (e.g. the user picked a category in the UI) that
    the agent should preserve rather than override; they are not looked up
    or trusted from the database by the agent itself."""

    goal: str
    deadline: datetime | None = None
    category_id: int | None = None
    importance: TaskImportance | None = None
    context: str | None = None


class PlannerResult(BaseModel):
    """Output contract for a Planner Agent run. No planning logic lives
    here - this only describes the shape of the result."""

    tasks: list[PlannedTask] = []

    @model_validator(mode="after")
    def _check_dependency_indices(self) -> "PlannerResult":
        count = len(self.tasks)
        for index, task in enumerate(self.tasks):
            for dep_index in task.depends_on_index:
                if dep_index == index:
                    raise ValueError(f"Task at index {index} cannot depend on itself")
                if not (0 <= dep_index < count):
                    raise ValueError(f"Task at index {index} references out-of-range depends_on_index={dep_index}")
        return self
