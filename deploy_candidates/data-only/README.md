# candidate: data-only

Built:            2026-12-05T01:13:26+00:00
Manifest written: 2026-12-05T09:14:07.389416+08:00
Base commit:      1cedf09ee
                  feat(guard): a published close must be the SETTLED close
Sessions:         HK 2026-12-04  US 2026-12-04  JP 2026-12-04
Files:            3250  (77027007 bytes)
Gates:            self_test 737/738 passed, 1 skipped  |  sprint2 79/79 passed   (17 of them must-fail guards)
Gates green:      True

## What this is

The site's LAST DEPLOYED structure, rebuilt against the current data.
The redesign that is still waiting for review is NOT in here: the
generators come from the base commit, so the pages are the ones the
live site already serves, carrying the newer numbers.

## How to check it

manifest.json lists every file with its size and its sha256, and the
gate logs are in gates/. Nothing here has been deployed or pushed.

## How to rebuild it

    bash scripts/build_data_only_candidate.sh 1cedf09ee data-only

The tree itself is not in git: it is ~80MB of generated pages and the
repository is public. It lives in this directory, not in /tmp, which
the operating system clears.
