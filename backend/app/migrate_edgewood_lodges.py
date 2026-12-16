"""Bring the active event's lodging up to the three-lodge Edgewood layout
(Black Bear Reunion Lodge, Home Away From Home, Loon's Call Cabin) WITHOUT
touching existing reservations.

- Renames the single "Main Cabin" lodge to Black Bear Reunion Lodge and updates
  its rooms in place by label (same room ids, so bookings stay put).
- Adds any template rooms/lodges that don't exist yet.
- Never deletes a room or a reservation; rooms not in the template are listed.

Dry run by default. Inside the backend container:
    python -m app.migrate_edgewood_lodges            # show the plan
    python -m app.migrate_edgewood_lodges --apply    # do it
"""
import argparse

from app.db import SessionLocal, init_db
from app.models import Event, Lodge, Room, Reservation, BedConfig
from app.seed import TEMPLATE_LODGES

OLD_NAMES = {"Black Bear Reunion Lodge": ["Main Cabin"]}


def main(apply: bool):
    init_db()  # also applies the idempotent schema upgrades
    db = SessionLocal()
    try:
        ev = db.query(Event).order_by(Event.year.desc()).first()
        if not ev:
            print("No event; nothing to do. Seed one with python -m app.seed.")
            return
        print(f"Event: {ev.name} (id={ev.id})  {'APPLYING' if apply else 'DRY RUN'}")
        before = db.query(Reservation).filter(Reservation.event_id == ev.id).count()
        lodges = db.query(Lodge).filter(Lodge.event_id == ev.id).all()
        changes = 0
        for lt in TEMPLATE_LODGES:
            names = [lt["name"]] + OLD_NAMES.get(lt["name"], [])
            lodge = next((lg for lg in lodges if lg.name in names), None)
            if lodge is None:
                print(f"+ lodge {lt['name']}")
                lodge = Lodge(event_id=ev.id, name=lt["name"], description=lt.get("description"))
                db.add(lodge); db.flush(); lodges.append(lodge); changes += 1
            elif lodge.name != lt["name"] or lodge.description != lt.get("description"):
                print(f"~ lodge {lodge.name!r} -> {lt['name']!r} (+ description)")
                lodge.name, lodge.description = lt["name"], lt.get("description"); changes += 1
            existing = {r.label: r for r in db.query(Room).filter(Room.lodge_id == lodge.id).all()}
            wanted = set()
            for floor, rooms in lt["floors"].items():
                for rt in rooms:
                    wanted.add(rt["label"])
                    want = dict(floor=floor, capacity=rt["capacity"], bed_config=BedConfig(rt["bed_config"]),
                                kind=rt.get("kind", "private"), notes=rt.get("notes"))
                    r = existing.get(rt["label"])
                    if r is None:
                        print(f"  + {rt['label']:<20} {want['kind']:<7} {rt['bed_config']:<11} sleeps {rt['capacity']}")
                        db.add(Room(event_id=ev.id, lodge_id=lodge.id, label=rt["label"], **want)); changes += 1
                        continue
                    diff = {k: v for k, v in want.items() if getattr(r, k) != v}
                    if diff:
                        booked = db.query(Reservation).filter(Reservation.room_id == r.id).count()
                        shown = {k: (v.value if hasattr(v, "value") else v) for k, v in diff.items() if k != "notes"}
                        print(f"  ~ {rt['label']:<20} {shown}{' +notes' if 'notes' in diff else ''}"
                              f"{f'  [{booked} booking(s) kept]' if booked else ''}")
                        for k, v in diff.items():
                            setattr(r, k, v)
                        changes += 1
            for label in sorted(set(existing) - wanted):
                print(f"  ! {label}: not in the template, left as is")
        after = db.query(Reservation).filter(Reservation.event_id == ev.id).count()
        assert before == after, "reservation count changed"
        print(f"{changes} change(s); reservations untouched: {after}")
        if apply:
            db.commit(); print("Committed.")
        else:
            db.rollback(); print("Dry run only; re-run with --apply.")
    finally:
        db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--apply", action="store_true")
    main(p.parse_args().apply)
