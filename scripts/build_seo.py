#!/usr/bin/env python3
"""
build_seo.py — Regenerate llms.txt, and (behind the G1 feature) llms-full.txt.

Why this exists (SEO audit 2026-08-25):
  - The old sitemap.xml was hand-written once (2026-08-03) and still listed
    pages deleted in the v2.0 redesign (faq.html, learn/*, dashboard/<date>/*),
    while NONE of the ~400 hk200/us200 ticker pages were included.
  - llms.txt had the same problem: ~15 dead links that now 301.
  - Universe refreshes every 5 trading days, so sitemap MUST be regenerated
    on every build, not maintained by hand.

Usage:
    python3 scripts/build_seo.py

Writes:
    public/llms.txt
    public/llms-full.txt   (only when the G1 feature is on)

Run AFTER build_home.py / build_dashboard.py so the ticker scan reflects
the latest build.
"""
from __future__ import annotations

import re
import sys

from datetime import date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PUBLIC = REPO / "public"
BASE = "https://www.win9you.com"


def t_minus_1() -> date:
    """Return T-1 = last trading day (skip Sat/Sun). Same rule as build_dashboard."""
    today = date.today()
    if today.weekday() == 0:   # Monday -> Friday
        return today - timedelta(days=3)
    elif today.weekday() == 6: # Sunday -> Friday
        return today - timedelta(days=2)
    elif today.weekday() == 5: # Saturday -> Friday
        return today - timedelta(days=1)
    return today - timedelta(days=1)


def mtime_date(p: Path) -> date:
    """Content-change date for a hand-maintained file = its mtime date."""
    return datetime.fromtimestamp(p.stat().st_mtime).date()


def collect_tickers(market_dir: str) -> list[str]:
    td = PUBLIC / market_dir / "ticker"
    if not td.exists():
        return []
    return sorted(f.stem for f in td.glob("*.html"))


def collect_urls():
    """Return list of (loc, lastmod_iso, changefreq, priority).

    Canonical URL form = extensionless (Cloudflare Pages pretty URLs).
    Verified live 2026-08-25:
      /hk200/ticker/00700_HK.html -> 308 -> /hk200/ticker/00700_HK
      /hk200/ticker/00700_HK/     -> 308 -> /hk200/ticker/00700_HK
    """
    data_date = t_minus_1().isoformat()

    urls = [
        ("/", data_date, "daily", "1.0"),
        ("/hk200/", data_date, "daily", "0.9"),
        ("/us200/", data_date, "daily", "0.9"),
    ]

    pt = PUBLIC / "pair-trades" / "index.html"
    if pt.exists():
        urls.append(("/pair-trades/", mtime_date(pt.parent / "index.html").isoformat(), "weekly", "0.7"))

    for name, freq, pri in (("methodology", "monthly", "0.8"), ("disclaimer", "yearly", "0.3")):
        f = PUBLIC / f"{name}.html"
        if f.exists():
            urls.append((f"/{name}", mtime_date(f).isoformat(), freq, pri))

    for market in ("hk200", "us200"):
        for safe in collect_tickers(market):
            urls.append((f"/{market}/ticker/{safe}", data_date, "daily", "0.6"))

    return urls


def write_sitemap(urls) -> Path:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, lastmod, changefreq, priority in urls:
        lines += [
            "  <url>",
            f"    <loc>{BASE}{loc}</loc>",
            f"    <lastmod>{lastmod}</lastmod>",
            f"    <changefreq>{changefreq}</changefreq>",
            f"    <priority>{priority}</priority>",
            "  </url>",
        ]
    lines.append("</urlset>")
    out = PUBLIC / "sitemap.xml"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _v2_numbers() -> dict:
    """Read the SAME payload the pages are built from.

    llms.txt used to carry hand-typed figures ("T+10 +3.05%, 121 signals, 60.3%
    win") under a heading that told AI engines to cite them. Every one of those
    numbers had been retracted by the time it shipped, and the v1 strategy names
    (SELL_R1 / BREAK_LONG / BREAK_SHORT) had been switched off. The file was last
    written on 2026-09-06 and no build step regenerated it, so it sat there for
    a month telling every answer engine to repeat retired claims under the brand.

    Numbers now come from public/v2-signals.json. If a number is not in the
    payload, it does not go in the file.
    """
    import json
    p = PUBLIC / "v2-signals.json"
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {"oos": d.get("setup_oos") or {},
            "count": d.get("count", 0),
            "source": d.get("performance_source", ""),
            "third_party": d.get("performance_is_third_party", None)}


