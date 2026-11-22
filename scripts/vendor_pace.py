#!/usr/bin/env python3
"""vendor_pace.py — one rule for how hard we may ask the vendor, and what to do
when the vendor says no.

2026-11-22. The 2026-11-22 refresh asked Yahoo for 244 charts in 64 seconds
(six parallel daily-sr-chart subprocesses, each with its own history request).
Yahoo answered the next step with YFRateLimitError on EVERY ticker - JP
refreshed 0 of 210, US 134 of 244 - and the build failed closed, which was
right, but the whole run was wasted. A throttle is not a data problem and must
not be allowed to look like one.

So the rule is explicit:

  * a rate-limit answer is NOT a fetch failure. It is the vendor asking for
    less. The answer is to wait and ask again, not to record "no data".
  * the wait is SHARED. One thread that is told to slow down slows every
    thread down, because the limit belongs to the vendor's account, not to
    the ticker. A per-ticker retry would keep hammering the same blocked
    endpoint from four workers at once.
  * the wait is BOUNDED. A vendor that stays down for an hour must fail the
    step, not hang the build until the morning.

Nothing here decides whether a bar is valid (that is scripts/ohlc_guard.py)
and nothing here decides whether a market is fresh (that is
scripts/staleness.py). This module only decides HOW FAST we ask.
"""
from __future__ import annotations

import threading
import time

# How long to wait after the vendor says "too many requests".
COOLDOWN_SECONDS = 90.0
# How many times one fetch may be asked again after a throttle.
MAX_ATTEMPTS = 3

_LOCK = threading.Lock()
_COOLDOWN_UNTIL = 0.0
_THROTTLES = 0


def is_rate_limited(exc: BaseException) -> bool:
    """True when the exception is the vendor throttling us.

    Matched on the message rather than on the exception type: yfinance raises
    YFRateLimitError for the hard block, but the same condition also arrives
    as an HTTPError with a 429 body, and the two must not be told apart by
    accident.
    """
    msg = f"{type(exc).__name__}: {exc}".lower()
    return ("rate limit" in msg or "too many requests" in msg
            or "429" in msg or "invalid crumb" in msg)


def throttles() -> int:
    """How many times the vendor has throttled this process."""
    with _LOCK:
        return _THROTTLES


def _note_throttle() -> None:
    global _COOLDOWN_UNTIL, _THROTTLES
    with _LOCK:
        _THROTTLES += 1
        _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, time.time() + COOLDOWN_SECONDS)


def wait_for_turn() -> None:
    """Block until the shared cooldown has passed."""
    while True:
        with _LOCK:
            until = _COOLDOWN_UNTIL
        now = time.time()
        if now >= until:
            return
        time.sleep(min(15.0, max(0.5, until - now)))


def fetch_with_pace(fn, *args, **kwargs):
    """Call fn(), and if the vendor throttles us, wait and call it again.

    Returns the function's value. Raises the last exception if every attempt
    was throttled - a vendor that stays down must fail the step loudly rather
    than look like "this ticker has no data".
    """
    last: BaseException | None = None
    for attempt in range(MAX_ATTEMPTS):
        wait_for_turn()
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if not is_rate_limited(exc):
                raise
            last = exc
            _note_throttle()
    assert last is not None
    raise last
