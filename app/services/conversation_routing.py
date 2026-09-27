"""Wires the Conversation Agent's IntentRouter to the real db/user/provider
for one request. This is the only module in the conversation path allowed
to touch SQLAlchemy directly - app/agents/conversation.py and
app/agents/router.py never do.

Each handler reuses an already-implemented, already-tested capability
rather than reimplementing it:
    CREATE_TASK        -> Task Service (app/crud/task.py)
    LIST_TASKS          -> Task Service (app/crud/task.py)
    PLAN_GOAL            -> Planner Agent (app/agents/planner.py, TICKET-17)
    PRIORITIZE_TASKS    -> Smart Prioritization Agent (app/agents/prioritization.py, TICKET-19),
                           via app/services/task_prioritization.py
    SCHEDULE_TASKS       -> Scheduler Agent (app/agents/scheduler.py, TICKET-21),
                           via app/services/task_scheduling.py
    GET_RECOMMENDATIONS -> Recommendation Agent (app/agents/recommendation.py, TICKET-20),
                           via app/services/task_recommendation.py
"""

from datetime import date, datetime, time, timedelta

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.agents.base import AgentContext
from app.agents.planner import PlannerAgent
from app.agents.router import IntentRouter
from app.crud.category import get_category_by_owner_and_id
from app.crud.task import create_task, get_tasks_for_user
from app.infrastructure.ai.errors import AIError
from app.infrastructure.ai.provider import AIProvider
from app.models.user import User
from app.schemas.conversation import ConversationIntentParameters, ConversationResult, Intent
from app.schemas.planner import PlannerRequest
from app.schemas.priority import PrioritizationRequest
from app.schemas.scheduling import SchedulingContext
from app.schemas.task import TaskCreate
from app.services.scheduling_engine import EarliestDeadlineFirstStrategy, WeightedPriorityStrategy
from app.services.task_prioritization import TaskPrioritizationService
from app.services.task_recommendation import TaskRecommendationService
from app.services.task_scheduling import TaskSchedulingService

_STRATEGIES = {
    "weighted_priority": WeightedPriorityStrategy,
    "earliest_deadline_first": EarliestDeadlineFirstStrategy,
}
_DEFAULT_WORKING_HOURS_START = time(9, 0)
_DEFAULT_WORKING_HOURS_END = time(17, 0)


def build_default_router(db: Session, user: User, provider: AIProvider) -> IntentRouter:
    router = IntentRouter()
    router.register(Intent.CREATE_TASK, _make_create_task_handler(db, user))
    router.register(Intent.LIST_TASKS, _make_list_tasks_handler(db, user))
    router.register(Intent.PLAN_GOAL, _make_plan_goal_handler(provider))
    router.register(Intent.PRIORITIZE_TASKS, _make_prioritize_tasks_handler(db, user, provider))
    router.register(Intent.SCHEDULE_TASKS, _make_schedule_tasks_handler(db, user, provider))
    router.register(Intent.GET_RECOMMENDATIONS, _make_get_recommendations_handler(db, user, provider))
    return router


def _make_create_task_handler(db: Session, user: User):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        if not params.title or not params.title.strip():
            return ConversationResult(response="What should the task be called?", intent=Intent.CREATE_TASK.value)

        category_id = params.category_id
        category_note = ""
        if category_id is not None and get_category_by_owner_and_id(db, user.id, category_id) is None:
            category_id = None
            category_note = " (the category you mentioned wasn't found, so I left it uncategorized)"

        task_in = TaskCreate(
            title=params.title,
            description=params.description,
            deadline=params.deadline,
            duration_minutes=params.duration_minutes,
            importance=params.importance,
            category_id=category_id,
        )
        try:
            task = create_task(db, task_in, user.id)
        except ValueError as exc:
            return ConversationResult(response=str(exc), intent=Intent.CREATE_TASK.value, action="failed")

        return ConversationResult(
            response=f'Created task "{task.title}".{category_note}',
            intent=Intent.CREATE_TASK.value,
            action="task_created",
        )

    return handler


def _make_list_tasks_handler(db: Session, user: User):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        tasks = get_tasks_for_user(db, user.id)
        if not tasks:
            return ConversationResult(response="You have no tasks yet.", intent=Intent.LIST_TASKS.value, action="listed")

        lines = [
            f"- {task.title}" + (f" (due {task.deadline.date()})" if task.deadline else "")
            for task in tasks[:10]
        ]
        response = "Here are your tasks:\n" + "\n".join(lines)
        return ConversationResult(response=response, intent=Intent.LIST_TASKS.value, action="listed")

    return handler


