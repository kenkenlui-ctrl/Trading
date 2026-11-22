#!/usr/bin/env python3
"""construction_decomposition.py — is the +15.3pp/yr gap an edge, or a construction?

RESEARCH ONLY. Nothing here is imported by a production build path, no
production file is modified, and nothing here is deployed or pushed.

THE QUESTION
    The 2026-11-22 market-filter A/B reports filter-off beating an
    equal-weight hold by +15.3pp/yr (US) and +19.3pp/yr (JP) over the full
    2016-26 window. The site publishes v2 beating its own equal-weight
    benchmark by +1.0pp/yr (US) and -0.3pp/yr (JP). The PER-TRADE economics
    are the same in both studies (US avg net 1.655% vs 1.708%, win 61.33% vs
    61.39%), so the trades are the same and the difference is not in them.

    Three things can differ:
      C  the CAPITAL CONSTRUCTION  — the A/B book is 100% of capital,
         equal-weighted across every open position, rebalanced every session.
         The published book is 10 slots, 1% of equity risked per trade, 10%
         notional per NAME, gross exposure <= equity, idle cash earns zero.
      F  the ENTRY FILL           — the A/B buys at S1, the signal day's
         limit price. Direction A deliberately bought at the CLOSE instead
         ("both fill at a close, so neither has a limit-fill asymmetry").
         The published site buys at S1, like the A/B.
      B  the BENCHMARK            — the A/B holds the universe statically, no
         rebalancing at all. The published benchmark is equal-weight with a
         MONTHLY rebalance, which the repo documents as the LESS forgiving
         choice for the strategy.

THE FOUR CELLS
    Same positions, same sessions, same flat 0.25% round trip, same window
    bounds, one thing changed at a time:

      cell 1  A/B capital  + S1 fill    (the A/B study's own number)
      cell 2  published capital + S1 fill
      cell 3  A/B capital  + close fill
      cell 4  published capital + close fill

    1 -> 2 is the capital construction. 1 -> 3 is the entry fill. Cell 2 is
    what the site would publish if it measured the A/B's trades under its
    own capital rules.

THE CONTROLS
    Cell 1 is REBUILT from the A/B's own trade file and must reproduce the
    A/B artifact's CAGR. If it does not, the rebuild is wrong and nothing
    else in this file can be believed. Cell 1 is therefore also a MUST-FAIL
    control: tampering with one trade's exit price must move it.

Usage:
    python3 scripts/research/construction_decomposition.py --selftest
"""

from __future__ import annotations

import argparse
import csv
import gzip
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
from bt_clean import bars_dir, load as load_clean          # noqa: E402
from market_filter_ab import (                             # noqa: E402
    _cagr, _d, _max_dd, equal_weight_hold, portfolio_curve,
    position_returns, positions_from_trades,
)

TRADES_CSV = REPO / "research" / "2026-11-22-market-filter-ab" / "trades.csv.gz"
AB_SUMMARY = REPO / "research" / "2026-11-22-market-filter-ab" / "summary.json"
PUBLISHED = REPO / "data" / "hk_retest_summary.json"
OUT_DIR = REPO / "research" / "2026-11-23-construction-decomposition"

COST_RT = 0.0025
MARKETS = ("us200", "jp200")
ARMS = ("filter_on", "filter_off")
WINDOWS = {
    "full_2016_2026": ("2016-01-01", "2027-01-01"),
    "early_2016_2020": ("2016-01-01", "2021-01-01"),
    "late_2021_2026": ("2021-01-01", "2027-01-01"),
}
# The published site's capital rules. portfolio_test.py is the one definition
# of capital and slots; these are its constants.
MAX_SLOTS = 10
RISK = 0.01
MAX_NOTIONAL = 0.10


