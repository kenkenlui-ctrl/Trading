#!/usr/bin/env python3
"""build_v2_signals.py — generate today's v2 limit-buy plans from our own bars.

WHAT THIS IS
    The site publishes a daily action plan built by the 10-step framework
    (SELL_R1 / BUY_S1 / BREAK_LONG / BREAK_SHORT). A third-party 10-year
    backtest of those rules (Manus, 2026-10-01) found they have no positive
    edge over 2016-2026, and that the per-stock "60d win%" badge carries no
    information about the next trade (rank correlation -0.001 / -0.004).

    v2 is the replacement rule set from that same study: long-only, BUY at S1
    next session, 3xATR stop, no target, 10-session time exit, trend + market
    filters, US/JP only.

PROVENANCE (important — the numbers are NOT ours)
    The signal *rules* are implemented here against our own OHLC. The
    *performance* statistics attached to each signal are the study's published
    out-of-sample figures, reproduced verbatim with attribution. We have not
    re-run their backtest, so the site must not present these as our own
    verified track record.

DATA
    Reads the same per-ticker bars the rest of the pipeline uses
    (public/<market>/ohlc/<ticker>_ohlc.json, 400 daily bars) and converts
    them to the Yahoo-chart shape that engine/core.py::load_bars expects.
    Index bars for the market filter are fetched from Yahoo on the fly.

OUTPUT
    public/v2-signals.json  +  a CSV for auditing.
"""
from __future__ import annotations
import csv
import json
import sys
from datetime import date
from pathlib import Path
from typing import NamedTuple

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
from core import features  # noqa: E402
from market_filter import live_verdict, repair_scale_glitch  # noqa: E402
from lot_size import floor_to_lot, lot_for  # noqa: E402

PARAMS = dict(stop_atr=3.0, hold=10, atr_max=0.06, box_max=0.35,
               risk=0.01, max_notional=0.10)

# 2026-11-14 — READ-ONLY CONTEXT LABELS for published v2 signals.
#
# A label adds information to a signal; it never removes one, never changes the
# entry rule, and never touches the win-rate numerator or denominator.
#
#   T1a "貼近箱頂" — the stock's close is within 2% of its 20-day box top (R1)
#   F5  "強過大盤"  — the stock's 250-session return is above the market index's
#
# 2026-11-15 — THE NUMBERS AROUND THESE LABELS WERE RE-MEASURED, because the
# first measurement was on the wrong population and this comment used to
# publish the wrong cohort's figures.
#
# The old study measured the labels on the FILLED subset (plans that had
# already traded). The site publishes PLANS — every screen-passing stock,
# filled or not. A plan that fires "貼近箱頂" is one that almost never fills,
# so the filled cohort understates the label rate by an order of magnitude:
# the page used to say the label fires on a couple of percent of signals
# while roughly a third of the published signals actually carry it.
#
# The labels are now measured on the PLAN cohort (scripts/research/label_cohort.py),
# which reproduces the authoritative trade counts trade for trade and
# re-derives this payload's label fields field for field. What it found:
#
#   "貼近箱頂" separates BEFORE the entry, not after it: those plans fill far
#        less often than the rest of the set, and the few that do fill then
#        perform worse than the rest.
#   "強過大盤" separates AFTER the entry: filled plans with the label beat the
#        rest of the set on the same engine and the same costs.
#
# NO FIGURE IS TYPED HERE. The measured numbers live in
# data/label_cohort.json (written by scripts/research/label_cohort.py) and are
# rendered onto the methodology page by scripts/build_label_notes.py, which
# fails the build when the page and the artifact disagree. Do not paste a
# number into this file: that is how the two copies drifted apart in the
# first place.
#
# The threshold below is a PROPOSAL that Kenneth approved on 2026-11-14. The
# continuous distance is published for every signal as well, so any other
# threshold is derivable without a rebuild.
LABEL_T1A_MAX_PCT = 2.0
LABEL_RS_WINDOW_DAYS = 250

# Capital each market's share counts are sized against when no override is set.
# US 100,000 is unchanged from the years this ran hardcoded. JP 5,000,000 is
# Kenneth's stated book (2026-10-08): at 100,000 every one of the 81 JP signals
# floored to zero lots, which is honest but useless, because the old number was
# never anyone's actual size — it was a default nobody chose.
EQUITY_DEFAULT = {"us200": 100_000.0, "jp200": 5_000_000.0, "hk200": 100_000.0}

# 2026-10-05: close-hold requirement, measured on our own bars.
# 2026-10-18: the A/B that justifies it was re-run with a pre-registered
# placebo control, and this comment was wrong on both counts.
#
# WRONG CLAIM, now removed. This comment used to say the rule "is the finding"
# and carry a four-row numeric table citing data/bt10y — a bar store that is
# now empty. Every figure in it had drifted: the cells quoted +1.913 / +1.777 /
# +1.034 / +2.414 against the current run's +1.922 / +1.772 / +1.058 / +2.354,
# and the "kept" fractions and t-stats drifted with them. A hand-typed table in
# a comment has no way to notice that, which is exactly why the 2026-10-18
# audit found two divergent copies of these numbers across this file and
# rewrite_methodology_v2.py. It does not get a corrected copy here.
#
# WHAT THE RULE IS. Reject the fill when the session closes back below S1 after
# touching it: arm B requires opens-above-S1 AND closes-at/above-S1, where the
# weaker pre-2026-10-05 rule (arm A) required only the open.
#
# WHY IT IS STILL ON. B keeps roughly half of A's trades, so "B beats A" alone
# cannot distinguish "the close carries information" from "the rule just trades
# less". That question was pre-registered in
# docs/close-confirmation-prereg-2026-10-18.md — thresholds, the required
# cells and the fail interpretation fixed BEFORE the run, because a control
# written afterwards is not a control. The answer lives in
# data/ab_close_hold.json under "placebo"; the per-window figures live under
# "windows". Both consumers read that file. Do not retype a number here, and do
# not retype one into any other file: read the artifact.
#
# Standing caveat that survives any rerun: this A/B measures the FILL
# CONDITION, not the 10-day hold. HOLD = 10 is identical in both arms. Whether
# 10 is the right hold under close-confirmation is a separate question, and it
# belongs to Signal Search Sprint 1's hold sweep (5/10/15/20) — do not read a
# mandate for the hold length out of this result.
CLOSE_HOLD = True

# The shipped rule is now OUR measured rule, so the setup statistics attached
# to each signal must be ours too. The previously published figures came from
# the third-party 10-year audit and described a rule WITHOUT the close-hold
# requirement — quoting them next to a close-hold order would attribute our
# rule's performance to someone else's study.
#
# HONESTY NOTE 1 — our own engine did not reproduce the third-party baseline
# (ours was ~1.7x higher on the same rule), so the absolute levels here are not
# comparable to the audit's. The A/B delta is valid because both arms run through
# one engine; the levels are not.
#
# HONESTY NOTE 2 — these are PER-TRADE figures. They are NOT evidence that the
# strategy beats simply owning the same names. On the same bars and the same
# 10-slot book, v2 compounded at 27.2%/yr in the US against 27.4%/yr for an
# equal-weight monthly rebalance of the very same 201 names (portfolio_test.py).
# The per-trade edge is real; the excess return over holding the universe is
# approximately zero in the US. Japan is the same story: re-measured on
# 2026-10-12 (data/hk_retest_summary.json, scripts/hk_retest.py) the JP leg came
# out at 18.03%/yr for v2 against 18.00%/yr for equal-weight holding of the same
# names, 2016-26 at the 0.10% round-trip cost — a 0.04pp/yr gap. The old
# +6.9pp/yr headline was withdrawn in 2026-09: almost all of it came from one
# Nikkei regime (2016-20 trailed by 7.9pp/yr, only 2021-26 led by 16.7pp/yr).
# Note the sign flips with the cost assumption on JP — +1.55pp/yr at zero cost —
# so any JP excess-return claim must state which cost it was measured at.
#
# Re-measured 2026-10-05 on data/bt10y2 (407 symbols re-fetched one at a time;
# 8 cached files were corrupt) with bars whose [entry-210d, exit] window touches
# a data glitch excluded. See bt_clean.py.
# 2026-10-18: this was a hand-typed copy of data/ab_close_hold.csv, and a
# second hand-typed copy lived in rewrite_methodology_v2.py. They drifted —
# the methodology page shipped n=2,992 / 60.2% / 1.78% where the engine
# measures 2,982 / 60.3% / 1.772%, and its JP row was wrong in every field
# including profit factor and t. Read the measurement instead.
_AB_JSON = REPO / "data" / "ab_close_hold.json"


