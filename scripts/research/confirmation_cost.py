#!/usr/bin/env python3
"""Item 2 — the confirmation-period cost, measured with the overnight-gap
distribution. RESEARCH ONLY.

THE QUESTION
    The site prints, on /methodology §4.5, that requiring a close-hold above
    S1 lifts the per-trade average from +0.788% to +1.772%. What it does not
    print is what the wait costs. A rule that only knows a signal was valid
    after the close cannot act at the close: the next executable price is the
    next session's open, and the overnight gap is what you eat.

    The spec's wording (荷马史诗, item 377831217111760896): print the
    false-signal filter rate AND the delayed-execution cost distribution
    TOGETHER. Either one alone is self-flattery.

WHY THE GAP DISTRIBUTION AND NOT ATR
    ATR is an average-scale measure built from ranges. Overnight gaps are
    fat-tailed: the average gap is not the gap you have to survive. So the
    distribution is reported with its TAIL (p90, p99, and the share of gaps
    exceeding 3 x ATR) and the ATR-based estimate is printed beside it so the
    understatement is visible rather than asserted.

THE PLACEBO
    The same gap distribution computed on SHUFFLED signal days must show no
    systematic cost. If the real signal days carry a gap the shuffled days do
    not, the gap is a property of the signal, not of the calendar. If the
    placebo also shows a cost, the "cost" is just market drift and the real
    number means nothing.

WHAT THIS DOES NOT DO
    It does not edit /methodology. It produces the numbers and a DRAFT of the
    text that would go there, for Kenneth to approve the words and the
    numbers. Nothing is deployed.
"""
from __future__ import annotations

import copy
import datetime
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "research"))
import executability as E  # noqa: E402
from bt_clean import load as load_clean  # noqa: E402

SEED = 20261111
PLACEBO_TRIALS = 300

MARKETS = ("us200", "jp200")

# The tracked artifact this module writes. It is the machine-readable half of
# Item 2: the CSV next to it (item2_gap_distribution.csv) carries the counts
# but DROPS the rate columns, because its writer takes the column list from
# the FIRST row (a "real signal days" row) and ignores the extra keys the
# "filter rate ..." rows carry. The rate is computable and is computed here.
ARTIFACT_DIR = REPO / "research" / "2026-11-11-credibility"
ARTIFACT_PATH = ARTIFACT_DIR / "item2_confirmation_cost.json"

# The one-line statement of the measurement choice. Chinese, because it is
# the line that would go on /methodology next to the filter-benefit numbers,
# and a reader must not be able to mistake the ATR number for the cost.
BASIS_ZH = ("確認期成本用「隔夜跳空分布」量度，唔用 ATR：隔夜跳空係厚尾（fat-tailed）分布，"
            "而 ATR 係平均尺度指標，會系統性低估尾部 —— 你要挨嘅係尾部嗰一下，"
            "唔係平均嗰一下。")

GAP_DEFINITION = ("gap_pct = next_session_open / signal_session_close - 1, on the "
                  "signal session only; the signal list is built from T-1 features "
                  "(prev_close / MA200 / ATR are shifted one session), so no later "
                  "bar can reach the signal. A signal session with no next session "
                  "in the store has no gap and is excluded from the distribution.")

FILTER_RATE_DEFINITION = ("false_signal_filter_rate_pct = (touch_only_n - "
                           "close_hold_n) / touch_only_n * 100 — the share of "
                           "signals the close-hold rule throws away as false "
                           "signals, read from the frozen A/B run so it cannot "
                           "drift from the number the site quotes.")

PLACEBO_DEFINITION = ("the same size-matched draw from the SAME symbol's "
                      "candidate pool (sessions that passed the screen but did "
                      "not become a signal), so only the bar-to-signal PAIRING "
                      "changes and the ATR filter is held constant.")

# The statistics the placebo is compared on, field by field.
COMPARE_FIELDS = ("median_gap_pct", "mean_gap_pct", "median_abs_gap_pct",
                  "p90_abs_gap_pct", "p99_abs_gap_pct", "share_gap_gt_3atr",
                  "share_gap_gt_1atr")


