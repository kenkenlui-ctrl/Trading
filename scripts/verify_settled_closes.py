#!/usr/bin/env python3
"""verify_settled_closes.py — a published close must be the SETTLED close.

WHY
    On 2026-12-01 the 2026-11-30 US session was published from a Yahoo close
    the market had not finished printing. The strip carried SPX 7,369 against
    the official settled 7,344.73; 86 of the 156 published signals carried a
    last_close, a stop and an ATR computed from a price that was about to
    change; and every existing guard was happy. The bars had a date, they
    had a price, the series stood at the target session, and the refresh
    floor was 244/244. Nothing in the pipeline could tell a settled close
    from a close that was still moving.

    The one thing that CAN tell them apart is a second vendor. Futu
    publishes the settled close, so this script compares the site's
    published close with Futu's, name by name, for the session that is
    about to be published — and refuses the session when they disagree.

    It matters for more than the US. The tail fill (fill_ohlc_tail_futu.py)
    only appends a session a series is MISSING; a name that already stood at
    the target session keeps the vendor's price and is never looked at
    again. On 2026-11-30 that is how 244 US names kept an unsettled close
    all the way to production.

HOW IT FAILS
    A disagreement is REFUSED, not adjusted: the site's numbers are not
    rewritten here (a fresh fetch is update_ohlc's job, on its own terms).
    And a close that cannot be checked is not a close that passes — an
    unverified close is an unpublished close. If Futu cannot be reached,
    this step fails; it does not wave the session through.

    A name the vendor did not answer for is retried, because a refusal by
    a rate limiter is not the same fact as a name the vendor does not
    carry. A name that still cannot be checked after the retries is
    unverifiable, and that blocks the market.

USAGE
    python3 scripts/verify_settled_closes.py --asof 2026-11-30 --markets us
    python3 scripts/verify_settled_closes.py --asof 2026-11-30 --markets us --report-only
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SKILL_DIR = Path("/Users/kenken/.minimax/skills/daily-sr-chart/scripts")
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(SKILL_DIR))

# The receipt is tracked (config/, like the tail-fill manifest), so the next
# machine can read what was verified and when. data/ is gitignored and a
# record that only exists on one machine cannot be checked by the next one.
RECEIPT = REPO / "config" / "settled_closes.json"

# How far apart two vendors may be and still be called "the same close".
#
# The tail fill's basis check (BASIS_TOL_ABS 0.02 / BASIS_TOL_PCT 0.5) asks a
# DIFFERENT question: is this the same security on the same price basis? It
# has to be loose, because a dividend adjustment moves a whole history. This
# question is: is this the same PRICE, for the same session? A settled close
# and an unsettled close are the same price to within a cent or two, so the
# tolerance here is tight - and a difference counts only when it is material
# in BOTH absolute and relative terms, so a rounding artefact on a $3 stock
# is not mistaken for a wrong price.
#
# Measured on 2026-11-30: 486 published closes (257 HK + 229 US) were
# checked against Futu's settled close, and the two vendors agreed on 485 of
# them to within 0.0001 - the noise floor is the site's 4-decimal rounding
# against the vendor's 2-decimal price. The one that did NOT agree was
# 03088.HK: the site carried 4.6808 and the settled close is 4.674, and
# Yahoo has since published the same 4.674. That is the signature this gate
# exists for, so the floor sits far below it - half a cent and one basis
# point - and a difference above that is a different price.
#
# On the 244 UNSETTLED US closes of that same session this tolerance catches
# 239. The five it lets through differ by half a cent to 3 cents (0.004% to
# 0.016%) - rounding artefacts, not the signature of an unsettled close.
TOL_ABS = 0.005
TOL_PCT = 0.01  # percent

# Futu allows 60 history requests per 30 seconds, and the limit is a
# SLIDING window. Firing 25 requests back to back and then pausing 20
# seconds still put 50 requests inside one 30-second window, and Futu
# answered 15 of the 244 with "獲取歷史K線頻率太高". So the requests are
# SPACED, not batched, and the limit below leaves headroom under the
# vendor's own.
RATE_LIMIT = 50
RATE_WINDOW = 30.0
RETRIES = 2

# 2026-12-08: the vendor's rate limiter refused 26 of the 257 HK closes
# (it answers with a frequency error: every 30 seconds, at most 60 calls),
# three rounds of retrying were not enough to clear them, and the gate then
# reported the session as NOT settled - a different fact, and a wrong one.
# Those closes were not known to be unsettled; they were unverified because
# the vendor would not answer.
#
# So the two facts are told apart. The vendor says which one it was, and
# when it was the rate the pace is halved for the next round: the vendor is
# saying we are asking too fast, and asking more slowly is the answer to
# that. A name the vendor simply does not carry is asked again too, but it
# is not the same refusal and it does not get the throttle's extra rounds.
THROTTLE_MARKERS = ("頻率太高", "too many requests", "rate limit",
                    "request frequency")
THROTTLE_RETRIES = 5


class FutuPacer:
    """Keeps the run inside the vendor's request limit.

    A sliding window, not a batch: the oldest stamp has to fall out of the
    window before another request is allowed in.
    """

    def __init__(self, limit: int | None = None, window: float | None = None):
        self.limit = int(limit or RATE_LIMIT)
        self.window = float(window if window is not None else RATE_WINDOW)
        self.stamps: list[float] = []

    def wait(self) -> None:
        now = time.monotonic()
        self.stamps = [t for t in self.stamps if now - t < self.window]
        if len(self.stamps) >= self.limit:
            nap = self.window - (now - self.stamps[0]) + 0.25
            if nap > 0:
                time.sleep(nap)
            now = time.monotonic()
            self.stamps = [t for t in self.stamps if now - t < self.window]
        self.stamps.append(time.monotonic())


def opend_ready(host: str = "127.0.0.1", port: int = 11111) -> bool:
    """Is OpenD listening? OpenQuoteContext() BLOCKS when it is not, and a
    blocked gate is a pipeline that never finishes."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(2)
        return s.connect_ex((host, port)) == 0


