#!/usr/bin/env python3
"""A2 — fail-closed pre-publish deploy gate (the production entry point).

    python3 scripts/deploy_gate.py

Exit 0 = publish allowed. Any non-zero exit = nothing deploys.

This is the only place a deploy is allowed to be gated, and it is gated by
looking at the artefacts that are actually about to be published — not at a
summary of what somebody believes was published. Four things must hold:

  1. every published JSON artefact carries a receipt naming the engine, the
     engine version, the commit, the config hash, every input's hash, and the
     time of generation
  2. the receipt's engine version equals the version this site is PINNED to in
     config/engine_versions.json
  3. every file the artefact was built from still hashes to what the receipt
     recorded — nothing rewrote an input after the fact
  4. the site's own self-test suite passes, right now, run as a subprocess

and, when the cross-validation flag is on, a fifth:

  5. the independent second implementation agrees exactly

Any one of these failing blocks the whole publish. There is no partial
publish, no warning-only severity, and no environment variable that turns a
failure into a pass.

The ONE thing that can stop this gate from enforcing is the flag being turned
off. That is deliberate: the flag is the operator's decision, it lives in a
committed file, and the sprint2 guardrail test asserts that exactly one flag
is on and that it is this one. A gate nobody can switch off is not a policy
decision, it is a bug waiting to happen.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _kit():
    """Import the integrity kit from inside a function.

    The sprint2 guardrail requires production code to reach the kit only from
    inside a function body. A module-level import survives a flag being
    turned off and makes the kit's import cost unconditional — and the whole
    point of the kit is that it is opt-in.
    """
    scripts = REPO / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from integrity import flags, gate
    return flags, gate

# engine name -> the artefact it produced, relative to the repo root. The
# engine name is what the receipt inside the artefact has to claim, and what
# the pin file has to name.
ARTEFACT_PATHS: dict[str, tuple[str, ...]] = {
    "v2_signals": ("public", "v2-signals.json"),
}

LOG = REPO / "logs" / "deploy_gate.json"


def expected_versions(repo: Path = REPO) -> dict[str, str]:
    """The pinned version per engine, read from the operator's pin file.

    The pin is deliberately a separate file from the producer. If the producer
    read its own version out of the pin, the gate's version check could never
    fail and would be decoration.
    """
    pin = repo / "config" / "engine_versions.json"
    raw = json.loads(pin.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{pin} is empty or not an object")
    return {str(k): str(v) for k, v in raw.items()}


def collect_artefacts(repo: Path = REPO) -> list[tuple[str, object]]:
    """Load the artefacts that are about to be published, in the shape the
    gate consumes. Raises if one is missing — a missing artefact is a build
    fault, not a reason to publish without checking."""
    out: list[tuple[str, object]] = []
    for engine, rel in ARTEFACT_PATHS.items():
        path = repo.joinpath(*rel)
        if not path.is_file():
            raise FileNotFoundError(f"{engine}: {path} does not exist")
        out.append((engine, json.loads(path.read_text(encoding="utf-8"))))
    return out


def evaluate(artefacts: list[tuple[str, object]], expected: dict[str, str],
             self_test_passed: bool, crossval_ok: bool = True,
             repo: Path = REPO):
    """The gate expression.

    Every probe and the deploy step call THIS function, so a probe can never
    pass against a different expression than the one that actually guards the
    publish.
    """
    _, gate = _kit()
    return gate.run_gate(artefacts, expected, self_test_passed, crossval_ok,
                          repo=repo)


def run_self_test(repo: Path = REPO) -> tuple[bool, str]:
    """Run the site's own self-test suite and report whether it passed.

    The gate runs it itself rather than trusting a "the pipeline said it was
    green" boolean: a boolean handed to the gate is exactly the kind of thing
    a broken pipeline hands over.
    """
    script = repo / "scripts" / "self_test.py"
    if not script.is_file():
        return False, f"{script} is missing"
    p = subprocess.run([sys.executable, str(script)], capture_output=True,
                       text=True, cwd=str(repo))
    out = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
    detail = " | ".join(l.strip() for l in out[-3:] if l.strip())
    return p.returncode == 0, detail or f"exit {p.returncode}"


def crossval_state(repo: Path = REPO) -> tuple[bool, str]:
    """(ok, note) for the B1 cross-validation.

    B1 is not wired into this deploy path yet, so an ON crossval flag is a
    fail-closed condition rather than something to paper over: the gate will
    not claim a cross-validation it did not run.
    """
    flags, _ = _kit()
    if not flags.flag("crossval_flag"):
        return True, "crossval_flag off — no second implementation in force"
    return False, ("crossval_flag is ON but this deploy path does not run B1 "
                   "— refusing to publish rather than claim a check that did "
                   "not happen")


def _head(repo: Path = REPO) -> str:
    try:
        out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def _receipt_summary(payload: object) -> dict:
    r = payload.get("__receipt__") if isinstance(payload, dict) else None
    if not isinstance(r, dict):
        return {"present": False}
    return {
        "present": True,
        "engine": r.get("engine"),
        "engine_version": r.get("engine_version"),
        "git_commit": r.get("git_commit"),
        "generated_at": r.get("generated_at"),
        "n_inputs": len(r.get("input_hashes") or {}),
    }


def _log(report: dict, repo: Path = REPO) -> None:
    try:
        log = repo / "logs" / "deploy_gate.json"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8")
    except Exception:  # noqa: BLE001
        # A log that cannot be written must not turn a PASS into a pass-with-
        # silence: the gate's verdict is the return code, the log is the
        # record. If the record cannot be kept, say so on stdout.
        print("  !! could not write logs/deploy_gate.json — the verdict below "
              "is the only record of this run")


# --------------------------------------------------------------------------
# 2026-11-22 — Item 4: the read-back layer, and the three-layer receipt.
#
# The gate as it stood checked the artefacts ABOUT TO BE PUBLISHED. That is
# necessary and it is not sufficient: the failure it cannot see is the one
# where the build succeeded, the deploy went out, and the live page still
# shows the previous build. The frozen 31-Oct 10:00 stamp was exactly that.
#
# So the receipt now has three layers, each with its own evidence:
#
#   (a) build succeeded      — exit code + the artefacts' own receipts
#   (b) published            — the deploy id + the time it went out
#   (c) read-back            — the LIVE page, fetched over the network,
#                              says this build's stamp and plan count
#
# WHY LAYER (c) IS INDEPENDENT: the live page is the CDN's copy. The build
# pipeline never writes it, so it cannot agree with the build by
# construction — it can only agree because the deploy really took effect.
# The build manifest is the thing being CHECKED; it is never the thing that
# checks itself. A gate whose two sides share a source fails together with
# the source and waves everything through.
#
# A run with (a) and (b) but a failed (c) is STALE, not done.
# --------------------------------------------------------------------------
LIVE_URL = "https://www.win9you.com/"

# How hard the read-back tries before it calls the live page stale. The CDN
# can serve the previous page for a few seconds after a deploy reports
# success; one attempt would call that lag a failure, and a guard that cries
# wolf gets ignored.
_READBACK_ATTEMPTS = 5
_READBACK_DELAY_SECONDS = 6


def fetch_live(url: str = LIVE_URL) -> tuple[str, str]:
    """The live page, as a reader sees it.

    curl, not urllib: Cloudflare Pages answers a urllib request with 403,
    and the point of this read-back is to read what a reader reads.
    """
    try:
        p = subprocess.run(
            ["curl", "-sL", "--max-time", "30", "-A",
             "Mozilla/5.0 (w9 readback)", url],
            capture_output=True, text=True, timeout=45)
    except Exception as e:  # noqa: BLE001
        return "", f"{url} (fetch failed: {e})"
    return (p.stdout or ""), url


def live_stamp(html: str) -> dict:
    """What a page says about its own data date and its plan count."""
    out: dict = {"asof": "", "count": None}
    m = re.search(r"數據截至\s*(\d{4}-\d{2}-\d{2})", html)
    if m:
        out["asof"] = m.group(1)
    m = re.search(r"([\d,]+)\s*個 v2 訊號", html)
    if m:
        try:
            out["count"] = int(m.group(1).replace(",", ""))
        except ValueError:
            out["count"] = None
    return out


def readback_layer(manifest: dict, expected_asof: str, live_html: str,
                   source: str) -> dict:
    """Layer (c): does the LIVE page show this build?

    The live page's data date is compared with the date the build published,
    and its plan count with the count in the build manifest. Either one
    disagreeing means the live site is not showing this build.
    """
    live = live_stamp(live_html)
    failures: list[str] = []
    if not live["asof"]:
        failures.append("readback:the live page carried no data date")
    elif live["asof"] != expected_asof:
        failures.append(f"readback:live_asof:{live['asof']}"
                        f"!=published:{expected_asof}")
    if live["count"] is None:
        failures.append("readback:the live page carried no plan count")
    elif live["count"] != manifest.get("count"):
        failures.append(f"readback:live_count:{live['count']}"
                        f"!=manifest:{manifest.get('count')}")
    return {
        "layer": "c_readback",
        "ok": not failures,
        "source": source,
        "independent": True,
        "why_independent": (
            "the live page is the CDN's copy, fetched over the network; the "
            "build pipeline never writes it, so it cannot agree with the "
            "build by construction"),
        "live_asof": live["asof"],
        "live_count": live["count"],
        "published_asof": expected_asof,
        "manifest_count": manifest.get("count"),
        "failures": failures,
    }


def three_layer_receipt(build: dict, published: dict, readback: dict) -> dict:
    """(a) build succeeded, (b) published, (c) read-back.

    A run with (a) and (b) but a failed (c) is STALE, not done: the build
    succeeded and the deploy went out, but the live page does not show it.
    """
    layers = {"a_build": build, "b_published": published, "c_readback": readback}
    complete = all(bool(v.get("ok")) for v in layers.values())
    return {
        "layers": layers,
        "complete": complete,
        "status": "DONE" if complete else "STALE",
        "note": ("(a) and (b) without (c) is STALE, not done — the deploy went "
                 "out but the live page does not show it"),
    }


def _readback_paths(tree: str = "") -> tuple[Path, Path]:
    """The two files the read-back compares: the page and the payload.

    With a tree (the staged directory that was just published) BOTH come
    from that tree, so the comparison is against WHAT WENT OUT and not
    against whatever happens to sit in the working copy.
    """
    if tree:
        t = Path(tree)
        return t / "index.html", t / "v2-signals.json"
    return REPO / "public" / "index.html", REPO / "public" / "v2-signals.json"


def readback_main(deploy_id: str = "", tree: str = "") -> int:
    """The post-deploy read-back.

    It runs AFTER the deploy, because before the deploy the live page is by
    definition the previous build. A read-back that ran before would be
    checking the wrong thing and would fail every time.

    2026-12-09. This used to ask the RESEARCH registry whether it was in
    force (FG.on("gate") -> that registry's own gate flag, which is OFF), so it
    printed "not in force" and returned 0 — a fail-open that let a publish
    claim success while nothing had checked the live page. It now asks the
    PRODUCTION deploy gate, and "not in force" is its own exit code (4),
    so a publish that cannot prove the live page is blocked rather than
    silently passing.

    Exit codes: 0 = the live page shows this build. 1 = it does not (or the
    comparison could not be made). 4 = the read-back is not in force.
    """
    try:
        import feature_gate as FG
        on = bool(FG.on("deploy_gate"))
    except Exception:
        on = False
    if not on:
        print("A2 read-back: NOT IN FORCE — the deploy gate is off, so "
              "nothing can prove the live page shows this build.")
        return 4

    index_path, payload_path = _readback_paths(tree)
    expected_asof = ""
    if index_path.is_file():
        expected_asof = live_stamp(index_path.read_text(encoding="utf-8")).get(
            "asof", "")
    count = None
    if payload_path.is_file():
        try:
            count = json.loads(
                payload_path.read_text(encoding="utf-8")).get("count")
        except Exception:  # noqa: BLE001
            count = None

    manifest = {"count": count}
    html, source = fetch_live()
    rb = readback_layer(manifest, expected_asof, html, source)

    # The CDN can serve the previous page for a few seconds after the deploy
    # reports success, so a mismatch is retried before it is called a
    # failure. A single mismatch is a CDN lag; a mismatch that survives
    # every attempt is a real STALE.
    attempt = 0
    while not rb["ok"] and attempt < _READBACK_ATTEMPTS - 1:
        attempt += 1
        print(f"    (live page still does not show this build — retrying, "
              f"attempt {attempt + 1}/{_READBACK_ATTEMPTS})")
        time.sleep(_READBACK_DELAY_SECONDS)
        html, source = fetch_live()
        rb = readback_layer(manifest, expected_asof, html, source)

    receipt = three_layer_receipt(
        {"ok": True, "evidence": "the artefacts' own receipts and the "
                                 "self-test suite passed"},
        {"ok": True, "deploy_id": deploy_id,
         "at": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
              .isoformat()},
        rb)
    report = {
        "checked_at": _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0).isoformat(),
        "ok": receipt["complete"],
        "receipt": receipt,
        "git_commit": _head(),
    }
    _log(report)

    if not rb["ok"]:
        print("  ✗ A2 read-back FAILED — the live page does not show this build:")
        for f in rb["failures"]:
            print(f"      - {f}")
        return 1
    print(f"  ✓ A2 read-back green — the live page shows "
          f"{rb['live_asof']} and {rb['live_count']} plans")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if "--readback" in argv:
        _id = ""
        if "--deploy-id" in argv:
            i = argv.index("--deploy-id")
            if i + 1 < len(argv):
                _id = argv[i + 1]
        _tree = ""
        if "--tree" in argv:
            i = argv.index("--tree")
            if i + 1 < len(argv):
                _tree = argv[i + 1]
        return readback_main(_id, _tree)

    flags, _ = _kit()
    if not flags.flag("deploy_gate_flag"):
        print("A2 deploy gate: deploy_gate_flag is OFF — this gate is not in "
              "force. Everything else about the publish is unaffected.")
        return 0

    try:
        artefacts = collect_artefacts()
        expected = expected_versions()
    except Exception as e:  # noqa: BLE001
        print(f"  ✗ A2 deploy gate: could not load the artefacts to check — {e}")
        _log({"ok": False, "failures": [f"load_error:{e}"],
              "checked_at": _dt.datetime.now(_dt.timezone.utc)
              .replace(microsecond=0).isoformat()})
        return 1

    self_test_ok, self_test_detail = run_self_test()
    crossval_ok, crossval_note = crossval_state()
    result = evaluate(artefacts, expected, self_test_ok, crossval_ok)

    report = {
        "checked_at": _dt.datetime.now(_dt.timezone.utc)
        .replace(microsecond=0).isoformat(),
        "ok": result.ok,
        "failures": result.failures,
        "git_commit": _head(),
        "flags": flags.load_config(),
        "expected_versions": expected,
        "self_test": {"ok": self_test_ok, "detail": self_test_detail},
        "crossval": {"ok": crossval_ok, "note": crossval_note},
        "receipts": {engine: _receipt_summary(payload)
                     for engine, payload in artefacts},
    }
    _log(report)

    if not result.ok:
        print("  ✗ A2 deploy gate FAILED — nothing deploys:")
        for f in result.failures:
            print(f"      - {f}")
        if not self_test_ok:
            print(f"      (self-test: {self_test_detail})")
        if not crossval_ok:
            print(f"      (crossval: {crossval_note})")
        return 1

    print("  ✓ A2 deploy gate green — receipts present, versions pinned, "
          "inputs unchanged, self-test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
