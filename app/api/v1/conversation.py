import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.base import AgentContext
from app.agents.conversation import ConversationAgent
from app.core.dependencies import get_current_user
from app.database import get_db
from app.infrastructure.ai.errors import AIError
from app.infrastructure.ai.factory import get_ai_provider
from app.models.user import User
from app.schemas.conversation import ConversationRequest, ConversationResult
from app.services.conversation_routing import build_default_router

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/", response_model=ConversationResult)
def converse(
    request: ConversationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    provider=Depends(get_ai_provider),
) -> ConversationResult:
    """Classifies the message and routes it to the matching capability.
    Current-user scoping always comes from the authenticated dependency,
    never from anything the message/LLM says."""
    logger.info("Conversation message received for user=%s", current_user.email)
    intent_router = build_default_router(db, current_user, provider)
    agent = ConversationAgent(provider=provider, router=intent_router)
    context = AgentContext(user_id=current_user.id, conversation_id=request.conversation_id)
    try:
        return agent.run(request, context)
    except AIError as exc:
        logger.warning("Conversation agent failed for user=%s: %s", current_user.email, exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
