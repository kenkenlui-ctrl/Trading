#!/bin/bash
# =========================================================
# deploy_site_tree.sh — stage a site tree and publish it to Cloudflare Pages
#
# Usage:
#   bash scripts/deploy_site_tree.sh <tree>
#
#   <tree>   the directory to publish. A relative path is resolved against the
#            repository root, so it works from anywhere:
#              bash scripts/deploy_site_tree.sh public
#              bash scripts/deploy_site_tree.sh deploy_candidates/data-only/public
#
# The tree is staged to a timestamped directory under /tmp with exactly the
# rules refresh.sh has always used — the same exclusions, the same two prune
# passes, the same wrangler invocation, the same project name, the same
# account id — and then published.
#
# 2026-12-08: this block used to live inside refresh.sh, which meant that
# publishing anything other than public/ meant hand-editing refresh.sh. On
# that day the data-only candidate tree was published that way: the staging
# block was pulled out with sed and pointed at a different source directory,
# and the first attempt staged ZERO files because STAGE had not been
# exported. A script removes both mistakes — the rules live in one place, and
# the tree to publish is an argument instead of an edit.
#
# The API token is read from the repository's .env (gitignored, mode 600) and
# is never printed, echoed or written to a log. It reaches wrangler as an
# environment variable and nothing else.
#
# W9_DEPLOY_DRYRUN=1 stages the tree and prints the staging summary WITHOUT
# publishing anything — for proving the staging rules on a tree that must
# not go live.
# =========================================================
set -eo pipefail

