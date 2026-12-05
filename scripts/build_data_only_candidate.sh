#!/bin/bash
# Build a data-only candidate tree: the site's LAST DEPLOYED structure,
# rebuilt against the data in the working tree - without the redesign that
# is still waiting for review.
#
# Usage:
#   bash scripts/build_data_only_candidate.sh [BASE_COMMIT] [LABEL]
#
# Output:
#   deploy_candidates/<LABEL>/public/        the tree, ready to deploy
#   deploy_candidates/<LABEL>/manifest.json  what is in it, byte for byte
#   deploy_candidates/<LABEL>/gates/          the gate output of the build
#   deploy_candidates/<LABEL>/README.md       what it is and how it was built
#
# WHY THE PATH REWRITE
#   build_dashboard.py, build_home.py and a few others hard-code the
#   repository path, so a build inside a scratch worktree writes to the
#   real repository instead of the worktree. The worktree's copies are
#   rewritten to point at the worktree. It is a path rewrite and nothing
#   else; the tree is compared against the live site before it is offered
#   for review.
#
# WHY THESE THINGS COME FROM HEAD, NOT FROM THE BASE COMMIT
#   scripts/build_v2_signals.py
#       the market filter now reads the index as of the plan's own session
#       (2026-12-05), so a session's plan is reproducible and still matches
#       the plan the forward record registered. The file is otherwise
#       identical to the base commit's.
#   scripts/build_forward_record_page.py
#       the record page's wording fixes. They are correctness, not design.
#   config/
#       the receipts (settled closes, the OHLC tail) are DATA. The base
#       commit's are from the last deploy and are stale.
#   research/2026-11-23-forward-record/
#       the forward record is DATA: the current one is carried over.
#
# WHY THE WORKTREE AT ALL
#   The candidate must not contain a single unapproved change, so it is
#   built from a commit that was already published, not from the working
#   tree's HEAD.
#
# THE TREE IS NOT IN GIT
#   It is ~80MB of generated pages and the repository is public. The tree
#   lives in the repository directory (not in /tmp, which the OS clears),
#   and the manifest that goes into git names every file with its sha256,
#   so the tree can be checked byte for byte - and rebuilt.

set -eo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$1"
if [ -z "$BASE" ]; then BASE=1cedf09ee; fi
LABEL="$2"
if [ -z "$LABEL" ]; then LABEL=data-only; fi
WT="/private/tmp/w9_dataonly_build"
OUT="$REPO/deploy_candidates/$LABEL"

ASOF_HK="$ASOF_HK"; [ -n "$ASOF_HK" ] || ASOF_HK=2026-12-01
ASOF_US="$ASOF_US"; [ -n "$ASOF_US" ] || ASOF_US=2026-12-01
ASOF_JP="$ASOF_JP"; [ -n "$ASOF_JP" ] || ASOF_JP=2026-12-01
DATA_DATE="$DATA_DATE"; [ -n "$DATA_DATE" ] || DATA_DATE="$ASOF_HK"
export ASOF_HK ASOF_US ASOF_JP DATA_DATE

cleanup() {
  cd "$REPO" || true
  git worktree remove --force "$WT" >/dev/null 2>&1 || true
  rm -rf "$WT" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "### base commit: $BASE   label: $LABEL   asof: $ASOF_HK / $ASOF_US / $ASOF_JP"
rm -rf "$WT"
cd "$REPO"
git worktree prune
git worktree add --detach "$WT" "$BASE" 2>&1 | tail -1
cd "$WT"

# --- the gitignored inputs the build reads -------------------------------
rm -rf data charts
ln -s "$REPO/data" data
ln -s "$REPO/charts" charts
mkdir -p reports
cp -R "$REPO/reports/." reports/ 2>/dev/null || true

# --- the current receipts and the current record --------------------------
rm -rf config
cp -R "$REPO/config" config
rm -rf research/2026-11-23-forward-record
cp -R "$REPO/research/2026-11-23-forward-record" research/
cp "$REPO/scripts/build_forward_record_page.py" scripts/
cp "$REPO/scripts/build_v2_signals.py" scripts/

# --- point the hard-coded repository paths at this worktree ---------------
grep -rl '/Users/kenken/dev/dsa-hk' scripts/ 2>/dev/null | while read -r f; do
  sed -i '' "s|/Users/kenken/dev/dsa-hk|$WT|g" "$f"
done || true

echo "### build"
python3 scripts/mirror_ohlc.py 2>&1 | tail -3
python3 scripts/build_v2_signals.py 2>&1 | tail -4
python3 scripts/build_dashboard.py 2>&1 | tail -3
python3 scripts/build_home.py 2>&1 | tail -2
python3 scripts/build_static.py 2>&1 | tail -1
python3 scripts/rewrite_methodology_v2.py 2>&1 | tail -1
python3 scripts/build_label_notes.py 2>&1 | tail -1
python3 scripts/build_sitemap.py 2>&1 | tail -1
python3 scripts/build_seo.py 2>&1 | tail -1
python3 scripts/build_insights_index.py --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" 2>&1 | tail -1
python3 scripts/build_insights_radar.py --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" 2>&1 | tail -1
python3 scripts/build_backtest_page.py 2>&1 | tail -1
python3 scripts/build_honest_results_page.py 2>&1 | tail -1
python3 scripts/build_selection_dead_page.py 2>&1 | tail -1
python3 scripts/build_fill_rate_page.py 2>&1 | tail -1
python3 scripts/build_forward_record_page.py 2>&1 | tail -1
python3 scripts/build_track_record.py 2>&1 | tail -1
python3 scripts/build_equity_curves.py 2>&1 | tail -2 || echo "  equity curves (continue anyway)"
python3 scripts/generate_og_image.py 2>&1 | tail -1
python3 scripts/finalize.py 2>&1 | tail -1

echo "### gates on the candidate"
mkdir -p "$OUT/gates"
GATE_OK=1
python3 scripts/self_test.py > "$OUT/gates/self_test.txt" 2>&1 || GATE_OK=0
python3 scripts/sprint2_selftests.py > "$OUT/gates/sprint2.txt" 2>&1 || GATE_OK=0
tail -3 "$OUT/gates/self_test.txt"
tail -3 "$OUT/gates/sprint2.txt"

echo "### place the tree"
rm -rf "$OUT/public"
mkdir -p "$OUT"
cp -R "$WT/public" "$OUT/public"

echo "### manifest"
python3 "$REPO/scripts/build_candidate_manifest.py"   --tree "$OUT/public"   --out "$OUT/manifest.json"   --repo "$REPO"   --label "$LABEL"   --base "$BASE"   --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP"   --gates-dir "$OUT/gates"

echo "  candidate at $OUT/public"
if [ "$GATE_OK" -eq 1 ]; then
  echo "=== CANDIDATE BUILT, GATES GREEN ==="
else
  echo "=== CANDIDATE BUILT, GATES FAILED - SEE $OUT/gates ==="
  exit 1
fi
