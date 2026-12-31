"""SQLAlchemy models for TregoCon (Event-scoped domain model, finalized).

Lodging: $50 per person per night. Nights = subset of {Thu, Fri, Sat}.
One reservation per user per event; no mid-event switching.
Rooms are either "private" (booked whole by one household: a person or couple,
plus kids up to the number of beds) or "bunk" (shared, booked by the spot; kids
any time, adults only once every private room is taken).
Meals: 5 fixed services, headcount-first, price default $0 (admin-config).
"""
from datetime import date, datetime
from enum import Enum
import enum

from sqlalchemy import (
    Column, Integer, String, Boolean, DateTime, Date, ForeignKey,
    Table, UniqueConstraint, Index, Enum as SAEnum,
)
from sqlalchemy.orm import relationship, declarative_base

Base = declarative_base()


class UserStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    admin = "admin"


class CommitmentStatus(str, enum.Enum):
    committed = "committed"
    maybe = "maybe"


class PaymentStatus(str, enum.Enum):
    unpaid = "unpaid"
    paid_cash = "paid_cash"
    paid_venmo = "paid_venmo"
    paid_other = "paid_other"


class TimeBox(str, enum.Enum):
    now = "now"
    after_breakfast = "after_breakfast"
    noon = "noon"
    evening = "evening"
    specific_time = "specific_time"


class GameStatus(str, enum.Enum):
    open = "open"
    full = "full"
    playing = "playing"  # currently being played (Now Playing)
    played = "played"
    cancelled = "cancelled"


class SignupInterest(str, enum.Enum):
    in_ = "in"
    maybe = "maybe"


class BedConfig(str, enum.Enum):
    single = "single"            # legacy: one queen bed
    double = "double"            # legacy: two beds
    queen = "queen"              # one queen bed
    double_twin = "double_twin"  # one double + one twin
    bunk = "bunk"                # bunk / dorm room
    pullout = "pullout"          # pull-out couch


class RoomKind(str, enum.Enum):
    private = "private"  # whole room to one household
    bunk = "bunk"        # shared overflow, booked by the spot


# The 5 standard meal services for the Thu PM -> Sun AM event. Organizers can
# add extras (a Bloody Mary bar, say) in Admin; those set MealOption.after_service.
MEAL_SERVICES = [
    "thu_dinner",
    "fri_breakfast",
    "fri_dinner",
    "sat_breakfast",
    "sat_dinner",
]


class Event(Base):
    __tablename__ = "events"
    id = Column(Integer, primary_key=True)
    year = Column(Integer, nullable=False, unique=True)
    name = Column(String, nullable=False, default="TregoCon")
    resort_name = Column(String, default="Edgewood Resort")
    # Registration window (write-gating happens at request time, no cron).
    registration_opens_at = Column(DateTime, nullable=True)
    registration_closes_at = Column(DateTime, nullable=True)
    # Actual event dates (Thu afternoon -> Sun morning). Displayed to attendees.
    event_start = Column(DateTime, nullable=True)
    event_end = Column(DateTime, nullable=True)
    # Meal pricing (tentative; default $0 — headcount-first).
    meal_price_per_service = Column(Integer, default=0)  # cents
    lodging_rate_per_night = Column(Integer, default=5000)  # cents ($50)
    # How to pay (shown on each member's booking), e.g. "Venmo @tregocon or cash at check-in"
    payment_instructions = Column(String, nullable=True)
    payment_due = Column(DateTime, nullable=True)
    # Last day the cooks' headcount was auto-posted to Discord (YYYY-MM-DD, event time zone)
    last_headcount_post = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    lodges = relationship("Lodge", back_populates="event", cascade="all, delete-orphan")
    rooms = relationship("Room", back_populates="event", cascade="all, delete-orphan")
    meal_options = relationship("MealOption", back_populates="event", cascade="all, delete-orphan")
    reservations = relationship("Reservation", back_populates="event", cascade="all, delete-orphan")
    game_sessions = relationship("GameSession", back_populates="event", cascade="all, delete-orphan")


class Lodge(Base):
    __tablename__ = "lodges"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    name = Column(String, nullable=False)
    description = Column(String)
    photo_url = Column(String)
    event = relationship("Event", back_populates="lodges")
    rooms = relationship("Room", back_populates="lodge", cascade="all, delete-orphan")


