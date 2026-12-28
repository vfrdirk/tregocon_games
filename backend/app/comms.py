"""Notifications: email (Resend, or AWS SES as a fallback), Discord (channel
webhook) and ntfy push for the organizer's phone. There is no SMS.

The rest of the app calls comms.send_email / comms.post_discord / comms.push_admin.
A channel with no credentials is DISABLED and its messages are only logged, so
the app runs anywhere without accounts. Sending happens on a background thread
and never raises into a request: a mail outage can't break a booking.

Credentials are ALWAYS read from environment, never hardcoded.
"""
import json
import logging
import os
import threading
import time
import urllib.request

logger = logging.getLogger("tregocon.comms")

DEFAULT_FROM = "TregoCon <noreply@notify.tregocon.games>"


def _post_json(url, payload, headers=None, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "tregocon/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


class EmailProvider:
    _pace = threading.Lock()  # Resend allows ~10 requests/s; stay well under

    def __init__(self):
        self.resend_key = os.environ.get("RESEND_API_KEY", "").strip()
        self.ses = bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_SECRET_ACCESS_KEY"))
        self.name = "resend" if self.resend_key else ("ses" if self.ses else "disabled")
        self.enabled = self.name != "disabled"
        self.from_email = (os.environ.get("EMAIL_FROM") or os.environ.get("SES_FROM_EMAIL") or DEFAULT_FROM).strip()
        self._client = None

    def _send_resend(self, to, subject, body):
        _post_json("https://api.resend.com/emails",
                   {"from": self.from_email, "to": [to], "subject": subject, "text": body},
                   headers={"Authorization": f"Bearer {self.resend_key}"})

    def _send_ses(self, to, subject, body):
        if self._client is None:
            import boto3
            self._client = boto3.client(
                "ses",
                region_name=os.environ.get("AWS_REGION", os.environ.get("SES_REGION", "us-east-1")),
                aws_access_key_id=os.environ.get("AWS_ACCESS_KEY_ID"),
                aws_secret_access_key=os.environ.get("AWS_SECRET_ACCESS_KEY"),
            )
        self._client.send_email(
            Source=self.from_email,
            Destination={"ToAddresses": [to]},
            Message={"Subject": {"Data": subject, "Charset": "UTF-8"},
                     "Body": {"Text": {"Data": body, "Charset": "UTF-8"}}},
        )

    def send(self, to: str, subject: str, body: str) -> bool:
        if not to:
            return False
        if not self.enabled:
            logger.info("[email:disabled] to=%s subj=%s", to, subject)
            return False
        if self.name == "resend":
            with self._pace:
                self._send_resend(to, subject, body)
                time.sleep(0.25)
        else:
            self._send_ses(to, subject, body)
        logger.info("[email:%s] sent to=%s subj=%s", self.name, to, subject)
        return True


class DiscordProvider:
    def __init__(self, env_var="DISCORD_WEBHOOK_URL"):
        self.url = os.environ.get(env_var, "").strip()
        self.enabled = self.url.startswith("https://discord.com/api/webhooks/") or \
            self.url.startswith("https://discordapp.com/api/webhooks/")

    def send(self, content: str) -> bool:
        if not self.enabled:
            logger.info("[discord:disabled] %s", content[:80])
            return False
        # No pings: an announcement must never @everyone or mention roles/users.
        _post_json(self.url, {"content": content[:1900], "username": "TregoCon",
                              "allowed_mentions": {"parse": []}})
        return True


class NtfyProvider:
    """Push through TregoCon's own ntfy server (ntfy service in docker-compose.prod.yml).

    NTFY_BASE_URL  http://ntfy:80 inside the compose network
    NTFY_USER / NTFY_PASSWORD  the tregocon-app account, which may only publish to trego-*
    Off when the password is unset. Topics:
      trego-admin  organizers only: registrations, bookings, releases
      trego-games  anyone may subscribe (no account): game announcements
    Never send members' email or phone."""

    ADMIN_TOPIC = "trego-admin"
    GAMES_TOPIC = "trego-games"

    def __init__(self):
        self.base = os.environ.get("NTFY_BASE_URL", "http://ntfy:80").strip().rstrip("/")
        self.user = os.environ.get("NTFY_USER", "tregocon-app").strip()
        self.password = os.environ.get("NTFY_PASSWORD", "").strip()
        self.enabled = bool(self.base and self.password)

    def send(self, topic: str, title: str, body: str, priority: str = "default", tags: str = "",
             click: str = "") -> bool:
        if not self.enabled:
            logger.info("[ntfy:disabled] %s: %s", topic, title[:80])
            return False
        import base64
        auth = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        headers = {"Title": title.encode("ascii", "replace").decode(), "Priority": priority,
                   "Authorization": f"Basic {auth}", "User-Agent": "tregocon/1.0"}
        if tags:
            headers["Tags"] = tags
        if click:
            headers["Click"] = click
        req = urllib.request.Request(f"{self.base}/{topic}", data=body.encode(), method="POST", headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status < 300


class EmailQuota:
    """Keeps sends under the email plan's limits (Resend free: 100 a day, 3,000 a
    month). Every send is recorded in email_sends, so restarts don't forget.

    The last EMAIL_RESERVE of each day's allowance is kept for account emails
    (password resets, approvals, booking confirmations): bulk mail such as the
    "registration is open" blast can't use it. The organizer gets a push at 80%
    of the daily or monthly limit, and when a send is refused. Windows are
    rolling (last 24 hours, last 30 days), which is never looser than the
    provider's own reset times."""

    def __init__(self):
        self.day_limit = int(os.environ.get("EMAIL_DAILY_LIMIT", "100"))
        self.month_limit = int(os.environ.get("EMAIL_MONTHLY_LIMIT", "3000"))
        self.reserve = int(os.environ.get("EMAIL_RESERVE", "15"))
        self.lock = threading.Lock()
        self._last_refusal_push = None  # monotonic time of the last 'limit reached' push

    def _db(self):
        from .db import SessionLocal  # late import: comms is imported before the DB is up
        return SessionLocal()

    def usage(self, db=None) -> dict:
        from datetime import datetime, timedelta
        from .models import EmailSend
        own = db is None
        db = db or self._db()
        try:
            now = datetime.utcnow()
            day = db.query(EmailSend).filter(EmailSend.at > now - timedelta(hours=24)).count()
            month = db.query(EmailSend).filter(EmailSend.at > now - timedelta(days=30)).count()
        finally:
            if own:
                db.close()
        return {"day": day, "day_limit": self.day_limit, "month": month,
                "month_limit": self.month_limit, "reserve": self.reserve}

    def room(self, kind="account") -> int:
        """How many more emails of this kind may go out right now."""
        u = self.usage()
        keep = self.reserve if kind == "bulk" else 0
        return max(0, min(self.day_limit - keep - u["day"], self.month_limit - keep - u["month"]))

    def take(self, kind="account"):
        """Reserve one send. Returns (allowed, usage-after)."""
        from .models import EmailSend
        with self.lock:
            db = self._db()
            try:
                u = self.usage(db)
                keep = self.reserve if kind == "bulk" else 0
                if u["day"] >= self.day_limit - keep or u["month"] >= self.month_limit - keep:
                    return False, u
                db.add(EmailSend(kind=kind))
                db.commit()
                u["day"] += 1
                u["month"] += 1
                return True, u
            finally:
                db.close()


def _in_background(fn, *args):
    def run():
        try:
            fn(*args)
        except Exception as e:  # never let a provider error reach the caller
            logger.error("[comms] %s failed: %s", getattr(fn, "__qualname__", fn), e)
    threading.Thread(target=run, daemon=True).start()


class Comms:
    def __init__(self):
        self.email = EmailProvider()
        self.discord = DiscordProvider()
        self.cooks = DiscordProvider("DISCORD_COOKS_WEBHOOK_URL")  # meal headcounts channel
        self.ntfy = NtfyProvider()  # organizer's phone
        self.quota = EmailQuota()

    def send_email(self, to, subject, body, kind="account"):
        """Queue one email. kind="bulk" for mail to many people at once; it may
        not use the reserve kept for account emails. Returns True if queued."""
        if not to:
            return False
        if self.email.enabled:
            try:
                ok, u = self.quota.take(kind)
            except Exception as e:  # quota bookkeeping must never stop a password reset
                logger.error("[email] quota check failed (%s); sending anyway", e)
                ok, u = True, None
            if not ok:
                logger.warning("[email] quota reached (%s/%s today, %s/%s in 30 days): not sending %s to %s",
                               u["day"], u["day_limit"], u["month"], u["month_limit"], kind, to)
                now = time.monotonic()
                last = self.quota._last_refusal_push
                if last is None or now - last > 3600:
                    self.quota._last_refusal_push = now
                    self.push_admin("TregoCon: email limit reached",
                                    f"Emails are being held back: {u['day']} of {u['day_limit']} used in the "
                                    f"last 24 hours, {u['month']} of {u['month_limit']} in 30 days.",
                                    priority="high", tags="warning")
                return False
            if u:
                self._warn_near_limit(u)
        _in_background(self.email.send, to, subject, body)
        return self.email.enabled

    def _warn_near_limit(self, u):
        # Fire exactly when a count crosses 80%, so it can't repeat (even after a restart).
        if u["day"] == int(u["day_limit"] * 0.8):
            self.push_admin("TregoCon: 80% of today's emails used",
                            f"{u['day']} of {u['day_limit']} emails sent in the last 24 hours. "
                            f"The last {u['reserve']} are kept for password resets and booking emails.",
                            tags="warning")
        if u["month"] == int(u["month_limit"] * 0.8):
            self.push_admin("TregoCon: 80% of this month's emails used",
                            f"{u['month']} of {u['month_limit']} emails sent in the last 30 days.",
                            tags="warning")

    def post_discord(self, content):
        _in_background(self.discord.send, content)
        return self.discord.enabled

    def push(self, topic, title, body, priority="default", tags="", click=""):
        _in_background(self.ntfy.send, topic, title, body, priority, tags, click)
        return self.ntfy.enabled

    def push_admin(self, title, body, priority="default", tags="", click=""):
        """Organizers' phones (trego-admin)."""
        return self.push(NtfyProvider.ADMIN_TOPIC, title, body, priority, tags, click)

    def push_games(self, title, body, priority="default", tags="game_die", click=""):
        """Everyone subscribed to game announcements (trego-games), e.g. a game seeking players."""
        return self.push(NtfyProvider.GAMES_TOPIC, title, body, priority, tags, click)

    def cooks_enabled(self):
        return self.cooks.enabled

    def post_cooks(self, content):
        _in_background(self.cooks.send, content)
        return self.cooks.enabled


# Singleton shared across the app.
comms = Comms()


# ---------- templates (plain-text; upgrade to HTML later) ----------
def tpl_welcome_pending(display_name: str) -> tuple:
    subj = "TregoCon — registration received"
    body = (
        f"Hi {display_name},\n\n"
        "Thanks for registering for TregoCon! Your account is pending admin approval. "
        "You'll get another email as soon as you're approved and registration opens.\n\n"
        "See you at the resort!\n— The TregoCon Crew"
    )
    return subj, body


def tpl_approved(display_name: str, event_name: str) -> tuple:
    subj = f"{event_name}: you're approved"
    body = (
        f"Hi {display_name},\n\n"
        f"Your TregoCon account is approved, so you can log in now:\n{public_url()}\n\n"
        "Once registration opens you can book your room, pick your meals and post games "
        "to the board.\n\n"
        "See you there!\n— The TregoCon Crew"
    )
    return subj, body


def tpl_event_open(event_name: str, url: str) -> tuple:
    subj = f"{event_name} — registration is OPEN!"
    body = (
        f"Hi,\n\n"
        f"{event_name} registration is now open. Reserve your room, choose your meals, "
        f"and start the game board:\n{url}\n\n"
        "— The TregoCon Crew"
    )
    return subj, body


def public_url():
    return (os.environ.get("PUBLIC_URL") or "https://play.tregocon.games").split(",")[0].strip().rstrip("/")


def _nights(nights):
    names = {"thu": "Thursday", "fri": "Friday", "sat": "Saturday"}
    return ", ".join(names.get(n, n) for n in nights) or "no nights"


def tpl_reset(display_name: str, token: str) -> tuple:
    subj = "TregoCon — reset your password"
    body = (
        f"Hi {display_name},\n\n"
        "Someone (hopefully you) asked to reset your TregoCon password. "
        "This link works for 1 hour:\n\n"
        f"{public_url()}/?reset={token}\n\n"
        "If you didn't ask, ignore this email and your password stays the same.\n"
        "— The TregoCon Crew"
    )
    return subj, body


def tpl_booking(display_name: str, event_name: str, what: str, room: str, nights: list,
                people: list, bunk_room: str, bunk_people: list, total_cents: int) -> tuple:
    subj = f"{event_name} — booking {what}"
    lines = [f"Hi {display_name},", "", f"Your {event_name} booking was {what}.", "",
             f"Room: {room}", f"Nights: {_nights(nights)}"]
    if people:
        lines.append("With you: " + ", ".join(people))
    if bunk_people:
        lines.append(f"In {bunk_room}: " + ", ".join(bunk_people))
    lines += [f"Lodging total: ${total_cents / 100:.2f}", "",
              f"See or change it any time at {public_url()}", "— The TregoCon Crew"]
    return subj, "\n".join(lines)


def tpl_waitlist_offer(display_name: str, event_name: str, room: str, lodge: str, until: str) -> tuple:
    subj = f"{event_name}: a room opened up in {lodge}"
    body = (
        f"Hi {display_name},\n\n"
        f"{room} in {lodge} just opened up, and you're next on the waitlist. "
        f"It's held for you until {until} (event time).\n\n"
        f"Book it, or say no thanks so it goes to the next person:\n{public_url()}\n\n"
        "If you already have a room somewhere else, you can move your booking there in one tap.\n"
        "— The TregoCon Crew"
    )
    return subj, body


def tpl_waitlist_ended(display_name: str, event_name: str, room: str, lodge: str) -> tuple:
    subj = f"{event_name}: your hold on {room} ended"
    body = (
        f"Hi {display_name},\n\n"
        f"The hold on {room} in {lodge} ran out, so it's gone to the next person and you're off the "
        f"{lodge} waitlist. You can join it again any time at {public_url()}.\n"
        "— The TregoCon Crew"
    )
    return subj, body


def tpl_released(display_name: str, event_name: str, room: str, by_admin: bool) -> tuple:
    subj = f"{event_name} — room released"
    who = "An organizer released" if by_admin else "You released"
    body = (
        f"Hi {display_name},\n\n"
        f"{who} your booking for {room}. Your meal sign-ups were cleared too.\n\n"
        f"If that's a mistake, book again at {public_url()} while rooms are open.\n"
        "— The TregoCon Crew"
    )
    return subj, body
