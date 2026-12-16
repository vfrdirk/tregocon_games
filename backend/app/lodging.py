"""Lodging + reservations.

Rules:
- One reservation per registered user per event; no mid-event switching.
- Private rooms (kind="private") go whole to one household: a person or a
  couple, plus their kids up to the number of beds (room.capacity). Once a
  private room has a reservation, nobody else can book into it.
- Bunk rooms (kind="bunk") are shared overflow, booked by the spot:
    * kids can take bunk spots at any time, as bunk companions on a parent's
      reservation (reservation.bunk_room_id + bunk_companions);
    * adults can reserve a bunk spot only once every private room is taken.
- Nights = subset of {thu, fri, sat} (bitmask Thu=1, Fri=2, Sat=4).
- Cost = nights * rate per person (flat; kids pay the same). All companions,
  in-room or bunk, are billed to the reserving account holder.
- Write-gating: reservations allowed only when event.registration_opens_at
  is NULL or now >= opens_at (and before closes_at, if set).
"""
import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session as DBSession

from .db import get_db
from .models import (
    Event, Lodge, Room, User, UserStatus, Reservation,
    CommitmentStatus, PaymentStatus, BedConfig, RoomKind, MealRSVP,
)
from .auth import get_current_user

router = APIRouter(prefix="/api/lodging", tags=["lodging"])

NIGHT_BITS = {"thu": 1, "fri": 2, "sat": 4}
BIT_NIGHTS = {1: "thu", 2: "fri", 4: "sat"}
FLOOR_ORDER = {"upstairs": 0, "main": 1, "down": 2}
FLOOR_LABEL = {"upstairs": "Upstairs", "main": "Main Floor", "down": "Downstairs"}


def nights_to_mask(nights):
    m = 0
    for n in nights:
        if n not in NIGHT_BITS:
            raise HTTPException(status_code=422, detail=f"Invalid night: {n}")
        m |= NIGHT_BITS[n]
    return m


def mask_to_nights(mask):
    return [BIT_NIGHTS[b] for b in (1, 2, 4) if mask & b]


def active_event(db: DBSession):
    return db.query(Event).order_by(Event.year.desc()).first()


def assert_open(ev: Event):
    now = datetime.utcnow()
    if ev.registration_opens_at and now < ev.registration_opens_at:
        raise HTTPException(status_code=403, detail="Registration not open yet")
    if ev.registration_closes_at and now > ev.registration_closes_at:
        raise HTTPException(status_code=403, detail="Registration closed")


def _names(raw):
    try:
        return [n for n in (json.loads(raw or "[]") or []) if isinstance(n, str) and n.strip()]
    except (ValueError, TypeError):
        return []


def get_companions(res: Reservation):
    return _names(res.companions)


def get_bunk_companions(res: Reservation):
    return _names(res.bunk_companions) if res.bunk_room_id else []


def is_bunk(room: Room):
    return (room.kind or RoomKind.private.value) == RoomKind.bunk.value


def party_size(res: Reservation):
    return 1 + len(get_companions(res)) + len(get_bunk_companions(res))


def reservation_cost(res: Reservation, rate: int):
    return len(mask_to_nights(res.nights_bitmask)) * rate * party_size(res)


def room_occupants(db: DBSession, room: Room, rate: int):
    """Everyone sleeping in a room: account holders, their in-room companions,
    and (for bunk rooms) kids placed there from other rooms' reservations."""
    out = []
    for x in db.query(Reservation).filter(Reservation.room_id == room.id).all():
        nights = mask_to_nights(x.nights_bitmask)
        per = len(nights) * rate
        out.append({"user_id": x.user_id, "display_name": x.user.display_name,
                    "nights": nights, "commitment": x.commitment_status.value,
                    "cost_cents": per, "is_guest": False})
        for name in get_companions(x):
            out.append({"user_id": None, "display_name": name, "nights": nights,
                        "commitment": x.commitment_status.value, "cost_cents": per,
                        "is_guest": True, "guest_of": x.user.display_name})
    if is_bunk(room):
        for x in db.query(Reservation).filter(Reservation.bunk_room_id == room.id).all():
            nights = mask_to_nights(x.nights_bitmask)
            for name in get_bunk_companions(x):
                out.append({"user_id": None, "display_name": name, "nights": nights,
                            "commitment": x.commitment_status.value,
                            "cost_cents": len(nights) * rate,
                            "is_guest": True, "guest_of": x.user.display_name})
    return out


def room_people(db: DBSession, room: Room):
    n = sum(1 + len(get_companions(x))
            for x in db.query(Reservation).filter(Reservation.room_id == room.id).all())
    if is_bunk(room):
        n += sum(len(get_bunk_companions(x))
                 for x in db.query(Reservation).filter(Reservation.bunk_room_id == room.id).all())
    return n


