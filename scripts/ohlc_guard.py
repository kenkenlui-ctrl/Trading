#!/usr/bin/env python3
"""ohlc_guard.py — ONE definition of what counts as a bar, and ONE place that
records the ones that were thrown away.

2026-11-22. The 2026-11-19 refresh published a candle with a null close for
3003.T and 6723.T, and the self-test refused to deploy. That was not a
missing guard: THREE writers can put a bar into this tree — update_ohlc.py
(yfinance), fetch_jp_charts.py (yfinance, and it also writes the analysis
snapshot every JP page reads) and fill_ohlc_tail_futu.py (Futu) — and only
ONE of them had a price check. A guard that exists in one writer and not in
the next is how a NaN reaches a published chart.

Two failure modes have to be told apart, because they need different answers:

  * The vendor has a ROW for a session but has not settled a PRICE for it.
    Yahoo answered 2800.HK on 2026-11-13 with a volume and a null close, and
    3003.T / 6723.T on 2026-11-19 the same way. That row is not a bar: it
    must never be published, and it must be recorded, because a row that
    disappears without a receipt looks like a hole nobody noticed.
  * The ticker is suspended, delisted, or no longer in the universe. Then the
    series legitimately ends earlier, and the page has to SAY so — the
    per-ticker "數據未更新" banner does that.

So this module answers one question (is this row a bar?) and provides the
receipt writer. It does not decide what to publish: that is the caller's
job, and the caller must still disclose the outcome on the page.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

PRICE_COLS = ("open", "high", "low", "close")

# The receipt is machine-local provenance. data/ is gitignored in this
# repository — the published tree is public/, and that is what gets committed
# — so this file is a local audit trail, not a published artefact. The
# publication-relevant summary is config/ohlc_quarantine.json, written by
# scripts/sanitize_ohlc_bars.py.
RECEIPT = REPO / "data" / "quarantine" / "ohlc_bars.jsonl"


def _num(v):
    """float(v), or None. Never raises: a bad cell must not abort a run."""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return f


def bar_is_valid(bar: dict) -> tuple[bool, str]:
    """A bar needs four finite POSITIVE prices and a finite volume.

    Volume may be zero (a real session can print no shares) but may not be
    missing or negative. Prices may not be zero either: a zero close is not
    a price, it is a missing one wearing a number.
    """
    if not isinstance(bar, dict):
        return False, f"not a row: {type(bar).__name__}"
    for k in PRICE_COLS:
        f = _num(bar.get(k))
        if f is None:
            return False, f"{k}={bar.get(k)!r}"
        if f <= 0:
            return False, f"{k}={bar.get(k)!r}"
    vol = _num(bar.get("volume"))
    if vol is None:
        return False, f"volume={bar.get('volume')!r}"
    if vol < 0:
        return False, f"volume={bar.get('volume')!r}"
    return True, ""


def sanitize(bars) -> tuple[list, list]:
    """Split rows into (usable, rejected). The rejected rows keep their date
    and the reason, so a removal can be explained instead of guessed at."""
    kept: list = []
    rejected: list = []
    if not isinstance(bars, list):
        return kept, rejected
    for b in bars:
        ok, why = bar_is_valid(b)
        if ok:
            kept.append(b)
        else:
            rejected.append({
                "date": b.get("date") if isinstance(b, dict) else None,
                "why": why,
            })
    return kept, rejected


def record(entries: list) -> int:
    """Append a quarantine receipt, one line per removed bar.

    A receipt must never break a build, so a write failure is reported and
    swallowed rather than raised.
    """
    if not entries:
        return 0
    try:
        RECEIPT.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with RECEIPT.open("a", encoding="utf-8") as fh:
            for e in entries:
                fh.write(json.dumps({"at": stamp, **e}, ensure_ascii=False) + "\n")
        return len(entries)
    except Exception as exc:  # pragma: no cover - never fatal
        print(f"  ! could not write the quarantine receipt: {exc}", file=sys.stderr)
        return 0
