#!/usr/bin/env python3
"""build_insights_index.py — stamp insights.html with real index levels.

2026-10-02 SEO/GEO audit: /insights.html carried "HSI 18,420 / USD-JPY 142.8"
as static text written on 2026-09-03. Real HSI closed 24,613 and USD/JPY
157.95, so the page contradicted the site's own "zero LLM hallucination"
claim by ~25%.

This does NOT rewrite the analysis. The 2026-09-03 narrative is dated in
place, and a generated index strip is injected above it with the actual
closes, their as-of date, and the source. If yfinance is unavailable the
strip says so rather than showing a stale or invented number.
"""
from __future__ import annotations
import re
from datetime import date
from pathlib import Path

PUB = Path(__file__).resolve().parent.parent / "public"
PAGE = PUB / "insights.html"
MARK_START = "<!-- INDEX_SNAPSHOT:START -->"
MARK_END = "<!-- INDEX_SNAPSHOT:END -->"
NARRATIVE_OLD = "September 3rd"
NARRATIVE_NEW = "2026-09-03"

# yfinance Ticker -> display label -> market key.
# The market key is the market whose T-1 the card must not fall behind, so a
# card can say so instead of quietly quoting an older session. "fx" is not a
# market - it has no session of its own and is never lag-checked.
SERIES = [
    ("^HSI", "HSI 恒生指數", "hk"),
    # 2026-11-27: the HK home market, two indices deeper. Futu carries both
    # and each one MATCHES Yahoo on the session they share - ^HSCE 7,384.94
    # and HSTECH.HK 3,417.38 - so the same basis test the HSI card uses
    # applies unchanged. (Yahoo's HSTECH.HK carries only the newest bar,
    # which is why it needs no fallback today; if it ever lags, the overlap
    # session is simply the last one Yahoo has.)
    ("^HSCE", "HSCEI 國企指數", "hk"),
    ("HSTECH.HK", "HSTECH 恒生科技指數", "hk"),
    ("^GSPC", "S&P 500", "us"),
    ("^N225", "Nikkei 日經", "jp"),
    ("JPY=X", "USD/JPY", "fx"),
]

# 2026-11-27: Yahoo answers the newest HK session with a ROW whose close is
# NULL, so ^HSI's last settled close was a whole session behind the site's
# data - the reader saw HSI 21,966 (the 25th) beside signals computed from
# the 26th. Futu has the settled close (HK.800000), and its close for the
# OVERLAP session matches Yahoo's to the point, so the two are the same index
# on the same basis - the same test the tail fill uses on a stock.
#
# 2026-11-27: Futu also carries the two HK sub-indices, and both clear the
# same basis test against Yahoo (HSCEI: 7,384.94 on the 25th; HSTECH:
# 3,417.38 on the 26th), so the HK home market is three indices deep.
# Futu does NOT carry the Nikkei ("未知股票 N225", and JP.NI225 is unknown
# too) and does not support the US indices at all ("暫不支援美股指數", and
# US.SPX / US.DJI / US.IXIC are all unknown), so those keep Yahoo's close
# AND their own date, and the card says which vendor it came from.
FUTU_INDEX = {
    "^HSI": ("HK.800000", "hk"),
    "^HSCE": ("HK.800100", "hk"),
    "HSTECH.HK": ("HK.800700", "hk"),
}

# 2026-10-05: FX is not an exchange series. Yahoo returns a JPY=X bar dated
# 2026-10-04 — a Sunday, because the FX week opens Sunday evening UTC. Three
# equity indices all closed 2026-10-02 while this one bar said 10-04, and
# because `asof` was reassigned every loop iteration the strip footer printed
# "最後更新 2026-10-04" on a day no market traded. Drop weekend FX bars so the
# page quotes a real session, and derive the strip date from the equity
# indices rather than from whichever series happened to be fetched last.
FX_SYMBOLS = {"JPY=X"}


def lag_note(day: str | None, target: str | None) -> str:
    """How the quoted session compares with the market's own published session.

    Both directions matter. A card that quotes an OLDER session than the
    market it describes is the defect this whole change exists to remove. A
    card that quotes a NEWER one means the market closed a session the
    site's data has not caught up with yet - also worth saying, because the
    reader is looking at an index and signals side by side.
    """
    if not day or not target:
        return ""
    if day < target:
        return " · 慢於本站數據"
    if day > target:
        return " · 快於本站數據"
    return ""


