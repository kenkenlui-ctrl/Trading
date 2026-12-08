#!/usr/bin/env python3
"""The publish chain - one run, one verdict, one log.

LAYERS
------
  pre   1. receipt audit - every input the payload was built from is named
                          in the receipt, and still hashes to what the
                          receipt recorded
        2. index pin    - the attribution (index_read / index_fallback /
                          index_asof) is present and the frozen 2026-12-04
                          record is intact. Drift from the pinned snapshot is
                          RECORDED, not fatal: the next refresh is supposed to
                          move those numbers.
        3. deploy gate  - receipts present, engine version pinned, inputs
                          unchanged, the site's self-test passed

  post  1. receipt audit - the same, re-run after the deploy
        2. index pin    - the same, re-run after the deploy
        3. read-back    - the LIVE page, fetched over the network, shows this
                          build's data date and plan count

WHY ONE COMMAND
---------------
Until 2026-12-09 these were four things a human had to remember to run, and
the question they were really asking - "is the live site right?" - had no
single answer to point at. The publish path now runs the chain itself, writes
one receipt, and prints one verdict.

FAIL-CLOSED
-----------
A layer that fails blocks the publish. The read-back has its own exit code
for "not in force" (4), and that is NOT a pass: a publish that cannot prove
the live page is not a publish that proved anything.

NOT WRITING INTO THE TREE
-------------------------
The receipt audit is run WITHOUT --write on purpose. The audit artefact is a
committed research file; regenerating it during a publish would leave the
working tree dirty for no reason.

Exit 0 = every layer green. Exit 1 = a layer failed.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOG = REPO / "logs" / "publish_chain.json"
PY = sys.executable


def blocking_ok(code: int) -> bool:
    """Only 0 is a pass.

    The read-back returns 4 when it is not in force, and that must not be
    read as "nothing to report": a publish that cannot prove the live page
    has proved nothing.
    """
    return code == 0


def _tail(text: str, n: int = 3) -> str:
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    return " | ".join(lines[-n:]) if lines else ""


def run_layer(name: str, cmd: list, blocking: bool = True) -> dict:
    """One layer, run as a subprocess, with its verdict kept."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO),
                           timeout=1800)
        code = p.returncode
        out = (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        code, out = 99, str(e)
    ok = blocking_ok(code)
    return {
        "layer": name,
        "ok": ok,
        "blocking": blocking,
        "exit_code": code,
        "detail": _tail(out),
    }


def layer_commands(phase: str, tree: str, deploy_id: str) -> list:
    base = [PY, "scripts/audit_a2_receipt.py"]
    pin = [PY, "scripts/check_index_pin.py"]
    if phase == "pre":
        return [
            ("receipt_audit", base),
            ("index_pin", pin),
            ("deploy_gate", [PY, "scripts/deploy_gate.py"]),
        ]
    rb = [PY, "scripts/deploy_gate.py", "--readback"]
    if tree:
        rb += ["--tree", tree]
    if deploy_id:
        rb += ["--deploy-id", deploy_id]
    return [
        ("receipt_audit", base),
        ("index_pin", pin),
        ("read_back", rb),
    ]


def _write_log(phase: str, layers: list, ok: bool) -> None:
    try:
        data = {}
        if LOG.is_file():
            try:
                data = json.loads(LOG.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                data = {}
        data[phase] = {
            "at": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
            "ok": ok,
            "layers": layers,
        }
        data["git_commit"] = _head()
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        print("  !! could not write logs/publish_chain.json: %s" % e)


def _head() -> str:
    try:
        p = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        if p.returncode == 0:
            return (p.stdout or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="the publish chain")
    ap.add_argument("--phase", choices=("pre", "post"), required=True)
    ap.add_argument("--tree", default="")
    ap.add_argument("--deploy-id", default="")
    args = ap.parse_args(list(sys.argv[1:] if argv is None else argv))

    layers = []
    for name, cmd in layer_commands(args.phase, args.tree, args.deploy_id):
        res = run_layer(name, cmd)
        layers.append(res)
        print("  %s %-14s %s" % ("PASS" if res["ok"] else "FAIL", name,
                                 res["detail"]))
    ok = all(l["ok"] for l in layers)
    _write_log(args.phase, layers, ok)
    print()
    print("  chain %s: %s (%d/%d layers)"
          % (args.phase, "GREEN" if ok else "RED",
             sum(1 for l in layers if l["ok"]), len(layers)))
    print("  log: logs/publish_chain.json")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
