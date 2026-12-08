#!/bin/bash
# =========================================================
# refresh.sh — One-command pipeline to refresh win9you.com
# Top 200 → charts (futu) → backtest (futu) → action plan
# → build dashboards → git push → wrangler deploy
#
# 2026-09-30: the Cloudflare token used to be hard-coded here and committed in
# 787e6f5. It now lives in .env (gitignored, mode 600). This file only ever
# reads it, so rotating a token never means touching version control again.
# =========================================================
# 2026-10-13: pipefail, not just -e. Almost every step below is written
# `python3 foo.py | tail -3`, and a pipeline's exit status is its LAST command's
# — so `set -e` saw tail's success while the python died. update_ohlc.py raised a
# TypeError once per ticker (`tuple | set`), all 600 OHLC files went unrefreshed,
# and the run carried on for another 20 minutes before self_test caught it. Steps
# that are allowed to fail already say so with `|| echo ...`, and that still
# works: pipefail makes the pipeline return non-zero, `||` catches it.
set -eo pipefail
cd "$(dirname "$0")/.."

# --- Single-instance guard ---------------------------------------------------
# 2026-10-14. Two refresh.sh runs overlapped on this machine and both reached
# the commit and the deploy. Re-exec through a flock so the lock is held by
# this very process tree and released by the kernel when it exits. Only on the
# FIRST entry: the re-exec comes back through here, and must not re-lock.
if [ -z "${W9_REFRESH_LOCK:-}" ]; then
  exec python3 scripts/refresh_lock.py "$(pwd)/scripts/refresh.sh"
fi
echo "refresh lock: fd $W9_REFRESH_LOCK (held via /tmp/w9refresh.lock)"

# --- Build state: know how the LAST build ended, before this one starts -----
# 2026-10-29. On 10-26/27/28 the site sat on 10-23 data and nothing said so:
# three nights, no error, no alert. The builds were not failing, they were
# never attempted — but a failure that is never recorded is invisible, and an
# invisible failure is indistinguishable from a healthy site. This prints
# the previous run's outcome in a shape that cannot be scrolled past, and
# records this run so the NEXT one can do the same.
echo
python3 scripts/build_state.py --check-previous || true
python3 scripts/build_state.py --started

# Any exit from here on is a failed build, and it must be recorded as one.
_w9_fail_recorded=0
_w9_on_exit() {
  rc=$?
  if [ $rc -ne 0 ] && [ "$_w9_fail_recorded" = "0" ]; then
    _w9_fail_recorded=1
    echo
    echo "!!! refresh.sh FAILED (exit $rc) — recording the reason so the next"
    echo "!!! build reports it and the site does not look current."
    python3 scripts/build_state.py --record fail --reason "refresh.sh exited $rc" || true
  fi
}
trap _w9_on_exit EXIT

# Load credentials from .env if present. A real environment variable wins, so
# CI or a one-off `CLOUDFLARE_API_TOKEN=... ./scripts/refresh.sh` still works.
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi

: "${CLOUDFLARE_API_TOKEN:?set CLOUDFLARE_API_TOKEN in .env or the environment}"

# --- Which session does each market get? ---------------------------------
# 2026-11-20. The default was DATA_DATE=2026-08-22 — a hard-coded date that
# is three months stale and looks like a real value. Anyone running
# refresh.sh directly (not through nightly_refresh.sh) fetched that date,
# published it, and every freshness guard said "current", because the guards
# compare the build against ITSELF. It was also wrong on its own terms: the
# three markets do not share a calendar, so there is no single date that is
# right for all three.
#
# So: if the caller did not state the sessions, ask the VENDOR for them and
# refuse to guess if it cannot be reached. A stale default is the worst of the
# three options (guess / stale / refuse) because it looks like a date.
#
# The vendor is asked here, not read from the previous run's
# data/market_sessions.json — that file is the LAST answer, and using it would
# reproduce the stale-cap bug this block exists to remove.
if [ -z "${ASOF_HK:-}" ] || [ -z "${ASOF_US:-}" ] || [ -z "${ASOF_JP:-}" ]; then
  echo "no session dates given — asking the vendor for each market's last closed session..."
  python3 scripts/market_sessions.py 2>&1 | tail -4
  IFS='|' read -r _w9_behind _w9_hk _w9_us _w9_jp _w9_data <<< "$(python3 scripts/nightly_dates.py 2>/dev/null || true)"
  if [ -z "${_w9_hk:-}" ] || [ -z "${_w9_us:-}" ] || [ -z "${_w9_jp:-}" ]; then
    echo "!!! the vendor did not report a closed session for every market — refusing to guess" >&2
    echo "!!! pass ASOF_HK=... ASOF_US=... ASOF_JP=... explicitly" >&2
    exit 1
  fi
  ASOF_HK="${ASOF_HK:-$_w9_hk}"
  ASOF_US="${ASOF_US:-$_w9_us}"
  ASOF_JP="${ASOF_JP:-$_w9_jp}"
  DATA_DATE="${DATA_DATE:-$_w9_data}"
