"""rule_source.py — the ONE place the published rule is written down.

WHY THIS FILE EXISTS
--------------------
The site's rule used to be written out by hand in four places: the homepage
lede, the JSON-LD description, llms.txt and the methodology page. They
drifted, and they drifted into saying something FALSE. On 2026-11-23 the
market filter stopped gating publication (market_filter_bypass_flag went
on), and three of the four still described it as a hard switch — a published
rule the product was not following.

So the rule is written HERE, once, and the four surfaces ask for it. The
market filter's own wording is derived from the LIVE flag, so the published
rule cannot claim a gate the product is not applying.

2026-11-23, later the same day. The bypass stopped being a temporary state
and became a DECISION: the market filter was measured against equal weight
in both sub-windows on both markets, failed the pre-registered criteria, and
was removed. So the published wording says "tested and removed", NOT
"recorded but not gated" — a site that keeps describing a rule it has
already dropped is publishing a rule it does not follow. The FLAG stays
(the registry is fail-closed and the operator still decides the live
state), but the WORDING is no longer framed as a temporary bypass.

HOW THE MARKERS WORK
---------------------
A clause may wrap part of itself in **double stars**. Each renderer converts
that to its own bold syntax — <b> for HTML, ** for markdown, nothing for
plain text. One list, four surfaces, no hand-copied emphasis.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

# The market filter's two possible wordings. Which one is published depends
# on the LIVE flag, never on what a page happened to be written against.
_MF_GATED_ZH = "大市指數都要喺自己嘅 200 天線之上"
_MF_BYPASSED_ZH = "大市過濾已經測試過、判定唔及格，已經剔走（2026-11-23 起）"
_MF_GATED_EN = "the market index's T-1 close above its own 200-day average"
_MF_BYPASSED_EN = ("the market filter was tested against equal weight, did not earn its "
                   "place, and was removed — it no longer gates publication (2026-11-23)")


def market_filter_bypassed() -> bool:
    """Is the market filter bypassed in the live product?

    Delegates to feature_gate, which is the only module allowed to name a
    flag. Fail-closed: an unreadable registry reads as OFF, so the
    published rule keeps describing the gated rule rather than quietly
    claiming a looser one.
    """
    try:
        import feature_gate as _FG
        return bool(_FG.market_filter_bypassed())
    except Exception:
        return False


def rule_clauses(lang: str = "zh", bypassed: bool | None = None) -> list[tuple[str, str]]:
    """The rule, one (title, text) pair per clause.

    This is the single source. The homepage lede, the JSON-LD description,
    llms.txt and the methodology rule table all render these.

    'bypassed' pins the market filter's state. It defaults to the LIVE
    flag, which is what a page wants; a test that must check both branches
    without touching the operator's config passes the state it wants.
    """
    if bypassed is None:
        bypassed = market_filter_bypassed()
    if lang == "en":
        return [
            ("Direction", "Long only."),
            ("Stock filter", "T-1 close above its own 200-day moving average, and that "
                             "200-day average rising over the previous 20 sessions."),
            ("Market filter", _MF_BYPASSED_EN if bypassed else _MF_GATED_EN),
            ("Guard rails", "ATR% below 6%, 20-day box width below 35%."),
            ("Entry", "limit buy at S1 (the 20-day low through T-1). The session must open "
                      "above S1, trade down to it, **and close at or above S1**. A touch that "
                      "closes below S1 is treated as a failed level and is not filled. This "
                      "close-hold rule was added on 2026-10-05 after an A/B test showed it "
                      "roughly doubled the per-trade result in all four windows."),
            ("Stop", "S1 x (1 - 3 x ATR%), fixed at entry and never widened."),
            ("Exit", "no price target; time exit at the close of the 10th session after entry."),
            ("Sizing", "1% of equity risked per trade, 10% notional per name, max 10 "
                       "concurrent positions. Share counts are floored to whole trading "
                       "units (100 shares for Japan); a name that cannot be sized within "
                       "those limits at the stated capital is published as 'no order "
                       "today', not as a fraction of a share. The capital basis travels "
                       "with the data in rules.sizing_equity."),
        ]
    return [
        ("方向", "**只做多**，冇做空訊號"),
        ("個股篩選", "股價喺自己嘅 200 天線之上兼且 200 天線向上"),
        ("大市過濾", _MF_BYPASSED_ZH if bypassed else _MF_GATED_ZH),
        ("入場", "跌到 20 日低位 S1 掛限價單，**而且收市要企穩 S1 先算成交**"),
        ("止損同離場", "止損 S1 下方 3 倍 ATR；冇目標價，第 10 個交易日收市離場"),
    ]


# The screening funnel's internal keys, in words a reader can use.
#
# 2026-11-23. The homepage printed the producer's raw keys straight into the
# page: "us200:market-filter-bypassed 1" told a reader nothing. These are
# the same facts, said in the site's voice.
_FUNNEL_LABELS_ZH = {
    "ok": "通過篩選（成為訊號）",
    "insufficient history": "歷史數據唔夠",
    "not in uptrend": "唔喺上升嘅 200 天線之上",
    "guard rail (ATR/box)": "護欄擋住（ATR / 20 日箱幅）",
    "degenerate risk": "風險數值唔合理",
    "dropped from universe": "唔喺選股範圍",
    "market-filter-bypassed": "大市過濾：已測試、已剔走",
    "market-filter-off": "大市過濾：喺 200 天線之下，冇出訊號",
    "INDEX_UNAVAILABLE": "大市指數數據讀唔到",
    "BARS_STALE": "數據唔夠新，唔出訊號",
}
_FUNNEL_LABELS_EN = {
    "ok": "passed the filter (became a signal)",
    "insufficient history": "not enough history",
    "not in uptrend": "not above a rising 200-day average",
    "guard rail (ATR/box)": "blocked by a guard rail (ATR / 20-day box)",
    "degenerate risk": "degenerate risk numbers",
    "dropped from universe": "not in the investable universe",
    "market-filter-bypassed": "market filter: tested and removed",
    "market-filter-off": "market filter: below the 200-day MA, no plan published",
    "INDEX_UNAVAILABLE": "market index could not be read",
    "BARS_STALE": "bars too stale to publish",
}
# The market ids the producer uses, in the words the site uses for them.
_MARKET_NAMES = {"us200": "US", "jp200": "JP", "hk200": "HK"}
# The order the site talks about its markets in: US, then Japan, then HK.
MARKET_ORDER = ("us200", "jp200", "hk200")


def market_sort_key(mkt: str) -> tuple:
    """Sort markets the way the site lists them, not alphabetically."""
    try:
        return (0, MARKET_ORDER.index(mkt))
    except ValueError:
        return (1, 0)


def funnel_label(key: str, lang: str = "zh") -> str:
    """A screening-funnel key, in words.

    An unknown key is NOT printed raw: a reader cannot make sense of it, and
    the site has been told (twice) that an internal identifier is not a
    sentence. An unknown reason falls back to a neutral label; the raw key
    stays available to the caller for a title attribute.
    """
    mkt, _, reason = key.rpartition(":")
    table = _FUNNEL_LABELS_ZH if lang == "zh" else _FUNNEL_LABELS_EN
    label = table.get(reason)
    if label is None:
        label = "其他篩選結果" if lang == "zh" else "other screening outcome"
    if mkt:
        prefix = _MARKET_NAMES.get(mkt, mkt.upper())
        label = f"{prefix} {label}" if lang == "zh" else f"{prefix} — {label}"
    return label


def funnel_reason(key: str) -> str:
    """The reason half of a funnel key, without the market it belongs to.

    A per-market table already says which market it is, so repeating "US"
    on every row is noise.
    """
    mkt, _, reason = key.rpartition(":")
    if mkt and mkt in _MARKET_NAMES:
        return reason
    return key


def market_filter_statement(lang: str = "zh", bypassed: bool | None = None) -> str:
    """One line saying what the market filter actually does right now.

    Derived from the LIVE flag, because the alternative is a page that
    describes a gate the product is not applying. The gated wording is
    byte-identical to the sentence the homepage has always printed, so a
    product with the bypass off changes nothing.
    """
    if bypassed is None:
        bypassed = market_filter_bypassed()
    if lang == "en":
        if bypassed:
            return ("The market filter was tested against equal weight, did not "
                    "earn its place, and was removed (2026-11-23): a plan is "
                    "published even while the index sits below its own "
                    "200-day average.")
        return ("While the market index is below its own 200-day average, no "
                "plan is published for that market.")
    if bypassed:
        return ("大市過濾已經測試過、判定唔及格，已經剔走（2026-11-23 起）："
                "指數喺自己嘅 200 天線之下，照樣出訊號。")
    return "大市唔喺自己嘅 200 天線之上，就唔出訊號。"


def render_plain(lang: str = "zh", bypassed: bool | None = None) -> str:
    """The rule as one line of plain text — for meta descriptions and JSON-LD."""
    clauses = rule_clauses(lang, bypassed=bypassed)
    if lang == "en":
        return "; ".join(f"{t} — {x.replace('**', '').rstrip('.')}"
                         for t, x in clauses)
    return "；".join(x.replace("**", "") for _t, x in clauses) + "。"


def _bold_html(text: str) -> str:
    """**x** -> <b>x</b>. A naive replace turns BOTH markers into <b> and
    produces <b>x<b>, which browsers render as bold-but-unclosed."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)


