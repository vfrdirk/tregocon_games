"""BoardGameGeek lookups for the game board: title suggestions and player counts.

Suggestions come from our own bgg_games table, so typing never calls BGG. An
organizer fills that table by uploading BGG's game list (Admin > games); BGG
only lets signed-in people download it, so the site can't fetch it itself.
Player counts come from BGG's API the first time someone picks a game, and are
kept for DETAILS_DAYS. If BGG is down, or the key or list is missing, posting a
game still works by typing.
"""
import csv
import io
import logging
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import case, func, text
from sqlalchemy.orm import Session as DBSession

from .auth import get_current_user
from .db import get_db
from .models import BggGame, User, UserStatus
from .security import BGG_DETAILS_PER_USER
from .timeutil import utc_iso

log = logging.getLogger("tregocon.bgg")
router = APIRouter(prefix="/api/bgg", tags=["bgg"])
admin_router = APIRouter(prefix="/api/admin/bgg", tags=["bgg"])

DETAILS_DAYS = 90
MAX_UPLOAD = 20 * 1024 * 1024  # Caddy's own limit
MAX_CSV = 60 * 1024 * 1024     # unzipped
MIN_GAMES = 1000               # anything smaller isn't the real list
COLUMNS = {"id", "name", "yearpublished", "rank", "usersrated", "is_expansion"}


def normalize(s: str) -> str:
    """Lowercase, no accents or punctuation: "Brass: Birmingham" -> "brass birmingham"."""
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"['\u2019]", "", s)
    return " ".join(re.sub(r"[\W_]+", " ", s).split())


# ---------- suggestions ----------
@router.get("/search")
def search(q: str = "", user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    """Games whose name has a word starting with each word typed, best known first."""
    term = normalize(q[:100])
    if len(term) < 2:
        return {"games": []}
    # term holds only letters, digits and spaces, so it has no LIKE wildcards.
    padded = func.concat(" ", BggGame.search)
    query = db.query(BggGame)
    for w in term.split()[:8]:
        query = query.filter(padded.like(f"% {w}%"))
    boost = case((BggGame.search == term, 20), (BggGame.search.like(f"{term}%"), 3), else_=1)
    rows = query.order_by((boost * (BggGame.users_rated + 1)).desc(), BggGame.id).limit(8).all()
    return {"games": [{"id": g.id, "name": g.name, "year": g.year} for g in rows]}


# ---------- details ----------
def _fetch(bgg_id: int):
    """Ask BGG about one game. Returns None when it can't answer right now."""
    token = os.environ.get("BGG_API_TOKEN", "").strip()
    if not token:
        return None
    req = urllib.request.Request(
        f"https://boardgamegeek.com/xmlapi2/thing?id={int(bgg_id)}&stats=1",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "TregoCon/1.0 (play.tregocon.games)"})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=6) as r:
                if r.status == 200:
                    return parse_details(r.read(5_000_000))
        except urllib.error.HTTPError as e:
            log.warning("BGG answered %s for game %s", e.code, bgg_id)
            return None
        except (OSError, ElementTree.ParseError) as e:
            log.warning("BGG lookup for game %s failed: %s", bgg_id, type(e).__name__)
            return None
        if attempt == 0:
            time.sleep(1.5)  # 202: BGG is still preparing the answer
    return None


def parse_details(xml: bytes):
    item = ElementTree.fromstring(xml).find("item")
    if item is None:
        return None

    def num(tag):
        e = item.find(tag)
        try:
            return int(e.get("value")) or None  # BGG uses 0 for "unknown"
        except (AttributeError, TypeError, ValueError):
            return None

    best = next((r.get("value", "") for p in item.findall("poll-summary")
                 if p.get("name") == "suggested_numplayers"
                 for r in p.findall("result") if r.get("name") == "bestwith"), "")
    m = re.fullmatch(r"Best with (.{1,40}?) players?", best.strip())
    lo, hi = num("minplayers"), num("maxplayers")
    if lo and hi and hi < lo:
        hi = None
    return {"min_players": lo, "max_players": hi, "best_with": m.group(1) if m else None,
            "min_minutes": num("minplaytime"), "max_minutes": num("maxplaytime")}


