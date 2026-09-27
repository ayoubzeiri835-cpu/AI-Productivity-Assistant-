"""Tests for the generic IntentRouter (app/agents/router.py). Uses plain
fake handlers - no AIProvider, no db, no real agent involved."""

from app.agents.base import AgentContext
from app.agents.router import IntentRouter
from app.schemas.conversation import ConversationIntentParameters, ConversationResult, Intent


def context() -> AgentContext:
    return AgentContext(user_id=1)


def test_route_dispatches_to_the_registered_handler():
    router = IntentRouter()
    router.register(
        Intent.LIST_TASKS,
        lambda params, ctx: ConversationResult(response="handled", intent=Intent.LIST_TASKS.value),
    )

    result = router.route(Intent.LIST_TASKS, ConversationIntentParameters(), context())

    assert result.response == "handled"


def test_route_passes_parameters_and_context_through_to_the_handler():
    received = {}

    def handler(params, ctx):
        received["params"] = params
        received["ctx"] = ctx
        return ConversationResult(response="ok")

    router = IntentRouter()
    router.register(Intent.CREATE_TASK, handler)
    params = ConversationIntentParameters(title="Task A")
    ctx = context()

    router.route(Intent.CREATE_TASK, params, ctx)

    assert received["params"] is params
    assert received["ctx"] is ctx


def test_unregistered_intent_returns_a_controlled_unavailable_result():
    router = IntentRouter()

    result = router.route(Intent.GET_RECOMMENDATIONS, ConversationIntentParameters(), context())

    assert result.intent == Intent.GET_RECOMMENDATIONS.value
    assert result.action == "unavailable"
    assert "not available" in result.response.lower() or "isn't available" in result.response.lower()


def test_is_supported_reflects_registration():
    router = IntentRouter()
    assert router.is_supported(Intent.LIST_TASKS) is False

    router.register(Intent.LIST_TASKS, lambda params, ctx: ConversationResult(response="ok"))

    assert router.is_supported(Intent.LIST_TASKS) is True


def test_registering_the_same_intent_twice_overrides_the_handler():
    router = IntentRouter()
    router.register(Intent.LIST_TASKS, lambda params, ctx: ConversationResult(response="first"))
    router.register(Intent.LIST_TASKS, lambda params, ctx: ConversationResult(response="second"))

    result = router.route(Intent.LIST_TASKS, ConversationIntentParameters(), context())

    assert result.response == "second"
