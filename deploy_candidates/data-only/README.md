# candidate: data-only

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

The site's LAST DEPLOYED structure, rebuilt against the current data.
The redesign that is still waiting for review is NOT in here: the
generators come from the base commit, so the pages are the ones the
live site already serves, carrying the newer numbers.

## How to check it

manifest.json lists every file with its size and its sha256, and the
gate logs are in gates/. Nothing here has been deployed or pushed.

## How to rebuild it

    bash scripts/build_data_only_candidate.sh af3e7130d data-only

The tree itself is not in git: it is ~80MB of generated pages and the
repository is public. It lives in this directory, not in /tmp, which
the operating system clears.