def gap_samples(mkt: str, trades: list[dict]) -> list[dict]:
    """For every booked trade, the overnight gap from the signal session's
    close to the next session's open, plus the ATR that says how big a move
    the market normally takes on this name.

    A trade whose next session does not exist in the store (the last session
    of the series) has NO gap and is excluded from the distribution — the
    sample count says so.
    """
    out: list[dict] = []
    cache: dict[str, tuple] = {}
    for t in trades:
        sym = t["sym"]
        if sym not in cache:
            df = load_clean(E.BARS / f"{sym}.json")
            if df is None:
                cache[sym] = None
            else:
                cache[sym] = (df.index, df["open"].to_numpy(float),
                              df["close"].to_numpy(float))
        c = cache[sym]
        if c is None:
            continue
        idx, opens, closes = c
        d = pd.Timestamp(t["date"])
        try:
            i = idx.get_loc(d)
        except KeyError:
            continue
        if i + 1 >= len(idx):
            continue                      # no next session: no gap to measure
        gap = opens[i + 1] / closes[i] - 1.0
        atr = float(t["atr_pct"])
        out.append({
            "mkt": mkt, "sym": sym, "date": t["date"],
            "next_date": idx[i + 1].strftime("%Y-%m-%d"),
            "close": float(closes[i]), "next_open": float(opens[i + 1]),
            "gap_pct": float(gap),
            "atr_pct": atr,
            "gap_in_atr": float(gap / atr) if atr > 0 else float("nan"),
            "tail_3atr": bool(atr > 0 and abs(gap) > 3 * atr),
        })
    return out


def summarise(samples: list[dict]) -> dict:
    """The distribution, with the tail — not the average."""
    if not samples:
        return {"n": 0}
    g = np.array([s["gap_pct"] for s in samples], float)
    ag = np.abs(g)
    atr = np.array([s["atr_pct"] for s in samples], float)
    tail = np.array([s["tail_3atr"] for s in samples], bool)
    finite = ag[np.isfinite(ag)]
    return {
        "n": int(len(g)),
        "median_gap_pct": round(float(np.median(g)) * 100, 4),
        "mean_gap_pct": round(float(np.mean(g)) * 100, 4),
        "p90_abs_gap_pct": round(float(np.percentile(finite, 90)) * 100, 4),
        "p99_abs_gap_pct": round(float(np.percentile(finite, 99)) * 100, 4),
        "max_abs_gap_pct": round(float(np.max(finite)) * 100, 4),
        "median_abs_gap_pct": round(float(np.median(finite)) * 100, 4),
        "mean_atr_pct": round(float(np.mean(atr)) * 100, 4),
        "p90_abs_gap_over_atr": round(float(np.percentile(
            np.abs(g[np.isfinite(g)] / atr[np.isfinite(g)]), 90)), 3),
        "p99_abs_gap_over_atr": round(float(np.percentile(
            np.abs(g[np.isfinite(g)] / atr[np.isfinite(g)]), 99)), 3),
        "share_gap_gt_3atr": round(float(tail.mean()) * 100, 3),
        "share_gap_gt_1atr": round(float((np.abs(g[np.isfinite(g)]) >
                                          atr[np.isfinite(g)]).mean()) * 100, 3),
        "mean_sign": "up" if np.mean(g) > 0 else "down",
    }