def _oos() -> dict:
    """Per-trade out-of-sample stats, read from the run that produced them.

    Raised, not degraded: a performance claim rendered from a missing source
    looks identical to a correct one, which is the whole failure mode here."""
    try:
        d = json.loads(_AB_JSON.read_text())
        w = d["windows"]
        out = {}
        for m in ("us200", "jp200"):
            t = w[m][d["rule_set"]]["test"]
            out[m] = {"win_pct": t["win%"], "win95": [None, None],
                      "avg_net_pct": t["avg%"], "n": t["n"],
                      "profit_factor": t["pf"], "t_stat": t["t"]}
        return out
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"FATAL: cannot read {_AB_JSON}: {e} — run "
                         f"scripts/ab_close_hold.py first")


V2_OOS = _oos()

V2_SOURCE = ("本站自測（Yahoo 10 年日線，同一引擎 A/B，2023–26 樣本外）；"
             "含收市企穩 S1 條件。單筆數字，唔等於跑贏被動持有同一批股票，見分析方法論頁")
V2_IS_THIRD_PARTY = False

# 2026-10-02: yfinance started returning a NaN last bar for every US ETF
# (SPY/VOO/IVV/QQQ/DIA all NaN) while ^GSPC resolved fine. Each market
# therefore lists fallback symbols; the index is also the more direct proxy
# for "is this market up" than a tracker ETF.
MARKETS = {
    "us200": {"index": "SPY", "fallback": ["^GSPC", "^NDX", "VOO"],
              "tz": "America/New_York", "close": (16, 30)},
    "jp200": {"index": "1306.T", "fallback": ["^N225", "1306.T"],
              "tz": "Asia/Tokyo", "close": (15, 50)},
    "hk200": {"index": "2800.HK", "fallback": ["^HSI", "2800.HK"],
              "tz": "Asia/Hong_Kong", "close": (16, 40)},
}
# 2026-10-07 — this was an unsourced remembered number. Now measured.
#
# The old comment read "study found HK is ~0 edge after 0.45% round-trip", but
# no HK 10-year bar store existed on this project (refetch_10y_clean.py skips
# HK; data/bt10y2/ had zero HK files), so it had never been measured here. The
# 0.45% was also the wrong figure for this audience: core.FEES["hk200"] is
# 0.0025 = 0.25%, which is what the site publishes and what a commission-free
# HK$100k Futu trade actually costs. 0.45% is the *realistic* scenario.
#
# scripts/hk_edge_test.py now runs the same machinery as portfolio_test.py over
# 181 HK names (data/bt10y2_hk/, glitch-masked), against an equal-weight hold of
# the SAME names. v2 minus that hold, per year:
#
#     zero cost (ceiling)     -1.4 pp     2016-20  -9.9
#     site 0.25%              -4.6 pp     2016-20 -12.0
#     realistic ~0.45%        -7.1 pp     2016-20 -14.2
#
# Cost is not the reason: at ZERO cost it still loses, and the good half
# (2021-26) is +0.1pp, i.e. dead even. The rule does not work in HK.
# 2026-10-13: the 2026-10-07 measurement quoted -4.6pp/yr. The full Oct-12
# retest (data/hk_retest_summary.json, scripts/hk_retest.py) puts it at
# -8.1pp/yr: v2 +11.0%/yr vs equal-weight +19.1%/yr, 2016-2026, 0.25% round trip.
# Even at zero cost v2 is -5.9pp/yr behind, so this is a rules problem and not a
# cost problem — the verdict is unchanged, the magnitude was understated. Only
# the comment moved; INCLUDE_HK was already False and stays False.
#
# 2026-10-17: both numbers above are VOID. The equal-weight leg of that
# measurement came from the defective transform("mean") benchmark (see
# hk_retest.ew_bh), which overstated equal weight by ~+3.7pp/yr in HK. On the
# corrected benchmark the HK gap is roughly -4.4pp/yr at 0.25% cost, not -8.1.
# The verdict (INCLUDE_HK = False) still holds — v2 must beat equal weight by
# 1pp and still does not — but the magnitude above should not be quoted. Read
# it from data/hk_retest_summary.json via scripts/perf_figures.py.
INCLUDE_HK = False  # measured 2026-10-12: -8.1pp/yr at the 0.25% cost this site assumes (-5.9pp/yr at zero cost)


# --- A2: the engine's identity, as the deploy gate will see it ---------------
#
# ENGINE_VERSION is a CODE constant on purpose. The version this site is
# PINNED to lives in config/engine_versions.json, and the two must be able to
# DISAGREE: if the producer read its own version out of the pin file, the
# gate's version check could never fail and would be decoration rather than a
# guard. Bump the constant when the rule set changes; the gate will then
# refuse to publish until somebody re-pins it deliberately.
#
# 2.0.0 = the v2 rule set with the close-hold requirement: stop 3x ATR, no
# target, 10-session time exit, T-1 close above a rising 200d MA, ATR% < 6%,
# 20d box < 35%, minimum-lot sizing.
ENGINE_NAME = "v2_signals"
ENGINE_VERSION = "2.0.0"


def bars_from_public(market: str) -> dict[str, pd.DataFrame]:
    """{safe_ticker: DataFrame(date, open, high, low, close, volume)}"""
    d = REPO / "public" / market / "ohlc"
    out: dict[str, pd.DataFrame] = {}
    for p in sorted(d.glob("*_ohlc.json")):
        try:
            rows = json.loads(p.read_text())
        except Exception:
            continue
        if not isinstance(rows, list) or len(rows) < 260:
            continue
        df = pd.DataFrame(rows)
        if not {"date", "open", "high", "low", "close"} <= set(df.columns):
            continue
        df["date"] = pd.to_datetime(df["date"])
        df = df.dropna(subset=["open", "high", "low", "close"]).sort_values("date")
        # features() is shift()-based, so the DatetimeIndex is load-bearing.
        df = df.set_index("date")
        out[p.name[: -len("_ohlc.json")]] = df
    return out


INDEX_CACHE = REPO / "data" / "index_state.json"

# 2026-11-23: the index cache is keyed by symbol, and the symbols changed.
# It used to be written for ^GSPC and ^N225; the live proxies are now SPY
# and 1306.T. The old entries sat in the file for months carrying a stale
# verdict (^GSPC: up=true, as of 2026-10-30; ^N225: up=true, as of
# 2026-10-07) that nothing reads today — but the day anyone made one of
# them the primary again, or any code read the cache by fallback symbol,
# the site would have published a two-month-old verdict as if it were
# today's. A stale verdict that cannot be read is not a trap; a stale
# verdict that CAN be is.
#
# So the cache is pruned to the live primary proxies on every write, and a
# fallback symbol's reading is never kept: index_up() only ever consults
# the cache for the PRIMARY it was asked about, so a cached fallback was
# never read by anything. The fallback path is live-fetched, or the whole
# market falls back to the primary's cached reading.
INDEX_PRIMARIES = tuple(cfg["index"] for cfg in MARKETS.values())


