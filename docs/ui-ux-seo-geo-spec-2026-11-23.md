# UI/UX + SEO/GEO 改善 Spec — win9you.com（2026-11-23）

Kenneth 要求：修好網站嘅 UI/UX，同埋 SEO/GEO。以下全部發現都係 2026-11-23 01:12 HKT 直接驗證過 live 站 + 00:50 HKT 嗰次 build 嘅 `public/index.html` + `logs/deploy_gate.json`，唔係估出嚟。

## 現況（已驗證）

- Live 站 00:50 HKT rebuild，數據截至 2026-11-20，**127 個 v2 訊號**（55 JP + 72 US），`market_filter_bypass_flag: true`，gate ok，self-test 640/640（thread 顯示 643/643 + sprint2 79/79）。
- `signal_presentation_flag: false`、`forward_record_flag: false` —— ② 呈現改動同 ③ forward record 仲未上 live。
- SEO head 底子唔差：title、meta description、canonical、OG（1200×630）、Twitter card、JSON-LD（Organization + WebSite + SoftwareApplication）、`lang="zh-Hant-HK"`、mobile bottom nav、skip link 全部齊。
- `robots.txt`：Allow `/`，sitemap 已列。`llms.txt` 存在，2026-11-23 再生過。

## A. UI/UX（先做）

1. **首頁層級倒轉**：`.lede` 有約 600 字免責/修正說明（港股排除、唔保證、差距唔穩定、成本口徑、10-17 修正記錄），「今日 actionable」要碌好耐先見到。改：訊號行先（hero-meta + 今日 actionable 置頂），免責濃縮做一行 + 摺疊（`<details>`）或搬落方法論頁，唔好刪內容，只係改層級。
2. **Market regime 卡有自相矛盾嘅文案**：「大市唔喺自己嘅 200 天線之上，就唔出訊號。」—— 但家下 filter 只記錄唔攔截，兩個指數都喺 200 天線之下，站仍然出咗 127 個訊號。改文案寫返真實現行規則。
3. **篩選漏斗 JP 行唔齊**：US 有 bypassed / ok / not in uptrend / guard rail 四行，JP 得 `jp200:market-filter-bypassed 1` 一行。查係 build bug 定係數據本身得一行，修好。
4. **「向下 / 未知」唔知講咩**：regime 卡 `1306.T 向下 / 未知`、`SPY 向下 / 未知` —— 「未知」係咩未知要寫清楚，唔好留一個睇唔明嘅值喺度。
5. **內部標籤唔應該見人**：`us200:market-filter-bypassed`、`jp200:market-filter-bypassed` 係內部 funnel key，讀者唔會明。轉做人話（例如「大市過濾：記錄中，未攔截」）。
6. **手機版實測**：用真實手機闊度（390px 左右）截圖驗證首頁、`/us200/`、`/jp200/`、ticker detail 頁：表格會唔會橫向溢出、bottom nav 會唔會遮內容、signal card 嘅 BUY badge 同止損數字清唔清晰。只修真係爛嘅地方，唔好為改而改。
7. **同 ② 呈現改動夾好**：②（標題加歷史成交率、每行加 dist_to_entry + 區間成交率、排序近嘅先、過期閘）已經派咗、flag 仲係 OFF。呢個 spec 唔重做 ②，只係首頁層級改動要同 ② 嘅最終版夾埋一齊驗收，唔好整兩套。

## B. SEO

1. **hreflang**：站有 `/en/` 英文版（nav 有 EN switch），但 `<head>` 冇任何 `hreflang`。加返 `zh-Hant-HK` / `en` 對應，唔好畀 Google 當兩個站。
2. **Canonical 一致性**：mobile More panel 同時列 `/methodology` 同 `/methodology.html`；nav 用 `/backtest.html`、`/insights.html`，sitemap 列嘅似乎係無 `.html` 版。逐頁核對：每個 URL 得一個 canonical 版本，sitemap 只列 canonical 版，另一個要 301 或者 canonical 指過去，唔好兩個版本一齊被索引。
3. **Sitemap 齊唔齊**：核對 sitemap 有冇齊 `/methodology`、`/us200/`、`/jp200/`、`/hk200/`、`/track-record/`、`/compare/`、`/about/`、`/en/` 各頁；ticker 頁齊唔齊；lastmod 係咪每次 build 更新。
4. **og-image 實物驗證**：`og:image` 寫 1200×630，驗證 `public/og-image.png` 真實存在、尺寸啱、唔係破圖。
5. **JSON-LD 規則文字要同 live 規則一致**：SoftwareApplication 嘅 description 而家仲寫「market index above its own 200-day average」做硬閘，同 2026-11-23 起「只記錄、不攔截」唔符。**規則文字要單一來源**：由同一個 rule source 生出首頁、JSON-LD、llms.txt、方法論，唔好四份人手各自寫。
6. **FAQ schema（細）**：如果方法論頁已有對應問答，加 `FAQPage` 結構化數據；冇就唔好為咗 schema 而作新內容。

## C. GEO（畀 AI 搜尋/引用）

1. **llms.txt 即時修正**：rule 3 而家仲寫 market filter 係硬閘，同 live 站唔符。每次規則變，llms.txt 要同同一個 build 一齊再生；加埋 `llms-full.txt`（方法論全文精簡版）。
2. **AI 爬蟲唔好擋**：驗證 Cloudflare 設定冇擋 GPTBot / OAI-SearchBot / ClaudeBot / PerplexityBot（robots.txt 已經 Allow all，check 埋 Cloudflare bot fight mode / WAF 層）。
3. **唔好為 GEO 作新宣稱**：所有 GEO 句子要 trace 得返頁面或 artifact（方法論、correction log、negative results、SELECTION_DEAD）。唔準寫任何未驗證嘅功效宣稱。

## 守則

- 做之前先確認 branch 狀態：22 Nov 嗰批（②③ + Item 1/2/4+5）仲有未 push 嘅 branch（ahead 9，origin/feature），**唔好喺嗰條 branch 上面改**；呢次開新 branch 做，唔好搞亂未完成嘅嘢。
- 行為改動全部用 flag，預設 OFF；**唔好直接上 production**，每項等 Kenneth 批先開。
- 唔改訊號數字、唔改規則、唔加新數據供應商、唔改 A2 gate 邏輯。
- 每項做完逐項 report：改咗咩、before/after 證據（UI 用截圖、SEO/GEO 用 crawler fetch / 驗證工具輸出）、點驗證。

## 交付

- 一頁 summary + 改咗嘅檔案清單 + 每項 before/after 證據。
- 新 branch，push 到 origin（唔 deploy），等 Kenneth 逐項批。