# The repository root, resolved from this script's own location, so the tree
# argument can be given relative to the repository no matter where the command
# is typed from. $0 is made absolute first, because a relative path would
# otherwise be resolved against the caller's directory, not the repository's.
_self="$0"
case "$_self" in
  /*) ;;
  *)  _self="$PWD/$_self" ;;
esac
REPO_ROOT="$(cd "$(dirname "$_self")/.." && pwd)"

# --- Which tree are we publishing? ------------------------------------------
# A relative path is resolved against the repository root, so the command is
# the same whether it is typed from the repository root or from anywhere else.
SRC_ARG="${1:-}"
if [ -z "$SRC_ARG" ]; then
  echo "  ✗ no tree given — nothing was deployed" >&2
  echo "    usage: bash scripts/deploy_site_tree.sh <tree>" >&2
  echo "    e.g.   bash scripts/deploy_site_tree.sh deploy_candidates/data-only/public" >&2
  exit 2
fi
case "$SRC_ARG" in
  /*) SRC="$SRC_ARG" ;;
  *)  SRC="$REPO_ROOT/$SRC_ARG" ;;
esac
if [ ! -e "$SRC" ]; then
  echo "  ✗ tree does not exist: $SRC — nothing was deployed" >&2
  exit 2
fi
if [ ! -d "$SRC" ]; then
  echo "  ✗ tree is not a directory: $SRC — nothing was deployed" >&2
  exit 2
fi
# An empty tree is refused: publishing it would replace the live site with
# nothing, and wrangler would happily report success.
if [ "$(find "$SRC" -type f | wc -l | tr -d ' ')" -eq 0 ]; then
  echo "  ✗ tree is empty (no files): $SRC — nothing was deployed" >&2
  exit 2
fi

# --- Card constraints -------------------------------------------------------
# 2026-12-09. A card can say "do not publish". That used to be text in the
# card and nothing else: on 2026-12-08 a card said "do not commit" and the
# commit went in anyway. The constraints now live in one committed registry
# (config/card_constraints.json), the git hooks read it for commits and
# pushes, and this is the publish side of the same guard - so the card does
# not have to remember to ask, the operation asks the registry.
#
# Fail-closed: if the registry cannot be read, nothing is published. A
# constraint that cannot be read cannot be shown to be absent.
if ! python3 "$REPO_ROOT/scripts/card_constraints.py" --op publish --tree "$SRC"; then
  echo "  ✗ a card constraint refuses this publish - nothing was staged, nothing was deployed" >&2
  exit 4
fi

# --- A retired tree is not publishable -------------------------------------
# 2026-12-09. The data-only candidate's README and its printed publish hint
# still called it "the site's LAST DEPLOYED structure", while the live site
# had moved on to public/ at a newer commit. Following that hint would have
# replaced the live site with an older structure: the 2026-12-08 footer fix
# and the 2026-12-09 methodology additions would have been rolled back.
#
# So a retired tree says so, and the publish path refuses it. The marker
# lives in the candidate's own directory, not in the published tree, so it
# never reaches a reader. Deleting the marker is how a tree is un-retired.
if [ -f "$SRC/RETIRED" ] || [ -f "$(dirname "$SRC")/RETIRED" ]; then
  echo "  x this tree is RETIRED - nothing was staged, nothing was deployed" >&2
  echo "    (a retired tree is a record, not a publish candidate)" >&2
  exit 7
fi

# --- The pre-publish gate --------------------------------------------------
# 2026-12-09. refresh.sh ran the A2 gate one layer above the deploy, so the
# gate was only ever enforced on the nightly refresh. But this script is also
# a way to publish on its own - one command, any tree - and on that path the
# gate never ran: a publish could go out with a missing receipt, an unpinned
# engine version, an input that had drifted, or a self-test that failed.
#
# So the gate lives HERE, in the publish path itself, and fails closed: a
# non-zero exit means nothing is staged and nothing is published. It runs
# before the credential check, so a tree that is not fit to publish is
# rejected before anything is touched.
#
# Cost: the gate runs the site's self-test, so a nightly refresh now runs it
# twice (once here, once in refresh.sh before the commit). That is deliberate:
# the second run is the one that happens immediately before the publish.
if ! python3 "$REPO_ROOT/scripts/verify_publish_chain.py" --phase pre; then
  echo "  ✗ the publish chain FAILED - nothing was staged, nothing was deployed" >&2
  exit 6
fi

# --- Credentials ------------------------------------------------------------
# 2026-12-08: the token used to publish was whatever CLOUDFLARE_API_TOKEN
# happened to be in the shell environment, and this machine's shell exports
# an OLD one from ~/.zshrc. That token cannot read the Pages project, so
# wrangler failed with "Authentication error [code: 10000]" AFTER the whole
# tree had been staged and uploaded. refresh.sh never hit this, because it
# sources the repository's .env unconditionally - and sourcing an assignment
# overrides an inherited value - so the two scripts disagreed about which
# token was the credential of record.
#
# The order is now explicit, and it is the same everywhere:
#   1. W9_CLOUDFLARE_API_TOKEN - a deliberate one-off override. It is named
#      differently on purpose: no shell profile exports it by accident, so
#      an inherited variable can never silently take over.
#   2. the repository's .env - the credential of record (mode 600,
#      gitignored). It wins over an inherited CLOUDFLARE_API_TOKEN.
#   3. CLOUDFLARE_API_TOKEN from the environment - for CI, where there is no
#      .env to read.
#
# The token is never printed, echoed or written to a log.
if [ "${W9_DEPLOY_DRYRUN:-0}" != "1" ]; then
  # The API token can upload but cannot list accounts, so wrangler's account
  # discovery fails unless the account id is supplied explicitly. It is
  # exported here because the credential check below needs it too.
  export CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-569063f557ea8d8f2c3f7d214c9ead8c}"
  if [ -f "$REPO_ROOT/.env" ]; then
    set -a; . "$REPO_ROOT/.env"; set +a
  fi
  if [ -n "${W9_CLOUDFLARE_API_TOKEN:-}" ]; then
    CLOUDFLARE_API_TOKEN="${W9_CLOUDFLARE_API_TOKEN}"
    export CLOUDFLARE_API_TOKEN
  fi
  : "${CLOUDFLARE_API_TOKEN:?set CLOUDFLARE_API_TOKEN in .env, or pass W9_CLOUDFLARE_API_TOKEN for a one-off}"
fi

# --- Prove the credential before staging anything --------------------------
# Staging copies thousands of files; there is no point paying for that if the
# token is going to be refused. The check asks Cloudflare the one question
# that matters - may this token read the project it is about to overwrite -
# and reports the HTTP status and the error code, which is far more use than
# wrangler's generic "Authentication error".
if [ "${W9_DEPLOY_DRYRUN:-0}" != "1" ]; then
  if ! python3 "$REPO_ROOT/scripts/check_deploy_credential.py"; then
    echo "  x the publish credential was refused - nothing was staged, nothing was deployed" >&2
    exit 3
  fi
fi

# --- Stage the tree to local disk -------------------------------------------
# 2026-10-01: this repo lives under ~/Documents, which is iCloud-Drive-backed.
# Uploading straight from the source tree made wrangler crawl 6,752 files at
# ~0.8 files/s (each file is an on-demand iCloud download) — 25 min with zero
# upload progress, plus wrangler's own `git status` dirty check hung for the
# same reason. Fix: mirror the tree to local disk with a parallel copy first,
# then deploy the mirror from OUTSIDE the git work tree (no repo => wrangler
# skips the git check). Measured: 25+ min -> 13.3 s upload.
# 2026-10-31: this was `rm -rf "$STAGE"; mkdir -p "$STAGE"`. Two problems:
# a destructive delete of a variable path is blocked by the safety policy
# (and a typo would delete something else), and a fixed path means two runs
# cannot overlap. A timestamped directory fixes both — and /tmp is a RAM disk
# on macOS, so the stages are reclaimed on reboot without any cleanup code.
STAGE="/tmp/w9pub-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$STAGE"
# Excluded here because they are regenerated-then-never-linked build debris
# (2026-10-01: dashboard/ alone was 2,304 files / 28 MB and nothing links to
# it — the only reference, live-monitor.html -> /dashboard/2026-07-16/, was
# already a 404 before this change. /dashboard/ itself 301s to /hk200/ in
# _redirects, so deleting the tree breaks no URL. build_static.py still writes
# it locally; we just never ship it.)
# 2026-11-14. This used to be a find | xargs -0 -P 24 -I{} pipeline. It
# fails on this repo: "xargs: command line cannot be assembled, too long" —
# the argument list is assembled from every path at once, so the staging step
# dies BEFORE the deploy, and the run ends in a failure that has nothing
# to do with the data. The Python walk below does the same job (same
# exclusions, same copy) and cannot fail that way. Verified on the
# 2026-11-14 refresh: 3,208 files copied, 470 duplicate top-level ohlc json
# pruned, deploy uploaded in 2.84s.
python3 - "$SRC" "$STAGE" <<'PY'
import os, shutil, sys
src, dst = sys.argv[1], sys.argv[2]
EXCLUDE_DIRS = {"dashboard"}
EXCLUDE_NAMES = {".DS_Store", "_redirects.bak", "ba-chart-fixed.png"}
def skip_file(name):
    if name in EXCLUDE_NAMES: return True
    if name.startswith("compare-") and name.endswith(".png"): return True
    if name.endswith(" 2.html"): return True
    return False
n = 0
for root, dirs, files in os.walk(src):
    rel = os.path.relpath(root, src)
    if rel == ".":
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
    out = dst if rel == "." else os.path.join(dst, rel)
    for f in files:
        if skip_file(f):
            continue
        os.makedirs(out, exist_ok=True)
        shutil.copy2(os.path.join(root, f), os.path.join(out, f))
        n += 1
print(f"  copied {n} files")
PY

# Prune orphan ohlc json. static/canvas-chart.js derives the interactive-chart
# URL from the chart URL, so ONLY <market>/ohlc/<ticker-page-name>_ohlc.json is
# ever fetched. Anything else (HK_01044_ohlc.json, US_ORLY_ohlc.json, ...) is
# dead weight — 702 files / ~21 MB. Done here because the naming mismatch can't
# be expressed as a find -name pattern.
python3 - "$STAGE" <<'PY'
import glob, os, sys
stage = sys.argv[1]
n = 0
for m in ("hk200", "jp200", "us200"):
    pages = {os.path.basename(p)[:-5] for p in glob.glob(f"{stage}/{m}/ticker/*.html")}
    for p in glob.glob(f"{stage}/{m}/ohlc/*.json"):
        if os.path.basename(p)[:-len("_ohlc.json")] not in pages:
            os.remove(p); n += 1
print(f"  pruned {n} orphan ohlc json")
PY

# 2026-10-20: drop the DUPLICATE ohlc series that sit at the top level of each
# market directory (public/<mkt>/<SYMBOL>_ohlc.json) as well as the canonical
# mirror in public/<mkt>/ohlc/. The site fetches only the /ohlc/ form — the URL
# is derived by canvas-chart.js from the chart URL, so nothing can ever request
# the top-level path — but the files are still uploaded: 470 files / 29.3 MB of
# the 80 MB deploy, for no reader.
#
# The files stay in the repo on purpose. patch_hk_jp_ohlc.py writes the
# top-level form and mirrors it back to the source directory, and
# test_patterns_on_real_signals.py reads public/hk200/<code>_HK_ohlc.json. This
# is a DEPLOY exclusion, not a delete: the repo copy is a working file.
python3 - "$STAGE" <<'PY'
import glob, os, sys
stage = sys.argv[1]
n = 0
freed = 0
for m in ("hk200", "jp200", "us200"):
    for p in glob.glob(f"{stage}/{m}/*_ohlc.json"):
        freed += os.path.getsize(p)
        os.remove(p); n += 1
print(f"  pruned {n} duplicate top-level ohlc json ({freed/1e6:.1f} MB)")
PY

echo "  staged $(find "$STAGE" -type f | wc -l | tr -d ' ') files"

# A tree that stages to NOTHING is refused: it would replace the live site
# with an empty one, and the deploy would still report success.
if [ "$(find "$STAGE" -type f | wc -l | tr -d ' ')" -eq 0 ]; then
  echo "  ✗ nothing was staged from $SRC — nothing was deployed" >&2
  exit 2
fi

# --- Publish (or, in dry-run, stop here) ------------------------------------
if [ "${W9_DEPLOY_DRYRUN:-0}" = "1" ]; then
  echo "  DRY RUN (W9_DEPLOY_DRYRUN=1) — nothing was deployed"
  echo "  stage: $STAGE"
  exit 0
fi

# The account id was exported with the credentials above.

# The deploy runs from OUTSIDE the git work tree (cd /tmp first) so wrangler
# skips its git checks, and it names the stage by its basename because that
# is what the stage is, relative to /tmp.
set +e
_deploy_out=$( ( cd /tmp && npx -y wrangler@4.105.0 pages deploy "$(basename "$STAGE")" \
  --project-name=leeks-terminal \
  --commit-dirty=true ) 2>&1 | tail -5 )
_deploy_rc=$?
set -e
if [ "$_deploy_rc" -ne 0 ]; then
  # The captured tail goes to stderr, never to stdout: a failed deploy must
  # still say why, and the token is not in it.
  printf '%s\n' "$_deploy_out" >&2
  echo "  ✗ wrangler pages deploy failed (exit $_deploy_rc) — nothing was deployed" >&2
  exit "$_deploy_rc"
fi
printf '%s' "$_deploy_out"
echo

# --- Read the LIVE site back and PROVE it shows this build -------------------
# 2026-12-09. "The deploy went out" and "the live site shows the deploy" are
# two different claims, and only the second one is what a reader gets. This
# script used to end at wrangler's success message, so nothing proved the live
# page had changed - the read-back was a separate, optional step that a human
# had to remember.
#
# The read-back fetches the live page over the network and compares its data
# date and its plan count with the tree that was just published. It runs
# AFTER the deploy, because before the deploy the live page is by definition
# the previous build. A publish that cannot prove the live page FAILS here,
# loudly, with a non-zero exit.
_deploy_id=$(printf '%s' "$_deploy_out" | grep -oE 'https://[a-z0-9]+[.]leeks-terminal[.]pages[.]dev' | head -1 || true)
set +e
python3 "$REPO_ROOT/scripts/verify_publish_chain.py" --phase post --tree "$STAGE" --deploy-id "${_deploy_id:-unknown}"
_rb_rc=$?
set -e
if [ "$_rb_rc" -ne 0 ]; then
  echo "  ✗ A2 read-back did not confirm the live page (exit $_rb_rc)" >&2
  echo "    the deploy went out, but the live site is NOT proven to show it" >&2
  exit "$_rb_rc"
fi
