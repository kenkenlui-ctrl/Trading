# Index pin — 6.2% vs 7.3%, symbol + asof + window

**Written 2026-12-09 · the card `7616e02f` stays OPEN on purpose.**

## The question, in one line

The 2026-12-04 plan published a **6.2%** index reference and named **SPY**. The
number came from **^GSPC**, because SPY's fetch failed that night. The number was
right; the label was wrong — and a wrong label cannot be checked afterwards by
anybody.

## The readings, with everything needed to check them

| symbol | role on 2026-12-04 | 250-day return | published? |
|---|---|---|---|
| `SPY` | primary (us200) | 0.0732765993 → **7.3%** | no — its fetch failed |
| `^GSPC` | fallback (us200) | 0.0621026327 → **6.2%** | **yes — this is the published 6.2%** |
| `^NDX` | fallback (us200) | 0.0468370491 → 4.7% | no |
| `VOO` | fallback (us200) | 0.0739131618 → 7.4% | no |
| `1306.T` | primary (jp200) | 0.2123228239 → 21.2% | yes — the primary answered |

- **asof**: 2026-12-04 (the session the plan is for)
- **window**: Yahoo, `auto_adjust=True`, 2y daily history **clipped to
  2026-12-04**, metric = 250-day return, measured 2026-12-08
- **source of truth for the numbers**: `pin.json` in this folder

## Two rows that were wrong against the index the site named

`rs_above_index` is `stock_roc250_pct > index_roc250_pct`.

| row | stock 250-day | vs the published 6.2% (^GSPC) | vs SPY's own 7.3% |
|---|---|---|---|
| BLK | +6.8% | flagged stronger | **flips to false** |
| KMB | +6.6% | flagged stronger | **flips to false** |

## Why the cache could not have said so

`data/index_state.json` held exactly two entries after that build:

```json
{"1306.T": {"up": true, "asof": "2026-12-04", "roc250": 0.2123228239338486},
 "SPY":    {"up": true, "asof": "2026-12-01", "roc250": 0.09609744033813317}}
```

SPY's entry was still the **2026-12-01** reading (9.6%) — SPY's fetch had
failed, so no fresh SPY entry was written. The fallback's entry was written and
then pruned: `_cache_prune()` keeps only the live primary proxies. So the
cache kept a stale primary reading and no trace of the symbol that actually
answered. Even a cache that had been consulted could not have named the symbol.

## What is published right now (so the next refresh has a baseline)

| market | read | fallback? | asof | 250-day | rows | flagged above the index |
|---|---|---|---|---|---|---|
| us200 | `SPY` | no | 2026-12-07 | 6.6% | 85 | 72 |
| jp200 | `1306.T` | no | 2026-12-08 | 18.6% | 71 | 39 |

The attribution fields `index_read` / `index_fallback` exist in this payload,
so from here on the site names the series behind every number.

## What was NOT changed

The 2026-12-04 payload and its registered plan are **frozen** — 160 signals,
session 2026-12-04, US reference 6.2%. A published plan is the record of what
the site published; rewriting it would change the subject of the forward
record. The figure itself is a legitimate reading of ^GSPC: the fault was the
name, not the number.

## What blocks, and what only gets recorded

The check has two kinds of finding, and the split matters more than the numbers:

| | what | why |
|---|---|---|
| **blocking** | the frozen 2026-12-04 record is still frozen (it still names SPY at 2026-12-04) | rewriting it would change the subject of the forward record |
| **blocking** | every market carries its attribution (`index_read` / `index_fallback` / `index_asof`) | without it, no reader can check which series produced a number |
| **blocking** | each market's rows carry exactly ONE index value | the payload must be internally consistent |
| recorded | how far the current reading has drifted from the snapshot below | the next refresh is SUPPOSED to move it — this is not a failure |
| recorded | what the index reads now, re-measured | same reason, plus a vendor that throttled us is a data failure, never a reason to block a publish |

The first version of this check made the drift blocking, which would have blocked
every publish from the next refresh onwards until somebody remembered to update
the pin. A guard that fires exactly when the site is doing its job is a guard
that gets disabled.

## How to check it

```bash
# offline: the pin against the live payload and the frozen plan
python3 scripts/check_index_pin.py

# with the network: re-measure the index through the site's own reader
python3 scripts/check_index_pin.py --live
```

## The card stays open

`7616e02f` is **active** in `config/card_constraints.json`, so its
`do not commit / do not push / do not publish` list is in force over the index
reproducibility files until a refresh reconciles the two readings and re-pins
them here. Nothing closes it by hand.
