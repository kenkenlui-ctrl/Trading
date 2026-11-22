#!/usr/bin/env python3
"""run_market_filter_ab.py — write the market filter A/B study to disk.

    python3 scripts/research/run_market_filter_ab.py

RESEARCH ONLY. Nothing here touches production, nothing is deployed, nothing
is pushed. It reads the frozen bar store and writes research artifacts.

Writes:
    research/2026-11-22-market-filter-ab/
        summary.json          the machine-readable result
        summary.md            the one-page summary
        per_trade.csv         per-trade stats, both arms, every window
        portfolio.csv         the portfolio and its benchmarks, both arms
        arm_gap.csv           the ON-vs-OFF gap, per market and window
        removed_cohort.csv    the trades the market filter took away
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
        return f"{v:+.2f}" if abs(v) < 1000 else f"{v:,.2f}"
    return str(v)


def build_rows(result: dict) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    per_trade: list[dict] = []
    portfolio: list[dict] = []
    arm_gap: list[dict] = []
    removed: list[dict] = []
    for mkt, m in result["markets"].items():
        for wname, cell in m["windows"].items():
            ew = cell["benchmark_equal_weight_hold"]
            ix = cell["benchmark_index_buy_hold"]
            for arm, a in cell["arms"].items():
                pt, pf = a["per_trade"], a["portfolio"]
                per_trade.append({
                    "market": mkt, "window": wname,
                    "window_label": MFAB.WINDOW_LABELS[wname], "arm": arm,
                    "n_trades": pt["n"], "win_pct": pt["win_pct"],
                    "avg_net_pct": pt["avg_net_pct"],
                    "median_net_pct": pt["median_net_pct"],
                    "profit_factor": pt["pf"], "sum_net_pct": pt["sum_net_pct"],
                    "cost_rt": MFAB.COST_RT,
                })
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
                    "ew_hold_total_pct": ew["total_pct"],
                    "ew_hold_n_names": ew["n_names"],
                    "ew_hold_max_drawdown_pct": ew["max_drawdown_pct"],
                    "index_symbol": ix["symbol"],
                    "index_cagr_pct": ix["cagr_pct"],
                    "index_max_drawdown_pct": ix["max_drawdown_pct"],
                    "gap_vs_ew_hold_pp": a["gap_vs_equal_weight_hold_pp"],
                    "gap_vs_index_pp": a["gap_vs_index_buy_hold_pp"],
                    "filter_on_pct_of_sessions": cell["filter_coverage"]["on_pct"],
                })
            rc = cell["trades_removed_by_filter"]
            removed.append({
                "market": mkt, "window": wname,
                "window_label": MFAB.WINDOW_LABELS[wname],
                "n_trades_removed": rc["n"], "win_pct": rc["win_pct"],
                "avg_net_pct": rc["avg_net_pct"],
                "median_net_pct": rc["median_net_pct"],
                "profit_factor": rc["pf"], "sum_net_pct": rc["sum_net_pct"],
                "cost_rt": MFAB.COST_RT,
            })
            g = cell["arm_gap"]
            arm_gap.append({
                "market": mkt, "window": wname,
                "window_label": MFAB.WINDOW_LABELS[wname],
                "cagr_pp_on_minus_off": g["cagr_pp"],
                "avg_net_pp_on_minus_off": g["avg_net_pp"],
                "win_pp_on_minus_off": g["win_pp"],
                "trades_dropped_by_filter": g["trades_dropped_by_filter"],
            })
    return per_trade, portfolio, arm_gap, removed


def render_summary(result: dict, per_trade, portfolio, arm_gap, removed) -> str:
    meta = result["meta"]
    L: list[str] = []
    A = L.append
    A("# Market filter: ON vs OFF")
    A("")
    A(f"Generated {meta['generated_at']} · research only · nothing deployed, nothing pushed.")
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
    A(f"- Portfolio: {meta['portfolio_construction']}")
    A("")
    A("## Per trade")
    A("")
    A("| Market | Window | Arm | Trades | Win% | Avg net% | Median net% | PF |")
    A("|---|---|---|---|---|---|---|---|")
    for r in per_trade:
        A(f"| {r['market']} | {r['window_label']} | {r['arm']} | {r['n_trades']} | "
          f"{_fmt(r['win_pct'])} | {_fmt(r['avg_net_pct'])} | {_fmt(r['median_net_pct'])} | "
          f"{_fmt(r['profit_factor'])} |")
    A("")
    A("## Portfolio vs equal-weight hold")
    A("")
    A("| Market | Window | Arm | Positions | CAGR% | EW-hold CAGR% | Gap (pp) | Index CAGR% | Gap (pp) | MaxDD% | EW-hold MaxDD% |")
    A("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in portfolio:
        A(f"| {r['market']} | {r['window_label']} | {r['arm']} | {r['n_positions']} | "
          f"{_fmt(r['portfolio_cagr_pct'])} | {_fmt(r['ew_hold_cagr_pct'])} | "
          f"{_fmt(r['gap_vs_ew_hold_pp'])} | {_fmt(r['index_cagr_pct'])} | "
          f"{_fmt(r['gap_vs_index_pp'])} | {_fmt(r['portfolio_max_drawdown_pct'])} | "
          f"{_fmt(r['ew_hold_max_drawdown_pct'])} |")
    A("")
    A("## The filter's own effect (ON minus OFF)")
    A("")
    A("| Market | Window | CAGR (pp) | Avg net/trade (pp) | Win (pp) | Trades dropped by filter | Filter on % of sessions |")
    A("|---|---|---|---|---|---|---|")
    for r in arm_gap:
        mkt, wname = r["market"], r["window"]
        cov = result["markets"][mkt]["windows"][wname]["filter_coverage"]["on_pct"]
        A(f"| {r['market']} | {r['window_label']} | {_fmt(r['cagr_pp_on_minus_off'])} | "
          f"{_fmt(r['avg_net_pp_on_minus_off'])} | {_fmt(r['win_pp_on_minus_off'])} | "
          f"{r['trades_dropped_by_filter']} | {_fmt(cov)} |")
    A("")
    A("## What the filter removed")
    A("")
    A("The filter can only REMOVE trades, so this cohort is exactly the trades "
      "the market gate took away. Its own numbers say what the filter costs per trade.")
    A("")
    A("| Market | Window | Trades removed | Win% | Avg net% | PF |")
    A("|---|---|---|---|---|---|")
    for r in removed:
        A(f"| {r['market']} | {r['window_label']} | {r['n_trades_removed']} | "
          f"{_fmt(r['win_pct'])} | {_fmt(r['avg_net_pct'])} | {_fmt(r['profit_factor'])} |")
    A("")
    A("## How to read the numbers")
    A("")
    A("- **Trades** is every trade the engine booked in the window, the same accounting the "
      "site publishes. **Positions** is the portfolio's holding count: a symbol already held "
      "is not re-entered, so the two differ whenever the engine books overlapping trades "
      "on one name. Both are reported; neither is substituted for the other.")
    A("- **Gap (pp)** is the portfolio's CAGR minus the benchmark's CAGR, in percentage "
      "points. A negative gap means the strategy was worse than simply owning the market.")
    A("- **Filter on % of sessions** is how much of the window the market was allowed to "
      "publish at all. A filter that was on 95% of the time cannot have done much, and "
      "this is the first thing to check before reading its numbers.")
    A("- The equal-weight hold buys the whole universe equally at the window's first "
      "session and holds to the last. The index line is the market proxy's own "
      "buy-and-hold — the same series the filter reads.")
    A("- The filter is a DE-RISKING knob, not an edge: read the CAGR gap and the "
      "max-drawdown gap together. A filter that gives up return has to buy back "
      "drawdown with it, or it is simply costing money.")
    A("- Caveats, stated so they are not lost: the bar store is a FIXED universe of "
      "today's names, so both arms carry survivorship bias; the benchmark holds only "
      "the names that existed at the window's start, so its membership differs between "
      "windows; and the portfolio's equal-weight-of-open-positions construction is not "
      "the live product's sizing (1% risk per trade, 10% notional cap).")
    A("")
    return "\n".join(L)


def main() -> int:
    print("MARKET FILTER A/B — running both arms...")
    result = MFAB.study()
    per_trade, portfolio, arm_gap, removed = build_rows(result)

    OUT.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in result.items() if k != "trades"}
    w(OUT / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    wcsv(OUT / "per_trade.csv", per_trade)
    wcsv(OUT / "portfolio.csv", portfolio)
    wcsv(OUT / "arm_gap.csv", arm_gap)
    wcsv(OUT / "removed_cohort.csv", removed)
    wcsv_gz(OUT / "trades.csv.gz", result["trades"])
    w(OUT / "summary.md", render_summary(result, per_trade, portfolio, arm_gap, removed))

    print()
    print(render_summary(result, per_trade, portfolio, arm_gap, removed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
