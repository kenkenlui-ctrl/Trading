#!/usr/bin/env python3
"""
batch_us200.py — Top 200 US stocks by 5-day average turnover, run analysis.

Pipeline:
  1. Load pool of ~500 US tickers (dsa-hk 200 + extras)
  2. yfinance bulk download 5d OHLCV for all
  3. Compute 5d avg turnover (close × volume), sort desc, take top 200
  4. Run daily-sr-chart on each (yfinance source)
  5. Save new universe JSON + summary + individual charts
  6. Output to /Users/kenken/dev/dsa-hk/charts/us200/
"""
from __future__ import annotations
import argparse
import json
import logging
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import pandas as pd
import yfinance as yf

OUT_DIR = Path("/Users/kenken/dev/dsa-hk/charts/us200")
OUT_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = OUT_DIR / "progress.log"
NEW_UNIVERSE_FILE = OUT_DIR / "us_top200_fresh.json"
# 2026-10-06: the set the site actually publishes — today's top 200 plus every
# name that has ever been published. Single source of truth for both the
# fetch step and scripts/build_dashboard.py.
PUBLISHED_FILE = OUT_DIR / "us_published.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, mode="a"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("us200fresh")

# Extra popular US tickers (S&P 500 main + Nasdaq-100 + popular small/mid cap)
EXTRA_US = [
    # Mega caps
    "BRK.B", "JPM", "V", "MA", "BAC", "WFC", "MS", "GS", "AXP", "BLK",
    "C", "SCHW", "USB", "PNC", "TFC", "COF", "BX", "KKR", "APO",
    # Tech
    "CRWD", "PANW", "FTNT", "ZS", "NET", "DDOG", "SNOW", "MDB", "TEAM",
    "ADBE", "CRM", "ORCL", "CSCO", "IBM", "TXN", "ADI", "MPWR", "ON", "TXN",
    "QCOM", "AVGO", "NXPI", "SWKS", "QRVO", "ENTG",
    # Consumer
    "WMT", "COST", "TGT", "HD", "LOW", "MCD", "SBUX", "NKE", "CMG", "YUM",
    "DPZ", "CMG", "LULU", "ETSY", "EBAY", "SHOP",
    # Energy
    "XOM", "CVX", "COP", "SLB", "OXY", "EOG", "MPC", "VLO", "PSX", "DVN",
    # Healthcare / Pharma
    "UNH", "JNJ", "LLY", "PFE", "ABBV", "MRK", "TMO", "ABT", "DHR", "BMY",
    "AMGN", "GILD", "REGN", "VRTX", "BIIB", "MRNA", "ISRG", "SYK", "BSX",
    "MDT", "ZTS", "ELV", "CI", "HUM", "CNC", "MOH", "EL",
    # Industrial / Defense
    "BA", "CAT", "DE", "GE", "HON", "RTX", "LMT", "NOC", "GD", "TDG",
    "ETN", "PH", "EMR", "ITW", "CMI", "PCAR", "URI",
    # Real estate
    "AMT", "PLD", "CCI", "EQIX", "PSA", "O", "WELL", "SPG", "EXR", "AVB",
    # Consumer staples
    "PG", "KO", "PEP", "PM", "MO", "MDLZ", "CL", "KMB", "GIS", "K",
    "HSY", "SJM", "CAG", "HRL", "TSN", "CPB", "MKC",
    # Utilities
    "NEE", "SO", "DUK", "CEG", "VST", "AEP", "D", "SRE", "EXC", "XEL",
    # Telecom / Media
    "T", "VZ", "TMUS", "CMCSA", "DIS", "NFLX", "WBD", "PARA", "LYV", "FOXA",
    # EV / Auto
    "RIVN", "LCID", "F", "GM", "STLA",
    # Crypto / fintech
    "COIN", "MSTR", "HOOD", "PYPL", "SQ", "AFRM", "SOFI", "NU",
    # AI / Robotics recent
    "ARM", "SMCI", "PLTR", "AI", "BBAI", "SOUN", "UPST", "RGTI", "RKLB",
    # Meme / volatile
    "GME", "AMC", "BBBY", "DJT", "DXY",
    # China ADRs
    "BABA", "JD", "PDD", "BIDU", "NIO", "XPEV", "LI", "TME", "BILI", "TAL",
    "YUMC", "NTES",
    # Pharma / biotech smaller
    "BMRN", "ALNY", "RARE", "BLUE", "CRSP", "EDIT", "NTLA", "BEAM",
    # Energy transition
    "ENPH", "FSLR", "NEE", "PLUG", "FCEL", "BE", "BLDP",
    # Recent IPOs
    "RDDT", "APP", "DUOL", "CAVA", "BIRK", "VSTO",
]