fi

# Per-market session dates. Defined BEFORE step 1 because the HK batch now needs
# one (see below); previously only step 1b consumed them, which was one step too
# late to stop the HK analysis snapshots being stamped from a CLI default.
#
# 2026-10-08: one DATA_DATE cannot describe three markets. They do not share a
# trading calendar — on 2026-10-08 HK and JP had closed the 10-08 session while
# the US had only closed 10-07, and passing 10-08 for the US would have asked
# Yahoo for a session that has not happened yet.
#
# Ownership (Kenneth, 2026-10-08): Kenneth states the date per market when he
# asks for a refresh, and I pass it straight through. Nothing here infers or
# auto-derives a session — an inferred "T-1" is a guess, and a guess that is
# one session ahead silently asks the vendor for data that does not exist yet.
# Set ASOF_HK / ASOF_US / ASOF_JP explicitly when the markets differ.
#
# The generic cap is the NEWEST of the three, because it is the ceiling every
# market's fetch is allowed to reach.
if [ -z "${DATA_DATE:-}" ]; then
  DATA_DATE="$(printf '%s\n%s\n%s\n' "$ASOF_HK" "$ASOF_US" "$ASOF_JP" | sort | tail -1)"
fi
# Exported so self_test.py's freshness guard compares the built bars against the
# SAME session this run was told to fetch, instead of a date frozen in its own
# source. A guard that derives its own idea of "today" cannot notice that a
# market stopped moving.
export ASOF_HK ASOF_US ASOF_JP

echo "=== LEEKS TERMINAL refresh ==="
echo "T-1 = $DATA_DATE"
echo "Started: $(date '+%Y-%m-%d %H:%M:%S')"
echo

# --- Step 1: Get HK + US top 200 by turnover ---
# --asof is passed explicitly because daily_sr.py's default is "T-1 / yesterday",
# which is a guess. On 2026-10-13 Yahoo was missing HK's 10-12 bar entirely (futu
# had it), so the implicit 10-12 cap resolved to 10-09 and stamped every HK
# snapshot two sessions stale. The date this script is given is the date it uses.
echo "[1/6] Fetching top 200 HK + US universes..."
python3 /Users/kenken/dev/dsa-hk/charts/hk200/batch_hk200_fresh.py --asof "$ASOF_HK" 2>&1 | tail -3
# 2026-10-14: this was --date "$DATA_DATE". DATA_DATE is the single-market
# fallback and defaults to 2026-08-22, so on any run where the US needs its own
# date (every run, now that three markets have three calendars) this step was
# reading the wrong variable — it honoured ASOF_US everywhere else and ignored
# it in exactly the one place that refetched the US universe. Same class of
# defect as the single --asof that stamped one date onto three markets.
python3 /Users/kenken/dev/dsa-hk/charts/us200/batch_us200.py --asof "$ASOF_US" 2>&1 | tail -3 || echo "  US200 batch (continue anyway)"

# --- Step 1a: JP charts + snapshots -- REMOVED 2026-11-22 --------------------
# This step used to fetch every JP ticker a SECOND time, on top of the OHLC
# refresh below, and it wrote the JP analysis snapshot from that second fetch.
# Two fetches of the same ticker do not agree: on 2026-11-19 the first fetch
# came back with an unsettled close for 92 JP names and wrote a snapshot whose
# last_bar was a nan, while the second fetch wrote a valid series for the same
# session. The chart and the analysis were then computed from different frames.
#
# The JP snapshot is now DERIVED FROM THE STORED SERIES, like HK's (step 2,
# rebuild_snapshots.py --markets hk,jp), so the two are the same session by
# construction and there is no second fetch to disagree.
#
# The fetch this step made was also the single biggest consumer of the
# vendor's rate limit - about 400 requests for 210 tickers - and it is the
# reason two builds in a row failed closed on 2026-11-22. Removing it makes
# the build cheaper AND more honest; it is not a loss of coverage.
#
# fetch_jp_charts.py still exists and still works for a one-off refresh; it is
# simply no longer part of the daily pipeline.

