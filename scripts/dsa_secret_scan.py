#!/usr/bin/env python3
"""Secret scan over the files git actually tracks, writing its own log.

Usage: python3 dsa_secret_scan.py <repo> <logfile>

Three passes:
  A) pattern pass - known credential shapes in tracked text files
  B) literal pass - every value in .env, searched for in tracked files
     (catches a secret pasted in without looking like a secret)
  C) tracked-file guard - the paths that must never be tracked
The log is written by this run, so the artefact and the run cannot disagree.
"""
import datetime as dt, os, re, subprocess, sys
from pathlib import Path

REPO = Path(sys.argv[1]).resolve()
LOG = Path(sys.argv[2])

PATTERNS = [
    ("aws_access_key",    rb"AKIA[0-9A-Z]{16}"),
    ("openai_key",        rb"sk-(proj-)?[A-Za-z0-9_-]{20,}"),
    ("github_token",      rb"(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}"),
    ("github_pat",        rb"github_pat_[A-Za-z0-9_]{50,}"),
    ("slack_token",       rb"xox[baprs]-[A-Za-z0-9-]{10,}"),
    ("google_api_key",    rb"AIza[0-9A-Za-z_-]{35}"),
    ("stripe_live_key",   rb"sk_live_[A-Za-z0-9]{20,}"),
    ("private_key_block", rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    ("jwt",               rb"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}"),
    ("assigned_secret",   rb"(?i)(api[_-]?key|secret|passwd|password|token)\s*[:=]\s*[\"'][^\"'\n]{8,}[\"']"),
]
PLACEHOLDER = re.compile(rb"(?i)(your|xxx+|changeme|example|placeholder|redacted|<[^>]+>|\$\{|dumm|fake|sample|none|null|notset)")
GUARD_PATHS = [".env", "data/", "logs/", "charts/"]

def _git(*a):
    return subprocess.run(["git", *a], cwd=REPO, capture_output=True).stdout

tracked = [t.decode() for t in _git("ls-files", "-z").split(b"\0") if t]
head = _git("rev-parse", "HEAD").decode().strip()
changed = len([l for l in _git("show", "--name-only", "--format=", "HEAD").decode().splitlines() if l.strip()])

per_pattern = {name: 0 for name, _ in PATTERNS}
hits = []
scanned = skipped = 0
for rel in tracked:
    try:
        raw = (REPO / rel).read_bytes()
    except Exception:
        continue
    if b"\x00" in raw[:8192] or len(raw) > 8 * 1024 * 1024:
        skipped += 1
        continue
    scanned += 1
    for name, pat in PATTERNS:
        for m in re.finditer(pat, raw):
            snip = raw[max(0, m.start() - 30):m.end() + 30]
            if PLACEHOLDER.search(snip):
                continue
            per_pattern[name] += 1
            hits.append((name, rel, raw[:m.start()].count(b"\n") + 1, m.group(0)[:60].decode("utf-8", "replace")))

env_hits = []
envfile = REPO / ".env"
if envfile.is_file():
    for line in envfile.read_text(errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip().strip("\"'").strip()
        if len(val) < 8:
            continue
        needle = val.encode()
        for rel in tracked:
            try:
                raw = (REPO / rel).read_bytes()
            except Exception:
                continue
            if b"\x00" in raw[:8192] or len(raw) > 8 * 1024 * 1024:
                continue
            if needle in raw:
                env_hits.append((key.strip(), rel))

guard = []
for p in GUARD_PATHS:
    n = len([r for r in tracked if r == p or (p.endswith("/") and r.startswith(p))])
    guard.append((p, n))

total = len(hits) + len(env_hits)
now = dt.datetime.now().astimezone().replace(microsecond=0).isoformat()

lines = []
lines.append(f"secret scan - {now}")
lines.append(f"commit: {head}")
lines.append(f"command: python3 {Path(__file__).name} {REPO} {LOG}")
lines.append(f"changed files: {changed}")
lines.append("")
lines.append("--- tracked-file guard: must NOT be tracked ---")
for p, n in guard:
    lines.append(f"  {p}: {n} tracked")
lines.append("")
lines.append("--- pattern scan (tracked files) ---")
lines.append(f"  tracked files scanned: {scanned}")
lines.append(f"  skipped (binary/oversize): {skipped}")
for name, _ in PATTERNS:
    lines.append(f"  {name}: {per_pattern[name]}")
lines.append("--- .env literal scan (every value >= 8 chars, searched in every tracked file) ---")
lines.append(f"  hits: {len(env_hits)}")
for h in hits:
    lines.append(f"  HIT {h[0]} {h[1]}:{h[2]} {h[3]}")
for h in env_hits:
    lines.append(f"  LIT {h[0]} {h[1]}")
lines.append("")
lines.append(f"secret-scan hits: {total}")

LOG.parent.mkdir(parents=True, exist_ok=True)
LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
sys.exit(0 if total == 0 else 1)
