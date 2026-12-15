#!/usr/bin/env python3
"""
build_home.py — Build the win9you.com home page with live data.

Reads the top 5 actionable tickers (highest win% BUY or SELL) from
HK + US action_plan JSON + backtest JSON, plus market regime stats.

Output: /Users/kenken/dev/dsa-hk/public/index.html
"""
from __future__ import annotations
import json
import shutil
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
import perf_figures
from mobile_nav import mobile_bottom_nav
import staleness
import build_state
from build_dashboard import site_label
import os as _os_i18n

# 2026-08-30: i18n — zh / en per-string translation
_SITE_LANG = _os_i18n.environ.get("SITE_LANG", "zh")
_STRINGS = {
    # 2026-10-07: dropped "AI". The hero one screen below says every number is
    # computed deterministically in Python from T-1 close OHLC with zero LLM
    # involvement, and the methodology page documents the same. Calling the
    # product an "AI trading dashboard" one line above that is the kind of
    # claim the site has just spent a month retracting elsewhere — a visitor
    # who reads both halves sees the contradiction. What it actually does is
    # deterministic multi-horizon signal generation; that is the stronger
    # sell because it is checkable. To restore the old wording, put "AI " back
    # in front of the two strings below.
    "home_subtitle_zh": {"zh": "多週期交易決策儀表板", "en": "Multi-Horizon Trading Decision Dashboard"},
    "home_meta_desc": {
        "zh": "每晚收市後為美股、日股計行動計劃：入場價、止損位、離場規則。只做多，收市企穩支持位先成交，3 倍 ATR 止損，第 10 個交易日離場。全部數字由 Python 對 T-1 收市 OHLC 確定性計出，零 LLM 幻覺。每單優勢不等於跑贏大市 —— 實測與限制見方法論頁。港股目前仍用舊版引擎，未納入 v2。",
        "en": "After each close, an action plan for US and Japanese stocks: entry, stop and exit. Long only, fills only if the session closes back above support, 3x ATR stop, time exit on the 10th session. Every number is computed deterministically in Python from T-1 close OHLC — zero LLM hallucination. A per-trade edge is not the same as beating the market; measured results and limits on the methodology page. Hong Kong still runs the older engine and is not part of v2."
    },
    "home_lede_zh": {
        "zh": (
            "每晚收市後，對 <b>{US} 隻美股、{JP} 隻日股</b>"
            "計一次行動計劃：入場價、止損位、離場規則。"
            "<b>全部數字由 Python 對 T-1 收市 OHLC 確定性計出，零 LLM 幻覺</b>。"
            "<br><br>"
            "{RULE}"
            "<br><br>"
            "<b style=\"color: var(--amber);\">港股未納入 v2。</b>"
            "實測之後港股喺 v2 之下係負數：按 <b>0.25%</b> 來回成本"
            "（本頁三個市場統一用呢個口徑，係現有數據入面最苛刻嗰個），"
            "2016–26 年化 v2 <b>{HK_V2}</b>、同一批股票等權持有 <b>{HK_EW}</b>，"
            "即係落後 <b>{HK_GAP} 個百分點/年</b>；成本收到零"
            "（v2 {HK_V2_FREE}）都仲係落後 <b>{HK_GAP_FREE} 點</b>。"
            "唔係成本問題，係規則本身喺港股冇效，"
            "所以引擎目前只行美股同日股；<a href=\"/hk200/\">/hk200/</a> 顯示嘅仍然係舊版引擎。"
            "<br><br>"
            "<b style=\"color: var(--amber);\">呢個係一個規則，唔係一個保證。</b>"
            "每單表現係實測，但<b>每單有優勢 ≠ 跑贏大市</b>。同一批股票純粹等權持有，"
            "2016–26 年化：美股 v2 <b>{US_V2}</b> vs 等權 <b>{US_EW}</b>"
            "（{US_VERDICT} <b>{US_GAP}</b> 點/年）；"
            "日股 v2 <b>{JP_V2}</b> vs 等權 <b>{JP_EW}</b>"
            "（{JP_VERDICT} <b>{JP_GAP}</b> 點/年）。"
            "差距喺單一十年窗口內量度，唔係預測。"
            "<br>"
            "<b>而且呢啲差距唔穩定</b> —— 分兩段睇（點/年）：美股 2016–20 "
            "<b>{US_GAP_EARLY}</b>、2021–26 <b>{US_GAP_LATE}</b>；"
            "日股 <b>{JP_GAP_EARLY}</b>、<b>{JP_GAP_LATE}</b>；"
            "港股 <b>{HK_GAP_EARLY}</b>、<b>{HK_GAP_LATE}</b>。"
            "<b>三個市場全期數字都會變號</b>，代表差額主要由單一大市 regime 決定，"
            "<b>唔應該當成一個可持續 alpha 去引用</b>。"
            "<br>"
            "同一批數字如果用 <b>0.10%</b> 成本：美股{US_VERDICT_MID} <b>{US_GAP_MID}</b> 點、"
            "日股{JP_VERDICT_MID} <b>{JP_GAP_MID}</b> 點、港股落後 <b>{HK_GAP_MID}</b> 點。"
            "上面 0.25% 係三個市場之中現有數據最苛刻嗰個口徑，兩個成本一齊列，"
            "唔想畀人一句「揀咗個对自己有利嘅成本」。"
            "<br>"
            "每個市場嘅差距喺邊個來回成本會變號（美股／日股／港股 × 兩個窗口）："
            "<a href=\"/methodology.html#cost-flip\"><b>成本敏感度表 →</b></a>"
            "<br><br>"
            "<b style=\"color: var(--amber);\">2026-10-17 修正記錄：以上等權數字之前係錯嘅。</b>"
            "舊基準將每隻股票「當月平均日收益」廣播落嗰個月嘅每一個交易日，"
            "等於用算術平均代替真實價格路徑，令等權年化虛高 <b>2.0 至 3.7 個百分點</b>"
            "（美股 +2.6、日股 +2.0、港股 +3.7），亦即係令規則睇落比實際差。"
            "三個市場全部受影響，已改為真實月度再平衡並重跑。"
            "<a href=\"/methodology\">完整方法論同修正記錄 →</a>"
        ),
        "en": (
            "After each close, an action plan for <b>{HK} Hong Kong, {US} US and {JP} Japanese stocks</b>: "
            "entry price, stop level, exit rule. "
            "<b>Every number is computed deterministically in Python from T-1 close OHLC — zero LLM hallucination.</b>"
            "<br><br>"
            "{RULE}"
            "<br><br>"
            "<b style=\"color: var(--amber);\">This is a rule, not a promise.</b> The per-trade result is measured, "
            "but <b>a per-trade edge is not the same as beating the market</b>. Holding the same names "
            "passively and equally weighted, over 2016-26 at a <b>0.25%</b> round-trip cost "
            "(one uniform, deliberately harsh cost for all three markets): "
            "US v2 <b>{US_V2}</b> vs equal weight <b>{US_EW}</b> "
            "({US_VERDICT_EN} by <b>{US_GAP}</b>pp/yr); "
            "Japan v2 <b>{JP_V2}</b> vs equal weight <b>{JP_EW}</b> "
            "({JP_VERDICT_EN} by <b>{JP_GAP}</b>pp/yr). "
            "These are measured over one ten-year window, not forecasts."
            "<br>"
            "<b>And these gaps are not stable.</b> Split into two halves (pp/yr): US "
            "<b>{US_GAP_EARLY}</b> in 2016-20 and <b>{US_GAP_LATE}</b> in 2021-26; "
            "Japan <b>{JP_GAP_EARLY}</b> and <b>{JP_GAP_LATE}</b>; "
            "Hong Kong <b>{HK_GAP_EARLY}</b> and <b>{HK_GAP_LATE}</b>. "
            "<b>The sign flips in all three markets</b>, so the full-window number is "
            "driven by a single market regime and <b>should not be quoted as a durable alpha</b>."
            "<br>"
            "On the same data at a <b>0.10%</b> round-trip cost: US {US_VERDICT_MID} equal weight by "
            "<b>{US_GAP_MID}</b>pp/yr, Japan {JP_VERDICT_MID} by <b>{JP_GAP_MID}</b>pp/yr, Hong Kong trails "
            "by <b>{HK_GAP_MID}</b>pp/yr. The 0.25% figure above is the harshest cost that exists for all "
            "three markets; both costs are shown rather than only the one that reads best. "
            "<a href=\"/methodology.html#cost-flip\"><b>Cost sensitivity table (where each gap crosses zero) →</b></a>"
            "<br><br>"
            "<b style=\"color: var(--amber);\">Correction log, 2026-10-17: the equal-weight figures above were previously wrong.</b> "
            "The old benchmark broadcast each stock's <i>mean daily return for the month</i> onto every session "
            "in that month, compounding the arithmetic mean instead of the realised price path. That inflated "
            "equal-weight returns by <b>2.0 to 3.7pp/yr</b> (US +2.6, Japan +2.0, HK +3.7) — i.e. it made the "
            "rule look worse than it was. All three markets were affected; the benchmark is now a true monthly "
            "rebalance and every figure above was recomputed from it. "
            "<a href=\"/methodology\">Full methodology and correction log →</a>"
        ),
    },
    "home_today_actionable": {"zh": "今日 <em>actionable</em>", "en": "Today's <em>actionable</em>"},
    # 2026-11-22 — the date-based variant. "今日" is a relative claim about
    # a build that is frozen the moment it ships; the date it covers is true
    # whenever the page is read.
    "home_latest_actionable": {"zh": "最新一批 <em>actionable</em>", "en": "Latest <em>actionable</em>"},
    "home_how_it_works": {"zh": "HOW IT WORKS · 10 步方法論", "en": "HOW IT WORKS · 10-step methodology"},
    "home_regime": {"zh": "Market regime", "en": "Market regime"},
    "home_phase_dist": {"zh": "PHASE DISTRIBUTION", "en": "PHASE DISTRIBUTION"},
    "home_action_dist": {"zh": "ACTION DISTRIBUTION", "en": "ACTION DISTRIBUTION"},
    "home_hero_universe": {"zh": "Universe: <b>{n} {market} names</b>",
                         "en": "Universe: <b>{n} {market} names</b>"},
    "home_hero_t1": {"zh": "T-1 data: <b>{t1}</b>", "en": "T-1 data: <b>{t1}</b>"},
    "home_hero_updated": {"zh": "Updated: <b>{t} HKT</b>", "en": "Updated: <b>{t} HKT</b>"},
    "home_hero_phase": {"zh": "Phase dist: <b style=\"color: {color};\">{dist}</b>",
                        "en": "Phase dist: <b style=\"color: {color};\">{dist}</b>"},
    "home_hero_action": {"zh": "Action dist: <b>{dist}</b>", "en": "Action dist: <b>{dist}</b>"},
}


