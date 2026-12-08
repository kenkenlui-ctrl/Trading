#!/usr/bin/env python3
"""Index pin check - the 6.2% vs 7.3% question, answered mechanically.

WHAT THIS DOES
--------------
The 2026-12-04 plan published a 6.2% index reference and named SPY. The number
came from ^GSPC, because SPY's fetch failed that night. The number was right;
the label was wrong, and a wrong label cannot be checked afterwards by anybody.

So the readings are PINNED in research/2026-12-09-index-pin/pin.json with the
symbol, the asof and the window, and this script checks the pin against:

  - the live published payload (offline, always)
  - the frozen 2026-12-04 plan file (offline, always)
  - the index itself, re-measured through the site's own _read_index()
    (--live only, because it needs the network)

The live re-measurement redirects the engine's index cache to a temporary file:
the cache is written by a read, and a checker must not change the state it is
checking.

Exit 0 = the pin holds. Exit 1 = it does not, and the difference is printed.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PIN = REPO / "research" / "2026-12-09-index-pin" / "pin.json"
PAYLOAD = REPO / "public" / "v2-signals.json"
TOLERANCE_PP = 0.05


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    live = "--live" in argv

    pin = json.loads(PIN.read_text(encoding="utf-8"))
    payload = json.loads(PAYLOAD.read_text(encoding="utf-8"))
    ms = payload.get("market_state") or {}
    signals = payload.get("signals") or []

    failures = []
    print("Index pin check")
    print("  pin written   : %s" % pin.get("written"))
    print("  payload built : %s (receipt commit %s)"
          % ((payload.get("__receipt__") or {}).get("generated_at"),
             (payload.get("__receipt__") or {}).get("git_commit")))
    print()

    # 1. the live payload against the pinned current reading
    cur = pin.get("current_published") or {}
    for market, want in (cur.items() if isinstance(cur, dict) else []):
        if not isinstance(want, dict) or "index_read" not in want:
            continue
        got = ms.get(market) or {}
        for field in ("index_read", "index_fallback", "index_asof", "up"):
            if field in want and got.get(field) != want[field]:
                failures.append("%s.%s: live=%s pinned=%s"
                                % (market, field, got.get(field), want[field]))
        rows = [s for s in signals if s.get("market") == market]
        if "n_signals" in want and len(rows) != want["n_signals"]:
            failures.append("%s.n_signals: live=%d pinned=%d"
                            % (market, len(rows), want["n_signals"]))
        if "rs_above_index_true" in want:
            n = sum(1 for s in rows
                    if (s.get("context_labels") or {}).get("rs_above_index"))
            if n != want["rs_above_index_true"]:
                failures.append("%s.rs_above_index_true: live=%d pinned=%d"
                                % (market, n, want["rs_above_index_true"]))
        vals = sorted({round(float((s.get("context_labels") or {})
                                   .get("index_roc250_pct")), 4) for s in rows})
        if "index_roc250_pct" in want:
            pinned = round(float(want["index_roc250_pct"]), 4)
            if not vals or abs(vals[0] - pinned) > TOLERANCE_PP:
                failures.append("%s.index_roc250_pct: live=%s pinned=%s"
                                % (market, vals, pinned))
            else:
                print("  ✓ %s: read %s at %s (fallback=%s), %.1f%%, "
                      "%d rows, %d flagged above the index"
                      % (market, got.get("index_read"), got.get("index_asof"),
                         got.get("index_fallback"), vals[0], len(rows),
                         sum(1 for s in rows if (s.get("context_labels") or {})
                             .get("rs_above_index"))))

    # 2. the frozen 12-04 plan: the label that was wrong is still the label
    rec = pin.get("reconciliation") or {}
    plan_rel = rec.get("plan")
    if plan_rel:
        plan_path = REPO / plan_rel
        if not plan_path.is_file():
            failures.append("the frozen plan file is missing: %s" % plan_rel)
        else:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            pms = (plan.get("market_state") or {}).get("us200") or {}
            if pms.get("index") != rec.get("primary_symbol"):
                failures.append("%s names %s, the pin says the plan named %s"
                                % (plan_rel, pms.get("index"),
                                   rec.get("primary_symbol")))
            if pms.get("index_asof") != rec.get("asof"):
                failures.append("%s asof %s, pinned %s"
                                % (plan_rel, pms.get("index_asof"), rec.get("asof")))
            print("  ✓ %s still names %s at %s - the mislabel is recorded, "
                  "not rewritten" % (plan_rel, pms.get("index"),
                                     pms.get("index_asof")))

    # 3. re-measure the index, if asked
    if live:
        sys.path.insert(0, str(REPO / "scripts"))
        import build_v2_signals as B
        with tempfile.TemporaryDirectory(prefix="w9_index_pin_") as td:
            B.INDEX_CACHE = Path(td) / "index_state.json"
            checks = []
            for market, want in (cur.items() if isinstance(cur, dict) else []):
                if not isinstance(want, dict) or "index_read" not in want:
                    continue
                checks.append((want["index_read"], want["index_asof"],
                               float(want["index_roc250_pct"]), market))
            checks.append((rec.get("primary_symbol"), rec.get("asof"),
                           float(rec.get("primary_reference_pct")),
                           "2026-12-04 primary"))
            checks.append((rec.get("published_reference_symbol"),
                           rec.get("asof"),
                           float(rec.get("published_reference_pct")),
                           "2026-12-04 published"))
            for sym, asof, want, label in checks:
                try:
                    up, asof_read, roc250, err, cached = B._read_index(
                        sym, asof=asof)
                except Exception as e:  # noqa: BLE001
                    failures.append("%s (%s): could not be re-measured: %s"
                                    % (sym, label, e))
                    continue
                if roc250 is None:
                    failures.append("%s (%s): re-measure returned nothing (%s)"
                                    % (sym, label, err))
                    continue
                got_pp = float(roc250) * 100
                ok = abs(got_pp - want) <= TOLERANCE_PP
                print("  %s %-8s asof %s: %.2f%% (pinned %.2f%%)"
                      % ("✓" if ok else "x", sym, asof_read, got_pp, want))
                if not ok:
                    failures.append("%s (%s): re-measured %.2f%%, pinned %.2f%%"
                                    % (sym, label, got_pp, want))

    print()
    if failures:
        print("  PIN DOES NOT HOLD:")
        for f in failures:
            print("    - %s" % f)
        return 1
    print("  the pin holds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
