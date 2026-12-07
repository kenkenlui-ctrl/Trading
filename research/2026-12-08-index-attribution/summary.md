# Index attribution: the 2026-12-04 plan named SPY and was measured on ^GSPC

Found 2026-12-08 · research only · nothing deployed, nothing pushed, no cohort re-registered.

## The finding

The plan the site published for session **2026-12-04** publishes, for the US
market, `index: "SPY"` and an F5 reference of `index_roc250_pct = 6.2`. The
reading behind that number did not come from SPY.

During that build SPY's fetch failed — Yahoo rate-limits a full refresh, the
failure mode the engine already documents — so `index_up()` walked down its
fallback list and `^GSPC` answered. `^GSPC`'s 250-day return clipped to
2026-12-04 is 6.2%. So the published number is the `^GSPC` reading, while the
payload, the registered plan and the methodology page all name SPY.

The number is not wrong. The label is.

## The readings, per symbol

Yahoo, `auto_adjust=True`, 2y history clipped to 2026-12-04 (the session the
plan is for), measured 2026-12-08:

| symbol | role on 2026-12-04 | 250-day return | published? |
|---|---|---|---|
| `SPY` | primary (us200) | 0.0732765993 → 7.3% | no — its fetch failed |
| `^GSPC` | fallback (us200) | 0.0621026327 → 6.2% | **yes — this is the published 6.2%** |
| `^NDX` | fallback (us200) | 0.0468370491 → 4.7% | no |
| `VOO` | fallback (us200) | 0.0739131618 → 7.4% | no |
| `1306.T` | primary (jp200) | 0.2123228239 → 21.2% | yes — the primary answered |

The JP market read its primary successfully, so the JP side of the plan is
attributed correctly. Only the US side is mis-attributed.

## Why the cache could not have told anybody

`data/index_state.json` after that build holds exactly two entries:

```json
{"1306.T": {"up": true, "asof": "2026-12-04", "roc250": 0.2123228239338486},
 "SPY": {"up": true, "asof": "2026-12-01", "roc250": 0.09609744033813317}}
```

SPY's entry is still the **2026-12-01** reading (9.6%): SPY's fetch did not
succeed during that build, so no fresh SPY entry was ever written. The
fallback's entry was written and then pruned — `_cache_prune()` keeps only
the live primary proxies — so the cache kept a stale primary reading and no
trace of the symbol that actually answered. Even a cache that had been
consulted could not have named the symbol.

## What it means for the reader-facing claim

- The published US F5 reference is **6.2%**, and the site names it SPY. The
  methodology page (§F5) states the reference as 「指數 T-1 收市價對其 200 天線
  （美股 SPY／日股 1306.T）」 and the homepage prints 「SPY 向下 · 1306.T 向上」.
  The 6.2% is `^GSPC`'s number; SPY's own number is 7.3%.
- `rs_above_index` is `stock_roc250_pct > index_roc250_pct`
  (`scripts/build_v2_signals.py`). **118 of the 160** published rows carry
  `rs_above_index: true` — 78 of the 91 US rows, 40 of the 69 JP rows.
- **Two US rows are wrong against the index the site names**: BLK (stock
  250-day +6.8%) and KMB (+6.6%). Against the published 6.2% both are flagged
  as stronger than the index; against SPY's own 7.3% **both flip to
  `rs_above_index: false`**. The published plan therefore tells two US
  readers that their stock is stronger than the index the site names, when
  measured against that index it is weaker.
- The US market verdict itself (`up: false`, 「SPY 向下」) was also produced
  by `^GSPC`'s 200-day MA rather than SPY's. Both symbols closed below their
  200-day MA on 2026-12-04, so the published verdict is unchanged — but it
  was not measured on the symbol the site names.

## What was NOT changed

The published artefact is frozen. `public/v2-signals.json` keeps its 160
signals, its 2026-12-04 session and its US 6.2% reference, and the registered
plan files and `record.json` are byte-identical. A published plan is the
record of what the site published; rewriting it would change the subject of
the forward record, and the figure itself is a legitimate reading of
`^GSPC` — the fault is the name, not the number.

What is corrected is the attribution going forward, and the fact that the site
now says which symbol it measured.

## What changed in the engine (2026-12-08)

1. `index_up()` returns an `IndexReading` carrying `read` (the symbol whose
   series actually answered) and `fallback` (whether it was a fallback).
   `market_state` publishes them per market as `index_read` and
   `index_fallback`, so the next session's payload names the series behind
   every number.
2. The build refuses to write a second, different plan for a session that was
   already published. `guard_published_plan()` compares the rebuilt signals
   with `research/2026-11-23-forward-record/plans/<session>.json` and fails
   the build closed, naming the differing signals and how many differ. This is
   what stops the 2026-12-07 drift (SPY readable → 7.3%) from becoming a
   second 12-04 plan.
3. `scripts/research/forward_record.py` copies the attribution into newly
   registered plans. Plans registered before this change keep the field they
   were published with.

## How to check it

The frozen 12-04 payload predates the attribution, so `index_read` appears in
the NEXT session's payload, not in this one. The guard is checkable now — it
exits 1 and names the signal and the count:

```bash
python3 - <<'PY'
import sys, json
sys.path.insert(0, "scripts")
import build_v2_signals as B
p = json.load(open("public/v2-signals.json"))
s = json.loads(json.dumps(p["signals"]))
s[0]["entry_s1"] = (s[0]["entry_s1"] or 0) + 1
B.guard_published_plan(max(x["asof"] for x in p["signals"]), s)
PY
```

## Files

- `research/2026-11-23-forward-record/plans/2026-12-04.json` — the plan the site published
- `public/v2-signals.json` — the payload, frozen (receipt amended, signals untouched)
- `scripts/build_v2_signals.py` — the attribution and the guard
- `scripts/research/forward_record.py` — the attribution reaches new plans
