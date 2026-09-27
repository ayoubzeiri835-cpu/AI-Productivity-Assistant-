"""Production AIProvider backed by Groq's chat completions API (TICKET-23).

    Agent -> AIProvider -> GroqProvider -> Groq API

This is the only module in the application allowed to import the `groq`
SDK or hold an API key. No vendor request/response object, exception
type, or credential ever crosses this module's boundary - callers only
ever see app.schemas.ai types and app.infrastructure.ai.errors
exceptions, exactly like FakeAIProvider. Agents cannot tell which
concrete provider they were given.
"""

import json
import logging

from pydantic import BaseModel, ValidationError

from app.infrastructure.ai.errors import AIConfigurationError, AIProviderError, AIStructuredOutputError
from app.infrastructure.ai.provider import ResponseModelT
from app.schemas.ai import AIMessage, AIRequest, AIResponse, AIUsage

logger = logging.getLogger(__name__)

# A current, small/fast Groq-hosted model - easy to override via AI_MODEL,
# never required to change source to pick a different one.
DEFAULT_MODEL = "openai/gpt-oss-20b"
DEFAULT_TEMPERATURE = 0.2

_STRUCTURED_OUTPUT_INSTRUCTION = (
    "Respond with a single JSON object only - no markdown code fences, no "
    "commentary before or after it. The JSON object must validate against "
    "this JSON Schema:\n{schema}"
)


class GroqProvider:
    """Constructed once per request by app.infrastructure.ai.factory - never
    imported directly by an agent or service. Implements the AIProvider
    Protocol exactly (see app/infrastructure/ai/provider.py); duck-typed,
    so no explicit inheritance is required."""

    def __init__(
        self,
        api_key: str | None,
        model: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
    ):
        if not api_key:
            # A missing key is a local configuration problem, not a
            # provider failure - never attempt a network call with one.
            raise AIConfigurationError("AI_API_KEY is required when AI_PROVIDER=groq")

        try:
            from groq import Groq
        except ImportError as exc:  # pragma: no cover - exercised only if the optional dependency is absent
            raise AIConfigurationError(
                "The 'groq' package is required for AI_PROVIDER=groq but is not installed"
            ) from exc

        self._client = Groq(api_key=api_key, timeout=timeout)
        self._model = model or DEFAULT_MODEL
        self._temperature = DEFAULT_TEMPERATURE if temperature is None else temperature

    def generate(self, request: AIRequest) -> AIResponse:
        completion = self._create_completion(request)
        choice = completion.choices[0]
        return AIResponse(
            content=choice.message.content,
            tool_calls=[],
            usage=self._extract_usage(completion),
        )

    def generate_structured(self, request: AIRequest, response_model: type[ResponseModelT]) -> ResponseModelT:
        completion = self._create_completion(request, response_model=response_model)
        raw_content = completion.choices[0].message.content or ""

        try:
            data = json.loads(raw_content)
        except json.JSONDecodeError as exc:
            raise AIStructuredOutputError(f"Model response was not valid JSON: {exc}") from exc

        try:
            return response_model.model_validate(data)
        except ValidationError as exc:
            raise AIStructuredOutputError(str(exc)) from exc

    # --- internals ----------------------------------------------------

    def _create_completion(self, request: AIRequest, response_model: type[BaseModel] | None = None):
        messages = self._build_messages(request, response_model)
        kwargs: dict = {
            "model": request.model or self._model,
            "messages": messages,
            "temperature": self._temperature if request.temperature is None else request.temperature,
        }
        if response_model is not None:
            # Groq's JSON mode only guarantees syntactically valid JSON, not
            # a particular shape - the schema is given in-prompt so the
            # model has something to conform to. generate_structured() then
            # validates the result itself; nothing here is trusted blindly.
            kwargs["response_format"] = {"type": "json_object"}

        from groq import GroqError

        try:
            return self._client.chat.completions.create(**kwargs)
        except GroqError as exc:
            # GroqError is the SDK's single root exception - it covers
            # authentication, rate limiting, connection, timeout, and bad-
            # request failures alike. Every one is normalized to one
            # application error here - no vendor exception type or
            # credential is exposed further up the call stack. The vendor's
            # own message may be included, but the API key itself is never
            # referenced by this code.
            logger.warning("Groq request failed: %s: %s", type(exc).__name__, exc)
            raise AIProviderError(f"Groq request failed: {exc}") from exc

    def _build_messages(self, request: AIRequest, response_model: type[BaseModel] | None) -> list[dict]:
        messages = [self._to_groq_message(message) for message in request.messages]
        if response_model is not None:
            schema = json.dumps(response_model.model_json_schema())
            messages.append({"role": "system", "content": _STRUCTURED_OUTPUT_INSTRUCTION.format(schema=schema)})
        return messages

    @staticmethod
    def _to_groq_message(message: AIMessage) -> dict:
        return {"role": message.role.value, "content": message.content}

    @staticmethod
    def _extract_usage(completion) -> AIUsage | None:
        usage = getattr(completion, "usage", None)
        if usage is None:
            return None
        return AIUsage(
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            total_tokens=getattr(usage, "total_tokens", None),
        )