def _universe_counts() -> dict:
    """Count published ticker pages per market from the actual public/ tree.

    The hero used to hardcode "200 HK + 200 US" while US actually publishes 222
    ticker pages, and JP was missing entirely. Typed counts drift from the build;
    counted ones cannot.
    """
    out = {}
    for mkt in ("hk200", "us200", "jp200"):
        d = Path(__file__).resolve().parent.parent / "public" / mkt / "ticker"
        out[mkt[:2].upper()] = len(list(d.glob("*.html"))) if d.is_dir() else 0
    return out


def _rule_source():
    """The ONE place the published rule is written down.

    Imported lazily: the module reaches the flag registry, and a build
    script must not carry that import at module level.
    """
    import rule_source
    return rule_source


def _feature_on(key: str) -> bool:
    """Is a presentation feature switched on?

    The build path asks for a FEATURE, never for a flag: a flag name in a
    build script is exactly what the needle scan exists to prevent, and an
    unknown key must read as OFF rather than raising into a build.
    """
    try:
        import feature_gate as _FG
        return bool(_FG.on(key))
    except Exception:
        return False


def _mf_phrase() -> str:
    """How the market filter is described in the homepage lede.

    2026-11-23. The market filter became a flag. With the bypass on, the
    live product publishes plans even while the index is below its 200-day
    MA, so the lede has to say THAT. A page that describes a rule the
    product does not follow is worse than no description at all.

    The wording now comes from the rule source, so this card and the lede
    cannot disagree about the same filter.
    """
    try:
        clauses = dict(_rule_source().rule_clauses("zh"))
    except Exception:
        return "大市指數都要喺自己嘅 200 天線之上"
    return clauses.get("大市過濾", "大市指數都要喺自己嘅 200 天線之上")


def _index_label(v: dict) -> str:
    """The symbol a reader can check the numbers against.

    2026-12-08: the payload names the CONFIGURED index (`index`) whatever
    answered the read. On 2026-12-04 SPY was rate-limited, Yahoo's ^GSPC
    fallback answered, and the published US reference - 6.2% - was ^GSPC's
    reading under SPY's name. The number was right; the label was not, and
    nothing on the page let a reader check which series produced it.

    The payload now also carries `index_read` (the series that actually
    answered) and `index_fallback`. So the page names the series behind
    the number, and a fallback says so out loud: "SPY（實際讀數 ^GSPC）".

    The wording is deliberately unchanged whenever the read WAS the
    configured index, so a page whose reading came from its own proxy does
    not move a byte. Only a fallback says anything new.

    A missing `index_read` is not a reason to print "?" - that is how a
    reader ends up with no symbol at all. It falls back to the configured
    name, which is what the page said before the attribution existed. The
    values are the engine's own configured symbols, not reader input, so
    they need no escaping here any more than `index` never did.
    """
    configured = str(v.get("index") or "")
    read = str(v.get("index_read") or "")
    if not read or read == configured:
        return configured or "?"
    if v.get("index_fallback"):
        return f"{configured}（實際讀數 {read}）"
    # index_read names a different series but the payload does not claim a
    # fallback happened: name the series that answered, without asserting
    # more than the payload asserts.
    return read


def _regime_rows(mstate: dict) -> str:
    """The market-filter card's rows, in words a reader can use.

    2026-11-23. The card printed one word for two very different
    situations: "向下 / 未知" appeared both when the index really was
    below its 200-day average AND when the index could not be read at all.
    A reader cannot tell those apart, and the second one is a data problem
    the site should name rather than hide behind a slash.
    """
    rows = []
    for k, v in sorted((mstate or {}).items()):
        if v.get("error"):
            verdict, cls = "指數數據讀唔到", "text-dim"
        elif v.get("up"):
            verdict, cls = "喺 200 天線之上", "text-bull"
        else:
            verdict, cls = "喺 200 天線之下", "text-bear"
        rows.append(
            f'<div class="flex justify-between"><span class="text-dim">'
            f'{k.upper()} 指數 {_index_label(v)}</span>'
            f'<span class="mono {cls}">{verdict}</span></div>')
    return "".join(rows) or '<div class="text-dim">—</div>'


# The order the funnel rows are shown in: the survivors first, then the
# rejects in the order a reader meets them, and the market-level notes
# last (they are notes, not counts).
_FUNNEL_ORDER = ["ok", "not in uptrend", "guard rail (ATR/box)",
                 "insufficient history", "degenerate risk",
                 "dropped from universe"]


def _regime_line(mstate: dict) -> str:
    """The regime, in ONE line.

    2026-12-02: the front page used to carry a two-card regime section -
    one card per index with its own verdict, one card for the screening
    funnel - and the first-time visitor had to scroll past all of it to
    reach a plan. The brief (docs/signals-first-restructure-brief.md) keeps
    ONE line on the front page ("SPY 向上 · 1306.T 向上") and moves the
    detail to /methodology.

    The wording comes from the same market_state the card used, so the one
    line cannot say something the detail would contradict. A market whose
    index could not be read says so - "向上 / 向下" used to hide an unread
    index behind a slash.
    """
    bits = []
    try:
        order = _rule_source().market_sort_key
    except Exception:
        order = lambda k: str(k)
    for k, v in sorted((mstate or {}).items(), key=lambda kv: order(kv[0])):
        idx = _index_label(v)
        if v.get("error"):
            bits.append(f'<span class="text-dim">{idx} 讀唔到</span>')
        elif v.get("up"):
            bits.append(f'<span class="text-bull">{idx} 向上</span>')
        else:
            bits.append(f'<span class="text-bear">{idx} 向下</span>')
    return " · ".join(bits) or '<span class="text-dim">—</span>'

def _funnel_block(payload: dict) -> str:
    """The screening funnel, as a reader can follow it.

    2026-11-23. The page printed ONE flat counter set for two markets, so
    "ok 127" read as one market's result: the US appeared to have four
    rows and Japan one, which looked like a build bug. The counters were
    right; the REPORTING merged them. So the funnel is shown per market,
    and every internal key is written in words.
    """
    rs = _rule_source()
    screen = (payload or {}).get("screen", {}) or {}
    per = (payload or {}).get("screen_by_market") or {}

    def _row(label: str, value) -> str:
        if value is None:
            return (f'<div class="text-dim" style="font-size: var(--text-xs);">'
                    f'{label}</div>')
        return (f'<div class="flex justify-between"><span class="text-dim">{label}</span>'
                f'<span class="mono">{value}</span></div>')

    if not per:
        # The payload predates the per-market counters (the producer adds
        # them only when the feature is on). Fall back to the flat list —
        # still in words, never in internal keys.
        return ("".join(_row(rs.funnel_label(k, "zh"), v)
                        for k, v in screen.items())
                or '<div class="text-dim">—</div>')

    def _rank(reason: str) -> int:
        return _FUNNEL_ORDER.index(reason) if reason in _FUNNEL_ORDER \
            else len(_FUNNEL_ORDER)

    out = []
    for mkt, counts in sorted(per.items(), key=lambda kv: rs.market_sort_key(kv[0])):
        ordered = sorted(
            counts.items(),
            key=lambda kv: (rs.funnel_is_note(rs.funnel_reason(kv[0])),
                            _rank(rs.funnel_reason(kv[0]))))
        rows = []
        for k, v in ordered:
            reason = rs.funnel_reason(k)
            rows.append(_row(rs.funnel_label(reason, "zh"),
                             None if rs.funnel_is_note(reason) else v))
        out.append(
            f'<div style="margin-top: var(--sp-3);">'
            f'<div class="text-dim" style="font-size: var(--text-xs); '
            f'font-weight:600;">{rs.market_name(mkt)}</div>'
            f'<div style="display:grid; gap: var(--sp-2); margin-top: var(--sp-2);">'
            + "".join(rows) + '</div></div>')
    return "".join(out) or '<div class="text-dim">—</div>'