def placebo(mkt: str, trades: list[dict], pool: list[dict],
            trials: int = PLACEBO_TRIALS, seed: int = SEED) -> dict:
    """Shuffled signal days: the null.

    The replacement days are drawn from the SAME symbol's candidate pool —
    the sessions that passed the screen but did not become a signal. That
    controls for the ATR filter (the pool is ATR-filtered too, so the tail
    measure is compared like with like) and it is the same construction as
    the P1 control in ab_close_hold.py: only the bar-to-signal PAIRING changes.

    Drawing from the symbol's whole calendar instead would compare a
    low-volatility signal day against whatever high-volatility day the
    calendar happened to contain, which is a mismatch dressed up as a
    placebo.
    """
    by_sym: dict[str, list[str]] = {}
    for t in trades:
        by_sym.setdefault(t["sym"], []).append(t["date"])
    pool_by_sym: dict[str, list[dict]] = {}
    for c in pool:
        pool_by_sym.setdefault(c["sym"], []).append(c)
    if not by_sym or not pool_by_sym:
        return {"trials": 0, "has_power": False,
                "reason": "no trades or no candidate pool to draw from"}

    # the gap and the ATR of every candidate session, per symbol
    ctx: dict[str, list[tuple[str, float, float]]] = {}
    for sym, rows in pool_by_sym.items():
        df = load_clean(E.BARS / f"{sym}.json")
        if df is None:
            continue
        closes = df["close"].to_numpy(float)
        opens = df["open"].to_numpy(float)
        idx = df.index
        items: list[tuple[str, float, float]] = []
        for r in rows:
            d = pd.Timestamp(r["date"])
            try:
                i = idx.get_loc(d)
            except KeyError:
                continue
            if i + 1 >= len(idx):
                continue
            if not closes[i] or closes[i] <= 0:
                continue
            items.append((r["date"], float(opens[i + 1] / closes[i] - 1),
                          float(r["atr_pct"])))
        if items:
            ctx[sym] = items

    rng = np.random.default_rng(seed + sum(ord(c) for c in mkt))
    medians: list[float] = []
    means: list[float] = []
    tails: list[float] = []
    for _ in range(trials):
        gs: list[float] = []
        ts: list[bool] = []
        for sym, dates in by_sym.items():
            items = ctx.get(sym)
            if not items:
                continue
            k = min(len(dates), len(items))
            pick = rng.choice(len(items), size=k, replace=False)
            for p in pick:
                _d, gap, atr = items[p]
                gs.append(gap)
                ts.append(bool(atr > 0 and abs(gap) > 3 * atr))
        if len(gs) < 10:
            continue
        arr = np.array(gs, float)
        medians.append(float(np.median(arr)) * 100)
        means.append(float(np.mean(arr)) * 100)
        tails.append(float(np.mean(ts)) * 100)

    if len(medians) < 2:
        return {"trials": len(medians), "has_power": False,
                "reason": "fewer than 2 usable trials"}
    med = np.array(medians)
    tl = np.array(tails)
    return {
        "trials": len(medians),
        "seed": seed,
        "draw": "size-matched draw from the same symbol's candidate pool",
        "null_median_gap_pct_mean": round(float(med.mean()), 4),
        "null_median_gap_pct_sd": round(float(med.std(ddof=1)), 4),
        "null_mean_gap_pct_mean": round(float(np.array(means).mean()), 4),
        "null_mean_gap_pct_sd": round(float(np.array(means).std(ddof=1)), 4),
        "null_share_gt_3atr_mean": round(float(tl.mean()), 3),
        "null_share_gt_3atr_sd": round(float(tl.std(ddof=1)), 4),
        "has_power": bool(float(med.std(ddof=1)) > 0),
    }


def filter_rate() -> dict:
    """The false-signal filter rate — how many touch-only signals the
    close-hold rule throws away, per market and per window.

    Read from data/ab_close_hold.json (the frozen A/B run), not recomputed, so
    the number cannot drift from the one the site quotes.
    """
    p = REPO / "data" / "ab_close_hold.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        return {"error": f"cannot read {p}: {e}"}
    out: dict = {"source": str(p), "rule_set": d.get("rule_set"), "markets": {}}
    for mkt, arms in (d.get("windows") or {}).items():
        a = arms.get("A_open-hold")
        b = arms.get("B_close-hold")
        if not a or not b:
            continue
        out["markets"][mkt] = {}
        for win in ("train", "test"):
            if win not in a or win not in b:
                continue
            na, nb = a[win]["n"], b[win]["n"]
            out["markets"][mkt][win] = {
                "touch_only_n": na,
                "close_hold_n": nb,
                "rejected_by_filter_n": na - nb,
                "false_signal_filter_rate_pct": round((na - nb) / na * 100, 2) if na else None,
                "touch_only_avg_pct": a[win]["avg%"],
                "close_hold_avg_pct": b[win]["avg%"],
                "lift_pp": round(b[win]["avg%"] - a[win]["avg%"], 3),
            }
    return out


# --------------------------------------------------------------------------
# The artifact: a machine-readable, self-checking record of Item 2.
#
# Nothing below is typed by hand. Every published number is either read from
# an input file or recomputed from the frozen bar store, and verify_artifact()
# re-derives them so a wrong number cannot survive in the file.
# --------------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rerun(mkt: str) -> tuple[list[dict], list[dict]]:
    """(trades, candidates) for one market, from the v2 re-run."""
    trades, cands, _excluded = E.rerun_v2(mkt)
    return trades, cands