def load_series(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("date")]


def site_close_at(rows: list[dict], session: str) -> float | None:
    """The site's close for one session, or None when it does not have it."""
    for r in rows:
        if str(r.get("date"))[:10] == session:
            try:
                v = float(r.get("close"))
            except (TypeError, ValueError):
                return None
            return v if v > 0 else None
    return None


def material_diff(site: float, futu: float, tol_pct: float, tol_abs: float):
    """Is the difference between two vendors' closes a DIFFERENT price?

    Material means material in both senses: bigger than the absolute floor
    AND bigger than the relative floor. A one-cent difference on a $3 stock
    is noise; a 0.3% difference on a $300 stock is not.
    """
    diff = abs(site - futu)
    pct = (diff / futu * 100.0) if futu else 999.0
    bad = diff > tol_abs and pct > tol_pct
    return bad, diff, pct


def futu_code_for(tk: str) -> str:
    """Futu's own spelling of a ticker.

    daily_sr.normalize_ticker() is the shared mapper, but it answers the
    YAHOO spelling: a class share written with a hyphen (BRK-B) is Yahoo's
    own form, and the skill refuses to rewrite it to a dot because BRK.B
    returns zero rows on Yahoo. FUTU spells the same share with a dot
    (US.BRK.B) and answers "未知股票 BRK-B" for the hyphen form — so the
    check has to ask the vendor in the vendor's spelling, and the two
    spellings are not the same thing.
    """
    from daily_sr import normalize_ticker
    code = normalize_ticker(tk)[0]
    if code.startswith("US.") and "-" in code:
        code = "US." + code[3:].replace("-", ".")
    return code


def futu_close_at(ctx, code: str, session: str) -> float | None:
    """Futu's close for one session, or None when Futu does not have it."""
    from fill_ohlc_tail_futu import futu_daily
    day = datetime.strptime(session, "%Y-%m-%d")
    start = (day - timedelta(days=3)).strftime("%Y-%m-%d")
    end = (day + timedelta(days=1)).strftime("%Y-%m-%d")
    bars, _rejected = futu_daily(ctx, code, start, end)
    for b in bars:
        if b.get("date") == session:
            try:
                v = float(b.get("close"))
            except (TypeError, ValueError):
                return None
            return v if v > 0 else None
    return None