def T_strict(key: str, **kw) -> str:
    """Like T() but never swallows a formatting error.

    2026-10-17: T() does `except Exception: pass`, so a renamed placeholder
    silently leaves a literal "{HK_V2}" on the published page. These figures are
    performance claims about someone's money, so a broken format must stop the
    build rather than ship.
    """
    entry = _STRINGS.get(key, {})
    v = entry.get(_SITE_LANG) or entry.get("zh") or key
    # {MF} is filled BEFORE the .format() call: the market filter's wording
    # depends on a flag, and a leftover "{MF}" on the published page would be
    # a rule description nobody can read.
    v = v.replace("{MF}", _mf_phrase())
    return v.format(**kw)


_RETEST_SUMMARY = perf_figures.SUMMARY
_PUBLISH_WINDOW = perf_figures.WINDOW
_PUBLISH_COST = perf_figures.COST


def _perf() -> dict:
    """10-year v2-vs-equal-weight figures. Thin wrapper over perf_figures so
    self_test.py can assert the page matches its source; the loader itself is
    shared with mobile_nav.py (which renders the same figures on ~200 HK pages).
    """
    return perf_figures.load()


def _perf_fmt(p: dict) -> dict:
    return perf_figures.fmt(p, _SITE_LANG)


def T(key: str, **kw) -> str:
    """Translate string by key, returning zh or en based on _SITE_LANG."""
    entry = _STRINGS.get(key, {})
    v = entry.get(_SITE_LANG) or entry.get("zh") or key
    v = v.replace("{MF}", _mf_phrase())
    if kw:
        try:
            v = v.format(**kw)
        except Exception:
            pass
    return v


def t_minus_1(market: str | None = None) -> date:
    """Return T-1 = last trading day (skip Sat/Sun), per market.

    Home page mixes HK + US cards: HK data may be today (after 16:00 HKT close)
    while US data is still the previous session. Header shows the HK date
    (HK-first product); pass market='US' for the US session date.

    Override with DSA_T_MINUS_1_HK / DSA_T_MINUS_1_US, or DSA_T_MINUS_1 (both).

    2026-10-02: LEAKS_ASOF is now the single override shared with
    build_dashboard.py, so a rebuild can pin the T-1 label to the date the
    bars actually end on. Without it the home page printed 2026-10-01 while
    every hub said 2026-09-29 — the two disagreed on the same deploy.
    """
    import os as _os
    if market:
        override = _os.environ.get(f"DSA_T_MINUS_1_{market}")
        if override:
            from datetime import datetime as _dt
            return _dt.strptime(override, "%Y-%m-%d").date()
    override = _os.environ.get("DSA_T_MINUS_1")
    if not override:
        override = _os.environ.get("LEAKS_ASOF")
    if override:
        from datetime import datetime as _dt
        return _dt.strptime(override, "%Y-%m-%d").date()
    today = date.today()
    if today.weekday() == 0:  # Monday
        return today - timedelta(days=3)  # Friday
    elif today.weekday() == 6:  # Sunday
        return today - timedelta(days=2)  # Friday
    elif today.weekday() == 5:  # Saturday
        return today - timedelta(days=1)  # Friday
    else:
        return today - timedelta(days=1)

REPO = Path("/Users/kenken/dev/dsa-hk")
PUBLIC = REPO / "public"


def _jsver(name: str) -> str:
    """Cache-buster for the freshness scripts (same one-hash-one-URL rule as
    the stylesheet: a visitor who loaded the page before the script changed
    would otherwise keep running the old check).

    ONE HASH PER FILE, not one hash for the pair: the content-stamp rule is
    sha1 of the file the URL actually points at, so a combined digest stamps
    both URLs with a value neither of them has — and the asset gate then
    rejects every page that loads them.
    """
    import hashlib
    from pathlib import Path
    try:
        p = Path(__file__).resolve().parent.parent / "public" / "static" / name
        return hashlib.sha1(p.read_bytes()).hexdigest()[:8]
    except Exception:
        return "0"