def futu_index_bars(code: str, from_day: str, to_day: str) -> list[dict]:
    """Futu's daily closes for an index code: [{"date","close"}], oldest first.

    Returns [] on any failure - a missing second vendor is not a reason to
    break the build, it is a reason to keep the first vendor's number.
    """
    try:
        import socket
        from datetime import date as _date, timedelta as _td
        probe = socket.socket()
        probe.settimeout(2)
        try:
            probe.connect(("127.0.0.1", 11111))
        finally:
            probe.close()
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fill_ohlc_tail_futu import futu_daily
        from futu import OpenQuoteContext
        start = (_date.fromisoformat(from_day) - _td(days=14)).isoformat()
        ctx = OpenQuoteContext(host="127.0.0.1", port=11111)
        try:
            bars, _bad = futu_daily(ctx, code, start, to_day)
        finally:
            ctx.close()
        out = []
        for b in bars:
            try:
                out.append({"date": str(b["date"]), "close": float(b["close"])})
            except Exception:
                continue
        out.sort(key=lambda x: x["date"])
        return out
    except Exception:
        return []


def basis_verified_index_close(code: str, y_day: str, y_close: float,
                               target_day: str):
    """Futu's newest close for an index - but only if the two vendors agree on
    the session they SHARE.

    2026-11-27: the first version compared Futu's NEWEST bar against Yahoo's
    OLDER bar. The diff was then the day's move (260.87 points on the HSI),
    the tolerance was 10.98, and the check always failed - so the fallback was
    dead code and the strip stayed a session behind the site's own data.

    A basis has to be tested where two series overlap. Futu's bar dated
    y_day must equal Yahoo's close for y_day; only then is Futu's newer bar
    accepted as the same index on the same basis.

    Returns (close, day) or None.
    """
    bars = futu_index_bars(code, y_day, target_day)
    if not bars:
        return None
    overlap = next((b for b in bars if b["date"] == y_day), None)
    if overlap is None:
        return None
    if abs(overlap["close"] - y_close) > max(0.5, abs(y_close) * 0.0005):
        return None
    newest = bars[-1]
    if newest["date"] <= y_day:
        return None
    return float(newest["close"]), str(newest["date"])


def bars_at_or_before(d, target):
    """The bars of sessions the market has actually CLOSED.

    2026-11-27. The vendor publishes an IN-PROGRESS bar for the session
    that is still running: the US half-day session of 2026-11-27 was already
    quoted at 10:49 ET, with the US market's own last close still at the
    25th (the 26th was Thanksgiving). The target IS the market's last
    CLOSED session, so a bar dated after it is the last trade of a session
    that has not finished - not a close. Quoting it as 收市 publishes an
    unsettled price right next to settled signals.

    No target (the FX card has no market session) means no filter.
    """
    if not target:
        return d
    return d[[ts.strftime("%Y-%m-%d") <= target for ts in d.index]]


def fetch(targets):
    import yfinance as yf
    import pandas as pd

    out = []
    equity_days = []
    for sym, label, mkt in SERIES:
        y_close = None
        y_day = None
        target = targets.get(mkt)
        try:
            d = yf.Ticker(sym).history(period="1mo", auto_adjust=True)
            if d is None or d.empty:
                continue
            d.index = pd.to_datetime(d.index).tz_localize(None)
            if sym in FX_SYMBOLS:
                d = d[[ts.weekday() < 5 for ts in d.index]]
                if d.empty:
                    continue
            # 2026-11-27: Yahoo sometimes answers with a row whose close is
            # NULL. Taking the last row blindly published "nan" as an index
            # level, so unusable rows are dropped and the last SETTLED close
            # wins.
            d = d[d["Close"].notna()]
            if d.empty:
                continue
            # 2026-11-27: and the vendor publishes an in-progress bar for the
            # session that is still running. See bars_at_or_before().
            d = bars_at_or_before(d, target)
            if d.empty:
                continue
            row = d.iloc[-1]
            y_day = d.index[-1].strftime("%Y-%m-%d")
            y_close = float(row["Close"])
        except Exception:
            continue
        close, day, src = y_close, y_day, "Yahoo Finance"
        code = FUTU_INDEX.get(sym)
        if code and target and y_day < target:
            got = basis_verified_index_close(code[0], y_day, y_close, target)
            if got:
                close, day, src = got[0], got[1], "Futu"
        out.append({
            "label": label, "val": close, "day": day, "src": src,
            "target": target, "lag": lag_note(day, target),
        })
        if sym not in FX_SYMBOLS:
            equity_days.append(day)
    # The strip date is the NEWEST session quoted, not the most common one.
    # The three markets have three calendars; the most common session was
    # the one two vendors agreed on, which left the freshest card looking
    # like it lagged the page. Every card carries its own date anyway.
    asof = max(equity_days) if equity_days else None
    return out, asof


