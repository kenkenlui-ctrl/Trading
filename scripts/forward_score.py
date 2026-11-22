#!/usr/bin/env python3
"""forward_score.py — score a PUBLISHED v2 plan on what the market actually did.

2026-11-22. Every number the site has ever published about v2 came from a
backtest over a frozen bar store. This script produces the first number that
is NOT a backtest: it takes a plan the site actually published, looks at the
sessions that have closed since, and says how many of those orders filled,
what they are worth, and whether that is what the historical rate said it
should be.

WHAT IT DOES NOT DO
    It does not invent a rule. The fill semantics come from
    scripts/v2engine/forward.py, which is the SAME module the research
    (scripts/research/label_cohort.py) measures with, so the live number and
    the historical rate are about the same rule. A second implementation
    would make the comparison meaningless.

THE HONEST COMPARISON
    The headline historical fill rate (US 2.53%, JP 2.15%) is an AVERAGE over
    a cohort whose distance mix is not the cohort's. A plan whose limit sits
    more than 5% below the close fills at 0.37% (US) / 0.25% (JP), because
    the price has to travel to reach it. This script therefore reports the
    expectation for THIS cohort's distance mix (from data/label_cohort.json's
    robustness table) next to the observation, and the binomial probability of
    seeing this few fills. A number without that context is a number that
    reads like a failure when it is not one.

Usage:
    python3 scripts/forward_score.py --plan data/forward/plan_2026-11-13.json \
        --out research/2026-11-22-forward-score/plan_2026-11-13.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE / "v2engine"))

import forward  # noqa: E402  (the ONE fill + forward implementation)

# The cohort tables, from the TRACKED research artifacts.
#
# 2026-11-22: the expectation used to be computed from data/label_cohort.json,
# which lives under data/ and is gitignored — so a fresh clone could not
# recompute it, and the published expectation was only reproducible on the
# machine that happened to have run the cohort script. The tracked CSVs carry
# the same two tables, so the number can be re-derived by anyone.
COHORT_SUMMARY_CSV = (REPO / "research" / "2026-11-15-short-side"
                      / "label_cohort_summary.csv")
COHORT_ROBUST_CSV = (REPO / "research" / "2026-11-15-short-side"
                     / "label_cohort_robustness.csv")


def _csv_rows(path: Path) -> list[dict]:
    import csv as _csv
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return list(_csv.DictReader(fh))


def load_cohort_artifact() -> dict:
    """The cohort tables the expectation is computed from."""
    return {"summary": _csv_rows(COHORT_SUMMARY_CSV),
            "robustness": _csv_rows(COHORT_ROBUST_CSV)}


def headline_rates(cohort: dict) -> dict:
    """The cohort's overall historical fill rate, per market.

    Computed from the cohort artifact, never hand-typed: a literal here
    would be a published number nobody re-derives, and it would drift the
    moment the cohort is re-measured.

    Which row IS the cohort's rate? The one whose two label groups
    partition it (triggered_n_plans + not_triggered_n_plans == n_plans).
    The other label rows do not partition it — some plans carry no value
    for that feature — so their fills are not a subset of the cohort's
    fills.
    """
    out = {}
    for r in (cohort.get("summary") or []):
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
        out[r["market"]] = round((tf + nf) / n * 100, 2)
    return out


MARKET_DIR = {"hk200": "hk200", "us200": "us200", "jp200": "jp200"}
# The published surface: the same files the site's own chart draws and the
# same files build_v2_signals.py computed the plan from.
SERIES_DIR = REPO / "public"


def load_series(mkt: str, sym: str) -> list[dict]:
    p = SERIES_DIR / mkt / "ohlc" / f"{sym}_ohlc.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    return rows if isinstance(rows, list) else []


def bucket(dist: float | None) -> str:
    """The distance bucket, named the way data/label_cohort.json names it.

    2026-11-22: the intervals in that table are HALF-OPEN — lo <= dist < hi.
    This used inclusive upper bounds, so a plan sitting exactly on -5.0 or
    -2.0 was counted against the bucket BELOW it, and was therefore
    compared with the wrong historical fill rate. The published 2026-11-13
    cohort has no plan on either boundary, so fixing this changes none of
    its numbers — it stops the next cohort from being silently mis-scored.
    """
    if dist is None:
        return "[-99.0,-5.0)"
    if dist < -5.0:
        return "[-99.0,-5.0)"
    if dist < -2.0:
        return "[-5.0,-2.0)"
    return "[-2.0,0.0)"
def expectation(plan_rows: list[dict], robustness: list[dict]) -> dict:
    """The expected number of fills for THIS cohort's distance mix."""
    hist: dict[str, dict[str, dict]] = {}
    for r in robustness:
        if isinstance(r, dict) and "dist_to_entry_bucket" in r:
            hist.setdefault(r.get("market", ""), {})[r["dist_to_entry_bucket"]] = r
    out: dict = {}
    for mkt in ("us200", "jp200"):
        rows = [r for r in plan_rows if r.get("market") == mkt]
        exp = 0.0
        for r in rows:
            b = bucket(r.get("dist_to_entry_pct"))
            h = hist.get(mkt, {}).get(b)
            if not h:
                continue
            # The label-aware rate when the plan carries the label, the base
            # rate otherwise. The label is a read-only tag: it never changes
            # whether an order fills.
            triggered = bool((r.get("context_labels") or {}).get("too_extended"))
            rate = h.get("triggered_fill_rate_pct") if triggered else h.get("not_triggered_fill_rate_pct")
            if rate is not None:
                exp += float(rate) / 100.0
        out[mkt] = {"n": len(rows), "expected_fills": round(exp, 2)}
    return out