class Room(Base):
    __tablename__ = "rooms"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    lodge_id = Column(Integer, ForeignKey("lodges.id"), nullable=False)
    label = Column(String, nullable=False)
    floor = Column(String, default="main")  # upstairs | main | down
    capacity = Column(Integer, nullable=False, default=2)  # people the beds hold
    bed_config = Column(SAEnum(BedConfig), default=BedConfig.double)
    kind = Column(String, nullable=False, default="private", server_default="private")  # RoomKind
    notes = Column(String)
    event = relationship("Event", back_populates="rooms")
    lodge = relationship("Lodge", back_populates="rooms")
    reservations = relationship("Reservation", back_populates="room", foreign_keys="Reservation.room_id")


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False, unique=True)
    display_name = Column(String, nullable=False)
    password_hash = Column(String, nullable=False)
    status = Column(SAEnum(UserStatus), default=UserStatus.pending)
    # Optional contact number, shown only to the user and organizers
    # (roster / emergencies). The site never texts it.
    phone = Column(String, nullable=True)
    sms_opt_in = Column(Boolean, default=False)  # unused since SMS was dropped; kept so old DBs load
    reset_token = Column(String)
    reset_token_expires = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_login_at = Column(DateTime, nullable=True)        # null = never signed in
    approval_emailed_at = Column(DateTime, nullable=True)  # last "you're approved" email


