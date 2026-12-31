"""Auth: registration, admin approval, login (DB-backed sessions), password reset.

Sessions are server-side DB rows keyed by a random token in an httpOnly
cookie, so logout/revoke are real (delete the row). Email goes through
app.comms (Resend); if it isn't configured, messages are logged, not sent.
"""
import json
import logging
import os
import secrets
import unicodedata
from datetime import datetime, timedelta

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, Form
from sqlalchemy import func
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session as DBSession

from .db import get_db
from .models import User, UserStatus, Session, Photo, Reservation, MealOption, MealRSVP, GameSignup
from .names import skeleton, has_hidden_characters
from .comms import comms, tpl_welcome_pending, tpl_approved, tpl_reset, public_url
from .security import client_ip, AUTH_PER_IP, LOGIN_FAILS_PER_EMAIL, ACCOUNT_EMAILS_PER_ADDRESS

logger = logging.getLogger("tregocon.auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "tregocon_session"
SESSION_DAYS = 30
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL") or os.environ.get("ACME_EMAIL") or ""  # approver alerts
SECURE_COOKIE = os.environ.get("SECURE_COOKIE", "false").lower() == "true"
MIN_PASSWORD = 8


# ---------- helpers ----------
def hash_pw(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def verify_pw(pw: str, hashed: str) -> bool:
    return bcrypt.checkpw(pw.encode(), hashed.encode())


def make_session(db: DBSession, user: User) -> str:
    token = secrets.token_urlsafe(32)
    exp = datetime.utcnow() + timedelta(days=SESSION_DAYS)
    s = Session(token=token, user_id=user.id, expires_at=exp)
    db.add(s)
    db.commit()
    return token


def find_user_by_email(db: DBSession, email: str):
    return db.query(User).filter(func.lower(User.email) == (email or "").strip().lower()).first()


def clean_display_name(db: DBSession, name: str, exclude_user_id: int = None) -> str:
    """Display names are what people see on rooms, games and photos, so they
    must be unique to stop anyone posing as someone else. "Unique" means they
    must not even look alike: see names.skeleton()."""
    name = unicodedata.normalize("NFC", " ".join((name or "").split()))
    if not 1 <= len(name) <= 40:
        raise HTTPException(status_code=422, detail="Display name must be 1-40 characters")
    if has_hidden_characters(name):
        raise HTTPException(status_code=422, detail="Display name has hidden characters. Please type it again.")
    if not skeleton(name):
        raise HTTPException(status_code=422, detail="Display name needs at least one letter or number")
    mine = skeleton(name)
    q = db.query(User.id, User.display_name)
    if exclude_user_id:
        q = q.filter(User.id != exclude_user_id)
    for _, other in q.all():
        if other and (other.lower() == name.lower() or skeleton(other) == mine):
            raise HTTPException(status_code=409, detail="That display name is taken or looks too much like "
                                                        "someone else's. Try adding a last initial.")
    return name


def clean_phone(phone: str):
    """Optional contact number: digits plus a leading +, spaces, dashes, dots, parens."""
    phone = " ".join((phone or "").split())
    if not phone:
        return None
    digits = sum(ch.isdigit() for ch in phone)
    if len(phone) > 25 or digits < 7 or any(not (ch.isdigit() or ch in "+-(). ") for ch in phone):
        raise HTTPException(status_code=422, detail="That doesn't look like a phone number")
    return phone


def end_sessions(db: DBSession, user_id: int, keep_token: str = None):
    q = db.query(Session).filter(Session.user_id == user_id)
    if keep_token:
        q = q.filter(Session.token != keep_token)
    q.delete(synchronize_session=False)


def get_current_user(request: Request, db: DBSession = Depends(get_db)) -> User:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    s = db.query(Session).filter(Session.token == token).first()
    if not s or (s.expires_at and s.expires_at < datetime.utcnow()):
        raise HTTPException(status_code=401, detail="Session expired")
    user = db.query(User).filter(User.id == s.user_id).first()
    if not user:
        raise HTTPException(status_code=401, detail="No user")
    return user


def _notify_register(user: User):
    subj, body = tpl_welcome_pending(user.display_name)
    comms.send_email(user.email, subj, body)
    comms.send_email(ADMIN_EMAIL, "New TregoCon registration pending approval",
                     f"{user.display_name} ({user.email}) requested an account. Approve in the admin portal.")
    comms.push_admin(f"TregoCon: {user.display_name} wants an account",
                     "Waiting for your approval in the admin portal.", priority="high", tags="bust_in_silhouette",
                     click=public_url())


def _notify_approved(user: User, event_name: str, kind: str = "account") -> bool:
    """Send the approval email; records when, so the resend button can skip
    people emailed recently. The caller commits."""
    subj, body = tpl_approved(user.display_name, event_name)
    if comms.send_email(user.email, subj, body, kind=kind):
        user.approval_emailed_at = datetime.utcnow()
        return True
    return False


# ---------- schemas ----------
class RegisterIn(BaseModel):
    email: str
    display_name: str
    password: str
    phone: str = None  # optional; organizers only


class ApproveIn(BaseModel):
    user_id: int


class LoginIn(BaseModel):
    email: str
    password: str


class ResetRequestIn(BaseModel):
    email: str


class ResetConfirmIn(BaseModel):
    token: str
    new_password: str


# ---------- routes ----------
PENDING_MSG = {"status": "pending", "message": "Registration received; awaiting admin approval."}


@router.post("/register")
def register(payload: RegisterIn, request: Request, db: DBSession = Depends(get_db)):
    AUTH_PER_IP.check(client_ip(request))
    if len(payload.password) < MIN_PASSWORD:
        raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD} characters")
    email = (payload.email or "").strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    existing = find_user_by_email(db, email)
    if existing:
        # Never change an existing account from an unauthenticated form: that
        # let anyone reset any password (admin included) just by knowing the
        # email. Reply exactly as for a new signup so the form doesn't reveal
        # who has an account, and tell the real owner.
        key = "tried:" + existing.email.lower()
        if not ACCOUNT_EMAILS_PER_ADDRESS.blocked(key):
            ACCOUNT_EMAILS_PER_ADDRESS.hit(key)
            comms.send_email(existing.email, "TregoCon: someone tried to register with your email",
                             "Someone just tried to create a TregoCon account with this email address. "
                             "Your account was not changed. If it was you, log in or use "
                             "\"Forgot password\" instead. If not, you can ignore this message.")
        return PENDING_MSG
    user = User(
        email=email,
        display_name=clean_display_name(db, payload.display_name),
        phone=clean_phone(payload.phone),
        password_hash=hash_pw(payload.password),
        status=UserStatus.pending,
    )
    db.add(user)
    db.commit()
    _notify_register(user)
    return PENDING_MSG


@router.post("/login")
def login(payload: LoginIn, request: Request, response: Response, db: DBSession = Depends(get_db)):
    AUTH_PER_IP.check(client_ip(request))
    email_key = (payload.email or "").strip().lower()
    if LOGIN_FAILS_PER_EMAIL.blocked(email_key):
        raise HTTPException(status_code=429, detail="Too many failed attempts for this account. Wait 15 minutes or reset your password.")
    user = find_user_by_email(db, email_key)
    if not user or not verify_pw(payload.password, user.password_hash):
        LOGIN_FAILS_PER_EMAIL.hit(email_key)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    LOGIN_FAILS_PER_EMAIL.reset(email_key)
    if user.status != UserStatus.approved and user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Account not yet approved")
    user.last_login_at = datetime.utcnow()
    token = make_session(db, user)
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax",
                        max_age=SESSION_DAYS * 86400, secure=SECURE_COOKIE)
    return {"status": "ok", "user": {"id": user.id, "email": user.email,
                                     "display_name": user.display_name, "role": user.status.value}}