def placebo_detail(mkt: str, trades: list[dict], pool: list[dict],
                   trials: int = PLACEBO_TRIALS, seed: int = SEED) -> dict:
    """placebo()'s draw, with the FULL summarise() shape kept.

    placebo() keeps three headline statistics of the null (median, mean, the
    3xATR tail share). The spec asks for the placebo to be reported with the
    same energy as the real distribution, so this keeps EVERY statistic
    summarise() produces, per trial, and averages them across trials.

    The draw is deliberately identical to placebo()'s — same seed, same symbol
    order, same RNG consumption order — so the two can never disagree; the
    self-test asserts the headline null numbers come out identical.

    This is a sibling of placebo(), not a replacement: placebo() itself is
    untouched.
    """
    by_sym: dict[str, list[str]] = {}
    for t in trades:
        by_sym.setdefault(t["sym"], []).append(t["date"])
    pool_by_sym: dict[str, list[dict]] = {}
    for c in pool:
        pool_by_sym.setdefault(c["sym"], []).append(c)
    if not by_sym or not pool_by_sym:
        return {"trials": 0, "has_power": False,
                "reason": "no trades or no candidate pool to draw from"}

    ctx: dict[str, list[tuple[str, float, float]]] = {}
    for sym, rows in pool_by_sym.items():
        df = load_clean(E.BARS / f"{sym}.json")
        if df is None:
            continue
        closes = df["close"].to_numpy(float)
        opens = df["open"].to_numpy(float)
        idx = df.index
        items: list[tuple[str, float, float]] = []
        for r in rows:
            d = pd.Timestamp(r["date"])
            try:
                i = idx.get_loc(d)
            except KeyError:
                continue
            if i + 1 >= len(idx):
                continue
            if not closes[i] or closes[i] <= 0:
                continue
            items.append((r["date"], float(opens[i + 1] / closes[i] - 1),
                          float(r["atr_pct"])))
        if items:
            ctx[sym] = items

    rng = np.random.default_rng(seed + sum(ord(c) for c in mkt))
    per_trial: list[dict] = []
    medians: list[float] = []
    means: list[float] = []
    tails: list[float] = []
    for _ in range(trials):
        gs: list[float] = []
        ts: list[bool] = []
        atrs: list[float] = []
        for sym, dates in by_sym.items():
            items = ctx.get(sym)
            if not items:
                continue
            k = min(len(dates), len(items))
            pick = rng.choice(len(items), size=k, replace=False)
            for p in pick:
                _d, gap, atr = items[p]
                gs.append(gap)
                ts.append(bool(atr > 0 and abs(gap) > 3 * atr))
                atrs.append(atr)
        if len(gs) < 10:
            continue
        arr = np.array(gs, float)
        medians.append(float(np.median(arr)) * 100)
        means.append(float(np.mean(arr)) * 100)
        tails.append(float(np.mean(ts)) * 100)
        per_trial.append(summarise([
            {"gap_pct": g, "atr_pct": a, "tail_3atr": t}
            for g, a, t in zip(gs, atrs, ts)]))

    if len(medians) < 2:
        return {"trials": len(medians), "has_power": False,
                "reason": "fewer than 2 usable trials"}
    med = np.array(medians)
    tl = np.array(tails)
    return {
        "trials": len(medians),
        "seed": seed,
        "draw": "size-matched draw from the same symbol's candidate pool",
        "null_median_gap_pct_mean": round(float(med.mean()), 4),
        "null_median_gap_pct_sd": round(float(med.std(ddof=1)), 4),
        "null_mean_gap_pct_mean": round(float(np.array(means).mean()), 4),
        "null_mean_gap_pct_sd": round(float(np.array(means).std(ddof=1)), 4),
        "null_share_gt_3atr_mean": round(float(tl.mean()), 3),
        "null_share_gt_3atr_sd": round(float(tl.std(ddof=1)), 4),
        "has_power": bool(float(med.std(ddof=1)) > 0),
        "summary": _trial_mean_summary(per_trial),
        "per_trial_median_gap_pct": [round(float(x), 4) for x in medians],
        "per_trial_mean_gap_pct": [round(float(x), 4) for x in means],
        "per_trial_share_gt_3atr": [round(float(x), 4) for x in tails],
    }


