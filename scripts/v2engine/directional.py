"""directional.py — the directional-coverage core, SHARED.

2026-11-22. Item 5 measures whether the CAUTIONARY side of a published
signal actually reaches the reader — whether contradictory facts from both
sides arrive together, instead of only the entry/stop/exit.

The measurement used to live only in scripts/research/directional_coverage.py.
The production build needs the SAME measurement: a coverage number measured
by one implementation and published by another is how a published label and a
measured label drift apart — the exact failure this piece of work exists to
prevent. So the core moved HERE and the research imports it (research ->
production module, the allowed direction; scripts/v2engine/tiers.py is the
same pattern).

Pure functions. No I/O, no clock, no look-ahead.

    visible_text(html)      -> the text a reader can actually see
    classify(signal)        -> one signal's bullish / cautionary facts
    is_noise_only(facts)    -> is this signal pure machine noise?
    coverage(signals, html) -> the measurement
"""
from __future__ import annotations

import html as _html
import re

# ---------------------------------------------------------------------------
# LABELS — the exact strings this module uses
# ---------------------------------------------------------------------------

#: The machine noise label. Its presence marks the signal as "could not be
#: sized"; a signal whose ONLY caution is this label leaves the pool.
NOISE_LABEL = "本日唔落單"

#: Bullish-side facts, read off the signal's own plan fields.
BULLISH_ENTRY = "入場位 S1"
BULLISH_STOP = "止損 3×ATR"
BULLISH_EXIT = "離場規則"

#: Cautionary facts derived from the published read-only context labels.
CONTEXT_TOO_EXTENDED = "貼近箱頂"
CONTEXT_RS_WEAK = "弱過大盤"

#: Cautionary facts derived from the Item 1 execution tier.
TIER_LABELS = {
    "UNJUDGED": "未判定",
    "UNFILLABLE": "不可成交",
    "REACHED_S1_NOT_HELD": "已回踩S1但收市企唔穩",
}

#: The v2 engine publishes long-only plans (see the payload's
#: rules.direction in scripts/build_v2_signals.py), so a plan that does not
#: state a direction is a long plan. This is a documented default, not a
#: per-symbol value.
DEFAULT_DIRECTION = "long"

_LONG_MARKERS = ("long", "buy", "買入", "多頭", "看多", "睇多")

# Field names accepted for each plan fact. The flat names are the production
# row names (scripts/build_v2_signals.py); the nested ones allow the producer
# to group the plan under sig["plan"] without this module changing.
_ENTRY_FIELDS = ("entry_s1", "entry", "s1", "entry_price")
_STOP_FIELDS = ("stop", "stop_price", "stop_s1")
_EXIT_FIELDS = ("exit_rule", "exit", "exit_text")
_DIRECTION_FIELDS = ("direction", "side", "position")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _plan_get(sig: dict, *names):
    """First non-empty value among `names`, nested `plan` first, then flat."""
    plan = sig.get("plan")
    if isinstance(plan, dict):
        for name in names:
            value = plan.get(name)
            if value is not None and value != "":
                return value
    for name in names:
        value = sig.get(name)
        if value is not None and value != "":
            return value
    return None


def _is_long_direction(direction) -> bool:
    text = str(direction).strip().lower()
    if not text:
        return True
    return any(marker in text for marker in _LONG_MARKERS)


def _dedupe(items) -> list[str]:
    """Deduplicate while preserving order."""
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _symbol_of(sig: dict) -> str:
    for key in ("symbol", "code", "ticker"):
        value = sig.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "?"


# ---------------------------------------------------------------------------
# visible text — "the page must SHOW the text"
# ---------------------------------------------------------------------------

_SCRIPT_RE = re.compile(r"<\s*script\b.*?<\s*/\s*script\s*>", re.I | re.S)
_STYLE_RE = re.compile(r"<\s*style\b.*?<\s*/\s*style\s*>", re.I | re.S)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_TAG_RE = re.compile(r"<[^>]*>")


def visible_text(html: str) -> str:
    """The text a reader can actually see.

    Strips script blocks, style blocks, comments and every tag (so text that
    only exists as an attribute value disappears), then unescapes entities and
    collapses whitespace. A caution label that survives this is on the page.
    """
    if not html:
        return ""
    text = _SCRIPT_RE.sub(" ", html)
    text = _STYLE_RE.sub(" ", text)
    text = _COMMENT_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text)


