#!/usr/bin/env python3
"""sanitize_ohlc_bars.py — take every bar without a price OUT of the tree, and
re-point any analysis snapshot that was built on one of them.

2026-11-22. The 2026-11-19 refresh published a NaN candle for 3003.T and
6723.T and the self-test blocked the deploy. The NaN did not come from the
vendor being wrong about the market — Yahoo had the row but had not settled
the close, and the same two tickers came back complete a day later. It came
from a writer with no price check.

Two things have to be true before a build may publish:

  1. no published series carries a bar without a price, and
  2. no analysis snapshot claims a session the series does not have.

A guard at the WRITER stops new bad bars, but it cannot reach a bar that is
already sitting in the tree: if the next fetch fails for that ticker, the
stored file is kept, and the stored file is the bad one. So the tree is
cleaned as a STEP, on every run, before anything is published.

This step is deliberately conservative: it removes a bar only when the bar
itself is invalid. A ticker that is merely behind is NOT touched — that is
disclosed by the page's own staleness banner, and hiding a legitimate
suspension behind a silent edit would be its own lie.

Usage:
    python3 scripts/sanitize_ohlc_bars.py --markets hk,us,jp
    python3 scripts/sanitize_ohlc_bars.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import ohlc_guard  # noqa: E402

PUBLIC = REPO / "public"
SUMMARY = REPO / "config" / "ohlc_quarantine.json"
MARKETS = ("hk", "us", "jp")
# The market KEY is not the directory name: the site publishes
# hk200 / us200 / jp200.
MARKET_DIR = {"hk": "hk200", "us": "us200", "jp": "jp200"}


def canonical_dir(mkt: str) -> Path:
    """Where a market's series and snapshots live (one definition)."""
    import update_ohlc
    return update_ohlc.MARKETS[mkt][1]


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def clean_series(path: Path, mkt: str, dry: bool):
    """Remove the invalid bars from one series file."""
    rows = _read_json(path)
    if not isinstance(rows, list):
        return [], 0
    kept, rejected = ohlc_guard.sanitize(rows)
    if not rejected:
        return [], 0
    if not kept:
        # Every bar in this file is invalid. It is a leftover, not a
        # series: there is nothing to publish either way, and writing an
        # EMPTY series would be a worse state than the one we found.
        for r in rejected:
            r.update({"market": mkt, "file": str(path.relative_to(REPO)),
                      "surface": "series_orphan"})
        return rejected, 0
    if not dry:
        path.write_text(json.dumps(kept, separators=(",", ":")), encoding="utf-8")
    for r in rejected:
        r.update({"market": mkt, "file": str(path.relative_to(REPO)), "surface": "series"})
    return rejected, len(rows) - len(kept)


def fix_snapshot(path: Path, series_path: Path, mkt: str, dry: bool):
    """A snapshot whose last_bar has no price must stop claiming it.

    The snapshot is what every ticker page renders ("Last", "Chg%") and what
    the freshness check compares against the market's session. A NaN close in
    it is a NaN on the page, and a last_bar dated after the series' last real
    bar is a page claiming a session its own candles do not have.
    """
    snap = _read_json(path)
    if not isinstance(snap, dict):
        return None
    lb = snap.get("last_bar")
    if not isinstance(lb, dict):
        return None
    ok, _why = ohlc_guard.bar_is_valid({
        "open": lb.get("O"), "high": lb.get("H"), "low": lb.get("L"),
        "close": lb.get("C"), "volume": 1.0,
    })
    if ok:
        return None
    rows = _read_json(series_path)
    if not isinstance(rows, list):
        return None
    kept, _rej = ohlc_guard.sanitize(rows)
    if not kept:
        return None
    last = kept[-1]
    prev = kept[-2] if len(kept) > 1 else None
    close = float(last["close"])
    prev_close = float(prev["close"]) if prev else None
    chg = ((close - prev_close) / prev_close * 100.0) if prev_close else 0.0
    snap["last_bar"] = {
        "date": last["date"], "O": float(last["open"]), "H": float(last["high"]),
        "L": float(last["low"]), "C": close, "prev_close": prev_close,
        "chg_pct": chg,
    }
    snap["close"] = close
    snap["chg_pct"] = chg
    snap["asof"] = last["date"]
    if not dry:
        path.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"market": mkt, "file": str(path.relative_to(REPO)),
            "surface": "snapshot", "claimed": lb.get("date"),
            "now": last["date"], "why": "last_bar carried a price that is not a price"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", default="hk,us,jp")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    removed: list = []
    snapshots: list = []
    for mkt in [m.strip() for m in a.markets.split(",") if m.strip()]:
        cdir = canonical_dir(mkt)
        # 1. the canonical series + snapshots the build reads
        for p in sorted(cdir.glob("*_ohlc.json")):
            rej, n = clean_series(p, mkt, a.dry_run)
            removed.extend(rej)
        for p in sorted(cdir.glob("*.json")):
            if p.name.endswith("_ohlc.json"):
                continue
            fix = fix_snapshot(p, p.parent / f"{p.stem}_ohlc.json", mkt, a.dry_run)
            if fix:
                snapshots.append(fix)
        # 2. the published copies (the tree that gets committed and deployed)
        pub = PUBLIC / MARKET_DIR[mkt] / "ohlc"
        if pub.is_dir():
            for p in sorted(pub.glob("*_ohlc.json")):
                rej, n = clean_series(p, mkt, a.dry_run)
                removed.extend(rej)
        pubc = PUBLIC / MARKET_DIR[mkt] / "charts"
        if pubc.is_dir():
            for p in sorted(pubc.glob("*.json")):
                if p.name.endswith("_ohlc.json"):
                    continue
                fix = fix_snapshot(p, PUBLIC / MARKET_DIR[mkt] / "ohlc" /
                                   f"{p.stem}_ohlc.json", mkt, a.dry_run)
                if fix:
                    snapshots.append(fix)

    entries = removed + snapshots
    ohlc_guard.record([{k: v for k, v in e.items() if k != "date"} | {"date": e.get("date")}
                       for e in entries])
    if not a.dry_run:
        SUMMARY.parent.mkdir(parents=True, exist_ok=True)
        SUMMARY.write_text(json.dumps({
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "quarantined": len(entries),
            "entries": entries,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"quarantined bars={len(removed)} snapshots_repointed={len(snapshots)}"
          + (" (dry run — nothing written)" if a.dry_run else ""))
    for e in entries[:10]:
        print(f"  - {e.get('file')}: {e.get('date') or e.get('claimed')} "
              f"-> {e.get('now') or e.get('why')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