def _trial_mean_summary(per_trial: list[dict]) -> dict:
    """The mean, across trials, of every statistic summarise() produces.

    A percentile of a null is not itself a percentile, so what is reported is
    the EXPECTED value of each statistic under the null — the number the real
    distribution is compared against. The per-trial arrays are kept beside it
    so the mean can be recomputed from the raw trials.
    """
    fields = ("n", "median_gap_pct", "mean_gap_pct", "median_abs_gap_pct",
              "p90_abs_gap_pct", "p99_abs_gap_pct", "max_abs_gap_pct",
              "mean_atr_pct", "p90_abs_gap_over_atr", "p99_abs_gap_over_atr",
              "share_gap_gt_3atr", "share_gap_gt_1atr")
    out: dict = {}
    for f in fields:
        vals = [t[f] for t in per_trial if isinstance(t.get(f), (int, float))]
        out[f] = round(float(np.mean(vals)), 4) if vals else None
    signs = [t.get("mean_sign") for t in per_trial if t.get("mean_sign")]
    if signs:
        out["mean_sign"] = max(sorted(set(signs)), key=signs.count)
        out["mean_sign_up_share_pct"] = round(
            float(sum(1 for s in signs if s == "up")) / len(signs) * 100, 2)
    out["n_trials_used"] = len(per_trial)
    return out


def compare_real_vs_placebo(real: dict, placebo_summary: dict) -> dict:
    """The real distribution against the placebo, field by field.

    The hypothesis the placebo tests is that the SIGNAL days carry a gap the
    shuffled days do not. For the tail metric that means real > placebo. The
    comparison is reported as measured: a market where it does NOT hold is
    reported as NOT SUPPORTED, never smoothed over.
    """
    out: dict = {}
    for f in COMPARE_FIELDS:
        r = real.get(f)
        p = placebo_summary.get(f)
        if not isinstance(r, (int, float)) or not isinstance(p, (int, float)):
            continue
        out[f] = {
            "real": r,
            "placebo": p,
            "diff_pp": round(float(r) - float(p), 4),
            "real_gt_placebo": bool(r > p),
            "hypothesis_supported": bool(r > p),
        }
    tail = out.get("share_gap_gt_3atr") or {}
    out["tail_verdict"] = ("SUPPORTED" if tail.get("real_gt_placebo")
                           else "NOT SUPPORTED")
    return out


def _sources(trades_by_mkt: dict, markets) -> list[dict]:
    """Every input that produced the artifact, with its absolute path."""
    out: list[dict] = [
        {"path": str(REPO / "data" / "ab_close_hold.json"),
         "role": "the frozen A/B run — where the false-signal filter rate is read from"},
        {"path": str(REPO / "data" / "bt10y_glitch_mask.json"),
         "role": "the glitch mask the v2 re-run applies"},
        {"path": str(E.BARS),
         "role": "the frozen 10-year daily bar store (one JSON per symbol)"},
        {"path": str(REPO / "scripts" / "research" / "executability.py"),
         "role": "the v2 re-run that produced the trade list and the candidate pool"},
        {"path": str(REPO / "scripts" / "v2engine" / "market_filter.py"),
         "role": "the market-level gate applied to every session"},
        {"path": str(Path(__file__).resolve()),
         "role": "this module — gap sampling, summarising, placebo"},
    ]
    for mkt in markets:
        trades, cands = trades_by_mkt[mkt]
        syms = sorted({r["sym"] for r in trades} | {r["sym"] for r in cands})
        out.append({
            "path": str(E.BARS),
            "role": f"the bar files read for {mkt}",
            "market": mkt,
            "symbols": [str(E.BARS / f"{s}.json") for s in syms],
        })
    return out


