"""Provider-agnostic AI contracts.

These describe requests/responses at the AIProvider boundary. No
vendor-specific type (OpenAI/Anthropic SDK objects, etc.) may cross this
boundary - a concrete provider implementation is responsible for
translating to/from these.
"""

import enum

from pydantic import BaseModel


class AIMessageRole(str, enum.Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class AIMessage(BaseModel):
    role: AIMessageRole
    content: str


class AITool(BaseModel):
    """Metadata describing one application capability the model may
    request to call. This is a description only - it carries no code
    reference. Execution is resolved separately by a ToolRegistry against
    an explicitly registered handler, never by letting the model run
    arbitrary code."""

    name: str
    description: str
    input_schema: dict = {}


class AIToolCall(BaseModel):
    """A single tool invocation the model requested."""

    name: str
    arguments: dict = {}


class AIUsage(BaseModel):
    """Optional token accounting, if the provider exposes it. Not used for
    billing/analytics in this ticket."""

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class AIRequest(BaseModel):
    messages: list[AIMessage]
    model: str | None = None
    temperature: float | None = None
    tools: list[AITool] = []


class AIResponse(BaseModel):
    content: str | None = None
    tool_calls: list[AIToolCall] = []
    usage: AIUsage | None = None
