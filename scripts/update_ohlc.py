#!/usr/bin/env python3
"""update_ohlc.py — refresh <market>/<safe>_ohlc.json for the interactive charts.

Why this is separate from regen_asof.py: daily-sr-chart writes the action-plan
JSON but not the OHLC series. static/canvas-chart.js derives
/<market>/ohlc/<ticker>_ohlc.json from the chart URL and fetches it, and
build_dashboard.py only COPIES that file from charts/<market>/ into
public/<market>/ohlc/. So if the source series is not refreshed, the ticker
page ends up with a fresh header and static PNG but an interactive chart whose
last candle is the previous session — which is the 09-28/09-29 mismatch that
was live on the US pages until 2026-10-02.

--asof applies the T-1 rule: bars after that date are dropped, so an in-progress
session can never leak in.

Usage:
    python3 scripts/update_ohlc.py --asof 2026-09-30 --markets hk,us,jp --workers 8
"""
from __future__ import annotations
import argparse
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SKILL_DIR = Path("/Users/kenken/.minimax/skills/daily-sr-chart/scripts")
sys.path.insert(0, str(SKILL_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))
# 2026-11-22: one definition of what counts as a bar, shared by every writer.
import ohlc_guard  # noqa: E402
# 2026-11-22: a throttled vendor is not a ticker with no data.
import vendor_pace  # noqa: E402
REPO = Path("/Users/kenken/dev/dsa-hk")

MARKETS = {
    "hk": (REPO / "hk_universe_200.json", REPO / "charts/hk200"),
    "us": (REPO / "charts/us200/us_published.json", REPO / "charts/us200"),
    "jp": (None, REPO / "data/jp200"),
}
COLS = ("date", "open", "high", "low", "close", "volume")
# Price columns must be present and positive for a bar to be a bar. Volume is
# NOT in this set: a genuine zero-volume session is a real session, and
# dropping those bars would silently punch holes in the chart's x-axis.
PRICE_COLS = ("open", "high", "low", "close")
# A market whose series mostly failed to refresh is publishing stale bars, and no
# per-ticker message makes that legible in a build log. Below this, the step is
# treated as broken and stops the pipeline.
MIN_OK_RATE = 0.90


