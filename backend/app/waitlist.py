"""Lodge waitlists.

When every private room in a lodge is taken (Black Bear fills first), members
can join that lodge's waitlist. When a private room there frees up, it is
offered to the first person waiting and HELD for them for WAITLIST_HOLD_HOURS
(default 24): nobody else can book it meanwhile. They book it (or move their
existing booking into it), say no thanks, or let the hold run out; then it
goes to the next person, and once nobody is waiting it's open to all.

Offers only go out while registration is open. Holds are checked when rooms
change and every few minutes by a background loop, so an expired hold moves
on within minutes.
"""
import logging
import os
import threading
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DBSession

from .auth import get_current_user
from .comms import comms, public_url, tpl_waitlist_offer, tpl_waitlist_ended
from .db import get_db
from .models import Event, Lodge, Reservation, Room, User, UserStatus, WaitlistEntry
from .timeutil import event_now, utc_iso
from . import lodging as L

logger = logging.getLogger("tregocon.waitlist")
HOLD_HOURS = int(os.environ.get("WAITLIST_HOLD_HOURS", "24"))
_lock = threading.Lock()

router = APIRouter(prefix="/api/lodging/waitlist", tags=["waitlist"])
admin_router = APIRouter(prefix="/api/admin/waitlist", tags=["admin-waitlist"])


def line(db: DBSession, ev: Event, lodge: Lodge):
    """Everyone still in line for this lodge, first come first served
    (the person currently being offered a room counts as first)."""
    q = db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.lodge_id == lodge.id,
                                       WaitlistEntry.status.in_(["waiting", "offered"]))
    return sorted(q.all(), key=lambda e: (e.status != "offered", e.joined_at))


def _booking_open(ev: Event) -> bool:
    now = event_now()
    if ev.registration_opens_at and now < ev.registration_opens_at:
        return False
    if ev.registration_closes_at and now > ev.registration_closes_at:
        return False
    return not (ev.event_start and now >= ev.event_start)


def _free_private_rooms(db, lodge):
    return [r for r in db.query(Room).filter(Room.lodge_id == lodge.id).order_by(Room.id).all()
            if not L.is_bunk(r) and not L.room_is_booked(db, r)]


def _has_private_room_in(db, ev, user_id, lodge_id):
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user_id).first()
    room = db.query(Room).filter(Room.id == res.room_id).first() if res else None
    return bool(room and room.lodge_id == lodge_id and not L.is_bunk(room))


def _fmt_local(utc_dt):
    """A UTC time as the event's wall clock, for emails: 'Tue Mar 2, 3:15 PM'."""
    try:
        from zoneinfo import ZoneInfo
        from datetime import timezone
        from .timeutil import EVENT_TZ
        d = utc_dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(EVENT_TZ))
    except Exception:
        d = utc_dt - timedelta(hours=6)
    return d.strftime("%a %b %-d, %-I:%M %p")


def after_booking(db: DBSession, ev: Event, user: User, room: Room):
    """Someone just got a private room: they're off that lodge's waitlist."""
    if not room or L.is_bunk(room):
        return
    changed = False
    for e in db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.user_id == user.id,
                                            WaitlistEntry.lodge_id == room.lodge_id,
                                            WaitlistEntry.status.in_(["waiting", "offered"])).all():
        e.status, e.room_id, e.offer_expires_at = "booked", None, None
        changed = True
    if changed:
        db.commit()


def process_waitlist(db: DBSession, ev: Event):
    """End expired holds, then offer every free private room to the next
    person waiting for its lodge. Safe to call any time."""
    if not ev:
        return
    with _lock:
        now = datetime.utcnow()
        ended = []
        for e in db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.status == "offered",
                                                WaitlistEntry.offer_expires_at <= now).all():
            ended.append((e.user, e.room.label if e.room else "the room", e.lodge.name))
            e.status, e.room_id, e.offer_expires_at = "passed", None, None
        db.commit()
        for user, room_label, lodge_name in ended:
            subj, body = tpl_waitlist_ended(user.display_name, ev.name, room_label, lodge_name)
            comms.send_email(user.email, subj, body)
        if not _booking_open(ev):
            return

        offers = []
        for lodge in db.query(Lodge).filter(Lodge.event_id == ev.id).order_by(Lodge.id).all():
            waiting = [e for e in line(db, ev, lodge) if e.status == "waiting"]
            if not waiting:
                continue
            free = _free_private_rooms(db, lodge)
            if not free:
                continue
            L.lock_rooms(db, ev, *[r.id for r in free])  # a booking can't slip in while we offer
            for room in free:
                if L.room_is_booked(db, room):
                    continue
                while waiting:
                    e = waiting.pop(0)
                    if _has_private_room_in(db, ev, e.user_id, lodge.id):
                        e.status = "booked"
                        continue
                    e.status, e.room_id, e.offered_at = "offered", room.id, now
                    e.offer_expires_at = now + timedelta(hours=HOLD_HOURS)
                    db.flush()  # so the next room_is_booked() sees this hold
                    offers.append((e.user, room.label, lodge.name, e.offer_expires_at))
                    break
            db.commit()
        for user, room_label, lodge_name, until in offers:
            subj, body = tpl_waitlist_offer(user.display_name, ev.name, room_label, lodge_name, _fmt_local(until))
            comms.send_email(user.email, subj, body)
            comms.push_admin(f"TregoCon: {room_label} offered to {user.display_name}",
                             f"From the {lodge_name} waitlist, held until {_fmt_local(until)}.",
                             tags="hourglass", click=public_url())


