#!/usr/bin/env python3
"""vendor_pace.py — one rule for how hard we may ask the vendor, and how to
tell "the vendor said no" apart from "this ticker has no data".

2026-11-22. Two builds in a row failed closed at the OHLC refresh, and the
reason was not in any error message. Yahoo answers a rate limit with an EMPTY
frame; daily_sr turns an empty frame into "yfinance returned no data for X";
and "no data" looks exactly like a ticker that has no price. So a throttle
was recorded as hundreds of missing tickers, and the build refused to publish
(which was right) without ever saying why.

Telling the two apart is the whole job of this module:

  * a rate-limit answer is NOT a missing ticker. The vendor is asking for
    less, and the answer is to wait and ask again.
  * the wait is SHARED. The limit belongs to the vendor's account, not to the
    ticker, so one thread that is told to slow down slows every thread down.
  * only ONE thread waits. The others fail fast, so a blocked vendor ends a
    step in seconds instead of dragging it out for hours. A step that cannot
    get its data must fail the build (the refresh floor does that), not
    occupy a build slot all night.
  * the wait is BOUNDED. A vendor that stays down fails the step loudly.

THE PROBE
    Yahoo's throttle looks like "empty frame", so the only honest way to
    tell it from a delisted ticker is to ask the vendor about a ticker that
    certainly exists. The answer is cached for a minute, so a burst of
    failures costs one probe, not one probe per failure.

Nothing here decides whether a bar is valid (scripts/ohlc_guard.py) and
nothing here decides whether a market is fresh (scripts/staleness.py). This
module only decides HOW FAST we ask, and how we read the answer.
"""
from __future__ import annotations

import threading
import time

# How long to wait after the vendor says "too many requests".
COOLDOWN_SECONDS = 60.0
# How many times one fetch may be asked again after a throttle.
MAX_ATTEMPTS = 2
# How long a health probe stays true.
PROBE_MAX_AGE = 30.0
# The ticker used for the health probe. An index, because it never delists.
PROBE_SYMBOL = "^GSPC"

_LOCK = threading.Lock()
_COOLDOWN_UNTIL = 0.0
_THROTTLES = 0
_WAITING = False
_PROBE = {"at": 0.0, "throttled": False}


class VendorThrottled(RuntimeError):
    """The vendor is refusing us. Not a data problem."""


def is_rate_limited(exc: BaseException) -> bool:
    """True when the exception itself names the throttle.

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


def vendor_throttled(max_age: float = PROBE_MAX_AGE) -> bool:
    """Is the vendor refusing us right now?

    The probe is one request to an index that always exists. It is cached,
    so a burst of failures costs one probe rather than one per failure.
    """
    now = time.time()
    with _LOCK:
        if now - _PROBE["at"] < max_age:
            return bool(_PROBE["throttled"])
    throttled = False
    try:
        import yfinance as yf
        df = yf.Ticker(PROBE_SYMBOL).history(period="5d")
        throttled = (df is None or len(df) == 0)
    except Exception as exc:
        # We cannot tell, and "cannot tell" must not be read as "the ticker
        # has no data": treat the vendor as unwell and let the retry decide.
        throttled = True
        del exc
    with _LOCK:
        _PROBE["at"] = now
        _PROBE["throttled"] = throttled
    return throttled


def _note_throttle() -> None:
    global _COOLDOWN_UNTIL, _THROTTLES
    with _LOCK:
        _THROTTLES += 1
        _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, time.time() + COOLDOWN_SECONDS)


def _claim_waiter() -> bool:
    """Only one thread waits out a throttle; the rest fail fast."""
    global _WAITING
    with _LOCK:
        if _WAITING:
            return False
        _WAITING = True
        return True


def _release_waiter() -> None:
    global _WAITING
    with _LOCK:
        _WAITING = False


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
    """Call fn(), and if the vendor is throttling us, wait and call it again.

    Returns the function's value. Raises VendorThrottled if the vendor is
    throttling us and another thread is already waiting it out - a step that
    cannot get its data must fail the build, not occupy it all night.
    """
    last: BaseException | None = None
    for _attempt in range(MAX_ATTEMPTS):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if not (is_rate_limited(exc) or vendor_throttled()):
                raise
            last = exc
            _note_throttle()
            if not _claim_waiter():
                raise VendorThrottled(
                    "the vendor is throttling us; another fetch is already waiting it out"
                ) from exc
            try:
                wait_for_turn()
            finally:
                _release_waiter()
    raise VendorThrottled(
        f"the vendor throttled us after {MAX_ATTEMPTS} attempts: {last}") from last
