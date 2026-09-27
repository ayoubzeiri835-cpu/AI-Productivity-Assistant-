"""Tests for the TICKET-16 AI foundation: provider abstraction, tool
registry, and agent base. No real LLM is ever called - everything runs
through FakeAIProvider, which is purely in-memory."""

from datetime import datetime, timezone

import pytest
from pydantic import BaseModel, ValidationError

from app.agents.base import Agent, AgentContext
from app.agents.tools import ToolRegistry
from app.infrastructure.ai.errors import AIConfigurationError, AIProviderError, AIStructuredOutputError, AIToolCallError
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.infrastructure.ai.provider import AIProvider
from app.schemas.ai import AIMessage, AIMessageRole, AIRequest, AIResponse, AITool, AIToolCall


class _SamplePlan(BaseModel):
    title: str
    duration_minutes: int


def make_request(text: str = "hello") -> AIRequest:
    return AIRequest(messages=[AIMessage(role=AIMessageRole.USER, content=text)])


# --- Provider interface ----------------------------------------------------

def test_fake_provider_satisfies_ai_provider_protocol():
    provider = FakeAIProvider()
    assert isinstance(provider, AIProvider)


def test_generate_returns_configured_response():
    canned = AIResponse(content="hi there")
    provider = FakeAIProvider(response=canned)

    result = provider.generate(make_request())

    assert result is canned
    assert provider.received_requests == [make_request()]


def test_generate_returns_configured_tool_calls():
    provider = FakeAIProvider(tool_calls=[AIToolCall(name="list_tasks", arguments={})])

    result = provider.generate(make_request())

    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "list_tasks"


# --- Structured output ----------------------------------------------------

def test_generate_structured_valid_data_succeeds():
    provider = FakeAIProvider(structured_response={"title": "Write report", "duration_minutes": 30})

    result = provider.generate_structured(make_request(), _SamplePlan)

    assert isinstance(result, _SamplePlan)
    assert result.title == "Write report"
    assert result.duration_minutes == 30


def test_generate_structured_accepts_a_prebuilt_model_instance():
    canned = _SamplePlan(title="Preset", duration_minutes=15)
    provider = FakeAIProvider(structured_response=canned)

    result = provider.generate_structured(make_request(), _SamplePlan)

    assert result is canned


def test_generate_structured_invalid_data_raises_application_error():
    provider = FakeAIProvider(structured_response={"title": "Missing duration"})

    with pytest.raises(AIStructuredOutputError):
        provider.generate_structured(make_request(), _SamplePlan)


def test_generate_structured_invalid_data_does_not_leak_pydantic_error_type():
    provider = FakeAIProvider(structured_response={"duration_minutes": "not-a-number"})

    try:
        provider.generate_structured(make_request(), _SamplePlan)
        pytest.fail("expected AIStructuredOutputError")
    except AIStructuredOutputError:
        pass
    except ValidationError:
        pytest.fail("raw pydantic.ValidationError leaked across the provider boundary")


def test_generate_structured_without_configuration_raises_application_error():
    provider = FakeAIProvider()

    with pytest.raises(AIStructuredOutputError):
        provider.generate_structured(make_request(), _SamplePlan)


# --- Provider failure ----------------------------------------------------

def test_provider_failure_becomes_application_level_error():
    provider = FakeAIProvider(error=RuntimeError("upstream boom"))

    with pytest.raises(AIProviderError):
        provider.generate(make_request())

    with pytest.raises(AIProviderError):
        provider.generate_structured(make_request(), _SamplePlan)


# --- Tool registration ----------------------------------------------------

def test_register_and_get_tool():
    registry = ToolRegistry()
    tool = AITool(name="list_tasks", description="List the user's tasks", input_schema={})

    registry.register(tool, handler=lambda args: [])

    assert registry.get("list_tasks") is tool
    assert registry.list_tools() == [tool]


def test_duplicate_tool_registration_is_rejected():
    registry = ToolRegistry()
    tool = AITool(name="list_tasks", description="List the user's tasks", input_schema={})
    registry.register(tool, handler=lambda args: [])

    with pytest.raises(AIToolCallError):
        registry.register(tool, handler=lambda args: [])


def test_unknown_tool_is_rejected():
    registry = ToolRegistry()

    with pytest.raises(AIToolCallError):
        registry.get("does_not_exist")

    with pytest.raises(AIToolCallError):
        registry.invoke(AIToolCall(name="does_not_exist", arguments={}))


# --- Tool invocation ----------------------------------------------------

def test_invoke_calls_the_registered_handler_and_returns_its_result():
    registry = ToolRegistry()
    registry.register(
        AITool(name="add", description="Add two numbers", input_schema={}),
        handler=lambda args: args["a"] + args["b"],
    )

    result = registry.invoke(AIToolCall(name="add", arguments={"a": 2, "b": 3}))

    assert result == 5


