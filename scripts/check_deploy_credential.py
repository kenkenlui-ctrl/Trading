#!/usr/bin/env python3
"""Prove that the publish credential can actually read the Pages project.

    python3 scripts/check_deploy_credential.py

The token is read from the environment (CLOUDFLARE_API_TOKEN) and is never
printed, echoed or written anywhere - only the outcome is reported.

Why this exists (2026-12-08): the publish failed with wrangler's
"Authentication error [code: 10000]" AFTER a 2,779-file upload, because the
token in the shell environment (exported from an old ~/.zshrc) was not the
credential of record and could not read the Pages project at all. Wrangler
reports that as a generic authentication error, so the operator is left
guessing. This check asks the Cloudflare API the one question that matters -
"may this token read the project it is about to overwrite?" - and refuses the
publish before any file is staged.

Exit codes:
    0  the token can read the Pages project
    1  the token was refused, or the API could not be reached
    2  no token was found in the environment
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

ACCOUNT_ID = (os.environ.get("CLOUDFLARE_ACCOUNT_ID")
              or "569063f557ea8d8f2c3f7d214c9ead8c")
PROJECT_NAME = (os.environ.get("W9_PAGES_PROJECT") or "leeks-terminal")
API_URL = ("https://api.cloudflare.com/client/v4/accounts/{0}"
           "/pages/projects/{1}").format(ACCOUNT_ID, PROJECT_NAME)

SCOPE_HINT = ("the token needs Account > Cloudflare Pages: Edit on account "
               + ACCOUNT_ID)


def _refused(status: int, body: dict) -> None:
    codes = [str(err.get("code")) for err in body.get("errors", []) if err]
    codes = [c for c in codes if c and c != "None"]
    tail = ", code " + ", ".join(codes) if codes else ""
    sys.stderr.write(
        "  x the token in use cannot read the Pages project '{0}' "
        "(HTTP {1}{2}) - nothing was deployed".format(
            PROJECT_NAME, status, tail) + chr(10))
    sys.stderr.write("    " + SCOPE_HINT + chr(10))
    sys.stderr.write(
        "    if the token came from an old shell export, note that the "
        "repository .env is the credential of record - a one-off token can "
        "be passed as W9_CLOUDFLARE_API_TOKEN" + chr(10))


def main() -> int:
    token = (os.environ.get("CLOUDFLARE_API_TOKEN") or "").strip()
    if not token:
        sys.stderr.write(
            "  x no CLOUDFLARE_API_TOKEN in the environment - the publish "
            "cannot be authenticated" + chr(10))
        return 2

    request = urllib.request.Request(
        API_URL, headers={"Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            status = response.status
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:
            body = {}
        _refused(exc.code, body if isinstance(body, dict) else {})
        return 1
    except Exception as exc:
        sys.stderr.write(
            "  x the Cloudflare API could not be reached ({0}) - nothing was "
            "deployed".format(type(exc).__name__) + chr(10))
        return 1

    try:
        body = json.loads(raw)
    except Exception:
        body = {}
    if status != 200 or body.get("success") is not True:
        _refused(status, body if isinstance(body, dict) else {})
        return 1

    print("  credential check: the token can read Pages project '{0}'".format(
        PROJECT_NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())
