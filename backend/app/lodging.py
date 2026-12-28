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
from .comms import comms, tpl_booking, tpl_released, public_url
from .timeutil import event_now
from sqlalchemy.exc import IntegrityError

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
    now = event_now()  # opens/closes are entered as event-local times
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


def _others(q, exclude_res_id):
    return q.filter(Reservation.id != exclude_res_id) if exclude_res_id else q


def room_people(db: DBSession, room: Room, exclude_res_id: int = None):
    n = sum(1 + len(get_companions(x))
            for x in _others(db.query(Reservation).filter(Reservation.room_id == room.id), exclude_res_id).all())
    if is_bunk(room):
        n += sum(len(get_bunk_companions(x))
                 for x in _others(db.query(Reservation).filter(Reservation.bunk_room_id == room.id), exclude_res_id).all())
    return n


def active_hold(db: DBSession, room: Room):
    """The waitlist offer currently holding this private room, if any."""
    from .models import WaitlistEntry
    return db.query(WaitlistEntry).filter(WaitlistEntry.room_id == room.id, WaitlistEntry.status == "offered",
                                          WaitlistEntry.offer_expires_at > datetime.utcnow()).first()


def room_is_booked(db: DBSession, room: Room, exclude_res_id: int = None, for_user_id: int = None):
    """Taken = someone has booked it, or (private rooms) it's being held for
    someone on the waitlist other than for_user_id."""
    q = db.query(Reservation).filter(Reservation.room_id == room.id)
    if _others(q, exclude_res_id).first() is not None:
        return True
    if is_bunk(room):
        return False
    hold = active_hold(db, room)
    return bool(hold and hold.user_id != for_user_id)


def room_spaces_left(db: DBSession, room: Room, exclude_res_id: int = None):
    """Private: full capacity while unbooked, 0 once anyone has it. Bunk: free spots.
    exclude_res_id leaves one reservation out (the one being edited)."""
    if not is_bunk(room):
        return 0 if room_is_booked(db, room, exclude_res_id) else room.capacity
    return max(room.capacity - room_people(db, room, exclude_res_id), 0)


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


def hold_info(db, room, user):
    from .timeutil import utc_iso
    if is_bunk(room) or db.query(Reservation).filter(Reservation.room_id == room.id).first():
        return {}
    h = active_hold(db, room)
    if not h:
        return {}
    return {"held_until": utc_iso(h.offer_expires_at), "held_for_you": h.user_id == user.id}


def lodge_waitlist_info(db, ev, lodge, user):
    from .waitlist import line
    q = line(db, ev, lodge)
    mine = next((i + 1 for i, e in enumerate(q) if e.user_id == user.id), None)
    return {"count": len(q), "my_position": mine}


def my_offer(db, ev, user):
    from .models import WaitlistEntry
    from .timeutil import utc_iso
    e = db.query(WaitlistEntry).filter(WaitlistEntry.event_id == ev.id, WaitlistEntry.user_id == user.id,
                                       WaitlistEntry.status == "offered",
                                       WaitlistEntry.offer_expires_at > datetime.utcnow()).first()
    if not e or not e.room:
        return None
    return {"entry_id": e.id, "room_id": e.room_id, "room_label": e.room.label, "lodge": e.lodge.name,
            "lodge_id": e.lodge_id, "expires_at": utc_iso(e.offer_expires_at)}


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
                **hold_info(db, r, user),
            })
        out.append({"id": lg.id, "name": lg.name, "description": lg.description, "rooms": rooms,
                    "waitlist": lodge_waitlist_info(db, ev, lg, user)})
    priv = private_rooms(db, ev)
    left = private_rooms_left(db, ev)
    return {
        "event": {"id": ev.id, "year": ev.year, "name": ev.name, "resort_name": ev.resort_name,
                  "event_start": ev.event_start.isoformat() if ev.event_start else None,
                  "event_end": ev.event_end.isoformat() if ev.event_end else None,
                  "opens_at": ev.registration_opens_at.isoformat() if ev.registration_opens_at else None,
                  "closes_at": ev.registration_closes_at.isoformat() if ev.registration_closes_at else None,
                  "payment_instructions": ev.payment_instructions,
                  "payment_due": ev.payment_due.isoformat() if ev.payment_due else None,
                  "rate_per_night_cents": rate},
        "private_rooms_total": len(priv),
        "private_rooms_left": left,
        "bunks_open_to_adults": left == 0,
        "lodges": out,
        "my_offer": my_offer(db, ev, user),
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
        "dietary_notes": res.dietary_notes or "", "arrival": res.arrival or "",
    }}


class NotesIn(BaseModel):
    dietary_notes: str = ""
    arrival: str = ""


