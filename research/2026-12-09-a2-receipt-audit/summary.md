# A2 receipt audit — 2026-12-09

**Verdict: the receipt is COMPLETE and UNCHANGED.** 459 inputs recorded, 459 inputs
computed from the code on disk right now, 0 not listed, 0 drifted, 0 recorded that
are not inputs.

Regenerate with:

```bash
python3 scripts/audit_a2_receipt.py --write
```

## The 459 inputs are two different things

| kind | count | what it is |
|---|---|---|
| data (OHLC) | **446** | 244 us200 + 202 jp200 daily series |
| code + config | **13** | the engine that computed the payload and the config it read |

The 13 were never itemised in a report before, so they are written out one by one
here (full hashes in `receipt.json`, one row per input in `inputs.csv`):

| # | path | sha256 (first 16) |
|---|---|---|
| 1 | `scripts/build_v2_signals.py` | `34b9804ebdf8d55a` |
| 2 | `scripts/lot_size.py` | `80b4ba4777631cc4` |
| 3 | `scripts/v2engine/core.py` | `635a852d1a0fc35b` |
| 4 | `scripts/v2engine/directional.py` | `b2025cfc9fd89bc2` |
| 5 | `scripts/v2engine/forward.py` | `29ce3ba8c3ef371` |
| 6 | `scripts/v2engine/market_filter.py` | `d558621ed8c5af6b` |
| 7 | `scripts/v2engine/tiers.py` | `afffcf760ca02841` |
| 8 | `scripts/v2engine/v2_signals.py` | `cb9d09af1a14a761` |
| 9 | `charts/us200/us_published.json` | `77c677ab0c78c26f` |
| 10 | `jp_universe_200.json` | `73dd1275daa734fc` |
| 11 | `data/ab_close_hold.json` | `371a668ac133ccb6` |
| 12 | `data/index_state.json` | `c0411ba890487a72` |
| 13 | `data/lot_sizes.json` | `b8cf049f6d9e33a2` |

The code files are in the list on purpose: a receipt that hashed only the data
would still pass the deploy gate after somebody edited the engine, because the
receipt's `git_commit` is a record of the past, not a check on the present.

## What is NOT an input, and why

`public/hk200/ohlc/*.json` — **257 files** — is not an input of this payload, and
must not be added to it:

- the payload's markets are `us200` and `jp200` (`rules.markets`), and
  `INCLUDE_HK = False` (hk200 was measured at −8.1pp/yr against equal weight at
  the cost this site assumes);
- the payload therefore carries **156 signals** — 85 us200 + 71 jp200 — and no
  hk200 signal at all;
- `integrity_inputs()` is called with the payload's own markets, so it globs
  `public/<market>/ohlc/` for those two markets only.

Adding the hk200 series would claim a dependency that does not exist, and would
make the receipt say the payload depends on 257 files it never read.

## Two different SHAs, two different meanings

| sha | meaning |
|---|---|
| `23640ee6a` (in the receipt) | the HEAD **at the moment the payload was built** — the commit the artefact was computed from |
| `3f8c22b58` (the publish) | the commit whose **tree was published** |

Neither is "the" source of truth on its own, and they are not supposed to match:
the receipt answers *what was this payload computed from*, the publish answers
*which tree went on the wire*. The chain between them is checked by the hashes,
not by the SHA — and all 459 hashes match the files on disk right now, with zero
drift.

## What would break this

- an input edited after the build → the hash drifts → this audit reports DRIFTED
- an input added to the engine but not to `integrity_inputs()` → it would be
  invisible to the receipt, which is why the code files are hashed and why the
  list above is explicit