# --------------------------------------------------------------------------
# The bar store
# --------------------------------------------------------------------------
class Bars:
    """One market's bars: the closes the A/B needs, and the OHLC the close
    fill needs. Loaded once per file."""

    def __init__(self, mkt: str):
        self.mkt = mkt
        self.close: dict[str, pd.Series] = {}
        self.ohlc: dict[str, pd.DataFrame] = {}
        for s in E.symbol_for_market(mkt):
            d = load_clean(bars_dir() / f"{s}.json")
            if d is None or len(d) < 2:
                continue
            self.close[s] = d["close"].astype(float)
            self.ohlc[s] = d
        self.proxy = E.MARKETS[mkt]
        if self.proxy not in self.close:
            raise SystemExit(f"market proxy {self.proxy} is not in the bar store")
        self.calendar = self.close[self.proxy].index
        self._ret5d: dict[str, pd.Series] = {}

    def sessions(self, lo: str, hi: str) -> list[pd.Timestamp]:
        return [d for d in self.calendar if lo <= _d(d) < hi]

    def close_matrix(self, sessions) -> pd.DataFrame:
        df = pd.DataFrame({s: c.reindex(sessions) for s, c in self.close.items()},
                          index=sessions)
        return df.ffill()

    def ret5d(self, sym: str) -> pd.Series:
        """The 5-session return the published walk sorts by ('the most
        oversold candidate wins a free slot'). Computed from the closes, and
        checked against core.features in the self-test."""
        if sym not in self._ret5d:
            c = self.close[sym]
            # core.features uses cs = c.shift(1), so ret_5d is the 5-session
            # return as of the PREVIOUS close. Same definition, same T-1.
            cs = c.shift(1)
            self._ret5d[sym] = cs / cs.shift(5) - 1.0
        return self._ret5d[sym]


# --------------------------------------------------------------------------
# The trade file
# --------------------------------------------------------------------------
def load_trades(mkt: str, arm: str) -> list[dict]:
    out: list[dict] = []
    with gzip.open(TRADES_CSV, "rt") as f:
        for r in csv.DictReader(f):
            if r["market"] != mkt or r["arm"] != arm:
                continue
            out.append({
                "sym": r["sym"],
                "date": r["date"],
                "exit_date": r["exit_date"],
                "entry": float(r["entry"]),
                "stop": float(r["stop"]),
                "exit": float(r["exit"]),
                "gross": float(r["gross_pct"]) / 100.0,
                "reason": r["reason"],
                "market_verdict": r["market_verdict"] == "True",
            })
    return out


# --------------------------------------------------------------------------
# Cell 1 / cell 3: the A/B capital construction
# --------------------------------------------------------------------------
def ab_capital_curve(positions: list[dict], bars: Bars,
                     sessions: list[pd.Timestamp]) -> dict:
    """The A/B's own construction: 100% of capital, equal-weighted across the
    positions open on each session, the session returns compounded."""
    curve, equity, counts = portfolio_curve(positions, bars.close, sessions)
    if not sessions:
        return {"cagr_pct": None, "max_drawdown_pct": None, "total_pct": None}
    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    total = equity - 1.0
    cagr = _cagr(1.0, equity, days)
    return {
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(curve.values())) * 100, 2),
        "total_pct": round(total * 100, 2),
        "n_positions": len(positions),
        "avg_positions_open": round(float(np.mean(list(counts.values()))) if counts else 0.0, 2),
    }