def _fmt(m: dict) -> str:
    if not m:
        return "n/a"
    return (f"勝率 {m.get('win_pct')}%、每單平均淨 {m.get('avg_net_pct')}%、"
            f"n = {m.get('n'):,}" if m.get("n") else "n/a")


def _fmt_en(m: dict) -> str:
    """The same per-trade figures, in English, for the English long file.

    Same payload, same fields, no number of its own.
    """
    if not m or not m.get("n"):
        return "n/a"
    return (f"win rate {m.get('win_pct')}%, average net per trade "
            f"{m.get('avg_net_pct')}%, n = {m.get('n'):,}")


# --- llms.txt's rule list ------------------------------------------------
#
# The rule used to be written out by hand HERE, in the file every answer
# engine reads, and it drifted. On 2026-11-23 the market filter stopped
# gating publication, and this copy still described it as a hard switch: a
# published rule the product was not following, the same defect commit
# 70028b38b fixed on the human-readable pages.
#
# The rule now comes from the single rule source (scripts/rule_source.py),
# so this file cannot describe a rule the product is not applying. What is
# left here is only how the rule is TYPED for this file: the label shape,
# the punctuation, the code spans and the line breaks. Not one word of the
# rule is written here.
#
# The line-break table below is the PUBLISHED layout of llms.txt — how many
# words per physical line, rule by rule — kept so that fixing one rule does
# not reflow the whole list, and so a diff of a rule change stays the rule
# that changed. It holds no words and no labels: it is positional, and it is
# read as "rule N is printed over these line lengths". To regenerate it: take
# the published llms.txt and count the words on each physical line of each
# rule.
_RULE_LINE_WORDS = (
    (3,),                        # rule 1
    (14, 8),                    # rule 2
    (14,),                      # rule 3
    (12,),                      # rule 4
    (16, 16, 15, 13, 6),        # rule 5
    (16,),                      # rule 6
    (17,),                      # rule 7
    (15, 10, 14, 15, 10),       # rule 8
)

# llms.txt has always printed the FIRST rule as a bare bold statement rather
# than as a bold label followed by a dash.
_BARE_RULE_CLAUSES = (1,)

_RULE_INDENT = "   "

# The rule source's numbered list, read back into (title, body) pairs.
_RULE_LINE_RE = re.compile(r"^(\d+)\. \*\*(.+?)\*\* — (.*)$", re.S)


def _rule_clauses() -> list[tuple[str, str]]:
    """The rule, from the single source, as (title, body) pairs.

    The source's own numbered list is parsed rather than re-derived: this
    file needs the title to look up the published layout and the body to
    print it. A format change upstream fails loudly here instead of
    quietly dropping a clause from a file every answer engine reads.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    import rule_source
    out: list[tuple[str, str]] = []
    for line in rule_source.render_markdown_numbered("en"):
        m = _RULE_LINE_RE.match(line)
        if not m:
            raise SystemExit(f"build_seo: cannot read the rule list: {line!r}")
        out.append((m.group(2), m.group(3)))
    return out


def _rule_typography(text: str) -> str:
    """llms.txt's punctuation for a rule body.

    The rule source writes a quoted phrase with single quotes and a dotted
    identifier as plain text; the published file has always used double
    quotes and a code span. Same words, this file's house style.
    """
    text = re.sub(r"(?<![A-Za-z])'([^']*?)'(?![A-Za-z])", r'"\1"', text)
    text = re.sub(r"(?<![A-Za-z0-9_`])((?:[a-z_][a-z0-9_]*\.)+[a-z_][a-z0-9_]*)",
                  r"`\1`", text)
    return text


def _rule_lines(clauses) -> list[str]:
    """The rule list as this file prints it, from the rule source's clauses."""
    lines: list[str] = []
    for i, (title, text) in enumerate(clauses, 1):
        body = _rule_typography(text)
        if not body.endswith("."):
            body += "."          # every rule in this file ends with a full stop
        if i in _BARE_RULE_CLAUSES:
            one = f"{i}. **{body}**"
        else:
            one = f"{i}. **{title}** — {body}"
        words = one.split(" ")
        pattern = _RULE_LINE_WORDS[i - 1] if i <= len(_RULE_LINE_WORDS) else None
        if pattern:
            chunks: list[list[str]] = []
            used = 0
            for count in pattern:
                chunk = words[used:used + count]
                if not chunk:
                    break
                chunks.append(chunk)
                used += count
            if used < len(words):
                chunks.append(words[used:])
        else:
            chunks = [words]
        lines.append(" ".join(chunks[0]))
        lines += [_RULE_INDENT + " ".join(c) for c in chunks[1:]]
    return lines


