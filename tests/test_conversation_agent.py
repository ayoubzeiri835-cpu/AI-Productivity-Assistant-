"""Tests for the Conversation Agent. Uses FakeAIProvider exclusively - no
real LLM call is made anywhere in this file. Routing is exercised against a
plain IntentRouter with fake handlers so these tests stay independent of
the db-backed handlers in app/services/conversation_routing.py (covered
separately in tests/test_conversation_routing.py)."""

import pytest

from app.agents.base import AgentContext
from app.agents.conversation import ConversationAgent
from app.agents.router import IntentRouter
from app.infrastructure.ai.errors import AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.schemas.conversation import ConversationRequest, ConversationResult, Intent


def context() -> AgentContext:
    return AgentContext(user_id=1)


def make_router(intent: Intent, response: str = "routed") -> IntentRouter:
    router = IntentRouter()
    router.register(intent, lambda params, ctx: ConversationResult(response=response, intent=intent.value))
    return router


# --- Classification request shape ----------------------------------------------------

def test_agent_sends_system_and_user_messages_to_the_provider():
    provider = FakeAIProvider(structured_response={"intent": "LIST_TASKS", "parameters": {}})
    agent = ConversationAgent(provider=provider, router=make_router(Intent.LIST_TASKS))

    agent.run(ConversationRequest(message="what are my tasks?"), context())

    assert len(provider.received_requests) == 1
    sent = provider.received_requests[0]
    assert sent.messages[0].role.value == "system"
    assert sent.messages[1].role.value == "user"
    assert sent.messages[1].content == "what are my tasks?"
    assert "Conversation Agent" in sent.messages[0].content


# --- Routing ----------------------------------------------------

def test_recognized_intent_is_routed_to_its_handler():
    provider = FakeAIProvider(
        structured_response={"intent": "LIST_TASKS", "confidence": 0.95, "parameters": {}}
    )
    agent = ConversationAgent(provider=provider, router=make_router(Intent.LIST_TASKS, response="here are your tasks"))

    result = agent.run(ConversationRequest(message="what are my tasks?"), context())

    assert result.response == "here are your tasks"


def test_parameters_extracted_by_the_classifier_reach_the_handler():
    received = {}
    router = IntentRouter()
    router.register(Intent.CREATE_TASK, lambda params, ctx: received.setdefault("params", params) or ConversationResult(response="ok"))
    provider = FakeAIProvider(
        structured_response={
            "intent": "CREATE_TASK",
            "confidence": 0.9,
            "parameters": {"title": "Write report", "duration_minutes": 45},
        }
    )
    agent = ConversationAgent(provider=provider, router=router)

    agent.run(ConversationRequest(message="add a task to write a report, 45 minutes"), context())

    assert received["params"].title == "Write report"
    assert received["params"].duration_minutes == 45


def test_unregistered_but_recognized_intent_falls_back_to_the_routers_unavailable_response():
    provider = FakeAIProvider(
        structured_response={"intent": "GET_RECOMMENDATIONS", "confidence": 0.8, "parameters": {}}
    )
    agent = ConversationAgent(provider=provider, router=IntentRouter())

    result = agent.run(ConversationRequest(message="any advice?"), context())

    assert result.intent == "GET_RECOMMENDATIONS"
    assert result.action == "unavailable"


# --- UNKNOWN handling ----------------------------------------------------

def test_unknown_intent_returns_a_clarification_without_touching_the_router():
    router_calls = []
    router = IntentRouter()
    router.register(Intent.LIST_TASKS, lambda params, ctx: router_calls.append(1) or ConversationResult(response="x"))
    provider = FakeAIProvider(structured_response={"intent": "UNKNOWN", "confidence": 0.1, "parameters": {}})
    agent = ConversationAgent(provider=provider, router=router)

    result = agent.run(ConversationRequest(message="asdkjaslkdj"), context())

    assert result.intent == "UNKNOWN"
    assert router_calls == []
    assert "?" in result.response


# --- Low-confidence gating on destructive intents ----------------------------------------------------