def _cssver() -> str:
    """Cache-buster shared by every builder — see build_static._CSS_VERSION.
    build_home used today's date, so a CSS change was invisible to anyone who
    had already loaded the site that day."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from build_static import _CSS_VERSION
        return _CSS_VERSION()
    except Exception:
        return "1"

HK_OUT = Path("/Users/kenken/dev/dsa-hk/charts/hk200")
US_OUT = Path("/Users/kenken/dev/dsa-hk/charts/us200")
BACKTEST_OUT = Path("/Users/kenken/dev/dsa-hk/data/backtest_out")


def load_ticker_json(ticker: str, market: str) -> dict | None:
    safe = ticker.replace(".", "_")
    base = HK_OUT if market == "HK" else US_OUT
    p = base / f"{safe}.json"
    if not p.exists():
        return None
    try:
        return json.load(open(p))
    except Exception:
        return None


def load_backtest(ticker: str) -> dict | None:
    safe = ticker.replace(".", "_")
    p = BACKTEST_OUT / f"{safe}.json"
    if not p.exists():
        return None
    try:
        return json.load(open(p))
    except Exception:
        return None


def pick_recent_edge(bt):
    """Best ANY-strategy edge (n>=5 + win>=50) — kept for reference/stats."""
    if not bt or not bt.get("windows"):
        return None
    for w in ("60", "90", "30", "197"):
        wd = bt["windows"].get(w)
        if not wd:
            continue
        for strat, data in wd.items():
            n = data.get("n", 0)
            win = data.get("win_pct", 0)
            tot = data.get("total_pnl", 0)
            if n >= 5 and tot > 0 and win >= 50:
                return {
                    "strategy": strat,
                    "window": w,
                    "win_pct": win,
                    "n": n,
                    "total_pnl": tot,
                }
    return None


def wilson_lower(wins: float, n: float, z: float = 1.96) -> float:
    """Lower bound of the Wilson score interval for a win rate, in percent.

    2026-10-05: the homepage was printing raw win% as the headline, so a card
    could read "100% win (60d, n=5)" — five trades in a row is not a 100%
    probability, it is a sample of five. The Wilson lower bound is what the
    data actually supports at ~95% confidence: 5/5 lands near 57%, which is
    both defensible and still the strongest number in the set. Raw % is kept
    alongside for transparency, but the bound is what we lead with and sort on.
    """
    if not n or n <= 0:
        return 0.0
    p = max(0.0, min(1.0, wins / n))
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return max(0.0, (centre - margin) / denom) * 100


def pick_plan_edge(bt, plan_strategy):
    """2026-08-28 methodology fix: TODAY'S plan strategy's own backtest stats.

    Home cards used to badge a BUY plan with "SELL_R1 86% win" from a different
    strategy. Only the plan strategy's own window stats (n>=5) qualify now.

    2026-10-05: also returns a Wilson lower bound so callers can display a
    sample-size-aware number instead of the raw rate.
    """
    if not bt or not bt.get("windows") or not plan_strategy:
        return None
    if plan_strategy.startswith("WAIT"):
        return None
    for w in ("60", "90", "30", "197"):
        wd = bt["windows"].get(w)
        if not wd:
            continue
        data = wd.get(plan_strategy)
        if not data:
            continue
        if data.get("n", 0) >= 5:
            n = data.get("n", 0)
            win_pct = data.get("win_pct", 0)
            return {
                "strategy": plan_strategy,
                "window": w,
                "win_pct": win_pct,
                "n": n,
                "wins": round(win_pct / 100 * n),
                "wilson": wilson_lower(round(win_pct / 100 * n), n),
                "total_pnl": data.get("total_pnl", 0),
            }
    return None


def collect_actionables(market: str, top_n: int = 5):
    """Pick top N actionable tickers (BUY or SELL with defensible win rate).

    2026-08-28: selection + display both use the PLAN strategy's own win%
    (n>=5 floor). A card is only picked if today's advised strategy itself has
    >=50% historical win rate — no more cross-strategy win% laundering.

    2026-10-05: the >=50% gate and the ranking now use the Wilson lower bound,
    not the raw rate, so a "100% on n=5" strategy can no longer outrank a
    genuine 60% on n=40. Returns (cards, funnel) where funnel reports how many
    signals were seen and how many cleared the bar, so the homepage can state
    the funnel instead of printing a bare "2 of 105" that reads as emptiness.
    """
    base = HK_OUT if market == "HK" else US_OUT
    universes_path = REPO / "hk_universe_200.json" if market == "HK" else US_OUT / "us_top200_fresh.json"
    if not universes_path.exists():
        return [], {"signals": 0, "qualified": 0}
    universe = json.load(open(universes_path))

    rows = []
    signals = 0
    for tk in universe:
        tj = load_ticker_json(tk, market)
        if not tj:
            continue
        ap = tj.get("action_plan", {})
        verdict = ap.get("verdict", "WAIT")
        if verdict == "WAIT":
            continue
        signals += 1
        bt = load_backtest(tk)
        plan_edge = pick_plan_edge(bt, ap.get("strategy"))
        if not plan_edge or plan_edge["wilson"] < 50:
            continue

        # 2026-10-05: same flat-JP-schema guard as build_dashboard.py
        from build_dashboard import snapshot_quote
        _q = snapshot_quote(tj)
        rows.append({
            "ticker": tk,
            "name": _q["name"],
            "last": _q["last"],
            "chg": _q["chg_pct"],
            "verdict": verdict,
            "trigger": ap.get("trigger_price"),
            "target": ap.get("target_price"),
            "stop": ap.get("stop_price"),
            "edge": plan_edge,
            "phase": tj.get("phase", ""),
            "market": market,
        })

    # Sort: by Wilson lower bound desc (sample-size aware), then total_pnl desc
    rows.sort(key=lambda r: (-r["edge"]["wilson"], -r["edge"]["total_pnl"]))
    return rows[:top_n], {"signals": signals, "qualified": len(rows)}


def collect_phase_stats():
    """Compute aggregate phase distribution across HK + US."""
    stats = {"BUY": 0, "SELL": 0, "WAIT": 0, "phase": {}}
    for market, base in [("HK", HK_OUT), ("US", US_OUT)]:
        universes_path = REPO / "hk_universe_200.json" if market == "HK" else US_OUT / "us_top200_fresh.json"
        if not universes_path.exists():
            continue
        universe = json.load(open(universes_path))
        for tk in universe:
            tj = load_ticker_json(tk, market)
            if not tj:
                continue
            ap = tj.get("action_plan", {})
            verdict = ap.get("verdict", "WAIT")
            stats[verdict] = stats.get(verdict, 0) + 1
            phase = tj.get("phase", "unknown")
            stats["phase"][phase] = stats["phase"].get(phase, 0) + 1
    return stats


def fmt(x, dp=2):
    if x is None:
        return "—"
    try:
        return f"{float(x):,.{dp}f}"
    except Exception:
        return str(x)


def render_signal_card(row):
    verdict = row["verdict"]
    cls = "bull" if verdict == "BUY" else "bear"
    action_cls = "buy" if verdict == "BUY" else "sell"
    safe = row["ticker"].replace(".", "_")
    market = row["market"]
    detail_url = f"/{market.lower()}200/ticker/{safe}"
    edge = row["edge"]
    return f'''
      <a href="{detail_url}" class="signal-card {cls}">
        <div>
          <div class="signal-ticker">{row["ticker"]}</div>
          <div class="signal-name">{row["name"]}</div>
          <div class="signal-name" style="margin-top: var(--sp-2);">本策略歷史: {edge["strategy"]} · 勝率下限 <b>{edge["wilson"]:.0f}%</b> ({edge["wins"]}/{edge["n"]} 單, {edge["window"]}d, 95% Wilson)</div>
        </div>
        <span class="signal-action-large {action_cls}">{verdict}</span>
        <div class="signal-detail">{fmt(row["trigger"])} → <b>{fmt(row["target"])}</b> · stop {fmt(row["stop"])}</div>
      </a>'''


def data_asof(market: str) -> str:
    """T-1 for a market, derived from that market's own chart JSONs.

    2026-10-02: JP traded 2026-10-01 while HK/US last closed 2026-09-30, so a
    single HK-derived label is wrong for two of three markets. Mirrors
    build_dashboard.data_asof(); the header now prints each market's own date.
    """
    from collections import Counter
    import json as _json
    REPO = Path("/Users/kenken/dev/dsa-hk")
    src = {"HK": REPO / "charts/hk200", "US": REPO / "charts/us200",
           "JP": REPO / "data/jp200"}.get(market)
    if not src or not src.is_dir():
        return t_minus_1(market).isoformat()
    c = Counter()
    for f in src.glob("*.json"):
        if f.name.endswith("_ohlc.json"):
            continue
        try:
            d = _json.load(open(f))
            dt = (d.get("last_bar") or {}).get("date")
            if dt:
                c[dt] += 1
        except Exception:
            continue
    return c.most_common(1)[0][0] if c else t_minus_1(market).isoformat()


def load_v2_signals():
    """The published v2 signal set — the ONLY thing the homepage may call a signal.

    2026-10-06: the lower half of the homepage was still rendering the v1
    action_plan stream (charts/<mkt>/<sym>.json + data/backtest_out), so it
    published BUY_S1 / SELL_R1 cards, a SELL signal, a target price and a
    Wilson win-rate badge — while the hero directly above described v2 as
    long-only, target-free, and named none of those strategies. Two engines,
    one page, mutually exclusive rule sets.

    v2 is the engine the hero, the methodology page and llms.txt all describe,
    and the engine build_v2_signals.py actually publishes, so the homepage now
    reads the same payload the rest of the site does. Returns (payload, signals).

    HK is absent from this payload by design (build_v2_signals.INCLUDE_HK=False,
    "study found HK is ~0 edge after 0.45% round-trip"), which is why the
    homepage now says so out loud instead of counting HK in a universe that
    the live engine does not scan.
    """
    p = REPO / "public" / "v2-signals.json"
    if not p.exists():
        return None, []
    try:
        payload = json.load(open(p))
    except Exception:
        return None, []
    return payload, payload.get("signals", []) or []


def _caution_labels(sig: dict, shown=None) -> list[str]:
    """The cautionary labels this signal carries that the shown list omits.

    Read from the payload's caution field: the producer publishes the
    list, this renderer prints it. With the feature off there is no field,
    the list is empty, and the page says nothing new.
    """
    c = (sig or {}).get("caution") or {}
    labels = [str(x).strip() for x in (c.get("labels") or []) if str(x).strip()]
    already = {str(x).strip() for x in (shown or []) if str(x).strip()}
    return [x for x in labels if x not in already]


SPOTLIGHT_PER_MARKET = 3
SPOTLIGHT_MARKET_ORDER = ("us200", "jp200")


def spotlight_groups(ranked: list[dict],
                     per_market: int = SPOTLIGHT_PER_MARKET
                     ) -> list[tuple[str, list[dict]]]:
    """The homepage spotlight: one leaderboard per market (2026-12-15).

    The homepage used to take the six closest signals across BOTH markets, so
    one market could take five of the six slots and the other market vanished
    from the front page - a reader asking for "the closest six plans" got
    one market's list and called it both.

    The rule has NOT changed: still closest to the S1 trigger, still ranked by
    distance, and inside a market nothing is added, dropped or re-ranked. What
    changed is that each market now shows its own closest three. Nothing is
    filtered out of the published set either - every signal is still on
    /us200/ and /jp200/.
    """
    by_mkt: dict[str, list[dict]] = {}
    for s in ranked:
        by_mkt.setdefault(str(s.get("market") or "?"), []).append(s)
    out: list[tuple[str, list[dict]]] = []
    others = [m for m in sorted(by_mkt) if m not in SPOTLIGHT_MARKET_ORDER]
    for mkt in list(SPOTLIGHT_MARKET_ORDER) + others:
        sel = by_mkt.get(mkt)
        if sel:
            out.append((mkt, sel[:per_market]))
    return out


def spotlight_footer_text(n_total: int, groups: list[tuple[str, list[dict]]],
                          show_presentation: bool = True) -> str:
    """The line under the spotlight cards (2026-12-15).

    It used to be a literal "以上 6 個" - a number that goes stale the moment
    the card count or the market split changes. It is built from the cards
    that are actually shown.
    """
    n_shown = sum(len(sel) for _m, sel in groups)
    parts = " + ".join(f"{m.upper()} {len(sel)}" for m, sel in groups) or "—"
    buf = ("；緩衝 = 距入場距離 ÷ 收市價嘅 14 日 ATR（數字細 = 個股平靜）"
           if show_presentation else "")
    return (f"以上 {n_shown} 個係 {n_total} 個訊號中最接近觸發入場位嘅"
            f"（每個市場分開排：{parts}），按距 S1 距離排序{buf}。")


def _atr_buffer(sig: dict) -> float | None:
    """How many ATRs the entry is away from the close (2026-12-15).

    The same 1% distance means very different things for a quiet stock and for
    a wild one: 1% of a 1.5%-ATR stock is two thirds of an ATR away, 1% of a
    4.8%-ATR stock is a fifth of one. Both numbers are already published
    (dist_to_entry_pct and atr_pct), so this is arithmetic on published
    fields - it introduces no number the site has not already published.
    """
    dist = sig.get("dist_to_entry_pct")
    atr = sig.get("atr_pct")
    if dist is None or atr is None:
        return None
    try:
        d = abs(float(dist))
        a = float(atr)
    except (TypeError, ValueError):
        return None
    if a <= 0 or d < 0.05:
        # d < 0.05 is the threshold the card uses for 已到入場位; a buffer of
        # 0.00 ATR next to that wording is noise, not context.
        return None
    return d / a


def render_v2_card(sig: dict, show_presentation: bool = True) -> str:
    """One v2 signal row. No win-rate badge: that number belongs to the retired
    v1 backtests and our own study found the metric carries no predictive power.

    show_presentation comes from the page: the card never asks whether a
    on, it renders what the page hands it.
    """
    sym = sig["symbol"]
    mkt = sig.get("market", "")
    safe = sym.replace(".", "_")
    link = f"/{mkt}/ticker/{safe}"
    close = sig.get("last_close")
    entry = sig.get("entry_s1")
    stop = sig.get("stop")
    sd = sig.get("stop_dist_pct")
    dist = sig.get("dist_to_entry_pct")
    if dist is None or close in (None, 0) or entry is None:
        dist_txt = "已到入場位"
    else:
        d = abs(dist)
        dist_txt = "已到入場位" if d < 0.05 else f"距入場 <b>{d:.2f}%</b>"

    # 2026-12-15 - the distance in ATR units, so a reader can compare a
    # quiet stock with a wild one. The page decides whether to show it (one
    # switch for the whole display change); the card renders what it is given.
    buf_html = ""
    if show_presentation:
        _buf = _atr_buffer(sig)
        if _buf is not None:
            buf_html = (
                f' <span class="text-dim" title="緩衝 = 距入場距離 ÷ 收市價嘅 14 日 ATR（atr_pct）。'
                f'數字細代表個股平靜，同樣 1% 嘅距離離入場位更遠。">（{_buf:.2f} 個 ATR）</span>')

    detail = f"收 {close} · 入場 <b>{entry}</b>" if close is not None else f"入場 <b>{entry}</b>"
    if stop is not None:
        detail += f" · 止損 {stop}"
        if sd is not None:
            detail += f" ({sd:.2f}%)"

    # 2026-11-14 — read-only context labels. The producer decides whether a
    # signal carries them (a flag decides that, not this file); when the
    # payload has no label field there is nothing to render, and this file
    # deliberately mentions no flag name so the wiring guardrail stays honest.
    ctx = sig.get("context_labels") or {}
    tags, defs = [], []
    if ctx.get("too_extended"):
        tags.append("貼近箱頂")
        defs.append("貼近箱頂＝收市價距 20 日 box 頂 (R1) 少過 2%")
    if ctx.get("rs_above_index"):
        tags.append("強過大盤")
        defs.append("強過大盤＝250 日漲幅高過市場指數")
    ctx_html = ""
    if tags:
        # The tooltip explains ONLY the labels this signal actually carries —
        # a legend that names a label the signal does not have reads as a claim.
        tip = ("標籤（只讀，唔會改入場規則、唔會改勝率）：" + "；".join(defs)
               + "。詳見 /methodology")
        ctx_html = (' · <span class="text-dim" title="' + tip + '">'
                    + " · ".join(tags) + "</span>")

    # 2026-11-22 — this row's own historical fill rate (for the distance
    # bucket it sits in) and the session its entry belongs to. Both are read
    # from the payload: this file never asks whether a feature is enabled.
    _rate = (sig.get("dist_bucket_fill_rate_pct") if show_presentation else None)
    extra_html = ""
    if _rate is not None:
        extra_html = (f' · 該距離歷史成交率 <b>{_rate:.2f}%</b>'
                      f'（{sig.get("dist_bucket_desc", "")}）')
    _es = (sig.get("entry_session") if show_presentation else None)
    if _es:
        extra_html += f' · 入場日 <b>{_es}</b>'
    # 2026-11-22 — the executability tier (Item 1). It says UNJUDGED for a
    # live plan, because the session it is judged on has not happened yet.
    _tier = sig.get("execution_tier_label")
    if _tier:
        extra_html += f' · 可成交分級 <b>{_tier}</b>'
    # 2026-11-22 — Item 5: the cautionary side of this plan. The
    # producer publishes the labels; this card prints the ones the
    # card does not already show (the context tags and the tier are
    # printed above, and a label that is already visible is not
    # coverage twice).
    _caution = _caution_labels(sig, list(tags) + ([_tier] if _tier else []))
    if _caution:
        extra_html += ' · 警示 <b>' + " · ".join(_caution) + '</b>'

    return (
        f'      <a href="{link}" class="signal-card bull">\n'
        f'        <div>\n'
        f'          <div class="signal-ticker">{sym} <span class="text-dim" '
        f'style="font-size:0.7em;">{mkt.upper()}</span></div>\n'
        f'          <div class="signal-name">{dist_txt}{buf_html} · v2 只做多 · 入場要企穩 S1{extra_html}{ctx_html}</div>\n'
        f'        </div>\n'
        f'        <span class="signal-action-large buy">BUY</span>\n'
        f'        <div class="signal-detail">{detail}</div>\n'
        f'      </a>'
    )


# --------------------------------------------------------------------------
# 2026-12-01 — the regime card measures an ETF, not the cash index.
#
# The card's US200 row is SPY (the live proxy in data/index_state.json) and
# the JP200 row is 1306.T. A reader sees "US200 指數 SPY 向上" and reads it
# as "the S&P 500 is above its 200-day average" — which was NOT true on
# 2026-11-30: the cash index closed 7,344.73 against a 200d MA of 7,356.83,
# i.e. 12.10 points short.
#
# Two things make the two lines differ, and neither is a bug:
#   1. Basis. SPY's 200d MA is computed on dividend-adjusted closes (the
#      engine reads yfinance with auto_adjust=True); the cash index is a
#      price index and is never adjusted. Same market, two measuring sticks.
#   2. Universe. The card's proxy is the ETF; the cash index is the index.
#      When mega-cap weights carry the index, the two can point opposite
#      ways for weeks.
#
# So the card gets one honest footnote. It does NOT change any rule, and it
# does NOT gate anything: the market filter was removed as a gate on
# 2026-11-23 and the card only records.
#
# Failure policy: the numbers are best-effort (yfinance can be rate-limited
# during a 600-ticker refresh). If the live read fails we fall back to the
# last cached reading and LABEL its date; if there is no cache either, the
# footnote degrades to the structural sentence with no number at all. A
# missing number must never become a wrong number.
#
# 2026-12-08 - settled closes only, and every reading says what it is.
#
# The vendor publishes a bar for the session IN PROGRESS: during US market
# hours the newest bar is an intraday price. The reader used to take that
# newest bar, write it into the cache as "close", and the footnote then
# printed "標普 500 現貨指數收 X" for it. The number was right; the claim
# about it was not - and the cache recorded neither WHEN the price was
# taken nor WHERE it came from, so nothing downstream could tell a close
# from a price that had not settled.
#
# So the reader now asks the one question this repo already answers:
# scripts/market_sessions.py's session_from_rows returns the newest session
# that CAN have closed (a bar dated today, before the market's own close
# hour, is a session still in progress). The cache holds THAT close. One
# implementation of "has it closed yet" - the build does not keep a second
# copy of the rule that could disagree with the rest of the site.
#
# Every entry the cache carries now says what it is:
#   fetched_at  when the reading was taken (UTC, ISO8601)
#   source      where it came from ("yfinance")
#   settled     whether it is a settled close
#
# And the failure policy above is now enforced per entry: if there is no
# settled bar at all, nothing is written and no number is filled in.
# --------------------------------------------------------------------------
_COMPANION_CACHE = Path(__file__).resolve().parent.parent / "data" / "companion_index_state.json"


def _cash_index_state(live: bool = True) -> dict | None:
    """SPX cash index and RSP (equal weight) against their own 200d MA.

    2026-12-08: only SETTLED closes are published. The vendor publishes a
    bar for the session in progress, so during market hours the newest
    bar is an intraday price - not a close, and never written into the
    cache as one. Which session has closed is asked of the repo's own
    oracle (scripts/market_sessions.py), so there is one rule and not two.
    """
    if live:
        try:
            import yfinance as yf
            import pandas as pd
            import market_sessions as MS
            _tzname = MS.MARKETS["us200"][3]
            _close_hour = MS.MARKETS["us200"][4]
            try:
                from zoneinfo import ZoneInfo
                now_local = datetime.now(ZoneInfo(_tzname))
            except Exception:
                now_local = datetime.now()
            today_local = now_local.date().isoformat()
            fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            out = {}
            for key, sym in (("spx", "^GSPC"), ("rsp", "RSP")):
                try:
                    d = yf.Ticker(sym).history(period="2y", auto_adjust=True)
                    if d is None or d.empty:
                        continue
                    c = d["Close"].astype(float)
                    # (session date, close) for every bar the vendor has.
                    rows = []
                    for idx, v in c.items():
                        if pd.isna(v):
                            continue
                        rows.append((str(idx.date()), float(v)))
                    if not rows:
                        continue
                    rows.sort(key=lambda r: r[0])
                    # The oracle the rest of the site already uses: the
                    # newest session that CAN have closed. A bar dated
                    # today, before the market's own close hour, is the
                    # session in progress, and is not published.
                    sess, close = MS.session_from_rows(
                        rows, today_local, _close_hour, now_local.hour)
                    if close is None:
                        continue
                    # The 200d MA belongs to the session we publish, so it
                    # is computed on the settled series only.
                    settled = pd.Series(
                        [v for ds, v in rows if ds <= sess], dtype=float)
                    lm = settled.rolling(200).mean().iloc[-1]
                    if pd.isna(lm):
                        continue
                    lc, lm = float(close), float(lm)
                    out[key] = {
                        "symbol": sym,
                        "close": lc,
                        "ma200": lm,
                        "gap_pts": float(lc - lm),
                        "gap_pct": float(lc / lm - 1) * 100,
                        "up": bool(lc > lm),
                        "asof": str(sess),
                        # provenance: when the reading was taken, where it
                        # came from, and whether it is a settled close.
                        "fetched_at": fetched_at,
                        "source": "yfinance",
                        "settled": True,
                    }
                except Exception:
                    continue
            if out:
                try:
                    _COMPANION_CACHE.parent.mkdir(parents=True, exist_ok=True)
                    _COMPANION_CACHE.write_text(
                        json.dumps(out, indent=1), encoding="utf-8")
                except Exception:
                    pass
                return out
        except Exception:
            pass
    try:
        cached = json.loads(_COMPANION_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return None
    return cached if isinstance(cached, dict) else None


def _cash_index_footnote() -> str:
    """One honest footnote under the regime card. Copy only, no rule change."""
    base = ('<p class="text-dim" style="margin-top: var(--sp-2); font-size: var(--text-xs);">'
            '註腳：呢張卡嘅 US200 指數係 <b>SPY（ETF）</b>，唔係標普 500 現貨指數 —— '
            'SPY 嘅 200 天線用股息再投資調整價計，現貨指數係價指數唔派息，兩條線唔同一個口徑。')
    # The render reads the CACHE and writes nothing. The refresh that asks
    # the vendor lives in main(), before the page is rendered, so a
    # published build still carries a fresh settled close - and rendering
    # the page on its own (which the test suite does) neither calls the
    # vendor nor rewrites a file.
    st = _cash_index_state(live=False)
    spx = (st or {}).get("spx")
    rsp = (st or {}).get("rsp")
    if not spx:
        return (base +
                '兩個「200 天線」可以一上一下，唔代表數字錯。'
                '（本次取數失敗，冇填數字。）'
                '呢張卡只係記錄，唔攔截任何訊號。</p>')
    gap = float(spx["gap_pts"])
    # 2026-12-08 - a settled close and a reading still in progress are two
    # different facts, and the sentence has to say which one this is. The
    # cache entry carries "settled"; an entry WITHOUT it (written by an
    # older build, which could have been an intraday price) is treated as
    # unsettled, because a price we cannot vouch for must never be called
    # a close.
    settled = bool(spx.get("settled"))
    if settled:
        head = '截至 ' + str(spx.get("asof", "?")) + '：'
        verb = '收'
        tail_note = ''
    else:
        head = '暫定讀數（' + str(spx.get("asof", "?")) + ' 交易中，未完成）：'
        verb = '現報'
        tail_note = '美股仲喺交易當中，呢個讀數只屬暫定，唔係已定案嘅價格'
    # The sign decides the wording. A fixed "still X points short" sentence
    # would have said the opposite of the truth on 2026-12-02, when the cash
    # index had just closed 47 points ABOVE its 200d MA.
    if gap >= 0:
        above = '已經' if settled else '暫時'
        spx_txt = (f'標普 500 現貨指數{verb} {spx["close"]:,.2f}，'
                   f'{above}<b>高過</b>自己嘅 200 天線 {spx["ma200"]:,.2f}'
                   f'（{gap:+,.2f} 點／{spx["gap_pct"]:+.2f}%）')
    else:
        short = '仲差' if settled else '暫時仲差'
        spx_txt = (f'標普 500 現貨指數{verb} {spx["close"]:,.2f}，'
                   f'{short} <b>{abs(gap):,.2f} 點（{spx["gap_pct"]:+.2f}%）</b>'
                   f'先掂佢自己嘅 200 天線 {spx["ma200"]:,.2f}')
    bits = [spx_txt]
    if rsp:
        rg = float(rsp["gap_pct"])
        rsp_settled = bool(rsp.get("settled"))
        side = '高過' if rg >= 0 else '低過'
        if not rsp_settled:
            side = '暫時' + side
        verdict = '廣度本身仍然健康' if rg >= 0 else '廣度轉弱'
        r_verb = '收' if rsp_settled else '現報'
        r_note = '' if rsp_settled else '（暫定讀數）'
        bits.append(f'等權 RSP {r_verb} {rsp["close"]:,.2f}，{side}自己嘅 200 天線 '
                    f'{abs(rg):.2f}%（同一股息調整價口徑）—— {verdict}{r_note}')
    return (base + head + '；'.join(bits) +
            (('，' + tail_note) if tail_note else '') +
            '。呢張卡只係記錄，唔攔截任何訊號。</p>')


def build_home_page():
    today = t_minus_1("HK")
    # 2026-10-02: JP traded 10-01 while HK/US last closed 09-30. A single date
    # in the header would be wrong for two of three markets, so print each.
    # 2026-10-07: moved to build_dashboard.site_label() — build_static's badge
    # restamper needs the exact same string, and two copies of one format is
    # how the chrome and the body drifted apart in the first place.
    t1_label = site_label()
    v2_payload, v2_sigs = load_v2_signals()

    # 2026-10-06: rank by distance to the S1 trigger, not by a v1 win rate.
    # "Actionable" for a stop-entry system means "closest to firing", and the
    # old ranking silently promoted the largest historical sample instead.
    ranked = sorted(v2_sigs, key=lambda s: abs(s.get("dist_to_entry_pct") or 0))
    # 2026-12-15 - one leaderboard per market. The ranking rule is unchanged
    # (still closest to the S1 trigger) but the page no longer lets one market
    # take all six slots: the closest three of EACH market are shown. Nothing
    # is dropped from the published set, only from the spotlight.
    groups = spotlight_groups(ranked)
    top = [s for _m, _sel in groups for s in _sel]
    n_v2 = len(v2_sigs)
    by_mkt: dict[str, int] = {}
    for s in v2_sigs:
        by_mkt[s.get("market", "?")] = by_mkt.get(s.get("market", "?"), 0) + 1
    screen = (v2_payload or {}).get("screen", {}) or {}
    # 2026-11-22 — the historical fill rates, read from the payload. The
    # renderer never asks whether a feature is enabled; it renders the fields
    # that are there, and with the feature off there are none.
    _pres = (v2_payload or {}).get("presentation") or {}
    _dated = bool(_pres)
    _rate_bits = []
    for _m, _h in sorted((_pres.get("headline") or {}).items()):
        if _h.get("fill_rate_pct") is not None:
            _rate_bits.append(f"{_m.upper()} {_h['fill_rate_pct']}%")
    _rate_txt = (" · 歷史成交率 " + " / ".join(_rate_bits)) if _rate_bits else ""
    _head_txt = (T("home_latest_actionable") if _dated
                 else T("home_today_actionable"))
    _empty_txt = ("今日未有 v2 訊號 — 全部個股都未企穩 S1" if not _dated
                  else f"{t1_label} 收市時未有 v2 訊號 — 全部個股都未企穩 S1")
    _funnel_txt = "今日篩選漏斗" if not _dated else f"{t1_label} 篩選漏斗"
    mstate = (v2_payload or {}).get("market_state", {}) or {}
    # HK is deliberately not scanned by the live engine — surface that, don't
    # fold HK into a universe total it isn't part of.
    hk_in_v2 = by_mkt.get("hk200", 0)
    mkt_bits = " + ".join(f"{v} {k.upper()}" for k, v in sorted(by_mkt.items())) or "—"

    # 2026-12-15 - the spotlight is rendered as one labelled block per market,
    # so a reader can see these are the closest three of EACH market and not
    # one market's six. The ATR buffer rides the same switch as the rest of
    # this display change.
    _show_presentation = _feature_on("presentation")
    _blocks = []
    for _mkt, _sel in groups:
        _blocks.append(
            '<div class="spotlight-group">'
            '<div class="text-dim" style="font-size: var(--text-xs);'
            ' margin: var(--sp-3) 0 var(--sp-2);">'
            f'{_mkt.upper()} · 最接近觸發入場位（{len(_sel)} 個）</div>'
            + "\n".join(render_v2_card(s, show_presentation=_show_presentation)
                        for s in _sel)
            + "</div>")
    cards = "\n".join(_blocks)
    _foot_txt = spotlight_footer_text(n_v2, groups, show_presentation=_show_presentation)

    # 2026-08-30: i18n strings for hero (built once, used in template below)
    subtitle = T("home_subtitle_zh")
    counts = _universe_counts()
    # 2026-10-17: the lede's performance figures come from the retest summary,
    # never from a literal. T_strict so a missing placeholder fails the build.

    # 2026-11-23 — the rule on this page comes from the rule source, so the
    # lede, the JSON-LD, llms.txt and the methodology page cannot drift apart
    # again. The market-filter clause inside it is derived from the LIVE
    # flag, so the page always states the rule the product actually follows.
    _rs = _rule_source()



    # 2026-11-23 — the three presentation flags behind this page.
    _hierarchy = _feature_on("hierarchy")
    _regime_card = _feature_on("regime_card")
    _seo_head = _feature_on("seo_head")


    # A1 — the hierarchy. The lede is a thousand characters of rule text,
    # cost caveats and the correction log, and it sat ABOVE the signal rows:
    # a visitor had to scroll past all of it before seeing a plan. The flag
    # puts the plan rows first and folds the lede into a collapsible block.
    # Nothing is deleted — the text is still there, one click away.
    #
    # 2026-12-02: the front page is signals-first (docs/signals-first-
    # restructure-brief.md). The lede left the front page - every number in
    # it is on /methodology now, and a first-time visitor sees today's
    # signals within one screen. The flag still means something: ON brings
    # the lede back, folded into a collapsible block BELOW the signal rows,
    # so the operator can have it either way.
    _lede_in_head = ""
    if _hierarchy:
        # The lede's performance figures come from the retest summary,
        # never from a literal. T_strict so a missing placeholder fails the
        # build rather than shipping a "{HK_V2}" to a reader.
        _rule_lang = "en" if _SITE_LANG == "en" else "zh"
        _rule_prefix = ("現行規則（v2）：" if _rule_lang == "zh"
                        else "Current rule (v2): ")
        lede = T_strict("home_lede_zh",
                        RULE=_rule_prefix + _rs.render_html(_rule_lang),
                        HK=counts.get("HK", "?"), US=counts.get("US", "?"),
                        JP=counts.get("JP", "?"), **_perf_fmt(_perf()))
        if _seo_head:
            # The lede's cost-sensitivity link pointed at /methodology.html,
            # which redirects to /methodology - the page's own canonical URL.
            # A link to a redirect costs a hop on every click.
            lede = lede.replace("/methodology.html#cost-flip",
                                "/methodology#cost-flip")
        _notes_section = (
            '    <section>  <div class="container">\n'
            '    <details class="lede-details">\n'
            '      <summary><b>現行規則、限制同修正記錄</b>（點擊展開）</summary>\n'
            f'      <p class="lede">{lede}</p>\n'
            '    </details>  </div></section>\n')
    else:
        _notes_section = ""

    # A2/A3/A4/A5 — the regime card. The market-filter statement is a FACT
    # and is not behind a flag: with the bypass on, the old sentence ("no
    # plan while the index is below its 200-day MA") states a rule the
    # product does not follow. The wording comes from the rule source,
    # which derives it from the live flag, so a product with the filter
    # gating says exactly what it says today.
    _mf_statement = _rs.market_filter_statement("zh")
    # 2026-12-02: the full regime card - the per-index rows, the
    # market-filter statement, the screening funnel and the cash-index
    # footnote - is the regime_card flag's ON branch. The footnote reads
    # yfinance, so it is computed HERE and nowhere else: a build that will
    # not print it must not pay for it.
    #
    # The default (the flag is off in production) is the regime in ONE
    # line, which is the brief's first rule for a signals-first front page.
    # The funnel, the filter note and the HK exclusion live on
    # /methodology, one click away, with the same numbers.
    _regime_extra_section = ""
    if _regime_card:
        _cash_index_footnote_html = _cash_index_footnote()
        _regime_rows_html = _regime_rows(mstate)
        _funnel_html = _funnel_block(v2_payload or {})
        _regime_extra_section = f"""
