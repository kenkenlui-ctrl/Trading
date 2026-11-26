#!/usr/bin/env python3
"""fill_ohlc_tail_futu.py — fill a MISSING tail session from Futu OpenD.

WHY THIS EXISTS (2026-11-14)
-----------------------------
Yahoo answered the 2026-11-13 session for 16 HK ETFs with a ROW that has a
volume but a NULL close. Checked on Yahoo's own v8 chart API (not yfinance):
2800.HK -> {date: 2026-11-13, close: null, volume: 392049779}, and the same
shape for 2802/3032/7747/... — the row is there, the settled price is not.

update_ohlc.py drops a bar with no price. That is correct (a bar without a
price is not a bar, and shipping a NaN candle is the 2026-10-07 bug), but
the consequence is that those names simply stayed one session behind: the
market closed, the site did not, and NOTHING failed. The site published a
"T-1 2026-11-12" label for a market that had already closed on the 13th,
and no error anywhere said so.

Futu has the settled close for the same session. Its 11-13 volume
(392,049,279) matches Yahoo's own 11-13 volume (392,049,779) to within
0.0001% — the only independent confirmation available when one vendor has
the price and the other has only the row.

WHY THE TAIL, NOT A RE-FETCH
-----------------------------
The stored series is Yahoo RAW (unadjusted close). Futu's default is qfq
(back-adjusted for dividends), and on a dividend payer the two bases
diverge by up to 6% over a year (00005 HSBC: -6.16%). Re-fetching the whole
history would replace months of raw prices with a different price basis,
and every S/R level computed from that series would stop matching the
candles drawn from the stored one.

Futu's autype=NONE is the SAME basis as the stored series. Measured on five
HK names across 255 sessions: the newest 30 bars match the stored closes
to 0.0000% and the whole window to within 0.3% (vendor rounding). So this
script appends ONLY the sessions the stored file is missing, and it
VERIFIES the basis before it writes anything: it re-reads the stored last
session from Futu and refuses to append unless the two agree.

NEVER SHORTEN. The stored history is kept and the vendor's newer bars are
added on top, exactly like update_ohlc.py's merge (vendor wins on a date
both carry).

Usage:
    python3 scripts/fill_ohlc_tail_futu.py --asof 2026-11-13 --markets hk
    python3 scripts/fill_ohlc_tail_futu.py --asof 2026-11-13 --markets hk \
        --tickers 02800.HK,03032.HK
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

SKILL_DIR = Path("/Users/kenken/.minimax/skills/daily-sr-chart/scripts")
REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
# 2026-11-22: the bar rule lives in one place now (scripts/ohlc_guard.py).
import ohlc_guard  # noqa: E402

PRICE_COLS = ("open", "high", "low", "close")
COLS = ("date", "open", "high", "low", "close", "volume")
# The basis gate. Futu and Yahoo disagree by a few tenths of a percent on the
# same raw close (0.3% measured over 255 sessions); anything beyond this is a
# different price basis, and appending it would silently mix two series.
BASIS_TOL_PCT = 0.5
BASIS_TOL_ABS = 0.02
# A move this large between the stored last close and the vendor's first new
# close is not a session's move — it is a wrong series, a split, or a
# different basis. Refuse and let a human look.
MAX_JUMP_PCT = 35.0
WARN_JUMP_PCT = 10.0


# The universe files describe what the SITE publishes. update_ohlc.py
# refreshes whatever it finds in the directory (JP's source dir also holds
# leftovers from a September repair under a second naming scheme), but a
# ticker with no page is not a published surface and filling it would only
# pad the provenance record with names nobody can reach.
PUBLISHED_UNI = {
    "hk": REPO / "hk_universe_200.json",
    "us": REPO / "charts/us200/us_published.json",
    "jp": REPO / "jp_universe_200.json",
}


def published_stems(mkt: str) -> set | None:
    p = PUBLISHED_UNI.get(mkt)
    if not p or not p.exists():
        return None
    raw = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("symbols") or raw.get("tickers") or []
    out = set()
    for it in raw:
        tk = it if isinstance(it, str) else (
            it[1] if isinstance(it, (list, tuple)) and len(it) > 1
            else it.get("ticker", ""))
        if tk:
            out.add(str(tk).replace(".", "_"))
    return out


def markets() -> dict:
    """Reuse update_ohlc.py's market table — one definition of where a
    market's series lives and which universe file describes it."""
    import update_ohlc
    return update_ohlc.MARKETS


