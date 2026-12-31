"""Config portal (M8): event settings, photo uploads, admin user management, announcements.

Photos are stored on a local volume (/app/uploads) and served as static files
at /uploads/<filename>. (Object storage like S3 swaps in at Phase 1.)
"""
import io
import os
import re
import uuid
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session as DBSession

from .db import get_db
from .models import (
    Event, User, UserStatus, Announcement, Photo, GameSession, Reservation, MealOption,
)
from .auth import get_current_user, _notify_approved
from .security import client_ip, UPLOADS_PER_IP
from .comms import comms
from .lodging import active_event
from .timeutil import utc_iso

router = APIRouter(prefix="/api", tags=["config"])
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/app/uploads")
os.makedirs(UPLOAD_DIR, exist_ok=True)
MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # phone photos are 2-8 MB
MAX_PIXELS = 40_000_000


def _clean_image(raw: bytes):
    """Open the upload as an image and re-save it. Anything that isn't really an
    image is rejected, and the re-save drops all metadata, including the GPS
    location phones put in photos. Returns (bytes, extension)."""
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception:
        raise HTTPException(status_code=422, detail="That file isn't a photo we can read (JPEG, PNG, GIF, WebP or HEIC-converted JPEG)")
    img = ImageOps.exif_transpose(img)  # keep it upright once orientation data is gone
    longest = 3000
    if max(img.size) > longest:
        img.thumbnail((longest, longest))
    out = io.BytesIO()
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img.convert("RGBA").save(out, "PNG", optimize=False)
        return out.getvalue(), "png"
    img.convert("RGB").save(out, "JPEG", quality=88)
    return out.getvalue(), "jpg"


# ---------- event config (admin) ----------
class EventConfigIn(BaseModel):
    name: str = None
    resort_name: str = None
    # ISO dates. Leave one out to keep it; null or "" clears it.
    event_start: str | None = None
    event_end: str | None = None
    registration_opens_at: str | None = None
    registration_closes_at: str | None = None
    lodging_rate_per_night_cents: int = None
    meal_price_per_service_cents: int = None
    payment_instructions: str = None  # "" clears
    payment_due: str = None  # ISO date; "" clears
    announcement_text: str = None