@router.post("/logout")
def logout(request: Request, response: Response, db: DBSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        db.query(Session).filter(Session.token == token).delete()
        db.commit()
    response.delete_cookie(COOKIE_NAME)
    return {"status": "ok"}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "display_name": user.display_name,
            "phone": user.phone, "role": user.status.value}


class ProfileIn(BaseModel):
    display_name: str = None
    phone: str = None  # "" clears it
    password: str = None  # optional; set to change


@router.put("/me")
def update_me(payload: ProfileIn, request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if payload.display_name is not None and payload.display_name.strip():
        user.display_name = clean_display_name(db, payload.display_name, exclude_user_id=user.id)
    if payload.phone is not None:
        user.phone = clean_phone(payload.phone)
    if payload.password:
        if len(payload.password) < MIN_PASSWORD:
            raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD} characters")
        user.password_hash = hash_pw(payload.password)
        # log out every other device that was signed in with the old password
        end_sessions(db, user.id, keep_token=request.cookies.get(COOKIE_NAME))
    db.commit()
    return {"status": "ok", "display_name": user.display_name, "email": user.email,
            "phone": user.phone, "role": user.status.value}


UPLOAD_DIR = "/app/uploads"


def _delete_user_cascade(db: DBSession, uid: int):
    photos = db.query(Photo).filter(Photo.uploaded_by == uid).all()
    for p in photos:
        try:
            fname = p.url.split("/")[-1]
            fp = os.path.join(UPLOAD_DIR, fname)
            if os.path.exists(fp):
                os.remove(fp)
        except Exception as e:
            logger.warning("failed to remove photo file for user %s: %s", uid, e)
    db.query(Photo).filter(Photo.uploaded_by == uid).delete()
    db.query(GameSignup).filter(GameSignup.user_id == uid).delete()
    db.query(MealRSVP).filter(MealRSVP.user_id == uid).delete()
    for m in db.query(MealOption).filter(MealOption.hosts != "[]").all():
        m.hosts = json.dumps([h for h in json.loads(m.hosts) if h["user_id"] != uid])
    db.query(Reservation).filter(Reservation.user_id == uid).delete()
    db.query(Session).filter(Session.user_id == uid).delete()
    db.query(User).filter(User.id == uid).delete()