# --- Step 1b: Refresh the raw OHLC series that the interactive charts AND v2 read ---
# 2026-10-07. This step was MISSING, and its absence had two consequences that
# looked like unrelated bugs:
#   1. the ticker page showed a fresh header and static PNG but an interactive
#      chart whose last candle was the previous session (SPCX: charts/SPCX.json
#      at 2026-10-05, ohlc/SPCX_ohlc.json at 2026-09-30). update_ohlc.py's own
#      docstring documents exactly this and was written when the class of bug
#      was first hit — the fix existed and was never wired into the pipeline.
#   2. build_v2_signals.py reads public/<market>/ohlc/*.json, so the SIGNAL SET
#      was computed from the stale series too. SPCX had no v2 signal partly
#      because its file held 76 bars and v2 needs a 200-day average.
# A repair that is not in the pipeline is not a repair.
echo
echo "[1b/7] Refreshing <market>/ohlc/*_ohlc.json (chart + v2 signal source)..."
# workers 4, not 8. Step 1a has just pulled 201 JP series, so step 1b arrives at
# Yahoo already warm; at 8 concurrent it got HTTP 401 "Invalid Crumb" bursts that
# exhausted yfinance's internal retries and took JP down to 161/210 (77%), which
# the MIN_OK_RATE floor then correctly refused to publish. The same command at 4
# returned 210/210 — 82 throttled responses still appeared in the log, they just
# rode out on retry instead of dropping the ticker. The rate limit is cumulative
# request volume, not just concurrency, so leave room between full runs too.
python3 scripts/update_ohlc.py \
  --asof "$DATA_DATE" --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" \
  --markets hk,us,jp --workers 4 --defer-floor 2>&1 | tail -12

# --- Step 1b2: fill a missing tail session from Futu -------------------------
# 2026-11-14. Yahoo answers some HK ETFs with a ROW for the newest session
# and a NULL close (2800.HK on 2026-11-13: volume 392,049,779, close null).
# update_ohlc.py drops a bar with no price — correctly, a bar without a price
# is not a bar — so those names simply stayed one session behind: the market
# closed, the site did not, and NOTHING failed. Futu has the settled close
# for the same session (its volume matches Yahoo's own to 0.0001%).
#
# This step appends ONLY the sessions the series is missing, starting from
# the stored series' last date, using Futu's raw (autype=NONE) prices — the
# same basis as the stored Yahoo series, and verified per ticker BEFORE
# anything is written. A full re-fetch would replace months of raw prices
# with Futu's dividend-adjusted ones and quietly move every level on the
# page, which is exactly the bug this repository just spent a day undoing.
echo
echo "[1b2/7] Filling any missing tail session from Futu..."
python3 scripts/fill_ohlc_tail_futu.py \
  --asof "$DATA_DATE" --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" \
  --markets hk,us,jp 2>&1 | tail -8
# 2026-11-27: the tail fill runs TWICE. Futu allows 60 history requests per
# 30 seconds, so the first pass fills what it can and the second collects
# the rest (the fill script paces itself: 25 requests, then a 20s pause).
# The second pass is the one that judges the floor - on the FINAL state of
# the series, which is the only state that matters for what gets published.
python3 scripts/fill_ohlc_tail_futu.py \
  --asof "$DATA_DATE" --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" \
  --markets hk,us,jp --check-floor 2>&1 | tail -12

# --- Step 1b3: take any bar without a price OUT of the tree ----------------
# 2026-11-22. The 2026-11-19 refresh published a NaN candle for 3003.T and
# 6723.T and the self-test blocked the deploy. A guard AT THE WRITER stops
# new bad bars, but it cannot reach a bar that is already sitting in the
# tree: if the next fetch fails for that ticker the stored file is kept - and
# the stored file is the bad one. So the tree is cleaned as a step, on every
# run, before anything is published.
#
# The step also re-points any analysis snapshot that was built on a bar with
# no price, because a snapshot may not claim a session its own candles do
# not have. It removes a bar only when the BAR is invalid: a ticker that is
# merely behind is left alone, and the page says so in its own banner.
echo
echo "[1b3/7] Removing any bar without a settled price (and re-pointing snapshots)..."
python3 scripts/sanitize_ohlc_bars.py --markets hk,us,jp 2>&1 | tail -8

