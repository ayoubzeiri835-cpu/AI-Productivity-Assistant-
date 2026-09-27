import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.core.dependencies import get_current_user
from app.core.security import create_access_token, decode_token, verify_password
from app.crud.user import create_user, get_user_by_email
from app.database import get_db
from app.models.user import User
from app.schemas.user import UserCreate, UserLogin, UserOut
from app.services.google_oauth import build_authorization_url, exchange_code_for_tokens, is_google_oauth_configured

router = APIRouter(tags=["Authentication"])
logger = logging.getLogger(__name__)


@router.post("/register", response_model=UserOut)
def register(user: UserCreate, db: Session = Depends(get_db)) -> User:
    logger.info("Register request received for email=%s", user.email)
    if not user.email or not user.password:
        logger.warning("Register request missing email or password")
        raise HTTPException(status_code=400, detail="Email and password are required")

    try:
        existing = get_user_by_email(db, user.email)
    except Exception:
        logger.exception("Failed to query user by email during registration")
        raise HTTPException(status_code=500, detail="Database connection failed") from None

    if existing:
        logger.warning("Registration rejected because email already exists: %s", user.email)
        raise HTTPException(status_code=400, detail="Email already registered")

    try:
        created_user = create_user(db, user)
    except Exception:
        logger.exception("Failed to create user in database")
        raise HTTPException(status_code=500, detail="Failed to create user") from None

    logger.info("User registered successfully: %s", created_user.email)
    return created_user


@router.post("/login")
def login(credentials: UserLogin, db: Session = Depends(get_db)):
    logger.info("Login request received for email=%s", credentials.email)
    if not credentials.email or not credentials.password:
        logger.warning("Login request missing email or password")
        raise HTTPException(status_code=400, detail="Email and password are required")

    try:
        user = get_user_by_email(db, credentials.email)
    except Exception:
        logger.exception("Failed to query user during login")
        raise HTTPException(status_code=500, detail="Database connection failed") from None

    if not user or not verify_password(credentials.password, user.hashed_password):
        logger.warning("Login failed for email=%s", credentials.email)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    try:
        access_token = create_access_token({"sub": user.email})
    except Exception:
        logger.exception("Failed to create access token for user=%s", user.email)
        raise HTTPException(status_code=500, detail="Failed to authenticate user") from None

    logger.info("Login successful for email=%s", user.email)
    return {"access_token": access_token, "token_type": "bearer"}


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> User:
    logger.info("Current user profile requested")
    return current_user


@router.get("/google/login")
def google_login(current_user: User = Depends(get_current_user)) -> dict[str, str]:
    logger.info("Google login requested for user_id=%s", current_user.id)
    if not current_user.id:
        logger.warning("Google login requested without a valid user id")
        raise HTTPException(status_code=400, detail="User id is required")

    try:
        authorization_url = build_authorization_url(current_user.id)
    except RuntimeError as exc:
        logger.exception("Failed to build Google authorization URL")
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Unexpected error while building Google authorization URL")
        raise HTTPException(status_code=500, detail="Failed to initiate Google login") from None

    logger.info("Google authorization URL created for user_id=%s", current_user.id)
    return {"authorization_url": authorization_url}


@router.get("/google/callback")
def google_callback(code: str | None = None, state: str | None = None, db: Session = Depends(get_db)) -> dict[str, str]:
    logger.info("Google callback received with code=%s state=%s", bool(code), bool(state))
    if not code:
        logger.warning("Google callback missing authorization code")
        raise HTTPException(status_code=400, detail="Missing authorization code")
    if not state:
        logger.warning("Google callback missing state")
        raise HTTPException(status_code=400, detail="Missing state")

    if not is_google_oauth_configured():
        logger.warning("Google callback rejected because Google OAuth is not configured")
        raise HTTPException(status_code=400, detail="Google OAuth credentials are not configured")

    payload = decode_token(state)
    if not payload:
        logger.warning("Google callback received invalid or expired state")
        raise HTTPException(status_code=400, detail="Invalid or expired state token")
    if payload.get("purpose") != "oauth_state":
        logger.warning("Google callback state token has wrong purpose")
        raise HTTPException(status_code=400, detail="Invalid state token purpose")
    
    user_id_str = payload.get("sub")
    if not user_id_str:
        logger.warning("Google callback state token missing sub")
        raise HTTPException(status_code=400, detail="State token missing user identifier")

    try:
        user_id = int(user_id_str)
        user = db.query(User).filter(User.id == user_id).first()
    except (ValueError, TypeError):
        logger.warning("Google callback state token has invalid user ID type")
        raise HTTPException(status_code=400, detail="Invalid user ID in state token")
    except Exception:
        logger.exception("Failed to query user during Google callback")
        raise HTTPException(status_code=500, detail="Database connection failed") from None

    if not user:
        logger.warning("Google callback could not find user for user_id=%s", user_id)
        raise HTTPException(status_code=404, detail="User not found")

    try:
        exchange_code_for_tokens(db, user, code)
    except RuntimeError as exc:
        logger.exception("Failed to exchange Google OAuth code for user=%s", user.email)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        logger.exception("Unexpected error during Google OAuth exchange")
        raise HTTPException(status_code=500, detail="Failed to connect Google Calendar") from None

    logger.info("Google Calendar connected for user=%s", user.email)
    return {"message": "Google Calendar connected", "status": "connected"}


@router.get("/google/status")
def google_status(current_user: User = Depends(get_current_user)) -> dict[str, bool | str | None]:
    return {
        "connected": current_user.google_connected,
        "email": current_user.google_account_email,
        "expires_at": current_user.google_token_expiry,
    }