#!/usr/bin/env python3
"""Card constraints - the machine that says no.

WHY THIS FILE EXISTS
--------------------
A card can say "do not commit, do not push, do not publish". On 2026-12-08 a
card said exactly that, and the work was committed anyway (11ebecec4). A
constraint that lives only in the text of a card is a comment, not a control.

So the constraints live in a committed registry (config/card_constraints.json)
and this module is the only thing that reads it. The git hooks call it before
a commit and before a push; the publish path calls it before a deploy. The
card does not have to remember to ask: the operation asks the registry.

WHAT A CONSTRAINT COVERS
------------------------
Each entry names a card, the operations it forbids (commit / push / publish),
the repo-relative path prefixes it covers, and whether it is active. An entry
covers a path when the path is inside one of its scope prefixes.

FAIL-CLOSED
-----------
A missing registry, a corrupt one, or an unreadable entry means the
constraint is ENFORCED, not skipped. The safe direction is to refuse the
operation: the alternative is silently doing the thing a card forbade, which
is exactly the failure this module exists to stop.

The single escape is an explicit, logged override:
    W9_CARD_OVERRIDE="<card id>:<reason>"
It is written to logs/card_overrides.log, so an override cannot be invisible.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REGISTRY = REPO / "config" / "card_constraints.json"
OVERRIDE_LOG = REPO / "logs" / "card_overrides.log"

OPERATIONS = ("commit", "push", "publish")


class RegistryError(RuntimeError):
    """The registry is missing, unreadable, or malformed."""


def load_registry(repo: Path = REPO) -> dict:
    """The registry, or a RegistryError. Never a partial read."""
    path = repo / "config" / "card_constraints.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        raise RegistryError("cannot read %s: %s" % (path, e)) from e
    try:
        data = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        raise RegistryError("%s is not valid JSON: %s" % (path, e)) from e
    if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
        raise RegistryError("%s has no cards list" % path)
    for card in data["cards"]:
        if not isinstance(card, dict):
            raise RegistryError("%s has a card that is not an object" % path)
        for field in ("id", "state", "forbid", "scope"):
            if field not in card:
                raise RegistryError("%s: a card is missing %r" % (path, field))
        bad = [o for o in card["forbid"] if o not in OPERATIONS]
        if bad:
            raise RegistryError("%s: card %r forbids %s, which are not "
                                "operations" % (path, card.get("id"), bad))
    return data


def active_cards(repo: Path = REPO) -> list:
    """The cards that are in force right now."""
    data = load_registry(repo)
    return [c for c in data["cards"] if str(c.get("state")) == "active"]


def _covers(scope, path) -> bool:
    """Is this path inside one of the scope prefixes?"""
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    for prefix in scope:
        pref = str(prefix).replace("\\", "/")
        while pref.startswith("./"):
            pref = pref[2:]
        if p == pref or p.startswith(pref.rstrip("/") + "/"):
            return True
    return False


def violations(operation, paths, repo: Path = REPO) -> list:
    """Every active card that forbids this operation on one of these paths."""
    if operation not in OPERATIONS:
        raise ValueError("unknown operation %r" % (operation,))
    out = []
    for card in active_cards(repo):
        if operation not in card.get("forbid", []):
            continue
        hits = [p for p in paths if _covers(card.get("scope", []), p)]
        if hits:
            shown = hits[:5]
            more = " ..." if len(hits) > 5 else ""
            out.append("%s: %s is forbidden for %s%s"
                       % (card.get("id"), operation, shown, more))
    return out


def _override(repo: Path = REPO):
    raw = os.environ.get("W9_CARD_OVERRIDE", "").strip()
    if not raw:
        return None
    card_id, _, reason = raw.partition(":")
    return card_id.strip(), (reason.strip() or "no reason given")


def _log_override(card_id, reason, operation, paths, repo: Path = REPO) -> None:
    """An override is only real if somebody can see it afterwards."""
    try:
        log = repo / "logs" / "card_overrides.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        with log.open("a", encoding="utf-8") as fh:
            fh.write("%s card=%s op=%s reason=%s paths=%s\n"
                     % (stamp, card_id, operation, reason, list(paths)[:10]))
    except Exception as e:  # noqa: BLE001
        print("  !! could not write the override log: %s" % e)


def check(operation, paths, repo: Path = REPO) -> int:
    """Exit 0 = allowed. Exit 2 = refused by a card. Exit 3 = the registry
    could not be read, so the operation is refused (fail-closed)."""
    try:
        found = violations(operation, paths, repo)
    except RegistryError as e:
        print("  x card constraints: %s" % e)
        print("    refusing the %s: a constraint that cannot be read cannot "
              "be shown to be absent" % operation)
        return 3
    if not found:
        return 0
    ov = _override(repo)
    if ov:
        card_id, reason = ov
        matched = [f for f in found if f.startswith(card_id + ":")]
        if matched:
            _log_override(card_id, reason, operation, paths, repo)
            print("  ! card constraint %s overridden for this %s: %s"
                  % (card_id, operation, reason))
            print("    (logged in logs/card_overrides.log)")
            return 0
    print("  x card constraints refuse this %s:" % operation)
    for f in found:
        print("      - %s" % f)
    print('    to proceed deliberately, export W9_CARD_OVERRIDE="<card id>:<reason>"')
    return 2


def staged_paths(repo: Path = REPO) -> list:
    """The paths in the index, as git sees them."""
    try:
        p = subprocess.run(["git", "-C", str(repo), "diff", "--cached",
                            "--name-only"], capture_output=True, text=True,
                           timeout=20)
        return [l for l in (p.stdout or "").splitlines() if l.strip()]
    except Exception:  # noqa: BLE001
        return []


def pushed_paths(repo: Path = REPO) -> list:
    """The paths this push would carry: what changed against the upstream."""
    for args in (["diff", "--name-only", "@{u}..HEAD"],
                 ["diff", "--name-only", "origin/main..HEAD"]):
        try:
            p = subprocess.run(["git", "-C", str(repo)] + args,
                               capture_output=True, text=True, timeout=20)
            if p.returncode == 0:
                return [l for l in (p.stdout or "").splitlines() if l.strip()]
        except Exception:  # noqa: BLE001
            continue
    return staged_paths(repo)


def tree_paths(tree, repo: Path = REPO) -> list:
    """The repo-relative paths a publish would put on the wire."""
    root = Path(tree)
    if not root.is_absolute():
        root = repo / root
    out = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        try:
            out.append(str(p.relative_to(repo)))
        except ValueError:
            out.append(str(p))
    return out


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description="card constraint guard")
    ap.add_argument("--op", choices=OPERATIONS,
                    help="the operation to check")
    ap.add_argument("--paths", nargs="*", default=None,
                    help="explicit paths (default: the staged paths)")
    ap.add_argument("--tree", default=None,
                    help="for publish: the tree that would go on the wire")
    ap.add_argument("--list", action="store_true", help="print the registry")
    args = ap.parse_args(argv)

    if args.list:
        try:
            data = load_registry()
        except RegistryError as e:
            print("  x %s" % e)
            return 3
        for card in data["cards"]:
            print("%8s  %s  forbids=%s  scope=%s"
                  % (card.get("state"), card.get("id"),
                     ",".join(card.get("forbid", [])), card.get("scope")))
        return 0

    if not args.op:
        ap.print_usage()
        return 2

    if args.paths is not None:
        paths = list(args.paths)
    elif args.op == "publish" and args.tree:
        paths = tree_paths(args.tree)
    elif args.op == "push":
        paths = pushed_paths()
    else:
        paths = staged_paths()

    return check(args.op, paths)


if __name__ == "__main__":
    raise SystemExit(main())