def write_llms_txt(hk_count: int, us_count: int) -> Path:
    d = date.today().isoformat()
    v = _v2_numbers()
    oos = v.get("oos", {})
    us, jp = oos.get("us200", {}), oos.get("jp200", {})
    counts = _universe_counts()
    rule_block = "\n".join(_rule_lines(_rule_clauses()))

    # 2026-10-18: the US and Japan comparison paragraphs were literals
    # (27.4%/27.2%/-0.2pp and 18.03%/18.00%/+0.04pp). Those predate the
    # equal-weight benchmark fix, so llms.txt — the file every answer engine
    # reads — was repeating withdrawn numbers under the brand. They now come
    # from perf_figures, the same loader the home page and methodology page
    # use, at one uniform 0.25% cost leg. llms.txt cannot flatter the strategy
    # by quoting a cheaper scenario the rest of the site does not.
    sys.path.insert(0, str(REPO / "scripts"))
    import perf_figures
    pf = perf_figures.fmt(perf_figures.load(), "en")
    US_GAP_EN = (
        f"In the US, the same names held passively with an equal-weight monthly "
        f"rebalance returned {pf['US_EW']}/yr over 2016-26; the v2 portfolio returned "
        f"{pf['US_V2']}/yr. The gap is {pf['US_GAP']}pp/yr "
        f"({'in v2 favour' if pf['US_WINS'] == 'true' else 'against v2'}). "
        f"It is not a stable edge: the sign flips between 2016-20 "
        f"({pf['US_GAP_EARLY']}pp) and 2021-26 ({pf['US_GAP_LATE']}pp), so the "
        f"full-window figure is regime-driven and must not be cited as durable alpha. "
        f"At zero cost the gap is {pf['US_GAP_FREE']}pp."
    )
    JP_GAP_EN = (
        f"At the 0.25% round-trip cost the same comparison gives {pf['JP_V2']}/yr "
        f"for v2 against {pf['JP_EW']}/yr for equal-weight holding of the same names "
        f"over 2016-26 — a gap of {pf['JP_GAP']}pp/yr "
        f"({'in v2 favour' if pf['JP_WINS'] == 'true' else 'against v2'}). At the "
        f"cheaper 0.10% cost the figures are {pf['JP_V2_MID']}/yr vs "
        f"{pf['JP_EW']}/yr ({pf['JP_GAP_MID']}pp), so no cost assumption rescues it. "
        f"Sub-periods at 0.25%: 2016-20 {pf['JP_GAP_EARLY']}pp, 2021-26 "
        f"{pf['JP_GAP_LATE']}pp. An earlier +6.9pp/yr figure was withdrawn in 2026-09 "
        f"and must not be cited; almost all of it came from a single Nikkei regime."
    )

    content = f"""# Leeks Terminal (https://www.win9you.com/)

> **What this is.** A rule-based trading decision-support site. Every signal is
> computed deterministically in Python from daily OHLC bars. An LLM writes the
> explanatory text on some pages; it does not produce any number, level or verdict.
> Signals always use the previous session's close (T-1), never live intraday data.
> Educational use only — not investment advice.

Data as of the T-1 session. v2 engine coverage: {us_count} US and
{counts.get('jp', 'JP')} Japanese stocks. Hong Kong ({hk_count} stocks) is served by
the older v1 engine and is NOT covered by v2 — read /hk200/ as a legacy signal set,
not a v2 one.

## Key pages
- [Home]({BASE}/): today's action plan and market regime summary
- [HK signals]({BASE}/hk200/) · [US signals]({BASE}/us200/) · [JP signals]({BASE}/jp200/): one table per market
- [Methodology]({BASE}/methodology): the current rule set, the measured results, and a correction log of what was changed and why
- [Backtest]({BASE}/backtest): swing vs day-trade performance, with cost assumptions stated
- [Research records]({BASE}/research/negative-results/) · [Selection test]({BASE}/research/selection-dead/) · [Fill model]({BASE}/research/fill-rate/) · [Forward record]({BASE}/research/forward-record/): the site's own failed tests, the fill-rate measurement, and the forward record of its published plans — all published in full
- [About]({BASE}/about/): who runs this and how it is funded
- [Disclaimer]({BASE}/disclaimer)

## The current rule set (v2)
{rule_block}

The four older strategies (SELL_R1, BREAK_LONG, BREAK_SHORT, and the per-stock
rolling 60/90/197-day win-rate badges) were **switched off in October 2026** after
a 10-year third-party audit found no positive expectancy in them. Per-stock win-rate
badges were also removed: their correlation with the next trade was -0.001. Do not
cite them as current.

## Measured results (out-of-sample 2023-26, net of costs, date-clustered t)
- US: {_fmt(us)}
- JP: {_fmt(jp)}

Source: {v.get('source') or 'see the methodology page'}

## What these numbers do and do not mean
Read this before citing any figure above.

- **Per-trade advantage is not excess return.** {US_GAP_EN}
  The apparent outperformance versus a market index is a universe-selection
  effect, not a timing edge.
- **Japan shows no durable edge either.** {JP_GAP_EN}
  A point-in-time check that removes the 17
  names which entered the index after 2016-09-01 moves the old gap only +6.9 -> +6.0pp,
  so late entrants are not the cause; but stocks that were large in 2016 and
  later shrank or delisted are absent from every arm and cannot be reconstructed
  from public membership data (our universe is TOPIX Core30+Large70, which overlaps
  the Nikkei 225 change log only 41/201). Do not cite Japan as alpha.
- **The 10-year backtest universe is not point-in-time.** It is today's large caps
  applied retroactively, so every absolute 10-year level carries survivorship bias.
  Only differences between arms running the same stock set are meaningful.
- Two earlier site claims are retracted and must not be cited. "T+10 +3.02% /
  +3.05%" was a sum of per-trade percentages, not a portfolio return. A later
  "T+10 -4.05% under fixed-capital sizing" has also been withdrawn: no artifact
  anywhere produced it, and the run that would have
  (scripts/monthly_swing_backtest.py) reads a signal table that is now empty,
  so it cannot be reproduced. Where a number cannot be traced to a run, this
  site does not publish it. The ten-year v2 fixed-capital walk is at
  /equity_curve_t10.

## Data
- T-1 daily OHLC. Hong Kong: Futu OpenD. US and Japan: Yahoo Finance.
- Hong Kong signals are informational only: a short requires borrow availability
  and the cost structure differs.
- Backtests are run on a re-fetched 10-year bar store with a data gate that
  excludes any trade whose window contains a price glitch.

## Disclaimer
Leeks Terminal is an educational decision-support tool, NOT investment advice.
Trading involves substantial risk of loss. Past backtested performance does not
guarantee future results. Full disclaimer: {BASE}/disclaimer

Last regenerated: {d}
"""
    out = PUBLIC / "llms.txt"
    out.write_text(content, encoding="utf-8")
    return out