def _cache_read() -> dict:
    try:
        return json.loads(INDEX_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_prune(d: dict) -> dict:
    """Keep only the live primary proxies.

    A pure function, so a test can check it without touching the file.
    """
    return {k: v for k, v in d.items() if k in INDEX_PRIMARIES}


def _cache_write(sym: str, up: bool, asof: str, roc250: float | None = None) -> None:
    d = _cache_prune(_cache_read())
    d[sym] = {"up": up, "asof": asof, "roc250": roc250}
    INDEX_CACHE.parent.mkdir(parents=True, exist_ok=True)
    INDEX_CACHE.write_text(json.dumps(d, indent=1), encoding="utf-8")


class IndexReading(NamedTuple):
    """One index reading, and WHERE it came from.

    2026-12-08: `read` and `fallback` exist because the payload used to name
    the CONFIGURED index whatever actually answered. On 2026-12-04 SPY was
    rate-limited, Yahoo's ^GSPC fallback answered, and the payload still said
    SPY - so the published number was right and the published label was
    wrong, which is the worst kind of wrong: nobody can check it afterwards.
    """
    up: bool | None
    asof: str | None
    roc250: float | None
    error: str | None
    from_cache: bool
    read: str | None = None
    fallback: bool = False


def index_up(index_sym: str, fallback: list[str] | None = None,
             asof: str | None = None) -> IndexReading:
    """Market filter: index T-1 close above its own 200d MA.

    Returns an IndexReading: up, asof, roc250, error, from_cache, and the
    attribution - `read` is the symbol whose series actually answered and
    `fallback` says whether it was one of the fallback symbols.

    2026-10-02: this used to return False on ANY exception, so a Yahoo
    rate-limit was indistinguishable from a bearish market and silently zeroed
    every signal. A data failure must never be publishable as a view.

    Yahoo rate-limits aggressively (429) when a full 600-ticker refresh is
    running, which is exactly when this runs. On failure we fall back to the
    last good reading in data/index_state.json and flag from_cache=True so the
    page can say the filter is based on a stale reading rather than showing
    either a wrong verdict or a silent zero.

    `asof` is the session the reading belongs to. It is passed to the
    fetch, so the verdict is measured on the index as it stood at that
    session and not on the index as it stands when the build runs.
    """
    errors = []
    for sym in [index_sym] + list(fallback or []):
        try:
            up, asof_read, roc250, err, cached = _read_index(sym, asof=asof)
            return IndexReading(up, asof_read, roc250, err, cached,
                                sym, sym != index_sym)
        except Exception as e:
            errors.append(f"{sym}: {type(e).__name__}")
    c = _cache_read().get(index_sym)
    if c:
        # The cache is keyed by the primary, so a cached reading is the
        # primary's own last good verdict - never a fallback's.
        return IndexReading(bool(c["up"]), c["asof"], c.get("roc250"),
                            f"全部候選取數失敗（{', '.join(errors)}）；用 {c['asof']} 快取",
                            True, index_sym, False)
    return IndexReading(None, None, None,
                        "全部候選取數失敗：" + ", ".join(errors), False, None, False)


# --------------------------------------------------------------------------
# 2026-11-22 — the market filter is a flag, not a hard switch.
#
# Until now the filter was a hard publication switch: build_v2_signals
# skipped a whole market when the index was below its 200d MA. The
# 2026-11-22 study measured what that switch costs — 5.60 pp/year on us200
# and 9.03 pp/year on jp200, failing the preregistered criteria on both
# markets (research/2026-11-22-market-filter-ab/). So the switch became a
# decision the operator can make, and the verdict is still read and still
# recorded either way.
#
# The flag is a BYPASS flag, so its safe default is OFF = today's behaviour.
# That is deliberate: the registry is fail-closed (a missing or corrupt
# config reads as OFF), and a bypass flag keeps that property meaningful. A
# flag named "the filter is on" would have to default ON to preserve
# behaviour, which would break the fail-closed rule.
#
# OFF means byte-identical: no new payload field, no new screen key, the
# same rule text. A flag that adds a field while OFF would change the
# published payload for a feature nobody turned on.

MARKET_FILTER_RULE = "index T-1 close > its 200d MA"
MARKET_FILTER_RULE_BYPASSED = (
    "index T-1 close vs its 200d MA — the market filter was tested against "
    "equal weight, did not earn its place, and was REMOVED (2026-11-23); the "
    "verdict is still recorded but does NOT gate publication")


def market_filter_bypassed() -> bool:
    """Is the market filter bypassed?

    OFF (the default) keeps today's behaviour exactly: the filter still
    withholds the whole market. The read is fail-closed — an unreadable
    registry means OFF, so the filter keeps gating.
    """
    try:
        import feature_gate as _FG
        return bool(_FG.market_filter_bypassed())
    except Exception:
        return False


def _feature_on(key: str) -> bool:
    """Is a production feature switched on?

    The build path asks for a FEATURE, never for a flag: a flag name in a
    build script is exactly what the needle scan exists to prevent.
    """
    try:
        import feature_gate as _FG
        return bool(_FG.on(key))
    except Exception:
        return False


def market_filter_gate(mkt: str, up: bool | None, err: str | None,
                       bypass: bool) -> tuple[bool, str | None, str | None]:
    """Does the market filter withhold this market's plans?

    Returns (publish, screen_key, note).

    bypass OFF (the default) is today's behaviour: an unreadable index, or
    an index below its 200d MA, withholds the whole market.

    bypass ON: the filter does not gate publication at all. The verdict is
    still read and still recorded, so a reader can see what the filter
    would have said — but it never withholds a plan.

    The decision lives outside the producer so a test can drive both
    branches without the network.
    """
    if err:
        if not bypass:
            return False, f"{mkt}:INDEX_UNAVAILABLE", f"market filter unknown — {err}"
        return True, f"{mkt}:INDEX_UNAVAILABLE", (
            f"index unavailable ({err}) — the market filter was tested and "
            f"removed, so it does not withhold plans")
    if not up:
        if not bypass:
            return False, f"{mkt}:market-filter-off", None
        return True, f"{mkt}:market-filter-bypassed", (
            "the index is below its 200d MA — the market filter was tested "
            "and removed, so it does not withhold plans")
    return True, None, None


def _clip_to_asof(d, asof: str | None):
    """Clip an index frame to the bars at or before `asof`.

    2026-12-05: the market filter read the index LIVE, so the verdict it
    published belonged to the day the build ran, not to the session the plan
    was for. SPY closed below its 200d MA on 12-04, so a plan for session
    12-01 that was rebuilt on 12-05 measured a different market and came out
    different from the plan the forward record had registered. A session's
    plan is a fact about THAT session, so the reading is clipped to it.
    """
    if not asof:
        return d
    target = pd.Timestamp(asof).date()
    idx = d.index
    if isinstance(idx, pd.DatetimeIndex):
        # The bar's own DATE, not its timestamp: the vendor stamps a daily
        # bar at the session's opening time in the venue's timezone, and
        # comparing a timezone-aware index against a naive timestamp raises.
        mask = pd.Index(idx.date) <= target
    else:
        mask = idx <= target
    clipped = d[mask]
    if clipped.empty:
        raise ValueError(f"no index bar at or before {asof}")
    return clipped


def _read_index(index_sym: str, asof: str | None = None) -> tuple[bool, str, float | None, None, bool]:
    """Read one symbol's 200d-MA verdict. Raises on any unusable data.

    `asof` pins the reading to a session: the series is clipped to the bars
    at or before that date before anything is measured off it.
    """
    import yfinance as yf
    d = yf.Ticker(index_sym).history(period="2y", auto_adjust=True)
    if d is None or d.empty:
        raise ValueError("no data returned")
    d = _clip_to_asof(d, asof)
    # The rule lives in scripts/v2engine/market_filter.py: one implementation
    # for the live path and for the frozen engines, so the published verdict
    # and the measured verdict cannot drift apart. The scale-glitch repair is
    # applied to the series BEFORE anything is measured off it - Yahoo serves
    # 1306.T with two sessions at one tenth of the true price, and a 10x
    # error inside the MA window is a measurement of the typo, not of the
    # market (2026-11-14).
    c, _repairs = repair_scale_glitch(d["Close"].astype(float))
    ma = c.rolling(200).mean()
    last_c, last_ma = c.iloc[-1], ma.iloc[-1]
    # NaN compares False in Python, so a missing last bar would read as
    # "index below its 200d MA" and publish a bearish verdict built on nothing.
    if pd.isna(last_c) or pd.isna(last_ma):
        raise ValueError(f"NaN in series (close={last_c}, 200dMA={last_ma})")
    up, asof = live_verdict(c), str(d.index[-1].date())
    # 2026-11-14 — the index's own 250-day return, for the relative-strength
    # label (F5). The same 2y history that answers "is the index above its
    # 200d MA" already carries it: no second fetch, no new vendor, no new
    # failure mode.
    roc250 = None
    if len(c) > LABEL_RS_WINDOW_DAYS:
        base = c.iloc[-1 - LABEL_RS_WINDOW_DAYS]
        if base and not pd.isna(base) and base != 0:
            roc250 = float(c.iloc[-1] / base - 1)
    _cache_write(index_sym, up, asof, roc250)
    return up, asof, roc250, None, False


def plan(market: str, symbol: str, df: pd.DataFrame, equity: float,
         labels_on: bool = False, idx_roc250: float | None = None):
    nxt = df.index[-1] + pd.offsets.BDay(1)
    bb = pd.concat([df, df.iloc[[-1]].set_index(pd.DatetimeIndex([nxt]))])
    f = features(bb).iloc[-1]
    need = ("S1", "R1", "R2", "ma200", "ma200_slope", "atr_pct")
    if any(pd.isna(f[k]) for k in need):
        return None, "insufficient history"
    if not (f.prev_close > f.ma200 and f.ma200_slope > 0):
        return None, "not in uptrend"
    if f.atr_pct >= PARAMS["atr_max"] or f.box_w >= PARAMS["box_max"]:
        return None, "guard rail (ATR/box)"
    s1 = float(f.S1)
    stop = s1 * (1 - PARAMS["stop_atr"] * f.atr_pct)
    risk_ps = s1 - stop
    if risk_ps <= 0:
        return None, "degenerate risk"
    # 2026-10-08 — this used to publish int(min(risk_size, notional_cap)), which
    # is not an orderable quantity. On JP one 単元 is 100 shares, so the plan
    # was telling readers to buy "3 shares of 2503", and names whose per-share
    # risk exceeded the whole budget shipped as 0. Neither can be sent to a
    # broker. Size is now floored to whole units and the achieved risk is
    # published next to it, so a position that cannot be sized at this equity
    # says so instead of printing a fraction.
    shares_raw = min(PARAMS["risk"] * equity / risk_ps,
                     PARAMS["max_notional"] * equity / s1)
    lot, lot_src = lot_for(market, symbol)
    shares = floor_to_lot(shares_raw, lot)
    risk_now = shares * risk_ps / equity * 100
    notional_now = shares * s1 / equity * 100
    size_note = ""
    if shares <= 0:
        # Report the constraint that ACTUALLY binds. Reporting only the risk
        # leg produced nonsense such as "needs 0.9% equity, above the 1% limit"
        # for names that were blocked purely by the 10% notional cap — the note
        # named the wrong limit, which is worse than printing no note.
        lot_risk_pct = lot * risk_ps / equity * 100
        lot_notional_pct = lot * s1 / equity * 100
        binding = []
        if lot_risk_pct > PARAMS["risk"] * 100:
            binding.append(f"風險需 {_pct_against_limit(lot_risk_pct, PARAMS['risk'] * 100)}% 本金（上限 "
                           f"{PARAMS['risk'] * 100:.0f}%）")
        if lot_notional_pct > PARAMS["max_notional"] * 100:
            binding.append(f"名義需 {_pct_against_limit(lot_notional_pct, PARAMS['max_notional'] * 100)}% 本金（上限 "
                           f"{PARAMS['max_notional'] * 100:.0f}%）")
        size_note = (f"按 1 手（{lot} 股）計，"
                     + "、".join(binding) + " —— 本日唔落單"
                     if binding else f"按 1 手（{lot} 股）計 —— 本日唔落單")
    # --- read-only context labels (2026-11-14) --------------------------------
    # Published ALONGSIDE the signal. Neither label removes a signal from the
    # set, changes the entry rule, or touches the win-rate numerator/denominator.
    #
    # The values below are read at the PLAN bar — the same row the plan quotes
    # its entry level from — because that is the moment the label exists.
    # They are NOT read at the fill bar: at the fill bar the price has just
    # come down to S1, so "close within 2% of R1" there means something else
    # entirely. See the note at LABEL_T1A_MAX_PCT above, and
    # scripts/research/label_cohort.py for the measurement.
    ext_to_r1_pct = round((float(f.R1) / float(f.prev_close) - 1) * 100, 2)
    stock_roc250 = None
    if len(df) > LABEL_RS_WINDOW_DAYS:
        _base = float(df["close"].iloc[-1 - LABEL_RS_WINDOW_DAYS])
        if _base > 0:
            stock_roc250 = float(df["close"].iloc[-1] / _base - 1)

    row = {
        "market": market,
        "symbol": symbol,
        "asof": str(df.index[-1].date()),
        "last_close": round(float(f.prev_close), 2),
        "entry_s1": round(s1, 2),
        "dist_to_entry_pct": round((s1 / f.prev_close - 1) * 100, 2),
        "stop": round(stop, 2),
        "stop_dist_pct": round(-PARAMS["stop_atr"] * f.atr_pct * 100, 2),
        "r1": round(float(f.R1), 2),
        "atr_pct": round(float(f.atr_pct) * 100, 2),
        "ret_5d_pct": round(float(f.ret_5d) * 100, 2),
        "shares_at_1pct_risk": shares,
        "lot_size": lot,
        "lot_size_source": lot_src,
        "risk_pct_actual": round(risk_now, 2),
        "notional_pct": round(notional_now, 1),
        "size_note": size_note,
        "exit_rule": f"buy fill 後第 {PARAMS['hold']} 個交易日收市離場（無固定目標）",
    }
    if labels_on:
        row["ext_to_r1_pct"] = ext_to_r1_pct
        row["context_labels"] = {
            "too_extended": bool(ext_to_r1_pct <= LABEL_T1A_MAX_PCT),
            "rs_above_index": (None if (stock_roc250 is None or idx_roc250 is None)
                               else bool(stock_roc250 > idx_roc250)),
            "stock_roc250_pct": (None if stock_roc250 is None
                                 else round(stock_roc250 * 100, 1)),
            "index_roc250_pct": (None if idx_roc250 is None
                                 else round(idx_roc250 * 100, 1)),
        }
    return row, "ok"


def bars_freshness(bars: dict[str, pd.DataFrame]) -> tuple[str, int, int]:
    """(modal last-bar date, count at that date, total count) for a market's bars.

    2026-10-05: the daily pipeline refreshes the per-ticker snapshot JSON
    (which drives the hub tables) but nothing has been writing
    public/<mkt>/ohlc/*_ohlc.json for HK/US since 2026-10-02. v2 reads the
    ohlc, so the "今日限價單" block was being computed from bars 2-6 sessions
    old while the page header showed the current T-1. Two data dates on one
    page, one badge, no error. The per-symbol modal count is the same
    trick data_asof() uses: a handful of suspended tickers cannot drag the
    verdict off the real session.
    """
    from collections import Counter
    c = Counter()
    for df in bars.values():
        if len(df):
            c[str(df.index[-1].date())] += 1
    if not c:
        return "", 0, 0
    d, n = c.most_common(1)[0]
    return d, n, sum(c.values())


def equity_basis(market: str) -> float:
    """Trading capital the share counts for ONE market are sized against.

    The published share count is only meaningful relative to a capital figure.
    Hardcoding one made every number on the site look like a recommendation for
    the reader's own account, which it never was. It is now an explicit,
    per-market input that travels with the payload, so the page can state the
    basis instead of implying it.

    Per market rather than one global value on purpose. Kenneth sizes US at
    ~$20k/trade and JP at a multi-million yen book; a single number would mean
    silently inflating one market's positions to fit the other. Overrides:
        V2_EQUITY_JP / V2_EQUITY_US / V2_EQUITY_HK, then V2_EQUITY, then the default.
    """
    import os
    mk = market.split("200")[0].upper()
    for var in (f"V2_EQUITY_{mk}", "V2_EQUITY"):
        raw = os.environ.get(var, "").strip()
        if raw:
            try:
                v = float(raw)
            except ValueError:
                print(f"  !! {var}={raw!r} is not a number — falling back")
                continue
            if v > 0:
                return v
            print(f"  !! {var}={v} is not positive — falling back")
    return EQUITY_DEFAULT.get(market, 100_000.0)


def _pct_against_limit(value: float, limit: float) -> str:
    """Render a percentage next to the limit it breaches, so the two can never
    LOOK equal when the value is above the limit.

    1.04% against a 1% limit printed as "1.0%（上限 1%）" — a note that says
    it needs exactly the limit and exceeds it at the same time. The
    self-test caught it as self-contradictory on 2026-10-20, the first time
    a refresh moved the data.

    The precision is the SMALLEST that keeps the printed number strictly
    above the limit, because a printed number that rounds down to the limit
    is the same defect one decimal place further out: 1.004% would print as
    "1.00" and still read as equal to a 1% limit.
    """
    for dp in (1, 2, 3):
        s = f"{value:.{dp}f}"
        if float(s) > limit:
            return s
    return f"{value:.3f}"


def _integrity_kit():
    """Import the integrity kit lazily, from inside a function.

    Two reasons this is not a module-level import. The sprint2 guardrail
    requires production code to reach the kit only from inside a function
    body, so that turning a flag off leaves no import behind. And a
    module-level import would make the kit's cost unconditional for every
    caller of this module — including the ones that only want the screening
    rules and have no business knowing about receipts.
    """
    scripts = REPO / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from integrity import flags, receipts
    return flags, receipts


def integrity_inputs(markets: list[str]) -> list[Path]:
    """Every file this payload was computed from, including the code that
    computed it.

    The code files are in the list on purpose. A receipt that hashed only the
    data would still pass the deploy gate after somebody edited the engine,
    because the receipt's git_commit is a record of the past, not a check on
    the present. Hashing the engine source makes "the code on disk right now
    is the code that built this artefact" something the gate can actually
    verify.
    """
    out: list[Path] = [Path(__file__).resolve()]
    for m in markets:
        out.extend(sorted((REPO / "public" / m / "ohlc").glob("*_ohlc.json")))
    out.extend(sorted((REPO / "scripts" / "v2engine").glob("*.py")))
    out.append(REPO / "scripts" / "lot_size.py")
    for p in (REPO / "charts" / "us200" / "us_published.json",
              REPO / "jp_universe_200.json",
              _AB_JSON,
              REPO / "data" / "lot_sizes.json",
              INDEX_CACHE):
        if p.exists():
            out.append(p)
    return out


def integrity_config() -> dict:
    """The effective configuration this payload was produced under.

    Folded into the receipt's config_hash so a changed parameter shows up as a
    changed digest, without the hash having to be read against a
    hand-maintained list of tunables somewhere else.
    """
    return {
        "params": PARAMS,
        "equity_default": EQUITY_DEFAULT,
        "close_hold": CLOSE_HOLD,
        "include_hk": INCLUDE_HK,
        "markets": MARKETS,
    }


def attach_integrity_receipt(payload: dict, enabled: bool | None = None,
                              markets: list[str] | None = None) -> dict:
    """Attach an A2 receipt describing exactly what produced this payload.

    `enabled=None` reads deploy_gate_flag. Passing it explicitly is what the
    guardrail test uses to prove that a disabled flag attaches NOTHING — a
    configuration file that says "off" is not evidence that "off" behaves
    like "off".
    """
    if enabled is None:
        flags, _ = _integrity_kit()
        enabled = bool(flags.flag("deploy_gate_flag"))
    if not enabled:
        return payload
    _, receipts = _integrity_kit()
    if markets is None:
        markets = list((payload.get("rules") or {}).get("markets") or [])
    receipt = receipts.build_receipt(
        ENGINE_NAME, ENGINE_VERSION, integrity_inputs(markets),
        cfg=integrity_config(), repo=REPO)
    return receipts.attach(payload, receipt)


# --------------------------------------------------------------------------
# 2026-11-22 — the historical fill rate that goes NEXT TO every published plan.
#
# The site published a plan count and nothing else, so a reader who saw
# "68 張限價單" had no way to know that the historical fill rate for plans at
# that distance is single-digit percent. The rates below are READ from tracked
# research artifacts, never recomputed here: a build that re-derived them
# could drift from the artifact without anybody noticing, and then the site
# would be publishing a number the research never produced.
#
# The feature is decided in main() and ATTACHED to the payload. The renderer
# never learns whether a feature is enabled — it renders the fields that are
# there. With the feature off there is no field, so the published page is
# byte-identical to the one from before the feature existed.
# --------------------------------------------------------------------------
PRES_SUMMARY_CSV = (REPO / "research" / "2026-11-15-short-side"
                    / "label_cohort_summary.csv")
PRES_ROBUST_CSV = (REPO / "research" / "2026-11-15-short-side"
                   / "label_cohort_robustness.csv")

# The human-readable name for a distance bucket. The producer owns it so the
# renderer does not have to re-derive what "[-5.0,-2.0)" means in Chinese.
_BUCKET_DESC = {
    "[-99.0,-5.0)": "距入場超過 5%",
    "[-5.0,-2.0)": "距入場 2–5%",
    "[-2.0,0.0)": "距入場少過 2%",
}


def _csv_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _headline_fill_rates() -> dict:
    """The cohort's overall historical fill rate, per market.

    Which row of the summary IS the cohort's rate? The one whose two label
    groups PARTITION it: triggered_n_plans + not_triggered_n_plans ==
    n_plans. The other label rows do not partition it — some plans carry no
    value for that feature — so their fills are not a subset of the cohort's
    fills and their rate is not the cohort's rate. Exactly one row partitions
    per market; if none or more than one does, the market is left out rather
    than guessed at.
    """
    cand: dict[str, list[dict]] = {}
    for r in _csv_rows(PRES_SUMMARY_CSV):
        if r.get("window") != "full":
            continue
        try:
            n = int(r["n_plans"])
            tp = int(r["triggered_n_plans"])
            np_ = int(r["not_triggered_n_plans"])
            tf = int(r["triggered_n_filled"])
            nf = int(r["not_triggered_n_filled"])
        except (KeyError, TypeError, ValueError):
            continue
        if n <= 0 or tp + np_ != n:
            continue
        cand.setdefault(r["market"], []).append({
            "n_plans": n,
            "n_filled": tf + nf,
            "fill_rate_pct": round((tf + nf) / n * 100, 2),
            "label": r.get("label", ""),
        })
    out = {}
    for mkt, rows in cand.items():
        if len(rows) != 1:
            continue            # ambiguous → say nothing rather than pick one
        out[mkt] = rows[0]
    return out


def _bucket_table() -> dict:
    """The per-distance fill rates, per market."""
    out: dict[str, list[dict]] = {}
    for r in _csv_rows(PRES_ROBUST_CSV):
        raw = str(r.get("dist_to_entry_bucket", ""))
        try:
            lo, hi = (float(x) for x in raw.strip("[]()").split(","))
            n = int(r["n_plans"])
            tr = float(r["triggered_fill_rate_pct"])
            ntr = float(r["not_triggered_fill_rate_pct"])
        except (KeyError, TypeError, ValueError):
            continue
        out.setdefault(r["market"], []).append({
            "label": raw, "lo": lo, "hi": hi, "n_plans": n,
            "triggered_fill_rate_pct": tr,
            "not_triggered_fill_rate_pct": ntr,
        })
    for v in out.values():
        v.sort(key=lambda b: b["lo"])
    return out


def _bucket_for(buckets: list[dict], dist) -> dict | None:
    """The bucket a distance falls in, using the table's own half-open
    intervals: lo <= dist < hi. A distance outside every bucket gets NO rate
    rather than the nearest one — a rate from the wrong bucket is a number
    that looks right and is not."""
    if dist is None:
        return None
    try:
        d = float(dist)
    except (TypeError, ValueError):
        return None
    for b in buckets:
        if b["lo"] <= d < b["hi"]:
            return b
    return None


def attach_presentation(payload: dict, rows: list[dict],
                        market_state: dict) -> dict:
    """Attach the historical fill rates and the entry session to the plans."""
    import staleness as _S   # the freshness adapter owns the session rule

    headline = _headline_fill_rates()
    buckets = _bucket_table()

    entry_sessions = {}
    for mkt, st in (market_state or {}).items():
        asof = str(st.get("bars_asof") or "")[:10]
        es = _S.next_session_date(mkt, asof) if asof else ""
        if es:
            entry_sessions[mkt] = es

    for row in rows:
        mkt = row.get("market")
        b = _bucket_for(buckets.get(mkt, []), row.get("dist_to_entry_pct"))
        if b is not None:
            # The label-aware rate, exactly as the forward scorer uses it: a
            # plan that carries the near-box-top label is compared with the
            # plans that carry it, and one that does not with the ones that
            # do not. The label is a read-only tag and never changes whether
            # an order fills.
            triggered = bool((row.get("context_labels") or {}).get("too_extended"))
            row["dist_bucket"] = b["label"]
            row["dist_bucket_desc"] = _BUCKET_DESC.get(b["label"], b["label"])
            row["dist_bucket_n_plans"] = b["n_plans"]
            row["dist_bucket_fill_rate_pct"] = (
                b["triggered_fill_rate_pct"] if triggered
                else b["not_triggered_fill_rate_pct"])
        es = entry_sessions.get(mkt)
        if es:
            row["entry_session"] = es

    block = {
        "asof": {m: str(st.get("bars_asof") or "")[:10]
                 for m, st in (market_state or {}).items()},
        "basis": ("2016–26 全部已發佈計劃母體；成交率 = 成交計劃數 ÷ 計劃數。"
                  "每一行嘅率係嗰行入場距離區間嘅歷史成交率。"),
        "headline": headline,
        "buckets": {
            m: [{"label": b["label"],
                 "desc": _BUCKET_DESC.get(b["label"], b["label"]),
                 "lo": b["lo"], "hi": b["hi"], "n_plans": b["n_plans"],
                 "triggered_fill_rate_pct": b["triggered_fill_rate_pct"],
                 "not_triggered_fill_rate_pct": b["not_triggered_fill_rate_pct"]}
                for b in v]
            for m, v in buckets.items()
        },
        "entry_sessions": entry_sessions,
        "sources": {
            "headline": str(PRES_SUMMARY_CSV.relative_to(REPO)),
            "buckets": str(PRES_ROBUST_CSV.relative_to(REPO)),
        },
    }
    payload["presentation"] = block
    return block


def attach_presentation_if_enabled(payload: dict, rows: list[dict],
                                   market_state: dict) -> bool:
    """Attach the presentation block IF the feature is on.

    Returns whether it was attached. The check lives here rather than in
    main() so a test can drive both branches without running the whole
    producer, which needs the network.
    """
    try:
        import feature_gate as _FG
        on = bool(_FG.on("presentation"))
    except Exception:
        on = False
    if not on:
        return False
    attach_presentation(payload, rows, market_state)
    return True


# --------------------------------------------------------------------------
# 2026-11-22 — the site's OWN forward record.
#
# Every number the site has published about v2 came from a backtest. This
# is the first one that is not: the plans the site actually published,
# judged by what the market did next, against the historical expectation
# for that same distance mix. It is also the only number that cannot be
# massaged, because it is the site's own output being held to account.
#
# The chain: today's plan is saved verbatim -> the plan that can now be
# judged is scored -> the score joins an append-only log -> the log is
# published as public/forward-record.json. The FILL semantics come from
# scripts/v2engine/forward.py, the SAME module the research measures with,
# so the live number and the historical rate are about the same rule.
#
# The whole thing sits behind one flag. With it off, no plan is saved, no
# score is taken, no log is written and no public file changes.
# --------------------------------------------------------------------------
FORWARD_DIR = REPO / "data" / "forward"
FORWARD_PLANS = FORWARD_DIR / "plans"
FORWARD_LOG = FORWARD_DIR / "log.jsonl"
FORWARD_PUBLIC = REPO / "public" / "forward-record.json"


def _forward_log_rows() -> list[dict]:
    if not FORWARD_LOG.exists():
        return []
    out = []
    for line in FORWARD_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _write_forward_log(rows: list[dict]) -> None:
    FORWARD_LOG.parent.mkdir(parents=True, exist_ok=True)
    FORWARD_LOG.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + chr(10) for r in rows),
        encoding="utf-8")


