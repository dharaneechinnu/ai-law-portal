from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.rate_limit import FailureLimiter
from app.core.security import clear_session_cookie, set_session_cookie, verify_password
from app.models import User
from app.schemas import (AcceptInviteIn, InviteInfo, LoginIn, ProfileUpdate, SessionOut, SetupIn, SetupStatus,
                         UserBrief, UserOut)
from app.services import users as users_svc
from app.models import Firm

router = APIRouter(prefix="/auth", tags=["auth"])

# Failed sign-ins are counted per account + client address, and per client address alone (10x the limit, to slow
# password spraying across many accounts). A correct password clears that account's count.
_window = settings.login_window_minutes * 60
account_limiter = FailureLimiter(settings.login_max_failures, _window)
address_limiter = FailureLimiter(settings.login_max_failures * 10, _window)


def user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id, name=u.name, email=u.email, role_name=u.role.name, designation=u.designation,
        practice_areas=u.practice_areas or [], phone=u.phone, office_location=u.office_location,
        timezone=u.timezone, working_hours=u.working_hours or {},
        notification_prefs=u.notification_prefs or {}, daily_briefing_time=u.daily_briefing_time,
        ai_prefs=u.ai_prefs or {}, dashboard_layout=u.dashboard_layout or {}, firm_name=u.firm.name if u.firm else None,
    )


@router.post("/login", response_model=SessionOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.lower()
    address = request.client.host if request.client else "unknown"
    account_key, address_key = f"{email}|{address}", address
    wait = max(account_limiter.retry_after(account_key), address_limiter.retry_after(address_key))
    if wait:
        minutes = max(1, -(-wait // 60))
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            f"Too many failed sign-in attempts. Try again in {minutes} minute{'s' if minutes > 1 else ''}.",
                            headers={"Retry-After": str(wait)})
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        account_limiter.record_failure(account_key)
        address_limiter.record_failure(address_key)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    account_limiter.reset(account_key)
    users_svc.record_login(db, user)
    set_session_cookie(response, str(user.id))
    return SessionOut(user=user_out(user))


@router.post("/logout", status_code=204)
def logout(response: Response):
    clear_session_cookie(response)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user_out(user)


@router.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Role is deliberately not editable here; role changes are admin-only (user management, later sprint).
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(user, k, v)
    db.commit()
    return user_out(user)


@router.get("/users", response_model=list[UserBrief])
def list_users(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Active colleagues, for assignee and matter-member pickers."""
    rows = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name)).all()
    return [UserBrief(id=u.id, name=u.name, email=u.email, role_name=u.role.name) for u in rows]


@router.get("/setup", response_model=SetupStatus)
def setup_status(db: Session = Depends(get_db)):
    firm = db.scalar(select(Firm))
    return SetupStatus(needs_setup=users_svc.needs_setup(db), firm_name=firm.name if firm else None)


@router.post("/setup", response_model=SessionOut, status_code=201)
def setup(body: SetupIn, response: Response, db: Session = Depends(get_db)):
    """First-run registration of the firm and its first admin. Disabled once any user exists."""
    user = users_svc.setup_firm(db, body.firm_name.strip(), body.name.strip(), body.email, body.password)
    users_svc.record_login(db, user)
    set_session_cookie(response, str(user.id))
    return SessionOut(user=user_out(user))


@router.get("/invite/{token}", response_model=InviteInfo)
def invite_info(token: str, db: Session = Depends(get_db)):
    u = users_svc.user_by_invite(db, token)
    return InviteInfo(email=u.email, name=u.name, role_name=u.role.name, firm_name=u.firm.name if u.firm else None)


@router.post("/accept-invite", response_model=SessionOut)
def accept_invite(body: AcceptInviteIn, response: Response, db: Session = Depends(get_db)):
    user = users_svc.accept_invite(db, body.token, body.password, (body.name or "").strip() or None)
    users_svc.record_login(db, user)
    set_session_cookie(response, str(user.id))
    return SessionOut(user=user_out(user))
