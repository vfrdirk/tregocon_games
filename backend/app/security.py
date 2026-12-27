"""Small security helpers: client IP behind Caddy and an in-memory rate limiter.

The API runs as a single uvicorn process behind Caddy, so a process-local
limiter is enough. Caddy appends the real client to X-Forwarded-For; the API
port isn't published to the internet, so the header can be trusted.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()  # the hop Caddy added
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Allow `limit` hits per `window` seconds per key."""

    def __init__(self, limit: int, window: int):
        self.limit, self.window = limit, window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def _prune(self, q, now):
        while q and q[0] <= now - self.window:
            q.popleft()

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            self._prune(q, now)
            return len(q) >= self.limit

    def hit(self, key: str):
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            self._prune(q, now)
            q.append(now)
            if len(self.hits) > 10000:  # keep memory bounded
                for k in [k for k, v in self.hits.items() if not v][:5000]:
                    del self.hits[k]

    def check(self, key: str, message="Too many attempts. Please wait a few minutes and try again."):
        """Count this attempt; raise 429 once the key is over its limit."""
        if self.blocked(key):
            raise HTTPException(status_code=429, detail=message)
        self.hit(key)

    def reset(self, key: str):
        with self.lock:
            self.hits.pop(key, None)


# Per IP: any auth form (login, register, reset).
AUTH_PER_IP = RateLimiter(limit=20, window=600)
# Per account: failed logins only; cleared on success.
LOGIN_FAILS_PER_EMAIL = RateLimiter(limit=8, window=900)
# Per email address: unprompted account emails (password reset, "someone tried
# to register with your email"). Stops anyone spending the daily email quota
# or flooding one inbox by repeating the form from many IPs.
ACCOUNT_EMAILS_PER_ADDRESS = RateLimiter(limit=3, window=3600)
# Per IP: photo uploads.
UPLOADS_PER_IP = RateLimiter(limit=30, window=3600)
# Per person: game lookups that have to ask BoardGameGeek (saved ones are free).
BGG_DETAILS_PER_USER = RateLimiter(limit=40, window=600)
