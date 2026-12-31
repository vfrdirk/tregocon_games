"""Meals + ledger (M6).

Meals are HEADCOUNT-FIRST (who's eating what); cost is tentative ($0 default,
admin-configurable). Per-user balance = lodging (nights x $50 x people) + meals
(selected services x price). Payment status is marked by the coordinator (Evan)
to reconcile cash/Venmo offline.
"""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DBSession

from .db import get_db
from .models import (
    Event, MealOption, MealRSVP, User, UserStatus,
    Reservation, PaymentStatus, MEAL_SERVICES,
)
from .auth import get_current_user
from .lodging import active_event, get_companions, get_bunk_companions  # reuse
from .comms import comms
from .timeutil import event_now

logger = logging.getLogger("tregocon.meals")


def eaters(r: MealRSVP) -> int:
    """People one RSVP row feeds: the member (unless include_self is off) + companions."""
    return (1 if r.include_self is not False else 0) + len(json.loads(r.companions or "[]") or [])


def meal_label(m: MealOption) -> str:
    return m.label or m.service.replace("_", " ").title()


def cook_label(m: MealOption) -> str:
    """The meal's name for the cooks, marked when it's 21+."""
    label = meal_label(m)
    return f"{label} (21+)" if m.adults_only and "21+" not in label else label


def meal_order(m: MealOption):
    """Standard meals in weekend order, each followed by its extras, oldest first."""
    anchor = m.after_service or m.service
    index = MEAL_SERVICES.index(anchor) if anchor in MEAL_SERVICES else len(MEAL_SERVICES)
    return (index, 1 if m.after_service else 0, m.id)


def sorted_meals(db: DBSession, ev: Event):
    return sorted(db.query(MealOption).filter(MealOption.event_id == ev.id).all(), key=meal_order)


MAX_HOSTS = 8


def meal_hosts(db: DBSession, m: MealOption):
    """The meal's hosts with their current names. Hosts whose account is gone drop off."""
    out = []
    for h in json.loads(m.hosts or "[]") or []:
        u = db.get(User, h["user_id"])
        if u:
            out.append({"user_id": u.id, "companion": h.get("companion"), "name": h.get("companion") or u.display_name})
    return out


