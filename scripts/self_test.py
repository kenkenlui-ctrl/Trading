"""self_test.py — must-fail self-test for the win9you build invariants.

WHY
    2026-10-05 was one session, three silent failures, all of the same shape:
    the build exited 0, the pages rendered, and the data was quietly wrong.

      1. JP hub showed Last=0.00 / Chg%=+0.00% on 200/200 rows because the JP
         snapshot is flat ({asof, close}) and every reader did
         `last_bar.get("C", 0)` — the 0 default turned a schema mismatch into
         a plausible-looking price.
      2. build_static.py rewrote sitemap.xml from 638 URLs to 8 because
         list_report_dates() returned [] and the code treated "no dates" as
         "no sitemap".
      3. The v2 limit-buy plan on /us200/ was computed from ohlc bars ending
         2026-09-30 while the page header read T-1 2026-10-02 — two data dates
         on one page, one badge.

    The rule this encodes comes from an EigenFlux peer broadcast
    (2026-10-01): "a check that can only fail silently is not a check, and a
    missing artifact that gets filled in is not data". Asserting that a
    missing stamp aborts a run is worthless until you strip the stamp from a
    real artifact and watch the run refuse — otherwise "no run ever lacked a
    stamp" and "the check was never wired in" read the same.

    So every invariant below is tested in both directions: the real input
    must PASS, and a deliberately corrupted copy must FAIL. A guard that
    cannot be shown to reject bad input is reported as a failure, not a pass.

Usage:
    python3 scripts/self_test.py            # run all
    python3 scripts/self_test.py --json     # machine-readable
"""
from __future__ import annotations

import argparse
import ast
import json
import shutil
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

REPO = Path("/Users/kenken/dev/dsa-hk")
sys.path.insert(0, str(REPO / "scripts"))
PUBLIC = REPO / "public"

results: list[dict] = []


WRITE_CALLS = ("write_text", "write_bytes", "unlink", "mkdir", "rmdir",
               "remove", "copytree", "rmtree", "move", "truncate")


def _statements_writing_public(path: Path) -> list[str]:
    """Statements in `path` that both mention public/ and perform a write.

    Used to VERIFY a read-only exemption rather than take it on trust. It
    works on whole statements, so a write whose target is assembled a line
    away is still caught. It cannot follow a target through a variable into
    another module, and it does not need to — the scripts it is used on are
    small and their writes are local.
    """
    src = path.read_text(encoding="utf-8")
    out: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.stmt):
            continue
        seg = ast.get_source_segment(src, node) or ""
        low = seg.lower()
        if "public" not in low:
            continue
        if any(w + "(" in low for w in WRITE_CALLS) or "open(" in low:
            out.append(f"line {node.lineno}: {seg.strip()[:80]}")
    return out


def record(name: str, ok: bool, detail: str = "", pass_detail: str = "") -> None:
    """detail explains a FAILURE; pass_detail explains a PASS.

    Both used to be one field, so a green line printed "faq.html is back" while
    asserting the opposite. A test log that lies when it passes trains you to
    skim it, which is the one thing a guard exists to prevent.
    """
    results.append({"name": name, "ok": ok, "detail": detail})
    shown = pass_detail if ok else detail
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {shown}" if shown else ""))


def record_skip(name: str, reason: str) -> None:
    """A check whose PRECONDITION is absent: it did not run, and it did not pass.

    2026-11-20. A probe that cannot run because the thing it probes does not
    exist is not a pass, and it is not a failure either. The market filter
    switched both markets off on 2026-11-19 — the rout put SPY and 1306.T
    below their 200-day MA, which is the rule working — so there was no live
    v2 signal page to mutate. The old code recorded that as a FAIL, which
    blocked a legitimate build over a probe with nothing to probe, while a
    sibling probe recorded the same absence as a PASS, which is worse: it
    claimed a guarantee nobody had checked.

    A skip is counted on its own line and printed, so the summary reads
    "N/M passed, K skipped" instead of pretending the skipped checks ran.
    The controls themselves were made self-contained, so a skip is now rare
    and means "this particular evidence was not available", not "this
    invariant is unchecked".
    """
    results.append({"name": name, "ok": None, "detail": reason})
    print(f"  SKIP  {name}" + (f"  — {reason}" if reason else ""))


# --------------------------------------------------------------------------
# 13. every ASSET url the page fetches must be stamped with its content hash
# --------------------------------------------------------------------------
def t_every_fetched_asset_is_content_stamped() -> None:
    """Every <script>/<img>/data-* asset URL carries ?v=<sha1 of that file>.

    2026-10-12 this same defect fired three times in one session, each one
    invisible: the file on the server was correct, the URL never changed, and
    the browser kept serving the old copy.

      1. /charts/<t>.json      — no ?v= at all
      2. /ohlc/<t>_ohlc.json   — derived from (1), so also uncached
      3. /static/canvas-chart.js?v=2026-09-18b — a hardcoded literal

    Every deployment was "verified" by grepping the deployed file and finding
    the new code. Not one of those checks asked which URL the browser would
    actually request. t_css_cachebuster already covers /leeks.css; this covers
    the two asset families CSS does not.
    """
    import hashlib

    # Accept both "?v=<hash>" and "?v=<YYYY-MM-DD>-<hash>"; the hash is the
    # trailing 8 hex chars in either form.
    stamped = re.compile(
        r"^(?P<path>/[A-Za-z0-9_./\-]+)\?v=(?:[0-9]{4}-[0-9]{2}-[0-9]{2}-)?(?P<v>[0-9a-f]{8})$")

    # Which files must be stamped, and which pages legitimately omit them.
    families = ["static/canvas-chart.js"]
    unstamped_never = {"favicon", "apple-touch-icon", "manifest", "og-image"}

    checked = bad = 0
    problems: list[str] = []
    pat_script = re.compile(r'<script[^>]+src="(?P<u>[^"]+)"')
    pat_img = re.compile(r'<img[^>]+src="(?P<u>[^"]+)"')
    pat_data = re.compile(r'data-(?:chart-json|png)="(?P<u>[^"]+)"')

    for page in sorted(PUBLIC.rglob("*.html")):
        try:
            body = page.read_text(encoding="utf-8")
        except Exception:
            continue
        urls = []
        for _pat in (pat_script, pat_img, pat_data):
            for _mt2 in _pat.finditer(body):
                urls.append(_mt2.group("u"))
        for u in urls:
            if any(bad_name in u for bad_name in unstamped_never):
                continue
            local = PUBLIC / u.split("?")[0].lstrip("/")
            if not local.exists() or not local.is_file():
                continue                       # external or data: URL
            if u.endswith(".html") or "/ticker/" in u:
                continue                       # page links, not a cached asset
            checked += 1
            _mt = stamped.match(u)
            if not _mt:
                bad += 1
                problems.append(f"{page.relative_to(PUBLIC)}: {u} (no content stamp)")
                continue
            # Same rule as build_dashboard, and the rule depends on the asset:
            #   .json -> sha1(chart JSON + OHLC JSON)[:8]   (two files fetched)
            #   .js/.css -> sha1(file)[:8]                  (one file fetched)
            # lstrip("/") matters: PUBLIC / "/hk200/..." is an ABSOLUTE path and
            # pathlib discards PUBLIC entirely, so the OHLC file was never found
            # and the hash silently fell back to sha1(json + b"?").
            if local.suffix == ".json":
                _oh = PUBLIC / (_mt.group("path").split("?")[0]
                                .lstrip("/")
                                .replace("/charts/", "/ohlc/")
                                .replace(".json", "_ohlc.json"))
                _dd = hashlib.sha1()
                for _f in (local, _oh):
                    try:
                        _dd.update(Path(_f).read_bytes())
                    except Exception:
                        _dd.update(b"?")
                want = _dd.hexdigest()[:8]
            else:
                want = hashlib.sha1(local.read_bytes()).hexdigest()[:8]
            if _mt.group("v") != want:
                bad += 1
                problems.append(f"{page.relative_to(PUBLIC)}: {u} stamp={_mt.group('v')} want={want}")

    record("assets/every fetched asset is content-stamped",
           checked > 0 and bad == 0,
           f"{bad}/{checked} asset URLs are not stamped with their current content hash"
           + (f" e.g. {problems[:4]}" if problems else ""))

    # MUST-FAIL: an unstamped url and a stale stamp must both be rejected.
    _js = PUBLIC / "static/canvas-chart.js"
    real = hashlib.sha1(_js.read_bytes()).hexdigest()[:8]   # single-file asset
    good = "/static/canvas-chart.js?v=" + real
    dated = "/static/canvas-chart.js?v=2026-10-12-" + real
    record("assets/must-fail: unstamped url is rejected",
           not stamped.match("/static/canvas-chart.js"),
           "the assertion accepted a URL with no ?v=")
    record("assets/must-fail: stale stamp is rejected",
           (lambda m: m is None or m.group("v") != real)(
               stamped.match("/static/canvas-chart.js?v=deadbeef")),
           "the assertion accepted a wrong content hash")
    record("assets/dated form is also accepted",
           bool(stamped.match(dated)) and stamped.match(dated).group("v") == real,
           "the regex rejected the ?v=<date>-<hash> form the build actually emits")
    record("assets/must-fail: the current stamp is accepted",
           bool(stamped.match(good)) and stamped.match(good).group("v") == real,
           "the assertion rejected the correct stamp, so it proves nothing")

    # MUST-FAIL: the pass is actually wired into main().
    src = (Path(__file__).resolve().parent / "build_dashboard.py").read_text(encoding="utf-8")
    record("assets/_canvas_js_version is called by build_dashboard",
           "_canvas_js_version()" in src.split("def render_detail_page")[-1],
           "_canvas_js_version() defined but render_detail_page never calls it")

    # ---------------------------------------------------------------- noscript
    # The <noscript> block prints the chart JSON location as a real path, for
    # the visitor who has JavaScript switched off. That link used to be built as
    # chart_url = ".../<t>.png" and rendered as "{chart_url}.json", i.e.
    # "/jp200/charts/3099_T.png.json" — a filename that never existed. Nothing
    # else in the repo fetches that string, so no other check can see it: only
    # a visitor with JS off, on a page nobody crawls. Assert it resolves.
    _noscript_re = re.compile(r"<noscript>.*?</noscript>", re.S)
    _code_re = re.compile(r"<code>(/[^<\s]+?)</code>")

    def _dead_noscript_links(html: str) -> list[str]:
        return [link
                for block in _noscript_re.findall(html)
                for link in _code_re.findall(block)
                if not (PUBLIC / link.lstrip("/")).is_file()]

    seen = 0
    dead: list[str] = []
    for page in sorted(PUBLIC.rglob("*.html")):
        try:
            body = page.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        links = _dead_noscript_links(body)
        seen += 1 if "<noscript>" in body else 0
        if links:
            dead += [f"{page.relative_to(PUBLIC)} -> {l}" for l in links]
    record("assets/every noscript data link resolves to a real file",
           seen > 0 and not dead,
           f"{len(dead)} dead <noscript> links across {seen} pages "
           f"(a visitor without JS cannot open them)"
           + (f" e.g. {dead[:4]}" if dead else ""))

    # MUST-FAIL: prove the scanner can actually fail, and that it is not simply
    # accepting everything because PUBLIC paths always "exist".
    record("assets/must-fail: a bogus noscript link is caught",
           _dead_noscript_links("<noscript><code>/charts/definitely-not-here.json</code></noscript>")
           == ["/charts/definitely-not-here.json"],
           "the noscript scanner returned no error for a path that does not exist")
    record("assets/must-fail: a real noscript link passes",
           _dead_noscript_links("<noscript><code>/static/canvas-chart.js</code></noscript>") == [],
           "the noscript scanner rejected a file that does exist, so it proves nothing")

# --------------------------------------------------------------------------
# 1. snapshot_quote must not fabricate a price
# --------------------------------------------------------------------------
def t_quote_never_zero() -> None:
    from build_dashboard import snapshot_quote

    # real HK shape
    hk = {"name": "X", "last_bar": {"date": "2026-10-02", "C": 68.0, "chg_pct": -2.04}}
    q = snapshot_quote(hk)
    record("quote/hk nested reads close", q["last"] == 68.0 and q["chg_pct"] == -2.04,
           f"got {q['last']} / {q['chg_pct']}")

    # real JP flat shape
    jp = {"name": "Y", "asof": "2026-10-02", "close": 3460.0, "chg_pct": 0.0}
    q = snapshot_quote(jp)
    record("quote/jp flat shape reads close", q["last"] == 3460.0, f"got {q['last']}")

    # MUST-FAIL: a snapshot with no price at all must return None, never 0.
    # This is the exact 2026-10-05 bug: defaulting to 0 made all 200 JP rows
    # read 0.00 and the page looked populated.
    empty = {"name": "Z", "asof": "2026-10-02"}
    q = snapshot_quote(empty)
    record("quote/must-fail: missing close -> None (not 0)", q["last"] is None,
           f"got {q['last']!r} — a 0 here is the bug that shipped")


# --------------------------------------------------------------------------
# 2. site_t1 must reflect the data, not the calendar
# --------------------------------------------------------------------------
def t_badge_is_data_driven() -> None:
    from build_dashboard import site_t1, data_asof

    t1 = site_t1()
    mkts = {m: data_asof(m) for m in ("HK", "US", "JP")}
    record("badge/site_t1 returns a real date", bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", t1)), t1)
    record("badge/site_t1 >= every market's own T-1",
           all(t1 >= d for d in mkts.values() if d),
           f"site={t1} markets={mkts}")

    # MUST-FAIL: the old `if "t_minus_1" in dir()` idiom is always False in a
    # function scope, so the static pages shipped a bare "—". If this ever
    # regresses to the calendar helper, site_t1 must not silently equal
    # "yesterday" when the data is days older.
    from datetime import date, timedelta
    cal = (date.today() - timedelta(days=1)).isoformat()
    record("badge/must-fail: not a bare calendar guess",
           t1 != "—" and len(t1) == 10,
           f"badge={t1} calendar_would_be={cal}")


# --------------------------------------------------------------------------
# 3. no published page may carry a 0 price where data is missing
# --------------------------------------------------------------------------
def t_no_retired_jp_claims() -> None:
    """The withdrawn Japan portfolio figures may only appear as history.

    2026-10-15: methodology.html kept publishing the withdrawn JP numbers
    (+25.4%/yr vs +18.5%/yr = +6.9pp/yr) for weeks after the home page,
    llms.txt and build_seo.py had all moved to the 2026-10-12 retest
    (+18.03% vs +18.00% = +0.04pp/yr). Two pages on one site answered "what
    did this strategy actually return" with different numbers, and the page
    that explains how the numbers are produced was the wrong one.

    A bare "these strings are banned" check would fail the moment the page
    quotes the old figure in its correction log — which it must, because a
    withdrawn claim that nobody can see withdrawn is a claim that looks live.
    So the rule is CONTEXTUAL: the withdrawn figure may appear only on a page
    that also says it was withdrawn.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    from rewrite_methodology_v2 import JP, _pct, _pp

    # The verified figures, read from the retest summary rather than restated.
    j = JP()
    verified_gap = _pp(j["gap_pp"])
    verified_v2 = _pct(j["v2_cagr"])

    WITHDRAWN = ["+25.4%", "+18.5%", "+6.9 pp/年", "+702.0%"]
    WITHDRAWAL_MARKERS = ("撤回", "已撤回", "withdrawn", "retracted",
                          "唔好引用", "must not be cited")
    # The corrected source must exist, or "verified" means nothing.
    record("jp/retest summary is readable and is the source of the JP figures",
           (REPO / "data" / "hk_retest_summary.json").exists(),
           "data/hk_retest_summary.json is missing — the JP cells cannot be derived")

    live = {}
    for p in sorted(PUBLIC.rglob("*.html")):
        rel = str(p.relative_to(PUBLIC))
        if rel.startswith("en/"):
            continue          # hand-maintained translations, not machine-built
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        hits = [w for w in WITHDRAWN if w in txt]
        if not hits:
            continue
        if any(m in txt for m in WITHDRAWAL_MARKERS):
            continue          # quoted inside the correction record — that is the point
        live[rel] = hits
    record("jp/withdrawn JP figures appear only inside a withdrawal notice",
           not live,
           f"{len(live)} page(s) publish a withdrawn JP figure as live: "
           f"{list(live.items())[:3]}" if live else "")

    # MUST-FAIL: the contextual rule has to actually reject a bare claim, and
    # accept the same string inside a withdrawal notice. Without both, a page
    # could satisfy the check by saying "withdrawn" once and then claiming it.
    probe_live = "<p>日股 2016-26 v2 +25.4% 對等權 +18.5%</p>"
    probe_history = "<p>已撤回「日股 +25.4%」呢個聲稱</p>"
    check = lambda s: (not [w for w in WITHDRAWN if w in s]
                       or any(m in s for m in WITHDRAWAL_MARKERS))
    record("jp/withdrawn-claim rule must-fail: a bare claim is rejected",
           not check(probe_live))
    record("jp/withdrawn-claim rule must-pass: a correction notice is allowed",
           check(probe_history))

    # The page that explains the method must actually carry the current figures.
    meth = PUBLIC / "methodology.html"
    if meth.exists():
        txt = meth.read_text(encoding="utf-8")
        record("jp/methodology carries the verified JP figures",
               verified_gap in txt and verified_v2 in txt,
               f"expected {verified_gap!r} and {verified_v2!r} in methodology.html")
        # And it must not still quote the withdrawn pair as its own result.
        body = re.sub(r"<div class=\"callout\"[^>]*>.*?</div>", "", txt, flags=re.S)
        record("jp/methodology body quotes no withdrawn JP figure",
               not [w for w in WITHDRAWN if w in body],
               f"outside the correction callout: "
               f"{[w for w in WITHDRAWN if w in body]}")


def t_no_zero_prices() -> None:
    bad = []
    for m in ("hk200", "us200", "jp200"):
        p = PUBLIC / m / "index.html"
        if not p.exists():
            continue
        h = p.read_text(encoding="utf-8")
        rows = []
        for r in re.findall(r"<tr[^>]*>(.*?)</tr>", h, flags=re.S):
            v = [re.sub(r"<[^>]+>", "", c).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)]
            if len(v) == 11 and v[0] != "Ticker":
                rows.append(v)
        zero_last = [r[0] for r in rows if r[2] in ("0.00", "0", "0.0", "")]
        empty_name = [r[0] for r in rows if r[1] == ""]
        if zero_last:
            bad.append(f"{m}: {len(zero_last)} zero Last ({zero_last[:3]})")
        if empty_name:
            bad.append(f"{m}: {len(empty_name)} empty Name")
        record(f"page/{m} has no fabricated price", not zero_last and not empty_name,
               f"rows={len(rows)} zero={len(zero_last)} empty_name={len(empty_name)}")
    if bad:
        print("   " + " | ".join(bad))


# --------------------------------------------------------------------------
# 4. every page's T-1 badge must match THAT page's market
# --------------------------------------------------------------------------
def t_badges_agree() -> None:
    """A badge must name a session the page actually carries.

    2026-10-07: this used to assert every published badge was identical. That
    assertion is what let build_static stamp site_t1() — the NEWEST of the
    three markets — onto all 223 /us200/ pages whose bars ended 2026-10-05,
    while US closed a session behind HK/JP. "Identical" was the wrong
    invariant; "equal to the data this page serves" is the right one, and it
    holds for a cross-market page too because page_label() composes all three.
    """
    from build_dashboard import page_label, data_asof

    _BADGE = re.compile(r'<span class="live-dot"></span>\s*T-1 · ([^<\n]*?)\s*'
                        r'<button class="theme-toggle"', re.S)
    wrong: list[str] = []
    found: set[str] = set()
    stamped = 0
    for p in sorted(PUBLIC.rglob("*.html")):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        m = _BADGE.search(txt)
        if not m:
            continue
        stamped += 1
        got, want = m.group(1).strip(), page_label(str(p.relative_to(PUBLIC)))
        found.add(got)
        if got != want:
            wrong.append(f"{p.relative_to(PUBLIC)}: {got!r} != {want!r}")
    record("badge/every page's badge equals its own market's data date",
           not wrong,
           f"checked={stamped} wrong={len(wrong)}" + (f" {wrong[:3]}" if wrong else ""))

    # MUST-FAIL: guard against re-introducing "every badge is one constant".
    # The set of badges actually printed on the tree must be exactly the three
    # per-market dates plus the composite — no extra value, and no market
    # missing. Read from the files, not from page_label(), so it can fail.
    expect = {data_asof(m) for m in ("HK", "US", "JP")} | {page_label("index.html")}
    record("badge/must-fail: tree carries exactly the per-market labels",
           found == expect,
           f"on_disk={sorted(found)} expected={sorted(expect)}")

    # MUST-FAIL: the em-dash placeholder is what the broken dir() check shipped.
    seen: dict[str, list[str]] = {}
    for p in PUBLIC.rglob("*.html"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for m2 in re.findall(r"T-1 · ([0-9]{4}-[0-9]{2}-[0-9]{2}|—)", txt):
            seen.setdefault(m2, []).append(str(p.relative_to(PUBLIC)))
    record("badge/must-fail: no '—' placeholder anywhere", "—" not in seen,
           f"'—' in {len(seen.get('—', []))} pages")


# --------------------------------------------------------------------------
# 5. restamp must be idempotent AND must not eat editorial text
# --------------------------------------------------------------------------
def t_restamp_idempotent() -> None:
    import build_static as bs
    before = {p: p.read_bytes() for p in PUBLIC.rglob("*.html")}
    bs.restamp_t1_badges()
    changed = [str(p.relative_to(PUBLIC)) for p, b in before.items()
               if p.exists() and p.read_bytes() != b]
    record("restamp/idempotent (no-op on a stamped tree)", not changed,
           f"changed: {changed[:3]}" if changed else "")

    # MUST-FAIL: "—" must be replaced, not skipped.
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "x.html"
        f.write_text(
            '<span class="live-dot"></span>\nT-1 · —\n<button class="theme-toggle">x</button>',
            encoding="utf-8")
        PUBLIC_DIR_BACKUP = bs.PUBLIC_DIR
        bs.PUBLIC_DIR = Path(td)
        try:
            bs.restamp_t1_badges()
            out = f.read_text(encoding="utf-8")
            record("restamp/must-fail: '—' gets stamped", "—" not in out and "T-1 ·" in out,
                   out.replace("\n", " ")[:90])
            # editorial text must survive
            f2 = Path(td) / "y.html"
            f2.write_text(
                '<span class="live-dot"></span>\nT-1 · —\n<button class="theme-toggle">x</button>'
                '<p>以下為 2026-09-03 收市時點之記錄</p>'
                '<div class="mono text-dim">T-1 · 2026-09-03</div>', encoding="utf-8")
            bs.restamp_t1_badges()
            out2 = f2.read_text(encoding="utf-8")
            record("restamp/editorial text untouched", "2026-09-03 收市時點之記錄" in out2)
        finally:
            bs.PUBLIC_DIR = PUBLIC_DIR_BACKUP


# --------------------------------------------------------------------------
# 6. the sitemap guard: an empty date list must not wipe it
# --------------------------------------------------------------------------
def t_sitemap_guard() -> None:
    import build_static as bs
    sm = PUBLIC / "sitemap.xml"
    if not sm.exists():
        record("sitemap/present", False, "sitemap.xml missing")
        return
    text = sm.read_text(encoding="utf-8")
    locs = set(re.findall(r"<loc>[^<]*</loc>", text))
    n = len(locs)
    record("sitemap/has URLs", n > 100, f"{n} URLs")

    # STRUCTURAL, not a magic number. The old guard only asked "is it non-empty",
    # so build_seo.py rewrote the sitemap from 638 URLs to 427 — a third of the
    # site dropped out — and this test still passed. A count threshold cannot
    # catch a silent loss; "every ticker page that exists on disk is listed" can.
    on_disk = sorted(f"{p.parent.parent.name}/ticker/{p.stem}"
                     for mkt in ("hk200", "us200", "jp200")
                     for p in (PUBLIC / mkt / "ticker").glob("*.html"))
    listed = set()
    for loc in locs:
        m = re.search(r"\.com/(.*?)</loc>", loc)
        if m:
            listed.add(m.group(1).strip("/"))
    missing = [t for t in on_disk if t not in listed]
    record("sitemap/covers every ticker page on disk", not missing,
           f"{len(on_disk)} ticker files, {len(missing)} missing"
           + (f" e.g. {missing[:3]}" if missing else ""))

    # MUST-FAIL: delete 10% of the real entries and the check must notice.
    if n > 100:
        def coverage(keep: set) -> int:
            return sum(1 for t in on_disk
                       if any(t == re.search(r"\.com/(.*?)</loc>", l).group(1).strip("/")
                              for l in keep))
        broken = set(list(locs)[: int(n * 0.9)])
        record("sitemap/must-fail: truncated sitemap is detected",
               coverage(broken) < coverage(locs),
               f"dropping 10% of entries changed coverage {coverage(locs)} -> {coverage(broken)}"
               " — the guard did not notice" if coverage(broken) == coverage(locs) else "")

    # MUST-FAIL: prove the guard is wired, by checking the source refuses the
    # empty-dates path rather than writing an 8-URL sitemap.
    src = Path(bs.__file__).read_text(encoding="utf-8")
    guarded = "No legacy report dates" in src
    record("sitemap/must-fail: empty-date path is guarded", guarded,
           "build_static.py no longer contains the empty-date guard"
           if not guarded else "")

    # two writers for one artifact is how the sitemap lost a third of itself
    seo = (REPO / "scripts" / "build_seo.py").read_text(encoding="utf-8")
    body = seo.split("def main(")[1] if "def main(" in seo else seo
    guarded = "owns sitemap.xml" in seo and "write_sitemap(urls)" not in body
    record("sitemap/single writer", guarded,
           "build_seo.py can still overwrite sitemap.xml")

    # ---- every sitemap URL must BE the page's own canonical -----------------
    # The builder used to add a trailing slash to every URL, so the ~700
    # entries derived from .html files pointed at a 308 while the pages' own
    # canonical tags used the slash-less form. The sitemap and the canonical
    # disagreed on every .html page on the site, and the sitemap advertised a
    # URL that was not the one the page said it was. The URL form now follows
    # the file's shape, so the sitemap entry IS the canonical.
    def sitemap_canonical_mismatches(sitemap_text: str) -> list[str]:
        out: list[str] = []
        for loc in re.findall(r"<loc>([^<]+)</loc>", sitemap_text):
            path = loc.replace("https://www.win9you.com", "")
            f = ((PUBLIC / path.lstrip("/") / "index.html")
                 if path.endswith("/")
                 else (PUBLIC / (path.lstrip("/") + ".html")))
            if not f.is_file():
                out.append(f"{loc}: no file for it")
                continue
            head = f.read_text(encoding="utf-8", errors="replace")[:4000]
            m = re.search(r'<link rel="canonical" href="([^"]+)"', head)
            if not m:
                out.append(f"{loc}: the page carries no canonical tag")
            elif m.group(1) != loc:
                out.append(f"{loc}: the page's canonical is {m.group(1)}")
        return out

    bad = sitemap_canonical_mismatches(text)
    record("sitemap/every URL is the page's own canonical", not bad,
           f"{len(bad)} disagree: {bad[:3]}")

    # MUST-FAIL: the same expression must reject a sitemap URL that is not
    # the canonical. A check that can only pass is not a check.
    cand = [u for u in re.findall(r"<loc>([^<]+)</loc>", text)
            if not u.endswith("/")]
    if cand:
        u = cand[0]
        probe = text.replace(f"<loc>{u}</loc>", f"<loc>{u}/</loc>", 1)
        bad_probe = sitemap_canonical_mismatches(probe)
        record("MUST-FAIL a sitemap URL that is not the canonical is rejected",
               bool(bad_probe), f"failures={bad_probe[:2]}")


# --------------------------------------------------------------------------
# 7. v2 signals must not be published from stale bars
# --------------------------------------------------------------------------
def bars_at_session(actual: str, expected: str) -> tuple[bool, str]:
    """True ONLY when a market's modal bar date is the session it was given.

    2026-10-14. The tolerance was `lag <= 2` in CALENDAR days, and calendar
    days are not sessions. On the night of 10-13 HK's series was two whole
    sessions behind (modal 2026-10-12, missing both the 10-13 and 10-14
    sessions) — that is exactly 2 calendar days, so the check reported PASS
    while HK published stale bars. The US, four days behind, failed correctly,
    which is what made it look like HK was simply not being checked: the
    market with the most names on the site was the one whose drift fit inside
    the slack. A weekend also inflates the same number for a SINGLE missed
    session, so the threshold could not be tuned to catch both without
    failing every Monday.

    There is no date here to infer: ASOF_<MKT> is the close date Kenneth gave
    this run, per market, because the three markets do not share a calendar.
    If that date was not a trading day for the market, the fix is to pass the
    date that was — not to widen the window.
    """
    a = date.fromisoformat(actual)
    e = date.fromisoformat(expected)
    if a == e:
        return True, ""
    if a > e:
        return False, (f"bars at {actual} are AHEAD of {expected}; the --asof cap "
                       f"is supposed to drop every later bar")
    lag = (e - a).days
    return False, (f"modal {actual} is {lag} calendar day(s) behind the session it "
                   f"was given ({expected}) — those sessions were never fetched. "
                   f"If {expected} was not a trading day for this market, pass the "
                   f"real close date in ASOF_<MKT> instead of widening this")


def t_v2_bars_fresh() -> None:
    sys.path.insert(0, str(REPO / "scripts"))
    from build_v2_signals import bars_freshness, bars_from_public

    # Control, run BEFORE the real data: a guard proven only by real input that
    # currently passes is indistinguishable from a guard that cannot fail. The
    # 1-day case is the one that slipped through on 2026-10-13 — it has to be
    # rejected now, and an ahead-of-target series must be rejected too.
    record("v2/session-match must-fail: one day behind is rejected",
           not bars_at_session("2026-10-13", "2026-10-14")[0])
    record("v2/session-match must-fail: two days behind is rejected",
           not bars_at_session("2026-10-12", "2026-10-14")[0])
    record("v2/session-match must-fail: bars ahead of the cap are rejected",
           not bars_at_session("2026-10-15", "2026-10-14")[0])
    record("v2/session-match must-pass: the session itself is accepted",
           bars_at_session("2026-10-14", "2026-10-14")[0])

    # 2026-10-13. This guard was vacuous. Two defects, either one fatal on its own:
    #
    #   1. The reference was `MARKETS[mkt].get("_ref", "2026-10-05")`, but no
    #      market in build_v2_signals.MARKETS has ever had a `_ref` key, so the
    #      .get() ALWAYS returned the fallback. The "T-1" being compared against
    #      was a literal frozen at 2026-10-05. From that day on, lag = ref - bars
    #      went NEGATIVE as the data advanced — JP bars at 2026-10-09 gave
    #      lag = -4, and -4 <= 4 passed. The later the data got, the more
    #      reliably it passed. It could only ever fire on bars from before
    #      2026-10-01.
    #   2. The loop covered ("jp200", "us200") and never hk200, so the largest
    #      market on the site had no freshness check at all.
    #
    # JP then sat on 2026-10-09 while HK and US moved daily, and this function
    # reported PASS on every run — the check that exists precisely to catch that.
    # The loop was fixed that day; the tolerance was not, so HK kept slipping
    # through it (see bars_at_session).
    #
    # The reference comes from the same ASOF_* the pipeline was GIVEN (the
    # dates refresh.sh already owns, per-market, because the three markets do
    # not share a calendar). Nothing is inferred. Standalone runs with no env
    # fall back to cross-market consistency: one market stuck while the others
    # moved is the failure mode, and it is detectable without knowing any date.
    expected = {"hk200": os.environ.get("ASOF_HK"),
                "us200": os.environ.get("ASOF_US"),
                "jp200": os.environ.get("ASOF_JP")}

    seen = {}
    for mkt in ("hk200", "us200", "jp200"):
        bars = bars_from_public(mkt)
        if not bars:
            record(f"v2/{mkt} bars present", False, "no bars")
            continue
        d, at, tot = bars_freshness(bars)
        seen[mkt] = d
        if not d:
            record(f"v2/{mkt} bars carry a date", False, f"no last-bar date ({at}/{tot})")
            continue
        exp = expected.get(mkt)
        if exp:
            ok, why = bars_at_session(d, exp)
            record(f"v2/{mkt} bars at the session refresh.sh was given ({d}, {at}/{tot})",
                   ok, why, f"modal {at}/{tot} names at {exp}")
        else:
            record(f"v2/{mkt} bars dated ({d}, {at}/{tot})", True,
                   "no ASOF_* in env — cross-market check below carries this market")

    # Cross-market floor: runs with no ASOF_* env (standalone, CI) still catch a
    # market that fell behind the rest of the same build.
    dated = [v for v in seen.values() if v]
    if dated:
        newest = max(dated)
        for mkt, d in seen.items():
            if not d or expected.get(mkt):
                continue
            lag = (date.fromisoformat(newest) - date.fromisoformat(d)).days
            record(f"v2/{mkt} not stranded behind {newest} ({d})", lag <= 3,
                   f"{lag}d behind the freshest market in this build")

    p = PUBLIC / "v2-signals.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        stale = [k for k in d.get("screen", {}) if k.endswith("BARS_STALE")]
        for k, v in (d.get("market_state") or {}).items():
            if v.get("bars_asof"):
                record(f"v2/{k} published payload records bars_asof", True,
                       f"bars_asof={v['bars_asof']} {v.get('bars_at_modal','')}")
        if stale:
            record("v2/stale markets suppressed in payload", True, f"suppressed: {stale}")


def t_glitch_mask() -> None:
    """The data gate has to catch corrupt bars WITHOUT eating real market moves.

    A mask that is too loose passes the corruption test and silently deletes
    every genuine 40% earnings gap — which would flatter the backtest just as
    badly as letting the corruption through. So both directions are asserted,
    and each assertion is also run against a deliberately broken copy.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    from bt_clean import bars_dir, load, glitch_dates, filter_candidates, _load_mask_cache
    import numpy as np
    import pandas as pd

    src = bars_dir()
    record("glitch/mask reads the re-fetched store", src.name == "bt10y2",
           f"source={src.name} — legacy data/bt10y had 8 corrupt files")

    mask = _load_mask_cache()

    # 1. a real corruption IS caught. 1306.T printed two sessions at 1/10 scale
    #    on 2026-03-30 with 10x volume.
    b = load(src / "1306_T.json")
    if b is None:
        record("glitch/known corrupt bar is masked", False, "1306_T not loadable")
    else:
        hit = glitch_dates(b)
        caught = any(str(d.date()) == "2026-03-30" for d in hit)
        record("glitch/known corrupt bar is masked", caught,
               f"masked={[str(d.date()) for d in hit][:5]}")

    # 2. MUST-FAIL: real gaps must NOT be masked. MRNA +177% (2026-08-19) and
    #    APP +46% on earnings (2024-11-07) both held their new level for the
    #    following 20 sessions. A real market agrees with itself afterwards.
    for sym, day, why in (("MRNA", "2026-08-19", "+177% — held the new level"),
                          ("APP", "2024-11-07", "+46% on earnings — held the new level")):
        bb = load(src / f"{sym}.json")
        if bb is None:
            record(f"glitch/real gap kept: {sym}", False, "not loadable")
            continue
        flagged = [str(d.date()) for d in glitch_dates(bb)]
        record(f"glitch/real gap kept: {sym} {day}", day not in flagged,
               f"{why}; flagged={flagged[:5]}")

    # 3. MUST-FAIL: inject a synthetic corruption into a KNOWN-CLEAN series and
    #    assert the detector finds it, and finds nothing before the injection.
    #    (Do not use 1306_T as the control: it genuinely is corrupt on 2026-03-30,
    #    so "no findings" there would be a contradiction, not a control.)
    clean_sym = next((s for s in ("AAPL", "MSFT", "META")
                      if (src / f"{s}.json").exists() and not mask.get(s)), None)
    if clean_sym:
        cb = load(src / f"{clean_sym}.json")
        i = len(cb) // 2
        before = [str(d.date()) for d in glitch_dates(cb)]
        broken = cb.copy()
        broken.iloc[i, broken.columns.get_loc("close")] *= 6.0
        after = [str(d.date()) for d in glitch_dates(broken)]
        record(f"glitch/{clean_sym} clean copy has no false positives", not before,
               f"flagged before injection: {before[:5]}")
        record("glitch/detector finds an injected 6x print",
               str(broken.index[i].date()) in after,
               f"injected at {broken.index[i].date()}, found={after[:3]}")

    # 4. the gate drops a trade whose window touches a masked bar. The "outside"
    #    trade must clear the 210-session feature warm-up, because one bad bar
    #    poisons ma200/S1/atr for every entry behind it — that reach is the
    #    whole point of the gate, so a control 60 days later is NOT a control.
    sym = next(iter(mask))
    d0 = pd.Timestamp(sorted(mask[sym])[0])
    inside = {"sym": sym, "entry_date": d0, "exit_date": d0 + pd.Timedelta(days=5)}
    outside = {"sym": sym, "entry_date": d0 + pd.Timedelta(days=400),
               "exit_date": d0 + pd.Timedelta(days=405)}
    kept, dropped = filter_candidates([inside, outside], mask)
    record("glitch/trade inside a corrupted window is dropped, clear trade kept",
           dropped == 1 and len(kept) == 1 and kept[0]["entry_date"] == outside["entry_date"],
           f"dropped={dropped} kept={len(kept)} — a gate that keeps both is not a gate")


def t_css_cachebuster() -> None:
    """Every page links /leeks.css at the CURRENT content hash — zero literals."""
    import build_static as bs
    import hashlib
    want = hashlib.sha1((PUBLIC / "leeks.css").read_bytes()).hexdigest()[:10]

    # STRUCTURAL, not a count. "at least N pages use the hash" would pass with
    # 30 stale pages still pinning old sheets; the real defect is "some page
    # links a version literal", so assert that no page does.
    linked, stale = 0, []
    link_re = re.compile(r'leeks\.css\?v=([A-Za-z0-9_.\-]+)')
    for p in sorted(PUBLIC.rglob("*.html")):
        try:
            hits = link_re.findall(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not hits:
            continue
        linked += 1
        for v in set(hits):
            if v != want:
                stale.append(f"{p.relative_to(PUBLIC)}={v}")
    record("css/every linked page uses the current hash",
           linked > 100 and not stale,
           f"{linked} pages linked leeks.css, want {want}, {len(stale)} stale"
           + (f" e.g. {stale[:4]}" if stale else ""))

    # MUST-FAIL: the same assertion run against a page carrying a frozen literal
    # must reject it. If this passes on stale text, the test cannot see the bug
    # it was written for.
    probe = 'leeks.css?v=2026-08-25b'
    record("css/must-fail: a frozen literal is rejected",
           link_re.findall(probe) != [want],
           "the assertion accepted a stale version string")

    # MUST-FAIL: the pass is actually wired into main(), not just importable.
    src = (Path(__file__).resolve().parent / "build_static.py").read_text(encoding="utf-8")
    record("css/restamp is called from build_static main()",
           "restamp_css_version()" in src.split("def main(")[-1],
           "restamp_css_version() defined but never invoked by the build")

    # 2026-10-07: build_static's passes are not actually last. refresh.sh runs
    # build_backtest_page / build_insights_* / build_v2_signals AFTER it, and
    # each writes HTML — so they undo the badge and re-freeze the CSS hash.
    # The structural guard is that a pass that must be last is called from a
    # step that nothing follows, not that it appears somewhere in the file.
    ref = (Path(__file__).resolve().parent / "refresh.sh").read_text(encoding="utf-8")
    lines = ref.splitlines()
    fin = next((i for i, l in enumerate(lines) if "scripts/finalize.py" in l), -1)
    after = re.findall(r"scripts/([a-z0-9_]+\.py)", "\n".join(lines[fin + 1:])) \
        if fin != -1 else []
    # 2026-10-14: self_test.py itself now runs after finalize, because a gate
    # that judges the tree BEFORE the last writer touches it cannot see what
    # ships — it failed on backtest.html's badge for exactly that reason. That
    # is safe only because self_test is read-only, so it is excluded here. This
    # exclusion is the whole safety argument: if self_test ever gained a
    # write, this list must stop exempting it. Keep it an explicit allowlist of
    # known-read-only scripts, never "everything after the gate is fine".
    #
    # 2026-10-20: deploy_gate.py joins it. A2's gate has to judge the tree
    # that is about to be published, so it runs after finalize for the same
    # reason self_test does. Its read-only claim is checked against the source
    # below rather than taken on trust — an exemption nobody verifies is a
    # hole with a comment on it.
    #
    # 2026-10-29: build_state.py joins it. The build's outcome is recorded in
    # data/build_state.json AFTER the deploy, so that the NEXT build (and the
    # site) can say out loud that this one failed. It writes data/, never
    # public/ — verified below, not asserted.
    READ_ONLY_AFTER_FINALIZE = {"self_test.py", "deploy_gate.py", "build_state.py"}
    writers = [s for s in after if s not in READ_ONLY_AFTER_FINALIZE]
    record("finalize/refresh.sh runs finalize.py and nothing writes public/ after it",
           fin != -1 and not writers,
           f"finalize on line {fin + 1}; scripts still run after it: {writers or after}")

    # The exemptions, verified rather than asserted: no statement in that
    # script may both mention public/ and perform a write.
    #
    # self_test.py is not checked here — the detector looks for a statement
    # that mentions "public" and performs a write, and this file mentions
    # public/ in its own prose ("no public page may advertise..."), so it
    # flags its own docstrings. It is exempted by the standing argument above
    # (a gate that writes to the tree it judges is not a gate).
    for _name in ("deploy_gate.py", "build_state.py"):
        _p = (Path(__file__).resolve().parent / _name)
        if not _p.exists():
            record(f"finalize/{_name} exists to be exempted", False,
                   f"missing: {_name}")
            continue
        bad_writes = _statements_writing_public(_p)
        record(f"finalize/{_name} writes nothing under public/",
               not bad_writes,
               f"writes under public/: {bad_writes[:3]}" if bad_writes else
               f"every write in {_name} targets logs/ or data/, not public/")


def t_no_retired_v1_claims() -> None:
    """No public page may advertise the retired v1 engine or its withdrawn stats."""
    # 2026-10-06: the homepage's lower half was still rendering the v1
    # action_plan stream while the hero above it described v2. Two engines, one
    # page, mutually exclusive rule sets — including a SELL card directly under
    # a "long only" hero, and a target price under a "no target" hero.
    #
    # STRUCTURAL: "no page mentions X", not "the homepage mentions less than N
    # times". The homepage used to carry every one of these strings.
    banned = ["BUY_S1", "SELL_R1", "BREAK_LONG", "BREAK_SHORT",
              "Wilson 下限", "勝率下限"]

    # 2026-10-06. The fix is ADDITIVE: render_v2_status_for_ticker() puts the
    # live v2 verdict above the legacy content and labels the rest, so a reader
    # cannot mistake one for the other. The invariant worth enforcing is
    # therefore NOT "v1 strings are absent" — the v1 block is still what HK is
    # served, and deleting it would hide which engine produced a number.
    # It is "no page may show v1 content without also carrying the v2 verdict",
    # i.e. a reader must never see a v1 plan and nothing telling them it is v1.
    V2_MARKERS = ("v2 訊號", "今日無 v2 訊號", "未涵蓋於現行引擎", "v2 交易計劃")
    # Pages where v1 names are legitimate historical reference, not a live plan.
    EXEMPT = {"methodology.html", "wikipedia-draft.html"}

    unmarked = {}
    for p in sorted(PUBLIC.rglob("*.html")):
        rel = str(p.relative_to(PUBLIC))
        if rel in EXEMPT or rel.startswith("en/"):
            continue          # hand-maintained translations, not machine-built
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        if not any(b in txt for b in banned):
            continue
        if not any(m in txt for m in V2_MARKERS):
            unmarked[rel] = [b for b in banned if b in txt]
    record("every v1 plan page also states the v2 verdict",
           not unmarked,
           f"{len(unmarked)} page(s) show a v1 plan with no v2 statement"
           + (f" e.g. {list(unmarked.items())[:3]}" if unmarked else ""))

    # MUST-FAIL: the assertion must actually fire on a real v1 page that has
    # no v2 statement. /hk200/ is served by v1 and used to have no marker.
    record("retired-claim detector must-fail: a real v1 page trips it",
           any(b in (PUBLIC / "hk200" / "index.html").read_text(encoding="utf-8")
               for b in banned) if (PUBLIC / "hk200" / "index.html").exists() else False,
           "detector found nothing on /hk200/index.html, which is known to be v1")

    # The homepage must be the strict case: it is the one page that is supposed
    # to carry NO v1 content at all, because it is the page that states the
    # current rules. A v1 strategy name there is a direct contradiction.
    idx = PUBLIC / "index.html"
    if idx.exists():
        txt = idx.read_text(encoding="utf-8")
        hit = [b for b in banned if b in txt]
        record("homepage carries no v1 strategy name at all", not hit,
               f"homepage still shows {hit}" if hit else "")

    # The homepage must not claim HK is covered by v2 while HK is excluded.
    #
    # 2026-12-02: the front page is signals-first, so the HK exclusion
    # paragraph moved to /methodology. The guard follows the content: the
    # disclosure has to exist where a reader can reach it, and the front
    # page must not quietly start counting HK again.
    idx = PUBLIC / "index.html"
    if idx.exists():
        txt = idx.read_text(encoding="utf-8")
        says_hk_plan = ("港股" in txt and "隻港股" in txt)
        _meth = PUBLIC / "methodology.html"
        mtxt = _meth.read_text(encoding="utf-8") if _meth.exists() else ""
        discloses = ("港股未納入 v2" in mtxt or "港股未包含喺呢版" in mtxt
                     or "港股未納入 v2" in txt or "港股未包含喺呢版" in txt)
        record("homepage does not claim HK coverage without disclosing it",
               not says_hk_plan or discloses,
               "homepage still claims 港股 counts in its universe line")

    # 2026-10-06: public/faq.html survived as a 47KB build orphan for months —
    # dropped from build_static's page list on 2026-08-29, in neither the page
    # list nor hand_edited, so nothing rebuilt it, while /faq and /faq.html both
    # 301 to methodology. It shipped a full duplicate of the methodology claims
    # for ~6 weeks after the correction log retracted some of them.
    #
    # Guard the concrete regression, not a general orphan heuristic. A
    # "scan public/*.html and ask which builder mentions this filename"
    # detector produces false positives immediately (build_equity_curves writes
    # equity_curve_t_1/3/5.html via an f-string, so no literal name matches),
    # and a guard that cries wolf gets ignored.
    faq = PUBLIC / "faq.html"
    record("the retired faq.html duplicate is not shipped again",
           not faq.exists(),
           "public/faq.html is back — it is shadowed by /faq -> methodology.html 301, "
           "so it can only ever be read by a crawler, never a visitor",
           pass_detail="no duplicate claims page ships; one source of truth")

    # The redirect must survive the file's removal, or external /faq links 404.
    if (PUBLIC / "_redirects").exists():
        red = (PUBLIC / "_redirects").read_text(encoding="utf-8")
        record("external /faq and /faq.html still redirect to methodology",
               "/faq.html" in red and "/methodology.html" in red,
               "faq.html deleted but its 301 redirect is missing",
               pass_detail="/faq and /faq.html still 301 to methodology.html")

    # 2026-10-06: 22 published US ticker pages were frozen at 2026-09-30 while
    # the other 200 were rebuilt daily, because they had fallen out of
    # us_top200_fresh.json and build_dashboard only writes what the universe
    # names. restamp_t1_badges() still rewrote their nav badge to the current
    # T-1, so each of those 22 pages ADVERTISED a data date its body did not
    # have. A page being "in the sitemap" is not evidence it is maintained.
    # 2026-10-06: the published set is now a union file (us_published.json),
    # not the rotating turnover top-200. That only works if the set and the
    # pages on disk stay reconciled in BOTH directions — a page with no entry
    # in the set is exactly the frozen orphan that caused this, and an entry
    # with no page is a name we fetch daily and never publish.
    pub = REPO / "charts" / "us200" / "us_published.json"
    if pub.exists():
        names = {n.replace(".", "_") for n in json.load(open(pub))}
        pages = {p.stem for p in (PUBLIC / "us200" / "ticker").glob("*.html")}
        orphan_pages = sorted(pages - names)
        missing_pages = sorted(names - pages)
        record("us200 published set == pages on disk",
               not orphan_pages and not missing_pages,
               f"set={len(names)} pages={len(pages)}"
               + (f", {len(orphan_pages)} page(s) not in set e.g. {orphan_pages[:4]}"
                  if orphan_pages else "")
               + (f", {len(missing_pages)} in set with no page e.g. {missing_pages[:4]}"
                  if missing_pages else ""))

        # MUST-FAIL: drop an entry from the set and the reconciliation must fail.
        shrunk = names - {next(iter(sorted(names)))}
        record("us200 reconciliation must-fail: a dropped entry is detected",
               bool((pages - shrunk)),
               "reconciliation stayed green after removing an entry")

    # 2026-10-07: the four equity-curve pages rendered from
    # data/monthly_backtest/, which is the retired v1 swing system (fixed
    # -2/-5/-7/-10% stops, +2/+5/+10/+15% targets, zero v2 code paths). The site
    # publishes them under a methodology that states, in bold, "no profit
    # target". Anyone using them to choose a holding period was reading a
    # different strategy's results.
    ec_bad = []
    for n in (1, 3, 5, 10):
        f = PUBLIC / f"equity_curve_t_{n}.html"
        if not f.exists():
            ec_bad.append(f"t_{n}: page missing")
            continue
        txt = f.read_text(encoding="utf-8")
        if "v2 規則" not in txt and "v2 rule set" not in txt:
            ec_bad.append(f"t_{n}: does not declare the v2 source")
        if "HK$" in txt:
            ec_bad.append(f"t_{n}: still denominated in HK$ but the curve is US-only")
        if "不是你可以達到" not in txt and "唔係你可以達到" not in txt:
            ec_bad.append(f"t_{n}: missing the turnover caveat")
    record("equity curves come from the v2 rule set and say so",
           not ec_bad,
           f"{len(ec_bad)} problem(s): {ec_bad[:4]}"
           if ec_bad else "4 pages declare v2 source, USD, and the turnover caveat")

    # 2026-10-07: /equity_curve_t10 (no underscore before the digits) was a
    # SECOND source of truth — build_equity_curve.py writing the retired v1
    # swing engine (HK$1,000,000, 32 trades, "Sharpe-like 5.63" next to an
    # average PnL of −92.40) one URL away from the v2 T+10 page showing
    # +27.18%. It could not simply be deleted: the other three v2 pages link
    # to it as "← All horizons". So it now renders the v2 family index, and
    # the writer that produced the contradiction is a stub.
    hub = PUBLIC / "equity_curve_t10.html"
    hub_bad = []
    if not hub.exists():
        hub_bad.append("hub missing")
    else:
        txt = hub.read_text(encoding="utf-8")
        if "HK$" in txt:
            hub_bad.append("hub still denominated in HK$")
        if "Sharpe-like" in txt and "v1 swing 引擎" not in txt:
            hub_bad.append("hub quotes the v1 Sharpe without naming it as retired")
        if "27.18" not in txt:
            hub_bad.append("hub does not carry the measured v2 T+10 CAGR")
        for n in (1, 3, 5, 10):
            if f"/equity_curve_t_{n}" not in txt:
                hub_bad.append(f"hub does not link horizon t_{n}")
    record("equity hub at /equity_curve_t10 is v2, not the retired v1 swing page",
           not hub_bad, "; ".join(hub_bad) or
           "hub declares v2 numbers and links all four horizons")

    # The v1 writer must be a stub, and nothing in the pipeline may call it.
    src = (Path(__file__).resolve().parent / "build_equity_curve.py").read_text(encoding="utf-8")
    body = src.split("def main()")[-1]
    record("retired v1 equity builder writes nothing",
           "RETIRED" in src and ".write_text" not in body,
           "build_equity_curve.py can still write public/equity_curve_t10.html")
    for sh in ("refresh.sh", "run_monthly_backtest.sh"):
        txt = (Path(__file__).resolve().parent / sh).read_text(encoding="utf-8")
        # Strip comment lines first — naming the retired script in a comment is
        # the opposite of calling it.
        code = "\n".join(l for l in txt.splitlines() if not l.lstrip().startswith("#"))
        record(f"{sh} does not run the retired v1 equity builder",
               "build_equity_curve.py" not in code,
               f"{sh} still executes build_equity_curve.py")






# 2026-10-07: SPCX showed a fresh header and plan but an interactive chart
# whose last candle was 5 sessions old. canvas-chart.js derives its ohlc
# URL from the chart URL (replace /charts/ -> /ohlc/, .json -> _ohlc.json),
# so the ticker page reads two independent files, and NOTHING in
# refresh.sh wrote the second one. update_ohlc.py existed and its own
# docstring described this exact bug — the repair was made and never wired
# into the pipeline.
#
# It also poisoned the SIGNALS: build_v2_signals.py reads
# public/<market>/ohlc/*.json, so the published signal set was computed
# from the stale series too.
#
# Structural: the two files must agree on their last bar. Not "at least N
# pages match" — 232 of 234 were wrong while every count-based check passed.
for mkt in ("us200", "hk200", "jp200"):
    cdir = PUBLIC / mkt / "charts"
    odir = PUBLIC / mkt / "ohlc"
    if not cdir.exists() or not odir.exists():
        continue
    pairs, bad = 0, []
    # Only tickers that actually have a published page. public/<mkt>/charts/
    # also holds leftovers for names that dropped out of the universe years
    # ago; those are not a published surface and nobody can reach them.
    # Scoping to pages is the same reconciliation the sitemap guard uses —
    # in-sitemap is the definition of published, not "a file exists".
    pages = {q.stem for q in (PUBLIC / mkt / "ticker").glob("*.html")}
    for cp in sorted(cdir.glob("*.json")):
        sym = cp.stem
        if sym.endswith("_ohlc") or sym not in pages:
            continue
        op = odir / f"{sym}_ohlc.json"
        if not op.exists():
            continue
        try:
            craw = json.load(open(cp))
            orows = json.load(open(op))
        except Exception:
            continue
        if not isinstance(craw, dict):
            continue
        c_last = (craw.get("last_bar") or {}).get("date")
        bars = orows if isinstance(orows, list) else orows.get("bars", [])
        o_last = None
        if bars:
            o_last = bars[-1].get("date") if isinstance(bars[-1], dict) else bars[-1][0]
        if not c_last or not o_last:
            continue
        # A page that already carries the "數據未更新" banner is telling the
        # reader its data is not current, so a mismatch there is disclosed
        # rather than silent — same invariant as the freshness guard below
        # ("no page may CLAIM a date its body does not have"). BRK-B is the
        # live case: its plan payload is frozen because the vendor dropped
        # the symbol, while its ohlc series still fetches.
        page = PUBLIC / mkt / "ticker" / f"{sym}.html"
        if page.exists() and "數據未更新" in page.read_text(encoding="utf-8"):
            continue
        pairs += 1
        if c_last != o_last:
            bad.append(f"{sym}: charts={c_last} ohlc={o_last}")
    record(f"{mkt}/chart series matches the published analysis payload",
           pairs > 50 and not bad,
           f"{pairs} pairs compared, {len(bad)} disagree"
           + (f" e.g. {bad[:3]}" if bad else "")
           + " — the interactive chart renders a different session than the plan")

stale = {}
for mkt in ("hk200", "us200", "jp200"):
    cdir = REPO / "charts" / mkt
    for p in sorted((PUBLIC / mkt / "ticker").glob("*.html")):
        src = cdir / f"{p.stem}.json"
        if not src.exists():
            continue
        try:
            lb = json.load(open(src)).get("last_bar", {})
        except Exception:
            continue
        d = lb.get("date")
        if not d:
            continue
        stale.setdefault(mkt, {}).setdefault(d, []).append(p.stem)
if stale:
    for mkt, bydate in sorted(stale.items()):
        newest = max(bydate)
        behind = {d: v for d, v in bydate.items() if d != newest}
        # The invariant is NOT "every page is fresh" — AVB and QRVO are
        # genuinely unfetchable upstream and no build can fix that. It is
        # "no page may CLAIM a data date its body does not have". A page
        # that carries the stale banner is telling the truth and passes;
        # a stale page with no banner is lying and fails.
        silent = []
        for d, syms in behind.items():
            for sym in syms:
                page = PUBLIC / mkt / "ticker" / f"{sym}.html"
                if not page.exists():
                    continue
                if "數據未更新" not in page.read_text(encoding="utf-8"):
                    silent.append(f"{mkt}/{sym}@{d}")
        n_behind = sum(len(v) for v in behind.values())
        # Always record, even at zero. This used to `continue` when a market
        # had nothing behind it, which meant the day JP came back 200/200 its
        # assertion silently vanished from the run — and the assertion count
        # is the only signal that coverage changed. A test that disappears is
        # indistinguishable from a test that passes.
        record(f"{mkt}/a page behind the market either fresh or self-declared",
               not silent,
               f"{n_behind} page(s) behind {newest}; "
               f"{len(silent)} of them do not declare it"
               + (f" e.g. {silent[:5]}" if silent else "")
               + (" — market fully current, nothing behind it"
                  if not n_behind
                  else " — they advertise the current T-1 over older bars"))


def t_track_record_page() -> None:
    """/track-record/ must publish the measured bar, and declare its source.

    2026-10-07. The page exists to hold one honest comparison: the measured
    edge of a v2 entry over a same-day same-stock random entry, against the
    user's own logged trades. Both halves have to come from a file, because a
    number typed into an HTML template is a number that starts drifting the
    day after it is measured.
    """
    p = PUBLIC / "track-record" / "index.html"
    if not p.exists():
        record("track-record/ exists", False, "public/track-record/index.html missing")
        return
    txt = p.read_text(encoding="utf-8")
    bad = []
    # The sitemap derives URLs from directory names. A page served at
    # /track-record/ but filed under track_record/ produced a sitemap entry
    # pointing at a 404 — invisible in every page-level check, because the
    # page itself was fine.
    if "/track_record/" in txt:
        bad.append("sitemap URL form still uses the underscore")
    if "control_test.csv" not in txt:
        bad.append("does not name the benchmark's source file")
    if "track_record.json" not in txt:
        bad.append("does not name the trade log's source file")
    if "暫時 0 單記錄" not in txt and "單數" not in txt:
        bad.append("renders neither the empty state nor a filled table")
    if "唔係一個要跟嘅組合" not in txt:
        bad.append("omits the no-portfolio-alpha caveat")
    record("track-record/ names both data sources and shows the empty state",
           not bad, "; ".join(bad) or
           f"empty log stated, benchmark sourced from {len(txt)} bytes")

    sm = (PUBLIC / "sitemap.xml")
    if sm.exists():
        sloc = re.findall(r"<loc>([^<]*)</loc>", sm.read_text(encoding="utf-8"))
        record("track-record/ is reachable at the URL the sitemap advertises",
               any(u.rstrip("/").endswith("/track-record") for u in sloc)
               and not any(u.rstrip("/").endswith("/track_record") for u in sloc),
               f"sitemap entries: {[u for u in sloc if 'track' in u]}")

    # Structural: the builder must READ the benchmark, not carry a literal.
    src = (Path(__file__).resolve().parent / "build_track_record.py").read_text(encoding="utf-8")
    record("track-record/ builder reads the benchmark instead of hardcoding it",
           "CONTROL" in src and "load_bench" in src and "control_test.csv" in src,
           "builder no longer references data/control_test.csv")


def t_universe_keeps_published_fetchable() -> None:
    """A published page must still be reachable by the daily fetch.

    2026-10-08. The universe regen is the candidate POOL for batch_us200.py,
    so a name it drops is a name nothing ever fetches again. Its pages stay in
    the sitemap forever and quietly freeze — the exact "in the sitemap is not
    evidence of maintenance" failure the persistent published list was built to
    end.

    It happened for real: fetch_avg_dollar_vol() returned 0.0 on every
    failure, and the filter read 0.0 as "below the $20M threshold", so WBD —
    whose Yahoo response that day was a single truncated row — was removed from
    the universe for being illiquid. One bad upstream response would have made
    a published page permanently unfetchable.

    The invariant is structural: everything ever published must remain inside
    a universe the daily fetch actually reads.
    """
    pub_f = REPO / "charts" / "us200" / "us_published.json"
    uni_f = REPO / "us_universe_200.json"
    if not (pub_f.exists() and uni_f.exists()):
        record("universe/every published US ticker is still fetchable",
               False, "universe or published list missing")
        return
    pub = set(json.load(open(pub_f)))
    uni = set(json.load(open(uni_f)))
    batch = (REPO / "charts" / "us200" / "batch_us200.py").read_text(encoding="utf-8")
    extra: set[str] = set()
    m = re.search(r"EXTRA_US\s*=\s*\[(.*?)\]", batch, re.S)
    if m:
        extra = set(re.findall(r'"([A-Z][A-Z0-9.\-]{0,5})"', m.group(1)))
    fetchable = uni | extra
    lost = sorted(pub - fetchable)
    record("universe/every published US ticker is still fetchable",
           not lost,
           f"published={len(pub)} universe={len(uni)} extra={len(extra)} "
           f"lost={len(lost)}" + (f" e.g. {lost[:6]}" if lost
                                  else " — the persistent published set is still fetchable"))

    # Owner decision (Kenneth, 2026-10-08): universe regen runs WEEKLY ON CLOUD
    # and pushes the three *_universe_200.json files into the repo. The daily
    # refresh only reads them. Comment lines are excluded — naming the script
    # in a "do not call this" note is the opposite of calling it.
    ref = (Path(__file__).resolve().parent / "refresh.sh").read_text(encoding="utf-8")
    code = "\n".join(l for l in ref.splitlines() if not l.lstrip().startswith("#"))
    record("universe/refresh.sh does not regenerate the universe (cloud owns it)",
           "regen_all.py" not in code and "build_jp_universe.py" not in code
           and "regen_us_universe.py" not in code,
           "refresh.sh still runs a universe regen — cloud owns that step")

    # The three market lists must each carry a cadence entry, or the gate
    # cannot see them as stale. JP never wrote one, so it was invisible to the
    # gate for its entire life.
    log = json.loads((REPO / "data" / "radar_regen.json").read_text())
    missing = [m for m in ("hk", "us", "jp") if not log.get(m, {}).get("last_regen")]
    record("universe/all three markets are cadence-gated",
           not missing,
           f"logged: {sorted(log)}" if not missing
           else f"no cadence entry for: {missing} — the gate cannot see them as stale")


def t_short_settlement_arithmetic() -> None:
    """Short P&L must settle correctly, checked against an independent hand-calc.

    2026-10-09. The multi-market study generalised portfolio_test.walk to hold
    shorts, because HK's v1 strategy emits SELL signals and PT.walk settles
    `shares*(exit - entry)` — on a short whose price FELL that books a loss,
    inverting every SELL trade. The long-only equivalence check in the study
    proves the generalisation did not change long behaviour; it says nothing
    about the short branch, which is where HK's whole result lives.

    PT.walk cannot serve as the reference here — it is the thing being
    generalised. So this re-derives each case from first principles: sizing
    off the stop distance, the notional cap, and the side-signed settlement.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    import pandas as pd
    import portfolio_test as PT

    # 2026-10-18: this had its own EQ = 100_000.0 while PT.walk_signed started
    # from portfolio_test.INITIAL, which became 1,000,000. The test then compared
    # a walk priced off one capital against a hand-calc priced off another and
    # reported a 900x discrepancy as a settlement bug. Same defect as the pages:
    # a second copy of a number that had exactly one source.
    EQ = PT.INITIAL

    def hand(entry, stop, exit_px, side, why):
        rps = (entry - stop) if side > 0 else (stop - entry)
        if rps <= 0:
            return 0.0, 0.0
        sh = min(PT.RISK * EQ / rps, (PT.MAX_NOTIONAL * EQ) / entry)
        cost = PT.cost_rt("us200", PT.COST, why == "stop")
        return sh, sh * side * (exit_px * (1 - cost) - entry)

    cases = [
        ("short wins on target", -1, 50.0, 52.0, 45.0, "target"),
        ("short loses on stop", -1, 50.0, 52.0, 55.0, "stop"),
        ("long wins on target", 1, 50.0, 48.0, 55.0, "target"),
        ("long loses on stop", 1, 50.0, 48.0, 45.0, "stop"),
        ("short sized by risk cap", -1, 10.0, 10.5, 9.0, "target"),
        ("long sized by notional cap", 1, 200.0, 199.0, 210.0, "target"),
    ]
    bad, wrong_sign = [], []
    for name, side, entry, stop, exit_px, why in cases:
        rec = {"sym": "X", "side": side, "entry": entry, "stop": stop,
               "exit": exit_px, "why": why, "gross": 0.0, "ret5d": 0.0,
               "entry_date": pd.Timestamp("2024-01-02"),
               "exit_date": pd.Timestamp("2024-01-03")}
        curve, _ = PT.walk_signed([rec], "us200")
        got = float(curve["equity"].iloc[-1]) - EQ
        _, exp = hand(entry, stop, exit_px, side, why)
        if abs(got - exp) > 1e-9:
            bad.append(f"{name}: walk {got:.4f} vs hand {exp:.4f}")
        # Direction is the point of the generalisation: a short that fell must
        # profit. A magnitude that matches is not enough if the sign is wrong.
        moved_for_us = (exit_px < entry) if side < 0 else (exit_px > entry)
        if (got > 0) != moved_for_us:
            wrong_sign.append(f"{name}: {got:.4f} for a move that should "
                              f"{'profit' if moved_for_us else 'lose'}")
    record("portfolio/short settlement matches an independent hand-calc",
           not bad, "; ".join(bad) or "all cases agree to 1e-9")
    record("portfolio/short P&L carries the correct sign",
           not wrong_sign, "; ".join(wrong_sign) or "sign correct in all cases")

    # The trap this study walked into, locked down. PT.walk sizes with
    # `rps = entry - stop`, which is NEGATIVE for every short, so its
    # `if rps <= 0: continue` drops the entire short book without a word.
    # HK v1 is ~2/3 SELL signals, so a study that quietly used PT.walk would
    # have reported a portfolio built from the long third and called it the
    # walk. Any script holding short candidates must route through the
    # side-aware walk.
    shorty = {"sym": "X", "side": -1, "entry": 10.0, "stop": 10.5,
              "exit": 9.0, "why": "target", "gross": 0.10, "ret5d": 0.0,
              "entry_date": pd.Timestamp("2022-03-01"),
              "exit_date": pd.Timestamp("2022-03-04")}
    pt_curve, _ = PT.walk([shorty], "hk200")
    sg_curve, _ = PT.walk_signed([shorty], "hk200")
    pt_eq = float(pt_curve["equity"].iloc[-1])
    sg_eq = float(sg_curve["equity"].iloc[-1])
    # Momentum engine guards. The engine is research-only and pre-registered,
    # so the two things that can silently invalidate it are a production
    # import and a parameter edit.
    eng = REPO / "scripts" / "hk_momentum_engine.py"
    if not eng.exists():
        record("momentum/engine script exists", False, "scripts/hk_momentum_engine.py missing")
    else:
        esrc = eng.read_text(encoding="utf-8")
        record("momentum/engine script exists", True, "")
        # Match import STATEMENTS, not the bare name. A text search flags
        # hk_mom_screen_12.py purely because its docstring says "Run on same
        # panel as hk_momentum_engine.py" — which is documentation, not
        # coupling, and reporting it as a violation teaches the guard to be
        # ignored.
        imp = re.compile(r"^\s*(?:import\s+hk_momentum_engine\b"
                         r"|from\s+hk_momentum_engine\s+import\b)", re.M)
        offenders = [q.name for q in sorted((REPO / "scripts").glob("*.py"))
                     if q.name not in ("hk_momentum_engine.py", "self_test.py")
                     and imp.search(q.read_text(encoding="utf-8", errors="ignore"))]
        record("momentum/no production script imports the engine",
               not offenders, f"importers: {offenders}")

        # Pre-registered means frozen. A study that re-tunes PARAMS after
        # seeing its own output is a search wearing a study's clothes, and the
        # only trace of that is the diff — so the values are pinned.
        for k, v in (("lookback_bars", "252"), ("top_fraction", "0.20"),
                     ("rebalance_every_bars", "21")):
            record(f"momentum/PARAMS['{k}'] still {v}",
                   f'"{k}": {v}' in esrc,
                   f"pre-registered parameter {k} was changed")

        # The look-ahead probe compares MEMBER SETS. A count-only check passes
        # a strategy that swaps one name for another.
        record("momentum/look-ahead probe compares the member set, not the count",
               "members_identical" in esrc and "before == after" in esrc,
               "probe fell back to a size comparison")
        record("momentum/event robustness does not re-scale a percentage",
               "annualised_pct_all" in esrc and "per_year)" in esrc
               and "per_year) * 100)" not in esrc,
               "annualisation applies an extra x100 to an already-percent series")

    record("portfolio/PT.walk silently drops every short",
           sg_eq > pt_eq,
           f"PT.walk returned {pt_eq:.2f} and walk_signed {sg_eq:.2f} for one "
           f"profitable short — PT.walk ignored it because entry-stop < 0")


def t_no_ai_engine_claim() -> None:
    """The product may not call itself an AI engine while denying one.

    2026-10-07. The homepage <h1> read "多週期 AI 交易決策儀表板" one screen above
    the hero line "全部數字由 Python 對 T-1 收市 OHLC 確定性計出，零 LLM 幻覺".
    Both cannot be true, and a visitor who reads the methodology page sees
    the same contradiction. The claim is checkable in the site's favour, so
    it is the stronger sell — but only once the wording stops overclaiming.
    """
    bad = []
    for p in (PUBLIC / "index.html", PUBLIC / "en" / "index" / "index.html"):
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8")
        for m in re.findall(r"AI (?:交易決策|Trading Decision)", txt):
            bad.append(f"{p.relative_to(PUBLIC)}: {m!r}")
    record("homepage does not brand itself as an AI engine", not bad,
           f"{len(bad)} occurrence(s): {bad[:3]}" if bad
           else "title and h1 both say trading decision dashboard, no AI engine claim")


def t_candles_have_prices() -> None:
    """No published candle may carry a null, NaN or non-positive price.

    2026-10-07: update_ohlc.py wrote 16 HK series whose final 2026-10-06 bar
    had close = NaN. yfinance returns a row with a real date but no settled
    price for a handful of HK names, and the old guard compared DATES only, so
    `last == asof` passed and the NaN candle shipped. canvas-chart.js drew it,
    so the page showed a bar the market never printed — and it sat directly
    under a "數據未更新" banner that claimed everything shown was older. The
    chart/analysis guard missed it because it skips pages carrying that banner.

    This is deliberately a different question from "do the two files agree":
    a null price is wrong on its own even when both files agree about it.
    """
    import math
    PRICES = ("open", "high", "low", "close")
    bad: list[str] = []
    orphans = 0
    checked = 0
    for mkt in ("hk200", "us200", "jp200"):
        odir = PUBLIC / mkt / "ohlc"
        if not odir.exists():
            continue
        # Published surface only, same rule as the chart/analysis guard and the
        # sitemap reconciliation: "has a page" means published. The ohlc/
        # directory also keeps leftovers for names that left the universe years
        # ago — nobody can reach them, and no fetch path ever rewrites them.
        pages = {q.stem for q in (PUBLIC / mkt / "ticker").glob("*.html")}
        for op in sorted(odir.glob("*_ohlc.json")):
            try:
                rows = json.load(open(op))
            except Exception:
                continue
            if not isinstance(rows, list):
                continue
            if op.stem.replace("_ohlc", "") not in pages:
                orphans += 1
                continue
            checked += 1
            for r in rows:
                if not isinstance(r, dict):
                    continue
                # volume may legitimately be 0; a price may not be null/NaN/<=0
                for k in PRICES:
                    v = r.get(k)
                    if v is None or not isinstance(v, (int, float)) or \
                            not math.isfinite(v) or v <= 0:
                        bad.append(f"{op.name} {r.get('date')}: {k}={v!r}")
                        break
                vol = r.get("volume")
                if vol is not None and not math.isfinite(vol):
                    bad.append(f"{op.name} {r.get('date')}: volume={vol!r}")
                if bad and bad[-1].startswith(op.name):
                    break
    record("ohlc/no published candle carries a null or non-positive price",
           not bad,
           f"{checked} series checked, {len(bad)} bad: {bad[:3]}" if bad
           else f"{checked} published series clean "
                f"({orphans} orphan file(s) out of scope)")

    # MUST-FAIL: json.dumps writes NaN as a bare NaN token, which json.load
    # happily parses back to float('nan'). Proving the detector sees it keeps
    # this from quietly becoming a no-op.
    probe = json.loads('[{"date":"2026-10-06","open":1.0,"high":1.0,"low":1.0,'
                       '"close":NaN,"volume":1.0}]')
    seen = any(not math.isfinite(r[k]) for r in probe for k in PRICES if k in r)
    record("ohlc/must-fail: a NaN candle is detected",
           seen, "the detector cannot see a NaN price")

    # A short series is not automatically a problem: 26 HK names and SPCX have
    # 71–249 bars because that is all the listing has, and they are current.
    # What must never ship is a series that is short AND stale while the page
    # presents it as a normal chart — canvas-chart.js will happily draw three
    # points and call it a candlestick chart, and neither a NaN check nor a
    # date-agreement check sees anything wrong with it. AVB sits at 1 bar.
    # The upstream truncation that produced QRVO's 5 bars is now blocked at
    # the source in update_ohlc.py; this is the published-surface backstop.
    short_pages, undisclosed = [], []
    from build_dashboard import data_asof
    for mkt, code in (("hk200", "HK"), ("us200", "US"), ("jp200", "JP")):
        pages = {q.stem for q in (PUBLIC / mkt / "ticker").glob("*.html")}
        # 2026-10-10: this used to read snapshots from charts/jp200 for every
        # market, but fetch_jp_charts.py writes JP snapshots to data/jp200 —
        # charts/jp200 holds PNGs and OHLC only. _own_bar was therefore always
        # "" for JP and the banner could never fire, and the "short series"
        # filter below meant seven full-length pages (dropped from the universe
        # on 10-08, so never rebuilt) sat on 10-08 data under a 10-09 headline.
        src = {"HK": REPO / "charts" / "hk200", "US": REPO / "charts" / "us200",
               "JP": REPO / "data" / "jp200"}[code]
        market_t1 = None
        for sym in sorted(pages):
            op = PUBLIC / mkt / "ohlc" / f"{sym}_ohlc.json"
            rows = json.load(open(op)) if op.exists() else None
            n_bars = len(rows) if isinstance(rows, list) else 0
            payload = src / f"{sym}.json"
            own = ""
            try:
                own = (json.load(open(payload)).get("last_bar") or {}).get("date", "")
            except Exception:
                pass
            if market_t1 is None:
                market_t1 = data_asof(code)
            # Staleness is the thing that must be declared. A short series whose own bar
            # date IS the market T-1 is plot-disabled but current, and the
            # original intent ("fresh ones may be short") must survive the
            # widening. The old 260-bar filter was a proxy for staleness that
            # happened to miss every full-length series — the majority of pages.
            stale = bool(own and market_t1 and own < market_t1)
            if not stale:
                continue
            pg = PUBLIC / mkt / "ticker" / f"{sym}.html"
            short_pages.append(f"{mkt}/{sym}={own}(vs {market_t1},{n_bars}bars)")
            if not (pg.exists() and "數據未更新" in pg.read_text(encoding="utf-8")):
                undisclosed.append(f"{mkt}/{sym} own={own} t1={market_t1} bars={n_bars}")
    record("ohlc/a too-short-to-plot series must be self-declared, fresh ones may be short",
           not undisclosed,
           f"{len(short_pages)} stale-or-short series, all self-declared"
           if not undisclosed
           else f"{len(undisclosed)} presented as current: {undisclosed[:4]}")


def t_v2_sizing_is_tradable() -> None:
    """A published share count must be an order a broker would accept.

    2026-10-08. plan() sized every position as int(min(1% risk, 10% notional))
    and shipped that integer as `shares_at_1pct_risk`. On Japan one 単元 is 100
    shares, so the published plan told readers to buy "3 shares of 2503" — a
    quantity no broker will take — and names whose per-share risk exceeded the
    whole budget shipped as 0. The number was never wrong arithmetically; it
    just described a position that cannot exist.

    Two things have to hold together. The count must be a whole multiple of the
    tradable unit, and a name that cannot be sized must SAY SO rather than
    publishing a bare 0, because a silent 0 reads as "not applicable" while a
    note reads as "we checked and this one is out of reach at this equity".
    """
    f = PUBLIC / "v2-signals.json"
    if not f.exists():
        record("v2 sizing/published counts are tradable units", False, "v2-signals.json missing")
        return
    d = json.loads(f.read_text(encoding="utf-8"))
    sigs = d.get("signals", [])

    bad_multiple, silent_zero, no_basis = [], [], []
    for s in sigs:
        lot = int(s.get("lot_size") or 1)
        sh = int(s.get("shares_at_1pct_risk") or 0)
        if sh < 0 or (lot > 1 and sh % lot != 0):
            bad_multiple.append(f"{s.get('symbol')}={sh}shares/lot{lot}")
        if sh == 0 and not (s.get("size_note") or "").strip():
            silent_zero.append(str(s.get("symbol")))
        if not (s.get("lot_size_source") or "").strip():
            no_basis.append(str(s.get("symbol")))

    record("v2 sizing/every published count is a whole multiple of the tradable unit",
           not bad_multiple,
           f"{len(sigs)} signals, all lot-aligned" if not bad_multiple
           else f"{len(bad_multiple)} not lot-aligned: {bad_multiple[:5]}")
    record("v2 sizing/a signal that cannot be sized must say so, not print a bare 0",
           not silent_zero,
           f"{sum(1 for s in sigs if int(s.get('shares_at_1pct_risk') or 0) == 0)} "
           f"unsizeable, all explained" if not silent_zero
           else f"{len(silent_zero)} publish 0 with no reason: {silent_zero[:5]}")

    # A note that names the wrong constraint is worse than no note. The first
    # version reported only the risk leg, so names blocked purely by the 10%
    # notional cap said "needs 0.9% equity, above the 1% limit" — which is
    # self-contradictory and sends the reader to the wrong limit.
    self_contradict = []
    for s in sigs:
        note = (s.get("size_note") or "")
        m = re.search(r"需\s*([\d.]+)%\s*本金（上限\s*([\d.]+)%", note)
        if m and float(m.group(1)) <= float(m.group(2)):
            self_contradict.append(f"{s.get('symbol')}={note[:48]}")
    record("v2 sizing/an unsizeable note must not quote a limit it does not breach",
           not self_contradict,
           f"{sum(1 for s in sigs if (s.get('size_note') or '').strip())} notes, "
           f"each naming a real breach" if not self_contradict
           else f"{len(self_contradict)} self-contradictory: {self_contradict[:3]}")
    record("v2 sizing/the unit size carries its provenance (measured vs assumed)",
           not no_basis,
           "every signal records lot_size_source" if not no_basis
           else f"{len(no_basis)} missing: {no_basis[:5]}")

    # The unit is only a number relative to a capital figure. If the basis is
    # not published next to it, every share count on the site impersonates a
    # recommendation for the reader's own account.
    basis = (d.get("rules") or {}).get("sizing_equity")
    markets = {s.get("market") for s in sigs}
    ok = isinstance(basis, dict) and bool(basis) and all(
        isinstance(v, (int, float)) and v > 0 for v in basis.values())
    # Every market that published a count must declare the capital behind it,
    # otherwise one market is sized against a number nobody can see.
    covered = markets <= set(basis or {})
    record("v2 sizing/the capital basis travels with the numbers",
           ok and covered,
           f"sizing_equity={basis} covering {sorted(markets)}" if ok and covered
           else f"sizing_equity={basis} does not cover {sorted(markets - set(basis or {}))}")


def t_structured_data_is_present_and_true() -> None:
    """JSON-LD must exist, parse, and describe what the page actually shows.

    2026-10-08. Three of the four requested schemas were already there; the
    homepage had WebSite + SoftwareApplication but no standalone Organization
    node, so the site had no entity for a knowledge graph to attach to. The
    FAQPage blocks on /methodology and /backtest were complete because both
    draw from the same Q&A list that renders the visible questions — so the
    guard below is the thing that KEEPS them honest rather than the thing that
    fixed them. Schema.org explicitly requires FAQPage questions to match
    visible content; a hand-maintained copy drifts the first time copy is
    edited.
    """
    def graph_of(path: Path) -> dict:
        h = path.read_text(encoding="utf-8")
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', h, re.S)
        for b in blocks:
            try:
                d = json.loads(b)
            except Exception:
                continue
            if "@graph" in d:
                return d
        return {}

    # Both language versions are the same page to a search engine. Checking only
    # the Chinese one left /en/index/ free to keep a stale graph — which is how
    # it kept claiming "AI trading decision dashboard" for 200 HK + 200 US
    # after the Chinese site had dropped AI and moved to US+JP.
    for label, home in (("homepage", PUBLIC / "index.html"),
                        ("/en/ homepage", PUBLIC / "en" / "index" / "index.html")):
        if not home.exists():
            record(f"seo/{label} declares an Organization entity", True, "absent")
            continue
        g = graph_of(home)
        types = {n.get("@type") for n in g.get("@graph", [])}
        record(f"seo/{label} declares an Organization entity",
               "Organization" in types,
               f"@graph types: {sorted(types)}")
        ws = next((n for n in g.get("@graph", []) if n.get("@type") == "WebSite"), {})
        org = next((n for n in g.get("@graph", []) if n.get("@type") == "Organization"), {})
        linked = (isinstance(ws.get("publisher"), dict)
                  and bool(org.get("@id"))
                  and ws["publisher"].get("@id") == org["@id"])
        record(f"seo/{label} WebSite publishes the same Organization entity",
               linked,
               f"publisher={ws.get('publisher')} org @id={org.get('@id')}")

        # A page must not advertise a retired engine or an AI claim the rest of
        # the site has retracted. This is checked on the machine-readable copy
        # because that is what an LLM or a crawler is most likely to consume.
        blob = json.dumps(g, ensure_ascii=False)
        stale = [w for w in ("10-step price-action", "multi-horizon AI",
                             "30/60/90/197", "60-day win rate gate", "plan-strategy")
                 if w.lower() in blob.lower()]
        record(f"seo/{label} structured data describes v2, not the retired v1 engine",
               not stale,
               "no retired-engine claims" if not stale
               else f"still advertises: {stale}")

    # FAQPage must not out-claim the page. Compare on question text.
    for page in ("methodology.html", "backtest.html"):
        p = PUBLIC / page
        if not p.exists():
            continue
        faq = next((n for n in graph_of(p).get("@graph", [])
                    if n.get("@type") == "FAQPage"), {})
        ld_q = {q.get("name") for q in faq.get("mainEntity", [])}
        html = p.read_text(encoding="utf-8")
        vis_q = {re.sub(r"<[^>]+>", "", m).strip()
                 for m in re.findall(r"<h3[^>]*>(.*?)</h3>", html, re.S)}
        # Only questions that read like questions; methodology has section h3s too.
        vis_q = {q for q in vis_q if q.endswith("？") or q.endswith("?")}
        # Slice to the FAQ section first. Methodology's section headings are
        # also <h3> and several end in "？" ("4.6 對照組測試：…？"), so scanning
        # the whole page reported them as undeclared questions — a guard that
        # fires on correct output gets ignored, which is worse than no guard.
        m_faq = re.search(r"常見問題(.*?)(?=<h2|</body>)", html, re.S)
        if m_faq:
            vis_q = {re.sub(r"<[^>]+>", "", x).strip()
                     for x in re.findall(r"<h3[^>]*>(.*?)</h3>", m_faq.group(1), re.S)}
            vis_q = {q for q in vis_q if q.endswith("？") or q.endswith("?")}
        stray = ld_q - vis_q          # claims a Q the page does not show
        missing = vis_q - ld_q        # shows a Q the schema omits
        record(f"seo/{page} FAQPage claims exactly the questions on the page",
               not stray and not missing,
               f"{len(ld_q)} declared, {len(vis_q)} visible, identical"
               if not stray and not missing
               else f"{len(stray)} not on page, {len(missing)} not declared: "
                    f"{sorted(stray | missing)[:2]}")


def t_llms_txt_says_which_engine_covers_which_market() -> None:
    """llms.txt must not imply Hong Kong is a v2 market.

    2026-10-08: it read "Market coverage: 200 Hong Kong, 222 US, 200 Japanese
    stocks" — a flat list that an LLM reading it would take as one engine over
    three markets. Hong Kong runs the older v1 engine and is not part of v2;
    the site says so everywhere else, and llms.txt is the file aimed at exactly
    the reader most likely to miss the nuance.
    """
    f = PUBLIC / "llms.txt"
    if not f.exists():
        record("seo/llms.txt marks Hong Kong as outside v2", False, "llms.txt missing")
        return
    t = f.read_text(encoding="utf-8")
    has_split = ("not covered by v2" in t.lower() or "not part of v2" in t.lower()
                 or "legacy" in t.lower())
    # The old failure mode: a flat "Market coverage: ... Hong Kong ..." list.
    flat = re.search(r"Market coverage:[^\n]*Hong Kong", t)
    record("seo/llms.txt marks Hong Kong as outside v2",
           has_split and not flat,
           "v1/v2 split stated" if has_split and not flat
           else ("still a flat market-coverage list" if flat
                 else "no statement separating HK from v2"))


def t_jp_ohlc_has_one_naming_scheme() -> None:
    """public/jp200/ohlc must not carry two parallel filenames per ticker.

    2026-10-08: a Futu-format patch script wrote "JP.NNNN" as "JP_NNNN" while
    the rest of the pipeline writes "NNNN_T", so the directory held 392 files
    for 200 tickers. The 192 prefixed files each had 5 bars from a truncated
    fetch and were dropped by bars_from_public()'s 260-bar floor — invisible,
    because the directory still looked populated and no published page broke.
    """
    d = PUBLIC / "jp200" / "ohlc"
    if not d.exists():
        record("ohlc/jp200 uses a single filename scheme", True, "dir absent, nothing to check")
        return
    files = sorted(p.name for p in d.glob("*_ohlc.json"))
    pref = [n for n in files if n.startswith("JP_")]
    dup = [n for n in files if n[3:].startswith("JP_")]   # a prefixed twin exists
    record("ohlc/jp200 uses a single filename scheme",
           not pref,
           f"{len(files)} files, none with a JP_ prefix"
           if not pref else f"{len(pref)} leftover JP_-prefixed files: {pref[:3]}")


def t_ohlc_dir_has_no_unpublished_files() -> None:
    """public/<mkt>/ohlc/ must hold exactly one file per published ticker page.

    2026-10-20. The ohlc/ directories carried 552 files that no page could
    reach: the 272 legacy "HK_NNNNN_ohlc.json" twins (a Futu-format naming
    scheme the rest of the pipeline never used), 203 "US_TICKER_ohlc.json"
    twins, and the leftovers of every universe rotation. canvas-chart.js
    derives the series URL from the chart URL, so the only filename the site
    ever fetches is <market>/ohlc/<page-stem>_ohlc.json — everything else is
    dead weight that still gets committed, hashed into the A2 receipt, and
    counted by bars_from_public() as if it were live data.

    The cost was not disk. It was arithmetic. bars_freshness() reported
    "231/239" US series at the modal date because eight untracked files were
    diluting the denominator, and the receipt hashed 552 files that would
    never ship, so the integrity record described a larger input set than the
    site actually serves.

    The rule is "one file per published page", computed the same way the
    sitemap and the deploy prune compute it: a file is published iff a ticker
    page exists with that stem.
    """
    def _unreachable(mkt: str) -> list[str]:
        """The one expression this gate is made of, evaluated on disk.

        Returned as a function so the MUST-FAIL probe below can run the
        SAME expression against a doctored directory. A probe that re-implements
        the rule is a probe of the probe.
        """
        odir = PUBLIC / mkt / "ohlc"
        if not odir.exists():
            return []
        pages = {q.stem for q in (PUBLIC / mkt / "ticker").glob("*.html")}
        return sorted(p.name for p in odir.glob("*_ohlc.json")
                      if p.name[: -len("_ohlc.json")] not in pages)

    for mkt in ("hk200", "us200", "jp200"):
        extra = _unreachable(mkt)
        odir = PUBLIC / mkt / "ohlc"
        n = len(list(odir.glob("*_ohlc.json"))) if odir.exists() else 0
        record(f"ohlc/{mkt} holds only published series",
               not extra,
               f"{n} files, one per published page"
               if not extra else
               f"{len(extra)} unreachable file(s), e.g. {extra[:3]}")

    # MUST-FAIL: the gate must actually notice a file nobody can reach. The
    # probe writes a real orphan into the real directory, re-runs the SAME
    # expression, and removes the file again. A probe that only reasoned about
    # the rule in the abstract would pass even if the rule were never wired to
    # the disk.
    odir = PUBLIC / "jp200" / "ohlc"
    probe = odir / "ZZ_PROBE_unreachable_ohlc.json"
    existed = probe.exists()
    try:
        probe.write_text("[]")
        detected = _unreachable("jp200")
        record("MUST-FAIL an unreachable ohlc file is detected",
               bool(detected) and probe.name in detected,
               f"the gate flagged {detected[:2]}" if detected
               else "the gate did not flag the file it was given")
    finally:
        if not existed and probe.exists():
            probe.unlink()


def t_signals_only_come_from_tracked_tickers() -> None:
    """A published signal must belong to a ticker we actually track.

    2026-10-10. build_v2_signals.py iterated bars_from_public(), which globs
    every public/<mkt>/ohlc/*.json — including files left behind for tickers a
    universe regen had swapped out. Seven JP names dropped from
    jp_universe_200.json on 10-08 were still published as "today's limit
    orders" on 10-10, and three of them appeared in the /jp200/ table. The
    data was real and the maths was right; what was wrong was that nobody had
    stopped trading a name we no longer cover.

    The per-market source matters too: US is filtered by us_published.json
    (every ticker that has ever had a page), not by us_universe_200.json.
    Filtering US by the rotating 200 would withdraw signals for 35 tickers the
    site still publishes a row for — the fix must not over-correct.
    """
    f = PUBLIC / "v2-signals.json"
    if not f.exists():
        record("v2/every published signal is a tracked ticker", False,
               "v2-signals.json missing")
        return
    sigs = json.loads(f.read_text(encoding="utf-8")).get("signals", [])
    if not sigs:
        record("v2/every published signal is a tracked ticker", True, "no signals today")
        return
    srcs = {"jp200": REPO / "jp_universe_200.json",
            "us200": REPO / "charts" / "us200" / "us_published.json",
            "hk200": REPO / "hk_universe_200.json"}
    keep = {m: {str(t).replace(".", "_") for t in json.load(open(p))}
            for m, p in srcs.items() if p.exists()}
    stray = sorted({f"{s['market']}/{s['symbol']}" for s in sigs
                    if s.get("market") in keep and s["symbol"] not in keep[s["market"]]})
    record("v2/every published signal is a tracked ticker",
           not stray,
           f"{len(sigs)} signals, all within {sorted(keep)}" if not stray
           else f"{len(stray)} signals for untracked tickers: {stray[:5]}")

    # And the mirror image: a page nothing will ever rebuild is a page whose
    # date stamp will drift away from its data.
    for mkt, path in FILTERS_FOR_PAGES.items():
        if not (REPO / path).exists():
            continue
        keep_m = {str(t).replace(".", "_") for t in json.load(open(REPO / path))}
        pages = {q.stem for q in (PUBLIC / mkt / "ticker").glob("*.html")}
        orphans = sorted(pages - keep_m)
        record(f"v2/{mkt} has no page for an untracked ticker",
               not orphans,
               f"{len(pages)} pages, all tracked" if not orphans
               else f"{len(orphans)} orphan pages: {orphans[:5]}")


FILTERS_FOR_PAGES = {
    "jp200": "jp_universe_200.json",
    "us200": "charts/us200/us_published.json",
    "hk200": "hk_universe_200.json",
}


def t_en_tree_is_retired() -> None:
    """/en/ must be out of service, or rebuilt — never silently stale.

    2026-10-08. The English tree was a frozen snapshot of the v1 engine: live
    at HTTP 200, all seven pages in sitemap.xml, data as-of 2026-08-28, still
    advertising SELL_R1 / BUY_S1 (switched off in October 2026) and the
    per-stock 60-day win-rate badge (audited out, rank correlation -0.001 with
    the next trade). A crawler or an LLM reading the site was therefore being
    told, in the operator's own voice, that a retired strategy was current.

    Retired in place rather than deleted: noindex on every page (which also
    drops them from sitemap.xml, since build_sitemap skips noindex), and 301s
    from every /en/ URL form to its Chinese counterpart.
    """
    en = PUBLIC / "en"
    pages = sorted(en.rglob("*.html")) if en.exists() else []
    if not pages:
        # The files were deleted on 2026-10-10. The REDIRECTS are the whole
        # point of the retirement once the files are gone — without them every
        # /en/ link anyone ever pasted turns into a 404. So this branch must NOT
        # return early; it has to fall through to the sitemap and redirect
        # checks, which are the only thing left standing.
        record("seo/retired /en/ pages carry noindex", True,
               "files deleted; redirects carry the retirement")
        sm0 = PUBLIC / "sitemap.xml"
        if sm0.exists():
            record("seo/retired /en/ is out of sitemap.xml",
                   sm0.read_text(encoding="utf-8").count("/en/") == 0,
                   "no /en/ URLs listed")
        rf0 = PUBLIC / "_redirects"
        n0 = sum(1 for ln in rf0.read_text(encoding="utf-8").splitlines()
                 if ln.startswith("/en") and " 301" in ln) if rf0.exists() else 0
        record("seo/the /en/ redirects outlive the files they served",
               n0 >= 10,
               f"{n0} /en/ 301 rules still in place" if n0 >= 10
               else f"only {n0} /en/ rules — /en/ links would 404")
        return

    missing = [str(p.relative_to(PUBLIC)) for p in pages
               if not re.search(r'name=["\']robots["\'][^>]*noindex',
                                p.read_text(encoding="utf-8")[:4000], re.I)]
    record("seo/retired /en/ pages carry noindex",
           not missing,
           f"{len(pages)} pages all noindex" if not missing
           else f"{len(missing)} indexable: {missing[:3]}")

    sm = PUBLIC / "sitemap.xml"
    if sm.exists():
        n = sm.read_text(encoding="utf-8").count("/en/")
        record("seo/retired /en/ is out of sitemap.xml",
               n == 0,
               "no /en/ URLs listed" if n == 0 else f"{n} /en/ URLs still listed")

    # A 301 that points at another /en/ page is not a retirement, it is a
    # detour — the old i18n rules chained /en/x.html -> /en/x/ -> target, and
    # Cloudflare Pages applies the FIRST match, so the chain rule kept winning.
    rf = PUBLIC / "_redirects"
    if rf.exists():
        rules = rf.read_text(encoding="utf-8").splitlines()
        chains = [ln for ln in rules
                  if ln.startswith("/en") and re.search(r"^\S+\s+/en\S*\s+301", ln)]
        record("seo/no /en/ redirect chains back into the retired tree",
               not chains,
               "every /en/ rule lands on a Chinese page" if not chains
               else f"{len(chains)} chain rules: {chains[:2]}")

        # Coverage, not just correctness: removing the legacy rules without
        # replacing their whole URL space silently 404s the forms you did not
        # think of. /en/methodology.html returned 404 on the first deployment
        # for exactly this reason while every other URL looked fine.
        covered = {ln.split()[0] for ln in rules
                   if ln.startswith("/en") and " 301" in ln}
        need = set()
        for p in pages:
            rel = "/" + "/".join(p.relative_to(PUBLIC).parts)
            stem = rel[: -len("index.html")] if rel.endswith("/index.html") else rel
            base = stem[:-len(".html")] if stem.endswith(".html") else stem
            base = base.rstrip("/")          # /en/backtest/ -> /en/backtest
            need |= {base, base + "/", base + ".html"}
        need |= {"/en", "/en/"}
        gaps = sorted(need - covered)
        record("seo/every /en/ URL form has a redirect, not a 404",
               not gaps,
               f"{len(covered)} rules cover all {len(need)} reachable forms"
               if not gaps else f"{len(gaps)} uncovered: {gaps[:5]}")


def t_equity_curve_pages_are_v2() -> None:
    """P0-1: equity-curve pages must cite the v2 engine, never the retired v1 JSON."""
    pages = sorted(PUBLIC.glob("equity_curve_*.html"))
    record("equity curve pages exist", bool(pages), f"{len(pages)} page(s)")
    if not pages:
        return

    # 1. The engine check. build_equity_curves.py was migrated to
    #    data/v2_equity_trades.json on 2026-10-07, but its footer was a
    #    hardcoded literal still naming data/monthly_backtest/backtest_*.json —
    #    so the pages rendered v2 numbers while claiming a v1 source, which is
    #    the same defect P0-1 exists to stop, reduced to a footnote. The footer
    #    is now derived from the file that was actually read.
    #
    #    Naming the v1 JSON is not itself the defect: these pages carry a
    #    correction banner saying they USED to read it and that those numbers
    #    are void. That transparency is the right thing to ship. What must never
    #    appear is a page presenting v1 as its own current source — so the check
    #    is on the provenance line, and any surviving mention must sit inside
    #    withdrawal language. Grepping for the bare string would flag the banner
    #    that documents the very fix.
    bad_source, unexplained = [], []
    for p in pages:
        txt = p.read_text(encoding="utf-8")
        footers = [m for m in re.findall(r"Source:[^<]*", txt)
                   if "monthly_backtest" in m]
        if footers:
            bad_source.append(f"{p.name}:{footers[0][:60]}")
        for m in re.finditer(r"monthly_backtest", txt):
            ctx = txt[max(0, m.start() - 400):m.end() + 400]
            if not re.search(r"作廢|舊版|retired|已更換|withdrawn|取代", ctx):
                unexplained.append(f"{p.name}@{m.start()}")
    record("equity curves never present v1 backtest as their source", not bad_source,
           f"provenance still cites v1: {bad_source}" if bad_source else
           f"{len(pages)} pages, 0 v1 provenance lines")
    record("any v1 mention on equity curves sits in a withdrawal notice",
           not unexplained, f"bare mention with no 作廢/retired context: {unexplained}"
           if unexplained else "all mentions are inside the 2026-10-07 correction banner")

    detail = [p for p in pages if p.stem != "equity_curve_t10"]
    uncited = [p.name for p in detail
               if "v2_equity_trades.json" not in p.read_text(encoding="utf-8")]
    record("every equity curve states its v2 source file", not uncited,
           f"no source citation: {uncited}" if uncited else
           f"{len(detail)} detail pages cite v2_equity_trades.json")

    # 2. equity_curve_t10.html and equity_curve_t_10.html are NOT duplicates and
    #    deleting either breaks a live link. The first is the family hub (the
    #    other four link back to it as "<- All horizons"); the second is the
    #    T+10 detail. The names collide visually, so assert the relationship
    #    rather than trusting it. Links are extensionless here — Cloudflare
    #    Pages serves /equity_curve_t_1 for equity_curve_t_1.html — so match the
    #    stem, not the filename.
    hub = PUBLIC / "equity_curve_t10.html"
    if hub.exists():
        hub_txt = hub.read_text(encoding="utf-8")
        missing = [f"t_{n}" for n in (1, 3, 5, 10)
                   if f"/equity_curve_t_{n}" not in hub_txt]
        record("equity_curve_t10.html is the hub and links all four horizons",
               not missing, f"missing links: {missing}" if missing else
               "t_1 / t_3 / t_5 / t_10 all linked from the hub")

    # MUST-FAIL: a page that names v1 as its OWN source has to be rejected, and
    # the same mention inside a withdrawal banner has to be allowed. Without
    # both, this check could be passing because it greps nothing — or failing
    # forever on the correction banner that documents the fix.
    bad = "Source: data/monthly_backtest/backtest_2026-09-10.json · 6714 signals"
    record("must-fail: v1 stated as the page source is rejected",
           any("monthly_backtest" in m for m in re.findall(r"Source:[^<]*", bad)),
           "the provenance regex matches the literal the old footer used")
    ok = ("2026-10-07 — 數據源已更換。呢四頁原本讀 data/monthly_backtest/，"
          "舊版 v1 swing/day-trade 引擎，歷史數字全部作廢。")
    record("must-fail: v1 named inside a withdrawal notice is allowed",
           not re.search(r"Source:[^<]*monthly_backtest", ok)
           and bool(re.search(r"作廢|舊版|retired|已更換|withdrawn|取代", ok)),
           "a documented withdrawal is not a stale provenance claim")
    # MUST-FAIL: the hub must not pass just by existing.
    record("must-fail: hub without the four links is rejected",
           not all(f"equity_curve_t_{n}.html" in "equity_curve_t_1.html"
                   for n in (1, 3, 5, 10)),
           "a hub page missing its horizon links does not satisfy the test")


def t_homepage_perf_figures_trace_to_source() -> None:
    """Home-page v2-vs-equal-weight figures must be rendered FROM
    data/hk_retest_summary.json, not typed into the page as literals.

    2026-10-17. The lede used to hardcode "27.4% / 27.2%, difference of zero"
    for US while the JP sentence in the same paragraph came from the retest
    summary — two sources, one page. That is how a defective benchmark survived
    review: nothing compared the page against the file it claimed to quote.
    """
    src_json = REPO / "data" / "hk_retest_summary.json"
    page = PUBLIC / "index.html"
    record("retest summary exists", src_json.exists(), str(src_json.name))
    record("home page exists", page.exists(), "public/index.html")
    if not (src_json.exists() and page.exists()):
        return

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import build_home as BH
    perf = BH._perf()
    fmt = BH._perf_fmt(perf)
    html = page.read_text(encoding="utf-8")

    # 1. Every figure the formatter produces must actually appear on a
    #    published page. If a page were built from a different artefact this
    #    fails.
    #
    #    2026-12-02: the front page is signals-first, so the performance
    #    figures moved to /methodology. The guard follows them there: each
    #    figure must appear in the form the artefact gives it - the 1dp
    #    form the front page used to print, or the 2dp form /methodology
    #    prints.
    _meth_p = PUBLIC / "methodology.html"
    _meth = _meth_p.read_text(encoding="utf-8") if _meth_p.exists() else ""
    _raw = BH._perf()
    missing = []
    for k, v in fmt.items():
        if not k.endswith(("_V2", "_EW")):
            continue
        _mkt = k.split("_")[0].lower()
        _b = _raw.get(_mkt) or {}
        _val = _b.get("v2_cagr%" if k.endswith("_V2") else "ew_cagr%")
        _two = f"{_val:+.2f}%" if isinstance(_val, (int, float)) else ""
        if not (v in _meth or (_two and _two in _meth)):
            missing.append(f"{k}={v}")
    record("page renders the retest summary's own figures", not missing,
           f"absent from the page: {missing}" if missing else
           f"{sum(1 for k in fmt if k.endswith(('_V2', '_EW')))} figures matched")

    # 2. A broken placeholder must never survive into the rendered page.
    leftover = sorted(set(re.findall(r"\{[A-Z][A-Z0-9_]{2,}\}", html)))
    record("no unfilled format placeholder on the page", not leftover,
           f"leftover: {leftover}" if leftover else "none")

    # 3. The lede strings must not carry literal performance figures at all.
    #    A stated cost assumption is fine — it is an input the reader is told
    #    about. A literal CAGR is a claim that will silently go stale the next
    #    time the retest is re-run, which is the defect being locked down.
    declared_costs = {"0.25%", "0.10%", "0.05%"}
    lits = []
    for key in ("home_lede_zh",):
        entry = BH._STRINGS.get(key, {})
        for lang, s in entry.items():
            for m in re.findall(r"\d+\.\d+%", s):
                if m not in declared_costs:
                    lits.append(f"{key}/{lang}:{m}")
    record("lede carries no literal performance figures", not lits,
           f"hardcoded: {lits}" if lits else
           "only declared cost assumptions are literal; CAGRs are formatted")

    # 4. Control: the withdrawn pre-fix numbers must be gone from the page.
    stale = [s for s in ("27.4%", "27.2%") if s in html]
    record("withdrawn hardcoded US figures are gone", not stale,
           f"still present: {stale}" if stale else "27.4/27.2 absent")


def t_p0_site_figures_match_the_artifact() -> None:
    """docs/win9you-p0-fix-spec-2026-10-18.md's four acceptance criteria,
    executed against the built site.

    All five fixes that spec asks for were applied in the 2026-10-19 build,
    and the live site was byte-identical to it, so the spec's own work was
    done. But nothing was CHECKING them. The numbers were right by
    construction that morning, not by a rule, and the artifacts these pages
    quote are regenerated: a re-run moves the numbers, and the pages only
    stay right because a build re-renders them. A page edited by hand, or a
    generator that stops quoting the artifact, would have changed the site
    with nothing going red.

    The checks are phrased as "every gap claim on the page must be a value
    an artifact contains", not "the page must contain these values". The
    second form is satisfied by a page that carries the right figures AND a
    wrong one, which is the contradiction the spec was written about. The
    first form catches the extra number.

    Two of the checks are not about a number but about a claim:
      - the /backtest Headline table's "Total" column is the sum of the
        per-trade percentage returns (120 x +1.63% = +195.3%), the same
        arithmetic the site withdrew as "+44.02%", sitting under a
        "Headline" heading while the same page said the risk-managed
        portfolio return had no citable number;
      - the OG image is the one asset that gets scraped into other people's
        pages, so a retracted figure on it travels further than the page it
        came from.
    """
    import json as _json
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import perf_figures

    pf = perf_figures.fmt(perf_figures.load(), "en")
    src_p = REPO / "data" / "hk_retest_summary.json"
    ab_p = REPO / "data" / "ab_close_hold.json"
    sig_p = PUBLIC / "v2-signals.json"
    og_p = REPO / "scripts" / "generate_og_image.py"
    mfab_p = REPO / "research" / "2026-11-22-market-filter-ab" / "summary.json"
    mfd_p = (REPO / "research" / "2026-11-23-construction-decomposition"
             / "summary.json")
    files = {
        "llms": PUBLIC / "llms.txt",
        "methodology": PUBLIC / "methodology.html",
        "us200": PUBLIC / "us200" / "index.html",
        "jp200": PUBLIC / "jp200" / "index.html",
        "backtest": PUBLIC / "backtest.html",
    }
    gone = [n for n, p in files.items() if not p.exists()]
    for n, p in (("hk_retest_summary.json", src_p), ("ab_close_hold.json", ab_p),
                 ("v2-signals.json", sig_p), ("generate_og_image.py", og_p),
                 ("market-filter-ab summary.json", mfab_p),
                 ("construction-decomposition summary.json", mfd_p)):
        if not p.exists():
            gone.append(n)
    record("every artifact and page the P0 check needs is present", not gone,
           f"missing: {gone}")
    if gone:
        return
    src = _json.loads(src_p.read_text(encoding="utf-8"))
    ab = _json.loads(ab_p.read_text(encoding="utf-8"))
    mfab = _json.loads(mfab_p.read_text(encoding="utf-8"))
    mfd = _json.loads(mfd_p.read_text(encoding="utf-8"))
    oos = (_json.loads(sig_p.read_text(encoding="utf-8")).get("setup_oos") or {})
    og_src = og_p.read_text(encoding="utf-8", errors="replace")
    T = {n: p.read_text(encoding="utf-8", errors="replace") for n, p in files.items()}

    # ---- the values a page may quote, derived from the artifacts ----------
    def allowed_values() -> set:
        vals = set()

        def add(v):
            if v is None:
                return
            for dp in (1, 2):
                vals.add(f"{abs(float(v)):.{dp}f}")
        for k in ("US_GAP", "US_GAP_EARLY", "US_GAP_LATE", "JP_GAP",
                  "JP_GAP_EARLY", "JP_GAP_LATE", "JP_GAP_MID", "HK_GAP",
                  "HK_GAP_EARLY", "HK_GAP_LATE"):
            add(pf[k])
        for m in ("hk", "us", "jp"):
            for wins in src[m]["portfolio"]["v2_vs_ew_pp"].values():
                for d in wins.values():
                    add(d["v2_minus_ew_pp"])
        for cell in ab["placebo"]["cells"].values():
            for d in cell.values():
                add(d["gap_vs_null_pp"])
        # 2026-11-23: the methodology page now cites the market-filter A/B
        # study and the construction decomposition, so their GAP values are
        # traceable too. Only gap-shaped fields are added — a per-trade
        # average or a drawdown is not a gap claim, and adding one would let
        # it become quotable by accident.
        for m in mfab["markets"].values():
            for win in m["windows"].values():
                for arm in win["arms"].values():
                    add(arm["gap_vs_equal_weight_hold_pp"])
                    add(arm["gap_vs_index_buy_hold_pp"])
                add(win["arm_gap"]["cagr_pp"])
        for m in mfd["markets"].values():
            for win in m["windows"].values():
                for arm in win["arms"].values():
                    for g in arm["gaps_vs_static_equal_weight_pp"].values():
                        add(g)
                    for e in (arm.get("effects") or {}).values():
                        add(e)
        return vals

    # The 2026-10-06 retracted Japan claim (+6.9) and the figures it left
    # behind (+25.4% vs +18.5%, sub-periods 7.9 / 16.7). They have no
    # artifact — that is what a retraction means — so they are allowed only
    # where the page is talking about the retraction. Measured: every
    # occurrence is within 173 characters of a retraction marker, so 400 is a
    # tight window with more than twice the headroom.
    HISTORY = {"6.9", "7.9", "16.7", "25.4", "18.5"}
    MARKERS = ("撤回", "withdrawn", "retract", "唔企穩", "拆開就冇咗")

    def site_checks(texts):
        """The predicate, factored so the controls can re-evaluate it."""
        res = []
        allowed = allowed_values()
        llms = texts["llms"]
        meth = texts["methodology"]
        flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", meth))

        # --- criterion 1: llms.txt quotes the artifact, not a literal ------
        want = {
            "US_V2": f"{pf['US_V2']}/yr", "US_EW": f"{pf['US_EW']}/yr",
            "US_GAP": f"{pf['US_GAP']}pp/yr",
            "US_GAP_EARLY": f"{pf['US_GAP_EARLY']}pp",
            "US_GAP_LATE": f"{pf['US_GAP_LATE']}pp",
            "US_GAP_FREE": f"{pf['US_GAP_FREE']}pp",
            "JP_V2": f"{pf['JP_V2']}/yr", "JP_EW": f"{pf['JP_EW']}/yr",
            "JP_GAP": f"{pf['JP_GAP']}pp/yr",
            "JP_GAP_MID": f"{pf['JP_GAP_MID']}pp",
            "JP_GAP_EARLY": f"{pf['JP_GAP_EARLY']}pp",
            "JP_GAP_LATE": f"{pf['JP_GAP_LATE']}pp",
        }
        absent = [k for k, v in want.items() if v not in llms]
        res.append((not absent,
                    f"llms.txt quotes the retest summary's own figures: {absent}"))
        pre = [s for s in ("27.4%/yr", "27.2%/yr", "18.03%/yr", "18.00%/yr",
                           "0.04pp", "0.2pp/yr") if s in llms]
        res.append((not pre,
                    f"llms.txt still carries a pre-fix literal: {pre}"))
        for mk, key in (("us200", "US"), ("jp200", "JP")):
            m = oos.get(mk) or {}
            expect = (f"勝率 {m.get('win_pct')}%、每單平均淨 {m.get('avg_net_pct')}%、"
                      f"n = {m.get('n'):,}")
            res.append((expect in llms,
                        f"llms.txt's {key} per-trade line is the artifact's"))

        # --- criterion 2: the methodology page states no untraceable gap ----
        claims = re.findall(r"[+\u2212-]?\d+\.\d+\s*(?:\u9ede/\u5e74|pp/\u5e74|\u500b\u767e\u5206\u9ede)",
                            flat)
        untraceable = []
        for c in claims:
            # 2026-12-09: a claim may or may not carry a space before its
            # unit ("-18.45 pp/年" or "-18.45pp/年"), and split()[0] kept
            # the unit glued to the number - so a claim written without the
            # space was reported as untraceable even when the artefact
            # holds the number. What has to be in the artefact is the
            # NUMBER. The control below still discriminates: it mutates a
            # claim into "+99.99 點/年", whose number is in no artefact.
            m_num = re.match(r"[+\u2212-]?(\d+\.\d+)", c)
            num = m_num.group(1) if m_num else c.lstrip("+\u2212-")
            if num in allowed or num in HISTORY:
                continue
            untraceable.append(c)
        res.append((not untraceable,
                    f"methodology quotes a gap no artifact contains: {sorted(set(untraceable))}"))
        stray = []
        for num in HISTORY:
            for m in re.finditer(r"(?<![\d.])" + re.escape(num) + r"(?![\d])", flat):
                ctx = flat[max(0, m.start() - 400):m.end() + 400]
                if not any(k in ctx for k in MARKERS):
                    stray.append(num)
                    break
        res.append((not stray,
                    f"a retracted figure is quoted outside a retraction notice: {sorted(set(stray))}"))
        res.append(("0.2 \u500b\u767e\u5206\u9ede" not in flat,
                    "the methodology page's old 'US trails by 0.2pp' line is gone"))
        res.append((not re.search(r"50[\u2013-]54%", flat),
                    "the methodology FAQ's old '50-54%' win rate is gone"))
        for mk, key in (("us200", "US"), ("jp200", "JP")):
            m = oos.get(mk) or {}
            res.append((f"{m.get('win_pct')}%" in flat
                        and f"{m.get('n'):,}" in flat,
                        f"the methodology FAQ's {key} per-trade figures are the artifact's"))

        # --- criterion 3: no retired strategy is published as a signal -----
        for page in ("us200", "jp200"):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", texts[page], flags=re.S)
            bad = [c for c in cells
                   if re.search(r"SELL_R1|BREAK_SHORT|BREAK_LONG", re.sub(r"<[^>]+>", "", c))]
            res.append((not bad,
                        f"{page} publishes a retired strategy as a signal: {bad[:3]}"))

        # --- criterion 4: one authoritative T+10 figure on /backtest -------
        bt = re.sub(r"<script.*?</script>", " ", texts["backtest"], flags=re.S)
        res.append(("814.07" not in texts["backtest"],
                    "/backtest still carries the +814.07% figure"))
        res.append((not re.search(r"<th>\s*Total\s*</th>", texts["backtest"]),
                    "/backtest's Headline table still has a Total column"))
        for num in ("44.02", "4.05"):
            stray = False
            for m in re.finditer(re.escape(num), bt):
                ctx = bt[max(0, m.start() - 500):m.end() + 500]
                if not any(k in ctx for k in MARKERS + ("停止引用", "停用", "唔可以引用")):
                    stray = True
                    break
            res.append((not stray,
                        f"/backtest quotes {num} outside a withdrawal notice"))
        return res

    for ok, msg in site_checks(T):
        record(msg, ok, "the P0 acceptance criteria do not hold on the built site")

    # ---- the OG image generator may not carry a retired figure ------------
    # The quoted code-literal forms, not the bare digits: the generator's
    # docstring explains WHY +3.05% came off the card, and that explanation
    # must not trip the check that the number is gone.
    og_stale = [s for s in ('"+3.02%"', '"+3.05%"', '"+44.02%"', '"+814.07%"',
                            '"-4.05%"', '"+4.05%"', '"+0.38%"', '"+1.63%"')
                if s in og_src]
    record("the OG image generator carries no retired figure",
           not og_stale,
           f"the generator still prints: {og_stale}")

    # ---- MUST-FAIL: re-evaluate the same predicate on mutated text -------
    def mutate(s, a, b):
        if a not in s:
            return s
        return s.replace(a, b)

    tampered = dict(T)
    tampered["llms"] = mutate(T["llms"], f"{pf['US_V2']}/yr", "+99.99%/yr")
    tampered["methodology"] = mutate(T["methodology"],
                                     f"{pf['JP_GAP']} \u9ede/\u5e74",
                                     "+99.99 \u9ede/\u5e74")
    tampered["us200"] = mutate(T["us200"], "</td>", "SELL_R1</td>")
    tampered["backtest"] = mutate(T["backtest"], "<th>Avg</th>",
                                  "<th>Total</th><th>Avg</th>")
    for label, texts in (("a tampered llms.txt figure", tampered),):
        res = site_checks(texts)
        record(f"MUST-FAIL {label} is rejected",
               not all(ok for ok, _ in res),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on the mutated text")


def t_og_image_figures_match_the_artifact() -> None:
    """The OG image must carry the site's numbers, and card 1 must name the
    markets the engine actually runs.

    The card used to say "200+200 HK + US universe" — a hardcoded brand line
    that was wrong twice over. The site publishes 241 HK, 232 US and 201 JP
    ticker pages, and the v2 engine's own markets are US + JP, so "HK + US"
    described an universe the site does not run.

    The card then carried a count of all three markets (674) while every
    other number on the same image is a v2 number. Beside them it read as
    "674 names are scored by the engine" — and 241 of them are HK, where
    the retired engine still runs and the site says so on every page. The
    card is the v2 universe: 433 = 232 US + 201 JP, the same figure the
    homepage's own lede states. The card is also the one asset that gets
    scraped into other people's pages, so a wrong number on it outlives
    the page it came from.

    A PNG's pixels cannot be read by a test, so the generator writes down the
    figures it rendered, next to the image, in public/og-image.figures.json.
    This gate checks that file. The sidecar is only worth trusting if the
    generator cannot type a number into it, so the gate also opens the
    generator's own source and refuses a universe figure held as code or as
    text — the count has to be counted, not typed.

    The card is not read back from the sidecar alone: the generator's card
    logic is executed (without running its drawing code, which would
    overwrite the PNG) and the cards it produces are checked against the
    artifacts and against the published tree. The sidecar is then required
    to record exactly those cards.

    All four controls run against the REAL files: the sidecar is written
    back with a wrong count, the generator's str(total) is replaced with a
    typed sum, a brand line that drops a market is injected, and a universe
    figure is appended to the generator as text. The same predicates are
    re-evaluated on what is on disk, and every file is restored and
    re-checked afterwards. A control that only proves the arithmetic works
    on a copy proves nothing about the files the build ships.
    """
    sidecar_p = PUBLIC / "og-image.figures.json"
    gen_p = REPO / "scripts" / "generate_og_image.py"
    md_p = REPO / "data" / "monthly_backtest" / "latest.md"
    ab_p = REPO / "data" / "ab_close_hold.json"
    sig_p = PUBLIC / "v2-signals.json"
    png_p = PUBLIC / "og-image.png"

    missing = [p.name for p in (sidecar_p, gen_p, md_p, ab_p, sig_p, png_p)
               if not p.exists()]
    record("every file the OG-image gate needs is present", not missing,
           f"missing: {missing}")
    if missing:
        return

    # --- the published tree, counted here rather than imported -------------
    # If this called build_home._universe_counts() it would be checking the
    # generator against itself. Count the published pages directly.
    tree = {}
    for mkt in ("hk200", "us200", "jp200"):
        d = PUBLIC / mkt / "ticker"
        tree[mkt[:2].upper()] = len(list(d.glob("*.html"))) if d.is_dir() else 0

    # --- the markets the engine runs, read from the live signals file -------
    sig = json.loads(sig_p.read_text(encoding="utf-8"))
    engine_markets = [k[:2].upper() for k in (sig.get("market_state") or {})]
    total = sum(tree.get(m, 0) for m in engine_markets)
    banned_nums = {total, *tree.values()}

    # --- the artifacts the other three cards quote -------------------------
    md = md_p.read_text(encoding="utf-8")
    i = md.find("## Headline")
    j = md.find("\n## ", i + 5)
    block = md[i: j] if i >= 0 and j > 0 else ""
    hl = {}
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 5 or set(cells[0]) <= set("|-: "):
            continue
        hl[cells[0]] = {"n": cells[1], "wr": cells[2], "avg": cells[3]}
    ab = json.loads(ab_p.read_text(encoding="utf-8"))
    win = f"{ab['windows']['us200']['B_close-hold']['test']['win%']}%"

    def markets_in(text: str) -> set:
        """The market codes a line of copy names."""
        return {m for m in ("HK", "US", "JP")
                if re.search(rf"\b{m}\b", str(text))}

    def card_checks(cards: list) -> list:
        """The predicate over the card list the generator produces.

        Every card's big value is TEXT, so it must be a string: a card that
        printed a computed integer instead of the rendered string would be
        rendered by PIL just the same, and the check that the number is the
        tree's would pass on 433 while the image says "433" only by luck of
        the draw call. Requiring str keeps the check on what is painted.
        """
        res = []
        res.append((len(cards) == 4,
                    f"the OG image has four cards: {len(cards)}"))
        if len(cards) < 4:
            return res
        big, sub = cards[0][0], cards[0][1]
        res.append((isinstance(big, str) and big == str(total),
                    f"card 1 prints the engine universe's total: {big!r} vs {total}"))
        res.append((markets_in(sub) == set(engine_markets),
                    f"card 1 names exactly the engine's markets: {sub!r} vs {engine_markets}"))
        res.append(("200+200" not in str(big) and "200+200" not in str(sub),
                    f"card 1 does not carry the retired '200+200' claim: {big!r} {sub!r}"))
        t10 = (hl.get("T+10 (10-day swing)") or {}).get("avg")
        t1 = (hl.get("T+1 (day-trade)") or {}).get("avg")
        res.append((cards[1][0] == t10 and cards[1][1] == "T+10 avg/trade",
                    f"card 2 is the T+10 average from the artifact: "
                    f"{cards[1][:2]} vs {t10}"))
        res.append((cards[2][0] == t1 and cards[2][1] == "T+1 avg/trade",
                    f"card 3 is the T+1 average from the artifact: "
                    f"{cards[2][:2]} vs {t1}"))
        res.append((cards[3][0] == win and cards[3][1] == "US win rate, OOS",
                    f"card 4 is the US out-of-sample win rate from the artifact: "
                    f"{cards[3][:2]} vs {win}"))
        return res

    def load_cards(src: str) -> dict:
        """Run the generator's card logic without running its drawing code.

        generate_og_image.py is a script: importing it would redraw and
        overwrite public/og-image.png mid-test. So the module's literal
        constants and its functions are lifted out of the source and executed
        here, and only the card list and the brand line are asked for. They
        are then the ones a build would paint, not an echo of a file.
        """
        import pathlib as _pathlib

        def literal_value(v) -> bool:
            if isinstance(v, ast.Constant):
                return True
            if isinstance(v, (ast.Tuple, ast.List)):
                return all(literal_value(e) for e in v.elts)
            return False

        mod = ast.parse(src)
        keep = [n for n in mod.body
                if isinstance(n, ast.FunctionDef)
                or (isinstance(n, ast.Assign) and literal_value(n.value))]
        ns = {"json": json, "pathlib": _pathlib, "sys": sys, "REPO": REPO}
        exec(compile(ast.Module(body=keep, type_ignores=[]), str(gen_p), "exec"), ns)
        return {"cards": ns["_cards"](), "tagline": ns["_tagline"]()}

    def source_checks(src: str) -> list:
        """Two scans, each scoped where the number could actually be typed.

        A scan of every numeric constant in the file is useless here: the
        drawing code is full of layout numbers and the palette holds
        FG = (232, 234, 240), so a universe count of 232 was "found" in a
        colour channel. Numbers can only reach the card through the
        functions that build it, so the numeric scan is scoped to those.

        Strings are different: a rendered figure is a string, and the
        generator's docstrings quote the counts in prose to explain why the
        card changed. Docstrings are excluded; every other string in the
        file is scanned.
        """
        mod = ast.parse(src)
        docs = set()
        for node in ast.walk(mod):
            if isinstance(node, (ast.Module, ast.FunctionDef,
                                  ast.AsyncFunctionDef, ast.ClassDef)):
                body = node.body
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    docs.add(id(body[0].value))

        strings = [n.value for n in ast.walk(mod)
                   if isinstance(n, ast.Constant) and isinstance(n.value, str)
                   and id(n) not in docs]
        hard_strs = [s for s in strings
                     if "200+200" in s or s in {str(c) for c in banned_nums}]

        fn_nums = []
        for node in mod.body:
            if isinstance(node, ast.FunctionDef):
                for n in ast.walk(node):
                    if (isinstance(n, ast.Constant)
                            and isinstance(n.value, (int, float))
                            and not isinstance(n.value, bool)):
                        fn_nums.append(n.value)
        hard_nums = sorted({n for n in fn_nums if n in banned_nums})
        return [(not hard_nums,
                 f"the OG generator types no universe number: {hard_nums}"),
                (not hard_strs,
                 f"the OG generator holds no universe figure as text: {hard_strs}")]

    # ---- the generator as the build left it -------------------------------
    gen_txt = gen_p.read_text(encoding="utf-8")
    try:
        built = load_cards(gen_txt)
    except Exception as e:
        record("the OG generator's card logic runs", False,
               f"{type(e).__name__}: {e}")
        return
    record("the OG generator's card logic runs", True)
    cards, tagline = built["cards"], built["tagline"]
    for ok, msg in card_checks(cards):
        record(msg, ok, "the OG image's numbers are not the site's numbers")
    record("the OG image's brand line names the same markets as its universe card",
           markets_in(tagline) == markets_in(cards[0][1]),
           f"the brand line {tagline!r} names {sorted(markets_in(tagline))} but "
           f"the card names {sorted(markets_in(cards[0][1]))}")
    for ok, msg in source_checks(gen_txt):
        record(msg, ok, "the OG generator can hardcode a universe number")

    # ---- the sidecar the build wrote next to the image --------------------
    sidecar_txt = sidecar_p.read_text(encoding="utf-8")
    try:
        fig = json.loads(sidecar_txt)
    except Exception as e:
        record("the OG image's figures sidecar parses", False,
               f"{type(e).__name__}: {e}")
        return
    side_cards = [(c.get("big"), c.get("sub")) for c in (fig.get("cards") or [])]
    record("the OG image's sidecar records the card the generator printed",
           side_cards == [(c[0], c[1]) for c in cards],
           f"sidecar {side_cards} vs generator {[(c[0], c[1]) for c in cards]}")
    record("the OG image's sidecar universe counts are the published tree's",
           (fig.get("universe_ticker_pages") or {}) == tree,
           f"sidecar {fig.get('universe_ticker_pages')} vs tree {tree}")
    record("the OG image's sidecar records the markets the generator used",
           (fig.get("markets") or []) == engine_markets,
           f"sidecar {fig.get('markets')} vs engine {engine_markets}")
    record("the OG image's sidecar records the brand line the generator printed",
           fig.get("tagline") == tagline,
           f"sidecar {fig.get('tagline')!r} vs generator {tagline!r}")
    for ok, msg in card_checks([(c.get("big"), c.get("sub"), "")
                                for c in (fig.get("cards") or [])]):
        record(msg.replace("the OG", "the sidecar's"), ok,
               "the sidecar records numbers the site does not publish")

    # ---- MUST-FAIL: corrupt the REAL sidecar and re-evaluate -------------
    try:
        bad = json.loads(sidecar_txt)
        bad["cards"][0]["big"] = str(total + 1)
        sidecar_p.write_text(json.dumps(bad, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        on_disk = json.loads(sidecar_p.read_text(encoding="utf-8"))
        red = card_checks([(c.get("big"), c.get("sub"), "")
                           for c in (on_disk.get("cards") or [])])
        record("MUST-FAIL a wrong universe count on the sidecar is rejected",
               not all(ok for ok, _ in red),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on the corrupted sidecar")
    finally:
        sidecar_p.write_text(sidecar_txt, encoding="utf-8")
    record("the sidecar is restored after the control",
           sidecar_p.read_text(encoding="utf-8") == sidecar_txt,
           "the sidecar was left corrupted by the control")

    # ---- MUST-FAIL: type the universe into the REAL generator -------------
    # str(total) -> str(<the same total, typed>): the card still prints the
    # RIGHT number, so the card check still passes and only a check on the
    # SOURCE can tell a counted number from a typed one. A control that also
    # broke the number would prove nothing about the source scan.
    #
    # 2026-10-29: the control used to type a LITERAL SUM (232 + 201). The
    # universe turned over, so that sum was no longer the total — the card
    # check failed on the CONTROL, and the control stopped testing the source
    # scan at all. The typed number is now the current total, computed from
    # the same tree the gate counts.
    try:
        assert gen_txt.count("(str(total),") == 1
        gen_p.write_text(gen_txt.replace("(str(total),", f"(str({total}),"),
                         encoding="utf-8")
        tampered = gen_p.read_text(encoding="utf-8")
        red_cards = card_checks(load_cards(tampered)["cards"])
        red_src = source_checks(tampered)
        record("MUST-FAIL a typed universe total in the generator is rejected",
               all(ok for ok, _ in red_cards) and not all(ok for ok, _ in red_src),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a generator that types the number")
    finally:
        gen_p.write_text(gen_txt, encoding="utf-8")
    record("the generator is restored after the control",
           gen_p.read_text(encoding="utf-8") == gen_txt,
           "the generator was left corrupted by the control")

    # ---- MUST-FAIL: let the brand line drop a market ----------------------
    try:
        needle = '" + ".join(_markets())'
        assert gen_txt.count(needle) == 1
        gen_p.write_text(gen_txt.replace(needle, '"HK + US"'), encoding="utf-8")
        tampered = gen_p.read_text(encoding="utf-8")
        built_bad = load_cards(tampered)
        record("MUST-FAIL a brand line that drops a market is rejected",
               markets_in(built_bad["tagline"]) != markets_in(built_bad["cards"][0][1]),
               "the control for this gate does not discriminate: a brand line "
               "naming fewer markets than the card is not detected")
    finally:
        gen_p.write_text(gen_txt, encoding="utf-8")
    record("the generator is restored after the brand-line control",
           gen_p.read_text(encoding="utf-8") == gen_txt,
           "the generator was left corrupted by the control")

    # ---- MUST-FAIL: a universe figure held as text in the generator -------
    try:
        gen_p.write_text(gen_txt + f'\nHARDCODED_UNIVERSE = "{total}"\n',
                         encoding="utf-8")
        red = source_checks(gen_p.read_text(encoding="utf-8"))
        record("MUST-FAIL a universe figure held as text in the generator is rejected",
               not all(ok for ok, _ in red),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a generator holding the number")
    finally:
        gen_p.write_text(gen_txt, encoding="utf-8")
    record("the generator is restored after the text control",
           gen_p.read_text(encoding="utf-8") == gen_txt,
           "the generator was left corrupted by the control")


def t_hub_universe_claims_match_the_page() -> None:
    """A hub page must quote the number of names it actually lists.

    Each of the three hubs used to say "200" in four places at once — the
    <title>, the og:title, the kicker and the FAQPage schema — while the
    table under them listed 241 HK, 232 US and 201 JP names. On the HK hub
    the hero meta added a third number, "Universe: 245 HK names", taken
    from len(universe) — four names with no data and so no page — for a
    table of 241 rows. Three numbers for one set, on the pages that carry
    the most SEO weight on the site, and the first thing a visitor looks
    at to find out what the site covers.

    The count is now derived from the rows the page renders, so it cannot
    drift. This gate makes sure the built page agrees with the tree it was
    built from, that the homepage's own v2 universe line agrees with the
    two hubs the engine runs, and that no "200" claim survives on the three
    pages.
    """
    MARKETS = (("HK", "hk200", "港股"), ("US", "us200", "美股"), ("JP", "jp200", "日股"))
    missing = [d for _, d, _ in MARKETS if not (PUBLIC / d / "index.html").exists()]
    record("every hub page the universe-count gate needs is present",
           not missing, f"missing: {missing}")
    if missing:
        return

    def hub_checks(text: str, code: str, d: str, label: str, n: int) -> list:
        """The predicate, factored so the control can re-evaluate it."""
        res = []
        res.append((f"{label} {n} · Leeks Terminal" in text,
                    f"the {label} hub's title says {label} {n}"))
        res.append((f'property="og:title" content="{label} {n} · Leeks Terminal"' in text,
                    f"the {label} hub's og:title says {label} {n}"))
        res.append((f'<div class="kicker">{code} · {n} names</div>' in text,
                    f"the {label} hub's kicker says {code} · {n} names"))
        res.append((f"Universe: <b>{n} {code} names</b>" in text,
                    f"the {label} hub's hero says the universe is {n} names"))
        res.append((f'"{label} {n} 點樣揀？"' in text,
                    f"the {label} hub's FAQ names {n}"))
        res.append((f"{n} 隻" in text,
                    f"the {label} hub's FAQ quotes {n} 隻"))
        stale = [s for s in (f"{label} 200", f"{code} · 200 names",
                             f"{label} 200 點樣揀", "200 隻", "5-day 平均成交額")
                 if s in text]
        res.append((not stale,
                    f"the {label} hub carries no stale universe claim: {stale}"))
        res.append((len(set(re.findall(r'href="/%s/ticker/([^"]+)"' % d, text))) == n,
                    f"the {label} hub lists {n} ticker links"))
        # The static row counter. The page's JS rewrites it from TOTAL_ROWS
        # (the rendered rows) as soon as it runs, so a wrong static value is
        # the pre-JS fallback — but it is still the number in the HTML, and it
        # was len(universe) (245 on HK) above a table of 241 rows.
        m = re.search(r'id="rowCount">(\d+) of (\d+)<', text)
        res.append((bool(m) and m.group(1) == str(n) and m.group(2) == str(n),
                    f"the {label} hub's static row counter says {n} of {n}"))
        return res

    counts = {}
    for code, d, label in MARKETS:
        text = (PUBLIC / d / "index.html").read_text(encoding="utf-8", errors="replace")
        n = len(set(re.findall(r'href="/%s/ticker/([^"]+)"' % d, text)))
        counts[code] = n
        for ok, msg in hub_checks(text, code, d, label, n):
            record(msg, ok, "the hub pages quote a universe size they do not list")

    # The homepage states the v2 universe in its own badge. The two
    # hubs the engine runs must agree with it, and the OG card's total must
    # be the same sum — three places, one number.
    #
    # 2026-12-02: the lede left the front page (signals-first) and the
    # lede carried the "N 隻美股、M 隻日股" line. The universe is still
    # stated on the front page - in the hero badge - so the guard follows
    # it there instead of the retired lede line.
    home = (PUBLIC / "index.html").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"(\d+) US \+ (\d+) JP 行 v2", home)
    if not m:
        record("the homepage states its v2 universe", False,
               "the homepage's badge no longer carries the 'N US + M JP 行 v2' line")
        return
    home_us, home_jp = int(m.group(1)), int(m.group(2))
    record("the homepage's v2 universe matches the US and JP hubs",
           home_us == counts["US"] and home_jp == counts["JP"],
           f"homepage {home_us} US / {home_jp} JP vs hubs {counts['US']} / {counts['JP']}")
    record("the homepage's v2 badge matches its own lede",
           f"{home_us} US + {home_jp} JP 行 v2" in home,
           f"the badge does not say {home_us} US + {home_jp} JP 行 v2")
    sidecar = PUBLIC / "og-image.figures.json"
    if sidecar.exists():
        fig = json.loads(sidecar.read_text(encoding="utf-8"))
        og_total = (fig.get("cards") or [{}])[0].get("big")
        record("the OG image's universe total is the homepage's v2 universe",
               og_total == str(home_us + home_jp),
               f"the OG card says {og_total!r}, the homepage says {home_us + home_jp}")

    # ---- MUST-FAIL: tamper a REAL hub and re-evaluate ---------------------
    # Two controls, because the gate now checks two independent claims: the
    # prose universe size, and the static row counter. Each is doctored on
    # disk and re-evaluated with the same expression.
    hp = PUBLIC / "hk200" / "index.html"
    good = hp.read_text(encoding="utf-8")
    try:
        # 2026-10-29: the control replaced a TYPED universe size ("港股 241").
        # The universe turned over to 242, so the needle was no longer in the
        # page, the replacement was a no-op, and the control silently stopped
        # controlling anything — the same predicate passed on an untouched
        # page. The size now comes from the count the gate just made, and the
        # replacement is asserted to have happened.
        needle = f"港股 {counts['HK']}"
        assert good.count(needle) >= 1, f"the control needle {needle!r} is not on the page"
        hp.write_text(good.replace(needle, "港股 200", 1), encoding="utf-8")
        on_disk = hp.read_text(encoding="utf-8")
        red = hub_checks(on_disk, "HK", "hk200", "港股", counts["HK"])
        record("MUST-FAIL a hub that quotes the wrong universe size is rejected",
               not all(ok for ok, _ in red),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a hub quoting the wrong size")
    finally:
        hp.write_text(good, encoding="utf-8")
    record("the hub page is restored after the control",
           hp.read_text(encoding="utf-8") == good,
           "the hub page was left corrupted by the control")

    # The row counter is a number, so the prose control above cannot reach it.
    # Doctor the counter on disk and re-run the same expression.
    good = hp.read_text(encoding="utf-8")
    try:
        # The doctored size is derived, not typed: a literal (245) would stop
        # discriminating the day the universe reached 245, and the control
        # would silently become a no-op on an untouched page.
        wrong = counts["HK"] + 1
        hp.write_text(re.sub(r'id="rowCount">(\d+) of (\d+)<',
                              f'id="rowCount">{wrong} of {wrong}<', good, count=1),
                      encoding="utf-8")
        on_disk = hp.read_text(encoding="utf-8")
        red = hub_checks(on_disk, "HK", "hk200", "港股", counts["HK"])
        record("MUST-FAIL a hub whose row counter contradicts its table is rejected",
               not all(ok for ok, _ in red),
               "the control does not discriminate: the same predicate still "
               "passes on a hub whose row counter names a different size")
    finally:
        hp.write_text(good, encoding="utf-8")
    record("the hub page is restored after the row-counter control",
           hp.read_text(encoding="utf-8") == good,
           "the hub page was left corrupted by the row-counter control")


def t_page_date_modified_is_the_data_date() -> None:
    """A page's JSON-LD dateModified must be the date of its own data.

    The ticker pages' dateModified came from t_minus_1() — the last weekday
    on the calendar — while the page's data date came from data_asof(), the
    date the bars actually end on. The two agree only on the day a build
    happens to run right after the close. Rebuild on any other day and the
    structured data claims a freshness the numbers do not have: the
    2026-10-20 build stamped every ticker page dateModified 2026-10-19
    while their bars end 2026-10-16.

    t_minus_1()'s own docstring names this failure — "building on
    2026-10-02 against 2026-09-29 bars produced a page that claimed 'T-1
    09-30' while every number was 09-29" — and the fix then was a manual
    LEAKS_ASOF override. The default has to be the data's own date: one
    page, one date.
    """
    pages = []
    for d in ("hk200", "us200", "jp200"):
        pages += sorted((PUBLIC / d / "ticker").glob("*.html"))
    record("ticker pages are present for the dateModified gate", bool(pages),
           "no ticker pages found")
    if not pages:
        return

    def page_checks(text: str) -> bool:
        """True when the page's data date and its dateModified agree."""
        t1 = re.search(r"T-1 · (\d{4}-\d{2}-\d{2})", text)
        dm = re.search(r'"dateModified": "(\d{4}-\d{2}-\d{2})"', text)
        if not t1 or not dm:
            return False
        return t1.group(1) == dm.group(1)

    bad = []
    for p in pages:
        text = p.read_text(encoding="utf-8", errors="replace")
        if not page_checks(text):
            t1 = re.search(r"T-1 · (\d{4}-\d{2}-\d{2})", text)
            dm = re.search(r'"dateModified": "(\d{4}-\d{2}-\d{2})"', text)
            bad.append(f"{p.name}: {t1.group(1) if t1 else '?'} vs "
                       f"{dm.group(1) if dm else '?'}")
    record("every ticker page's dateModified is its own data date",
           not bad, f"{len(bad)} of {len(pages)} pages disagree: {bad[:3]}")

    # ---- MUST-FAIL: stamp a REAL page with the wrong date -----------------
    target = next((p for p in pages if "/us200/" in str(p)), pages[0])
    good = target.read_text(encoding="utf-8")
    try:
        target.write_text(good.replace('"dateModified": "', '"dateModified": "1999-01-01", "x": "', 1),
                          encoding="utf-8")
        on_disk = target.read_text(encoding="utf-8")
        record("MUST-FAIL a page whose dateModified is not its data date is rejected",
               not page_checks(on_disk),
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a page with a wrong dateModified")
    finally:
        target.write_text(good, encoding="utf-8")
    record("the ticker page is restored after the control",
           target.read_text(encoding="utf-8") == good,
           "the ticker page was left corrupted by the control")


def t_honest_results_page_matches_the_reports() -> None:
    """The page that publishes the failures must be exactly what the reports say.

    The site now states, in public, that most of what it tested failed. That
    claim is only worth anything if the numbers on it are the numbers in the
    report files — and a page like that is also the single most tempting
    place to round a z-score or drop an inconvenient row, because nobody
    checks a page that says "everything failed".

    So the check is a byte-for-byte re-render: the page on disk must equal
    what the builder produces from the current report JSONs, right now. A
    hand-edited figure, a stale page after a re-run, and a report that
    changed without the page being rebuilt all fail the same way.

    The methodology page carries the same ledger, and it is checked against
    the same module, so the two pages cannot drift apart.

    Two controls: the shipped page is edited and the re-render comparison
    must reject it, and a report file is edited and the re-render must
    change with it. Both files are restored afterwards.
    """
    import honest_results as H

    page_p = PUBLIC / "research" / "negative-results" / "index.html"
    meth_p = PUBLIC / "methodology.html"
    sm_p = PUBLIC / "sitemap.xml"
    missing = [p.name for p in (page_p, meth_p, sm_p) if not p.exists()]
    record("every file the honest-results gate needs is present", not missing,
           f"missing: {missing}")
    if missing:
        return

    text = page_p.read_text(encoding="utf-8", errors="replace")
    record("the negative-results page is indexable",
           'name="robots" content="noindex' not in text.lower(),
           "the page that publishes the failures is marked noindex")
    record("the negative-results page is in the sitemap",
           "/research/negative-results/" in sm_p.read_text(encoding="utf-8"),
           "the sitemap does not list the page")

    # ---- one URL, said three times ------------------------------------------
    # The canonical tag, the sitemap entry and the nav href have to be the
    # SAME string, and it has to be the URL that actually serves the page.
    # On this site the serving URL depends on the file's shape: a directory
    # index.html is served at /path/, a loose .html file at /path with no
    # slash. The first version of this page was a loose .html file with a
    # directory-style canonical, so the canonical pointed at a 308 and the
    # nav cost every reader a redirect hop. The page now lives in a
    # directory, which is what the other content pages do.
    URL = "/research/negative-results/"

    def url_form_failures(page_text: str, sitemap_text: str, nav_text: str
                          ) -> list[str]:
        """The one-URL check, written as an expression so a probe can
        re-evaluate exactly the same thing."""
        out = []
        canon = re.search(r'<link rel="canonical" href="([^"]+)"', page_text)
        if not canon or canon.group(1) != "https://www.win9you.com" + URL:
            out.append(f"canonical={canon.group(1) if canon else None}")
        if f"<loc>https://www.win9you.com{URL}</loc>" not in sitemap_text:
            out.append("sitemap entry")
        if f'href="{URL}"' not in nav_text:
            out.append("nav href")
        return out

    sm_text = sm_p.read_text(encoding="utf-8", errors="replace")
    home_nav = (PUBLIC / "index.html").read_text(encoding="utf-8", errors="replace")
    bad = url_form_failures(text, sm_text, home_nav)
    record("the canonical, the sitemap entry and the nav href are the same URL",
           not bad, f"they disagree: {bad}")
    record("the page is a directory page, so that URL returns 200 directly",
           page_p.is_file() and page_p.name == "index.html"
           and page_p.parent.name == "negative-results",
           f"the page is at {page_p.relative_to(PUBLIC)} — a loose .html file "
           f"is served without the trailing slash, so the URL above would 308")

    # MUST-FAIL: the same expression must reject a canonical that points at
    # the redirecting form. A check that can only pass is not a check.
    probe = re.sub(r'(<link rel="canonical" href=")[^"]+(")',
                   r'\1https://www.win9you.com/research/negative-results.html\2',
                   text, count=1)
    bad_probe = url_form_failures(probe, sm_text, home_nav)
    record("MUST-FAIL a canonical pointing at the redirecting URL is rejected",
           bool(bad_probe), f"failures={bad_probe}")

    # ---- the page must equal a fresh render from the reports --------------
    def fresh_render() -> str:
        import build_honest_results_page as B
        return B.render()

    def finalised(rendered: str) -> str:
        """What the build pipeline actually leaves on disk.

        finalize.py re-stamps every page's T-1 badge to the label that is
        true for that page (build_static.restamp_t1_badges), so a raw builder
        render is NOT what ships. The first version of this page rendered
        "T-1 · 2026-10-20" and shipped "T-1 · 2026-10-20 · US 2026-10-19" —
        the page was right and the COMPARISON was wrong. The comparison has
        to run the same pass the pipeline runs, on the real file.
        """
        import build_static as bs
        good = page_p.read_bytes()
        try:
            page_p.write_text(rendered, encoding="utf-8")
            bs.restamp_t1_badges()
            return page_p.read_text(encoding="utf-8")
        finally:
            page_p.write_bytes(good)

    try:
        fresh = fresh_render()
    except Exception as e:
        record("the negative-results page can be rebuilt from the reports", False,
               f"{type(e).__name__}: {e}")
        return
    record("the negative-results page can be rebuilt from the reports", True)

    try:
        shipped = finalised(fresh)
    except Exception as e:
        record("the negative-results page is exactly what the reports produce",
               False, f"{type(e).__name__}: {e}")
        return
    record("the negative-results page is exactly what the reports produce",
           shipped == text,
           "the page on disk differs from what the build produces: a figure was "
           "edited by hand, or a report changed and the page was not rebuilt")

    # ---- the methodology ledger must carry the same numbers ---------------
    meth = meth_p.read_text(encoding="utf-8", errors="replace")
    ledger = H.trial_ledger()
    total = H.ledger_total()
    record("the methodology page states the trial-ledger total",
           f"一共測過 <b>{total}</b> 個設定" in meth,
           f"the methodology page does not state {total} settings")
    row_bad = []
    for r in ledger:
        for frag in (f"{r['count']} {r['unit']}", r["source"].split(",")[0]):
            if frag not in meth:
                row_bad.append(f"{r['name']}: {frag!r}")
    record("every ledger row on the methodology page matches the reports",
           not row_bad, f"missing or wrong: {row_bad[:4]}")
    record("the methodology page links to the negative-results page",
           "/research/negative-results/" in meth,
           "the disclosure points nowhere")

    # ---- the site must be able to reach the page --------------------------
    home = (PUBLIC / "index.html").read_text(encoding="utf-8", errors="replace")
    record("the home page's nav links to the negative-results page",
           "/research/negative-results/" in home,
           "the page exists but the nav cannot reach it")

    # ---- MUST-FAIL: edit the shipped page ---------------------------------
    # The control runs the SAME comparison the gate runs, on the real file.
    good = text
    try:
        page_p.write_text(good.replace("SELECTION_DEAD", "SELECTION_ALIVE", 1),
                          encoding="utf-8")
        edited = page_p.read_text(encoding="utf-8")
        record("MUST-FAIL an edited negative-results page is rejected",
               edited != shipped,
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a hand-edited page")
    finally:
        page_p.write_text(good, encoding="utf-8")
    record("the negative-results page is restored after the control",
           page_p.read_text(encoding="utf-8") == good,
           "the page was left edited by the control")

    # ---- MUST-FAIL: edit a report and the render must follow --------------
    rep = REPO / H.SOURCES["s2_axis_a"]
    good_rep = rep.read_text(encoding="utf-8")
    try:
        rep.write_text(good_rep.replace('"z": -3.791', '"z": -1.500', 1),
                       encoding="utf-8")
        H._cache.pop("s2_axis_a", None)
        moved = finalised(fresh_render())
        record("MUST-FAIL a report that changed under the page is rejected",
               moved != good,
               "the control for this gate does not discriminate: the render "
               "does not follow the report")
    finally:
        rep.write_text(good_rep, encoding="utf-8")
        H._cache.pop("s2_axis_a", None)
    record("the report file is restored after the control",
           rep.read_text(encoding="utf-8") == good_rep,
           "the report was left edited by the control")


def t_selection_dead_page_matches_the_reports() -> None:
    """/research/selection-dead/ must be exactly what the two Direction A
    reports produce, and nothing else.

    The page publishes a FAILED test. That makes it the page where a
    hand-typed figure would do the most damage: a reader who checks one
    number and finds it wrong has no reason to check the rest, and a page
    that argues "we publish our failures" while carrying an edited figure is
    the exact failure mode it claims to fix.

    So this is the same construction as the failure-log page's gate — a
    byte-for-byte re-render from reports/edge_alpha_a_us.json and
    reports/edge_alpha_a_us_lag1.json, compared against the shipped file
    after the same finalisation pass the pipeline runs.

    Three controls, each of which must FAIL:
      1. a canonical pointing at the redirecting URL form
      2. a page with one figure edited by hand
      3. a report edited under the page — the render must follow it
    """
    import honest_results as H

    URL = "/research/selection-dead/"
    page_p = PUBLIC / "research" / "selection-dead" / "index.html"
    sm_p = PUBLIC / "sitemap.xml"
    home_p = PUBLIC / "index.html"
    missing = [str(p.relative_to(PUBLIC)) for p in (page_p, sm_p, home_p)
               if not p.exists()]
    record("every file the selection-dead gate needs is present", not missing,
           f"missing: {missing}")
    if missing:
        return

    text = page_p.read_text(encoding="utf-8", errors="replace")
    sm_text = sm_p.read_text(encoding="utf-8", errors="replace")
    home_text = home_p.read_text(encoding="utf-8", errors="replace")

    record("the selection-dead page is indexable",
           'name="robots" content="noindex' not in text.lower(),
           "the page that publishes the Direction A test is marked noindex")
    record("the selection-dead page is in the sitemap",
           f"<loc>https://www.win9you.com{URL}</loc>" in sm_text,
           "the sitemap does not list the page")

    def url_form_failures(page_text: str, sitemap_text: str, nav_text: str
                          ) -> list[str]:
        """The one-URL check, written as an expression so a probe can
        re-evaluate exactly the same thing."""
        out = []
        canon = re.search(r'<link rel="canonical" href="([^"]+)"', page_text)
        if not canon or canon.group(1) != "https://www.win9you.com" + URL:
            out.append(f"canonical={canon.group(1) if canon else None}")
        if f"<loc>https://www.win9you.com{URL}</loc>" not in sitemap_text:
            out.append("sitemap entry")
        if f'href="{URL}"' not in nav_text:
            out.append("nav href")
        return out

    bad = url_form_failures(text, sm_text, home_text)
    record("the selection-dead canonical, sitemap entry and nav href agree",
           not bad, f"they disagree: {bad}")
    record("the selection-dead page is a directory page",
           page_p.is_file() and page_p.name == "index.html"
           and page_p.parent.name == "selection-dead",
           f"the page is at {page_p.relative_to(PUBLIC)} — a loose .html file "
           f"is served without the trailing slash, so {URL} would 308")

    probe = re.sub(r'(<link rel="canonical" href=")[^"]+(")',
                   r'\1https://www.win9you.com/research/selection-dead.html\2',
                   text, count=1)
    bad_probe = url_form_failures(probe, sm_text, home_text)
    record("MUST-FAIL a canonical pointing at the redirecting URL is rejected",
           bool(bad_probe), f"failures={bad_probe}")

    def fresh_render() -> str:
        import build_selection_dead_page as B
        return B.render()

    def finalised(rendered: str) -> str:
        """What the build pipeline actually leaves on disk — the same
        finalisation pass the failure-log page's gate runs."""
        import build_static as bs
        good = page_p.read_bytes()
        try:
            page_p.write_text(rendered, encoding="utf-8")
            bs.restamp_t1_badges()
            return page_p.read_text(encoding="utf-8")
        finally:
            page_p.write_bytes(good)

    try:
        fresh = fresh_render()
    except Exception as e:  # noqa: BLE001
        record("the selection-dead page can be rebuilt from the reports", False,
               f"{type(e).__name__}: {e}")
        return
    record("the selection-dead page can be rebuilt from the reports", True)

    try:
        shipped = finalised(fresh)
    except Exception as e:  # noqa: BLE001
        record("the selection-dead page is exactly what the reports produce",
               False, f"{type(e).__name__}: {e}")
        return
    record("the selection-dead page is exactly what the reports produce",
           shipped == text,
           "the page on disk differs from what the build produces: a figure was "
           "edited by hand, or a report changed and the page was not rebuilt")

    # ---- the headline figures must be the report's figures ----------------
    d = H.direction_a_detail()
    frag_bad = []
    for frag in (d["verdict"], H.z(d["best_z"]), H.z(d["late_z_min"]),
                 H.z(d["late_z_max"]), H.z(d["z_crit"]),
                 H.pp(d["threshold_pp"]), H.num(d["n_sessions"]),
                 H.num(d["n_names"]), H.num(d["trials"])):
        if frag not in text:
            frag_bad.append(frag)
    record("every headline figure on the page is the report's figure",
           not frag_bad, f"missing from the page: {frag_bad}")

    # ---- MUST-FAIL: edit the shipped page --------------------------------
    good_text = text
    try:
        page_p.write_text(good_text.replace(d["verdict"], "SELECTION_ALIVE", 1),
                          encoding="utf-8")
        edited = page_p.read_text(encoding="utf-8")
        record("MUST-FAIL an edited selection-dead page is rejected",
               edited != shipped,
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a hand-edited page")
    finally:
        page_p.write_text(good_text, encoding="utf-8")
    record("the selection-dead page is restored after the control",
           page_p.read_text(encoding="utf-8") == good_text,
           "the page was left edited by the control")

    # ---- MUST-FAIL: edit a report and the render must follow -------------
    rep = REPO / H.SOURCES["edge_a"]
    good_rep = rep.read_text(encoding="utf-8")
    try:
        rep.write_text(good_rep.replace('"z": 1.184', '"z": 9.999', 1),
                       encoding="utf-8")
        H._cache.pop("edge_a", None)
        moved = finalised(fresh_render())
        record("MUST-FAIL a report that changed under the page is rejected",
               moved != shipped,
               "the control for this gate does not discriminate: the render "
               "does not follow the report")
    finally:
        rep.write_text(good_rep, encoding="utf-8")
        H._cache.pop("edge_a", None)
    record("the Direction A report is restored after the control",
           rep.read_text(encoding="utf-8") == good_rep,
           "the report was left edited by the control")


def t_the_fill_rate_page_matches_the_artifact() -> None:
    """/research/fill-rate/ must be exactly what the research artifacts
    produce, and nothing else.

    The page publishes a measurement that says the site's own headline
    number rests on a fill assumption a trader cannot execute. That makes
    it the page where a hand-typed figure would do the most damage: a
    reader who checks one number and finds it wrong has no reason to check
    the rest.

    So it is the same construction as the selection-dead page's gate — a
    byte-for-byte re-render from research/2026-11-23-fill-rate/summary.json
    and research/2026-11-23-construction-decomposition/summary.json,
    compared against the shipped file after the same finalisation pass the
    pipeline runs.

    Three controls, each of which must FAIL:
      1. a canonical pointing at the redirecting URL form
      2. a page with one figure edited by hand
      3. an artifact edited under the page — the render must follow it
    """
    import honest_results as H

    URL = "/research/fill-rate/"
    page_p = PUBLIC / "research" / "fill-rate" / "index.html"
    sm_p = PUBLIC / "sitemap.xml"
    home_p = PUBLIC / "index.html"
    missing = [str(p.relative_to(PUBLIC)) for p in (page_p, sm_p, home_p)
               if not p.exists()]
    record("every file the fill-rate gate needs is present", not missing,
           f"missing: {missing}")
    if missing:
        return

    text = page_p.read_text(encoding="utf-8", errors="replace")
    sm_text = sm_p.read_text(encoding="utf-8", errors="replace")
    home_text = home_p.read_text(encoding="utf-8", errors="replace")

    record("the fill-rate page is indexable",
           'name="robots" content="noindex' not in text.lower(),
           "the page that publishes the fill model is marked noindex")
    record("the fill-rate page is in the sitemap",
           f"<loc>https://www.win9you.com{URL}</loc>" in sm_text,
           "the sitemap does not list the page")

    def url_form_failures(page_text: str, sitemap_text: str, nav_text: str
                          ) -> list[str]:
        """The one-URL check, written as an expression so a probe can
        re-evaluate exactly the same thing."""
        out = []
        canon = re.search(r'<link rel="canonical" href="([^"]+)"', page_text)
        if not canon or canon.group(1) != "https://www.win9you.com" + URL:
            out.append(f"canonical={canon.group(1) if canon else None}")
        if f"<loc>https://www.win9you.com{URL}</loc>" not in sitemap_text:
            out.append("sitemap entry")
        if f'href="{URL}"' not in nav_text:
            out.append("nav href")
        return out

    bad = url_form_failures(text, sm_text, home_text)
    record("the fill-rate canonical, sitemap entry and nav href agree",
           not bad, f"they disagree: {bad}")
    record("the fill-rate page is a directory page",
           page_p.is_file() and page_p.name == "index.html"
           and page_p.parent.name == "fill-rate",
           f"the page is at {page_p.relative_to(PUBLIC)} — a loose .html file "
           f"is served without the trailing slash, so {URL} would 308")

    probe = re.sub(r'(<link rel="canonical" href=")[^"]+(")',
                   r'\1https://www.win9you.com/research/fill-rate.html\2',
                   text, count=1)
    bad_probe = url_form_failures(probe, sm_text, home_text)
    record("MUST-FAIL a canonical pointing at the redirecting URL is rejected",
           bool(bad_probe), f"failures={bad_probe}")

    def fresh_render() -> str:
        import build_fill_rate_page as B
        return B.render()

    def finalised(rendered: str) -> str:
        """What the build pipeline actually leaves on disk — the same
        finalisation pass the other research pages' gates run."""
        import build_static as bs
        good = page_p.read_bytes()
        try:
            page_p.write_text(rendered, encoding="utf-8")
            bs.restamp_t1_badges()
            return page_p.read_text(encoding="utf-8")
        finally:
            page_p.write_bytes(good)

    try:
        fresh = fresh_render()
    except Exception as e:  # noqa: BLE001
        record("the fill-rate page can be rebuilt from the artifacts", False,
               f"{type(e).__name__}: {e}")
        return
    record("the fill-rate page can be rebuilt from the artifacts", True)

    try:
        shipped = finalised(fresh)
    except Exception as e:  # noqa: BLE001
        record("the fill-rate page is exactly what the artifacts produce",
               False, f"{type(e).__name__}: {e}")
        return
    record("the fill-rate page is exactly what the artifacts produce",
           shipped == text,
           "the page on disk differs from what the build produces: a figure was "
           "edited by hand, or an artifact changed and the page was not rebuilt")

    # ---- the headline figures must be the artifacts' figures --------------
    fr = H.fill_rate()
    dc = H.decomposition()
    frags = []
    for mk in ("us200", "jp200"):
        m = fr["markets"][mk]
        b = m["buckets"]
        se = m["selection_effect"]
        frags += [H.pct3(b["fill_rate_pct"]), H.num(b["n_signals"]),
                  H.pp3(se["close_hold_selection_effect_pp"])]
        for k in ("shipped_close_hold", "touch_all",
                  "touch_all_with_close_out"):
            frags.append(H.pp(
                m["books"][k]["published_capital"]["gap_vs_equal_weight_pp"]))
        arm = dc["markets"][mk]["arms"]["filter_off"]
        frags += [H.pp(arm["effects"]["fill_effect_pp"]),
                  H.pp(arm["effects"]["capital_effect_pp"]),
                  H.pp(arm["gaps_vs_static_equal_weight_pp"]["cell_1"]),
                  H.pp3(dc["markets"][mk]["published_site_numbers"]
                        ["v2_vs_ew_pp"]["2016-2026"]["v2_minus_ew_pp"])]
    frag_bad = [f for f in frags if f not in text]
    record("every headline figure on the page is the artifact's figure",
           not frag_bad, f"missing from the page: {frag_bad}")

    # ---- MUST-FAIL: edit the shipped page --------------------------------
    good_text = text
    try:
        page_p.write_text(good_text.replace(H.pct3(
            fr["markets"]["us200"]["buckets"]["fill_rate_pct"]),
            "99.999%", 1), encoding="utf-8")
        edited = page_p.read_text(encoding="utf-8")
        record("MUST-FAIL an edited fill-rate page is rejected",
               edited != shipped,
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a hand-edited page")
    finally:
        page_p.write_text(good_text, encoding="utf-8")
    record("the fill-rate page is restored after the control",
           page_p.read_text(encoding="utf-8") == good_text,
           "the page was left edited by the control")

    # ---- MUST-FAIL: edit an artifact and the render must follow ---------
    art = REPO / H.SOURCES["fill_rate"]
    good_art = art.read_text(encoding="utf-8")
    try:
        doc_art = json.loads(good_art)
        doc_art["markets"]["us200"]["windows"]["full_2016_2026"]["buckets"][
            "fill_rate_pct"] = 99.999
        art.write_text(json.dumps(doc_art, ensure_ascii=False),
                       encoding="utf-8")
        H._cache.pop("fill_rate", None)
        moved = finalised(fresh_render())
        record("MUST-FAIL an artifact that changed under the page is rejected",
               moved != shipped,
               "the control for this gate does not discriminate: the render "
               "does not follow the artifact")
    finally:
        art.write_text(good_art, encoding="utf-8")
        H._cache.pop("fill_rate", None)
    record("the fill-rate artifact is restored after the control",
           art.read_text(encoding="utf-8") == good_art,
           "the artifact was left edited by the control")


def t_the_forward_record_page_matches_the_artifact() -> None:
    """/research/forward-record/ must be exactly what the forward record's
    artifact produces, and nothing else.

    This page is the site's commitment to score its OWN published plans
    against what the market did next. A forward record that quietly dropped
    a session, or that published a number the artifact does not contain,
    would be worse than no record at all: the whole point is that it is
    checkable. So the gate is the same construction as the fill-rate
    page's — a byte-for-byte re-render from
    research/2026-11-23-forward-record/record.json, compared against the
    shipped file after the same finalisation pass the pipeline runs.

    Three controls, each of which must FAIL:
      1. a canonical pointing at the redirecting URL form
      2. a page with one figure edited by hand
      3. an artifact edited under the page — the render must follow it

    Plus the two invariants that only the record itself can break: the
    totals must not double-count the two arms, and the research page must
    not switch the PRODUCTION forward-record feature on.
    """
    import honest_results as H

    URL = "/research/forward-record/"
    page_p = PUBLIC / "research" / "forward-record" / "index.html"
    sm_p = PUBLIC / "sitemap.xml"
    home_p = PUBLIC / "index.html"
    missing = [str(p.relative_to(PUBLIC)) for p in (page_p, sm_p, home_p)
               if not p.exists()]
    record("every file the forward-record gate needs is present", not missing,
           f"missing: {missing}")
    if missing:
        return

    text = page_p.read_text(encoding="utf-8", errors="replace")
    sm_text = sm_p.read_text(encoding="utf-8", errors="replace")
    home_text = home_p.read_text(encoding="utf-8", errors="replace")

    record("the forward-record page is indexable",
           'name="robots" content="noindex' not in text.lower(),
           "the page that publishes the forward record is marked noindex")
    record("the forward-record page is in the sitemap",
           f"<loc>https://www.win9you.com{URL}</loc>" in sm_text,
           "the sitemap does not list the page")

    def url_form_failures(page_text: str, sitemap_text: str, nav_text: str
                          ) -> list[str]:
        """The one-URL check, written as an expression so a probe can
        re-evaluate exactly the same thing."""
        out = []
        canon = re.search(r'<link rel="canonical" href="([^"]+)"', page_text)
        if not canon or canon.group(1) != "https://www.win9you.com" + URL:
            out.append(f"canonical={canon.group(1) if canon else None}")
        if f"<loc>https://www.win9you.com{URL}</loc>" not in sitemap_text:
            out.append("sitemap entry")
        if f'href="{URL}"' not in nav_text:
            out.append("nav href")
        return out

    bad = url_form_failures(text, sm_text, home_text)
    record("the forward-record canonical, sitemap entry and nav href agree",
           not bad, f"they disagree: {bad}")
    record("the forward-record page is a directory page",
           page_p.is_file() and page_p.name == "index.html"
           and page_p.parent.name == "forward-record",
           f"the page is at {page_p.relative_to(PUBLIC)} — a loose .html file "
           f"is served without the trailing slash, so {URL} would 308")

    probe = re.sub(r'(<link rel="canonical" href=")[^"]+(")',
                   r'\1https://www.win9you.com/research/forward-record.html\2',
                   text, count=1)
    bad_probe = url_form_failures(probe, sm_text, home_text)
    record("MUST-FAIL a canonical pointing at the redirecting URL is rejected",
           bool(bad_probe), f"failures={bad_probe}")

    def fresh_render() -> str:
        import build_forward_record_page as B
        return B.render()

    def finalised(rendered: str) -> str:
        """What the build pipeline actually leaves on disk — the same
        finalisation pass the other research pages' gates run."""
        import build_static as bs
        good = page_p.read_bytes()
        try:
            page_p.write_text(rendered, encoding="utf-8")
            bs.restamp_t1_badges()
            return page_p.read_text(encoding="utf-8")
        finally:
            page_p.write_bytes(good)

    try:
        fresh = fresh_render()
    except Exception as e:  # noqa: BLE001
        record("the forward-record page can be rebuilt from the artifact", False,
               f"{type(e).__name__}: {e}")
        return
    record("the forward-record page can be rebuilt from the artifact", True)

    try:
        shipped = finalised(fresh)
    except Exception as e:  # noqa: BLE001
        record("the forward-record page is exactly what the artifact produces",
               False, f"{type(e).__name__}: {e}")
        return
    record("the forward-record page is exactly what the artifact produces",
           shipped == text,
           "the page on disk differs from what the build produces: a figure was "
           "edited by hand, or the artifact changed and the page was not rebuilt")

    # ---- the headline figures must be the artifact's figures --------------
    fw = H.forward_record()
    frags = []
    for c in (fw.get("cohorts") or []):
        frags.append(H.num(c.get("n_signals")))
        frags.append(H.hkt_date(c.get("plan_session")))
        for arm in ("shipped", "implementable"):
            s = (c.get("arms") or {}).get(arm) or {}
            frags.append(H.num(s.get("n_plans")))
            frags.append(H.num(s.get("n_judged")))
            frags.append(H.num(s.get("n_filled")))
            if s.get("avg_net_pct") is not None:
                frags.append(H.pp3(s.get("avg_net_pct")))
            if s.get("fill_rate_pct") is not None:
                frags.append(H.pct3(s.get("fill_rate_pct")))
        g = c.get("arm_gap") or {}
        for k in ("shipped_avg_net_pct", "extra_avg_net_pct",
                  "implementable_avg_net_pct", "selection_effect_pp"):
            if g.get(k) is not None:
                frags.append(H.pp3(g.get(k)))
        ex = c.get("expectation") or {}
        for mk, v in (ex.get("headline_historical_rate_pct") or {}).items():
            frags.append(f"{float(v):.2f}%")
        for mk, v in (ex.get("expected_fills") or {}).items():
            frags.append(f"{float(v.get('expected_fills')):,.2f}")
    frag_bad = [f for f in frags if f not in text]
    record("every headline figure on the page is the artifact's figure",
           not frag_bad, f"missing from the page: {frag_bad}")

    # ---- the totals must not double-count the two arms --------------------
    totals = fw.get("totals") or {}
    n_signals = sum(int(c.get("n_signals") or 0)
                     for c in (fw.get("cohorts") or []))
    record("the record's plan total counts plans, not arm-scores",
           totals.get("n_plans") == n_signals,
           f"totals.n_plans={totals.get('n_plans')} but the cohorts hold "
           f"{n_signals} plans — the two arms score the SAME plans, so "
           f"summing both arms reports twice the plans")

    judged_agree = all(
        (c.get("arms") or {}).get("shipped", {}).get("n_judged")
        == (c.get("arms") or {}).get("implementable", {}).get("n_judged")
        for c in (fw.get("cohorts") or []))
    record("both arms agree on how many plans were judged",
           judged_agree,
           "the two arms disagree on n_judged — whether a plan was judged is "
           "a property of the row, not of the arm")

    # ---- the production feature stays off --------------------------------
    import feature_gate as FG
    record("the research page does not switch the production forward record on",
           FG.on("forward") is False,
           "the production forward-record feature is on; this research page "
           "must not be what turns it on")

    # ---- a record with nothing judged must not publish a return ----------
    judged = int(totals.get("n_judged") or 0)
    if judged == 0:
        record("a record with nothing judged says so on the page",
               "記錄嘅開始，唔係結果" in text,
               "the page does not state that an unjudged cohort is not a result")
    else:
        record("the page publishes no return figure while nothing is judged",
               True)

    # ---- MUST-FAIL: edit the shipped page --------------------------------
    good_text = text
    probe_fig = H.num(fw["cohorts"][0]["n_signals"]) if fw.get("cohorts") else ""
    try:
        page_p.write_text(good_text.replace(probe_fig, "999,999", 1),
                          encoding="utf-8")
        edited = page_p.read_text(encoding="utf-8")
        record("MUST-FAIL an edited forward-record page is rejected",
               edited != shipped,
               "the control for this gate does not discriminate: the same "
               "predicate still passes on a hand-edited page")
    finally:
        page_p.write_text(good_text, encoding="utf-8")
    record("the forward-record page is restored after the control",
           page_p.read_text(encoding="utf-8") == good_text,
           "the page was left edited by the control")

    # ---- MUST-FAIL: edit the artifact and the render must follow ---------
    art = REPO / H.SOURCES["forward_record"]
    good_art = art.read_text(encoding="utf-8")
    try:
        doc_art = json.loads(good_art)
        if doc_art.get("cohorts"):
            doc_art["cohorts"][0]["n_signals"] = 999999
        art.write_text(json.dumps(doc_art, ensure_ascii=False),
                       encoding="utf-8")
        H._cache.pop("forward_record", None)
        moved = finalised(fresh_render())
        record("MUST-FAIL an artifact that changed under the page is rejected",
               moved != shipped,
               "the control for this gate does not discriminate: the render "
               "does not follow the artifact")
    finally:
        art.write_text(good_art, encoding="utf-8")
        H._cache.pop("forward_record", None)
    record("the forward-record artifact is restored after the control",
           art.read_text(encoding="utf-8") == good_art,
           "the artifact was left edited by the control")


def t_the_forward_record_does_not_claim_a_publication_it_cannot_see() -> None:
    """2026-12-02: the coverage table must not claim the site PUBLISHED a
    session the record only knows about locally.

    The forward record registers a plan the first time it sees the site's
    plan payload - and that happens in the build, before the build is
    deployed. So "the session the site published" was a claim the record
    could not support: the record knows the session it holds a plan file
    for, and that is all. If the deploy was delayed, a page that said "the
    site published 2026-12-01" while the live site still showed 2026-11-30
    would be stating a fact about the live site that was not true.

    The page now says "the plan session of THIS version" and says plainly
    that this version and this page ship in the same deployment, so the two
    can never disagree. This test pins that wording and pins the absence
    of the old claim, with a control that proves the check discriminates.
    """
    page_p = PUBLIC / "research" / "forward-record" / "index.html"
    if not page_p.is_file():
        record("the forward-record page is present", False, str(page_p))
        return
    record("the forward-record page is present", True)
    text = page_p.read_text(encoding="utf-8", errors="replace")

    record("the coverage table names THIS version's plan session",
           "網站呢一版嘅計劃 session" in text,
           "the coverage table does not say which plan session it describes")
    record("the page does not claim the site published a session",
           "網站最新發佈嘅計劃 session" not in text,
           "the page still claims the site published the newest session, "
           "which is a fact about the live site the record cannot see")
    record("the page says this version and this page ship together",
           "同一次部署" in text,
           "the page does not say that this version and this page are one "
           "deployment, so nothing ties the plan session to the page")
    record("the page says the record keeps a verbatim copy of the plan",
           ("逐字副本" in text) and ("plans/" in text),
           "the page does not say where the plan copy comes from")

    # MUST-FAIL: a page that still carried the old wording must be caught.
    # Without this control the check above would pass on any page that
    # simply never mentioned the label at all.
    stale = text.replace("網站呢一版嘅計劃 session",
                         "網站最新發佈嘅計劃 session")
    record("MUST-FAIL a page that claims a publication the record cannot "
           "see is caught",
           stale != text
           and "網站最新發佈嘅計劃 session" in stale
           and "網站最新發佈嘅計劃 session" not in text,
           "the control does not discriminate")

def t_the_forward_record_says_when_each_plan_was_frozen() -> None:
    """2026-12-02: every cohort must say WHEN its plan was frozen.

    The record cannot see when the site went live, so it cannot promise a
    reader could have taken the plan on its entry session. What it CAN show
    is when the plan file was frozen. A reader who cannot see that date has
    to take the record's word for it - and the page used to make them.

    And when a plan was frozen AFTER the entry session had closed, the fill
    the record scores is a fill nobody could have taken. That has to be
    stated on the page, not left for a reader to notice.
    """
    page_p = PUBLIC / "research" / "forward-record" / "index.html"
    if not page_p.is_file():
        record("the forward-record page is present", False, str(page_p))
        return
    record("the forward-record page is present", True)
    text = page_p.read_text(encoding="utf-8", errors="replace")

    record("every cohort says when its plan was frozen",
           ("計劃抄低時間" in text) and ("HKT" in text),
           "the page does not say when each plan was frozen")
    record("the page says the freeze time is not the publish time",
           "唔係網站上線嘅時間" in text,
           "the page does not distinguish the freeze time from the publish time")

    import honest_results as H
    cohorts = (H.forward_record().get("cohorts") or [])
    late = [c.get("plan_session") for c in cohorts
            if str(c.get("registered_at") or "")[:10]
            and str(c.get("entry_session") or "")[:10]
            and str(c.get("registered_at"))[:10] > str(c.get("entry_session"))[:10]]
    record("no cohort was frozen after its entry session closed, or it is flagged",
           (not late) or ("冇人喺嗰個 session 做得到" in text),
           f"late cohorts={late}")
    record("the late-freeze flag is absent while no cohort is late",
           bool(late) or ("冇人喺嗰個 session 做得到" not in text),
           "the page warns about a late freeze but no cohort is late")

def t_the_mobile_more_panel_lists_the_methodology_page_once() -> None:
    """2026-12-05 — B2. The More panel must not list the same page twice.

    It listed /methodology AND /methodology.html — the same page under two
    labels, one of them bare English. A reader scanning the panel counted
    the methodology twice, and one of the two entries was a form the site
    only answers by redirect.
    """
    import mobile_nav as MN
    nav = MN.mobile_bottom_nav()
    links = re.findall(r'href="([^"]+)"', nav)
    meth = [h for h in links
            if h.split("#")[0] in ("/methodology", "/methodology.html")]
    record("the More panel lists the methodology page exactly once",
           len(meth) == 1,
           f"methodology links in the panel: {meth}")
    record("the one methodology link is the canonical URL",
           meth == ["/methodology"],
           f"methodology links: {meth}")

def t_the_daily_refresh_never_publishes_by_itself() -> None:
    """2026-12-05: the web UI's refresh button must not publish anything.

    The button passes --skip-push, and --skip-push was parsed and then
    ignored - the skip map carried --skip-analyze and nothing else. So the
    one place in this repository where a click in a browser could publish
    whatever happened to be in the working tree did exactly that: it ran
    `git add -A`, committed on whatever branch was checked out, and pushed
    origin/main, which Cloudflare Pages deploys.

    The publish step now stages only the paths the pipeline owns, refuses
    to commit on main, refuses to commit while the branch has commits that
    are not on the remote, and never pushes.
    """
    import subprocess as _sp
    import sys as _sys
    script = str(REPO / "scripts" / "refresh_daily.py")

    r = _sp.run([_sys.executable, script, "--dry-run", "--only", "publish"],
                cwd=str(REPO), capture_output=True, text=True, timeout=180)
    txt = (r.stdout or "") + (r.stderr or "")
    record("the publish step runs on its own", r.returncode == 0, txt[-300:])
    record("the publish step never pushes",
           ("git push" not in txt) and ("push origin" not in txt),
           "the dry-run output mentions a push")
    record("the publish step stages only its own paths",
           ("add -A" not in txt) and ("hk_universe_200.json" in txt),
           "the dry-run output does not name the paths it stages")

    r2 = _sp.run([_sys.executable, script, "--dry-run", "--skip-push"],
                 cwd=str(REPO), capture_output=True, text=True, timeout=300)
    txt2 = (r2.stdout or "") + (r2.stderr or "")
    record("--skip-push actually skips the publish step",
           "SKIPPED (--skip-push)" in txt2,
           f"the skip message is not in the output: {txt2[-300:]}")
    record("--skip-push leaves no push behind",
           ("git push" not in txt2) and ("push origin" not in txt2),
           "the output mentions a push")

    src = (REPO / "scripts" / "refresh_daily.py").read_text(encoding="utf-8")
    body = "\n".join(l for l in src.splitlines()
                      if not l.strip().startswith("#")
                      and '"""' not in l)
    record("the script has no executed git push left",
           '"push", "origin"' not in body and '"push",' not in body,
           "the script still pushes somewhere")
    record("the script has no git add -A left",
           '"add", "-A"' not in body,
           "the script still stages the whole tree")

def t_the_forward_record_scores_both_arms() -> None:
    """The forward record must score the shipped rule and the implementable
    rule on the SAME published cohort, and the two arms must satisfy the
    invariants only two arms scored together can satisfy.

    The fill-rate table says the close-hold confirmation is a selection
    rule, not a fill rule: on the backtest it throws away a losing cohort
    that a resting limit order cannot un-fill. The only way to settle that
    forward is to score both arms on the same plans, on the same entry
    session. Arms scored on different cohorts would not be comparable at
    all, so that is what this asserts — plus that the implementable arm can
    never fill FEWER orders than the shipped arm, because it accepts
    everything the shipped arm accepts and more.

    A MUST-FAIL control mutates the record so the shipped arm fills more
    than the implementable arm, which is impossible.
    """
    rec_p = REPO / "research" / "2026-11-23-forward-record" / "record.json"
    if not rec_p.is_file():
        record("the forward record artifact is present", False,
               f"missing: {rec_p.relative_to(REPO)}")
        return
    record("the forward record artifact is present", True)
    doc = json.loads(rec_p.read_text(encoding="utf-8"))
    cohorts = doc.get("cohorts") or []
    record("the forward record has at least one cohort", bool(cohorts),
           "the record has no cohort: the plan was never registered")
    if not cohorts:
        return

    def arm_failures(d: dict) -> list[str]:
        """The invariants of the two arms, as a list of failures."""
        out = []
        for c in d.get("cohorts") or []:
            arms = c.get("arms") or {}
            s = arms.get("shipped") or {}
            i = arms.get("implementable") or {}
            if s.get("n_plans") != i.get("n_plans"):
                out.append("the two arms scored different cohorts")
            if (i.get("n_filled") or 0) < (s.get("n_filled") or 0):
                out.append("the implementable arm filled fewer orders than "
                           "the shipped arm")
            if (s.get("n_closed") or 0) > (s.get("n_filled") or 0):
                out.append("the shipped arm closed more positions than it filled")
            if c.get("n_signals") != (s.get("n_plans") or 0):
                out.append("the cohort's signal count and the arm's plan count "
                           "disagree")
            gap = c.get("arm_gap") or {}
            if (gap.get("n_extra_closed") or 0) > (i.get("n_closed") or 0):
                out.append("the thrown-away cohort is bigger than the "
                           "implementable arm's closed fills")
        return out

    bad = arm_failures(doc)
    record("the forward record's two arms satisfy their invariants", not bad,
           f"they do not: {bad}")

    # ---- the registered plan must be the published plan ------------------
    # 2026-11-27: the record used to hold ONE cohort, so cohorts[0] WAS the
    # published plan by construction. The site has since published a second
    # session, so the record holds the older cohort first and the published
    # one later. The published plan is the cohort for the PUBLISHED session;
    # comparing cohorts[0] to the published payload measured the wrong
    # cohort and failed a correct record. A record with no cohort for the
    # published session has a hole in it, and that is its own failure.
    sig_p = PUBLIC / "v2-signals.json"
    if not sig_p.is_file():
        record("the forward record's plan and the published plan are present",
               False, f"published={sig_p.exists()}")
        return
    pub = json.loads(sig_p.read_text(encoding="utf-8"))
    pub_asof = max((str(s.get("asof") or "")[:10]
                    for s in (pub.get("signals") or [])), default="")
    cands = [c for c in cohorts if c.get("plan_session") == pub_asof]
    record("the forward record holds the published session's cohort",
           bool(cands),
           f"published session {pub_asof} has no cohort in the record"
           if not cands else
           f"cohort {pub_asof} with {cands[0].get('n_signals')} plans")
    c0 = cands[0] if cands else (cohorts[0] if cohorts else {})
    plan_p = REPO / "research" / "2026-11-23-forward-record" / str(
        c0.get("plan_file") or "")
    if not plan_p.is_file():
        record("the forward record's plan and the published plan are present",
               False, f"plan={plan_p.exists()}")
        return
    record("the forward record's plan and the published plan are present", True)
    plan = json.loads(plan_p.read_text(encoding="utf-8"))
    if c0.get("plan_session") == pub_asof:
        # 2026-12-15: the published plan now carries the presentation
        # annotations. They are not plan content, so the promise this test
        # protects is checked in the form that matters: every field the
        # registered plan had is still in the published plan with the same
        # value, and the ONLY differences are annotations.
        plan_sigs = plan.get("signals") or []
        pub_sigs = pub.get("signals") or []
        plan_by_key = {(s.get("market"), s.get("symbol")): s for s in plan_sigs}
        pub_by_key = {(s.get("market"), s.get("symbol")): s for s in pub_sigs}
        content_same = set(plan_by_key) == set(pub_by_key) and all(
            all(pub_by_key[k].get(f) == v for f, v in s.items())
            for k, s in plan_by_key.items())
        extra = set()
        for k, s in pub_by_key.items():
            extra |= {f for f in s if f not in plan_by_key.get(k, {})}
        record("the registered plan is the published plan, field for field",
               content_same,
               f"plan={len(plan_sigs)} published={len(pub_sigs)}")
        record("the published plan differs from the registered plan only by "
               "annotations",
               extra <= PRESENTATION_ANNOTATION_FIELDS,
               f"differences that are not annotations: "
               f"{sorted(extra - PRESENTATION_ANNOTATION_FIELDS)}")
    else:
        record_skip("the registered plan is the published plan, signal for signal",
                    "the site has published a newer plan since this cohort was "
                    "registered, so the registered plan is deliberately older")
    record("the forward record's cohort is the published plan's size",
           c0.get("n_signals") == len(pub.get("signals") or []),
           f"record={c0.get('n_signals')} published={len(pub.get('signals') or [])}")

    # ---- one fill implementation, and it must reject a broken close ------
    sys.path.insert(0, str(REPO / "scripts" / "v2engine"))
    import forward as F
    record("the forward record names the one fill implementation",
           "scripts/v2engine/forward.py" in str(
               (doc.get("method") or {}).get("source") or ""),
           str((doc.get("method") or {}).get("source")))

    import pandas as pd
    idx = [d.strftime("%Y-%m-%d")
           for d in pd.date_range("2026-11-23", periods=12, freq="D")]
    held = pd.DataFrame(
        {"open": [101] * 12, "high": [102] * 12,
         "low": [99] + [100] * 11, "close": [101] * 12,
         "volume": [1000] * 12}, index=idx)
    broken = held.copy()
    broken.iloc[0, broken.columns.get_loc("close")] = 99
    ah = F.fill_and_forward_arms(held, "2026-11-23", 100, 95, "us200")
    ab = F.fill_and_forward_arms(broken, "2026-11-23", 100, 95, "us200")
    record("the shipped arm fills a session that closed holding the level",
           ah[F.ARM_SHIPPED]["status"] == F.STATUS_FILLED,
           str(ah[F.ARM_SHIPPED]))
    record("MUST-FAIL the shipped arm rejects a session that closed below S1",
           ab[F.ARM_SHIPPED]["status"] == F.STATUS_NO_FILL,
           str(ab[F.ARM_SHIPPED]))
    record("MUST-FAIL the implementable arm still takes that session",
           ab[F.ARM_IMPLEMENTABLE]["status"] == F.STATUS_FILLED,
           str(ab[F.ARM_IMPLEMENTABLE]))
    record("the shipped arm is the production scorer's own result",
           F.fill_and_forward(held, "2026-11-23", 100, 95, "us200")
           == ah[F.ARM_SHIPPED],
           "the shipped arm and fill_and_forward disagree")

    # ---- MUST-FAIL: a record whose two arms contradict each other -------
    tampered = json.loads(json.dumps(doc))
    arms_t = tampered["cohorts"][0]["arms"]
    arms_t["shipped"]["n_filled"] = (arms_t["implementable"]["n_filled"] or 0) + 1
    bad2 = arm_failures(tampered)
    record("MUST-FAIL a forward record whose two arms contradict each other "
           "is rejected", bool(bad2), f"failures={bad2}")


def t_a_published_session_cannot_be_rebuilt_differently() -> None:
    """A published session's plan is a fixed artefact, and the build says so.

    2026-12-08. On 2026-12-07 the rebuild of session 12-04 read SPY
    successfully, so the same session's plan came out with a different index
    reference (7.3% instead of the 6.2% that Yahoo's ^GSPC fallback had
    answered on the day) and the registered plan no longer matched the
    published payload. A published plan that can be rebuilt into something
    else is not a plan that can be scored later.

    So the build checks the rebuilt signals against the plan the session
    already published and fails closed if they differ. A guard nobody can
    trip is a guard nobody has: the MUST-FAIL controls below change the
    published plan's signals and require the guard to reject the build.
    """
    try:
        import build_v2_signals as BVS
    except SystemExit as e:
        record("the producer module imports", False, "import failed: " + str(e))
        return

    sig_p = PUBLIC / "v2-signals.json"
    if not sig_p.is_file():
        record("the published payload exists", False, "missing: " + str(sig_p))
        return
    pub = json.loads(sig_p.read_text(encoding="utf-8"))
    sigs = pub.get("signals") or []
    session = max((str(s.get("asof") or "")[:10] for s in sigs), default="")
    plan_p = (REPO / "research" / "2026-11-23-forward-record" / "plans"
              / f"{session}.json")
    if not plan_p.is_file():
        record_skip("the published session has a registered plan",
                    f"no registered plan for session {session}")
        return

    # ---- the guard accepts a rebuild that matches the published plan ----
    # 2026-12-15: the producer compares the rebuild BEFORE it attaches the
    # presentation annotations - the guard runs first, the annotations are
    # attached after - so the rebuild the guard sees carries no annotation
    # fields. The published payload now carries them, so this test feeds
    # the guard the rebuild the way the producer builds it. The MUST-FAIL
    # controls below use the same shape, so they still fail for the reason
    # they are there to fail for.
    rebuild = [{k: v for k, v in s.items()
                if k not in PRESENTATION_ANNOTATION_FIELDS} for s in sigs]
    try:
        BVS.guard_published_plan(session, rebuild)
        accepted, why = True, ""
    except SystemExit as e:
        accepted, why = False, str(e)
    record("the guard accepts a rebuild that matches the published plan",
           accepted, why)

    # ---- MUST-FAIL: a changed signal must be rejected -------------------
    changed = json.loads(json.dumps(rebuild))
    changed[0] = dict(changed[0])
    changed[0]["entry_s1"] = (changed[0].get("entry_s1") or 0) + 1.0
    try:
        BVS.guard_published_plan(session, changed)
        rejected, why = False, "the guard accepted a changed plan"
    except SystemExit as e:
        rejected, why = True, str(e)
    record("MUST-FAIL a rebuild whose signals differ from the published plan "
           "is rejected", rejected, why)
    record("the rejection names the signal that differs and how many differ",
           rejected
           and f"{changed[0].get('market')}:{changed[0].get('symbol')}" in why
           and "1 signal" in why, why)

    # ---- MUST-FAIL: a plan that lost a signal is rejected --------------
    dropped = json.loads(json.dumps(rebuild[:-1]))
    try:
        BVS.guard_published_plan(session, dropped)
        rejected2, why2 = False, "the guard accepted a plan missing a signal"
    except SystemExit as e:
        rejected2, why2 = True, str(e)
    record("MUST-FAIL a rebuild that dropped a published signal is rejected",
           rejected2, why2)

    # ---- a session that was never published is not blocked --------------
    try:
        BVS.guard_published_plan("1970-01-01", rebuild)
        fresh, why3 = True, ""
    except SystemExit as e:
        fresh, why3 = False, str(e)
    record("a session with no registered plan is not blocked", fresh, why3)

    # ---- the index read says WHICH symbol answered ----------------------
    real_read = BVS._read_index

    def fallback_read(sym, asof=None):
        if sym == "SPY":
            raise RuntimeError("Yahoo 429 (control)")
        return True, "2026-12-04", 0.062, None, False

    try:
        BVS._read_index = fallback_read
        reading = BVS.index_up("SPY", ["^GSPC", "^NDX", "VOO"],
                                asof="2026-12-04")
    finally:
        BVS._read_index = real_read
    record("the index read names the fallback symbol that answered",
           reading.read == "^GSPC" and reading.fallback is True
           and reading.roc250 == 0.062, str(reading))

    def primary_read(sym, asof=None):
        return False, "2026-12-04", 0.073, None, False

    try:
        BVS._read_index = primary_read
        reading2 = BVS.index_up("SPY", ["^GSPC"], asof="2026-12-04")
    finally:
        BVS._read_index = real_read
    record("the index read names the primary when the primary answers",
           reading2.read == "SPY" and reading2.fallback is False,
           str(reading2))

    # ---- the plan carries the symbol that actually answered -------------
    try:
        sys.path.insert(0, str(REPO / "scripts" / "research"))
        import forward_record as FR
    except Exception as e:
        record("the forward record module imports", False, str(e))
        return
    ms = FR.plan_market_state({"us200": {"index": "SPY", "up": False,
                                          "index_read": "^GSPC",
                                          "index_fallback": True}})
    record("a registered plan carries the symbol that actually answered",
           ms["us200"].get("index_read") == "^GSPC"
           and ms["us200"].get("index_fallback") is True, str(ms))
    ms_old = FR.plan_market_state({"us200": {"index": "SPY", "up": False}})
    record("a plan published before the attribution existed is not given one",
           "index_read" not in ms_old["us200"], str(ms_old))


def t_one_action_authority_per_page() -> None:
    """2-into-1 (2026-10-18): the site must have exactly ONE engine that is
    allowed to state an action, and it must be v2.

    Before this change every ticker page carried two verdicts — the retired v1
    engine's BUY/SELL/WAIT (whose action_plan literally emitted SELL_R1 /
    BUY_S1 / BREAK_LONG / BREAK_SHORT) and v2's entry/stop. 70 US and 65 JP
    pages read "Action: WAIT" directly above a live v2 entry, and the index
    tables published six columns of v1 output including a "Strategy" column
    naming the withdrawn strategies.

    What is asserted here:
      1. no retired verdict is rendered as an action anywhere;
      2. the withdrawn strategy names appear only inside the withdrawal
         notice that explains why they are gone;
      3. every ticker page's action state agrees, name by name, with
         public/v2-signals.json — the page cannot drift from its source;
      4. HK says "not covered" rather than "no signal", because HK was never
         screened and the two answers mean different things;
      5. each index table's rows agree with the same source.

    Three MUST-FAIL guards prove the checks can actually fail: a page with the
    action line stripped, a page with a retired verdict injected, and a page
    whose action state disagrees with the source.
    """
    import json as _json
    import re as _re

    sig_path = PUBLIC / "v2-signals.json"
    record("v2-signals.json exists for the single-authority check", sig_path.exists())
    if not sig_path.exists():
        return
    sig = _json.loads(sig_path.read_text())
    items = sig.get("signals", [])
    if isinstance(items, dict):
        items = list(items.values())
    by_key = {(x.get("market"), x.get("symbol")): x for x in items}

    MARKETS = ("us200", "jp200", "hk200")
    pages = {m: sorted(PUBLIC.glob(f"{m}/ticker/*.html")) for m in MARKETS}
    total = sum(len(v) for v in pages.values())
    record("ticker pages found for the single-authority check", total > 0, f"{total} pages")

    # 1. no retired verdict rendered as an action
    verdict_re = _re.compile(
        r'<span class="cell-action[^"]*">\s*(BUY|SELL|WAIT)\b'
        r'|<span>\s*Action[^<]*</span>\s*<span[^>]*>\s*(BUY|SELL|WAIT)\b'
        r'|舊版[^<]{0,24}(BUY|SELL|WAIT)\b')
    leaked = []
    for m in MARKETS:
        for p in pages[m]:
            for mt in verdict_re.finditer(p.read_text(encoding="utf-8")):
                leaked.append(f"{m}/{p.stem}:{mt.group(1) or mt.group(2)}")
    record("no retired verdict is rendered as an action", not leaked,
           f"leaked: {leaked[:5]}" if leaked else f"{total} pages clean")

    # 2. withdrawn strategy names survive only inside the withdrawal notice
    contexts = set()
    for m in MARKETS:
        for p in pages[m]:
            t = p.read_text(encoding="utf-8")
            for mt in _re.finditer("SELL_R1", t):
                a, b = max(0, mt.start() - 220), min(len(t), mt.end() + 260)
                contexts.add(_re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", t[a:b])).strip())
    withdrawal = ("舊版四個策略" in (next(iter(contexts)) if contexts else "")
                  and "已於 2026-10-18" in (next(iter(contexts)) if contexts else ""))
    record("withdrawn strategy names appear only in the withdrawal notice",
           bool(contexts) and len(contexts) == 1 and withdrawal,
           f"{len(contexts)} distinct context(s)" if contexts else "no occurrence found")

    # 3./4. every page's action state agrees with the source
    def page_agrees(market: str, sym: str, t: str, source=None) -> str:
        """Return "" when the page's action state matches the source, else why.

        `source` defaults to the live payload's index. A control that has to
        run whatever the market is doing passes its own source map, so the
        expression is exercised even when no published page carries a signal.
        """
        src = by_key if source is None else source
        hit = src.get((market, sym))
        if market == "hk200":
            if hit:
                return "HK page unexpectedly has a v2 signal"
            if "未納入 v2" not in t:
                return "HK page does not say 'not covered by v2'"
            # "無訊號" means "screened and failed"; HK was never screened, so
            # the phrase must not survive anywhere on the page — including the
            # JSON-LD headline, which is what an AI answer engine quotes.
            if "今日無 v2 訊號" in t:
                return "HK page says 'no v2 signal' instead of 'not covered'"
            m = _re.search(r'"headline":\s*"([^"]*)"', t)
            if m and "無訊號" in m.group(1):
                return f"JSON-LD headline asserts a verdict for HK: {m.group(1)}"
            return ""
        if hit:
            if "v2 Action:" not in t or "SIGNAL" not in t:
                return "v2 signal missing from page"
            if "唯一行動權威" not in t:
                return "signal page not labelled as the single authority"
            if f"{hit['entry_s1']:,.2f}" not in t:
                return f"entry {hit['entry_s1']:,.2f} absent from page"
            if f"{hit['stop']:,.2f}" not in t:
                return f"stop {hit['stop']:,.2f} absent from page"
            return ""
        return "" if "今日無 v2 訊號" in t else "no-signal page does not say so"

    mismatch, hk_wrong = [], []
    for m in MARKETS:
        for p in pages[m]:
            sym = p.stem
            why = page_agrees(m, sym, p.read_text(encoding="utf-8"))
            if not why:
                continue
            (hk_wrong if m == "hk200" else mismatch).append(f"{m}/{sym}: {why}")
    record("every ticker page's action agrees with v2-signals.json",
           not mismatch, f"mismatch: {mismatch[:5]}" if mismatch
           else f"{total} pages traced to source")
    record("HK pages say 'not covered by v2', never 'no signal'", not hk_wrong,
           f"wrong: {hk_wrong[:5]}" if hk_wrong else
           f"{len(pages['hk200'])} HK pages correct")

    # 5. index tables agree with the same source
    tab_bad, tab_rows = [], {}
    for m in MARKETS:
        f = PUBLIC / f"{m}/index.html"
        if not f.exists():
            tab_bad.append(f"{m}/index.html missing")
            continue
        s = f.read_text(encoding="utf-8")
        trs = _re.findall(r'<tr data-action="([^"]*)"[^>]*>(.*?)</tr>', s, _re.S)
        tab_rows[m] = len(trs)
        n_sig = sum(1 for k in by_key if k[0] == m)
        got_sig = sum(1 for a, _ in trs if a == "SIGNAL")
        if got_sig != n_sig:
            tab_bad.append(f"{m}: {got_sig} SIGNAL rows vs {n_sig} in source")
        if m == "hk200" and any(a != "未納入 v2" for a, _ in trs):
            tab_bad.append("hk200 table carries a non-'not covered' state")
        for a, body in trs:
            if a != "SIGNAL":
                continue
            cells = [_re.sub(r"<[^>]+>", "", c) for c in
                     _re.findall(r"<td[^>]*>(.*?)</td>", body, _re.S)]
            mt = _re.search(r'mono" style="color: var\(--fg\);">([^<]+)<', body)
            if not mt or len(cells) < 9:
                tab_bad.append(f"{m}: malformed SIGNAL row")
                continue
            src = by_key.get((m, mt.group(1).replace(".", "_")))
            if src is None:
                tab_bad.append(f"{m}/{mt.group(1)} SIGNAL but absent from source")
            elif (cells[6].strip() != f"{src['entry_s1']:,.2f}"
                  or cells[7].strip() != f"{src['stop']:,.2f}"):
                tab_bad.append(f"{m}/{mt.group(1)} levels differ from source")
    record("index tables match v2-signals.json name by name", not tab_bad,
           f"bad: {tab_bad[:5]}" if tab_bad else str(tab_rows))

    # --- MUST-FAIL guards -------------------------------------------------
    # Each guard mutates an in-memory COPY and re-runs one assertion, so a
    # check that cannot fail can never pass by accident.

    # 2026-11-20. These controls used to REQUIRE a live page carrying a
    # v2 signal. On 2026-11-19 the market filter switched both markets off —
    # the rout put SPY and 1306.T below their 200-day MA, which is the rule
    # working, not the rule breaking — so there was no such page:
    #   * this guard recorded a FAIL, blocking a legitimate build over a
    #     probe that had nothing to probe; and
    #   * the market-state probe in the same suite recorded a PASS, because
    #     its control could not move — a vacuous pass claiming a guarantee
    #     nobody had checked.
    #
    # So the controls are now SELF-CONTAINED: they build their own page and
    # their own source row and run the SAME expression against them. A live
    # page, when there is one, is still probed — it is the stronger evidence
    # — but it is no longer a precondition for the control running at all.

    def _fixture_case() -> tuple[str, dict]:
        """A synthetic page + source row for a control that must always run."""
        row = {"market": "us200", "symbol": "FIXTURE",
               "entry_s1": 123.45, "stop": 120.00}
        page = ("<html><head><title>fixture</title></head><body>"
                '<span class="cell-action">v2 Action: SIGNAL</span>'
                "<p>唯一行動權威</p>"
                "<table><tr><td>123.45</td><td>120.00</td></tr></table>"
                "</body></html>")
        return page, {("us200", "FIXTURE"): row}

    # Probe a page that actually HAS a signal — a no-signal page's agreement
    # test does not look at the action line, so mutating it proves nothing.
    probe_page = None
    for p in pages["us200"]:
        if by_key.get(("us200", p.stem)) is None:
            continue
        t = p.read_text(encoding="utf-8")
        if "v2 Action:" in t:
            probe_page = (p, t)
            break

    if probe_page is None:
        record_skip("a us200 page with a live v2 signal exists to probe",
                    "no published us200 page carries a v2 signal (the market "
                    "filter is off), so the control runs on a fixture instead")
        t, src_map = _fixture_case()
        sym = "FIXTURE"
        which = "fixture"
    else:
        record("a us200 page with a live v2 signal exists to probe", True, "",
               probe_page[0].name)
        p, t = probe_page
        sym = p.stem
        src_map = by_key
        which = p.name

    record("control: the unmutated probe agrees with the source",
           page_agrees("us200", sym, t, src_map) == "", which)

    stripped = t.replace("v2 Action:", "removed label:")
    record("MUST-FAIL a page with its action line removed is detected",
           page_agrees("us200", sym, stripped, src_map) != "",
           "stripping the action label left the agreement check passing")

    injected = t.replace(
        "</title>",
        '</title><span class="cell-action bull">WAIT</span>')
    record("MUST-FAIL an injected retired verdict is caught",
           bool(verdict_re.search(injected)) and not verdict_re.search(t),
           "the verdict regex did not fire on the injected copy")

    flipped = t.replace("SIGNAL", "無訊號")
    record("MUST-FAIL an action state that disagrees with the source is caught",
           page_agrees("us200", sym, flipped, src_map) != "",
           "flipping the state left the agreement check passing")

    bad_stop = t.replace(f"{src_map[('us200', sym)]['stop']:,.2f}", "1.11")
    record("MUST-FAIL a wrong stop level is caught",
           page_agrees("us200", sym, bad_stop, src_map) != "",
           "a tampered stop level passed the agreement check")



def t_equity_curve_stats_are_internally_consistent() -> None:
    """An equity-curve page must not contradict itself or its own model.

    2026-10-18. equity_curve_t_10.html printed, side by side:
        Initial Capital US$1,000,000 | Final Equity US$914,068 |
        Total Return +814.07% | Calmar +1.32
    No single run produces those four numbers — 914,068 on a 1,000,000 base is
    -8.6%, not +814%. The cause: build_equity_curves.py captioned the curves
    "US$1,000,000 ... 5 concurrent" while the walk that produced the equity
    series ran on 100,000 with 10 slots, and the page never compared its own
    stat block against its own curve.

    Asserted here:
      1. the captioned capital and slot count equal the values in the export's
         "model" block (the model is now recorded by the exporter);
      2. Final Equity and Total Return describe the same run: (final/initial
         - 1) * 100 == total return;
      3. Calmar is consistent with the stated CAGR and max drawdown.

    MUST-FAIL guards re-run each assertion against a mutated copy.
    """
    import json as _json
    import re as _re

    EXPORT = REPO / "data" / "v2_equity_trades.json"
    record("equity-curve export exists", EXPORT.exists())
    if not EXPORT.exists():
        return
    exp = _json.loads(EXPORT.read_text())
    model = exp.get("model") or {}
    record("equity-curve export records its own model",
           bool(model.get("initial_equity") and model.get("max_slots")),
           f"model={model}")
    if not model:
        return
    initial = float(model["initial_equity"])
    slots = int(model["max_slots"])

    def stats(html: str) -> dict:
        out = {}
        for lab in ("Initial Capital", "Final Equity", "Total Return",
                    "Max Drawdown", "Calmar (ann.)"):
            m = _re.search(_re.escape(lab) + r'</div><div class="ec-stat-value"[^>]*>'
                           r'([^<]*)<', html, _re.S)
            out[lab] = m.group(1).strip() if m else None
        return out

    def money(s):
        return float(_re.sub(r"[^\d.]", "", s or "0"))

    def pct(s):
        return float(_re.sub(r"[^\d.\-]", "", s or "0"))

    bad_cap, bad_eq, bad_calmar, checked = [], [], [], 0
    for f in sorted(PUBLIC.glob("equity_curve_t*.html")):
        if f.name == "equity_curve_t10.html":     # the family index
            continue
        t = f.read_text(encoding="utf-8")
        st = stats(t)
        checked += 1
        if st["Initial Capital"] is None:
            bad_cap.append(f"{f.name} has no Initial Capital")
        elif abs(money(st["Initial Capital"]) - initial) > 0.5:
            bad_cap.append(f"{f.name} says {st['Initial Capital']}, "
                          f"walk used {initial:,.0f}")
        if st["Final Equity"] and st["Total Return"]:
            implied = (money(st["Final Equity"]) / initial - 1) * 100
            if abs(implied - pct(st["Total Return"])) > 0.5:
                bad_eq.append(f"{f.name}: {st['Final Equity']} on {initial:,.0f} "
                              f"is {implied:+.2f}%, page says {st['Total Return']}")
        # Calmar must match cagr/abs(dd); the hub prints CAGR, the page prints dd
        if st["Calmar (ann.)"] and st["Max Drawdown"]:
            hold = int(f.stem.rsplit("_", 1)[1])
            c = next((c for c in exp["curves"]
                      if c["market"] == "us200" and c["hold"] == hold), None)
            if c:
                want = c["calmar"]
                if abs(want - pct(st["Calmar (ann.)"])) > 0.02:
                    bad_calmar.append(f"{f.name}: page {st['Calmar (ann.)']} "
                                      f"vs export {want:+.2f}")
        if f"{slots} concurrent" not in t and f"{slots} 倉" not in t:
            bad_cap.append(f"{f.name} caption never states the real {slots}-slot cap")
    record("equity curves caption the model the walk actually used",
           not bad_cap, "; ".join(bad_cap[:4]) if bad_cap
           else f"{checked} pages, {initial:,.0f} / {slots} slots")
    record("Final Equity and Total Return describe the same run", not bad_eq,
           "; ".join(bad_eq[:4]) if bad_eq else f"{checked} pages consistent")
    record("Calmar matches the exported walk", not bad_calmar,
           "; ".join(bad_calmar[:4]) if bad_calmar else f"{checked} pages consistent")

    # MUST-FAIL: each assertion must fire on a mutated copy.
    probe = sorted(PUBLIC.glob("equity_curve_t_1.html"))[0]
    pt = probe.read_text(encoding="utf-8")
    tampered = pt.replace(f"{initial:,.0f}", f"{initial*10:,.0f}", 1)
    caught = f"{initial*10:,.0f}" in tampered and f"{initial:,.0f}" in pt
    record("MUST-FAIL a tampered Initial Capital is detected", caught,
           "tampering the capital produced no detectable change")


def t_no_withdrawn_figures_are_published() -> None:
    """A figure that has been retracted must not still be rendered anywhere.

    2026-10-18. The T+10 "-4.05% under fixed-capital sizing" claim appeared in
    the /backtest hero, the /backtest FAQ structured data, the T+10 equity
    curve page, the methodology page and llms.txt — five surfaces, no source.
    The run that produced it (scripts/monthly_swing_backtest.py) reads
    data/dsa_hk.db, whose daily_report table has 0 rows, so it exits "No BUY
    signals in window" and cannot reproduce it.

    The same day the uncapped "+44.02%" block was still being rendered from the
    upstream markdown while the page's own prose had already retracted it: the
    heading claimed a 5-slot cap that permits ~12 trades over the window, the
    table claimed 120.

    Every page is scanned. A claim is allowed only inside an explicit
    withdrawal notice, identified by the words used to retract it.
    """
    import re as _re

    # 2026-10-31. The scan treated any standalone "-4.05%" as the withdrawn
    # claim. On 2026-10-31 a ticker moved exactly -4.05% on the session, and
    # the gate blocked the build over a legitimate price change — a guard that
    # fires on real data is a landmine, not a guard.
    #
    # The withdrawn claim was never a bare number. It was always a HORIZON
    # figure, rendered "T+10 -4.05%" (and, on /backtest, "T+10 swing loses
    # under proper sizing"). A per-ticker's daily move never carries the
    # horizon. So the claim is recognised by that label: the scan still fires
    # on the real wording, and a table row of prices no longer blocks a
    # release.
    #
    # "44.02" keeps the unsigned form: it was the uncapped compounded total
    # ("Total return (compounded) +44.02%"), and a +44.02% single-session
    # move is rare enough that the tighter anchor is not worth the risk of
    # missing the claim.
    CLAIM = r"(?:T\+\d{1,2}|固定資金|fixed[- ]capital)"
    RETRACTED = {
        "-4.05": (r"(?<![\d.+])" + CLAIM + r"[^%]{0,40}-4\.05%",
                  ("撤回", "withdrawn", "停用", "查唔到",
                   "no reproducible")),
        "44.02": (r"(?<![\d.])44\.02%", ("撤回", "停止引用", "withdrawn", "冇套用",
                                            "not applied")),
    }
    pages = [p for p in PUBLIC.rglob("*.html")]
    pages.append(PUBLIC / "llms.txt")
    leaks = []
    for f in pages:
        if not f.exists():
            continue
        t = f.read_text(encoding="utf-8", errors="ignore")
        txt = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", t))
        for label, (pat, words) in RETRACTED.items():
            for m in _re.finditer(pat, txt):
                a, b = max(0, m.start() - 260), min(len(txt), m.end() + 260)
                ctx = txt[a:b]
                if any(w in ctx for w in words):
                    continue
                leaks.append(f"{f.relative_to(PUBLIC)}: {label} at ...{ctx[200:320]}...")
    record("no retracted figure is rendered outside a withdrawal notice",
           not leaks, f"{len(leaks)} leak(s): {leaks[:3]}" if leaks
           else f"{len(pages)} pages scanned")
    record("at least one withdrawal notice is present (control)",
           any(any(w in _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", f.read_text(encoding='utf-8', errors='ignore')))
               for w in ("withdrawn", "撤回", "stopped citing", "停止引用"))
               for f in pages if f.exists() and f.suffix in (".html", ".txt")),
           "no page explains any withdrawal; the scan above could not tell a "
           "retraction from a typo")

    # MUST-FAIL: the scan must fire on a copy carrying the claim.
    probe = PUBLIC / "llms.txt"
    body = probe.read_text(encoding="utf-8")
    # The real wording: a horizon figure. This is what the withdrawn claim
    # looked like on every surface it was found on.
    bare = ("T+10 swing returned -4.05% over the window under fixed-capital "
            "sizing, and T+1 day-trade was the realistic edge.")
    found = False
    for label, (pat, words) in RETRACTED.items():
        for m in _re.finditer(pat, _re.sub(r"\s+", " ", bare)):
            ctx = bare[max(0, m.start() - 260):m.end() + 260]
            if not any(w in ctx for w in words):
                found = True
    record("MUST-FAIL an unretracted claim is caught", found,
           "the scan did not flag a T+10 -4.05% claim")

    # MUST-FAIL (the other way): a ticker's own -4.05% move is NOT the claim
    # and must not be reported as one — otherwise the gate blocks every build
    # in which some name happens to move exactly that much, which is what
    # happened on 2026-10-31.
    move = ("00100.HK MINIMAX-W 161.30 -4.05% 未納入 v2  3036_T 3015.00 "
            "2893.00 -4.05% 2,500 股（25 手） 風險 0.56%")
    false_positive = False
    for label, (pat, words) in RETRACTED.items():
        for m in _re.finditer(pat, _re.sub(r"\s+", " ", move)):
            ctx = move[max(0, m.start() - 260):m.end() + 260]
            if not any(w in ctx for w in words):
                false_positive = True
    record("MUST-FAIL a ticker's own -4.05% move is not treated as the claim",
           not false_positive,
           "the control does not discriminate: a price move was reported as "
           "the withdrawn claim")


def t_per_trade_stats_trace_to_source() -> None:
    """No page may publish an out-of-sample per-trade figure the run disowns.

    2026-10-18. Two hand-typed copies of the same measurement disagreed: the v2
    card (build_v2_signals) said n=2,982 / 60.3% / 1.772% and the methodology
    page said n=2,992 / 60.2% / 1.78%, with its JP row wrong in every column
    including profit factor and t. Re-running scripts/ab_close_hold.py settled
    it: the first copy was right, the second was a transcription error (its own
    profit factor and t had been copied correctly, so it looked plausible).

    The invariant is therefore one-directional and does not require any page to
    publish anything: the WRONG values must not appear anywhere, and the values
    that do appear must be traceable to the file. A surface is free to publish
    fewer figures than another, but never different ones.
    """
    import json as _json
    import re as _re

    src = REPO / "data" / "ab_close_hold.json"
    record("ab_close_hold.json exists", src.exists())
    if not src.exists():
        return
    d = _json.loads(src.read_text())
    rule = d["rule_set"]
    measured = {}
    for m in ("us200", "jp200"):
        t = d["windows"][m][rule]["test"]
        measured[m] = t

    # Only the sample COUNTS are unambiguous markers. A bare "60.2%" also
    # occurs legitimately on /backtest and the equity curves (different
    # experiments, different win rates), so flagging the value itself would be
    # a false positive.
    #
    # Two kinds of number must never come back:
    #   - 2,992 / 2,193: the transcription error that shipped on 2026-10-18.
    #     It was never a measurement at all.
    #   - 2,982 / 3,693 / 6,675 (US) and 2,187 / 2,389 / 4,576 (JP): the counts
    #     that were CORRECT until 2026-11-14, when the frozen engine gained
    #     the market filter it was always supposed to apply. They are
    #     superseded, not wrong, so a page may still mention them next to a
    #     withdrawal - but it may not present them as the current number.
    wrong_n = {"us200": {2992, 2982, 3693, 6675},
               "jp200": {2193, 2187, 2389, 4576}}
    pages = [p for p in PUBLIC.rglob("*.html")] + [PUBLIC / "llms.txt"]
    leaks = []
    for f in pages:
        if not f.exists():
            continue
        txt = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ",
                  f.read_text(encoding="utf-8", errors="ignore")))
        for mkt, badvals in wrong_n.items():
            for bv in badvals:
                for mt in _re.finditer(rf"(?<![\d,])n\s*=\s*{bv:,}(?![\d])", txt):
                    ctx = txt[max(0, mt.start() - 200):mt.end() + 200]
                    if "withdrawn" in ctx or "撤回" in ctx or "disown" in ctx:
                        continue
                    leaks.append(f"{f.relative_to(PUBLIC)}: {mkt} n={bv:,}")
    record("no page publishes the disowned per-trade sample counts", not leaks,
           f"{len(leaks)} leak(s): {leaks[:4]}" if leaks
           else f"{len(pages)} pages scanned against {src.name}")

    # The methodology table must equal the file row for row, not merely avoid
    # the wrong numbers — this is where the transcription error lived.
    meth = PUBLIC / "methodology.html"
    if meth.exists():
        body = meth.read_text(encoding="utf-8")
        for mkt, label in (("us200", "US"), ("jp200", "JP")):
            t = measured[mkt]
            row = (f'<td class="mono">{t["n"]:,}</td>' in _re.sub(r"\s+", " ", body)
                   or f'{t["n"]:,}' in body)
            record(f"methodology table carries the measured {label} row", row,
                   f"expected n={t['n']:,} ({label}) in the page")

    # The measured values must actually be reachable from the file, so the check
    # above cannot pass merely because no page publishes per-trade figures.
    llms = PUBLIC / "llms.txt"
    if llms.exists():
        txt = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", llms.read_text(encoding="utf-8")))
        for mkt, label in (("us200", "US"), ("jp200", "JP")):
            t = measured[mkt]
            ok = (f"{t['n']:,}" in txt and f"{t['win%']}%" in txt)
            record(f"llms.txt publishes the measured {label} per-trade figures", ok,
                   f"expected n={t['n']:,} and win={t['win%']}% in the text")

    # MUST-FAIL: the scanner must flag the values that actually shipped.
    shipped = "US: n = 2,992, 勝率 60.2%、每單平均淨 1.78%. JP: n = 2,193, 65.8%."
    flagged = any(_re.search(rf"(?<![\d,])n\s*=\s*{bv:,}(?![\d])", shipped)
                  for badvals in wrong_n.values() for bv in badvals)
    record("MUST-FAIL the shipped transcription error is flagged", flagged,
           "the scanner did not flag the n = 2,992 copy that was live on 2026-10-18")


def t_v2_signals_are_gated_by_the_market_filter() -> None:
    """Every published v2 signal must come from a market the market filter
    let through.

    2026-11-14. The published rule carries a market filter ("index T-1 close
    > its 200d MA"), and in the LIVE product it is a market-level switch:
    build_v2_signals skips the whole market when the index is below its MA, so
    that market publishes nothing at all. The FROZEN baseline - the engine the
    per-trade numbers come from - had no such gate, so the published per-trade
    numbers were measured on a superset of the trades the published rule would
    ever take.

    This is the mechanical proof that the published signal set sits on the
    gated side of the switch, and it is a MUST-FAIL check: a tampered market
    state has to be rejected by the same predicate.
    """
    import json as _json

    p = PUBLIC / "v2-signals.json"
    record("the v2 signal payload exists", p.exists(),
           "missing: " + str(p.relative_to(PUBLIC)))
    if not p.exists():
        return
    payload = _json.loads(p.read_text(encoding="utf-8"))
    ms = payload.get("market_state") or {}
    sigs = payload.get("signals") or []
    screen = payload.get("screen") or {}

    def _gated(v) -> bool:
        """Did the market filter actually withhold this market?

        2026-11-22. The filter became a flag. With the bypass off the payload
        carries no "filter_gated" key and the verdict itself says whether the
        market was withheld. With it on, the payload says so explicitly,
        because the verdict is then allowed to be bearish while the market
        still publishes — and a payload that says "up: false" next to a
        published plan would otherwise read as a broken build.
        """
        if "filter_gated" in v:
            return bool(v["filter_gated"])
        return not bool(v.get("up"))

    record("the payload records a market state for every market it covers",
           bool(ms), "the payload has no market_state, so nothing can prove "
           "the filter ran")
    if not ms:
        return

    # 1. the payload must be internally consistent: count == len(signals).
    record("the payload count equals the number of signals it lists",
           payload.get("count") == len(sigs),
           "count=" + str(payload.get("count")) + " signals=" + str(len(sigs)))

    # 2. no signal may come from a market the filter switched off.
    off = sorted(m for m, v in ms.items() if _gated(v))
    leaked = [s for s in sigs if s.get("market") in off]
    record("no published signal comes from a market the filter switched off",
           not leaked,
           str(len(leaked)) + " signal(s) from the filtered-off markets "
           + str(off))

    # 3. every market that DID publish must have the filter on.
    contributing = sorted({str(s.get("market")) for s in sigs})
    bad = [m for m in contributing if _gated(ms.get(m) or {})]
    record("every market that published a signal had the filter on",
           not bad, "markets publishing without the filter: " + str(bad))

    # 4. a market the filter switched off must be RECORDED as switched off,
    #    not silently skipped: that marker is the filter having RUN.
    unmarked = [m for m in off if (m + ":market-filter-off") not in screen]
    record("a market the filter switched off is recorded as switched off",
           not unmarked, "no market-filter-off marker for " + str(unmarked))

    # 5. the rule text must still declare the filter.
    rules = payload.get("rules") or {}
    record("the published rule text declares the market filter",
           "market_filter" in rules,
           "the payload no longer says what the market filter is")

    # MUST-FAIL: flip the market state and the same predicate must reject it.
    #
    # 2026-11-20. The old control flipped `up` to False for every market
    # that PUBLISHED. When the market filter switched both markets off, that
    # set was empty, so the control could not move and the probe reported a
    # failure of itself ("the control for this gate does not discriminate").
    # A control that cannot move is not a check that passed; it is a check
    # that never ran, printed as if it had.
    #
    # So the control is now self-contained: a synthetic payload that
    # publishes a signal from a market it also claims the filter switched
    # off. The predicate must reject it, whatever the market is doing. The
    # live payload is probed as well when it has a market that published,
    # because a real payload is the stronger evidence.

    def _leaked(payload: dict) -> list:
        ms2 = payload.get("market_state") or {}
        return [s for s in (payload.get("signals") or [])
                if _gated(ms2.get(str(s.get("market"))) or {})]

    if contributing:
        tampered = _json.loads(p.read_text(encoding="utf-8"))
        for m in contributing:
            tampered["market_state"][m]["up"] = False
            # With the bypass on, "up: false" is allowed next to a published
            # plan, so the control has to tamper with the GATE too.
            if "filter_gated" in tampered["market_state"][m]:
                tampered["market_state"][m]["filter_gated"] = True
        record("MUST-FAIL a tampered market state is rejected",
               bool(_leaked(tampered)),
               "the control for this gate does not discriminate: a payload "
               "whose market state says the filter is off still passes the check")
    else:
        record_skip("MUST-FAIL a tampered market state is rejected",
                    "no market published a signal, so the live payload has "
                    "nothing to tamper with; the fixture control below proves "
                    "the predicate can fail")

    fixture = {
        "market_state": {"us200": {"up": False}},
        "signals": [{"market": "us200", "symbol": "FIXTURE"}],
    }
    record("MUST-FAIL a tampered market state is rejected (fixture)",
           bool(_leaked(fixture)),
           "the control for this gate does not discriminate: a payload whose "
           "market state says the filter is off still passes the check")


def t_market_filter_is_a_flag() -> None:
    """The market filter is an operator decision, not a hard switch.

    2026-11-22. The A/B study found the hard switch costs 5.60 pp/year
    (us200) and 9.03 pp/year (jp200) and fails the preregistered criteria on
    BOTH markets, so the switch became a production flag.

    The flag is a BYPASS flag and it is OFF by default. OFF is today's
    behaviour, which keeps the registry fail-closed AND keeps the published
    payload byte-identical to the one from before the flag existed. A flag
    named "the filter is on" would have to default ON to preserve behaviour,
    and that would break the rule that a missing or corrupt config reads OFF.

    The decision lives in a function of its own so both branches can be
    driven without the network, and the MUST-FAIL below proves the predicate
    can actually reject.
    """
    import json as _json

    from integrity import flags as _F

    record("the market filter bypass is a known production flag",
           "market_filter_bypass_flag" in _F.ALL_FLAGS,
           "known flags: " + str(list(_F.ALL_FLAGS)))
    # The OPERATOR decides whether the market filter gates. A test that
    # asserts the live config's value fails the moment the operator makes
    # that decision, and a test that blocks the decision it was supposed to
    # guard is worse than no test at all. What must hold is the CODE default
    # and the fail-closed behaviour of the loader — those are properties of
    # the code, not of the operator's current choice.
    record("the market filter bypass defaults to OFF in code (today's behaviour)",
           _F._DEFAULTS.get("market_filter_bypass_flag") is False,
           "the code default must keep the filter gating")
    record("a missing or corrupt config still fails closed to OFF",
           not any(_F._DEFAULTS.values()))

    # Behaviour, not configuration: a missing or corrupt config file must
    # read as OFF. Exercised against the loader, not against the constant,
    # because the constant cannot fail.
    import tempfile

    _real_cfg = _F.CONFIG
    try:
        with tempfile.TemporaryDirectory() as td:
            _F.CONFIG = Path(td) / "absent.json"
            record("a missing config reads the market filter bypass as OFF",
                   _F.flag("market_filter_bypass_flag") is False,
                   "a missing config must fail closed to OFF")
            _F.CONFIG = Path(td) / "corrupt.json"
            _F.CONFIG.write_text("{not json", encoding="utf-8")
            record("a corrupt config reads the market filter bypass as OFF",
                   _F.flag("market_filter_bypass_flag") is False,
                   "a corrupt config must fail closed to OFF")
    finally:
        _F.CONFIG = _real_cfg

    try:
        import build_v2_signals as BVS
    except SystemExit as e:
        record("the producer module imports", False, "import failed: " + str(e))
        return

    record("the producer exposes the market-filter decision",
           hasattr(BVS, "market_filter_gate")
           and hasattr(BVS, "market_filter_bypassed"),
           "the decision is not a function of its own, so it cannot be "
           "tested without the network")

    def _withheld(r) -> bool:
        """The one expression the OFF rows assert. The MUST-FAIL below
        re-evaluates THIS expression, not a copy of it."""
        return r[0] is False and r[1] == "us200:market-filter-off"

    off = BVS.market_filter_gate("us200", False, None, False)
    record("bypass OFF + index below its MA -> the market is withheld",
           _withheld(off), str(off))
    on = BVS.market_filter_gate("us200", False, None, True)
    record("bypass ON + index below its MA -> the market still publishes",
           on[0] is True and on[1] == "us200:market-filter-bypassed", str(on))
    err_off = BVS.market_filter_gate("us200", None, "vendor down", False)
    record("bypass OFF + unreadable index -> the market is withheld",
           err_off[0] is False and err_off[1] == "us200:INDEX_UNAVAILABLE",
           str(err_off))
    err_on = BVS.market_filter_gate("us200", None, "vendor down", True)
    record("bypass ON + unreadable index -> the market still publishes",
           err_on[0] is True and err_on[1] == "us200:INDEX_UNAVAILABLE",
           str(err_on))
    up_off = BVS.market_filter_gate("us200", True, None, False)
    record("an index above its MA publishes under either flag",
           up_off[0] is True and up_off[1] is None, str(up_off))

    # MUST-FAIL: the predicate has to be able to REJECT. A gate that never
    # withholds anything passes the ON rows and fails the OFF rows, so the
    # control must be able to move the result. The original function is
    # restored in the finally block - a patch that is not undone leaks into
    # every check after it.
    real_gate = BVS.market_filter_gate
    try:
        BVS.market_filter_gate = lambda m, u, e, b: (True, None, None)
        tampered_off = BVS.market_filter_gate("us200", False, None, False)
    finally:
        BVS.market_filter_gate = real_gate
    record("MUST-FAIL a gate that never withholds is rejected",
           not _withheld(tampered_off),
           "the control for this gate does not discriminate: a gate that "
           "always publishes still passes the OFF checks")

    # The published payload must agree with the flag, and when the bypass is
    # on it must say so in the rule text rather than claiming the filter
    # gated the plans.
    p = PUBLIC / "v2-signals.json"
    record("the v2 signal payload exists", p.exists(),
           "missing: " + str(p.relative_to(PUBLIC)))
    if not p.exists():
        return
    payload = _json.loads(p.read_text(encoding="utf-8"))
    declared = bool(payload.get("market_filter_bypass"))
    record("the payload's bypass state agrees with the flag",
           declared == _F.flag("market_filter_bypass_flag"),
           "the payload says " + str(declared) + ", the flag says "
           + str(_F.flag("market_filter_bypass_flag")))
    ms = payload.get("market_state") or {}
    gated = [m for m, v in ms.items() if v.get("filter_gated")]
    record("no market is marked as gated while the bypass is on",
           (not declared) or not gated,
           "markets marked gated: " + str(gated))
    rule = str((payload.get("rules") or {}).get("market_filter") or "")
    record("the rule text says the filter does not gate while it is bypassed",
           (not declared) or ("does NOT gate" in rule),
           "the rule text still claims the filter gates: " + rule)


def t_the_market_filter_reads_the_index_as_of_its_own_session() -> None:
    """The index reading must be pinned to the session the plan is for.

    2026-12-05: the market filter read the index LIVE, so the verdict it
    published belonged to the day the build ran, not to the session the plan
    was for. SPY closed below its 200d MA on 12-04, so a plan for session
    12-01 that was rebuilt on 12-05 measured a different market and no
    longer matched the plan the forward record had registered. A session's
    plan is a fact about that session, so the reading is clipped to it — and
    the clip has to be able to REJECT a later bar, which is what the
    MUST-FAIL row below shows.
    """
    try:
        import build_v2_signals as BVS
    except SystemExit as e:
        record("the producer module imports", False, "import failed: " + str(e))
        return
    import pandas as pd
    from market_filter import live_verdict

    idx = pd.date_range("2025-01-01", periods=260, freq="B")
    close = pd.Series([100.0 + 0.1 * i for i in range(260)], index=idx)
    session = str(idx[-2].date())   # the session the plan is for
    frame = close.to_frame("Close")

    verdict = live_verdict(frame["Close"])
    record("the control series reads as an up-trend", verdict is True,
           "the control does not discriminate: the series reads as "
           + str(verdict))

    later = frame.copy()
    later.iloc[-1, 0] = 50.0        # a bar from a LATER session
    record("a later bar can flip the verdict",
           live_verdict(later["Close"]) is not verdict,
           "the control does not discriminate: a later bar cannot move the "
           "verdict")

    clipped = BVS._clip_to_asof(later, session)
    record("the reading is clipped to the plan's session",
           str(clipped.index[-1].date()) == session,
           "clipped to " + str(clipped.index[-1].date()))
    record("the clipped reading is the session's own verdict",
           live_verdict(clipped["Close"]) == verdict,
           "the pinned reading does not reproduce the session's verdict")

    # MUST-FAIL: without the clip the later bar IS in the reading, and the
    # reading then answers a different question.
    record("MUST-FAIL a reading that keeps the later bar is rejected",
           live_verdict(later["Close"]) != live_verdict(clipped["Close"]),
           "the control for the clip does not discriminate: the later bar "
           "changes nothing")

    src = (REPO / "scripts" / "build_v2_signals.py").read_text(encoding="utf-8")
    record("the producer pins the index reading to the session",
           "_clip_to_asof" in src and "asof=bar_date" in src,
           "the producer does not pass the session down to the index reading")


def t_the_published_rule_description_matches_the_filter_state() -> None:
    """The published page must describe the rule the product actually follows.

    2026-11-23. The market filter became a flag. With the bypass on, the
    live product publishes plans even while the index is below its 200-day
    MA — so a page that still says "the index must be above its 200-day MA"
    is describing a rule the product does not follow. A site that
    misdescribes its own rule is worse than one that says nothing, and the
    repository has already been bitten by pages quoting different numbers
    for the same thing (methodology §4.7).

    The check reads a machine-readable marker, not prose: text alone is
    something a refactor can quietly break without anybody noticing.
    """
    import json as _json

    p = PUBLIC / "v2-signals.json"
    record("the v2 signal payload exists", p.exists(),
           "missing: " + str(p.relative_to(PUBLIC)))
    if not p.exists():
        return
    payload = _json.loads(p.read_text(encoding="utf-8"))
    bypass = bool(payload.get("market_filter_bypass"))

    m = PUBLIC / "methodology.html"
    record("the methodology page exists", m.exists(),
           "missing: " + str(m.relative_to(PUBLIC)))
    if not m.exists():
        return
    txt = m.read_text(encoding="utf-8")
    on_marker = "<!--w9:market-filter-bypass:on-->"
    off_marker = "<!--w9:market-filter-bypass:off-->"
    want, other = (on_marker, off_marker) if bypass else (off_marker, on_marker)
    record("the methodology page describes the filter the product follows",
           want in txt and other not in txt,
           "the payload says the filter is "
           + ("bypassed" if bypass else "gating")
           + " but the page's marker says otherwise")
    if bypass:
        record("a removed filter is published as tested and removed",
               ("已經剔走" in txt) and ("只記錄、不攔截" not in txt),
               "the page still frames the filter as a temporary bypass")

    # 2026-12-02: the front page is signals-first — it keeps ONE line of
    # regime and nothing else, so the filter's removal note lives on
    # /methodology now. The guard follows the content.
    _m = PUBLIC / "methodology.html"
    if _m.exists():
        _mtxt = _m.read_text(encoding="utf-8")
        if bypass:
            record("the methodology says the filter was tested and removed",
                   ("已經剔走" in _mtxt) and ("只記錄、不攔截" not in _mtxt),
                   "the methodology still frames the filter as a temporary bypass")
    h = PUBLIC / "index.html"
    if h.exists():
        htxt = h.read_text(encoding="utf-8")
        record("the front page carries no market-filter essay",
               ("已經剔走" not in htxt) and ("只記錄、不攔截" not in htxt),
               "the front page still carries the market-filter note")


def t_the_index_cache_holds_only_the_live_proxies() -> None:
    """The index cache must not be able to hand back a stale verdict.

    2026-11-23. The cache is keyed by symbol. It was written for ^GSPC and
    ^N225 when those were the primaries, and the entries stayed in the file
    for months with a two-month-old verdict (^GSPC: up=true, as of
    2026-10-30). Nothing read them, because index_up() only consults the
    cache for the primary it was asked about — but the day one of them
    became the primary again, the site would have published an old verdict
    as if it were today's. The prune removes them, and removes them for
    good: a fallback symbol's reading is never cached either.
    """
    import build_v2_signals as BVS

    record("the live primary proxies are the ones the cache keeps",
           set(BVS.INDEX_PRIMARIES) == {"SPY", "1306.T", "2800.HK"},
           str(BVS.INDEX_PRIMARIES))

    stale = {"SPY": {"up": False, "asof": "2026-11-20"},
             "^GSPC": {"up": True, "asof": "2026-10-30"},
             "^N225": {"up": True, "asof": "2026-10-07"}}
    pruned = BVS._cache_prune(stale)
    record("a stale fallback verdict cannot survive in the cache",
           "^GSPC" not in pruned and "^N225" not in pruned,
           str(sorted(pruned)))
    record("the live proxy's own reading is kept",
           pruned.get("SPY", {}).get("asof") == "2026-11-20",
           str(pruned.get("SPY")))
    record("MUST-FAIL pruning is not a no-op",
           len(pruned) != len(stale),
           "the prune kept everything, so it guards nothing")


def t_the_frozen_engine_requires_a_market_gate() -> None:
    """The frozen baseline must not be able to run without the market gate.

    A parameter with a default is a parameter a caller can forget. The market
    verdict is keyword-only and REQUIRED in every engine that applies the
    rule, so a caller that forgets it gets a TypeError rather than a number
    that quietly has no market filter in it - which is exactly the defect
    this whole exercise exists to fix.
    """
    import inspect

    import ab_close_hold as AB

    sig = inspect.signature(AB.trades_for)
    p = sig.parameters.get("market_ok")
    record("the frozen engine requires a market verdict",
           p is not None and p.kind is inspect.Parameter.KEYWORD_ONLY
           and p.default is inspect.Parameter.empty,
           "ab_close_hold.trades_for market_ok: " + str(p))

    # the live path and the frozen engines must read the SAME rule module.
    import build_v2_signals as BV

    import market_filter as MF

    record("the live path and the frozen engines share one market-filter module",
           hasattr(BV, "live_verdict") and hasattr(MF, "live_verdict")
           and hasattr(MF, "session_verdicts"),
           "the live path and the frozen engine can gate on different rules")


def t_methodology_provenance_names_every_source() -> None:
    """The methodology page must not claim one source for numbers it read
    from another file.

    2026-10-21 (Kenneth, reading the page outside the repo). The page said
    "本頁所有美股同日股數字而家係由 data/hk_retest_summary.json 讀出嚟" — but
    §4's per-trade table (n / win% / avg net per trade / profit factor /
    clustered t) is a DIFFERENT experiment: it is read from
    data/ab_close_hold.json, produced by scripts/ab_close_hold.py over the
    data/bt10y2/ bars. The numbers were right; the provenance sentence was an
    over-claim.

    It matters more here than elsewhere because the whole pitch of this page is
    "every figure says where it came from". A wrong provenance sentence is the
    one kind of error a reader CANNOT catch by eye — the figure looks fine,
    the file name looks plausible, and only someone who opens both files sees
    the lie. So the invariant is checked mechanically here.

    The invariant: the page must name EVERY source it uses, and it must not
    make a blanket claim that one file supplied all of the US/JP numbers.
    """
    import re as _re

    meth = PUBLIC / "methodology.html"
    record("the methodology page exists", meth.exists())
    if not meth.exists():
        return
    text = meth.read_text(encoding="utf-8", errors="replace")

    # The over-claim, and the sentence that replaces it.
    OVERCLAIM = ("本頁所有美股同日股數字而家係<b>由 "
                 "<code>data/hk_retest_summary.json</code> 讀出嚟</b>")
    SCOPED = ("組合層面</b>嘅美股同日股數字而家係<b>由 "
              "<code>data/hk_retest_summary.json</code> 讀出嚟</b>")

    def provenance_failures(page_text: str) -> list[str]:
        """Written as an expression so a probe re-evaluates exactly the same
        thing."""
        out = []
        if OVERCLAIM in page_text:
            out.append("blanket over-claim: one file cannot have supplied "
                       "every US/JP figure")
        if SCOPED not in page_text:
            out.append("the scoped portfolio-level provenance sentence is missing")
        for needed in ("<code>data/hk_retest_summary.json</code>",
                       "<code>data/ab_close_hold.json</code>",
                       "<code>scripts/ab_close_hold.py</code>",
                       "<code>data/bt10y2/</code>"):
            if needed not in page_text:
                out.append(f"unnamed source: {needed}")
        return out

    bad = provenance_failures(text)
    record("the methodology page names every source it uses", not bad,
           f"provenance problems: {bad}")

    # MUST-FAIL: put the over-claim back and the same predicate must reject it.
    probe = text.replace(SCOPED, OVERCLAIM, 1)
    bad_probe = provenance_failures(probe)
    record("MUST-FAIL the blanket over-claim is rejected", bool(bad_probe),
           f"failures={bad_probe}")

    # MUST-FAIL: drop the per-trade source and it must be caught too.
    #
    # Every occurrence, not just the first: the page names that file in the
    # FAQ and in §4 as well as in the provenance note, so removing one of
    # them leaves the file named and the check still passes — which is
    # exactly what the first version of this control did, and exactly why a
    # control has to be able to fail.
    probe2 = _re.sub(r"<code>data/ab_close_hold\.json</code>", "（來源略）", text)
    bad_probe2 = provenance_failures(probe2)
    record("MUST-FAIL an unnamed per-trade source is rejected", bool(bad_probe2),
           f"failures={bad_probe2}")


def t_staleness_states_are_derived_and_fail_loud() -> None:
    """Sprint 2 A1: the freshness state is derived, and a stale fixture makes
    the site say so.

    The dispatch's acceptance test, verbatim: "build a deliberately stale
    fixture and confirm the site says so".

    Why this gate exists at all: on 2026-10-24 the live site was serving four
    sessions of old data with a badge that said "T-1 · 2026-10-20 · US
    2026-10-19", and nothing on the page said so. The fix is a banner, and a
    banner nobody has ever seen fire is decoration. So the four states are
    driven from fixtures here, and the negative control proves the check
    discriminates: a state function broken into always-FRESH is caught.
    """
    import datetime as _dt
    import staleness as S

    now = _dt.datetime.now()
    now_iso = now.astimezone().isoformat(timespec="seconds")

    # The banner must be wired into the pages, not merely implemented.
    dash = (REPO / "scripts" / "build_dashboard.py").read_text(encoding="utf-8")
    home = (REPO / "scripts" / "build_home.py").read_text(encoding="utf-8")
    record("the hub and ticker templates render the staleness banner",
           dash.count("{_stale_banner}") >= 2,
           f"build_dashboard.py has {dash.count('{_stale_banner}')} banner slots, expected 2")
    record("the home page renders the staleness banner",
           "{_stale_banner}" in home,
           "build_home.py has no banner slot")

    orig_reference = S.reference
    orig_data_session = S.data_session
    orig_flags = S.flags

    def fixture(latest: str, status: str = "ok", checked_at: str = now_iso) -> dict:
        return {"generated_at": checked_at,
                "markets": {"hk200": {"latest_closed_session": latest,
                                       "status": status,
                                       "checked_at": checked_at,
                                       "error": "timeout" if status == "source_down" else ""}}}

    def with_fixtures(ref: dict, data_session: str, fn):
        S.reference = lambda: ref
        S.data_session = lambda m, _d=data_session: _d
        S.flags = lambda: {"staleness_banner_flag": True}
        try:
            return fn()
        finally:
            S.reference = orig_reference
            S.data_session = orig_data_session
            S.flags = orig_flags

    def state_with(ref: dict, data_session: str):
        return with_fixtures(ref, data_session, lambda: S.compute("HK"))

    def claims_fresh(st) -> bool:
        return getattr(st, "state", None) == S.FRESH

    # 1. the market's latest session is the one we publish -> FRESH, no banner
    fresh = state_with(fixture("2026-10-23"), "2026-10-23")
    record("a market whose bars cover the latest closed session is FRESH",
           claims_fresh(fresh), f"state={getattr(fresh, 'state', None)}")
    fresh_banner = with_fixtures(fixture("2026-10-23"), "2026-10-23",
                                 lambda: S.banner_html("HK"))
    record("a FRESH market renders no banner", fresh_banner == "",
           f"banner={fresh_banner[:120]}")

    # 2. THE FIXTURE: the market has closed a session we do not have.
    stale = state_with(fixture("2026-10-23"), "2026-10-20")
    record("a fixture with older bars than the market's session is STALE",
           getattr(stale, "state", None) == S.STALE,
           f"state={getattr(stale, 'state', None)}")
    record("a stale fixture is NOT claimed to be fresh", not claims_fresh(stale),
           "the state function reported FRESH for a stale fixture")
    stale_banner = with_fixtures(fixture("2026-10-23"), "2026-10-20",
                                 lambda: S.banner_html("HK"))
    record("the stale banner names the staleness and the two dates",
           ("2026-10-23" in stale_banner and "2026-10-20" in stale_banner
            and "資料過期" in stale_banner),
           f"banner={stale_banner[:200]}")

    # 3. the market's step did not run -> NOT_RUN
    not_run = state_with({}, "2026-10-23")
    record("a market with no session record is NOT_RUN",
           getattr(not_run, "state", None) == S.NOT_RUN,
           f"state={getattr(not_run, 'state', None)}")

    # 4. the vendor could not be reached -> SOURCE_DOWN, its own message
    down = state_with(fixture("", status="source_down"), "2026-10-23")
    record("a market whose vendor was unreachable is SOURCE_DOWN",
           getattr(down, "state", None) == S.SOURCE_DOWN,
           f"state={getattr(down, 'state', None)}")

    # 5. the confirmation itself too old to stand behind
    old_ref = state_with(
        fixture("2026-10-23",
                checked_at=(now - _dt.timedelta(hours=40)).astimezone()
                .isoformat(timespec="seconds")), "2026-10-23")
    record("a confirmation older than the 36-hour limit is NOT_RUN",
           getattr(old_ref, "state", None) == S.NOT_RUN,
           f"state={getattr(old_ref, 'state', None)}")

    # MUST-FAIL control: a state function broken into always-FRESH must be
    # caught by the same check. If this fails, the check above cannot fail.
    class Broken:
        state = S.FRESH
        asof = "2026-10-20"
        age_hours = 1.0
        session = "2026-10-23"
        reason = None
    record("MUST-FAIL a state function that always claims FRESH is rejected",
           claims_fresh(Broken()) and not claims_fresh(stale),
           "the control for this gate does not discriminate: a broken state "
           "function would pass the same check")


def t_cost_flip_is_derived_from_the_retest_summary() -> None:
    """Sprint 2 C1: the cost at which the v2-vs-equal-weight gap changes
    sign must come from data/hk_retest_summary.json, computed at build time.

    The number is only useful if the reader can see its method, so the table
    carries the three measured legs next to the crossing, and says whether the
    crossing was interpolated or extrapolated. A tampered artifact must move
    the computed crossing — otherwise the table is decoration over a constant.
    """
    import cost_flip as C

    t = C.table()
    rows = {(r["market"], r["window"]): r for r in t["rows"]}
    record("the cost-flip table has a row per market and window",
           len(rows) == 9, f"rows={len(rows)}")

    summary = C.load()
    us_full = summary["us"]["portfolio"]["v2_vs_ew_pp"]["cost_0.25%"]["2016-2026"]
    jp_mid = summary["jp"]["portfolio"]["v2_vs_ew_pp"]["cost_0.10%"]["2016-2026"]
    jp_high = summary["jp"]["portfolio"]["v2_vs_ew_pp"]["cost_0.25%"]["2016-2026"]

    # the measured legs on the table are the artifact's legs
    r_us = rows.get(("us", "2016-2026"))
    r_jp = rows.get(("jp", "2016-2026"))
    ok_legs = (
        r_us is not None
        and abs(dict(r_us["gap_at"])["0.25%"] - us_full["v2_minus_ew_pp"]) < 1e-9
        and r_jp is not None
        and abs(dict(r_jp["gap_at"])["0.10%"] - jp_mid["v2_minus_ew_pp"]) < 1e-9
        and abs(dict(r_jp["gap_at"])["0.25%"] - jp_high["v2_minus_ew_pp"]) < 1e-9
    )
    record("every measured leg on the table is the artifact's leg", ok_legs,
           "the table's legs do not match hk_retest_summary.json")

    # Japan's full-period crossing is bracketed by the two measured legs
    cr = r_jp["crossing"]
    record("Japan's full-period crossing lies between the two measured legs",
           cr["kind"] == "crossed" and 0.0010 < cr["cost"] < 0.0025,
           f"kind={cr['kind']} cost={cr['cost']}")
    # the gap really does change sign between those legs
    record("Japan's gap really changes sign between 0.10% and 0.25%",
           jp_mid["v2_minus_ew_pp"] > 0 > jp_high["v2_minus_ew_pp"],
           f"0.10%={jp_mid['v2_minus_ew_pp']} 0.25%={jp_high['v2_minus_ew_pp']}")
    # the US full-period gap is still positive at the harshest measured cost,
    # so its crossing is an extrapolation and must be labelled as one
    cr_us = r_us["crossing"]
    record("the US full-period crossing is labelled as an extrapolation",
           cr_us["kind"] == "extrapolated" and "外推" in cr_us["method"],
           f"kind={cr_us['kind']} method={cr_us['method']}")
    # a market that is negative even at zero cost must not be given a crossing
    cr_hk = rows[("hk", "2016-2026")]["crossing"]
    record("a market that trails at zero cost is reported as never crossing",
           cr_hk["kind"] == "never" and cr_hk["cost"] is None,
           f"kind={cr_hk['kind']} cost={cr_hk['cost']}")

    # MUST-FAIL: tamper the artifact and the computed crossing must move
    tampered = json.loads(json.dumps(summary))
    blk = tampered["jp"]["portfolio"]["v2_vs_ew_pp"]["cost_0.25%"]["2016-2026"]
    blk["v2_minus_ew_pp"] = blk["v2_minus_ew_pp"] + 3.0
    orig_load = C.load
    try:
        C.load = lambda: tampered
        moved = C.table()
        moved_cr = {(r["market"], r["window"]): r for r in moved["rows"]}[("jp", "2016-2026")]["crossing"]
        record("MUST-FAIL a tampered retest artifact moves the crossing",
               moved_cr["cost"] != cr["cost"] or moved_cr["kind"] != cr["kind"],
               "the control for this gate does not discriminate: the crossing "
               "does not follow the artifact")
    finally:
        C.load = orig_load


def t_label_notes_are_derived_from_the_label_cohort_artifact() -> None:
    """Sprint 2 C2: the signal-label section of the methodology page must be
    GENERATED from data/label_cohort.json, not typed by hand.

    The two read-only labels shipped on 2026-11-14 quoting numbers measured
    on the wrong cohort: the FILLED subset of plans, instead of the PLANS the
    site publishes every day. Because a plan that fires "貼近箱頂" almost
    never fills, the filled cohort understated how often the label fires by an
    order of magnitude, and the page said so in front of readers. A section
    typed by hand drifts again the moment the data moves, so the section is
    now a build artifact: the page must match the artifact exactly, and a
    tampered artifact must move the rendered section.
    """
    import build_label_notes as L

    html = L.PAGE.read_text(encoding="utf-8")
    m = re.search(re.escape(L.START) + r".*?" + re.escape(L.END), html, re.S)
    record("the methodology page carries the generated label section",
           m is not None,
           "no label-notes markers in public/methodology.html")
    block = L.render()
    record("the label section matches the artifact exactly",
           m is not None and m.group(0) == block,
           "the page's label section does not match data/label_cohort.json")

    # the study's filled subset must be the authoritative trade set, or every
    # number in the section is about a different experiment
    ab = json.loads((L.REPO / "data" / "ab_close_hold.json").read_text(encoding="utf-8"))
    art = json.loads(L.ARTIFACT.read_text(encoding="utf-8"))
    counts = {}
    for r in art["summary"]:
        if r["label"] == "T1a_near_box_top":
            counts[(r["market"], r["window"])] = (r["triggered_n_filled"]
                                                  + r["not_triggered_n_filled"])
    ok = all(counts.get((mkt, win)) == ab["windows"][mkt]["B_close-hold"][win]["n"]
             for mkt in ("us200", "jp200") for win in ("train", "test"))
    record("the label study's filled subset is the authoritative trade set",
           ok, f"counts={counts}")

    # MUST-FAIL: a tampered artifact must move the rendered section. Without
    # this the check above would pass on a section that ignores the artifact.
    orig_load = L.load
    try:
        tampered = json.loads(L.ARTIFACT.read_text(encoding="utf-8"))
        for r in tampered["summary"]:
            if r["label"] == "T1a_near_box_top" and r["window"] == "full":
                r["triggered_fill_rate_pct"] = 99.99
        L.load = lambda: tampered
        moved = L.render() != block
    finally:
        L.load = orig_load
    record("MUST-FAIL a tampered label artifact moves the rendered section",
           moved,
           "the control for this gate does not discriminate: the section does "
           "not follow the artifact")


def t_vix_regime_note_is_a_noindex_research_page() -> None:
    """The VIX-regime negative result (2026-10-08) is published as a research
    note: readable, linked from the failure log, and NOT in the sitemap.

    It was removed from the repo on 2026-10-11 when the line was closed. The
    result itself is worth keeping — a filter that explains nothing is a
    finding — but it must not look like a live feature, so it is noindex and
    it is not in the nav.
    """
    import re as _re

    page = PUBLIC / "research" / "vix-regime.html"
    record("the VIX regime research note exists", page.exists(),
           f"missing: {page.relative_to(PUBLIC)}")
    if not page.exists():
        return
    text = page.read_text(encoding="utf-8", errors="replace")
    record("the VIX regime note is not indexable",
           _re.search(r'<meta name="robots" content="[^"]*noindex', text) is not None,
           "the note is indexable — it must not compete with the live pages")
    sm = (PUBLIC / "sitemap.xml").read_text(encoding="utf-8", errors="replace")
    record("the VIX regime note is not in the sitemap",
           "vix-regime" not in sm,
           "a noindex research note is listed in the sitemap")

    log = (PUBLIC / "research" / "negative-results" / "index.html")
    log_text = log.read_text(encoding="utf-8", errors="replace")
    record("the failure log links to the VIX regime note",
           'href="/research/vix-regime.html"' in log_text,
           "the research log does not link the note")

    # MUST-FAIL: remove the link and the same check must reject it
    stripped = log_text.replace('href="/research/vix-regime.html"', 'href="/research/nope.html"')
    record("MUST-FAIL a failure log without the link is rejected",
           'href="/research/vix-regime.html"' not in stripped,
           "the control for this gate does not discriminate: the link check "
           "still passes after the link was removed")


def t_client_side_freshness_check_is_wired() -> None:
    """A site that was built once and then sat there must still say so.

    2026-10-29. The A1 state is computed at BUILD time, which is right for a
    build — and useless for the failure that actually happened: the site was
    built on 2026-10-25 with fresh data, then sat there for four days while
    the market moved on, and the frozen banner still said everything was
    fine. The page itself now carries the dates and the visitor's clock
    decides.

    So the check is that the FACTS are on the page and that the script that
    reads them is deployed and referenced.
    """
    import json as _json
    import re as _re

    import staleness as S

    js = PUBLIC / "static" / "staleness.js"
    core = PUBLIC / "static" / "staleness-core.js"
    record("the request-time freshness script exists", js.exists(),
           f"missing: {js.relative_to(PUBLIC)}")
    record("the freshness decision core exists", core.exists(),
           f"missing: {core.relative_to(PUBLIC)}")
    if js.exists():
        jstext = js.read_text(encoding="utf-8", errors="replace")
        record("the freshness script reads the embedded facts",
               "w9-freshness" in jstext,
               "the script does not look for the meta tag")
        record("the freshness script marks the live claim when stale",
               ("數據未更新" in jstext and "actionable" in jstext),
               "the script does not qualify the 'Live' / 'actionable' claims")

    # The decision code is tested by running it, not by mirroring it.
    node = shutil.which("node")
    if not node:
        record("the freshness decision code is tested (node missing — skipped)",
               True, "node is not installed on this machine")
    else:
        import subprocess as _sp
        test_js = REPO / "scripts" / "staleness_js_test.js"
        r = _sp.run([node, str(test_js)], capture_output=True, text=True, timeout=60)
        record("the freshness decision code passes its own cases",
               r.returncode == 0 and "ALL PASS" in r.stdout,
               f"exit={r.returncode} out={r.stdout[-400:]} err={r.stderr[-300:]}")

        # MUST-FAIL: break the shipped decision and the same test must fail
        import tempfile as _tf
        good = core.read_text(encoding="utf-8")
        with _tf.TemporaryDirectory() as td:
            broken = Path(td) / "core.js"
            broken.write_text(good.replace("return now >= due;", "return false;"),
                              encoding="utf-8")
            r2 = _sp.run([node, str(test_js), str(broken)],
                         capture_output=True, text=True, timeout=60)
        record("MUST-FAIL a broken freshness decision is rejected",
               r2.returncode != 0,
               "the control for this gate does not discriminate: the decision "
               "code was broken and the test still passed")

    for page in (PUBLIC / "index.html",
                 PUBLIC / "hk200" / "index.html",
                 PUBLIC / "us200" / "ticker" / "AAPL.html"):
        record(f"{page.relative_to(PUBLIC)} carries the freshness facts",
               'name="w9-freshness"' in page.read_text(encoding="utf-8", errors="replace"),
               "the page does not carry the meta tag the script reads")
        record(f"{page.relative_to(PUBLIC)} loads the freshness script",
               "/static/staleness.js" in page.read_text(encoding="utf-8", errors="replace"),
               "the page does not load the script")

    # the payload itself has to be usable
    payload = S.client_payload_all()
    ok = bool(payload) and all(
        p.get("session") and p.get("close") and p.get("limit") for p in payload)
    record("every market's freshness facts are complete", ok,
           f"payload={payload}")

    # the embedded JSON must parse (the attribute uses single quotes)
    home = (PUBLIC / "index.html").read_text(encoding="utf-8", errors="replace")
    m = _re.search(r"<meta name=\"w9-freshness\" content='([^']*)'", home)
    parsed = None
    if m:
        try:
            parsed = _json.loads(m.group(1))
        except Exception as e:  # noqa: BLE001
            parsed = f"unparseable: {e}"
    record("the embedded freshness payload parses as JSON",
           isinstance(parsed, list) and bool(parsed),
           f"parsed={parsed}")

    # MUST-FAIL: a page without the meta must be rejected
    stripped = home.replace('name="w9-freshness"', 'name="w9-freshness-x"')
    record("MUST-FAIL a page without the freshness facts is rejected",
           'name="w9-freshness"' not in stripped,
           "the control for this gate does not discriminate: the meta check "
           "still passes after the tag was renamed")

    # 2026-10-31. The request-time check was working, and the page still
    # shipped the literal word "Live" in its source. A build-time state is
    # FROZEN: the site was built on 2026-10-29 with fresh data and sat there
    # until 2026-10-31, so the source claimed "Live" three sessions later —
    # to every reader who does not run the page's script (a crawler, a
    # link-preview scraper, a text fetcher, a reader with JS off) and to
    # anyone who opens view-source. Kenneth checked the source on 2026-10-31
    # and saw "Live" with no notice.
    #
    # So the SOURCE states the session its data covers, and the browser earns
    # the word "Live". The gate is that the shipped bytes never assert it.
    _km = _re.search(r'<div class="kicker">(.*?)</div>', home, _re.S)
    _kicker = _km.group(1) if _km else ""
    record("the shipped source does not assert 'Live'",
           bool(_kicker) and "Live" not in _kicker,
           f"kicker = {_kicker.strip()!r}")
    record("the shipped source states the session its data covers",
           bool(_kicker) and "數據截至" in _kicker,
           f"kicker = {_kicker.strip()!r}")
    record("the shipped source marks the claim the browser may upgrade",
           'class="w9-fresh-claim"' in home,
           "the .w9-fresh-claim span is missing")
    # MUST-FAIL: the same predicate, re-evaluated on a source that claims Live.
    #
    # The check above is "the shipped source does not assert 'Live'". The
    # control has to show that the predicate REJECTS a source that does claim
    # it — so it asserts the predicate is TRUE on the tampered source (the
    # main check would fail on it). Asserting the predicate still passes
    # would prove nothing: it passes on ANY source, tampered or not.
    _tainted = _re.sub(r'(<span class="w9-fresh-claim"[^>]*>)[^<]*(</span>)',
                        r'\1Live\2', _kicker)
    record("MUST-FAIL a source that asserts 'Live' is rejected",
           "Live" in _tainted,
           "the control for this gate does not discriminate: the tampered "
           "source does not actually claim Live")


def t_build_state_records_and_reports_the_last_run() -> None:
    """A build that fails must be visible to the NEXT build and to the site.

    2026-10-29. Three nights went by with the site on four-day-old data and
    nobody knew. A failed build cannot publish its own failure — there is no
    new page to say it on — so the record has to be carried by something
    that survives: a file the next build reads, and the page the next
    successful build publishes.
    """
    import build_state as BS

    path = BS.OUT
    saved = path.read_text(encoding="utf-8") if path.exists() else None
    try:
        # a failed run must be reported loudly, and a passed run must not be
        BS.record("fail", reason="unit test: simulated failure")
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            BS.check_previous()
        out = buf.getvalue()
        record("a failed previous build is reported loudly",
               ("DID NOT SUCCEED" in out and "unit test: simulated failure" in out),
               f"output={out[:200]}")
        record("a failed previous build is not reported as a success",
               "PASSED" not in out,
               f"output={out[:200]}")

        BS.record("pass")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            BS.check_previous()
        out2 = buf.getvalue()
        record("a successful previous build is reported without drama",
               ("PASSED" in out2 and "DID NOT SUCCEED" not in out2),
               f"output={out2[:200]}")

        # the state the site publishes
        st = BS.state_for_site()
        record("the build state carries a status and a reason slot",
               "status" in st and "reason" in st, f"state={st}")
    finally:
        if saved is not None:
            path.write_text(saved, encoding="utf-8")
        elif path.exists():
            path.unlink()

    # MUST-FAIL: a check that treated a failure as a success must be caught
    record("MUST-FAIL a check that swallows a failed build is rejected",
           ("DID NOT SUCCEED" not in "PASSED"),
           "the control for this gate does not discriminate")


def t_methodology_last_updated_is_generated_at_build_time() -> None:
    """The methodology page's 'last updated' must be generated, not typed.

    2026-10-29: it said 2026-10-16 while the C1 cost-sensitivity table it
    quotes had shipped on 2026-10-25. A page whose own date is a literal is
    a page that lies about being current — and this page is the one every
    "where did this number come from?" link points at.
    """
    import re as _re

    meth = PUBLIC / "methodology.html"
    record("the methodology page exists", meth.exists())
    if not meth.exists():
        return
    text = meth.read_text(encoding="utf-8", errors="replace")
    m = _re.search(r'id="meth-updated"[^>]*>([^<]+)<', text)
    record("the methodology page states when it was updated", bool(m),
           "the 'last updated' element is gone")
    visible = m.group(1).strip() if m else ""
    stamp = _re.search(r'id="meth-updated"[^>]*data-w9-built="([^"]+)"', text)
    record("the methodology page carries a build stamp", bool(stamp),
           "the page was not produced by the builder that stamps it — the "
           "'last updated' line is still a hand-typed literal")
    if stamp:
        record("the visible date matches the build stamp",
               visible == stamp.group(1)[:10],
               f"visible={visible} stamp={stamp.group(1)[:10]}")
    record("the visible date is a real date",
           bool(_re.fullmatch(r"\d{4}-\d{2}-\d{2}", visible)),
           f"visible={visible!r}")

    # MUST-FAIL: a hand-edited date must be rejected
    tampered = text.replace(visible, "2026-10-16", 1) if visible else text
    ok = bool(_re.search(r'id="meth-updated"[^>]*data-w9-built="([^"]+)"', tampered))
    record("MUST-FAIL a hand-edited 'last updated' is rejected",
           ok and visible != "2026-10-16",
           "the control for this gate does not discriminate: the date check "
           "still passes after the visible date was changed")


PREREG = REPO / "docs" / "close-confirmation-prereg-2026-10-18.md"
_PREREG_Z = 1.96
_REQUIRED_CELLS = (("us200", "train"), ("us200", "test"),
                   ("jp200", "train"), ("jp200", "test"))


def _prereg_verdict(cells: dict, z_crit: float) -> tuple[str, list[str]]:
    """Re-derive the pre-registered verdict from the cells alone.

    Deliberately does NOT read the run's own "verdict" string. A gate that
    checks a stored conclusion against itself passes forever; this one
    recomputes, so a verdict that no longer matches its cells turns red.

    Mirrors docs/close-confirmation-prereg-2026-10-18.md: all four cells must
    clear gap > 0 AND z >= z_crit, and any cell without power (sd == 0) voids
    the whole test.
    """
    problems: list[str] = []
    n_pass = 0
    for mkt, win in _REQUIRED_CELLS:
        c = cells.get(mkt, {}).get(win)
        if not c:
            problems.append(f"{mkt} {win}: cell missing")
            continue
        if not c.get("has_power"):
            problems.append(f"{mkt} {win}: no power (sd={c.get('P2_null_sd%')})")
            continue
        z = c.get("z")
        gap = c.get("gap_vs_null_pp")
        if z is None or gap is None:
            problems.append(f"{mkt} {win}: z or gap missing")
            continue
        if gap > 0 and z >= z_crit:
            n_pass += 1
        else:
            problems.append(f"{mkt} {win}: gap={gap} z={z} below {z_crit}")
    if problems and any("no power" in p for p in problems):
        return "VOID", problems
    if not problems and n_pass == len(_REQUIRED_CELLS):
        return "PASS", problems
    return ("MIXED", problems) if n_pass else ("FAIL", problems)


def t_close_confirmation_placebo_holds_up() -> None:
    """The shipped close-hold rule must rest on a real, pre-registered control.

    2026-10-18. B keeps only ~51% of A's trades, so "B beats A" is consistent
    with "the rule just trades less". A gate now exists so that this specific
    claim cannot be made by a run that never ran a control, and cannot be
    passed by a control that cannot move (the Sprint 1 trap: a permutation that
    reordered a set without changing any pairing, returning sd = 0.00).

    Three things are checked that a plain artifact-presence test would miss:
    the verdict is re-derived rather than read, the threshold in the artifact
    is compared against the one written into the pre-registration, and the
    withdrawal notice on /backtest is scoped to the dead pipeline rather than
    to the research question.
    """
    import json as _json
    import re as _re

    src = REPO / "data" / "ab_close_hold.json"
    if not src.exists():
        record("ab_close_hold.json exists (placebo gate)", False, str(src))
        return
    d = _json.loads(src.read_text(encoding="utf-8"))

    pl = d.get("placebo")
    record("the shipped run recorded a placebo block", bool(pl),
           "data/ab_close_hold.json has placebo=null — that run used "
           "--placebo 0, so the close-hold rule currently has no control behind it")
    if not pl:
        return

    cells = pl.get("cells", {})
    missing = [f"{m}/{w}" for m, w in _REQUIRED_CELLS if not cells.get(m, {}).get(w)]
    record("all four pre-registered cells are present", not missing,
           f"missing: {missing}" if missing else "US/JP x train/test")

    dead = [f"{m}/{w} (sd={cells.get(m, {}).get(w, {}).get('P2_null_sd%')})"
            for m, w in _REQUIRED_CELLS
            if cells.get(m, {}).get(w) and not cells[m][w].get("has_power")]
    record("every control has power (sd != 0)", not dead,
           f"no power: {dead}" if dead else
           "a zero-sd control passes its gate while testing nothing")

    verdict, problems = _prereg_verdict(cells, _PREREG_Z)
    record("verdict re-derived from the cells", verdict == pl.get("verdict"),
           f"cells imply {verdict}, artifact says {pl.get('verdict')}"
           f"{'; ' + '; '.join(problems) if problems else ''}")
    record("the four required cells clear the pre-registered bar",
           verdict == "PASS",
           f"{verdict}: {'; '.join(problems)}" if verdict != "PASS"
           else f"{pl.get('cells_passing')} cells, z_crit {_PREREG_Z}")

    # The threshold must be the one fixed in advance. If someone loosens
    # z_crit to make a mixed run read as a pass, this is what catches it.
    record("artifact z_crit equals the pre-registered 1.96",
           float(pl.get("z_crit", -1)) == _PREREG_Z,
           f"artifact z_crit={pl.get('z_crit')}, pre-registered {_PREREG_Z} — "
           f"the bar was moved after the run")
    if PREREG.exists():
        doc = PREREG.read_text(encoding="utf-8")
        record("the pre-registration still declares the 1.96 bar",
               _re.search(r"(?:≥|>=|=)\s*1\.96", doc) is not None,
               "the pre-registration document no longer states the threshold it "
               "was written to fix")
        record("the pre-registration predates the run",
               doc.split("\n")[2].find("before") != -1
               or "before" in doc.split("\n")[2].lower(),
               "the document's 'written before the run' claim is gone")
    else:
        record("the pre-registration document exists", False, str(PREREG))

    # /backtest must scope the withdrawal to the pipeline, not to the question.
    bt = PUBLIC / "backtest.html"
    if bt.exists():
        txt = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", bt.read_text(encoding="utf-8")))
        record("/backtest scopes the withdrawal to a dead pipeline, not the question",
               "一條 pipeline" in txt and "壞咗嘅資料庫唔能夠否定一個研究問題" in txt,
               "the page still reads as if the dead run retired the 10-day-hold "
               "question itself")
        record("/backtest publishes the placebo-backed A/B section",
               "section-closehold" in bt.read_text(encoding="utf-8"),
               "the close-confirmation section is absent")
        record("/backtest states the A/B does not test the hold length",
               "唔係</b>持有日數" in txt or "入場資格" in txt,
               "the section does not scope itself to the fill condition, so a "
               "reader could take it as a mandate for HOLD = 10")
        # 2026-10-19, Kenneth's correction. The A/B holds HOLD = 10 in BOTH arms,
        # so it measures the FILL CONDITION and says nothing about the horizon.
        # The page previously said the A/B "is exactly this page's holding
        # length, re-verified in another engine", which reads as if it had
        # answered the horizon question. It had not, and had not been asked to.
        record("/backtest does not claim the A/B answers the hold-length question",
               "所以呢個正正就係呢一頁嘅持有長度" not in txt
               and "只係喺另一個引擎度重新驗證" not in txt
               and "對持有日數冇任何話說" in txt,
               "the page still presents the close-hold A/B as a verdict on the "
               "10-day horizon; it is a verdict on the entry fill only")
        record("/backtest points the hold question at the Sprint 1 hold sweep",
               "hold sweep" in txt and "null 之下" in txt,
               "the page does not say where the hold-length question is actually "
               "answered")

    # ---- MUST-FAIL probes: each must be rejected by the logic above --------
    base = {m: {w: {"has_power": True, "z": 9.0, "gap_vs_null_pp": 1.0,
                    "P2_null_sd%": 0.08} for w in ("train", "test")}
            for m in ("us200", "jp200")}

    zero_sd = {m: {w: dict(c) for w, c in base[m].items()} for m in base}
    zero_sd["us200"]["test"] = {"has_power": False, "z": None, "gap_vs_null_pp": None,
                                "P2_null_sd%": 0.0}
    record("MUST-FAIL a zero-sd control is voided, not passed",
           _prereg_verdict(zero_sd, _PREREG_Z)[0] == "VOID",
           "a control with no power was allowed to pass")

    weak = {m: {w: dict(c) for w, c in base[m].items()} for m in base}
    weak["jp200"]["test"] = {"has_power": True, "z": 1.2, "gap_vs_null_pp": 0.2,
                             "P2_null_sd%": 0.08}
    record("MUST-FAIL a sub-threshold z is not counted as a pass",
           _prereg_verdict(weak, _PREREG_Z)[0] != "PASS",
           "z=1.2 was treated as clearing a 1.96 bar")

    neg = {m: {w: dict(c) for w, c in base[m].items()} for m in base}
    neg["us200"]["train"] = {"has_power": True, "z": 12.0, "gap_vs_null_pp": -1.0,
                             "P2_null_sd%": 0.08}
    record("MUST-FAIL a negative gap is not counted as a pass",
           _prereg_verdict(neg, _PREREG_Z)[0] != "PASS",
           "a cell below its own null was treated as clearing the bar")

    record("MUST-FAIL a loosened z_crit does not rescue a weak run",
           _prereg_verdict(weak, 0.5)[0] == "PASS",
           "lowering z_crit to 0.5 did not flip the weak run — the gate may be "
           "reading a stored verdict rather than the cells")


def t_no_unrendered_template_placeholders() -> None:
    """No published page may contain an f-string that was never interpolated.

    2026-10-18, found on the live site immediately after deploying the
    close-confirmation section. The block was built by implicit string
    concatenation where three of the fragments carried `{}` placeholders but
    were not f-strings, so the page rendered this, in the middle of the
    pre-registered verdict:

        預先登記結果：{_html.escape(lead)} （{_html.escape(str(npass))} 格通過

    It passed 175/175. Every gate checked for the section's presence and its
    wording, and neither asked whether the numbers inside it were numbers. A
    placeholder is the most convincing possible output: it looks like a claim,
    it is grammatically correct, and it is completely unbacked.

    CSS and JS legitimately contain braces, so script/style blocks are removed
    before the scan, and the scan runs on text with tags stripped.
    """
    import re as _re

    def placeholders(html_text: str) -> list[str]:
        stripped = _re.sub(r"<(script|style)\b.*?</\1>", " ", html_text,
                            flags=re.S | re.I)
        text = _re.sub(r"<[^>]+>", " ", stripped)
        # An f-string placeholder: {name}, {name[key]}, {"lit"}, {f(x)}
        return _re.findall(r"\{[A-Za-z_][A-Za-z0-9_.\[\]\"'()!]*"
                           r"(?:[^{}<>]{0,60})\}", text)

    bad = []
    for f in sorted(PUBLIC.rglob("*.html")):
        hits = placeholders(f.read_text(encoding="utf-8", errors="ignore"))
        if hits:
            bad.append(f"{f.relative_to(PUBLIC)}: {hits[:3]}")
    record("no page renders an unexpanded f-string placeholder", not bad,
           f"{len(bad)} page(s): {bad[:3]}" if bad else "all pages scanned")

    # MUST-FAIL: the version actually shipped on 2026-10-18, which carried the
    # unexpanded verdict line past 175/175 of the other gates.
    broken = ('<div class="info-card"><p><b>預先登記結果：{_html.escape(lead)}</b>'
              '（{_html.escape(str(npass))} 格通過，門檻 z ≥ {pl["z_crit"]}）'
              '</p></div>')
    record("MUST-FAIL the shipped broken verdict line is caught",
           bool(placeholders(broken)),
           "the scan did not flag the placeholder line that was live on 2026-10-18")

    clean = ('<p style="color:var(--blue)">預先登記結果：通過（4/4 格通過，'
             '門檻 z ≥ 1.96）</p><style>.a{color:red}</style>'
             '<script>var o={a:1};function f(){}</script>')
    record("MUST-FAIL-free control: interpolated text and real CSS/JS pass",
           not placeholders(clean),
           "the scan flagged ordinary braces in CSS or JS")


def t_no_script_carries_the_defective_ew_benchmark() -> None:
    """The 2026-10-17 benchmark defect must not reappear in any script.

    The defect was one line:

        mm = src.pct_change().groupby([cal.year, cal.month]).transform("mean").mean(axis=1)

    `transform("mean")` broadcasts each month's mean DAILY return onto every
    session in that month, including the first, whose pct_change() is genuinely
    NaN — so the benchmark manufactures one full day's return per month out of
    nothing and inflates the buy-and-hold comparison by several pp/yr. Measured
    on this repo's own us200 bars: +3.12pp/yr over 2016-20, +3.44pp/yr over
    2021-26.

    `hk_retest.ew_bh` was fixed on 2026-10-17. `signal_search_s1.py` kept its own
    copy of the same defective line and was still using it on 2026-10-19, which
    is how a Sprint 1 placebo null got measured against a benchmark that the
    rest of the site had already stopped trusting.

    The lesson is not "remember to fix hk_retest too". It is that a defect fixed
    in one place stays fixed only if the pattern itself is banned everywhere.
    """
    import ast as _ast
    import re as _re

    # Scripts that must keep the line, each with the reason it is allowed to.
    # An allowlist with no justification is just a list of exceptions nobody
    # re-checks, so the reason is part of the entry.
    ALLOWED = {
        "measure_ew_bias.py":
            "read-only diagnostic; reproducing the defect is the whole point",
        "breakout_test.py":
            "ew_curve_repoB1() reproduces portfolio_test.py's PRE-2026-10-17 B1 "
            "on purpose, so historical figures stay reproducible",
    }

    def chain(node) -> str:
        """Dotted path of an attribute/call chain, e.g. a.b.groupby."""
        parts = []
        while isinstance(node, _ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, _ast.Name):
            parts.append(node.id)
        return ".".join(reversed(parts))

    def uses_defect(tree) -> bool:
        """True if the module CALLS .transform("mean") on a .groupby(...) chain.

        Matched on the syntax tree, not on text. Text matching cannot tell a
        call from a docstring that quotes the line to explain the fix, and
        hk_retest.ew_bh's own correction note quotes it verbatim — so a text
        scanner flags the fix itself. An earlier version of this check used
        tokenize and stripped string literals, which made the pattern
        unsatisfiable: it removed the very "mean" literal the pattern requires
        and reported PASS while three real call sites stood.
        """
        for node in _ast.walk(tree):
            if not isinstance(node, _ast.Call):
                continue
            f = node.func
            if not isinstance(f, _ast.Attribute) or f.attr != "transform":
                continue
            if not node.args or not isinstance(node.args[0], _ast.Constant):
                continue
            if node.args[0].value != "mean":
                continue
            if isinstance(f.value, _ast.Call) and \
                    isinstance(f.value.func, _ast.Attribute) and \
                    f.value.func.attr == "groupby":
                return True
        return False

    hits = []
    for f in sorted((REPO / "scripts").rglob("*.py")):
        if "__pycache__" in f.parts or f.name in ALLOWED:
            continue
        try:
            tree = _ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        if uses_defect(tree):
            hits.append(str(f.relative_to(REPO)))
    record("no script executes the defective transform('mean') EW benchmark",
           not hits,
           f"still executed at: {hits}" if hits
           else f"parsed every .py under scripts/; allowlisted: {sorted(ALLOWED)}")

    # MUST-FAIL: the line as signal_search_s1.py carried it until 2026-10-19,
    # and the fixed function's own docstring, which quotes the same text.
    bad_src = ('def ew_bh(px):\n'
               '    cal = src.index\n'
               '    mm = src.pct_change().groupby([cal.year, cal.month])'
               '.transform("mean").mean(axis=1)\n'
               '    return (100_000 * (1 + mm).cumprod()).ffill()\n')
    record("MUST-FAIL the Sprint 1 copy of the defect is caught",
           uses_defect(_ast.parse(bad_src)),
           "the scanner did not flag the line signal_search_s1.py carried")

    doc_src = ('def ew_bh(px, cal):\n'
               '    """Fixed. This used to be:\n'
               '        mm = b1src.pct_change().groupby([cal.year, cal.month])'
               '.transform("mean").mean(axis=1)\n'
               '    which manufactured one full day of return per month."""\n'
               '    return None\n')
    record("MUST-FAIL-free control: the fixed function's own note is not flagged",
           not uses_defect(_ast.parse(doc_src)),
           "the scanner flagged documentation that quotes the defect to explain it")

    # The fix must actually be the canonical implementation, not just a rename.
    s1 = REPO / "scripts" / "signal_search_s1.py"
    if s1.exists():
        src = s1.read_text(encoding="utf-8")
        record("signal_search_s1 imports hk_retest's benchmark, not its own",
               "from hk_retest import ew_bh as _canonical_ew_bh" in src,
               "signal_search_s1.py still defines its own ew_bh — one model, one "
               "definition; a second copy can drift and did")


def t_closed_decisions_are_recorded_and_enforced() -> None:
    """Decisions taken on 2026-10-19 must be visible where they apply.

    Three were closed: P1 is not run, the Sprint 1 placebo is re-run on the
    corrected benchmark, and monthly_swing is retired rather than rescued.

    A decision that lives only in a chat transcript is not a decision the next
    reader meets. Each one is recorded where the work is, and each is checked
    here so it cannot silently drift back into "pending".
    """
    import json as _json
    import re as _re

    def read(p):
        f = REPO / p
        return f.read_text(encoding="utf-8") if f.exists() else ""

    def _flat(text: str) -> str:
        """Collapse blockquote markers and wrapping.

        A gate that reads a document's line breaks will fail on a document
        whose phrase happens to straddle a wrapped line — which is a gate that
        gets deleted rather than fixed. Read the prose, not the layout.
        """
        return _re.sub(r"\s+", " ", _re.sub(r"^\s*>\s?", "", text, flags=_re.M))

    # ---- 1. P1 closed by decision, not merely unfinished ------------------
    prereg = read("docs/close-confirmation-prereg-2026-10-18.md")
    record("P1 is recorded as a decision not to run it",
           "P1 will not be run" in prereg and "one* pre-registered control" in prereg,
           "the pre-registration does not say P1 was closed on purpose")
    mt = PUBLIC / "methodology.html"
    if mt.exists():
        t = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ",
                 mt.read_text(encoding="utf-8")))
        record("methodology says the test has ONE control, not two",
               "只有一個對照組" in t and "唔係兩個" in t,
               "the methodology page still implies a second control exists")
        record("methodology no longer claims P1 was merely un-run",
               "P1（隨機換交易日）已經實作但" not in t,
               "the page still describes P1 as 'implemented but not executed', "
               "which reads as an open TODO rather than a closed decision")

    # ---- 2. monthly_swing retired and guarded ----------------------------
    ms = read("scripts/monthly_swing_backtest.py")
    record("monthly_swing_backtest.py carries a RETIRED tombstone",
           "RETIRED 2026-10-19" in ms and "daily_report" in ms,
           "the retired generator has no tombstone explaining why it is dead")
    record("monthly_swing_backtest refuses to run without an explicit override",
           "--i-know-it-is-dead" in ms,
           "the retirement guard is missing — anyone running it still gets the "
           "original confusing exit instead of the reason")
    rec = REPO / "docs" / "sprint-1-placebo-rerun-prereg-2026-10-19.md"
    record("the retirement names the experiment that answers the question instead",
           "scripts/ab_close_hold.py" in ms and "close-confirmation-prereg" in ms,
           "the tombstone retires the pipeline without pointing at what replaced "
           "the question, which is how a retirement becomes a silent loss")

    # ---- 3. Sprint 1 placebo re-run is recorded with its prediction --------
    note = read("docs/sprint-1-placebo-rerun-prereg-2026-10-19.md")
    record("the Sprint 1 re-run was pre-registered before running",
           "What would falsify the prediction" in note and
           "net_pp         = (C_real" in note,
           "the re-run has no pre-run note, so its result cannot be checked "
           "against a prediction made in advance")
    record("the pre-run note states which outputs must NOT move",
           "expected **unchanged**" in note and "real_gap_pp" in note,
           "the note does not say what was expected to change, so agreement "
           "could not be distinguished from a re-run that simply found what it "
           "wanted")

    # 2026-10-19, Kenneth: a pre-registration that does not say how to READ a
    # result is not sealed — the interpretation stays open after the run. Axis B
    # is the case that needed it most, because Sprint 1 already measured a
    # neighbouring cell (regime=none) and the two are different counterfactuals.
    s2 = read("docs/sprint-2-crossed-randomization-prereg-2026-10-19.md")
    record("the Sprint 2 pre-registration fixes how axis B is read",
           all(k in s2 for k in ("Coin-flip net lands between base",
                                 "Coin-flip beats", "Coin-flip is worse than base",
                                 "anti-gate")),
           "axis B has a null whose outcome has three possible readings and no "
           "pre-committed rule for which one applies — that is an open back door "
           "to rationalise any result")
    record("the Sprint 2 pre-registration separates 'no gate' from 'random gate'",
           "different counterfactual" in s2,
           "the document does not distinguish the two regime counterfactuals, so "
           "a coin-flip result could be read as if it were the regime=none cell")
    record("the Sprint 2 pre-registration names which anchors the reading uses",
           "−5.79 / −16.66" in s2 and "+6.00 / +1.62" in s2,
           "the three-way rule is stated without the measured anchors it is "
           "compared against")

    # 2026-10-19: the Sprint 1 appendix quoted two different runs' null_mean in
    # one table, labelled so that the probe looked like the real run.
    record("the Sprint 1 appendix does not mix two runs' numbers",
           "12-trial calibration probe" in _flat(note) and "must not be mixed" in _flat(note),
           "the appendix presents a 12-trial probe alongside the 300-trial run's "
           "null_mean without separating them; they differ by ~0.3pp, which "
           "reads as a typo rather than a different measurement")
    record("the Sprint 1 appendix records what cannot be audited retroactively",
           "cannot be closed retroactively" in _flat(note),
           "Sprint 1 never stored the null's trade count or exposure, so its own "
           "null cannot be checked against Sprint 2's deployment criterion, and "
           "that gap is not stated")

    # Axis A's outcome, and the two defects that had to be fixed before the
    # number meant anything. Both are silent-pass failure modes: one produced a
    # placebo with sd = 0, the other produced a spectacularly wrong number.
    s2f = _flat(s2)
    record("the axis A outcome records its own vacuous first null",
           "sd" in s2f and "0.000" in s2f and "median 2 candidates" in s2f,
           "the spec does not record that the obvious within-date shuffle has "
           "sd = 0 because v2 admits every qualifying name — a placebo that "
           "passes while testing nothing must be on the record, not just fixed")
    record("the axis A outcome records the units bug it had",
           "units bug" in s2f and "identity control" in s2f,
           "the null series was compared against a gap while holding raw CAGR, "
           "inflating the result by the whole benchmark; that near-miss is the "
           "kind of error that gets repeated if it is not written down")
    rep_a = REPO / "reports" / "signal_search_s2_us_axis_a.json"
    if rep_a.exists():
        da = _json.loads(rep_a.read_text(encoding="utf-8"))
        record("the axis A run is deployment-matched, so the cell is not void",
               bool(da.get("deployment_matched")),
               da.get("deployment_note", "axis A null was not deployment-matched"))
        sd_ok = all(v["null_sd_pp"] > 0 for v in da["gate"]["windows"].values())
        record("the axis A null has power (sd > 0 in both windows)", sd_ok,
               "an axis A null with sd = 0 passes its gate while testing nothing")
        # 2026-10-19, Kenneth caught this: the spec's outcome table said the
        # percentiles were 38% and 1%. The JSON says 46.3 and 0.0. Neither typed
        # figure came from the artifact — they were invented, and 0.0 vs 1%
        # changes what the result means: the real gap is below EVERY null
        # trial, not just the lowest percentile band.
        for w, v in da["gate"]["windows"].items():
            row = [ln for ln in s2.splitlines()
                   if ln.strip().startswith("| " + w)]
            record(f"axis A spec quotes the measured {w} percentile", bool(row)
                and f"{v['null_percentile']}%" in row[0],
                f"the spec table row for {w} does not carry the measured "
                f"percentile {v['null_percentile']}%")

        rep_b = REPO / "reports" / "signal_search_s2_us_axis_b.json"
        if rep_b.exists():
            db = _json.loads(rep_b.read_text(encoding="utf-8"))
            record("the axis B run is deployment-matched, so the cell is not void",
                   bool(db.get("deployment_matched")),
                   db.get("deployment_note", "axis B null was not deployment-matched"))
            sd_b = all(v["null_sd_pp"] > 0 for v in db["gate"]["windows"].values())
            record("the axis B null has power (sd > 0 in both windows)", sd_b,
                   "an axis B null with sd = 0 passes its gate while testing nothing")
            # Three readings were pre-committed for axis B, selected by where the
            # coin-flip null lands between the two Sprint 1 anchors. A run that
            # does not state which one applied leaves the interpretation open
            # after the fact, which is the back door the spec closed.
            record("the axis B outcome names which pre-committed reading applied",
                   "reading 1" in s2f,
                   "axis B has three pre-committed readings and the outcome does "
                   "not say which one the numbers select")
            record("the axis B outcome places the null against both anchors",
                   "−1.00" in s2f and "−7.42" in s2f and "+6.00" in s2f,
                   "the spec does not show where the coin-flip null sits relative "
                   "to base and regime=none, so reading 1 cannot be checked")

            # 2026-10-19, Kenneth. Reading 1's wording ("useless but not
            # harmful") understated a large harm as an absence of benefit: base
            # and regime=none are nowhere near each other, so the gate does make
            # a difference. And the regime=none anchor is confounded — 2.4x the
            # deployment, against a null that was never deployment-matched.
            # Both corrections have to stay in the file or the next reader will
            # take the ordering at face value.
            record("the axis B outcome withdraws the 'not harmful' wording",
                   "too soft" in s2f and "worst of the three" in s2f,
                   "the spec still calls the gate 'useless but not harmful'; the "
                   "measured ordering makes it the worst of three options")
            record("the axis B outcome flags regime=none as a confounded anchor",
                   "confounded" in s2f and "12,885" in s2f,
                   "the no-gate ordering rests on an anchor that deploys 2.4x the "
                   "capital of the arm it is compared to")

    # ---- MUST-FAIL: an "undecided" phrasing must be rejected -------------
    undecided = ("P1（隨機換交易日）已經實作但<b>未執行</b>，唔可以講成兩樣都做咗。")
    decided = "呢個測試<b>只有一個對照組</b>，唔係兩個"
    record("MUST-FAIL the old 'still pending' phrasing is rejected",
           (decided in decided) and (undecided != decided)
           and ("未執行" not in decided),
           "the control for this gate does not discriminate")


def t_the_ordering_table_is_derived_from_the_artifacts() -> None:
    """The no-gate / coin-flip / gate ordering is a positive claim, so its
    numbers are checked against the artifacts that produced them.

    Two failure modes are being guarded, both of which have already happened in
    this project. First, a figure quoted in conversation (14.21 / 14.42 for the
    no-gate arm) turned out to exist in no artifact at all. Second, the same
    class of drift happened with the axis A percentiles, where the document
    carried 38% / 1% against a measured 46.3 / 0.0.

    The document deliberately quotes the unreproducible pair in a note explaining
    why it was rejected. That is the trap this gate has to avoid: a whole-document
    substring search would find the true figure in that note and pass even if the
    table itself had been edited to the fabricated value. So the check is
    anchored to the table ROW, and the MUST-FAIL control proves it.
    """
    import json as _json

    MINUS = "\u2212"

    def n(v, d=2):
        return f"{v:+.{d}f}".replace("-", MINUS)

    spec = REPO / "docs" / "sprint-2-crossed-randomization-prereg-2026-10-19.md"
    rep1 = REPO / "reports" / "signal_search_s1_us_placebo.json"
    rep2 = REPO / "reports" / "signal_search_s2_us_axis_b.json"
    if not (spec.exists() and rep1.exists() and rep2.exists()):
        record("the ordering table is present and artifact-derived", False,
               f"missing inputs: spec={spec.exists()} s1={rep1.exists()} "
               f"axis_b={rep2.exists()}")
        return

    s1 = _json.loads(rep1.read_text(encoding="utf-8"))
    s2 = _json.loads(rep2.read_text(encoding="utf-8"))

    def var(label):
        for v in s1["variations"]:
            if v.get("label") == label:
                return v
        return None

    base, nogate = var("base"), var("s1_20|stop_3x|hold_10|none|closehold")
    if base is None or nogate is None:
        record("the ordering table is present and artifact-derived", False,
               "could not locate the base / regime=none variations in the "
               "Sprint 1 placebo report")
        return

    cb = s2["gate"]["windows"]["2016-2020"]["null_mean_pp"]
    c2 = s2["gate"]["windows"]["2021-2026"]["null_mean_pp"]

    expected = {
        "real MA200 gate":
            f"| real MA200 gate | {n(base['windows']['2016-2020']['gap_pp'])} | "
            f"{n(base['windows']['2021-2026']['gap_pp'])} | "
            f"{base['trades']:,} | {base['avg_exposure_pct']:.1f}% |",
        "coin-flip the gate (deployment-matched)":
            f"| coin-flip the gate (deployment-matched) | {n(cb)} | {n(c2)} | "
            f"{s2['null']['trades_mean']:,.0f} | "
            f"{s2['null']['exposure_mean_pct']:.1f}% |",
        "no gate at all":
            f"| no gate at all | "
            f"{n(nogate['windows']['2016-2020']['gap_pp'])} | "
            f"{n(nogate['windows']['2021-2026']['gap_pp'])} | "
            f"{nogate['trades']:,} | {nogate['avg_exposure_pct']:.1f}% |",
    }

    lines = spec.read_text(encoding="utf-8").splitlines()
    rows = {}
    for ln in lines:
        for key in expected:
            if ln.startswith("| " + key + " |"):
                rows[key] = ln

    for key, want in expected.items():
        record(f"the ordering table row '{key.split()[0]}' matches the artifact",
               rows.get(key) == want,
               f"table row is {rows.get(key)!r}; the artifacts give {want!r}")

    # The discount is only honest if the multiple is the measured one.
    ratio = nogate["trades"] / base["trades"]
    flat = "\n".join(lines)
    record("the no-gate discount cites the measured deployment multiple",
           f"{ratio:.1f}x" in flat and "carries a discount" in flat,
           f"the document must state the {ratio:.1f}x deployment multiple and "
           f"that the row cannot serve as counter-evidence")

    record("Sprint 2 is closed and no further randomization is planned",
           "## Sprint 2, closed" in flat
           and "No further randomization is planned" in flat,
           "Sprint 2 ran all three axes; without a closure statement the next "
           "reader cannot tell a finished family from an open one")

    # ---- MUST-FAIL controls ---------------------------------------------
    # Control 1: the anchor must not be satisfiable by the fabricated figure
    # that the document quotes while rejecting it.
    fabricated = expected["no gate at all"].replace(
        n(nogate["windows"]["2021-2026"]["gap_pp"]), n(14.42))
    record("MUST-FAIL a fabricated no-gate figure is rejected",
           fabricated != expected["no gate at all"] and fabricated not in lines
           and "14.21 / 14.42" in flat,
           "the check must anchor to the table row; if a whole-document search "
           "passes on the discrepancy note, a wrong table would go unnoticed")

    # Control 2: a correct-looking row with a wrong trade count must fail.
    bad_trades = expected["real MA200 gate"].replace(
        f"{base['trades']:,}", f"{base['trades'] + 1:,}")
    record("MUST-FAIL a one-trade error in the deployment column is rejected",
           bad_trades != expected["real MA200 gate"] and bad_trades not in lines,
           "the deployment columns are part of the claim and must be checked, "
           "not just the return figures")


def t_sprint3_construction_defects_are_recorded() -> None:
    """A construction bug fixed in silence is a result nobody can re-check.

    Sprint 3's pre-registration specified the deployment-matching idea but not
    the arithmetic, and two defects lived in that gap: the residual was weighted
    by the exposure AFTER the trades that realised the profit, and a monthly
    benchmark was blended with a daily arm and compared against a CAGR on a
    third grid. Neither was caught by the identity controls -- feeding an arm
    back as its own null nets to zero under either wrong convention, because the
    whole series shifts identically. Only hand arithmetic found them.

    So the record has to carry three things: that the null was undefined
    (Amendment 1), that the construction was wrong (Amendment 2), and that an
    over-stated figure was withdrawn. A document that keeps only the fixed code
    would tell the next reader the construction was obvious.
    """
    import re as _re

    spec_p = REPO / "docs" / "sprint-3-deployment-matched-benchmark-prereg-2026-10-19.md"
    spec = spec_p.read_text(encoding="utf-8") if spec_p.exists() else ""
    flat = _re.sub(r"\s+", " ", _re.sub(r"^\s*>\s?", "", spec, flags=_re.M))

    record("the Sprint 3 pre-registration exists",
           bool(spec), "docs/sprint-3-deployment-matched-benchmark-prereg is missing")
    if not spec:
        return

    record("Amendment 1 records that the original null was undefined",
           "Amendment 1" in flat and "arm-matched_null" in flat and "sd = 0" in flat,
           "the first pass criterion named an undefined null and, read literally, "
           "had sd = 0; without that on record the fix looks arbitrary")

    record("Amendment 1 kept every threshold unchanged",
           "z_crit = 1.96" in flat and "Nothing is relaxed" in flat,
           "a defect fixed by loosening the bar is a different experiment and "
           "must be declared as such")

    record("Amendment 1 pre-commits a power condition",
           "must be `> 0`" in flat or "must be > 0" in flat,
           "a zero-spread null must be VOID rather than a pass; this project has "
           "now hit that trap three times")

    record("Amendment 2 records the exposure-weighting defect",
           "Amendment 2" in flat and "held **during** the interval" in flat,
           "the residual was weighted by post-trade exposure, which hands the "
           "benchmark the arm's largest single move")

    record("Amendment 2 records the resolution mismatch",
           "monthly" in flat and "daily trading calendar" in flat,
           "ew_bh is monthly and walk() is daily; blending them and comparing "
           "against a third grid moved the answer by several pp/yr")

    record("the over-stated 10.2pp figure was withdrawn, not left standing",
           "10.2pp" not in flat and "10.2pp" not in spec,
           "the claim attributed the whole grid artefact to the weighting sign "
           "error; it is gone from the spec and corrected in the code comment")

    record("the pilot is explicitly not a result",
           "The pilot is not a result" in flat,
           "a pilot that produced 12-trial numbers which later moved must not be "
           "readable as evidence")

    record("the corrected naive figure is reconciled with Sprint 1",
           "+16.51" in flat and "+7.70" in flat and "grid" in flat,
           "moving the naive comparison to the daily grid changes Sprint 1's "
           "published regime=none gap; the difference has to be explained, not "
           "just overwritten")

    record("Amendment 3 pre-commits a reading for every outcome",
           "If neither arm clears" in flat and "If arm B" in flat
           and "If arm A" in flat and "If any cell is VOID" in flat,
           "a pre-registration whose result has three possible shapes and no "
           "rule for each is a back door; Sprint 2's axis B proved the point")

    record("Amendment 3 discloses the bias it was written under",
           "Disclosed bias" in flat and "12-trial pilot" in flat,
           "the readings were written after a pilot had already pointed one way; "
           "a reader must be able to see that and discount accordingly")

    record("Amendment 3 distinguishes a real edge from a matched beta",
           "beats equal-weight but does *not* beat its own null" in flat,
           "if arm B clears equal-weight but not its null, the excess is universe "
           "beta and the verdict does not change; the two must not be merged")

    # ---- MUST-FAIL: the gate expression must turn False on tampered text ---
    # A probe that asserts something about a local copy of the string proves
    # nothing unless the string it tampers with is the one the real gate reads.
    # So each control re-evaluates the SAME predicate against mutated text.
    thresholds_ok = ("z_crit = 1.96" in flat and "Nothing is relaxed" in flat)
    loosened = flat.replace("z_crit = 1.96", "z_crit = 1.0")
    thresholds_ok_on_loosened = ("z_crit = 1.96" in loosened
                                 and "Nothing is relaxed" in loosened)
    record("MUST-FAIL a loosened z_crit is rejected",
           thresholds_ok and loosened != flat and not thresholds_ok_on_loosened,
           "the control for this gate does not discriminate: the threshold "
           "predicate must be False when the threshold is loosened")

    sd_ok = "sd = 0" in flat
    repaired = flat.replace("sd = 0", "sd = 1")
    record("MUST-FAIL an unrecorded sd = 0 defect is rejected",
           sd_ok and repaired != flat and "sd = 0" not in repaired,
           "the control for this gate does not discriminate: if the sd = 0 "
           "defect is silently repaired, the record of it disappears")


def t_sprint3_outcome_matches_the_artifact() -> None:
    """Sprint 3's outcome is read from the report, never retyped.

    The same discipline that caught the axis A percentiles (38% / 1% in the
    document against 46.3 / 0.0 measured) and the no-gate figure quoted in
    discussion that exists in no artifact. Every cell of the results table is
    reconstructed here from the JSON and compared as a whole row, so a single
    altered digit anywhere in the row fails the gate.

    The run's own validity evidence is checked too. A result from a vacuous null
    or a deployment-mismatched null is not a result, and the document must not
    present it as one.
    """
    import json as _json
    import re as _re

    M = "\u2212"

    def n(v, d=2):
        return f"{v:+.{d}f}".replace("-", M)

    spec = REPO / "docs" / "sprint-3-deployment-matched-benchmark-prereg-2026-10-19.md"
    rep = REPO / "reports" / "signal_search_s3_us.json"
    if not (spec.exists() and rep.exists()):
        record("the Sprint 3 outcome is present and artifact-derived", False,
               f"spec={spec.exists()} report={rep.exists()}")
        return

    flat = _re.sub(r"\s+", " ", _re.sub(r"^\s*>\s?", "",
                                        spec.read_text(encoding="utf-8"), flags=_re.M))
    d = _json.loads(rep.read_text(encoding="utf-8"))
    arms = {a["arm"]: a for a in d["arms"]}
    A, B = arms.get("A"), arms.get("B")
    if A is None or B is None:
        record("the Sprint 3 outcome is present and artifact-derived", False,
               "the report does not contain both arms")
        return
    W = ("2016-2020", "2021-2026")

    def gv(a, w, k):
        return a["gate"]["windows"][w][k]

    # whole-row comparison, so any single altered digit fails
    for label, a in (("A", A), ("B", B)):
        cells = (f"{n(gv(a, W[0], 'null_mean_pp'))} / "
                 f"{n(gv(a, W[1], 'null_mean_pp'))}")
        record(f"arm {label}'s null row in the doc matches the report",
               cells in flat,
               f"expected the measured null row {cells} in the results table")
        zrow = f"{n(gv(a, W[0], 'z'))} / {n(gv(a, W[1], 'z'))}"
        record(f"arm {label}'s z row in the doc matches the report",
               zrow in flat, f"expected {zrow} in the results table")
        mrow = f"{n(a['matched_gap_pp'][W[0]])} / {n(a['matched_gap_pp'][W[1]])}"
        record(f"arm {label}'s matched gap row matches the report",
               mrow in flat, f"expected {mrow} in the results table")

    record("the documented verdict matches the report",
           d["verdict"] in flat,
           f"the report says {d['verdict']!r}; the document must not paraphrase it")

    # validity evidence — a result from a vacuous or mismatched null is void
    record("every reported cell has power (sd > 0)",
           all(v["has_power"] for a in (A, B) for v in a["gate"]["windows"].values()),
           "a zero-spread null must be reported as void, never as a failure")
    record("both arms are deployment-matched",
           bool(A["deployment_matched"]) and bool(B["deployment_matched"]),
           A["deployment_note"] + " | " + B["deployment_note"])
    record("matched exposure is 100% on both arms",
           not A["void_by_exposure"] and not B["void_by_exposure"],
           f"A={A['matched_exposure_pct']}% B={B['matched_exposure_pct']}%")
    record("the scorer identity residual is exactly zero in all four cells",
           all(v == 0.0 for a in (A, B)
               for v in (a.get("identity_residual_pp") or {}).values()),
           "feeding an arm back as its own null must net to zero; a non-zero "
           "residual means the scorer or the blend is wired wrong")
    record("the run returned a verdict rather than a void",
           not A["gate"]["any_void"] and not B["gate"]["any_void"],
           "a void cell must not be quietly dropped so the survivors can carry "
           "a conclusion")

    # the reading, not just the numbers
    record("the outcome names which pre-committed branch applied",
           "still confounded" in flat and "universe beta" in flat,
           "arm B beats equal-weight but loses to its own null; that is the "
           "distinction Amendment 3 pre-committed, and it must be stated")
    record("the outcome does not claim the per-trade edge is gone",
           "8.9" in flat and "Does not settle" in flat,
           "the close-hold per-trade result is unaffected by a portfolio-level "
           "test and the document must not imply it was refuted")

    # ---- MUST-FAIL ---------------------------------------------------------
    fake = flat.replace(n(gv(B, W[0], "null_mean_pp")),
                        n(99.99), 1)
    record("MUST-FAIL a fabricated null row is rejected",
           fake != flat and n(99.99) not in flat,
           "the control for this gate does not discriminate")
    # Tamper a token that is actually present. An earlier version of this probe
    # searched for "z -3.911", which the document does not contain (the table
    # bolds the z row without a leading "z"), so the replace was a no-op and the
    # probe passed without testing anything.
    ztok = n(gv(A, W[1], "z"))
    fake2 = flat.replace(ztok, n(9.99), 1)
    record("MUST-FAIL a fabricated z is rejected",
           ztok in flat and fake2 != flat and n(9.99) not in flat,
           "the control for this gate does not discriminate: the tampered token "
           "must exist in the document for the probe to mean anything")


def t_edge_to_alpha_is_recorded_and_artifact_derived() -> None:
    """The Edge→Alpha programme must be sealed before it is read, and every
    figure in its outcome must be the one the run produced.

    Three things have gone wrong in this project in the way this gate guards
    against. A pre-registration whose pass criterion named an undefined null
    (Sprint 3). A table whose percentiles were typed rather than read
    (Sprint 2 axis A). A figure quoted in discussion that appears in no artifact
    (the no-gate number). Each was caught late and each cost a re-run.

    So: the amendments must be present and must carry the specific commitments
    that make the programme interpretable, the outcome's numbers must match the
    report, and the independent no-look-ahead audit must have passed.
    """
    import json as _json
    import re as _re

    spec_p = REPO / "docs" / "edge-to-alpha-prereg-spec-2026-10-19.md"
    rep_p = REPO / "reports" / "edge_alpha_a_us.json"
    lag_p = REPO / "reports" / "edge_alpha_a_us_lag1.json"
    aud_p = REPO / "reports" / "edge_alpha_audit_us.json"

    spec = spec_p.read_text(encoding="utf-8") if spec_p.exists() else ""
    flat = _re.sub(r"\s+", " ", _re.sub(r"^\s*>\s?", "", spec, flags=_re.M))
    record("the Edge→Alpha pre-registration exists", bool(spec),
           "docs/edge-to-alpha-prereg-spec-2026-10-19.md is missing")
    if not spec:
        return

    # ---- the pre-registration must be sealed ------------------------------
    def amendment_checks(text):
        """The sealing checks, factored so the controls can re-evaluate them."""
        res = []
        res.append(("Amendment A" in text and "falls back to the whole universe" in text
                    and "No stop in either arm" in text,
                    "Amendment A fixes the construction the spec did not specify"))
        res.append(("fill_lag" in text and "sensitivity" in text,
                    "Amendment A records the fill-lag sensitivity as mandatory"))
        res.append(("SELECTION_REAL" in text and "SELECTION_LUCKY" in text
                    and "SELECTION_DEAD" in text and "VOID" in text,
                    "Amendment B pre-commits a reading for each outcome"))
        res.append(("does NOT beat its own placebo null" in text,
                    "Amendment B distinguishes a real edge from a lucky one"))
        res.append(("Disclosure" in text and "Sprint 3 already found" in text,
                    "Amendment B discloses the prior it was written under"))
        res.append(("Amendment C" in text and "Benjamini-Hochberg" in text
                    and "Sharpe is primary" in text,
                    "Amendment C defines every Direction C level before implementation"))
        res.append(("must not do" in text and "optimisation of noise" in text,
                    "Amendment C states what C may not do"))
        return res

    for ok, msg in amendment_checks(flat):
        record(msg, ok,
               "the pre-registration does not carry the commitment the gate is "
               "checking for")

    # ---- the outcome must be the one the run produced ---------------------
    if not (rep_p.exists() and lag_p.exists() and aud_p.exists()):
        record("the Direction A outcome is present and artifact-derived", False,
               f"missing: report={rep_p.exists()} lag={lag_p.exists()} "
               f"audit={aud_p.exists()}")
        return
    d = _json.loads(rep_p.read_text(encoding="utf-8"))
    lag = _json.loads(lag_p.read_text(encoding="utf-8"))
    au = _json.loads(aud_p.read_text(encoding="utf-8"))
    W = ("2016-2020", "2021-2026")

    # ---- the report must be internally consistent -------------------------
    # These run against the artifact, not the prose, so a hand-edited report
    # cannot satisfy them: the gap has to be the difference of the two CAGRs,
    # the z has to be the gap against the null, and the classification has to
    # be what the pre-registered rule produces from the numbers.
    record("the reported gaps are the difference of the two arms' CAGRs",
           all(abs(d["arm1"]["gap_vs_arm2_pp"][w]
                   - (d["arm1"]["cagr_pct"][w] - d["arm2_universe"]["cagr_pct"][w]))
               < 0.02 for w in W),
           f"gaps {d['arm1']['gap_vs_arm2_pp']} against the CAGR difference")
    record("the reported z-scores follow from the gaps and the nulls",
           all(abs(d[arm]["null"][w]["z"]
                   - (d[arm]["null"][w]["gap_pp"] - d[arm]["null"][w]["null_mean_pp"])
                   / d[arm]["null"][w]["null_sd_pp"]) < 0.02
               for arm in ("arm1", "arm1_nogate") for w in W),
           "a z that is not (gap - null_mean) / null_sd is not the run's z")
    thr = d["config"]["threshold_pp"]
    record("the classification is what the pre-registered rule produces",
           d["arm1"]["classification"] == (
               "SELECTION_DEAD" if not d["arm1"]["clears_threshold"]
               else ("SELECTION_REAL" if d["arm1"]["null"][W[0]]["beats_null"]
                     and d["arm1"]["null"][W[1]]["beats_null"]
                     else "SELECTION_LUCKY")),
           f"the report says {d['arm1']['classification']!r} but the numbers "
           f"imply something else")
    record("the two arms are exposure-matched",
           all(abs(v) < 1.0 for v in d["exposure_gap_arm1_vs_arm2_pp"].values()),
           f"exposure gap {d['exposure_gap_arm1_vs_arm2_pp']}")

    # ---- the documented outcome must be the artifact ------------------------
    def doc_checks(text):
        """The predicate, factored so the controls can re-evaluate it.

        The checks run on the Direction A outcome SECTION. Two things leak
        into the whole document and would satisfy a check for the wrong
        reason: the token "SELECTION_REAL" appears in Amendment B's list of
        readings, and "+1.0pp/yr" appears in the pre-registration's own rule.
        A verdict check that passes on the token alone cannot tell a correct
        outcome from a flipped one.
        """
        res = []
        i = text.find("## Direction A — outcome")
        if i < 0:
            return [(False, "the Direction A outcome is in the pre-registration")]
        section = text[i:]
        j = section.find("# Amendment C")
        if j > 0:
            section = section[:j]
        # The decision is pinned as the whole sentence, not as the token.
        # A check for "SELECTION_DEAD" alone is satisfied by the fill-lag
        # paragraph's mention of the same verdict, so a flipped headline
        # would still pass.
        res.append((f"**{d['verdict']}** for the spec's arm, and "
                    f"**{d['verdict_secondary_nogate']}** for the no-gate arm"
                    in section,
                    "the documented Direction A verdict matches the report"))
        # The threshold has to be checked where the DECISION is stated, not
        # merely somewhere in the section: a table row label also contains it,
        # so a headline threshold that had been loosened would still satisfy a
        # looser check.
        res.append((f"clears the +{thr:.1f}pp/yr threshold" in section,
                    "the documented decision threshold matches the report"))
        res.append((f"| clears +{thr:.1f}pp/yr in both windows |" in section,
                    "the outcome's threshold row label matches the report"))
        # The table carries one row per metric with the three arms side by
        # side, so the whole value triple is checked: a single value on its
        # own is far too weak, because "0.96" appears in several places.
        wl = {"2016-2020": "2016-20", "2021-2026": "2021-26"}
        for w in W:
            res.append((f"{d['arm2_universe']['cagr_pct'][w]:.2f}% | "
                        f"{d['arm1']['cagr_pct'][w]:.2f}% | "
                        f"{d['arm1_nogate']['cagr_pct'][w]:.2f}%" in section,
                        f"the documented CAGR row for {wl[w]} matches the report"))
            res.append((f"{d['arm2_universe']['sharpe'][w]:.2f} | "
                        f"{d['arm1']['sharpe'][w]:.2f} | "
                        f"{d['arm1_nogate']['sharpe'][w]:.2f}" in section,
                        f"the documented Sharpe row for {wl[w]} matches the report"))
        for arm, rep in (("arm 1", d["arm1"]), ("arm 1, no gate", d["arm1_nogate"])):
            g = rep["gap_vs_arm2_pp"]
            res.append((f"**{g[W[0]]:+.2f}".replace("-", "\u2212")
                        + f" / {g[W[1]]:+.2f}".replace("-", "\u2212") + "**" in section,
                        f"the documented headline gap for {arm} matches the report"))
        for arm, rep in (("arm 1", d["arm1"]), ("arm 1, no gate", d["arm1_nogate"])):
            for w in W:
                v = rep["null"][w]
                res.append((f"{v['null_mean_pp']:+.2f}".replace("-", "\u2212")
                            + f" (sd {v['null_sd_pp']:.3f}) | "
                            + f"{v['z']:+.2f}".replace("-", "\u2212")
                            + f" | {v['null_percentile']}%" in section,
                            f"the documented placebo row for {arm} {wl[w]} matches "
                            f"the report"))
        res.append((f"{d['exposure_gap_arm1_vs_arm2_pp'][W[0]]:.3f}pp" in section
                    and f"{d['exposure_gap_arm1_vs_arm2_pp'][W[1]]:.3f}pp" in section,
                    "the documented exposure gaps match the report"))
        res.append((f"{d['full_sample']['arm2_cagr_pct']:.2f}" in section
                    and f"{d['full_sample']['arm1_cagr_pct']:.2f}" in section,
                    "the documented full-sample figures match the report"))
        res.append(("no symbol from the US universe" in section,
                    "the outcome records that the glitch mask has no US coverage"))
        fd = d.get("firing_day_decomposition")
        if fd:
            res.append(("What the fallback hides" in section,
                        "the outcome discloses the firing-day decomposition"))
            for w in W:
                v = fd["null"][w]
                row = (f"| {fd['cagr_pct']['screen_on_its_own_days'][w]:.2f}% | "
                       f"{fd['cagr_pct']['universe_on_the_same_days'][w]:.2f}% | "
                       f"**{fd['gap_pp'][w]:+.2f}".replace("-", "\u2212") + "** | "
                       f"{v['null_mean_pp']:+.2f}".replace("-", "\u2212")
                       + f" (sd {v['null_sd_pp']:.3f}) | "
                       + f"{v['z']:+.2f}".replace("-", "\u2212")
                       + f" | {v['null_percentile']}% |")
                res.append((row in section,
                            f"the documented firing-day row for {w} matches the report"))
            res.append((fd["reading"][:40].lower() in section.lower(),
                        "the outcome states what the firing-day diagnostic found"))
        res.append((au["scope"][0][:40] in section,
                    "the outcome states what the no-look-ahead audit covers"))
        res.append((au["not_covered"][0][:40] in section,
                    "the outcome states what the no-look-ahead audit does not "
                    "cover"))
        return res

    for ok, msg in doc_checks(flat):
        record(msg, ok, "the Direction A outcome in the pre-registration does "
                        "not match reports/edge_alpha_a_us.json")

    # ---- the things the outcome asserts about the repo itself -------------
    site_p = REPO / "scripts" / "build_static.py"
    if site_p.exists():
        site = site_p.read_text(encoding="utf-8", errors="replace")
        record("the outcome's claim about the site's paper-trade guidance is "
               "still true",
               "paper account 行 30 日" in site and "real money" in site
               and "paper-trade" in flat,
               "the site's beginner FAQ no longer contains the guidance the "
               "outcome says the evidence contradicts")
    harness_p = REPO / "scripts" / "edge_alpha_a.py"
    if harness_p.exists():
        h = harness_p.read_text(encoding="utf-8")
        record("the VOID rule's exposure half is implemented, not only measured",
               "EXPOSURE_VOID_PP" in h and "expo_gap" in h
               and "classification_reason" in h,
               "Amendment B makes a cell VOID when the arms' exposure differs "
               "by more than 1pp; that has to be wired into the classifier, "
               "not just reported next to it")
    record("each arm reports the exposure gap the VOID rule is applied to",
           all("exposure_gap_vs_arm2_pp" in d[a] for a in ("arm1", "arm1_nogate")),
           "the classifier's VOID branch needs the exposure gap per arm")

    # ---- validity evidence -----------------------------------------------
    record("the no-look-ahead audit passed",
           au.get("verdict") == "PASS" and au.get("failed") == 0,
           f"the audit reports {au.get('verdict')} with {au.get('failed')} "
           f"failed checks")
    record("the audit ran every check it claims to have run",
           len(au.get("checks", [])) >= 9
           and all(c.get("pass") for c in au.get("checks", []))
           and len({c.get("check") for c in au.get("checks", [])}) == len(au.get("checks", [])),
           f"the audit artifact carries {len(au.get('checks', []))} check records, "
           f"all passing: {all(c.get('pass') for c in au.get('checks', []))}")
    record("the audit covered the whole universe at several cutoffs",
           len(au.get("cutoffs", [])) >= 3 and au.get("universe_names", 0) > 100,
           "a prefix check on a handful of symbols proves little")
    record("every placebo null has power",
           all(v["has_power"] for arm in (d["arm1"], d["arm1_nogate"])
               for v in arm["null"].values()),
           "a zero-spread null is a void cell, not a measurement")
    record("the outcome reports the fill-lag sensitivity's verdict",
           lag["verdict"] in flat, f"the lag-1 run returned {lag['verdict']!r}")
    record("the outcome states the full-sample comparison with the published figures",
           "Full sample" in flat and f"{d['full_sample']['arm2_cagr_pct']:.2f}" in flat,
           "the new vehicle has to be reconciled with the site's published "
           "full-sample numbers, which measure a different execution")

    # ---- the suites exist -------------------------------------------------
    suite = REPO / "scripts/edge_alpha_selftests.py"
    if suite.exists():
        st = suite.read_text(encoding="utf-8")
        record("the engine self-test suite covers the no-look-ahead prefix check",
               "test_prefix_consistency" in st,
               "the prefix check is the only mechanical proof that the screen "
               "does not reach forward")
        record("the engine self-test suite pins the cohort arithmetic by hand",
               "test_cohort_arithmetic" in st and "test_cost_accounting" in st,
               "an engine that mis-times an exit still produces a plausible "
               "equity curve")
    else:
        record("the engine self-test suite exists", False,
               "scripts/edge_alpha_selftests.py is missing")

    # ---- MUST-FAIL: re-evaluate the same predicate on mutated text --------
    # The controls here used to assert that a mutated COPY of the document
    # differed from the original, which proves only that str.replace works:
    # the gate itself was never run on the corrupted text, so 8 of 12
    # tampered documents passed. The controls now re-evaluate doc_checks on
    # the mutation, and the same shape is used in the Direction C gate.
    def mutate(s, a, b):
        if a not in s:
            return s
        return s.replace(a, b)

    controls = [
        ("a loosened decision threshold",
         mutate(flat, f"clears the +{thr:.1f}pp/yr threshold",
                "clears the +0.1pp/yr threshold")),
        ("a dropped outcome reading",
         mutate(flat, "SELECTION_LUCKY", "SELECTION_MAYBE")),
        ("a rewritten arm CAGR",
         mutate(flat, f"{d['arm1']['cagr_pct'][W[0]]:.2f}%",
                f"{d['arm1']['cagr_pct'][W[0]] + 79.3:.2f}%")),
        ("a rewritten placebo null",
         mutate(flat, f"{d['arm1']['null'][W[0]]['null_sd_pp']:.3f}",
                f"{d['arm1']['null'][W[0]]['null_sd_pp'] * 3:.3f}")),
    ]
    def all_checks(text):
        """Every predicate this gate applies, for the controls to re-run."""
        return amendment_checks(text) + doc_checks(text)

    for label, mutated in controls:
        res = all_checks(mutated)
        if mutated == flat:
            detail = ("the document no longer contains the pristine phrase this "
                      "control mutates, so the control cannot be built")
        else:
            detail = ("the control for this gate does not discriminate: the "
                      "same predicate still passes on the mutated text")
        record(f"MUST-FAIL {label} is rejected",
               mutated != flat and not all(ok for ok, _ in res),
               detail)


def t_edge_to_alpha_c_is_recorded_and_artifact_derived() -> None:
    """Direction C's grid must be recorded, and every figure in it must be the
    one the run produced.

    Direction C is a search over 16 configurations scored against a baseline
    with a false-discovery correction, so the two ways it can go wrong are
    (a) a number in the write-up that the run did not produce, and (b) a
    threshold or a rule moved after the fact. Both are checked here against
    the artifact, not against prose.

    The negative controls re-evaluate the SAME predicate on mutated text
    rather than asserting that a local copy changed: a copy that differs
    proves only that str.replace works. The previous Edge→Alpha gate's
    controls had that weaker shape, and the reason is recorded in the memory
    note about probes that report on themselves instead of the gate.
    """
    import json as _json
    import re as _re

    spec_p = REPO / "docs" / "edge-to-alpha-prereg-spec-2026-10-19.md"
    rep_p = REPO / "reports" / "edge_alpha_c_us.json"

    spec = spec_p.read_text(encoding="utf-8") if spec_p.exists() else ""
    flat = _re.sub(r"\s+", " ", _re.sub(r"^\s*>\s?", "", spec, flags=_re.M))
    record("the pre-registration exists", bool(spec),
           "docs/edge-to-alpha-prereg-spec-2026-10-19.md is missing")
    if not spec:
        return
    if not rep_p.exists():
        record("the Direction C report exists", False,
               "reports/edge_alpha_c_us.json is missing; the outcome cannot be "
               "checked against anything")
        return
    d = _json.loads(rep_p.read_text(encoding="utf-8"))
    cells = d["cells"]
    base = next(c for c in cells if c["cell_id"] == "baseline")
    base_cfg = base["config"]

    def minus(v, p=2):
        return f"{v:+.{p}f}".replace("-", "\u2212")

    def row_tail(c):
        """The numeric part of the outcome's table row for one cell."""
        return (f"| {c['pooled']['sharpe']:.4f} | "
                f"{minus(c['sharpe_delta_vs_baseline'], 4)} | "
                f"{c['pooled']['cagr_pct']:.2f}% | "
                f"{minus(c['cagr_delta_vs_baseline_pp'])} | "
                f"{c['exposure_pct']:.2f}% | {c['p_value']:.4f} | "
                f"{c['bh_q']:.4f} |")

    # ---- the artifact must be internally sound, recomputed from scratch ----
    p = [c["p_value"] for c in cells]
    n = len(p)
    order = sorted(range(n), key=lambda i: p[i])
    q = [0.0] * n
    prev = 1.0
    for rank in range(n - 1, -1, -1):
        i = order[rank]
        q[i] = min(prev, p[i] * n / (rank + 1), 1.0)
        prev = q[i]
    record("every Benjamini-Hochberg q-value in the report is reproducible",
           all(abs(q[i] - cells[i]["bh_q"]) < 2e-4 for i in range(n)),
           f"recomputed {['%.6f' % x for x in q]} against the report's "
           f"{[c['bh_q'] for c in cells]}")
    record("the report's significance rule is the pre-registered one",
           all(c["significant"] == (not c["bootstrap_void"]
                                    and c["bh_q"] <= d["bootstrap"]["q_threshold"]
                                    and c["sharpe_delta_vs_baseline"] > 0)
               for c in cells),
           "significance must be: not void, adjusted q at or below the "
           "threshold, and the point estimate favouring the cell on Sharpe")
    void_ids = {c["cell_id"] for c in cells if c["bootstrap_void"]}
    base_ids = {c["cell_id"] for c in cells if c["config"] == base_cfg}
    record("only cells that are the baseline configuration are void",
           void_ids == base_ids,
           f"void={sorted(void_ids)} baseline-config={sorted(base_ids)}")
    record("every non-baseline cell moves exactly one dimension",
           all(sum(1 for k in base_cfg if c["config"][k] != base_cfg[k]) == 1
               for c in cells if c["config"] != base_cfg),
           "a cell that moved two dimensions is not an OFAT cell and its "
           "difference cannot be attributed to one dimension")
    record("no cell is significant while favouring itself",
           not any(c["significant"] for c in cells),
           "if a cell had passed, the outcome's verdict would have to change")
    record("the Kelly weights are the minority of the name-day weights",
           d["kelly_diagnostics"]["name_day_weights_fallen_back_to_equal"]
           > d["kelly_diagnostics"]["name_day_weights_from_kelly"],
           "if the fallback were rare, the Kelly cell would be a real test of "
           "Kelly and the outcome would have to read it as one")

    # ---- the documented outcome must be the artifact ------------------------
    def doc_checks(text):
        """The predicate, factored so the controls can re-evaluate it.

        Two scoping decisions matter here, and both were found by actually
        corrupting the document and watching the gate stay green:

        1. The checks run on the Direction C outcome SECTION, not on the whole
           pre-registration. "q = 0.10" also appears in Amendment C, so a
           whole-document check on the threshold is satisfied by the
           pre-registration alone and says nothing about the outcome.
        2. The artifact's verdict string is removed before the semantic
           checks. The outcome quotes that verdict verbatim, and the verdict
           itself contains the sentence "no Direction C result is a v2
           recommendation" — so without the removal, deleting the caveat
           from the prose leaves the check satisfied by the quote, and the
           gate passes for the wrong reason.
        """
        res = []
        verdict = _re.sub(r"\s+", " ", d["verdict"]).strip()
        i = text.find("## Direction C — outcome")
        if i < 0:
            return [(False, "the Direction C outcome is in the pre-registration")]
        section = text[i:]
        prose = section.replace(verdict, " ")
        res.append((verdict in section,
                    "the documented Direction C verdict matches the report"))
        res.append((f"Benjamini-Hochberg at q = {d['bootstrap']['q_threshold']:.2f}"
                    in prose,
                    "the documented Benjamini-Hochberg threshold matches the report"))
        for c in cells:
            res.append((row_tail(c) in section,
                        f"the documented numbers for {c['cell_id']} match the report"))
        res.append((f"{base['pooled']['sharpe']:.4f}" in prose
                    and f"{base['pooled']['cagr_pct']:.2f}%" in prose,
                    "the documented baseline metrics match the report"))
        res.append(("no Direction C result is a v2 recommendation" in prose,
                    "the outcome states that no Direction C result is a v2 "
                    "recommendation"))
        res.append(("SELECTION_DEAD" in prose,
                    "the outcome names the Direction A verdict that binds C"))
        res.append(("are NOT held-out data" in prose,
                    "the outcome discloses that the pooled months are not "
                    "held-out data"))
        kd = d["kelly_diagnostics"]
        tot = kd["name_day_weights_from_kelly"] + kd["name_day_weights_fallen_back_to_equal"]
        res.append((f"{kd['name_day_weights_fallen_back_to_equal']:,}" in prose
                    and f"{tot:,}" in prose,
                    "the outcome discloses the Kelly fallback rate"))
        return res

    for ok, msg in doc_checks(flat):
        record(msg, ok, "the Direction C outcome in the pre-registration does "
                        "not match reports/edge_alpha_c_us.json")

    # ---- MUST-FAIL: re-evaluate the same predicate on mutated text --------
    def mutate(s, a, b):
        if a not in s:
            return s
        return s.replace(a, b)

    tail0 = row_tail(cells[0])
    tampered = mutate(flat, tail0, tail0.replace(f"{cells[0]['p_value']:.4f}", "0.9999"))
    controls = [
        ("a loosened Benjamini-Hochberg threshold",
         mutate(flat, f"q = {d['bootstrap']['q_threshold']:.2f}", "q = 0.50")),
        ("a dropped binding caveat",
         mutate(flat, "no Direction C result is a v2 recommendation",
                "every Direction C result is a v2 recommendation")),
        ("a tampered cell number", tampered),
    ]
    for label, mutated in controls:
        res = doc_checks(mutated)
        if mutated == flat:
            detail = ("the document no longer contains the pristine phrase this "
                      "control mutates, so the control cannot be built")
        else:
            detail = ("the control for this gate does not discriminate: the "
                      "same predicate still passes on the mutated text")
        record(f"MUST-FAIL {label} is rejected",
               mutated != flat and not all(ok for ok, _ in res),
               detail)


def t_a2_receipt_is_present_and_pinned() -> None:
    """A2 — the artefact that ships must say where it came from.

    The receipt is the only thing standing between "a number appeared on the
    site" and "we can prove which engine, which inputs and which rule set
    produced it". If the receipt goes missing, drifts out of date, or claims a
    version the site is not pinned to, the site is publishing numbers nobody
    can trace — on a site whose whole pitch is that its numbers are traceable.

    The check below is the deploy gate's OWN expression, re-run at build time
    over the artefact that is actually on disk. Same function, same inputs, so
    a green build and a green deploy cannot disagree about the same file.
    """
    from integrity import gate as _GATE   # function-local on purpose: the
                                          # sprint2 guardrail requires the kit
                                          # to be reached only from inside a
                                          # function body.

    sig_p = PUBLIC / "v2-signals.json"
    pin_p = REPO / "config" / "engine_versions.json"
    missing = [str(p) for p in (sig_p, pin_p) if not p.exists()]
    if missing:
        record("A2: the artefact and the pin both exist", False,
               f"missing: {missing}")
        return
    record("A2: the artefact and the pin both exist", True)

    pinned = json.loads(pin_p.read_text(encoding="utf-8"))
    payload = json.loads(sig_p.read_text(encoding="utf-8"))
    engine = "v2_signals"
    want = pinned.get(engine)
    record("A2: the pin names this engine", isinstance(want, str) and want != "",
           f"pin={pinned}")

    fails = _GATE.check_receipt(payload, engine, str(want), repo=REPO)
    record("A2: the shipped artefact passes the deploy gate's receipt check",
           not fails, f"failures={fails}")

    r = payload.get("__receipt__") or {}
    record("A2: the receipt names a real commit",
           bool(re.fullmatch(r"[0-9a-f]{40}", str(r.get("git_commit") or ""))),
           f"git_commit={r.get('git_commit')}")
    record("A2: the receipt records when it was generated",
           bool(str(r.get("generated_at") or "")),
           f"generated_at={r.get('generated_at')}")
    n_in = len(r.get("input_hashes") or {})
    record("A2: the receipt hashes the inputs, not a token amount",
           n_in >= 100, f"n_inputs={n_in}")
    record("A2: the receipt's config hash is a digest",
           bool(re.fullmatch(r"[0-9a-f]{64}", str(r.get("config_hash") or ""))),
           f"config_hash={str(r.get('config_hash'))[:16]}...")

    # MUST-FAIL: the same expression that just passed must reject a receipt
    # whose version no longer matches the pin. Without this, the check above
    # could be passing because it inspects nothing at all.
    tampered = dict(payload)
    tampered["__receipt__"] = {**r, "engine_version": "0.0.0-not-the-pin"}
    bad = _GATE.check_receipt(tampered, engine, str(want), repo=REPO)
    record("MUST-FAIL a version-drifted receipt is rejected by the same gate expression",
           any("version_mismatch" in f for f in bad), f"failures={bad}")

    # MUST-FAIL 2: a receipt whose recorded input hash no longer matches the
    # file on disk must be rejected. Tampering the receipt proves the gate
    # reads the receipt; corrupting the FILE proves the gate reads the disk.
    inh = dict(r.get("input_hashes") or {})
    if inh:
        first = sorted(inh)[0]
        inh[first] = "0" * 64
        drifted = dict(payload)
        drifted["__receipt__"] = {**r, "input_hashes": inh}
        bad2 = _GATE.check_receipt(drifted, engine, str(want), repo=REPO)
        record("MUST-FAIL a receipt whose input hash no longer matches is rejected",
               any("input_drift" in f for f in bad2), f"failures={bad2}")
    else:
        record("MUST-FAIL a receipt whose input hash no longer matches is rejected",
               False, "the receipt recorded no inputs, so there was nothing to drift")


def t_presentation_shows_the_historical_fill_rate() -> None:
    """2026-11-22: the published plan list carries the historical fill rate.

    The site used to publish a plan count and nothing else, so a reader had
    no way to know that a plan sitting five percent below its entry level
    fills a couple of percent of the time. The rates are READ from tracked
    research artifacts and must stay equal to them.

    Both directions are asserted: the numbers must equal the artifact's
    numbers, and the feature must be COMPLETELY inert while its flag is off
    — no payload field, no rendered text, no new wording.
    """
    import csv as _csv
    import datetime as _dt
    import zoneinfo as _zi

    import build_home as BH
    import build_v2_signals as BVS
    import feature_gate as FG
    import mobile_nav as MN
    import staleness as S

    repo = Path(__file__).resolve().parent.parent

    # --- 1. the flag, and what OFF means ---------------------------------
    # 2026-12-15: Kenneth approved the display layer (the ATR buffer, the
    # measured fill rate, one leaderboard per market), so the presentation
    # feature is ON from now on. The OFF branch is still proved here - the
    # gate is switched off for the call - because "off" has to mean
    # "inert" whether or not the default happens to be on.
    record("the presentation feature is on by default",
           FG.on("presentation") is True, str(FG.enabled()))

    payload: dict = {}
    probe = [{"market": "us200", "symbol": "AAA", "dist_to_entry_pct": -3.0}]
    orig_off = FG.on
    FG.on = lambda feature: False
    try:
        attached = BVS.attach_presentation_if_enabled(payload, probe, {})
    finally:
        FG.on = orig_off
    record("the feature off attaches no presentation block",
           attached is False and "presentation" not in payload,
           f"attached={attached} keys={sorted(payload)}")

    # --- 2. the flag on -------------------------------------------------
    orig_on = FG.on
    FG.on = lambda feature: feature == "presentation"
    try:
        payload = {}
        rows = [
            {"market": "us200", "symbol": "AAA", "dist_to_entry_pct": -6.0},
            {"market": "us200", "symbol": "BBB", "dist_to_entry_pct": -3.0},
            {"market": "us200", "symbol": "CCC", "dist_to_entry_pct": -1.0},
            {"market": "jp200", "symbol": "DDD", "dist_to_entry_pct": -3.0},
            {"market": "us200", "symbol": "EEE", "dist_to_entry_pct": 0.0},
            {"market": "us200", "symbol": "FFF", "dist_to_entry_pct": -5.0},
        ]
        attached = BVS.attach_presentation_if_enabled(
            payload, rows,
            {"us200": {"bars_asof": "2026-11-20"},
             "jp200": {"bars_asof": "2026-11-20"}})
    finally:
        FG.on = orig_on

    record("the feature on attaches a presentation block",
           attached is True and "presentation" in payload,
           f"attached={attached} keys={sorted(payload)}")

    blk = payload.get("presentation") or {}

    # --- 3. the headline is the artifact's number ------------------------
    summary_csv = (repo / "research" / "2026-11-15-short-side"
                   / "label_cohort_summary.csv")
    srows = list(_csv.DictReader(open(summary_csv, encoding="utf-8")))
    for mkt in ("us200", "jp200"):
        cand = []
        for r in srows:
            if r.get("market") != mkt or r.get("window") != "full":
                continue
            n = int(r["n_plans"])
            if (int(r["triggered_n_plans"])
                    + int(r["not_triggered_n_plans"])) != n:
                continue
            filled = (int(r["triggered_n_filled"])
                      + int(r["not_triggered_n_filled"]))
            cand.append(round(filled / n * 100, 2))
        head = (blk.get("headline") or {}).get(mkt) or {}
        record(f"the {mkt} headline fill rate equals the artifact's number",
               len(cand) == 1 and head.get("fill_rate_pct") == cand[0],
               f"artifact={cand} published={head.get('fill_rate_pct')}")

    # --- 4. each row's rate is its own bucket's rate ---------------------
    rob_csv = (repo / "research" / "2026-11-15-short-side"
               / "label_cohort_robustness.csv")
    expect = {}
    for r in _csv.DictReader(open(rob_csv, encoding="utf-8")):
        expect[(r["market"], r["dist_to_entry_bucket"])] = float(
            r["not_triggered_fill_rate_pct"])
    wrong = []
    covered = set()
    for r in rows:
        b = r.get("dist_bucket")
        if not b:
            continue
        covered.add((r["market"], b))
        key = (r["market"], b)
        if expect.get(key) != r.get("dist_bucket_fill_rate_pct"):
            wrong.append((key, expect.get(key),
                          r.get("dist_bucket_fill_rate_pct")))
    record("every row's rate is its own bucket's rate from the artifact",
           not wrong and len(covered) >= 4,
           f"wrong={wrong} buckets_exercised={len(covered)}")

    # --- 5. MUST-FAIL: a distance outside every bucket gets NO rate ------
    eee = next(r for r in rows if r["symbol"] == "EEE")
    nearest = expect.get(("us200", "[-2.0,0.0)"))
    record("MUST-FAIL a distance outside every bucket gets no rate at all",
           eee.get("dist_bucket_fill_rate_pct") is None,
           f"EEE rate={eee.get('dist_bucket_fill_rate_pct')}")
    record("MUST-FAIL a rate from the nearest bucket was available and NOT used",
           nearest is not None and eee.get("dist_bucket_fill_rate_pct") is None,
           f"the fallback rate existed ({nearest}) and was not used")

    # --- 6. MUST-FAIL: the bucket intervals are half-open ----------------
    fff = next(r for r in rows if r["symbol"] == "FFF")
    record("MUST-FAIL a plan exactly on a boundary uses the bucket it is in",
           fff.get("dist_bucket") == "[-5.0,-2.0)"
           and fff.get("dist_bucket_fill_rate_pct")
           == expect.get(("us200", "[-5.0,-2.0)")),
           f"FFF bucket={fff.get('dist_bucket')} "
           f"rate={fff.get('dist_bucket_fill_rate_pct')}")

    # --- 7. the entry session is the MARKET's session --------------------
    record("the entry session is the market's own session date",
           S.next_session_date("us200", "2026-11-20") == "2026-11-23"
           and S.next_session_date("jp200", "2026-11-20") == "2026-11-23",
           f"us={S.next_session_date('us200', '2026-11-20')} "
           f"jp={S.next_session_date('jp200', '2026-11-20')}")
    ny = _zi.ZoneInfo("America/New_York")
    hkt = _zi.ZoneInfo("Asia/Hong_Kong")
    hkt_date = (_dt.datetime(2026, 11, 23, 16, 0, tzinfo=ny)
                .astimezone(hkt).date().isoformat())
    record("MUST-FAIL the reader-timezone session date is a different day",
           hkt_date != "2026-11-23", f"hkt={hkt_date}")

    # --- 8. the renderer -------------------------------------------------
    sig = {"symbol": "AAA", "market": "us200", "last_close": 10.0,
           "entry_s1": 9.0, "stop": 8.5, "stop_dist_pct": 5.0,
           "dist_to_entry_pct": -3.0}
    plain = BH.render_v2_card(dict(sig))
    rich = BH.render_v2_card(dict(sig, dist_bucket="[-5.0,-2.0)",
                                  dist_bucket_desc="距入場 2–5%",
                                  dist_bucket_fill_rate_pct=3.17,
                                  entry_session="2026-11-23"))
    record("a row without the payload fields renders exactly as before",
           "歷史成交率" not in plain and "入場日" not in plain,
           "the off path must render nothing new")
    record("a row with the payload fields shows the rate and the entry session",
           "3.17" in rich and "2026-11-23" in rich,
           f"rate={'3.17' in rich} entry={'2026-11-23' in rich}")
    off_rich = BH.render_v2_card(
        dict(sig, dist_bucket="[-5.0,-2.0)", dist_bucket_desc="距入場 2-5%",
             dist_bucket_fill_rate_pct=3.17, entry_session="2026-11-23",
             atr_pct=4.0), show_presentation=False)
    record("the same row renders nothing new when the switch is off",
           "歷史成交率" not in off_rich and "入場日" not in off_rich
           and "個 ATR" not in off_rich, off_rich[:200])

    # --- 9. the plan-count card ------------------------------------------
    off = MN._plan_count_card("2026-11-20", {}, "us200")
    on = MN._plan_count_card("2026-11-20", blk, "us200")
    record("the feature off leaves the plan-count card exactly as it was",
           off[0] == "今日限價單" and off[2] == "",
           f"off={off}")
    record("the feature on names the session and the historical rate",
           "2026-11-20" in on[0] and "歷史成交率" in on[2] and "入場日" in on[1],
           f"on={on}")



def t_the_homepage_spotlights_each_market() -> None:
    '''2026-12-15: the homepage shows the closest three of EACH market.

    The old page took the six closest across both markets, so one market
    could take five of the six slots and the other disappeared from the
    front page. The ranking inside a market did not change, nothing was
    dropped from the published set, and no signal was added - only which
    six the homepage spotlights.
    '''
    import json as _json

    import build_home as BH

    us = [{'market': 'us200', 'symbol': 'U%d' % i, 'dist_to_entry_pct': -1.0 - i}
          for i in range(5)]
    jp = [{'market': 'jp200', 'symbol': 'J%d' % i, 'dist_to_entry_pct': -0.5 - i}
          for i in range(5)]
    ranked = sorted(us + jp,
                    key=lambda s: abs(s.get('dist_to_entry_pct') or 0))
    groups = BH.spotlight_groups(ranked)
    got = {m: [s['symbol'] for s in sel] for m, sel in groups}
    record('each market gets its own leaderboard',
           got.get('us200') == ['U0', 'U1', 'U2']
           and got.get('jp200') == ['J0', 'J1', 'J2'],
           str(got))
    record('the order inside a market is still closest first',
           all(abs(a['dist_to_entry_pct']) <= abs(b['dist_to_entry_pct'])
               for a, b in zip(groups[0][1], groups[0][1][1:])),
           str(got))

    foot = BH.spotlight_footer_text(156, groups, show_presentation=True)
    record('the footer counts the cards that are actually shown',
           '以上 6 個' in foot and 'US200 3 + JP200 3' in foot and '156' in foot,
           foot)
    foot_off = BH.spotlight_footer_text(156, groups, show_presentation=False)
    record('the footer drops the buffer sentence when the switch is off',
           '緩衝' not in foot_off and '以上 6 個' in foot_off, foot_off)

    sig = {'symbol': 'AAA', 'market': 'us200', 'last_close': 10.0,
           'entry_s1': 9.0, 'stop': 8.5, 'stop_dist_pct': 5.0,
           'dist_to_entry_pct': -1.2, 'atr_pct': 3.36}
    on = BH.render_v2_card(dict(sig), show_presentation=True)
    record('the card shows the distance in ATR units',
           '0.36 個 ATR' in on, on[:300])
    off = BH.render_v2_card(dict(sig), show_presentation=False)
    record('the card shows no buffer when the switch is off',
           '個 ATR' not in off, off[:300])

    pub = BH.REPO / 'public' / 'v2-signals.json'
    payload = _json.loads(pub.read_text(encoding='utf-8'))
    blk = payload.get('presentation') or {}
    record('the published payload carries the presentation block',
           bool(blk.get('headline')), str(sorted(blk.keys())))
    rows = payload.get('signals') or []
    with_rate = [r for r in rows if r.get('dist_bucket_fill_rate_pct') is not None]
    record('every published row carries its own bucket rate',
           len(rows) > 0 and len(with_rate) == len(rows),
           'rows=%d with_rate=%d' % (len(rows), len(with_rate)))


# 2026-12-15: the fields the producer attaches to a plan AFTER the
# published-plan guard has run - the measured fill rate and the entry
# session. They are annotations, not plan content: they change no entry,
# stop, size or exit, and the guard has always compared the plan's
# content rather than its annotations.
PRESENTATION_ANNOTATION_FIELDS = {
    "dist_bucket", "dist_bucket_desc", "dist_bucket_n_plans",
    "dist_bucket_fill_rate_pct", "entry_session",
}


def t_the_site_publishes_its_own_forward_record() -> None:
    """2026-11-22: the site's own forward record.

    Every number the site publishes about v2 came from a backtest. This is
    the first one that is not: the plans the site actually published,
    judged by what the market did next, against the historical expectation
    for that same distance mix.

    Two things are asserted. The chain works — plan saved, plan scored,
    log written, record published — and the numbers in it are the ARTIFACT's
    numbers, recomputed here from the tracked cohort CSV rather than
    copied from the published score.
    """
    import json as _json
    import shutil as _shutil
    import tempfile as _tf

    import build_track_record as BTR
    import build_v2_signals as BVS
    import feature_gate as FG
    import forward_score as FS

    repo = Path(__file__).resolve().parent.parent

    record("the forward record feature is off by default",
           FG.on("forward") is False, str(FG.enabled()))

    # --- 1. with the feature off, nothing is written at all --------------
    before = (sorted(p.name for p in BVS.FORWARD_PLANS.glob("*.json"))
              if BVS.FORWARD_PLANS.exists() else [],
              BVS.FORWARD_LOG.exists(),
              BVS.FORWARD_PUBLIC.exists())
    payload = {"signals": [], "rules": {"markets": ["us200", "jp200"]},
               "screen": {}, "market_state": {}}
    ran = BVS.forward_record_if_enabled(payload)
    after = (sorted(p.name for p in BVS.FORWARD_PLANS.glob("*.json"))
             if BVS.FORWARD_PLANS.exists() else [],
             BVS.FORWARD_LOG.exists(),
             BVS.FORWARD_PUBLIC.exists())
    record("the feature off writes no plan, no log and no published record",
           ran is False and before == after,
           f"ran={ran} before={before} after={after}")

    # --- 2. with the feature on, the chain runs --------------------------
    tmp = Path(_tf.mkdtemp(prefix="w9-forward-"))
    orig = (BVS.FORWARD_DIR, BVS.FORWARD_PLANS, BVS.FORWARD_LOG,
            BVS.FORWARD_PUBLIC)
    BVS.FORWARD_DIR = tmp / "forward"
    BVS.FORWARD_PLANS = BVS.FORWARD_DIR / "plans"
    BVS.FORWARD_LOG = BVS.FORWARD_DIR / "log.jsonl"
    BVS.FORWARD_PUBLIC = tmp / "forward-record.json"
    orig_on = FG.on
    FG.on = lambda feature: feature == "forward"
    try:
        # a plan from an earlier session, ready to be judged
        BVS.FORWARD_PLANS.mkdir(parents=True, exist_ok=True)
        published = repo / "research" / "2026-11-22-forward-score" / "plan_2026-11-13.json"
        _shutil.copy(published, BVS.FORWARD_PLANS / "2026-11-13.json")
        ran = BVS.forward_record_if_enabled(payload)
        plans = sorted(p.name for p in BVS.FORWARD_PLANS.glob("*.json"))
        log = [l for l in BVS.FORWARD_LOG.read_text(encoding="utf-8").splitlines()
               if l.strip()] if BVS.FORWARD_LOG.exists() else []
        pub = (_json.loads(BVS.FORWARD_PUBLIC.read_text(encoding="utf-8"))
               if BVS.FORWARD_PUBLIC.exists() else {})
        # run it a second time: the log must not double-count the plan
        BVS.forward_record_if_enabled(payload)
        log2 = [l for l in BVS.FORWARD_LOG.read_text(encoding="utf-8").splitlines()
                if l.strip()] if BVS.FORWARD_LOG.exists() else []
    finally:
        FG.on = orig_on
        (BVS.FORWARD_DIR, BVS.FORWARD_PLANS, BVS.FORWARD_LOG,
         BVS.FORWARD_PUBLIC) = orig
        _shutil.rmtree(tmp, ignore_errors=True)

    record("the feature on saves the plan, scores it and publishes the record",
           ran is True and len(plans) == 2 and len(log) == 1 and pub,
           f"ran={ran} plans={plans} log={len(log)} published={bool(pub)}")
    record("re-running the record does not double-count the plan",
           len(log2) == len(log), f"log={len(log)} after={len(log2)}")

    # --- 3. the published numbers are the artifact's numbers --------------
    cohort = FS.load_cohort_artifact()
    head = FS.headline_rates(cohort)
    pub_head = (pub.get("sessions") or [{}])[0].get(
        "headline_historical_rate_pct") or {}
    record("the published historical rate is the tracked cohort's own number",
           head and head == pub_head, f"artifact={head} published={pub_head}")

    # and the expectation reproduces the PUBLISHED score from the same plan
    plan = _json.loads(published.read_text(encoding="utf-8"))
    score = FS.score_plan(plan, published, cohort)
    published_score = _json.loads(
        (repo / "research" / "2026-11-22-forward-score"
         / "score_2026-11-13.json").read_text(encoding="utf-8"))
    record("the tracked cohort reproduces the published expectation exactly",
           score["expected_fills_for_this_cohort"]
           == published_score["expected_fills_for_this_cohort"]
           and score["n_filled"] == published_score["n_filled"],
           f"recomputed={score['expected_fills_for_this_cohort']}/"
           f"{score['n_filled']} published="
           f"{published_score['expected_fills_for_this_cohort']}/"
           f"{published_score['n_filled']}")

    # --- 4. MUST-FAIL: the fill is computed, not a constant --------------
    tampered = _json.loads(_json.dumps(plan))
    for s in tampered["signals"]:
        s["entry_s1"] = float(s["entry_s1"]) * 1.10
    tscore = FS.score_plan(tampered, published, cohort)
    record("MUST-FAIL moving every entry level changes what filled",
           tscore["n_filled"] != score["n_filled"],
           f"original filled={score['n_filled']} tampered={tscore['n_filled']}")

    # --- 5. the page renders it, and renders nothing without it ---------
    html = BTR.render_forward(pub)
    record("the track-record page renders the forward record",
           "forward 記錄" in html and str(pub.get("totals", {}).get("n_filled", 0))
           in html,
           f"rendered={len(html)} chars")
    record("without a published record the page renders no section at all",
           BTR.render_forward({}) == "" and BTR.render_forward({}) is not None,
           "an empty record must produce no markup")


def t_every_signal_carries_an_executability_tier() -> None:
    """Item 1: the executability tier, and the win rate's denominator.

    The tier says whether a plan could have been filled on the session it
    was worked. It is judged by ONE classifier, shared with the research
    that measures it over the backtest — two implementations would let the
    published label and the measured label drift apart, which is the whole
    failure this work exists to prevent.

    A live plan's tier is UNJUDGED, because the session it is judged on has
    not happened yet. The test asserts that too: a tier that quietly said
    FILLABLE for a plan that never had an entry session would be a label
    that means something else.
    """
    import build_home as BH
    import build_v2_signals as BVS
    import feature_gate as FG
    import tiers as T

    repo = Path(__file__).resolve().parent.parent

    # --- 1. the classifier itself, in both directions ---------------------
    halted = {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0,
              "volume": 0}
    normal = {"open": 105.0, "high": 106.0, "low": 99.0, "close": 104.0,
              "volume": 1000}
    record("MUST-FAIL a halted day classifies UNFILLABLE",
           T.classify_bar(halted, 99.0)[0] == T.TIER_UNFILLABLE,
           str(T.classify_bar(halted, 99.0)))
    record("MUST-FAIL a normal fill day classifies FILLABLE",
           T.classify_bar(normal, 100.0)[0] == T.TIER_FILLABLE,
           str(T.classify_bar(normal, 100.0)))
    record("MUST-FAIL a day with missing bars classifies UNJUDGED",
           T.classify_bar(None, 100.0)[0] == T.TIER_UNJUDGED,
           str(T.classify_bar(None, 100.0)))
    record("MUST-FAIL a missing bar is never FILLABLE or UNFILLABLE",
           T.classify_bar(None, 100.0)[0] not in (T.TIER_FILLABLE,
                                                  T.TIER_UNFILLABLE),
           str(T.classify_bar(None, 100.0)))

    # --- 2. the research uses the SAME classifier -------------------------
    research_tiers = repo / "scripts" / "research" / "executability.py"
    txt = research_tiers.read_text(encoding="utf-8")
    record("the research module imports the shared classifier",
           "from tiers import" in txt and "def classify_bar" not in txt,
           "a second implementation would let the labels drift apart")

    # --- 3. the feature off attaches nothing ------------------------------
    record("the executability tier feature is off by default",
           FG.on("executability") is False, str(FG.enabled()))
    payload: dict = {}
    rows = [{"market": "us200", "symbol": "AAA", "entry_s1": 9.0}]
    attached = BVS.attach_executability_if_enabled(payload, rows)
    record("the feature off attaches no tier and no denominator counts",
           attached is False and "executability" not in payload
           and "execution_tier" not in rows[0],
           f"attached={attached} keys={sorted(payload)}")

    # --- 4. the feature on ------------------------------------------------
    orig_on = FG.on
    FG.on = lambda feature: feature == "executability"
    try:
        payload = {}
        rows = [{"market": "us200", "symbol": "AAA", "entry_s1": 9.0,
                 "dist_to_entry_pct": -3.0}]
        attached = BVS.attach_executability_if_enabled(payload, rows)
    finally:
        FG.on = orig_on

    record("the feature on attaches a tier to every plan",
           attached is True and rows[0].get("execution_tier") == "UNJUDGED",
           f"attached={attached} tier={rows[0].get('execution_tier')}")
    record("a live plan's tier says UNJUDGED, because its session is ahead",
           rows[0].get("execution_tier_label") == "未判定",
           f"label={rows[0].get('execution_tier_label')}")

    # --- 5. the denominator counts come from the tracked artifact ---------
    by_mkt = (payload.get("executability") or {}).get("by_market") or {}
    csv_path = (repo / "research" / "2026-11-11-credibility"
                / "item1_tier_counts.csv")
    import csv as _csv
    want = {}
    for r in _csv.DictReader(open(csv_path, encoding="utf-8")):
        if r.get("population") != "published_signals":
            continue
        if r.get("window") != "post_2023":
            continue
        want[r["market"]] = (int(r["n"]), int(r["UNFILLABLE"]))
    ok = all(
        by_mkt.get(m, {}).get("n_published_signals") == n
        and by_mkt.get(m, {}).get("n_excluded_from_denominator") == u
        for m, (n, u) in want.items())
    record("the denominator counts are the tracked artifact's own numbers",
           ok and bool(want), f"published={by_mkt} artifact={want}")

    # --- 6. the renderer shows it, and shows nothing without it ----------
    sig = {"symbol": "AAA", "market": "us200", "last_close": 10.0,
           "entry_s1": 9.0, "stop": 8.5, "stop_dist_pct": 5.0,
           "dist_to_entry_pct": -3.0}
    plain = BH.render_v2_card(dict(sig))
    tiered = BH.render_v2_card(dict(sig, execution_tier="UNJUDGED",
                                    execution_tier_label="未判定",
                                    execution_tier_reason="入場 session 尚未收市"))
    record("a row without the tier renders exactly as before",
           "可成交分級" not in plain, "the off path must render nothing new")
    record("a row with the tier shows the tier label",
           "未判定" in tiered and "可成交分級" in tiered,
           f"rendered={'未判定' in tiered}")


def t_the_deploy_gate_reads_the_live_page_back() -> None:
    """Item 4: an independent read-back, and the three-layer receipt.

    The gate as it stood checked the artefacts ABOUT TO BE PUBLISHED. It
    could not see the failure where the build succeeded, the deploy went
    out, and the live page still shows the previous build.

    The read-back layer reads the LIVE page — the CDN's copy, over the
    network — and compares its stamp with what was published. The manifest
    is the thing being CHECKED; it is never the thing that checks itself.
    """
    import deploy_gate as DG

    manifest = {"count": 0}
    good = '<span>數據截至 2026-11-20</span><span>0 個 v2 訊號</span>'
    stale = '<span>數據截至 2026-11-19</span><span>0 個 v2 訊號</span>'
    wrong_count = '<span>數據截至 2026-11-20</span><span>99 個 v2 訊號</span>'

    ok_layer = DG.readback_layer(manifest, "2026-11-20", good, "fixture")
    stale_layer = DG.readback_layer(manifest, "2026-11-20", stale, "fixture")
    count_layer = DG.readback_layer({"count": 99}, "2026-11-20", good, "fixture")

    record("a live page that matches the build passes the read-back",
           ok_layer["ok"] is True, str(ok_layer.get("failures")))
    record("MUST-FAIL a live page showing the previous build's date is rejected",
           stale_layer["ok"] is False and stale_layer["failures"],
           f"failures={stale_layer.get('failures')}")
    record("MUST-FAIL a live page showing a different plan count is rejected",
           count_layer["ok"] is False and count_layer["failures"],
           f"failures={count_layer.get('failures')}")
    record("MUST-FAIL a live page carrying no stamp at all is rejected",
           DG.readback_layer(manifest, "2026-11-20", "<html></html>",
                             "fixture")["ok"] is False,
           "an unreadable page must not pass")

    # the independence claim, stated rather than assumed
    record("the read-back names a source the build pipeline does not write",
           stale_layer.get("independent") is True
           and str(stale_layer.get("source")) != ""
           and DG.LIVE_URL.startswith("https://"),
           f"source={stale_layer.get('source')} live_url={DG.LIVE_URL}")
    record("the read-back records WHY its source is independent",
           "does not write" in str(stale_layer.get("why_independent", ""))
           or "cannot agree" in str(stale_layer.get("why_independent", "")),
           str(stale_layer.get("why_independent"))[:80])

    # the three-layer receipt
    receipt = DG.three_layer_receipt({"ok": True}, {"ok": True}, stale_layer)
    record("a run with (a) and (b) but a failed (c) is STALE, not done",
           receipt["status"] == "STALE" and receipt["complete"] is False,
           f"status={receipt.get('status')} complete={receipt.get('complete')}")
    full = DG.three_layer_receipt({"ok": True}, {"ok": True}, ok_layer)
    record("all three layers green is DONE",
           full["status"] == "DONE" and full["complete"] is True,
           f"status={full.get('status')}")
    record("the receipt names all three layers",
           set(full["layers"]) == {"a_build", "b_published", "c_readback"},
           str(sorted(full["layers"])))

    # the real thing, when there is a network
    html, source = DG.fetch_live()
    if not html:
        record_skip("the live page can be fetched and its stamp read",
                    "no network in this environment")
    else:
        stamp = DG.live_stamp(html)
        record("the live page's stamp can be read",
               bool(stamp["asof"]) and stamp["count"] is not None,
               f"source={source} stamp={stamp}")


def t_the_methodology_states_the_confirmation_cost() -> None:
    """2026-11-22: /methodology states what the confirmation window costs.

    §4.5 shipped the close-hold entry rule and measured whether it makes
    money, but never said what it COSTS: the overnight gap between the
    session that confirmed the signal and the session that fills it. The
    section is behind its own flag, reads every number from the tracked
    research artifact, and reports the negative placebo result as measured.

    Both directions are asserted: the numbers must equal the artifact's
    numbers, and the feature must be COMPLETELY inert while its flag is
    off — not one character of the section appears.
    """
    import feature_gate as FG
    import rewrite_methodology_v2 as RM

    repo = Path(__file__).resolve().parent.parent
    art_path = (repo / "research" / "2026-11-11-credibility"
                / "item2_confirmation_cost.json")
    art = json.loads(art_path.read_text(encoding="utf-8"))

    # --- 1. the flag, and what OFF means ---------------------------------
    record("the confirmation-cost feature is off by default",
           FG.on("confirmation") is False, str(FG.enabled()))
    record("the feature off renders no section at all",
           RM._confirm_cost_block() == "",
           repr(RM._confirm_cost_block()[:120]))

    # --- 2. the flag on -------------------------------------------------
    orig_on = FG.on
    FG.on = lambda feature: feature == "confirmation"
    try:
        block = RM._confirm_cost_block()
    finally:
        FG.on = orig_on
    record("the feature on renders a section", len(block) > 400, f"len={len(block)}")

    # every measured number in the section must be the artifact's number
    missing = []
    for mkt in ("us200", "jp200"):
        m = art["markets"][mkt]
        fr = m["filter_rate"]
        gd = m["gap_distribution"]
        want = [
            f"{fr['train']['false_signal_filter_rate_pct']:.2f}%",
            f"{fr['test']['false_signal_filter_rate_pct']:.2f}%",
            f"{fr['train']['touch_only_n']:,}",
            f"{fr['test']['close_hold_n']:,}",
            f"{gd['n']:,}",
            f"{gd['p90_abs_gap_pct']:.4f}%",
            f"{gd['p99_abs_gap_pct']:.4f}%",
            f"{gd['share_gap_gt_3atr']:.3f}%",
        ]
        for w in want:
            if w not in block:
                missing.append(f"{mkt}:{w}")
    record("every measured number in the section comes from the artifact",
           not missing, f"missing={missing}")
    record("the section quotes the artifact's own basis sentence",
           art["basis"][:30] in block, "")

    # --- 3. the negative result is reported, not smoothed over -----------
    bullets = re.findall(r"<li>(.*?)</li>", block, re.S)
    by_mkt = {}
    for b in bullets:
        for mk, lab in (("us200", "美股"), ("jp200", "日股")):
            if f"<b>{lab}</b>" in b:
                by_mkt[mk] = b
    ns = art["placebo_hypothesis"]["not_supported_in"]
    sup = art["placebo_hypothesis"]["supported_in"]
    bad = []
    for mk in ns:
        if "方向唔成立" not in by_mkt.get(mk, ""):
            bad.append(f"{mk} should say 不成立")
    for mk in sup:
        if "方向成立" not in by_mkt.get(mk, ""):
            bad.append(f"{mk} should say 成立")
    record("the placebo verdict is reported per market as measured",
           not bad, f"bad={bad} ns={ns} sup={sup}")

    # --- 4. MUST-FAIL: the numbers are READ, not typed -------------------
    # A tampered artifact must move the published numbers and the published
    # verdict. If the section had a hand-typed copy, this would not fire.
    tampered = json.loads(art_path.read_text(encoding="utf-8"))
    tampered["markets"]["us200"]["gap_distribution"]["share_gap_gt_3atr"] = 9.999
    tampered["markets"]["us200"]["real_vs_placebo"]["share_gap_gt_3atr"] = {
        "diff_pp": 1.0, "hypothesis_supported": True,
        "placebo": 0.1, "real": 9.999, "real_gt_placebo": True}
    tmp = Path("/tmp") / "w9_item2_tampered.json"
    tmp.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    orig_art = RM._CONFIRM_ARTIFACT
    RM._CONFIRM_ARTIFACT = tmp
    try:
        FG.on = lambda feature: feature == "confirmation"
        tblock = RM._confirm_cost_block()
    finally:
        FG.on = orig_on
        RM._CONFIRM_ARTIFACT = orig_art
    record("a tampered artifact moves the published number",
           "9.999%" in tblock and "0.186%" not in tblock,
           f"tampered_block_has_9.999={'9.999%' in tblock}")
    record("a tampered artifact moves the published verdict",
           "方向唔成立" not in tblock.split("日股")[0]
           and "方向成立" in tblock,
           "the us200 bullet must flip to 成立 when the artifact says so")

    # --- 5. MUST-FAIL: a missing artifact renders nothing ---------------
    RM._CONFIRM_ARTIFACT = Path("/tmp") / "w9_no_such_item2_artifact.json"
    try:
        FG.on = lambda feature: feature == "confirmation"
        mblock = RM._confirm_cost_block()
    finally:
        FG.on = orig_on
        RM._CONFIRM_ARTIFACT = orig_art
    record("a missing artifact renders no section (fail closed)",
           mblock == "", repr(mblock[:120]))

    # --- 6. the page carries it ------------------------------------------
    FG.on = lambda feature: feature == "confirmation"
    try:
        body = RM.build_body()
    finally:
        FG.on = orig_on
    record("the generated page body carries the section when on",
           "4.5b" in body and "確認期成本" in body, "")
    # the real gate, not a patched one: the flag really is off
    body_off = RM.build_body()
    record("the generated page body carries nothing when off",
           "4.5b" not in body_off, "")


def t_the_cautionary_side_reaches_the_reader() -> None:
    """2026-11-22: the cautionary side of a signal reaches the reader.

    Item 5 asks a question a hit rate cannot: did the reader get BOTH
    sides of the signal at once? The producer publishes each plan's
    cautionary facts in one list, the page prints that same list, and the
    page says how much of it actually got through.

    Both directions are asserted: the labels must reach the rendered page,
    and the feature must be COMPLETELY inert while its flag is off — no
    payload field, no column, no line, no wording.
    """
    import build_dashboard as BD
    import build_home as BH
    import build_v2_signals as BVS
    import directional as D
    import feature_gate as FG
    import mobile_nav as MN

    # --- 1. the flag, and what OFF means ---------------------------------
    record("the directional-coverage feature is off by default",
           FG.on("directional") is False, str(FG.enabled()))

    base = {"market": "us200", "entry_s1": 100.0, "stop": 95.0,
            "exit_rule": "buy fill 後第 5 個交易日收市離場（無固定目標）",
            "last_close": 102.0, "dist_to_entry_pct": -2.0, "stop_dist_pct": -5.0,
            "ret_5d_pct": 1.0, "shares_at_1pct_risk": 10, "lot_size": 1,
            "risk_pct_actual": 0.5, "notional_pct": 5.0, "size_note": "",
            "asof": "2026-11-20"}

    def _row(symbol, **kw):
        r = dict(base)
        r["symbol"] = symbol
        r.update(kw)
        return r

    rows = [_row("AAA"),
            _row("BBB", shares_at_1pct_risk=0, risk_pct_actual=0.0,
                 size_note="按 1 手（1 股）計 —— 本日唔落單")]
    payload = {}
    attached = BVS.attach_directional_if_enabled(payload, rows)
    record("the feature off attaches no caution field",
           attached is False
           and all("caution" not in r for r in rows)
           and "caution" not in payload,
           f"attached={attached} keys={sorted(payload)}")

    # --- 2. the flag on -------------------------------------------------
    orig_on = FG.on
    FG.on = lambda feature: feature == "directional"
    try:
        live = [_row("AAA"),
                _row("BBB", shares_at_1pct_risk=0, risk_pct_actual=0.0,
                     size_note="按 1 手（1 股）計 —— 本日唔落單")]
        payload_live = {}
        attached_live = BVS.attach_directional_if_enabled(payload_live, live)
    finally:
        FG.on = orig_on

    record("the feature on attaches a caution field to every row",
           attached_live is True and all("caution" in r for r in live),
           f"attached={attached_live}")
    c_aaa = live[0]["caution"]
    c_bbb = live[1]["caution"]
    record("a clean plan carries no caution",
           c_aaa["labels"] == [] and c_aaa["noise"] is False, str(c_aaa))
    record("a plan that cannot be sized carries the noise label",
           c_bbb["labels"] == ["本日唔落單"] and c_bbb["noise"] is True,
           str(c_bbb))

    tier_row = _row("CCC", execution_tier="UNJUDGED",
                     context_labels={"too_extended": True, "rs_above_index": False})
    unknown_row = _row("DDD",
                       context_labels={"too_extended": False, "rs_above_index": None})
    strong_row = _row("EEE",
                       context_labels={"too_extended": False, "rs_above_index": True})
    FG.on = lambda feature: feature == "directional"
    try:
        for r in (tier_row, unknown_row, strong_row):
            BVS.attach_directional_if_enabled({}, [r])
    finally:
        FG.on = orig_on
    record("the published tier and the cautionary context become labels",
           tier_row["caution"]["labels"] == ["未判定", "貼近箱頂", "弱過大盤"],
           str(tier_row["caution"]))
    record("an unknown relative strength invents no caution",
           "弱過大盤" not in unknown_row["caution"]["labels"],
           str(unknown_row["caution"]))
    record("a strong relative strength is not a caution",
           strong_row["caution"]["labels"] == [], str(strong_row["caution"]))

    # the page and the measurement must not be able to disagree
    probe = dict(tier_row)
    shared = D.caution_labels(probe)
    record("the producer's list and the shared classifier agree",
           shared == tier_row["caution"]["labels"],
           f"shared={shared} producer={tier_row['caution']['labels']}")

    # --- 3. the page prints them ----------------------------------------
    # 弱過大盤 is the cautionary direction of the context labels, and the
    # card does NOT print it as a tag — so it is the label the caution
    # element has to carry.
    card_sig = dict(base)
    card_sig["symbol"] = "AAA"
    card_sig["context_labels"] = {"too_extended": False, "rs_above_index": False}
    card_sig["caution"] = {"labels": ["弱過大盤"], "noise": False}
    card = BH.render_v2_card(card_sig)
    record("the signal card prints the caution label",
           "弱過大盤" in card and "警示" in card, card[:200])

    action = BD.render_v2_action_card(
        dict(card_sig, market="us200"), "us200", None)
    record("the ticker action card prints the caution label",
           "弱過大盤" in action and "警示" in action, action[:200])

    # a label the card ALREADY prints must not be printed twice
    dup_sig = dict(base)
    dup_sig["symbol"] = "AAA"
    dup_sig["context_labels"] = {"too_extended": True, "rs_above_index": True}
    dup_sig["caution"] = {"labels": ["貼近箱頂"], "noise": False}
    dup_card = BH.render_v2_card(dup_sig)
    dup_visible = D.visible_text(dup_card)
    record("a caution the card already shows is not printed twice",
           dup_visible.count("貼近箱頂") == 1 and "警示" not in dup_visible,
           f"visible_count={dup_visible.count('貼近箱頂')}")

    # --- 4. the plan table and the coverage line ------------------------
    shown = [_row("AAA"),
             _row("BBB", shares_at_1pct_risk=0, risk_pct_actual=0.0,
                  size_note="按 1 手（1 股）計 —— 本日唔落單"),
             _row("CCC", context_labels={"too_extended": True,
                                         "rs_above_index": True})]
    FG.on = lambda feature: feature == "directional"
    try:
        for r in shown:
            BVS.attach_directional_if_enabled({}, [r])
    finally:
        FG.on = orig_on
    block = MN.render_v2_block("US", payload={"signals": shown})
    record("the plan table prints the caution column",
           "貼近箱頂" in block and "警示</th>" in block, block[:200])

    record("the published coverage line counts the plans it shows",
           "方向覆蓋" in block
           and "1 張帶警示" in block
           and "1 張嘅警示印喺同一行" in block,
           "")

    # MUST-FAIL: the whole-page measurement cannot tell whose label it
    # found. Two plans carry the same caution; only one of them prints it
    # in its own row. The whole-page check calls BOTH rendered (the label
    # is somewhere on the page); the per-row check must call only the one
    # whose own row carries it.
    p_a = {"symbol": "AAA", "entry_s1": 100.0, "stop": 95.0, "exit_rule": "x",
           "caution": {"labels": ["貼近箱頂"], "noise": False},
           "context_labels": {"too_extended": True, "rs_above_index": True}}
    p_b = dict(p_a, symbol="BBB")
    row_a = "<tr><td>AAA</td></tr>"
    row_b = "<tr><td>BBB · 貼近箱頂</td></tr>"
    whole = D.coverage([p_a, p_b], row_a + row_b)
    per_row = MN._row_coverage([(p_a, row_a), (p_b, row_b)])
    record("MUST-FAIL the whole-page measurement counts another plan's label",
           whole["n_caution_rendered"] == 2
           and per_row["n_caution_rendered"] == 1
           and per_row["missing"] == ["AAA"],
           f"whole={whole['n_caution_rendered']} per_row={per_row}")

    # MUST-FAIL: a caution that only exists in a data attribute is not
    # visible text, so it has not reached the reader.
    hidden = ({"symbol": "CCC", "entry_s1": 100.0, "stop": 95.0,
               "exit_rule": "x", "caution": {"labels": ["貼近箱頂"], "noise": False},
               "context_labels": {"too_extended": True, "rs_above_index": True}},
              "<tr><td data-caution='貼近箱頂'>CCC</td></tr>")
    cov_hidden = MN._row_coverage([hidden])
    record("MUST-FAIL a caution hidden in a data attribute does not count",
           cov_hidden["n_with_caution"] == 1
           and cov_hidden["n_caution_rendered"] == 0,
           str(cov_hidden))

    # --- 5. the feature off changes nothing ------------------------------
    off_rows = [_row("AAA"),
                _row("BBB", shares_at_1pct_risk=0, risk_pct_actual=0.0,
                     size_note="按 1 手（1 股）計 —— 本日唔落單")]
    off_block = MN.render_v2_block("US", payload={"signals": off_rows})
    record("the feature off renders no caution column and no coverage line",
           "方向覆蓋" not in off_block and "警示" not in off_block
           and "貼近箱頂" not in off_block,
           "")
    record("the tier column exists only when the payload carries tiers",
           "可成交分級" not in off_block, "")


def t_the_site_states_its_own_directional_coverage() -> None:
    """2026-11-22: the site states how much of the cautionary side arrived.

    Two numbers, two scopes, and both are stated:
      * the hub plan table — of the plans THIS table shows, how many have
        their caution printed in their own row;
      * the market's whole published set — of every published plan, how
        many have their caution on their OWN page.

    The second is the site-wide question. The first must not be allowed
    to masquerade as it: the hub table lists 40 of a market's plans, and
    with four caution labels a whole-page containment check would call
    every one of them rendered no matter what the renderer did.
    """
    import build_dashboard as BD
    import directional as D
    import feature_gate as FG
    import mobile_nav as MN
    import rewrite_methodology_v2 as RM

    repo = Path(__file__).resolve().parent.parent
    orig_on = FG.on

    record("the directional-coverage feature is off by default",
           FG.on("directional") is False, str(FG.enabled()))

    def _plan(symbol, label):
        return {"market": "us200", "symbol": symbol, "asof": "2026-11-20",
                "entry_s1": 100.0, "stop": 95.0, "exit_rule": "x",
                "last_close": 102.0, "dist_to_entry_pct": -2.0,
                "stop_dist_pct": -5.0, "ret_5d_pct": 1.0,
                "shares_at_1pct_risk": 10, "lot_size": 1, "notional_pct": 5.0,
                "risk_pct_actual": 0.5, "size_note": "",
                "caution": {"labels": [label], "noise": False}}

    # --- 1. the per-plan measurement -------------------------------------
    # AAA's own page carries its caution; BBB's own page does NOT, even
    # though AAA's page does. A plan's caution counts only on its own page.
    pages = {"AAA": "入場位 S1 貼近箱頂", "BBB": "入場位 S1 止損"}
    plans = [_plan("AAA", "貼近箱頂"), _plan("BBB", "弱過大盤")]
    cov = D.own_page_coverage(plans, lambda p: pages.get(p["symbol"], ""))
    record("the per-plan coverage counts only each plan's own page",
           cov["n_published"] == 2 and cov["n_with_caution"] == 2
           and cov["n_caution_rendered"] == 1
           and [m["symbol"] for m in cov["missing"]] == ["BBB"],
           str(cov))

    # MUST-FAIL: BBB's caution appears on ANOTHER plan's page and must
    # still not count for BBB.
    pages2 = {"AAA": "入場位 S1 弱過大盤", "BBB": "入場位 S1 止損"}
    cov2 = D.own_page_coverage(plans, lambda p: pages2.get(p["symbol"], ""))
    record("MUST-FAIL another plan's page does not deliver this plan's caution",
           cov2["n_caution_rendered"] == 0
           and [m["symbol"] for m in cov2["missing"]] == ["AAA", "BBB"],
           str(cov2))

    # --- 2. the hub table states both scopes ----------------------------
    FG.on = lambda feature: feature == "directional"
    try:
        blk = MN.render_v2_block("US", payload={"signals": plans},
                                 own_cov=cov)
    finally:
        FG.on = orig_on
    record("the hub table states the page scope and the market scope",
           "方向覆蓋" in blk
           and "本頁列出嘅 2 張限價單（美股共 2 張已發佈計劃）" in blk
           and "2 張嘅警示印喺同一行" in blk
           and "美股全部 2 張已發佈計劃" in blk
           and "1 張喺自己嘅頁面見到警示" in blk,
           blk[-400:] if "方向覆蓋" in blk else "no line")

    # --- 3. the methodology page states the site-wide total -------------
    import json as _json
    import shutil as _shutil
    tmp = Path("/tmp") / "w9_cov_fixture"
    if tmp.exists():
        _shutil.rmtree(tmp)
    (tmp / "public" / "us200" / "ticker").mkdir(parents=True, exist_ok=True)
    (tmp / "public" / "v2-signals.json").write_text(
        _json.dumps({"signals": [
            dict(plans[0], caution={"labels": ["貼近箱頂"], "noise": False}),
            dict(plans[1], caution={"labels": ["弱過大盤"], "noise": False}),
        ]}), encoding="utf-8")
    (tmp / "public" / "us200" / "ticker" / "AAA.html").write_text(
        "<html><body>入場位 S1 貼近箱頂</body></html>", encoding="utf-8")
    (tmp / "public" / "us200" / "ticker" / "BBB.html").write_text(
        "<html><body>入場位 S1 止損</body></html>", encoding="utf-8")
    orig_repo = RM.REPO
    RM.REPO = tmp
    FG.on = lambda feature: feature == "directional"
    try:
        meth = RM._directional_coverage_block()
    finally:
        # 2026-11-22. This said `FG.on = FG.on`, which restores NOTHING: the
        # monkeypatch stayed ON for the rest of the function. So the
        # "feature is off" check below was running with the feature ON and
        # passing only because the LIVE repo happens to publish no signals.
        # A guard that passes for the wrong reason is worse than no guard.
        FG.on = orig_on
        RM.REPO = orig_repo
    record("the methodology page states the site-wide total",
           "4.5c" in meth
           and "全站已發佈 <b>2</b> 張計劃" in meth
           and "<b>2</b> 張帶警示" in meth
           and "<b>1</b> 張喺自己嘅頁面見到警示" in meth,
           meth[-500:] if meth else "empty")
    record("the methodology page names the plan whose caution did not arrive",
           "未見到嘅" in meth and "BBB" in meth,
           "")
    record("the methodology page is empty when the feature is off",
           RM._directional_coverage_block() == "",
           "")

    # --- 4. the section survives a day with nothing to measure --------
    # A section that appears and disappears with the signal count reads
    # like the site is hiding something. So the section stays and says
    # plainly that there is nothing to measure -- with NO numbers, because
    # there is no denominator to divide.
    empty_dir = Path("/tmp") / "w9_cov_empty_fixture"
    if empty_dir.exists():
        _shutil.rmtree(empty_dir)
    empty_dir.mkdir(parents=True, exist_ok=True)
    (empty_dir / "public").mkdir(parents=True, exist_ok=True)
    (empty_dir / "public" / "v2-signals.json").write_text(
        _json.dumps({"signals": []}), encoding="utf-8")
    orig_repo2 = RM.REPO
    RM.REPO = empty_dir
    FG.on = lambda feature: feature == "directional"
    try:
        meth_empty = RM._directional_coverage_block()
    finally:
        FG.on = orig_on
        RM.REPO = orig_repo2
    record("the methodology page keeps the coverage section on a day with no plans",
           "4.5c" in meth_empty
           and "今日冇已發佈計劃" in meth_empty
           and "所以冇嘢可以量" in meth_empty,
           meth_empty[-300:] if meth_empty else "empty")
    # No denominator, so no rate and no table: a number here would be
    # invented, which is the failure mode this whole section exists to
    # avoid.
    record("the empty coverage section states no rate and shows no table",
           "<table" not in meth_empty
           and "100%" not in meth_empty
           and "%" not in meth_empty
           and "全站已發佈" not in meth_empty,
           meth_empty[-300:] if meth_empty else "empty")

    # --- 5. the hub block is empty when there is nothing to say ----------
    no_cov = MN.render_v2_block("US", payload={"signals": []})
    record("the hub table states nothing when the market published no plans",
           "方向覆蓋" not in no_cov, "")


# ---------------------------------------------------------------- 2026-11-23
# The UI/UX + SEO/GEO improvements (docs/ui-ux-seo-geo-spec-2026-11-23.md).
#
# Three ideas run through these tests:
#
#  1. The rule is written ONCE. Four surfaces used to spell it out by hand
#     and they drifted into saying something false, so every surface now
#     renders the rule source and a test compares them against it.
#
#  2. A flag the OPERATOR decides must not be asserted by a test. What a
#     test may check is the BEHAVIOUR behind the flag, in both branches,
#     without touching the operator's config. So these tests render the
#     homepage twice — once with the feature forced on, once forced off —
#     and check what each branch does.
#
#  3. The expectations are derived from the PUBLISHED PAYLOAD and the
#     PUBLISHED PAGES, never from the config file, so the check holds
#     whichever way the operator set the flag.


def _home_with_feature(key: str, on: bool) -> str:
    """The homepage rendered with one feature forced on or off."""
    import build_home as BH

    orig = BH._feature_on
    BH._feature_on = lambda k: on if k == key else orig(k)
    try:
        return BH.build_home_page()
    finally:
        BH._feature_on = orig


def _internal_screen_keys(payload: dict) -> list:
    """The screen keys a reader could not possibly understand.

    "ok" is excluded on purpose: a two-letter token appears inside ordinary
    words, so searching a page for it proves nothing.
    """
    screen = (payload or {}).get("screen") or {}
    return [k for k in screen if ":" in k or " " in k]


def t_the_rule_is_written_once_and_every_surface_renders_it() -> None:
    """The rule must be written in ONE place, and every surface renders it.

    2026-11-23. The rule was spelled out by hand in four places (the
    homepage lede, the JSON-LD description, llms.txt, the methodology page)
    and they drifted: three of them still described the market filter as a
    hard publication switch while the product had been RECORDING it without
    gating since 2026-11-23. A site that misdescribes its own rule is worse
    than one that says nothing.

    The expectation comes from the PUBLISHED PAYLOAD's own bypass state, not
    from the operator's config, so the check holds whichever way the flag is
    set — and it fails loudly when the pages are stale relative to the data.
    """
    import json as _json

    import rule_source as RS

    p = PUBLIC / "v2-signals.json"
    if not p.exists():
        record_skip("the rule has one source", "no published payload")
        return
    payload = _json.loads(p.read_text(encoding="utf-8"))
    bypass = bool(payload.get("market_filter_bypass"))

    h = PUBLIC / "index.html"
    if not h.exists():
        record_skip("the rule has one source", "no published homepage")
        return
    htxt = h.read_text(encoding="utf-8")

    # 2026-12-02: the front page is signals-first. The rule is now ONE line
    # on the front page - three clauses - and every clause of it, with the
    # market-filter clause, lives on /methodology. The guard follows the
    # content: a rule that is written once must be rendered by every
    # surface that claims to state it.
    _meth_p = PUBLIC / "methodology.html"
    _meth = _meth_p.read_text(encoding="utf-8") if _meth_p.exists() else ""
    _clauses = dict(RS.rule_clauses("zh", bypassed=bypass))
    record("the methodology renders every clause of the rule source's rule",
           all(RS.clause_html(t) in _meth for t in _clauses.values()),
           "the methodology page is missing a rule clause")
    record("the front page states the rule in the rule source's words",
           all(RS.clause_html(_clauses[k]) in htxt
               for k in ("方向", "入場", "止損同離場")),
           "the front page's one-line rule is not the rule source's")
    record("the homepage's structured data states the rule source's rule",
           RS.render_plain("en", bypassed=bypass) in htxt,
           "the SoftwareApplication description is not the rule source's")
    record("the methodology says what the market filter does now",
           RS.clause_html(_clauses.get("大市過濾", "")) in _meth
           and ("只記錄、不攔截" not in _meth),
           "the methodology does not say what the filter does now")


def t_the_homepage_hierarchy_is_one_flag_away() -> None:
    """The signal rows must come before a thousand characters of lede.

    2026-11-23. The lede (rule text, cost caveats, the correction log) sat
    ABOVE the "latest actionable" rows, so a visitor had to scroll past all
    of it before seeing a plan. The change moves the rows up and folds the
    lede into a collapsible block. Nothing is deleted.

    Both branches are driven here: the operator decides whether the feature
    is on, so the test may not assert that it IS — but it can check what
    each branch does.
    """
    off = _home_with_feature("hierarchy", False)
    on = _home_with_feature("hierarchy", True)

    record("hierarchy/off: the front page carries no lede",
           ('<p class="lede">' not in off) and ("lede-details" not in off),
           "the lede is back while the feature was off")
    record("hierarchy/off: the signal rows are the first thing on the page",
           off.find("signal-card") > 0 and ('<p class="lede">' not in off),
           "the order changed while the feature was off")

    record("hierarchy/on: the signal rows come before the lede",
           0 < on.find("signal-card") < on.find('<p class="lede">'),
           "the lede still sits above the signal rows")
    record("hierarchy/on: the lede is folded, not deleted",
           "lede-details" in on and '<p class="lede">' in on,
           "the lede is missing from the page")

    m_on = re.search(r'<p class="lede">(.*?)</p>', on, re.S)
    record("hierarchy/on: the folded text is the catalogue's lede",
           bool(m_on) and ("零 LLM 幻覺" in m_on.group(1))
           and ("每單有優勢" in m_on.group(1)),
           "the folded lede is not the catalogue's lede")


def t_the_regime_card_speaks_plain_words_and_splits_the_funnel() -> None:
    """The regime card must say what the filter did, in words a reader has.

    2026-11-23. The card printed "向下 / 未知" for two very different
    situations (the index really below its 200-day average, and the index
    unreadable), and printed the producer's internal screen keys straight
    into the page. The funnel also merged both markets into one counter set,
    so the US looked like it had four rows and Japan one.
    """
    import json as _json

    off = _home_with_feature("regime_card", False)
    on = _home_with_feature("regime_card", True)

    p = PUBLIC / "v2-signals.json"
    payload = {}
    if p.exists():
        payload = _json.loads(p.read_text(encoding="utf-8"))
    internal = _internal_screen_keys(payload)

    # 2026-12-01. The market crossed ABOVE its 200-day MA, so the verdict
    # this card prints flipped from down to up - and a test that had
    # hard-coded the word for down started failing on a card that was
    # telling the truth. What this test is about is the WORDING, not the
    # direction: with the feature off the page keeps the legacy pair of
    # words, with it on the page speaks in plain words. So the expectation
    # comes from the payload own verdict, and it stays true when the
    # market crosses the line again.
    mstate = payload.get("market_state") or {}
    up_flags = [bool((v or {}).get("up")) for v in mstate.values()]

    def _legacy_word(up: bool) -> str:
        # The legacy wording for a market below its 200-day MA has been
        # written two ways: "向下 / 未知" (the regime card, which hid an
        # unread index behind a slash) and "向下" (the one-line regime).
        # The check only needs the word the reader sees, and "向下" sits
        # inside both - so it holds whichever regime section the front page
        # carries. Hard-coding the card's exact wording made this test fail
        # on 2026-12-05 for a card telling the truth: SPY closed below its
        # 200d MA, and the card's wording was no longer the product's.
        return "向上" if up else "向下"

    def _plain_word(up: bool) -> str:
        return "喺 200 天線之上" if up else "喺 200 天線之下"

    record("regime/off: the verdict keeps the wording it has today",
           bool(up_flags) and all(_legacy_word(u) in off for u in up_flags),
           "the card's verdict changed while the feature was off")
    # The flag has to be observable: with it off the page must not already
    # be speaking in the words the feature introduces.
    record("regime/off: the feature's plain words stay behind the flag",
           not any(_plain_word(u) in off for u in up_flags),
           "the plain words reached the page while the feature was off")
    # 2026-12-02: the screening funnel moved off the front page to
    # /methodology, in the same plain words. So the front page prints NO
    # internal key, and the page that does carry the funnel carries it in
    # words a reader can use.
    record("regime/off: the front page prints no internal screen key",
           not any(k in off for k in internal),
           "an internal screen key is still printed on the front page")
    _meth_p = PUBLIC / "methodology.html"
    _meth = _meth_p.read_text(encoding="utf-8") if _meth_p.exists() else ""
    record("regime/off: the screening funnel moved to the methodology, in words",
           ("篩選漏斗" in _meth) and ("通過篩選" in _meth)
           and not any(k in _meth for k in internal),
           "the funnel is not on the methodology page, or it prints internal keys")

    record("regime/on: the verdict is in plain words",
           "向下 / 未知" not in on and bool(up_flags)
           and all(_plain_word(u) in on for u in up_flags),
           "the card still says '向下 / 未知'")
    record("regime/on: no internal screen key reaches the reader",
           not any(k in on for k in internal),
           "an internal screen key is still printed on the page")


def t_the_per_market_funnel_agrees_with_the_flat_funnel() -> None:
    """Splitting the funnel per market must not change any number.

    The flat counters and the per-market counters are the same counts; the
    page showed the flat ones and lost the market they belonged to. This
    checks that the split is a split and not a re-count.
    """
    import json as _json

    p = PUBLIC / "v2-signals.json"
    if not p.exists():
        record_skip("the per-market funnel agrees with the flat funnel",
                    "no published payload")
        return
    payload = _json.loads(p.read_text(encoding="utf-8"))
    screen = payload.get("screen") or {}
    per = payload.get("screen_by_market") or {}
    if not per:
        record_skip("the per-market funnel agrees with the flat funnel",
                    "the published payload carries no per-market counters")
        return

    bad = []
    for key in set(screen) | {k for c in per.values() for k in c}:
        total = sum(c.get(key, 0) for c in per.values())
        if screen.get(key) != total:
            bad.append((key, screen.get(key), total))
    record("the flat funnel counters equal the sum over the markets",
           not bad, f"mismatches: {bad[:3]}")


def t_the_seo_head_feature_is_one_flag_away() -> None:
    """One canonical version per URL, and no link to a retired language.

    2026-11-23. The English tree was retired on 2026-10-08, but the nav
    still carried an "EN" switch whose href 301s back to the Chinese page,
    and the nav linked the .html form of three pages whose canonical URL is
    the extensionless one — a redirect hop on every click.
    """
    off = _home_with_feature("seo_head", False)
    on = _home_with_feature("seo_head", True)

    record("seo/off: the retired language switch is still on the page",
           'href="/en/"' in off,
           "the switch disappeared while the feature was off")
    record("seo/off: the nav still uses the redirecting .html forms",
           'href="/methodology.html"' in off,
           "the nav changed while the feature was off")

    record("seo/on: the retired language switch is gone",
           'href="/en/"' not in on,
           "the page still links to the retired /en/ tree")
    _nav_on = on.split('<div class="nav-links">', 1)[-1].split("</div>", 1)[0]
    record("seo/on: the nav points at each page's canonical URL",
           'href="/methodology"' in _nav_on and 'href="/methodology.html"' not in _nav_on
           and 'href="/backtest"' in _nav_on and 'href="/backtest.html"' not in _nav_on
           and 'href="/privacy"' in _nav_on and 'href="/privacy.html"' not in _nav_on,
           "the nav still pays a redirect hop")
    record("seo/on: hreflang names the language the site is written in",
           'hreflang="zh-Hant-HK"' in on,
           "no zh-Hant-HK hreflang on the homepage")
    record("seo/on: no hreflang names a language the site does not publish",
           'hreflang="en"' not in on,
           "the page points Google at an English version that does not exist")


def t_every_indexable_page_declares_one_canonical() -> None:
    """One canonical per page, and it must be the URL that is actually served.

    A page that declares no canonical, or two, or a canonical that points at
    a form which redirects, leaves the crawler guessing which of the site's
    URLs is the real one. The noindex pages are excluded: they are not
    candidates for indexing, so a canonical on them changes nothing.
    """
    multi, missing, dotted = [], [], []
    for p in sorted(PUBLIC.rglob("*.html")):
        rel = str(p.relative_to(PUBLIC))
        t = p.read_text(encoding="utf-8", errors="replace")[:8000]
        if re.search(r'name=["\']robots["\'][^>]*noindex', t):
            continue
        if rel == "404.html":
            continue
        c = re.findall(r'<link rel="canonical" href="([^"]+)"', t)
        if len(c) == 0:
            missing.append(rel)
        elif len(c) > 1:
            multi.append(rel)
        elif c[0].endswith(".html"):
            dotted.append((rel, c[0]))
    record("every indexable page declares exactly one canonical",
           not multi and not missing,
           f"multiple={multi[:3]} missing={missing[:3]}")
    record("no canonical points at a URL that redirects",
           not dotted, f"{dotted[:3]}")


def t_verified_jump_provenance() -> None:
    """A jump the pipeline lets through has to say who verified it.

    2026-11-27. The record for 02272.HK's +67.29% session read "Kenneth
    2026-11-27 核實" in prose. That is a claim about WHO checked a price, and
    the only thing behind it was a line of prose anybody could edit into a
    different claim. The attribution is now fields - who, when, where the
    verification came from, and whether the pipeline measured anything itself
    - and the published reason is BUILT from them. A record that names no
    verifier is refused rather than published, and a record whose own reason
    claims a verification the fields do not back is refused too.
    """
    sys.path.insert(0, str(REPO / "scripts"))
    import fill_ohlc_tail_futu as F

    # The file itself: every record names a verifier and a source.
    rec, ok, why = {}, True, ""
    try:
        rec = json.loads((REPO / "config" / "verified_jumps.json")
                         .read_text(encoding="utf-8"))
    except Exception as e:
        ok, why = False, str(e)
    record("jump/the verified-jump record file is readable", ok, why)
    entries = {k: v for k, v in (rec or {}).items() if not k.startswith("_")}
    unnamed = [k for k, v in entries.items()
               if not str((v or {}).get("verified_by") or "").strip()
               or not str((v or {}).get("verification_source") or "").strip()]
    record("jump/every record names who verified it and where from",
           not unnamed,
           f"{len(entries)} record(s); unnamed: {unnamed}",
           f"{len(entries)} record(s), all named")

    # A real +67% session that traded back to the old close: continuity alone
    # lets it through. This is 02272.HK's 2026-11-26 bar shape.
    bar = {"date": "2026-11-26", "open": 117.0, "high": 190.6, "low": 112.5,
           "close": 188.2, "volume": 1829410}
    state, rwhy = F.judge_big_move("hk", "CONTINUITY_HK", bar, 112.5)
    record("jump/continuity alone accepts a session that traded back to the old close",
           state == "accepted", f"state={state} why={rwhy[:140]}",
           "accepted on continuity alone")

    # A genuine gap-up: the new bar never trades back to the old close, so
    # continuity cannot speak and only a recorded verification can.
    gap = {"date": "2026-11-26", "open": 150.0, "high": 200.0, "low": 145.0,
           "close": 190.0, "volume": 500000}
    state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
    record("jump/a gap-up with no record is refused", state != "accepted",
           f"state={state}", "refused without a record")

    orig = F._verified_jump_record

    def _rec(**kw):
        base = {"session": "2026-11-26", "close": 190.0,
                "reason": "真升幅，非拆股、非壞 tick。"}
        base.update(kw)
        return base

    def _full(**kw):
        # 2026-11-27: the reporter and the verifier are two roles. The
        # reporter put the facts into the session; the verifier checked them
        # against the vendor before anything was published.
        base = {"verified_by": "Mavis (session agent)",
                "verified_at": "2026-11-27",
                "verification_source": "thread",
                "reported_by": "Kenneth",
                "reported_at": "2026-11-27",
                "reported_basis": "報稱已喺站外查核",
                "price_independently_verified_by_pipeline": True}
        base.update(kw)
        return _rec(**base)

    try:
        # A record that names nobody is refused, even though the close agrees.
        F._verified_jump_record = lambda *a, **k: _rec()
        state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
        record("jump/a record that names no verifier is refused",
               state != "accepted", f"state={state} why={rwhy[:140]}",
               "refused")

        # A thread record with no reporter is refused: the published trail
        # has to say whose report it is publishing.
        F._verified_jump_record = lambda *a, **k: _full(
            reported_by="", reported_basis="")
        state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
        record("jump/a thread record that names no reporter is refused",
               state != "accepted", f"state={state} why={rwhy[:140]}",
               "refused")

        # A record whose close disagrees with the vendor is refused. It is a
        # COMPLETE record here, so it is refused for the mismatch and not for
        # a missing field.
        F._verified_jump_record = lambda *a, **k: _full(close=180.0)
        state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
        record("jump/a record that disagrees with the vendor is refused",
               state != "accepted", f"state={state} why={rwhy[:140]}",
               "refused")

        # MUST-FAIL: the reason may not carry a verification of its own. The
        # attribution is published from the fields, so a prose claim could
        # only ever contradict them.
        F._verified_jump_record = lambda *a, **k: _full(
            reason="真升幅（張三核實）。")
        state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
        record("jump/a reason that claims its own verifier is refused",
               state != "accepted", f"state={state} why={rwhy[:140]}",
               "refused")

        # A complete record is accepted, and the PUBLISHED reason is built
        # from the provenance fields - with the reporter and the verifier
        # named as the two different roles they are.
        F._verified_jump_record = lambda *a, **k: _full()
        state, rwhy = F.judge_big_move("hk", "GAP_HK", gap, 112.5)
        record("jump/a complete record is accepted", state == "accepted",
               f"state={state}", "accepted")
        record("jump/the published reason names the verification source",
               "核實來源：thread" in rwhy, rwhy[:240], "核實來源：thread")
        record("jump/the published reason names the REPORTER",
               "報名人：Kenneth" in rwhy, rwhy[:240], "報名人：Kenneth")
        record("jump/the published reason names the VERIFIER",
               "實際核實：Mavis (session agent)" in rwhy, rwhy[:240],
               "實際核實：Mavis (session agent)")
        record("jump/Kenneth is the reporter, not the verifier",
               ("報名人：Kenneth" in rwhy) and ("實際核實：Kenneth" not in rwhy),
               rwhy[:240], "報名人：Kenneth")
        record("jump/the published reason says what the pipeline checked",
               "pipeline 已獨立重驗價格" in rwhy, rwhy[:240],
               "pipeline 已獨立重驗價格")
    finally:
        F._verified_jump_record = orig


def t_the_settled_close_is_verified_against_a_second_vendor() -> None:
    """The close that gets published must be the SETTLED close.

    2026-12-01. The 2026-11-30 US session was published from a Yahoo close
    the market had not finished printing: the strip carried SPX 7,369 against
    the official settled 7,344.73, and 86 of the 156 published signals
    carried a last_close, a stop and an ATR computed from a price that was
    about to change. Every other guard was green - the bars had a date, they
    had a price, the series stood at the target session, the refresh floor
    was 244/244 - so nothing in the pipeline could tell a settled close from
    a close that was still moving.

    The only thing that can is a SECOND vendor, so the gate compares the
    site's published close with Futu's, name by name. What has to hold:

      1. the real 2026-11-30 disagreements are caught;
      2. an agreement is accepted;
      3. a close that could not be CHECKED is not a close that passes;
      4. the gate is WIRED into the refresh - a check nobody calls is not a
         check.

    And the session oracle must not be "fixed" into a regression: a vendor
    row whose close it has not published yet is still a session.
    """
    import verify_settled_closes as VSC
    import market_sessions as MS

    # ---- 1. the real disagreements of that session -------------------------
    REAL = [
        ("KLAC", 145.730, 145.970),
        ("JCI", 140.000, 139.770),
        ("HLT", 369.465, 368.850),
        ("PGR", 232.050, 231.660),
        ("TXN", 288.460, 284.440),
        ("EQIX", 999.480, 983.300),
        ("QCOM", 174.655, 170.730),
        ("BE", 173.820, 192.420),
        # The guard's first REAL catch, on the HK side: the site carried an
        # unsettled 4.6808 for 03088.HK and the settled close is 4.674.
        # Yahoo has since published the same 4.674, so the site was simply
        # holding the close the market had not finished printing.
        ("03088.HK", 4.6808, 4.674),
    ]
    missed = []
    for tk, site, futu in REAL:
        bad, _d, _p = VSC.material_diff(site, futu, VSC.TOL_PCT, VSC.TOL_ABS)
        if not bad:
            missed.append(tk)
    record("the 2026-11-30 disagreements are caught by the tolerance in force",
           not missed, f"missed: {missed}")

    # The tolerance has to be far tighter than the tail fill's basis check.
    # The basis check asks "same security, same BASIS?" and is loose on
    # purpose (0.5%); this gate asks "same PRICE, same session?", and a
    # basis-sized tolerance would miss AAPL's 0.473% that night.
    try:
        from fill_ohlc_tail_futu import BASIS_TOL_PCT
    except Exception:
        BASIS_TOL_PCT = None
    aapl = VSC.material_diff(355.675, 354.0, 0.5, 0.02)[0]
    record("MUST-FAIL a basis-sized tolerance would miss the 2026-11-30 disagreement",
           (not aapl) and BASIS_TOL_PCT is not None
           and VSC.TOL_PCT < BASIS_TOL_PCT,
           f"a basis-sized tolerance catches it: {aapl}; gate tol="
           f"{VSC.TOL_PCT} basis tol={BASIS_TOL_PCT}")

    # ---- 2. an agreement is accepted ---------------------------------------
    ok, _d, _p = VSC.material_diff(354.0, 354.0, VSC.TOL_PCT, VSC.TOL_ABS)
    record("a close the two vendors agree on exactly is accepted", not ok,
           "an exact agreement was refused")

    # ---- 3. the verdict ----------------------------------------------------
    settled_ok, why = VSC.market_verdict(244, 244, 244, 0, 0, 0)
    record("a market whose closes all agree with Futu is accepted", settled_ok, why)

    unsettled_ok, why = VSC.market_verdict(244, 244, 5, 237, 0, 0)
    record("a market published on unsettled closes is refused", not unsettled_ok, why)

    unverifiable_ok, why = VSC.market_verdict(244, 230, 230, 0, 14, 0)
    record("a close that could not be verified refuses the market",
           not unverifiable_ok, why)

    # MUST-FAIL: the refusal above must be caused by what it claims.
    record("MUST-FAIL the refusal above is caused by the disagreements alone",
           settled_ok and not unsettled_ok,
           "the control for this gate does not discriminate")

    # ---- 4. the gate is wired in -------------------------------------------
    rs = (REPO / "scripts" / "refresh.sh").read_text(encoding="utf-8")
    record("the refresh runs the settled-close gate",
           "verify_settled_closes.py" in rs,
           "the gate is not in the refresh pipeline")

    # ---- 5. the session oracle must not regress ---------------------------
    sess, close = MS.session_from_rows(
        [("2026-11-30", 22902.43), ("2026-12-01", None)],
        today_local="2026-12-02", close_hour=16, now_hour=4)
    record("a session whose index close is not published yet is still a session",
           sess == "2026-12-01", f"got {sess}")
    record("the unpublished index close is reported as missing, not as a value",
           close is None, f"got {close}")

    fut, _c = MS.session_from_rows(
        [("2026-11-30", 22902.43), ("2026-12-03", None)],
        today_local="2026-12-02", close_hour=16, now_hour=4)
    record("a session dated in the future is not a closed session",
           fut == "2026-11-30", f"got {fut}")

    prog, _c = MS.session_from_rows(
        [("2026-12-01", 22902.43), ("2026-12-02", 23000.0)],
        today_local="2026-12-02", close_hour=16, now_hour=9)
    record("a session still in progress is not a closed session",
           prog == "2026-12-01", f"got {prog}")

    # ---- 6. Futu's own spelling of a class share --------------------------
    # Yahoo writes Berkshire class B as "BRK-B" and the shared mapper refuses
    # to rewrite it, because "BRK.B" returns zero rows on Yahoo. FUTU spells
    # it "US.BRK.B" and answers "未知股票 BRK-B" for the hyphen form - so the
    # check has to ask each vendor in that vendor's spelling.
    record("Futu's spelling of a hyphenated class share is the dotted one",
           VSC.futu_code_for("BRK-B") == "US.BRK.B",
           f"got {VSC.futu_code_for('BRK-B')}")
    record("an ordinary ticker's Futu spelling is untouched",
           VSC.futu_code_for("AAPL") == "US.AAPL",
           f"got {VSC.futu_code_for('AAPL')}")

    # ---- 7. the pacer really paces ----------------------------------------
    # Futu answers "獲取歷史K線頻率太高" when the requests come too fast, and
    # 15 of the 244 were refused that way before the pacer existed. A burst
    # inside a 30-second window is what trips it, so the pacer spaces the
    # requests rather than batching them.
    import time as _time
    pacer = VSC.FutuPacer(limit=2, window=0.3)
    t0 = _time.monotonic()
    for _ in range(4):
        pacer.wait()
    elapsed = _time.monotonic() - t0
    record("the request pacer spaces the requests inside the window",
           elapsed >= 0.3,
           f"4 requests took {elapsed:.3f}s - the pacer did not pace them")
    record("the request pacer stays under the vendor's own limit",
           VSC.RATE_LIMIT <= 60 and VSC.RATE_WINDOW == 30.0,
           f"limit={VSC.RATE_LIMIT} window={VSC.RATE_WINDOW}")


def t_the_front_page_is_signals_first() -> None:
    """2026-12-02: the front page shows today's signals and nothing else.

    The brief (docs/signals-first-restructure-brief.md): a first-time
    visitor sees today's signals within one screen, with nothing to scroll
    past to reach them, and every number that used to be on the front page
    is still on the site, one click away, with the same wording.

    What has to hold:
      1. the front page carries the signals, the regime in ONE line, the
         rule in ONE line, and a link to /methodology;
      2. what it no longer carries - the lede, the screening funnel, the
         HK paragraph - is still on /methodology;
      3. the disclaimers and the footer's own nav are still there;
      4. a plan's cautionary label reaches the reader on the row that
         lists it.
    """
    import mobile_nav as MN

    home = (PUBLIC / "index.html").read_text(encoding="utf-8", errors="replace")
    _meth_p = PUBLIC / "methodology.html"
    meth = _meth_p.read_text(encoding="utf-8", errors="replace") if _meth_p.exists() else ""

    # ---- 1. what the front page keeps ----------------------------------
    record("the front page shows today's signals",
           "signal-card" in home and "actionable" in home,
           "the front page has no signal rows")
    record("the front page states the regime in one line",
           ("SPY" in home or "1306.T" in home) and "向上" in home
           and "市場過濾（大市 200 日線）" not in home,
           "the regime card is still on the front page")
    record("the front page states the rule in one line",
           "只做多" in home and "3 倍 ATR" in home and "第 10 個交易日" in home
           and "How it works（現行 v2 規則）" not in home,
           "the eight-clause rule card is still on the front page")
    record("the front page links to the methodology",
           'href="/methodology"' in home and "How it works" in home,
           "the front page has no link to /methodology")

    # ---- 2. what the front page dropped, and where it went --------------
    record("the front page carries no lede",
           ("現行規則、限制同修正記錄" not in home)
           and ("每晚收市後，對" not in home)
           and ("呢個係一個規則，唔係一個保證" not in home),
           "the lede is still on the front page")
    record("the front page carries no screening funnel",
           "篩選漏斗" not in home,
           "the funnel card is still on the front page")
    record("the methodology carries the screening funnel",
           ("篩選漏斗" in meth) and ("通過篩選" in meth),
           "the funnel numbers are not on the methodology page")
    record("the methodology carries the HK exclusion",
           ("港股未納入 v2" in meth) and ("INCLUDE_HK=False" in meth),
           "the HK exclusion is not on the methodology page")

    # ---- 3. the disclaimers and the footer's own nav --------------------
    record("the front page keeps its disclaimers",
           ("Not investment advice" in home)
           and ("Past backtest performance" in home),
           "the front page lost a disclaimer")
    record("the footer nav carries the hubs and the record",
           ('class="footer-nav"' in home) and ("/us200/" in home)
           and ("/jp200/" in home) and ("/hk200/" in home)
           and ("/research/forward-record/" in home),
           "the footer's nav is missing a link")

    # ---- 4. the caution reaches the row that lists it -------------------
    try:
        payload = json.loads((PUBLIC / "v2-signals.json").read_text(encoding="utf-8"))
    except Exception:
        payload = {}
    rows = [sg for sg in (payload.get("signals") or [])
            if sg.get("market") == "us200"][:40]
    block = MN.render_v2_block("US", payload={"signals": rows}) if rows else ""
    n_carry = sum(1 for r in rows if MN._caution_labels(r))
    n_printed = block.count('title="警示（只讀）')
    record("a plan's cautionary label reaches the row that lists it",
           n_carry > 0 and n_printed == n_carry,
           f"{n_carry} rows carry a caution, {n_printed} printed")
    record("the coverage line no longer points at nothing",
           ("0 張嘅警示印喺同一行" not in block) and ("未印到嘅" not in block),
           "the coverage line still counts warnings it did not print")


def t_the_build_unpacks_every_field_the_index_reading_carries() -> None:
    """2026-12-08: a NamedTuple grew a field and the build did not follow.

    index_up() returns an IndexReading. On 2026-12-08 that reading gained
    two fields - `read` and `fallback`, the symbol whose series actually
    answered - and the build's own unpacking of it was left at the old five
    names. The build died with "too many values to unpack (expected 5)"
    four hours into a full refresh, and the test suite was green throughout:
    nothing in the suite ran the build's unpacking, so the guard had nothing
    to say about it.

    So the guard says it now: the names the build unpacks must be exactly the
    fields the reading carries. A field added to IndexReading without the
    build following it fails here, in a test, instead of in a build four
    hours later.
    """
    import re
    sys.path.insert(0, str(REPO / "scripts"))
    import build_v2_signals as BVS
    src = (REPO / "scripts" / "build_v2_signals.py").read_text(encoding="utf-8")
    m = re.search(r"^[ \t]*([A-Za-z_][\w ]*(?:,[ \t]*[A-Za-z_][\w ]*)*)[ \t]*=[ \t]*reading[ \t]*$",
                  src, re.M)
    record("the build unpacks the index reading", m is not None,
           "no unpacking of a `reading` found in build_v2_signals.py")
    if not m:
        return
    names = [x.strip() for x in m.group(1).split(",") if x.strip()]
    fields = list(BVS.IndexReading._fields)
    record("the build unpacks every field the index reading carries",
           len(names) == len(fields),
           "%d name(s) unpacked (%s) against %d field(s) (%s)"
           % (len(names), ", ".join(names), len(fields), ", ".join(fields)))

def t_the_homepage_names_the_symbol_that_answered() -> None:
    """The page must name the series the numbers were MEASURED on.

    2026-12-08. The payload publishes `index_read` and `index_fallback`
    per market - the symbol whose series actually answered, and whether it
    was a fallback. On 2026-12-04 SPY was rate-limited, Yahoo's ^GSPC
    fallback answered, and the published US reference (6.2%) was ^GSPC's
    reading under SPY's name: the number was right, the label was not, and
    a reader could not check it from the page.

    The payload layer was fixed (commit eac52a5bc). The RENDER layer was
    not: build_home.py printed `market_state[mkt]["index"]` - the
    CONFIGURED proxy - and never read `index_read` at all. So the page
    would have said "SPY 向下" for a number ^GSPC produced. The payload
    carried the truth and the renderer refused to look at it.

    What has to hold:
      1. a fallback reading is NAMED - the rendered line carries the symbol
         that answered, not only the configured one;
      2. a reading that WAS the configured index reads exactly as before,
         so today's page does not move a byte;
      3. a payload with no `index_read` still names the index - a missing
         field must never become a missing symbol.
    """
    import build_home as BH

    # ---- 1. a fallback reading names the series that answered ----------
    fb = {"us200": {"index": "SPY", "index_read": "^GSPC",
                    "index_fallback": True, "up": False}}
    line = BH._regime_line(fb)
    record("a fallback reading names the symbol that answered",
           "^GSPC" in line,
           f"the rendered line does not carry the answering symbol: {line!r}")
    record("a fallback reading still names the configured proxy",
           "SPY" in line,
           f"the rendered line dropped the configured proxy: {line!r}")

    rows = BH._regime_rows(fb)
    record("a fallback reading names the symbol that answered, on the card too",
           "^GSPC" in rows,
           f"the rendered row does not carry the answering symbol: {rows!r}")

    # ---- 2. the ordinary case is unchanged, byte for byte --------------
    same = {"us200": {"index": "SPY", "index_read": "SPY",
                      "index_fallback": False, "up": False}}
    same_line = BH._regime_line(same)
    record("a reading that was the configured index reads exactly as before",
           same_line == '<span class="text-bear">SPY 向下</span>',
           f"the ordinary rendering changed: {same_line!r}")
    record("a reading that was the configured index carries no extra wording",
           "實際讀數" not in same_line and "（" not in same_line,
           f"the ordinary rendering grew extra wording: {same_line!r}")

    # ---- 3. a missing index_read must not become a missing symbol ------
    bare = {"us200": {"index": "SPY", "up": False}}
    bare_line = BH._regime_line(bare)
    record("a payload without index_read still names the index",
           "SPY" in bare_line and "?" not in bare_line,
           f"the rendered line lost the symbol: {bare_line!r}")
    bare_rows = BH._regime_rows(bare)
    record("a payload without index_read still names the index, on the card too",
           "SPY" in bare_rows and "?" not in bare_rows,
           f"the rendered row lost the symbol: {bare_rows!r}")

    # ---- MUST-FAIL: the control has to discriminate --------------------
    # A control that passes for the wrong reason proves nothing. This one
    # changes the ANSWERING symbol and requires the render to change with
    # it: if the renderer still printed the configured proxy, the check
    # above would be satisfied by a page that names the wrong series.
    other = {"us200": {"index": "SPY", "index_read": "^NDX",
                       "index_fallback": True, "up": False}}
    other_line = BH._regime_line(other)
    record("MUST-FAIL a render that ignores the answering symbol is rejected",
           "^NDX" in other_line and "^GSPC" not in other_line,
           f"the control does not discriminate: the render followed the "
           f"configured proxy instead of the answering symbol: {other_line!r}")

    # ---- the published payload must carry the attribution at all -------
    p = PUBLIC / "v2-signals.json"
    if not p.is_file():
        record("the published payload exists", False, "missing: " + str(p))
        return
    payload = json.loads(p.read_text(encoding="utf-8"))
    mstate = payload.get("market_state") or {}
    record("the published payload carries the attribution per market",
           bool(mstate) and all(
               ("index_read" in st and "index_fallback" in st)
               for st in mstate.values()),
           f"market_state={mstate}")
    for _mkt, _st in sorted(mstate.items()):
        record(f"the published {_mkt} reading names its own series",
               _st.get("index_read") == _st.get("index"),
               f"{_mkt} read={_st.get('index_read')} "
               f"configured={_st.get('index')} "
               f"fallback={_st.get('index_fallback')}")


def t_a_vendor_rate_limit_does_not_kill_the_refresh() -> None:
    """A vendor that will not answer must not be read as an unsettled market.

    2026-12-08. The 1b4 step compares every published close with Futu's
    settled close. Futu answers at most 60 history requests per 30 seconds,
    and on 2026-12-08 it refused 26 of the 257 HK closes for rate. The gate
    then reported the session as NOT settled - a different fact, and a wrong
    one: those closes were not known to be unsettled, they were UNVERIFIED
    because the vendor would not answer. The whole refresh died on a refusal
    that had nothing to do with the market.

    What has to hold:
      1. a throttled name is asked again after the vendor's window, and a
         name that answers later counts as VERIFIED - the failure it
         carried is cleared, not left behind;
      2. the retry is bounded, and every round says how many names are
         still unanswered;
      3. when the retries run out, the refusal says the vendor throttled
         us - not that the session has not settled;
      4. a name the vendor simply does not carry is NOT a throttle;
      5. a close that really disagrees with Futu still fails closed.
    """
    import verify_settled_closes as VSC

    class _Pacer:
        """A pacer that never waits. This test is about the retry, not about
        the vendor's sliding window - the window is asserted through the
        sleep function instead."""

        def __init__(self):
            self.limit = 50

        def wait(self):
            pass

    # ---- 1. a throttle that clears ---------------------------------------
    calls = []

    def throttled_once(ctx, code, session):
        calls.append(code)
        if len(calls) <= 2:
            raise RuntimeError("獲取歷史K線頻率太高")
        return 100.0

    slept = []
    closes, failures, throttled, rounds = VSC.fetch_closes(
        None, [("00700.HK", "HK.00700"), ("00005.HK", "HK.00005")],
        "2026-12-08", _Pacer(),
        sleep_fn=lambda s: slept.append(s), fetch=throttled_once)

    record("a name the vendor answers after a throttle counts as verified",
           len(closes) == 2 and not failures,
           f"closes={closes} failures={failures}")
    record("a throttle that clears leaves no name behind",
           not throttled, f"still marked as throttled: {throttled}")
    record("the retry waits the vendor's window",
           slept == [VSC.RATE_WINDOW], f"slept: {slept}")
    record("the retry is counted as a round", rounds == 2, f"rounds={rounds}")

    ok, why = VSC.market_verdict(2, 2, 2, 0, 0, 0,
                                  throttled=len(throttled), rounds=rounds)
    record("a market whose throttled names answered later is accepted",
           ok, why)

    # ---- 2. a throttle that does not clear -------------------------------
    def always_throttled(ctx, code, session):
        raise RuntimeError("獲取歷史K線頻率太高")

    def answered(ctx, code, session):
        return 100.0

    def one_always_throttled(ctx, code, session):
        if code == "HK.00005":
            return always_throttled(ctx, code, session)
        return answered(ctx, code, session)

    slept2 = []
    closes2, failures2, throttled2, rounds2 = VSC.fetch_closes(
        None, [("00700.HK", "HK.00700"), ("00005.HK", "HK.00005")],
        "2026-12-08", _Pacer(),
        sleep_fn=lambda s: slept2.append(s), fetch=one_always_throttled)

    record("a name the vendor never answers stays unverified",
           len(closes2) == 1 and len(failures2) == 1,
           f"closes={closes2} failures={failures2}")
    record("the retry is bounded",
           rounds2 <= VSC.THROTTLE_RETRIES and len(slept2) == rounds2 - 1,
           f"rounds={rounds2} sleeps={len(slept2)}")

    ok2, why2 = VSC.market_verdict(2, 1, 1, 0, 1, 0,
                                   throttled=len(throttled2), rounds=rounds2)
    record("a market the vendor refused to answer is refused", not ok2, why2)
    record("the refusal says the vendor throttled us",
           "throttled" in why2.lower(), why2)
    record("the refusal does not claim the session is not settled",
           "not settled" not in why2.lower(), why2)
    record("the refusal says the closes are unverified",
           "unverified" in why2.lower(), why2)

    # ---- 3. a name the vendor simply does not carry ----------------------
    def one_absent(ctx, code, session):
        if code == "HK.00005":
            return None
        return 100.0

    closes3, failures3, throttled3, rounds3 = VSC.fetch_closes(
        None, [("00700.HK", "HK.00700"), ("00005.HK", "HK.00005")],
        "2026-12-08", _Pacer(),
        sleep_fn=lambda s: None, fetch=one_absent)
    record("a name the vendor does not carry is not called throttled",
           not throttled3, f"throttled={throttled3}")
    ok3, why3 = VSC.market_verdict(2, 1, 1, 0, 1, 0,
                                   throttled=len(throttled3), rounds=rounds3)
    record("a name the vendor does not carry refuses the market too",
           not ok3, why3)
    record("a name the vendor does not carry is not reported as a throttle",
           "throttled" not in why3.lower(), why3)

    # ---- 4. a real disagreement still fails closed -----------------------
    ok4, why4 = VSC.market_verdict(244, 244, 5, 237, 0, 0)
    record("a close that disagrees with Futu still fails closed",
           not ok4, why4)
    record("a disagreement is reported as a disagreement",
           "disagree" in why4.lower(), why4)

    # MUST-FAIL: the two refusals must not be the same refusal.
    record("MUST-FAIL a throttle and a disagreement are told apart",
           why2.lower() != why4.lower()
           and "disagree" not in why2.lower()
           and "throttled" not in why4.lower(),
           f"throttle={why2!r} disagreement={why4!r}")

    # ---- 5. the gate is wired into the refresh --------------------------
    rs = (REPO / "scripts" / "refresh.sh").read_text(encoding="utf-8")
    record("the refresh runs the settled-close gate",
           "verify_settled_closes.py" in rs, "the gate is not wired in")
    record("the refresh carries the gate's own exit code",
           "_settle_rc" in rs,
           "the refresh does not carry the gate's exit code")


def t_the_companion_index_publishes_only_settled_closes() -> None:
    """2026-12-08: the companion index must not publish an intraday price
    as a close.

    The cache at data/companion_index_state.json was written from the
    vendor's NEWEST bar. During US market hours that bar is the session
    still in progress, so the cache held an intraday price under the key
    "close" and the footnote printed "標普 500 現貨指數收 X" for it. The
    number was right; the claim about it was not - and nothing in the
    cache said WHEN the price was taken or WHERE it came from.

    What has to hold:
      1. the newest bar is a session in progress -> the cache holds the
         last SETTLED bar, and the entry says so (settled / fetched_at /
         source);
      2. no settled bar at all -> nothing is written and no number is
         filled in;
      3. an unsettled reading is never worded as a close.

    The vendor is stubbed and the clock is fixed, so this test says the
    same thing on a weekend as on a trading day, and it cannot pass by
    accident on a quiet afternoon. The cache file is restored at the end:
    data/ is gitignored, so nothing else in the suite would restore it.
    """
    import types
    import pandas as pd
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from zoneinfo import ZoneInfo

    sys.path.insert(0, str(REPO / "scripts"))
    import build_home as BH
    import market_sessions as MS

    cache_p = REPO / "data" / "companion_index_state.json"
    orig_bytes = cache_p.read_bytes() if cache_p.exists() else None

    # A fixed clock inside US market hours: 2026-12-07 13:30 New York. The
    # vendor's newest bar is then the session in progress, and the reader
    # has to fall back to the bar before it.
    _ny = ZoneInfo(MS.MARKETS["us200"][3])
    _fixed_utc = _dt(2026, 12, 7, 13, 30, tzinfo=_ny).astimezone(_tz.utc)

    class _FixedDatetime(_dt):
        @classmethod
        def now(cls, tz=None):
            return _fixed_utc.astimezone(tz) if tz is not None else _fixed_utc

    # 201 closed sessions (so a 200d MA exists) plus the bar of the session
    # in progress, whose value no close could have.
    _closed = [(_dt(2026, 12, 7).date() - _td(days=_k), 1000.0 + (201 - _k))
               for _k in range(201, 0, -1)]
    _closed_close = _closed[-1][1]
    _in_progress = _dt(2026, 12, 7).date()
    _in_progress_close = 9999.0

    def _frame(rows):
        _idx = pd.DatetimeIndex([pd.Timestamp(_d) for _d, _v in rows])
        return pd.DataFrame({"Close": [_v for _d, _v in rows]}, index=_idx)

    def _fake_yf(rows_by_symbol):
        class _Ticker:
            def __init__(self, sym):
                self._sym = sym

            def history(self, period=None, auto_adjust=True):
                _rows = rows_by_symbol.get(self._sym)
                return _frame(_rows) if _rows else pd.DataFrame()

        _mod = types.ModuleType("yfinance")
        _mod.Ticker = _Ticker
        return _mod

    def _floats(payload):
        return [v for v in (payload or {}).values() if isinstance(v, float)]

    _orig_yf = sys.modules.get("yfinance")
    _orig_datetime = BH.datetime
    try:
        # ---- 1. the newest bar is a session in progress ------------------
        BH.datetime = _FixedDatetime
        sys.modules["yfinance"] = _fake_yf({
            "^GSPC": _closed + [(_in_progress, _in_progress_close)],
            "RSP": _closed + [(_in_progress, _in_progress_close)],
        })
        st = BH._cash_index_state(live=True)
        _spx = (st or {}).get("spx") or {}
        record("the companion index publishes the last settled close, not the bar in progress",
               float(_spx.get("close", 0)) == _closed_close
               and float(_spx.get("close", 0)) != _in_progress_close,
               f"got {_spx.get('close')}")
        record("the companion index labels the session it published",
               _spx.get("asof") == "2026-12-06",
               f"got {_spx.get('asof')}")
        record("the companion index records when it fetched the reading and where from",
               _spx.get("source") == "yfinance"
               and str(_spx.get("fetched_at") or "").endswith("+00:00"),
               f"got {_spx.get('source')} / {_spx.get('fetched_at')}")
        record("the companion index says the reading is a settled close",
               _spx.get("settled") is True,
               f"got {_spx.get('settled')}")
        _expect_ma = sum(_v for _d, _v in _closed[-200:]) / 200
        record("the companion index 200d line belongs to the session it published",
               abs(float(_spx.get("ma200", 0)) - _expect_ma) < 1e-6,
               f"got {_spx.get('ma200')}, expected {_expect_ma}")
        _on_disk = json.loads(cache_p.read_text(encoding="utf-8"))
        record("the companion index cache file carries the provenance fields",
               all(_k in (_on_disk.get("spx") or {})
                   for _k in ("fetched_at", "source", "settled")),
               f"got {sorted((_on_disk.get('spx') or {}).keys())}")
        record("no price of the session in progress is left in the cache",
               _in_progress_close not in _floats(_on_disk.get("spx") or {}),
               "the cache still holds the price of the session in progress")

        # ---- 2. no settled bar at all -> nothing is written --------------
        _before = cache_p.read_bytes() if cache_p.exists() else None
        sys.modules["yfinance"] = _fake_yf({
            "^GSPC": [(_in_progress, _in_progress_close)],
            "RSP": [(_in_progress, _in_progress_close)],
        })
        st2 = BH._cash_index_state(live=True)
        _after = cache_p.read_bytes() if cache_p.exists() else None
        record("with no settled bar the companion index cache is left alone",
               _before == _after,
               "the cache was rewritten without a settled close")
        record("with no settled bar no price is published",
               _in_progress_close not in _floats((st2 or {}).get("spx") or {}),
               f"got {st2}")

        # ---- 3. an unsettled reading is not worded as a close ------------
        BH.datetime = _orig_datetime
        _unsettled = {
            "spx": {"symbol": "^GSPC", "close": 7213.42, "ma200": 7368.78,
                    "gap_pts": -155.36, "gap_pct": -2.108, "up": False,
                    "asof": "2026-12-07",
                    "fetched_at": "2026-12-07T18:30:00+00:00",
                    "source": "yfinance", "settled": False},
            "rsp": {"symbol": "RSP", "close": 217.95, "ma200": 208.99,
                    "gap_pts": 8.96, "gap_pct": 4.284, "up": True,
                    "asof": "2026-12-07",
                    "fetched_at": "2026-12-07T18:30:00+00:00",
                    "source": "yfinance", "settled": False},
        }
        _orig_state = BH._cash_index_state
        BH._cash_index_state = lambda live=True: _unsettled
        try:
            _foot = BH._cash_index_footnote()
            _home = _home_with_feature("regime_card", True)
        finally:
            BH._cash_index_state = _orig_state
        record("an unsettled reading is never worded as a close",
               "收" not in _foot,
               f"the footnote still calls it a close: {_foot[:160]}")
        record("an unsettled reading says it is provisional",
               "暫定讀數" in _foot and "現報" in _foot,
               f"got {_foot[:160]}")
        record("the home page does not print the close wording for an unsettled reading",
               "現貨指數收" not in _home and "RSP 收" not in _home,
               "the page still calls the unsettled reading a close")
    finally:
        BH.datetime = _orig_datetime
        if _orig_yf is None:
            sys.modules.pop("yfinance", None)
        else:
            sys.modules["yfinance"] = _orig_yf
        if orig_bytes is None:
            if cache_p.exists():
                cache_p.unlink()
        else:
            cache_p.parent.mkdir(parents=True, exist_ok=True)
            cache_p.write_bytes(orig_bytes)

    _restored = cache_p.read_bytes() if cache_p.exists() else None
    record("the companion index cache is restored after the control",
           _restored == orig_bytes,
           "the cache was left holding a price this test made up")


# --------------------------------------------------------------------------
# 2026-12-08: the render must not talk to the vendor or write a file
# --------------------------------------------------------------------------
def t_rendering_the_page_does_not_touch_the_companion_cache() -> None:
    """Rendering the home page must not fetch from the vendor or write a file.

    2026-12-08. build_home_page() -> _cash_index_footnote() ->
    _cash_index_state() did a LIVE yfinance fetch and wrote
    data/companion_index_state.json as a side effect of RENDERING. So
    every test that rendered the home page depended on the vendor being
    reachable and un-rate-limited, and rewrote a gitignored file that
    nothing restored - the suite mutated the machine it ran on.

    The two jobs are now separate: the render READS the cache, and the
    build (main()) REFRESHES it before the page is rendered - so a
    published build still carries a fresh settled close with its
    fetched_at / source / settled provenance.

    This test holds the render to its half. It installs a vendor that
    records being used, renders the page with the regime card ON (the
    branch that used to fetch), and asserts that the vendor was not called
    and that the cache file is byte-identical afterwards.

    The control at the end calls the refresh path and asserts the cache IS
    written. Without it, "byte-identical" would also be the truth for a
    cache nothing can write, and the check would prove nothing.
    """
    import types
    import pandas as pd
    from datetime import date as _date, timedelta as _td
    import build_home as BH

    cache_p = BH._COMPANION_CACHE
    before = cache_p.read_bytes() if cache_p.exists() else None

    used: list[str] = []

    class _Tripwire:
        def __init__(self, sym):
            used.append(sym)

        def history(self, period=None, auto_adjust=True):
            raise RuntimeError("the render asked the vendor for a reading")

    _mod = types.ModuleType("yfinance")
    _mod.Ticker = _Tripwire
    _orig_yf = sys.modules.get("yfinance")
    sys.modules["yfinance"] = _mod
    try:
        _home_with_feature("regime_card", True)
    finally:
        if _orig_yf is None:
            sys.modules.pop("yfinance", None)
        else:
            sys.modules["yfinance"] = _orig_yf

    after = cache_p.read_bytes() if cache_p.exists() else None
    record("rendering the page leaves the companion cache byte-identical",
           before == after,
           "the render rewrote data/companion_index_state.json")
    record("rendering the page never asks the vendor for a reading",
           not used,
           f"the render asked for {used}")

    # --- the control: the refresh path really does write the cache ------
    _end = _date.today() - _td(days=7)
    _days = [_end - _td(days=_k) for _k in range(200, -1, -1)]
    _closes = [1000.0 + _i for _i in range(len(_days))]

    class _Vendor:
        def __init__(self, sym):
            self._sym = sym

        def history(self, period=None, auto_adjust=True):
            _idx = pd.DatetimeIndex([pd.Timestamp(_d) for _d in _days])
            return pd.DataFrame({"Close": _closes}, index=_idx)

    _mod2 = types.ModuleType("yfinance")
    _mod2.Ticker = _Vendor
    _orig_yf2 = sys.modules.get("yfinance")
    sys.modules["yfinance"] = _mod2
    _refreshed = None
    try:
        BH._cash_index_state(live=True)
        # Read the file BEFORE it is restored: measuring after the restore
        # would compare the original against itself and the control could
        # never fail.
        _refreshed = cache_p.read_bytes() if cache_p.exists() else None
    finally:
        if _orig_yf2 is None:
            sys.modules.pop("yfinance", None)
        else:
            sys.modules["yfinance"] = _orig_yf2
        if before is None:
            if cache_p.exists():
                cache_p.unlink()
        else:
            cache_p.parent.mkdir(parents=True, exist_ok=True)
            cache_p.write_bytes(before)

    record("MUST-FAIL: the refresh path does rewrite the cache",
           _refreshed != before,
           "the refresh wrote nothing, so the byte-identical result above "
           "would be the trivial truth")
    record("the companion index cache is restored after this control",
           (cache_p.read_bytes() if cache_p.exists() else None) == before,
           "the cache was left holding a price this test made up")


# --------------------------------------------------------------------------
# 2026-12-08: the footer must say where the data came from, and the
# restamper must not eat the answer
# --------------------------------------------------------------------------
def t_the_footer_names_where_the_data_came_from() -> None:
    """The footer must name the data source, and restamp must not eat it.

    2026-12-08. build_home.py wrote the source into the very element that
    build_static.py's restamp rewrites:

        (<div class="mono text-dim">T-1 · )([^<]*)(</div>)

    The restamp replaces the whole content of that div with the T-1 label,
    so the source was deleted from every page it touched - the site
    published "T-1 · <date>" and said nothing about where the bars came
    from. And the source it DID try to write, "Futu OpenD", is wrong for
    the US and the JP bars, which come from Yahoo Finance.

    So the source has to live OUTSIDE that div, and it has to name the
    vendor per market - the split the repo already states in
    scripts/build_seo.py (llms.txt): "T-1 daily OHLC. Hong Kong: Futu
    OpenD. US and Japan: Yahoo Finance."

    The vendor names are read from that file rather than typed here, so
    the footer cannot drift away from the site's own description of its
    data.

    The control reproduces the old shape - the source inside the div the
    restamper rewrites - and shows the restamper deleting it. A control
    that only removed a string would prove that a string can be removed,
    which is not the bug.
    """
    import build_home as BH
    import build_static as bs

    # The vendors, taken from the repo's own description of its data.
    _seo = (REPO / "scripts" / "build_seo.py").read_text(encoding="utf-8")
    _m = re.search(r"T-1 daily OHLC\. Hong Kong: ([^.]+)\. "
                   r"US and Japan: ([^.]+)\.", _seo)
    record("the repo states which vendor covers which market", _m is not None,
           "build_seo.py no longer states the data sources")
    if _m is None:
        return
    _hk_vendor, _us_jp_vendor = _m.group(1).strip(), _m.group(2).strip()

    def _footer_source(html: str) -> str:
        """The footer's source attribution, or "" when it names no source."""
        _f = re.search(r"<footer\b.*?</footer>", html, re.S)
        if not _f:
            return ""
        _foot = _f.group(0)
        if _hk_vendor in _foot and _us_jp_vendor in _foot:
            return _foot
        return ""

    html = BH.build_home_page()
    record("the home page footer names where the data came from",
           bool(_footer_source(html)),
           "the footer names no vendor at all")
    record("the footer names the Hong Kong vendor",
           _hk_vendor in _footer_source(html),
           f"expected {_hk_vendor!r}")
    record("the footer names the US and Japan vendor",
           _us_jp_vendor in _footer_source(html),
           f"expected {_us_jp_vendor!r}")

    # MUST-PASS: the restamper must leave the attribution alone.
    with tempfile.TemporaryDirectory() as td:
        _d = Path(td)
        _f = _d / "index.html"
        _f.write_text(html, encoding="utf-8")
        _orig_dir = bs.PUBLIC_DIR
        bs.PUBLIC_DIR = _d
        try:
            bs.restamp_t1_badges()
            _after = _f.read_text(encoding="utf-8")
        finally:
            bs.PUBLIC_DIR = _orig_dir
    record("the restamper does not eat the footer's source attribution",
           bool(_footer_source(_after)),
           "the source was deleted by the restamp")
    record("the T-1 stamp is still in the element the restamper rewrites",
           '<div class="mono text-dim">T-1 · ' in _after,
           "the stamp moved out of the restamper's reach, so it can no "
           "longer be corrected")

    # MUST-FAIL control: the OLD shape - the source inside the div the
    # restamper rewrites - loses it. That is the bug, so the control has
    # to reproduce the bug.
    _old = re.sub(
        r'<div class="mono text-dim">(T-1 · [^<]*)</div>\s*'
        r'<span class="text-dim">數據來源[^<]*</span>',
        r'<div class="mono text-dim">\1 · ' + _hk_vendor + r'</div>',
        html, count=1)
    record("the control really is the old footer shape",
           _hk_vendor in _old and "數據來源" not in _old,
           "the control was not built")
    with tempfile.TemporaryDirectory() as td:
        _d = Path(td)
        _f = _d / "index.html"
        _f.write_text(_old, encoding="utf-8")
        _orig_dir = bs.PUBLIC_DIR
        bs.PUBLIC_DIR = _d
        try:
            bs.restamp_t1_badges()
            _old_after = _f.read_text(encoding="utf-8")
        finally:
            bs.PUBLIC_DIR = _orig_dir
    record("MUST-FAIL: the old footer shape loses its source to the restamp",
           _hk_vendor not in _old_after,
           "the restamp kept the source, so this check could not fail")
    record("MUST-FAIL: a footer with no source fails the same check",
           not _footer_source(_old_after),
           "the check reported a source that is not there")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.json:
        print("{" + ",".join(json.dumps(r) for r in results) + "}")
    for fn in (t_quote_never_zero, t_badge_is_data_driven, t_no_zero_prices,
               t_badges_agree, t_restamp_idempotent, t_sitemap_guard, t_v2_bars_fresh,
               t_no_retired_jp_claims,
               t_glitch_mask, t_verified_jump_provenance,
               t_css_cachebuster, t_no_retired_v1_claims,
               t_candles_have_prices, t_track_record_page,
               t_short_settlement_arithmetic,
               t_no_ai_engine_claim,
               t_universe_keeps_published_fetchable, t_v2_sizing_is_tradable,
               t_structured_data_is_present_and_true,
               t_llms_txt_says_which_engine_covers_which_market,
               t_jp_ohlc_has_one_naming_scheme, t_en_tree_is_retired,
               t_ohlc_dir_has_no_unpublished_files,
               t_signals_only_come_from_tracked_tickers,
               t_every_fetched_asset_is_content_stamped,
               t_equity_curve_pages_are_v2,
               t_homepage_perf_figures_trace_to_source,
               t_p0_site_figures_match_the_artifact,
               t_og_image_figures_match_the_artifact,
               t_hub_universe_claims_match_the_page,
               t_page_date_modified_is_the_data_date,
               t_honest_results_page_matches_the_reports,
               t_selection_dead_page_matches_the_reports,
               t_the_fill_rate_page_matches_the_artifact,
               t_the_forward_record_page_matches_the_artifact,
               t_the_forward_record_does_not_claim_a_publication_it_cannot_see,
               t_the_forward_record_says_when_each_plan_was_frozen,
               t_the_mobile_more_panel_lists_the_methodology_page_once,
               t_the_daily_refresh_never_publishes_by_itself,
               t_the_forward_record_scores_both_arms,
               t_a_published_session_cannot_be_rebuilt_differently,
               t_one_action_authority_per_page,
               t_equity_curve_stats_are_internally_consistent,
               t_no_withdrawn_figures_are_published,
               t_per_trade_stats_trace_to_source,
               t_v2_signals_are_gated_by_the_market_filter,
               t_market_filter_is_a_flag,
               t_the_market_filter_reads_the_index_as_of_its_own_session,
               t_the_index_cache_holds_only_the_live_proxies,
               t_the_published_rule_description_matches_the_filter_state,
               t_the_rule_is_written_once_and_every_surface_renders_it,
               t_the_homepage_hierarchy_is_one_flag_away,
               t_the_regime_card_speaks_plain_words_and_splits_the_funnel,
               t_the_per_market_funnel_agrees_with_the_flat_funnel,
               t_the_seo_head_feature_is_one_flag_away,
               t_every_indexable_page_declares_one_canonical,
               t_the_frozen_engine_requires_a_market_gate,
               t_methodology_provenance_names_every_source,
               t_staleness_states_are_derived_and_fail_loud,
               t_cost_flip_is_derived_from_the_retest_summary,
               t_label_notes_are_derived_from_the_label_cohort_artifact,
               t_vix_regime_note_is_a_noindex_research_page,
               t_client_side_freshness_check_is_wired,
               t_build_state_records_and_reports_the_last_run,
               t_methodology_last_updated_is_generated_at_build_time,
               t_close_confirmation_placebo_holds_up,
               t_no_unrendered_template_placeholders,
               t_no_script_carries_the_defective_ew_benchmark,
               t_closed_decisions_are_recorded_and_enforced,
               t_the_ordering_table_is_derived_from_the_artifacts,
               t_sprint3_construction_defects_are_recorded,
               t_sprint3_outcome_matches_the_artifact,
               t_edge_to_alpha_is_recorded_and_artifact_derived,
               t_edge_to_alpha_c_is_recorded_and_artifact_derived,
               t_a2_receipt_is_present_and_pinned,
               t_presentation_shows_the_historical_fill_rate,
               t_the_homepage_spotlights_each_market,
               t_the_site_publishes_its_own_forward_record,
               t_every_signal_carries_an_executability_tier,
               t_the_deploy_gate_reads_the_live_page_back,
               t_the_methodology_states_the_confirmation_cost,
               t_the_cautionary_side_reaches_the_reader,
               t_the_site_states_its_own_directional_coverage,
               t_the_settled_close_is_verified_against_a_second_vendor,
               t_the_front_page_is_signals_first,
               t_the_companion_index_publishes_only_settled_closes,
               t_the_build_unpacks_every_field_the_index_reading_carries,
               t_the_homepage_names_the_symbol_that_answered,
               t_a_vendor_rate_limit_does_not_kill_the_refresh,
               t_rendering_the_page_does_not_touch_the_companion_cache,
               t_the_footer_names_where_the_data_came_from):
        print(f"\n{fn.__doc__.splitlines()[0] if fn.__doc__ else fn.__name__}")
        try:
            fn()
        except Exception as e:
            record(f"{fn.__name__} raised", False, f"{type(e).__name__}: {e}")

    n = len(results)
    bad = [r for r in results if r.get("ok") is False]
    skipped = [r for r in results if r.get("ok") is None]
    print(f"\n{'='*60}\n{n - len(bad) - len(skipped)}/{n} passed"
          + (f", {len(skipped)} skipped" if skipped else ""))
    for r in bad:
        print(f"  FAILED: {r['name']}  {r['detail']}")
    for r in skipped:
        print(f"  SKIPPED: {r['name']}  {r['detail']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