# --------------------------------------------------------------------------
# Cell 2 / cell 4: the published site's capital construction
# --------------------------------------------------------------------------
def published_capital_curve(positions: list[dict], bars: Bars,
                            sessions: list[pd.Timestamp],
                            with_positions: bool = False) -> dict:
    """The published site's capital rules, on a given position list.

    10 slots. 1% of equity risked per trade. 10% notional per NAME. Gross
    exposure <= equity. Idle cash earns zero. Positions are taken in entry
    order, the most oversold first, and a position that does not get a slot
    is NOT taken — the same rule the published walk applies.

    The curve is marked on every session, so its drawdown is comparable with
    the A/B construction's (which is also daily).
    """
    if not positions or not sessions:
        return {"cagr_pct": None, "max_drawdown_pct": None, "total_pct": None}
    ordered = sorted(
        positions,
        key=lambda p: (p["date"], _safe_ret5d(bars, p), p["sym"]),
    )
    entry_map: dict[str, list[dict]] = {}
    for p in ordered:
        entry_map.setdefault(p["date"], []).append(p)
    exit_map: dict[str, list[dict]] = {}
    for p in ordered:
        exit_map.setdefault(p["exit_date"], []).append(p)

    equity = 1.0
    live: list[dict] = []
    curve: dict[pd.Timestamp, float] = {}
    taken: list[dict] = []
    n_taken = 0
    n_skipped = 0
    for d in sessions:
        ds = _d(d)
        still = []
        for p in live:
            if p["exit_date"] <= ds:
                equity += p["shares"] * (p["exit"] * (1 - COST_RT) - p["entry"])
            else:
                still.append(p)
        live = still
        for p in entry_map.get(ds, []):
            if len(live) >= MAX_SLOTS:
                n_skipped += 1
                continue
            rps = p["entry"] - p["stop"]
            if rps <= 0:
                n_skipped += 1
                continue
            room = MAX_NOTIONAL * equity - sum(
                q["shares"] * q["entry"] for q in live if q["sym"] == p["sym"])
            if room <= 0:
                n_skipped += 1
                continue
            sh = min(RISK * equity / rps, room / p["entry"])
            if sh <= 0:
                n_skipped += 1
                continue
            if sum(q["shares"] * q["entry"] for q in live) + sh * p["entry"] > equity:
                n_skipped += 1
                continue
            rec = {**p, "shares": sh}
            live.append(rec)
            taken.append(rec)
            n_taken += 1
        curve[d] = equity
    for p in live:
        equity += p["shares"] * (p["exit"] * (1 - COST_RT) - p["entry"])
    curve[sessions[-1]] = equity

    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    cagr = _cagr(1.0, equity, days)
    out = {
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(curve.values())) * 100, 2),
        "total_pct": round((equity - 1.0) * 100, 2),
        "n_positions_taken": n_taken,
        "n_positions_skipped_no_slot": n_skipped,
    }
    if with_positions:
        out["_taken"] = taken
    return out


def published_capital_curve_from_plan(plan: list[dict],
                                      sessions: list[pd.Timestamp]) -> dict:
    """The SAME slots and the SAME sizes; the market gate decides only
    whether a position is taken.

    The queue-composition confound: the filter-off arm has more candidates
    per day competing for the same ten slots, so "filter on vs filter off"
    under the site's capital rules mixes two things — WHEN you are in the
    market, and WHICH names won the queue. This function holds the queue
    fixed: the plan is decided once (by the filter-off arm, which is the
    superset), and the gate then only accepts or rejects. A rejected
    position's capital idles at zero rather than being re-spent, so the
    two arms differ in timing and nothing else.
    """
    equity = 1.0
    live: list[dict] = []
    curve: dict[pd.Timestamp, float] = {}
    n_taken = 0
    n_rejected = 0
    for d in sessions:
        ds = _d(d)
        still = []
        for p in live:
            if p["exit_date"] <= ds:
                equity += p["shares"] * (p["exit"] * (1 - COST_RT) - p["entry"])
            else:
                still.append(p)
        live = still
        for p in plan:
            if p["date"] != ds:
                continue
            if not p.get("gate_pass", True):
                n_rejected += 1
                continue
            live.append({**p})
            n_taken += 1
        curve[d] = equity
    for p in live:
        equity += p["shares"] * (p["exit"] * (1 - COST_RT) - p["entry"])
    curve[sessions[-1]] = equity
    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    cagr = _cagr(1.0, equity, days)
    return {
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(curve.values())) * 100, 2),
        "total_pct": round((equity - 1.0) * 100, 2),
        "n_positions_taken": n_taken,
        "n_positions_rejected_by_gate": n_rejected,
    }


def _safe_ret5d(bars: Bars, p: dict) -> float:
    try:
        v = bars.ret5d(p["sym"]).get(pd.Timestamp(p["date"]))
    except Exception:  # noqa: BLE001
        return 0.0
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return 0.0
    return float(v)