@router.put("/admin/event/config")
def set_event_config(payload: EventConfigIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    if payload.name is not None:
        ev.name = payload.name
    if payload.resort_name is not None:
        ev.resort_name = payload.resort_name
    for field, what in (("event_start", "Event start"), ("event_end", "Event end"),
                        ("registration_opens_at", "Registration opening"),
                        ("registration_closes_at", "Registration closing")):
        if field in payload.model_fields_set:
            value = getattr(payload, field)
            try:
                setattr(ev, field, datetime.fromisoformat(value) if value else None)
            except ValueError:
                raise HTTPException(status_code=422, detail=f"{what} isn't a valid date")
    if payload.lodging_rate_per_night_cents is not None:
        ev.lodging_rate_per_night = payload.lodging_rate_per_night_cents
    if payload.meal_price_per_service_cents is not None:
        ev.meal_price_per_service = payload.meal_price_per_service_cents
        # Each meal carries its own price, and that's what members are charged.
        for m in db.query(MealOption).filter(MealOption.event_id == ev.id).all():
            m.price = payload.meal_price_per_service_cents
    if payload.payment_instructions is not None:
        ev.payment_instructions = payload.payment_instructions.strip()[:500] or None
    if payload.payment_due is not None:
        try:
            ev.payment_due = datetime.fromisoformat(payload.payment_due) if payload.payment_due else None
        except ValueError:
            raise HTTPException(status_code=422, detail="Payment due date isn't a valid date")
    if payload.announcement_text is not None:
        db.add(Announcement(event_id=ev.id, author_id=user.id, body=payload.announcement_text))
    db.commit()
    return {"status": "ok", "event": {"name": ev.name, "year": ev.year}}


@router.get("/event/config")
def get_event_config(db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"event": None}
    return {
        "event": {
            "id": ev.id, "year": ev.year, "name": ev.name, "resort_name": ev.resort_name,
            "event_start": ev.event_start.isoformat() if ev.event_start else None,
            "event_end": ev.event_end.isoformat() if ev.event_end else None,
            "opens_at": ev.registration_opens_at.isoformat() if ev.registration_opens_at else None,
            "closes_at": ev.registration_closes_at.isoformat() if ev.registration_closes_at else None,
            "lodging_rate_per_night_cents": ev.lodging_rate_per_night,
            "meal_price_per_service_cents": ev.meal_price_per_service,
            "payment_instructions": ev.payment_instructions or "",
            "payment_due": ev.payment_due.date().isoformat() if ev.payment_due else "",
        }
    }


# ---------- photo upload (any logged-in user; tagged w/ attendees + games) ----------
@router.post("/photos")
async def upload_photo(request: Request, file: UploadFile = File(...), caption: str = Form(None),
                       attendees: str = Form("[]"), games: str = Form("[]"),
                       user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    UPLOADS_PER_IP.check(f"{user.id}", "That's a lot of photos at once. Try again in a little while.")
    ext = (file.filename or "bin").split(".")[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "gif", "webp"):
        raise HTTPException(status_code=422, detail="Unsupported image type")
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Photo is too large (15 MB max)")
    data, ext = _clean_image(raw)
    del raw
    fname = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(UPLOAD_DIR, fname)
    with open(path, "wb") as f:
        f.write(data)
    url = f"/uploads/{fname}"
    try:
        att = json.loads(attendees or "[]")
        gid = json.loads(games or "[]")
    except (ValueError, TypeError):
        att, gid = [], []
    db.add(Photo(event_id=ev.id, url=url, caption=caption, uploaded_by=user.id,
                 attendee_ids=json.dumps(att), game_ids=json.dumps(gid)))
    db.commit()
    return {"status": "ok", "url": url}


@router.get("/photos")
def list_photos(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"photos": []}
    photos = db.query(Photo).filter(Photo.event_id == ev.id).order_by(Photo.created_at.desc()).all()
    out = []
    for p in photos:
        att_ids = json.loads(p.attendee_ids or "[]")
        g_ids = json.loads(p.game_ids or "[]")
        att_names = [u.display_name for u in db.query(User).filter(User.id.in_(att_ids)).all()] if att_ids else []
        g_titles = [g.title for g in db.query(GameSession).filter(GameSession.id.in_(g_ids)).all()] if g_ids else []
        out.append({"id": p.id, "url": p.url, "caption": p.caption,
                    "attendees": att_names, "games": g_titles,
                    "uploaded_by": p.uploaded_by, "created_at": utc_iso(p.created_at)})
    return {"photos": out}


@router.delete("/photos/{photo_id}")
def delete_photo(photo_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    p = db.query(Photo).filter(Photo.id == photo_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Photo not found")
    # The privacy policy promises people can delete their own photos.
    if user.status != UserStatus.admin and p.uploaded_by != user.id:
        raise HTTPException(status_code=403, detail="Only the person who uploaded a photo, or an organizer, can delete it")
    # remove the file from the uploads volume
    try:
        fname = p.url.split("/")[-1]
        path = os.path.join(UPLOAD_DIR, fname)
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass
    db.delete(p)
    db.commit()
    return {"status": "ok", "photo_id": photo_id}


@router.get("/photos/export")
def export_photos(ids: str = "", user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Download selected photos as a zip archive (any logged-in user)."""
    import io, zipfile
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    if not id_list:
        raise HTTPException(status_code=422, detail="No photo ids provided")
    ev = active_event(db)
    photos = db.query(Photo).filter(Photo.id.in_(id_list)).all() if ev else []
    if ev:
        photos = [p for p in photos if p.event_id == ev.id]
    if not photos:
        raise HTTPException(status_code=404, detail="No matching photos")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in photos:
            fname = p.url.split("/")[-1]
            path = os.path.join(UPLOAD_DIR, fname)
            if os.path.exists(path):
                arcname = f"{p.id}_{fname}"
                if p.caption:
                    arcname = f"{p.id}_{p.caption[:40].replace('/', '_')}_{fname}"
                z.write(path, arcname)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": "attachment; filename=tregocon_photos.zip"})


@router.get("/people")
def list_people(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Attendee picker for photo tagging (any logged-in user)."""
    ev = active_event(db)
    if not ev:
        return {"people": []}
    # everyone with a reservation for the event, plus admins
    reserved = db.query(Reservation.user_id).filter(Reservation.event_id == ev.id).all()
    ids = {r.user_id for r in reserved}
    admins = db.query(User).filter(User.status == UserStatus.admin).all()
    ids.update({a.id for a in admins})
    users = db.query(User).filter(User.id.in_(ids)).order_by(User.display_name).all() if ids else []
    return {"people": [{"id": u.id, "name": u.display_name} for u in users]}


# ---------- admin user management ----------
@router.get("/admin/users")
def list_users(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    users = db.query(User).order_by(User.status, User.email).all()
    return {"users": [{"id": u.id, "email": u.email, "display_name": u.display_name, "phone": u.phone,
                       "status": u.status.value, "signed_in": u.last_login_at is not None,
                       "approval_emailed_at": u.approval_emailed_at.isoformat() if u.approval_emailed_at else None}
                      for u in users]}


class UserMgmtIn(BaseModel):
    status: str  # pending | approved | admin


@router.post("/admin/users/{user_id}")
def set_user_status(user_id: int, payload: UserMgmtIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    was_pending = target.status == UserStatus.pending
    try:
        target.status = UserStatus(payload.status)
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid status")
    db.commit()
    # Let people know when they're let in (pending -> member or organizer).
    # Changes between member and organizer send nothing.
    if was_pending and target.status != UserStatus.pending:
        ev = active_event(db)
        _notify_approved(target, ev.name if ev else "TregoCon")
        db.commit()
    return {"status": "ok", "user_id": user_id, "new_status": target.status.value}


RESEND_GAP_DAYS = 7  # don't email the same person again sooner than this


def _never_signed_in(db):
    """Members who were approved but have never logged in."""
    return db.query(User).filter(User.status == UserStatus.approved, User.last_login_at.is_(None)).all()


@router.post("/admin/resend-approval")
def resend_approval(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Email every member who has never signed in their approval email again
    (for people approved before approval emails were sent from the Users tab).
    Skips anyone emailed in the last week, so a second click can't spam them."""
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")
    cutoff = datetime.utcnow() - timedelta(days=RESEND_GAP_DAYS)
    targets = [u for u in _never_signed_in(db) if not u.approval_emailed_at or u.approval_emailed_at < cutoff]
    if not targets:
        return {"status": "ok", "sent": 0, "names": []}
    if comms.email.enabled:
        room = comms.quota.room("bulk")
        if room < len(targets):
            raise HTTPException(status_code=409, detail=(
                f"That's {len(targets)} emails, but only {room} can go out right now without using the "
                f"{comms.quota.reserve} kept for password resets and bookings. Try again tomorrow; nothing was sent."))
    ev = active_event(db)
    sent = [u.display_name for u in targets if _notify_approved(u, ev.name if ev else "TregoCon", kind="bulk")]
    db.commit()
    return {"status": "ok", "sent": len(sent), "names": sent, "email_enabled": comms.email.enabled}


# ---------- announcements ----------
class AnnounceIn(BaseModel):
    body: str
    discord: bool = False  # also post it to the group's Discord channel


@router.post("/announcements")
def post_announcement(payload: AnnounceIn, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    # Announcements speak for the organizers, so only admins post them.
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Only organizers can post announcements")
    if not (payload.body or "").strip():
        raise HTTPException(status_code=422, detail="Announcement is empty")
    ev = active_event(db)
    if not ev:
        raise HTTPException(status_code=404, detail="No active event")
    a = Announcement(event_id=ev.id, author_id=user.id, body=payload.body.strip())
    db.add(a)
    db.commit()
    posted = comms.post_discord(f"**{ev.name} announcement:** {a.body}") if payload.discord else False
    return {"status": "ok", "id": a.id, "discord": posted}


@router.get("/announcements")
def list_announcements(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    ev = active_event(db)
    if not ev:
        return {"announcements": []}
    items = db.query(Announcement).filter(Announcement.event_id == ev.id).order_by(Announcement.created_at.desc()).all()
    authors = {u.id: u for u in db.query(User).filter(User.id.in_({a.author_id for a in items if a.author_id})).all()}
    out = []
    for a in items:
        au = authors.get(a.author_id)
        out.append({"id": a.id, "body": a.body, "created_at": utc_iso(a.created_at),
                    "author": au.display_name if au else None,
                    "organizer": bool(au and au.status == UserStatus.admin)})
    return {"announcements": out}


# ---------- photo files (members only) ----------
def mount_static(app):
    """Serve /uploads/<file> to logged-in members only (was public static files)."""
    @app.get("/uploads/{fname}", include_in_schema=False)
    def uploads(fname: str, user: User = Depends(get_current_user)):
        # Older uploads kept their original extension; accept those too.
        if not re.fullmatch(r"[0-9a-f]{32}\.(jpg|jpeg|png|gif|webp)", fname):
            raise HTTPException(status_code=404, detail="Not found")
        path = os.path.join(UPLOAD_DIR, fname)
        if not os.path.isfile(path):
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400",
                                           "X-Content-Type-Options": "nosniff"})