<section>
  <div class="container">
    <div class="section-head">
      <h2>Market <em class="italic">regime</em></h2>
      <span class="section-meta">{mkt_bits} · {t1_label}</span>
    </div>
    <div class="card-grid card-grid-2">
      <div class="card fade-in fade-in-1">
        <h3 class="card-label">市場過濾（大市 200 日線）</h3>
        <div style="margin-top: var(--sp-4); display: grid; gap: var(--sp-3);">
          {_regime_rows_html}
        </div>
        <p class="text-dim" style="margin-top: var(--sp-3); font-size: var(--text-xs);">{_mf_statement}</p>
        {_cash_index_footnote_html}
      </div>

      <div class="card fade-in fade-in-2">
        <h3 class="card-label">{_funnel_txt}</h3>
        <div style="margin-top: var(--sp-4); display: grid; gap: var(--sp-3);">
          {_funnel_html}
        </div>
        <p class="text-dim" style="margin-top: var(--sp-3); font-size: var(--text-xs);">入到 <b>ok</b> 先會成為訊號：股價喺 200 日線之上兼且 200 天線向上，再過 ATR / box 護欄。</p>
      </div>
    </div>
  </div>
</section>"""

    # B5 — the page's rule list, from the same source as everything else.
    # 2026-12-02 - the front page keeps the rule in ONE line and the regime
    # in ONE line. Both are read from the same sources the old cards used
    # (the rule source, market_state), so they cannot drift from the detail
    # that moved to /methodology.
    _regime_line_html = _regime_line(mstate)
    _clauses = dict(_rs.rule_clauses("zh"))
    _rule_line_html = " · ".join(
        _rs.clause_html(_clauses[k]) for k in ("方向", "入場", "止損同離場")
        if k in _clauses)
    _jsonld_rule = _rs.render_plain("en") 

    # B1/B2 — the head and the nav. The English tree was retired on
    # 2026-10-08, so the "EN" switch was a link to a 301 back to this page.
    # And the .html nav targets sat one redirect hop away from the
    # canonical URL of the very same page.
    if _seo_head:
        _nav_backtest = "/backtest"
        _nav_insights = "/insights"
        _nav_methodology = "/methodology"
        _nav_privacy = "/privacy"
        _nav_disclaimer = "/disclaimer"
        _lang_switch = ""
        _hreflang = ('\n<link rel="alternate" hreflang="zh-Hant-HK" '
                     'href="https://www.win9you.com/">'
                     '\n<link rel="alternate" hreflang="x-default" '
                     'href="https://www.win9you.com/">')
    else:
        _nav_backtest = "/backtest.html"
        _nav_insights = "/insights.html"
        _nav_methodology = "/methodology.html"
        _nav_privacy = "/privacy.html"
        _nav_disclaimer = "/disclaimer/"
        _lang_switch = ('<a class="lang-switch" href="/en/" title="View in English" '
                        'aria-label="View in English">EN</a>')
        _hreflang = ""
    # Sprint 2 A1: cross-market freshness banner. Empty when every market is
    # fresh (or when the banner flag is off).
    _stale_banner = staleness.banner_html_all()
    # ...and the claim the SOURCE must not make for itself.
    #
    # 2026-10-31. This was `_live_label = staleness.live_label()`, which
    # rendered the literal word "Live" into the shipped HTML whenever the
    # build-time state was fresh. A build-time state is FROZEN: the site was
    # built on 2026-10-29 with fresh data and sat there until 2026-10-31, so
    # the HTML still claimed "Live" three sessions later. The request-time
    # check caught it in a browser, but the SOURCE kept claiming "Live" —
    # and the source is what a crawler, a link-preview scraper, a text
    # fetcher, a non-JS reader and "view source" all see. Kenneth checked
    # the source on 2026-10-31 and saw "Live" with no notice, and he was
    # right to.
    #
    # So the source states the one thing it knows for certain — the session
    # its data covers — and the visitor's clock decides whether that may be
    # called "Live". A page that cannot run the script says the DATE, which
    # is true, instead of "Live", which might not be. The word "Live" then
    # exists in the shipped bytes only as something the browser earned.
    _server_stale = bool(staleness.affected_markets())
    _claim_text = staleness.source_claim(t1_label)
    _fresh_meta = staleness.client_meta()
    # The last build's outcome, published. A failed build cannot publish
    # its own failure, so the NEXT successful build carries the reason
    # forward and the page says it out loud.
    _bs = build_state.state_for_site()
    if _bs.get("status") in ("fail", "running") and _bs.get("reason"):
        _last_build_html = (
            f'<span style="color:var(--amber)">⚠ 上次 build 未成功：'
            f'{_bs["reason"]}</span>')
    else:
        _last_build_html = ""
    _actionable_note = staleness.actionable_note()
    # The same treatment for the "今日 actionable" heading: the source carries
    # the data date in a span the browser can replace, so the `<em>` survives
    # and the source never leaves the claim unqualified.
    if _server_stale:
        _note_html = f'<span class="w9-fresh-note">{_actionable_note}</span>'
    else:
        _note_html = f'<span class="w9-fresh-note">（數據截至 {t1_label}）</span>'

    return f"""<!DOCTYPE html>