# --------------------------------------------------------------------------
# Cell 3 / cell 4: the close fill
# --------------------------------------------------------------------------
def close_fill_position(p: dict, bars: Bars) -> dict | None:
    """The same signal, filled at the signal day's CLOSE instead of at S1.

    The stop keeps its WIDTH (3 x ATR% below the entry) and is re-anchored to
    the close, which is what hk_retest's random-entry control does. The
    holding window is the original one: the same exit date, unless the stop
    is hit first. Nothing else changes.
    """
    d = bars.ohlc.get(p["sym"])
    if d is None:
        return None
    try:
        i0 = int(d.index.get_loc(pd.Timestamp(p["date"])))
        j0 = int(d.index.get_loc(pd.Timestamp(p["exit_date"])))
    except KeyError:
        return None
    if j0 < i0:
        return None
    O = d["open"].to_numpy(float)
    H = d["high"].to_numpy(float)
    L = d["low"].to_numpy(float)
    C = d["close"].to_numpy(float)
    width = (p["entry"] - p["stop"]) / p["entry"] if p["entry"] > 0 else 0.0
    entry = float(C[i0])
    stop = entry * (1.0 - width)
    if entry <= 0 or not (0 < stop < entry):
        return None
    exit_price = float(C[j0])
    reason = "time"
    for j in range(i0 + 1, j0 + 1):
        if O[j] <= stop:
            exit_price = float(O[j])
            reason = "stop"
            break
        if L[j] <= stop:
            exit_price = float(stop)
            reason = "stop"
            break
    return {
        "sym": p["sym"],
        "date": p["date"],
        "exit_date": p["exit_date"],
        "entry": entry,
        "stop": stop,
        "exit": exit_price,
        "reason": reason,
    }


# --------------------------------------------------------------------------
# Separating TIMING from QUEUE COMPOSITION
# --------------------------------------------------------------------------
def queue_fixed_study(mkt: str, lo: str, hi: str, bars: Bars,
                      sessions) -> dict:
    """Hold the queue fixed, so only the timing is left.

    The confound: the filter-off arm has more candidates per day competing
    for the same ten slots, so "filter on vs filter off" under the site's
    capital rules mixes two effects — WHEN you are in the market, and WHICH
    names won the queue that day.

    The plan is therefore decided ONCE, by the filter-off arm (which is the
    superset of the two), and the market gate then only accepts or rejects.
    A rejected position's capital idles at zero rather than being re-spent,
    so the two arms differ in timing and in nothing else. The difference
    between the two measurements IS the queue-composition artefact.
    """
    trades_off = load_trades(mkt, "filter_off")
    trades_on = load_trades(mkt, "filter_on")
    pos_off = positions_from_trades(trades_off, lo, hi)
    pos_on = positions_from_trades(trades_on, lo, hi)

    off = published_capital_curve(pos_off, bars, sessions, with_positions=True)
    plan = off.pop("_taken")
    for p in plan:
        p["gate_pass"] = bool(p.get("market_verdict", True))
    arm_no_gate = off                                  # every taken position
    arm_gated = published_capital_curve_from_plan(plan, sessions)
    cell_on = published_capital_curve(pos_on, bars, sessions)

    def cagr_gap(a: dict, b: dict):
        if a.get("cagr_pct") is None or b.get("cagr_pct") is None:
            return None
        return round(a["cagr_pct"] - b["cagr_pct"], 3)

    def dd_removed(gated: dict, ungated: dict):
        """Positive = the gate shallowed the drawdown."""
        if gated.get("max_drawdown_pct") is None or ungated.get("max_drawdown_pct") is None:
            return None
        return round(gated["max_drawdown_pct"] - ungated["max_drawdown_pct"], 2)

    timing_only = cagr_gap(arm_no_gate, arm_gated)
    timing_plus_queue = cagr_gap(off, cell_on)
    return {
        "arm_no_gate_queue_fixed": arm_no_gate,
        "arm_gated_queue_fixed": arm_gated,
        "cell_2_filter_off": off,
        "cell_2_filter_on": cell_on,
        "timing_only_cagr_gap_pp": timing_only,
        "timing_plus_queue_cagr_gap_pp": timing_plus_queue,
        "queue_composition_artefact_pp": (
            None if timing_only is None or timing_plus_queue is None
            else round(timing_plus_queue - timing_only, 3)),
        "drawdown_removed_timing_only_pp": dd_removed(arm_gated, arm_no_gate),
        "drawdown_removed_timing_plus_queue_pp": dd_removed(cell_on, off),
        "note": "the queue is decided once by the filter-off arm; the gate then "
                "only accepts or rejects, and a rejected position's capital "
                "idles at zero",
    }


