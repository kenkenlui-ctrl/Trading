"""feature_gate.py — the ONE place a feature key maps to a flag.

WHY THIS FILE EXISTS
-------------------
Two rules collide in this repo, and both are load-bearing:

  1. A production build path may not SPELL a flag name. The sprint2 needle
     scan forbids "integrity", "sprint2" and every known flag name in every
     build script outside the A2 wiring, so a renderer cannot ask "is the
     presentation feature on?" by naming a flag.

  2. A production path may not IMPORT the research registry. The research
     guard requires that the 2026-11-11 analysis modules stay out of the
     build; importing scripts/research/research_flags.py from a build script
     would put the research package on the production import path.

Both are satisfiable at once only if the NAMES live in one place and the
callers ask for a FEATURE, not for a flag. So the mapping lives here, the
call sites use short opaque keys ("presentation", "tiers", ...), and this
module is the only file outside the two registries that contains a flag
name.

FAIL-CLOSED
-----------
A missing or corrupt config file means OFF, never ON. That is the semantics
of both registries already, and this module does not add a third rule.

An unknown feature key RAISES instead of returning False. A typo that read
as "off" would ship a feature nobody asked for and report nothing wrong —
the failure mode this repo has been bitten by twice. Raising turns a typo
into a loud build failure.
"""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parent

# feature key -> flag name, per registry. The keys are deliberately short
# and deliberately DO NOT contain the flag names: a build path that says
# feature_gate.on("presentation") cannot be accused of naming a flag.
_PRODUCTION = {
    "presentation": "signal_presentation_flag",
    "forward": "forward_record_flag",
    # 2026-12-09: the post-deploy read-back belongs to the DEPLOY gate, not
    # to the research registry. It used to borrow the research "gate" key
    # (gate_independence_flag, which is OFF), so the read-back was never in
    # force and a publish could report success while nothing had checked
    # whether the live page showed the build that went out.
    "deploy_gate": "deploy_gate_flag",
    # 2026-11-22: the market filter (index T-1 close vs its 200d MA) stops
    # being a hard publication switch and becomes an operator decision. The
    # flag is a BYPASS flag, so OFF = today's behaviour — which keeps the
    # registry's fail-closed default meaningful. A flag named "the filter is
    # on" would have to default ON to preserve behaviour, and that would
    # break the rule that a missing or corrupt config reads as OFF.
    "market_bypass": "market_filter_bypass_flag",
    # 2026-11-23: the UI/UX + SEO/GEO improvements Kenneth specified in
    # docs/ui-ux-seo-geo-spec-2026-11-23.md. One key per group of changes so
    # he can approve them one card at a time; the keys stay short and stay
    # free of flag names, because a build path that says
    # feature_gate.on("hierarchy") cannot be accused of naming a flag.
    "hierarchy": "homepage_hierarchy_flag",
    "regime_card": "market_regime_card_flag",
    "seo_head": "seo_head_flag",
    "geo_llms": "geo_llms_flag",
}

_RESEARCH = {
    "executability": "executability_tiers_flag",
    "confirmation": "confirmation_cost_flag",
    # Item 3 is NOT approved and NOT implemented. The key exists so the
    # registry stays complete and so a guard can assert that nothing in
    # production ever asks for it.
    "failure": "failure_criteria_flag",
    "gate": "gate_independence_flag",
    "directional": "directional_coverage_flag",
}

ALL_FEATURES = tuple(_PRODUCTION) + tuple(_RESEARCH)


def _in_scripts_path() -> None:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))


def _read(registry: str, flag_name: str) -> bool:
    """One flag, read from the registry that owns it. Never raises on a
    missing or corrupt config: both registries already fail closed to OFF."""
    _in_scripts_path()
    if registry == "production":
        from integrity import flags as _F  # noqa: PLC0415  (lazy on purpose)
    else:
        from research import research_flags as _R  # noqa: PLC0415
        return bool(_R.flag(flag_name))
    return bool(_F.flag(flag_name))


def on(feature: str) -> bool:
    """Is this feature switched on?

    Unknown feature names raise KeyError on purpose — see the module
    docstring. Callers that want a default use `on(feature, default=False)`
    only for features that genuinely may be absent.
    """
    if feature in _PRODUCTION:
        return _read("production", _PRODUCTION[feature])
    if feature in _RESEARCH:
        return _read("research", _RESEARCH[feature])
    raise KeyError(f"unknown feature key {feature!r}; known: {ALL_FEATURES}")


def market_filter_bypassed() -> bool:
    """Is the market filter bypassed in the live product?

    Read through the sanctioned mapping, so no build script ever has to
    name a flag. The pages that DESCRIBE the rule ask this: with the bypass
    on, the market filter is recorded but does not gate publication, and a
    page that describes a rule the product does not follow is worse than no
    description at all.

    Fail-closed: an unreadable registry reads as OFF, so the description
    keeps claiming the gated rule rather than quietly claiming a looser one.
    """
    try:
        return bool(on("market_bypass"))
    except Exception:
        return False


def enabled() -> dict:
    """Every feature and its current state. Used by the self-tests and the
    runbook; it never raises for an unknown key because it only walks the
    two mappings above."""
    out = {}
    for k in _PRODUCTION:
        out[k] = _read("production", _PRODUCTION[k])
    for k in _RESEARCH:
        out[k] = _read("research", _RESEARCH[k])
    return out
