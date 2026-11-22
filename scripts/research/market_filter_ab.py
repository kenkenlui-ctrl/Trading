#!/usr/bin/env python3
"""market_filter_ab.py — the market filter, measured ON against OFF.

RESEARCH ONLY. Nothing here is imported by a production build path, no
production file is modified, and nothing here is deployed or pushed.

THE QUESTION
    The v2 rule publishes long-only plans. The published rule text also
    lists a market filter: the market index must be above its own 200-day
    MA or the market publishes nothing. What is that filter worth?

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

WHAT THE FILTER IS, AND THEREFORE WHERE IT IS JUDGED
    A market filter is a TIMING decision. It does not choose a better
    trade; it decides WHEN to be in the market at all. So it is judged on
    the PORTFOLIO: the annualised gap against holding the market, the
    maximum drawdown, and the years it was in the market against the
    years it sat out.

    The two arms' PER-TRADE numbers are NOT the filter's value and must
    not be compared across the arms. The arms hold different books by
    construction — the filter chose not to take some trades — so a
    difference between their per-trade averages measures the SELECTION,
    not the edge of the rule. The only per-trade comparison that is
    apples-to-apples is the OVERLAP: the trades BOTH arms took. The
    trades the filter chose not to take are not wins and not losses;
    they are a decision to sit out, and the portfolio is where that
    decision is judged.

COST
    0.25% round trip, flat, for BOTH markets. This is NOT the site's own
    caliber (core.cost_rt "site" = us200 0.05%, jp200 0.10%): a flat
    0.25% puts the two markets on ONE cost footing, which is the only way
    to compare them, and it is the conservative side for the US. The
    per-trade table charges it as a flat subtraction from the gross
    return: net = gross - 0.0025.

NO LOOK-AHEAD — THE CONTRACT, AND HOW IT IS PROVED
    The index's 200-day MA must be read on the signal day's T-1 value,
    never on the entry day's close. The live product reads it in
    build_v2_signals._read_index: the index series whose LAST bar is the
    last CLOSED session, and the verdict is that close against its own
    200-day MA (which includes it).

    The frozen engine reads the same rule through
    market_filter.session_verdicts(), which is keyed by the signal row
    and uses close.shift(1) — so the verdict dated D is computed from
    closes up to D-1 and never from D or later. The engine's row D is
    the live plan's session D-1 plus its entry session, which is why the
    gate is read on the entry row.

    Four checks prove it, and three of them are MUST-FAIL checks (each one
    asserts that a TAMPERED input changes the answer, so a check that
    cannot fail proves nothing):
      1. verdict(D) == live_verdict of the index TRUNCATED so its last bar
         is D-1, repaired the way refresh repairs it — i.e. exactly what
         refresh computes, on the same data;
      2. plant a bear move in the future and re-derive: every verdict
         BEFORE the planted move must be bit-identical;
      3. the planted move MUST move some later verdict, or check 2 is
         vacuous;
      4. on a glitch-free index the scale-glitch repair changes NO verdict.

    THE ONE FORWARD-LOOKING ELEMENT, STATED PLAINLY
        The scale-glitch repair has to SEE the recovery to know that a bar
        was served at 1/n of its true price — 1306.T was served at a tenth
        of its true price on 2026-03-30 and 2026-03-31, and Yahoo still
        serves it that way. So the repair looks forward. It is applied
        IDENTICALLY by the live path (build_v2_signals._read_index) and by
        the frozen gate, so the two cannot disagree — but it is a real
        forward dependency and it is pinned to that known data defect by
        check 4 rather than left open. Every other price in the rule is
        T-1 and nothing else.

THE PORTFOLIO
    A portfolio number without its construction is a rumour, so:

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
                    sessions: list[pd.Timestamp]) -> tuple[dict, float, dict]:
    """The equity curve, the final equity, and the per-session position count.

    The count is what says whether the arm was IN the market on a session,
    which is the thing a timing filter actually controls.
    """
    by_date = session_return_map(positions, closes)
    equity = 1.0
    curve: dict[pd.Timestamp, float] = {}
    for d in sessions:
        rs = by_date.get(d, [])
        r = float(np.mean(rs)) if rs else 0.0
        equity *= (1.0 + r)
        curve[d] = equity
    counts = {d: len(v) for d, v in by_date.items()}
    return curve, equity, counts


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
    curve, equity, counts = portfolio_curve(positions, closes, sessions)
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
    values, n = equal_weight_values(bars, sessions)
    if n == 0 or values.empty:
        return {"n_names": 0, "start": None, "end": None, "years": None,
                "total_pct": None, "cagr_pct": None, "max_drawdown_pct": None}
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

# --------------------------------------------------------------------------
# The overlap: the only per-trade comparison that is apples-to-apples
# --------------------------------------------------------------------------
def overlap_cohort(on_trades: list[dict], off_trades: list[dict],
                    lo: str, hi: str) -> tuple[list[dict], list[str]]:
    """The trades BOTH arms took, and any economics that disagree.

    The arms hold different books by construction, so a difference
    between their per-trade averages measures the SELECTION, not the edge
    of the rule. The trades both arms took are the only apples-to-apples
    comparison available — and because they are the same trades, their
    economics must be identical. Any difference is a defect in the arm
    construction and is returned as a list of problems.
    """
    on = {(t["sym"], t["date"]): t for t in on_trades
          if lo <= t["date"] < hi}
    off = {(t["sym"], t["date"]): t for t in off_trades
           if lo <= t["date"] < hi}
    shared = sorted(set(on) & set(off))
    problems: list[str] = []
    out: list[dict] = []
    for k in shared:
        a, b = on[k], off[k]
        if (a["entry"] != b["entry"] or a["exit"] != b["exit"]
                or abs(a["gross"] - b["gross"]) > 1e-12):
            problems.append(f"{k[0]}@{k[1]}: the two arms disagree on the trade")
            continue
        out.append(a)
    return out, problems


# --------------------------------------------------------------------------
# Time in the market
# --------------------------------------------------------------------------
def session_return_map(positions: list[dict], closes: dict[str, pd.Series]) -> dict:
    """session -> the returns of every position open on that session."""
    by_date: dict[pd.Timestamp, list[float]] = {}
    for p in positions:
        for d, r in position_returns(p, closes):
            by_date.setdefault(d, []).append(r)
    return by_date


def _yearly_returns(sessions: list[pd.Timestamp], curve: dict) -> dict[int, float]:
    """{year: return %} from an ordered {session: value} curve."""
    before: dict[pd.Timestamp, float] = {}
    prev = 1.0
    for d in sessions:
        before[d] = prev
        prev = curve[d]
    by_year: dict[int, list[pd.Timestamp]] = {}
    for d in sessions:
        by_year.setdefault(d.year, []).append(d)
    out: dict[int, float] = {}
    for year, ds in by_year.items():
        e0, e1 = before[ds[0]], curve[ds[-1]]
        out[year] = round((e1 / e0 - 1.0) * 100, 2) if e0 and e0 > 0 else None
    return out


def yearly_exposure(sessions: list[pd.Timestamp], curve: dict,
                    counts: dict, positions: list[dict]) -> list[dict]:
    """One row per calendar year: how much of the year the arm was in.

    A filter is a timing decision, so "which years was it out" is part of
    what it does, not a footnote.
    """
    returns = _yearly_returns(sessions, curve)
    by_year: dict[int, list[pd.Timestamp]] = {}
    for d in sessions:
        by_year.setdefault(d.year, []).append(d)
    rows: list[dict] = []
    for year, ds in sorted(by_year.items()):
        exposed = sum(1 for d in ds if counts.get(d, 0) > 0)
        opened = sum(1 for p in positions if pd.Timestamp(p["date"]).year == year)
        rows.append({
            "year": year,
            "sessions": len(ds),
            "exposure_sessions": exposed,
            "exposure_pct": round(exposed / len(ds) * 100, 1),
            "positions_opened": opened,
            "portfolio_return_pct": returns.get(year),
        })
    return rows


def equal_weight_values(bars: MarketBars, sessions: list[pd.Timestamp]):
    """The daily value of the equal-weight hold, starting at 1.0."""
    if not sessions:
        return pd.Series(dtype=float), 0
    mat = bars.close_matrix(sessions)
    first = mat.iloc[0]
    valid = first.notna() & (first > 0)
    n = int(valid.sum())
    if n == 0:
        return pd.Series(dtype=float), 0
    shares = (1.0 / n) / first[valid]
    prices = mat[list(shares.index)]
    return (shares * prices).sum(axis=1), n


# --------------------------------------------------------------------------
# What counts as the filter being useful — pre-registered
# --------------------------------------------------------------------------
VERDICT_CRITERIA = {
    "pre_registered": "2026-11-22, written before the numbers were read",
    "judged_at": "the PORTFOLIO, because a filter is a TIMING decision: it "
                 "decides WHEN to be in the market, not WHICH trade is good",
    "per_trade_rule": "the arms' per-trade numbers are NOT the filter's value "
                      "and are not compared across arms. Only the OVERLAP "
                      "cohort — the trades both arms took — is compared per "
                      "trade. The trades the filter chose not to take are not "
                      "wins and not losses; they are a decision to sit out.",
    "pass_requires": [
        "P1  the filter-on arm beats the equal-weight hold on CAGR in BOTH "
        "sub-windows (2016-20 AND 2021-26)",
        "P2  the filter-on arm does not DEEPEN the maximum drawdown against "
        "the filter-off arm in either sub-window — a filter that gives up "
        "return has to buy back drawdown with it",
        "P3  the full-window result never enters the decision: winning the "
        "full period while losing either sub-window is NOT a pass and is "
        "not counted as a plus",
    ],
    "not_a_pass": "winning the full period while losing either sub-window",
    "context": "Direction A is already SELECTION_DEAD. If the filter-on arm "
               "cannot beat equal-weight in both sub-windows, the filter "
               "cannot rescue v2 either.",
    "reported_but_not_a_gate": "the CAGR the filter gives up against the "
                               "maximum drawdown it removes — if the two are "
                               "not of the same order the filter is simply "
                               "costing money",
}

SUB_WINDOWS = ("early_2016_2020", "late_2021_2026")


def evaluate_verdict(windows: dict, sub_windows=SUB_WINDOWS) -> dict:
    """Apply the pre-registered criteria. Arithmetic, not judgement.

    The full window is reported but never enters the decision: that is
    P3, and it is structural — the gate reads the two sub-window cells
    only.
    """
    checks: list[dict] = []
    for wname in list(sub_windows) + ["full_2016_2026"]:
        cell = windows.get(wname)
        if not cell:
            continue
        on = cell["arms"]["filter_on"]
        off = cell["arms"]["filter_off"]
        gap = on["gap_vs_equal_weight_hold_pp"]
        dd_on = on["portfolio"]["max_drawdown_pct"]
        dd_off = off["portfolio"]["max_drawdown_pct"]
        cagr_on = on["portfolio"]["cagr_pct"]
        cagr_off = off["portfolio"]["cagr_pct"]
        checks.append({
            "window": wname,
            "is_sub_window": wname in sub_windows,
            "on_cagr_gap_vs_equal_weight_pp": gap,
            "P1_on_beats_equal_weight": bool(gap is not None and gap > 0),
            "on_max_drawdown_pct": dd_on,
            "off_max_drawdown_pct": dd_off,
            # Both drawdowns are NEGATIVE (a depth), so "the filter did not
            # deepen the drawdown" is dd_on >= dd_off, not <=.
            "P2_on_drawdown_not_deeper": bool(
                dd_on is not None and dd_off is not None and dd_on >= dd_off),
            "drawdown_removed_pp": (round(dd_on - dd_off, 2)
                                    if dd_on is not None and dd_off is not None else None),
            "cagr_given_up_pp": (round(cagr_off - cagr_on, 3)
                                 if cagr_on is not None and cagr_off is not None else None),
        })
    sub = [c for c in checks if c["is_sub_window"]]
    p1 = len(sub) == len(sub_windows) and all(c["P1_on_beats_equal_weight"] for c in sub)
    p2 = len(sub) == len(sub_windows) and all(c["P2_on_drawdown_not_deeper"] for c in sub)
    return {
        "verdict": "PASS" if (p1 and p2) else "FAIL",
        "P1_both_sub_windows_beat_equal_weight": p1,
        "P2_drawdown_not_deeper_in_either_sub_window": p2,
        "P3_full_window_never_enters_the_decision": True,
        "per_window": checks,
    }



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
            "no_lookahead_contract": "the index 200-day MA is read on the signal day's T-1 "
                                     "value (the same rule build_v2_signals._read_index "
                                     "applies at refresh), never on the entry day's close; "
                                     "proved by three checks in --selftest",
            "per_trade_rule": VERDICT_CRITERIA["per_trade_rule"],
            "windows": {k: {"lo": v[0], "hi": v[1], "label": WINDOW_LABELS[k]}
                        for k, v in windows.items()},
        },
        "verdict_criteria": VERDICT_CRITERIA,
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
            ew_values, _n = equal_weight_values(bars, sessions)
            ew_yearly = (_yearly_returns(sessions, {d: float(ew_values.loc[d]) for d in sessions})
                         if len(ew_values) == len(sessions) else {})

            # The OVERLAP: the only per-trade comparison that is
            # apples-to-apples between the arms.
            shared, problems = overlap_cohort(arm_trades["filter_on"],
                                              arm_trades["filter_off"], lo, hi)
            overlap = per_trade_stats(shared, lo, hi)
            overlap["economics_mismatch"] = problems

            # The SELECTION: counts only. The trades the filter chose not to
            # take are not wins and not losses.
            n_on = sum(1 for t in arm_trades["filter_on"] if lo <= t["date"] < hi)
            n_off = sum(1 for t in arm_trades["filter_off"] if lo <= t["date"] < hi)

            cell: dict = {
                "filter_coverage": filt,
                "benchmark_equal_weight_hold": bench_ew,
                "benchmark_index_buy_hold": bench_ix,
                "overlap_cohort": overlap,
                "selection": {"n_filter_on": n_on, "n_filter_off": n_off,
                              "n_not_taken_by_filter": n_off - n_on},
                "arms": {},
                "yearly": [],
            }
            for arm in ARMS:
                trades = arm_trades[arm]
                positions = positions_from_trades(trades, lo, hi)
                pf = portfolio_stats(positions, bars.closes, sessions)
                pf["n_trades_booked"] = n_on if arm == "filter_on" else n_off
                pf["n_overlap_skipped"] = pf["n_trades_booked"] - len(positions)
                gap_ew = (None if pf["cagr_pct"] is None or bench_ew["cagr_pct"] is None
                          else round(pf["cagr_pct"] - bench_ew["cagr_pct"], 3))
                gap_ix = (None if pf["cagr_pct"] is None or bench_ix["cagr_pct"] is None
                          else round(pf["cagr_pct"] - bench_ix["cagr_pct"], 3))
                cell["arms"][arm] = {
                    "portfolio": pf,
                    "own_book_per_trade": per_trade_stats(trades, lo, hi),
                    "own_book_note": "this arm's own book — NOT a comparison between the "
                                     "arms; the comparable per-trade cohort is the "
                                     "overlap_cohort above",
                    "gap_vs_equal_weight_hold_pp": gap_ew,
                    "gap_vs_index_buy_hold_pp": gap_ix,
                }
                curve, _eq, counts = portfolio_curve(positions, bars.closes, sessions)
                for row in yearly_exposure(sessions, curve, counts, positions):
                    cell["yearly"].append({
                        **row, "arm": arm,
                        "ew_hold_return_pct": ew_yearly.get(row["year"]),
                    })
            # The ON-vs-OFF gap, at the PORTFOLIO level only. The per-trade
            # gap between the two arms is not reported and must not be: the
            # arms hold different books, so a per-trade difference between
            # them measures the selection, not the rule.
            _on = cell["arms"]["filter_on"]["portfolio"]["cagr_pct"]
            _off = cell["arms"]["filter_off"]["portfolio"]["cagr_pct"]
            cell["arm_gap"] = {
                "cagr_pp": (round(_on - _off, 3)
                            if _on is not None and _off is not None else None),
                "trades_dropped_by_filter": n_off - n_on,
            }
            mkt_out["windows"][wname] = cell
        mkt_out["verdict"] = evaluate_verdict(mkt_out["windows"])
        # The rule needs 200 bars of warm-up before it can say anything, so
        # the store's earliest session is NOT the strategy's first day. The
        # benchmark is measured from the window's first session, so the
        # strategy starts with a cash period the benchmark did not have.
        # The date is MEASURED, not assumed.
        all_dates = sorted(t["date"] for t in arm_trades["filter_off"])
        mkt_out["first_signal_date"] = all_dates[0] if all_dates else None
        mkt_out["store_first_session"] = _d(bars.calendar[0])
        out["markets"][mkt] = mkt_out

        on_keys = {(t["sym"], t["date"]) for t in arm_trades["filter_on"]}
        for arm, trades in arm_trades.items():
            for t in trades:
                trade_rows.append({
                    "market": mkt, "arm": arm, "sym": t["sym"],
                    "date": t["date"], "exit_date": t["exit_date"],
                    "entry": t["entry"], "stop": t["stop"],
                    "exit": t["exit"], "gross_pct": round(t["gross"] * 100, 4),
                    "net_flat25_pct": round((t["gross"] - COST_RT) * 100, 4),
                    "reason": t["reason"], "held": t["held"],
                    "market_verdict": str(bars.verdicts.get(t["date"])),
                    "in_overlap": str((t["sym"], t["date"]) in on_keys),
                })
    out["trades"] = trade_rows
    return out

# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _fake_closes(symbols: dict[str, list[float]],
                 dates: list[str]) -> dict[str, pd.Series]:
    idx = pd.to_datetime(dates)
    return {s: pd.Series(v, index=idx, dtype=float) for s, v in symbols.items()}


def _fake_cell(gap, dd_on, dd_off, cagr_on, cagr_off) -> dict:
    return {"arms": {
        "filter_on": {"gap_vs_equal_weight_hold_pp": gap,
                      "portfolio": {"max_drawdown_pct": dd_on, "cagr_pct": cagr_on}},
        "filter_off": {"portfolio": {"max_drawdown_pct": dd_off, "cagr_pct": cagr_off}},
    }}


def _selftest_body() -> bool:
    ok = True

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok
        if not cond:
            ok = False
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))

    dates = [f"2024-01-{d:02d}" for d in range(1, 16)]

    # --- 1. the cost is charged, and the total is EXACT -----------------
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
    _curve, eq, counts = portfolio_curve([pa, pb], closes2, sess)
    check("the portfolio weights every open position equally",
          abs(eq - expect) < 1e-12, f"equity={eq:.9f}")
    check("the portfolio counts the positions open on each session",
          counts.get(sess[0]) == 2 and counts.get(sess[1]) == 2, str(counts))
    _c2, eq_a, _ca = portfolio_curve([pa], closes2, sess)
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

    # --- 7. the overlap is the only comparable per-trade cohort ----------
    t1 = {"sym": "AAA", "date": "2024-01-01", "exit_date": "2024-01-05",
          "entry": 100.0, "exit": 110.0, "gross": 0.10}
    t2 = dict(t1)
    t3 = {"sym": "BBB", "date": "2024-01-02", "exit_date": "2024-01-06",
          "entry": 100.0, "exit": 105.0, "gross": 0.05}
    shared, problems = overlap_cohort([t1, t3], [t1, t3], "2024-01-01", "2024-12-31")
    check("the overlap keeps only the trades both arms took",
          len(shared) == 2 and not problems, f"shared={len(shared)} problems={problems}")
    t2["exit"] = 111.0
    t2["gross"] = 0.11
    shared2, problems2 = overlap_cohort([t1], [t2], "2024-01-01", "2024-12-31")
    check("MUST-FAIL two arms that disagree on a shared trade are reported",
          len(shared2) == 0 and len(problems2) == 1, str(problems2))

    # --- 8. a year with no position reports no exposure ------------------
    s4 = [pd.Timestamp(f"2024-01-{d:02d}") for d in (2, 3, 4, 5)]
    curve4 = {s4[0]: 1.0, s4[1]: 1.1, s4[2]: 1.2, s4[3]: 1.3}
    rows4 = yearly_exposure(s4, curve4, {s4[0]: 1, s4[1]: 1}, [])
    check("a year reports the sessions the arm was actually in",
          rows4[0]["exposure_sessions"] == 2 and rows4[0]["exposure_pct"] == 50.0
          and rows4[0]["portfolio_return_pct"] == 30.0, str(rows4))

    # --- 9. the pre-registered verdict ----------------------------------
    fake = {
        "early_2016_2020": _fake_cell(5.0, -10.0, -20.0, 20.0, 25.0),
        "late_2021_2026": _fake_cell(3.0, -12.0, -18.0, 18.0, 22.0),
        "full_2016_2026": _fake_cell(99.0, -1.0, -99.0, 99.0, 0.0),
    }
    v_ok = evaluate_verdict(fake)
    check("a clean fixture passes the pre-registered criteria",
          v_ok["verdict"] == "PASS", v_ok["verdict"])
    fake2 = dict(fake)
    fake2["full_2016_2026"] = _fake_cell(-99.0, -99.0, -1.0, 0.0, 99.0)
    v2 = evaluate_verdict(fake2)
    check("MUST-FAIL the full window never enters the verdict (P3)",
          v2["verdict"] == v_ok["verdict"] == "PASS",
          f"{v_ok['verdict']} -> {v2['verdict']}")
    fake3 = dict(fake)
    fake3["late_2021_2026"] = _fake_cell(-1.0, -12.0, -18.0, 18.0, 22.0)
    v3 = evaluate_verdict(fake3)
    check("MUST-FAIL losing one sub-window fails the whole thing (P1)",
          v3["verdict"] == "FAIL"
          and v3["P1_both_sub_windows_beat_equal_weight"] is False, v3["verdict"])
    fake4 = dict(fake)
    fake4["early_2016_2020"] = _fake_cell(5.0, -30.0, -20.0, 20.0, 25.0)
    v4 = evaluate_verdict(fake4)
    check("MUST-FAIL a deeper drawdown fails the whole thing (P2)",
          v4["verdict"] == "FAIL"
          and v4["P2_drawdown_not_deeper_in_either_sub_window"] is False, v4["verdict"])

    # --- 10. NO LOOK-AHEAD on the index 200-day MA ---------------------
    # The verdict on session D must be computed from closes up to D-1 —
    # the same value the live product reads at refresh — and never from D
    # or later. The entry day's close is the thing that must NOT leak in.
    from market_filter import (live_verdict, repair_scale_glitch,
                               session_verdicts)
    idx_bars = load_clean(bars_dir() / "SPY.json")
    if idx_bars is None:
        check("the index series is readable for the look-ahead proof", False, "SPY.json")
        return bool(ok)
    idx_close = idx_bars["close"].astype(float)
    verd = session_verdicts(idx_close)
    idx_dates = idx_close.index
    # The identity refresh satisfies: the frozen gate reads EXACTLY what
    # build_v2_signals._read_index reads, on the same data. The live path
    # repairs the scale glitch on the whole fetched series before it asks,
    # so the comparison has to repair the same way -- and the repair is
    # the ONE forward-looking element in the rule (see below).
    repaired = repair_scale_glitch(idx_close)[0]
    mism = []
    for i in range(0, len(idx_dates), 37):
        d = idx_dates[i].strftime("%Y-%m-%d")
        if d not in verd:
            continue
        if verd[d] != live_verdict(repaired.iloc[:i]):
            mism.append(d)
    check("the frozen gate reads exactly what refresh reads, session by session",
          not mism, f"mismatched={mism[:5]}")

    # The ONE forward-looking element: the scale-glitch repair has to see
    # the recovery to know a bar was served at 1/n of its true price. It is
    # applied identically by the live path and by the frozen gate, so the
    # two cannot disagree -- but it must be PINNED to a known data defect,
    # not left open. On SPY (no glitch) the repair changes nothing.
    cs = idx_close.shift(1)
    ma = cs.rolling(200).mean()
    repaired_differs = []
    for i in range(len(idx_dates)):
        d = idx_dates[i].strftime("%Y-%m-%d")
        if d not in verd or pd.isna(ma.iloc[i]):
            continue
        if verd[d] != bool(cs.iloc[i] > ma.iloc[i]):
            repaired_differs.append(d)
    check("the scale-glitch repair changes no verdict on a glitch-free index",
          not repaired_differs, f"changed={repaired_differs[:5]}")

    cut = len(idx_dates) - 60
    c2 = idx_close.copy()
    c2.iloc[cut:cut + 25] = c2.iloc[cut:cut + 25] * 0.72
    v2s = session_verdicts(c2)
    early_changed = [d for d in verd
                     if idx_dates.get_loc(pd.Timestamp(d)) < cut and v2s.get(d) != verd[d]]
    late_changed = [d for d in verd
                    if idx_dates.get_loc(pd.Timestamp(d)) >= cut and v2s.get(d) != verd[d]]
    check("a bear move planted in the future leaves every earlier verdict unchanged",
          not early_changed, f"changed={early_changed[:5]}")
    check("MUST-FAIL the planted bear move does move later verdicts (the test has teeth)",
          bool(late_changed), f"later verdicts changed={len(late_changed)}")

    return bool(ok)


def _selftest() -> int:
    raise SystemExit(0 if _selftest_body() else 1)


def main() -> int:
    import argparse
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
