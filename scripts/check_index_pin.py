#!/usr/bin/env python3
"""Index pin check - the 6.2% vs 7.3% question, answered mechanically.

WHAT THIS DOES
--------------
The 2026-12-04 plan published a 6.2% index reference and named SPY. The number
came from ^GSPC, because SPY's fetch failed that night. The number was right;
the label was wrong, and a wrong label cannot be checked afterwards by anybody.

So the readings are PINNED in research/2026-12-09-index-pin/pin.json with the
symbol, the asof and the window, and this script checks the pin against the
published payload, the frozen plan and (with --live) the index itself.

BLOCKING versus ADVISORY - WHY THE SPLIT
----------------------------------------
2026-12-09. The first version of this check compared the live payload with
the pinned snapshot (the 85-row SPY 6.6% build of 2026-12-07) and FAILED when
they differed. That was wrong in an expensive way: the next refresh is
SUPPOSED to change every one of those numbers, so the check would have
blocked every publish until somebody remembered to update the pin - a
publish-blocking trap that fires exactly when the site is doing its job.

So the split is:

  BLOCKING  - things that must never change:
    * the frozen 2026-12-04 record is still frozen (it still names SPY at
      2026-12-04; rewriting it would change the subject of the forward
      record)
    * every market in the payload carries its attribution: index_read,
      index_fallback, index_asof - the fix that makes a reading checkable
    * each market's rows carry exactly ONE index_roc250_pct value, so the
      payload is internally consistent
  ADVISORY  - things that are SUPPOSED to move:
    * how far the current reading has drifted from the pinned snapshot
    * what the index reads now, re-measured through the site's own reader
    * a vendor that throttled us (Yahoo answers 429 under a full refresh;
      that is a data failure, never a reason to call a market bearish and
      never a reason to block a publish)

--reconcile prints the drift table for the operator to pin again after a
refresh. It never blocks on the drift itself.

Exit 0 = the blocking properties hold. Exit 1 = one of them does not.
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


def _advisory(notes: list, text: str) -> None:
    notes.append(text)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    live = "--live" in argv
    reconcile = "--reconcile" in argv

    pin = json.loads(PIN.read_text(encoding="utf-8"))
    payload = json.loads(PAYLOAD.read_text(encoding="utf-8"))
    ms = payload.get("market_state") or {}
    signals = payload.get("signals") or []

    failures: list[str] = []
    advisory: list[str] = []
    print("Index pin check")
    print("  pin written   : %s" % pin.get("written"))
    print("  payload built : %s (receipt commit %s)"
          % ((payload.get("__receipt__") or {}).get("generated_at"),
             (payload.get("__receipt__") or {}).get("git_commit")))
    print()

    # --- BLOCKING 1: the frozen 2026-12-04 record is still frozen ------------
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
                failures.append("%s now names %s - the frozen record was "
                                "rewritten (it must stay %s)"
                                % (plan_rel, pms.get("index"),
                                   rec.get("primary_symbol")))
            elif pms.get("index_asof") != rec.get("asof"):
                failures.append("%s asof is %s, pinned %s - the frozen record "
                                "was rewritten"
                                % (plan_rel, pms.get("index_asof"), rec.get("asof")))
            else:
                print("  ✓ frozen record intact: %s still names %s at %s"
                      % (plan_rel, pms.get("index"), pms.get("index_asof")))

    # --- BLOCKING 2 + 3: attribution present, payload internally consistent --
    cur = pin.get("current_published") or {}
    for market, want in (cur.items() if isinstance(cur, dict) else []):
        if not isinstance(want, dict) or "index_read" not in want:
            continue
        got = ms.get(market) or {}
        missing = [f for f in ("index_read", "index_fallback", "index_asof")
                   if f not in got]
        if missing:
            failures.append("%s carries no attribution for %s - the reading "
                            "cannot be checked by anybody"
                            % (market, ", ".join(missing)))
            continue
        rows = [s for s in signals if s.get("market") == market]
        vals = sorted({round(float((s.get("context_labels") or {})
                                   .get("index_roc250_pct")), 4) for s in rows})
        if len(vals) != 1:
            failures.append("%s rows carry %d different index values (%s) - "
                            "the payload is not internally consistent"
                            % (market, len(vals), vals))
            continue
        print("  ✓ %s: read %s at %s (fallback=%s), %.1f%%, %d rows"
              % (market, got.get("index_read"), got.get("index_asof"),
                 got.get("index_fallback"), vals[0], len(rows)))

        # --- ADVISORY 1: drift from the pinned snapshot ---------------------
        if "index_roc250_pct" in want:
            pinned = round(float(want["index_roc250_pct"]), 4)
            if abs(vals[0] - pinned) > TOLERANCE_PP:
                _advisory(advisory,
                          "%s index reading moved: pinned %.1f%%, now %.1f%% "
                          "(asof %s vs pinned %s) - re-pin it"
                          % (market, pinned, vals[0], got.get("index_asof"),
                             want.get("index_asof")))
            else:
                print("    · %s reading unchanged from the pin (%.1f%%)"
                      % (market, vals[0]))
        for field, label in (("index_read", "symbol read"),
                              ("index_asof", "asof")):
            if field in want and got.get(field) != want[field]:
                _advisory(advisory,
                          "%s %s moved: pinned %s, now %s - re-pin it"
                          % (market, label, want[field], got.get(field)))

    # --- ADVISORY 2: re-measure the index ------------------------------------
    if live:
        sys.path.insert(0, str(REPO / "scripts"))
        try:
            import build_v2_signals as B
            with tempfile.TemporaryDirectory(prefix="w9_index_pin_") as td:
                B.INDEX_CACHE = Path(td) / "index_state.json"
                checks = []
                for market, want in (cur.items() if isinstance(cur, dict) else []):
                    if not isinstance(want, dict) or "index_read" not in want:
                        continue
                    checks.append((want["index_read"], want.get("index_asof"),
                                   float(want.get("index_roc250_pct", 0.0)),
                                   market))
                for sym, asof, want, label in (
                        (rec.get("primary_symbol"), rec.get("asof"),
                         float(rec.get("primary_reference_pct", 0.0)),
                         "2026-12-04 primary"),
                        (rec.get("published_reference_symbol"), rec.get("asof"),
                         float(rec.get("published_reference_pct", 0.0)),
                         "2026-12-04 published")):
                    checks.append((sym, asof, want, label))
                for sym, asof, want, label in checks:
                    if not sym or not asof:
                        continue
                    try:
                        _up, asof_read, roc250, err, _cached = B._read_index(
                            sym, asof=asof)
                    except Exception as e:  # noqa: BLE001
                        _advisory(advisory,
                                  "%s (%s): could not be re-measured: %s"
                                  % (sym, label, e))
                        continue
                    if roc250 is None:
                        # A vendor that throttled us is a DATA failure. It is
                        # recorded, and it never blocks a publish.
                        _advisory(advisory,
                                  "%s (%s): re-measure returned nothing (%s) - "
                                  "not verified, and not a reason to block"
                                  % (sym, label, err))
                        continue
                    got_pp = float(roc250) * 100
                    ok = abs(got_pp - want) <= TOLERANCE_PP
                    print("  %s %-8s asof %s: %.2f%% (pinned %.2f%%)"
                          % ("✓" if ok else "·", sym, asof_read, got_pp, want))
                    if not ok:
                        _advisory(advisory,
                                  "%s (%s): re-measured %.2f%%, pinned %.2f%% - "
                                  "re-pin it" % (sym, label, got_pp, want))
        except Exception as e:  # noqa: BLE001
            _advisory(advisory, "the index could not be re-measured: %s" % e)

    print()
    if advisory:
        print("  ADVISORY (recorded, never blocking):")
        for a in advisory:
            print("    - %s" % a)
        if reconcile:
            print()
            print("  RECONCILE: update research/2026-12-09-index-pin/pin.json "
                  "with the readings above, then re-run this check.")
    else:
        print("  no drift: the pin still matches what is published.")

    print()
    if failures:
        print("  BLOCKING FAILURES:")
        for f in failures:
            print("    - %s" % f)
        return 1
    print("  the blocking properties hold.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