def room_is_booked(db: DBSession, room: Room):
    return db.query(Reservation).filter(Reservation.room_id == room.id).first() is not None


def room_spaces_left(db: DBSession, room: Room):
    """Private: full capacity while unbooked, 0 once anyone has it. Bunk: free spots."""
    if not is_bunk(room):
        return 0 if room_is_booked(db, room) else room.capacity
    return max(room.capacity - room_people(db, room), 0)


def private_rooms(db: DBSession, ev: Event):
    return [r for r in db.query(Room).filter(Room.event_id == ev.id).all() if not is_bunk(r)]


def private_rooms_left(db: DBSession, ev: Event):
    return sum(1 for r in private_rooms(db, ev) if not room_is_booked(db, r))


def room_title(room: Room):
    return f"{room.label} ({room.lodge.name})" if room.lodge else room.label


# ---------- schemas ----------
class ReserveIn(BaseModel):
    room_id: int
    nights: list[str]  # ["thu","fri","sat"]
    commitment_status: str = "committed"  # committed | maybe
    companions: list[str] = []  # spouse/kids sleeping in the reserved room
    bunk_companions: list[str] = []  # kids sleeping in a bunk room instead
    bunk_room_id: int | None = None


class LodgeIn(BaseModel):
    name: str
    description: str = None


class RoomIn(BaseModel):
    lodge_id: int
    label: str
    floor: str = "main"  # upstairs | main | down
    capacity: int = 2
    bed_config: str = "queen"  # queen | double_twin | bunk | pullout (legacy: single | double)
    kind: str = "private"  # private | bunk
    notes: str = None


class RoomUpdate(BaseModel):
    label: str = None
    floor: str = None
    capacity: int = None
    bed_config: str = None
    kind: str = None
    notes: str = None


# ---------- availability (members only: it shows who is away which nights) ----------
@router.get("/availability")
def availability(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"event": None}
    rate = ev.lodging_rate_per_night
    lodges = db.query(Lodge).filter(Lodge.event_id == ev.id).order_by(Lodge.id).all()
    out = []
    for lg in lodges:
        rooms = []
        for r in sorted(db.query(Room).filter(Room.lodge_id == lg.id).all(),
                        key=lambda x: (FLOOR_ORDER.get(x.floor, 1), is_bunk(x), x.label)):
            rooms.append({
                "id": r.id, "label": r.label, "floor": r.floor,
                "floor_label": FLOOR_LABEL.get(r.floor, r.floor),
                "bed_config": r.bed_config.value if r.bed_config else None,
                "kind": r.kind or RoomKind.private.value,
                "capacity": r.capacity,
                "notes": r.notes, "occupants": room_occupants(db, r, rate),
                "spaces_left": room_spaces_left(db, r),
            })
        out.append({"id": lg.id, "name": lg.name, "description": lg.description, "rooms": rooms})
    priv = private_rooms(db, ev)
    left = private_rooms_left(db, ev)
    return {
        "event": {"id": ev.id, "year": ev.year, "name": ev.name, "resort_name": ev.resort_name,
                  "event_start": ev.event_start.isoformat() if ev.event_start else None,
                  "event_end": ev.event_end.isoformat() if ev.event_end else None,
                  "opens_at": ev.registration_opens_at.isoformat() if ev.registration_opens_at else None,
                  "rate_per_night_cents": rate},
        "private_rooms_total": len(priv),
        "private_rooms_left": left,
        "bunks_open_to_adults": left == 0,
        "lodges": out,
    }


# ---------- user reservation ----------
@router.get("/my-reservation")
def my_reservation(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"reservation": None}
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if not res:
        return {"reservation": None}
    room = db.query(Room).filter(Room.id == res.room_id).first()
    bunk = db.query(Room).filter(Room.id == res.bunk_room_id).first() if res.bunk_room_id else None
    return {"reservation": {
        "room_id": res.room_id, "room_label": room_title(room) if room else None,
        "room_kind": (room.kind if room else None) or RoomKind.private.value,
        "nights": mask_to_nights(res.nights_bitmask), "commitment": res.commitment_status.value,
        "payment": res.payment_status.value,
        "companions": get_companions(res),
        "bunk_companions": get_bunk_companions(res),
        "bunk_room_id": res.bunk_room_id,
        "bunk_room_label": room_title(bunk) if bunk else None,
        "cost_cents": reservation_cost(res, ev.lodging_rate_per_night),
    }}