def test_low_confidence_create_task_asks_for_clarification_instead_of_routing():
    router_calls = []
    router = IntentRouter()
    router.register(Intent.CREATE_TASK, lambda params, ctx: router_calls.append(1) or ConversationResult(response="created"))
    provider = FakeAIProvider(
        structured_response={"intent": "CREATE_TASK", "confidence": 0.2, "parameters": {"title": "Maybe a task"}}
    )
    agent = ConversationAgent(provider=provider, router=router)

    result = agent.run(ConversationRequest(message="maybe I should do something"), context())

    assert router_calls == []
    assert result.intent == "CREATE_TASK"
    assert result.response != "created"


def test_low_confidence_schedule_tasks_asks_for_clarification_instead_of_routing():
    router = make_router(Intent.SCHEDULE_TASKS, response="scheduled")
    provider = FakeAIProvider(
        structured_response={"intent": "SCHEDULE_TASKS", "confidence": 0.3, "parameters": {}}
    )
    agent = ConversationAgent(provider=provider, router=router)

    result = agent.run(ConversationRequest(message="schedule stuff maybe"), context())

    assert result.response != "scheduled"


def test_low_confidence_read_only_intent_is_still_routed():
    """LIST_TASKS is not destructive, so low confidence should not block it -
    only CREATE_TASK/SCHEDULE_TASKS require a confident classification."""
    provider = FakeAIProvider(
        structured_response={"intent": "LIST_TASKS", "confidence": 0.1, "parameters": {}}
    )
    agent = ConversationAgent(provider=provider, router=make_router(Intent.LIST_TASKS, response="here they are"))

    result = agent.run(ConversationRequest(message="tasks?"), context())

    assert result.response == "here they are"


def test_missing_confidence_does_not_block_routing():
    provider = FakeAIProvider(structured_response={"intent": "CREATE_TASK", "parameters": {"title": "Task"}})
    agent = ConversationAgent(provider=provider, router=make_router(Intent.CREATE_TASK, response="created"))

    result = agent.run(ConversationRequest(message="add a task"), context())

    assert result.response == "created"


# --- Structured output validation ----------------------------------------------------

def test_invalid_intent_value_raises_application_error():
    provider = FakeAIProvider(structured_response={"intent": "DELETE_EVERYTHING", "parameters": {}})
    agent = ConversationAgent(provider=provider, router=IntentRouter())

    with pytest.raises(AIStructuredOutputError):
        agent.run(ConversationRequest(message="do something"), context())


def test_negative_duration_parameter_is_rejected():
    provider = FakeAIProvider(
        structured_response={"intent": "CREATE_TASK", "parameters": {"title": "Task", "duration_minutes": -10}}
    )
    agent = ConversationAgent(provider=provider, router=IntentRouter())

    with pytest.raises(AIStructuredOutputError):
        agent.run(ConversationRequest(message="add a task"), context())


# --- Provider failure ----------------------------------------------------

def test_provider_failure_surfaces_as_normalized_ai_provider_error():
    provider = FakeAIProvider(error=RuntimeError("upstream is down"))
    agent = ConversationAgent(provider=provider, router=IntentRouter())

    with pytest.raises(AIProviderError):
        agent.run(ConversationRequest(message="add a task"), context())


# --- No direct db/service access from the agent or router ----------------------------------------------------

def test_conversation_agent_module_does_not_import_sqlalchemy_or_services():
    import ast
    import pathlib

    import app.agents.conversation as conversation_module

    tree = ast.parse(pathlib.Path(conversation_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
    assert not any(name.startswith("app.services") for name in imported_names)


def test_intent_router_module_does_not_import_sqlalchemy():
    import ast
    import pathlib

    import app.agents.router as router_module

    tree = ast.parse(pathlib.Path(router_module.__file__).read_text())
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_names.add(node.module)

    assert not any("sqlalchemy" in name for name in imported_names)
    assert not any(name.startswith("app.crud") for name in imported_names)
    assert not any(name.startswith("app.database") for name in imported_names)
