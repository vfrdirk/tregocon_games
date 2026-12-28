"""Small security helpers: client IP behind Caddy and a rate limiter.

Rate-limit hits are stored in Postgres (rate_hits), so a deploy or restart
doesn't hand an attacker a fresh allowance. Keys are hashed before storage.
If the database can't be reached, the limiter falls back to memory for that
call rather than failing the request. Caddy appends the real client to
X-Forwarded-For; the API port isn't published to the internet, so the header
can be trusted.
"""
import hashlib
import logging
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

from fastapi import HTTPException, Request

logger = logging.getLogger("tregocon.security")


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()  # the hop Caddy added
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Allow `limit` hits per `window` seconds per key, within one named bucket."""

    def __init__(self, bucket: str, limit: int, window: int):
        self.bucket, self.limit, self.window = bucket, limit, window
        self.lock = threading.Lock()
        self._mem = defaultdict(deque)  # fallback only, when the database is unreachable

    @staticmethod
    def _hash(key: str) -> str:
        return hashlib.sha256(str(key).encode()).hexdigest()

    def _db(self):
        from .db import SessionLocal  # late import: db imports models, not this module
        return SessionLocal()

    def _since(self):
        return datetime.utcnow() - timedelta(seconds=self.window)

    def _count(self, db, h):
        from .models import RateHit
        return db.query(RateHit).filter(RateHit.bucket == self.bucket, RateHit.key == h,
                                        RateHit.at > self._since()).count()

    # ---- memory fallback
    def _mem_q(self, key):
        q, now = self._mem[key], time.monotonic()
        while q and q[0] <= now - self.window:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        h = self._hash(key)
        try:
            db = self._db()
            try:
                return self._count(db, h) >= self.limit
            finally:
                db.close()
        except Exception as e:
            logger.warning("rate limiter %s: database unavailable (%s); using memory", self.bucket, e)
            with self.lock:
                return len(self._mem_q(h)) >= self.limit

    def hit(self, key: str):
        from .models import RateHit
        h = self._hash(key)
        try:
            db = self._db()
            try:
                db.add(RateHit(bucket=self.bucket, key=h, at=datetime.utcnow()))
                # Drop this bucket's expired rows as we go; the table stays tiny.
                db.query(RateHit).filter(RateHit.bucket == self.bucket,
                                         RateHit.at <= self._since()).delete(synchronize_session=False)
                db.commit()
            finally:
                db.close()
        except Exception as e:
            logger.warning("rate limiter %s: database unavailable (%s); using memory", self.bucket, e)
            with self.lock:
                self._mem_q(h).append(time.monotonic())

    def check(self, key: str, message="Too many attempts. Please wait a few minutes and try again."):
        """Count this attempt; raise 429 once the key is over its limit."""
        if self.blocked(key):
            raise HTTPException(status_code=429, detail=message)
        self.hit(key)

    def reset(self, key: str):
        from .models import RateHit
        h = self._hash(key)
        with self.lock:
            self._mem.pop(h, None)
        try:
            db = self._db()
            try:
                db.query(RateHit).filter(RateHit.bucket == self.bucket, RateHit.key == h).delete(
                    synchronize_session=False)
                db.commit()
            finally:
                db.close()
        except Exception as e:
            logger.warning("rate limiter %s: reset failed (%s)", self.bucket, e)


# Per IP: any auth form (login, register, reset).
AUTH_PER_IP = RateLimiter("auth_ip", limit=20, window=600)
# Per account: failed logins only; cleared on success.
LOGIN_FAILS_PER_EMAIL = RateLimiter("login_fails", limit=8, window=900)
# Per email address: unprompted account emails (password reset, "someone tried
# to register with your email"). Stops anyone spending the daily email quota
# or flooding one inbox by repeating the form from many IPs.
ACCOUNT_EMAILS_PER_ADDRESS = RateLimiter("account_emails", limit=3, window=3600)
# Per IP: photo uploads.
UPLOADS_PER_IP = RateLimiter("uploads", limit=30, window=3600)
# Per person: game lookups that have to ask BoardGameGeek (saved ones are free).
BGG_DETAILS_PER_USER = RateLimiter("bgg_details", limit=40, window=600)