@router.post("/reserve")
def reserve(payload: ReserveIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    assert_open(ev)
    room = db.query(Room).filter(Room.id == payload.room_id, Room.event_id == ev.id).first()
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    # one reservation per user per event
    existing = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if existing:
        raise HTTPException(status_code=409, detail="You already have a room for this event (no switching)")
    try:
        commitment = CommitmentStatus(payload.commitment_status)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid commitment status")
    mask = nights_to_mask(payload.nights)
    if mask == 0:
        raise HTTPException(status_code=422, detail="Select at least one night")

    companions = [c.strip() for c in (payload.companions or []) if c.strip()]
    bunk_kids = [c.strip() for c in (payload.bunk_companions or []) if c.strip()]
    in_room = 1 + len(companions)

    if is_bunk(room):
        # Adults sleep in bunk rooms only once the private rooms are gone.
        if private_rooms_left(db, ev) > 0:
            raise HTTPException(status_code=409,
                                detail="Bunk rooms open to adults once every private room is taken. "
                                       "Please pick a private room (kids can still go in a bunk room).")
        if bunk_kids:
            raise HTTPException(status_code=422,
                                detail="You're booking a bunk room, so add your kids as companions in the same room")
        if room_spaces_left(db, room) < in_room:
            raise HTTPException(status_code=409, detail="That bunk room doesn't have enough spots left")
    else:
        if room_is_booked(db, room):
            raise HTTPException(status_code=409,
                                detail="That room is already taken. Each private room goes to one person or couple.")
        if in_room > room.capacity:
            raise HTTPException(status_code=409,
                                detail=f"{room.label} sleeps {room.capacity}; you'd be {in_room}. "
                                       "Put the kids in a bunk room or pick a room with more beds.")

    bunk_room = None
    if bunk_kids:
        if not payload.bunk_room_id:
            raise HTTPException(status_code=422, detail="Pick a bunk room for the kids")
        bunk_room = db.query(Room).filter(Room.id == payload.bunk_room_id, Room.event_id == ev.id).first()
        if not bunk_room or not is_bunk(bunk_room):
            raise HTTPException(status_code=404, detail="Bunk room not found")
        if room_spaces_left(db, bunk_room) < len(bunk_kids):
            raise HTTPException(status_code=409, detail=f"{bunk_room.label} doesn't have enough spots left")

    res = Reservation(
        event_id=ev.id, room_id=room.id, user_id=user.id, nights_bitmask=mask,
        commitment_status=commitment, payment_status=PaymentStatus.unpaid,
        companions=json.dumps(companions),
        bunk_room_id=bunk_room.id if bunk_room else None,
        bunk_companions=json.dumps(bunk_kids),
    )
    db.add(res)
    db.commit()
    return {"status": "ok", "nights": mask_to_nights(mask),
            "companions": companions, "bunk_companions": bunk_kids,
            "bunk_room_label": bunk_room.label if bunk_room else None,
            "cost_cents": reservation_cost(res, ev.lodging_rate_per_night)}


@router.delete("/reserve")
def cancel_reservation(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if not res:
        raise HTTPException(status_code=404, detail="No reservation to cancel")
    db.delete(res)
    # releasing a room also releases this user's meal selections (they're not attending)
    db.query(MealRSVP).filter(MealRSVP.user_id == user.id).delete()
    db.commit()
    return {"status": "ok", "message": "Reservation released"}


# ---------- admin CRUD ----------
admin_router = APIRouter(prefix="/api/admin", tags=["admin-lodging"])


@admin_router.post("/lodge")
def create_lodge(payload: LodgeIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    lg = Lodge(event_id=ev.id, name=payload.name, description=payload.description)
    db.add(lg)
    db.commit()
    return {"status": "ok", "lodge_id": lg.id}


@admin_router.post("/room")
def create_room(payload: RoomIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    lg = db.query(Lodge).filter(Lodge.id == payload.lodge_id).first()
    if not lg:
        raise HTTPException(status_code=404, detail="Lodge not found")
    if payload.kind not in (RoomKind.private.value, RoomKind.bunk.value):
        raise HTTPException(status_code=422, detail="kind must be private or bunk")
    r = Room(lodge_id=lg.id, event_id=lg.event_id, label=payload.label, floor=payload.floor,
             capacity=payload.capacity, bed_config=BedConfig(payload.bed_config),
             kind=payload.kind, notes=payload.notes)
    db.add(r)
    db.commit()
    return {"status": "ok", "room_id": r.id}


@admin_router.patch("/room/{room_id}")
def update_room(room_id: int, payload: RoomUpdate, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    r = db.query(Room).filter(Room.id == room_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Room not found")
    if payload.label is not None:
        r.label = payload.label
    if payload.floor is not None:
        r.floor = payload.floor
    if payload.capacity is not None:
        r.capacity = payload.capacity
    if payload.bed_config is not None:
        r.bed_config = BedConfig(payload.bed_config)
    if payload.kind is not None:
        if payload.kind not in (RoomKind.private.value, RoomKind.bunk.value):
            raise HTTPException(status_code=422, detail="kind must be private or bunk")
        r.kind = payload.kind
    if payload.notes is not None:
        r.notes = payload.notes
    db.commit()
    return {"status": "ok", "room_id": r.id, "label": r.label}
