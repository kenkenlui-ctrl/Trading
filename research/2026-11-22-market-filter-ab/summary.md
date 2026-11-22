# Market filter: ON vs OFF

Generated 2026-11-22T23:00:01+08:00 · research only · nothing deployed, nothing pushed.

> **READ THIS FIRST (2026-11-23).** The portfolio this study measures is NOT the
> site's capital construction: it holds 100% of capital, equal-weighted across
> every open position, rebalanced every session, against a static equal-weight
> hold of the universe. The same trades under the site's own rules (10 slots,
> 1% of equity risked per trade, 10% notional per name, idle cash at zero) do
> NOT beat equal weight — the +15.32pp/yr (US) headline below is a construction
> artefact, not a selection edge, and the "2021-26 the filter deepened the
> drawdown" reading does not survive the site's capital rules either. Read
> `research/2026-11-23-construction-decomposition/` before quoting anything from
> this file. The VERDICT (FAIL, both markets) does survive that decomposition
> unchanged.

## The question

The v2 rule publishes long-only plans, and the published rule text also lists a market filter: the market index must be above its own 200-day MA or the market publishes nothing. What is that filter worth?

## The rule, held constant

- Rule: v2 long: limit BUY at S1, close-hold confirmation, stop S1x(1-3xATR%), exit at the close of the 10th session after the fill
- Cost: flat 0.25% round trip, both markets, charged once per round trip
- The only difference between the arms: the single flipped condition is the market gate (scripts/v2engine/market_filter.py); both arms run the same executability.rerun_v2() call path
- No look-ahead: the index 200-day MA is read on the signal day's T-1 value (the same rule build_v2_signals._read_index applies at refresh), never on the entry day's close; proved by three checks in --selftest
- Portfolio: one position per symbol (no re-entry while held); each session's portfolio return is the equal-weighted average of the returns of the positions open on that session; daily returns compound; annualised by CALENDAR time

## What counts as the filter being useful

_2026-11-22, written before the numbers were read._

**Judged at: the PORTFOLIO, because a filter is a TIMING decision: it decides WHEN to be in the market, not WHICH trade is good**

- P1  the filter-on arm beats the equal-weight hold on CAGR in BOTH sub-windows (2016-20 AND 2021-26)
- P2  the filter-on arm does not DEEPEN the maximum drawdown against the filter-off arm in either sub-window — a filter that gives up return has to buy back drawdown with it
- P3  the full-window result never enters the decision: winning the full period while losing either sub-window is NOT a pass and is not counted as a plus

**Not a pass:** winning the full period while losing either sub-window.

**Context:** Direction A is already SELECTION_DEAD. If the filter-on arm cannot beat equal-weight in both sub-windows, the filter cannot rescue v2 either.

**Per-trade rule:** the arms' per-trade numbers are NOT the filter's value and are not compared across arms. Only the OVERLAP cohort — the trades both arms took — is compared per trade. The trades the filter chose not to take are not wins and not losses; they are a decision to sit out.

## The verdict

| Market | Verdict | P1 (beats equal-weight in both sub-windows) | P2 (no deeper drawdown) | P3 (full window never decides) |
|---|---|---|---|---|
| us200 | **FAIL** | True | False | True |
| jp200 | **FAIL** | False | False | True |

## Portfolio — where the filter is judged

| Market | Window | Arm | Positions | CAGR% | vs EW-hold (pp) | MaxDD% | vs OFF MaxDD (pp) | CAGR given up (pp) |
|---|---|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | filter_on | 3644 | +34.21 | +9.73 | -19.89 | +5.38 | +5.60 |
| us200 | 2016-26 (full) | filter_off | 4077 | +39.81 | +15.32 | -25.27 | — | — |
| us200 | 2016-20 | filter_on | 1305 | +38.78 | +13.00 | -19.89 | +5.38 | +1.92 |
| us200 | 2016-20 | filter_off | 1425 | +40.70 | +14.92 | -25.27 | — | — |
| us200 | 2021-26 | filter_on | 2342 | +30.87 | +6.90 | -19.27 | -4.47 | +8.29 |
| us200 | 2021-26 | filter_off | 2655 | +39.16 | +15.19 | -14.80 | — | — |
| jp200 | 2016-26 (full) | filter_on | 2603 | +28.21 | +10.28 | -26.43 | +2.94 | +9.03 |
| jp200 | 2016-26 (full) | filter_off | 3065 | +37.25 | +19.31 | -29.37 | — | — |
| jp200 | 2016-20 | filter_on | 677 | +10.46 | -6.99 | -26.43 | +2.94 | +11.26 |
| jp200 | 2016-20 | filter_off | 940 | +21.73 | +4.28 | -29.37 | — | — |
| jp200 | 2021-26 | filter_on | 1927 | +43.21 | +23.20 | -24.77 | -4.86 | +6.80 |
| jp200 | 2021-26 | filter_off | 2126 | +50.00 | +29.99 | -19.91 | — | — |