<html lang="zh-Hant-HK">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="alternate icon" href="/favicon.ico" sizes="any">
<link rel="manifest" href="/manifest.json">
<link rel="icon" type="image/png" sizes="64x64" href="/favicon.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<title>Leeks Terminal · {T("home_subtitle_zh")}</title>
<meta name="description" content="{T('home_meta_desc')}">
<meta property="og:title" content="Leeks Terminal · {T('home_subtitle_zh')}">
<meta property="og:description" content="{T('home_meta_desc')}">
<meta name="theme-color" content="#0a0e1a">
<link rel="canonical" href="https://www.win9you.com/">{_hreflang}
<meta property="og:site_name" content="Leeks Terminal">
<meta property="og:type" content="website">
<meta property="og:title" content="Leeks Terminal · {T('home_subtitle_zh')}">
<meta property="og:description" content="美股 + 日股多週期交易決策儀表板 · T-1 數據 · 只做多，收市企穩 S1 先成交 · 3 倍 ATR 止損 · 第 10 個交易日離場。港股未納入 v2。">
<meta property="og:url" content="https://www.win9you.com/">
<meta property="og:image" content="https://www.win9you.com/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:locale" content="zh_HK">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">
{{
  "@context": "https://schema.org",
  "@graph": [
    {{
      "@type": "Organization",
      "@id": "https://www.win9you.com/#organization",
      "name": "Leeks Terminal",
      "url": "https://www.win9you.com/",
      "description": "Rule-based trading decision-support publisher. Every published signal is computed deterministically in Python from T-1 daily OHLC bars; no language model produces any number, price level or verdict. Runs the v2 engine over US and Japanese stocks; Hong Kong still serves the older v1 engine and is explicitly not a v2 signal.",
      "disambiguatingDescription": "Not a broker, not a licensed investment adviser, and not a provider of personalised investment advice. Educational use only.",
      "knowsAbout": ["US equities", "Japanese equities", "trend-following", "time-series signals"]
    }},
    {{
      "@type": "WebSite",
      "@id": "https://www.win9you.com/#website",
      "name": "Leeks Terminal",
      "url": "https://www.win9you.com/",
      "inLanguage": "zh-Hant-HK",
      "description": "Rule-based trading decision dashboard for US and Japanese stocks. Hong Kong still runs an older engine and is not part of v2. Signals are computed in Python from T-1 daily OHLC. Educational use only, not investment advice. Per-trade results are not evidence of excess return: in the US the same 201 stocks held passively outperformed the strategy over 2016-26. See the methodology page for the measured results and their limits.",
      "publisher": {{"@id": "https://www.win9you.com/#organization"}}
    }},
    {{
      "@type": "SoftwareApplication",
      "name": "Leeks Terminal",
      "url": "https://www.win9you.com/",
      "applicationCategory": "FinanceApplication",
      "applicationSubCategory": "Trading Signal Dashboard",
      "operatingSystem": "Web",
      "inLanguage": ["zh-Hant-HK", "en"],
      "description": "Rule-based signal engine for US and Japanese stocks. Signals are computed deterministically in Python from T-1 daily OHLC bars. Rule: {_jsonld_rule}. No language model produces any number, price level or verdict. Hong Kong is not covered by this engine: an internal study found roughly zero edge after HK round-trip costs, so /hk200/ still serves the older (v1) engine and must not be read as a v2 signal.",
      "offers": {{
        "@type": "Offer",
        "price": "0",
        "priceCurrency": "USD"
      }},
      "featureList": [
        "US and Japanese stocks, one action plan per stock per session; Hong Kong not covered by v2",
        "Deterministic Python on T-1 OHLC; no LLM in the number path",
        "Long-only v2 rule: rising 200-day average filter, limit entry at support with close-hold, 3xATR stop, 10-session exit",
        "10-year backtests run against a re-fetched bar store with a data gate that excludes corrupted price windows",
        "Published correction log of what was changed and why"
      ]
    }}
  ]
}}
</script>
<link rel="stylesheet" href="/static/fonts-local.css">
<link rel="stylesheet" href="/leeks.css?v={_cssver()}">
<meta name="w9-freshness" content='{_fresh_meta}'>
<script src="/static/staleness-core.js?v={_jsver('staleness-core.js')}" defer></script>
<script src="/static/staleness.js?v={_jsver('staleness.js')}" defer></script>
<script>
(function(){{
  const t = localStorage.getItem('leeks-theme') || 'dark';
  document.documentElement.setAttribute('data-theme', t);
}})();
</script>
</head>
<body>