# ---------------------------------------------------------------------------
# classify — one signal in, one set of facts out
# ---------------------------------------------------------------------------

def classify(sig: dict) -> dict:
    """Classify ONE published signal into its bullish and cautionary facts.

    Returns {"bullish": [...], "cautionary": [...], "noise": bool}.

    Bullish facts come from the signal's own plan fields — the entry level,
    the stop, the exit rule — and only when the plan is a long one: a short
    plan's entry is not a bullish fact. The direction is the gate, not a
    fourth label, because the label set is fixed at three strings.

    Cautionary facts come from sig["caution"]["labels"] (the producer's list,
    read verbatim — never re-derived) plus the published execution tier and
    the published context labels.
    """
    if not isinstance(sig, dict):
        raise TypeError("classify() expects a published signal dict")

    bullish: list[str] = []
    cautionary: list[str] = []

    direction = _plan_get(sig, *_DIRECTION_FIELDS)
    if direction is None:
        direction = DEFAULT_DIRECTION
    if _is_long_direction(direction):
        if _plan_get(sig, *_ENTRY_FIELDS) is not None:
            bullish.append(BULLISH_ENTRY)
        if _plan_get(sig, *_STOP_FIELDS) is not None:
            bullish.append(BULLISH_STOP)
        if _plan_get(sig, *_EXIT_FIELDS) is not None:
            bullish.append(BULLISH_EXIT)

    caution = sig.get("caution")
    if isinstance(caution, dict):
        raw = caution.get("labels")
        if isinstance(raw, (list, tuple)):
            for label in raw:
                if isinstance(label, str) and label.strip():
                    cautionary.append(label.strip())

    tier = sig.get("execution_tier")
    if isinstance(tier, str) and tier.strip():
        tier_label = TIER_LABELS.get(tier.strip().upper())
        if tier_label:
            cautionary.append(tier_label)

    context = sig.get("context_labels")
    if isinstance(context, dict):
        # too_extended is a plain True/False; rs_above_index may be None when
        # the 250-session ROC could not be computed. None is NOT False — an
        # unknown relative strength is not evidence of weakness, so it must not
        # invent a caution.
        if context.get("too_extended") is True:
            cautionary.append(CONTEXT_TOO_EXTENDED)
        if context.get("rs_above_index") is False:
            cautionary.append(CONTEXT_RS_WEAK)

    cautionary = _dedupe(cautionary)
    return {
        "bullish": bullish,
        "cautionary": cautionary,
        "noise": NOISE_LABEL in cautionary,
    }


def is_noise_only(facts: dict) -> bool:
    """True when the noise label is the signal's ONLY caution.

    Such a signal is not actionable (the order could not be sized), so it
    leaves the feedback pool entirely. A signal that carries the noise label
    AND a real caution keeps its caution in the measurement — the caution is
    still information a reader should have seen.
    """
    if not facts.get("noise"):
        return False
    return not any(label != NOISE_LABEL for label in facts.get("cautionary", []))


# ---------------------------------------------------------------------------
# coverage — the measurement
# ---------------------------------------------------------------------------