router = APIRouter(prefix="/api/meals", tags=["meals"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-meals"])


# ---------- public meal list + headcounts ----------
@router.get("")
def meal_list(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"event": None, "services": []}
    out = []
    for m in sorted_meals(db, ev):
        rows = db.query(MealRSVP).filter(MealRSVP.meal_option_id == m.id).all()
        cnt = sum(eaters(r) for r in rows)
        hosts = meal_hosts(db, m)
        out.append({"id": m.id, "service": m.service,
                     "label": meal_label(m), "extra": bool(m.after_service),
                     "adults_only": bool(m.adults_only),
                     "price_cents": m.price, "headcount": cnt,
                     "description": m.description or "", "hosts": hosts,
                     "can_edit": any(h["user_id"] == user.id for h in hosts)})
    return {"event": {"year": ev.year, "meal_price_per_service_cents": ev.meal_price_per_service}, "services": out}


class DescriptionIn(BaseModel):
    description: str = Field(max_length=1000)


@router.put("/{meal_id}/description")
def edit_description(meal_id: int, payload: DescriptionIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """A host describes their own meal. When the host is someone in a member's
    booking, that member edits it. Everything else about a meal is organizer-only."""
    ev = active_event(db)
    m = db.query(MealOption).filter(MealOption.id == meal_id).first()
    if not ev or not m or m.event_id != ev.id:
        raise HTTPException(status_code=404, detail="Meal not found")
    is_host = user.status == UserStatus.approved and any(h["user_id"] == user.id for h in meal_hosts(db, m))
    if user.status != UserStatus.admin and not is_host:
        raise HTTPException(status_code=403, detail="Only this meal's hosts and organizers can edit its description")
    m.description = payload.description.strip() or None
    db.commit()
    return {"status": "ok", "description": m.description or ""}


def host_choices(db: DBSession, ev: Event):
    """Everyone who can be picked as a host: approved members, then the people in their bookings."""
    members = db.query(User).filter(User.status.in_([UserStatus.approved, UserStatus.admin])).all()
    names = {u.id: u.display_name for u in members}
    out = [{"user_id": u.id, "companion": None, "name": u.display_name}
           for u in sorted(members, key=lambda u: u.display_name.lower())]
    guests = []
    for r in db.query(Reservation).filter(Reservation.event_id == ev.id).all():
        if r.user_id in names:
            guests += [{"user_id": r.user_id, "companion": c, "name": c, "with": names[r.user_id]}
                       for c in dict.fromkeys(get_companions(r) + get_bunk_companions(r))]
    return out + sorted(guests, key=lambda g: g["name"].lower())


@admin_router.get("/meals/host-choices")
def admin_host_choices(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    return {"people": host_choices(db, ev) if ev else []}


class HostIn(BaseModel):
    user_id: int
    companion: str | None = None


class MealEditIn(BaseModel):
    label: str | None = None
    adults_only: bool | None = None
    description: str | None = Field(None, max_length=1000)
    hosts: list[HostIn] | None = Field(None, max_length=MAX_HOSTS)


@admin_router.patch("/meal/{meal_id}")
def edit_meal(meal_id: int, payload: MealEditIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    m = db.query(MealOption).filter(MealOption.id == meal_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Meal not found")
    if payload.label is not None:
        m.label = payload.label.strip() or None
    if payload.adults_only is not None and m.after_service:
        m.adults_only = payload.adults_only
    if payload.description is not None:
        m.description = payload.description.strip() or None
    if payload.hosts is not None:
        # Someone already hosting stays allowed even if they've since left the booking.
        allowed = {(h["user_id"], h["companion"]) for h in host_choices(db, m.event) + meal_hosts(db, m)}
        picked = list(dict.fromkeys((h.user_id, h.companion) for h in payload.hosts))
        if any(p not in allowed for p in picked):
            raise HTTPException(status_code=422, detail="One of those hosts isn't a member or in a booking. "
                                                        "Refresh the page and pick again.")
        m.hosts = json.dumps([{"user_id": u, "companion": c} for u, c in picked])
    db.commit()
    return {"status": "ok", "id": m.id, "label": m.label, "description": m.description or "",
            "hosts": meal_hosts(db, m)}


class MealIn(BaseModel):
    label: str
    after_service: str  # the standard meal to list it after
    adults_only: bool = False


@admin_router.post("/meal")
def add_meal(payload: MealIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Add an extra to sign up for alongside the standard meals."""
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    label = " ".join(payload.label.split())[:60]
    if not label:
        raise HTTPException(status_code=422, detail="Give the meal a name")
    meals = sorted_meals(db, ev)
    if any(meal_label(m).lower() == label.lower() for m in meals):
        raise HTTPException(status_code=409, detail=f"There's already a meal called {label}")
    anchor = next((m for m in meals if m.service == payload.after_service and not m.after_service), None)
    if not anchor:
        raise HTTPException(status_code=422, detail="Pick which meal it goes with")
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "extra"
    taken = {m.service for m in meals} | set(MEAL_SERVICES)
    service, n = base, 2
    while service in taken:
        service, n = f"{base}_{n}", n + 1
    m = MealOption(event_id=ev.id, service=service, label=label, after_service=anchor.service,
                   adults_only=payload.adults_only, price=anchor.price)
    db.add(m)
    db.commit()
    return {"status": "ok", "id": m.id, "service": m.service, "label": m.label}


@admin_router.delete("/meal/{meal_id}")
def remove_meal(meal_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Remove an added meal and its sign-ups. The standard meals stay."""
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    m = db.query(MealOption).filter(MealOption.id == meal_id).first()
    if not m:
        raise HTTPException(status_code=404, detail="Meal not found")
    if not m.after_service:
        raise HTTPException(status_code=409, detail="Only meals you added can be removed")
    db.delete(m)  # sign-ups go with it
    db.commit()
    return {"status": "ok"}


# ---------- user RSVP: who in your party eats which meal ----------
def _party(db: DBSession, ev: Event, user: User):
    """Names in the member's booking (in-room companions, then bunk kids)."""
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    names = []
    if res:
        for raw in (res.companions, res.bunk_companions):
            for n in (json.loads(raw or "[]") or []):
                if isinstance(n, str) and n.strip() and n not in names:
                    names.append(n)
    return names, bool(res)


@router.get("/my")
def my_meals(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"party": [], "meals": {}}
    party, booked = _party(db, ev, user)
    mine = db.query(MealRSVP).join(MealOption).filter(
        MealRSVP.user_id == user.id, MealOption.event_id == ev.id).all()
    meals = {}
    guests = []
    for r in mine:
        comps = [c for c in (json.loads(r.companions or "[]") or []) if isinstance(c, str)]
        meals[r.meal_option.service] = {"self": r.include_self is not False, "names": comps}
        guests += [c for c in comps if c not in party and c not in guests]
    return {"you": user.display_name, "party": party, "guests": guests, "booked": booked, "meals": meals}


class MealChoice(BaseModel):
    self: bool = True
    names: list[str] = []
    confirmed_21: bool = False  # the people being added to a 21+ meal are 21 or older


class MineIn(BaseModel):
    meals: dict[str, MealChoice]  # service -> who eats it


@router.put("/mine")
def set_my_meals(payload: MineIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Replace this member's meal sign-ups: for each meal, whether they eat and
    which of their party (or extra guests) eat too."""
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    by_service = {m.service: m for m in db.query(MealOption).filter(MealOption.event_id == ev.id).all()}
    for svc in payload.meals:
        if svc not in by_service:
            raise HTTPException(status_code=422, detail=f"Unknown meal: {svc}")
    existing = db.query(MealRSVP).join(MealOption).filter(
        MealRSVP.user_id == user.id, MealOption.event_id == ev.id).all()
    before = {r.meal_option_id: r for r in existing}
    for svc, choice in payload.meals.items():
        m = by_service[svc]
        if not m.adults_only or choice.confirmed_21:
            continue
        r = before.get(m.id)
        had_self = bool(r) and r.include_self is not False
        had = set(json.loads(r.companions or "[]") or []) if r else set()
        added = {" ".join((n or "").split())[:60] for n in choice.names} - had - {""}
        if added or (choice.self and not had_self):
            raise HTTPException(status_code=422, detail=f"{meal_label(m)} is 21+ only. Refresh the page, then "
                                                        "confirm each person you add is 21 or older.")
    for r in existing:
        db.delete(r)
    db.flush()
    for svc, choice in payload.meals.items():
        names = []
        for n in choice.names:
            n = " ".join((n or "").split())[:60]
            if n and n not in names:
                names.append(n)
        names = names[:12]
        if not choice.self and not names:
            continue  # nobody from this household eats it
        db.add(MealRSVP(meal_option_id=by_service[svc].id, user_id=user.id,
                        include_self=bool(choice.self), companions=json.dumps(names)))
    db.commit()
    return my_meals(user, db)


# ---------- per-user ledger ----------
@router.get("/ledger/me")
def my_ledger(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"total_cents": 0}
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == user.id).first()
    lodging_cents = 0
    nights = 0
    if res:
        people = (1 + len(json.loads(res.companions or "[]") or [])
                  + len(json.loads(res.bunk_companions or "[]") or []))
        nights = bin(res.nights_bitmask).count('1')
        lodging_cents = nights * ev.lodging_rate_per_night * people
    mine = db.query(MealRSVP).join(MealOption).filter(
        MealRSVP.user_id == user.id, MealOption.event_id == ev.id).all()
    meal_ids = [m.meal_option_id for m in mine]
    meals = db.query(MealOption).filter(MealOption.id.in_(meal_ids)).all()
    # each RSVP row covers the user (if eating) + their companions for that service
    meals_cents = sum(m.price * eaters(m_row) for m_row in mine for m in meals if m.id == m_row.meal_option_id)
    return {
        "lodging_cents": lodging_cents, "nights": nights,
        "meals_cents": meals_cents, "meal_services": [m.service for m in meals],
        "total_cents": lodging_cents + meals_cents,
    }


# ---------- admin: payment marking + meal price ----------
class PaymentIn(BaseModel):
    user_id: int
    status: str  # unpaid | paid_cash | paid_venmo | paid_other


class MealPriceIn(BaseModel):
    price_cents: int = Field(ge=0)


@admin_router.post("/payment")
def mark_payment(payload: PaymentIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    res = db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.user_id == payload.user_id).first()
    if not res:
        raise HTTPException(status_code=404, detail="User has no reservation for this event")
    try:
        res.payment_status = PaymentStatus(payload.status)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid payment status")
    db.commit()
    return {"status": "ok", "user_id": payload.user_id, "payment": res.payment_status.value}


@admin_router.post("/meal-price")
def set_meal_price(payload: MealPriceIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    ev.meal_price_per_service = payload.price_cents
    # apply to all meal options this event
    for m in db.query(MealOption).filter(MealOption.event_id == ev.id).all():
        m.price = payload.price_cents
    db.commit()
    return {"status": "ok", "meal_price_per_service_cents": payload.price_cents}


@admin_router.get("/meals/summary")
def meals_summary(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        return {"event": None}
    opts = sorted_meals(db, ev)
    out = []
    total_owed = 0
    for m in opts:
        rows = db.query(MealRSVP).filter(MealRSVP.meal_option_id == m.id).all()
        cnt = sum(eaters(r) for r in rows)
        out.append({"service": m.service, "headcount": cnt, "price_cents": m.price, "collected_cents": cnt * m.price})
        total_owed += cnt * m.price
    return {"event": {"year": ev.year}, "services": out, "meal_total_owed_cents": total_owed}


# ---------- cooks: headcounts to Discord ----------
EVENT_TZ = os.environ.get("EVENT_TZ", "America/Chicago")
HEADCOUNT_HOUR = int(os.environ.get("HEADCOUNT_POST_HOUR", "9"))


def _now_local():
    return event_now()


def headcount_text(db: DBSession, ev: Event) -> str:
    lines = [f"**{ev.name} meal headcounts** (as of {_now_local():%a %b %-d, %-I:%M %p})"]
    for m in sorted_meals(db, ev):
        rows = db.query(MealRSVP).filter(MealRSVP.meal_option_id == m.id).all()
        n = sum(eaters(r) for r in rows)
        hosts = [h["name"] for h in meal_hosts(db, m)]
        who = ", ".join(hosts[:4]) + (f" +{len(hosts) - 4}" if len(hosts) > 4 else "")
        lines.append(f"\u2022 {cook_label(m)}: **{n}**" + (f" (host{'s' if len(hosts) > 1 else ''}: {who})" if hosts else ""))
    notes = [(r.user.display_name, r.dietary_notes) for r in
             db.query(Reservation).filter(Reservation.event_id == ev.id, Reservation.dietary_notes.isnot(None)).all()
             if (r.dietary_notes or "").strip()]
    if notes:
        lines.append("**Diet notes**")
        shown, budget = 0, 1900 - sum(len(x) + 1 for x in lines) - 120  # Discord's limit, minus the footer
        for name, note in sorted(notes, key=lambda x: x[0].lower()):
            line = f"\u2022 {name}'s group: {note[:200]}"
            if budget - len(line) - 1 < 0:
                break
            lines.append(line)
            budget -= len(line) + 1
            shown += 1
        if shown < len(notes):
            lines.append(f"\u2026and {len(notes) - shown} more in Admin \u203a Bookings.")
    days = (ev.event_start.date() - _now_local().date()).days if ev.event_start else None
    if days is not None and days > 0:
        lines.append(f"{days} day{'s' if days != 1 else ''} until the weekend. Counts can still change until sign-ups close; "
                     "ask an organizer for the list of names.")
    return "\n".join(lines)


def post_headcounts(db: DBSession, ev: Event) -> bool:
    return comms.post_cooks(headcount_text(db, ev))


@admin_router.post("/meals/post-headcounts")
def admin_post_headcounts(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    return {"status": "ok", "posted": post_headcounts(db, ev), "text": headcount_text(db, ev)}


@admin_router.get("/meals/eaters")
def admin_meal_eaters(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Who's eating each meal, by household, for the cooks."""
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        return {"meals": []}
    out = []
    for m in sorted_meals(db, ev):
        rows = db.query(MealRSVP).filter(MealRSVP.meal_option_id == m.id).all()
        people = []
        for r in rows:
            if r.include_self is not False:
                people.append(r.user.display_name)
            people += [f"{c} ({r.user.display_name})" for c in json.loads(r.companions or "[]") or []]
        out.append({"service": m.service, "label": cook_label(m), "headcount": len(people), "people": sorted(people)})
    return {"meals": out}


# Cooks shop and prep before the weekend; once everyone is at the lodge the
# posts stop. Weekly (Mondays) from HEADCOUNT_WEEKS_BEFORE weeks out, then
# daily for the last HEADCOUNT_DAILY_DAYS days before the event starts.
HEADCOUNT_WEEKS_BEFORE = int(os.environ.get("HEADCOUNT_WEEKS_BEFORE", "4"))
HEADCOUNT_DAILY_DAYS = int(os.environ.get("HEADCOUNT_DAILY_DAYS", "4"))


def headcount_due(ev: Event, today) -> bool:
    if not ev or not ev.event_start:
        return False
    start = ev.event_start.date()
    days_left = (start - today).days
    if days_left <= 0:  # the event has started (or is over): no more posts
        return False
    if days_left <= HEADCOUNT_DAILY_DAYS:
        return True
    return days_left <= HEADCOUNT_WEEKS_BEFORE * 7 and today.weekday() == 0  # Mondays


def _headcount_loop(session_factory):
    """At HEADCOUNT_HOUR (event time zone) on scheduled days, post headcounts
    to the cooks' Discord channel."""
    while True:
        try:
            now = _now_local()
            if now.hour == HEADCOUNT_HOUR and comms.cooks_enabled():
                db = session_factory()
                try:
                    ev = active_event(db)
                    today = now.date()
                    if headcount_due(ev, today) and ev.last_headcount_post != today.isoformat():
                        ev.last_headcount_post = today.isoformat()
                        db.commit()  # mark first, so a restart can't double-post
                        post_headcounts(db, ev)
                        logger.info("posted scheduled meal headcounts")
                finally:
                    db.close()
        except Exception as e:
            logger.error("headcount loop: %s", e)
        time.sleep(60)


def start_headcount_scheduler(session_factory):
    threading.Thread(target=_headcount_loop, args=(session_factory,), daemon=True).start()