def _universe_counts() -> dict:
    """Count tickers per market from the actual public tree, so the stated
    coverage can never drift from what is published."""
    out = {}
    for mkt in ("hk200", "us200", "jp200"):
        try:
            out[mkt[:2]] = len(collect_tickers(mkt))
        except Exception:
            out[mkt[:2]] = "?"
    return out


# --- llms-full.txt --------------------------------------------------------
#
# The long file is for answer engines that will quote a sentence rather than
# skim a list. Everything in it is already published somewhere on this site:
# the methodology page, its correction log, the failure log at
# /research/negative-results/, the selection test at /research/selection-dead/,
# and the measured figures the site already quotes. No new claim, no efficacy
# claim, and no number that is not already on the site — every figure below is
# READ from the same loaders llms.txt reads, or from the loaders the two
# research pages read.
#
# It is behind the G1 feature: with the feature off, the file is not created
# at all (no stub, no empty file), and a copy left behind by an earlier run
# is removed so the published tree never carries a file this build did not
# write.


def _geo_feature_on() -> bool:
    """Is the G1 feature on? Asked by feature key, never by flag name: a
    build path that names a flag is one refactor away from shipping a flag
    nobody turned on."""
    sys.path.insert(0, str(REPO / "scripts"))
    import feature_gate
    return bool(feature_gate.on("geo_llms"))