def universe_for(mkt: str, series_dir: Path | None) -> list[tuple[str, str]]:
    """The PUBLISHED names of a market: (ticker, series stem).

    update_ohlc owns the definition of where a market's series live and
    which universe file describes it - one definition, used by every writer.
    """
    import update_ohlc
    upath, out_dir = update_ohlc.MARKETS[mkt]
    if series_dir is not None:
        out_dir = series_dir
    return [(tk, safe) for tk, safe in update_ohlc.universe(upath, out_dir)]


def is_throttled(message: str) -> bool:
    """Did the vendor refuse us for asking too fast?

    The vendor says so in the refusal itself, and that is the only evidence
    that separates a throttle from a name it does not carry. Pure, so the
    rule is testable without a vendor.
    """
    m = (message or "").lower()
    return any(k in m for k in THROTTLE_MARKERS)


def fetch_closes(ctx, todo, session, pacer,
                 sleep_fn=time.sleep, fetch=None):
    """Ask the vendor for every name's settled close.

    A name the vendor did not answer for is asked again: a refusal by
    the rate limiter is not the same fact as a name the vendor does not
    carry.

    When the refusal is the rate, the pace is halved for the next round
    and the next round waits out the vendor's window before it asks
    again. The vendor is saying we are asking too fast - and an earlier
    step of the same refresh may have been asking it too, so waiting the
    window out is the answer to that, not another immediate ask.

    A name that ANSWERS in a later round is a name that was verified:
    the refusal that put it in the retry list is cleared, because a
    failure that was overcome is not a failure any more. Leaving it
    behind would make the retry pointless - the market would be
    refused for a name the vendor did in fact answer for.

    Returns (closes, failures, throttled, rounds_tried).
    """
    fetch = fetch or futu_close_at
    futu_closes: dict[str, float] = {}
    failures: dict[str, str] = {}
    throttled: set[str] = set()
    attempts: dict[str, int] = {}
    pending = list(todo)
    rounds_tried = 0
    for attempt in range(THROTTLE_RETRIES + 1):
        if not pending:
            break
        rounds_tried = attempt + 1
        if attempt:
            sleep_fn(RATE_WINDOW)
        retry: list[tuple[str, str]] = []
        for tk, code in pending:
            pacer.wait()
            try:
                futu = fetch(ctx, code, session)
            except Exception as e:
                failures[tk] = f"{type(e).__name__}: {str(e)[:120]}"
                if is_throttled(str(e)):
                    throttled.add(tk)
                else:
                    # a name that is merely absent is not throttled
                    throttled.discard(tk)
                attempts[tk] = attempts.get(tk, 0) + 1
                budget = (THROTTLE_RETRIES if tk in throttled
                          else RETRIES + 1)
                if attempts[tk] < budget:
                    retry.append((tk, code))
                continue
            if futu is None:
                failures[tk] = "Futu has no bar for this session"
                throttled.discard(tk)
                attempts[tk] = attempts.get(tk, 0) + 1
                if attempts[tk] < RETRIES + 1:
                    retry.append((tk, code))
                continue
            # the vendor answered this time: the earlier refusal is
            # history, not a failure
            futu_closes[tk] = futu
            failures.pop(tk, None)
            throttled.discard(tk)
        pending = retry
        if pending:
            refused_for_rate = sum(1 for t, _ in pending if t in throttled)
            print(f"    round {rounds_tried}: {len(pending)} name(s) still "
                  f"unanswered ({refused_for_rate} refused for rate) - "
                  f"waiting {int(RATE_WINDOW)}s for the vendor's window",
                  flush=True)
            if refused_for_rate:
                # ask the vendor more slowly from here
                pacer.limit = max(10, int(pacer.limit) // 2)
    return futu_closes, failures, throttled, rounds_tried


def market_verdict(published: int, checked: int, agree: int,
                   mismatches: int, no_futu: int, no_site: int,
                   throttled: int = 0, rounds: int = 0):
    """Is this market's session settled enough to publish?

    Pure, so the rule is testable without a vendor.

    The verdict is per MARKET, because a market that was not settled is not
    settled for the names that happened to match: 244 names out of 244 were
    published on an unsettled close, and one lucky name is not a settled
    market.

    Fail-closed on everything that is not a positive answer. A close that
    could not be checked is not a close that passed - an unverified close is
    an unpublished close - and a disagreement is a disagreement, not a
    rounding artefact.
    """
    if published <= 0:
        return False, "the market has no published names"
    if checked <= 0:
        return False, "no close could be checked at all"
    if no_futu:
        if throttled:
            # 2026-12-08: a vendor that will not answer is not a market that
            # has not settled. Say which one it was, so the refusal is not
            # read as a verdict on the session.
            return False, (f"{no_futu} close(s) could not be verified - the "
                           f"vendor throttled us ({rounds} round(s) tried, "
                           f"{throttled} of them refused for rate); these "
                           f"closes are UNVERIFIED, not known to be "
                           f"unsettled")
        return False, (f"{no_futu} close(s) could not be verified - Futu did "
                       f"not answer for them")
    if mismatches:
        return False, (f"{mismatches} close(s) disagree with Futu - the "
                       f"session is not settled")
    if no_site > max(1, int(0.02 * published)):
        return False, (f"{no_site} published name(s) have no bar for the "
                       f"session")
    return True, f"all {checked} published closes agree with Futu"


def check_market(ctx, mkt: str, session: str, series_dir: Path | None,
                 tol_pct: float, tol_abs: float, pacer: FutuPacer,
                 limit: int | None) -> dict:
    from fill_ohlc_tail_futu import published_stems

    import update_ohlc
    _upath, out_dir = update_ohlc.MARKETS[mkt]
    if series_dir is not None:
        out_dir = series_dir
    pub = published_stems(mkt)

    names: list[tuple[str, str]] = []
    for tk, safe in universe_for(mkt, series_dir):
        if pub is not None and safe not in pub:
            continue
        names.append((tk, safe))
    if limit:
        names = names[:limit]

    site_closes: dict[str, float] = {}
    codes: dict[str, str] = {}
    no_site: list[str] = []
    for tk, safe in names:
        rows = load_series(out_dir / f"{safe}_ohlc.json")
        site = site_close_at(rows, session)
        if site is None:
            no_site.append(tk)
            continue
        try:
            codes[tk] = futu_code_for(tk)
        except Exception as e:
            no_site.append(f"{tk} (cannot map to a Futu code: {e})")
            continue
        site_closes[tk] = site

    # The first pass checks everything; the later ones retry the names the
    # vendor did not answer for. A refusal by a rate limiter is not the same
    # fact as a name the vendor does not carry, so a name gets more than one
    # chance.
    futu_closes, failures, throttled, rounds = fetch_closes(
        ctx, [(tk, codes[tk]) for tk in site_closes], session, pacer)

    checked = agree = 0
    mismatches: list[dict] = []
    diffs: list[tuple[float, str, float, float]] = []
    for tk, site in site_closes.items():
        futu = futu_closes.get(tk)
        if futu is None:
            continue
        checked += 1
        bad, diff, pct = material_diff(site, futu, tol_pct, tol_abs)
        diffs.append((pct, tk, site, futu))
        if bad:
            mismatches.append({"ticker": tk, "session": session,
                               "site_close": site, "futu_close": futu,
                               "diff": round(diff, 6), "diff_pct": round(pct, 6)})
        else:
            agree += 1

    diffs.sort(reverse=True)
    n = len(names)
    no_futu = sorted(failures)
    verified, why = market_verdict(n, checked, agree, len(mismatches),
                                   len(no_futu), len(no_site),
                                   throttled=len(throttled), rounds=rounds)
    return {
        "market": mkt,
        "session": session,
        "published_names": n,
        "checked": checked,
        "agree": agree,
        "mismatched": len(mismatches),
        "no_site_bar": len(no_site),
        "no_futu_bar": len(no_futu),
        # 2026-12-08: how many of the unverifiable names the vendor refused
        # for RATE (not for not carrying them), and how many rounds it took.
        "throttled": len(throttled),
        "rounds": rounds,
        "status": "ok" if verified else "refused",
        "why": why,
        "worst_diffs": [{"ticker": t, "site_close": s, "futu_close": f,
                         "diff_pct": round(p, 6)}
                        for p, t, s, f in diffs[:5]],
        "mismatches": mismatches[:40],
        "no_site_sample": no_site[:10],
        "no_futu_sample": [f"{tk}: {failures[tk]}" if tk in failures else tk
                           for tk in no_futu[:10]],
        "_all_diffs": diffs,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", required=True, help="target session YYYY-MM-DD")
    ap.add_argument("--asof-hk")
    ap.add_argument("--asof-us")
    ap.add_argument("--asof-jp")
    ap.add_argument("--markets", default="hk,us,jp")
    ap.add_argument("--series-dir", default=None,
                    help="read the series from here instead of the market's own "
                         "directory - how the negative control replays an old "
                         "state of the tree")
    ap.add_argument("--tolerance-pct", type=float, default=TOL_PCT,
                    help="percent; a difference counts only above this AND "
                         "above --tolerance-abs")
    ap.add_argument("--tolerance-abs", type=float, default=TOL_ABS)
    ap.add_argument("--rate-limit", type=int, default=RATE_LIMIT,
                    help="history requests allowed inside the window")
    ap.add_argument("--rate-window", type=float, default=RATE_WINDOW,
                    help="the sliding window, in seconds")
    ap.add_argument("--limit", type=int, default=0,
                    help="check at most this many names per market (0 = all)")
    ap.add_argument("--report-only", action="store_true",
                    help="report the verdict but do not fail the run")
    ap.add_argument("--dump-diffs", default=None,
                    help="write every comparison to this JSON file")
    ap.add_argument("--no-receipt", action="store_true")
    args = ap.parse_args()

    markets = [m.strip() for m in args.markets.split(",") if m.strip()]
    sessions = {"hk": args.asof_hk or args.asof,
                "us": args.asof_us or args.asof,
                "jp": args.asof_jp or args.asof}

    if not opend_ready():
        print("X Futu OpenD is not reachable on 127.0.0.1:11111 - the close "
              "cannot be verified, so the session cannot be published.")
        return 1

    pacer = FutuPacer(args.rate_limit, args.rate_window)
    from futu import OpenQuoteContext
    ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
    results: list[dict] = []
    dumps: dict[str, list] = {}
    try:
        for mkt in markets:
            sess = sessions.get(mkt) or args.asof
            print(f"[{mkt}] checking {sess} against Futu...", flush=True)
            res = check_market(ctx, mkt, sess,
                               Path(args.series_dir) if args.series_dir else None,
                               args.tolerance_pct, args.tolerance_abs, pacer,
                               args.limit or None)
            dumps[mkt] = [list(x) for x in res.pop("_all_diffs", [])]
            results.append(res)
            print(f"  {res['checked']}/{res['published_names']} checked, "
                  f"{res['agree']} agree, {res['mismatched']} disagree, "
                  f"{res['no_futu_bar']} unverifiable "
                  f"({res['throttled']} throttled, {res['rounds']} round(s)) "
                  f"-> {res['status'].upper()}")
            for m in res["mismatches"][:8]:
                print(f"    X {m['ticker']}: site {m['site_close']} vs futu "
                      f"{m['futu_close']} ({m['diff_pct']:+.4f}%)")
            for t in res["no_futu_sample"][:8]:
                print(f"    ? {t}")
            for t in res["no_site_sample"][:8]:
                print(f"    ? {t}: no bar for this session")
            if args.dump_diffs:
                Path(args.dump_diffs).write_text(json.dumps(
                    {"session": args.asof, "markets": dumps}, indent=1),
                    encoding="utf-8")
    finally:
        ctx.close()

    refused = [r for r in results if r["status"] != "ok"]
    receipt = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "session": args.asof,
        "tolerance": {"abs": args.tolerance_abs, "pct": args.tolerance_pct},
        "reference": "futu (OpenD 127.0.0.1:11111), autype=NONE",
        "markets": results,
        "status": "refused" if refused else "ok",
    }
    if not args.no_receipt:
        RECEIPT.parent.mkdir(parents=True, exist_ok=True)
        RECEIPT.write_text(json.dumps(receipt, ensure_ascii=False, indent=1) + "\n",
                           encoding="utf-8")
        print(f"-> {RECEIPT}")

    if refused:
        for r in refused:
            # The reason is the market's own verdict, not one wording for
            # every kind of refusal: a disagreement says the session is not
            # settled, a vendor that will not answer says the closes are
            # unverified.
            print(f"X {r['market']}: {r['why']}. Refusing to publish.")
        if not args.report_only:
            return 1
        print("settle check: REFUSED (report-only: the exit code is unchanged)")
        return 0
    print(f"settle check: every published close agrees with Futu "
          f"({sum(r['checked'] for r in results)} names)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
