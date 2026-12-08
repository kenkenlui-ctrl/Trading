# 前瞻記錄（forward record）

- 開始日期：2026-11-22T23:01:11+00:00
- 最後更新：2026-12-08T11:20:12+00:00
- cohort 數：7

## 兩條臂

- **shipped（現行規則）**：收市企穩 S1 先算成交；之後跟 published stop，或者第 10 個 session 收市離場。
- **implementable（可執行版）**：觸及 S1 就算成交；收市企唔穩就當日收市走人。
- 兩條臂共用同一個 fill decision，所以兩者嘅差就係 close-hold 嘅選擇效應。

## cohort 2026-11-20（entry session 2026-11-23）

- 訊號數：128（jp200 56、us200 72）
- 狀態：PARTIAL

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 128 | 128 | 5 | 1 | 3.906% | +2.0583% | 100.00% |
| implementable | 128 | 128 | 9 | 5 | 7.031% | -0.4893% | 20.00% |

- close-hold 揀走嗰批：4 單，平均 -1.1262%；shipped 保留嗰批 1 單，平均 +2.0583%；選擇效應 +3.1845 pp/單
- 其中 0 單當日低位穿咗 published stop（backtest 嘅可執行帳喺呢啲單上冇睇止損）。

## cohort 2026-11-26（entry session 2026-11-27）

- 訊號數：146（jp200 63、us200 83）
- 狀態：PARTIAL

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 146 | 146 | 2 | 0 | 1.370% | — | — |
| implementable | 146 | 146 | 3 | 1 | 2.055% | -1.2418% | 0.00% |

- close-hold 揀走嗰批：1 單，平均 -1.2418%；shipped 保留嗰批 0 單，平均 —；選擇效應 —
- 其中 0 單當日低位穿咗 published stop（backtest 嘅可執行帳喺呢啲單上冇睇止損）。

## cohort 2026-11-27（entry session 2026-11-30）

- 訊號數：157（jp200 68、us200 89）
- 狀態：PARTIAL

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 157 | 157 | 3 | 0 | 1.911% | — | — |
| implementable | 157 | 157 | 5 | 2 | 3.185% | -1.6191% | 0.00% |

- close-hold 揀走嗰批：2 單，平均 -1.6191%；shipped 保留嗰批 0 單，平均 —；選擇效應 —
- 其中 0 單當日低位穿咗 published stop（backtest 嘅可執行帳喺呢啲單上冇睇止損）。

## cohort 2026-11-30（entry session 2026-12-01）

- 訊號數：156（jp200 69、us200 87）
- 狀態：PARTIAL

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 156 | 156 | 4 | 0 | 2.564% | — | — |
| implementable | 156 | 156 | 6 | 2 | 3.846% | -0.2906% | 0.00% |

- close-hold 揀走嗰批：2 單，平均 -0.2906%；shipped 保留嗰批 0 單，平均 —；選擇效應 —
- 其中 0 單當日低位穿咗 published stop（backtest 嘅可執行帳喺呢啲單上冇睇止損）。

## cohort 2026-12-01（entry session 2026-12-02）

- 訊號數：161（jp200 73、us200 88）
- 狀態：PARTIAL

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 161 | 161 | 2 | 0 | 1.242% | — | — |
| implementable | 161 | 161 | 2 | 0 | 1.242% | — | — |

- close-hold 揀走嗰批：0 單，平均 —；shipped 保留嗰批 0 單，平均 —；選擇效應 —

## cohort 2026-12-04（entry session 2026-12-07）

- 訊號數：160（jp200 69、us200 91）
- 狀態：COMPLETE

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 160 | 160 | 0 | 0 | 0.000% | — | — |
| implementable | 160 | 160 | 0 | 0 | 0.000% | — | — |

- close-hold 揀走嗰批：0 單，平均 —；shipped 保留嗰批 0 單，平均 —；選擇效應 —

## cohort 2026-12-08（entry session None）

- 訊號數：156（jp200 71、us200 85）
- 狀態：PENDING

| 臂 | 訊號 | 已評分 | 成交 | 已平倉 | 成交率 | 平均每單淨 | 勝率 |
|---|---|---|---|---|---|---|---|
| shipped | 156 | 0 | 0 | 0 | — | — | — |
| implementable | 156 | 0 | 0 | 0 | — | — | — |

- close-hold 揀走嗰批：0 單，平均 —；shipped 保留嗰批 0 單，平均 —；選擇效應 —

## 方法

- **plan**：public/v2-signals.json, copied VERBATIM into plans/<session>.json the first time the session is seen, so the record scores the plan as published even if the site republishes a different plan later
- **entry_session**：the first session STRICTLY AFTER the plan session — the session the published rule enters on ('next session only'). A symbol with no bar on that session is UNJUDGED, never 'no fill'
- **shipped**：fill iff O > S1 AND L <= S1 AND C >= S1 on the entry session; then the published stop (S1 x (1 - 3 x ATR%)), or the close of the 10th session after the entry session
- **implementable**：fill iff O > S1 AND L <= S1 on the entry session; if the session closed below S1, exit at that close; otherwise the same stop / 10-session exit
- **shared_decision**：both arms share ONE fill decision, so the difference between them is exactly the close-hold selection effect and nothing else
- **cost**：cost_rt(market, 'site', ...) — the site's own cost model
- **source**：scripts/v2engine/forward.py — the same module the live scorer and the research measure with
- **not_a_backtest**：these are published plans judged by what the market did; a cohort with one session behind it cannot say anything about an annual return

原始碼：scripts/research/forward_record.py；fill 語義：scripts/v2engine/forward.py。