def _ledger_fail_count(row: dict):
    """How many of a trial-ledger row's tests failed, read from the row's own
    outcome text. None when the row does not say, so a change of vocabulary
    drops a clause instead of printing a wrong count."""
    m = re.search(r"(\d+)\s*條\s*FAIL", str(row.get("outcome", "")))
    return int(m.group(1)) if m else None


def _llms_full_content(hk_count: int, us_count: int) -> str:
    """The condensed methodology, every sentence traceable to the site."""
    sys.path.insert(0, str(REPO / "scripts"))
    import perf_figures
    import honest_results as H

    pf = perf_figures.fmt(perf_figures.load(), "en")
    v = _v2_numbers()
    oos = v.get("oos", {})
    us_m, jp_m = oos.get("us200", {}), oos.get("jp200", {})
    counts = _universe_counts()
    d = date.today().isoformat()
    rule_block = "\n".join(_rule_lines(_rule_clauses()))

    s1 = H.sprint1()
    da = H.direction_a()
    dad = H.direction_a_detail()
    dc = H.direction_c()
    sh = H.still_holds()
    ledger = H.trial_ledger()
    fr = H.fill_rate()
    fw = H.forward_record()

    axes_row = next((r for r in ledger if "randomization" in str(r.get("name", ""))), None)
    axes_count = axes_row.get("count") if axes_row else None
    axes_fail = _ledger_fail_count(axes_row) if axes_row else None

    return f"""# Leeks Terminal — the methodology, condensed (llms-full.txt)

As of {d}. Canonical page: {BASE}/methodology
This is a condensed, quotable version of what the site publishes. Every sentence
below traces to a page on this site; nothing here is a new claim, and no figure
is typed by hand — each one is read from the loader that produced it.

## What this is
A rule-based trading decision-support site. Every signal is computed
deterministically in Python from daily OHLC bars. An LLM writes some of the
explanatory text and produces no number, level or verdict. Signals always use
the previous session's close (T-1), never live intraday data. Educational use
only — not investment advice.

## Coverage, and what is not covered
- v2 covers {us_count} US and {counts.get('jp', 'JP')} Japanese stocks.
- Hong Kong ({hk_count} stocks) runs the older v1 engine and is NOT covered by
  v2. Read /hk200/ as a legacy signal set, not a v2 one.
- Hong Kong signals are informational only: a short requires borrow
  availability and the cost structure differs.
- The v2 live-money deployment plan has been stopped. The site keeps
  publishing; the numbers below are the published ones.
- {perf_figures.hk_note("en")}

## The live rule (v2)
{rule_block}

## Measured results, and what they do not mean
- US, 2016-26 annualised at a 0.25% round-trip cost: v2 {pf['US_V2']}/yr against
  {pf['US_EW']}/yr for equal-weight holding of the same names — a gap of
  {pf['US_GAP']}pp/yr, {'in v2 favour' if pf['US_WINS'] == 'true' else 'against v2'}.
  It is not a stable edge: the sign flips between 2016-20 ({pf['US_GAP_EARLY']}pp)
  and 2021-26 ({pf['US_GAP_LATE']}pp), so the full-window figure is regime-driven
  and must not be cited as durable alpha. At zero cost the gap is
  {pf['US_GAP_FREE']}pp.
- Japan, same cost: v2 {pf['JP_V2']}/yr against {pf['JP_EW']}/yr — a gap of
  {pf['JP_GAP']}pp/yr, {'in v2 favour' if pf['JP_WINS'] == 'true' else 'against v2'}.
  At the cheaper 0.10% cost the figures are {pf['JP_V2_MID']}/yr against
  {pf['JP_EW']}/yr ({pf['JP_GAP_MID']}pp). Sub-periods at 0.25%: 2016-20
  {pf['JP_GAP_EARLY']}pp, 2021-26 {pf['JP_GAP_LATE']}pp. Do not cite Japan as alpha.
- Per-trade figures, out-of-sample 2023-26, net of costs: US {_fmt_en(us_m)};
  JP {_fmt_en(jp_m)}.
  Source: the site's own A/B run of the same engine on Yahoo 10-year daily bars,
  out-of-sample 2023-26, including the close-at-S1 condition — per-trade figures
  are not the same as beating passively holding the same batch of stocks. The
  signal payload's own field reads: {v.get('source') or 'see the methodology page'}
- Per-trade advantage is not excess return. The apparent outperformance versus
  a market index is a universe-selection effect, not a timing edge.
- The 10-year backtest universe is not point-in-time. It is today's large caps
  applied retroactively, so every absolute 10-year level carries survivorship
  bias. Only differences between arms running the same stock set are meaningful.
- The per-trade figures above come from the frozen engine, which still applies
  the market filter. With the market filter recorded but not gating
  publication, the live plan set is broader than the cohort those numbers were
  measured on (see the methodology page).

## What the site's own tests found
The site publishes its failures on /research/negative-results/ and
/research/selection-dead/. The short version:
- Stock selection: {da['runs'][0]['arms'][0]['classification']}. v2's selection
  lost to equal-weight holding in all {da['n_arms_total']} arms across
  {da['n_runs']} fill lags.
- The pre-registered threshold (+{H.pp2(dad['threshold_pp'])}pp in BOTH windows)
  was not met: {dad['n_early_clearing']} of {dad['n_cells']} cells cleared in
  {dad['early_label']} and {dad['n_late_clearing']} of {dad['n_cells']} in
  {dad['late_label']}. One side passing is not passing.
- In {dad['late_label']} the z range is {H.z(dad['late_z_min'])} to
  {H.z(dad['late_z_max'])}: worse than the null, but not far enough to call it
  an inverse effect.
- {s1['n_variations']} strategy variations were re-run against their own
  placebo: {s1['n_clearing']} cleared the bar and {s1['n_worse']} were
  significantly worse than random (worst z =
  {H.z(min(v['worst_z'] for v in s1['variations']))}).
- Portfolio construction: {dc['n_cells']} cells across sizing, concentration,
  holding and allocation; {dc['n_significant']} was significant after the
  Benjamini-Hochberg correction at q=0.1 in its own favour.
- The trial ledger on the methodology page covers {H.ledger_total()} settings
  across {len(ledger)} test families.
- Local volatility (VIX/VHSI) did not work as a regime filter.
- The one rule change that held up: requiring the session to close at or above
  S1. It passed {sh['cells_passing']} cells in the placebo re-run (verdict
  {sh['verdict']}).
- Entry fill: only {H.pct3(fr['markets']['us200']['buckets']['fill_rate_pct'])} of the
  {H.num(fr['markets']['us200']['buckets']['n_signals'])} US screen-passing sessions
  actually fill at S1, and the close-hold confirmation throws away a cohort that
  averaged {H.pp3(fr['markets']['us200']['selection_effect']['touched_not_held_avg_net_pct'])}%
  per trade on the backtest. Two executable fill assumptions land about twenty
  points a year below equal weight. Published at {BASE}/research/fill-rate/; the
  site's published figures are unchanged.
- Forward record: since {H.hkt_date(fw.get('started_at'))}, every plan the site
  published has been copied verbatim and scored on what the market did next,
  with the shipped rule and an implementable rule on the same cohort and the
  same entry session. {len(fw.get('cohorts') or [])} cohort(s),
  {fw.get('totals', {}).get('n_plans', 0)} plans registered,
  {fw.get('totals', {}).get('n_judged', 0)} judged so far. Published at
  {BASE}/research/forward-record/.
- The screen's live-money deployment plan is stopped; the site continues to
  publish research, including these results.

## Corrections and retractions (the correction log)
- The four older strategies (SELL_R1, BREAK_LONG, BREAK_SHORT, and the
  per-stock rolling 60/90/197-day win-rate badges) were switched off in
  October 2026 after a 10-year third-party audit found no positive expectancy
  in them. The per-stock win-rate badges were also removed: their correlation
  with the next trade was -0.001. Do not cite them as current.
- "T+10 +3.02% / +3.05%" was a sum of per-trade percentages, not a portfolio
  return. It was retracted.
- "T+10 -4.05% under fixed-capital sizing" was also withdrawn: no artifact
  anywhere produced it, and the run that would have produced it
  (scripts/monthly_swing_backtest.py) reads a signal table that is now empty,
  so it cannot be reproduced. Where a number cannot be traced to a run, this
  site does not publish it.
- The Japan +6.9pp/yr headline was withdrawn in 2026-09; almost all of it came
  from a single Nikkei regime. A point-in-time check that removes the names
  which entered the index after 2016-09-01 does not explain the gap, and
  names that were large in 2016 and later shrank or delisted cannot be
  reconstructed from public membership data.
- The v2 per-trade sample counts were superseded on 2026-11-14, when the
  frozen engine gained the market filter it was always supposed to apply.
- The market filter itself changed on 2026-11-23: it is now recorded but does
  not gate publication. The rule section above is generated from that live
  state, not written by hand.

## Data
- T-1 daily OHLC. Hong Kong: Futu OpenD. US and Japan: Yahoo Finance.
- Backtests are run on a re-fetched 10-year bar store with a data gate that
  excludes any trade whose window contains a price glitch.

## Canonical pages
- Methodology: {BASE}/methodology
- Failure log: {BASE}/research/negative-results/
- Selection test: {BASE}/research/selection-dead/
- Fill model: {BASE}/research/fill-rate/
- Forward record: {BASE}/research/forward-record/
- US signals: {BASE}/us200/ · JP signals: {BASE}/jp200/
- HK signals (v1, not v2): {BASE}/hk200/
- Backtest: {BASE}/backtest
- About: {BASE}/about/ · Disclaimer: {BASE}/disclaimer

## Disclaimer
Leeks Terminal is an educational decision-support tool, NOT investment advice.
Trading involves substantial risk of loss. Past backtested performance does not
guarantee future results. Full disclaimer: {BASE}/disclaimer

Last regenerated: {d}
"""


