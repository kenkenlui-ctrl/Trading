#!/usr/bin/env python3
"""fill_rate_table.py — how many signals actually fill at S1, and what the
fill assumption is worth.

RESEARCH ONLY. Nothing here is imported by a production build path, no
production file is modified, and nothing here is deployed or pushed.

WHY THIS EXISTS
    The construction decomposition (research/2026-11-23-construction-decomposition/)
    found that the entry fill is the largest single factor in the whole v2
    story: the same trades, the same capital rules and the same benchmark
    differ by -30.63pp/yr (US) between "bought at S1" and "bought at the
    close". A number that large cannot be quoted before the fill model
    itself has been measured.

    So: how many of the signals the screen produces actually fill at S1? How
    many never come near it? When one does fill, how deep did the low go
    below the level — i.e. was the fill at the level, or was the market
    already through it?

THE FOUR BUCKETS
    Every screen-passing session lands in exactly one:

      filled            opened above S1, traded down to it, closed above it.
                        The shipped rule books these.
      touched_not_held  opened above S1, traded down to it, closed at or
                        below it. The shipped rule REJECTS these — and a
                        resting limit order cannot be un-filled. This is the
                        cohort that decides whether the fill model is
                        optimistic.
      gap_through       opened at or below S1. The live rule refuses these
                        ("a session that opened at or below the level cannot
                        be told apart from one that broke it").
      never_touched     opened above S1 and never came down to it. Not a
                        fill, and not a failure of the rule.

WHAT IS MEASURED
    1. the bucket counts and the fill rate, per market and window;
    2. on a filled session, how far the low went below S1 (S1/low - 1) —
       the price-improvement question: a resting BUY limit at S1 fills at
       S1 or better, so a deep low is NOT a fill-price penalty;
    3. the per-bucket outcome of a trade entered at S1 with the engine's
       own rules (same stop, same 10-session exit, same cost) — including
       the cohort the shipped rule throws away, which is the selection
       effect of the close-hold confirmation;
    4. two books built from those trades: the SHIPPED book (filled only)
       and the TOUCH-ALL book (every session that opened above S1 and
       touched S1, whatever the close did), each under both the site's
       capital rules and the A/B study's, against the same equal-weight
       hold. The touch-all book is the honest baseline: it is what a trader
       who was actually filled would have.

NO SECOND ENGINE
    The screen, the entry level, the stop and the exit are the engine's own:
    core.features for the levels, core._simulate for the trade (the same
    call executability._hypothetical makes), tiers.classify_bar for the tier,
    and executability.market_verdicts for the market gate. A second
    implementation of the rule would measure the difference between two
    implementations instead.

Usage:
    python3 scripts/research/fill_rate_table.py --selftest
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import executability as E                                  # noqa: E402
from bt_clean import load as load_clean                    # noqa: E402
from core import _simulate, cost_rt, features              # noqa: E402
from construction_decomposition import (                   # noqa: E402
    Bars, ab_capital_curve, load_trades, published_capital_curve,
)
from market_filter_ab import (                             # noqa: E402
    _d, equal_weight_hold, positions_from_trades,
)
from tiers import classify_bar                             # noqa: E402

HOLD = 10
COST_FLAT = 0.0025
MARKETS = ("us200", "jp200")
WINDOWS = {
    "full_2016_2026": ("2016-01-01", "2027-01-01"),
    "early_2016_2020": ("2016-01-01", "2021-01-01"),
    "late_2021_2026": ("2021-01-01", "2027-01-01"),
}
BUCKETS = ("filled", "touched_not_held", "gap_through", "never_touched")


# --------------------------------------------------------------------------
# The engine's own hypothetical trade, with the exit date kept
# --------------------------------------------------------------------------
def hypothetical(idx, i: int, s1v: float, atr: float, O, H, L, C) -> dict | None:
    """The trade this signal WOULD have been, entered at S1.

    Same call the engine makes: entry at S1, stop S1 x (1 - 3 x ATR%), exit
    at the close of the 10th session after the fill, stop first. Returns
    None when the horizon ran off the end of the store.
    """
    stop = s1v * (1 - 3 * atr)
    if stop <= 0 or stop >= s1v:
        return None
    res = _simulate(1, i, s1v, stop, 1e12, O, H, L, C, HOLD, True)
    if res is None:
        return None
    j, xp, why = res
    gross = xp / s1v - 1.0
    return {
        "exit_date": idx[j].strftime("%Y-%m-%d"),
        "exit": float(xp),
        "gross": gross,
        "why": why,
        "net_site": gross - cost_rt("us200", "site", why == "stop"),
        "net_flat25": gross - COST_FLAT,
    }


# --------------------------------------------------------------------------
# One pass over the store: every screen-passing session, bucketed
# --------------------------------------------------------------------------
def collect(mkt: str) -> list[dict]:
    """Every screen-passing session in one market, bucketed and measured."""
    out: list[dict] = []
    for sym in E.symbol_for_market(mkt):
        p = E.BARS / f"{sym}.json"
        df = load_clean(p)
        if df is None:
            continue
        raw = E.raw_index(sym)
        f = features(df)
        O = df["open"].to_numpy(float)
        H = df["high"].to_numpy(float)
        L = df["low"].to_numpy(float)
        C = df["close"].to_numpy(float)
        a = f.atr_pct.to_numpy()
        s1 = f.S1.to_numpy()
        ma200 = f.ma200.to_numpy()
        slope = f.ma200_slope.to_numpy()
        boxw = f.box_w.to_numpy()
        idx = df.index
        ok = ((f.prev_close.to_numpy() > ma200) & (slope > 0)
              & (a < 0.06) & (boxw < 0.35))
        for i in np.where(ok)[0]:
            if np.isnan(s1[i]) or np.isnan(a[i]) or a[i] <= 0:
                continue
            s1v = float(s1[i])
            dstr = idx[i].strftime("%Y-%m-%d")
            tier, reason = classify_bar(raw.get(dstr), s1v)
            opened_above = bool(O[i] > s1v)
            touched = bool(L[i] <= s1v)
            if not opened_above:
                bucket = "gap_through"
            elif not touched:
                bucket = "never_touched"
            elif C[i] > s1v:
                bucket = "filled"
            else:
                bucket = "touched_not_held"
            depth = (s1v / L[i] - 1.0) if touched and L[i] > 0 else None
            row = {
                "mkt": mkt, "sym": sym, "date": dstr,
                "s1": s1v, "atr_pct": float(a[i]),
                "bucket": bucket, "tier": tier, "tier_reason": reason,
                "depth_below_s1": depth,
                "close_above_s1": bool(C[i] > s1v),
                "open_above_s1": opened_above,
                "reached_s1": touched,
            }
            if bucket in ("filled", "touched_not_held", "gap_through"):
                h = hypothetical(idx, int(i), s1v, float(a[i]), O, H, L, C)
                if h:
                    row.update(h)
                    row["stop"] = s1v * (1 - 3 * float(a[i]))
            if bucket in ("filled", "touched_not_held"):
                # The IMPLEMENTABLE version of the close-hold rule: you were
                # filled on the touch, so if the session closed below the
                # level you get out at that close instead of pretending the
                # fill never happened. Same entry, same cost, one-session
                # exit for the failed ones.
                row["close_out_net_flat25"] = float(C[i]) / s1v - 1.0 - COST_FLAT
                row["close_out_exit_date"] = dstr
                row["close_out_exit"] = float(C[i])
            out.append(row)
    return out


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
def _pct(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    return round(float(np.percentile(np.asarray(vals, float), q)), 4)


def bucket_stats(rows: list[dict]) -> dict:
    """Per-bucket counts, and the outcome of a trade entered at S1."""
    out: dict = {}
    n_all = len(rows)
    for b in BUCKETS:
        sel = [r for r in rows if r["bucket"] == b]
        n = len(sel)
        nets = [r["net_flat25"] for r in sel if r.get("net_flat25") is not None]
        wins = [x for x in nets if x > 0]
        losses = [x for x in nets if x <= 0]
        out[b] = {
            "n": n,
            "pct_of_signals": round(n / n_all * 100, 3) if n_all else None,
            "n_with_measurable_trade": len(nets),
            "win_pct": round(len(wins) / len(nets) * 100, 2) if nets else None,
            "avg_net_pct": round(float(np.mean(nets)) * 100, 4) if nets else None,
            "median_net_pct": round(float(np.median(nets)) * 100, 4) if nets else None,
            "profit_factor": (round(float(sum(wins)) / abs(float(sum(losses))), 3)
                              if losses and sum(losses) != 0 else None),
            "sum_net_pct": round(float(np.sum(nets)) * 100, 2) if nets else None,
        }
    out["n_signals"] = n_all
    out["fill_rate_pct"] = round(out["filled"]["n"] / n_all * 100, 3) if n_all else None
    out["touched_pct"] = round(
        (out["filled"]["n"] + out["touched_not_held"]["n"]) / n_all * 100, 3
    ) if n_all else None
    return out


def depth_stats(rows: list[dict]) -> dict:
    """How deep the low went below S1 on the sessions that touched it."""
    out: dict = {}
    for b in ("filled", "touched_not_held", "gap_through"):
        vals = [r["depth_below_s1"] for r in rows
                if r["bucket"] == b and r.get("depth_below_s1") is not None]
        vals = [v * 100 for v in vals]
        out[b] = {
            "n": len(vals),
            "p10_pct": _pct(vals, 10), "p25_pct": _pct(vals, 25),
            "median_pct": _pct(vals, 50), "p75_pct": _pct(vals, 75),
            "p90_pct": _pct(vals, 90),
            "mean_pct": round(float(np.mean(vals)), 4) if vals else None,
            "pct_deeper_than_1pct": (round(float(np.mean(np.asarray(vals) > 1.0)) * 100, 2)
                                     if vals else None),
        }
    return out


def selection_effect(rows: list[dict]) -> dict:
    """What the close-hold confirmation buys, at the SAME entry price.

    The filled cohort and the touched-but-not-held cohort are the same
    signal with the same S1 entry, the same stop and the same exit. The
    only thing separating them is the close. So the difference between
    their outcomes IS the selection effect of the close-hold rule — and
    the shipped rule cannot un-fill a resting limit order.
    """
    def avg(b: str) -> float | None:
        vals = [r["net_flat25"] for r in rows
                if r["bucket"] == b and r.get("net_flat25") is not None]
        return round(float(np.mean(vals)) * 100, 4) if vals else None

    f, t = avg("filled"), avg("touched_not_held")
    return {
        "filled_avg_net_pct": f,
        "touched_not_held_avg_net_pct": t,
        "close_hold_selection_effect_pp": (None if f is None or t is None
                                           else round(f - t, 4)),
        "note": "same entry price (S1), same stop, same exit; the only "
                "difference is the close, so the difference in outcome IS "
                "the close-hold rule's selection effect",
    }


# --------------------------------------------------------------------------
# The books
# --------------------------------------------------------------------------
def book_touch_all_with_close_out(rows: list[dict]) -> list[dict]:
    """The implementable version of the shipped rule.

    Every session that opened above S1 and touched it is a fill, because a
    resting limit order cannot be un-filled. The ones whose session closed
    below the level are exited at that close (the rule you CAN implement:
    "if it did not hold, get out"), the ones that held keep the 10-session
    exit. This is the strongest honest baseline: it keeps the shipped
    rule's hold for the trades it keeps, and prices the trades it throws
    away at the only price they could have been exited at.
    """
    out = []
    for r in rows:
        if r["bucket"] == "filled" and r.get("net_flat25") is not None:
            out.append({
                "sym": r["sym"], "date": r["date"], "exit_date": r["exit_date"],
                "entry": r["s1"], "stop": r.get("stop", r["s1"] * (1 - 3 * r["atr_pct"])),
                "exit": r["exit"], "gross": r["gross"], "reason": r["why"],
            })
        elif r["bucket"] == "touched_not_held" and r.get("close_out_net_flat25") is not None:
            out.append({
                "sym": r["sym"], "date": r["date"],
                "exit_date": r["close_out_exit_date"],
                "entry": r["s1"],
                "stop": r["s1"] * (1 - 3 * r["atr_pct"]),
                "exit": r["close_out_exit"],
                "gross": r["close_out_net_flat25"] + COST_FLAT,
                "reason": "close_out",
            })
    return out


def book_from(rows: list[dict], buckets: tuple[str, ...]) -> list[dict]:
    """A trade list from the given buckets, in the shape the portfolio
    builders expect."""
    out = []
    for r in rows:
        if r["bucket"] not in buckets or r.get("net_flat25") is None:
            continue
        out.append({
            "sym": r["sym"], "date": r["date"], "exit_date": r["exit_date"],
            "entry": r["s1"], "stop": r.get("stop", r["s1"] * (1 - 3 * r["atr_pct"])),
            "exit": r["exit"], "gross": r["gross"], "reason": r["why"],
        })
    return out


def book_stats(trades: list[dict], bars: Bars, sessions, lo: str, hi: str,
               bench_cagr: float | None) -> dict:
    """The book under both capital constructions, against the same hold."""
    positions = positions_from_trades(trades, lo, hi)
    ab = ab_capital_curve(positions, bars, sessions)
    pub = published_capital_curve(positions, bars, sessions)
    out = {
        "n_trades": len(trades),
        "n_positions": len(positions),
        "ab_capital": ab,
        "published_capital": pub,
    }
    for k, v in (("ab_capital", ab), ("published_capital", pub)):
        if v.get("cagr_pct") is not None and bench_cagr is not None:
            out[k]["gap_vs_equal_weight_pp"] = round(v["cagr_pct"] - bench_cagr, 3)
    return out


# --------------------------------------------------------------------------
# The study
# --------------------------------------------------------------------------
def run(markets=MARKETS, windows=WINDOWS) -> dict:
    out: dict = {
        "meta": {
            "generated_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
            "question": "how many signals actually fill at S1, and is the fill "
                        "assumption optimistic enough that cell 3 (the close fill) "
                        "is the honest baseline rather than cell 1?",
            "cost": f"flat {COST_FLAT:.2%} round trip for the books and the "
                    "per-trade tables; the site caliber is reported alongside "
                    "on the per-trade tables",
            "buckets": {
                "filled": "opened above S1, traded down to it, closed above it — "
                          "the shipped rule books these",
                "touched_not_held": "opened above S1, traded down to it, closed at "
                                    "or below it — the shipped rule REJECTS these, "
                                    "and a resting limit order cannot be un-filled",
                "gap_through": "opened at or below S1 — the live rule refuses them",
                "never_touched": "never came down to S1",
            },
            "no_second_engine": "core.features for the levels, core._simulate for "
                                "the trade, tiers.classify_bar for the tier, "
                                "executability.market_verdicts for the gate",
        },
        "markets": {},
    }
    for mkt in markets:
        rows = collect(mkt)
        verdicts = E.market_verdicts(mkt)
        bars = Bars(mkt)
        mkt_out: dict = {"n_rows_collected": len(rows), "windows": {}}
        for wname, (lo, hi) in windows.items():
            sel = [r for r in rows if lo <= r["date"] < hi]
            sessions = bars.sessions(lo, hi)
            bench = equal_weight_hold(bars, sessions)
            bench_cagr = bench["cagr_pct"]
            shipped = book_from(sel, ("filled",))
            touch_all = book_from(sel, ("filled", "touched_not_held"))
            close_out = book_touch_all_with_close_out(sel)
            cell: dict = {
                "benchmark_equal_weight_hold": {
                    "cagr_pct": bench_cagr,
                    "max_drawdown_pct": bench["max_drawdown_pct"],
                    "n_names": bench["n_names"],
                },
                "buckets": bucket_stats(sel),
                "depth_below_s1": depth_stats(sel),
                "selection_effect": selection_effect(sel),
                "books": {
                    "shipped_close_hold": book_stats(shipped, bars, sessions,
                                                     lo, hi, bench_cagr),
                    "touch_all": book_stats(touch_all, bars, sessions,
                                            lo, hi, bench_cagr),
                    "touch_all_with_close_out": book_stats(close_out, bars, sessions,
                                                           lo, hi, bench_cagr),
                },
            }
            # The same, on the market-gate-on population: what the site
            # actually publishes.
            gated = [r for r in sel if verdicts.get(r["date"])]
            cell["gate_on_population"] = {
                "n_signals": len(gated),
                "buckets": bucket_stats(gated),
                "selection_effect": selection_effect(gated),
            }
            mkt_out["windows"][wname] = cell
        out["markets"][mkt] = mkt_out
    return out


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _selftest_body() -> bool:
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        if not cond:
            ok = False
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))

    # --- 1. the buckets partition the screen-passing sessions -----------
    idx = pd.to_datetime([f"2024-01-{d:02d}" for d in range(1, 13)])
    #  a: opens above S1, low == S1, closes above  -> filled
    #  b: opens above S1, low == S1, closes below  -> touched_not_held
    #  c: opens below S1                          -> gap_through
    #  d: never reaches S1                        -> never_touched
    cases = [
        ("filled", 105.0, 100.0, 100.0, 104.0),
        ("touched_not_held", 105.0, 100.0, 100.0, 99.0),
        ("gap_through", 99.0, 100.0, 98.0, 99.5),
        ("never_touched", 105.0, 106.0, 101.0, 104.0),
    ]
    for want, o, h, l, c in cases:
        s1 = 100.0
        opened_above = o > s1
        touched = l <= s1
        got = ("gap_through" if not opened_above else
               "never_touched" if not touched else
               "filled" if c > s1 else "touched_not_held")
        check(f"the bucket of an O{o}/L{l}/C{c} session is {want}", got == want, got)

    # --- 2. the hypothetical trade is the engine's own call --------------
    O = np.array([105.0] * 12)
    H = np.array([106.0] * 12)
    L = np.array([99.0] * 12)
    C = np.array([104.0] * 12)
    h = hypothetical(idx, 0, 100.0, 0.02, O, H, L, C)
    check("a hypothetical trade keeps the entry-level arithmetic",
          h is not None and abs(h["gross"] - (104.0 / 100.0 - 1.0)) < 1e-12,
          str(h))
    check("the hypothetical trade costs one round trip",
          h is not None and abs((h["gross"] - h["net_flat25"]) - COST_FLAT) < 1e-12,
          str(h))
    check("MUST-FAIL an uncharged trade does not match",
          h is not None and abs((h["gross"] - h["net_flat25"]) - 0.0) > 1e-9)

    # --- 3. the bucket statistics add up ---------------------------------
    rows = [{"bucket": b, "net_flat25": 0.01, "depth_below_s1": 0.02}
            for b in ("filled", "filled", "touched_not_held", "never_touched")]
    st = bucket_stats(rows)
    check("the bucket counts add up to the signal count",
          st["n_signals"] == 4 and st["filled"]["n"] == 2
          and st["never_touched"]["n"] == 1, str(st))
    check("the fill rate is the filled share of the signals",
          abs(st["fill_rate_pct"] - 50.0) < 1e-9, str(st["fill_rate_pct"]))

    # --- 4. the selection effect is a difference of averages -----------
    se = selection_effect([
        {"bucket": "filled", "net_flat25": 0.02},
        {"bucket": "filled", "net_flat25": 0.04},
        {"bucket": "touched_not_held", "net_flat25": -0.01},
        {"bucket": "touched_not_held", "net_flat25": -0.03},
    ])
    check("the close-hold selection effect is the difference of the two means",
          abs(se["close_hold_selection_effect_pp"] - 5.0) < 1e-9, str(se))

    # --- 5. a real store is readable -------------------------------------
    bars = Bars("us200")
    check("the US bar store is readable", bars.proxy in bars.close,
          f"proxy={bars.proxy}")
    return bool(ok)


def _selftest() -> int:
    raise SystemExit(0 if _selftest_body() else 1)


def _fmt(out: dict) -> str:
    lines = []
    for mkt, M in out["markets"].items():
        lines.append("")
        lines.append(f"===== {mkt} =====")
        for wname, W in M["windows"].items():
            b = W["buckets"]
            lines.append(f" -- {wname}  |  signals {b['n_signals']:,}  "
                         f"fill rate {b['fill_rate_pct']}%  touched {b['touched_pct']}%")
            lines.append(f"    {'bucket':<20} {'n':>7} {'%':>7} {'win%':>7} "
                         f"{'avg net%':>10} {'pf':>7}")
            for k in BUCKETS:
                s = b[k]
                lines.append(f"    {k:<20} {s['n']:>7} {s['pct_of_signals']:>7} "
                             f"{(s['win_pct'] if s['win_pct'] is not None else 0):>7} "
                             f"{(s['avg_net_pct'] if s['avg_net_pct'] is not None else 0):>10} "
                             f"{(s['profit_factor'] if s['profit_factor'] is not None else 0):>7}")
            se = W["selection_effect"]
            lines.append(f"    close-hold selection effect: "
                         f"{se['close_hold_selection_effect_pp']} pp/trade "
                         f"(filled {se['filled_avg_net_pct']}% vs touched-not-held "
                         f"{se['touched_not_held_avg_net_pct']}%)")
            d = W["depth_below_s1"]["filled"]
            lines.append(f"    depth below S1 on filled sessions: median "
                         f"{d['median_pct']}%  p90 {d['p90_pct']}%  "
                         f"(deeper than 1%: {d['pct_deeper_than_1pct']}%)")
            for name, bk in W["books"].items():
                ab = bk["ab_capital"]
                pub = bk["published_capital"]
                lines.append(f"    book {name:<22} trades {bk['n_trades']:>6} "
                             f"| A/B capital CAGR {ab['cagr_pct']:>7} "
                             f"(gap {ab.get('gap_vs_equal_weight_pp')}) "
                             f"| site capital CAGR {pub['cagr_pct']:>7} "
                             f"(gap {pub.get('gap_vs_equal_weight_pp')})")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        print("FILL RATE TABLE — selftest")
        return _selftest()
    out = run()
    d = REPO / "research" / "2026-11-23-fill-rate"
    d.mkdir(parents=True, exist_ok=True)
    (d / "summary.json").write_text(json.dumps(out, indent=2, default=str))
    print(_fmt(out))
    print(f"\nwrote {d/'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
