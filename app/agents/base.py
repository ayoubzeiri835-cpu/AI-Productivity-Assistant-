"""Base Agent abstraction.

    Application -> Agent -> AIProvider -> concrete LLM API

Every future agent (Planner, Conversation, Recommendation, Scheduler,
Smart Prioritization - TICKET-17 through 21) extends Agent. This base
class holds no domain-specific behavior; it only provides the wiring
every agent needs (an AIProvider and an optional ToolRegistry), received
through explicit constructor injection rather than a hidden global.

Agents must never import SQLAlchemy, hold a Session, or query the
database directly. They receive plain, already-authorized data (or call
a registered tool, which itself calls into the service layer) and return
a structured result - the existing TICKET-11 contracts
(PlannerResult, ConversationResult, RecommendationResult, ...) where one
already exists for the agent's purpose.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.agents.tools import ToolRegistry
from app.infrastructure.ai.provider import AIProvider


@dataclass(frozen=True)
class AgentContext:
    """Minimal, immutable context passed into an agent run. IDs and plain
    data only - never a SQLAlchemy Session, ORM entity, or infrastructure
    client (ORM/API objects don't outlive the request that loaded them and
    would violate the agent/service boundary)."""

    user_id: int
    conversation_id: str | None = None
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = field(default_factory=dict)


class Agent:
    name: str = "agent"

    def __init__(self, provider: AIProvider, tools: ToolRegistry | None = None):
        self.provider = provider
        self.tools = tools

    def run(self, context: AgentContext, **kwargs: Any) -> Any:
        raise NotImplementedError
