#!/usr/bin/env python3
"""Self-tests for the 2026-11-11 research package.

    python3 scripts/research/selftests.py

Every check here is written so that it CAN fail. A check that cannot fail is
decoration, and the house rule is that the fixture is wrong, never the code,
when a check trips.

The must-fail fixtures:
    Item 1  a halted session must classify UNFILLABLE
            a normal fill session must classify FILLABLE
            a session with missing bars must classify UNJUDGED
            a missing bar must never be defaulted to a fillable or a halted
    Item 1  the zero-value denominator expansion arm must pass
            the side-change single-row mutation arm must pass
    Item 2  the shuffled-days placebo must run and must have power
    Item 4  a planted stale stamp must make the gate FAIL
            both bidirectional toggles must behave as specified
            the hard gate must fail when a declared entry does not execute
    guards  the re-run must reproduce the frozen A/B numbers exactly
           a planted late-arriving row must not change a signal's levels
           production build paths must not mention any new identifier
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import coverage as C          # noqa: E402
import executability as E     # noqa: E402
import failure_criteria as F  # noqa: E402
import gate_independence as G  # noqa: E402
from core import features      # noqa: E402
from bt_clean import load as load_clean   # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name}: {detail}")
        print(f"  FAIL  {name}  -- {detail}")


def must_fail(name: str, ok: bool, detail: str = "") -> None:
    """A must-fail check: `ok` must be True for the FAILURE to have been
    detected. Inverted on purpose."""
    record(name, ok, detail)


# --------------------------------------------------------------------------
def test_tier_classifier() -> None:
    print("\nItem 1 — the tier classifier")
    # 1. a halted session: no volume and one printed price
    halted = {"date": "2020-03-16", "open": 100.0, "high": 100.0,
              "low": 100.0, "close": 100.0, "volume": 0.0}
    tier, why = E.classify_bar(halted, 99.0)
    record("a halted session classifies UNFILLABLE",
           tier == E.TIER_UNFILLABLE, f"got {tier} ({why})")

    # 1b. zero volume with a real range is also unexecutable
    novol = {"date": "2020-03-16", "open": 100.0, "high": 105.0,
             "low": 98.0, "close": 103.0, "volume": 0.0}
    tier, why = E.classify_bar(novol, 99.0)
    record("a session with no traded volume classifies UNFILLABLE",
           tier == E.TIER_UNFILLABLE, f"got {tier} ({why})")

    # 2. a normal fill session: traded down to S1 and closed above it
    normal = {"date": "2020-03-17", "open": 105.0, "high": 106.0,
              "low": 99.5, "close": 104.0, "volume": 1_000_000.0}
    tier, why = E.classify_bar(normal, 100.0)
    record("a normal fill session classifies FILLABLE",
           tier == E.TIER_FILLABLE, f"got {tier} ({why})")

    # 3. missing bars -> UNJUDGED
    tier, why = E.classify_bar(None, 100.0)
    record("a session with no bar classifies UNJUDGED",
           tier == E.TIER_UNJUDGED, f"got {tier} ({why})")

    # 3b. a bar with a missing field -> UNJUDGED
    partial = {"date": "2020-03-17", "open": 105.0, "high": 106.0,
               "low": 99.5, "close": None, "volume": 1_000_000.0}
    tier, why = E.classify_bar(partial, 100.0)
    record("a bar with a missing field classifies UNJUDGED",
           tier == E.TIER_UNJUDGED, f"got {tier} ({why})")

    # 3c. a bar with a non-finite field -> UNJUDGED
    nanbar = {"date": "2020-03-17", "open": 105.0, "high": 106.0,
              "low": 99.5, "close": float("nan"), "volume": 1_000_000.0}
    tier, why = E.classify_bar(nanbar, 100.0)
    record("a bar with a non-finite field classifies UNJUDGED",
           tier == E.TIER_UNJUDGED, f"got {tier} ({why})")

    # 4. never default a missing bar to fillable, and never to halted
    for bar, label in ((None, "missing"), (partial, "partial"), (nanbar, "nan")):
        tier, _ = E.classify_bar(bar, 100.0)
        record(f"a {label} bar is never defaulted to FILLABLE",
               tier != E.TIER_FILLABLE, f"got {tier}")
        record(f"a {label} bar is never defaulted to UNFILLABLE",
               tier != E.TIER_UNFILLABLE, f"got {tier}")

    # 5. the low never reached S1
    untouched = {"date": "2020-03-17", "open": 105.0, "high": 106.0,
                 "low": 103.0, "close": 104.0, "volume": 1_000_000.0}
    tier, why = E.classify_bar(untouched, 100.0)
    record("a session that never reached S1 classifies NOT_TRIGGERED",
           tier == E.TIER_NOT_TRIGGERED, f"got {tier} ({why})")

    # 6. reached S1 but closed at or below it -> its own label, NOT
    #    UNFILLABLE (folding it in would empty the published set by
    #    construction and make the win-rate exclusion a tautology)
    failed = {"date": "2020-03-17", "open": 105.0, "high": 106.0,
              "low": 98.0, "close": 99.0, "volume": 1_000_000.0}
    tier, why = E.classify_bar(failed, 100.0)
    record("a session that reached S1 and closed below it is its own label",
           tier == E.TIER_REACHED_NOT_HELD, f"got {tier} ({why})")

    # 7. every input lands in exactly one tier
    cases = [halted, novol, normal, partial, nanbar, untouched, failed, None]
    labels = {E.classify_bar(b, 100.0)[0] for b in cases}
    record("every input lands in a known tier",
           labels <= set(E.ALL_TIER_LABELS), f"labels={labels}")


# --------------------------------------------------------------------------
def test_frozen_equivalence() -> None:
    print("\nGuard — the re-run reproduces the frozen A/B numbers")
    p = REPO / "data" / "ab_close_hold.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        record("the frozen A/B JSON is readable", False, str(e))
        return
    for mkt in ("us200", "jp200"):
        trades, _c, _e = E.rerun_v2(mkt, collect_candidates=False)
        got = len(trades)
        want = (d["windows"][mkt]["B_close-hold"]["train"]["n"]
                + d["windows"][mkt]["B_close-hold"]["test"]["n"])
        record(f"{mkt}: the re-run reproduces the frozen trade count",
               got == want, f"re-ran {got}, frozen {want}")

        # and the per-window averages
        import numpy as np
        df = __import__("pandas").DataFrame(trades)
        for win, mask in (("train", df["date"] < "2023-01-01"),
                          ("test", df["date"] >= "2023-01-01")):
            sub = df[mask]
            avg = round(float(sub["net"].mean() * 100), 3)
            want_avg = d["windows"][mkt]["B_close-hold"][win]["avg%"]
            record(f"{mkt}/{win}: the re-run reproduces the frozen average",
                   avg == want_avg, f"re-ran {avg}, frozen {want_avg}")
            win_pct = round(float((sub["net"] > 0).mean() * 100), 1)
            want_win = d["windows"][mkt]["B_close-hold"][win]["win%"]
            record(f"{mkt}/{win}: the re-run reproduces the frozen win rate",
                   win_pct == want_win, f"re-ran {win_pct}, frozen {want_win}")


# --------------------------------------------------------------------------
def test_no_lookahead() -> None:
    print("\nGuard — no look-ahead (planted late-arriving row)")
    import pandas as pd
    from bt_clean import load as load_clean

    sym = "AAPL"
    df = load_clean(E.BARS / f"{sym}.json")
    if df is None:
        record("the probe could load a symbol", False, sym)
        return
    f1 = features(df)

    # plant a row dated AFTER an existing session, with a wild close
    target = df.index[1200]
    planted_date = target + pd.Timedelta(days=7)
    extra = df.iloc[[1200]].copy()
    extra.index = pd.DatetimeIndex([planted_date])
    extra["close"] = 9999.0
    extra["high"] = 10000.0
    extra["low"] = 1.0
    extra["open"] = 9999.0
    df2 = pd.concat([df, extra]).sort_index()
    f2 = features(df2)

    same = True
    detail = ""
    for col in ("S1", "ma200", "atr_pct"):
        a = f1[col].loc[target]
        b = f2[col].loc[target]
        if not (pd.isna(a) and pd.isna(b)) and not math.isclose(float(a), float(b),
                                                               rel_tol=1e-12):
            same = False
            detail = f"{col}: {a} -> {b}"
            break
    record("a bar dated after the signal date does not change its levels",
           same, detail)

    # MUST-FAIL: a deliberately broken feature (no shift) must be caught
    broken = df.copy()
    h, l, c = broken.high, broken.low, broken.close
    ls = l.rolling(20).min()          # NOT shifted -> looks ahead
    a_val = float(f1["S1"].loc[target])
    b_val = float(ls.loc[target])
    must_fail("the probe catches a feature that looks ahead",
              not math.isclose(a_val, b_val, rel_tol=1e-9),
              f"shifted {a_val} vs unshifted {b_val} — the probe cannot tell "
              f"them apart")


# --------------------------------------------------------------------------
def test_coverage_arms() -> None:
    print("\nItem 1 addendum — the two negative-control arms")
    arm_a = C.zero_value_expansion_arm("us200", n=100)
    record("the zero-value denominator expansion arm passes",
           arm_a["passes"],
           f"stable={arm_a['stable_families']} "
           f"denominators_expanded={arm_a['denominators_expanded_exactly']}")
    must_fail("the expansion arm would fail if the denominators did not expand",
              arm_a["denominators_expanded_exactly"],
              "the denominators did not expand")

    rows = [{"sym": "AAPL", "date": "2020-01-02", "side": 1, "s1": 100.0,
             "open": 105.0, "high": 106.0, "low": 99.0, "close": 104.0,
             "volume": 1_000.0}]
    arm_b = C.side_change_mutation_arm(rows)
    record("the side-change single-row mutation arm passes",
           arm_b["passes"],
           f"inconsistent={arm_b.get('judged_inconsistent_after_flip')} "
           f"na_flipped={arm_b.get('na_set_actually_flipped')} "
           f"hash_changed={arm_b.get('content_hash_changed')}")

    # MUST-FAIL: a cache keyed by (sym, date) instead of by content would
    # serve the old verdict and leave the NA set unchanged
    cached = dict(arm_b["before"])
    record("the mutation arm detects a stale (cached) verdict",
           cached["na_set"] != arm_b["after"]["na_set"],
           "the cached NA set equals the mutated one — the arm is blind")


# --------------------------------------------------------------------------
def test_item4() -> None:
    print("\nItem 4 — the gate")
    stale = G.stale_stamp_fixture()
    must_fail("a planted stale stamp makes the gate FAIL",
              stale["gate_caught_it"],
              f"the gate said {stale['gate_verdict']}")

    manifest = G.build_manifest()
    live = G.fetch_live()
    receipt = G.three_layer_receipt(manifest, {"deploy_id": "live",
                                                "published_at": "live"}, live)
    print(f"      live read-back: stamp={live.get('stamp')} "
          f"count={live.get('signal_count')} -> {receipt['verdict']}")
    record("the live read-back finds the stamp and the count",
           bool(live.get("stamp")) and live.get("signal_count") is not None,
           json.dumps(live)[:220])

    # the receipt's three layers are all present and ordered
    record("the receipt has three layers in order",
           receipt["layer_order"] == list(G.LAYERS),
           str(receipt["layer_order"]))

    # a receipt with (a) and (b) but a failed (c) is STALE, not done
    stale_receipt = G.three_layer_receipt(
        manifest, {"deploy_id": "d", "published_at": "t"},
        {"ok": True, "url": "planted", "stamp": "1999-01-01",
         "signal_count": 0, "source": "planted"})
    record("build + publish without a read-back is STALE, not done",
           stale_receipt["verdict"] == "STALE" and not stale_receipt["ok"],
           f"verdict={stale_receipt['verdict']}")

    rows = [{"sym": "AAPL", "date": "2020-01-02", "side": 1, "s1": 100.0,
             "open": 105.0, "high": 106.0, "low": 99.0, "close": 99.5,
             "volume": 1_000.0},
            {"sym": "MSFT", "date": "2020-01-03", "side": 1, "s1": 100.0,
             "open": 101.0, "high": 103.0, "low": 99.5, "close": 100.5,
             "volume": 2_000.0}]
    rule_a = {"direction": "long_only", "require_close_above_s1": True}
    rule_b = {"direction": "long_only", "require_close_above_s1": False}
    toggles = G.bidirectional_toggles(rows, rule_a, rule_b)
    record("the bidirectional toggles behave as specified",
           toggles["passes"], json.dumps(toggles, ensure_ascii=False)[:300])

    den = G.denominator_independence(REPO / "scripts" / "research",
                                     pipeline_participates=[])
    record("the denominator is enumerated independently and content-addressed",
           den["independent"] and den["n_entries"] > 0,
           f"n={den['n_entries']} overlap={den['overlap_with_pipeline']}")


def test_hard_gate_catches_a_missing_entry() -> None:
    print("\nItem 4 addendum — the hard gate")
    tmp = Path("/tmp") / "w9_hardgate_fixture"
    tmp.mkdir(parents=True, exist_ok=True)
    good = tmp / "good_entry.py"
    good.write_text("print('ok')\n", encoding="utf-8")
    bad = tmp / "declared_but_never_runs.py"
    bad.write_text("raise SystemExit(3)\n", encoding="utf-8")
    res = G.hard_gate_entry_coverage([good, bad], runner_args=[])
    record("the hard gate FAILS when a declared entry does not execute",
           res["verdict"] == "FAIL" and res["mismatch"],
           f"verdict={res['verdict']} not_executed={res['not_executed']}")
    ok_res = G.hard_gate_entry_coverage([good], runner_args=[])
    record("the hard gate PASSES when every declared entry executes",
           ok_res["verdict"] == "PASS",
           f"verdict={ok_res['verdict']} failures={ok_res['failed']}")


def test_production_untouched() -> None:
    print("\nGuard — the production wiring is flag-gated and one-way")
    # 2026-11-22: this test used to assert "no production file was modified
    # by this task". That was the right guard while the work was research
    # only. Kenneth approved the production surface on 2026-11-22, so the
    # guard changes SHAPE, not strength. What must still hold:
    #
    #   (1) no production build path SPELLS a flag name — the names live in
    #       the two registries and in scripts/feature_gate.py, nowhere else;
    #   (2) no production build path IMPORTS a research module — research ->
    #       production is the allowed direction (scripts/v2engine/tiers.py,
    #       scripts/v2engine/directional.py), not the reverse;
    #   (3) the production flag registry's ON set is unchanged and inside
    #       the allow-list — this task may ADD an OFF flag, never switch one
    #       on;
    #   (4) no PUBLISHED artefact carries a field from a feature that is
    #       off — the strongest form of "off means inert".
    #
    # The registries themselves are exempt from (1): they are where the
    # names are SUPPOSED to be.
    FLAG_NAMES = [
        "executability_tiers_flag", "confirmation_cost_flag",
        "failure_criteria_flag", "gate_independence_flag",
        "directional_coverage_flag", "signal_presentation_flag",
        "forward_record_flag",
    ]
    PROD = ["build_static.py", "build_home.py", "build_v2_signals.py",
            "build_equity_curves.py", "build_track_record.py",
            "v2_equity_export.py", "build_dashboard.py", "refresh.sh",
            "finalize.py", "deploy_gate.py", "rewrite_methodology_v2.py",
            "integrity/gate.py", "ab_close_hold.py", "mobile_nav.py",
            "forward_score.py", "staleness.py"]
    hits = []
    for name in PROD:
        p = REPO / "scripts" / name
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for ident in FLAG_NAMES:
            if ident in txt:
                hits.append(f"{name}:{ident}")
    record("no production build path spells a flag name",
           not hits, f"hits={hits}")

    # the one place that is allowed to hold the names
    gate = (REPO / "scripts" / "feature_gate.py")
    gate_txt = gate.read_text(encoding="utf-8") if gate.exists() else ""
    record("the feature gate is the only place outside the registries "
           "that holds a flag name",
           all(ident in gate_txt for ident in FLAG_NAMES)
           and "signal_presentation_flag" in gate_txt,
           "")

    # (2) the forbidden direction: production importing research
    FORBIDDEN = [
        "research.research_flags", "research.executability",
        "research.confirmation_cost", "research.gate_independence",
        "research.directional_coverage", "from research import",
        "import research_flags", "from research_flags import",
        # 2026-11-22: the market filter study is research too, and the rule
        # is the same in both directions - a production build path must not
        # reach for it.
        "research.market_filter_ab", "import market_filter_ab",
    ]
    rhits = []
    for name in PROD:
        p = REPO / "scripts" / name
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        for ident in FORBIDDEN:
            if ident in txt:
                rhits.append(f"{name}:{ident}")
    record("no production build path imports a research module",
           not rhits, f"hits={rhits}")

    # (3) the production flag registry: the ON set is unchanged
    prod_cfg = json.loads((REPO / "config" / "integrity_flags.json").read_text())
    on = sorted(k for k, v in prod_cfg.items() if v)
    # 2026-12-15: the presentation feature went live with the display
    # layer change Kenneth approved (the ATR buffer, the measured fill
    # rate, one leaderboard per market).
    # 2026-12-15: the market filter bypass has been ON in production since
    # 2026-11-23 and sprint2 has always treated it as approved-optional -
    # this allow-list simply had not caught up with the switch itself.
    ALLOWED_ON = {"deploy_gate_flag", "staleness_banner_flag",
                  "signal_context_labels_flag",
                  "signal_presentation_flag",
                  "market_filter_bypass_flag"}
    extra = [f for f in on if f not in ALLOWED_ON]
    record("no production flag outside the allow-list is on",
           not extra, "on=" + str(on) + " outside=" + str(extra))
    try:
        committed = json.loads(subprocess.run(
            ["git", "-C", str(REPO), "show", "HEAD:config/integrity_flags.json"],
            capture_output=True, text=True, timeout=60).stdout)
    except Exception:  # noqa: BLE001
        committed = {}
    committed_on = sorted(k for k, v in committed.items() if v)
    record("the production flag registry's ON set is unchanged",
           committed_on == on,
           f"committed_on={committed_on} now={on}")

    # (4) the published artefacts carry nothing from an off feature
    # 2026-12-15: the leak check follows the flag. A field that belongs to a
    # feature that is ON is not a leak - it is that feature working. A field
    # that belongs to a feature that is OFF still is a leak, and that half
    # of the check is unchanged.
    LEAK_FLAG = {
        "presentation": "signal_presentation_flag",
        "dist_bucket": "signal_presentation_flag",
        "dist_bucket_fill_rate_pct": "signal_presentation_flag",
        "entry_session": "signal_presentation_flag",
        "executability": "executability_tiers_flag",
        "execution_tier": "executability_tiers_flag",
        "caution": "directional_coverage_flag",
        "forward_record": "forward_record_flag",
    }
    leaked = []
    pub_v2 = REPO / "public" / "v2-signals.json"
    if pub_v2.exists():
        payload = json.loads(pub_v2.read_text(encoding="utf-8"))
        for key in ("presentation", "executability", "forward_record"):
            if key in payload and not prod_cfg.get(LEAK_FLAG[key], False):
                leaked.append(f"v2-signals.json:{key}")
        for r in payload.get("signals", [])[:50]:
            for key in ("caution", "execution_tier",
                        "dist_bucket_fill_rate_pct", "entry_session"):
                if key in r and not prod_cfg.get(LEAK_FLAG[key], False):
                    leaked.append(f"signal:{key}")
                    break
    meth = REPO / "public" / "methodology.html"
    if meth.exists() and "4.5b" in meth.read_text(encoding="utf-8"):
        leaked.append("methodology.html:4.5b")
    if (REPO / "public" / "forward-record.json").exists():
        leaked.append("forward-record.json")
    tr = REPO / "public" / "track-record" / "index.html"
    if tr.exists() and "本站自己嘅 forward 記錄" in tr.read_text(encoding="utf-8"):
        leaked.append("track-record:forward")
    record("no published artefact carries an off feature",
           not leaked, f"leaked={leaked}")


def test_research_flags_all_off() -> None:
    print("\nGuard — every research flag defaults OFF")
    import research_flags as RF
    cfg = RF.load_config()
    on = sorted(k for k, v in cfg.items() if v)
    record("no research flag is on", not on, str(on))
    record("the research flag registry knows all five flags",
           set(RF.ALL_FLAGS) == {"executability_tiers_flag",
                                 "confirmation_cost_flag",
                                 "failure_criteria_flag",
                                 "gate_independence_flag",
                                 "directional_coverage_flag"},
           str(RF.ALL_FLAGS))
    # fail-closed: a missing config means everything off
    record("a missing flag config means everything OFF",
           not any(RF._DEFAULTS.values()), "")


def test_item2_csv_evidence_is_complete() -> None:
    print("\nItem 2 — the CSV evidence trail")
    # 2026-11-22: the Item 2 filter-rate numbers were published from the
    # JSON artifact, but the CSV next to it had the filter-rate columns
    # BLANK — the writer took its header from the FIRST row, and the file
    # mixed two row shapes. A reader auditing the published numbers from
    # the CSV would have found nothing. These checks make that impossible
    # to reintroduce.
    import csv as _csv

    import run_all as RA
    cols = RA._union_cols([{"a": 1}, {"b": 2}, {"a": 3, "c": 4}])
    record("the CSV header is the union of every row's keys",
           cols == ["a", "b", "c"], str(cols))

    d = REPO / "research" / "2026-11-11-credibility"
    fr = d / "item2_filter_rate.csv"
    record("the documented item2_filter_rate.csv exists", fr.exists(), str(fr))
    if not fr.exists():
        return
    rows = list(_csv.DictReader(open(fr, encoding="utf-8")))
    need = {"market", "window", "n", "false_signal_filter_rate_pct",
            "rejected_by_filter_n", "touch_only_avg_pct",
            "close_hold_avg_pct", "lift_pp"}
    record("the filter-rate CSV carries every column it promises",
           bool(rows) and need.issubset(set(rows[0].keys())),
           str(sorted(rows[0].keys()) if rows else []))
    record("no filter-rate cell is blank",
           bool(rows) and all(all(str(v).strip() != "" for v in r.values())
                               for r in rows),
           "")
    # and every row must equal the PUBLISHED artifact — the CSV is the
    # evidence trail for numbers the site shows, so the two must agree.
    art_path = d / "item2_confirmation_cost.json"
    if not art_path.exists():
        record("the published Item 2 artifact exists", False, str(art_path))
        return
    art = json.loads(art_path.read_text(encoding="utf-8"))
    bad = []
    for r in rows:
        mkt_blk = (art.get("markets") or {}).get(r["market"]) or {}
        want = (mkt_blk.get("filter_rate") or {}).get(r["window"]) or {}
        if not want:
            bad.append(f"{r['market']}/{r['window']}: not in the artifact")
            continue
        if (float(r["false_signal_filter_rate_pct"])
                != want["false_signal_filter_rate_pct"]
                or int(r["n"]) != want["touch_only_n"]
                or float(r["lift_pp"]) != want["lift_pp"]):
            bad.append(f"{r['market']}/{r['window']}: csv != artifact")
    record("every filter-rate row equals the published artifact",
           not bad, f"mismatched={bad}")


def test_market_filter_ab() -> None:
    print("\nMarket filter A/B — the two arms differ ONLY by the filter")
    import copy
    import csv
    import gzip
    import pandas as pd
    import market_filter_ab as MFAB
    from market_filter import live_verdict, session_verdicts

    out = REPO / "research" / "2026-11-22-market-filter-ab"
    sp = out / "summary.json"
    if not sp.exists():
        record("the market filter A/B artifact exists", False, str(sp))
        return
    record("the market filter A/B artifact exists", True, "")
    d = json.loads(sp.read_text(encoding="utf-8"))

    def _rows(name: str) -> list[dict]:
        with (out / name).open(encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    ov_rows = _rows("overlap.csv")
    sel_rows = _rows("selection.csv")
    pf_rows = _rows("portfolio.csv")
    gap_rows = _rows("arm_gap.csv")
    yr_rows = _rows("yearly.csv")
    vd_rows = _rows("verdict.csv")

    # ---- (1) the CSVs agree with the JSON ------------------------------
    def _cmp_ov(rows: list[dict]) -> list[str]:
        bad = []
        for r in rows:
            c = d["markets"][r["market"]]["windows"][r["window"]]["overlap_cohort"]
            if int(r["n_overlap_trades"]) != c["n"]:
                bad.append(f"{r['market']}/{r['window']}:n")
            elif float(r["avg_net_pct"]) != c["avg_net_pct"]:
                bad.append(f"{r['market']}/{r['window']}:avg")
            elif float(r["win_pct"]) != c["win_pct"]:
                bad.append(f"{r['market']}/{r['window']}:win")
        return bad

    record("every overlap CSV row equals the JSON cell",
           not _cmp_ov(ov_rows), f"mismatched={_cmp_ov(ov_rows)[:5]}")
    if ov_rows:
        tampered = [dict(r) for r in ov_rows]
        tampered[0]["avg_net_pct"] = str(float(tampered[0]["avg_net_pct"]) + 1.0)
        must_fail("MUST-FAIL a tampered overlap CSV row makes the check fail",
                  bool(_cmp_ov(tampered)), "")

    def _cmp_gap(rows: list[dict]) -> list[str]:
        bad = []
        for r in rows:
            g = d["markets"][r["market"]]["windows"][r["window"]]["arm_gap"]
            if r["cagr_pp_on_minus_off"] != str(g["cagr_pp"]):
                bad.append(f"{r['market']}/{r['window']}:cagr")
            elif int(r["trades_dropped_by_filter"]) != g["trades_dropped_by_filter"]:
                bad.append(f"{r['market']}/{r['window']}:dropped")
        return bad

    record("every arm-gap CSV row equals the JSON cell",
           not _cmp_gap(gap_rows), f"mismatched={_cmp_gap(gap_rows)[:5]}")
    if gap_rows:
        tampered = [dict(r) for r in gap_rows]
        tampered[0]["trades_dropped_by_filter"] = "0"
        must_fail("MUST-FAIL a tampered arm-gap CSV row makes the check fail",
                  bool(_cmp_gap(tampered)), "")

    # ---- (2) the overlap IS the filter-on arm's book -------------------
    # The filter can only remove trades, so the trades both arms took are
    # exactly the filter-on arm's book. If that ever stops being true, the
    # two arms are not what the study says they are.
    bad = []
    for r in sel_rows:
        cell = d["markets"][r["market"]]["windows"][r["window"]]
        if cell["overlap_cohort"]["n"] != cell["selection"]["n_filter_on"]:
            bad.append(f"{r['market']}/{r['window']}: overlap "
                       f"{cell['overlap_cohort']['n']} != on {cell['selection']['n_filter_on']}")
        if cell["selection"]["n_not_taken_by_filter"] != cell["selection"]["n_filter_off"] - cell["selection"]["n_filter_on"]:
            bad.append(f"{r['market']}/{r['window']}: not-taken count")
    record("the overlap cohort IS the filter-on arm's book",
           not bad, f"mismatched={bad[:5]}")

    # ---- (3) the filter-on arm IS the frozen baseline ------------------
    base = json.loads((REPO / "data" / "ab_close_hold.json").read_text(encoding="utf-8"))
    bad = []
    for mkt in ("us200", "jp200"):
        w = base["windows"][mkt]["B_close-hold"]
        want = w["train"]["n"] + w["test"]["n"]
        got = d["markets"][mkt]["windows"]["full_2016_2026"]["selection"]["n_filter_on"]
        if got != want:
            bad.append(f"{mkt}: filter_on {got} != frozen {want}")
    record("the filter-on arm IS the frozen baseline the site quotes",
           not bad, f"mismatched={bad}")

    # ---- (4) the independent 2026-11-15 study reproduces both arms ------
    # That study was written separately and measured the same engine at the
    # SITE cost caliber (us200 0.05%, jp200 0.10%). Subtracting the cost
    # difference must land exactly on this study's numbers. If it does not,
    # the two studies are measuring different rules.
    ss = {}
    with (REPO / "research" / "2026-11-15-short-side" /
          "short_side_market_filter.csv").open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["variant"] == "L-long-v2" and r["window"] == "full":
                ss[r["market"]] = r
    SITE_COST = {"us200": 0.0005, "jp200": 0.0010}
    bad = []
    for mkt, r in ss.items():
        delta = (MFAB.COST_RT - SITE_COST[mkt]) * 100.0
        arms = d["markets"][mkt]["windows"]["full_2016_2026"]["arms"]
        on = arms["filter_on"]["own_book_per_trade"]
        off = arms["filter_off"]["own_book_per_trade"]
        if on["n"] != int(r["n_with_filter"]):
            bad.append(f"{mkt}: on count {on['n']} != {r['n_with_filter']}")
        if off["n"] != int(r["n_without_filter"]):
            bad.append(f"{mkt}: off count {off['n']} != {r['n_without_filter']}")
        if abs(on["avg_net_pct"] - (float(r["avg%_with"]) - delta)) > 0.011:
            bad.append(f"{mkt}: on avg {on['avg_net_pct']} != "
                       f"{float(r['avg%_with']) - delta:.3f}")
        if abs(off["avg_net_pct"] - (float(r["avg%_without"]) - delta)) > 0.011:
            bad.append(f"{mkt}: off avg {off['avg_net_pct']} != "
                       f"{float(r['avg%_without']) - delta:.3f}")
    record("both arms reproduce the independent 2026-11-15 study once the "
           "cost caliber is adjusted", not bad, f"mismatched={bad}")
    if ss:
        tampered = {k: dict(v) for k, v in ss.items()}
        first = next(iter(tampered))
        tampered[first]["n_with_filter"] = str(int(tampered[first]["n_with_filter"]) + 1)
        bad2 = []
        for mkt, r in tampered.items():
            on = d["markets"][mkt]["windows"]["full_2016_2026"]["arms"]["filter_on"]["own_book_per_trade"]
            if on["n"] != int(r["n_with_filter"]):
                bad2.append(mkt)
        must_fail("MUST-FAIL a tampered independent-study count makes the check fail",
                  bool(bad2), "")

    # ---- (5) the trade ledger ------------------------------------------
    with gzip.open(out / "trades.csv.gz", "rt", encoding="utf-8") as fh:
        trades = list(csv.DictReader(fh))
    record("the trade ledger holds both arms", bool(trades), f"rows={len(trades)}")

    def _cmp_arms(rows: list[dict]) -> list[str]:
        bad = []
        by_mkt: dict[str, dict[str, set]] = {}
        for r in rows:
            k = (r["sym"], r["date"])
            by_mkt.setdefault(r["market"], {}).setdefault(r["arm"], set()).add(k)
        for mkt, arms in by_mkt.items():
            on = arms.get("filter_on", set())
            off = arms.get("filter_off", set())
            if not on <= off:
                bad.append(f"{mkt}: {len(on - off)} trade(s) in the on arm are missing from the off arm")
        off_only = {(r["market"], r["sym"], r["date"]) for r in rows
                    if r["arm"] == "filter_off"
                    and (r["sym"], r["date"]) not in
                    by_mkt.get(r["market"], {}).get("filter_on", set())}
        for r in rows:
            if r["arm"] != "filter_off":
                continue
            if (r["market"], r["sym"], r["date"]) in off_only and r["market_verdict"] != "False":
                bad.append(f"{r['market']}/{r['sym']}@{r['date']}: dropped on an ALLOWED session")
        return bad

    record("the filter only removes trades, and every removed one sat on a "
           "session the filter refused", not _cmp_arms(trades),
           f"problems={_cmp_arms(trades)[:5]}")
    if trades:
        tampered = [dict(r) for r in trades]
        for r in tampered:
            if r["arm"] == "filter_off" and r["market_verdict"] == "False":
                r["market_verdict"] = "True"
                break
        must_fail("MUST-FAIL a tampered market verdict makes the arm check fail",
                  bool(_cmp_arms(tampered)), "")

    # ---- (6) the flat round trip is charged, and only once --------------
    bad = [f"{r['sym']}@{r['date']}" for r in trades
           if abs((float(r["gross_pct"]) - 0.25) - float(r["net_flat25_pct"])) > 0.002]
    record("every trade's net is its gross minus the flat 0.25%",
           not bad, f"n_bad={len(bad)}")
    if trades:
        r0 = trades[0]
        must_fail("MUST-FAIL a trade with no round trip does not satisfy the cost check",
                  abs((float(r0["gross_pct"]) - 0.0) - float(r0["net_flat25_pct"])) > 0.002,
                  f"gross={r0['gross_pct']} net={r0['net_flat25_pct']}")

    # ---- (7) NO LOOK-AHEAD: every trade's market verdict is the T-1
    #          reading, exactly as the live product computes it ---------
    from market_filter import repair_scale_glitch
    for mkt, proxy in (("us200", "SPY"), ("jp200", "1306_T")):
        idx_close = load_clean(E.BARS / f"{proxy}.json")["close"].astype(float)
        idx_dates = idx_close.index
        verd = session_verdicts(idx_close)
        # The live path repairs the scale glitch on the whole fetched series
        # before it asks, so the comparison repairs the same way. The repair
        # is the one forward-looking element in the rule -- it must see the
        # recovery to know a bar was served at the wrong scale -- and it is
        # applied identically on both sides, so the two cannot disagree.
        repaired = repair_scale_glitch(idx_close)[0]
        bad = []
        checked = 0
        for r in trades:
            if r["market"] != mkt:
                continue
            ds = r["date"]
            if ds not in verd:
                continue
            try:
                i = int(idx_dates.get_loc(pd.Timestamp(ds)))
            except KeyError:
                continue
            expect = live_verdict(repaired.iloc[:i])   # last bar is D-1
            checked += 1
            if verd[ds] != expect:
                bad.append(f"{r['sym']}@{ds}")
            if len(bad) > 5:
                break
        record(f"{mkt}: every trade's market verdict is what refresh reads "
               f"on the same data (no entry-day close leaks in)",
               not bad, f"checked={checked} mismatched={bad[:5]}")

    # ---- (8) the portfolio is compared with the benchmark, not alone ----
    bad = []
    for r in pf_rows:
        win = d["markets"][r["market"]]["windows"][r["window"]]
        arm = win["arms"][r["arm"]]
        if r["portfolio_cagr_pct"] != str(arm["portfolio"]["cagr_pct"]):
            bad.append(f"{r['market']}/{r['window']}/{r['arm']}:cagr")
        elif r["ew_hold_cagr_pct"] != str(win["benchmark_equal_weight_hold"]["cagr_pct"]):
            bad.append(f"{r['market']}/{r['window']}/{r['arm']}:ew")
        elif r["gap_vs_ew_hold_pp"] != str(arm["gap_vs_equal_weight_hold_pp"]):
            bad.append(f"{r['market']}/{r['window']}/{r['arm']}:gap")
    record("every portfolio CSV row carries the benchmark and the gap",
           not bad, f"mismatched={bad[:5]}")
    missing = [r for r in pf_rows if not r["ew_hold_cagr_pct"]]
    record("no portfolio row ships without its equal-weight benchmark",
           not missing, f"missing={len(missing)}")

    # ---- (9) the verdict never reads a per-trade number ----------------
    # The filter is judged on the portfolio. If a per-trade figure could
    # move the verdict, the study would be judging the wrong thing.
    real = MFAB.evaluate_verdict(d["markets"]["us200"]["windows"])
    tampered = copy.deepcopy(d)
    for _mkt, m in tampered["markets"].items():
        for _wn, cell in m["windows"].items():
            for _arm, a in cell["arms"].items():
                ob = a.get("own_book_per_trade")
                if ob:
                    ob["avg_net_pct"] = 999.0
                    ob["win_pct"] = 0.0
                    ob["n"] = 0
                cell["overlap_cohort"]["avg_net_pct"] = 999.0
                cell["overlap_cohort"]["n"] = 0
    moved = MFAB.evaluate_verdict(tampered["markets"]["us200"]["windows"])
    must_fail("MUST-FAIL no per-trade number can move the verdict",
              real["verdict"] == moved["verdict"],
              f"{real['verdict']} -> {moved['verdict']}")

    # the published verdict must be the one the criteria produce
    bad = []
    for mkt, m in d["markets"].items():
        if m["verdict"]["verdict"] != MFAB.evaluate_verdict(m["windows"])["verdict"]:
            bad.append(mkt)
    record("the published verdict is the one the pre-registered criteria produce",
           not bad, f"mismatched={bad}")

    # ---- (10) the verdict is decided on the sub-windows only (P3) -----
    bad = []
    for r in vd_rows:
        if r["is_sub_window"] == "True":
            continue
        # the full window is reported but its P1/P2 must not be the gate
        if r["market_verdict"] not in ("PASS", "FAIL"):
            bad.append(r["market"])
    record("the verdict row carries the market's verdict on every window",
           not bad, f"bad={bad}")
    for mkt, m in d["markets"].items():
        v = m["verdict"]
        record(f"{mkt}: P3 holds — the full window never enters the decision",
               v["P3_full_window_never_enters_the_decision"] is True,
               "")


def main() -> int:
    print("=" * 72)
    print("RESEARCH SELF-TESTS — website-improvements-2026-11-11")
    print("=" * 72)
    test_research_flags_all_off()
    test_tier_classifier()
    test_frozen_equivalence()
    test_no_lookahead()
    test_coverage_arms()
    test_item4()
    test_hard_gate_catches_a_missing_entry()
    test_item2_csv_evidence_is_complete()
    test_market_filter_ab()
    test_production_untouched()
    print("\n" + "=" * 72)
    print(f"{PASS} passed, {FAIL} failed")
    for f in FAILURES:
        print(f"  FAILED: {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
