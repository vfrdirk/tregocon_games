"""Games - interactive On-Deck board (M7).

Users post a game session (title + time box: now/after_breakfast/noon/
evening/specific_time + optional room). Others sign up with interest
(in | maybe). Sessions can be marked played/cancelled. A live SSE stream
pushes the board so the on-site PWA updates without manual refresh.

Game alerts go to the public trego-games ntfy topic (comms.push_games): a new
game, a game down to its last seat (once per game), and a cancellation.
"""
import asyncio
import json
import os
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session as DBSession

from .db import get_db
from .models import (
    Event, GameSession, GameSignup, User, UserStatus,
    TimeBox, GameStatus, SignupInterest, Room, BggGame,
)
from .auth import get_current_user
from .lodging import active_event
from .comms import comms, public_url, NtfyProvider
from .timeutil import utc_iso

router = APIRouter(prefix="/api/games", tags=["games"])

# In-process pub/sub for SSE (sandbox scale; swap for Redis later if needed).
_subscribers = set()


def _notify():
    for q in list(_subscribers):
        q.put_nowait(None)


# ---------- game alerts (ntfy, trego-games) ----------
NTFY_PUBLIC_URL = os.environ.get("NTFY_PUBLIC_URL", "https://ntfy.tregocon.games").rstrip("/")
_last_seat_sent = set()  # game ids already announced as down to one seat (per process)


def _games_link():
    return f"{public_url()}/#games"


def _when(g):
    if g.when_text:
        return g.when_text
    if g.scheduled_at:
        return g.scheduled_at.strftime("%a %-I:%M %p")
    return TIME_LABELS.get(g.time_box.value, "") if g.time_box else ""


TIME_LABELS = {"now": "Now", "after_breakfast": "After breakfast", "noon": "Noon", "evening": "Evening"}


def _in_count(db, game_id):
    return db.query(GameSignup).filter(
        GameSignup.game_session_id == game_id, GameSignup.interest == SignupInterest.in_).count()


def _seats(g, in_count):
    if not g.max_players:
        return "open to everyone"
    left = max(0, g.max_players - in_count)
    return f"{left} of {g.max_players} seat{'s' if g.max_players != 1 else ''} open"


def _alert_new(db, g, poster):
    room = db.query(Room).filter(Room.id == g.location_room_id).first() if g.location_room_id else None
    parts = [p for p in (_when(g), room.label if room else "", _seats(g, _in_count(db, g.id))) if p]
    body = " · ".join(parts) + f"\nPosted by {poster.display_name}"
    if g.description:
        body += f"\n{g.description[:200]}"
    comms.push_games(f"New game: {g.title}", body, click=_games_link())


def _alert_last_seat(db, g):
    if not g.max_players or g.status != GameStatus.open or g.id in _last_seat_sent:
        return
    if g.max_players - _in_count(db, g.id) == 1:
        _last_seat_sent.add(g.id)
        when = _when(g)
        comms.push_games(f"One seat left: {g.title}", (when + " · " if when else "") + "Grab it on the game board.",
                         priority="high", tags="game_die,hourglass", click=_games_link())


def _alert_cancelled(g, by):
    when = _when(g)
    comms.push_games(f"Cancelled: {g.title}", (f"{when} · " if when else "") + f"Cancelled by {by.display_name}.",
                     tags="x", click=_games_link())


# ---------- schemas ----------
class GameIn(BaseModel):
    title: str
    time_box: str | None = None  # optional structured hint; free-text `when_text` is preferred
    when: str | None = None  # free text, e.g. "ASAP", "after dinner", "8pm" (mapped to when_text)
    scheduled_at: str | None = None  # ISO, for specific_time
    location_room_id: int | None = None
    description: str | None = None
    max_players: int | None = None  # optional player cap
    bgg_id: int | None = None  # BoardGameGeek id, when picked from the suggestions


class SignupIn(BaseModel):
    interest: str = "in"  # in | maybe


# ---------- helpers ----------
def _serialize(ev_id, db, current_user_id=None):
    games = db.query(GameSession).filter(GameSession.event_id == ev_id).order_by(
        GameSession.time_box, GameSession.id).all()
    out = []
    for g in games:
        signups = db.query(GameSignup).filter(GameSignup.game_session_id == g.id).all()
        ins = [s for s in signups if s.interest == SignupInterest.in_]
        maybes = [s for s in signups if s.interest == SignupInterest.maybe]
        in_names = [s.user.display_name for s in ins if s.user]
        maybe_names = [s.user.display_name for s in maybes if s.user]
        in_count = len(ins)
        full = bool(g.max_players) and in_count >= g.max_players
        my = None
        if current_user_id:
            m = db.query(GameSignup).filter(
                GameSignup.game_session_id == g.id, GameSignup.user_id == current_user_id).first()
            my = m.interest.value if m else None
        loc = db.query(Room).filter(Room.id == g.location_room_id).first()
        out.append({
            "id": g.id, "title": g.title, "time_box": g.time_box.value if g.time_box else None,
            "when": g.when_text, "posted_at": utc_iso(g.posted_at),
            "scheduled_at": g.scheduled_at.isoformat() if g.scheduled_at else None,
            "location": loc.label if loc else None, "description": g.description,
            "status": g.status.value, "proposed_by": g.proposed_by,
            "max_players": g.max_players, "bgg_id": g.bgg_id,
            "in": [{"user_id": s.user_id, "name": s.user.display_name if s.user else None} for s in ins],
            "maybe": [{"user_id": s.user_id, "name": s.user.display_name if s.user else None} for s in maybes],
            "in_names": in_names, "maybe_names": maybe_names,
            "in_count": in_count, "maybe_count": len(maybes), "full": full,
            "my_interest": my,
        })
    return out