def load_pool() -> list[str]:
    """Load the dsa-hk 200 + extras, dedupe."""
    with open("/Users/kenken/dev/dsa-hk/us_universe_200.json") as f:
        base = json.load(f)
    pool = list(dict.fromkeys(base + EXTRA_US))  # dedupe preserving order
    log.info(f"pool: {len(pool)} US tickers (base {len(base)} + extras {len(EXTRA_US)})")
    return pool


def fetch_turnover_yahoo(ticker: str, period: str = "5d") -> tuple[str, float]:
    """Fetch 5d OHLCV for one ticker, compute avg daily turnover (close*volume)."""
    try:
        t = yf.Ticker(ticker)
        hist = t.history(period=period, auto_adjust=False, raise_errors=False)
        if hist is None or hist.empty or len(hist) < 1:
            return (ticker, 0.0)
        # turnover = close × volume
        hist = hist.dropna(subset=["Close", "Volume"])
        if hist.empty:
            return (ticker, 0.0)
        turnover = (hist["Close"] * hist["Volume"]).mean()
        return (ticker, float(turnover))
    except Exception as e:
        log.debug(f"fail {ticker}: {e}")
        return (ticker, 0.0)


def fetch_all_turnover(tickers: list[str], max_workers: int = 8) -> list[tuple[str, float]]:
    """Parallel fetch 5d turnover for all tickers."""
    log.info(f"STEP 1: yfinance fetch 5d turnover for {len(tickers)} tickers")
    results = [None] * len(tickers)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(fetch_turnover_yahoo, t): i for i, t in enumerate(tickers)}
        done = 0
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                results[i] = fut.result()
            except Exception:
                results[i] = (tickers[i], 0.0)
            done += 1
            if done % 50 == 0:
                nonzero = sum(1 for r in results if r and r[1] > 0)
                log.info(f"  progress: {done}/{len(tickers)} ({nonzero} non-zero) in {time.time()-t0:.1f}s")
    log.info(f"  done in {time.time()-t0:.1f}s")
    return [r for r in results if r is not None]


def run_one(ticker: str, asof: str | None = None,
            stats: dict | None = None, lock=None) -> dict | None:
    """Run daily-sr-chart for one ticker (yfinance source), capped at asof.

    2026-11-20. This function had three defects, and together they are why
    the 2026-11-19/20 build failed its own gate:

      1. NO SESSION CAP. daily_sr.py was called with no --asof, so it used its
         default ("T-1 / yesterday's close") — a guess. The build started at
         22:00 HKT on 11-19, which is 10:00 ET: the US session was OPEN.
         yfinance serves the in-progress session as the last row, so the charts
         were built on 2026-11-19 — a session that had not closed — while the
         ohlc step, correctly capped at the last CLOSED session (11-18), built
         the plan from 11-18. The site's own self-test caught the seam:
         "156 pairs compared, 156 disagree — charts=2026-11-19 ohlc=2026-11-18".
         The HK batch has had this cap since 2026-10-13; the US batch never
         did, and refresh.sh's --date was never even read by this script.

      2. NO SKIP. The HK batch skips the subprocess when the ticker is already
         at the target session (2026-10-14). Without a cap there was no target
         to compare against, so the US batch re-ran daily_sr.py for all 244
         published names on every single run, forever.

      3. SEQUENTIAL, AND THE TIMEOUT WAS THE FLOOR. The analysis loop was a
         plain for-loop and each subprocess had timeout=60; the build took
         five hours, which is longer than a build can be left running before
         the market moves on under it — which is exactly how defect 1 became
         a published inconsistency. The turnover fetch directly above this
         function already runs ten threads against the same vendor.
    """
    safe = ticker.replace(".", "_")
    png = OUT_DIR / f"{safe}.png"
    jsn = OUT_DIR / f"{safe}.json"

    # Skip when this ticker is ALREADY at the target session. Same rule as
    # charts/hk200/batch_hk200_fresh.py: a snapshot at the target date implies
    # its PNG came from that same run, and png.exists() covers the case where
    # someone deleted the image out from under a current snapshot.
    #
    # Only ever skip when the target date was GIVEN. With no --asof there is
    # no date to compare against, and guessing "yesterday" here would freeze
    # whatever happened to be on disk — the exact silent-staleness class this
    # pipeline keeps having to be repaired for.
    if asof and jsn.exists() and png.exists():
        try:
            cached = json.loads(jsn.read_text(encoding="utf-8"))
        except Exception:
            cached = None
        if cached and (cached.get("last_bar") or {}).get("date") == asof:
            if stats is not None:
                if lock is not None:
                    with lock:
                        stats["skipped"] = stats.get("skipped", 0) + 1
                else:
                    stats["skipped"] = stats.get("skipped", 0) + 1
            return cached

    cmd = [
        "python3",
        "/Users/kenken/.minimax/skills/daily-sr-chart/scripts/daily_sr.py",
        "-t", ticker,
        "-o", str(png),
        "--json", str(jsn),
        "--source", "yfinance",
    ]
    if asof:
        cmd += ["--asof", asof]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=180,
        )
        if result.returncode == 0 and jsn.exists():
            return json.loads(jsn.read_text(encoding="utf-8"))
        log.warning(f"failed {ticker}: rc={result.returncode} "
                    f"{(result.stderr or '').strip()[:160]}")
    except Exception as e:
        log.warning(f"failed {ticker}: {e}")
    return None