@router.get("/games/{bgg_id}")
def details(bgg_id: int, user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    g = db.get(BggGame, bgg_id)
    if not g:
        raise HTTPException(status_code=404, detail="Game not found")
    if not g.details_at or g.details_at < datetime.utcnow() - timedelta(days=DETAILS_DAYS):
        BGG_DETAILS_PER_USER.check(str(user.id), "That's a lot of lookups at once. Try again in a few minutes.")
        db.rollback()  # don't hold a transaction open while waiting on BGG
        found = _fetch(bgg_id)
        g = db.get(BggGame, bgg_id)
        if not g:
            raise HTTPException(status_code=404, detail="Game not found")
        if found:
            for k, v in found.items():
                setattr(g, k, v)
            g.details_at = datetime.utcnow()
            db.commit()
    return {"id": g.id, "name": g.name, "known": bool(g.details_at),
            "min_players": g.min_players, "max_players": g.max_players, "best_with": g.best_with,
            "min_minutes": g.min_minutes, "max_minutes": g.max_minutes}


# ---------- the game list (organizers) ----------
def _csv_text(raw: bytes) -> str:
    """The CSV itself, whether it was uploaded as is or in BGG's zip."""
    if raw[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".csv")]
                if len(names) != 1:
                    raise HTTPException(status_code=422, detail="That zip should have one CSV file in it")
                with z.open(names[0]) as f:
                    raw = f.read(MAX_CSV + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise HTTPException(status_code=422, detail="That zip file can't be opened")
    if len(raw) > MAX_CSV:
        raise HTTPException(status_code=413, detail="That file is too large to be the game list")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="That isn't BGG's game list (boardgames_ranks.csv)")


def parse_list(text_: str):
    """{id: (name, search, year, rank, users_rated)} for every base game in the file."""
    reader = csv.DictReader(io.StringIO(text_, newline=""))
    if not COLUMNS <= set(reader.fieldnames or []):
        raise HTTPException(status_code=422, detail="That isn't BGG's game list (boardgames_ranks.csv)")

    def num(v, lo=-10000):
        try:
            n = int(v)
            return n if lo <= n <= 2_000_000_000 else 0
        except (TypeError, ValueError):
            return 0

    games = {}
    try:
        for r in reader:
            gid, name = num(r["id"], 1), (r["name"] or "").replace("\x00", "").strip()[:300]
            key = normalize(name)
            if gid and key and r["is_expansion"] != "1":
                games[gid] = (name, key, num(r["yearpublished"]) or None, num(r["rank"], 0) or None, num(r["usersrated"], 0))
    except csv.Error:
        raise HTTPException(status_code=422, detail="That file is damaged. Try downloading it again.")
    if len(games) < MIN_GAMES:
        raise HTTPException(status_code=422, detail="That file has too few games to be BGG's full list")
    return games


def store_list(db: DBSession, games: dict) -> None:
    """Add new games and refresh known ones, all or nothing. Saved player counts are kept."""
    buf = io.StringIO()
    w = csv.writer(buf)
    for gid, row in games.items():
        w.writerow((gid, *("" if v is None else v for v in row)))
    buf.seek(0)
    db.execute(text("CREATE TEMP TABLE bgg_in (id int, name varchar, search varchar, year int, rank int, "
                    "users_rated int) ON COMMIT DROP"))
    with db.connection().connection.cursor() as cur:
        cur.copy_expert("COPY bgg_in FROM STDIN WITH (FORMAT csv)", buf)
    db.execute(text(
        "INSERT INTO bgg_games (id, name, search, year, rank, users_rated, listed_at) "
        "SELECT id, name, search, year, rank, users_rated, :now FROM bgg_in ORDER BY id "
        "ON CONFLICT (id) DO UPDATE SET name = excluded.name, search = excluded.search, year = excluded.year, "
        "rank = excluded.rank, users_rated = excluded.users_rated, listed_at = excluded.listed_at"),
        {"now": datetime.utcnow()})
    db.commit()


def _status(db):
    count, updated = db.query(func.count(BggGame.id), func.max(BggGame.listed_at)).one()
    return {"games": count, "updated_at": utc_iso(updated) if updated else None,
            "with_details": db.query(func.count(BggGame.id)).filter(BggGame.details_at.isnot(None)).scalar(),
            "key_set": bool(os.environ.get("BGG_API_TOKEN", "").strip())}


def _admin(user):
    if user.status != UserStatus.admin:
        raise HTTPException(status_code=403, detail="Admin only")


@admin_router.get("/list")
def list_status(user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    _admin(user)
    return _status(db)


@admin_router.post("/list")
def upload_list(file: UploadFile = File(...), user: User = Depends(get_current_user), db: DBSession = Depends(get_db)):
    _admin(user)
    raw = file.file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(status_code=413, detail="That file is too large (20 MB max). Upload BGG's zip instead of the CSV.")
    store_list(db, parse_list(_csv_text(raw)))
    return _status(db)