def build_strip(rows, asof) -> str:
    if not rows:
        return (
            f'{MARK_START}\n<div class="index-strip">'
            "<strong>指數水平未能取得</strong>（數據源暫時不可用，"
            "為免顯示過時或臆造數字，此處留空）。</div>\n" + MARK_END
        )
    cards = []
    for r in rows:
        label, val, day, src = r["label"], r["val"], r["day"], r["src"]
        if label == "USD/JPY":
            shown = f"{val:,.1f}"
        else:
            shown = f"{val:,.0f}"
        # A card that does not quote the market's own session has to say
        # so. The reader must never see a stale index sitting next to fresher
        # signals and read it as current.
        lag = r.get("lag") or ""
        cards.append(
            f'<div class="idx-card"><div class="idx-name">{label}</div>'
            f'<div class="idx-val">{shown}</div>'
            f'<div class="idx-asof">{day} 收市'
            + (f' · {src}' if src != "Yahoo Finance" else "")
            + lag
            + '</div></div>'
        )
    return (
        f"{MARK_START}\n"
        '<div class="index-strip" style="margin:16px 0;padding:14px 16px;'
        'border:1px solid var(--border);border-radius:8px">'
        '<div style="font-size:0.8rem;letter-spacing:0.08em;text-transform:uppercase;'
        'opacity:0.6;margin-bottom:10px">指數收市（自動生成）</div>'
        '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px">'
        + "".join(cards)
        + "</div>"
        f'<div style="font-size:0.72rem;opacity:0.55;margin-top:10px">'
        f"數據源 {' · '.join(sorted({r['src'] for r in rows}))} · 最後更新 {asof} · 每次 build 自動重取</div>"
        "</div>\n" + MARK_END
    )


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof-hk")
    ap.add_argument("--asof-us")
    ap.add_argument("--asof-jp")
    args = ap.parse_args()
    targets = {"hk": args.asof_hk, "us": args.asof_us, "jp": args.asof_jp}
    if not PAGE.exists():
        print("insights.html not found, skip")
        return
    html = PAGE.read_text(encoding="utf-8", errors="ignore")

    rows, asof = fetch(targets)
    # 2026-10-05: fail loudly rather than publish a non-trading day. A weekend
    # asof means an upstream series leaked an FX/Future-session bar into an
    # equity label again — the exact failure this strip was built to prevent.
    if asof:
        _d = date.fromisoformat(asof)
        if _d.weekday() >= 5:
            print(f"! refusing to stamp a non-trading day: asof={asof} "
                  f"({_d.strftime('%A')}). Strip written without a date.")
            asof = None
    strip = build_strip(rows, asof)

    if MARK_START in html:
        html = re.sub(
            re.escape(MARK_START) + r".*?" + re.escape(MARK_END),
            lambda _m: strip,
            html,
            flags=re.S,
        )
    else:
        # inject right after the first <h1
        m = re.search(r"</h1>", html)
        if m:
            html = html[: m.end()] + "\n" + strip + "\n" + html[m.end():]

    # date-stamp the narrative so it cannot be read as current
    if NARRATIVE_OLD in html:
        html = html.replace(NARRATIVE_OLD, NARRATIVE_NEW, 1)
        html = html.replace(
            "directional move is likely within 3–5 sessions",
            "directional move was likely within 3–5 sessions (以下為 "
            + NARRATIVE_NEW
            + " 收市時點之記錄，非當前市況)",
            1,
        )

    PAGE.write_text(html, encoding="utf-8")
    n = len(rows)
    print(f"insights.html: index strip with {n} series, asof={asof}" if n
          else "insights.html: index strip written (no data available)")


if __name__ == "__main__":
    main()