def render_html(lang: str = "zh", bypassed: bool | None = None) -> str:
    """The rule as one HTML line, with ** markers turned into <b>."""
    clauses = rule_clauses(lang, bypassed=bypassed)
    if lang == "en":
        return "; ".join(f"<b>{t}</b>: {_bold_html(x)}" for t, x in clauses)
    return "；".join(_bold_html(x) for _t, x in clauses) + "。"


# The market-level notes. These are not counts of stocks — they record
# what the market filter did to this market — so they are printed WITHOUT a
# number. A reader seeing "1" next to "the market filter did not gate this
# market" would be misled.
FUNNEL_NOTE_REASONS = frozenset({
    "market-filter-bypassed", "market-filter-off",
    "INDEX_UNAVAILABLE", "BARS_STALE",
})


def funnel_is_note(reason: str) -> bool:
    """Is this funnel key a market-level note rather than a count of stocks?"""
    return reason in FUNNEL_NOTE_REASONS


def market_name(mkt: str) -> str:
    """The site's name for a market id ("us200" -> "US")."""
    return _MARKET_NAMES.get(mkt, mkt.upper())


def clause_html(text: str) -> str:
    """One clause's text, with the ** markers turned into <b>."""
    return _bold_html(text)


def render_markdown_numbered(lang: str = "en", bypassed: bool | None = None) -> list[str]:
    """The rule as numbered markdown lines — for llms.txt."""
    return [f"{i}. **{title}** — {text}"
            for i, (title, text) in enumerate(rule_clauses(lang, bypassed=bypassed), 1)]
