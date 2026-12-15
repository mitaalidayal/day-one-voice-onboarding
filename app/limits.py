"""Public-demo protections: rate limits and the emergency voice switch (hosting decisions).

Every limit comes from an environment variable, so it can change without code edits
(on Vercel, a changed variable takes effect on the next deployment).

Best-effort by design: counts live in this server instance's memory. Vercel may run
several instances, and each keeps its own counts. Deepgram's own per-project concurrency
limit (45 on pay-as-you-go) is the hard backstop.
"""

import os
import time
from collections import defaultdict, deque

from fastapi import WebSocket


def env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


VOICE_ENABLED = os.getenv("DAYONE_VOICE_ENABLED", "1") == "1"   # emergency switch: 0 = no new voice sessions
MAX_PER_VISITOR = env_int("DAYONE_MAX_SESSIONS_PER_VISITOR", 1)  # at the same time
MAX_PER_HOUR = env_int("DAYONE_MAX_SESSIONS_PER_HOUR", 5)        # per visitor, rolling hour
MAX_TOTAL = env_int("DAYONE_MAX_CONCURRENT_SESSIONS", 5)         # everyone, at the same time

PAUSED_MESSAGE = ("The voice demo is paused right now. You can still look around, "
                  "or check back later.")


def visitor_id(ws: WebSocket) -> str:
    """The visitor's IP. On Vercel the platform sets x-forwarded-for, so the first entry is the client."""
    forwarded = ws.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or ws.headers.get("x-real-ip") or (ws.client.host if ws.client else "?")


def _wait_words(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return "about a minute" if minutes == 1 else f"about {minutes} minutes"


class Limiter:
    def __init__(self):
        self.active: dict[str, int] = defaultdict(int)          # visitor -> open sessions
        self.starts: dict[str, deque] = defaultdict(deque)      # visitor -> start times in the last hour

    def try_start(self, visitor: str) -> tuple[bool, str, int]:
        """Returns (allowed, friendly message, seconds until they can retry)."""
        now = time.monotonic()
        recent = self.starts[visitor]
        while recent and now - recent[0] > 3600:
            recent.popleft()

        if not VOICE_ENABLED:
            return False, PAUSED_MESSAGE, 0
        if self.active[visitor] >= MAX_PER_VISITOR:
            return False, ("You already have Day One open in another tab. "
                           "Close that one first, then try again."), 0
        if len(recent) >= MAX_PER_HOUR:
            wait = 3600 - (now - recent[0])
            return False, (f"You've used your {MAX_PER_HOUR} demo sessions for this hour. "
                           f"You can start a new one in {_wait_words(wait)}."), int(wait)
        if sum(self.active.values()) >= MAX_TOTAL:
            return False, "Day One is busy with other visitors right now. Try again in about a minute.", 60

        self.active[visitor] += 1
        recent.append(now)
        return True, "", 0

    def finish(self, visitor: str):
        self.active[visitor] -= 1
        if self.active[visitor] <= 0:
            del self.active[visitor]
        recent, now = self.starts.get(visitor), time.monotonic()
        while recent and now - recent[0] > 3600:   # forget visitors who haven't started one in an hour
            recent.popleft()
        if not recent:
            self.starts.pop(visitor, None)


LIMITER = Limiter()
