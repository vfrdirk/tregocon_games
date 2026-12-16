"""Notifications: email (Resend, or AWS SES as a fallback), SMS (Twilio) and
Discord (channel webhook).

The rest of the app calls comms.send_email / comms.send_sms / comms.post_discord.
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
    def __init__(self):
        self.url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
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


class SmsProvider:
    def __init__(self):
        self.name = "twilio"
        self.enabled = bool(os.environ.get("TWILIO_ACCOUNT_SID") and os.environ.get("TWILIO_AUTH_TOKEN"))
        self._client = None

    def _get_client(self):
        if self._client is None:
            from twilio.rest import Client
            self._client = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
        return self._client

    def send(self, to: str, body: str) -> bool:
        if not self.enabled:
            logger.info("[sms:disabled] to=%s body=%s", to, body[:80])
            return False
        from_number = _normalize_phone(os.environ.get("TWILIO_FROM_NUMBER"))
        if not from_number:
            logger.error("[sms] TWILIO_FROM_NUMBER not set; cannot send")
            return False
        to_number = _normalize_phone(to)
        if not to_number:
            logger.error("[sms] invalid destination number: %r", to)
            return False
        self._get_client().messages.create(to=to_number, from_=from_number, body=body)
        return True


def _normalize_phone(num: str) -> str:
    """Coerce to E.164. Accepts +, 1-prefix, or bare 10-digit US numbers."""
    if not num:
        return ""
    s = num.strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if s.startswith("+"):
        return s
    if s.startswith("1") and len(s) == 11:
        return "+" + s
    if len(s) == 10:
        return "+1" + s
    return "+" + s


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
        self.sms = SmsProvider()
        self.discord = DiscordProvider()

    def send_email(self, to, subject, body):
        _in_background(self.email.send, to, subject, body)
        return self.email.enabled

    def send_sms(self, to, body):
        _in_background(self.sms.send, to, body)
        return self.sms.enabled

    def post_discord(self, content):
        _in_background(self.discord.send, content)
        return self.discord.enabled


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
    subj = f"{event_name} — you're approved!"
    body = (
        f"Hi {display_name},\n\n"
        f"Your TregoCon registration is approved. When registration opens, log in and "
        f"reserve your lodging, pick your meals, and post games to the On-Deck board.\n\n"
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