# --- Step 1b4: the close that is about to be published must be SETTLED ------
# 2026-12-01. The 2026-11-30 US session was published from a Yahoo close the
# market had not finished printing: the strip carried SPX 7,369 against the
# official settled 7,344.73, and 86 of the 156 published signals carried a
# last_close, a stop and an ATR computed from a price that was about to
# change. Every other guard was green - the bars had a date, they had a
# price, the series stood at the target session, and the refresh floor was
# 244/244. Nothing in the pipeline could tell a settled close from a close
# that was still moving.
#
# The one thing that CAN tell them apart is a second vendor. Futu publishes
# the settled close, so this step compares the site's published close with
# Futu's, name by name, for the session that is about to be published, and
# refuses the session when they disagree.
#
# It matters for more than the US. The tail fill only appends a session a
# series is MISSING, so a name that already stood at the target session
# keeps the vendor's price and is never looked at again. That is exactly how
# 244 US names kept an unsettled close all the way to production.
#
# Fail-closed: a close that cannot be checked is not a close that passes,
# and if Futu cannot be reached the step fails rather than waving the
# session through.
echo
echo "[1b4/7] Checking every published close against Futu's settled close..."
# 2026-12-08. The step used to pipe the gate through `tail -14`, which
# shows the LAST fourteen lines - and the reason a market was refused is
# not always in the last fourteen lines. A market refused because the
# vendor throttled us, and a market refused because the closes disagree
# with Futu, are two different facts and the operator has to be able to
# read which one happened.
#
# So the whole output goes to a log (logs/ is gitignored, and a failure
# has to be readable after the fact), and the lines that carry the reason
# are printed whatever their position. The exit code is still the gate's
# own: pipefail made this step fail closed, and that rule does not move.
mkdir -p logs
_SETTLE_LOG="logs/settled_closes.log"
_settle_rc=0
python3 scripts/verify_settled_closes.py \
  --asof "$DATA_DATE" --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" \
  --markets hk,us,jp >"$_SETTLE_LOG" 2>&1 || _settle_rc=$?
grep -E 'checking|checked,|round [0-9]+|^X ' "$_SETTLE_LOG" || true
if [ "$_settle_rc" -ne 0 ]; then
  echo "settled-close gate refused the session (exit $_settle_rc); full output: $_SETTLE_LOG"
  exit "$_settle_rc"
fi

# --- Step 1c: record what each market has most recently closed ---------------
# 2026-10-25. The site's staleness banner (Sprint 2 A1) needs to know the
# market's latest CLOSED session, measured independently of the 200 names we
# publish — otherwise "our bars are current" can only ever be checked against
# ourselves. The benchmark index closes on the market's own calendar, so its
# last close date IS the market's last session.
#
# This writes data/market_sessions.json, which scripts/staleness.py reads at
# BUILD time (the build never touches the network). A vendor that cannot be
# reached is recorded as source_down with the error — never as a stale but
# plausible date, because that is how a dead pipeline looks like a healthy one.
echo
echo "[1c/7] Recording each market's latest closed session..."
python3 scripts/market_sessions.py 2>&1 | tail -5

# --- Universe lists are NOT regenerated here ------------------------------
# Owner decision (Kenneth, 2026-10-08): universe regen runs weekly on cloud
# (Undercover), and the resulting hk_universe_200.json / us_universe_200.json /
# jp_universe_200.json are pushed into the repo. This pipeline only READS them.
#
# That is a deliberate split: the universe turns over on a weekly clock while
# the market data turns over daily, and running a yfinance-wide re-rank inside
# the daily refresh would put an unaudited 200-name change in front of every
# build. regen_all.py remains the entry point for whoever runs it on cloud —
# do NOT re-wire it into this script.

# --- Step 2: Rebuild the per-ticker analysis from the stored series --------
# 2026-11-14. This used to shell out to daily_sr.py per ticker with
# --source auto, which PREFERS Futu's qfq series, while the stored series is
# Yahoo RAW. On a dividend payer those are two different price bases — up to
# 6.16% apart over a year on 00005 (HSBC) — so the S/R levels on the page
# were computed on one basis while the candles were drawn from another.
#
# Worse, the snapshot and the series came from different steps on different
# days. On 2026-11-14 that had left 77 of the 245 HK names carrying an
# OCTOBER snapshot beside a 2026-11-13 series: a fresh chart next to levels
# computed from a month-old window. The self-test missed it because those
# pages were carrying the "數據未更新" banner, and the chart-vs-analysis
# gate skips a page that already discloses its own staleness.
#
# The snapshot is a pure function of the series, so it is now recomputed FROM
# the stored series (scripts/rebuild_snapshots.py). The chart and the levels
# are then the same series by construction: no vendor call to disagree with,
# no second fetch to land on another day, and a name whose series did not
# advance keeps its own levels instead of being handed a foreign price
# basis. The PNG is rewritten alongside it.
echo
# 2026-11-22. JP joins the list, and the reason is the JP snapshot
# used to be written by a SECOND, independent fetch (fetch_jp_charts.py,
# step 1a) while the series was written by update_ohlc.py (step 1b). Two
# fetches of the same ticker minutes apart do not agree: on 2026-11-19
# the first fetch came back with an unsettled close for 92 JP names
# and wrote a snapshot whose last_bar was nan, while the second fetch
# wrote a valid series for the same session. The chart and the analysis
# were then computed from different frames, and the page could show a
# price it had no candle for. Deriving BOTH from the stored series
# makes them the same session by construction.
echo "[2/7] Rebuilding the HK + US + JP analysis snapshots from the stored series..."
# 2026-11-27: US was missing here. The US analysis payload (charts/us200/
# <sym>.json - the levels the ticker page quotes) is written by
# batch_us200.py, which refresh.sh does NOT run because that script also
# rotates the US universe, and the universe turns over on a weekly clock
# that belongs to the cloud job, not to this pipeline. So the US payload
# stayed on the 2026-11-20 session while the US series moved to 11-25 -
# and the self-test caught it: "us200/chart series matches the published
# analysis payload, 244 pairs disagree". rebuild_snapshots.py rebuilds the
# payload FROM the stored series, so it refreshes the US payload without
# touching the universe. US is in the list now.
python3 scripts/rebuild_snapshots.py --markets hk,us,jp --days 200 2>&1 | tail -8