def _clean_note(text: str, limit: int) -> str | None:
    text = " ".join((text or "").split())  # one line, no control characters
    text = "".join(ch for ch in text if ch.isprintable())
    if len(text) > limit:
        raise HTTPException(status_code=422, detail=f"Please keep that under {limit} characters")
    return text or None


@router.put("/my-reservation/notes")
def save_my_notes(payload: NotesIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Diet notes and arrival time for the cooks and organizers. Saving these
    never changes the booking itself, so it works after registration closes."""
    ev = active_event(db)
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first() if ev else None
    if not res:
        raise HTTPException(status_code=404, detail="Book a room first")
    res.dietary_notes = _clean_note(payload.dietary_notes, 300)
    res.arrival = _clean_note(payload.arrival, 60)
    db.commit()
    return {"status": "ok", "dietary_notes": res.dietary_notes or "", "arrival": res.arrival or ""}


def lock_rooms(db: DBSession, ev: Event, *room_ids):
    """Lock the room rows (in id order, so two bookings can't deadlock) for the
    rest of this transaction: a second booking of the same room waits here
    until the first commits, then sees it as taken."""
    ids = sorted({i for i in room_ids if i})
    rooms = {r.id: r for r in db.query(Room).filter(Room.id.in_(ids), Room.event_id == ev.id)
             .order_by(Room.id).with_for_update().all()} if ids else {}
    return rooms


def check_placement(db: DBSession, ev: Event, room: Room, companions: list, bunk_kids: list,
                    bunk_room: Room, exclude_res_id: int = None, as_admin: bool = False,
                    for_user_id: int = None):
    """Raise if this party can't go in room (+ bunk_room for kids). The rooms
    must already be locked with lock_rooms."""
    in_room = 1 + len(companions)
    if is_bunk(room):
        # Adults sleep in bunk rooms only once the private rooms are gone
        # (an organizer placing someone may override).
        if not as_admin and private_rooms_left(db, ev) > 0:
            raise HTTPException(status_code=409,
                                detail="Bunk rooms open to adults once every private room is taken. "
                                       "Please pick a private room (kids can still go in a bunk room).")
        if bunk_kids:
            raise HTTPException(status_code=422,
                                detail="You're in a bunk room, so add your kids as companions in the same room")
        if room_spaces_left(db, room, exclude_res_id) < in_room:
            raise HTTPException(status_code=409, detail="That bunk room doesn't have enough spots left")
    else:
        if room_is_booked(db, room, exclude_res_id, for_user_id=for_user_id):
            if not db.query(Reservation).filter(Reservation.room_id == room.id).first() and active_hold(db, room):
                raise HTTPException(status_code=409, detail="That room is being held for someone on the waitlist.")
            raise HTTPException(status_code=409,
                                detail="That room is already taken. Each private room goes to one person or couple.")
        if in_room > room.capacity:
            raise HTTPException(status_code=409,
                                detail=f"{room.label} sleeps {room.capacity}; you'd be {in_room}. "
                                       "Put the kids in a bunk room or pick a room with more beds.")
    if bunk_kids:
        if not bunk_room or not is_bunk(bunk_room):
            raise HTTPException(status_code=422, detail="Pick a bunk room for the kids")
        if room_spaces_left(db, bunk_room, exclude_res_id) < len(bunk_kids):
            raise HTTPException(status_code=409, detail=f"{bunk_room.label} doesn't have enough spots left")


def _clean_names(names):
    return [" ".join(c.split())[:60] for c in (names or []) if c and c.strip()][:8]


def send_booking_email(db: DBSession, ev: Event, res: Reservation, what: str):
    room = db.query(Room).filter(Room.id == res.room_id).first()
    bunk = db.query(Room).filter(Room.id == res.bunk_room_id).first() if res.bunk_room_id else None
    subj, body = tpl_booking(res.user.display_name, ev.name, what, room_title(room) if room else "?",
                             mask_to_nights(res.nights_bitmask), get_companions(res),
                             room_title(bunk) if bunk else None, get_bunk_companions(res),
                             reservation_cost(res, ev.lodging_rate_per_night))
    comms.send_email(res.user.email, subj, body)
    n = len(mask_to_nights(res.nights_bitmask))
    did = {"confirmed": "booked a room", "changed": "changed their booking"}.get(what, f"booking {what}")
    comms.push_admin(f"TregoCon: {res.user.display_name} {did}",
                     f"{room_title(room) if room else '?'}, {n} night{'s' if n != 1 else ''}"
                     + (f", plus {room_title(bunk)}" if bunk else ""), tags="house", click=public_url())


@router.post("/reserve")
def reserve(payload: ReserveIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    assert_open(ev)
    existing = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if existing:
        raise HTTPException(status_code=409, detail="You already have a room for this event. Change it instead of booking again.")
    try:
        commitment = CommitmentStatus(payload.commitment_status)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid commitment status")
    mask = nights_to_mask(payload.nights)
    if mask == 0:
        raise HTTPException(status_code=422, detail="Select at least one night")
    companions = _clean_names(payload.companions)
    bunk_kids = _clean_names(payload.bunk_companions)

    rooms = lock_rooms(db, ev, payload.room_id, payload.bunk_room_id if bunk_kids else None)
    room = rooms.get(payload.room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    bunk_room = rooms.get(payload.bunk_room_id) if bunk_kids else None
    check_placement(db, ev, room, companions, bunk_kids, bunk_room, for_user_id=user.id)

    res = Reservation(
        event_id=ev.id, room_id=room.id, user_id=user.id, nights_bitmask=mask,
        commitment_status=commitment, payment_status=PaymentStatus.unpaid,
        companions=json.dumps(companions),
        bunk_room_id=bunk_room.id if bunk_room else None,
        bunk_companions=json.dumps(bunk_kids),
    )
    db.add(res)
    try:
        db.commit()
    except IntegrityError:  # a second tab booked for the same user at the same moment
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have a room for this event.")
    from .waitlist import after_booking
    after_booking(db, ev, user, room)
    send_booking_email(db, ev, res, "confirmed")
    return {"status": "ok", "nights": mask_to_nights(mask),
            "companions": companions, "bunk_companions": bunk_kids,
            "bunk_room_label": bunk_room.label if bunk_room else None,
            "cost_cents": reservation_cost(res, ev.lodging_rate_per_night)}


class ChangeIn(BaseModel):
    nights: list[str]
    commitment_status: str | None = None  # committed | maybe
    companions: list[str] = []
    bunk_companions: list[str] = []
    bunk_room_id: int | None = None


@router.put("/reserve")
def change_reservation(payload: ChangeIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Change nights and who's coming without giving up the room."""
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    assert_open(ev)
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if not res:
        raise HTTPException(status_code=404, detail="You don't have a room to change")
    mask = nights_to_mask(payload.nights)
    if mask == 0:
        raise HTTPException(status_code=422, detail="Keep at least one night, or release the room instead")
    companions = _clean_names(payload.companions)
    bunk_kids = _clean_names(payload.bunk_companions)
    rooms = lock_rooms(db, ev, res.room_id, payload.bunk_room_id if bunk_kids else None)
    room = rooms.get(res.room_id)
    bunk_room = rooms.get(payload.bunk_room_id) if bunk_kids else None
    # Already in this room, so only capacity matters, not the adults-in-bunks rule.
    check_placement(db, ev, room, companions, bunk_kids, bunk_room, exclude_res_id=res.id, as_admin=True)
    if payload.commitment_status is not None:
        try:
            res.commitment_status = CommitmentStatus(payload.commitment_status)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid commitment status")
    res.nights_bitmask = mask
    res.companions = json.dumps(companions)
    res.bunk_room_id = bunk_room.id if bunk_room else None
    res.bunk_companions = json.dumps(bunk_kids)
    db.commit()
    send_booking_email(db, ev, res, "changed")
    return {"status": "ok", "cost_cents": reservation_cost(res, ev.lodging_rate_per_night)}


def _release(db: DBSession, ev: Event, res: Reservation, by_admin: bool):
    room = db.query(Room).filter(Room.id == res.room_id).first()
    user = res.user
    db.delete(res)
    # releasing a room also releases this user's meal selections (they're not attending)
    db.query(MealRSVP).filter(MealRSVP.user_id == user.id).delete()
    db.commit()
    subj, body = tpl_released(user.display_name, ev.name, room_title(room) if room else "your room", by_admin)
    comms.send_email(user.email, subj, body)
    comms.push_admin(f"TregoCon: {user.display_name} released a room" + (" (by an organizer)" if by_admin else ""),
                     f"{room_title(room) if room else 'Their room'} is free again.", tags="door",
                     click=public_url())
    from .waitlist import process_waitlist
    process_waitlist(db, ev)


@router.delete("/reserve")
def cancel_reservation(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    if not res:
        raise HTTPException(status_code=404, detail="No reservation to cancel")
    _release(db, ev, res, by_admin=False)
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


# ---------- admin booking tools ----------
def _admin(user: User):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")


@admin_router.get("/reservations")
def admin_list_reservations(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    _admin(user)
    ev = active_event(db)
    if not ev:
        return {"reservations": []}
    out = []
    for r in db.query(Reservation).filter(Reservation.event_id == ev.id).all():
        room = db.query(Room).filter(Room.id == r.room_id).first()
        bunk = db.query(Room).filter(Room.id == r.bunk_room_id).first() if r.bunk_room_id else None
        out.append({"id": r.id, "user_id": r.user_id, "user": r.user.display_name, "email": r.user.email, "phone": r.user.phone,
                    "room_id": r.room_id, "room": room_title(room) if room else None,
                    "room_label": room.label if room else None,
                    "lodge": room.lodge.name if room and room.lodge else "",
                    "nights": mask_to_nights(r.nights_bitmask), "companions": get_companions(r),
                    "bunk_room": room_title(bunk) if bunk else None, "bunk_companions": get_bunk_companions(r),
                    "commitment": r.commitment_status.value, "payment": r.payment_status.value,
                    "cost_cents": reservation_cost(r, ev.lodging_rate_per_night),
                    "dietary_notes": r.dietary_notes or "", "arrival": r.arrival or ""})
    out.sort(key=lambda x: (x["lodge"], x["room_label"] or "", x["user"]))
    return {"reservations": out}


class AdminChangeIn(BaseModel):
    room_id: int | None = None
    nights: list[str] | None = None
    notify: bool = True


@admin_router.patch("/reservations/{res_id}")
def admin_change_reservation(res_id: int, payload: AdminChangeIn, user: User = Depends(get_current_user),
                             db: DBSession = Depends(get_db)):
    """Move someone to another room and/or change their nights."""
    _admin(user)
    ev = active_event(db)
    res = db.query(Reservation).filter(Reservation.id == res_id, Reservation.event_id == ev.id).first() if ev else None
    if not res:
        raise HTTPException(status_code=404, detail="Booking not found")
    if payload.nights is not None:
        mask = nights_to_mask(payload.nights)
        if mask == 0:
            raise HTTPException(status_code=422, detail="Keep at least one night, or release the booking")
        res.nights_bitmask = mask
    if payload.room_id and payload.room_id != res.room_id:
        rooms = lock_rooms(db, ev, payload.room_id, res.bunk_room_id)
        new_room = rooms.get(payload.room_id)
        if not new_room:
            raise HTTPException(status_code=404, detail="Room not found")
        check_placement(db, ev, new_room, get_companions(res), get_bunk_companions(res),
                        rooms.get(res.bunk_room_id), exclude_res_id=res.id, as_admin=True)
        res.room_id = new_room.id
    db.commit()
    if payload.notify:
        send_booking_email(db, ev, res, "changed by an organizer")
    from .waitlist import after_booking, process_waitlist
    after_booking(db, ev, res.user, db.query(Room).filter(Room.id == res.room_id).first())
    process_waitlist(db, ev)  # the room they left may have freed up
    return {"status": "ok"}


@admin_router.delete("/reservations/{res_id}")
def admin_release_reservation(res_id: int, notify: bool = True, user: User = Depends(get_current_user),
                              db: DBSession = Depends(get_db)):
    _admin(user)
    ev = active_event(db)
    res = db.query(Reservation).filter(Reservation.id == res_id, Reservation.event_id == ev.id).first() if ev else None
    if not res:
        raise HTTPException(status_code=404, detail="Booking not found")
    if not notify:
        db.delete(res)
        db.query(MealRSVP).filter(MealRSVP.user_id == res.user_id).delete()
        db.commit()
        from .waitlist import process_waitlist
        process_waitlist(db, ev)
    else:
        _release(db, ev, res, by_admin=True)
    return {"status": "ok"}


def _csv_safe(v):
    """Stop spreadsheet apps treating a cell as a formula (CSV injection)."""
    v = "" if v is None else str(v)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


@admin_router.get("/roster.csv")
def admin_roster_csv(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Everyone booked, with contact details, for organizers and the resort."""
    import csv
    import io
    from fastapi.responses import Response
    _admin(user)
    ev = active_event(db)
    rows = admin_list_reservations(user, db)["reservations"] if ev else []
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Email", "Phone", "Room", "Nights", "In the room with them",
                "Bunk room", "Kids in the bunk room", "People", "Lodging total", "Payment", "Commitment",
                "Arriving", "Diet notes"])
    for r in rows:
        people = 1 + len(r["companions"]) + len(r["bunk_companions"])
        w.writerow([_csv_safe(x) for x in (
            r["user"], r["email"], r["phone"], r["room"], " ".join(n.capitalize() for n in r["nights"]),
            "; ".join(r["companions"]), r["bunk_room"] or "", "; ".join(r["bunk_companions"]),
            people, f"{r['cost_cents'] / 100:.2f}", r["payment"], r["commitment"],
            r["arrival"], r["dietary_notes"])])
    name = f"tregocon-{ev.year if ev else 'roster'}-roster.csv"
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store"})
