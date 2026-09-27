"""Tests for GroqProvider (TICKET-23). The real `groq.Groq` client is
always replaced with a stub - no network call is ever made and no real
API key is ever used, including in these tests."""

import json

import pytest
from pydantic import BaseModel

from app.infrastructure.ai.errors import AIConfigurationError, AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.groq_provider import DEFAULT_MODEL, DEFAULT_TEMPERATURE, GroqProvider
from app.schemas.ai import AIMessage, AIMessageRole, AIRequest, AIUsage


class _SamplePlan(BaseModel):
    title: str
    duration_minutes: int


class _StubUsage:
    def __init__(self, prompt_tokens=10, completion_tokens=5, total_tokens=15):
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = total_tokens


class _StubMessage:
    def __init__(self, content):
        self.content = content


class _StubChoice:
    def __init__(self, content):
        self.message = _StubMessage(content)


class _StubCompletion:
    def __init__(self, content, usage=None):
        self.choices = [_StubChoice(content)]
        self.usage = usage


class _StubCompletionsResource:
    """Stands in for client.chat.completions - records every call and
    returns/raises whatever the test configured, exactly like
    FakeAIProvider does for the whole AIProvider boundary."""

    def __init__(self, response=None, error: Exception | None = None):
        self._response = response
        self._error = error
        self.received_kwargs: list[dict] = []

    def create(self, **kwargs):
        self.received_kwargs.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class _StubChatResource:
    def __init__(self, completions: _StubCompletionsResource):
        self.completions = completions


class _StubGroqClient:
    def __init__(self, completions: _StubCompletionsResource, **_ignored):
        self.chat = _StubChatResource(completions)


def make_provider(monkeypatch, completions: _StubCompletionsResource, **kwargs) -> GroqProvider:
    monkeypatch.setattr("groq.Groq", lambda **client_kwargs: _StubGroqClient(completions, **client_kwargs))
    return GroqProvider(api_key="test-only-fake-key", **kwargs)


def make_request(text: str = "hello") -> AIRequest:
    return AIRequest(messages=[AIMessage(role=AIMessageRole.USER, content=text)])


# --- Configuration ----------------------------------------------------

def test_missing_api_key_raises_configuration_error_without_any_network_attempt(monkeypatch):
    calls = []
    monkeypatch.setattr("groq.Groq", lambda **kwargs: calls.append(kwargs))

    with pytest.raises(AIConfigurationError):
        GroqProvider(api_key=None)

    assert calls == []  # the Groq client was never even constructed


def test_missing_api_key_message_never_contains_a_key_value():
    with pytest.raises(AIConfigurationError) as exc_info:
        GroqProvider(api_key=None)

    assert "test-only-fake-key" not in str(exc_info.value)


