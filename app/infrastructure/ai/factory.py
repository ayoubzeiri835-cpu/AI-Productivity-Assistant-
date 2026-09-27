"""Constructs the configured AIProvider.

"fake" (the default) and "groq" (TICKET-23) are supported. Callers (API
routes, agents) depend on this factory and the AIProvider Protocol, never
on a concrete provider class - this is the ONLY place in the application
that selects/constructs a concrete provider, and the only place that ever
reads AI_API_KEY.
"""

from app.config import settings
from app.infrastructure.ai.errors import AIConfigurationError
from app.infrastructure.ai.fake_provider import FakeAIProvider
from app.infrastructure.ai.provider import AIProvider


def get_ai_provider() -> AIProvider:
    if settings.AI_PROVIDER == "fake":
        return FakeAIProvider()
    if settings.AI_PROVIDER == "groq":
        # Imported lazily so environments that only ever use "fake" (e.g.
        # the test suite) never need the optional `groq` package installed.
        from app.infrastructure.ai.groq_provider import GroqProvider

        return GroqProvider(
            api_key=settings.AI_API_KEY,
            model=settings.AI_MODEL,
            temperature=settings.AI_TEMPERATURE,
        )
    raise AIConfigurationError(f"Unsupported AI_PROVIDER: {settings.AI_PROVIDER}")