# --- Step 3: Backtest per ticker (futu) ---
echo
echo "[3/6] Backtest per ticker (HK + US)..."
# 2026-10-31. Futu OpenD is NOT always running, and without it this step
# HANGS rather than failing. Its output (data/backtest_out) is not read by
# any published page — /backtest is rendered from data/ab_close_hold.json and
# data/monthly_backtest/latest.md — so a Futu outage must not block the site
# build. Same treatment step 4 already had.
python3 ~/.minimax/skills/daily-sr-chart/scripts/backtest_futu.py \
  -t "$(python3 -c 'import json; print(",".join(json.load(open("hk_universe_200.json"))))')" \
  -w 30,60,90,197 \
  -o /Users/kenken/dev/dsa-hk/data/backtest_out 2>&1 | tail -3 || echo "  HK backtest (continue anyway)"

if [ -f /Users/kenken/dev/dsa-hk/charts/us200/us_top200_fresh.json ]; then
  python3 ~/.minimax/skills/daily-sr-chart/scripts/backtest_futu.py \
    -t "$(python3 -c 'import json; print(",".join(json.load(open("/Users/kenken/dev/dsa-hk/charts/us200/us_top200_fresh.json"))))')" \
    -w 30,60,90,197 \
    -o /Users/kenken/dev/dsa-hk/data/backtest_out 2>&1 | tail -3 || echo "  US backtest (continue)"
fi

# --- Step 4: Capital-flow anomalies (⚡ requires OpenD) ---
echo
echo "[4/7] Fetching capital anomalies (⚡ 資金異動, ~4 min)..."
python3 scripts/fetch_capital_anomaly.py --date "$DATA_DATE" 2>&1 | tail -3 || echo "  capital anomaly fetch (continue anyway)"

# --- Step 4b: Mirror the OHLC series + regenerate the v2 signal set ----------
# 2026-10-20. These two were in the wrong place, and the wrong place was
# invisible until the data actually moved.
#
# build_dashboard.py copies the refreshed series from charts/<mkt>/ and
# data/jp200/ into public/<mkt>/ohlc/ as it renders, and it renders each
# ticker page's v2 block from public/v2-signals.json — which is generated
# FROM those same files. So the old order was: mirror + render with the
# PREVIOUS run's signals, then regenerate the signals. On any run where the
# signal set changed, the 674 ticker pages and the three hub tables shipped a
# v2 block one session stale, and the hub's SIGNAL-row count disagreed with
# the file it claims to render.
#
# It was never caught because the signal set only changes when the bars
# change — and the bars had not changed since 2026-10-16. The first run that
# actually moved the data caught it, in the self-test, which is exactly where
# a stale publish should be caught.
#
# Now: mirror first, generate the signals from the mirrored files, and only
# then render the pages that quote them.
echo
echo "[4b] Mirroring OHLC series + regenerating the v2 signal set..."
python3 scripts/mirror_ohlc.py 2>&1 | tail -4
python3 scripts/build_v2_signals.py 2>&1 | tail -2

# --- Step 5: Build dashboards + detail pages ---
echo
echo "[5/7] Building dashboards + detail pages..."
python3 scripts/build_dashboard.py 2>&1 | tail -10

# --- Step 5b: Build home page (uses latest data) ---
echo
echo "[5/6] Building home page..."
python3 scripts/build_home.py 2>&1 | tail -3

# --- Step 7: Build static pages + backtest page ---
echo
echo "[7/7] Static pages + backtest page..."
python3 scripts/build_static.py 2>&1 | tail -2

