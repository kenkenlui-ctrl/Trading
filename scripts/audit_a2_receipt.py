#!/usr/bin/env python3
"""A2 receipt audit - every input named, hashed and checked.

WHAT THIS DOES
--------------
The A2 receipt inside public/v2-signals.json lists every file the payload was
computed from, hashed. Two properties make that list worth something:

  1. it names EVERY input, not only the data - a receipt that hashed the
     data but not the engine would still pass after somebody edited the
     engine
  2. every input it names still hashes to what the receipt recorded - an
     input that changed after the build is an input the receipt cannot speak
     for

This script checks both, mechanically, and writes the answer to
research/2026-12-09-a2-receipt-audit/ so the answer can be read without
running anything.

THE 459 INPUTS ARE TWO THINGS
------------------------------
  446 data files  - the OHLC series of the markets the payload covers
                    (244 us200 + 202 jp200)
   13 code/config  - the engine that computed the payload and the config it
                    read. This is the part that was never itemised in a
                    report, so it is written out one by one here.

WHAT IS NOT AN INPUT
--------------------
public/hk200/ohlc/*.json (257 files) is NOT an input of this payload. The
payload's markets are us200 and jp200 (INCLUDE_HK is False - hk200 was
measured at -8.1pp/yr against equal weight at the cost this site assumes),
so the hk200 series was never read to produce it. Listing them would claim a
dependency that does not exist.

Exit 0 = the receipt is complete and nothing drifted. Exit 1 = it is not.
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "research" / "2026-12-09-a2-receipt-audit"
PAYLOAD = REPO / "public" / "v2-signals.json"


def _key(path: Path, repo: Path = REPO) -> str:
    try:
        return str(path.relative_to(repo))
    except ValueError:
        return str(path)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    write = "--write" in argv

    sys.path.insert(0, str(REPO / "scripts"))
    from integrity.hashing import file_sha256
    import build_v2_signals as B

    payload = json.loads(PAYLOAD.read_text(encoding="utf-8"))
    receipt = payload.get("__receipt__") or {}
    recorded = dict(receipt.get("input_hashes") or {})
    markets = list((payload.get("rules") or {}).get("markets") or [])

    computed = {}
    for p in B.integrity_inputs(markets):
        computed[_key(p)] = p

    rows = []
    for key in sorted(computed):
        now = file_sha256(computed[key]) if computed[key].is_file() else "MISSING"
        rec = recorded.get(key)
        if rec is None:
            status = "NOT_LISTED"
        elif rec != now:
            status = "DRIFTED"
        else:
            status = "OK"
        category = "data_ohlc" if "/ohlc/" in key else "code_config"
        rows.append({
            "path": key,
            "category": category,
            "sha256_recorded": rec or "",
            "sha256_now": now,
            "status": status,
        })

    extra = sorted(set(recorded) - set(computed))
    code_rows = [r for r in rows if r["category"] == "code_config"]
    data_rows = [r for r in rows if r["category"] == "data_ohlc"]
    not_listed = [r for r in rows if r["status"] == "NOT_LISTED"]
    drifted = [r for r in rows if r["status"] == "DRIFTED"]

    print("A2 receipt audit")
    print("  receipt engine      : %s %s" % (receipt.get("engine"),
                                             receipt.get("engine_version")))
    print("  receipt git_commit  : %s" % receipt.get("git_commit"))
    print("  receipt generated_at: %s" % receipt.get("generated_at"))
    print("  payload markets     : %s" % markets)
    print("  inputs recorded     : %d" % len(recorded))
    print("  inputs computed     : %d" % len(computed))
    print("  data (ohlc)         : %d" % len(data_rows))
    print("  code + config       : %d" % len(code_rows))
    print("  NOT listed          : %d" % len(not_listed))
    print("  DRIFTED             : %d" % len(drifted))
    print("  listed but not computed: %d" % len(extra))
    print()
    print("  the %d code/config inputs, one by one:" % len(code_rows))
    for r in code_rows:
        print("    %-34s %s" % (r["path"], r["sha256_now"][:16]))
    if extra:
        print()
        print("  recorded but not an input of this payload:")
        for k in extra:
            print("    %s" % k)

    ok = not not_listed and not drifted and not extra

    if write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        with (OUT_DIR / "inputs.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["path", "category",
                                               "sha256_recorded", "sha256_now",
                                               "status"])
            w.writeheader()
            for r in rows:
                w.writerow(r)
        audit = {
            "schema": "w9.a2_receipt_audit/1",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "receipt": {k: v for k, v in receipt.items() if k != "input_hashes"},
            "markets": markets,
            "counts": {
                "recorded": len(recorded),
                "computed": len(computed),
                "data_ohlc": len(data_rows),
                "code_config": len(code_rows),
                "not_listed": len(not_listed),
                "drifted": len(drifted),
                "recorded_but_not_computed": len(extra),
            },
            "code_config_inputs": [
                {"path": r["path"], "sha256": r["sha256_now"], "status": r["status"]}
                for r in code_rows
            ],
            "not_listed": [r["path"] for r in not_listed],
            "drifted": [r["path"] for r in drifted],
            "recorded_but_not_computed": extra,
            "ok": ok,
        }
        (OUT_DIR / "receipt.json").write_text(
            json.dumps(audit, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")
        print()
        print("  wrote %s" % (OUT_DIR / "receipt.json").relative_to(REPO))
        print("  wrote %s" % (OUT_DIR / "inputs.csv").relative_to(REPO))

    print()
    print("  verdict: %s" % ("COMPLETE and UNCHANGED" if ok
                            else "NOT COMPLETE - see the lists above"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