@router.delete("/me")
def delete_me(user: User = Depends(get_current_user), db: DBSession = Depends(get_db), response: Response = None):
    # Protect against locking everyone out: admins must be removed via the admin panel.
    if user.status == UserStatus.admin:
        raise HTTPException(status_code=400, detail="Admin accounts cannot self-delete. Remove via admin panel.")
    _delete_user_cascade(db, user.id)
    db.commit()
    return {"status": "ok"}


@router.delete("/users/{user_id}")
def admin_delete_user(user_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    # Never let an admin delete themselves through this path (use self-delete after demoting, or keep at least one admin)
    if target.status == UserStatus.admin:
        admins = db.query(User).filter(User.status == UserStatus.admin).count()
        if admins <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last admin account")
    _delete_user_cascade(db, user_id)
    db.commit()
    return {"status": "ok"}


@router.get("/pending")
def list_pending(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    pending = db.query(User).filter(User.status == UserStatus.pending).all()
    return [{"id": u.id, "email": u.email, "display_name": u.display_name} for u in pending]


@router.post("/approve")
def approve(payload: ApproveIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    target = db.query(User).filter(User.id == payload.user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    target.status = UserStatus.approved
    db.commit()
    from .lodging import active_event
    ev = active_event(db)
    _notify_approved(target, ev.name if ev else "TregoCon")
    db.commit()
    return {"status": "ok", "approved": target.email}


@router.post("/reset/request")
def reset_request(payload: ResetRequestIn, request: Request, db: DBSession = Depends(get_db)):
    AUTH_PER_IP.check(client_ip(request))
    user = find_user_by_email(db, payload.email)
    # At most 3 reset emails per address per hour, whatever the IP: the reply is the
    # same either way, so this reveals nothing.
    key = "reset:" + (payload.email or "").strip().lower()
    if user and not ACCOUNT_EMAILS_PER_ADDRESS.blocked(key):
        ACCOUNT_EMAILS_PER_ADDRESS.hit(key)
        tok = secrets.token_urlsafe(24)
        user.reset_token = tok
        user.reset_token_expires = datetime.utcnow() + timedelta(hours=1)
        db.commit()
        subj, body = tpl_reset(user.display_name, tok)
        comms.send_email(user.email, subj, body)
    # Always return ok to avoid account enumeration.
    return {"status": "ok", "message": "If that email exists, a reset link was sent."}


@router.post("/reset/confirm")
def reset_confirm(payload: ResetConfirmIn, request: Request, db: DBSession = Depends(get_db)):
    AUTH_PER_IP.check(client_ip(request))
    if not (payload.token or "").strip():
        raise HTTPException(status_code=400, detail="Invalid or expired token")
    user = db.query(User).filter(User.reset_token == payload.token.strip()).first()
    if not user or (user.reset_token_expires and user.reset_token_expires < datetime.utcnow()):
        raise HTTPException(status_code=400, detail="Invalid or expired token")
    if len(payload.new_password) < MIN_PASSWORD:
        raise HTTPException(status_code=422, detail=f"Password must be at least {MIN_PASSWORD} characters")
    user.password_hash = hash_pw(payload.new_password)
    end_sessions(db, user.id)  # a reset logs out every device
    user.reset_token = None
    user.reset_token_expires = None
    db.commit()
    return {"status": "ok", "message": "Password updated."}
