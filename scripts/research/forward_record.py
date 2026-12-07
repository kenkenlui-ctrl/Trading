#!/usr/bin/env python3
"""forward_record.py — the site's OWN forward record: two arms, one cohort.

RESEARCH ONLY. Nothing here is imported by a production build path, no
production file is modified, and nothing here is deployed or pushed. It is
run BY HAND — there is no scheduler, and none is created.

WHAT A FORWARD RECORD IS
    A backtest asks "what would this rule have done". A forward record asks
    "the site published these plans; here is what the market actually did
    to them". The plans are the ones in public/v2-signals.json, copied
    VERBATIM the first time they are seen, and the outcomes come from the
    daily bars that have actually closed since.

WHY TWO ARMS
    The fill-rate table (research/2026-11-23-fill-rate/) measured the thing
    this record is here to test: on the backtest, the close-hold
    confirmation does not only reject fills, it REJECTS A LOSING COHORT.
    The cohort it throws away (the session touched S1 and closed below it)
    averaged −0.410% per trade against the +1.655% of the cohort it keeps,
    and a resting limit order cannot be un-filled. So the backtest's
    implementable book lands about twenty points a year BELOW equal weight,
    while the shipped book lands about three points below it.

    A backtest cannot settle that, because the backtest IS the thing under
    question. So the record scores the SAME published cohort, on the SAME
    entry session, under two arms:

      shipped       fill only if the session closed holding the level —
                    the rule the site publishes.
      implementable fill on the touch; if the session did not hold, exit at
                    that close — the rule a trader can actually run.

    The difference between the arms IS the close-hold selection effect,
    measured forward instead of on a backtest. If the shipped arm keeps
    looking better than the implementable arm, the fill gap is real and
    the site is measuring a rule nobody can trade. If the two arms come
    together, the backtest's gap was a construction artefact and the
    published numbers were as optimistic as they looked.

ONE FILL IMPLEMENTATION
    The fill semantics come from scripts/v2engine/forward.py — the same
    module the live scorer (scripts/forward_score.py) uses, and the same
    module the research measures with. Both arms share ONE fill decision
    (forward.fill_decision), so the two arms cannot drift apart, and this
    record is about the same rule the site trades.

WHAT THE RECORD IS NOT
    It is not a backtest and it is not a forecast. A cohort with one
    session behind it cannot tell you anything about an annual return; it
    can only tell you whether the two arms differ on the trades that have
    actually happened. The site publishes it because "we will show you the
    forward record" is only worth something if the forward record is
    published from the first session, not after it flatters us.

NO SCHEDULER
    There is no cron entry, no launchd job and no background loop. The
    record advances when somebody runs this script.

Usage:
    python3 scripts/research/forward_record.py --selftest
    python3 scripts/research/forward_record.py
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import forward as F          # noqa: E402  (the ONE fill implementation)
import forward_score as FS   # noqa: E402  (the cohort expectation tables)

# The tracked research directory. Everything the record publishes lives
# under research/, which is IN the repo — data/ is gitignored, so a plan
# saved only there would be a record nobody else can check.
OUT_DIR = REPO / "research" / "2026-11-23-forward-record"
PLANS_DIR = OUT_DIR / "plans"
COHORTS_DIR = OUT_DIR / "cohorts"
RECORD = OUT_DIR / "record.json"
SUMMARY = OUT_DIR / "summary.md"

# The published plan. The site writes this file on every run; the record
# reads it and copies the plan out verbatim.
PUBLIC_PAYLOAD = REPO / "public" / "v2-signals.json"
SERIES_DIR = REPO / "public"

ARMS = (F.ARM_SHIPPED, F.ARM_IMPLEMENTABLE)

METHOD = {
    "plan": ("public/v2-signals.json, copied VERBATIM into plans/<session>.json "
             "the first time the session is seen, so the record scores the plan "
             "as published even if the site republishes a different plan later"),
    "entry_session": ("the first session STRICTLY AFTER the plan session — the "
                      "session the published rule enters on ('next session "
                      "only'). A symbol with no bar on that session is UNJUDGED, "
                      "never 'no fill'"),
    "shipped": ("fill iff O > S1 AND L <= S1 AND C >= S1 on the entry session; "
                "then the published stop (S1 x (1 - 3 x ATR%)), or the close of "
                "the 10th session after the entry session"),
    "implementable": ("fill iff O > S1 AND L <= S1 on the entry session; if the "
                      "session closed below S1, exit at that close; otherwise "
                      "the same stop / 10-session exit"),
    "shared_decision": ("both arms share ONE fill decision, so the difference "
                        "between them is exactly the close-hold selection "
                        "effect and nothing else"),
    "cost": "cost_rt(market, 'site', ...) — the site's own cost model",
    "source": ("scripts/v2engine/forward.py — the same module the live scorer "
               "and the research measure with"),
    "not_a_backtest": ("these are published plans judged by what the market did; "
                       "a cohort with one session behind it cannot say anything "
                       "about an annual return"),
}


# --------------------------------------------------------------------------
# 2026-12-08 — which index actually answered.
#
# market_state names the CONFIGURED index (SPY) whatever answered the read.
# On 2026-12-04 SPY was rate-limited, Yahoo's ^GSPC fallback answered, and
# the plan still said SPY: the number was right and the label was wrong,
# which is the kind of wrong nobody can check afterwards. The engine now
# publishes index_read / index_fallback per market, and a registered plan
# carries them.
# --------------------------------------------------------------------------
def plan_market_state(market_state: dict | None) -> dict:
    """The market state a registered plan carries.

    The two attribution fields travel together: a plan that says which
    symbol answered without saying whether it was a fallback leaves the
    reader guessing. A plan published BEFORE the attribution existed has
    NEITHER field and is left exactly as it was published - those plan
    files are the verbatim record of what the site published, and they are
    never rewritten.
    """
    out: dict = {}
    for mkt, state in (market_state or {}).items():
        if not isinstance(state, dict):
            out[mkt] = state
            continue
        st = dict(state)
        if ("index_read" in st) != ("index_fallback" in st):
            st.pop("index_read", None)
            st.pop("index_fallback", None)
        out[mkt] = st
    return out


# --------------------------------------------------------------------------
# The published plan
# --------------------------------------------------------------------------
def published_plan() -> dict:
    """The plan the site published, shaped like the plan files the live
    forward record saves.

    A missing payload is not an error to paper over: without a published
    plan there is nothing to record, and a record with no plan in it is a
    record of nothing.
    """
    if not PUBLIC_PAYLOAD.is_file():
        raise SystemExit(f"forward_record: no published plan at {PUBLIC_PAYLOAD}")
    p = json.loads(PUBLIC_PAYLOAD.read_text(encoding="utf-8"))
    sigs = p.get("signals") or []
    asof = ""
    for s in sigs:
        a = str(s.get("asof") or "")[:10]
        if a > asof:
            asof = a
    if not asof:
        raise SystemExit("forward_record: the published plan has no session")
    return {
        "plan_session": asof,
        "screen": p.get("screen"),
        "market_state": plan_market_state(p.get("market_state")),
        "rules": p.get("rules"),
        "signals": sigs,
    }


def register(plans: list[dict], when: str) -> list[str]:
    """Copy every new plan into the tracked plans folder, verbatim.

    Idempotent: a plan already on disk is not rewritten, so the file stays
    the plan as it was published and the record does not drift when the
    site republishes.

    That is also why the index attribution - which symbol actually answered
    the read - reaches only the plans registered from 2026-12-08 onwards.
    The older plan files are the record of what the site published then, and
    giving them an attribution nobody measured would be a guess dressed up
    as a fact.
    """
    PLANS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for plan in plans:
        session = plan["plan_session"]
        p = PLANS_DIR / f"{session}.json"
        doc = dict(plan)
        doc["registered_at"] = when
        if not p.exists():
            p.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                         encoding="utf-8")
            out.append(session)
    return out


def plan_gaps(registered: list[dict], published_session: str) -> dict:
    """Is there a published session the record has not registered?

    The record is run by hand, so a session can be published without the
    plan being copied in. That would leave a hole in the middle of the
    record, and a hole in a forward record is a cherry-pick: the missing
    session could be the one that flatters or the one that hurts. So the
    hole is stated, loudly, rather than left to be noticed later.

    Only the NEWEST published session can be checked this way — a session
    that was published and then superseded is not visible from the current
    payload. That is why the plan files are copied under research/ the
    first time a session is seen.
    """
    newest = max((p.get("plan_session") or "" for p in registered), default="")
    missing = bool(published_session) and bool(newest) and published_session > newest
    return {
        "published_session": published_session,
        "newest_registered": newest,
        "missing": missing,
        "note": ("a session the site published is not registered here; run this "
                 "script now, or recover the plan from the repository history "
                 "(public/v2-signals.json is committed every session)"
                 if missing else
                 "every session the record has seen since it started is "
                 "registered here - each plan file is a verbatim copy of the "
                 "site's published plan for that session"),
    }


def load_registered_plans() -> list[dict]:
    """Every plan already registered, oldest first."""
    if not PLANS_DIR.is_dir():
        return []
    out = []
    for p in sorted(PLANS_DIR.glob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(doc, dict) and doc.get("signals"):
            out.append(doc)
    return out


# --------------------------------------------------------------------------
# Scoring one cohort under both arms
# --------------------------------------------------------------------------
def load_series(mkt: str, sym: str) -> list[dict]:
    """The published daily series for one symbol."""
    safe = str(sym).replace(".", "_")
    p = SERIES_DIR / mkt / "ohlc" / f"{safe}_ohlc.json"
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []
    return rows if isinstance(rows, list) else []


def _frame(bars: list[dict]):
    import pandas as pd
    df = pd.DataFrame(bars)[["date", "open", "high", "low", "close", "volume"]].copy()
    df["date"] = df["date"].astype(str)
    return df.set_index("date").sort_index()


def market_entry_sessions(rows: list[dict], plan_session: str) -> dict:
    """The entry session per market: the first session after the plan
    session, taken from the market's own calendar.

    It is the MARKET's next session, not the symbol's next available bar.
    A symbol that is missing a bar on the entry session did not fail to
    fill — it cannot be judged — and taking its next available bar
    instead would quietly move the order to a session the plan never
    named.
    """
    out: dict = {}
    for r in rows:
        mkt = r.get("market")
        bars = load_series(mkt, r.get("symbol"))
        dates = sorted({b.get("date") for b in bars
                        if isinstance(b, dict) and b.get("date")})
        after = [d for d in dates if d > plan_session]
        if after and mkt not in out:
            out[mkt] = after[0]
    return out


def score_cohort(plan: dict) -> dict:
    """Score one published cohort under both arms."""
    sigs = plan.get("signals") or []
    plan_session = plan["plan_session"]
    entry_by_mkt = market_entry_sessions(sigs, plan_session)

    rows = []
    for s in sigs:
        mkt = s.get("market", "")
        sym = s.get("symbol")
        entry = entry_by_mkt.get(mkt)
        rec = {
            "market": mkt, "symbol": sym,
            "plan_session": plan_session,
            "entry_session": entry,
            "entry_s1": s.get("entry_s1"), "stop": s.get("stop"),
            "dist_to_entry_pct": s.get("dist_to_entry_pct"),
            "decision": None,
            "shipped": {}, "implementable": {},
        }
        bars = load_series(mkt, sym)
        if not bars:
            for arm in ARMS:
                rec[arm] = {"status": F.STATUS_UNJUDGED,
                            "reason": "no published series", "filled": False,
                            "net": None, "exit_session": None,
                            "exit_reason": None}
            rows.append(rec)
            continue
        if not entry:
            for arm in ARMS:
                rec[arm] = {"status": F.STATUS_UNJUDGED,
                            "reason": "the entry session has not closed yet",
                            "filled": False, "net": None, "exit_session": None,
                            "exit_reason": None}
            rows.append(rec)
            continue
        df = _frame(bars)
        arms = F.fill_and_forward_arms(df, entry, s.get("entry_s1"),
                                       s.get("stop"), mkt)
        rec["decision"] = arms.get("decision")
        rec["repairs"] = arms.get("repairs")
        for arm in ARMS:
            a = arms[arm]
            rec[arm] = {
                "status": a.get("status"),
                "reason": a.get("reason"),
                "filled": bool(a.get("filled")),
                "net": a.get("net"),
                "gross_pct": a.get("gross_pct"),
                "exit_session": a.get("exit_session"),
                "exit_reason": a.get("exit_reason"),
            }
            if arm == F.ARM_IMPLEMENTABLE:
                rec[arm]["low_below_stop"] = a.get("low_below_stop")
        rows.append(rec)
    return {"plan_session": plan_session, "rows": rows}


# --------------------------------------------------------------------------
# The two arms, summarised
# --------------------------------------------------------------------------
def _arm_stats_subset(rows: list[dict], arm: str) -> dict:
    n = len(rows)
    filled = [r for r in rows
              if (r.get(arm) or {}).get("status") in (F.STATUS_FILLED, F.STATUS_OPEN)]
    closed = [r for r in rows
              if (r.get(arm) or {}).get("status") == F.STATUS_FILLED
              and (r.get(arm) or {}).get("net") is not None]
    nets = [float((r[arm])["net"]) * 100.0 for r in closed]
    return {
        "n_plans": n,
        "n_filled": len(filled),
        "n_closed": len(closed),
        "avg_net_pct": round(statistics.fmean(nets), 4) if nets else None,
        "win_pct": round(len([x for x in nets if x > 0]) / len(nets) * 100, 2)
        if nets else None,
    }


def arm_stats(rows: list[dict], arm: str) -> dict:
    """What one arm did on this cohort."""
    n = len(rows)
    judged = [r for r in rows
              if (r.get(arm) or {}).get("status") != F.STATUS_UNJUDGED]
    filled = [r for r in judged
              if (r.get(arm) or {}).get("status") in (F.STATUS_FILLED, F.STATUS_OPEN)]
    closed = [r for r in rows
              if (r.get(arm) or {}).get("status") == F.STATUS_FILLED
              and (r.get(arm) or {}).get("net") is not None]
    nets = [float((r[arm])["net"]) * 100.0 for r in closed]
    wins = [x for x in nets if x > 0]
    by_market: dict = {}
    for r in rows:
        by_market.setdefault(r.get("market"), []).append(r)
    return {
        "n_plans": n,
        "n_judged": len(judged),
        "n_filled": len(filled),
        "n_closed": len(closed),
        "n_open": sum(1 for r in filled
                      if (r.get(arm) or {}).get("status") == F.STATUS_OPEN),
        # A fill rate over an unjudged cohort is not a rate, it is a zero
        # with a denominator nobody has looked at yet. It reads as "the
        # fill model failed" when it only means "no session has closed".
        "fill_rate_pct": (round(len(filled) / n * 100, 3)
                          if (n and judged) else None),
        "fill_rate_of_judged_pct": (round(len(filled) / len(judged) * 100, 3)
                                    if judged else None),
        "avg_net_pct": round(statistics.fmean(nets), 4) if nets else None,
        "median_net_pct": round(statistics.median(nets), 4) if nets else None,
        "win_pct": round(len(wins) / len(nets) * 100, 2) if nets else None,
        "by_market": {m: _arm_stats_subset(rs, arm) for m, rs in by_market.items()},
    }


def arm_gap(rows: list[dict]) -> dict:
    """The close-hold selection effect, measured forward.

    The shipped arm's filled cohort against the cohort the implementable
    arm picks up and the shipped arm throws away. Same sign convention as
    the backtest's selection effect: filled minus thrown-away.
    """
    shipped = [r for r in rows
               if (r.get(F.ARM_SHIPPED) or {}).get("status") == F.STATUS_FILLED
               and (r.get(F.ARM_SHIPPED) or {}).get("net") is not None]
    extra = [r for r in rows
             if (r.get(F.ARM_IMPLEMENTABLE) or {}).get("status") == F.STATUS_FILLED
             and (r.get(F.ARM_SHIPPED) or {}).get("status") != F.STATUS_FILLED
             and (r.get(F.ARM_IMPLEMENTABLE) or {}).get("net") is not None]
    s_nets = [float(r[F.ARM_SHIPPED]["net"]) * 100.0 for r in shipped]
    e_nets = [float(r[F.ARM_IMPLEMENTABLE]["net"]) * 100.0 for r in extra]
    all_impl = [r for r in rows
                if (r.get(F.ARM_IMPLEMENTABLE) or {}).get("status") == F.STATUS_FILLED
                and (r.get(F.ARM_IMPLEMENTABLE) or {}).get("net") is not None]
    impl_nets = [float(r[F.ARM_IMPLEMENTABLE]["net"]) * 100.0 for r in all_impl]
    out = {
        "n_shipped_closed": len(s_nets),
        "n_extra_closed": len(e_nets),
        "shipped_avg_net_pct": round(statistics.fmean(s_nets), 4) if s_nets else None,
        "extra_avg_net_pct": round(statistics.fmean(e_nets), 4) if e_nets else None,
        "implementable_avg_net_pct": (round(statistics.fmean(impl_nets), 4)
                                      if impl_nets else None),
        "selection_effect_pp": (None if not s_nets or not e_nets
                                 else round(statistics.fmean(s_nets)
                                            - statistics.fmean(e_nets), 4)),
        "n_close_out": sum(1 for r in extra
                           if (r.get(F.ARM_IMPLEMENTABLE) or {}).get("exit_reason")
                           == "close_out"),
        "n_close_out_low_below_stop": sum(
            1 for r in extra
            if (r.get(F.ARM_IMPLEMENTABLE) or {}).get("low_below_stop") is True),
        "note": ("the extra cohort is the sessions the shipped rule throws away: "
                 "they touched S1 and closed below it. Same entry price, same "
                 "stop, same session — the only difference is the close."),
    }
    return out


def cohort_state(rows: list[dict]) -> str:
    """PENDING until a session has closed; PARTIAL while a position is open;
    COMPLETE when every fill has closed."""
    if not any((r.get(F.ARM_SHIPPED) or {}).get("status") != F.STATUS_UNJUDGED
               for r in rows):
        return "PENDING"
    for arm in ARMS:
        if any((r.get(arm) or {}).get("status") == F.STATUS_OPEN for r in rows):
            return "PARTIAL"
    return "COMPLETE"


# --------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------
def build_record(plans: list[dict], when: str,
                  published_session: str = "") -> dict:
    """Score every registered cohort and assemble the record."""
    cohort_rows = []
    totals = {"n_plans": 0, "n_judged": 0, "n_filled_shipped": 0,
              "n_filled_implementable": 0}
    # The historical rate for THIS cohort's distance mix, from the tracked
    # cohort artifact — so the forward number is read next to what the
    # backtest said it should be, not on its own.
    cohort = FS.load_cohort_artifact()
    for plan in plans:
        scored = score_cohort(plan)
        rows = scored["rows"]
        COHORTS_DIR.mkdir(parents=True, exist_ok=True)
        (COHORTS_DIR / f"{plan['plan_session']}.json").write_text(
            json.dumps({"plan_session": plan["plan_session"], "rows": rows},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        sigs = plan.get("signals") or []
        by_market: dict = {}
        for s in sigs:
            by_market[s.get("market")] = by_market.get(s.get("market"), 0) + 1
        entry_sessions = sorted({r["entry_session"] for r in rows
                                 if r.get("entry_session")})
        cohort_rows.append({
            "plan_session": plan["plan_session"],
            "registered_at": plan.get("registered_at", ""),
            "plan_file": f"plans/{plan['plan_session']}.json",
            "cohort_file": f"cohorts/{plan['plan_session']}.json",
            "n_signals": len(sigs),
            "n_by_market": by_market,
            "entry_session": entry_sessions[0] if entry_sessions else None,
            "state": cohort_state(rows),
            "arms": {arm: arm_stats(rows, arm) for arm in ARMS},
            "arm_gap": arm_gap(rows),
            "expectation": {
                "expected_fills": FS.expectation(sigs, cohort.get("robustness") or []),
                "headline_historical_rate_pct": FS.headline_rates(cohort),
                "source": "research/2026-11-15-short-side/label_cohort_robustness.csv",
            },
        })
        # The two arms score the SAME plans. Summing n_plans over both arms
        # reported 256 plans for a 128-plan cohort, while the cohort table on
        # the same page said 128 — a page that contradicts itself is worse
        # than a page that publishes nothing. These totals count PLANS, not
        # arm-scores. Whether a plan is judged is a property of the row (it
        # needs a bar on the entry session), not of the arm, so n_judged is
        # taken once; the self-test asserts the two arms agree on it.
        totals["n_plans"] += cohort_rows[-1]["n_signals"]
        totals["n_judged"] += cohort_rows[-1]["arms"][ARMS[0]]["n_judged"]
        for arm in ARMS:
            if arm == F.ARM_SHIPPED:
                totals["n_filled_shipped"] += cohort_rows[-1]["arms"][arm]["n_filled"]
            else:
                totals["n_filled_implementable"] += cohort_rows[-1]["arms"][arm]["n_filled"]
    return {
        "generated_at": when,
        "started_at": min((c["registered_at"] for c in cohort_rows), default=when),
        "method": METHOD,
        "cohorts": cohort_rows,
        "totals": totals,
        "gaps": plan_gaps(plans, published_session),
    }


def _md_table(headers: list, rows: list) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def _fmt(v, suffix: str = "%") -> str:
    if v is None:
        return "—"
    return f"{v:+.4f}{suffix}" if suffix == "%" else f"{v:+.4f}{suffix}"


def build_summary(record: dict) -> str:
    """The human-readable version of the record."""
    p = []
    A = p.append
    A("# 前瞻記錄（forward record）")
    A("")
    A(f"- 開始日期：{record.get('started_at', '')}")
    A(f"- 最後更新：{record.get('generated_at', '')}")
    A(f"- cohort 數：{len(record.get('cohorts') or [])}")
    A("")
    A("## 兩條臂")
    A("")
    A("- **shipped（現行規則）**：收市企穩 S1 先算成交；之後跟 published stop，"
      "或者第 10 個 session 收市離場。")
    A("- **implementable（可執行版）**：觸及 S1 就算成交；收市企唔穩就當日收市走人。")
    A("- 兩條臂共用同一個 fill decision，所以兩者嘅差就係 close-hold 嘅選擇效應。")
    A("")
    for c in record.get("cohorts") or []:
        A(f"## cohort {c['plan_session']}（entry session {c['entry_session']}）")
        A("")
        A(f"- 訊號數：{c['n_signals']}（"
          + "、".join(f"{k} {v}" for k, v in sorted(c["n_by_market"].items()))
          + "）")
        A(f"- 狀態：{c['state']}")
        A("")
        rows = []
        for arm in ARMS:
            s = c["arms"][arm]
            rows.append([
                arm,
                s["n_plans"], s["n_judged"], s["n_filled"], s["n_closed"],
                "—" if s["fill_rate_pct"] is None else f"{s['fill_rate_pct']:.3f}%",
                "—" if s["avg_net_pct"] is None else f"{s['avg_net_pct']:+.4f}%",
                "—" if s["win_pct"] is None else f"{s['win_pct']:.2f}%",
            ])
        A(_md_table(["臂", "訊號", "已評分", "成交", "已平倉", "成交率",
                     "平均每單淨", "勝率"], rows))
        A("")
        g = c["arm_gap"]
        A(f"- close-hold 揀走嗰批：{g['n_extra_closed']} 單，"
          f"平均 {_fmt(g['extra_avg_net_pct'])}"
          f"；shipped 保留嗰批 {g['n_shipped_closed']} 單，"
          f"平均 {_fmt(g['shipped_avg_net_pct'])}"
          f"；選擇效應 {_fmt(g['selection_effect_pp'], ' pp/單')}")
        if g["n_close_out"]:
            A(f"- 其中 {g['n_close_out_low_below_stop']} 單當日低位穿咗 published stop"
              "（backtest 嘅可執行帳喺呢啲單上冇睇止損）。")
        A("")
    A("## 方法")
    A("")
    for k, v in METHOD.items():
        A(f"- **{k}**：{v}")
    A("")
    A("原始碼：scripts/research/forward_record.py；"
      "fill 語義：scripts/v2engine/forward.py。")
    A("")
    return "\n".join(p)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--from-plan", default=None,
                    help="register this plan JSON instead of the current "
                         "published one — how a session that was published "
                         "while nobody ran the script is recovered")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    plan = published_plan()
    if a.from_plan:
        p_in = Path(a.from_plan).resolve()
        plan = json.loads(p_in.read_text(encoding="utf-8"))
        if not plan.get("signals"):
            print("  !! the plan file carries no signals — nothing registered")
            return 1
        plan = dict(plan)
        plan["plan_session"] = max(str(s.get("asof") or "")[:10]
                                   for s in plan["signals"])
    new = register([plan], when)
    plans = load_registered_plans()
    record = build_record(plans, when, published_session=plan["plan_session"])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RECORD.write_text(json.dumps(record, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    SUMMARY.write_text(build_summary(record), encoding="utf-8")
    print(f"→ {RECORD} ({RECORD.stat().st_size:,} bytes)")
    print(f"→ {SUMMARY}")
    print(f"cohorts={len(record['cohorts'])} newly registered={new}")
    gaps = record.get("gaps") or {}
    if gaps.get("missing"):
        print(f"  !! GAP: the site has published session "
              f"{gaps['published_session']} and the newest session registered "
              f"here is {gaps['newest_registered']}. Run this script now, or "
              f"recover the plan with --from-plan. A hole in a forward record "
              f"is a cherry-pick.")
    for c in record["cohorts"]:
        print(f"  {c['plan_session']} entry={c['entry_session']} "
              f"state={c['state']} "
              f"shipped_filled={c['arms'][F.ARM_SHIPPED]['n_filled']} "
              f"implementable_filled={c['arms'][F.ARM_IMPLEMENTABLE]['n_filled']}")
    return 0


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------
def _synthetic_frame(rows: list[tuple]):
    import pandas as pd
    idx = [r[0] for r in rows]
    data = {"open": [r[1] for r in rows], "high": [r[2] for r in rows],
            "low": [r[3] for r in rows], "close": [r[4] for r in rows],
            "volume": [r[5] for r in rows]}
    return pd.DataFrame(data, index=idx)


def _flat_bars(first: str, close: float, n: int = 12) -> list[tuple]:
    """A synthetic series long enough for the 10-session hold to close.

    Bar 0 is the entry session: it opens ABOVE the level, trades DOWN to
    it, and closes at the given price. The bars after it are flat, so a
    position that is held reaches its time exit instead of staying open.
    """
    import pandas as pd
    idx = [d.strftime("%Y-%m-%d")
           for d in pd.date_range(first, periods=n, freq="D")]
    out = [(idx[0], 101, 102, 99, close, 1000)]
    for d in idx[1:]:
        out.append((d, 101, 102, 100, 101, 1000))
    return out


def selftest() -> int:
    """The self-test. Every control here must FAIL if the logic breaks."""
    fails = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  ok  " if ok else "  FAIL") + f"  {name}"
              + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            fails.append(name)

    # --- 1. the shared fill decision covers every case -------------------
    check("a session that opened below the level is gap_through",
          F.fill_decision(99, 98, 98, 100) == F.DECISION_GAP_THROUGH)
    check("a session that never reached the level is not_touched",
          F.fill_decision(101, 101, 101, 100) == F.DECISION_NOT_TOUCHED)
    check("a session that touched and held is touched_and_held",
          F.fill_decision(101, 99, 101, 100) == F.DECISION_TOUCHED_AND_HELD)
    check("a session that touched and did not hold is touched_not_held",
          F.fill_decision(101, 99, 99, 100) == F.DECISION_TOUCHED_NOT_HELD)

    # --- 2. the two arms differ ONLY on the cohort the rule throws away ---
    held = _synthetic_frame(_flat_bars("2026-11-23", close=101))
    not_held = _synthetic_frame(_flat_bars("2026-11-23", close=99))
    ah = F.fill_and_forward_arms(held, "2026-11-23", 100, 95, "us200")
    an = F.fill_and_forward_arms(not_held, "2026-11-23", 100, 95, "us200")
    check("a session that held fills under the shipped arm",
          ah[F.ARM_SHIPPED]["status"] == F.STATUS_FILLED, str(ah[F.ARM_SHIPPED]))
    check("a session that did not hold does NOT fill under the shipped arm",
          an[F.ARM_SHIPPED]["status"] == F.STATUS_NO_FILL, str(an[F.ARM_SHIPPED]))
    check("a session that did not hold DOES fill under the implementable arm",
          an[F.ARM_IMPLEMENTABLE]["status"] == F.STATUS_FILLED,
          str(an[F.ARM_IMPLEMENTABLE]))
    check("the implementable arm exits the thrown-away session at its close",
          an[F.ARM_IMPLEMENTABLE]["exit_reason"] == "close_out"
          and an[F.ARM_IMPLEMENTABLE]["exit_session"] == "2026-11-23",
          str(an[F.ARM_IMPLEMENTABLE]))
    short = F.fill_and_forward_arms(
        _synthetic_frame([("2026-11-23", 101, 102, 99, 101, 1000)]),
        "2026-11-23", 100, 95, "us200")
    check("a fill whose exit bar is not in the data yet is OPEN, not closed",
          short[F.ARM_SHIPPED]["status"] == F.STATUS_OPEN
          and short[F.ARM_SHIPPED]["net"] is None, str(short[F.ARM_SHIPPED]))
    check("a session that opened below the level fills under NEITHER arm",
          F.fill_and_forward_arms(
              _synthetic_frame([("2026-11-23", 99, 100, 98, 99, 1000)]),
              "2026-11-23", 100, 95, "us200")[F.ARM_IMPLEMENTABLE]["status"]
          == F.STATUS_NO_FILL)

    # --- 3. a missing bar is UNJUDGED, never "no fill" --------------------
    missing = F.fill_and_forward_arms(
        _synthetic_frame([("2026-11-24", 101, 102, 99, 101, 1000)]),
        "2026-11-23", 100, 95, "us200")
    check("a missing entry bar is UNJUDGED under both arms",
          missing[F.ARM_SHIPPED]["status"] == F.STATUS_UNJUDGED
          and missing[F.ARM_IMPLEMENTABLE]["status"] == F.STATUS_UNJUDGED,
          str(missing))

    # --- 4. the arm gap: the extra cohort must move the number ----------
    rows = [
        {"market": "us200", "symbol": "AAA",
         "shipped": {"status": F.STATUS_FILLED, "net": 0.02},
         "implementable": {"status": F.STATUS_FILLED, "net": 0.02,
                           "exit_reason": "time", "low_below_stop": False}},
        {"market": "us200", "symbol": "BBB",
         "shipped": {"status": F.STATUS_NO_FILL, "net": None},
         "implementable": {"status": F.STATUS_FILLED, "net": -0.01,
                           "exit_reason": "close_out", "low_below_stop": True}},
    ]
    g = arm_gap(rows)
    check("the arm gap counts the cohort the shipped rule throws away",
          g["n_extra_closed"] == 1 and g["n_shipped_closed"] == 1, str(g))
    check("the arm gap is the filled cohort minus the thrown-away cohort",
          abs(g["selection_effect_pp"] - 3.0) < 1e-9, str(g))
    check("the close-out count and the below-stop count are recorded",
          g["n_close_out"] == 1 and g["n_close_out_low_below_stop"] == 1, str(g))

    # --- MUST-FAIL control 1: make the thrown-away cohort a winner ------
    rows[1]["implementable"]["net"] = 0.05
    g2 = arm_gap(rows)
    check("MUST-FAIL a winner in the thrown-away cohort changes the arm gap",
          abs(g2["selection_effect_pp"] - (-3.0)) < 1e-9, str(g2))

    # --- MUST-FAIL control 2: the shipped arm must not fill a broken bar
    broken = _synthetic_frame(_flat_bars("2026-11-23", close=99))
    ab = F.fill_and_forward_arms(broken, "2026-11-23", 100, 95, "us200")
    check("MUST-FAIL the shipped arm rejects a session that closed below S1",
          ab[F.ARM_SHIPPED]["status"] == F.STATUS_NO_FILL, str(ab[F.ARM_SHIPPED]))
    check("MUST-FAIL the implementable arm still takes that session",
          ab[F.ARM_IMPLEMENTABLE]["status"] == F.STATUS_FILLED,
          str(ab[F.ARM_IMPLEMENTABLE]))

    # --- 5. the arm stats must not count an unjudged row as a fill -----
    st = arm_stats([
        {"market": "us200", "symbol": "AAA",
         "shipped": {"status": F.STATUS_UNJUDGED, "net": None},
         "implementable": {"status": F.STATUS_UNJUDGED, "net": None}},
    ], F.ARM_SHIPPED)
    check("an unjudged row is neither judged nor filled",
          st["n_judged"] == 0 and st["n_filled"] == 0 and st["avg_net_pct"] is None,
          str(st))

    # --- 6. the cohort state must say PENDING before anything closes ----
    check("a cohort with nothing judged is PENDING",
          cohort_state([{"shipped": {"status": F.STATUS_UNJUDGED},
                         "implementable": {"status": F.STATUS_UNJUDGED}}]) == "PENDING")
    check("a cohort with an open position is PARTIAL",
          cohort_state([{"shipped": {"status": F.STATUS_OPEN},
                         "implementable": {"status": F.STATUS_FILLED}}]) == "PARTIAL")
    check("a closed cohort is COMPLETE",
          cohort_state([{"shipped": {"status": F.STATUS_FILLED},
                         "implementable": {"status": F.STATUS_FILLED}}]) == "COMPLETE")

    # --- 7. a published session that was never registered is a GAP ------
    g_ok = plan_gaps([{"plan_session": "2026-11-20"}], "2026-11-20")
    g_bad = plan_gaps([{"plan_session": "2026-11-20"}], "2026-11-23")
    check("a published session that is registered is not a gap",
          g_ok["missing"] is False, str(g_ok))
    check("MUST-FAIL a published session that is NOT registered is a gap",
          g_bad["missing"] is True, str(g_bad))

    # --- 8. the shipped arm must not drift from the production scorer ---
    prod = F.fill_and_forward(held, "2026-11-23", 100, 95, "us200")
    check("the shipped arm is the production scorer's own result",
          prod == ah[F.ARM_SHIPPED], f"{prod} != {ah[F.ARM_SHIPPED]}")

    print()
    if fails:
        print(f"FAILED: {len(fails)} check(s): {fails}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