<a class="skip-link" href="#main">Skip to main content</a>

<header class="site-header">
  <nav class="nav" aria-label="Primary">
    <a href="/" class="nav-brand"><span class="leek">L</span>eeks <em class="italic">Terminal</em></a>
    <div class="nav-links">
      <a href="/" class="active">Home</a>
      <a href="/hk200/"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" style="vertical-align:-2px" aria-hidden="true"><path d="M3 3v18h18"/><rect x="7" y="12" width="3" height="6"/><rect x="12" y="8" width="3" height="10"/><rect x="17" y="4" width="3" height="14"/></svg> HK Signals</a>
      <a href="/us200/"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" style="vertical-align:-2px" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.6 3 14.4 0 18M12 3c-3 3.6-3 14.4 0 18"/></svg> US Signals</a>
      <a href="/jp200/"><span style="display: inline-block; width: 16px; height: 12px; background: radial-gradient(circle at 50% 50%, #bc002d 30%, #fff 30%); border-radius: 50%; vertical-align: -1px; margin-right: 4px;" title="Japan"></span>JP Signals</a>
      <a href="/compare/">Compare</a>
      <a href="{_nav_backtest}">Backtest</a>
      <a href="{_nav_insights}">Insights</a>
      <a href="{_nav_methodology}">Methodology</a>
      <a href="/track-record/">Track record</a>
      <a href="{_nav_disclaimer}">Disclaimer</a>
      <a href="{_nav_privacy}">Privacy</a>
    </div>
    {_lang_switch}
    <div class="nav-meta">
      <span class="live-dot"></span>
      T-1 · {t1_label}
      <button class="theme-toggle" onclick="toggleTheme()" aria-label="Toggle theme">
        <span class="icon" id="themeIcon">●</span>
        <span id="themeLabel">DARK</span>
      </button>
    </div>
  </nav>