def universe(upath, out_dir: Path):
    if upath:
        raw = json.loads(upath.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("symbols") or raw.get("tickers") or []
        out = []
        for it in raw:
            tk = it if isinstance(it, str) else (it[1] if isinstance(it, (list, tuple)) and len(it) > 1 else it.get("ticker", ""))
            if tk:
                out.append((tk, tk.replace(".", "_").replace("/", "_")))
        return out
    out = []
    for p in sorted(out_dir.glob("*.json")):
        if p.name.endswith("_ohlc.json"):
            continue
        s = p.stem
        if s.endswith("_T"):
            out.append((s[:-2] + ".T", s))
        elif s.endswith("_HK"):
            out.append((s[:-3] + ".HK", s))
        else:
            out.append((s, s))
    return out


def one(tk: str, safe: str, out_dir: Path, asof: str, days: int, source: str):
    from daily_sr import fetch_ohlc
    # 2026-11-22: a series that already carries the target session needs no
    # fetch. The refresh used to ask the vendor for every ticker on every
    # run, which is what exhausted the rate limit: a build that had already
    # half succeeded spent the rest of its budget re-asking for data it was
    # already holding, and the part it had not got never got asked for.
    _path = out_dir / f"{safe}_ohlc.json"
    if asof:
        try:
            _old = json.loads(_path.read_text(encoding="utf-8"))
        except Exception:
            _old = None
        if isinstance(_old, list) and _old:
            _last = _old[-1].get("date") if isinstance(_old[-1], dict) else None
            if _last and str(_last)[:10] >= asof:
                return True, f"{tk}: already at {str(_last)[:10]} (no fetch needed)"
    # 2026-11-22: when Yahoo throttles us, the honest answer is "ask again
    # later", not "this ticker has no data". vendor_pace holds the shared
    # cooldown, so four workers cannot keep hammering a blocked endpoint.
    try:
        df, src, _name = vendor_pace.fetch_with_pace(
            fetch_ohlc, tk, days=days, source=source, asof=asof)
    except Exception as e:
        return False, f"{tk}: fetch failed {type(e).__name__} {e}"
    if df is None or len(df) == 0:
        return False, f"{tk}: no data"
    df = df[df["date"] <= asof] if "date" in df.columns else df
    if len(df) == 0:
        return False, f"{tk}: nothing at or before {asof}"
    rows = []
    dropped = 0
    quarantined: list = []
    for _, r in df.iterrows():
        d = r["date"]
        # daily_sr returns a pandas Timestamp for the date column; the rest of
        # the pipeline stores plain YYYY-MM-DD strings, so normalise here.
        ds = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d)[:10]
        vals = {}
        bad = False
        for c in COLS:
            if c == "date":
                continue
            v = r[c]
            try:
                vals[c] = float(v)
            except (TypeError, ValueError):
                bad = True
                break
        # 2026-10-07: yfinance hands back a NaN close for 16 of the 200 HK
        # names on sessions it has a row for but no settled price (72800,
        # 7709, 2882 ...). Those rows have a real DATE, so the old
        # "last != asof" guard saw 2026-10-06 and passed - and the file it
        # wrote carried a NaN candle. canvas-chart.js drew that candle, so
        # the page showed a bar the market never printed. A bar is only a bar
        # if it has a price.
        #
        # 2026-11-22: the rule now lives in scripts/ohlc_guard.py so that all
        # three writers of a bar apply ONE definition. It used to live only
        # here, which is how a NaN still reached the published site - through
        # the JP writer, which had no guard at all (2026-11-19: 3003.T,
        # 6723.T), and through the Futu tail-fill, whose jump and basis
        # checks a NaN disarms.
        if not bad:
            ok, why = ohlc_guard.bar_is_valid(vals)
            if not ok:
                bad = True
                quarantined.append({"ticker": tk, "date": ds, "why": why,
                                    "source": source, "surface": "series"})
        if bad:
            dropped += 1
            continue
        rows.append({**vals, "date": ds})
    if not rows:
        return False, f"{tk}: every bar was null"
    ohlc_guard.record(quarantined)
    last = rows[-1]["date"]
    note = f" (dropped {dropped} null bar(s))" if dropped else ""

    # 2026-10-07: writing the cleaned series is right, but only when it is at
    # least as long as what we already have. Yahoo intermittently answers a
    # request with a handful of rows (QRVO returned 5, ending 2026-09-14,
    # instead of 400). Writing that "cleaned" result is how a 400-bar series
    # becomes a 5-bar one — the null-bar fix silently turned into a
    # history-destroying pass. Fail-closed on the WRITE solves the NaN case
    # and creates this one; the two rules have to coexist, so a SHORTER
    # result is never allowed to overwrite a longer file.
    #
    # 2026-10-14: ...unless the shortfall is fully explained by the null bars
    # this same function just dropped. A vendor that returns a session with no
    # settled price gives one clean bar fewer, and on 2026-10-14 Yahoo did
    # exactly that for the whole JP universe: 399 cleaned bars against a stored
    # 400, "dropped 1 null bar(s)". Read literally the rule rejected all 210 JP
    # names — nothing was lost, since the stored file was kept, but the market
    # was left unrefreshed and the run aborted at the MIN_OK_RATE floor. The
    # two cases are distinguishable, and the distinction is exactly the number
    # of bars we removed for having no price: a genuine truncation is not
    # accounted for by nulls, so it is still rejected (400 -> 5 stays rejected).
    #
    # 2026-10-20: LENGTH is the wrong axis, and the first refresh that moved
    # the data proved it. Yahoo's history for four HK names is shorter than
    # Futu's (02802.HK: 195 bars against 209), so a fetch that was three days
    # MORE RECENT was rejected as "shorter" and the file never advanced. The
    # chart header moved to 2026-10-20 while the candles stayed at 2026-10-16
    # — the "fresh header beside a stale chart" failure this whole step
    # exists to prevent. What matters is whether the new series EXTENDS the
    # stored one, not how many bars it has.
    #
    # So: a shorter series is rejected only when it is NOT newer. When it IS
    # newer, the stored history is kept and the vendor's tail is taken — the
    # file gets longer, never shorter, and it advances.
    path = out_dir / f"{safe}_ohlc.json"
    have = None
    old_rows: list = []
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(old, list):
                old_rows = [b for b in old if isinstance(b, dict) and "date" in b]
                have = len(old)
        except Exception:
            have = None
    if have is not None and len(rows) < have and (have - len(rows)) > dropped:
        old_last = old_rows[-1]["date"] if old_rows else None
        if old_last is not None and rows[-1]["date"] <= old_last:
            return False, (f"{tk}: upstream returned only {len(rows)} bars, file has "
                           f"{have} — kept the longer series{note}")
        # Newer but shorter: take the vendor's tail and keep the history we
        # already have. The vendor wins on any date both series carry, so a
        # restated bar is still applied.
        merged = {b["date"]: b for b in old_rows}
        merged.update({b["date"]: b for b in rows})
        rows = [merged[d] for d in sorted(merged)]
        note += f" (took the newer tail, kept {len(old_rows)} bars of history)"

    # 2026-10-13: round on write. Upstream float32 values survive a JSON round
    # trip as full float64 noise — 1.7940000295639038 for a 1.794 price, ~15
    # extra chars per field. At 400 bars x 671 files that was ~22 MB of the
    # deploy for digits that carry no information: HK/US/JP all quote to 2-3
    # dp, so 4 dp is lossless at any displayed precision.
    #
    # This shipped as `PRICE_COLS | {"volume"}` and PRICE_COLS is a TUPLE, so
    # `tuple | set` is a TypeError — raised once per ticker, on every market,
    # on every run. Step 1b of refresh.sh piped the output into `tail -3`,
    # whose exit status is what `set -e` sees, so the crash was invisible and
    # 600 OHLC files went unrefreshed for a whole run. Tuple concatenation is
    # the fix; see refresh.sh's pipefail note for the other half.
    rows = [{**r,
             **{c: (round(float(r[c]), 4) if c in PRICE_COLS
                   else int(float(r[c])))
                for c in PRICE_COLS + ("volume",) if c in r}}
            for r in rows]
    path.write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
    if last != asof:
        return False, f"{tk}: last bar {last} != {asof}{note}"
    return True, f"{tk} ✓ {len(rows)} bars → {last}{note}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", required=True,
                    help="default close date for every market")
    # 2026-10-07: markets do not share a calendar. Kenneth asked for HK/JP on
    # the 06 close and the US on the 05 close in the same run; a single --asof
    # silently stamped one date onto all three, which is how the chart/analysis
    # mismatch class of bug keeps returning. Per-market overrides are explicit
    # and default to --asof, so existing single-date calls are unchanged.
    ap.add_argument("--asof-hk", help="HK close date (default: --asof)")
    ap.add_argument("--asof-jp", help="JP close date (default: --asof)")
    ap.add_argument("--asof-us", help="US close date (default: --asof)")
    ap.add_argument("--markets", default="hk,us,jp")
    ap.add_argument("--workers", type=int, default=8)
    # 2026-10-07: default was 200, which produced files of exactly 200 bars —
    # and build_v2_signals.bars_from_public() drops any file with < 260 bars
    # because features() needs a 200-day average plus warm-up. Refreshing with
    # the default silently emptied the published signal set (178 -> 1) while
    # every page still looked fine, because the charts render happily with
    # fewer bars. Keep this above the 260 gate with room to spare.
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--source", default="yfinance", choices=["yfinance", "futu", "auto"])
    # 2026-11-27: Yahoo answers the newest HK/JP session with a ROW whose
    # close is NULL, so those markets can never reach the target session from
    # Yahoo alone. The refresh floor was therefore fatal on EVERY fresh
    # session for those markets - and refresh.sh runs with set -eo pipefail,
    # so the pipeline died at THIS step, before the tail fill that exists to
    # complete the session. The site could not publish at all and sat on
    # 2026-11-20 for 153 hours. With --defer-floor the floor becomes the tail
    # fill's problem: it completes the session from Futu and then judges the
    # market on the FINAL state of the series. The default still refuses -
    # the opt-in is what the pipeline uses.
    ap.add_argument("--defer-floor", action="store_true",
                    help="do not refuse on a market below the refresh floor - "
                         "the tail fill completes the session and judges it")
    a = ap.parse_args()

    g_ok = g_fail = 0
    broken = []
    for mkt in [m.strip() for m in a.markets.split(",") if m.strip()]:
        if mkt not in MARKETS:
            continue
        upath, out_dir = MARKETS[mkt]
        uni = universe(upath, out_dir)
        if not uni:
            print(f"[{mkt}] universe 空 — skip")
            continue
        mkt_asof = getattr(a, f"asof_{mkt}", None) or a.asof
        print(f"[{mkt}] {len(uni)} tickers ohlc -> {out_dir} (asof {mkt_asof})", flush=True)
        ok = fail = 0
        fails = []
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = {ex.submit(one, tk, safe, out_dir, mkt_asof, a.days, a.source): tk for tk, safe in uni}
            for f in as_completed(futs):
                good, msg = f.result()
                ok += good
                if not good:
                    fail += 1
                    fails.append(msg)
        print(f"[{mkt}] ok={ok} fail={fail}")
        for m in fails[:6]:
            print("   ⚠", m)
        if fail > 6:
            print(f"   ... and {fail-6} more")
        # A per-ticker failure is NOT a broken step. one() returns before it
        # writes when the fetch fails or the vendor hands back a shorter series,
        # so the previous good file survives untouched — a throttled vendor
        # costs freshness on those names, it does not corrupt the tree. Exiting
        # non-zero on ANY failure meant three Yahoo 401s killed a whole refresh
        # (2026-10-13), and before pipefail the same three were invisible.
        # What must stop the build is a MARKET going dark: nothing fetched, or
        # so little that the page is materially wrong. self_test still compares
        # every chart payload against its series, so individual stale names are
        # caught there by name rather than by aggregate.
        rate = ok / (ok + fail) if (ok + fail) else 0.0
        if ok == 0 or rate < MIN_OK_RATE:
            broken.append((mkt, ok, fail, rate))
        g_ok += ok
        g_fail += fail

    print(f"\nTOTAL ok={g_ok} fail={g_fail}")
    if broken:
        for mkt, ok, fail, rate in broken:
            print(f"  ✗ {mkt}: only {ok}/{ok+fail} series refreshed ({rate:.0%}) "
                  f"— below the {MIN_OK_RATE:.0%} floor; that market would publish "
                  f"mostly-stale bars")
        if a.defer_floor:
            print("  → floor DEFERRED to the tail-fill step (Futu completes "
                  "the session; it judges the market on the final series)")
            for mkt, ok, fail, rate in broken:
                print(f"  → {mkt} must reach its target session in the tail fill")
            sys.exit(0)
        sys.exit(1)
    if g_fail:
        print(f"  ({g_fail} ticker(s) kept their previous series — fetch failed or the "
              f"vendor returned a shorter one; self_test names any that are stale)")
    sys.exit(0)


if __name__ == "__main__":
    main()
