#!/usr/bin/env python3
"""Prove that a candidate build did not write into the repository it reads.

WHY
    scripts/build_data_only_candidate.sh builds a candidate tree in a
    scratch git worktree. The build reads the repository's data/ and
    charts/, and it WRITES into some of it: build_v2_signals.py's cache
    write lands in data/index_state.json, and build_v2_signals.py also
    writes data/v2_signals.csv and data/forward/.

    Those directories used to be symlinks at the repository's own
    directories, so every one of those writes landed in the repository and
    not in the worktree. The candidate build was editing the source tree
    it was supposed to be reading: data/index_state.json came back
    carrying the build's own mtime, one second before the tree's receipt.

    So the repository's data/ and charts/ are fingerprinted before the
    build and again afterwards. If a single file differs, the build fails
    closed and every file that moved is named. The fingerprint is
    recorded in the candidate's manifest.json, so "this build did not
    touch the source tree" is in the record rather than in a comment.

USAGE
    record:
        python3 scripts/verify_candidate_isolation.py record \
            --repo REPO --out MANIFEST.json

    verify:
        python3 scripts/verify_candidate_isolation.py verify \
            --repo REPO --manifest MANIFEST.json [--out REPORT.json]

    verify exits 1 when the repository changed, and prints every file that
    changed, was added or was removed.

WHAT IS IN THE MANIFEST
    Every regular file under data/ and charts/, by path, with its sha256
    and its size. macOS's .DS_Store and AppleDouble (._*) files are left
    out: Finder rewrites them on its own schedule, they carry no data, and
    including them would fail a build for a reason that has nothing to do
    with the build.

THE MANIFEST HASH
    manifest_sha256 is the sha256 of the manifest's own canonical text -
    one line per file, "<digest>  <path>", sorted by path, newline
    terminated. It is what the candidate's manifest.json records, so the
    state that was compared can be reproduced from the tree itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOTS = ("data", "charts")
SKIP_NAMES = (".DS_Store",)
SKIP_PREFIXES = ("._",)
CHUNK = 1 << 20
KIND = "dsa-hk/candidate-isolation"
VERSION = 1


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _digest(entry: dict) -> str:
    """The comparable identity of one entry."""
    if entry.get("symlink"):
        return "symlink:" + entry["symlink"]
    if entry.get("error"):
        return "error:" + entry["error"]
    return entry.get("sha256", "")


def _scan(repo: Path) -> dict:
    """Path -> {sha256, bytes} for every file under the watched roots."""
    files: dict = {}
    for root in ROOTS:
        base = repo / root
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames.sort()
            for name in sorted(filenames):
                if name in SKIP_NAMES or name.startswith(SKIP_PREFIXES):
                    continue
                p = Path(dirpath) / name
                rel = str(p.relative_to(repo))
                try:
                    if p.is_symlink():
                        files[rel] = {"symlink": os.readlink(p), "bytes": 0}
                    else:
                        files[rel] = {"sha256": _sha256(p),
                                      "bytes": p.stat().st_size}
                except OSError as e:
                    # Unreadable is not "unchanged": record it so the
                    # comparison fails closed instead of skipping it.
                    files[rel] = {"error": str(e), "bytes": 0}
    return files


def _canonical(files: dict) -> str:
    lines = []
    for rel in sorted(files):
        lines.append("%s  %s\n" % (_digest(files[rel]), rel))
    return "".join(lines)


def _manifest_hash(files: dict) -> str:
    return hashlib.sha256(_canonical(files).encode("utf-8")).hexdigest()


def cmd_record(args) -> int:
    repo = Path(args.repo).resolve()
    files = _scan(repo)
    doc = {
        "kind": KIND,
        "version": VERSION,
        "repo": str(repo),
        "recorded_at": _now(),
        "roots": list(ROOTS),
        "n_files": len(files),
        "total_bytes": sum(int(f.get("bytes", 0)) for f in files.values()),
        "manifest_sha256": _manifest_hash(files),
        "files": files,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print("  isolation manifest: %d file(s), %d bytes, sha256 %s"
          % (len(files), doc["total_bytes"], doc["manifest_sha256"][:12]))
    return 0


def cmd_verify(args) -> int:
    repo = Path(args.repo).resolve()
    pre_path = Path(args.manifest)
    try:
        pre_doc = json.loads(pre_path.read_text(encoding="utf-8"))
    except Exception as e:
        print("  !! isolation: cannot read the pre-build manifest %s: %s"
              % (pre_path, e), file=sys.stderr)
        return 2
    pre = pre_doc.get("files") or {}
    post = _scan(repo)

    changed, added, removed = [], [], []
    for rel in sorted(set(pre) | set(post)):
        in_pre, in_post = rel in pre, rel in post
        if in_pre and not in_post:
            removed.append({"path": rel, "before": pre[rel]})
        elif in_post and not in_pre:
            added.append({"path": rel, "after": post[rel]})
        elif _digest(pre[rel]) != _digest(post[rel]):
            changed.append({"path": rel, "before": pre[rel],
                            "after": post[rel]})

    ok = not (changed or added or removed)
    pre_hash = pre_doc.get("manifest_sha256") or _manifest_hash(pre)
    post_hash = _manifest_hash(post)
    report = {
        "kind": KIND + "-report",
        "version": VERSION,
        "ok": ok,
        "repo": str(repo),
        "checked_at": _now(),
        "roots": list(ROOTS),
        "n_files": len(post),
        "n_files_before": len(pre),
        "total_bytes": sum(int(f.get("bytes", 0)) for f in post.values()),
        "pre_manifest_sha256": pre_hash,
        "post_manifest_sha256": post_hash,
        "manifest_sha256": pre_hash,
        "changed_files": changed,
        "added_files": added,
        "removed_files": removed,
        "statement": (
            "the repository's data/ and charts/ were unchanged by this build"
            if ok else
            "the build changed the repository's data/ or charts/"),
    }
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8")

    if ok:
        print("  isolation: %d file(s) unchanged, sha256 %s"
              % (len(post), post_hash[:12]))
        return 0

    print("  !! isolation FAILED: the build changed the repository's "
          "data/ or charts/", file=sys.stderr)
    for label, items in (("changed", changed), ("added", added),
                         ("removed", removed)):
        for item in items:
            print("     %s: %s" % (label, item["path"]), file=sys.stderr)
    print("     pre-build manifest sha256: %s" % pre_hash, file=sys.stderr)
    print("     post-build  manifest sha256: %s" % post_hash, file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fingerprint the repository's data/ and charts/ so a "
                    "candidate build can be proven not to have written "
                    "into them.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="record the pre-build manifest")
    p_rec.add_argument("--repo", required=True)
    p_rec.add_argument("--out", required=True)
    p_rec.set_defaults(func=cmd_record)

    p_ver = sub.add_parser("verify", help="verify the repository is unchanged")
    p_ver.add_argument("--repo", required=True)
    p_ver.add_argument("--manifest", required=True)
    p_ver.add_argument("--out", default="")
    p_ver.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