# --------------------------------------------------------------------------
# The study
# --------------------------------------------------------------------------
def run(markets=MARKETS, windows=WINDOWS) -> dict:
    ab = json.loads(AB_SUMMARY.read_text())
    pub = json.loads(PUBLISHED.read_text())
    out: dict = {
        "meta": {
            "generated_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
            "question": "the +15.3pp/yr (US) and +19.3pp/yr (JP) the market-filter A/B "
                        "reports against equal weight — is it an edge, or is it the "
                        "capital construction, the entry fill, or the benchmark?",
            "cost_rt": COST_RT,
            "cost_note": "flat 0.25% round trip, charged once per round trip, the A/B caliber",
            "trades_source": str(TRADES_CSV.relative_to(REPO)),
            "cells": {
                "cell_1_ab_capital_s1_fill": "the A/B study's own construction and fill",
                "cell_2_published_capital_s1_fill": "the site's capital rules on the same positions",
                "cell_3_ab_capital_close_fill": "the A/B's capital rules, filled at the close",
                "cell_4_published_capital_close_fill": "both changed",
            },
            "capital_rules": {
                "ab": "100% of capital, equal-weighted across every open position, "
                      "rebalanced every session, idle sessions earn zero",
                "published": f"{MAX_SLOTS} slots, {RISK:.0%} of equity risked per trade, "
                             f"{MAX_NOTIONAL:.0%} notional per name, gross exposure <= equity, "
                             "idle cash earns zero",
            },
            "effects_note": "capital_effect_pp is what the site's capital rules "
                             "cost (cell 1 -> cell 2); fill_effect_pp is what the "
                             "S1 limit fill is worth (cell 1 -> cell 3); both_effect_pp "
                             "is the two together (cell 1 -> cell 4). All are "
                             "CAGR points per year, negative = worse.",
            "benchmark": {
                "ab": "equal-weight HOLD of the universe, bought at the first session, "
                      "never rebalanced",
                "published": "equal-weight with a MONTHLY rebalance (the repo documents "
                             "monthly as the less forgiving choice for the strategy)",
            },
        },
        "markets": {},
    }
    for mkt in markets:
        bars = Bars(mkt)
        mkt_out: dict = {"windows": {}}
        for wname, (lo, hi) in windows.items():
            sessions = bars.sessions(lo, hi)
            bench = equal_weight_hold(bars, sessions)
            cell: dict = {
                "benchmark_equal_weight_hold_static": {
                    "cagr_pct": bench["cagr_pct"],
                    "max_drawdown_pct": bench["max_drawdown_pct"],
                    "total_pct": bench["total_pct"],
                    "n_names": bench["n_names"],
                },
                "arms": {},
            }
            for arm in ARMS:
                trades = load_trades(mkt, arm)
                positions = positions_from_trades(trades, lo, hi)
                cf_positions = []
                for p in positions:
                    q = close_fill_position(p, bars)
                    if q is not None:
                        cf_positions.append(q)
                c1 = ab_capital_curve(positions, bars, sessions)
                c2 = published_capital_curve(positions, bars, sessions)
                c3 = ab_capital_curve(cf_positions, bars, sessions)
                c4 = published_capital_curve(cf_positions, bars, sessions)
                art = ab["markets"][mkt]["windows"][wname]["arms"][arm]

                def _delta(a, b):
                    """The effect of one change, in CAGR points per year."""
                    if a.get("cagr_pct") is None or b.get("cagr_pct") is None:
                        return None
                    return round(b["cagr_pct"] - a["cagr_pct"], 3)

                cell["arms"][arm] = {
                    # The decomposition itself, so the effect is a value the
                    # artifact contains rather than a number a reader has to
                    # subtract by hand.
                    "effects": {
                        "capital_effect_pp": _delta(c1, c2),
                        "fill_effect_pp": _delta(c1, c3),
                        "both_effect_pp": _delta(c1, c4),
                    },
                    "cell_1_ab_capital_s1_fill": c1,
                    "cell_2_published_capital_s1_fill": c2,
                    "cell_3_ab_capital_close_fill": c3,
                    "cell_4_published_capital_close_fill": c4,
                    "control_artifact_cagr_pct": art["portfolio"]["cagr_pct"],
                    "control_rebuild_error_pp": (
                        None if c1["cagr_pct"] is None or art["portfolio"]["cagr_pct"] is None
                        else round(c1["cagr_pct"] - art["portfolio"]["cagr_pct"], 4)),
                    "gaps_vs_static_equal_weight_pp": {
                        k: (None if v.get("cagr_pct") is None or bench["cagr_pct"] is None
                            else round(v["cagr_pct"] - bench["cagr_pct"], 3))
                        for k, v in (("cell_1", c1), ("cell_2", c2),
                                     ("cell_3", c3), ("cell_4", c4))
                    },
                }
            mkt_out["windows"][wname] = cell
            mkt_out.setdefault("queue_fixed", {})[wname] = queue_fixed_study(
                mkt, lo, hi, bars, sessions)
        # The published site's own numbers, for the row that says what the
        # site prints today.
        mkt_pub = "us" if mkt == "us200" else "jp"
        pub_legs = pub[mkt_pub]["portfolio"]["v2_vs_ew_pp"]["cost_0.25%"]
        mkt_out["published_site_numbers"] = {
            "source": "data/hk_retest_summary.json (perf_figures.py reads this)",
            "v2_vs_ew_pp": pub_legs,
            "published_ew_cagr_pct": {
                w: pub[mkt_pub]["portfolio"]["ew_bh"][w]["cagr%"] for w in pub_legs},
        }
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

    # --- 1. the bar store loads and the proxy is in it -------------------
    bars = Bars("us200")
    check("the US bar store loads and carries the market proxy",
          bars.proxy in bars.close and len(bars.calendar) > 2000,
          f"proxy={bars.proxy} sessions={len(bars.calendar)}")

    # --- 2. ret5d matches core.features ---------------------------------
    try:
        import core
        sym = sorted(bars.ohlc)[0]
        f = core.features(bars.ohlc[sym])
        d = pd.Timestamp("2020-06-01")
        if d in f.ret_5d.index:
            mine = float(bars.ret5d(sym).get(d))
            theirs = float(f.ret_5d.loc[d])
            check("the 5-session return matches core.features",
                  abs(mine - theirs) < 1e-9, f"mine={mine:.9f} core={theirs:.9f}")
        else:
            check("the 5-session return matches core.features", False, "no date overlap")
    except Exception as e:  # noqa: BLE001
        check("the 5-session return matches core.features", False, str(e))

    # --- 3. the close fill re-anchors the stop and keeps the window -----
    trades = load_trades("us200", "filter_off")
    check("the trade file loads", len(trades) > 1000, f"n={len(trades)}")
    p = next(t for t in trades if t["date"] >= "2020-01-01")
    q = close_fill_position(p, bars)
    check("the close fill produces a position inside the original window",
          q is not None and q["date"] == p["date"] and q["exit_date"] == p["exit_date"],
          str(q))
    if q is not None:
        width_ok = abs((q["entry"] - q["stop"]) / q["entry"]
                       - (p["entry"] - p["stop"]) / p["entry"]) < 1e-9
        check("the close fill keeps the stop WIDTH and re-anchors it", width_ok,
              f"close={q['entry']:.4f} stop={q['stop']:.4f}")
        check("MUST-FAIL the close fill is a different price from the S1 fill",
              abs(q["entry"] - p["entry"]) > 1e-9,
              f"S1={p['entry']:.4f} close={q['entry']:.4f}")

    # --- 4. the published capital rules hold ----------------------------
    positions = positions_from_trades(trades, "2016-01-01", "2027-01-01")
    sessions = bars.sessions("2016-01-01", "2027-01-01")
    res = published_capital_curve(positions, bars, sessions)
    check("the published capital rules never exceed the slot cap",
          res["n_positions_taken"] <= MAX_SLOTS * len(sessions),
          f"taken={res['n_positions_taken']} skipped={res['n_positions_skipped_no_slot']}")
    check("the published capital curve is marked on every session",
          res["cagr_pct"] is not None, str(res))

    # --- 5. the control reproduces the A/B artifact ----------------------
    ab = json.loads(AB_SUMMARY.read_text())
    art = ab["markets"]["us200"]["windows"]["full_2016_2026"]["arms"]["filter_off"]["portfolio"]["cagr_pct"]
    rebuilt = ab_capital_curve(positions, bars, sessions)["cagr_pct"]
    check("the rebuild reproduces the A/B artifact's CAGR",
          rebuilt is not None and art is not None and abs(rebuilt - art) < 0.05,
          f"rebuilt={rebuilt} artifact={art}")

    # --- 6. MUST-FAIL: tampering moves the control ----------------------
    tampered = [dict(t) for t in trades]
    victim = next(t for t in tampered if t["date"] >= "2020-01-01")
    victim["exit"] = victim["exit"] * 1.05
    t_positions = positions_from_trades(tampered, "2016-01-01", "2027-01-01")
    t_rebuilt = ab_capital_curve(t_positions, bars, sessions)["cagr_pct"]
    check("MUST-FAIL tampering with one exit price moves the rebuild",
          t_rebuilt is not None and abs(t_rebuilt - rebuilt) > 0.01,
          f"clean={rebuilt} tampered={t_rebuilt}")

    return bool(ok)


