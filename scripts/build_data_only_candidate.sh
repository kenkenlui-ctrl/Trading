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
#   The rewrite covers scripts/ AND src/ (and core/). src/analyzer.py and
#   src/features.py open the repository's data/dsa_hk.db by absolute path,
#   and that database is in WAL mode: even a read-only query puts
#   data/dsa_hk.db-wal and -shm next to the real one. build_static.py
#   imports src.pipeline, which imports src.analyzer, so the build does
#   reach those opens. Rewriting src/ points them at the worktree's COPY
#   of the database instead of the repository's.
#
# WHY data/ AND charts/ ARE NOT SYMLINKED (2026-12-08)
#   This recipe used to link the repository's data/ and charts/ into the
#   worktree:
#
#       rm -rf data charts
#       ln -s "$REPO/data" data
#       ln -s "$REPO/charts" charts
#
#   The build WRITES into those directories - build_v2_signals.py's cache
#   write lands in data/index_state.json, and it also writes
#   data/v2_signals.csv and data/forward/ - so the symlink sent every one
#   of those writes into the real repository instead of into the worktree.
#   The candidate build was editing the source tree it was reading:
#   data/index_state.json came back carrying the build's own mtime, one
#   second before the tree's receipt.
#
#   So the worktree gets its OWN copy of every path the build writes into
#   or regenerates, and a symlink is kept only for the large read-only
#   bulk that the build never writes:
#
#       data/index_state.json          copy  - build_v2_signals.py writes it
#       data/v2_signals.csv            copy  - build_v2_signals.py writes it
#       data/forward/                  copy  - build_v2_signals.py writes it
#       data/companion_index_state.json copy - build_home.py writes it
#       data/dsa_hk.db                 copy  - opened read-write by SQLite
#       data/leeks_terminal.db         copy  - SQLite creates tables in an
#                                              empty file it opens
#       data/jp200/                    copy  - the JP snapshots are
#                                              regenerated per market
#       charts/hk200/ charts/us200/    copy  - the per-market chart trees
#       charts/jp200/                  copy  - are regenerated per market
#       data/<bulk>/  charts/<bulk>/   link  - read-only, never written
#
#   The copies are made with cp -c, which is an APFS clone: the copy
#   shares its blocks with the repository's file until something writes to
#   it, so a copy costs no space and no time, and a write into the
#   worktree's copy CANNOT reach the repository's file. That property is
#   the whole point of the correction, and it is checked by the isolation
#   step below rather than assumed.
#
# WHY THE ISOLATION CHECK
#   The copy list above is a statement about what the build writes today.
#   That write set can change tomorrow, and a build that quietly edits
#   the repository is exactly the failure this tree exists to prevent. So
#   the repository's data/ and charts/ are fingerprinted before the build
#   and again afterwards; if a single file differs, the build fails closed
#   and every file that moved is named. The verdict and the fingerprint
#   are recorded in the candidate's manifest.json, so the candidate's own
#   record shows the build did not touch the source tree.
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

# --- the gitignored inputs the build reads, and where it writes -----------
# The build READS most of data/ and charts/, and WRITES a little of it.
# The writes are the problem: a symlink to the repository turns them into
# writes to the repository. So every writable path is COPIED into the
# worktree, and only the bulk the build never writes stays a symlink.
#
# cp -c is an APFS clone: the copy shares blocks with the original until
# something writes to it, so this costs no space and no time, and a write
# into the worktree's copy cannot reach the repository's file. If the
# volume does not support cloning, fall back to a plain copy, which is
# slower and uses space but is just as isolated.
copy_into_worktree() {
  # copy_into_worktree <repository path> <worktree path>
  if [ -d "$1" ]; then
    cp -cRp "$1" "$2" 2>/dev/null || cp -Rp "$1" "$2"
  else
    cp -cp "$1" "$2" 2>/dev/null || cp -p "$1" "$2"
  fi
}

is_copied() {
  # is_copied <name>  - the paths that get a real copy, not a symlink
  case "$1" in
    index_state.json|v2_signals.csv|companion_index_state.json|dsa_hk.db|leeks_terminal.db|forward|jp200) return 0 ;;
    hk200|us200) return 0 ;;
    *) return 1 ;;
  esac
}

rm -rf data charts
mkdir -p data charts