def _make_plan_goal_handler(provider: AIProvider):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        if not params.goal or not params.goal.strip():
            return ConversationResult(response="What is the goal you'd like me to plan?", intent=Intent.PLAN_GOAL.value)

        planner_request = PlannerRequest(
            goal=params.goal,
            deadline=params.deadline,
            category_id=params.category_id,
            importance=params.importance,
        )
        try:
            plan = PlannerAgent(provider=provider).run(planner_request, context)
        except AIError:
            return ConversationResult(
                response="I couldn't come up with a plan right now - please try again shortly.",
                intent=Intent.PLAN_GOAL.value,
                action="failed",
            )

        if not plan.tasks:
            return ConversationResult(response="I couldn't break that goal into tasks.", intent=Intent.PLAN_GOAL.value)

        lines = [f"- {task.title}" for task in plan.tasks]
        response = f"I propose {len(plan.tasks)} task(s):\n" + "\n".join(lines) + "\nWould you like me to create them?"
        return ConversationResult(response=response, intent=Intent.PLAN_GOAL.value, action="plan_proposed")

    return handler


def _make_prioritize_tasks_handler(db: Session, user: User, provider: AIProvider):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        request = PrioritizationRequest(
            available_minutes=params.available_minutes,
            focus_task_title=params.focus_task_title,
        )
        try:
            result = TaskPrioritizationService().prioritize_for_user(db, user, provider, request, now=context.now)
        except RuntimeError:
            return ConversationResult(
                response="I couldn't compute your priorities right now - please try again shortly.",
                intent=Intent.PRIORITIZE_TASKS.value,
                action="failed",
            )

        if not result.ranked_tasks:
            return ConversationResult(response=result.explanation, intent=Intent.PRIORITIZE_TASKS.value, action="prioritized")

        lines = [f"{t.rank}. {t.title} (score {t.result.score:.0f})" for t in result.ranked_tasks]
        response = result.explanation + "\n\n" + "\n".join(lines)
        return ConversationResult(response=response, intent=Intent.PRIORITIZE_TASKS.value, action="prioritized")

    return handler


def _make_get_recommendations_handler(db: Session, user: User, provider: AIProvider):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        try:
            result = TaskRecommendationService().recommend_for_user(db, user, provider, now=context.now)
        except RuntimeError:
            return ConversationResult(
                response="I couldn't generate recommendations right now - please try again shortly.",
                intent=Intent.GET_RECOMMENDATIONS.value,
                action="failed",
            )

        if not result.recommendations:
            return ConversationResult(
                response="I don't have any recommendations right now.",
                intent=Intent.GET_RECOMMENDATIONS.value,
                action="recommended",
            )

        lines = [f"- {r.title}: {r.description}" if r.description else f"- {r.title}" for r in result.recommendations]
        response = "\n".join(lines)
        return ConversationResult(response=response, intent=Intent.GET_RECOMMENDATIONS.value, action="recommended")

    return handler


def _make_schedule_tasks_handler(db: Session, user: User, provider: AIProvider):
    def handler(params: ConversationIntentParameters, context: AgentContext) -> ConversationResult:
        if not params.start_date or not params.end_date:
            return ConversationResult(
                response="What date range would you like me to schedule for?",
                intent=Intent.SCHEDULE_TASKS.value,
            )

        working_hours_start = params.time_window_start or _DEFAULT_WORKING_HOURS_START
        if params.time_window_end is not None:
            working_hours_end = params.time_window_end
        elif params.available_minutes is not None:
            # "I have two hours [this afternoon]" - an availability window
            # for scheduling, never a change to any task's stored duration.
            end_dt = datetime.combine(date.min, working_hours_start) + timedelta(minutes=params.available_minutes)
            working_hours_end = end_dt.time()
        else:
            working_hours_end = _DEFAULT_WORKING_HOURS_END

        try:
            scheduling_context = SchedulingContext(
                start_date=params.start_date,
                end_date=params.end_date,
                working_hours_start=working_hours_start,
                working_hours_end=working_hours_end,
            )
        except ValidationError:
            return ConversationResult(
                response="That date/time range doesn't look valid.", intent=Intent.SCHEDULE_TASKS.value
            )

        strategy_cls = _STRATEGIES.get(params.strategy) if params.strategy else None
        commit = bool(params.commit_schedule)

        try:
            result = TaskSchedulingService().schedule_for_user(
                db,
                user,
                provider,
                scheduling_context,
                strategy=strategy_cls() if strategy_cls else None,
                commit=commit,
                now=context.now,
            )
        except RuntimeError:
            return ConversationResult(
                response="I couldn't compute a schedule right now - please try again shortly.",
                intent=Intent.SCHEDULE_TASKS.value,
                action="failed",
            )

        action = "scheduled" if commit else "schedule_proposed"
        response = result.explanation or "Here is the scheduling result."
        return ConversationResult(response=response, intent=Intent.SCHEDULE_TASKS.value, action=action)

    return handler