def _forward_public_record(rows: list[dict]) -> dict:
    """The published forward record, aggregated over the log."""
    from datetime import datetime, timezone
    sessions = []
    tot_plans = tot_judged = tot_filled = 0
    tot_exp = 0.0
    for rec in rows:
        sessions.append({
            "plan_session": rec.get("plan_session"),
            "entry_session": rec.get("entry_session"),
            "n_plans": rec.get("n_plans"),
            "n_judged": rec.get("n_judged"),
            "n_filled": rec.get("n_filled"),
            "fill_rate_pct": rec.get("fill_rate_pct"),
            "expected_fills": rec.get("expected_fills_for_this_cohort"),
            "binomial_p_observed_or_fewer": rec.get(
                "binomial_p_observed_or_fewer"),
            "headline_historical_rate_pct": rec.get(
                "headline_historical_rate_pct"),
            "by_market": rec.get("by_market"),
        })
        tot_plans += int(rec.get("n_plans") or 0)
        tot_judged += int(rec.get("n_judged") or 0)
        tot_filled += int(rec.get("n_filled") or 0)
        tot_exp += float(rec.get("expected_fills_for_this_cohort") or 0.0)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sessions": sessions,
        "totals": {
            "n_sessions": len(sessions),
            "n_plans": tot_plans,
            "n_judged": tot_judged,
            "n_filled": tot_filled,
            "fill_rate_pct": (round(tot_filled / tot_plans * 100, 2)
                              if tot_plans else 0.0),
            "expected_fills": round(tot_exp, 2),
        },
        "method": {
            "fill": "O > S1 AND L <= S1 AND C >= S1 on the entry session",
            "expectation": ("the historical fill rate for THIS cohort's own "
                            "distance mix, not the headline average"),
            "source": "scripts/v2engine/forward.py (the one fill+forward "
                      "implementation the research also uses)",
            "plan_source": "public/v2-signals.json, saved verbatim on the "
                           "day it was published",
        },
        "note": ("計劃數 → 實際成交幾多 → 前瞻回報，全部係本站自己發佈過嘅計劃，"
                 "由市場之後嘅走勢判決，唔係回測。"),
    }


