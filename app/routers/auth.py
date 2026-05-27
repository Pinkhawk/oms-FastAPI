from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, status, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import httpx

from app.core.database import get_db
from app.core.security import (
    hash_password, verify_password,
    create_access_token, create_refresh_token, decode_token,
    get_current_user_payload,
)
from app.core.redis import blacklist_token, is_token_blacklisted
from app.core.config import settings
from app.models import Employee, RoleEnum
from app.schemas import RegisterRequest, LoginRequest, TokenResponse, RefreshRequest, EmployeeResponse

router = APIRouter(prefix="/auth", tags=["Auth"])


def _issue_tokens(emp: Employee) -> dict:
    access_token,  access_jti  = create_access_token(str(emp.id), emp.role.value, emp.email)
    refresh_token, refresh_jti = create_refresh_token(str(emp.id))
    return {
        "access_token":  access_token,
        "refresh_token": refresh_token,
        "token_type":    "bearer",
    }


# ── Register ───────────────────────────────────────────────────────────────────

@router.post("/register", response_model=dict, status_code=status.HTTP_201_CREATED,
    summary="Register a new employee account")
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)):
    """
    Create a new employee account. Returns JWT tokens on success.

    - **employee_code**: Unique code e.g. `EMP-0001`
    - **role**: One of `employee`, `manager`, `hr`, `admin`, `super_admin`
    """
    if (await db.execute(select(Employee).where(Employee.email == body.email))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
    if (await db.execute(select(Employee).where(Employee.employee_code == body.employee_code))).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Employee code already exists")

    emp = Employee(
        first_name=body.first_name, last_name=body.last_name,
        email=body.email, employee_code=body.employee_code,
        phone=body.phone, role=body.role,
        password_hash=hash_password(body.password),
    )
    db.add(emp)
    await db.flush()
    await db.refresh(emp)

    tokens = _issue_tokens(emp)
    return {"message": "Registered successfully", "employee": EmployeeResponse.model_validate(emp), **tokens}


# ── Login ──────────────────────────────────────────────────────────────────────

@router.post("/login", response_model=dict, summary="Login with email and password")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    emp = (await db.execute(
        select(Employee).where(Employee.email == body.email, Employee.is_active == True)
    )).scalar_one_or_none()

    if not emp or not verify_password(body.password, emp.password_hash or ""):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    tokens = _issue_tokens(emp)
    return {"message": "Login successful", "employee": EmployeeResponse.model_validate(emp), **tokens}


# ── Refresh ────────────────────────────────────────────────────────────────────

@router.post("/refresh", response_model=TokenResponse, summary="Get a new access token")
async def refresh_token(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    payload = decode_token(body.refresh_token)

    if payload.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token required")
    if await is_token_blacklisted(payload.get("jti", "")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token has been revoked")

    emp = await db.get(Employee, int(payload["sub"]))
    if not emp or not emp.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Employee not found or inactive")

    access_token, _ = create_access_token(str(emp.id), emp.role.value, emp.email)
    return TokenResponse(access_token=access_token, refresh_token=body.refresh_token)


# ── Logout ─────────────────────────────────────────────────────────────────────

@router.post("/logout", summary="Revoke current access token")
async def logout(payload: dict = Depends(get_current_user_payload)):
    jti = payload.get("jti")
    exp = payload.get("exp", 0)
    ttl = max(0, exp - int(datetime.now(timezone.utc).timestamp()))
    if jti:
        await blacklist_token(jti, ttl)
    return {"message": "Logged out successfully"}


# ── Me ─────────────────────────────────────────────────────────────────────────

@router.get("/me", response_model=EmployeeResponse, summary="Get current user profile")
async def me(payload: dict = Depends(get_current_user_payload), db: AsyncSession = Depends(get_db)):
    emp = await db.get(Employee, int(payload["sub"]))
    if not emp:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    return EmployeeResponse.model_validate(emp)


# ── OAuth Google ───────────────────────────────────────────────────────────────

@router.get("/oauth/google", summary="Redirect to Google OAuth", include_in_schema=True)
async def oauth_google_redirect():
    """Redirect the user to Google's consent screen."""
    url = (
        "https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={settings.GOOGLE_CLIENT_ID}"
        f"&redirect_uri={settings.GOOGLE_REDIRECT_URI}"
        "&response_type=code"
        "&scope=openid%20email%20profile"
    )
    return RedirectResponse(url)


@router.get("/oauth/google/callback", summary="Handle Google OAuth callback")
async def oauth_google_callback(code: str, db: AsyncSession = Depends(get_db)):
    """Exchange Google auth code for user info, then issue JWT tokens."""
    import uuid

    async with httpx.AsyncClient() as client:
        token_resp = await client.post("https://oauth2.googleapis.com/token", data={
            "code":          code,
            "client_id":     settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri":  settings.GOOGLE_REDIRECT_URI,
            "grant_type":    "authorization_code",
        })

    if not token_resp.is_success:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Failed to exchange token with Google")

    google_access = token_resp.json().get("access_token")

    async with httpx.AsyncClient() as client:
        userinfo = (await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {google_access}"},
        )).json()

    google_id = userinfo.get("id")
    email     = userinfo.get("email")
    name      = (userinfo.get("name") or "").split(" ", 1)

    emp = (await db.execute(
        select(Employee).where(Employee.oauth_provider == "google", Employee.oauth_id == google_id)
    )).scalar_one_or_none()

    if not emp:
        emp = (await db.execute(select(Employee).where(Employee.email == email))).scalar_one_or_none()

    if not emp:
        emp = Employee(
            first_name=name[0] if name else "Google",
            last_name=name[1] if len(name) > 1 else "User",
            email=email,
            employee_code=f"GOOGLE-{uuid.uuid4().hex[:6].upper()}",
            oauth_provider="google", oauth_id=google_id,
            avatar_url=userinfo.get("picture"),
            role=RoleEnum.EMPLOYEE,
        )
        db.add(emp)
    else:
        emp.oauth_provider = "google"
        emp.oauth_id       = google_id
        emp.avatar_url     = userinfo.get("picture")

    await db.flush()
    await db.refresh(emp)
    tokens = _issue_tokens(emp)
    return {"message": "OAuth login successful", "employee": EmployeeResponse.model_validate(emp), **tokens}