## Time in the market, year by year

- us200: the store's first session is 2016-09-01, but the rule needs 200 bars of warm-up, so the first signal it can make is 2017-07-19. The benchmark is measured from the window's first session, so the strategy begins with a cash period the benchmark did not have.
- jp200: the store's first session is 2016-09-01, but the rule needs 200 bars of warm-up, so the first signal it can make is 2017-07-26. The benchmark is measured from the window's first session, so the strategy begins with a cash period the benchmark did not have.

A filter is a timing decision, so the years it was out are part of what it does. Exposure is the share of the market's sessions on which the arm held at least one position.

| Market | Window | Arm | Year | Exposure% | Positions opened | Portfolio return% | EW-hold return% |
|---|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | filter_on | 2016 | +0.00 | 0 | +0.00 | +5.99 |
| us200 | 2016-26 (full) | filter_on | 2017 | +45.80 | 210 | +19.81 | +32.82 |
| us200 | 2016-26 (full) | filter_on | 2018 | +94.40 | 408 | +43.37 | -2.00 |
| us200 | 2016-26 (full) | filter_on | 2019 | +88.50 | 360 | +63.35 | +39.21 |
| us200 | 2016-26 (full) | filter_on | 2020 | +79.80 | 327 | +47.36 | +40.60 |
| us200 | 2016-26 (full) | filter_on | 2021 | +100.00 | 582 | +45.51 | +33.99 |
| us200 | 2016-26 (full) | filter_on | 2022 | +29.90 | 74 | -1.92 | -24.41 |
| us200 | 2016-26 (full) | filter_on | 2023 | +97.20 | 397 | +31.66 | +42.66 |
| us200 | 2016-26 (full) | filter_on | 2024 | +98.80 | 548 | +66.10 | +31.42 |
| us200 | 2016-26 (full) | filter_on | 2025 | +90.40 | 418 | +28.95 | +27.21 |
| us200 | 2016-26 (full) | filter_on | 2026 | +98.90 | 320 | +16.69 | +39.43 |
| us200 | 2016-26 (full) | filter_off | 2016 | +0.00 | 0 | +0.00 | +5.99 |
| us200 | 2016-26 (full) | filter_off | 2017 | +45.80 | 210 | +19.81 | +32.82 |
| us200 | 2016-26 (full) | filter_off | 2018 | +100.00 | 488 | +38.90 | -2.00 |
| us200 | 2016-26 (full) | filter_off | 2019 | +98.40 | 371 | +74.07 | +39.21 |
| us200 | 2016-26 (full) | filter_off | 2020 | +87.70 | 356 | +51.49 | +40.60 |
| us200 | 2016-26 (full) | filter_off | 2021 | +100.00 | 582 | +45.51 | +33.99 |
| us200 | 2016-26 (full) | filter_off | 2022 | +93.60 | 292 | +22.88 | -24.41 |
| us200 | 2016-26 (full) | filter_off | 2023 | +100.00 | 432 | +33.91 | +42.66 |
| us200 | 2016-26 (full) | filter_off | 2024 | +98.80 | 548 | +66.10 | +31.42 |
| us200 | 2016-26 (full) | filter_off | 2025 | +100.00 | 460 | +36.82 | +27.21 |
| us200 | 2016-26 (full) | filter_off | 2026 | +100.00 | 338 | +22.76 | +39.43 |
| us200 | 2016-20 | filter_on | 2016 | +0.00 | 0 | +0.00 | +5.99 |
| us200 | 2016-20 | filter_on | 2017 | +45.80 | 210 | +19.81 | +32.82 |
| us200 | 2016-20 | filter_on | 2018 | +94.40 | 408 | +43.37 | -2.00 |
| us200 | 2016-20 | filter_on | 2019 | +88.50 | 360 | +63.35 | +39.21 |
| us200 | 2016-20 | filter_on | 2020 | +79.80 | 327 | +47.36 | +40.60 |
| us200 | 2016-20 | filter_off | 2016 | +0.00 | 0 | +0.00 | +5.99 |
| us200 | 2016-20 | filter_off | 2017 | +45.80 | 210 | +19.81 | +32.82 |
| us200 | 2016-20 | filter_off | 2018 | +100.00 | 488 | +38.90 | -2.00 |
| us200 | 2016-20 | filter_off | 2019 | +98.40 | 371 | +74.07 | +39.21 |
| us200 | 2016-20 | filter_off | 2020 | +87.70 | 356 | +51.49 | +40.60 |
| us200 | 2021-26 | filter_on | 2021 | +100.00 | 585 | +45.11 | +33.85 |
| us200 | 2021-26 | filter_on | 2022 | +29.90 | 74 | -1.92 | -12.42 |
| us200 | 2021-26 | filter_on | 2023 | +97.20 | 397 | +31.66 | +30.32 |
| us200 | 2021-26 | filter_on | 2024 | +98.80 | 548 | +66.10 | +28.70 |
| us200 | 2021-26 | filter_on | 2025 | +90.40 | 418 | +28.95 | +30.00 |
| us200 | 2021-26 | filter_on | 2026 | +98.90 | 320 | +16.69 | +34.25 |
| us200 | 2021-26 | filter_off | 2021 | +100.00 | 585 | +45.11 | +33.85 |
| us200 | 2021-26 | filter_off | 2022 | +93.60 | 292 | +22.88 | -12.42 |
| us200 | 2021-26 | filter_off | 2023 | +100.00 | 432 | +33.91 | +30.32 |
| us200 | 2021-26 | filter_off | 2024 | +98.80 | 548 | +66.10 | +28.70 |
| us200 | 2021-26 | filter_off | 2025 | +100.00 | 460 | +36.82 | +30.00 |
| us200 | 2021-26 | filter_off | 2026 | +100.00 | 338 | +22.76 | +34.25 |
| jp200 | 2016-26 (full) | filter_on | 2016 | +0.00 | 0 | +0.00 | +16.82 |
| jp200 | 2016-26 (full) | filter_on | 2017 | +44.80 | 194 | +32.83 | +46.15 |
| jp200 | 2016-26 (full) | filter_on | 2018 | +64.80 | 193 | +12.67 | -17.96 |
| jp200 | 2016-26 (full) | filter_on | 2019 | +39.80 | 75 | +7.42 | +28.19 |
| jp200 | 2016-26 (full) | filter_on | 2020 | +74.40 | 215 | -4.31 | +11.72 |
| jp200 | 2016-26 (full) | filter_on | 2021 | +100.00 | 411 | +29.07 | +22.64 |
| jp200 | 2016-26 (full) | filter_on | 2022 | +64.30 | 140 | +26.43 | -8.48 |
| jp200 | 2016-26 (full) | filter_on | 2023 | +100.00 | 452 | +48.17 | +30.18 |
| jp200 | 2016-26 (full) | filter_on | 2024 | +89.00 | 334 | +51.24 | +4.61 |
| jp200 | 2016-26 (full) | filter_on | 2025 | +89.70 | 296 | +43.69 | +32.69 |
| jp200 | 2016-26 (full) | filter_on | 2026 | +100.00 | 293 | +51.54 | +29.69 |
| jp200 | 2016-26 (full) | filter_off | 2016 | +0.00 | 0 | +0.00 | +16.82 |
| jp200 | 2016-26 (full) | filter_off | 2017 | +44.80 | 194 | +32.83 | +46.15 |
| jp200 | 2016-26 (full) | filter_off | 2018 | +100.00 | 334 | +28.40 | -17.96 |
| jp200 | 2016-26 (full) | filter_off | 2019 | +97.10 | 150 | +20.91 | +28.19 |
| jp200 | 2016-26 (full) | filter_off | 2020 | +91.70 | 262 | +13.57 | +11.72 |
| jp200 | 2016-26 (full) | filter_off | 2021 | +100.00 | 422 | +38.05 | +22.64 |
| jp200 | 2016-26 (full) | filter_off | 2022 | +99.60 | 265 | +33.81 | -8.48 |
| jp200 | 2016-26 (full) | filter_off | 2023 | +100.00 | 461 | +60.30 | +30.18 |
| jp200 | 2016-26 (full) | filter_off | 2024 | +94.70 | 362 | +42.28 | +4.61 |
| jp200 | 2016-26 (full) | filter_off | 2025 | +95.50 | 322 | +62.72 | +32.69 |
| jp200 | 2016-26 (full) | filter_off | 2026 | +100.00 | 293 | +51.54 | +29.69 |
| jp200 | 2016-20 | filter_on | 2016 | +0.00 | 0 | +0.00 | +16.82 |
| jp200 | 2016-20 | filter_on | 2017 | +44.80 | 194 | +32.83 | +46.15 |
| jp200 | 2016-20 | filter_on | 2018 | +64.80 | 193 | +12.67 | -17.96 |
| jp200 | 2016-20 | filter_on | 2019 | +39.80 | 75 | +7.42 | +28.19 |
| jp200 | 2016-20 | filter_on | 2020 | +74.40 | 215 | -4.31 | +11.72 |
| jp200 | 2016-20 | filter_off | 2016 | +0.00 | 0 | +0.00 | +16.82 |
| jp200 | 2016-20 | filter_off | 2017 | +44.80 | 194 | +32.83 | +46.15 |
| jp200 | 2016-20 | filter_off | 2018 | +100.00 | 334 | +28.40 | -17.96 |
| jp200 | 2016-20 | filter_off | 2019 | +97.10 | 150 | +20.91 | +28.19 |
| jp200 | 2016-20 | filter_off | 2020 | +91.70 | 262 | +13.57 | +11.72 |
| jp200 | 2021-26 | filter_on | 2021 | +100.00 | 412 | +27.30 | +14.24 |
| jp200 | 2021-26 | filter_on | 2022 | +64.30 | 140 | +26.43 | +5.15 |
| jp200 | 2021-26 | filter_on | 2023 | +100.00 | 452 | +48.17 | +24.65 |
| jp200 | 2021-26 | filter_on | 2024 | +89.00 | 334 | +51.24 | +18.92 |
| jp200 | 2021-26 | filter_on | 2025 | +89.70 | 296 | +43.69 | +29.50 |
| jp200 | 2021-26 | filter_on | 2026 | +100.00 | 293 | +51.54 | +23.54 |
| jp200 | 2021-26 | filter_off | 2021 | +100.00 | 423 | +36.16 | +14.24 |
| jp200 | 2021-26 | filter_off | 2022 | +99.60 | 265 | +33.81 | +5.15 |
| jp200 | 2021-26 | filter_off | 2023 | +100.00 | 461 | +60.30 | +24.65 |
| jp200 | 2021-26 | filter_off | 2024 | +94.70 | 362 | +42.28 | +18.92 |
| jp200 | 2021-26 | filter_off | 2025 | +95.50 | 322 | +62.72 | +29.50 |
| jp200 | 2021-26 | filter_off | 2026 | +100.00 | 293 | +51.54 | +23.54 |

