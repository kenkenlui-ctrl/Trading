#!/usr/bin/env python3
"""market_filter_ab.py — the market filter, measured ON against OFF.

RESEARCH ONLY. Nothing here is imported by a production build path, no
production file is modified, and nothing here is deployed or pushed.

THE QUESTION
    The v2 rule publishes long-only plans. The published rule text also
    lists a market filter: the market index must be above its own 200-day
    MA or the market publishes nothing. This module answers with numbers
    what that filter is worth, on exactly the bars, with exactly the same
    rule, at exactly the same cost.

THE ONLY DIFFERENCE BETWEEN THE TWO ARMS
    Both arms call executability.rerun_v2() — the same function that
    reproduces the frozen baseline the site quotes. The single flipped
    condition is the market gate. Everything else — the screen (T-1 close
    above MA200, MA200 slope positive, ATR% under 6%, 20d box width under
    35%), the entry (limit buy at S1; the session opens above S1, trades
    down to S1 and closes at or above it), the stop (S1 x (1 - 3 x ATR%)),
    the exit (the close of the 10th session after the fill), the glitch
    mask and the bar store — is identical by construction, not by
    agreement.

    Two separate implementations of the rule would measure the difference
    between the two implementations instead of the difference between the
    two arms. So there is one implementation and one switch.

COST
    0.25% round trip, flat, for BOTH markets. This is NOT the site's own
    caliber (core.cost_rt "site" = us200 0.05%, jp200 0.10%): a flat
    0.25% puts the two markets on ONE cost footing, which is the only way
    to compare them, and it is the conservative side for the US. The
    per-trade table charges it as a flat subtraction from the gross
    return: net = gross - 0.0025.

THE PORTFOLIO
    A per-trade average cannot answer "did the filter make the money
    better", because the filter changes WHICH trades exist and WHEN they
    overlap. So the study also builds a portfolio, and states its
    construction in full, because a portfolio number without its
    construction is a rumour:

      * One position per trade. A symbol already held is not re-entered,
        so the portfolio holds at most one position per symbol — the live
        product cannot hold the same name twice either.
      * On any session the portfolio's return is the EQUAL-WEIGHTED
        AVERAGE of the returns of the positions open on that session. A
        position that opens on the session contributes from its entry
        price (S1); a position that closes contributes its actual exit
        price.
      * Those session returns compound into an equity curve.
      * The flat 0.25% is charged ONCE per round trip, on the position's
        ENTRY session, and the entry-session return is scaled so the
        position's compounded total is EXACTLY gross - 0.0025 — the same
        number the per-trade table reports. So the two tables reconcile
        position by position; nothing is approximated away.
      * Annualisation is by CALENDAR time: (E_end/E_start)^(365.25/days)
        - 1. Not by session count: the two markets do not share a
        calendar, and a "per 252 sessions" annualisation would silently
        annualise the Japanese market on the American one.

THE BENCHMARK
    "Equal-weight hold": the market's universe bought equally at the
    window's first session and held to its last, each name carrying 1/N
    of the capital, marked daily. That is the comparison a reader wants —
    the strategy's portfolio against simply owning the same market. The
    market index's own buy-and-hold is reported alongside as a second
    reference, because it is the series the filter reads.

WINDOWS
    2016-26 (full), 2016-20, 2021-26. The window bounds are CALENDAR
    bounds; the bar store decides where the data actually starts, and the
    measured span is reported with every number, so a window can never
    claim more history than the store holds.

Usage:
    python3 scripts/research/market_filter_ab.py --selftest
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import executability as E                                  # noqa: E402
from bt_clean import bars_dir, load as load_clean          # noqa: E402

# The cost Kenneth specified: 0.25% round trip, both markets, flat.
COST_RT = 0.0025

MARKETS = ("us200", "jp200")
WINDOWS = {
    "full_2016_2026": ("2016-01-01", "2027-01-01"),
    "early_2016_2020": ("2016-01-01", "2021-01-01"),
    "late_2021_2026": ("2021-01-01", "2027-01-01"),
}
WINDOW_LABELS = {
    "full_2016_2026": "2016-26 (full)",
    "early_2016_2020": "2016-20",
    "late_2021_2026": "2021-26",
}
ARMS = ("filter_on", "filter_off")


def _d(ts) -> str:
    return ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10]


class MarketBars:
    """One market's bar store: closes, the market calendar and the verdicts.

    The calendar is the MARKET PROXY's own sessions (SPY for the US,
    1306.T for Japan). It is the same series the filter reads, so the
    portfolio's sessions and the filter's verdicts are on one clock.
    """

    def __init__(self, mkt: str):
        self.mkt = mkt
        self.closes: dict[str, pd.Series] = {}
        for s in E.symbol_for_market(mkt):
            d = load_clean(bars_dir() / f"{s}.json")
            if d is None or len(d) < 2:
                continue
            self.closes[s] = d["close"].astype(float)
        proxy = E.MARKETS[mkt]
        if proxy not in self.closes:
            raise SystemExit(f"market proxy {proxy} is not in the bar store")
        self.proxy = proxy
        self.calendar = self.closes[proxy].index
        self.verdicts = E.market_verdicts(mkt)

    def sessions(self, lo: str, hi: str) -> list[pd.Timestamp]:
        return [d for d in self.calendar if lo <= _d(d) < hi]

    def close_matrix(self, sessions) -> pd.DataFrame:
        """Closes on the given sessions, forward-filled.

        Forward-fill is the standard treatment for a session a name did not
        trade: its last known close is its value. Every name in this store
        has a bar at the store's last session, so nothing is carried to a
        delisting here.
        """
        df = pd.DataFrame({s: c.reindex(sessions) for s, c in self.closes.items()},
                          index=sessions)
        return df.ffill()


# --------------------------------------------------------------------------
# The arms
# --------------------------------------------------------------------------
def trades_for(mkt: str, use_market_filter: bool,
               mask_all: dict | None = None) -> list[dict]:
    """The trades for one market and one arm.

    Both arms come out of the same rerun_v2() call path; the only switch is
    the market gate. This wrapper exists so the arm is named once and
    nowhere else.
    """
    trades, _cands, _excluded = E.rerun_v2(
        mkt, mask_all=mask_all, collect_candidates=False,
        use_market_filter=use_market_filter)
    return trades


def per_trade_stats(trades: list[dict], lo: str, hi: str) -> dict:
    """Per-trade stats for one market, one arm, one window.

    net = gross - COST_RT, the flat round trip. The site caliber is not
    used: a per-market fee would make the two markets incomparable, which
    is the whole point of the flat 0.25%.
    """
    rows = [t for t in trades if lo <= t["date"] < hi]
    net = np.array([t["gross"] - COST_RT for t in rows], dtype=float)
    if len(net) == 0:
        return {"n": 0, "win_pct": None, "avg_net_pct": None,
                "median_net_pct": None, "pf": None, "sum_net_pct": None}
    wins = net[net > 0]
    losses = net[net <= 0]
    pf = (float(wins.sum() / abs(losses.sum()))
          if len(losses) and losses.sum() != 0 else None)
    return {
        "n": int(len(net)),
        "win_pct": round(float((net > 0).mean() * 100), 2),
        "avg_net_pct": round(float(net.mean() * 100), 3),
        "median_net_pct": round(float(np.median(net) * 100), 3),
        "pf": round(pf, 3) if pf is not None else None,
        "sum_net_pct": round(float(net.sum() * 100), 2),
    }


# --------------------------------------------------------------------------
# The portfolio
# --------------------------------------------------------------------------
def positions_from_trades(trades: list[dict], lo: str, hi: str) -> list[dict]:
    """The positions the portfolio holds: one per symbol, never overlapping.

    The frozen engine books a trade for every qualifying session, so the
    same symbol can appear several times with overlapping holding windows.
    A portfolio cannot hold the same name twice, so the portfolio keeps
    the first of an overlapping run and skips the rest. The per-trade
    table still reports EVERY trade the engine booked, because that is
    the number the site publishes; the two counts are reported separately
    and never mixed.
    """
    by_sym: dict[str, list[dict]] = {}
    for t in trades:
        if not (lo <= t["date"] < hi):
            continue
        by_sym.setdefault(t["sym"], []).append(t)
    out: list[dict] = []
    for _sym, ts in by_sym.items():
        ts.sort(key=lambda t: t["date"])
        prev_exit = None
        for t in ts:
            if prev_exit is not None and t["date"] <= prev_exit:
                continue
            out.append(t)
            prev_exit = t["exit_date"]
    out.sort(key=lambda t: (t["date"], t["sym"]))
    return out


def position_returns(position: dict, closes: dict[str, pd.Series]) -> list[tuple]:
    """One position's daily return path, as [(session, return), ...].

    The entry session's return is measured from the entry price (S1), not
    from the previous close: that is the price the position was actually
    bought at. The exit session's return is measured from the previous
    close to the actual exit price (the stop, or the close of the exit
    session). The flat round trip is charged once, on the entry session.
    """
    c = closes.get(position["sym"])
    if c is None:
        return []
    i_date = pd.Timestamp(position["date"])
    j_date = pd.Timestamp(position["exit_date"])
    idx = c.index
    try:
        i0 = int(idx.get_loc(i_date))
        j0 = int(idx.get_loc(j_date))
    except KeyError:
        return []
    s1 = float(position["entry"])
    xp = float(position["exit"])
    if s1 <= 0:
        return []
    out: list[tuple] = []
    if j0 == i0:
        raw = [(idx[i0], xp / s1 - 1.0)]
    else:
        raw = [(idx[i0], float(c.iloc[i0]) / s1 - 1.0)]
        for t in range(i0 + 1, j0):
            raw.append((idx[t], float(c.iloc[t]) / float(c.iloc[t - 1]) - 1.0))
        raw.append((idx[j0], xp / float(c.iloc[j0 - 1]) - 1.0))

    # The flat round trip is charged on the ENTRY session, and the
    # entry-session return is SCALED so the position's compounded total
    # is exactly gross - COST_RT — the same number the per-trade table
    # reports. Scaling rather than subtracting keeps the two tables
    # reconcilable position by position: a cost that rides inside the
    # compounding would otherwise leave a cross term of 0.0025 x (the
    # entry-to-exit move) on every trade.
    full = 1.0
    for _d, r in raw:
        full *= (1.0 + r)
    rest = 1.0
    for _d, r in raw[1:]:
        rest *= (1.0 + r)
    if full <= 0 or rest <= 0:
        return []
    target = full - COST_RT
    out.append((raw[0][0], target / rest - 1.0))
    out.extend(raw[1:])
    return out


def portfolio_curve(positions: list[dict], closes: dict[str, pd.Series],
                    sessions: list[pd.Timestamp]) -> tuple[dict, float]:
    """The equity curve and the final equity of the equal-weight portfolio."""
    by_date: dict[pd.Timestamp, list[float]] = {}
    for p in positions:
        for d, r in position_returns(p, closes):
            by_date.setdefault(d, []).append(r)
    equity = 1.0
    curve: dict[pd.Timestamp, float] = {}
    for d in sessions:
        rs = by_date.get(d, [])
        r = float(np.mean(rs)) if rs else 0.0
        equity *= (1.0 + r)
        curve[d] = equity
    return curve, equity


def _cagr(equity_start: float, equity_end: float, days: int) -> float | None:
    if days <= 0 or equity_start <= 0 or equity_end <= 0:
        return None
    return (equity_end / equity_start) ** (365.25 / days) - 1.0


def portfolio_stats(positions: list[dict], closes: dict[str, pd.Series],
                    sessions: list[pd.Timestamp]) -> dict:
    """Portfolio stats for one window: the curve, the total and the CAGR."""
    if not sessions:
        return {"n_positions": len(positions), "n_sessions": 0, "start": None,
                "end": None, "years": None, "total_pct": None, "cagr_pct": None}
    curve, equity = portfolio_curve(positions, closes, sessions)
    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    total = equity - 1.0
    cagr = _cagr(1.0, equity, days)
    return {
        "n_positions": len(positions),
        "n_sessions": len(sessions),
        "start": _d(start),
        "end": _d(end),
        "years": round(days / 365.25, 3),
        "total_pct": round(total * 100, 2),
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(curve.values())) * 100, 2),
    }


def _max_dd(equities: list[float]) -> float:
    peak = -1.0
    worst = 0.0
    for e in equities:
        peak = max(peak, e)
        if peak > 0:
            worst = min(worst, e / peak - 1.0)
    return worst


# --------------------------------------------------------------------------
# The benchmarks
# --------------------------------------------------------------------------
def equal_weight_hold(bars: MarketBars, sessions: list[pd.Timestamp]) -> dict:
    """Buy the universe equally at the first session, hold to the last."""
    if not sessions:
        return {"n_names": 0, "start": None, "end": None, "years": None,
                "total_pct": None, "cagr_pct": None, "max_drawdown_pct": None}
    mat = bars.close_matrix(sessions)
    first = mat.iloc[0]
    valid = first.notna() & (first > 0)
    n = int(valid.sum())
    if n == 0:
        return {"n_names": 0, "start": None, "end": None, "years": None,
                "total_pct": None, "cagr_pct": None, "max_drawdown_pct": None}
    shares = (1.0 / n) / first[valid]
    prices = mat[list(shares.index)]
    values = (shares * prices).sum(axis=1)
    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    cagr = _cagr(float(values.iloc[0]), float(values.iloc[-1]), days)
    return {
        "n_names": n,
        "start": _d(start),
        "end": _d(end),
        "years": round(days / 365.25, 3),
        "total_pct": round((float(values.iloc[-1]) / float(values.iloc[0]) - 1.0) * 100, 2),
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(values)) * 100, 2),
    }


def index_buy_hold(bars: MarketBars, sessions: list[pd.Timestamp]) -> dict:
    """The market proxy's own buy-and-hold over the same sessions."""
    if not sessions:
        return {"symbol": bars.proxy, "start": None, "end": None, "years": None,
                "total_pct": None, "cagr_pct": None, "max_drawdown_pct": None}
    c = bars.closes[bars.proxy].reindex(sessions).ffill()
    start, end = sessions[0], sessions[-1]
    days = int((end - start).days)
    p0, p1 = float(c.iloc[0]), float(c.iloc[-1])
    cagr = _cagr(p0, p1, days)
    return {
        "symbol": bars.proxy,
        "start": _d(start),
        "end": _d(end),
        "years": round(days / 365.25, 3),
        "total_pct": round((p1 / p0 - 1.0) * 100, 2),
        "cagr_pct": round(cagr * 100, 3) if cagr is not None else None,
        "max_drawdown_pct": round(_max_dd(list(c)) * 100, 2),
    }