def build_artifact(markets=MARKETS, trials: int = PLACEBO_TRIALS,
                   trades_by_mkt: dict | None = None,
                   generated_at: str | None = None) -> dict:
    """The whole Item 2 artifact, as a dict. Nothing is typed by hand."""
    fr = filter_rate()
    if not (fr.get("markets") or {}):
        raise RuntimeError("filter_rate() returned no markets — refusing to write")
    if trades_by_mkt is None:
        trades_by_mkt = {mkt: _rerun(mkt) for mkt in markets}

    out_markets: dict = {}
    for mkt in markets:
        trades, cands = trades_by_mkt[mkt]
        real = summarise(gap_samples(mkt, trades))
        pl = placebo(mkt, trades, cands, trials=trials)
        pld = placebo_detail(mkt, trades, cands, trials=trials)
        pl_summary = pld.get("summary") or {}
        out_markets[mkt] = {
            "gap_distribution": real,
            "placebo": {
                "trials": pl.get("trials"),
                "has_power": pl.get("has_power"),
                "seed": pld.get("seed"),
                "draw": pl.get("draw"),
                "definition": PLACEBO_DEFINITION,
                "summary": pl_summary,
                "null": pl,
                "per_trial_median_gap_pct": pld.get("per_trial_median_gap_pct"),
                "per_trial_mean_gap_pct": pld.get("per_trial_mean_gap_pct"),
                "per_trial_share_gt_3atr": pld.get("per_trial_share_gt_3atr"),
            },
            "real_vs_placebo": compare_real_vs_placebo(real, pl_summary),
            "filter_rate": (fr.get("markets") or {}).get(mkt) or {},
        }

    def _tail_supported(mkt: str) -> bool:
        t = (out_markets[mkt]["real_vs_placebo"] or {}).get("share_gap_gt_3atr") or {}
        return bool(t.get("real_gt_placebo"))

    ab_meta: dict = {}
    try:
        ab_meta = json.loads((REPO / "data" / "ab_close_hold.json")
                             .read_text(encoding="utf-8"))
    except Exception:
        ab_meta = {}

    return {
        "artifact": "item2_confirmation_cost",
        "spec": "docs/website-improvements-2026-11-11.md §Item 2",
        "status": ("RESEARCH ONLY — behind confirmation_cost_flag (default OFF); "
                   "nothing here is deployed and no published number changed"),
        "generated_at": generated_at or _now_iso(),
        "basis": BASIS_ZH,
        "definitions": {
            "gap_distribution": GAP_DEFINITION,
            "filter_rate": FILTER_RATE_DEFINITION,
            "placebo": PLACEBO_DEFINITION,
            "no_look_ahead": ("the gap uses the signal session's own close and the "
                              "NEXT session's open; the signal list is built from "
                              "T-1 features, so no bar later than the signal day "
                              "can reach the signal"),
        },
        "parameters": {
            "placebo_seed": SEED,
            "placebo_trials": trials,
            "rule_set": fr.get("rule_set"),
            "split": ab_meta.get("split"),
            "hold_days": ab_meta.get("hold_days"),
            "bars_dir": str(E.BARS),
        },
        "markets": out_markets,
        "filter_rate": fr,
        "placebo_hypothesis": {
            "statement": ("the real signal days must carry a bigger overnight gap "
                          "than the shuffled days; on the tail metric that means "
                          "real share_gap_gt_3atr > placebo"),
            "supported_in": [m for m in markets if _tail_supported(m)],
            "not_supported_in": [m for m in markets if not _tail_supported(m)],
            "note": ("a market in not_supported_in is a NEGATIVE result: on that "
                     "market the signal days do NOT carry a worse gap than the "
                     "shuffled days. It is reported as measured, not smoothed over."),
        },
        "sources": _sources(trades_by_mkt, markets),
    }


def write_artifact(path: Path = ARTIFACT_PATH, markets=MARKETS,
                   trials: int = PLACEBO_TRIALS,
                   trades_by_mkt: dict | None = None) -> Path:
    """Write the artifact to disk. Returns the path written."""
    payload = build_artifact(markets=markets, trials=trials,
                             trades_by_mkt=trades_by_mkt)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                               sort_keys=True) + "\n", encoding="utf-8")
    return path