def universe_for(mkt: str) -> list[tuple[str, str]]:
    import update_ohlc
    upath, out_dir = markets()[mkt]
    return update_ohlc.universe(upath, out_dir)


def read_series(path: Path) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and "date" in r]


def _bar_is_valid(b: dict) -> tuple[bool, str]:
    """A bar needs four finite positive prices and a finite volume.

    2026-11-20. A bar whose close was NaN for 3003.T and 6723.T on
    2026-11-19 reached the published tree, and the site's self-test caught
    it and refused to deploy - the gate working. The bar's author turned out
    to be the JP writer (fetch_jp_charts.py, yfinance), NOT this script:
    yfinance had a row for that session and had not settled the close, and
    three days later it had the settled close (3003.T 1985.5, 6723.T 2608.0)
    on the same open/high/low/volume the NaN row carried. So it was one
    vendor at one moment, not a market fact.

    What this script lacked was a price check of its own, and worse: a NaN
    close disarms every guard downstream, because abs(nan) > MAX_JUMP_PCT is
    False. An invalid bar sails through the jump check, the basis check and
    the append, and only a separate test notices.

    2026-11-22: the rule now lives in scripts/ohlc_guard.py, so the three
    writers of a bar (this one, update_ohlc.py, fetch_jp_charts.py) apply
    ONE definition. A guard that exists in one writer and not in the next is
    how a NaN reaches a published chart.
    """
    return ohlc_guard.bar_is_valid(b)


def futu_daily(ctx, code: str, start: str, end: str) -> tuple[list[dict], list[dict]]:
    """Futu daily bars, raw prices (autype=NONE), fully paged.

    Returns the usable bars and the rejected ones. A row with no price is not
    a bar, and dropping it silently would turn a vendor's hole into a
    quietly shorter series that nobody can see.
    """
    from futu import KLType, RET_OK, AuType

    out: list[dict] = []
    rejected: list[dict] = []
    page_key = None
    for _ in range(10):  # a window longer than max_count is paged, not looped
        ret, data, page_key = ctx.request_history_kline(
            code, start=start, end=end, ktype=KLType.K_DAY,
            autype=AuType.NONE, max_count=1000, page_req_key=page_key,
        )
        if ret != RET_OK:
            raise RuntimeError(f"futu error: {data}")
        for _, r in data.iterrows():
            ds = str(r["time_key"])[:10]
            try:
                bar = {
                    "date": ds,
                    "open": float(r["open"]),
                    "high": float(r["high"]),
                    "low": float(r["low"]),
                    "close": float(r["close"]),
                    "volume": int(float(r["volume"])),
                }
            except (TypeError, ValueError):
                rejected.append({"date": ds, "why": "row is not numeric"})
                continue
            ok, why = _bar_is_valid(bar)
            if not ok:
                rejected.append({"date": ds, "why": why})
                continue
            out.append(bar)
        if page_key is None:
            break
    out.sort(key=lambda b: b["date"])
    return out, rejected


def basis_ok(stored_close: float, vendor_close: float) -> tuple[bool, str]:
    diff = abs(vendor_close - stored_close)
    pct = diff / stored_close * 100 if stored_close else 999.0
    ok = diff <= BASIS_TOL_ABS or pct <= BASIS_TOL_PCT
    return ok, f"stored={stored_close} futu={vendor_close} diff={diff:.4f} ({pct:.3f}%)"


