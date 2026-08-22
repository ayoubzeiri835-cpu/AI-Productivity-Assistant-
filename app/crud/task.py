from sqlalchemy.orm import Session

from app.models.tag import Tag
from app.models.task import Task
from app.schemas.task import TaskCreate, TaskUpdate

_RELATIONSHIP_FIELDS = {"tags", "dependencies"}


def _get_or_create_tag(db: Session, name: str, owner_id: int) -> Tag:
    tag = db.query(Tag).filter(Tag.owner_id == owner_id, Tag.name == name).first()
    if tag:
        return tag
    tag = Tag(name=name, owner_id=owner_id)
    db.add(tag)
    db.flush()
    return tag


def _resolve_tags(db: Session, tag_names: list[str], owner_id: int) -> list[Tag]:
    resolved: list[Tag] = []
    for raw_name in tag_names:
        name = (raw_name or "").strip()
        if not name:
            continue
        tag = _get_or_create_tag(db, name, owner_id)
        if tag not in resolved:
            resolved.append(tag)
    return resolved


def _resolve_dependencies(db: Session, task: Task, dependency_ids: list[int], owner_id: int) -> list[Task]:
    resolved: list[Task] = []
    for dep_id in dependency_ids:
        if task.id is not None and dep_id == task.id:
            raise ValueError("A task cannot depend on itself")
        dep_task = db.query(Task).filter(Task.id == dep_id, Task.owner_id == owner_id).first()
        if not dep_task:
            raise ValueError(f"Dependency task {dep_id} not found")
        if dep_task not in resolved:
            resolved.append(dep_task)
    return resolved


def create_task(db: Session, task_in: TaskCreate, owner_id: int) -> Task:
    task_payload = task_in.model_dump(exclude_unset=True, exclude=_RELATIONSHIP_FIELDS)
    db_task = Task(**task_payload, owner_id=owner_id)
    db.add(db_task)
    db.flush()

    if db_task.recurrence_parent_id is not None and db_task.recurrence_parent_id == db_task.id:
        raise ValueError("A task cannot be its own recurrence parent")

    if task_in.tags is not None:
        db_task.tags = _resolve_tags(db, task_in.tags, owner_id)
    if task_in.dependencies is not None:
        db_task.dependencies = _resolve_dependencies(db, db_task, task_in.dependencies, owner_id)

    db.commit()
    db.refresh(db_task)
    return db_task


def get_tasks_for_user(db: Session, owner_id: int) -> list[Task]:
    return db.query(Task).filter(Task.owner_id == owner_id).order_by(Task.id.desc()).all()


def update_task(db: Session, task: Task, task_in: TaskUpdate) -> Task:
    payload = task_in.model_dump(exclude_unset=True, exclude=_RELATIONSHIP_FIELDS)
    if payload.get("recurrence_parent_id") is not None and payload["recurrence_parent_id"] == task.id:
        raise ValueError("A task cannot be its own recurrence parent")
    for field, value in payload.items():
        setattr(task, field, value)

    if task_in.tags is not None:
        task.tags = _resolve_tags(db, task_in.tags, task.owner_id)
    if task_in.dependencies is not None:
        task.dependencies = _resolve_dependencies(db, task, task_in.dependencies, task.owner_id)

    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: Task):
    db.delete(task)
    db.commit()