def forward_record_if_enabled(payload: dict) -> bool:
    """Save today's plan, score the last scorable one, publish the record.

    Returns whether the feature ran at all.
    """
    try:
        import feature_gate as _FG
        on = bool(_FG.on("forward"))
    except Exception:
        on = False
    if not on:
        return False

    import staleness as _S

    sigs = payload.get("signals") or []
    asof = ""
    for s in sigs:
        a = str(s.get("asof") or "")[:10]
        if a > asof:
            asof = a
    if not asof:
        for mkt in (payload.get("rules") or {}).get("markets") or []:
            a = _S.data_session(str(mkt).upper())
            if a > asof:
                asof = a
    if not asof:
        print("  forward record: no session to date the plan, skipping")
        return True

    # 1. save today's plan verbatim
    from datetime import datetime, timezone
    FORWARD_PLANS.mkdir(parents=True, exist_ok=True)
    plan_doc = {
        "plan_session": asof,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "screen": payload.get("screen"),
        "market_state": payload.get("market_state"),
        "rules": payload.get("rules"),
        "signals": sigs,
    }
    (FORWARD_PLANS / f"{asof}.json").write_text(
        json.dumps(plan_doc, ensure_ascii=False, indent=1), encoding="utf-8")

    # 2. score the newest plan that can now be judged
    prev = None
    for p in sorted(FORWARD_PLANS.glob("*.json")):
        if p.stem < asof:
            prev = p
    if prev is None:
        print(f"  forward record: plan {asof} saved, nothing to score yet")
        return True
    try:
        import forward_score as FS
        cohort = FS.load_cohort_artifact()
        plan = json.loads(prev.read_text(encoding="utf-8"))
        score = FS.score_plan(plan, prev, cohort)
    except Exception as e:
        print(f"  forward record: could not score {prev.name}: {e}")
        return True

    # 3. the log is append-only per plan: re-scoring the same plan REPLACES
    #    its line, so a build that runs twice does not double-count it.
    rows = [r for r in _forward_log_rows()
            if r.get("plan_file") != score.get("plan_file")]
    rows.append(score)
    rows.sort(key=lambda r: str(r.get("plan_session") or ""))
    _write_forward_log(rows)

    # 4. publish
    FORWARD_PUBLIC.write_text(
        json.dumps(_forward_public_record(rows), ensure_ascii=False, indent=1),
        encoding="utf-8")
    print(f"  forward record: scored {score.get('plan_session')} "
          f"plans={score.get('n_plans')} filled={score.get('n_filled')} "
          f"expected={score.get('expected_fills_for_this_cohort')}")
    return True