# 2026-11-27: the words a record's OWN reason may not contain. The
# attribution of a verification is published from the record's FIELDS
# (verified_by / verification_source / independently_verified_by_pipeline),
# so the reason states the market facts only. A reason that names its own
# verifier could contradict the fields - and then the published trail would
# say two different things about who checked the price. Prose is the one part
# of the record somebody can edit into a different story, so it is not
# allowed to carry the claim at all.
_VERIFICATION_WORDS = ("核實", "核對", "核過", "人手", "獨立重驗", "verified by")


def _verified_jump_record(mkt: str, safe: str, session: str) -> dict | None:
    """The tracked record of a jump a human verified as real.

    config/, not data/: a provenance record that only exists on one machine
    cannot be checked by the next one, and this one decides whether a price
    gets published.
    """
    path = REPO / "config" / "verified_jumps.json"
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    entry = rec.get(f"{mkt}:{safe}")
    if not isinstance(entry, dict):
        return None
    if str(entry.get("session") or "") != str(session):
        return None
    return entry


def judge_big_move(mkt: str, safe: str, bar: dict, prev_close: float) -> tuple[str, str]:
    """Is a move this big a real session, or a wrong series?

    Two doors, and the vendor's word is not one of them.

    1. CONTINUITY. The new bar's range must CONTAIN the previous close
       (low <= prev_close <= high): a real session traded through the level
       the market was at yesterday. A wrong series (another security), a
       scale error (10x) and a split all put the new bar's whole range on
       the other side of the old close - and the basis check cannot catch
       them, because they agree on the OVERLAP session. 02272.HK on
       2026-11-26: O 117.0 H 190.6 L 112.5 C 188.2 - it traded back to the
       old close, so it is the same stock on a wild day (科拓股份, +67.29%).

    2. A HUMAN CHECK, recorded. config/verified_jumps.json is tracked, so the
       next machine can read what was verified and why. It names the close
       that was verified; the vendor's close must MATCH it or the record was
       wrong and the bar is refused. This is the door for a genuine gap-up,
       where the session never traded back to the old close and continuity
       cannot speak either way.

       It also has to say WHO verified it and WHERE that verification came
       from (verified_by / verification_source). The reason that gets
       published is built from those fields, so the trail cannot end up
       claiming a verification the record does not actually name, and a
       record without them is refused rather than published.

    Returns (state, reason): "accepted" plus why, or why it was not.
    """
    lo = float(bar.get("low") or bar.get("close") or 0)
    hi = float(bar.get("high") or bar.get("close") or 0)
    op = float(bar.get("open") or bar.get("close") or 0)
    cl = float(bar.get("close") or 0)
    vol = float(bar.get("volume") or 0)
    continuity = lo <= prev_close <= hi
    coherent = hi >= max(op, cl) and lo <= min(op, cl)
    rec = _verified_jump_record(mkt, safe, str(bar.get("date") or ""))
    if rec:
        who = str(rec.get("verified_by") or "").strip()
        src = str(rec.get("verification_source") or "").strip()
        when = str(rec.get("verified_at") or "").strip()
        rep = str(rec.get("reported_by") or "").strip()
        rep_at = str(rec.get("reported_at") or "").strip()
        rep_basis = str(rec.get("reported_basis") or "").strip()
        if not who or not src:
            # 2026-11-27: a record that does not say WHO verified it and
            # WHERE that verification came from cannot be published as one.
            # The provenance is the whole point of the record; a prose claim
            # the record cannot name is the exact failure it exists to
            # prevent. So the record has to carry it as fields.
            return ("the verified-jump record does not say who verified it "
                    "or where that verification came from"), ""
        if src.lower() == "thread" and not (rep and rep_basis):
            # 2026-11-27: a THREAD verification is a report by someone in the
            # working session, so the record has to name the reporter and say
            # what the report was based on. "reported by" and "verified by"
            # are not the same role - the person who reported a price and the
            # one who checked it against the vendor are often not the same,
            # and the published trail has to say which was which.
            return ("a thread verification must name who reported it and "
                    "what that report was based on"), ""
        try:
            want = float(rec.get("close"))
        except Exception:
            return "the verified-jump record cannot be read", ""
        if abs(cl - want) > max(0.02, want * 0.005):
            return ("the verified-jump record disagrees with the vendor "
                    f"(recorded {want}, vendor {cl})"), ""
        why = str(rec.get("reason") or "")
        # 2026-11-27: the reason states the MARKET FACTS only. If it also
        # claims a verification of its own, the record makes a claim the
        # fields do not back - two statements about who checked what is the
        # exact failure this record exists to prevent.
        for w in _VERIFICATION_WORDS:
            if w in why:
                return ("the record's reason claims a verification of its own "
                        f"(found '{w}'); state the market facts only - who "
                        "verified it and where that verification came from "
                        "are published from the record's fields"), ""
        if not why:
            return "the verified-jump record states no reason", ""
        # 2026-11-27: the provenance is BUILT from the record's fields, not
        # from its prose, so it cannot be edited into a different claim than
        # the record makes. Two roles, named separately: who REPORTED the
        # facts in the session, and who actually VERIFIED them. The pipeline
        # says what it checked on its own - usually the PRICE, against a
        # second source and the previous close - and never claims to have
        # re-checked a story.
        parts = [f"核實來源：{src}"]
        if rep:
            parts.append(f"報名人：{rep}" + (f" {rep_at}" if rep_at else "")
                         + f"（{rep_basis}）")
        parts.append(f"實際核實：{who}" + (f" {when}" if when else ""))
        indep = bool(rec.get("price_independently_verified_by_pipeline"))
        parts.append(str(rec.get("pipeline_checked") or "").strip()
                     or ("pipeline 已獨立重驗價格" if indep
                         else "pipeline 未獨立重驗價格"))
        prov = "（" + "；".join(p for p in parts if p) + "）"
        why = why.rstrip().rstrip("。") + "。" + prov
        if continuity:
            return "accepted", (why + "；新 bar 低位 " + str(lo) + " 觸及前收 "
                                + str(prev_close) + "，session 連續")
        return "accepted", (why + "；人手核實嘅真升幅（新 bar 範圍唔含前收，屬跳空）")
    if continuity and coherent and vol > 0:
        return "accepted", ("新 bar 範圍含前收 " + str(prev_close) + "（低位 "
                            + str(lo) + "）且有成交 — 同一隻股嘅真 session")
    if continuity and coherent:
        return ("continuity holds but the bar has no turnover - needs a "
                "verified-jump record"), ""
    return ("no continuity and no verified-jump record "
            f"(low {lo} vs prev close {prev_close})"), ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", required=True, help="target session YYYY-MM-DD")
    # The three markets do not share a calendar, and one date across all three
    # is the same defect update_ohlc.py documents: it stamps a session that
    # may not have happened on a market that has not opened yet.
    ap.add_argument("--asof-hk")
    ap.add_argument("--asof-us")
    ap.add_argument("--asof-jp")
    ap.add_argument("--markets", default="hk")
    ap.add_argument("--tickers", help="comma list to limit the run")
    ap.add_argument("--dry-run", action="store_true")
    # 2026-11-27: Futu allows 60 history requests per 30 seconds. One request
    # per ticker with no pacing walks straight into that limit and loses the
    # rest of the market - 399 refusals in one run on 2026-11-27. The pause
    # keeps the run inside the window instead of failing most of it, so a
    # refresh can finish the tail on its own.
    ap.add_argument("--batch-size", type=int, default=25,
                    help="requests between pauses (Futu allows 60 per 30s)")
    ap.add_argument("--pause", type=int, default=20,
                    help="seconds to pause between batches")
    ap.add_argument("--check-floor", action="store_true",
                    help="judge each market on the FINAL state of its series "
                         "and refuse below the floor - run this on the LAST "
                         "pass, not the first")
    a = ap.parse_args()

    only = {t.strip() for t in a.tickers.split(",")} if a.tickers else None

    # OpenD not running does not raise — OpenQuoteContext() BLOCKS, and a
    # blocked refresh is a site that never updates again. Check the port
    # first and skip the step out loud.
    import socket
    probe = socket.socket()
    probe.settimeout(2)
    try:
        probe.connect(("127.0.0.1", 11111))
    except OSError:
        print("Futu OpenD is not listening on 127.0.0.1:11111 — "
              "skipping the tail fill (nothing is blocked, no file is touched)")
        return 0
    finally:
        probe.close()

    from futu import OpenQuoteContext
    ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
    # config/, not data/: data/ is gitignored, and a provenance record that
    # only exists on one machine cannot be checked by the next one. The
    # published payload carries a data_source label, and that label has to be
    # reproducible from the repo.
    manifest_path = REPO / "config" / "ohlc_tail_futu.json"
    try:
        manifest = {}
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}

        patched, skipped, refused, rejected = [], [], [], []
        quarantined: list = []
        import time
        n_req = 0
        for mkt in [m.strip() for m in a.markets.split(",") if m.strip()]:
            mkt_asof = getattr(a, f"asof_{mkt}", None) or a.asof
            upath, out_dir = markets()[mkt]
            pub = published_stems(mkt)
            for tk, safe in universe_for(mkt):
                if only and tk not in only:
                    continue
                if pub is not None and safe not in pub:
                    continue
                path = out_dir / f"{safe}_ohlc.json"
                rows = read_series(path)
                if not rows:
                    continue
                stored_last = rows[-1]["date"]
                if stored_last >= mkt_asof:
                    skipped.append((tk, f"already at {stored_last}"))
                    continue

                # daily_sr.normalize_ticker is the one place that knows how
                # a published ticker maps to a Futu code: 02800.HK -> HK.02800
                # (5 digits, padded) and AAPL -> US.AAPL.
                try:
                    from daily_sr import normalize_ticker
                    futu_code = normalize_ticker(tk)[0]
                except Exception as e:
                    refused.append((tk, f"cannot map to a Futu code: {e}"))
                    continue
                # Futu allows 60 history requests per 30 seconds. The pause
                # keeps this run inside the window; without it most of the
                # market is lost to the rate limiter.
                n_req += 1
                if a.batch_size > 0 and n_req % a.batch_size == 0:
                    time.sleep(a.pause)
                try:
                    bars, bad_bars = futu_daily(ctx, futu_code, stored_last, mkt_asof)
                except Exception as e:
                    refused.append((tk, f"fetch failed: {type(e).__name__} {e}"))
                    continue
                for bad in bad_bars:
                    rejected.append((tk, f"{bad['date']}: {bad['why']}"))
                    quarantined.append({"ticker": tk, "date": bad["date"],
                                        "why": bad["why"], "source": "futu",
                                        "surface": "series"})

                by_date = {b["date"]: b for b in bars}
                overlap = by_date.get(stored_last)
                if overlap is None:
                    refused.append((tk, f"futu has no bar for the stored session "
                                        f"{stored_last}; cannot prove the basis"))
                    continue
                ok, why = basis_ok(float(rows[-1]["close"]), overlap["close"])
                if not ok:
                    refused.append((tk, f"basis mismatch on {stored_last}: {why}"))
                    continue

                new_bars = [b for b in bars if stored_last < b["date"] <= mkt_asof]
                if not new_bars:
                    refused.append((tk, f"futu has no bar after {stored_last} up to {a.asof}"))
                    continue

                # Second gate, on the bars that are about to be written. The
                # fetch already rejects a row with no price; this one exists so
                # that a future change to the fetch cannot reintroduce it at
                # the point where the write happens.
                for b in new_bars:
                    ok_b, why_b = _bar_is_valid(b)
                    if not ok_b:
                        refused.append((tk, f"refusing to write an invalid bar "
                                            f"for {b['date']}: {why_b}"))
                        new_bars = []
                        break
                if not new_bars:
                    continue

                prev_close = float(rows[-1]["close"])
                jump = (new_bars[0]["close"] - prev_close) / prev_close * 100
                if abs(jump) > MAX_JUMP_PCT:
                    state, why = judge_big_move(mkt, safe, new_bars[0], prev_close)
                    if state != "accepted":
                        refused.append((tk, f"first new bar moves {jump:+.1f}% from the stored "
                                            f"close {prev_close} — refusing ({state})"))
                        continue
                    print(f"  ! {tk}: {jump:+.1f}% move ACCEPTED — {why}")
                if abs(jump) > WARN_JUMP_PCT:
                    print(f"  ! {tk}: first new bar moves {jump:+.1f}% (check)")

                merged = {b["date"]: b for b in rows}
                merged.update({b["date"]: b for b in new_bars})
                out_rows = [merged[d] for d in sorted(merged)]
                out_rows = [{**r, **{c: (round(float(r[c]), 4) if c in PRICE_COLS
                                        else int(float(r[c])))
                                     for c in PRICE_COLS + ("volume",) if c in r}}
                             for r in out_rows]
                if not a.dry_run:
                    path.write_text(json.dumps(out_rows, separators=(",", ":")),
                                    encoding="utf-8")
                    manifest[f"{mkt}:{safe}"] = {
                        "ticker": tk, "market": mkt, "session": new_bars[-1]["date"],
                        "source": "futu", "autype": "NONE",
                        "basis_check": why, "bars_added": len(new_bars),
                        "stored_last_before": stored_last,
                    }
                patched.append((tk, stored_last, new_bars[-1]["date"],
                                len(new_bars), len(out_rows)))

        if not a.dry_run:
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False),
                                     encoding="utf-8")
    finally:
        ctx.close()

    ohlc_guard.record(quarantined)
    print(f"\nfilled={len(patched)} already_current={len(skipped)} "
          f"refused={len(refused)} rejected_rows={len(rejected)}")
    for tk, old, new, nb, total in patched:
        print(f"  ✓ {tk}: {old} -> {new} (+{nb} bar(s), {total} bars total)")
    for tk, why in refused:
        print(f"  ✗ {tk}: {why}")
    for tk, why in rejected:
        print(f"  ⚠ {tk}: dropped a vendor row — {why}")
    if a.dry_run:
        print("\n(dry run — nothing written)")
    # ---- the floor, judged on the FINAL state of the series ---------------
    # The refresh step refuses a market it could not fetch; this one refuses
    # a market the tail fill could not complete. Same floor, same question -
    # would the page publish mostly-stale bars? - asked AFTER the session was
    # filled instead of before. Only the published universe counts: a name
    # with no page is not a published surface.
    if a.check_floor:
        try:
            from update_ohlc import MIN_OK_RATE
        except Exception:
            MIN_OK_RATE = 0.9
        floor_bad = []
        for mkt in [m.strip() for m in a.markets.split(",") if m.strip()]:
            mkt_asof = getattr(a, f"asof_{mkt}", None) or a.asof
            upath, out_dir = markets()[mkt]
            pub = published_stems(mkt)
            at = tot = 0
            behind = []
            for tk, safe in universe_for(mkt):
                if pub is not None and safe not in pub:
                    continue
                rows = read_series(out_dir / f"{safe}_ohlc.json")
                if not rows:
                    continue
                tot += 1
                if rows[-1]["date"] >= mkt_asof:
                    at += 1
                else:
                    behind.append(f"{tk}({rows[-1]['date']})")
            if not tot:
                continue
            rate = at / tot
            print(f"  floor {mkt}: {at}/{tot} published series at {mkt_asof} ({rate:.1%})")
            if rate < MIN_OK_RATE:
                floor_bad.append((mkt, at, tot, rate, behind[:8]))
        if floor_bad:
            for mkt, at, tot, rate, behind in floor_bad:
                print(f"  X {mkt}: only {at}/{tot} published series reached their "
                      f"target session ({rate:.0%}) - below the {MIN_OK_RATE:.0%} "
                      f"floor; that market would publish mostly-stale bars")
                print(f"    behind: {', '.join(behind)}")
            return 1
        print("  floor: every published market reached its target session")
    return 0


if __name__ == "__main__":
    sys.exit(main())
