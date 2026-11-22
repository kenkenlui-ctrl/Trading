"""tiers.py — the executability tier classifier, SHARED.

2026-11-22. The tier (FILLABLE / NOT_TRIGGERED / UNFILLABLE / UNJUDGED /
REACHED_S1_NOT_HELD) used to live only in scripts/research/executability.py.
The production signal list needs the same label, and two implementations of
one classifier is how a published label and a measured label drift apart —
which is the exact failure this whole piece of work exists to prevent. So
the classifier moved HERE, and the research imports it.

The rules are unchanged. What changed is where they live:

  * scripts/research/executability.py imports them (research -> production
    module, which is the allowed direction);
  * the production producer imports them too.

Pure function: a bar in, a (tier, reason) pair out. No I/O, no clock, no
look-ahead — the bar it judges is the bar of the session being judged.
"""
from __future__ import annotations

import math

TIER_FILLABLE = "FILLABLE"
TIER_NOT_TRIGGERED = "NOT_TRIGGERED"
TIER_UNFILLABLE = "UNFILLABLE"
TIER_UNJUDGED = "UNJUDGED"
TIER_REACHED_NOT_HELD = "REACHED_S1_NOT_HELD"

TIERS = (TIER_FILLABLE, TIER_NOT_TRIGGERED, TIER_UNFILLABLE, TIER_UNJUDGED)
ALL_TIER_LABELS = TIERS + (TIER_REACHED_NOT_HELD,)

REQUIRED_BAR_FIELDS = ("open", "high", "low", "close", "volume")


def classify_bar(bar, s1) -> tuple[str, str]:
    """Classify one session-day.

    bar : the raw bar for that session (dict) or None when the store has no
          row for it.
    s1  : the v2 entry level for that session (float) or None.

    The decision order is fixed and total: every input lands in exactly one
    tier, and no branch guesses. A missing bar is UNJUDGED before anything
    else is considered.
    """
    # 1. UNJUDGED — nothing to judge.
    if bar is None:
        return TIER_UNJUDGED, "missing_bar"
    if s1 is None or not isinstance(s1, (int, float)) or not math.isfinite(float(s1)):
        return TIER_UNJUDGED, "no_s1"
    try:
        o = float(bar["open"]); h = float(bar["high"]); l = float(bar["low"])
        c = float(bar["close"]); v = float(bar["volume"])
    except (KeyError, TypeError, ValueError):
        return TIER_UNJUDGED, "malformed_bar"
    if not all(math.isfinite(x) for x in (o, h, l, c, v)):
        return TIER_UNJUDGED, "non_finite_bar"
    s1 = float(s1)

    # 2. UNFILLABLE — no executable market that day.
    if v <= 0:
        return TIER_UNFILLABLE, "no_volume"
    if h == l:
        return TIER_UNFILLABLE, "zero_range_no_price_at_s1"

    # 3. NOT_TRIGGERED — tradeable, but S1 was never reached.
    if l > s1:
        return TIER_NOT_TRIGGERED, "low_above_s1"

    # 4. Reached S1.
    if c > s1:
        return TIER_FILLABLE, "low_touched_s1_closed_above"
    return TIER_REACHED_NOT_HELD, "closed_at_or_below_s1"


def na_set_for_bar(bar, s1) -> list[str]:
    """The set of inputs the classifier could NOT get for this session.

    This is the thing the side-change mutation arm watches: if a code path
    serves a cached verdict instead of recomputing, the NA set does not move
    when the required inputs change, and the arm catches it.
    """
    missing: list[str] = []
    if bar is None:
        return ["bar"]
    for f in REQUIRED_BAR_FIELDS:
        if f not in bar or bar[f] is None:
            missing.append(f)
            continue
        try:
            if not math.isfinite(float(bar[f])):
                missing.append(f)
        except (TypeError, ValueError):
            missing.append(f)
    if s1 is None or not math.isfinite(float(s1)):
        missing.append("s1")
    return sorted(missing)
