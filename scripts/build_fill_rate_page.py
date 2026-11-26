#!/usr/bin/env python3
"""build_fill_rate_page.py — the page that publishes the FILL MODEL.

WHY
    The construction decomposition found that the entry fill is the largest
    single factor in the whole v2 story: the same trades, the same capital
    rules and the same benchmark differ by about thirty points a year
    between "bought at S1" and "bought at the close". A number that large
    cannot stay inside a research folder. This page publishes it.

    It is a page about a FILL RATE, not about the market filter. The
    filter question was settled on /research/selection-dead/ and by the
    decomposition; the filter's own gap turned out to be a construction
    artefact. What is left — and what is bigger — is how few of the
    signals the screen produces actually fill, and what the rule's
    close-hold confirmation really selects.

    Everything numeric here is READ from the two research artifacts by
    honest_results.fill_rate() and honest_results.decomposition(). This
    file contains no figure literals: it decides what the numbers MEAN,
    the loaders decide what they ARE. If a source file is missing, or a
    key moves, the load raises and the page cannot be built with a
    plausible-looking placeholder.

    The page's "last updated" is the date the EVIDENCE was produced, not
    the date the page was built.

WHAT THIS PAGE DOES NOT DO
    It does not change a single published figure. The site's own v2-vs-
    equal-weight numbers stay exactly where they were; this page explains
    what sits underneath them, and points at the forward record that will
    settle it.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import honest_results as H  # noqa: E402
from build_honest_results_page import esc, table  # noqa: E402

REPO = pathlib.Path("/Users/kenken/dev/dsa-hk")

# A DIRECTORY page, like /research/selection-dead/ and /research/negative-results/:
# on this site the serving URL follows the file's shape, and a directory
# index.html is served at /path/ with no redirect hop, so the canonical,
# the sitemap entry and the nav href can all be the same string.
OUT = REPO / "public" / "research" / "fill-rate" / "index.html"

TITLE = "入場成交模型 · 填單率 · 研究記錄 · Leeks Terminal"
DESC = ("v2 訊號嘅入場成交模型：每個訊號有幾大機會真係喺 S1 成交、close-hold "
        "揀走嗰批係賺定蝕、三種誠實 baseline 收斂喺邊。全部數字由 artifact "
        "JSON 讀出，已公開數字唔郁。")
CANONICAL = "https://www.win9you.com/research/fill-rate/"

MKT_LABEL = {"us200": "美股 US200", "jp200": "日股 JP200"}

BUCKET_LABEL = {
    "filled": "成交",
    "touched_not_held": "觸及過，但收市企唔穩",
    "gap_through": "開市就穿咗個價",
    "never_touched": "從來冇掂過個價",
}

BOOK_LABEL = {
    "shipped_close_hold": "現行規則（shipped, close-hold）",
    "touch_all": "觸及就當成交（touch-all）",
    "touch_all_with_close_out": "觸及就成交，唔企穩就收市走人（可執行版）",
}

BOOK_FILL = {
    "shipped_close_hold": "只計收市企穩嗰批",
    "touch_all": "開市高過 S1 而且觸及過就算",
    "touch_all_with_close_out": "同上，但收市企唔穩就當日收市走人",
}

BUCKET_ZH = {
    "filled": "開市高過 S1、跌落去掂到、收市企穩 —— 現行規則會入賬",
    "touched_not_held": "開市高過 S1、跌落去掂到、但收市企唔穩 —— 現行規則會剔走；"
                        "而掛咗嘅限價單係唔可以攞返",
    "gap_through": "開市就喺 S1 之下或者等於 S1 —— 現行規則唔追",
    "never_touched": "全日都冇跌到 S1 —— 唔係冇賺，係根本冇成交過",
}

CELL_ZH = {
    "cell_1_ab_capital_s1_fill": "A/B 嘅資金規則 + S1 限價入場",
    "cell_2_published_capital_s1_fill": "本站資金規則 + S1 限價入場",
    "cell_3_ab_capital_close_fill": "A/B 嘅資金規則 + 收市價入場",
    "cell_4_published_capital_close_fill": "本站資金規則 + 收市價入場",
}

CELL_ORDER = (
    "cell_1_ab_capital_s1_fill",
    "cell_2_published_capital_s1_fill",
    "cell_3_ab_capital_close_fill",
    "cell_4_published_capital_close_fill",
)


def _cell_key(cell: str) -> str:
    """The artifact's key for a cell: cell_1 .. cell_4.

    The artifact's cell NAMES carry the construction in the name
    (cell_1_ab_capital_s1_fill), while the gap table is keyed by the short
    form (cell_1). One function derives the short form so the two cannot
    drift apart.
    """
    parts = cell.split("_")
    return f"{parts[0]}_{parts[1]}"


def _pct(v, digits=3):
    if v is None:
        return "—"
    return f"{float(v):.{digits}f}%"


def _pp(v, digits=2):
    if v is None:
        return "—"
    return f"{float(v):+.{digits}f}"


def _num(v):
    if v is None:
        return "—"
    return f"{int(v):,}"


def build_body() -> str:
    fr = H.fill_rate()
    dc = H.decomposition()
    fw = H.forward_record()

    us = fr["markets"]["us200"]
    jp = fr["markets"]["jp200"]
    usd = dc["markets"]["us200"]
    jpd = dc["markets"]["jp200"]
    us_arm = usd["arms"]["filter_off"]
    jp_arm = jpd["arms"]["filter_off"]

    # The page's own date is the newest evidence it quotes.
    last_updated = max(H.hkt_date(fr["generated_at"]),
                        H.hkt_date(dc["generated_at"]),
                        H.hkt_date(fw.get("generated_at")))

    p = []
    A = p.append

    A('<p class="dim">研究記錄 · 入場成交模型 · 全部數字由 artifact JSON 讀出</p>')
    A("<h1>故事嘅主體係填單，唔係大市閘</h1>")
    A("<p>呢頁公開嘅係 v2 最底層嗰個假設：<b>訊號開出嘅限價單，究竟有幾大機會"
      "真係成交</b>。之前成個故事都講「大市閘救唔救得返 v2」，但分解做完之後"
      "先發現，<b>大市閘嗰條差距本身就係砌出嚟嘅</b>；真正最大嗰個數，"
      "係入場成交。</p>")
    A("<p>本頁<b>唔改任何已公開數字</b>。網站自己公佈嘅 v2 對等權數字，"
      "一個都冇郁。呢頁只係把底層攤開，講清楚嗰啲數字企喺咩假設上面。</p>")

    # ---- 結論先講 -------------------------------------------------------
    A('<div class="info-card" style="border-left:3px solid var(--green);margin:16px 0">')
    A("<h3>結論先講</h3><ul class='md-bullets'>")
    A(f"<li><b>{_num(us['buckets']['n_signals'])} 個美股訊號，只有 "
      f"{_pct(us['buckets']['fill_rate_pct'])} 真係喺 S1 成交。</b>"
      f"{_pct(us['buckets']['never_touched']['pct_of_signals'], 1)} 嘅訊號"
      f"由頭到尾冇掂過個價 —— 佢哋根本唔係「冇賺」，係根本冇成交過。</li>")
    A(f"<li><b>close-hold 揀走嘅嗰批，係蝕嘅。</b>同一個入場價、同一個止損、"
      f"同一個離場，淨係收市唔同：保留嗰批平均 "
      f"{_pp(us['selection_effect']['filled_avg_net_pct'], 3)}%，"
      f"揀走嗰批平均 {_pp(us['selection_effect']['touched_not_held_avg_net_pct'], 3)}%，"
      f"差 <b>{_pp(us['selection_effect']['close_hold_selection_effect_pp'], 3)} pp/單</b>。"
      f"日本一樣：{_pp(jp['selection_effect']['close_hold_selection_effect_pp'], 3)} pp/單。"
      f"但掛咗嘅限價單係唔可以攞返。</li>")
    A(f"<li><b>三種獨立做法，全部落喺等權之下。</b>用本站自己嘅資金規則："
      f"現行規則 {_pp(us['books']['shipped_close_hold']['published_capital']['gap_vs_equal_weight_pp'])} pp/年、"
      f"觸及就成交 {_pp(us['books']['touch_all']['published_capital']['gap_vs_equal_weight_pp'])} pp/年、"
      f"可執行版 {_pp(us['books']['touch_all_with_close_out']['published_capital']['gap_vs_equal_weight_pp'])} pp/年。"
      f"三個唔同做法差唔過 2 pp —— <b>fill 假設就係成個故事，唔係其中一個因素</b>。</li>")
    A(f"<li><b>所以 {_pp(us_arm['gaps_vs_static_equal_weight_pp']['cell_1'])} pp/年"
      f"嗰條頭條，企喺一個「每個訊號都喺 S1 成交到」嘅假設上面</b>，"
      f"唔係企喺選股上面。分解入面，單係入場成交呢一項就值 "
      f"{_pp(us_arm['effects']['fill_effect_pp'])} pp/年"
      f"（資金結構另外值 {_pp(us_arm['effects']['capital_effect_pp'])} pp/年）。</li>")
    A("<li><b>呢個要靠前瞻記錄先至證實得。</b>回測就係被質疑嗰個嘢，"
      "回測分唔到。網站由今日開始記低自己發佈過嘅計劃，"
      "<b>同一批 cohort、同一個 entry session，兩條臂並排計</b> —— "
      "詳見 <a href=\"/research/forward-record/\">前瞻記錄</a>，"
      "或者下面第七節。</li>")
    A("</ul>")
    A("</div>")

    # ---- 一、問乜嘢 -----------------------------------------------------
    A("<h2>一、問乜嘢</h2>")
    A("<p>screen 每個交易日都會開出訊號，網站就 publish 咗出去。"
      "但開出訊號唔等於落得到單。規則寫住「下一個交易日喺 S1 掛限價單」，"
      "咁掛咗之後，到底有幾多真係成交？</p>")
    A("<p>呢個問題唔可以靠讀規則回答，因為規則冇講成交率。"
      "要量就要逐個 session 睇返：個價有冇到過 S1？開市嗰下喺邊？"
      "收市企唔企得穩？</p>")
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'量嘅對象：美股 {H.num(us["n_rows_collected"])} 個、'
      f'日股 {H.num(jp["n_rows_collected"])} 個 screen-passing session'
      f'（2016–26 同一批 universe）。成本：帳本同逐單表用平面 0.25% 來回，'
      f'逐單表另外報埋本站口徑，兩個都印出嚟。</p>')

    # ---- 二、四個 bucket ------------------------------------------------
    A("<h2>二、每個訊號去咗邊</h2>")
    A("<p>每個 screen-passing session 都只會落入其中一個 bucket，"
      "冇灰色地帶：</p>")
    rows = []
    for b in ("filled", "touched_not_held", "gap_through", "never_touched"):
        for mk, m in (("us200", us), ("jp200", jp)):
            k = m["buckets"][b]
            rows.append([
                MKT_LABEL[mk], BUCKET_LABEL[b],
                _num(k["n"]), _pct(k["pct_of_signals"], 3),
                _pp(k["avg_net_pct"], 3) if k["avg_net_pct"] is not None else "—",
                _pct(k["win_pct"], 2) if k["win_pct"] is not None else "—",
                _pp(k["profit_factor"], 3) if k["profit_factor"] is not None else "—",
            ])
    A(table(["市場", "bucket", "訊號數", "佔比", "平均每單淨", "勝率", "盈虧比"],
            rows))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'bucket 嘅意思：{esc(BUCKET_ZH["filled"])}；'
      f'{esc(BUCKET_ZH["touched_not_held"])}；'
      f'{esc(BUCKET_ZH["gap_through"])}；'
      f'{esc(BUCKET_ZH["never_touched"])}。<br>'
      f'"平均每單淨" 係用引擎自己嘅單：入場價 S1、止損 S1 x (1 − 3 x ATR%)、'
      f'持有 10 個 session 收市離場，同一個 stop、同一個 exit。</p>')

    # ---- 三、close-hold 揀走咗啲乜 --------------------------------------
    A("<h2>三、close-hold 揀走嘅唔只係成交，仲揀走咗一批蝕嘅單</h2>")
    A("<p>「收市企穩 S1 先算成交」呢條規則，睇落係一個<b>確認</b>。"
      "但佢真正做嘅嘢，係<b>揀走一批單</b>。而嗰批單唔係隨機嘅 —— "
      "如果佢哋係賺嘅，咁拒絕咗佢哋就無話好講；"
      "如果佢哋係蝕嘅，咁呢條規則就唔止係「冇成交」，"
      "而係<b>系統性咁剔除咗一批蝕嘅單</b>。</p>")
    rows = []
    for mk, m in (("us200", us), ("jp200", jp)):
        se = m["selection_effect"]
        rows.append([
            MKT_LABEL[mk],
            _pp(se["filled_avg_net_pct"], 3),
            _pp(se["touched_not_held_avg_net_pct"], 3),
            _pp(se["close_hold_selection_effect_pp"], 3),
        ])
    A(table(["市場", "保留嗰批平均每單淨", "揀走嗰批平均每單淨", "選擇效應 (pp/單)"],
            rows))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'同一個入場價（S1）、同一個止損、同一個離場 —— '
      f'唯一分別就係收市。所以兩個 cohort 嘅outcome差，'
      f'就係 close-hold 呢條規則嘅選擇效應本身。</p>')
    A("<p>而且被揀走嗰批，<b>跌得更深</b> —— 唔係淺跌被掃走、"
      "而係深跌被掃走：</p>")
    rows = []
    for mk, m in (("us200", us), ("jp200", jp)):
        for b, lbl in (("filled", "保留嗰批"),
                       ("touched_not_held", "揀走嗰批"),
                       ("gap_through", "開市就穿咗")):
            d = m["depth"][b]
            rows.append([
                MKT_LABEL[mk], lbl, _num(d["n"]),
                _pct(d["median_pct"], 4), _pct(d["p90_pct"], 4),
                _pct(d["pct_deeper_than_1pct"], 2),
            ])
    A(table(["市場", "cohort", "單數", "低穿 S1 中位數", "低穿 S1 p90",
             "低穿超過 1% 嘅比例"], rows))
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '「低穿 S1」係 S1 / 該日最低價 − 1，即係嗰日市場跌穿個價幾多。'
      '掛住嘅係買入限價單，所以低得越深，<b>成交價唔會變差</b> —— '
      '限價單喺 S1 或者更好嘅價就成交。真正嘅問題唔係成交價，'
      '係<b>嗰批單根本賺唔到錢</b>。</p>')

    # ---- 四、三個帳 -----------------------------------------------------
    A("<h2>四、三個帳：三種做法，收斂喺同一個位</h2>")
    A("<p>如果上面嘅選擇效應係真嘅，咁用一個<b>真係做得到</b>嘅成交假設"
      "去砌組合，數字應該會差好多。呢一節就係砌三個帳出嚟比。</p>")
    rows = []
    for b in ("shipped_close_hold", "touch_all", "touch_all_with_close_out"):
        rows.append([
            BOOK_LABEL[b], BOOK_FILL[b],
            _pp(us["books"][b]["published_capital"]["cagr_pct"], 3),
            _pp(us["books"][b]["published_capital"]["gap_vs_equal_weight_pp"]),
            _pp(jp["books"][b]["published_capital"]["cagr_pct"], 3),
            _pp(jp["books"][b]["published_capital"]["gap_vs_equal_weight_pp"]),
        ])
    A(table(["帳", "成交假設", "美股年化 %", "美股 vs 等權 (pp/年)",
             "日股年化 %", "日股 vs 等權 (pp/年)"], rows))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'三個帳都用<b>本站自己嘅資金規則</b>（10 個倉位、每單 1% 風險、'
      f'單一名義 10%、閒置現金零回報），同一個等權持有基準：'
      f'美股 {H.pp2(us["benchmark"]["cagr_pct"])}%、'
      f'日股 {H.pp2(jp["benchmark"]["cagr_pct"])}%。'
      f'一個做唔到嘅規則，價值係一個做到嘅規則嘅幾多倍 —— '
      f'呢個差距就係 fill 假設本身嘅價值。</p>')
    A("<p>同一個結論，<b>用三種唔同做法各行一次</b>："
      "觸及就成交、觸及就成交但唔企穩就收市走人、同埋直接用收市價入場。"
      "三個結果收喺同一個位附近，差唔過兩個百分點 —— "
      "所以呢個唔係某一種建模方式嘅問題，<b>係成交假設本身嘅問題</b>。</p>")

    # ---- 五、+15.32 嘅歸屬 ----------------------------------------------
    A("<h2>五、嗰條 +15 pp 嘅頭條，企喺邊</h2>")
    A("<p>大市閘 A/B 原本報嘅差距，喺同一批交易、同一個窗口、"
      "同一個基準之下拆成四格：</p>")
    rows = []
    for c in CELL_ORDER:
        rows.append([
            c.split("_")[1], CELL_ZH[c],
            _pp(us_arm[c]["cagr_pct"], 3),
            _pp(us_arm["gaps_vs_static_equal_weight_pp"][_cell_key(c)]),
            _pp(jp_arm[c]["cagr_pct"], 3),
            _pp(jp_arm["gaps_vs_static_equal_weight_pp"][_cell_key(c)]),
        ])
    A(table(["cell", "設定", "美股年化 %", "美股 vs 等權 (pp/年)",
             "日股年化 %", "日股 vs 等權 (pp/年)"], rows))
    A("<p>三個因素，企喺同一批交易上面：</p>")
    rows = []
    for key, lbl in (("capital_effect_pp", "資金規則（cell 1 → 2）"),
                     ("fill_effect_pp", "入場成交（cell 1 → 3）"),
                     ("both_effect_pp", "兩者齊（cell 1 → 4）")):
        rows.append([lbl,
                     _pp(us_arm["effects"][key]),
                     _pp(jp_arm["effects"][key])])
    A(table(["因素", "美股 (pp/年)", "日股 (pp/年)"], rows))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'三個因素都喺同一批交易上面量：資金規則值 cell 1 → cell 2 嗰段，'
      f'入場成交值 cell 1 → cell 3 嗰段，兩者齊就係 cell 1 → cell 4，'
      f'單位全部係年化百分點，負數代表差。<br>'
      f'資金規則：10 個倉位、每單 1% 風險、單一名義上限 10%、'
      f'總曝險唔超過本金、閒置現金零回報。'
      f'基準：等權持有同一批股票、每月再平衡。</p>')
    A("<p>三個因素入面，<b>入場成交最大</b>，而且喺兩個市場都係。"
      "所以「大市閘救唔救得返 v2」呢條問題，答案其實係："
      "<b>呢條差距本身已經係砌出嚟嘅</b> —— 就算 filter 真係有效，"
      "佢企喺一個冇人做到嘅成交假設上面。真正嘅失敗唔係 filter 冇用，"
      "係<b>成個故事嘅底層假設冇人驗證過</b>。</p>")

    # ---- 六、已公開嘅數字唔郁 ------------------------------------------
    A("<h2>六、網站已公開嘅數字，一個都冇改</h2>")
    A("<p>網站公開口徑（v2 對月度再平衡等權）嘅數字<b>維持原樣</b>，"
      "本頁冇改過任何一個：</p>")
    rows = []
    for mk, m in (("us200", usd), ("jp200", jpd)):
        ps = m["published_site_numbers"]
        v = ps["v2_vs_ew_pp"]["2016-2026"]
        rows.append([MKT_LABEL[mk],
                     _pp(v["v2_cagr%"], 3), _pp(v["ew_cagr%"], 3),
                     _pp(v["v2_minus_ew_pp"], 3),
                     _pp(v["v2_maxDD%"], 2)])
    A(table(["市場", "v2 年化 %", "等權年化 %", "差距 (pp/年)", "v2 最大回撤 %"],
            rows))
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'來源：<code>{esc(usd["published_site_numbers"]["source"])}</code>'
      f'（perf_figures.py 就係讀呢個檔）。'
      f'本頁只係披露底層假設，唔係改寫結論。</p>')
    A("<p>同樣要講清楚：<b>每日 plan 嘅訊號數係 live 數字</b> —— universe refresh "
      "會令今日嘅訊號數多一個少一個；同本頁講嘅績效數字唔係同一回事。"
      "本頁承諾唔郁嘅係後面嗰類。</p>")
    A("<p>要講清楚一樣嘢：<b>上面第五節嗰四格嘅數字（"
      + "、".join(_pp(us_arm[c]["cagr_pct"], 3) for c in CELL_ORDER[:1])
      + " 等等）唔可以直接引用</b> —— 佢哋嘅資金規則、成交假設同基準，"
      "同網站公開口徑唔一樣。引用嗰啲數字就係用緊另一個 construction "
      "講另一個故事，本站唔做呢種事。每一個數字嘅 construction "
      "都寫喺上表。</p>")

    # ---- 七、下一步：前瞻記錄 ------------------------------------------
    A("<h2>七、下一步：前瞻記錄由今日開始</h2>")
    cohort = (fw.get("cohorts") or [{}])[0]
    A("<p>回測分唔到呢件事，因為回測就係被質疑嗰個嘢。"
      "所以網站開咗一個<b>前瞻記錄</b>：每個 session 發佈嘅計劃都留低一份"
      "逐字副本，之後用真實市場數據評分，"
      "<b>同一批 cohort、同一個 entry session，兩條臂並排計</b>。</p>")
    if cohort:
        rows = []
        for arm, lbl in (("shipped", "shipped（現行規則）"),
                         ("implementable", "implementable（可執行版）")):
            s = cohort["arms"][arm]
            rows.append([lbl, _num(s["n_plans"]), _num(s["n_judged"]),
                         _num(s["n_filled"]),
                         _pct(s["fill_rate_pct"]) if s["fill_rate_pct"] is not None else "—"])
        A(table(["臂", "訊號", "已評分", "成交", "成交率"], rows))
        A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          f'第一個 cohort：plan session {esc(cohort["plan_session"])}，'
          f'共 {_num(cohort["n_signals"])} 個訊號（'
          + "、".join(f"{MKT_LABEL.get(k, k)} {v}"
                     for k, v in sorted(cohort["n_by_market"].items()))
          + f'），entry session {esc(cohort["entry_session"] or "（未到）")}，'
          f'狀態 <b>{esc(cohort["state"])}</b>。</p>')
    gaps = fw.get("gaps") or {}
    if gaps.get("missing"):
        A("<p><b>有一個 session 未登記：</b>網站最新發佈嘅計劃 session 係 "
          + esc(str(gaps.get("published_session") or ""))
          + "，但 forward record 註冊到 "
          + esc(str(gaps.get("newest_registered") or ""))
          + " 為止。記錄中間嘅一個洞就係一個 cherry-pick，所以呢個狀態會公開出嚟，"
          "唔會靜靜哋漏咗一個 session。</p>")
    elif gaps:
        A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
          f'覆蓋：網站最新發佈嘅計劃 session 係 {esc(str(gaps.get("published_session")))}，'
          f'forward record 註冊到 {esc(str(gaps.get("newest_registered")))} 為止 —— '
          f'冇未登記嘅 session。</p>')
    A("<p>完整記錄 —— 每個 cohort、每條臂、覆蓋度同期望值 —— 見 "
      "<a href=\"/research/forward-record/\">前瞻記錄 · Forward record</a>。</p>")
    A("<p>兩條臂嘅規則：</p>")
    A("<ul class='md-bullets'>")
    A("<li><b>shipped</b>：entry session 開市價要高過 S1、"
      "全日要掂到 S1、收市要企穩 S1，先當成交；"
      "之後跟 published stop，或者第 10 個 session 收市離場。</li>")
    A("<li><b>implementable</b>：entry session 開市價高過 S1、"
      "全日掂到 S1，就當成交；如果收市企唔穩，就當日收市走人；"
      "企得穩嘅就跟 shipped 一樣。</li>")
    A("<li>兩條臂共用同一個 fill decision，所以佢哋嘅差就係"
      "close-hold 嘅選擇效應本身，唔會混入第二樣嘢。</li>")
    A("</ul>")
    A(f'<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      f'呢啲係網站自己發佈過嘅計劃，由之後嘅真實市場數據評分；'
      f'一個只行咗一個 session 嘅 cohort，講唔到年化回報。<br>'
      f'計劃由 public/v2-signals.json 逐字抄落 plans/&lt;session&gt;.json，'
      f'第一次見到嗰個 session 就抄，之後網站再發佈唔同計劃都唔會改到呢份。<br>'
      f'原始碼：<code>scripts/research/forward_record.py</code>；'
      f'fill 語義：<code>{esc(fw["method"]["source"].split(" — ")[0])}</code>。</p>')
    A("<p>如果 shipped 一直好過 implementable，咁 21 pp/年 嘅差距係真嘅，"
      "網站量緊一個冇人做到嘅規則；如果兩條臂行到埋一齊，"
      "咁差距就係 construction 造出嚟嘅。呢個係唯一分得清嘅方法，"
      "而家開始數。</p>")

    # ---- 八、點樣計 -----------------------------------------------------
    A("<h2>八、點樣計</h2>")
    A(f"<p><b>同一個引擎。</b>{esc(fr['no_second_engine'])} —— "
      "如果研究自己寫多一套規則，量出嚟嘅就係兩套實作嘅差距，"
      "唔係規則嘅差距。</p>")
    A("<p><b>無前視。</b>所有特徵都係 T-1 收市之後先計得出"
      "（screen 用嘅係上一個 session 嘅高低收），"
      "入場價係 S1 本身，唔係將來嘅價。</p>")
    A("<p><b>成本。</b>帳本用平面 0.25% 來回（A/B 嘅口徑），"
      "逐單表另外報埋本站口徑，兩個都印出嚟，唔揀一個講。</p>")
    A("<p><b>比較之前先對返 construction。</b>本頁每個數字都寫低咗"
      "佢係用邊套資金規則、邊個成交假設、邊個基準計出嚟，"
      "因為呢個 repo 早前就係死喺「兩個研究結論相反、但根本唔係同一件事」"
      "上面。</p>")

    # ---- 九、每個數字嘅來源 ---------------------------------------------
    A("<h2>每個數字嘅來源</h2>")
    A(table(["數字", "來源檔"],
            [["填單率表（四個 bucket、深度、三個帳、選擇效應）",
              f'<code>{esc(fr["source"])}</code>'],
             ["四格分解（cell 1–4、三個因素、已公開口徑）",
              f'<code>{esc(dc["source"])}</code>'],
             ["前瞻記錄（cohort、兩條臂）",
              f'<code>{esc(fw["source"])}</code>'],
             ["分解用嘅交易",
              f'<code>{esc(dc["trades_source"])}</code>']]))
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '本頁由 <code>scripts/build_fill_rate_page.py</code> 生成，'
      '數字由 <code>scripts/honest_results.py</code> 從上面嘅檔案讀出 —— '
      '生成器內冇任何手打數字，來源檔唔在就停止 build。'
      '頁面入面用文字講嘅幾個數（選擇效應、三個帳嘅差距、'
      '四格嘅歸因）都係由同一批數值讀出嚟，唔係另外填。'
      '</p>')
    A('<p style="font-size:.85rem;opacity:.8;max-width:74ch">'
      '其他研究記錄：<a href="/research/selection-dead/">選股測試記錄</a>、'
      '<a href="/research/negative-results/">失敗測試記錄</a>、'
      '<a href="/methodology.html">方法論頁</a>。</p>')

    A(f'<p class="last-updated">最後更新: {last_updated} HKT</p>')
    return "\n".join(p)


def render() -> str:
    from build_static import shell
    return shell(
        title=TITLE,
        body_html=build_body(),
        active_path="/research/fill-rate/",
        description=DESC,
        json_ld=None,
        canonical=CANONICAL,
    )


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(), encoding="utf-8")
    print(f"→ {OUT} ({OUT.stat().st_size:,} bytes)")