def verify_artifact(payload: dict, trades_by_mkt: dict | None = None,
                    check_placebo: bool = False) -> tuple[bool, list[str]]:
    """Check a written artifact against a FRESH recomputation.

    Two things are checked:

      1. every published number is recomputed, not hand-typed — the gap
         distribution in the artifact must equal summarise(gap_samples(...))
         run again over the raw bars;
      2. the filter rate must equal what filter_rate() reads NOW from
         data/ab_close_hold.json.

    Returns (ok, failures). A tampered artifact must come back NOT ok.
    """
    failures: list[str] = []

    fr_now = filter_rate()
    fr_art = payload.get("filter_rate") or {}
    if not (fr_now.get("markets") or {}):
        failures.append("filter_rate() returned no markets")
    for mkt, wins in (fr_now.get("markets") or {}).items():
        for win, cell in wins.items():
            got = ((fr_art.get("markets") or {}).get(mkt) or {}).get(win) or {}
            for k, v in cell.items():
                if got.get(k) != v:
                    failures.append(
                        f"filter_rate mismatch {mkt}/{win}/{k}: "
                        f"artifact={got.get(k)!r} recomputed={v!r}")
            # the per-market copy inside the artifact must equal the same
            # frozen source, so a reader who looks at one block and not the
            # other cannot be shown two different rates.
            per_mkt = (((payload.get("markets") or {}).get(mkt) or {})
                       .get("filter_rate") or {}).get(win) or {}
            for k, v in cell.items():
                if per_mkt.get(k) != v:
                    failures.append(
                        f"per-market filter_rate mismatch {mkt}/{win}/{k}: "
                        f"artifact={per_mkt.get(k)!r} recomputed={v!r}")

    for mkt in (payload.get("markets") or {}):
        if trades_by_mkt and mkt in trades_by_mkt:
            trades = trades_by_mkt[mkt][0]
        else:
            trades = _rerun(mkt)[0]
        fresh = summarise(gap_samples(mkt, trades))
        art = (payload["markets"][mkt] or {}).get("gap_distribution") or {}
        for k, v in fresh.items():
            if art.get(k) != v:
                failures.append(
                    f"gap_distribution mismatch {mkt}/{k}: "
                    f"artifact={art.get(k)!r} recomputed={v!r}")

    if check_placebo:
        for mkt in (payload.get("markets") or {}):
            if trades_by_mkt and mkt in trades_by_mkt:
                trades, cands = trades_by_mkt[mkt]
            else:
                trades, cands = _rerun(mkt)
            fresh = placebo(mkt, trades, cands, trials=PLACEBO_TRIALS)
            art = ((payload["markets"][mkt] or {}).get("placebo") or {}).get("null") or {}
            for k, v in fresh.items():
                if art.get(k) != v:
                    failures.append(
                        f"placebo mismatch {mkt}/{k}: "
                        f"artifact={art.get(k)!r} recomputed={v!r}")

    return (not failures, failures)



def _selftest() -> int:
    """A real entry point for the hard gate.

    The hard gate counts an entry as EXECUTED only if running it did actual
    work. A module that merely imports and exits is not an execution — it is
    a line in a file, which is exactly what the addendum says coverage is
    NOT. So each research module has a --selftest that exercises its own
    logic and returns non-zero when something is wrong.
    """
    raise SystemExit(0 if _selftest_body() else 1)


