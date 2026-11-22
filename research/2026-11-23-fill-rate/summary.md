# Fill rate: how many signals actually fill at S1?

Generated 2026-11-23 · research only · nothing deployed.

## Why

The construction decomposition found the entry fill to be the largest single factor in the v2 story: the same trades, the same capital rules and the same benchmark differ by **-30.63pp/yr (US)** between "bought at S1" and "bought at the close". A number that large cannot be quoted before the fill model has been measured.

## The four buckets

Every screen-passing session lands in exactly one:

| bucket | meaning |
|---|---|
| filled | opened above S1, traded down to it, closed above it — the shipped rule books these |
| touched_not_held | opened above S1, traded down to it, closed at or below it — the shipped rule REJECTS these, and a resting limit order cannot be un-filled |
| gap_through | opened at or below S1 — the live rule refuses these |
| never_touched | never came down to S1 |

## us200, 2016-26 (full)

| bucket | n | % of signals | win% | avg net% | pf |
|---|---|---|---|---|---|
| filled | 6,702 | 2.636 | 61.32 | **+1.655** | 1.988 |
| touched_not_held | 6,441 | 2.534 | 46.80 | **-0.410** | 0.845 |
| gap_through | 3,850 | 1.514 | 47.38 | -0.653 | 0.789 |
| never_touched | 237,230 | **93.316** | — | — | — |

**Fill rate 2.636%** of the 254,223 screen-passing sessions. 93.3% never come near S1.

## jp200, 2016-26 (full)

| bucket | n | % of signals | win% | avg net% | pf |
|---|---|---|---|---|---|
| filled | 4,562 | 2.233 | 59.57 | **+1.542** | 1.861 |
| touched_not_held | 4,907 | 2.402 | 44.69 | **-0.597** | 0.776 |
| gap_through | 4,474 | 2.190 | 44.10 | -0.750 | 0.753 |
| never_touched | 190,332 | **93.174** | — | — | — |

**Fill rate 2.233%** of 204,275 signals.

## The close-hold selection effect

The filled cohort and the touched-but-not-held cohort are the same signal with the **same entry price (S1), the same stop and the same exit**. The only thing separating them is the close. So the difference between their outcomes IS the close-hold rule's selection effect.

| market | filled avg net | touched-not-held avg net | selection effect |
|---|---|---|---|
| us200 | +1.655% | **-0.410%** | **+2.065 pp/trade** |
| jp200 | +1.542% | **-0.597%** | **+2.139 pp/trade** |

A resting BUY limit at S1 fills on every touch. It cannot be un-filled by the close of the same session.

## How deep the low went below S1

| cohort | median | p90 | deeper than 1% |
|---|---|---|---|
| us200 filled | 0.393% | 1.371% | 17.7% |
| us200 touched_not_held | **1.369%** | 3.548% | **64.8%** |
| us200 gap_through | 2.217% | 6.008% | 79.1% |
| jp200 filled | 0.359% | 1.229% | 14.6% |
| jp200 touched_not_held | **1.176%** | 3.213% | **57.1%** |
| jp200 gap_through | 1.893% | 6.117% | 75.1% |

Two readings, both true:

- **The fill PRICE is not optimistic.** On the sessions the rule keeps, the low was only 0.39% below S1 (median), so a resting limit at S1 fills at about S1 — there is no hidden slippage in the price.
- **The rule keeps the SHALLOW dips.** The sessions it rejects dip 3.5x deeper (1.37% vs 0.39%), and mechanically a deeper dip is more likely to close below the level. So the close-hold is selecting the shallow dips, and only the close tells you which dips were shallow.

## The three books

Same benchmark in every row: the equal-weight hold of the universe (us200 24.482%, jp200 17.939%).

**us200, 2016-26 (full)**

| book | trades | A/B capital CAGR (gap vs EW) | site's capital rules CAGR (gap vs EW) |
|---|---|---|---|
| shipped (close-hold) | 6,660 | 39.827 (**+15.35**) | 21.352 (**-3.13**) |
| touch-all (every touch, 10-session hold) | 13,049 | 20.683 (-3.80) | 3.903 (**-20.58**) |
| touch-all with close-out (the implementable rule) | 13,101 | 20.979 (-3.50) | 2.778 (**-21.70**) |

**jp200, 2016-26 (full)**

| book | trades | A/B capital CAGR (gap vs EW) | site's capital rules CAGR (gap vs EW) |
|---|---|---|---|
| shipped (close-hold) | 4,526 | 38.562 (+20.62) | 21.486 (+3.55) |
| touch-all | 9,418 | 16.148 (-1.79) | 3.690 (**-14.25**) |
| touch-all with close-out | 9,433 | 15.532 (-2.41) | 0.071 (**-17.87**) |

The third book is the implementable version of the shipped rule: every touch is a fill (a resting limit order cannot be un-filled), and the ones whose session closed below the level are exited at that close — "if it did not hold, get out". It keeps the shipped rule's 10-session hold for the trades the shipped rule keeps.

## The reading

Three independent ways of removing the fill assumption — buy at the close, book every touch, and the implementable close-out — land in the same place:

| honest baseline | us200 gap vs EW (site capital) | jp200 gap vs EW (site capital) |
|---|---|---|
| close fill (decomposition cell 4) | -22.74 | -13.05 |
| touch-all | -20.58 | -14.25 |
| touch-all with close-out | **-21.70** | **-17.87** |

**The fill assumption is not slightly optimistic — it is worth +18.6pp/yr (US) and +21.4pp/yr (JP) of the reported gap.** Under the site's own capital rules, once the fill assumption is removed, the rule does not beat holding the same universe passively; it trails by roughly 20-23pp/yr in the US and 14-18pp/yr in Japan.

The site's published figure (+0.96pp/yr US, -0.34pp/yr JP against its own monthly-rebalanced benchmark) is the shipped rule measured as the rule text describes it. Whether the published headline should be the shipped measurement or an honest baseline is a decision, not a measurement — the measurement is here.

## Known limitations

- The books are built with the A/B study's flat 0.25% round trip so the rows are comparable with the decomposition's cells. The site's own cost caliber is lower (US 0.11% RT), which flatters the site slightly.
- The touch-all book holds every touch for the full 10 sessions, which is a rule VARIANT, not an implementation of the shipped rule. The third book is the implementable one.
- The gap_through cohort (opened at or below S1) is excluded from the books: the live rule refuses those, and the engine's own hypothetical prices them at S1 even though the market opened below it. Including them would make the honest books worse, not better.
- The gate-on population (what the site actually publishes) has the same shape: us200 233,657 signals, 5,933 filled, 5,801 touched-not-held, selection effect +2.20 pp/trade.

## Reproduce

    python3 scripts/research/fill_rate_table.py --selftest
    python3 scripts/research/fill_rate_table.py

Machine-readable result: `summary.json` in this directory.