for d in "$REPO"/data/*; do
  n="$(basename "$d")"
  if is_copied "$n"; then
    copy_into_worktree "$d" "data/$n"
  else
    ln -s "$d" "data/$n"
  fi
done
for d in "$REPO"/charts/*; do
  n="$(basename "$d")"
  if is_copied "$n"; then
    copy_into_worktree "$d" "charts/$n"
  else
    ln -s "$d" "charts/$n"
  fi
done

mkdir -p reports
cp -R "$REPO/reports/." reports/ 2>/dev/null || true

# --- fingerprint the repository BEFORE the build --------------------------
# The copies above are a claim about what the build writes today. This is
# the proof: the repository's data/ and charts/ are hashed now, and hashed
# again after the build. If anything moved, the build fails closed.
ISO_DIR="$WT/.isolation"
mkdir -p "$ISO_DIR"
echo "### isolation: recording the repository's data/ and charts/"
python3 "$REPO/scripts/verify_candidate_isolation.py" record \
  --repo "$REPO" --out "$ISO_DIR/pre.json"

# --- the current receipts and the current record --------------------------
rm -rf config
cp -R "$REPO/config" config
rm -rf research/2026-11-23-forward-record
cp -R "$REPO/research/2026-11-23-forward-record" research/
cp "$REPO/scripts/build_forward_record_page.py" scripts/
cp "$REPO/scripts/build_v2_signals.py" scripts/

# --- point the hard-coded repository paths at this worktree ---------------
# scripts/ has always been rewritten. src/ and core/ are the library code
# and they matter just as much: src/analyzer.py and src/features.py open
# the repository's data/dsa_hk.db by absolute path, and that database is
# in WAL mode, so even a read-only query leaves data/dsa_hk.db-wal and
# -shm next to the real one. Only Python is rewritten under src/ and
# core/: a .json or .md there is data, not code.
grep -rl '/Users/kenken/dev/dsa-hk' scripts/ 2>/dev/null | while read -r f; do
  sed -i '' "s|/Users/kenken/dev/dsa-hk|$WT|g" "$f"
done || true
for d in src core; do
  [ -d "$d" ] || continue
  grep -rl --include='*.py' '/Users/kenken/dev/dsa-hk' "$d" 2>/dev/null | while read -r f; do
    sed -i '' "s|/Users/kenken/dev/dsa-hk|$WT|g" "$f"
  done || true
done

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

# --- isolation: the repository must be unchanged by that build ------------
# This runs AFTER the build and the gates, but BEFORE the tree is placed
# and BEFORE the manifest is written, so a build that wrote into the
# repository never produces a candidate.
echo "### isolation: verifying the repository's data/ and charts/"
ISO_OK=1
python3 "$REPO/scripts/verify_candidate_isolation.py" verify \
  --repo "$REPO" --manifest "$ISO_DIR/pre.json" --out "$ISO_DIR/post.json" || ISO_OK=0
if [ "$ISO_OK" -ne 1 ]; then
  echo "=== ISOLATION FAILED - the build wrote into the repository ==="
  echo "=== NO CANDIDATE WAS PLACED. See the file list above. ==="
  exit 1
fi

echo "### place the tree"
rm -rf "$OUT/public"
mkdir -p "$OUT"
cp -R "$WT/public" "$OUT/public"

echo "### manifest"
python3 "$REPO/scripts/build_candidate_manifest.py"   --tree "$OUT/public"   --out "$OUT/manifest.json"   --repo "$REPO"   --label "$LABEL"   --base "$BASE"   --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP"   --gates-dir "$OUT/gates"   --isolation-report "$ISO_DIR/post.json"

echo "  candidate at $OUT/public"
if [ "$GATE_OK" -eq 1 ]; then
  echo "=== CANDIDATE BUILT, GATES GREEN ==="
  # 2026-12-08: the candidate is published by ONE command. Before this, the
  # staging + deploy block had to be lifted out of refresh.sh by hand (and the
  # first hand attempt staged zero files because STAGE had not been exported).
  # scripts/deploy_site_tree.sh takes the tree to publish as its argument and
  # applies exactly the same staging rules refresh.sh uses.
  echo
  # 2026-12-09: a retired candidate is a record, not a publish candidate. The
  # live site is published from public/ at a newer commit, and publishing
  # this tree would replace it with the base commit's structure - a rollback.
  # The publish path refuses a tree whose directory carries a RETIRED marker,
  # so the hint below cannot be followed by accident either.
  if [ -f "$OUT/RETIRED" ]; then
    echo "  RETIRED - this candidate is a record, not a publish candidate."
    echo "  (the live site is published from public/; publishing this tree would"
    echo "   replace it with the structure of the base commit above)"
  else
    echo "  publish it with:"
    echo "    bash scripts/deploy_site_tree.sh deploy_candidates/$LABEL/public"
    echo "  (prefix W9_DEPLOY_DRYRUN=1 to stage it and see the counts, without publishing)"
    echo "  NOTE: the live site is published from public/ at a newer commit."
    echo "        Publishing this tree replaces it with the base commit's structure."
  fi
else
  echo "=== CANDIDATE BUILT, GATES FAILED - SEE $OUT/gates ==="
  exit 1
fi