def _selftest_body() -> bool:
    ok = True
    fr = filter_rate()
    ok &= bool((fr.get("markets") or {}).get("us200"))
    ok &= (fr.get("rule_set") == "B_close-hold")
    # the placebo must have power on a toy population
    import coverage as C
    cal = C.session_calendar("us200")
    ok &= len(cal) > 100

    # ---- ARM 1: the filter rate is present for EVERY market/window and is a
    # number in [0, 100]. A rate that is missing, None or out of range is a
    # failure, not a rounding detail.
    rate_cells = 0
    for mkt, wins in (fr.get("markets") or {}).items():
        for win in ("train", "test"):
            cell = (wins or {}).get(win) or {}
            rate = cell.get("false_signal_filter_rate_pct")
            rate_cells += 1
            ok &= isinstance(rate, (int, float)) and not isinstance(rate, bool)
            ok &= bool(rate is not None and 0 <= float(rate) <= 100)
    ok &= (rate_cells == 4)          # 2 markets x 2 windows
    print(f"  [arm 1] filter rate present for {rate_cells}/4 market-window cells, "
          f"all numeric and in [0, 100]: {ok}")

    # ---- the shared inputs for the artifact arms
    import tempfile
    trades_by_mkt = {mkt: _rerun(mkt) for mkt in MARKETS}

    # ---- ARM 2: the writer produces a file that PARSES, and its gap
    # distribution EQUALS a fresh recomputation from gap_samples/summarise.
    # No number in the artifact is hand-typed: it is compared, field by
    # field, against the same computation run again.
    tmpdir = Path(tempfile.mkdtemp(prefix="cc-selftest-"))
    out = write_artifact(tmpdir / "item2_confirmation_cost.json",
                         trades_by_mkt=trades_by_mkt)
    parsed = json.loads(out.read_text(encoding="utf-8"))
    ok &= (set(parsed.get("markets") or {}) == set(MARKETS))
    for mkt in MARKETS:
        trades = trades_by_mkt[mkt][0]
        fresh = summarise(gap_samples(mkt, trades))
        art = parsed["markets"][mkt]["gap_distribution"]
        ok &= all(art.get(k) == v for k, v in fresh.items())
    print(f"  [arm 2] artifact written to {out.name} parses; gap distribution "
          f"equals a fresh recomputation for {len(MARKETS)} markets: {ok}")

    # ---- ARM 3: the placebo differs from the real distribution in the
    # EXPECTED direction on the tail metric (real > placebo). Reported as
    # measured: a market where the data does not support it is reported as
    # NOT SUPPORTED, not forced.
    directions = {}
    for mkt in MARKETS:
        t = parsed["markets"][mkt]["real_vs_placebo"]["share_gap_gt_3atr"]
        directions[mkt] = bool(t["real_gt_placebo"])
        # the machine-readable verdict must agree with the recomputed compare
        ok &= (t["real_gt_placebo"] == (t["real"] > t["placebo"]))
    ok &= any(directions.values())     # the placebo test must not be vacuous
    for mkt in MARKETS:
        t = parsed["markets"][mkt]["real_vs_placebo"]["share_gap_gt_3atr"]
        print(f"  [arm 3] {mkt}: real >3xATR {t['real']}% vs placebo "
              f"{t['placebo']}% -> "
              f"{'SUPPORTED' if t['real_gt_placebo'] else 'NOT SUPPORTED'}")

    # ---- ARM 4 (MUST FAIL): tamper with the filter rate and the
    # artifact-vs-recomputation check MUST reject it. If this arm passes
    # silently, the check is broken.
    good, _fails = verify_artifact(parsed, trades_by_mkt=trades_by_mkt,
                                   check_placebo=True)
    ok &= good
    tampered = copy.deepcopy(parsed)
    for holder in (tampered["filter_rate"]["markets"]["us200"]["train"],
                   tampered["markets"]["us200"]["filter_rate"]["train"]):
        holder["false_signal_filter_rate_pct"] -= 1
    bad, fails = verify_artifact(tampered, trades_by_mkt=trades_by_mkt)
    ok &= (not bad)                   # the check MUST reject it
    ok &= (len(fails) > 0)
    print(f"  [arm 4] untampered artifact verifies: {good}; tampered artifact "
          f"rejected: {(not bad)} ({len(fails)} mismatch(es) reported)")

    # ---- ARM 5: placebo_detail() must not drift from placebo(). Same seed,
    # same draw, so the headline null numbers have to come out identical.
    for mkt in MARKETS:
        trades, cands = trades_by_mkt[mkt]
        pl = placebo(mkt, trades, cands, trials=PLACEBO_TRIALS)
        pld = placebo_detail(mkt, trades, cands, trials=PLACEBO_TRIALS)
        for k in ("null_median_gap_pct_mean", "null_mean_gap_pct_mean",
                  "null_share_gt_3atr_mean"):
            ok &= abs(float(pl[k]) - float(pld[k])) < 1e-9
    print(f"  [arm 5] placebo_detail() reproduces placebo()'s null numbers "
          f"exactly for {len(MARKETS)} markets: {ok}")

    return bool(ok)


if __name__ == "__main__":
    import argparse
    _ap = argparse.ArgumentParser()
    _ap.add_argument("--selftest", action="store_true")
    _ap.add_argument("--write-artifact", action="store_true",
                     help="write the tracked Item 2 artifact")
    _ap.add_argument("--artifact-path", default=str(ARTIFACT_PATH),
                     help="where the artifact is written")
    _a = _ap.parse_args()
    if _a.write_artifact:
        out = write_artifact(Path(_a.artifact_path))
        payload = json.loads(out.read_text(encoding="utf-8"))
        print("wrote " + str(out))
        for mkt in MARKETS:
            blk = payload["markets"][mkt]
            gd = blk["gap_distribution"]
            pl = blk["placebo"]
            fr_m = blk["filter_rate"]
            rates = " ".join(
                f"{w}={fr_m[w]['false_signal_filter_rate_pct']}%"
                for w in ("train", "test") if w in fr_m)
            print(f"  {mkt}: n={gd['n']} median gap {gd['median_gap_pct']}% | "
                  f"p99 |gap| {gd['p99_abs_gap_pct']}% | "
                  f">3xATR {gd['share_gap_gt_3atr']}% "
                  f"(placebo {pl['summary']['share_gap_gt_3atr']}%, "
                  f"{pl['trials']} trials, power={pl['has_power']}) | "
                  f"filter rate {rates} | "
                  f"{blk['real_vs_placebo']['tail_verdict']}")
        print("  placebo hypothesis: supported in "
              + str(payload["placebo_hypothesis"]["supported_in"])
              + ", NOT supported in "
              + str(payload["placebo_hypothesis"]["not_supported_in"]))
    raise SystemExit(_selftest() if _a.selftest else 0)
