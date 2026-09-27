"""Deterministic, in-memory AIProvider for tests.

Never makes a network call. Callers pre-configure exactly what it should
return (or raise), which is what keeps agent tests fast and deterministic
per TICKET-16's requirements.
"""

from pydantic import BaseModel, ValidationError

from app.infrastructure.ai.errors import AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.provider import ResponseModelT
from app.schemas.ai import AIRequest, AIResponse, AIToolCall


class FakeAIProvider:
    def __init__(
        self,
        response: AIResponse | None = None,
        structured_response: BaseModel | dict | None = None,
        tool_calls: list[AIToolCall] | None = None,
        error: Exception | None = None,
    ):
        self._response = response
        self._structured_response = structured_response
        self._tool_calls = tool_calls or []
        self._error = error
        self.received_requests: list[AIRequest] = []

    def generate(self, request: AIRequest) -> AIResponse:
        self.received_requests.append(request)
        if self._error is not None:
            raise AIProviderError(str(self._error)) from self._error
        if self._response is not None:
            return self._response
        return AIResponse(content="", tool_calls=list(self._tool_calls))

    def generate_structured(self, request: AIRequest, response_model: type[ResponseModelT]) -> ResponseModelT:
        self.received_requests.append(request)
        if self._error is not None:
            raise AIProviderError(str(self._error)) from self._error
        if self._structured_response is None:
            raise AIStructuredOutputError("FakeAIProvider has no structured_response configured")
        if isinstance(self._structured_response, response_model):
            return self._structured_response
        try:
            return response_model.model_validate(self._structured_response)
        except ValidationError as exc:
            raise AIStructuredOutputError(str(exc)) from exc