# 2026-11-15 — the signal-label section of the methodology page is GENERATED
# from data/label_cohort.json (scripts/research/label_cohort.py wrote it).
# The page itself is hand-edited, so without this step its numbers are
# whatever was typed last — and what was typed last came from the wrong
# cohort (the filled subset instead of the published plans). The builder
# fails loud when the artifact is missing, exactly like the v2 per-trade
# stats do: a missing source must stop the build, not silently keep the
# old figure on the page.
#
# 2026-11-15 — the methodology page BODY is generated too, and it has to
# run BEFORE the label section: rewrite_methodology_v2.py regenerates the
# whole <main> block (every per-trade table, the control comparison, the
# FAQ and the correction ledger) from data/ab_close_hold.json,
# data/control_test.csv and data/hk_retest_summary.json. Until this step
# existed the page was a hand-edited file whose numbers only moved when
# somebody remembered to re-run a script — which is how the per-trade
# figures drifted away from the frozen baseline in the first place.
# It emits the w9:label-notes markers, so the label section below is
# re-injected into the regenerated body.
python3 scripts/rewrite_methodology_v2.py 2>&1 | tail -2
python3 scripts/build_label_notes.py 2>&1 | tail -2

# --- Step 7b: sitemap.xml + llms.txt ---
# Both files were previously outside the pipeline. llms.txt was last written
# 2026-09-06 and spent a month telling AI answer engines to "cite these" figures
# (T+10 +3.05%, 121 signals) that the site had already retracted, plus the v1
# strategy names that are switched off. A file that no build step regenerates
# does not stay true.
echo
echo "[7b] Sitemap + llms.txt..."
python3 scripts/build_sitemap.py 2>&1 | tail -2
python3 scripts/build_seo.py 2>&1 | tail -2
# 2026-10-02: /insights.html shipped hard-coded index levels (HSI 18,420,
# USD/JPY 142.8) written on 2026-09-03 while the real closes were 24,613 /
# 157.95 — a 25% error on a site that claims "zero LLM hallucination".
# This re-fetches the index strip from Yahoo Finance on every build.
python3 scripts/build_insights_index.py \
  --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" 2>&1 | tail -1
# Market Radar on the same page. Must run after build_insights_index so the
# top strip and the cards below it are stamped from the same session — they
# used to disagree (strip 23,972 vs a hand-typed card reading 18,420).
python3 scripts/build_insights_radar.py \
  --asof-hk "$ASOF_HK" --asof-us "$ASOF_US" --asof-jp "$ASOF_JP" 2>&1 | tail -1
# The v2 limit-buy plan moved UP to step 4b: it has to exist BEFORE the
# pages that quote it are rendered, not after. See the note at step 4b.
python3 scripts/build_backtest_page.py 2>&1 | tail -1
# /research/negative-results/ — the page that publishes the site's own failed
# tests. It quotes public/v2-signals.json (the per-trade figures), so it has
# to be rebuilt AFTER the signals above, or it would carry yesterday's
# numbers while the rest of the site carries today's. The research reports
# it also quotes (reports/*.json) are frozen artefacts and do not change.
python3 scripts/build_honest_results_page.py 2>&1 | tail -1
# /research/selection-dead/ — the Direction A test itself: the question, the
# design, the pre-registered bar and all eight cells, read from the same two
# Direction A reports the failure log above quotes. Same rule as the page
# above: if a source report is missing the build stops rather than shipping a
# plausible placeholder.
python3 scripts/build_selection_dead_page.py 2>&1 | tail -1
python3 scripts/build_fill_rate_page.py 2>&1 | tail -1
python3 scripts/build_forward_record_page.py 2>&1 | tail -1
# /track-record/ — the measured bar (read from data/control_test.csv) beside the
# user's own logged trades (data/track_record.json). Writes HTML, so it has to
# sit before finalize.py below, like every other writer.
python3 scripts/build_track_record.py 2>&1 | tail -3

# --- Step 7d: equity curves -------------------------------------------------
# 2026-10-13. build_equity_curves.py was never called from here, so the four
# equity-curve pages were whatever the last MANUAL run left behind — they were
# still dated Oct 10 while everything else moved daily. A page nothing rebuilds
# is a page that quietly stops being true. The v2 export itself
# (v2_equity_export.py) is a ~9-year portfolio simulation and stays manual; only
# the render is cheap enough to run every build, which is all that is needed for
# the footer to keep its provenance honest.
echo
echo "[7d] Equity curves (v2 render from data/v2_equity_trades.json)..."
python3 scripts/build_equity_curves.py 2>&1 | tail -6 || echo "  equity curves (continue anyway)"

# --- Step 7e: the OG image ---------------------------------------------------
# 2026-10-29. The OG card is scraped into other people's pages, and its big
# number (the v2 universe total) is the one figure that changes whenever the
# universe turns over. Nothing in the pipeline regenerated it: the image was
# from 2026-10-20 while the site had moved on, and the self-test caught it
# only because the sidecar next to the image still said "433".
#
# The generator REFUSES to fall back to a literal when an artifact is missing
# (it raises), so a missing source stops the build instead of painting a
# plausible stale number. That is the behaviour wanted here — it is why the
# step is allowed to fail the build rather than being wrapped in "|| continue".
#
# It runs after build_dashboard (the published ticker tree is what it counts)
# and before finalize (it writes public/og-image.png).
echo
echo "[7e] OG image (universe total read from the published tree)..."
python3 scripts/generate_og_image.py 2>&1 | tail -2

