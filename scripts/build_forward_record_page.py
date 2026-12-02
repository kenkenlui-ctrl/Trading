#!/usr/bin/env python3
"""build_forward_record_page.py — the page that publishes the FORWARD RECORD.

WHY
    Every number the site publishes about v2 came from a backtest, and the
    fill-rate measurement then showed that the biggest number of all rested
    on a fill assumption nobody can execute. A backtest cannot settle its
    own construction, so the site started recording what it publishes and
    scoring it against what the market actually did next.

    This page publishes that record. It is the same pattern as
    /research/selection-dead/, /research/negative-results/ and
    /research/fill-rate/: a directory page, every figure READ from the
    artifact, no figure literals in this file. If the artifact is missing,
    or a key moves, the load raises and the page cannot be built with a
    plausible-looking placeholder.

WHAT THIS PAGE DOES NOT DO
    It does not publish a result. A cohort that has been scored for one
    session cannot say anything about an annual return, and this page says
    so in its own words rather than leaving the reader to work it out. It
    does not change a single published figure, and it does not touch the
    production forward scorer: that feature stays off.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import honest_results as H  # noqa: E402
from build_honest_results_page import esc, table  # noqa: E402

REPO = pathlib.Path("/Users/kenken/dev/dsa-hk")

OUT = REPO / "public" / "research" / "forward-record" / "index.html"

TITLE = "前瞻記錄 · Forward Record · 研究記錄 · Leeks Terminal"
DESC = ("由 2026-11-23 開始，網站記低自己發佈過嘅計劃，用之後嘅真實市場數據評分："
        "同一批 cohort、同一個 entry session，現行規則同可執行版兩條臂並排。"
        "全部數字由 artifact JSON 讀出。")
CANONICAL = "https://www.win9you.com/research/forward-record/"

MKT_LABEL = {"us200": "美股 US200", "jp200": "日股 JP200"}

ARM_LABEL = {"shipped": "shipped（現行規則）",
             "implementable": "implementable（可執行版）"}

STATE_ZH = {
    "PENDING": "未評分（仲未有 session 收市）",
    "PARTIAL": "部分評分（仲有未平倉）",
    "COMPLETE": "已評分完成",
}

# The method keys, in the order they are explained on the page. The Chinese
# label says what the item MEANS; the artifact's own English string is
# printed beside it, so a reader can check the wording against the source
# instead of taking this page's translation on trust.
METHOD_ORDER = (
    ("plan", "計劃點樣留低"),
    ("entry_session", "entry session 係邊一日"),
    ("shipped", "shipped 臂嘅成交條件"),
    ("implementable", "implementable 臂嘅成交條件"),
    ("shared_decision", "點解兩條臂嘅差就係選擇效應"),
    ("cost", "成本點計"),
    ("source", "用邊個引擎"),
    ("not_a_backtest", "點解呢個唔係回測"),
)


def _num(v):
    if v is None:
        return "—"
    return f"{int(v):,}"


def _pct(v, digits=3):
    if v is None:
        return "—"
    return f"{float(v):.{digits}f}%"


def _pp(v, digits=3):
    if v is None:
        return "—"
    return f"{float(v):+.{digits}f}"


def _num1(v):
    if v is None:
        return "—"
    return f"{float(v):,.2f}"


def _date(v):
    """An artifact timestamp as a Hong Kong date (shared helper, so this
    page and the fill-rate page cannot disagree about the same artifact).
    """
    if not v:
        return "（未有）"
    return H.hkt_date(v)


def _hkt_stamp(v) -> str:
    """An artifact timestamp as a Hong Kong date AND time.

    The date alone is not enough for this page. The question the forward
    record has to answer is whether a plan existed before the session it
    trades on, and that is a question about hours, not about days.
    """
    if not v:
        return "（未有）"
    try:
        import datetime as _dt
        t = str(v).replace("Z", "+00:00")
        d = _dt.datetime.fromisoformat(t)
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        hk = d.astimezone(_dt.timezone(_dt.timedelta(hours=8)))
        return hk.strftime("%Y-%m-%d %H:%M HKT")
    except Exception:
        return str(v)


def _frozen_after_entry(c: dict) -> bool:
    """Was the plan frozen AFTER the session it trades on had closed?

    The record cannot see when the site went live, so it cannot promise a
    reader could have taken the plan on its entry session. What it CAN show
    is when the plan file was frozen. If that is a later DAY than the entry
    session, the entry session had already closed before the plan existed,
    and the fill the record scores is a fill nobody could have taken. That
    case is stated on the page instead of being left for a reader to notice.
    """
    frozen = str(c.get("registered_at") or "")[:10]
    entry = str(c.get("entry_session") or "")[:10]
    return bool(frozen and entry and frozen > entry)


def build_body() -> str:
    fw = H.forward_record()
    cohorts = fw.get("cohorts") or []
    totals = fw.get("totals") or {}
    gaps = fw.get("gaps") or {}
    method = fw.get("method") or {}

    last_updated = _date(fw.get("generated_at"))
    started = _date(fw.get("started_at"))

    p = []
    A = p.append

    A('<p class="dim">研究記錄 · 前瞻記錄 · 全部數字由 artifact JSON 讀出</p>')
    A("<h1>由今日開始，記低自己發佈過嘅計劃</h1>")
    A("<p>網站之前每一個關於 v2 嘅數字，都來自回測。而填單率嗰頁已經講明："
      "最大嗰個差異其實唔係選股，係<b>入場成交</b> —— "
      "一個回測分唔到嘅問題，因為回測就係被質疑嗰個嘢。</p>")
    A("<p>所以呢頁做嘅係一件好樸素嘅事：<b>網站每發佈一批計劃，就留低一份逐字副本；"
      "之後用真實市場數據評分。</b>同一批 cohort、同一個 entry session，"
      "<b>現行規則同可執行版兩條臂並排計</b> —— "
      "如果現行規則真係有優勢，佢會喺前瞻顯示出來；"
      "如果冇，差距就係 construction 造出嚟嘅。</p>")

    # ---- 結論先講 -------------------------------------------------------
    A('<div class="info-card" style="border-left:3px solid var(--blue);margin:16px 0">')
    A("<h3>三個承諾</h3><ul class='md-bullets'>")
    A("<li><b>每個 session 都記。</b>每個發佈過嘅計劃 session，"
      "第一次見到嗰日就抄一份逐字副本落 <code>plans/</code>；"
      "之後網站再發佈唔同計劃，都唔會改到嗰一份。</li>")
    A("<li><b>兩條臂同一個 cohort、同一個 entry session。</b>"
      "兩條臂共用同一個 fill decision，所以佢哋嘅差就係 close-hold 嘅選擇效應，"
      "唔會混入第二樣嘢。</li>")
    A("<li><b>中間一個洞都公開。</b>如果網站發佈咗一個 session、"
      "但記錄未登記，呢個狀態會大聲講出嚟，唔會靜靜哋漏咗一個 session。</li>")
    A("</ul>")
    A("</div>")

    # ---- 一、狀態 --------------------------------------------------------
    A("<h2>一、而家去到邊</h2>")
    judged = totals.get("n_judged")
    rows = [
        ["cohort 數", _num(len(cohorts)), "個已登記嘅發佈 session"],
        ["已登記計劃", _num(totals.get("n_plans")), "個計劃（同一批計劃，兩條臂）"],
        ["已評分", _num(judged), "個計劃（entry session 已經有市場數據）"],
        ["shipped 成交", _num(totals.get("n_filled_shipped")), "個"],
        ["implementable 成交", _num(totals.get("n_filled_implementable")), "個"],
    ]
    A(table(["項目", "數", "意思"], rows))
    if not judged:
        A('<div class="info-card" style="border-left:3px solid var(--amber, #d97706);'
          'margin:16px 0">')
        A("<p><b>而家仲未有數。</b>記錄由 "
          + esc(started) + " 開始，第一批 cohort 嘅 entry session "
          "仲未收市，所以上面每一個數都係 0 —— "
          "呢個係<b>記錄嘅開始，唔係結果</b>。"
          "一個只行咗一個 session 嘅 cohort，講唔到年化回報，"
          "所以呢頁唔會擺任何回報數字出嚟。</p>")
        A("</div>")
    else:
        A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          "已評分嘅計劃會按兩條臂分開報：同一批 cohort，"
          "同一個 entry session，只有成交條件同離場規則唔同。</p>")

    # ---- 二、兩條臂 ------------------------------------------------------
    A("<h2>二、兩條臂</h2>")
    A("<p>「收市企穩 S1 先算成交」呢條規則，睇落係一個確認。"
      "但填單率嗰頁量到，佢真正做嘅嘢係<b>揀走一批單</b>，"
      "而嗰批單喺回測入面平均係蝕嘅。掛咗嘅限價單係唔可以攞返，"
      "所以呢條規則喺實盤入面，等於一個<b>冇人做到嘅規則</b>。</p>")
    A("<p>前瞻記錄就係分得清呢件事嘅唯一方法 —— 兩條臂行同一批計劃：</p>")
    A(table(["臂", "成交條件", "之後"],
            [["shipped（現行規則）",
              "entry session 開市價要高過 S1、全日要掂到 S1、收市要企穩 S1",
              "跟 published stop，或者第 10 個 session 收市離場"],
             ["implementable（可執行版）",
              "entry session 開市價要高過 S1、全日掂到 S1 就當成交",
              "收市企唔穩就當日收市走人；企得穩就跟 shipped 一樣"]]))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'兩條臂共用同一個 fill decision，所以佢哋嘅差就係 close-hold 嘅選擇效應本身。'
      f'<br>成本：用網站自己嘅成本模型 —— '
      f'<code>{esc(method.get("cost", ""))}</code></p>')

    # ---- 三、每個 cohort -------------------------------------------------
    A("<h2>三、每個 cohort</h2>")
    if cohorts:
        rows = []
        for c in cohorts:
            for arm in ("shipped", "implementable"):
                s = (c.get("arms") or {}).get(arm) or {}
                rows.append([
                    _date(c.get("plan_session")),
                    ARM_LABEL[arm],
                    _num(s.get("n_plans")),
                    _num(s.get("n_judged")),
                    _num(s.get("n_filled")),
                    _pct(s.get("fill_rate_pct")),
                    _pp(s.get("avg_net_pct")),
                    _pct(s.get("win_pct"), 2),
                ])
        A(table(["plan session", "臂", "計劃", "已評分", "成交", "成交率",
                 "平均每單淨 %", "勝率"], rows))
        A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          '成交率喺 cohort 未有任何一個 session 被評分之前係「—」，唔係 0% —— '
          '一個未睇過嘅分母唔係一個零。</p>')
        for c in cohorts:
            frozen = _hkt_stamp(c.get("registered_at"))
            A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
              f'cohort {_date(c.get("plan_session"))}：'
              f'共 {_num(c.get("n_signals"))} 個計劃（'
              + "、".join(f"{MKT_LABEL.get(k, k)} {v}"
                         for k, v in sorted((c.get("n_by_market") or {}).items()))
              + f'），entry session {_date(c.get("entry_session"))}，'
              f'狀態 <b>{esc(STATE_ZH.get(c.get("state"), c.get("state")))}</b>，'
              f'計劃抄低時間 {esc(frozen)}。'
              f'</p>')
            if _frozen_after_entry(c):
                A('<p style="font-size:.85rem;color:#ef4444;max-width:74ch">'
                  f'<b>注意：</b>呢個 cohort 嘅計劃係喺 entry session '
                  f'{_date(c.get("entry_session"))} 收市之後先抄低'
                  f'（{esc(frozen)}），所以佢記錄低嘅入場，'
                  f'冇人喺嗰個 session 做得到。</p>')
        A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          '呢個 cohort 嘅計劃數，就係網站當日 publish 咗嘅訊號數。呢個係'
          '<b>每日 live 數字</b> —— universe 或者 screen 結果一變就會郁；'
          '而本頁引用嘅績效數字（成交率、每單淨、選擇效應）係 frozen artifact，'
          '唔會郁。兩者唔好撈埋一齊講。</p>')
    else:
        A("<p>仲未有 cohort 登記。</p>")

    # ---- 四、close-hold 揀走嗰批 -----------------------------------------
    A("<h2>四、close-hold 揀走咗嗰批，喺前瞻入面係賺定蝕</h2>")
    A("<p>呢個係整個記錄最關鍵嗰個數。回測話揀走嗰批平均蝕，"
      "但回測唔夠。呢度係同一批計劃、同一個 entry session、"
      "同一個 fill decision：shipped 保留嗰批，同 implementable 多收嗰批，"
      "兩者嘅差就係 close-hold 嘅選擇效應。</p>")
    if cohorts:
        rows = []
        for c in cohorts:
            g = c.get("arm_gap") or {}
            rows.append([
                _date(c.get("plan_session")),
                _num(g.get("n_shipped_closed")),
                _pp(g.get("shipped_avg_net_pct")),
                _num(g.get("n_extra_closed")),
                _pp(g.get("extra_avg_net_pct")),
                _pp(g.get("implementable_avg_net_pct")),
                _pp(g.get("selection_effect_pp")),
            ])
        A(table(["cohort", "shipped 保留（單）", "平均每單淨 %",
                 "被揀走（單）", "平均每單淨 %", "implementable 平均每單淨 %",
                 "選擇效應 (pp/單)"], rows))
        A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          f'被揀走嗰批 = 觸及過 S1 但收市企唔穩嗰啲 session —— '
          f'同一個入場價、同一個止損、同一個 session，淨係收市唔同。'
          f'<br>原文：{esc((cohorts[0].get("arm_gap") or {}).get("note", ""))}'
          f'</p>')

    # ---- 五、覆蓋度 ------------------------------------------------------
    A("<h2>五、覆蓋度：每個 session 都喺入面</h2>")
    A("<p>一個前瞻記錄最易死嘅地方，係中間漏咗一兩個 session —— "
      "漏咗嘅通常就係難睇嗰啲。所以呢個狀態係公開嘅，唔係內部檢查。</p>")
    rows = [
        ["網站呢一版嘅計劃 session", _date(gaps.get("published_session"))],
        ["記錄已註冊到", _date(gaps.get("newest_registered"))],
        ["有冇未登記嘅 session", "有" if gaps.get("missing") else "冇"],
    ]
    A(table(["項目", "值"], rows))
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '「網站呢一版」指你而家睇緊嘅呢個版本嘅計劃檔，唔係「已經上咗線」嘅意思 —— '
      '呢一版同呢頁係同一次部署，兩者一定一致。記錄喺第一次見到一個 session 嗰日，'
      '就抄低咗嗰份計劃嘅逐字副本（<code>plans/&lt;session&gt;.json</code>），'
      '所以記錄評分嘅係嗰日 publish 咗嗰一份，唔係網站日後再 publish 嘅另一份。</p>')
    if gaps.get("missing"):
        A('<div class="info-card" style="border-left:3px solid var(--red, #ef4444);'
          'margin:16px 0">')
        A("<p><b>有一個 session 未登記。</b>網站呢一版嘅計劃 session 係 "
          + esc(str(gaps.get("published_session") or ""))
          + "，但記錄註冊到 "
          + esc(str(gaps.get("newest_registered") or ""))
          + " 為止。呢個洞會一直公開住，直到補登為止。</p>")
        A("</div>")
    else:
        A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          f'記錄開始之後，記錄見到嘅每一個 session，都有一份逐字副本喺入面。'
          f'<br>原文：{esc(gaps.get("note", ""))}</p>')
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '每個 cohort 嘅「計劃抄低時間」係記錄第一次見到嗰個 session 就抄低計劃副本'
      '嘅時間，<b>唔係網站上線嘅時間</b> —— 網站上線係之後嗰次部署，兩個時間可以'
      '隔好耐。網站呢一版嘅時間就係頁尾嘅「最後更新」。</p>')

    # ---- 六、對照組 ------------------------------------------------------
    A("<h2>六、對照組：歷史成交率</h2>")
    A("<p>前瞻嘅數字唔應該單獨存在。呢一節係對照組："
      "如果歷史嗰個距離分佈嘅成交率照樣成立，呢批計劃應該會有幾多單成交。"
      "<b>呢個唔係預測</b>，係用嚟問「實際數字同歷史差幾遠」。</p>")
    if cohorts:
        rows = []
        for c in cohorts:
            ex = c.get("expectation") or {}
            ef = ex.get("expected_fills") or {}
            hr = ex.get("headline_historical_rate_pct") or {}
            for mk in sorted(ef.keys()):
                rows.append([
                    MKT_LABEL.get(mk, mk),
                    _num((ef.get(mk) or {}).get("n")),
                    _num1((ef.get(mk) or {}).get("expected_fills")),
                    _pct(hr.get(mk), 2),
                ])
        A(table(["市場", "計劃數", "按歷史率期望成交", "歷史成交率"], rows))
        A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          f'來源：<code>{esc((cohorts[0].get("expectation") or {}).get("source", ""))}</code>。'
          f'期望成交數係用呢批計劃自己嘅距離分佈，套落歷史分桶率計出嚟，'
          f'唔係一個固定比率。</p>')

    # ---- 七、點樣計 ------------------------------------------------------
    A("<h2>七、點樣計</h2>")
    A("<p>同一個引擎、同一個 fill 語義、同一個成本模型。"
      "如果研究自己寫多一套規則，量出嚟嘅就係兩套實作嘅差距，"
      "唔係規則嘅差距。</p>")
    rows = []
    for key, label in METHOD_ORDER:
        if key in method:
            rows.append([label, f'<code>{esc(method[key])}</code>'])
    A(table(["項目", "原文（artifact）"], rows))

    # ---- 八、來源 --------------------------------------------------------
    A("<h2>每個數字嘅來源</h2>")
    A(table(["數字", "來源檔"],
            [["前瞻記錄（cohort、兩條臂、覆蓋度、期望值）",
              f'<code>{esc(fw["source"])}</code>'],
             ["fill 模型（點解要記錄）",
              '<code>research/2026-11-23-fill-rate/summary.json</code>'],
             ["每批計劃嘅逐字副本",
              '<code>research/2026-11-23-forward-record/plans/</code>'],
             ["原始碼", "<code>scripts/research/forward_record.py</code>"]]))
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '本頁由 <code>scripts/build_forward_record_page.py</code> 生成，'
      '數字由 <code>scripts/honest_results.py</code> 從上面嘅檔案讀出 —— '
      '生成器內冇任何手打數字，來源檔唔在就停止 build。'
      '頁面嘅「最後更新」係證據產生嘅日期，唔係 build 嘅日期。'
      '</p>')
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '其他研究記錄：<a href="/research/fill-rate/">入場成交模型</a>、'
      '<a href="/research/selection-dead/">選股測試記錄</a>、'
      '<a href="/research/negative-results/">失敗測試記錄</a>、'
      '<a href="/methodology.html">方法論頁</a>。</p>')

    A(f'<p class="last-updated">最後更新: {last_updated} HKT</p>')
    return "\n".join(p)


def render() -> str:
    from build_static import shell
    return shell(
        title=TITLE,
        body_html=build_body(),
        active_path="/research/forward-record/",
        description=DESC,
        json_ld=None,
        canonical=CANONICAL,
    )


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    print(f"→ {OUT} ({OUT.stat().st_size:,} bytes)")
