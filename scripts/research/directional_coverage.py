#!/usr/bin/env python3
"""directional_coverage.py — Item 5: measure head-signal DIRECTIONAL COVERAGE.

RESEARCH ONLY. Nothing here is imported by a production build path. Item 5 sits
behind `directional_coverage_flag` (default OFF, see
scripts/research/research_flags.py); Kenneth approved the item on 2026-11-22.
This module is the MEASUREMENT ENGINE only — it renders no page and changes no
payload.

WHAT THIS MEASURES, AND WHY IT IS NOT A HIT RATE
    The candidate Item 5 paragraph in docs/website-improvements-2026-11-11.md
    (2026-11-14 addendum) says: judge a signal pipeline by head-signal
    directional coverage, not hit-rate averages — whether contradictory facts
    from BOTH sides reach a human together; machine-generated noise scored 0 and
    kept out of the feedback pool; conflicting signals enter the focus queue as
    a pair; single-sided push counts as a pipeline defect.

    So the unit of measurement is a SIGNAL, not a trade, and the question is
    never "was it right" but "did the reader get both sides at once". A pipeline
    that shows only the entry/stop/exit of every signal scores 100% on hit rate
    and 0% on this measure; that is the defect Item 5 is about.

THE PRODUCER OWNS WHAT COUNTS AS A CAUTION
    The production build attaches, to every published signal, a field:

        "caution": {"labels": [...], "noise": true | false}

    `labels` is the producer's list of caution texts (Chinese, user-facing).
    This module READS that field. It never re-derives what counts as a caution
    from the underlying features — the producer is the single source of truth
    for that judgement, and a second derivation would be a second opinion that
    can silently disagree with the page.

    Two exceptions, and only two, because the spec names them as part of the
    cautionary side: `execution_tier` (Item 1) and `context_labels` (the
    read-only 貼近箱頂 / 強過大盤 labels). Both are ALREADY published on the
    signal row, so reading them adds no new derivation.

NOISE IS EXCLUDED, NOT SCORED
    `NOISE_LABEL` ("本日唔落單") is machine noise: the order could not be sized
    (cannot buy one lot). A signal whose ONLY caution is the noise label is not
    a signal anyone can act on, so it is EXCLUDED from the feedback pool
    entirely. Counting it would make coverage look worse for no reason.

HOW THE MEASUREMENT WORKS
    For every signal in the pool:
      * it counts as n_with_caution if it carries at least one cautionary label;
      * it counts as n_caution_rendered if the rendered page actually SHOWS
        every one of its cautionary labels.

    "Actually shows" means the label text is present in the page's VISIBLE
    text. A label that only appears inside a data attribute, a <script> block,
    a comment, or a <style> block is NOT shown to a reader, and this module
    says so. The check is whole-page containment of the visible text, which is
    what the contract asks for.

    The limitation of whole-page containment is real and is recorded in the
    artifact: a label rendered for a DIFFERENT symbol also satisfies the check.
    The fixture keeps every label unique to one symbol so the fixture numbers
    are unambiguous.

Usage:
    python3 scripts/research/directional_coverage.py --selftest
    python3 scripts/research/directional_coverage.py --fixture
    python3 scripts/research/directional_coverage.py --write-artifact
"""
from __future__ import annotations

import argparse
import html as _html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
ARTIFACT = (REPO / "research" / "2026-11-11-credibility"
            / "item5_directional_coverage.json")
FIXTURE_HTML = (REPO / "research" / "2026-11-11-credibility"
                / "item5_directional_coverage_fixture.html")
SPEC_PATH = REPO / "docs" / "website-improvements-2026-11-11.md"

HKT = timezone(timedelta(hours=8))

# The measurement core is SHARED with the production build — see
# scripts/v2engine/directional.py. One implementation, one set of numbers: a
# coverage number measured by one code path and published by another is how
# a published label and a measured label drift apart.
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
from directional import (  # noqa: E402
    BULLISH_ENTRY,
    BULLISH_EXIT,
    BULLISH_STOP,
    CONTEXT_RS_WEAK,
    CONTEXT_TOO_EXTENDED,
    DEFAULT_DIRECTION,
    NOISE_LABEL,
    TIER_LABELS,
    _dedupe,
    _is_long_direction,
    classify,
    coverage,
    is_noise_only,
    visible_text,
)