def binomial_p_leq(k: int, n: int, p: float) -> float:
    if n <= 0 or p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    return sum(comb(n, i) * (p ** i) * ((1 - p) ** (n - i)) for i in range(min(k, n) + 1))


def score_plan(plan: dict, plan_path: Path, cohort: dict) -> dict:
    """Score one published plan against the sessions that followed it.

    The caller supplies the plan and the cohort tables, so the producer
    can score a plan in-process instead of shelling out.
    """

    sigs = plan.get("signals") or []
    rows, judged, filled = [], 0, 0
    for s in sigs:
        mkt = s.get("market", "")
        sym = str(s.get("symbol", "")).replace(".", "_")
        bars = load_series(mkt, sym)
        rec = {
            "market": mkt, "symbol": s.get("symbol"),
            "plan_session": s.get("asof"),
            "entry_s1": s.get("entry_s1"), "stop": s.get("stop"),
            "dist_to_entry_pct": s.get("dist_to_entry_pct"),
            "dist_bucket": bucket(s.get("dist_to_entry_pct")),
            "status": "UNJUDGED", "reason": "", "net_pct": None,
            "entry_session": None, "exit_session": None, "exit_reason": None,
        }
        if not bars:
            rec["reason"] = "no published series"
            rows.append(rec)
            continue
        dates = [b.get("date") for b in bars if isinstance(b, dict)]
        after = [d for d in dates if d and d > str(s.get("asof"))]
        if not after:
            rec["reason"] = "no session after the plan session"
            rows.append(rec)
            continue
        entry = after[0]
        rec["entry_session"] = entry
        df = _frame(bars)
        res = forward.fill_and_forward(df, entry, s["entry_s1"], s["stop"], mkt)
        rec["status"] = res["status"]
        rec["reason"] = res.get("reason", "")
        rec["net_pct"] = res.get("net_pct")
        rec["exit_session"] = res.get("exit_session")
        rec["exit_reason"] = res.get("exit_reason")
        if res["status"] != "UNJUDGED":
            judged += 1
        if res["status"] in (forward.STATUS_FILLED, forward.STATUS_OPEN):
            filled += 1
            # The direction of the trade so far: where the price went after
            # the entry, and whether the published stop was touched. The T+10
            # exit is not in the data yet, so this is a partial answer and
            # says so (the status is OPEN).
            after = [b for b in bars
                     if isinstance(b, dict) and b.get("date") and b["date"] > entry]
            if after:
                s1 = float(s["entry_s1"])
                stop = float(s["stop"])
                hi = max(float(b["high"]) for b in after)
                lo = min(float(b["low"]) for b in after)
                last = after[-1]
                rec.update({
                    "sessions_after_entry": len(after),
                    "last_bar": last["date"],
                    "close_at_last": float(last["close"]),
                    "mfe_pct": round((hi / s1 - 1) * 100, 2),
                    "mae_pct": round((lo / s1 - 1) * 100, 2),
                    "so_far_pct": round((float(last["close"]) / s1 - 1) * 100, 2),
                    "stop_hit": bool(lo <= stop),
                    "up_at_last": bool(float(last["close"]) >= s1),
                })
        rows.append(rec)

    exp = expectation(sigs, cohort.get("robustness") or [])
    total_exp = sum(v["expected_fills"] for v in exp.values())
    n = len(sigs)
    p = (total_exp / n) if n else 0.0
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "plan_file": (str(plan_path.relative_to(REPO))
                      if plan_path.is_relative_to(REPO) else str(plan_path)),
        "plan_session": (sigs[0].get("asof") if sigs else "") or plan.get("generated_for", ""),
        "entry_session": (sorted({r["entry_session"] for r in rows
                                  if r.get("entry_session")}) or [""])[0],
        "n_plans": n, "n_judged": judged, "n_filled": filled,
        "fill_rate_pct": round(filled / n * 100, 2) if n else 0.0,
        "expected_fills_for_this_cohort": round(total_exp, 2),
        "binomial_p_observed_or_fewer": round(binomial_p_leq(filled, n, p), 3),
        "by_market": exp,
        "headline_historical_rate_pct": headline_rates(cohort),
        "direction_of_the_filled": [
            {k: r[k] for k in ("market", "symbol", "entry_s1", "entry_session",
                               "last_bar", "close_at_last", "so_far_pct",
                               "mfe_pct", "mae_pct", "stop_hit", "up_at_last",
                               "status")
             if k in r}
            for r in rows if r.get("status") in ("FILLED", "OPEN")],
        "direction_summary": {
            "n_filled": filled,
            "n_up_at_last_bar": sum(1 for r in rows if r.get("up_at_last") is True),
            "n_stop_hit": sum(1 for r in rows if r.get("stop_hit") is True),
            "note": ("The T+10 exit is not in the data yet, so the direction is "
                     "a partial answer on the sessions that have closed since "
                     "the entry. The status is OPEN, not a closed result."),
        },
        "method": {
            "fill": "O > S1 AND L <= S1 AND C >= S1 on the entry session",
            "entry": "S1 as published", "stop": "S1 * (1 - 3 * ATR%)",
            "exit": "the close of the 10th session after the entry session, or the stop",
            "source": "scripts/v2engine/forward.py (the same module the research uses)",
        },
        "rows": rows,
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="the published plan JSON")
    ap.add_argument("--out", help="where to write the score")
    ap.add_argument("--cohort", default=None,
                    help="a label_cohort.json to use instead of the "
                         "tracked research CSVs")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    plan_path = Path(a.plan).resolve()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    sigs = plan.get("signals") or []
    if a.cohort:
        cohort = json.loads(Path(a.cohort).read_text(encoding="utf-8"))
    else:
        cohort = load_cohort_artifact()

    out = score_plan(plan, plan_path, cohort)
    if a.out and not a.dry_run:
        p_out = Path(a.out)
        p_out.parent.mkdir(parents=True, exist_ok=True)
        p_out.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  score -> {p_out}")
    print(f"plans={out['n_plans']} judged={out['n_judged']} "
          f"filled={out['n_filled']} "
          f"rate={out['fill_rate_pct']}% "
          f"expected={out['expected_fills_for_this_cohort']} "
          f"P(X<={out['n_filled']})={out['binomial_p_observed_or_fewer']}")
    return 0


def _frame(bars: list[dict]):
    import pandas as pd
    df = pd.DataFrame(bars)[["date", "open", "high", "low", "close", "volume"]].copy()
    df["date"] = df["date"].astype(str)
    return df.set_index("date").sort_index()


if __name__ == "__main__":
    sys.exit(main())