# --- Step 7c: final normalisation pass. MUST be the last thing that touches
# public/ before the commit. build_backtest_page / build_insights_index /
# build_insights_radar / build_v2_signals all run after build_static.py, and
# each writes HTML of its own — so they re-introduce whatever build_static's
# post-passes just fixed. On 2026-10-07 backtest.html shipped "T-1 · 2026-10-06"
# while every market page carried its own market's date. Re-ordering the chain
# would only hold until the next builder is added after it; this makes "run the
# passes once more, last" the single obvious final step. Idempotent.
#
# 2026-10-14: this used to run AFTER the self-test gate. That order made the
# gate judge a tree finalize was about to rewrite, so it structurally could not
# catch anything finalize repairs — and on 2026-10-14 it failed for precisely
# that reason. backtest.html and track-record/index.html still carried a single
# "2026-10-14" badge because site_label() collapses to one date only while all
# three markets share a session. The moment HK/JP ran on the 14th and the US on
# the 13th, the correct label became the composite "2026-10-14 · US 2026-10-13"
# — and the gate was inspecting the tree before the writer that produces it had
# run. A gate must judge what actually ships, so finalize runs first.
echo
echo "[7c] Final normalisation (badge / css hash / nav dedupe / faq links)..."
python3 scripts/finalize.py 2>&1 | tail -4

# --- Step 5d: self-test gate -------------------------------------------------
# 2026-10-12. self_test.py existed but nothing ran it, so it could not stop
# anything: the same way refresh.sh silently skipped stale charts, the guard
# itself was never wired in. It also caught two real defects on its first run
# (3 orphan ticker pages whose assets were never content-stamped).
#
# Runs AFTER finalize.py because it is a read-only gate on the shipped tree. It
# writes nothing to public/, so following finalize does not break the
# "finalize is the last writer" invariant — it IS that invariant.
echo
echo "[5d] self-test gate (must be green before deploy)..."
# Run ONCE, not twice. This used to run the suite once for the log tail and
# then again for the exit code — the same 8 seconds of work twice, and a
# window in which the two runs could see different trees. The log goes to
# logs/ (gitignored) so a failure can be read after the fact.
SELFTEST_LOG="logs/selftest.log"
mkdir -p logs
if ! python3 scripts/self_test.py >"$SELFTEST_LOG" 2>&1; then
  tail -20 "$SELFTEST_LOG"
  echo "  ✗ self-test FAILED — refusing to deploy"
  exit 1
fi
tail -6 "$SELFTEST_LOG"
echo "  ✓ self-test green"

# --- Step 5c: commit BEFORE the gate ---------------------------------------
# 2026-11-27: the commit used to happen AFTER the deploy gate. The gate
# writes a receipt that names the commit it cleared (git_commit), and the
# receipt from the 11-27 run said c42441e6a while the tree that was
# actually published was 3bd93177b - the published artefact claimed a
# commit that was not the commit it came from. The gate is the thing that
# says "this exact commit is what I cleared"; a gate that runs before the
# commit it clears cleared a different tree. Committing does not change
# public/, so the tree the gate judges is identical either way - but now
# the receipt names the commit that is about to be published.
echo
echo "[5c] Committing the tree the gate is about to judge..."
bash scripts/git_housekeeping.sh 2>&1 | tail -2
git add -A
git commit -m "chore: refresh T-1 data ($DATA_DATE)" || echo "  no changes to commit"
echo "  HEAD: $(git log --oneline -1)"

# --- Step 5e: A2 deploy gate (fail-closed) ----------------------------------
# 2026-10-20. The self-test above proves the tree is internally consistent.
# The A2 gate proves the artefact that is about to be published says WHERE it
# came from: a receipt naming the engine, the engine version, the commit, the
# config hash and the hash of every input; that the version matches the pin in
# config/engine_versions.json; that none of those inputs has changed since;
# and that the self-test passes right now — it runs the suite itself rather
# than trusting a boolean handed to it, because a boolean handed to the gate
# is exactly the kind of thing a broken pipeline hands over.
#
# It is a separate step on purpose. A gate that only runs when somebody
# remembers to run it is not a gate.
#
# Fail-closed: a non-zero exit here stops the deploy below. There is no
# --force and no warning-only mode.
echo
echo "[5e] A2 deploy gate (receipts + pinned version + input drift)..."
if ! python3 scripts/deploy_gate.py; then
  echo "  ✗ A2 deploy gate FAILED — refusing to deploy"
  exit 1
