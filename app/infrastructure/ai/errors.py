"""Application-level AI errors.

A concrete AIProvider implementation must catch vendor-specific exceptions
at its own boundary and re-raise one of these instead - no SDK-specific
exception class may be visible to agents or the rest of the application.
"""


class AIError(Exception):
    """Base class for all application-level AI errors."""


class AIConfigurationError(AIError):
    """AI settings (provider, model, API key) are missing or invalid."""


class AIProviderError(AIError):
    """The provider could not complete the request (network, auth, rate
    limit, or another vendor-side failure)."""


class AIStructuredOutputError(AIError):
    """The model's output could not be validated against the requested
    Pydantic response_model."""


class AIToolCallError(AIError):
    """A requested tool call could not be resolved or executed: unknown
    tool name, a duplicate registration, or the tool's own handler raised."""