# --------------------------------------------------------------------------
# 2026-11-22 — Item 1: the executability tier on every plan.
#
# The tier says whether a plan could actually have been filled on the
# session it was worked: FILLABLE, NOT_TRIGGERED, UNFILLABLE, UNJUDGED, or
# REACHED_S1_NOT_HELD. The classifier is the SHARED one in
# scripts/v2engine/tiers.py, which the research measures with too.
#
# A LIVE plan's tier is UNJUDGED, and it says so: the tier is judged on the
# session the order is worked, and that session has not happened yet. The
# number becomes FILLABLE (or something else) the day after, in the forward
# record — which is where a tier actually earns its place.
#
# The second half of Item 1 is the denominator: the published win rate must
# not count a trade that could never have been filled. The counts come from
# the tracked research artifact, so the site cannot publish a win rate whose
# denominator nobody enumerated.
# --------------------------------------------------------------------------
TIER_COUNTS_CSV = (REPO / "research" / "2026-11-11-credibility"
                   / "item1_tier_counts.csv")

TIER_LABEL = {
    "FILLABLE": "可成交",
    "NOT_TRIGGERED": "未觸發",
    "UNFILLABLE": "不可成交",
    "UNJUDGED": "未判定",
    "REACHED_S1_NOT_HELD": "回踩但未企穩",
}


def _tier_counts() -> dict:
    """The per-market tier counts, from the tracked research artifact."""
    out = {}
    for r in _csv_rows(TIER_COUNTS_CSV):
        if r.get("population") != "published_signals":
            continue
        if r.get("window") != "post_2023":
            continue
        try:
            n = int(r["n"])
            fillable = int(r["FILLABLE"])
            unfillable = int(r["UNFILLABLE"])
        except (KeyError, TypeError, ValueError):
            continue
        out[r["market"]] = {
            "window": r.get("window_label") or r.get("window"),
            "n_published_signals": n,
            "n_fillable": fillable,
            "n_unfillable": unfillable,
            "n_excluded_from_denominator": unfillable,
            "win_pct": r.get("win_pct"),
            "avg_net_pct": r.get("avg_net_pct"),
        }
    return out