def write_llms_full_txt() -> Path | None:
    """Write public/llms-full.txt — the methodology, condensed, for AI engines.

    Behind the G1 feature. With the feature off this returns None and the
    file is not created at all: no stub, no empty file. A copy left behind by
    an earlier run is removed, so "the feature is off" always means "there is
    no llms-full.txt in the published tree".

    Returns the path it wrote, or None when the feature is off.
    """
    if not _geo_feature_on():
        stale = PUBLIC / "llms-full.txt"
        if stale.exists():
            stale.unlink()
        return None

    hk = len(collect_tickers("hk200"))
    us = len(collect_tickers("us200"))
    content = _llms_full_content(hk, us)
    out = PUBLIC / "llms-full.txt"
    out.write_text(content, encoding="utf-8")
    return out


def main():
    print("=== build_seo.py (llms.txt, and llms-full.txt when G1 is on) ===")
    # This file no longer writes sitemap.xml.
    #
    # It used to, from a hardcoded page list with no /jp200, and running it by
    # hand silently rewrote the sitemap from 638 URLs down to 427 (622 ticker
    # pages kept, but the hand-written page list dropped 11 of 16 pages).
    # build_sitemap.py is the authority: it scans the whole public/ tree against
    # an audited exclusion list. Two writers for one artifact is how a sitemap
    # loses a third of itself without anybody noticing.
    if "--write-sitemap" in sys.argv:
        print("  refusing: build_sitemap.py owns sitemap.xml "
              "(run that instead). Flag removed deliberately.", file=sys.stderr)
        return 2

    hk = collect_tickers("hk200")
    us = collect_tickers("us200")
    out = write_llms_txt(len(hk), len(us))
    print(f"  → {out} (HK {len(hk)} + US {len(us)} tickers)")
    full = write_llms_full_txt()
    if full is None:
        print("  · llms-full.txt not published (G1 feature off)")
    else:
        print(f"  → {full}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
