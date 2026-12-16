"""Seed CLI: create a new Event from a template (the yearly "blank slate" mechanism).

Usage:
    python -m app.seed --year 2027 --name "TregoCon 2027" --open 2027-01-15
"""
import argparse
from datetime import datetime

from .db import SessionLocal, init_db
from .models import Event, Lodge, Room, MealOption, MEAL_SERVICES


# Edgewood Resort layout: three lodges, from the resort's official listings.
#
# kind "private": booked whole by one household (a person or a couple), plus
#   their kids up to the number of beds. capacity = people the beds hold.
#     queen        -> 2 (a couple, or one person)
#     double_twin  -> 3 (a couple + 1 kid, or a parent + 2 kids)
# kind "bunk": shared overflow, booked by the spot. Kids can take a spot any
#   time; adults only once every private room is taken. Capacity counts a
#   double bunk as 2.
#
# Floors marked "(floor to confirm)" in notes aren't stated in the listing;
# fix them in Admin > rooms without a redeploy.
DT_NOTE = "1 double + 1 twin. Fits a couple + 1 kid, or a parent + 2 kids."
Q_NOTE = "Private room, 1 queen bed."

TEMPLATE_LODGES = [
    {
        "name": "Black Bear Reunion Lodge",
        "description": "Where the games happen. 8 private queen rooms, 4 double + twin rooms, "
                       "and a dorm with 3 bunk beds (twin top, double bottom).",
        "floors": {
            "upstairs": [
                {"label": "Upstairs 1", "capacity": 3, "bed_config": "double_twin", "notes": DT_NOTE},
                {"label": "Upstairs 2", "capacity": 3, "bed_config": "double_twin", "notes": DT_NOTE},
                {"label": "Upstairs 3", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Upstairs 4", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Upstairs 5", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Upstairs 6", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
            ],
            "main": [
                {"label": "Main 1", "capacity": 3, "bed_config": "double_twin", "notes": DT_NOTE},
                {"label": "Main 2", "capacity": 3, "bed_config": "double_twin", "notes": DT_NOTE},
            ],
            "down": [
                {"label": "Down 1", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Down 2", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Down 3", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Down 4", "capacity": 2, "bed_config": "queen", "notes": Q_NOTE},
                {"label": "Bear Dorm", "capacity": 9, "bed_config": "bunk", "kind": "bunk",
                 "notes": "3 bunk beds: twin on top, double on the bottom. (floor to confirm)"},
            ],
        },
    },
    {
        "name": "Home Away From Home",
        "description": "Second-largest cabin, with Long Lake views. Living areas on both floors.",
        "floors": {
            "main": [
                {"label": "Master Suite", "capacity": 2, "bed_config": "queen",
                 "notes": "Private room, 1 queen bed, garden tub and exercise bike."},
            ],
            "upstairs": [
                {"label": "Upstairs Queen 1", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, half bath."},
                {"label": "Upstairs Queen 2", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, half bath."},
                {"label": "Upstairs Queen 3", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, half bath."},
                {"label": "Upstairs Queen 4", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, half bath."},
                {"label": "Home Away Bunk Room", "capacity": 7, "bed_config": "bunk", "kind": "bunk",
                 "notes": "Bunk room / game and TV area. 2 doubles + 3 twins. (floor to confirm)"},
            ],
        },
    },
    {
        "name": "Loon's Call Cabin",
        "description": "Sleeps 11. Sinks in each bedroom and a bathroom on each floor.",
        "floors": {
            "main": [
                {"label": "Loon Queen 1", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, sink. (floor to confirm)"},
                {"label": "Loon Queen 2", "capacity": 2, "bed_config": "queen", "notes": "Private room, 1 queen bed, sink. (floor to confirm)"},
                {"label": "Loon Pull-out", "capacity": 2, "bed_config": "pullout", "kind": "bunk",
                 "notes": "Pull-out couch in a common area."},
            ],
            "down": [
                {"label": "Loon Bunk Room", "capacity": 5, "bed_config": "bunk", "kind": "bunk",
                 "notes": "Dorm bunk room. Listing has 1 queen, 1 double, 1 twin outside the private rooms; "
                          "where the queen is is unconfirmed. (floor to confirm)"},
            ],
        },
    },
]


def build_rooms(db, ev, lodge, rooms_by_floor):
    n = 0
    for floor, rooms in rooms_by_floor.items():
        for rt in rooms:
            db.add(Room(
                event_id=ev.id, lodge_id=lodge.id, floor=floor,
                label=rt["label"], capacity=rt["capacity"],
                bed_config=rt["bed_config"], kind=rt.get("kind", "private"),
                notes=rt.get("notes"),
            ))
            n += 1
    return n


def build_lodges(db, ev):
    """Create every template lodge + room for an event. Returns room count."""
    n = 0
    for lt in TEMPLATE_LODGES:
        lodge = Lodge(event_id=ev.id, name=lt["name"], description=lt.get("description"))
        db.add(lodge)
        db.flush()
        n += build_rooms(db, ev, lodge, lt["floors"])
    return n


def seed_event(year: int, name: str, opens_at: str = None, lodge_rate_cents: int = 5000):
    init_db()
    db = SessionLocal()
    try:
        existing = db.query(Event).filter(Event.year == year).first()
        if existing:
            print(f"Event {year} already exists (id={existing.id}). Aborting.")
            return existing

        ev = Event(
            year=year,
            name=name,
            lodging_rate_per_night=5000,
            meal_price_per_service=0,
        )
        if opens_at:
            ev.registration_opens_at = datetime.fromisoformat(opens_at)
        db.add(ev)
        db.flush()

        room_count = build_lodges(db, ev)

        for svc in MEAL_SERVICES:
            db.add(MealOption(event_id=ev.id, service=svc, price=0))

        db.commit()
        print(f"Seeded Event {year} (id={ev.id}) with {len(TEMPLATE_LODGES)} lodges, "
              f"{room_count} rooms, {len(MEAL_SERVICES)} meal options.")
        return ev
    finally:
        db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--name", type=str, default=None)
    p.add_argument("--open", type=str, default=None, help="ISO open datetime e.g. 2027-01-15")
    args = p.parse_args()
    seed_event(args.year, args.name or f"TregoCon {args.year}", opens_at=args.open)
