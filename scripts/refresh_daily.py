#!/usr/bin/env python3
"""
End-to-end daily refresh pipeline (Owner request 2026-06-27).

Runs once per calendar day (lazily triggered by Streamlit sidebar button OR
manual cron / shell), in this order:

  1. Regen HK universe (top 200 by 20d avg turnover, drop <50M HKD)
  2. Prune DB: DELETE daily_report rows where code not in current universe
     (so stale low-turnover codes like 0732.HK don't pollute future dashboards)
  3. Analyze all HK + US codes (full pipeline, takes ~10 min)
  4. Rebuild static dashboard (public/) — 9 filter variants per date + index
  5. Stage + commit this pipeline's own output LOCALLY (it never pushes;
     publishing is a human decision: git push origin <branch>)

Idempotent: safe to re-run; each step no-ops if already done today.

Usage:
    python3 scripts/refresh_daily.py            # full refresh
    python3 scripts/refresh_daily.py --skip-analyze   # skip analysis (DB-clean + static only)
    python3 scripts/refresh_daily.py --skip-push      # skip the publish step entirely
    python3 scripts/refresh_daily.py --dry-run        # print steps without executing
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

UNIVERSE_FILE = PROJECT_ROOT / "hk_universe_200.json"
DB_PATH = PROJECT_ROOT / "data" / "dsa_hk.db"


def log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def run(cmd: list[str], cwd: Path | str | None = None, timeout: int = 1800) -> int:
    """Run a subprocess, print stdout/stderr live, return exit code."""
    log(f"$ {' '.join(cmd)}")
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd or PROJECT_ROOT,
            capture_output=False,  # stream
            timeout=timeout,
        )
        return result.returncode
    except subprocess.TimeoutExpired:
        log(f"  ✘ TIMEOUT after {timeout}s")
        return 124
    except FileNotFoundError as e:
        log(f"  ✘ command not found: {e}")
        return 127


def step_regen_hk_universe(dry: bool) -> bool:
    """Step 1: refresh hk_universe_200.json from candidate pool."""
    log("━━━ Step 1/5: Regen HK universe (top 200 by 20d turnover) ━━━")
    if dry:
        log("  (dry-run) would run: python3 scripts/regen_hk_universe.py")
        return True
    rc = run([sys.executable, "scripts/regen_hk_universe.py"])
    if rc != 0:
        log(f"  ✘ regen failed rc={rc}")
        return False
    if not UNIVERSE_FILE.exists():
        log(f"  ✘ {UNIVERSE_FILE.name} not written")
        return False
    log(f"  ✓ universe size: {len(json.loads(UNIVERSE_FILE.read_text()))} codes")
    return True


def step_prune_db(dry: bool) -> bool:
    """Step 2: DELETE daily_report rows where code not in current universe.

    Rationale: 0732.HK had 2.4M HKD turnover (Owner complaint 2026-06-27) — too
    thin for day-trade entry/exit. After regen dropped it from universe, old
    reports still polluted DB. We mirror the universe whitelist into daily_report.
    """
    log("━━━ Step 2/5: Prune DB (drop reports for codes not in universe) ━━━")
    if not UNIVERSE_FILE.exists():
        log(f"  ✘ {UNIVERSE_FILE.name} missing — run step_regen_hk_universe first")
        return False
    universe = set(json.loads(UNIVERSE_FILE.read_text()))

    # Read DB
    import sqlite3
    db = sqlite3.connect(str(DB_PATH))
    cur = db.execute("SELECT DISTINCT code FROM daily_report WHERE code LIKE '%.HK'")
    db_hk_codes = {row[0] for row in cur.fetchall()}
    db.close()

    stale = sorted(db_hk_codes - universe)
    log(f"  Universe HK: {len(universe)} codes")
    log(f"  DB HK codes: {len(db_hk_codes)} codes")
    log(f"  Stale (in DB, not in universe): {len(stale)} → {stale[:10]}{'...' if len(stale) > 10 else ''}")

    if not stale:
        log("  ✓ nothing to prune")
        return True
    if dry:
        log("  (dry-run) would DELETE")
        return True

    db = sqlite3.connect(str(DB_PATH))
    placeholders = ",".join("?" for _ in stale)
    cur = db.execute(
        f"DELETE FROM daily_report WHERE code IN ({placeholders})",
        stale,
    )
    deleted = cur.rowcount
    db.commit()
    db.close()
    log(f"  ✓ DELETED {deleted} reports for {len(stale)} stale codes")
    return True


def step_analyze(dry: bool) -> bool:
    """Step 3: analyze all HK + US tickers (takes ~10 min)."""
    log("━━━ Step 3/5: Analyze HK + US tickers (~10 min) ━━━")
    if dry:
        log("  (dry-run) would run: python3 -m src.pipeline analyze")
        return True
    rc = run(
        [sys.executable, "-m", "src.pipeline", "analyze"],
        timeout=1800,  # 30 min hard cap
    )
    if rc != 0:
        log(f"  ✘ analyze failed rc={rc}")
        return False
    log(f"  ✓ analyze complete rc={rc}")
    return True


def step_build_static(dry: bool) -> bool:
    """Step 4: rebuild public/ HTML for Cloudflare Pages."""
    log("━━━ Step 4/5: Build static HTML dashboard ━━━")
    if dry:
        log("  (dry-run) would run: python3 scripts/build_static.py --all --index --static-pages")
        return True
    rc = run([sys.executable, "scripts/build_static.py", "--all", "--index", "--static-pages"])
    if rc != 0:
        log(f"  ✘ build_static failed rc={rc}")
        return False
    log("  ✓ static dashboard built")
    return True


# The paths this pipeline owns. Nothing else is ever staged by it: a build
# commit that carries unrelated work is how unreviewed commits travel to the
# remote.
PUBLISH_PATHS = ["hk_universe_200.json", "public/"]


def _git(*args: str) -> tuple[int, str]:
    """Run a git command and capture what it says.

    run() streams and returns only the exit code; these checks have to READ
    git's answer - the branch, how many commits are not on the remote - so
    they need the output.
    """
    p = subprocess.run(["git", *args], cwd=str(PROJECT_ROOT),
                       capture_output=True, text=True)
    return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()


def step_publish(dry: bool) -> bool:
    """Step 5: stage this pipeline's own output and commit it LOCALLY.

    It used to run `git add -A`, commit, and `git push origin main`, and
    both halves of that were wrong, and both were live:

      1. `--skip-push` was parsed but never honoured - the skip map carried
         `--skip-analyze` and nothing else - so the web UI's button, which
         does pass `--skip-push`, pushed to main anyway. That was the one
         place in this repository where a click in a browser could publish
         whatever happened to be in the working tree, including commits
         nobody had reviewed yet.
      2. `git add -A` staged everything, so a build commit could carry
         unrelated work with it.

    Now the step stages only the paths this pipeline owns, commits on the
    current branch, and NEVER pushes. It refuses to commit on main, and it
    refuses to commit at all while the branch has commits that are not on
    the remote: a build stacked on unreviewed commits is exactly how
    unreviewed commits reach the remote. Publishing is a human decision:

        git push origin <branch>

    Cloudflare Pages deploys from the branch that is pushed, so nothing goes
    live until somebody runs that command.
    """
    log("━━━ Step 5/5: Stage + commit this pipeline's output (local only) ━━━")
    if dry:
        log("  (dry-run) would stage " + " ".join(PUBLISH_PATHS) + " and commit")
        log("  (dry-run) would NOT push - publish is a human decision")
        return True

    rc, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    branch = branch.strip()
    log(f"  branch: {branch}")
    if branch in ("main", "master"):
        log("  ✘ 唔會喺 main 上 commit - publish 要喺 feature branch 上人手做")
        return False

    rc, out = _git("rev-list", "--count", "@{u}..HEAD")
    if rc != 0:
        log("  ✘ 呢個分支冇 upstream，唔知邊啲 commit 未 push - 呢一步唔 commit")
        return True
    unpushed = out.strip()
    if unpushed and int(unpushed) > 0:
        log(f"  ✘ 呢個分支有 {unpushed} 個未 push 嘅 commit - 呢一步唔會喺上面 commit")
        log("    （build 已經做咗；publish 要人手 review 同 push）")
        return True

    rc, _ = _git("add", "--", *PUBLISH_PATHS)
    if rc != 0:
        log("  ✘ git add failed")
        return False

    rc, _ = _git("diff", "--cached", "--quiet")
    if rc == 0:
        log("  ✓ nothing to commit (the build changed nothing tracked)")
        return True

    today = datetime.now().strftime("%Y-%m-%d")
    msg = f"Daily refresh {today}: regen + analyze + static rebuild"
    rc, _ = _git("commit", "-m", msg)
    if rc != 0:
        log("  ✘ git commit failed")
        return False
    log("  ✓ committed (local only - 呢一步唔會 push)")
    log(f"    publish 要人手做： git push origin {branch}")
    return True



def main() -> int:
    parser = argparse.ArgumentParser(description="Daily refresh pipeline")
    parser.add_argument("--skip-analyze", action="store_true", help="Skip Step 3 (analysis)")
    parser.add_argument("--skip-push", action="store_true",
                        help="Skip Step 5 (the publish step; it commits locally "
                             "and never pushes)")
    parser.add_argument("--dry-run", action="store_true", help="Print steps without executing")
    parser.add_argument(
        "--only",
        choices=["regen", "prune", "analyze", "build", "publish", "push"],
        help="Run only one step (for debugging)",
    )
    args = parser.parse_args()

    t0 = time.time()
    log("=" * 60)
    log("Leeks Terminal · Daily Refresh Pipeline")
    log("=" * 60)

    steps = [
        ("regen", step_regen_hk_universe),
        ("prune", step_prune_db),
        ("analyze", step_analyze),
        ("build", step_build_static),
        ("publish", step_publish),
    ]

    # --skip-push used to be parsed and then ignored: the skip map carried
    # --skip-analyze and nothing else, so the web UI's button - which does
    # pass --skip-push - ran the publish step anyway, which is how the
    # button ended up pushing origin/main. The step no longer pushes at
    # all; this map honours the flag as well, so the two agree.
    skip_map = {
        "analyze": args.skip_analyze,
        "publish": args.skip_push,
    }
    skip_flags = {"analyze": "--skip-analyze", "publish": "--skip-push"}

    # "push" stays as an alias for "publish" so old invocations keep working.
    only_alias = {"push": "publish"}

    failed = []
    for name, fn in steps:
        if args.only and only_alias.get(args.only, args.only) != name:
            continue
        if skip_map.get(name):
            log(f"━━━ Step {name}: SKIPPED ({skip_flags.get(name, '--skip-' + name)}) ━━━")
            continue
        if not fn(args.dry_run):
            failed.append(name)
            log(f"  ✘ step {name} failed — aborting pipeline")
            break

    elapsed = time.time() - t0
    log("=" * 60)
    if failed:
        log(f"✘ FAILED at step: {failed[0]} ({elapsed:.1f}s)")
        return 1
    log(f"✓ All steps done ({elapsed:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
