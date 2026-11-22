# Construction decomposition: is the +15.3pp/yr an edge?

Generated 2026-11-23 · research only · nothing deployed, nothing published.

## The question

The 2026-11-22 market-filter A/B reports filter-off beating an equal-weight hold by **+15.32pp/yr (US)** and **+19.31pp/yr (JP)** over the full 2016-26 window. The site publishes v2 beating its own equal-weight benchmark by **+0.96pp/yr (US)** and **-0.34pp/yr (JP)**.

The PER-TRADE economics are the same in both studies, so the trades are the same:

| source | trades | win% | avg net% |
|---|---|---|---|
| A/B, filter_off (US, full) | 6675 | 61.33 | 1.655 |
| Published v2 (US, full) | 5219 | 61.39 | 1.708 |

So the difference is **not in the trades**. Three things can differ:

- **C — the capital construction.** The A/B book is 100% of capital, equal-weighted across every open position, rebalanced every session. The published book is 10 slots, 1% of equity risked per trade, 10% notional per NAME, gross exposure <= equity, idle cash earns zero.
- **F — the entry fill.** The A/B buys at S1, the signal day's limit price. Direction A deliberately bought at the CLOSE instead ("both fill at a close, so neither has a limit-fill asymmetry"). The published site buys at S1, like the A/B.
- **B — the benchmark.** The A/B holds the universe statically, never rebalanced. The published benchmark is equal-weight with a MONTHLY rebalance, which the repo documents as the LESS forgiving choice for the strategy.

## The four cells

Same positions, same sessions, same flat 0.25% round trip, same window bounds. One thing changes at a time.

| cell | capital | fill |
|---|---|---|
| 1 | A/B | S1 limit |
| 2 | published | S1 limit |
| 3 | A/B | close |
| 4 | published | close |

## us200, filter_off, 2016-26 (full)

| cell | CAGR% | MaxDD% | vs static equal-weight hold (pp/yr) |
|---|---|---|---|
| 1 — the A/B study's own number | **+39.81** | -25.27 | **+15.32** |
| 2 — the site's capital rules | +21.35 | -21.59 | **-3.13** |
| 3 — close fill | +9.18 | -26.02 | -15.30 |
| 4 — both | +1.74 | -27.28 | -22.74 |

**The gap decomposes cleanly:**

- cell 1 -> cell 2, the capital construction alone: **-18.45pp/yr**
- cell 1 -> cell 3, the entry fill alone: **-30.63pp/yr**
- cell 1 -> cell 4, both: **-38.07pp/yr**

jp200, filter_off, 2016-26 (full): capital **-16.48pp/yr**, fill **-27.14pp/yr**, both **-32.78pp/yr**.

## The whole table

| market | window | arm | cell 1 | cell 2 | cell 3 | cell 4 | static EW |
|---|---|---|---|---|---|---|---|
| us200 | full | filter_on | 34.21 | 20.61 | 8.89 | 3.63 | 24.48 |
| us200 | full | filter_off | 39.81 | 21.35 | 9.18 | 1.74 | 24.48 |
| us200 | 2016-20 | filter_on | 38.78 | 23.34 | 13.77 | 8.86 | 25.78 |
| us200 | 2016-20 | filter_off | 40.70 | 21.66 | 15.36 | 6.53 | 25.78 |
| us200 | 2021-26 | filter_on | 30.87 | 18.50 | 5.14 | -0.33 | 23.97 |
| us200 | 2021-26 | filter_off | 39.16 | 20.98 | 4.53 | -1.95 | 23.97 |
| jp200 | full | filter_on | 28.22 | 17.87 | 8.08 | 4.90 | 17.94 |
| jp200 | full | filter_off | 37.25 | 20.77 | 10.11 | 4.47 | 17.94 |
| jp200 | 2016-20 | filter_on | 10.46 | 6.37 | -2.47 | -1.62 | 17.45 |
| jp200 | 2016-20 | filter_off | 21.73 | 7.35 | -1.15 | -5.12 | 17.45 |
| jp200 | 2021-26 | filter_on | 43.21 | 28.71 | 16.21 | 11.31 | 20.01 |
| jp200 | 2021-26 | filter_off | 50.00 | 33.67 | 18.85 | 13.63 | 20.01 |

## What the benchmark costs (the smallest of the three factors)

| market | static EW hold (A/B) | monthly-rebalanced EW (published) | difference |
|---|---|---|---|
| us200 | 24.48 | 24.63 | 0.15pp/yr |
| jp200 | 17.94 | 15.97 | 1.96pp/yr in the A/B's favour |

## What survives, and what does not

**The FAIL verdict survives both capital constructions.**

| construction | us200 P1 (beats EW in both sub-windows) | us200 P2 (no deeper drawdown) | verdict |
|---|---|---|---|
| A/B capital (cell 1) | True | False | FAIL |
| published capital (cell 2) | **False** | True | FAIL |

Under the site's own capital rules, filter-on loses to equal weight in BOTH US sub-windows (-2.44pp early, -5.47pp late) and in the JP early window (-11.08pp). The filter fails on RETURN rather than on drawdown, but it fails.

**What does NOT survive: the "strictly dominated" shape.** The 2026-11-22 reading was that in 2021-26 the filter gives up return AND deepens the drawdown. Under the site's capital rules the drawdown comparison FLIPS:

| US 2021-26, published capital | filter_on MaxDD | filter_off MaxDD |
|---|---|---|
| cell 1 (A/B capital) | -19.27 | -14.80 (deeper) |
| cell 2 (published capital) | **-9.83** | **-13.13** (shallower) |

The slot tie-break does not decide it — three different orderings all give the same answer:

| tie-break | filter_on MaxDD | filter_off MaxDD | filter_on CAGR | filter_off CAGR |
|---|---|---|---|---|
| most oversold first (the site's rule) | -9.83 | -13.13 | 18.50 | 20.98 |
| least oversold first | -11.62 | -14.09 | 20.83 | 24.81 |
| symbol order | -12.11 | -13.66 | 16.46 | 19.60 |

So the filter still BUYS BACK drawdown in 2021-26; it just does not buy it back with enough return. That is the honest reading, and it is different from the one the A/B artifact supports.

## Separating timing from queue composition

The confound: the filter-off arm has MORE candidates per day competing for the same ten slots, so "filter on vs filter off" under the site's capital rules mixes two effects — WHEN you are in the market, and WHICH names won the queue.

So the queue is decided ONCE, by the filter-off arm (the superset), and the market gate then only accepts or rejects. A rejected position's capital idles at zero rather than being re-spent, so the two arms differ in timing and in nothing else.

| market | window | timing only (queue fixed) | timing + queue | queue-composition artefact |
|---|---|---|---|---|
| us200 | 2016-26 (full) | +1.22 pp/yr | +0.75 pp/yr | **-0.47 pp/yr** |
| us200 | 2016-20 | -0.85 pp/yr | -1.67 pp/yr | **-0.83 pp/yr** |
| us200 | 2021-26 | +2.36 pp/yr | +2.48 pp/yr | **+0.12 pp/yr** |
| jp200 | 2016-26 (full) | +1.15 pp/yr | +2.89 pp/yr | **+1.75 pp/yr** |
| jp200 | 2016-20 | +0.65 pp/yr | +0.99 pp/yr | **+0.33 pp/yr** |
| jp200 | 2021-26 | +2.08 pp/yr | +4.96 pp/yr | **+2.88 pp/yr** |

Positive = the filter costs that much return. The queue flatters the filter by up to **+2.88 pp/yr in Japan** and by at most 0.83 pp/yr in the US.

On the DRAWDOWN, which is where the flip showed up:

| market | window | drawdown removed, timing only | timing + queue | the queue's share |
|---|---|---|---|---|
| us200 | 2016-26 (full) | **+8.73 pp** | +8.12 pp | small |
| us200 | 2021-26 | +1.44 pp | +3.30 pp | **most of it (1.86 pp)** |
| jp200 | 2016-26 (full) | **+7.75 pp** | +7.66 pp | small |
| jp200 | 2021-26 | **-1.02 pp** | +0.20 pp | **all of it** |

So the answer to "is the filter's drawdown buy-back a queue artefact?" is: **mostly no, but not entirely.** Over the full window the drawdown the filter removes is genuine timing (8.73 of 8.12 pp in the US; 7.75 of 7.66 pp in Japan — the queue-fixed number is the LARGER one). In the 2021-26 window it is the other way round: about half the US drawdown buy-back is queue composition, and in Japan's late window the queue is the whole of it (with the queue held fixed the gate actually DEEPENS the drawdown by 1.02 pp).

## The reconciliation with Direction A (SELECTION_DEAD)

There is no contradiction. Direction A asked whether the **screen** picks better names than a random draw of the same count, and it deliberately removed the fill asymmetry ("both fill at a close") so that the arms would differ in names and nothing else. It found the selection dead.

The A/B artifact asked a different question and inherited the fill. The +15.32pp is **not** a selection edge — Direction A already ruled that out — and it is **not** evidence that v2 is rescued: under the site's own capital rules the same trades lose to equal weight by 3.13pp/yr.

## The controls

- Cell 1 is REBUILT from the A/B's own trade file and reproduces the A/B artifact's CAGR to **0.0000pp in all 12 cells**. If it did not, nothing else here could be believed.
- MUST-FAIL: tampering with one exit price moves the rebuild (39.806 -> 39.821).
- The 5-session return used for the slot tie-break matches `core.features` exactly (0.003440262 both).
- The close fill keeps the stop WIDTH and re-anchors it to the close, keeps the original exit date, and the fill price is provably different from S1.

## Known limitations

- Cells 2 and 4 apply the published capital rules to the A/B's trade list. The published site's own walk uses `data/bt10y2` bars, per-market "realistic" costs and a per-name lot allowance, so cell 2 is **not** the site's published number and is not a drop-in replacement for it. It is the same trades under the same capital rules, which is what isolates the factor.
- The slot constraint turns the arm difference into "who wins the slot queue" as well as "when you are in the market": filter-off has more candidates per day competing for the same 10 slots. That confound is why the P2 flip is reported with its tie-break sensitivity rather than as a clean timing result.
- Cell 2/4 charge a flat 0.25% round trip (the A/B caliber). The site's own cost caliber is lower (US 0.11% RT), which flatters the site slightly.

## Reproduce

    python3 scripts/research/construction_decomposition.py --selftest
    python3 scripts/research/construction_decomposition.py

Machine-readable result: `summary.json` in this directory.