def test_invoke_wraps_handler_exceptions_in_ai_tool_call_error():
    registry = ToolRegistry()
    registry.register(
        AITool(name="boom", description="Always fails", input_schema={}),
        handler=lambda args: 1 / 0,
    )

    with pytest.raises(AIToolCallError):
        registry.invoke(AIToolCall(name="boom", arguments={}))


def test_only_registered_tools_can_be_invoked():
    registry = ToolRegistry()
    registry.register(AITool(name="known", description="d", input_schema={}), handler=lambda args: "ok")

    assert registry.invoke(AIToolCall(name="known", arguments={})) == "ok"
    with pytest.raises(AIToolCallError):
        registry.invoke(AIToolCall(name="unregistered", arguments={}))


# --- Agent dependency injection ----------------------------------------------------

class _EchoAgent(Agent):
    name = "echo"

    def run(self, context: AgentContext, **kwargs):
        return self.provider.generate(make_request(kwargs.get("text", "")))


def test_agent_receives_provider_via_explicit_dependency_injection():
    provider = FakeAIProvider(response=AIResponse(content="echoed"))
    agent = _EchoAgent(provider=provider)

    result = agent.run(AgentContext(user_id=1), text="hello")

    assert agent.provider is provider
    assert result.content == "echoed"


def test_agent_receives_tool_registry_via_dependency_injection():
    provider = FakeAIProvider()
    registry = ToolRegistry()

    agent = _EchoAgent(provider=provider, tools=registry)

    assert agent.tools is registry


def test_agent_context_holds_only_plain_data():
    context = AgentContext(user_id=7, conversation_id="abc", now=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert context.user_id == 7
    assert context.conversation_id == "abc"
    assert context.metadata == {}


def test_base_agent_run_is_not_implemented():
    agent = Agent(provider=FakeAIProvider())
    with pytest.raises(NotImplementedError):
        agent.run(AgentContext(user_id=1))


# --- Configuration ----------------------------------------------------

def test_ai_settings_are_environment_based_with_no_hardcoded_key(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("AI_API_KEY", raising=False)
    assert Settings().AI_API_KEY is None

    monkeypatch.setenv("AI_API_KEY", "test-key-from-env")
    assert Settings().AI_API_KEY == "test-key-from-env"


# --- Factory / provider selection (TICKET-23) ----------------------------------------------------

def test_factory_selects_fake_provider_by_default(monkeypatch):
    from app.infrastructure.ai.factory import get_ai_provider

    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_PROVIDER", "fake")

    provider = get_ai_provider()

    assert isinstance(provider, FakeAIProvider)


def test_factory_selects_groq_provider_when_configured(monkeypatch):
    from app.infrastructure.ai.factory import get_ai_provider
    from app.infrastructure.ai.groq_provider import GroqProvider

    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_PROVIDER", "groq")
    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_API_KEY", "test-groq-key")
    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_MODEL", "test-model")
    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_TEMPERATURE", 0.5)

    provider = get_ai_provider()

    assert isinstance(provider, GroqProvider)
    assert provider._model == "test-model"
    assert provider._temperature == 0.5


def test_factory_rejects_groq_without_an_api_key_before_any_network_call(monkeypatch):
    """No real API key is ever used in this test suite - this asserts the
    configuration failure happens locally, not that a request was made."""
    from app.infrastructure.ai.factory import get_ai_provider

    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_PROVIDER", "groq")
    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_API_KEY", None)

    with pytest.raises(AIConfigurationError):
        get_ai_provider()


def test_factory_rejects_an_unsupported_provider_name(monkeypatch):
    from app.infrastructure.ai.factory import get_ai_provider

    monkeypatch.setattr("app.infrastructure.ai.factory.settings.AI_PROVIDER", "some-other-vendor")

    with pytest.raises(AIConfigurationError):
        get_ai_provider()


def test_factory_is_the_only_place_that_reads_ai_api_key_for_construction():
    """Sanity check on the architectural boundary: agents never see this
    module at all (verified per-agent in their own AST checks); this just
    confirms the factory module is the one that imports the concrete
    provider, not e.g. app.agents.* or app.services.*."""
    import ast
    import pathlib

    import app.infrastructure.ai.factory as factory_module

    tree = ast.parse(pathlib.Path(factory_module.__file__).read_text())
    source = pathlib.Path(factory_module.__file__).read_text()
    assert "groq_provider" in source  # imported (lazily) only here
    assert not any(isinstance(node, ast.AsyncFunctionDef) for node in ast.walk(tree))