def test_model_defaults_when_not_configured(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok"))
    provider = make_provider(monkeypatch, completions)

    provider.generate(make_request())

    assert completions.received_kwargs[0]["model"] == DEFAULT_MODEL


def test_model_and_temperature_are_configurable(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok"))
    provider = make_provider(monkeypatch, completions, model="a-configured-model", temperature=0.9)

    provider.generate(make_request())

    assert completions.received_kwargs[0]["model"] == "a-configured-model"
    assert completions.received_kwargs[0]["temperature"] == 0.9


def test_request_level_model_and_temperature_override_provider_defaults(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok"))
    provider = make_provider(monkeypatch, completions, model="provider-default", temperature=0.2)

    request = AIRequest(messages=[AIMessage(role=AIMessageRole.USER, content="hi")], model="request-model", temperature=0.7)
    provider.generate(request)

    assert completions.received_kwargs[0]["model"] == "request-model"
    assert completions.received_kwargs[0]["temperature"] == 0.7


def test_default_temperature_constant_is_used_when_nothing_is_configured(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok"))
    provider = make_provider(monkeypatch, completions)

    provider.generate(make_request())

    assert completions.received_kwargs[0]["temperature"] == DEFAULT_TEMPERATURE


# --- generate() ----------------------------------------------------

def test_generate_converts_a_successful_completion_to_ai_response(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("hello back", usage=_StubUsage()))
    provider = make_provider(monkeypatch, completions)

    result = provider.generate(make_request())

    assert result.content == "hello back"
    assert result.tool_calls == []
    assert result.usage == AIUsage(input_tokens=10, output_tokens=5, total_tokens=15)


def test_generate_sends_the_conversation_messages_with_correct_roles(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok"))
    provider = make_provider(monkeypatch, completions)
    request = AIRequest(
        messages=[
            AIMessage(role=AIMessageRole.SYSTEM, content="You are a helper."),
            AIMessage(role=AIMessageRole.USER, content="Hello"),
        ]
    )

    provider.generate(request)

    sent_messages = completions.received_kwargs[0]["messages"]
    assert sent_messages == [
        {"role": "system", "content": "You are a helper."},
        {"role": "user", "content": "Hello"},
    ]


def test_generate_without_usage_returns_none_usage(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("ok", usage=None))
    provider = make_provider(monkeypatch, completions)

    result = provider.generate(make_request())

    assert result.usage is None


# --- generate_structured() ----------------------------------------------------

def test_generate_structured_valid_json_validates_into_the_response_model(monkeypatch):
    payload = json.dumps({"title": "Write report", "duration_minutes": 30})
    completions = _StubCompletionsResource(response=_StubCompletion(payload))
    provider = make_provider(monkeypatch, completions)

    result = provider.generate_structured(make_request(), _SamplePlan)

    assert isinstance(result, _SamplePlan)
    assert result.title == "Write report"
    assert result.duration_minutes == 30


def test_generate_structured_requests_json_mode_and_includes_the_schema(monkeypatch):
    payload = json.dumps({"title": "A", "duration_minutes": 10})
    completions = _StubCompletionsResource(response=_StubCompletion(payload))
    provider = make_provider(monkeypatch, completions)

    provider.generate_structured(make_request(), _SamplePlan)

    kwargs = completions.received_kwargs[0]
    assert kwargs["response_format"] == {"type": "json_object"}
    schema_message = kwargs["messages"][-1]
    assert schema_message["role"] == "system"
    assert "duration_minutes" in schema_message["content"]


def test_generate_structured_malformed_json_raises_structured_output_error(monkeypatch):
    completions = _StubCompletionsResource(response=_StubCompletion("not valid json {{{"))
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(AIStructuredOutputError):
        provider.generate_structured(make_request(), _SamplePlan)


def test_generate_structured_valid_json_wrong_shape_raises_structured_output_error(monkeypatch):
    payload = json.dumps({"title": "Missing duration"})
    completions = _StubCompletionsResource(response=_StubCompletion(payload))
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(AIStructuredOutputError):
        provider.generate_structured(make_request(), _SamplePlan)


def test_generate_structured_does_not_leak_raw_pydantic_validation_error(monkeypatch):
    from pydantic import ValidationError

    payload = json.dumps({"duration_minutes": "not-a-number"})
    completions = _StubCompletionsResource(response=_StubCompletion(payload))
    provider = make_provider(monkeypatch, completions)

    try:
        provider.generate_structured(make_request(), _SamplePlan)
        pytest.fail("expected AIStructuredOutputError")
    except AIStructuredOutputError:
        pass
    except ValidationError:
        pytest.fail("raw pydantic.ValidationError leaked across the provider boundary")


# --- Provider / authentication failure ----------------------------------------------------

def test_generate_maps_a_groq_error_to_ai_provider_error(monkeypatch):
    import httpx
    from groq import APIConnectionError

    error = APIConnectionError(request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"))
    completions = _StubCompletionsResource(error=error)
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(AIProviderError):
        provider.generate(make_request())


def test_generate_structured_maps_a_groq_error_to_ai_provider_error(monkeypatch):
    from groq import RateLimitError

    error = RateLimitError(
        message="rate limited", response=_fake_httpx_response(429), body=None
    )
    completions = _StubCompletionsResource(error=error)
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(AIProviderError):
        provider.generate_structured(make_request(), _SamplePlan)


def test_authentication_failure_maps_to_provider_error_without_leaking_the_api_key(monkeypatch):
    from groq import AuthenticationError

    error = AuthenticationError(
        message="Incorrect API key provided", response=_fake_httpx_response(401), body=None
    )
    completions = _StubCompletionsResource(error=error)
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(AIProviderError) as exc_info:
        provider.generate(make_request())

    assert "test-only-fake-key" not in str(exc_info.value)


def test_authentication_failure_is_never_logged_with_the_api_key(monkeypatch, caplog):
    from groq import AuthenticationError

    error = AuthenticationError(
        message="Incorrect API key provided", response=_fake_httpx_response(401), body=None
    )
    completions = _StubCompletionsResource(error=error)
    provider = make_provider(monkeypatch, completions)

    with caplog.at_level("WARNING"):
        with pytest.raises(AIProviderError):
            provider.generate(make_request())

    assert "test-only-fake-key" not in caplog.text


def test_a_non_groq_exception_is_not_swallowed_or_remapped(monkeypatch):
    """Only groq.GroqError is normalized - an unrelated bug in this
    provider's own code must surface as-is, not be misreported as an
    AIProviderError."""
    completions = _StubCompletionsResource(error=TypeError("unexpected local bug"))
    provider = make_provider(monkeypatch, completions)

    with pytest.raises(TypeError):
        provider.generate(make_request())


def _fake_httpx_response(status_code: int):
    import httpx

    return httpx.Response(status_code=status_code, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"))