class Reservation(Base):
    __tablename__ = "reservations"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    room_id = Column(Integer, ForeignKey("rooms.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # Nights as a bitmask over [Thu, Fri, Sat] (bits 0,1,2).
    nights_bitmask = Column(Integer, nullable=False, default=0)
    commitment_status = Column(SAEnum(CommitmentStatus), default=CommitmentStatus.committed)
    payment_status = Column(SAEnum(PaymentStatus), default=PaymentStatus.unpaid)
    # Named companions (spouse/child) added at reservation time — billed same as a person.
    # Stored as JSON array of strings (names). Max length constrained by room capacity.
    companions = Column(String, default="[]")
    # Kids (companions) sleeping in a bunk room instead of the reserved room.
    bunk_room_id = Column(Integer, ForeignKey("rooms.id"), nullable=True)
    bunk_companions = Column(String, default="[]", server_default="[]")
    # For the cooks: allergies or diet needs for anyone in the group. Shown to
    # organizers and in the cooks' headcount post with the booker's name.
    dietary_notes = Column(String, nullable=True)
    # When they expect to get there, e.g. "Thu around 7pm" (free text).
    arrival = Column(String, nullable=True)
    event = relationship("Event", back_populates="reservations")
    room = relationship("Room", back_populates="reservations", foreign_keys=[room_id])
    bunk_room = relationship("Room", foreign_keys=[bunk_room_id])
    user = relationship("User")
    __table_args__ = (UniqueConstraint("event_id", "user_id", name="uq_event_user"),)


class MealOption(Base):
    __tablename__ = "meal_options"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    service = Column(String, nullable=False)  # one of MEAL_SERVICES, or a slug for an extra
    # Extras only: the standard meal this one is listed right after. Null = standard meal.
    after_service = Column(String, nullable=True)
    # 21+ only: each person has to be confirmed as 21 or older when they're signed up
    adults_only = Column(Boolean, default=False, server_default="false", nullable=False)
    label = Column(String, nullable=True)  # editable display name (e.g. "Thursday Potluck")
    price = Column(Integer, default=0)  # cents
    # What's being served, or a link to the recipe. Members see it; links are clickable.
    description = Column(String, nullable=True)
    # Who's hosting: JSON list of {user_id, companion}. companion names someone in
    # that member's booking; null means the member themselves.
    hosts = Column(String, default="[]", server_default="[]", nullable=False)
    volunteers = Column(String, default="[]")  # unused since description + hosts; kept so old DBs load
    event = relationship("Event", back_populates="meal_options")
    rsvps = relationship("MealRSVP", back_populates="meal_option", cascade="all, delete-orphan")


class MealRSVP(Base):
    __tablename__ = "meal_rsvps"
    id = Column(Integer, primary_key=True)
    meal_option_id = Column(Integer, ForeignKey("meal_options.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # False when only the member's companions (e.g. kids) eat this meal, not the member.
    include_self = Column(Boolean, default=True, server_default="true", nullable=False)
    # Named companions (spouse/child) registered for the meal by the account holder.
    # Stored as JSON array of strings (names). Counted in headcount, billed to the account holder.
    companions = Column(String, default="[]")
    meal_option = relationship("MealOption", back_populates="rsvps")
    user = relationship("User")
    __table_args__ = (UniqueConstraint("meal_option_id", "user_id", name="uq_meal_user"),)


class GameSession(Base):
    __tablename__ = "game_sessions"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    proposed_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    title = Column(String, nullable=False)
    time_box = Column(SAEnum(TimeBox), default=TimeBox.now)
    when_text = Column(String, nullable=True)  # free-text timing, e.g. "ASAP", "after dinner", "8pm"
    scheduled_at = Column(DateTime, nullable=True)
    posted_at = Column(DateTime, default=datetime.utcnow)
    location_room_id = Column(Integer, ForeignKey("rooms.id"), nullable=True)
    description = Column(String, nullable=True)
    max_players = Column(Integer, nullable=True)  # optional cap; null = unlimited
    bgg_id = Column(Integer, nullable=True)  # set when picked from the BGG suggestions
    status = Column(SAEnum(GameStatus), default=GameStatus.open)
    event = relationship("Event", back_populates="game_sessions")
    signups = relationship("GameSignup", back_populates="game_session", cascade="all, delete-orphan")


class BggGame(Base):
    """A game from BoardGameGeek's list. Player counts are filled in when first needed."""
    __tablename__ = "bgg_games"
    id = Column(Integer, primary_key=True, autoincrement=False)  # BGG's own id
    name = Column(String, nullable=False)
    search = Column(String, nullable=False)  # bgg.normalize(name)
    year = Column(Integer, nullable=True)
    rank = Column(Integer, nullable=True)
    users_rated = Column(Integer, nullable=False, default=0)
    listed_at = Column(DateTime, nullable=False)
    min_players = Column(Integer, nullable=True)
    max_players = Column(Integer, nullable=True)
    best_with = Column(String, nullable=True)  # as BGG words it, e.g. "3" or "4–5"
    min_minutes = Column(Integer, nullable=True)
    max_minutes = Column(Integer, nullable=True)
    details_at = Column(DateTime, nullable=True)


class GameSignup(Base):
    __tablename__ = "game_signups"
    id = Column(Integer, primary_key=True)
    game_session_id = Column(Integer, ForeignKey("game_sessions.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    interest = Column(SAEnum(SignupInterest), default=SignupInterest.in_)
    game_session = relationship("GameSession", back_populates="signups")
    user = relationship("User")
    __table_args__ = (UniqueConstraint("game_session_id", "user_id", name="uq_game_user"),)


class Photo(Base):
    __tablename__ = "photos"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    url = Column(String, nullable=False)
    caption = Column(String)
    lodge_id = Column(Integer, ForeignKey("lodges.id"), nullable=True)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    # tagged attendees (user ids) and related games (game_session ids), stored as JSON
    attendee_ids = Column(String, default="[]")
    game_ids = Column(String, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow)


class Session(Base):
    __tablename__ = "sessions"
    id = Column(Integer, primary_key=True)
    token = Column(String, nullable=False, unique=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=True)
    user = relationship("User")


class Announcement(Base):
    __tablename__ = "announcements"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    body = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class RateHit(Base):
    """One counted attempt for a rate limiter (security.RateLimiter). Kept in
    the database so a deploy or restart doesn't reset the limits. `key` is a
    SHA-256 of the IP, email or user id, never the value itself."""
    __tablename__ = "rate_hits"
    id = Column(Integer, primary_key=True)
    bucket = Column(String(40), nullable=False)
    key = Column(String(64), nullable=False)
    at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    __table_args__ = (Index("ix_rate_hits_bucket_key_at", "bucket", "key", "at"),)


class EmailSend(Base):
    """One email handed to the provider, for the daily/monthly quota guard.
    No recipient is stored."""
    __tablename__ = "email_sends"
    id = Column(Integer, primary_key=True)
    at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    kind = Column(String(20), nullable=False, default="account")


class WaitlistEntry(Base):
    """A member waiting for a private room in one lodge. When a room there
    frees up it is offered to the first person waiting and held for them
    (room_id + offer_expires_at) before anyone else can book it.
    status: waiting | offered | booked | passed (declined or let the hold run out) | left"""
    __tablename__ = "waitlist"
    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    lodge_id = Column(Integer, ForeignKey("lodges.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    status = Column(String(12), nullable=False, default="waiting")
    joined_at = Column(DateTime, nullable=False, default=datetime.utcnow)  # place in line
    room_id = Column(Integer, ForeignKey("rooms.id"), nullable=True)        # room being held for them
    offered_at = Column(DateTime, nullable=True)
    offer_expires_at = Column(DateTime, nullable=True)                     # UTC
    user = relationship("User")
    lodge = relationship("Lodge")
    room = relationship("Room")
    __table_args__ = (UniqueConstraint("event_id", "lodge_id", "user_id", name="uq_waitlist_lodge_user"),)