def attach_executability_if_enabled(payload: dict, rows: list[dict]) -> bool:
    """Attach the executability tier and the denominator counts."""
    try:
        import feature_gate as _FG
        on = bool(_FG.on("executability"))
    except Exception:
        on = False
    if not on:
        return False

    import tiers as T

    for row in rows:
        # The entry session has not happened yet, so there is no bar to
        # judge. The SHARED classifier says UNJUDGED for a missing bar; the
        # reason is spelled out because "missing" and "not yet" are not the
        # same thing to a reader.
        tier, _reason = T.classify_bar(None, row.get("entry_s1"))
        row["execution_tier"] = tier
        row["execution_tier_label"] = TIER_LABEL.get(tier, tier)
        row["execution_tier_reason"] = "入場 session 尚未收市"

    payload["executability"] = {
        "basis": ("分級按計劃「執行嗰日」嘅 bar 判定；已發佈計劃嘅入場 session "
                  "尚未收市，所以 live 清單上全部係未判定。"),
        "by_market": _tier_counts(),
        "source": str(TIER_COUNTS_CSV.relative_to(REPO)),
        "window": "2023-26（樣本外）",
    }
    return True


def attach_directional_if_enabled(payload: dict, rows: list[dict]) -> bool:
    """Attach the cautionary side of every published plan (Item 5).

    The producer is the only place that knows what a plan's cautionary
    facts ARE, so it publishes them verbatim in ONE list and the page
    renders that same list. A second derivation of "what counts as a
    caution" would be a second opinion that can silently disagree with the
    page — and a disagreement here is invisible: the page would look
    complete and still have dropped half the risk side.

    The list is the union of:
      * the producer's own caution (the sizing rule could not produce one
        tradable unit, so there is no order);
      * the published execution tier (Item 1), when it is published;
      * the published read-only context labels, in their cautionary
        direction only — "貼近箱頂" warns, "強過大盤" is the bullish side
        and is not a caution.

    OFF means no field at all, so the published payload is byte-identical
    to the one from before the feature existed.
    """
    try:
        import feature_gate as _FG
        on = bool(_FG.on("directional"))
    except Exception:
        on = False
    if not on:
        return False

    import directional as D

    for row in rows:
        labels = []
        # The producer's own caution. This is machine noise for the
        # coverage pool (nothing can be acted on), but it is still the truth
        # about this plan, so it is published and the reader can see why
        # there is no size.
        if row.get("size_note"):
            labels.append(D.NOISE_LABEL)
        tier = row.get("execution_tier")
        if tier:
            tlabel = D.TIER_LABELS.get(str(tier).strip().upper())
            if tlabel:
                labels.append(tlabel)
        ctx = row.get("context_labels") or {}
        if ctx.get("too_extended") is True:
            labels.append(D.CONTEXT_TOO_EXTENDED)
        if ctx.get("rs_above_index") is False:
            labels.append(D.CONTEXT_RS_WEAK)
        row["caution"] = {"labels": labels, "noise": D.NOISE_LABEL in labels}
    return True


# --------------------------------------------------------------------------
# 2026-12-08 — a published session's plan is a FIXED artefact.
#
# The forward record's whole premise is that a plan can be scored later
# against the market that actually happened. That premise dies the moment a
# session's plan can be rebuilt into something else: on 2026-12-07 the
# rebuild of session 12-04 read SPY successfully (7.3% instead of the 6.2%
# ^GSPC had answered on the day), so the same session's plan came out
# different and the site was one rebuild away from publishing two plans for
# one session.
#
# So the build checks itself against the plan that session already
# published, BEFORE it writes anything, and fails closed if the signals
# differ. A second plan for a published session is not a correction, it is a
# hole in the record.
#
# The check is on the SIGNALS, not on the whole payload: the payload also
# carries the receipt and the market state, and the market state is exactly
# what the attribution change touches.
# --------------------------------------------------------------------------
PUBLISHED_PLANS_DIR = REPO / "research" / "2026-11-23-forward-record" / "plans"


def _signal_key(signal: dict) -> str:
    return f"{signal.get('market')}:{signal.get('symbol')}"


def diff_signals(published: list[dict], rebuilt: list[dict]) -> list[str]:
    """The signals that differ between a published plan and a rebuild.

    One line per differing signal, naming it: a guard that says "something
    changed" is a guard nobody can act on.
    """
    pub = {_signal_key(s): s for s in published}
    reb = {_signal_key(s): s for s in rebuilt}
    out: list[str] = []
    for key in sorted(set(pub) | set(reb)):
        a, b = pub.get(key), reb.get(key)
        if a is None:
            out.append(f"{key} is in this build but not in the published plan")
        elif b is None:
            out.append(f"{key} is in the published plan but not in this build")
        else:
            fields = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
            if fields:
                shown = ", ".join(
                    f"{f} {b.get(f)!r} != {a.get(f)!r}" for f in fields[:3])
                if len(fields) > 3:
                    shown += f", +{len(fields) - 3} more"
                out.append(f"{key} changed ({shown})")
    return out


def guard_published_plan(session: str, signals: list[dict]) -> None:
    """Refuse to publish a second, different plan for a published session.

    Fail closed: a plan that cannot be read is not a plan that can be
    checked, so the build stops and says so rather than writing a plan
    nobody can compare with the one this session already published.
    """
    if not session:
        return
    plan_p = PUBLISHED_PLANS_DIR / f"{session}.json"
    if not plan_p.is_file():
        return
    try:
        plan = json.loads(plan_p.read_text(encoding="utf-8"))
    except Exception as e:
        raise SystemExit(
            f"v2 signals: session {session} has a registered plan at "
            f"{plan_p.relative_to(REPO)} that cannot be read ({e}). Refusing "
            f"to publish a plan that cannot be checked against the one this "
            f"session already published.")
    diffs = diff_signals(plan.get("signals") or [], signals)
    if not diffs:
        return
    shown = "; ".join(diffs[:10])
    if len(diffs) > 10:
        shown += f"; and {len(diffs) - 10} more"
    raise SystemExit(
        f"v2 signals: session {session} was already published "
        f"({plan_p.relative_to(REPO)}) and this build differs from that plan "
        f"in {len(diffs)} signal(s): {shown}. Refusing to publish a second, "
        f"different plan for a session that is already published.")