def coverage(signals: list, html: str) -> dict:
    """Measure how much of the cautionary side reached the reader.

    Returns at least:
      n_pool, n_noise_excluded, n_with_caution, n_caution_rendered,
      coverage_pct, n_single_sided, conflicts
    """
    text = visible_text(html)

    n_pool = 0
    n_noise_excluded = 0
    n_noise_labeled_in_pool = 0
    n_with_caution = 0
    n_caution_rendered = 0
    n_single_sided = 0
    conflicts: list[dict] = []
    per_signal: list[dict] = []

    for sig in signals or []:
        facts = classify(sig)
        symbol = _symbol_of(sig)

        if is_noise_only(facts):
            n_noise_excluded += 1
            per_signal.append({
                "symbol": symbol,
                "in_pool": False,
                "excluded": "noise_only",
                "bullish": facts["bullish"],
                "cautionary": facts["cautionary"],
                "rendered": None,
            })
            continue

        n_pool += 1
        if facts["noise"]:
            n_noise_labeled_in_pool += 1

        cautionary = facts["cautionary"]
        has_caution = bool(cautionary)
        rendered = None
        missing: list[str] = []
        if has_caution:
            n_with_caution += 1
            missing = [label for label in cautionary if label not in text]
            rendered = not missing
            if rendered:
                n_caution_rendered += 1

        if facts["bullish"] and not has_caution:
            n_single_sided += 1
        if facts["bullish"] and has_caution:
            conflicts.append({
                "symbol": symbol,
                "bullish": facts["bullish"],
                "cautionary": cautionary,
                # the focus queue holds the two sides AS A PAIR
                "pairs": [[b, c] for b in facts["bullish"] for c in cautionary],
            })

        per_signal.append({
            "symbol": symbol,
            "in_pool": True,
            "excluded": None,
            "bullish": facts["bullish"],
            "cautionary": cautionary,
            "rendered": rendered,
            "missing_labels": missing,
        })

    coverage_pct = (round(n_caution_rendered / n_with_caution * 100, 2)
                    if n_with_caution else 0.0)

    return {
        "n_pool": n_pool,
        "n_noise_excluded": n_noise_excluded,
        "n_noise_labeled_in_pool": n_noise_labeled_in_pool,
        "n_with_caution": n_with_caution,
        "n_caution_rendered": n_caution_rendered,
        "coverage_pct": coverage_pct,
        "n_single_sided": n_single_sided,
        "n_conflicts": len(conflicts),
        "conflicts": conflicts,
        "per_signal": per_signal,
    }


# ---------------------------------------------------------------------------
# the two helpers a RENDERER needs
#
# A renderer must not re-derive what counts as a caution — that judgement
# belongs to the producer and to the shared classifier, and a second opinion
# can silently disagree with the page. So the renderer asks for the labels
# and prints them; it never decides which labels apply.
# ---------------------------------------------------------------------------

def caution_labels(sig: dict) -> list[str]:
    """Every cautionary label this signal carries, in publication order.

    This is the union of the producer's own caution list and the two
    published cautionary sources (the execution tier and the read-only
    context labels). Duplicates are removed, order is preserved.
    """
    return classify(sig)["cautionary"]


def caution_labels_not_shown(sig: dict, shown) -> list[str]:
    """The cautionary labels this signal carries that the shown list omits.

    A card that already prints "貼近箱頂" as a context tag must not print
    it twice; the page's coverage measurement counts a label as rendered
    when it is VISIBLE, so a duplicate is noise, not coverage.
    """
    already = {str(x).strip() for x in (shown or []) if str(x).strip()}
    return [label for label in caution_labels(sig) if label not in already]


# ---------------------------------------------------------------------------
# the site-wide measure: one published plan, its OWN page
#
# The hub table can only show 40 of a market's plans, so a page-level
# number can never be the site-wide one. The site-wide measure asks a
# different question, and it is the one Item 5 is really about: for EVERY
# published plan, does a reader who opens THAT plan's own page get both
# sides of the signal?
#
# read_page(plan) returns the visible text of the page that carries the
# plan. A plan's caution counts as delivered only when the text is on
# that plan's page — never because another plan's page happens to carry
# the same label.
# ---------------------------------------------------------------------------

def own_page_coverage(plans: list, read_page) -> dict:
    """Per-plan coverage over each plan's OWN published page.

    Returns n_published, n_with_caution, n_caution_rendered and the list
    of plans whose caution did not reach their page.
    """
    n_published = 0
    n_with_caution = 0
    n_rendered = 0
    missing: list[dict] = []
    for p in plans or []:
        n_published += 1
        facts = classify(p)
        if is_noise_only(facts):
            continue
        if not facts["cautionary"]:
            continue
        n_with_caution += 1
        try:
            text = read_page(p) or ""
        except Exception:
            text = ""
        gone = [label for label in facts["cautionary"] if label not in text]
        if gone:
            missing.append({"symbol": p.get("symbol"), "missing": gone})
        else:
            n_rendered += 1
    return {"n_published": n_published, "n_with_caution": n_with_caution,
            "n_caution_rendered": n_rendered, "missing": missing}


__all__ = [
    "NOISE_LABEL",
    "BULLISH_ENTRY",
    "BULLISH_STOP",
    "BULLISH_EXIT",
    "CONTEXT_TOO_EXTENDED",
    "CONTEXT_RS_WEAK",
    "TIER_LABELS",
    "DEFAULT_DIRECTION",
    "visible_text",
    "classify",
    "is_noise_only",
    "coverage",
    "caution_labels",
    "caution_labels_not_shown",
    "own_page_coverage",
]
