"""The AIProvider abstraction.

Agents depend on this Protocol, never on a vendor SDK client directly:

    Agent -> AIProvider -> concrete LLM API

A concrete implementation (added in a later ticket, once a vendor is
chosen - see README's open "Document Understanding / LLM" question) lives
under app/infrastructure/ai/ alongside this module and is responsible for
translating vendor request/response objects to/from app.schemas.ai types,
and for translating vendor exceptions into app.infrastructure.ai.errors.
"""

from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from app.schemas.ai import AIRequest, AIResponse

ResponseModelT = TypeVar("ResponseModelT", bound=BaseModel)


@runtime_checkable
class AIProvider(Protocol):
    def generate(self, request: AIRequest) -> AIResponse:
        """Free-form text generation, optionally returning tool calls the
        caller must resolve via a ToolRegistry."""
        ...

    def generate_structured(self, request: AIRequest, response_model: type[ResponseModelT]) -> ResponseModelT:
        """Generation constrained to a Pydantic model. Must raise
        AIStructuredOutputError (never a bare parsing/validation error)
        when the model's output cannot be validated."""
        ...