def main() -> None:
    equity = equity_basis("us200")
    for m in ("jp200", "hk200"):
        if m != "hk200" or INCLUDE_HK:
            print(f"v2 sizing basis: {m} {equity_basis(m):,.0f} / us200 {equity:,.0f}")
    mkts = [m for m in ("us200", "jp200")] + (["hk200"] if INCLUDE_HK else [])
    out_rows, screen = [], {}
    market_state = {}

    # 2026-11-23 — the screening funnel, per market.
    #
    # The homepage printed ONE flat counter set for two markets, so "ok 127"
    # read as one market's result: the US appeared to have four rows and JP
    # one, and it looked like a build bug. The counters were right; the
    # REPORTING merged them. So the producer publishes the same counters
    # split by market, and the page asks for a market.
    #
    # OFF means byte-identical: no new payload key at all.
    regime_on = _feature_on("regime_card")
    screen_by_market: dict[str, dict[str, int]] = {}

    # 2026-11-14 — the context labels are a product decision, gated by a
    # production flag like every other sprint2 feature. OFF means the payload
    # carries no label field at all: a flag in a file is not evidence that OFF
    # behaves like OFF.
    labels_on = False
    try:
        _flags, _ = _integrity_kit()
        labels_on = bool(_flags.flag("signal_context_labels_flag"))
    except Exception:
        labels_on = False
    if labels_on:
        print("  context labels: ON (T1a <= %.1f%% of R1, F5 = 250d ROC vs index)"
              % LABEL_T1A_MAX_PCT)

    # 2026-11-22 — the market filter is a flag now. OFF keeps today's
    # behaviour exactly (the filter withholds the market); ON records the
    # verdict without letting it withhold anything.
    bypass = market_filter_bypassed()
    if bypass:
        print("  market filter: BYPASSED — the index verdict is recorded but "
              "does not gate publication")

    for mkt in mkts:
        cfg = MARKETS[mkt]
        # The index reading belongs to THIS market's session, so it is
        # pinned to that session (2026-12-05): a plan's market verdict is a
        # fact about its own session, not about the day the build ran.
        bars = bars_from_public(mkt)
        bar_date, at_modal, total = bars_freshness(bars)
        reading = index_up(cfg["index"], cfg.get("fallback"),
                           asof=bar_date or None)
        up, idx_date, idx_roc250, err, cached, idx_read, idx_fallback = reading
        market_state[mkt] = {"index": cfg["index"], "index_asof": idx_date,
                             "up": up, "error": err, "from_cache": cached,
                             # 2026-12-08: WHICH symbol answered.
                             # `index` is the CONFIGURED proxy; `index_read`
                             # is the series the numbers were measured on and
                             # `index_fallback` says whether it was a
                             # fallback. Without them a reader cannot check
                             # the reference the site published.
                             "index_read": idx_read,
                             "index_fallback": idx_fallback}
        publish, gate_key, note = market_filter_gate(mkt, up, err, bypass)
        if gate_key:
            screen[gate_key] = 1
            if regime_on:
                screen_by_market.setdefault(mkt, {})[gate_key] = 1
        if note:
            print(f"  !! {mkt}: {note}")
        if not publish:
            continue
        if bypass:
            # Say plainly that the filter did NOT gate this market, so a
            # reader of the payload can tell "the filter said no" from
            # "the filter was not asked". Absent while the flag is OFF, so
            # the published payload stays byte-identical.
            market_state[mkt]["filter_gated"] = False
        # Fail closed on stale bars. A limit price computed from an old bar is
        # not a conservative estimate, it is a wrong number wearing a fresh
        # timestamp — the exact "静默过期" failure. Skip the market and say so
        # rather than publishing it.
        market_state[mkt]["bars_asof"] = bar_date
        market_state[mkt]["bars_at_modal"] = f"{at_modal}/{total}"
        try:
            stale_days = (date.fromisoformat(idx_date[:10]) - date.fromisoformat(bar_date)).days
        except Exception:
            stale_days = None
        # Markets have different calendars; allow 4 days so a long weekend
        # (Golden Week, Easter) does not silently suppress a market.
        if not bar_date or (stale_days is not None and stale_days > 4):
            screen[f"{mkt}:BARS_STALE"] = 1
            if regime_on:
                screen_by_market.setdefault(mkt, {})[f"{mkt}:BARS_STALE"] = 1
            print(f"  !! {mkt}: bars end {bar_date} ({at_modal}/{total}) but index is "
                  f"{idx_date} — {stale_days}d behind, refusing to publish stale signals")
            continue

        # 2026-10-10: restrict to the CURRENT universe. bars_from_public() scans
        # every *_ohlc.json on disk, and public/<mkt>/ohlc/ keeps the files of
        # tickers a universe regen has since swapped out. Seven JP names dropped
        # from jp_universe_200.json on 10-08 were still producing live v2
        # signals two days later — the site published "today's plan" for stocks
        # it no longer tracks, and built_dashboard cannot see the difference
        # because it renders the same list from a different directory.
        # US must use us_published.json, NOT us_universe_200.json: build_dashboard
        # renders /us200/ from the published union (229 names, every ticker that
        # has ever had a page), and 35 of those are no longer in the rotating
        # 200. Filtering US by the universe would silently withdraw signals for
        # tickers the site still publishes a row for.
        _uni_path = {"jp200": REPO / "jp_universe_200.json",
                     "us200": REPO / "charts" / "us200" / "us_published.json"}.get(mkt)
        _uni: set[str] | None = None
        if _uni_path and _uni_path.exists():
            _uni = {str(t).replace(".", "_") for t in json.load(open(_uni_path))}
        elif mkt == "jp200":
            _uni = None

        for sym, df in bars.items():
            if _uni is not None and sym not in _uni:
                screen["dropped from universe"] = screen.get("dropped from universe", 0) + 1
                if regime_on:
                    _ms = screen_by_market.setdefault(mkt, {})
                    _ms["dropped from universe"] = _ms.get("dropped from universe", 0) + 1
                continue
            p, why = plan(mkt, sym, df, equity_basis(mkt),
                          labels_on=labels_on, idx_roc250=idx_roc250)
            screen[why] = screen.get(why, 0) + 1
            if regime_on:
                _ms = screen_by_market.setdefault(mkt, {})
                _ms[why] = _ms.get(why, 0) + 1
            if p:
                out_rows.append(p)

    out_rows.sort(key=lambda r: (r["market"], r["ret_5d_pct"]))  # most oversold first

    # 2026-12-08 — before anything is written for this session, the rebuilt
    # signals have to match the plan this session already published. The
    # payload, the CSV and any plan copy all come after this line, so a
    # drifted session writes NOTHING.
    session = max((str(s.get("asof") or "")[:10] for s in out_rows), default="")
    guard_published_plan(session, out_rows)

    payload = {
        "generated_for": "T-1 close",
        "rules": {
            "direction": "long only",
            "entry": ("limit BUY at S1, next session only; skip if the session opens at or "
                      "below S1. 2026-10-05: additionally REJECT the fill if that session "
                      "closes back below S1 — a touch that fails to hold is a broken level, "
                      "not a buy. Measured: halves trade count, ~doubles per-trade return on "
                      "both markets and both windows."),
            "stop": "S1 x (1 - 3 x ATR%)",
            "target": "none",
            "exit": f"close of session {PARAMS['hold']} after fill",
            "stock_filter": "T-1 close > 200d MA and 200d MA rising over 20 sessions",
            "market_filter": MARKET_FILTER_RULE,
            "guard_rails": "ATR% < 6%, 20d box width < 35%",
            "sizing": ("每單 1% 風險，單名上限 10% 名義；股數按交易所最小交易單位"
                       "（単元株数）向下取整，未能買到 1 個單位者標示為當日不落單。"
                       + "；".join(f"{m} 以 {equity_basis(m):,.0f} 本金計算"
                                  for m in ("us200", "jp200") if m in mkts)),
            "sizing_equity": {m: equity_basis(m) for m in ("us200", "jp200") if m in mkts},
            "markets": [m for m in ("us200", "jp200") if m in mkts],
        },
        "performance_source": V2_SOURCE,
        "performance_is_third_party": V2_IS_THIRD_PARTY,
        "setup_oos": V2_OOS,
        "market_state": market_state,
        "screen": screen,
        "count": len(out_rows),
        "signals": out_rows,
    }
    if regime_on:
        # The per-market funnel. Added AFTER the dict, so that with the
        # feature off the published payload is byte-identical: no new key.
        payload["screen_by_market"] = screen_by_market
    if bypass:
        # The published rule text must tell the truth about what gated the
        # plans. With the bypass on, the filter was read but did not gate,
        # and the payload says so at the top level too.
        payload["rules"]["market_filter"] = MARKET_FILTER_RULE_BYPASSED
        payload["market_filter_bypass"] = True

    if labels_on:
        payload["rules"]["context_labels"] = {
            "t1a_max_ext_to_r1_pct": LABEL_T1A_MAX_PCT,
            "rs_window_days": LABEL_RS_WINDOW_DAYS,
            "source": "research/2026-11-15-short-side/",
            "note": ("只讀標籤：唔會移除任何訊號，唔會改入場規則，唔會改勝率分子分母。"
                     "每單都會同時印出 ext_to_r1_pct，任何其他門檻都可以由呢個數推出。"),
        }

    # 2026-11-22 — the presentation block (historical fill rate + the entry
    # session) is attached only when the feature is on. OFF means the payload
    # carries no presentation field at all, so the published page is
    # byte-identical to the one from before the feature existed.
    if attach_presentation_if_enabled(payload, out_rows, market_state):
        print("  presentation: historical fill rates + entry session attached")

    forward_record_if_enabled(payload)

    attach_executability_if_enabled(payload, out_rows)

    # 2026-11-22 — Item 5: the cautionary side of every plan.
    # OFF means no field on any row, so the published payload is
    # byte-identical to the one from before the feature existed.
    if attach_directional_if_enabled(payload, out_rows):
        print("  directional: cautionary labels attached")

    # A2: stamp the receipt BEFORE the file is written. The receipt describes
    # the inputs this run actually read, so it has to be built here — after
    # every input has been read — not earlier.
    payload = attach_integrity_receipt(payload, markets=mkts)

    (REPO / "public" / "v2-signals.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    csv_p = REPO / "data" / "v2_signals.csv"
    csv_p.parent.mkdir(exist_ok=True)
    if out_rows:
        with open(csv_p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
            w.writeheader()
            w.writerows(out_rows)

    print(f"v2 signals: {len(out_rows)} limit orders")
    print(f"  market filter: { {k: v['up'] for k, v in market_state.items()} }")
    print(f"  screen: {screen}")
    for m in ("us200", "jp200"):
        n = sum(1 for r in out_rows if r["market"] == m)
        print(f"  {m}: {n}")


if __name__ == "__main__":
    main()
