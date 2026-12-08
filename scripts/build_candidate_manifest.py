#!/usr/bin/env python3
"""Write the manifest and the README for a built candidate tree.

WHY A MANIFEST AND NOT THE TREE
    The candidate is ~80MB of generated pages and the repository is
    public. The tree stays in the repository directory - not in /tmp,
    which the operating system clears - and the manifest is what goes
    into git: it names the base commit, the sessions the tree was built
    for, the gate results, and the sha256 of every file, so the tree can
    be checked byte for byte against what was reviewed, and rebuilt.

USAGE
    python3 scripts/build_candidate_manifest.py --tree TREE --out OUT \
        --repo REPO --label LABEL --base COMMIT --gates-dir DIR
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

NL = chr(10)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def gate_summary(path: Path) -> dict:
    """One gate's verdict, read back from the log it wrote."""
    if not path.is_file():
        return {"log": path.name, "ran": False, "ok": False,
                "summary": "no log", "failures": [], "skipped": []}
    text = path.read_text(encoding="utf-8", errors="replace")
    summary = ""
    for line in text.splitlines():
        s = line.strip()
        if "/" in s and ("passed" in s or "fail" in s.lower()):
            summary = s
    failed = [l.strip() for l in text.splitlines()
              if l.strip().startswith("FAILED")]
    skipped = [l.strip() for l in text.splitlines()
               if l.strip().startswith("SKIPPED")]
    return {
        "log": path.name,
        "ran": True,
        "ok": not failed,
        "summary": summary,
        "failures": failed,
        "skipped": skipped,
    }


def isolation_block(report_path: str) -> dict:
    """What the isolation check found, for the manifest to carry.

    The report is written by scripts/verify_candidate_isolation.py, which
    fingerprints the repository's data/ and charts/ before the build and
    compares them afterwards. The manifest records the verdict and the
    fingerprint that was compared, so the candidate's own record shows the
    build did not write into the source tree.

    No report means the build was not checked. That is recorded as such
    rather than as a pass: "checked" and "unchanged" are two different
    claims, and only the first one is true here.
    """
    if not report_path:
        return {"checked": False,
                "ok": None,
                "statement": "the isolation check was not run for this build"}
    try:
        rep = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except Exception as e:
        return {"checked": True,
                "ok": False,
                "statement": "the isolation report could not be read: %s" % e}
    return {
        "checked": True,
        "ok": bool(rep.get("ok")),
        "repo": rep.get("repo", ""),
        "checked_at": rep.get("checked_at", ""),
        "roots": rep.get("roots", []),
        "n_files": rep.get("n_files", 0),
        "manifest_sha256": rep.get("manifest_sha256", ""),
        "pre_manifest_sha256": rep.get("pre_manifest_sha256", ""),
        "post_manifest_sha256": rep.get("post_manifest_sha256", ""),
        "changed_files": rep.get("changed_files", []),
        "added_files": rep.get("added_files", []),
        "removed_files": rep.get("removed_files", []),
        "statement": rep.get("statement", ""),
    }


def tree_build_time(tree: Path) -> str:
    """When the tree was built, read from the receipt inside it."""
    p = tree / "v2-signals.json"
    try:
        r = json.loads(p.read_text(encoding="utf-8")).get("__receipt__") or {}
        return str(r.get("generated_at") or "")
    except Exception:
        return ""


def readme(doc: dict, retired: bool = False) -> str:
    g = doc.get("gates") or {}
    st = g.get("self_test") or {}
    sp = g.get("sprint2") or {}
    s = doc.get("sessions") or {}
    lines = [
        "# candidate: " + str(doc.get("label")),
        "",
        "Built:            " + str(doc.get("tree_built_at") or doc.get("built_at")),
        "Manifest written: " + str(doc.get("built_at")),
        "Base commit:      " + str(doc.get("base_commit")),
        "                  " + str(doc.get("base_commit_subject")),
        "Sessions:         HK " + str(s.get("hk")) + "  US " + str(s.get("us"))
        + "  JP " + str(s.get("jp")),
        "Files:            " + str(doc.get("n_files")) + "  ("
        + str(doc.get("total_bytes")) + " bytes)",
        "Gates:            self_test " + str(st.get("summary"))
        + "  |  sprint2 " + str(sp.get("summary")),
        "Gates green:      " + str(doc.get("gates_ok")),
        "Isolation:        " + str((doc.get("isolation") or {}).get("statement", "")),
        "",
        "## What this is",
        "",
        "A snapshot of the site as it stood at the base commit above, rebuilt",
        "against the data of the day it was built. It is NOT what the live",
        "site serves any more: the live site is published from public/ at a",
        "newer commit.",
        "",
        "**PUBLISHING THIS TREE IS A ROLLBACK.** It replaces the live site",
        "with the structure of the base commit, so everything the site gained",
        "after that commit disappears from it. Check what the base commit is",
        "missing before you publish a tree built this way.",
        "",
        "## How to check it",
        "",
        "manifest.json lists every file with its size and its sha256, and the",
        "gate logs are in gates/. Nothing here has been deployed or pushed.",
        "",
        "## How to rebuild it",
        "",
        "    bash scripts/build_data_only_candidate.sh "
        + str(doc.get("base_commit")) + " " + str(doc.get("label")),
        "",
        "The tree itself is not in git: it is ~80MB of generated pages and the",
        "repository is public. It lives in this directory, not in /tmp, which",
        "the operating system clears.",
        "",
    ]
    if st.get("failures") or sp.get("failures"):
        lines += ["## GATE FAILURES", ""]
        for f in (st.get("failures") or []) + (sp.get("failures") or []):
            lines.append("- " + f)
        lines.append("")
    return NL.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--asof-hk", default="")
    ap.add_argument("--asof-us", default="")
    ap.add_argument("--asof-jp", default="")
    ap.add_argument("--gates-dir", default="")
    ap.add_argument("--isolation-report", default="")
    a = ap.parse_args()

    tree = Path(a.tree).resolve()
    files = {}
    total = 0
    for p in sorted(tree.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(tree))
        size = p.stat().st_size
        total += size
        files[rel] = {"bytes": size, "sha256": sha256(p)}

    subject = ""
    try:
        out = subprocess.run(
            ["git", "-C", a.repo, "log", "-1", "--format=%s", a.base],
            capture_output=True, text=True, timeout=20)
        if out.returncode == 0:
            subject = out.stdout.strip()
    except Exception:
        subject = ""

    gates = {}
    if a.gates_dir:
        gd = Path(a.gates_dir)
        for name in ("self_test.txt", "sprint2.txt"):
            g = gate_summary(gd / name)
            gates[name.replace(".txt", "")] = g

    isolation = isolation_block(a.isolation_report)

    doc = {
        "label": a.label,
        "built_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "tree_built_at": tree_build_time(tree),
        "base_commit": a.base,
        "base_commit_subject": subject,
        "sessions": {"hk": a.asof_hk, "us": a.asof_us, "jp": a.asof_jp},
        "tree_root": str(tree),
        "n_files": len(files),
        "total_bytes": total,
        "gates": gates,
        "gates_ok": all(g.get("ok") for g in gates.values()) if gates else False,
        "isolation": isolation,
        "files": files,
    }
    outp = Path(a.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + NL,
                    encoding="utf-8")
    outp.with_name("README.md").write_text(
        readme(doc, retired=(outp.parent / "RETIRED").exists()),
        encoding="utf-8")
    print("  manifest: %d files, %d bytes, gates_ok=%s"
          % (len(files), total, doc["gates_ok"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