fi
echo "  ✓ A2 deploy gate green"

# --- Step 6: Git commit + wrangler deploy ---
# Finder drops .DS_Store into .git/refs/heads/, which git reads as a ref and
# reports as badRefName. A junk ref also breaks `git bundle --all`. Clear it
# before the commit so fsck output stays readable and backups keep working.
# The commit moved UP, to step 5c, above the deploy gate: the gate must
# judge the exact commit that is about to be published, and the receipt it
# writes names that commit. Nothing to do here but the optional push.
# 2026-10-20: the push used to be unconditional, and it pushed a FIXED branch
# name — `main` — regardless of which branch the build actually ran on. A
# refresh executed on a feature branch therefore published a different branch
# than the one that was built and tested, and the commits it made were never
# on it. The deploy does not need git: wrangler uploads the staged files.
#
# The push is now opt-in (W9_PUSH=1) and pushes the branch that was actually
# built, so what reaches the remote is what was tested.
if [ "${W9_PUSH:-0}" = "1" ]; then
  git push origin "${W9_PUSH_BRANCH:-$(git rev-parse --abbrev-ref HEAD)}" 2>&1 | tail -3
else
  echo "  git push skipped (the deploy does not need it; set W9_PUSH=1 to push $(git rev-parse --abbrev-ref HEAD))"
fi

# 2026-10-01: this repo lives under ~/Documents, which is iCloud-Drive-backed.
# Uploading straight from ./public made wrangler crawl 6,752 files at ~0.8 files/s
# (each file is an on-demand iCloud download) — 25 min with zero upload progress,
# plus wrangler's own `git status` dirty check hung for the same reason.
# Fix: mirror public/ to local disk with a 24-way parallel copy first, then deploy
# the mirror from OUTSIDE the git work tree (no repo => wrangler skips the git check).
# Measured: 25+ min -> 13.3 s upload.
# 2026-10-31: this was `rm -rf "$STAGE"; mkdir -p "$STAGE"`. Two problems:
# a destructive delete of a variable path is blocked by the safety policy
# (and a typo would delete something else), and a fixed path means two runs
# cannot overlap. A timestamped directory fixes both — and /tmp is a RAM disk
# on macOS, so the stages are reclaimed on reboot without any cleanup code.
STAGE="/tmp/w9pub-$(date +%Y%m%d-%H%M%S)"
echo
echo "[6b/7] Staging public/ to local disk (parallel iCloud materialisation)..."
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
# dies BEFORE the deploy, and the refresh ends in a failure that has nothing
# to do with the data. The Python walk below does the same job (same
# exclusions, same copy) and cannot fail that way. Verified on the
# 2026-11-14 refresh: 3,208 files copied, 470 duplicate top-level ohlc json
# pruned, deploy uploaded in 2.84s.
python3 - public "$STAGE" <<'PY'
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

# The API token can upload but cannot list accounts, so wrangler's account
# discovery fails unless the account id is supplied explicitly.
export CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-569063f557ea8d8f2c3f7d214c9ead8c}"

_deploy_out=$( ( cd /tmp && npx -y wrangler@4.105.0 pages deploy "$(basename "$STAGE")" \
  --project-name=leeks-terminal \
  --commit-dirty=true ) 2>&1 | tail -5 )
printf '%s' "$_deploy_out"
_deploy_id=$(printf '%s' "$_deploy_out" | grep -oE 'https://[a-z0-9]+[.]leeks-terminal[.]pages[.]dev' | head -1)

# 2026-11-22 — Item 4, layer (c): read the LIVE page back and check it
# shows this build. It runs AFTER the deploy, because before the deploy
# the live page is by definition the previous build. The gate decides for
# itself whether the read-back is in force.
if ! python3 scripts/deploy_gate.py --readback --deploy-id "${_deploy_id:-unknown}"; then
  echo "  ✗ A2 read-back FAILED — the live page does not show this build"
  exit 1
fi

echo
# Record the outcome: the next build (and the page) must be able to
# see that this one worked, and why it worked.
_w9_sessions=$(python3 - <<'PY'
import json, pathlib
try:
    d = json.loads(pathlib.Path("data/market_sessions.json").read_text())
    print(json.dumps({k: v.get("latest_closed_session", "")
                      for k, v in (d.get("markets") or {}).items()}))
except Exception:
    print("{}")
PY
)
_w9_fail_recorded=1
python3 scripts/build_state.py --record pass --sessions "$_w9_sessions" || true

echo "=== Done at $(date '+%Y-%m-%d %H:%M:%S') ==="
echo "Live: https://www.win9you.com/"