def _loop(session_factory):
    while True:
        try:
            db = session_factory()
            try:
                process_waitlist(db, L.active_event(db))
            finally:
                db.close()
        except Exception as e:
            logger.error("waitlist loop: %s", e)
        time.sleep(300)


def start_waitlist_scheduler(session_factory):
    threading.Thread(target=_loop, args=(session_factory,), daemon=True).start()


# ---------- members ----------
def _event_and_lodge(db, lodge_id):
    ev = L.active_event(db)
    lodge = db.query(Lodge).filter(Lodge.id == lodge_id, Lodge.event_id == ev.id).first() if ev else None
    if not lodge:
        raise HTTPException(status_code=404, detail="Lodge not found")
    return ev, lodge


@router.post("/{lodge_id}/join")
def join(lodge_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev, lodge = _event_and_lodge(db, lodge_id)
    L.assert_open(ev)
    if _has_private_room_in(db, ev, user.id, lodge.id):
        raise HTTPException(status_code=409, detail=f"You already have a room in {lodge.name}.")
    if _free_private_rooms(db, lodge):
        raise HTTPException(status_code=409, detail=f"There's a room open in {lodge.name} right now. Book it instead.")
    e = db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.lodge_id == lodge.id,
                                       WaitlistEntry.user_id == user.id).first()
    if e and e.status in ("waiting", "offered"):
        raise HTTPException(status_code=409, detail="You're already on this waitlist.")
    if not e:
        e = WaitlistEntry(event_id=ev.id, lodge_id=lodge.id, user_id=user.id)
        db.add(e)
    e.status, e.joined_at, e.room_id, e.offered_at, e.offer_expires_at = "waiting", datetime.utcnow(), None, None, None
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You're already on this waitlist.")
    pos = next(i + 1 for i, x in enumerate(line(db, ev, lodge)) if x.user_id == user.id)
    comms.push_admin(f"TregoCon: {user.display_name} joined the {lodge.name} waitlist",
                     f"Number {pos} in line.", tags="hourglass", click=public_url())
    return {"status": "ok", "position": pos}


@router.post("/{lodge_id}/leave")
def leave(lodge_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev, lodge = _event_and_lodge(db, lodge_id)
    e = db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.lodge_id == lodge.id,
                                       WaitlistEntry.user_id == user.id,
                                       WaitlistEntry.status.in_(["waiting", "offered"])).first()
    if not e:
        raise HTTPException(status_code=404, detail="You're not on this waitlist")
    was_offered = e.status == "offered"
    e.status, e.room_id, e.offer_expires_at = "left", None, None
    db.commit()
    if was_offered:
        process_waitlist(db, ev)
    return {"status": "ok"}


def _my_offer(db, ev, user):
    e = db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.user_id == user.id,
                                       WaitlistEntry.status == "offered",
                                       WaitlistEntry.offer_expires_at > datetime.utcnow()).first()
    if not e:
        raise HTTPException(status_code=404, detail="That hold has ended")
    return e


@router.post("/offer/accept")
def accept_offer(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Move an existing booking into the room held for you. (Without a booking,
    book the held room the normal way; the hold lets only you take it.)"""
    ev = L.active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    L.assert_open(ev)
    e = _my_offer(db, ev, user)
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if not res:
        raise HTTPException(status_code=409, detail="Book the room to accept it")
    rooms = L.lock_rooms(db, ev, e.room_id, res.room_id, res.bunk_room_id)
    new_room = rooms.get(e.room_id)
    L.check_placement(db, ev, new_room, L.get_companions(res), L.get_bunk_companions(res),
                      rooms.get(res.bunk_room_id), exclude_res_id=res.id, as_admin=True, for_user_id=user.id)
    res.room_id = new_room.id
    db.commit()
    after_booking(db, ev, user, new_room)
    L.send_booking_email(db, ev, res, "changed")
    process_waitlist(db, ev)  # the room they left is free now
    return {"status": "ok", "room_label": new_room.label}


@router.post("/offer/decline")
def decline_offer(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = L.active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    e = _my_offer(db, ev, user)
    e.status, e.room_id, e.offer_expires_at = "passed", None, None
    db.commit()
    process_waitlist(db, ev)
    return {"status": "ok"}


# ---------- organizers ----------
@admin_router.get("")
def admin_waitlists(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = L.active_event(db)
    if not ev:
        return {"lodges": []}
    out = []
    for lodge in db.query(Lodge).filter(Lodge.event_id == ev.id).order_by(Lodge.id).all():
        entries = [{"id": e.id, "user": e.user.display_name, "status": e.status, "joined_at": utc_iso(e.joined_at),
                    "room": e.room.label if e.room else None, "held_until": utc_iso(e.offer_expires_at)}
                   for e in line(db, ev, lodge)]
        if entries:
            out.append({"lodge_id": lodge.id, "lodge": lodge.name, "entries": entries})
    return {"lodges": out, "hold_hours": HOLD_HOURS}


@admin_router.delete("/{entry_id}")
def admin_remove(entry_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = L.active_event(db)
    e = db.query(WaitlistEntry).filter(WaitlistEntry.id == entry_id, WaitlistEntry.event_id == ev.id).first() if ev else None
    if not e:
        raise HTTPException(status_code=404, detail="Not on a waitlist")
    e.status, e.room_id, e.offer_expires_at = "left", None, None
    db.commit()
    process_waitlist(db, ev)
    return {"status": "ok"}
