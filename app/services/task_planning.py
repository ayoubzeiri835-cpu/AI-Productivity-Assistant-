"""Bridges a Planner Agent proposal to the existing Task Service.

    PlannerResult -> task_planning -> crud.task.create_task -> Task -> DB

The Planner Agent never touches SQLAlchemy; this is the explicit boundary
its structured output must pass through. Every normal task-creation rule
still applies (crud.task.create_task/update_task), and category ownership
is checked before anything is created - the agent's output is data, not a
trusted command.
"""

from sqlalchemy.orm import Session

from app.crud.category import get_category_by_owner_and_id
from app.crud.task import create_task, update_task
from app.models.task import Task
from app.schemas.planner import PlannerResult
from app.schemas.task import TaskCreate, TaskUpdate


def create_tasks_from_plan(db: Session, owner_id: int, plan: PlannerResult) -> list[Task]:
    referenced_category_ids = {t.category_id for t in plan.tasks if t.category_id is not None}
    for category_id in referenced_category_ids:
        if get_category_by_owner_and_id(db, owner_id, category_id) is None:
            raise ValueError(f"Category {category_id} not found for this user")

    created: list[Task] = []
    for planned in plan.tasks:
        task_in = TaskCreate(
            title=planned.title,
            description=planned.description,
            deadline=planned.deadline,
            duration_minutes=planned.duration_minutes,
            category_id=planned.category_id,
            importance=planned.importance,
        )
        created.append(create_task(db, task_in, owner_id))

    for index, planned in enumerate(plan.tasks):
        if not planned.depends_on_index:
            continue
        dependency_ids = [created[i].id for i in planned.depends_on_index]
        update_task(db, created[index], TaskUpdate(dependencies=dependency_ids))

    return created