# ---------------------------------------------------------------------------
# the fixture — synthetic signals and a page rendered by our own helper
# ---------------------------------------------------------------------------

# Each entry declares one synthetic published signal:
#   plan            -> the plan fields the producer publishes
#   caution_labels  -> the producer's own caution labels (read verbatim)
#   execution_tier  -> Item 1 tier, when the producer attaches one
#   context_labels  -> the published read-only context labels
#   render          -> how the PAGE shows each cautionary label:
#                        "visible"       -> shown as a caution chip
#                        "attribute_only" -> carried in a data attribute only
#                        "omitted"       -> not on the page at all
# Every cautionary label a signal carries must appear in its "render" map, so
# that the measurement compares against a declared intent.
FIXTURE_SPEC = [
    {
        "symbol": "FIX_AAPL",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 100.0, "stop": 95.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": None,
        "context_labels": {"too_extended": True, "rs_above_index": True},
        "render": {"貼近箱頂": "visible"},
    },
    {
        "symbol": "FIX_MSFT",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 250.0, "stop": 238.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": None,
        "context_labels": None,
        "render": {},
    },
    {
        "symbol": "FIX_NOISE",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 50.0, "stop": 48.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": ["本日唔落單"],
        "execution_tier": None,
        "context_labels": None,
        "render": {"本日唔落單": "omitted"},
    },
    {
        "symbol": "FIX_TIER",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 30.0, "stop": 28.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": "UNFILLABLE",
        "context_labels": None,
        "render": {"不可成交": "visible"},
    },
    {
        "symbol": "FIX_RSWEAK",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 70.0, "stop": 66.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": None,
        "context_labels": {"too_extended": False, "rs_above_index": False},
        "render": {"弱過大盤": "attribute_only"},
    },
    {
        "symbol": "FIX_NOTE",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 12.0, "stop": 11.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": ["估值貴"],
        "execution_tier": None,
        "context_labels": None,
        "render": {"估值貴": "visible"},
    },
    {
        "symbol": "FIX_UNJUDGED",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 80.0, "stop": 76.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": "UNJUDGED",
        "context_labels": None,
        "render": {"未判定": "visible"},
    },
    {
        "symbol": "FIX_REACHED",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 45.0, "stop": 42.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": [],
        "execution_tier": "REACHED_S1_NOT_HELD",
        "context_labels": None,
        "render": {"已回踩S1但收市企唔穩": "visible"},
    },
    {
        "symbol": "FIX_NOISE2",
        "market": "us200",
        "asof": "2026-11-20",
        "plan": {"entry_s1": 60.0, "stop": 57.0,
                 "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                 "direction": "long"},
        "caution_labels": ["本日唔落單", "止損緊"],
        "execution_tier": None,
        "context_labels": None,
        "render": {"本日唔落單": "omitted", "止損緊": "visible"},
    },
]


def _signal_from_spec(spec: dict) -> dict:
    """Turn one fixture declaration into a published-signal-shaped dict."""
    signal = {
        "market": spec["market"],
        "symbol": spec["symbol"],
        "asof": spec["asof"],
        "entry_s1": spec["plan"]["entry_s1"],
        "stop": spec["plan"]["stop"],
        "exit_rule": spec["plan"]["exit_rule"],
        "direction": spec["plan"]["direction"],
        "caution": {
            "labels": list(spec["caution_labels"]),
            "noise": "本日唔落單" in spec["caution_labels"],
        },
    }
    if spec.get("execution_tier"):
        signal["execution_tier"] = spec["execution_tier"]
    if spec.get("context_labels"):
        signal["context_labels"] = dict(spec["context_labels"])
    return signal


def render_fixture_html(signals: list, render_map: dict) -> str:
    """Render the fixture signal list — the page the measurement reads.

    A small helper on purpose: the page is generated from the fixture
    declaration, so the measurement is taken against a page whose contents are
    known rather than against a checked-in blob nobody can regenerate.
    """
    out = [
        "<!doctype html>",
        '<html lang="zh-Hant">',
        "<head><meta charset=\"utf-8\"><title>Item 5 fixture — signal list</title></head>",
        "<body>",
        "<h1>Item 5 fixture 訊號列表</h1>",
        '<div class="signal-list">',
    ]
    for sig in signals:
        symbol = sig["symbol"]
        plan = render_map.get(symbol, {})
        visible = [label for label, mode in plan.items() if mode == "visible"]
        attribute_only = [label for label, mode in plan.items()
                          if mode == "attribute_only"]
        attr = " ".join(attribute_only)

        out.append(f'<section class="sig-card" data-symbol="{symbol}"'
                   + (f' data-caution="{attr}"' if attr else "") + ">")
        out.append(f"<h2>{symbol}</h2>")
        out.append('<ul class="plan">')
        out.append(f"<li>入場位 S1 {sig['entry_s1']}</li>")
        out.append(f"<li>止損 3×ATR {sig['stop']}</li>")
        out.append(f"<li>離場規則 {sig['exit_rule']}</li>")
        out.append("</ul>")
        if visible:
            chips = "".join(f'<span class="caution-chip">{label}</span>'
                            for label in visible)
            out.append(f'<div class="cautions">{chips}</div>')
        out.append("</section>")
    out.append("</div>")
    out.append("</body></html>")
    return "\n".join(out)


def build_fixture() -> dict:
    """Build the self-contained fixture: signals, page, and declarations."""
    signals = [_signal_from_spec(spec) for spec in FIXTURE_SPEC]
    render_map = {spec["symbol"]: dict(spec["render"]) for spec in FIXTURE_SPEC}
    html = render_fixture_html(signals, render_map)
    return {
        "spec": FIXTURE_SPEC,
        "signals": signals,
        "render_map": render_map,
        "html": html,
    }


# ---------------------------------------------------------------------------
# independent recomputation — the "no hand-typed numbers" cross-check
# ---------------------------------------------------------------------------

def _spec_bullish(spec: dict) -> list[str]:
    """Bullish labels implied by a fixture declaration (no classify() call)."""
    plan = spec["plan"]
    out = []
    if _is_long_direction(plan.get("direction", DEFAULT_DIRECTION)):
        if plan.get("entry_s1") is not None:
            out.append(BULLISH_ENTRY)
        if plan.get("stop") is not None:
            out.append(BULLISH_STOP)
        if plan.get("exit_rule") is not None:
            out.append(BULLISH_EXIT)
    return out


def _spec_cautionary(spec: dict) -> list[str]:
    """Cautionary labels implied by a fixture declaration (no classify())."""
    out = list(spec["caution_labels"])
    tier = spec.get("execution_tier")
    if tier and TIER_LABELS.get(tier):
        out.append(TIER_LABELS[tier])
    context = spec.get("context_labels") or {}
    if context.get("too_extended") is True:
        out.append(CONTEXT_TOO_EXTENDED)
    if context.get("rs_above_index") is False:
        out.append(CONTEXT_RS_WEAK)
    return _dedupe(out)


def recompute_from_spec(spec: list) -> dict:
    """Recompute the measurement straight from the fixture declaration.

    This is deliberately a SECOND implementation: it never calls classify() or
    coverage(). If the two disagree, one of them is wrong, and the self-test
    says so instead of letting a hand-typed number through.
    """
    n_pool = 0
    n_noise_excluded = 0
    n_with_caution = 0
    n_caution_rendered = 0
    n_single_sided = 0
    conflicts = []

    for item in spec:
        cautionary = _spec_cautionary(item)
        bullish = _spec_bullish(item)
        others = [label for label in cautionary if label != NOISE_LABEL]
        if NOISE_LABEL in cautionary and not others:
            n_noise_excluded += 1
            continue
        n_pool += 1
        if cautionary:
            n_with_caution += 1
            render = item["render"]
            if all(render.get(label) == "visible" for label in cautionary):
                n_caution_rendered += 1
        if bullish and not cautionary:
            n_single_sided += 1
        if bullish and cautionary:
            conflicts.append(item["symbol"])

    return {
        "n_pool": n_pool,
        "n_noise_excluded": n_noise_excluded,
        "n_with_caution": n_with_caution,
        "n_caution_rendered": n_caution_rendered,
        "coverage_pct": (round(n_caution_rendered / n_with_caution * 100, 2)
                         if n_with_caution else 0.0),
        "n_single_sided": n_single_sided,
        "n_conflicts": len(conflicts),
        "conflict_symbols": conflicts,
    }


# ---------------------------------------------------------------------------
# artifact
# ---------------------------------------------------------------------------

def definitions_block() -> dict:
    """The definitions the artifact publishes. No numbers live here."""
    return {
        "item": ("Item 5 — directional coverage. Candidate paragraph in "
                 "docs/website-improvements-2026-11-11.md (2026-11-14 "
                 "addendum); approved by Kenneth on 2026-11-22."),
        "flag": "directional_coverage_flag",
        "flag_default": "OFF",
        "question": ("judge the signal pipeline by head-signal directional "
                     "coverage, not hit-rate averages — whether contradictory "
                     "facts from BOTH sides reach a human together"),
        "unit_of_measurement": "one published signal (not one trade)",
        "caution_source": ("sig['caution']['labels'] — the PRODUCER's list, "
                           "read verbatim. This module never re-derives what "
                           "counts as a caution."),
        "extra_caution_sources": (
            "sig['execution_tier'] and sig['context_labels'] — both already "
            "published on the signal row, and named by the spec as part of "
            "the cautionary side."),
        "bullish_labels": [BULLISH_ENTRY, BULLISH_STOP, BULLISH_EXIT],
        "bullish_sources": {
            BULLISH_ENTRY: "the signal's entry level",
            BULLISH_STOP: "the signal's stop",
            BULLISH_EXIT: "the signal's exit rule",
        },
        "direction_rule": (
            "the plan's direction gates the bullish side: only a long plan "
            "carries bullish facts. The v2 engine publishes long-only plans, "
            "so a plan without a stated direction is a long plan."),
        "cautionary_labels": (
            "the producer's caution labels, plus: "
            + " / ".join(sorted(set(TIER_LABELS.values())))
            + " / " + CONTEXT_TOO_EXTENDED + " / " + CONTEXT_RS_WEAK),
        "tier_labels": dict(TIER_LABELS),
        "context_labels": {
            "too_extended == True": CONTEXT_TOO_EXTENDED,
            "rs_above_index == False": CONTEXT_RS_WEAK,
        },
        "rs_none_rule": (
            "rs_above_index is None when the 250-session ROC could not be "
            "computed; None is NOT False, so an unknown relative strength "
            "does not invent a caution."),
        "noise_label": NOISE_LABEL,
        "noise_meaning": ("machine noise: the order could not be sized "
                          "(cannot buy one lot)"),
        "noise_exclusion_rule": (
            "a signal whose ONLY caution is the noise label leaves the "
            "feedback pool entirely (it is not a signal anyone can act on). "
            "A signal carrying the noise label AND a real caution stays in "
            "the pool — the real caution is still information."),
        "coverage_formula": ("n_caution_rendered / n_with_caution * 100 over "
                             "the signals that should have shown a caution; "
                             "0 when there are none"),
        "rendered_rule": (
            "a signal counts as rendered only when the page's VISIBLE text "
            "contains every one of its cautionary labels. Text that only "
            "exists inside a data attribute, a script block, a comment or a "
            "style block is not visible and does not count."),
        "rendered_rule_known_limitation": (
            "the check is whole-page containment of the visible text: a "
            "label rendered for a DIFFERENT symbol also satisfies it. The "
            "fixture keeps every label unique to one symbol so the fixture "
            "numbers are unambiguous."),
        "single_sided_rule": (
            "a pool signal that carried a bullish fact and NO cautionary "
            "fact at all — the pipeline defect this item is about"),
        "conflict_rule": (
            "a pool signal carrying BOTH a bullish fact and a cautionary "
            "fact enters the focus queue as a pair (bullish label, "
            "cautionary label)"),
        "dedupe_rule": "cautionary labels are deduplicated, order preserved",
    }


def build_artifact(fixture: dict, measured: dict, reference: dict,
                   selftest_summary: dict | None = None) -> dict:
    """Assemble the artifact. Every number comes from `measured`."""
    html = fixture["html"]
    return {
        "generated_at": datetime.now(HKT).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "item": "Item 5 — directional coverage",
        "spec": "docs/website-improvements-2026-11-11.md",
        "mode": ("research only — no production change, no deploy; "
                 "directional_coverage_flag stays OFF"),
        "module": "scripts/research/directional_coverage.py",
        "definitions": definitions_block(),
        "fixture": {
            "description": ("synthetic signals + a page rendered by this "
                            "module's own helper; no live data, no network"),
            "n_signals": len(fixture["signals"]),
            "html_bytes": len(html.encode("utf-8")),
            "html_path": str(FIXTURE_HTML.relative_to(REPO)),
            "signals": fixture["signals"],
            "render_plan": fixture["render_map"],
        },
        "measurement": measured,
        "independent_recompute": reference,
        "numbers_note": (
            "every number in 'measurement' is produced by "
            "directional_coverage.coverage() over the fixture, and "
            "'independent_recompute' re-derives the same numbers from the "
            "fixture declaration by a second implementation. No figure in "
            "this file is typed by hand."),
        "self_test": selftest_summary or {},
        "source_paths": {
            "module": "scripts/research/directional_coverage.py",
            "spec": "docs/website-improvements-2026-11-11.md",
            "artifact": str(ARTIFACT.relative_to(REPO)),
            "fixture_page": str(FIXTURE_HTML.relative_to(REPO)),
        },
    }


def write_artifact(path: Path = ARTIFACT) -> dict:
    """Build the fixture, measure it, and write the artifact + fixture page."""
    fixture = build_fixture()
    measured = coverage(fixture["signals"], fixture["html"])
    reference = recompute_from_spec(fixture["spec"])

    path.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_HTML.write_text(fixture["html"], encoding="utf-8")

    artifact = build_artifact(fixture, measured, reference,
                              selftest_summary=run_selftest(verbose=False))
    path.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return artifact


# ---------------------------------------------------------------------------
# self-test — the must-fail arms
# ---------------------------------------------------------------------------

def _mk_signal(symbol: str, caution_labels=None, execution_tier=None,
               context_labels=None, plan=None) -> dict:
    """A minimal published-signal-shaped dict for the arms."""
    plan = plan or {"entry_s1": 100.0, "stop": 95.0,
                    "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
                    "direction": "long"}
    sig = {
        "market": "us200",
        "symbol": symbol,
        "asof": "2026-11-20",
        "entry_s1": plan["entry_s1"],
        "stop": plan["stop"],
        "exit_rule": plan["exit_rule"],
        "direction": plan["direction"],
        "caution": {"labels": list(caution_labels or []),
                    "noise": "本日唔落單" in (caution_labels or [])},
    }
    if execution_tier:
        sig["execution_tier"] = execution_tier
    if context_labels:
        sig["context_labels"] = dict(context_labels)
    return sig


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


# --- arm 1: a caution produces a label; no caution invents none -------------

def arm_classify() -> str:
    with_caution = _mk_signal("ARM1_C", caution_labels=["估值貴"])
    facts = classify(with_caution)
    _assert("估值貴" in facts["cautionary"],
            "a published caution did not produce a cautionary label")
    _assert(facts["noise"] is False, "a real caution was misread as noise")

    clean = _mk_signal("ARM1_N")
    facts = classify(clean)
    _assert(facts["cautionary"] == [],
            f"a signal with no caution invented one: {facts['cautionary']}")
    _assert(facts["noise"] is False, "a clean signal was flagged as noise")
    _assert(facts["bullish"] == [BULLISH_ENTRY, BULLISH_STOP, BULLISH_EXIT],
            f"the bullish side of a long plan was misread: {facts['bullish']}")

    tiered = _mk_signal("ARM1_T", execution_tier="UNFILLABLE")
    _assert(classify(tiered)["cautionary"] == [TIER_LABELS["UNFILLABLE"]],
            "the execution tier did not produce its cautionary label")

    contextual = _mk_signal("ARM1_X",
                             context_labels={"too_extended": True,
                                             "rs_above_index": False})
    _assert(classify(contextual)["cautionary"]
            == [CONTEXT_TOO_EXTENDED, CONTEXT_RS_WEAK],
            "the context labels did not produce their cautionary labels")

    unknown_rs = _mk_signal("ARM1_U",
                            context_labels={"rs_above_index": None})
    _assert(classify(unknown_rs)["cautionary"] == [],
            "an unknown relative strength invented a caution")

    return "PASS arm 1 — caution yields a label; no caution invents none"


# --- arm 2: the noise arm fires, and fires precisely -----------------------

def arm_noise() -> str:
    plain = _mk_signal("ARM2_PLAIN")
    noise_only = _mk_signal("ARM2_NOISE", caution_labels=[NOISE_LABEL])
    page = render_fixture_html([plain, noise_only],
                               {"ARM2_PLAIN": {}, "ARM2_NOISE": {}})

    before = coverage([plain], page)
    after = coverage([plain, noise_only], page)

    _assert(after["n_pool"] == before["n_pool"],
            "a noise-only signal grew the pool")
    _assert(after["n_noise_excluded"] == before["n_noise_excluded"] + 1,
            "a noise-only signal was not excluded")
    _assert(after["n_with_caution"] == before["n_with_caution"],
            "a noise-only signal was counted as a signal that should have "
            "shown a caution")
    _assert(after["coverage_pct"] == before["coverage_pct"],
            "a noise-only signal moved the coverage number")

    # Negative control: the arm is not vacuous and not over-broad. A signal
    # that carries the noise label AND a real caution stays in the pool.
    mixed = _mk_signal("ARM2_MIXED", caution_labels=[NOISE_LABEL, "估值貴"])
    mixed_page = render_fixture_html([mixed], {"ARM2_MIXED": {}})
    mixed_res = coverage([mixed], mixed_page)
    _assert(mixed_res["n_noise_excluded"] == 0,
            "the exclusion rule removed a signal that carries a real caution")
    _assert(mixed_res["n_pool"] == 1,
            "the noise+caution signal left the pool")
    _assert(mixed_res["n_with_caution"] == 1,
            "the noise+caution signal lost its caution")

    return ("PASS arm 2 — noise-only excluded from the pool; control proves "
            "the arm fires and is not over-broad")


# --- arm 3: coverage can fail (the negative control) -----------------------

def arm_coverage_drops() -> str:
    sig = _mk_signal("ARM3", caution_labels=["不可成交"])
    page_with = render_fixture_html([sig], {"ARM3": {"不可成交": "visible"}})
    page_without = render_fixture_html([sig], {"ARM3": {}})

    shown = coverage([sig], page_with)
    stripped = coverage([sig], page_without)

    _assert(shown["n_with_caution"] == 1, "the fixture signal has no caution")
    _assert(shown["n_caution_rendered"] == 1,
            "the caution text was on the page but was not counted as rendered")
    _assert(shown["coverage_pct"] == 100.0,
            f"coverage with the caution on the page was {shown['coverage_pct']}")

    _assert(stripped["n_caution_rendered"] == 0,
            "removing the caution text from the page did not drop the "
            "rendered count")
    _assert(stripped["coverage_pct"] == 0.0,
            f"coverage after removing the caution was "
            f"{stripped['coverage_pct']}")
    _assert(stripped["coverage_pct"] < shown["coverage_pct"],
            "coverage did not drop when the caution left the page")

    # a data attribute is not a rendered caution
    attr_only = render_fixture_html([sig], {"ARM3": {"不可成交": "attribute_only"}})
    attr_res = coverage([sig], attr_only)
    _assert(attr_res["n_caution_rendered"] == 0,
            "a caution that only exists in a data attribute was counted as "
            "rendered")

    return ("PASS arm 3 — removing the caution text drops coverage (and a "
            "data attribute does not count)")


# --- arm 4: conflicts enter the focus queue --------------------------------

def arm_conflict() -> str:
    conflicted = _mk_signal("ARM4_C", caution_labels=["估值貴"])
    clean = _mk_signal("ARM4_N")
    page = render_fixture_html([conflicted, clean],
                               {"ARM4_C": {"估值貴": "visible"}, "ARM4_N": {}})

    res = coverage([conflicted, clean], page)
    symbols = [c["symbol"] for c in res["conflicts"]]
    _assert("ARM4_C" in symbols,
            "a signal with both sides did not enter the focus queue")
    _assert(res["conflicts"][0]["pairs"],
            "the focus queue entry carries no bullish/cautionary pair")
    _assert(res["n_single_sided"] == 1,
            f"the single-sided counter is wrong: {res['n_single_sided']}")
    _assert("ARM4_C" not in [s.get("symbol") for s in res["per_signal"]
                             if s["in_pool"] and not s["cautionary"]],
            "a conflicting signal was also counted as single-sided")

    clean_only = coverage([clean], page)
    _assert(clean_only["n_single_sided"] == 1,
            "a bullish-only signal was not counted as single-sided")
    _assert(clean_only["conflicts"] == [],
            "a bullish-only signal entered the focus queue")

    return ("PASS arm 4 — a conflicted signal is in the focus queue and is "
            "not counted as single-sided")


# --- arm 5: no hand-typed numbers ------------------------------------------

def _numeric_leaves(obj, prefix=""):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        yield prefix, obj
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _numeric_leaves(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from _numeric_leaves(value, f"{prefix}[{index}]")


def arm_no_hand_typed_numbers() -> str:
    fixture = build_fixture()
    measured = coverage(fixture["signals"], fixture["html"])
    reference = recompute_from_spec(fixture["spec"])

    for key in ("n_pool", "n_noise_excluded", "n_with_caution",
                "n_caution_rendered", "coverage_pct", "n_single_sided",
                "n_conflicts"):
        _assert(measured[key] == reference[key],
                f"{key}: measured {measured[key]} but independently "
                f"recomputed {reference[key]}")

    artifact = build_artifact(fixture, measured, reference)

    allowed_prefixes = ("fixture", "measurement", "independent_recompute")
    for path, _value in _numeric_leaves(artifact):
        root = path.split(".")[0].split("[")[0]
        _assert(root in allowed_prefixes,
                f"a number sits outside the computed sections: {path}")

    # the artifact's measurement must BE the measured output, verbatim
    _assert(artifact["measurement"] == measured,
            "the artifact does not carry the measured output verbatim")
    for key in ("n_pool", "n_with_caution", "n_caution_rendered",
                "coverage_pct", "n_single_sided"):
        _assert(artifact["measurement"][key] == reference[key],
                f"the artifact's {key} does not match the independent "
                "recomputation")

    return ("PASS arm 5 — every number in the artifact is computed from the "
            "fixture and re-derived independently")


ARMS = (
    ("classify", arm_classify),
    ("noise", arm_noise),
    ("coverage_drops", arm_coverage_drops),
    ("conflict", arm_conflict),
    ("no_hand_typed_numbers", arm_no_hand_typed_numbers),
)


def run_selftest(verbose: bool = True) -> dict:
    """Run every must-fail arm. Returns a summary; raises on the first fail."""
    results = []
    for name, fn in ARMS:
        try:
            message = fn()
            results.append({"arm": name, "passed": True, "detail": message})
        except AssertionError as exc:
            results.append({"arm": name, "passed": False, "detail": str(exc)})
            if verbose:
                print(f"FAIL arm {name} — {exc}")
            return {"passed": False, "arms": results}
        if verbose:
            print(message)
    return {"passed": True, "arms": results}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_measurement(measured: dict, reference: dict) -> None:
    print(f"  n_pool             {measured['n_pool']}")
    print(f"  n_noise_excluded   {measured['n_noise_excluded']}")
    print(f"  n_with_caution     {measured['n_with_caution']}")
    print(f"  n_caution_rendered {measured['n_caution_rendered']}")
    print(f"  coverage_pct       {measured['coverage_pct']}")
    print(f"  n_single_sided     {measured['n_single_sided']}")
    print(f"  n_conflicts        {measured['n_conflicts']}")
    agree = all(measured[k] == reference[k] for k in
                ("n_pool", "n_noise_excluded", "n_with_caution",
                 "n_caution_rendered", "coverage_pct", "n_single_sided",
                 "n_conflicts"))
    print(f"  independent recompute agrees: {agree}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Item 5 — directional coverage measurement engine")
    parser.add_argument("--selftest", action="store_true",
                        help="run the must-fail arms")
    parser.add_argument("--fixture", action="store_true",
                        help="build the fixture and print its measurement")
    parser.add_argument("--write-artifact", action="store_true",
                        help="build the fixture and write the JSON artifact")
    parser.add_argument("--out", default=str(ARTIFACT),
                        help="artifact path (default: the tracked artifact)")
    args = parser.parse_args(argv)

    if args.selftest:
        summary = run_selftest(verbose=True)
        print("selftest: " + ("PASS" if summary["passed"] else "FAIL"))
        return 0 if summary["passed"] else 1

    if args.write_artifact:
        out = Path(args.out)
        artifact = write_artifact(out)
        print(f"wrote {out}")
        print(f"wrote {FIXTURE_HTML}")
        print("measurement:")
        _print_measurement(artifact["measurement"],
                           artifact["independent_recompute"])
        return 0

    # default: show the fixture measurement
    fixture = build_fixture()
    measured = coverage(fixture["signals"], fixture["html"])
    reference = recompute_from_spec(fixture["spec"])
    print("Item 5 — directional coverage, fixture measurement")
    print(f"  signals in fixture: {len(fixture['signals'])}")
    print("measurement:")
    _print_measurement(measured, reference)
    return 0


if __name__ == "__main__":
    sys.exit(main())
