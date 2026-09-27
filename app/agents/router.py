"""Generic intent -> handler dispatcher used by the Conversation Agent.

Deliberately has no knowledge of SQLAlchemy, services, or agents: handlers
are plain callables registered by the caller (see
app/services/conversation_routing.py, which is where `db`/current-user
get closed over). This keeps the router reusable and trivially testable
with fake handlers, and keeps app/agents/ free of any Session import.
"""

from typing import Callable

from app.agents.base import AgentContext
from app.schemas.conversation import ConversationIntentParameters, ConversationResult, Intent

IntentHandler = Callable[[ConversationIntentParameters, AgentContext], ConversationResult]

_UNAVAILABLE_MESSAGE = (
    "I understood what you're asking for, but that capability isn't available yet."
)


class IntentRouter:
    def __init__(self) -> None:
        self._handlers: dict[Intent, IntentHandler] = {}

    def register(self, intent: Intent, handler: IntentHandler) -> None:
        self._handlers[intent] = handler

    def is_supported(self, intent: Intent) -> bool:
        return intent in self._handlers

    def route(
        self,
        intent: Intent,
        parameters: ConversationIntentParameters,
        context: AgentContext,
    ) -> ConversationResult:
        handler = self._handlers.get(intent)
        if handler is None:
            return ConversationResult(response=_UNAVAILABLE_MESSAGE, intent=intent.value, action="unavailable")
        return handler(parameters, context)
