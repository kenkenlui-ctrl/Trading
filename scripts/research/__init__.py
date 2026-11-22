"""Research-only package for the 2026-11-11 website credibility work.

WHAT IS RESEARCH AND WHAT IS NOT
    The ANALYSIS modules live here: executability.py, confirmation_cost.py,
    gate_independence.py, directional_coverage.py, label_cohort.py. A
    production build path imports NONE of them. The one direction that is
    allowed is research -> production: the research modules import the
    SHARED classifiers from scripts/v2engine/ (tiers.py for the
    executability tier, directional.py for the caution classification), so
    a measured label and a published label cannot drift apart.

    The ONE thing a production path reads from here is
    scripts/research/research_flags.py — the registry that holds the
    research flag NAMES and their OFF defaults. scripts/feature_gate.py
    reads it, so a build script can ask "is this research feature on?"
    without spelling a flag name. A registry of names and defaults is not
    an analysis module, and keeping it here is what stops four more names
    from being pushed into the production flag path.

    The fail-closed semantics are copied deliberately: a missing or corrupt
    config must mean OFF, never ON. A research flag that fails open is
    worse than no flag.

2026-11-22
    Kenneth approved the production surface for Item 1, Item 2, Item 4 and
    Item 5. The wiring is behind the flags and every flag still defaults
    OFF. The guard in scripts/research/selftests.py changed SHAPE, not
    strength: it no longer asserts "no production file was modified" (that
    is no longer the requirement) and instead asserts that no production
    path spells a flag name, no production path imports a research
    analysis module, the production ON set is unchanged, and no published
    artefact carries a field from an off feature.
"""
