# candidate: data-only

RETIRED - this candidate is a record, not a publish candidate. The publish
path refuses a tree whose directory carries a RETIRED marker, because
publishing it would replace the live site with the structure of the base
commit below.

Built:            2026-12-08T11:24:33+00:00
Manifest written: 2026-12-08T19:25:21.393726+08:00
Base commit:      af3e7130d
                  chore: refresh T-1 data (2026-12-08)
Sessions:         HK 2026-12-08  US 2026-12-07  JP 2026-12-08
Files:            3250  (77090180 bytes)
Gates:            self_test 803/804 passed, 1 skipped  |  sprint2 79/79 passed   (17 of them must-fail guards)
Gates green:      True
Isolation:        the repository's data/ and charts/ were unchanged by this build

## What this is

A snapshot of the site as it stood at the base commit above, rebuilt against
the data of the day it was built. It is NOT what the live site serves any
more: the live site is published from public/ at a newer commit.

**PUBLISHING THIS TREE IS A ROLLBACK.** It replaces the live site with the
structure of the base commit, so everything the site gained after that commit
disappears from it. Check what the base commit is missing before you publish
a tree built this way.

What this base commit does NOT have, and what publishing it would take away
from the live site:

- the 2026-12-08 數據來源 footer (the fix that made the publish read the
  credential of record, and that told a reader where the data came from)
- the 2026-12-09 methodology callout (portfolio layer vs per-trade edge) and
  the index attribution note (index_read / index_fallback / index_asof)

The gate results above are from 2026-12-08 (self_test 803/804, sprint2
79/79). Today's are self_test 849/850 and sprint2 115/115.

## How to check it

manifest.json lists every file with its size and its sha256, and the gate
logs are in gates/. Nothing here has been deployed or pushed.

## How to rebuild it

    bash scripts/build_data_only_candidate.sh af3e7130d data-only

The tree itself is not in git: it is ~80MB of generated pages and the
repository is public. It lives in this directory, not in /tmp, which the
operating system clears.