</header>
{mobile_bottom_nav("home")}
{_stale_banner}
<script>
function toggleTheme(){{
  const cur = document.documentElement.getAttribute('data-theme') || 'dark';
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  localStorage.setItem('leeks-theme', next);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = next === 'dark' ? '#0a0e1a' : '#fafbfc';
  const lbl = document.getElementById('themeLabel');
  const ic = document.getElementById('themeIcon');
  if (lbl) lbl.textContent = next.toUpperCase();
  if (ic) ic.textContent = next === 'dark' ? '●' : '○';
}}
(function(){{
  const t = document.documentElement.getAttribute('data-theme') || 'dark';
  const lbl = document.getElementById('themeLabel');
  const ic = document.getElementById('themeIcon');
  if (lbl) lbl.textContent = t.toUpperCase();
  if (ic) ic.textContent = t === 'dark' ? '●' : '○';
}})();
</script>

<main id="main">
<div class="page-head">
  <div class="container">
    <div class="kicker">Leeks Terminal · <span class="w9-fresh-claim" data-w9-fresh="數據截至 {t1_label}">{_claim_text}</span></div>
    <h1>Leeks Terminal · <em class="italic">{subtitle}</em></h1>
    <div class="hero-meta">
      <span>T-1 數據 · {t1_label}</span>
      <span>{counts.get("US", "?")} US + {counts.get("JP", "?")} JP 行 v2</span>
      <span>{n_v2} 個 v2 訊號 · 全部只做多 · 無目標價{_rate_txt}</span>
      <span>Updated {datetime.now().strftime('%H:%M HKT')}</span>
      {_last_build_html}
    </div>
  </div>
</div>
<section>
  <div class="container">
    <div class="section-head">
      <h2>{_head_txt}{_note_html}</h2>
      <span class="section-meta">{mkt_bits} · 全部只做多 · 入場價 = 20 日低位 S1，要收市企穩先算成交 · <b>冇目標價</b>，第 10 個交易日收市離場 · Updated {datetime.now().strftime('%H:%M HKT')}</span>
    </div>
    <div class="card-grid" style="grid-template-columns: 1fr;">
      {cards if cards else ('<div class="card text-dim">' + _empty_txt + '</div>')}
    </div>
    {f'<p class="text-dim" style="margin-top: var(--sp-3); font-size: var(--text-sm);">{_foot_txt} 完整名單 → <a href="/us200/">US</a> · <a href="/jp200/">JP</a></p>' if cards else ''}
{_notes_section}
  </div>
</section>
<section style="padding-top: 0;">
  <div class="container">
    <div class="card fade-in fade-in-3">
      <div style="display:grid; gap: var(--sp-2); font-size: var(--text-sm);">
        <div class="flex justify-between"><span class="text-dim">大市</span><span class="mono">{_regime_line_html}</span></div>
        <div><span class="text-dim">規則</span> · {_rule_line_html}</div>
      </div>
      <p class="text-dim" style="margin-top: var(--sp-3); font-size: var(--text-xs);">
        <a href="/methodology">How it works &amp; backtests →</a>
      </p>
    </div>
  </div>
</section>
{_regime_extra_section}
</main>

<div class="container">
  <div class="disclaimer">
    <b>⚠ Disclaimer</b> · All content is informational and educational only. Not investment advice.
    Trading involves substantial risk. Past backtest performance does not guarantee future results.
  </div>
</div>

<footer class="site-footer">
  <div class="container">
    <nav class="footer-nav" aria-label="Footer">
      <a href="/us200/">US</a>
      <a href="/jp200/">JP</a>
      <a href="/hk200/">HK（舊引擎）</a>
      <a href="/methodology">How it works &amp; backtests</a>
      <a href="/research/forward-record/">Forward record</a>
      <a href="/disclaimer">Disclaimer</a>
      <a href="/privacy">Privacy</a>
    </nav>
    <div class="row">
      <div>© {datetime.now().year} Leeks Terminal · win9you.com</div>
      <div class="mono text-dim">T-1 · {t1_label}</div>
      <span class="text-dim">數據來源：T-1 每日 OHLC · 香港 Futu OpenD · 美股日股 Yahoo Finance</span>
    </div>
  </div>
</footer>

</body>
</html>"""


def main():
    print("=== build_home.py ===")
    # 2026-12-08: the companion reading is refreshed HERE, before the page
    # is rendered, not inside the render. The render reads the cache and
    # writes nothing, so rendering the page - which the test suite does,
    # over and over - does not call the vendor and does not rewrite
    # data/companion_index_state.json.
    _cash_index_state(live=True)
    html = build_home_page()
    out = PUBLIC / "index.html"
    out.write_text(html, encoding="utf-8")
    print(f"  → {out} ({out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
