"""Research flags for the 2026-11-11 credibility work — all default OFF.

Mirrors scripts/integrity/flags.py's contract exactly, in a research-local
file so that no production build path ever mentions these names:

  * a missing or corrupt config file means EVERY flag is OFF (fail closed)
  * only a literal JSON `true` turns a flag on
  * `write_config` refuses unknown flag names, so a typo cannot silently
    create a flag that nothing reads

The flags are the ones the spec names, plus Item 5 (directional coverage),
which Kenneth approved on 2026-11-22 ("跟住做 Item 1/2/4 加埋 Item 5，一樣 flag
OFF").

2026-11-22 — these flags now gate PRODUCTION wiring, not just analysis. When
this registry was written, nothing in production read these names, and the
whole point of keeping them here was that they could not reach the build path.
That is no longer true: Item 1 puts a tier column on the signal list, Item 2
adds a block to /methodology, Item 4 changes the A2 read-back, and Item 5
adds a coverage section — all four need a production surface.

How that is done WITHOUT breaking the original guard:

  * scripts/feature_gate.py owns the mapping from a feature key to a flag
    name, so no build script ever spells a flag name;
  * a build script never imports this package — it goes through feature_gate,
    which reads this registry lazily;
  * the NUMBERS come from tracked artifacts under research/, not from running
    this package inside the build;
  * every flag here is OFF, so the production surface is inert until a flag
    is turned on, and the self-tests assert that.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
CONFIG = REPO / "config" / "research_flags.json"

FLAG_MEANING = {
    "executability_tiers_flag": (
        "Item 1: label every signal FILLABLE / NOT_TRIGGERED / UNFILLABLE / "
        "UNJUDGED and drop UNFILLABLE from the published win-rate denominator"),
    "confirmation_cost_flag": (
        "Item 2: print the confirmation-period cost (overnight-gap "
        "distribution) next to the close-hold filter benefit on /methodology"),
    "failure_criteria_flag": (
        "Item 3: publish preregistered numeric thresholds for declaring a "
        "strategy dead"),
    "gate_independence_flag": (
        "Item 4: A2 read-back verifies the LIVE page (not the build manifest); "
        "three-layer receipt; hard gate on entry-count vs executed-count"),
    "directional_coverage_flag": (
        "Item 5: measure and render two-sided coverage of the signal list — "
        "the cautionary side must reach the reader, not just the bullish side"),
}

ALL_FLAGS = tuple(FLAG_MEANING)
_DEFAULTS = {name: False for name in ALL_FLAGS}


def load_config() -> dict:
    """Read the flag file. Any problem -> every flag OFF."""
    cfg = dict(_DEFAULTS)
    if not CONFIG.exists():
        return cfg
    try:
        raw = json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return cfg
    if not isinstance(raw, dict):
        return cfg
    for name in ALL_FLAGS:
        cfg[name] = raw.get(name) is True
    return cfg


def flag(name: str) -> bool:
    if name not in ALL_FLAGS:
        raise KeyError(f"unknown research flag {name!r}; known: {ALL_FLAGS}")
    return load_config()[name]


def enabled_flags() -> list[str]:
    return [n for n in ALL_FLAGS if flag(n)]


def write_config(**kw) -> dict:
    """Only used by the operator to turn a flag on."""
    bad = set(kw) - set(ALL_FLAGS)
    if bad:
        raise KeyError(f"unknown flag(s): {sorted(bad)}")
    cfg = load_config()
    cfg.update({k: (v is True) for k, v in kw.items()})
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n",
                      encoding="utf-8")
    return cfg


def require(name: str, what: str) -> None:
    """Raise unless the named flag is on. Used to refuse to emit anything that
    would read as a production artefact while the flag is OFF."""
    if not flag(name):
        raise RuntimeError(
            f"{name} is OFF — refusing to {what}. The spec requires every item "
            f"to sit behind its flag, default OFF, until Kenneth approves it.")
