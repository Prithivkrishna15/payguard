"""A request limit per visitor. It lives in one process, so every app copy counts separately."""

import threading
import time
from collections import OrderedDict

from fastapi import Request


def forwarded(request: Request) -> list[str]:
    """The addresses that proxies added to the request, in the order they were added."""
    chain = ",".join(request.headers.getlist("x-forwarded-for"))
    return [part.strip() for part in chain.split(",") if part.strip()]


def visitor(request: Request, proxies: int) -> str:
    """The visitor's address, for the limit only. It is never stored or logged.

    Each proxy adds one address at the END of X-Forwarded-For. Anything before those was sent by the
    visitor and could be made up, so we count from the end.
    """
    chain = forwarded(request)
    if 0 < proxies <= len(chain):
        return chain[-proxies]
    return request.client.host if request.client else "unknown"


class RateLimit:
    """Each visitor may make `burst` requests at once, refilled at `per_minute`."""

    def __init__(self, per_minute: float, burst: int, clock=time.monotonic):
        self.rate, self.burst, self.clock = per_minute / 60, burst, clock
        self._visitors: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, visitor: str) -> bool:
        with self._lock:
            now = self.clock()
            left, then = self._visitors.pop(visitor, (self.burst, now))
            left = min(self.burst, left + (now - then) * self.rate)
            allowed = left >= 1
            self._visitors[visitor] = (left - 1 if allowed else left, now)
            while len(self._visitors) > 10_000:  # forget whoever has been quiet the longest
                self._visitors.popitem(last=False)
            return allowed