# ---------- list + stream ----------
@router.get("")
def list_games(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    notify = {"enabled": comms.ntfy.enabled, "server": NTFY_PUBLIC_URL, "topic": NtfyProvider.GAMES_TOPIC}
    if not ev:
        return {"games": [], "notify": notify}
    return {"games": _serialize(ev.id, db, user.id), "notify": notify}


@router.get("/stream")
async def stream(request: Request, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """SSE: pushes the game board as JSON every few seconds (or on change)."""
    ev = active_event(db)
    ev_id = ev.id if ev else None
    uid = user.id
    db.rollback()

    async def event_gen():
        if not ev_id:
            yield f"data: {json.dumps({'games': []})}\n\n"
            return
        queue = asyncio.Queue()
        _subscribers.add(queue)
        def snapshot():
            # End the read transaction right away: this stream stays open for as
            # long as someone has the Games page up, and an open transaction
            # holds table locks that block migrations and then every query.
            try:
                return json.dumps({"games": _serialize(ev_id, db, uid)})
            finally:
                db.rollback()

        try:
            data = snapshot()
            yield f"data: {data}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    await asyncio.wait_for(queue.get(), timeout=4.0)
                except asyncio.TimeoutError:
                    pass
                data = snapshot()
                yield f"data: {data}\n\n"
        finally:
            _subscribers.discard(queue)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# ---------- create ----------
@router.post("")
def create_game(payload: GameIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    tb = None
    if payload.time_box:
        try:
            tb = TimeBox(payload.time_box)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid time_box")
    sched = payload.scheduled_at and datetime.fromisoformat(payload.scheduled_at)
    # Only keep an id we know, so a card never links to the wrong page.
    bgg_id = payload.bgg_id if payload.bgg_id and db.query(BggGame.id).filter(BggGame.id == payload.bgg_id).first() else None
    g = GameSession(
        event_id=ev.id, proposed_by=user.id, title=payload.title, time_box=tb,
        when_text=payload.when, scheduled_at=sched, location_room_id=payload.location_room_id,
        description=payload.description, max_players=payload.max_players, bgg_id=bgg_id, status=GameStatus.open)
    db.add(g)
    db.flush()
    # poster implicitly wants to play -> auto-join as "in"
    db.add(GameSignup(game_session_id=g.id, user_id=user.id, interest=SignupInterest.in_))
    db.commit()
    _notify()
    _alert_new(db, g, user)
    return {"status": "ok", "game_id": g.id}


# ---------- signup ----------
@router.post("/{game_id}/signup")
def signup(game_id: int, payload: SignupIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    g = db.query(GameSession).filter(GameSession.id == game_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Game not found")
    try:
        interest = SignupInterest(payload.interest)
    except ValueError:
        raise HTTPException(status_code=422, detail="interest must be 'in' or 'maybe'")
    # enforce player cap on "in" (poster/admin may exceed)
    if interest == SignupInterest.in_ and g.max_players and user.id != g.proposed_by and user.status != UserStatus.admin:
        in_count = db.query(GameSignup).filter(
            GameSignup.game_session_id == game_id, GameSignup.interest == SignupInterest.in_).count()
        if in_count >= g.max_players:
            raise HTTPException(status_code=409, detail=f"Game is full ({g.max_players} players)")
    existing = db.query(GameSignup).filter(
        GameSignup.game_session_id == game_id, GameSignup.user_id == user.id).first()
    if existing:
        existing.interest = interest
    else:
        db.add(GameSignup(game_session_id=game_id, user_id=user.id, interest=interest))
    db.commit()
    _notify()
    if interest == SignupInterest.in_:
        _alert_last_seat(db, g)
    return {"status": "ok", "interest": interest.value}


@router.delete("/{game_id}/signup")
def leave(game_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    g = db.query(GameSession).filter(GameSession.id == game_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Game not found")
    existing = db.query(GameSignup).filter(
        GameSignup.game_session_id == game_id, GameSignup.user_id == user.id).first()
    if existing:
        db.delete(existing)
        db.commit()
        _notify()
    return {"status": "ok"}


# ---------- status (played/cancelled) ----------
class StatusIn(BaseModel):
    status: str  # open | full | played | cancelled


@router.post("/{game_id}/status")
def set_status(game_id: int, payload: StatusIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    g = db.query(GameSession).filter(GameSession.id == game_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Game not found")
    # allow the proposer or an admin to flip status
    if user.id != g.proposed_by and user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Only the poster or an admin can change status")
    was = g.status
    try:
        g.status = GameStatus(payload.status)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid status")
    db.commit()
    _notify()
    if g.status == GameStatus.cancelled and was != GameStatus.cancelled:
        _alert_cancelled(g, user)
    return {"status": "ok", "game_status": g.status.value}


@router.delete("/{game_id}")
def delete_game(game_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    g = db.query(GameSession).filter(GameSession.id == game_id).first()
    if not g:
        raise HTTPException(status_code=404, detail="Game not found")
    if user.id != g.proposed_by and user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Only the poster or an admin can delete")
    db.delete(g)
    db.commit()
    _notify()
    return {"status": "ok"}