## The overlap cohort — the only comparable per-trade table

The arms hold different books by construction, so their per-trade averages are NOT comparable: a difference between them measures the selection, not the rule. These are the trades BOTH arms took.

| Market | Window | Overlap trades | Win% | Avg net% | Median net% | PF |
|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | 5906 | +61.63 | +1.74 | +1.52 | +2.08 |
| us200 | 2016-20 | 2036 | +66.75 | +2.22 | +2.11 | +2.68 |
| us200 | 2021-26 | 3870 | +58.94 | +1.48 | +1.16 | +1.85 |
| jp200 | 2016-26 (full) | 3871 | +59.34 | +1.54 | +1.20 | +1.90 |
| jp200 | 2016-20 | 983 | +52.39 | +0.56 | +0.29 | +1.25 |
| jp200 | 2021-26 | 2888 | +61.70 | +1.88 | +1.43 | +2.22 |

## The selection

Counts only. The trades the filter chose not to take are not wins and not losses; they are a decision to sit out, and the portfolio above is where that decision is judged.

| Market | Window | Trades ON | Trades OFF | Not taken by the filter | Filter on % of sessions |
|---|---|---|---|---|---|
| us200 | 2016-26 (full) | 5906 | 6675 | 769 | +76.28 |
| us200 | 2016-20 | 2036 | 2236 | 200 | +70.03 |
| us200 | 2021-26 | 3870 | 4439 | 569 | +81.01 |
| jp200 | 2016-26 (full) | 3871 | 4576 | 705 | +69.69 |
| jp200 | 2016-20 | 983 | 1396 | 413 | +47.08 |
| jp200 | 2021-26 | 2888 | 3180 | 292 | +87.04 |

## How to read the numbers

- **Positions** is the portfolio's holding count: a symbol already held is not re-entered, so the two differ whenever the engine books overlapping trades on one name.
- **Gap (pp)** is the portfolio's CAGR minus the benchmark's CAGR, in percentage points. A negative gap means the strategy was worse than simply owning the market.
- **vs OFF MaxDD (pp)** is positive when the filter made the drawdown shallower. **CAGR given up (pp)** is positive when the filter cost return. They are the two sides of the same trade and should be read together.
- The equal-weight hold buys the whole universe equally at the window's first session and holds to the last. The index line is the market proxy's own buy-and-hold — the same series the filter reads.
- Caveats, stated so they are not lost: the bar store is a FIXED universe of today's names, so both arms carry survivorship bias; the benchmark holds only the names that existed at the window's start, so its membership differs between windows; and the portfolio's equal-weight-of-open-positions construction is not the live product's sizing (1% risk per trade, 10% notional cap).
- The rule needs 200 bars of warm-up, so the first signal the store can possibly produce is months after its first session — and the benchmark is measured from the window's FIRST session. The strategy therefore starts with a cash period the benchmark did not have. The dates are in the table above.
