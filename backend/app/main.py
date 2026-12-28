from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from .db import get_db, init_db, engine
from .models import Event, MealOption
from . import auth
from . import lodging
from . import waitlist
from . import events
from . import meals
from . import games
from . import bgg
from . import config

import os

# API docs list every endpoint (admin ones too): on for local dev, off in prod.
_docs = os.environ.get("ENABLE_API_DOCS", "true").lower() == "true"
app = FastAPI(title="TregoCon API", version="0.8.0",
              docs_url="/docs" if _docs else None, redoc_url=None,
              openapi_url="/openapi.json" if _docs else None)

# The SPA is served from the same origin, so CORS only matters for other
# sites: allow just the site itself (PUBLIC_URL), never "*" with credentials.
_origins = [o.strip().rstrip("/") for o in os.environ.get("PUBLIC_URL", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

app.include_router(auth.router)
app.include_router(lodging.router)
app.include_router(lodging.admin_router)
app.include_router(waitlist.router)
app.include_router(waitlist.admin_router)
app.include_router(events.router)
app.include_router(events.admin_router)
app.include_router(meals.router)
app.include_router(meals.admin_router)
app.include_router(games.router)
app.include_router(bgg.router)
app.include_router(bgg.admin_router)
app.include_router(config.router)
config.mount_static(app)


@app.on_event("startup")
def on_startup():
    init_db()
    from .db import SessionLocal
    meals.start_headcount_scheduler(SessionLocal)
    waitlist.start_waitlist_scheduler(SessionLocal)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "tregocon-api", "version": "0.3.0"}


@app.get("/api/db/health")
def db_health(db: Session = Depends(get_db)):
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
        return {"status": "ok", "db": "reachable"}
    except Exception as e:
        return {"status": "error", "db": str(e)}


@app.get("/api/event/current")
def current_event(db: Session = Depends(get_db)):
    ev = db.query(Event).order_by(Event.year.desc()).first()
    if not ev:
        return {"event": None, "message": "No event seeded yet. Run: python -m app.seed --year 2027"}
    meals = db.query(MealOption).filter(MealOption.event_id == ev.id).all()
    return {
        "event": {
            "id": ev.id,
            "year": ev.year,
            "name": ev.name,
            "lodging_rate_per_night_cents": ev.lodging_rate_per_night,
            "meal_price_per_service_cents": ev.meal_price_per_service,
            "registration_opens_at": ev.registration_opens_at.isoformat() if ev.registration_opens_at else None,
        },
        "meal_options": [{"id": m.id, "service": m.service, "price_cents": m.price} for m in meals],
    }
