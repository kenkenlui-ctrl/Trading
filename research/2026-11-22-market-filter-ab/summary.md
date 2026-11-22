# Market filter: ON vs OFF

Generated 2026-11-22T22:42:33+08:00 · research only · nothing deployed, nothing pushed.

## The question

The v2 rule publishes long-only plans, and the published rule text also lists a market filter: the market index must be above its own 200-day MA or the market publishes nothing. What is that filter worth?

## The rule, held constant

- Rule: v2 long: limit BUY at S1, close-hold confirmation, stop S1x(1-3xATR%), exit at the close of the 10th session after the fill
- Cost: flat 0.25% round trip, both markets, charged once per round trip
- The only difference between the arms: the single flipped condition is the market gate (scripts/v2engine/market_filter.py); both arms run the same executability.rerun_v2() call path
- Portfolio: one position per symbol (no re-entry while held); each session's portfolio return is the equal-weighted average of the returns of the positions open on that session; daily returns compound; annualised by CALENDAR time

## Per trade

| Market | Window | Arm | Trades | Win% | Avg net% | Median net% | PF |
|---|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | filter_on | 5906 | +61.63 | +1.74 | +1.52 | +2.08 |
| us200 | 2016-26 (full) | filter_off | 6675 | +61.33 | +1.66 | +1.50 | +1.99 |
| us200 | 2016-20 | filter_on | 2036 | +66.75 | +2.22 | +2.11 | +2.68 |
| us200 | 2016-20 | filter_off | 2236 | +65.61 | +1.95 | +2.07 | +2.27 |
| us200 | 2021-26 | filter_on | 3870 | +58.94 | +1.48 | +1.16 | +1.85 |
| us200 | 2021-26 | filter_off | 4439 | +59.18 | +1.51 | +1.18 | +1.86 |
| jp200 | 2016-26 (full) | filter_on | 3871 | +59.34 | +1.54 | +1.20 | +1.90 |
| jp200 | 2016-26 (full) | filter_off | 4576 | +59.38 | +1.53 | +1.22 | +1.85 |
| jp200 | 2016-20 | filter_on | 983 | +52.39 | +0.56 | +0.29 | +1.25 |
| jp200 | 2016-20 | filter_off | 1396 | +52.58 | +0.65 | +0.36 | +1.27 |
| jp200 | 2021-26 | filter_on | 2888 | +61.70 | +1.88 | +1.43 | +2.22 |
| jp200 | 2021-26 | filter_off | 3180 | +62.36 | +1.91 | +1.51 | +2.25 |

## Portfolio vs equal-weight hold

| Market | Window | Arm | Positions | CAGR% | EW-hold CAGR% | Gap (pp) | Index CAGR% | Gap (pp) | MaxDD% | EW-hold MaxDD% |
|---|---|---|---|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | filter_on | 3644 | +34.21 | +24.48 | +9.73 | +15.12 | +19.09 | -19.89 | -34.15 |
| us200 | 2016-26 (full) | filter_off | 4077 | +39.81 | +24.48 | +15.32 | +15.12 | +24.68 | -25.27 | -34.15 |
| us200 | 2016-20 | filter_on | 1305 | +38.78 | +25.78 | +13.00 | +15.62 | +23.16 | -19.89 | -34.15 |
| us200 | 2016-20 | filter_off | 1425 | +40.70 | +25.78 | +14.92 | +15.62 | +25.08 | -25.27 | -34.15 |
| us200 | 2021-26 | filter_on | 2342 | +30.87 | +23.97 | +6.90 | +15.06 | +15.81 | -19.27 | -22.59 |
| us200 | 2021-26 | filter_off | 2655 | +39.16 | +23.97 | +15.19 | +15.06 | +24.10 | -14.80 | -22.59 |
| jp200 | 2016-26 (full) | filter_on | 2603 | +28.21 | +17.94 | +10.28 | +14.51 | +13.71 | -26.43 | -33.96 |
| jp200 | 2016-26 (full) | filter_off | 3065 | +37.25 | +17.94 | +19.31 | +14.51 | +22.74 | -29.37 | -33.96 |
| jp200 | 2016-20 | filter_on | 677 | +10.46 | +17.45 | -6.99 | +9.62 | +0.84 | -26.43 | -33.96 |
| jp200 | 2016-20 | filter_off | 940 | +21.73 | +17.45 | +4.28 | +9.62 | +12.10 | -29.37 | -33.96 |
| jp200 | 2021-26 | filter_on | 1927 | +43.21 | +20.01 | +23.20 | +18.50 | +24.71 | -24.77 | -22.80 |
| jp200 | 2021-26 | filter_off | 2126 | +50.00 | +20.01 | +29.99 | +18.50 | +31.51 | -19.91 | -22.80 |

## The filter's own effect (ON minus OFF)

| Market | Window | CAGR (pp) | Avg net/trade (pp) | Win (pp) | Trades dropped by filter | Filter on % of sessions |
|---|---|---|---|---|---|---|
| us200 | 2016-26 (full) | -5.60 | +0.08 | +0.30 | 769 | +76.28 |
| us200 | 2016-20 | -1.92 | +0.27 | +1.14 | 200 | +70.03 |
| us200 | 2021-26 | -8.29 | -0.02 | -0.24 | 569 | +81.01 |
| jp200 | 2016-26 (full) | -9.03 | +0.01 | -0.04 | 705 | +69.69 |
| jp200 | 2016-20 | -11.26 | -0.09 | -0.19 | 413 | +47.08 |
| jp200 | 2021-26 | -6.80 | -0.04 | -0.66 | 292 | +87.04 |

## What the filter removed

The filter can only REMOVE trades, so this cohort is exactly the trades the market gate took away. Its own numbers say what the filter costs per trade.

| Market | Window | Trades removed | Win% | Avg net% | PF |
|---|---|---|---|---|---|
| us200 | 2016-26 (full) | 769 | +59.04 | +1.01 | +1.45 |
| us200 | 2016-20 | 200 | +54.00 | -0.82 | +0.78 |
| us200 | 2021-26 | 569 | +60.81 | +1.65 | +1.97 |
| jp200 | 2016-26 (full) | 705 | +59.57 | +1.45 | +1.66 |
| jp200 | 2016-20 | 413 | +53.03 | +0.85 | +1.32 |
| jp200 | 2021-26 | 292 | +68.84 | +2.29 | +2.57 |

## How to read the numbers

- **Trades** is every trade the engine booked in the window, the same accounting the site publishes. **Positions** is the portfolio's holding count: a symbol already held is not re-entered, so the two differ whenever the engine books overlapping trades on one name. Both are reported; neither is substituted for the other.
- **Gap (pp)** is the portfolio's CAGR minus the benchmark's CAGR, in percentage points. A negative gap means the strategy was worse than simply owning the market.
- **Filter on % of sessions** is how much of the window the market was allowed to publish at all. A filter that was on 95% of the time cannot have done much, and this is the first thing to check before reading its numbers.
- The equal-weight hold buys the whole universe equally at the window's first session and holds to the last. The index line is the market proxy's own buy-and-hold — the same series the filter reads.
- The filter is a DE-RISKING knob, not an edge: read the CAGR gap and the max-drawdown gap together. A filter that gives up return has to buy back drawdown with it, or it is simply costing money.
- Caveats, stated so they are not lost: the bar store is a FIXED universe of today's names, so both arms carry survivorship bias; the benchmark holds only the names that existed at the window's start, so its membership differs between windows; and the portfolio's equal-weight-of-open-positions construction is not the live product's sizing (1% risk per trade, 10% notional cap).
