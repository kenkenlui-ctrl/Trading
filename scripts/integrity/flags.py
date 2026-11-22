"""Sprint 2 feature flags — all default OFF.

Spec rule: "every item behind a `<feature>_flag` config flag, default OFF. No
production changes until Kenneth approves each flag."

As of 2026-10-20 one flag is on: `deploy_gate_flag`. The rule that replaced
the blanket "nothing here may be imported while any flag is OFF" is narrower
and checkable:

  * a production script may reach this package only when the flag that
    governs that feature is on, and only for the files the guardrail test
    lists as wired for it
  * the import must sit INSIDE a function body. A module-level import
    survives a flag being turned off and makes the package's import cost
    unconditional — the guardrail test checks this by AST, and it caught
    `deploy_gate.py` doing exactly that on its first run
  * a flag that is off must be behaviourally inert, not merely configured
    that way: with the flag off the producer attaches no receipt at all

The config file is committed with every flag false on purpose: a missing or
corrupt config must mean OFF, never ON.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
CONFIG = REPO / "config" / "integrity_flags.json"

# Flag name -> one-line meaning. The operator runbook (docs/sprint2-runbook.md)
# repeats these; keep them in sync.
FLAG_MEANING = {
    "staleness_banner_flag": "A1: render FRESH/STALE/NOT_RUN/SOURCE_DOWN state + banner on pages",
    "deploy_gate_flag": "A2: fail-closed pre-publish gate (receipts, engine version, self-test)",
    "fingerprint_flag": "A3: append a run fingerprint record to logs/fingerprints.jsonl",
    "crossval_flag": "B1: run the independent second v2 implementation and gate on exact agreement",
    "restatement_flag": "B2: hash vendor bar files per session and log RESTATEMENT on re-issue",
    "gap_receipt_flag": "B3: bind missing T-1 bars to receipts, exclude from candidates AND denominators",
    "signal_context_labels_flag": "C1: label v2 signals with read-only context — 貼近箱頂 (T1a) + 強過大盤 (F5)",
    "signal_presentation_flag": (
        "D1: show the HISTORICAL fill rate next to every published plan, the "
        "plan's own distance-to-entry bucket rate, and a date-based claim "
        "instead of a relative one ('today')"),
    "forward_record_flag": (
        "D2: publish the site's OWN forward record — plans published, plans "
        "actually filled, realised forward return, against the backtest "
        "expectation"),
    "market_filter_bypass_flag": (
        "B4: do not let the market filter (index T-1 close vs its 200d MA) "
        "gate publication — the market publishes plans even when the index is "
        "below its MA. OFF keeps today's behaviour: the filter still gates."),
    "homepage_hierarchy_flag": (
        "U1: put the actionable signals ABOVE the explanatory lede on the "
        "homepage and fold the lede into a collapsible block — the rule and "
        "every figure are unchanged, only the order and the folding are"),
    "market_regime_card_flag": (
        "U2: the homepage regime card speaks the live rule (the market "
        "filter records but does not gate), explains the index verdict in "
        "plain words, and shows the screening funnel per market with "
        "human-readable labels instead of internal keys"),
    "seo_head_flag": (
        "S1: head changes on the static pages — one canonical version per "
        "URL (the nav and the mobile More panel stop linking the redirecting "
        ".html forms), hreflang for the single live language, the retired "
        "/en/ switch removed, the duplicated og:image meta collapsed onto the "
        "real PNG, and FAQPage structured data from the Q&A the methodology "
        "page already carries"),
    "geo_llms_flag": (
        "G1: publish llms-full.txt (the methodology, condensed) for AI "
        "answer engines. The rule list inside llms.txt is NOT behind this "
        "flag: that half is a fact correction, because the file used to "
        "describe a market filter the product no longer applies"),
}

ALL_FLAGS = tuple(FLAG_MEANING)

_DEFAULTS = {name: False for name in ALL_FLAGS}


def load_config() -> dict:
    """Read the flag file. Any problem → every flag OFF.

    Fail-closed means the safe direction. A typo'd path or malformed JSON must
    not silently enable a guard nobody reviewed."""
    cfg = dict(_DEFAULTS)
    if not CONFIG.exists():
        return cfg
    try:
        raw = json.loads(CONFIG.read_text())
    except Exception:
        return cfg
    if not isinstance(raw, dict):
        return cfg
    for name in ALL_FLAGS:
        cfg[name] = raw.get(name) is True   # only a literal true turns it on
    return cfg


def flag(name: str) -> bool:
    if name not in ALL_FLAGS:
        raise KeyError(f"unknown sprint2 flag {name!r}; known: {ALL_FLAGS}")
    return load_config()[name]


def enabled_flags() -> list[str]:
    return [n for n in ALL_FLAGS if flag(n)]


def write_config(**kw) -> dict:
    """Only used by the operator to turn a flag on. Refuses unknown names so a
    typo cannot silently create a flag that nothing reads."""
    bad = set(kw) - set(ALL_FLAGS)
    if bad:
        raise KeyError(f"unknown flag(s): {sorted(bad)}")
    cfg = load_config()
    cfg.update({k: (v is True) for k, v in kw.items()})
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n")
    return cfg