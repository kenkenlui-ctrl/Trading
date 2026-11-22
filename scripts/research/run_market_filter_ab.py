#!/usr/bin/env python3
"""run_market_filter_ab.py — write the market filter A/B study to disk.

    python3 scripts/research/run_market_filter_ab.py

RESEARCH ONLY. Nothing here touches production, nothing is deployed, nothing
is pushed. It reads the frozen bar store and writes research artifacts.

Writes:
    research/2026-11-22-market-filter-ab/
        summary.json          the machine-readable result
        summary.md            the one-page summary
        overlap.csv           the ONLY comparable per-trade cohort
        selection.csv         how many trades the filter chose not to take
        portfolio.csv         the portfolio and its benchmarks, both arms
        arm_gap.csv           the ON-vs-OFF gap at the portfolio level
        yearly.csv            year by year: when each arm was in the market
        verdict.csv           the pre-registered verdict, per market
        trades.csv.gz         every trade in both arms
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
sys.path.insert(0, str(REPO / "scripts" / "research"))

import market_filter_ab as MFAB   # noqa: E402

OUT = REPO / "research" / "2026-11-22-market-filter-ab"


def w(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"  → {path.relative_to(REPO)}")


def _union_cols(rows: list[dict]) -> list[str]:
    """Every column any row has, in first-seen order.

    A CSV whose header depends on row order is a CSV that silently loses
    data: a row whose keys differ from the FIRST row's has its extra
    columns dropped. (The Item 2 filter-rate columns were dropped exactly
    this way on 2026-11-22.)
    """
    cols: list[str] = []
    seen: set[str] = set()
    for r in rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return cols


def wcsv(path: Path, rows: list[dict], cols: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        print(f"  → {path.relative_to(REPO)}  (empty)")
        return
    cols = cols or _union_cols(rows)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        wr.writeheader()
        for r in rows:
            wr.writerow(r)
    print(f"  → {path.relative_to(REPO)}  ({len(rows)} rows)")


def wcsv_gz(path: Path, rows: list[dict], cols: list[str] | None = None) -> None:
    import gzip
    import io
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_bytes(b"")
        print(f"  → {path.relative_to(REPO)}  (empty)")
        return
    cols = cols or _union_cols(rows)
    # mtime=0 and an empty filename: gzip stamps the archive's modification
    # time AND the original filename into its header, so two runs of the same
    # study produce different BYTES for identical content. An artifact that
    # cannot be diffed against itself is not reproducible; pinning the header
    # makes the file byte-stable. (gzip.open() takes no mtime — only
    # gzip.GzipFile does.)
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as gz:
            with io.TextIOWrapper(gz, newline="", encoding="utf-8") as fh:
                wr = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
                wr.writeheader()
                for r in rows:
                    wr.writerow(r)
    print(f"  → {path.relative_to(REPO)}  ({len(rows)} rows, gzipped)")


def _fmt(v, dash: str = "—") -> str:
    if v is None:
        return dash
    if isinstance(v, float):
        return f"{v:+.2f}"
    return str(v)


def build_rows(result: dict) -> tuple[list, list, list, list, list, list]:
    overlap: list[dict] = []
    selection: list[dict] = []
    portfolio: list[dict] = []
    arm_gap: list[dict] = []
    yearly: list[dict] = []
    verdict: list[dict] = []
    for mkt, m in result["markets"].items():
        for wname, cell in m["windows"].items():
            ov = cell["overlap_cohort"]
            sel = cell["selection"]
            ew = cell["benchmark_equal_weight_hold"]
            ix = cell["benchmark_index_buy_hold"]
            overlap.append({
                "market": mkt, "window": wname,
                "window_label": MFAB.WINDOW_LABELS[wname],
                "n_overlap_trades": ov["n"], "win_pct": ov["win_pct"],
                "avg_net_pct": ov["avg_net_pct"],
                "median_net_pct": ov["median_net_pct"],
                "profit_factor": ov["pf"], "sum_net_pct": ov["sum_net_pct"],
                "cost_rt": MFAB.COST_RT,
                "note": "the trades BOTH arms took — the only per-trade cohort "
                        "that is comparable between the arms",
            })
            selection.append({
                "market": mkt, "window": wname,
                "window_label": MFAB.WINDOW_LABELS[wname],
                "n_filter_on": sel["n_filter_on"],
                "n_filter_off": sel["n_filter_off"],
                "n_not_taken_by_filter": sel["n_not_taken_by_filter"],
                "filter_on_pct_of_sessions": cell["filter_coverage"]["on_pct"],
                "note": "counts only — the trades the filter chose not to take are "
                        "not wins and not losses",
            })
            for arm, a in cell["arms"].items():
                pf = a["portfolio"]
                portfolio.append({
                    "market": mkt, "window": wname,
                    "window_label": MFAB.WINDOW_LABELS[wname], "arm": arm,
                    "n_trades_booked": pf["n_trades_booked"],
                    "n_positions": pf["n_positions"],
                    "n_overlap_skipped": pf["n_overlap_skipped"],
                    "start": pf["start"], "end": pf["end"], "years": pf["years"],
                    "portfolio_total_pct": pf["total_pct"],
                    "portfolio_cagr_pct": pf["cagr_pct"],
                    "portfolio_max_drawdown_pct": pf["max_drawdown_pct"],
                    "ew_hold_cagr_pct": ew["cagr_pct"],
                    "ew_hold_max_drawdown_pct": ew["max_drawdown_pct"],
                    "ew_hold_n_names": ew["n_names"],
                    "index_symbol": ix["symbol"],
                    "index_cagr_pct": ix["cagr_pct"],
                    "index_max_drawdown_pct": ix["max_drawdown_pct"],
                    "gap_vs_ew_hold_pp": a["gap_vs_equal_weight_hold_pp"],
                    "gap_vs_index_pp": a["gap_vs_index_buy_hold_pp"],
                })
            for row in cell["yearly"]:
                yearly.append({
                    "market": mkt, "window": wname,
                    "window_label": MFAB.WINDOW_LABELS[wname],
                    "arm": row["arm"], "year": row["year"],
                    "market_sessions": row["sessions"],
                    "exposure_sessions": row["exposure_sessions"],
                    "exposure_pct": row["exposure_pct"],
                    "positions_opened": row["positions_opened"],
                    "portfolio_return_pct": row["portfolio_return_pct"],
                    "ew_hold_return_pct": row["ew_hold_return_pct"],
                })
            g = cell["arm_gap"]
            arm_gap.append({
                "market": mkt, "window": wname,
                "window_label": MFAB.WINDOW_LABELS[wname],
                "cagr_pp_on_minus_off": g["cagr_pp"],
                "trades_dropped_by_filter": g["trades_dropped_by_filter"],
            })
        v = m["verdict"]
        for c in v["per_window"]:
            verdict.append({
                "market": mkt, "window": c["window"],
                "window_label": MFAB.WINDOW_LABELS.get(c["window"], c["window"]),
                "is_sub_window": c["is_sub_window"],
                "on_cagr_gap_vs_equal_weight_pp": c["on_cagr_gap_vs_equal_weight_pp"],
                "P1_on_beats_equal_weight": c["P1_on_beats_equal_weight"],
                "on_max_drawdown_pct": c["on_max_drawdown_pct"],
                "off_max_drawdown_pct": c["off_max_drawdown_pct"],
                "P2_on_drawdown_not_deeper": c["P2_on_drawdown_not_deeper"],
                "drawdown_removed_pp": c["drawdown_removed_pp"],
                "cagr_given_up_pp": c["cagr_given_up_pp"],
                "market_verdict": v["verdict"],
                "P1_both_sub_windows_beat_equal_weight": v["P1_both_sub_windows_beat_equal_weight"],
                "P2_drawdown_not_deeper_in_either_sub_window": v["P2_drawdown_not_deeper_in_either_sub_window"],
                "P3_full_window_never_enters_the_decision": v["P3_full_window_never_enters_the_decision"],
            })
    return overlap, selection, portfolio, arm_gap, yearly, verdict


def render_summary(result: dict, overlap, selection, portfolio, arm_gap, yearly, verdict) -> str:
    meta = result["meta"]
    crit = result["verdict_criteria"]
    L: list[str] = []
    A = L.append
    A("# Market filter: ON vs OFF")
    A("")
    A(f"Generated {meta['generated_at']} · research only · nothing deployed, nothing pushed.")
    A("")
    A("> **READ THIS FIRST (2026-11-23).** The portfolio this study measures is NOT the")
    A("> site's capital construction: it holds 100% of capital, equal-weighted across")
    A("> every open position, rebalanced every session, against a static equal-weight")
    A("> hold of the universe. The same trades under the site's own rules (10 slots,")
    A("> 1% of equity risked per trade, 10% notional per name, idle cash at zero) do")
    A("> NOT beat equal weight — the +15.32pp/yr (US) headline below is a construction")
    A("> artefact, not a selection edge, and the \"2021-26 the filter deepened the")
    A("> drawdown\" reading does not survive the site's capital rules either. Read")
    A("> `research/2026-11-23-construction-decomposition/` before quoting anything from")
    A("> this file. The VERDICT (FAIL, both markets) does survive that decomposition")
    A("> unchanged.")
    A("")
    A("## The question")
    A("")
    A("The v2 rule publishes long-only plans, and the published rule text also lists a "
      "market filter: the market index must be above its own 200-day MA or the market "
      "publishes nothing. What is that filter worth?")
    A("")
    A("## The rule, held constant")
    A("")
    A(f"- Rule: {meta['rule']}")
    A(f"- Cost: {meta['cost_note']}")
    A(f"- The only difference between the arms: {meta['arm_difference']}")
    A(f"- No look-ahead: {meta['no_lookahead_contract']}")
    A(f"- Portfolio: {meta['portfolio_construction']}")
    A("")
    A("## What counts as the filter being useful")
    A("")
    A(f"_{crit['pre_registered']}._")
    A("")
    A(f"**Judged at: {crit['judged_at']}**")
    A("")
    for c in crit["pass_requires"]:
        A(f"- {c}")
    A("")
    A(f"**Not a pass:** {crit['not_a_pass']}.")
    A("")
    A(f"**Context:** {crit['context']}")
    A("")
    A(f"**Per-trade rule:** {crit['per_trade_rule']}")
    A("")
    A("## The verdict")
    A("")
    A("| Market | Verdict | P1 (beats equal-weight in both sub-windows) | P2 (no deeper drawdown) | P3 (full window never decides) |")
    A("|---|---|---|---|---|")
    for mkt, m in result["markets"].items():
        v = m["verdict"]
        A(f"| {mkt} | **{v['verdict']}** | {v['P1_both_sub_windows_beat_equal_weight']} | "
          f"{v['P2_drawdown_not_deeper_in_either_sub_window']} | "
          f"{v['P3_full_window_never_enters_the_decision']} |")
    A("")
    A("## Portfolio — where the filter is judged")
    A("")
    A("| Market | Window | Arm | Positions | CAGR% | vs EW-hold (pp) | MaxDD% | vs OFF MaxDD (pp) | CAGR given up (pp) |")
    A("|---|---|---|---|---|---|---|---|---|")
    for r in portfolio:
        off_dd = None
        cagr_up = None
        for v in verdict:
            if v["market"] == r["market"] and v["window"] == r["window"]:
                if r["arm"] == "filter_on":
                    off_dd = v["drawdown_removed_pp"]
                    cagr_up = v["cagr_given_up_pp"]
        A(f"| {r['market']} | {r['window_label']} | {r['arm']} | {r['n_positions']} | "
          f"{_fmt(r['portfolio_cagr_pct'])} | {_fmt(r['gap_vs_ew_hold_pp'])} | "
          f"{_fmt(r['portfolio_max_drawdown_pct'])} | {_fmt(off_dd)} | {_fmt(cagr_up)} |")
    A("")
    A("## Time in the market, year by year")
    A("")
    for _mkt, _m in result["markets"].items():
        A(f"- {_mkt}: the store's first session is {_m['store_first_session']}, but the "
          f"rule needs 200 bars of warm-up, so the first signal it can make is "
          f"{_m['first_signal_date']}. The benchmark is measured from the window's "
          f"first session, so the strategy begins with a cash period the benchmark "
          f"did not have.")
    A("")
    A("A filter is a timing decision, so the years it was out are part of what it does. "
      "Exposure is the share of the market's sessions on which the arm held at least one "
      "position.")
    A("")
    A("| Market | Window | Arm | Year | Exposure% | Positions opened | Portfolio return% | EW-hold return% |")
    A("|---|---|---|---|---|---|---|---|")
    for r in yearly:
        A(f"| {r['market']} | {r['window_label']} | {r['arm']} | {r['year']} | "
          f"{_fmt(r['exposure_pct'])} | {r['positions_opened']} | "
          f"{_fmt(r['portfolio_return_pct'])} | {_fmt(r['ew_hold_return_pct'])} |")
    A("")
    A("## The overlap cohort — the only comparable per-trade table")
    A("")
    A("The arms hold different books by construction, so their per-trade averages are NOT "
      "comparable: a difference between them measures the selection, not the rule. These are "
      "the trades BOTH arms took.")
    A("")
    A("| Market | Window | Overlap trades | Win% | Avg net% | Median net% | PF |")
    A("|---|---|---|---|---|---|---|")
    for r in overlap:
        A(f"| {r['market']} | {r['window_label']} | {r['n_overlap_trades']} | "
          f"{_fmt(r['win_pct'])} | {_fmt(r['avg_net_pct'])} | {_fmt(r['median_net_pct'])} | "
          f"{_fmt(r['profit_factor'])} |")
    A("")
    A("## The selection")
    A("")
    A("Counts only. The trades the filter chose not to take are not wins and not losses; "
      "they are a decision to sit out, and the portfolio above is where that decision is judged.")
    A("")
    A("| Market | Window | Trades ON | Trades OFF | Not taken by the filter | Filter on % of sessions |")
    A("|---|---|---|---|---|---|")
    for r in selection:
        A(f"| {r['market']} | {r['window_label']} | {r['n_filter_on']} | {r['n_filter_off']} | "
          f"{r['n_not_taken_by_filter']} | {_fmt(r['filter_on_pct_of_sessions'])} |")
    A("")
    A("## How to read the numbers")
    A("")
    A("- **Positions** is the portfolio's holding count: a symbol already held is not "
      "re-entered, so the two differ whenever the engine books overlapping trades on one name.")
    A("- **Gap (pp)** is the portfolio's CAGR minus the benchmark's CAGR, in percentage points. "
      "A negative gap means the strategy was worse than simply owning the market.")
    A("- **vs OFF MaxDD (pp)** is positive when the filter made the drawdown shallower. "
      "**CAGR given up (pp)** is positive when the filter cost return. They are the two "
      "sides of the same trade and should be read together.")
    A("- The equal-weight hold buys the whole universe equally at the window's first session "
      "and holds to the last. The index line is the market proxy's own buy-and-hold — the "
      "same series the filter reads.")
    A("- Caveats, stated so they are not lost: the bar store is a FIXED universe of today's "
      "names, so both arms carry survivorship bias; the benchmark holds only the names that "
      "existed at the window's start, so its membership differs between windows; and the "
      "portfolio's equal-weight-of-open-positions construction is not the live product's "
      "sizing (1% risk per trade, 10% notional cap).")
    A("- The rule needs 200 bars of warm-up, so the first signal the store can "
      "possibly produce is months after its first session — and the benchmark is "
      "measured from the window's FIRST session. The strategy therefore starts with "
      "a cash period the benchmark did not have. The dates are in the table above.")
    A("")
    return "\n".join(L)


def main() -> int:
    print("MARKET FILTER A/B — running both arms...")
    result = MFAB.study()
    overlap, selection, portfolio, arm_gap, yearly, verdict = build_rows(result)

    OUT.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in result.items() if k != "trades"}
    w(OUT / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    wcsv(OUT / "overlap.csv", overlap)
    wcsv(OUT / "selection.csv", selection)
    wcsv(OUT / "portfolio.csv", portfolio)
    wcsv(OUT / "arm_gap.csv", arm_gap)
    wcsv(OUT / "yearly.csv", yearly)
    wcsv(OUT / "verdict.csv", verdict)
    wcsv_gz(OUT / "trades.csv.gz", result["trades"])
    w(OUT / "summary.md", render_summary(result, overlap, selection, portfolio,
                                         arm_gap, yearly, verdict))

    print()
    print(render_summary(result, overlap, selection, portfolio, arm_gap, yearly, verdict))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