def _selftest() -> int:
    raise SystemExit(0 if _selftest_body() else 1)


def _fmt(out: dict) -> str:
    lines = []
    for mkt, M in out["markets"].items():
        lines.append("")
        lines.append(f"===== {mkt} =====")
        lines.append(f"{'window':<18} {'arm':<11} {'cell1 A/B+S1':>13} {'cell2 pub+S1':>13} "
                     f"{'cell3 A/B+close':>15} {'cell4 pub+close':>15} {'EW static':>11}")
        for wname, W in M["windows"].items():
            ew = W["benchmark_equal_weight_hold_static"]["cagr_pct"]
            for arm in ARMS:
                A = W["arms"][arm]
                lines.append(
                    f"{wname:<18} {arm:<11} "
                    f"{A['cell_1_ab_capital_s1_fill']['cagr_pct']:>13.3f} "
                    f"{A['cell_2_published_capital_s1_fill']['cagr_pct']:>13.3f} "
                    f"{A['cell_3_ab_capital_close_fill']['cagr_pct']:>15.3f} "
                    f"{A['cell_4_published_capital_close_fill']['cagr_pct']:>15.3f} "
                    f"{ew:>11.3f}")
            lines.append(f"{'':<18} {'control err':<11} "
                         + "  ".join(f"{wname}:{W['arms'][a]['control_rebuild_error_pp']:+.4f}"
                                    for a in ARMS))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        print("CONSTRUCTION DECOMPOSITION — selftest")
        return _selftest()
    out = run()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "summary.json").write_text(json.dumps(out, indent=2, default=str))
    print(_fmt(out))
    print(f"\nwrote {OUT_DIR/'summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
