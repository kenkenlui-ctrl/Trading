"""forward.py — THE fill + forward-return implementation for a published v2 plan.

ONE implementation, shared by the research that measured it and the production
path that scores the site's own published plan.

WHY A SHARED MODULE
    The research (scripts/research/label_cohort.py) measures P(fill | label)
    on the PLAN cohort. The forward record (scripts/forward_score.py) measures
    the same thing on the LIVE plan the site published. If the two had
    separate fill logic, the research would be about a different rule from the
    one the site trades, and the forward record would be about a different
    rule from the one the research measured. That is exactly the defect the
    market-filter work just fixed for the regime gate (2026-11-14): the live
    path had the rule and the frozen engine did not, so the published number
    was measured on a superset of the trades the published rule would take.

THE FILL RULE (production semantics, unchanged since the close-hold rule)
    fill  <=>  O > S1  AND  L <= S1  AND  C >= S1      on the ENTRY session

    O > S1    the session opened ABOVE our limit, so we did not chase a gap
              down to a level we had already decided on
    L <= S1   the price came down to our level during the session
    C >= S1   the session closed HOLDING our level — the close-hold
              confirmation the whole edge rests on

    entry = S1              (the level the plan quoted)
    stop  = the published stop (S1 * (1 - 3*ATR%))
    exit  = the close of the HOLD-th session after the entry session, or the
            stop, whichever comes first
    net   = gross - cost_rt(mkt, "site", exited_on_stop)

NO LOOK-AHEAD
    The entry session must be strictly AFTER the plan's session. A plan whose
    entry session has not closed yet has no outcome, and scoring it as
    "no fill" would be a lie in the safe direction: it would inflate the
    denominator of the no-fill cohort with trades nobody could have taken.

MISSING BARS ARE UNJUDGED, NEVER "NO FILL"
    A symbol with no bar on the entry session (halt, suspension, a vendor
    gap) did not fail to fill — it cannot be judged. The spec is explicit:
    "A day with missing bars is UNJUDGED, never defaulted to halted or to
    fillable."

SCALE GLITCH
    The stock's own bar series is repaired with the SAME rule the market
    filter uses (market_filter.repair_scale_glitch) before anything is read
    off it, and every repair is returned in the ledger. Yahoo still serves
    1306.T with two sessions at one tenth of the true price; a 10x error
    inside a bar window is a measurement of the typo, not of the market.
    Repairing it silently would be a second way of publishing a number we
    cannot vouch for, so the ledger is part of the result, not a debug print.
    The whole BAR is scaled, not just its close — a bar served at 1/10 has
    its open, high and low at 1/10 too, and a fill decision read off a
    half-repaired bar is a decision read off a bar that never existed.

Usage:
    from forward import fill_and_forward
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from core import _simulate, cost_rt
from market_filter import repair_scale_glitch

# The engine's own horizon: the HOLD-th session after the entry session.
HOLD = 10
# The engine has no target price ("no target" is part of the published rule),
# so the target branch of _simulate must never fire.
NO_TARGET = 1e12

STATUS_FILLED = "FILLED"
STATUS_NO_FILL = "NO_FILL"
STATUS_UNJUDGED = "UNJUDGED"
STATUS_OPEN = "OPEN"          # filled, but the exit is not in the data yet


def repair_bars(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """The bar frame with any 1/n-price session scaled back, and the ledger.

    The close series decides which sessions were served at the wrong scale
    (that is the series the market filter's rule is written against); the
    same factor is then applied to the whole bar, because a vendor that
    serves an open at 1/10 of the truth serves its high and low that way
    too.
    """
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=["open", "high", "low", "close"]), []
    d = df.copy()
    need = ("open", "high", "low", "close")
    if not all(c in d.columns for c in need):
        return pd.DataFrame(columns=list(need)), []
    repaired_close, repairs = repair_scale_glitch(d["close"].astype(float))
    d["close"] = repaired_close
    for rep in repairs:
        factor = float(rep.get("factor") or 1.0)
        lo, hi = d.index >= rep["from"], d.index <= rep["to"]
        for col in ("open", "high", "low"):
            d.loc[lo & hi, col] = d.loc[lo & hi, col] * factor
    return d, repairs


def fill_and_forward(df: pd.DataFrame, entry_session: str, s1: float, stop: float,
                     mkt: str, hold: int = HOLD) -> dict:
    """Score one published plan on its entry session.

    df            the symbol's bar frame, indexed by date (open/high/low/close)
    entry_session the session the plan enters on
    s1            the published entry level
    stop          the published stop price
    mkt           us200 / jp200 / hk200 — drives the round-trip cost

    Returns a dict that always says what happened, including when nothing
    happened and why.
    """
    out = {
        "filled": False, "status": STATUS_UNJUDGED, "reason": "",
        "net": None, "gross_pct": None, "exit_session": None,
        "exit_reason": None, "repairs": [],
    }
    if df is None or len(df) == 0 or entry_session not in df.index:
        out["reason"] = "no bar for the entry session"
        return out

    d, repairs = repair_bars(df)
    out["repairs"] = repairs
    # pandas 2+ rejects the [[label]:] form; a scalar label start is the
    # documented way to slice a sorted index from one label onward.
    sub = d.loc[entry_session:]
    if len(sub) == 0:
        out["reason"] = "no bar for the entry session"
        return out

    O = sub["open"].to_numpy(float)
    H = sub["high"].to_numpy(float)
    L = sub["low"].to_numpy(float)
    C = sub["close"].to_numpy(float)
    s1 = float(s1)

    if not (O[0] > s1 and L[0] <= s1 and C[0] >= s1):
        out["status"] = STATUS_NO_FILL
        if O[0] <= s1:
            out["reason"] = "開市價低過或等於 S1 —— 唔追，冇成交"
        elif L[0] > s1:
            out["reason"] = "全日最低價都冇到 S1 —— 冇成交"
        else:
            out["reason"] = "到過 S1，但收市企唔穩 S1 —— 唔當成交"
        return out

    stop_px = float(stop)
    if not (0 < stop_px < s1):
        out["status"] = STATUS_UNJUDGED
        out["reason"] = "published stop is not below the entry level"
        return out

    res = _simulate(1, 0, s1, stop_px, NO_TARGET, O, H, L, C, hold, True)
    if res is None:
        out["filled"] = True
        out["status"] = STATUS_OPEN
        out["reason"] = "已成交，但離場嘅 bar 仲未齊"
        return out

    j, xp, why = res
    gross = xp / s1 - 1.0
    out["filled"] = True
    out["status"] = STATUS_FILLED
    out["reason"] = "成交" + ("（止損離場）" if why == "stop" else "（時間離場）")
    out["net"] = float(gross - cost_rt(mkt, "site", why == "stop"))
    out["gross_pct"] = float(gross * 100.0)
    out["exit_session"] = str(sub.index[j].date())
    out["exit_reason"] = why
    return out