def main():
    # 2026-11-20. refresh.sh owns the session date per market (ASOF_US) and
    # has to be able to hand it to this script. Before this, the script had NO
    # argparse at all: refresh.sh passed --date and it was silently ignored,
    # so daily_sr.py fell back to its own "T-1 / yesterday" guess — which, on
    # a run that starts while the US market is open, is the in-progress
    # session. --date is kept as an alias so an older caller still works.
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", help="US close date YYYY-MM-DD — a HARD cap on "
                                   "the chart series, not a hint")
    ap.add_argument("--date", help="alias of --asof (older refresh.sh call)")
    # 2026-11-22: 3, not 6. Six workers asked Yahoo for 244 charts in 64
    # seconds and the next step came back with YFRateLimitError on EVERY
    # ticker (JP refreshed 0 of 210). The limit belongs to the vendor's
    # account, not to the ticker, so the burst has to stay under it. Three
    # workers still do the 244 charts in a couple of minutes.
    ap.add_argument("--workers", type=int, default=3,
                    help="parallel daily-sr-chart subprocesses (default 3)")
    args = ap.parse_args()
    asof = args.asof or args.date
    workers = max(1, args.workers)

    log.info("=" * 60)
    log.info(f"US 200 FRESH batch start @ {datetime.now().isoformat()}")
    log.info(f"  session cap: {asof or '(NONE — daily_sr will guess T-1)'}")
    if not asof:
        log.warning("  !! no session cap given: daily_sr.py will derive an "
                    "implicit T-1 per ticker, and the charts can land on an "
                    "unclosed session")
    log.info("=" * 60)

    pool = load_pool()
    turnover_data = fetch_all_turnover(pool, max_workers=10)
    # Filter to non-zero
    turnover_data = [r for r in turnover_data if r[1] > 0]
    # Sort by turnover desc
    turnover_data.sort(key=lambda x: -x[1])
    log.info(f"  got {len(turnover_data)} tickers with non-zero 5d turnover")
    top10 = ", ".join(f"{t}={v/1e9:.2f}B" for t, v in turnover_data[:10])
    log.info(f"  top 10 by 5d turnover: {top10}")

    top200 = turnover_data[:200]
    top200_codes = [t for t, _ in top200]

    # Save the fresh universe
    NEW_UNIVERSE_FILE.write_text(
        json.dumps(top200_codes, indent=2),
        encoding="utf-8",
    )
    log.info(f"  universe saved → {NEW_UNIVERSE_FILE} ({len(top200_codes)} tickers)")

    # 2026-10-06 — the published set is a UNION, not today's top 200.
    #
    # The universe rotates by 5-day turnover, so names fall out of it. But the
    # site keeps publishing their pages forever, and nothing rebuilt them: 22
    # US pages were frozen at bars as old as 2026-08-24 while still carrying the
    # current T-1 badge and a sitemap entry. "In the sitemap" is not evidence of
    # maintenance, and the published surface had quietly grown larger than the
    # maintained one.
    #
    # So: once a name has been published it stays published, and every refresh
    # fetches it. The cost is 22 extra fetches; the alternative is pages that
    # lie about their data date.
    prev_published: list[str] = []
    if PUBLISHED_FILE.exists():
        try:
            prev_published = json.load(open(PUBLISHED_FILE))
        except Exception:
            prev_published = []
    carried = [t for t in prev_published if t not in top200_codes]
    codes = top200_codes + carried
    PUBLISHED_FILE.write_text(json.dumps(codes, indent=2), encoding="utf-8")
    if carried:
        log.info(f"  +{len(carried)} carried-forward name(s) kept published: {', '.join(carried[:12])}"
                 f"{' …' if len(carried) > 12 else ''}")
    log.info(f"  published set → {PUBLISHED_FILE} ({len(codes)} tickers)")

    # Step 3: run analysis on each
    log.info(f"STEP 2: run daily-sr-chart on {len(codes)} tickers "
             f"(yfinance source, cap {asof}, {workers} workers)")
    summary_rows = []
    total = len(codes)
    stats: dict = {}
    lock = threading.Lock()
    turnover_map = dict(turnover_data)
    snaps: list[dict | None] = [None] * len(codes)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool_exec:
        futures = {pool_exec.submit(run_one, tk, asof, stats, lock): i
                   for i, tk in enumerate(codes)}
        done = 0
        for fut in as_completed(futures):
            i = futures[fut]
            try:
                snaps[i] = fut.result()
            except Exception as e:
                log.warning(f"failed {codes[i]}: {e}")
            done += 1
            if done % 20 == 0:
                log.info(f"  analysis: {done}/{total} "
                         f"({sum(1 for s in snaps if s)} ok) "
                         f"in {time.time() - t0:.0f}s")
    # snaps is 0-based (futures were submitted with enumerate(codes)), so the
    # summary loop must index it the same way. It used to start at 1, which
    # walked off the end of the list on the last ticker and killed the batch
    # AFTER every chart had been written - the data was fine, the summary CSV
    # was not, and the traceback hid the fact that the step had "succeeded".
    for i, ticker in enumerate(codes):
        snap = snaps[i]
        if snap:
            summary_rows.append({
                "rank": i + 1,
                "ticker": ticker,
                "name": snap.get("name", ""),
                "last": snap["last_bar"]["C"],
                "chg_pct": snap["last_bar"]["chg_pct"],
                "phase": snap["phase"],
                "peak_price": snap["peak"]["price"],
                "peak_date": snap["peak"]["date"],
                "trough_price": snap["trough"]["price"],
                "trough_date": snap["trough"]["date"],
                "drop_from_peak_pct": snap["drop_from_peak_pct"],
                "in_box_pct": snap["position"]["in_box_pct"],
                "nearest_s": snap["position"]["nearest_support"],
                "nearest_r": snap["position"]["nearest_resistance"],
                "kline": snap["kline_today"]["type"],
                "bias_short": snap["bias"]["short"]["bias"],
                "bias_mid": snap["bias"]["mid"]["bias"],
                "bias_long": snap["bias"]["long"]["bias"],
                "s1": snap["supports"][0]["level"] if snap["supports"] else None,
                "r1": snap["resistances"][0]["level"] if snap["resistances"] else None,
                "r3": next((r["level"] for r in snap["resistances"] if r["label"].startswith("R3")), None),
                "turnover_5d_usd": turnover_map.get(ticker, 0.0),
            })

    df = pd.DataFrame(summary_rows)
    df.to_csv(OUT_DIR / "top200_summary.csv", index=False)
    log.info(f"  summary → {OUT_DIR / 'top200_summary.csv'}")
    if stats.get("skipped"):
        log.info(f"  reuse: {stats['skipped']}/{total} tickers were already at "
                 f"{asof} — skipped the chart+analysis subprocess")
    log.info(f"  analysis took {time.time() - t0:.0f}s")

    # Highlights
    log.info("=" * 60)
    log.info("HIGHLIGHTS")
    log.info("=" * 60)
    if not df.empty:
        log.info(f"Total successful: {len(df)} / 200")
        log.info(f"Phase: {df['phase'].value_counts().to_dict()}")
        # Buy setups
        buys = df[(df["phase"] == "base_building") & (df["in_box_pct"] < 50)]
        if not buys.empty:
            log.info(f"\nBuy setups (base_building near support): {len(buys)} stocks")
            log.info(buys[["ticker", "name", "last", "in_box_pct", "nearest_s"]].head(15).to_string())
        # Uptrend
        up = df[df["phase"] == "uptrend"]
        if not up.empty:
            log.info(f"\nUptrend: {len(up)} stocks")
            log.info(up[["ticker", "name", "last", "chg_pct", "drop_from_peak_pct"]].head(20).to_string())
        # Top drops
        log.info(f"\nTop 15 drops from peak:")
        log.info(df.nlargest(15, "drop_from_peak_pct")[["ticker", "name", "last", "drop_from_peak_pct", "phase"]].to_string())

    log.info("=" * 60)
    log.info(f"Batch complete @ {datetime.now().isoformat()}")
    log.info("=" * 60)


if __name__ == "__main__":
    main()