def filter_on_fraction(bars: MarketBars, sessions: list[pd.Timestamp]) -> dict:
    """How much of the window the market filter actually allowed.

    A filter that was on 95% of the time cannot have done much; this is
    the first thing to know before reading any of its numbers.
    """
    if not sessions:
        return {"n_sessions": 0, "on_sessions": 0, "on_pct": None}
    on = sum(1 for d in sessions if bars.verdicts.get(_d(d)))
    return {"n_sessions": len(sessions), "on_sessions": on,
            "on_pct": round(on / len(sessions) * 100, 2)}


# --------------------------------------------------------------------------
# The study
# --------------------------------------------------------------------------
def study(markets=MARKETS, windows=WINDOWS, mask_all: dict | None = None) -> dict:
    """Run both arms over every market and window and return the result.

    The two arms are computed from ONE call path; the arm label is the
    only thing that differs between them.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if mask_all is None:
        mask_all = E.load_mask()
    out: dict = {
        "meta": {
            "generated_at": datetime.now(ZoneInfo("Asia/Hong_Kong")).isoformat(timespec="seconds"),
            "cost_rt": COST_RT,
            "cost_note": "flat 0.25% round trip, both markets, charged once per round trip",
            "bars_dir": str(bars_dir()),
            "rule": "v2 long: limit BUY at S1, close-hold confirmation, stop S1x(1-3xATR%), "
                    "exit at the close of the 10th session after the fill",
            "arm_difference": "the single flipped condition is the market gate "
                              "(scripts/v2engine/market_filter.py); both arms run the same "
                              "executability.rerun_v2() call path",
            "portfolio_construction": "one position per symbol (no re-entry while held); each "
                                      "session's portfolio return is the equal-weighted average "
                                      "of the returns of the positions open on that session; "
                                      "daily returns compound; annualised by CALENDAR time",
            "windows": {k: {"lo": v[0], "hi": v[1], "label": WINDOW_LABELS[k]}
                        for k, v in windows.items()},
        },
        "markets": {},
    }
    trade_rows: list[dict] = []
    for mkt in markets:
        bars = MarketBars(mkt)
        arm_trades: dict[str, list[dict]] = {}
        for arm, use_filter in (("filter_on", True), ("filter_off", False)):
            arm_trades[arm] = trades_for(mkt, use_filter, mask_all)
        mkt_out: dict = {"windows": {}}
        for wname, (lo, hi) in windows.items():
            sessions = bars.sessions(lo, hi)
            bench_ew = equal_weight_hold(bars, sessions)
            bench_ix = index_buy_hold(bars, sessions)
            filt = filter_on_fraction(bars, sessions)
            # The cohort the filter REMOVED. Without it, "the filter costs
            # 5.6 points a year" is a number with no subject: the reader
            # cannot tell whether the filter removed rubbish or removed
            # money. The ONLY difference between the arms is the gate, so
            # every off-arm trade that the on-arm does not have was dropped
            # by the filter, and its own stats say what that cost.
            on_keys = {(t["sym"], t["date"]) for t in arm_trades["filter_on"]}
            removed_rows = [t for t in arm_trades["filter_off"]
                            if lo <= t["date"] < hi
                            and (t["sym"], t["date"]) not in on_keys]
            cell: dict = {"filter_coverage": filt,
                          "benchmark_equal_weight_hold": bench_ew,
                          "benchmark_index_buy_hold": bench_ix,
                          "trades_removed_by_filter": per_trade_stats(
                              removed_rows, lo, hi),
                          "arms": {}}
            for arm in ARMS:
                trades = arm_trades[arm]
                pts = per_trade_stats(trades, lo, hi)
                positions = positions_from_trades(trades, lo, hi)
                pf = portfolio_stats(positions, bars.closes, sessions)
                pf["n_trades_booked"] = pts["n"]
                pf["n_overlap_skipped"] = pts["n"] - len(positions)
                gap_ew = (None if pf["cagr_pct"] is None or bench_ew["cagr_pct"] is None
                          else round(pf["cagr_pct"] - bench_ew["cagr_pct"], 3))
                gap_ix = (None if pf["cagr_pct"] is None or bench_ix["cagr_pct"] is None
                          else round(pf["cagr_pct"] - bench_ix["cagr_pct"], 3))
                cell["arms"][arm] = {"per_trade": pts, "portfolio": pf,
                                      "gap_vs_equal_weight_hold_pp": gap_ew,
                                      "gap_vs_index_buy_hold_pp": gap_ix}
            on = cell["arms"]["filter_on"]
            off = cell["arms"]["filter_off"]
            cell["arm_gap"] = {
                "cagr_pp": (None if on["portfolio"]["cagr_pct"] is None
                            or off["portfolio"]["cagr_pct"] is None
                            else round(on["portfolio"]["cagr_pct"]
                                       - off["portfolio"]["cagr_pct"], 3)),
                "avg_net_pp": (None if on["per_trade"]["avg_net_pct"] is None
                               or off["per_trade"]["avg_net_pct"] is None
                               else round(on["per_trade"]["avg_net_pct"]
                                          - off["per_trade"]["avg_net_pct"], 3)),
                "win_pp": (None if on["per_trade"]["win_pct"] is None
                           or off["per_trade"]["win_pct"] is None
                           else round(on["per_trade"]["win_pct"]
                                      - off["per_trade"]["win_pct"], 3)),
                "trades_dropped_by_filter": (off["per_trade"]["n"]
                                             - on["per_trade"]["n"]),
            }
            mkt_out["windows"][wname] = cell
        out["markets"][mkt] = mkt_out
        for arm, trades in arm_trades.items():
            for t in trades:
                trade_rows.append({"market": mkt, "arm": arm, "sym": t["sym"],
                                   "date": t["date"], "exit_date": t["exit_date"],
                                   "entry": t["entry"], "stop": t["stop"],
                                   "exit": t["exit"], "gross_pct": round(t["gross"] * 100, 4),
                                   "net_flat25_pct": round((t["gross"] - COST_RT) * 100, 4),
                                   "reason": t["reason"], "held": t["held"],
                                   "market_verdict": str(bars.verdicts.get(t["date"]))})
    out["trades"] = trade_rows
    return out


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _fake_closes(symbols: dict[str, list[float]],
                 dates: list[str]) -> dict[str, pd.Series]:
    idx = pd.to_datetime(dates)
    return {s: pd.Series(v, index=idx, dtype=float) for s, v in symbols.items()}


def _selftest_body() -> bool:
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        if not cond:
            ok = False
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))

    dates = [f"2024-01-{d:02d}" for d in range(1, 16)]

    # --- 1. the cost is charged, and the total is EXACT ------------------
    closes = _fake_closes({"AAA": [100.0] * 15}, dates)
    pos = {"sym": "AAA", "date": dates[0], "exit_date": dates[2],
           "entry": 100.0, "exit": 110.0}
    path = position_returns(pos, closes)
    compounded = 1.0
    for _sess, r in path:
        compounded *= (1.0 + r)
    gross = 110.0 / 100.0 - 1.0
    check("the position's compounded total is exactly gross - 0.0025",
          len(path) == 3 and abs(compounded - (1.0 + gross - COST_RT)) < 1e-12,
          f"compounded={compounded:.9f} expected={1.0 + gross - COST_RT:.9f}")
    # MUST-FAIL: the same position with NO round trip charged must differ.
    uncharged = 1.10
    check("MUST-FAIL a position with no round trip does not match",
          abs(uncharged - compounded) > 1e-9
          and abs((uncharged - compounded) - COST_RT) < 1e-9,
          f"charged={compounded:.9f} uncharged={uncharged:.9f}")

    # --- 2. the per-trade net is the flat subtraction --------------------
    trades = [{"date": "2024-01-01", "gross": 0.10},
              {"date": "2024-01-02", "gross": -0.05},
              {"date": "2024-01-03", "gross": 0.0}]
    st = per_trade_stats(trades, "2000-01-01", "2100-01-01")
    expect_avg = ((0.10 - COST_RT) + (-0.05 - COST_RT) + (0.0 - COST_RT)) / 3 * 100
    check("the per-trade net is the flat 0.25% subtraction",
          abs(st["avg_net_pct"] - round(expect_avg, 3)) < 1e-9
          and abs(st["win_pct"] - round(100.0 / 3, 2)) < 1e-9,
          str(st))

    # --- 3. one position per symbol, no overlap --------------------------
    mk = [
        {"sym": "AAA", "date": "2024-01-01", "exit_date": "2024-01-05"},
        {"sym": "AAA", "date": "2024-01-03", "exit_date": "2024-01-08"},   # overlaps
        {"sym": "AAA", "date": "2024-01-09", "exit_date": "2024-01-12"},  # after the first ends
        {"sym": "BBB", "date": "2024-01-02", "exit_date": "2024-01-06"},
    ]
    ps = positions_from_trades(mk, "2024-01-01", "2024-12-31")
    check("a symbol already held is not re-entered",
          len(ps) == 3
          and sorted((p["sym"], p["date"]) for p in ps)
          == [("AAA", "2024-01-01"), ("AAA", "2024-01-09"), ("BBB", "2024-01-02")],
          str([(p["sym"], p["date"]) for p in ps]))

    # --- 4. the portfolio is EQUAL weighted ------------------------------
    # AAA doubles over one session; BBB is flat. An equal-weight portfolio
    # must show HALF of that, not all of it.
    closes2 = _fake_closes({"AAA": [100.0, 200.0], "BBB": [100.0, 100.0]},
                            ["2024-01-01", "2024-01-02"])
    pa = {"sym": "AAA", "date": "2024-01-01", "exit_date": "2024-01-02",
          "entry": 100.0, "exit": 200.0}
    pb = {"sym": "BBB", "date": "2024-01-01", "exit_date": "2024-01-02",
          "entry": 100.0, "exit": 100.0}
    sess = [pd.Timestamp("2024-01-01"), pd.Timestamp("2024-01-02")]
    ra = dict(position_returns(pa, closes2))
    rb = dict(position_returns(pb, closes2))
    expect = ((1.0 + (ra[sess[0]] + rb[sess[0]]) / 2.0)
              * (1.0 + (ra[sess[1]] + rb[sess[1]]) / 2.0))
    _curve, eq = portfolio_curve([pa, pb], closes2, sess)
    check("the portfolio weights every open position equally",
          abs(eq - expect) < 1e-12, f"equity={eq:.9f}")
    # MUST-FAIL: the equal-weighted portfolio must NOT be the AAA-only curve.
    _c2, eq_a = portfolio_curve([pa], closes2, sess)
    check("MUST-FAIL an equal-weight portfolio is not the single-name portfolio",
          abs(eq_a - eq) > 1e-6, f"one-name={eq_a:.6f} two-name={eq:.6f}")

    # --- 5. the annualisation is by CALENDAR time ------------------------
    c1 = _cagr(1.0, 2.0, 365)
    check("a doubling over one calendar year annualises to about 100%",
          abs(c1 - (2.0 ** (365.25 / 365) - 1.0)) < 1e-12
          and abs(c1 - 1.0) < 0.01, f"cagr={c1:.6f}")

    # --- 6. the equal-weight hold is an equal-weight hold ----------------
    class _FakeBars:
        closes = _fake_closes({"A": [100.0, 110.0], "B": [100.0, 100.0]},
                               ["2024-01-01", "2024-01-02"])
        proxy = "A"

        def close_matrix(self, sessions):
            df = pd.DataFrame({s: c.reindex(sessions) for s, c in self.closes.items()},
                              index=sessions)
            return df.ffill()
    ew = equal_weight_hold(_FakeBars(), sess)
    check("the equal-weight hold splits the capital evenly",
          ew["n_names"] == 2 and abs(ew["total_pct"] - 5.0) < 1e-6,
          str(ew))

    return bool(ok)


def _selftest() -> int:
    raise SystemExit(0 if _selftest_body() else 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        print("MARKET FILTER A/B — selftest")
        return _selftest()
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
