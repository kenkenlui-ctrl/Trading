"""LLM analyzer using litellm. Multi-provider, structured JSON output."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import litellm

from .config import get_config
from .prompts import fill_user_prompt, get_prompts

logger = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    code: str
    score: int
    sentiment: str
    trend: str
    operation_advice: str
    confidence: str
    summary: str
    score_breakdown: dict = None
    trade_direction: str = "both"
    entry_zone: Optional[str] = None
    stop_loss: Optional[str] = None
    target_price: Optional[str] = None
    risk_reward_ratio: Optional[str] = None
    support_zone: Optional[str] = None
    resistance_zone: Optional[str] = None
    key_levels: Optional[dict] = None
    catalysts: list[str] = None
    risks: list[str] = None
    strategy_tags: list[str] = None
    reasoning: str = ""
    llm_model: str = ""

    def __post_init__(self):
        for f in ("catalysts", "risks", "strategy_tags"):
            v = getattr(self, f)
            if v is None:
                setattr(self, f, [])

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "score": self.score,
            "sentiment": self.sentiment,
            "trend": self.trend,
            "operation_advice": self.operation_advice,
            "confidence": self.confidence,
            "summary": self.summary,
            "score_breakdown": self.score_breakdown,
            "trade_direction": self.trade_direction,
            "entry_zone": self.entry_zone,
            "stop_loss": self.stop_loss,
            "target_price": self.target_price,
            "risk_reward_ratio": self.risk_reward_ratio,
            "support_zone": self.support_zone,
            "resistance_zone": self.resistance_zone,
            "key_levels": self.key_levels,
            "catalysts": self.catalysts,
            "risks": self.risks,
            "strategy_tags": self.strategy_tags,
            "reasoning": self.reasoning,
            "llm_model": self.llm_model,
        }


# =============== Phase 9 Step 3 Feature Helpers ===============
# Pull 5d rolling + 52w + sector features from DB (live) to enrich
# score_breakdown. Each helper is a quick read; on cache miss returns None.


# 2026-12-08: these helpers used to open a hard-coded absolute path, so they
# only worked on the machine that wrote them. Resolve the configured path
# here instead — DATABASE_PATH is honoured and any checkout finds its own db.
def _db_path() -> str:
    """Absolute path of the database, resolved from config on every call."""
    return str(Path(get_config().database_path))


def _feat_chg_5d(code: str) -> Optional[float]:
    """5-day rolling return for `code` from daily_report.

    Returns None if <2 historical records exist.
    """
    import json as _json
    import sqlite3 as _sq
    try:
        con = _sq.connect(_db_path(), timeout=5)
        rows = con.execute(
            "SELECT report_date, data_snapshot_json FROM daily_report "
            "WHERE code=? ORDER BY report_date DESC LIMIT 5",
            (code,),
        ).fetchall()
        con.close()
        if len(rows) < 2:
            return None
        # Oldest → newest
        rows.reverse()
        try:
            p_first = _json.loads(rows[0][1] or "{}").get("last_price")
            p_last = _json.loads(rows[-1][1] or "{}").get("last_price")
        except Exception:
            return None
        if not p_first or not p_last or p_first <= 0:
            return None
        return round((p_last - p_first) / p_first * 100, 2)
    except Exception:
        return None


def _feat_dist_low(snap: dict) -> Optional[float]:
    price = snap.get("last_price")
    lo = snap.get("52w_low")
    if not price or not lo or lo <= 0:
        return None
    return round((price - lo) / lo * 100, 2)


def _feat_dist_high(snap: dict) -> Optional[float]:
    price = snap.get("last_price")
    hi = snap.get("52w_high")
    if not price or not hi or hi <= 0:
        return None
    return round((price - hi) / hi * 100, 2)


def _feat_pe_rel(code: str, snap: dict, name: str = "") -> Optional[float]:
    """Stock pe / sector median pe (sector from snap or ticker table)."""
    import json as _json
    import sqlite3 as _sq
    pe = snap.get("pe_ttm")
    if not pe or pe <= 0 or pe > 200:
        return None
    sector = (snap.get("sector") or "").strip()
    if not sector:
        try:
            con = _sq.connect(_db_path(), timeout=5)
            row = con.execute(
                "SELECT sector FROM ticker WHERE code=?", (code,)
            ).fetchone()
            con.close()
            sector = (row[0] or "").strip() if row else ""
        except Exception:
            return None
    if not sector:
        return None
    try:
        con = _sq.connect(_db_path(), timeout=5)
        rows = con.execute(
            "SELECT data_snapshot_json FROM daily_report "
            "WHERE code != ? AND report_date = (SELECT MAX(report_date) FROM daily_report)",
            (code,),
        ).fetchall()
        con.close()
        peers_pe = []
        for r in rows:
            try:
                s = _json.loads(r[0] or "{}")
            except Exception:
                continue
            if (s.get("sector") or "").strip() != sector:
                continue
            p = s.get("pe_ttm")
            if p and p > 0 and p < 200:
                peers_pe.append(p)
        if not peers_pe:
            return None
        peers_pe.sort()
        n = len(peers_pe)
        median = peers_pe[n // 2] if n % 2 == 1 else (peers_pe[n // 2 - 1] + peers_pe[n // 2]) / 2
        return round(pe / median, 2)
    except Exception:
        return None


def _feat_to_ratio(code: str) -> Optional[float]:
    """Today's turnover / 5d avg turnover ratio."""
    import json as _json
    import sqlite3 as _sq
    try:
        con = _sq.connect(_db_path(), timeout=5)
        rows = con.execute(
            "SELECT report_date, data_snapshot_json FROM daily_report "
            "WHERE code=? ORDER BY report_date DESC LIMIT 5",
            (code,),
        ).fetchall()
        con.close()
        if len(rows) < 2:
            return None
        turnovers = []
        for _, dsj in rows:
            try:
                t = _json.loads(dsj or "{}").get("turnover_hkd")
            except Exception:
                t = None
            if t and t > 0:
                turnovers.append(t)
        if len(turnovers) < 2:
            return None
        today = turnovers[0]
        avg = sum(turnovers[1:]) / (len(turnovers) - 1)
        if avg <= 0:
            return None
        return round(today / avg, 2)
    except Exception:
        return None
        return {
            "code": self.code,
            "score": self.score,
            "sentiment": self.sentiment,
            "trend": self.trend,
            "operation_advice": self.operation_advice,
            "confidence": self.confidence,
            "summary": self.summary,
            "score_breakdown": self.score_breakdown,
            "trade_direction": self.trade_direction,
            "entry_zone": self.entry_zone,
            "stop_loss": self.stop_loss,
            "target_price": self.target_price,
            "risk_reward_ratio": self.risk_reward_ratio,
            "support_zone": self.support_zone,
            "resistance_zone": self.resistance_zone,
            "key_levels": self.key_levels,
            "catalysts": self.catalysts,
            "risks": self.risks,
            "strategy_tags": self.strategy_tags,
            "reasoning": self.reasoning,
            "llm_model": self.llm_model,
        }


def _extract_json(text: str) -> dict:
    """Extract JSON object from LLM response. Handles markdown wrapping."""
    text = text.strip()
    # Strip markdown code fences
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s*```$", "", text, flags=re.MULTILINE)
    # Find JSON object
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON object found in LLM response: {text[:200]}")
    return json.loads(match.group(0))


def analyze(
    code: str,
    name: str,
    snapshot: dict,
    news: list[dict],
    language: Optional[str] = None,
) -> Optional[AnalysisResult]:
    """
    Run LLM analysis for a HK ticker. Returns AnalysisResult or None on failure.
    """
    cfg = get_config()
    language = language or cfg.report_language

    system_prompt, user_template = get_prompts(language)
    user_prompt = fill_user_prompt(user_template, code, name, snapshot, news, language)

    # Set API keys in env for litellm
    import os
    if cfg.minimax_api_key:
        os.environ["MINIMAX_API_KEY"] = cfg.minimax_api_key
    if cfg.gemini_api_key:
        os.environ["GEMINI_API_KEY"] = cfg.gemini_api_key
    if cfg.deepseek_api_key:
        os.environ["DEEPSEEK_API_KEY"] = cfg.deepseek_api_key
    if cfg.openai_api_key:
        os.environ["OPENAI_API_KEY"] = cfg.openai_api_key
        if cfg.openai_base_url:
            os.environ["OPENAI_BASE_URL"] = cfg.openai_base_url

    # Resolve model + per-provider kwargs
    model = cfg.resolve_litellm_model()
    call_kwargs = cfg.resolve_llm_call_kwargs()

    # Retry up to 2 times on JSON decode failure
    last_error = None
    for attempt in range(3):
        try:
            logger.debug(f"Calling LLM ({model}) for {code}...")
            response = litellm.completion(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
temperature=0.3,
            # 8000 tokens = safer ceiling for verbose zh-Hant summaries with
            # concrete-number fields (support_zone / resistance_zone / key_levels).
            # MiniMax-M3 was truncating mid-JSON at 3000 (default for verbose
            # prompts); 6000 worked for most cases; 8000 is the safe ceiling for
            # stubborn tickers with long news + fundamentals. Override via
            # env var DSA_LLM_MAX_TOKENS if needed.
            max_tokens=int(os.environ.get("DSA_LLM_MAX_TOKENS", "8000")),
            timeout=120,
                **call_kwargs,
            )
            content = response.choices[0].message.content
            logger.debug(f"LLM raw response for {code}: {content[:200]}")
            data = _extract_json(content)

            actual_model = response.get("model", model) if hasattr(response, "get") else model
            # Recompute total score deterministically using 5-dim weighting
            # calibrated to actual predictive power (Phase 9, 2026-07-18).
            # Old weights (5/5/60/20/10) were inverted — momentum 60% was the LEAST
            # predictive feature (r=+0.02) while value 5% was the MOST (r=+0.06).
            # New weights derived from 14-day audit Pearson correlations:
            #   value 40% (r=+0.056)   ← was 5%
            #   quality 20% (r=+0.032) ← was 5%
            #   momentum 15% (r=+0.021) with overextension penalty ← was 60%
            #   order_flow 10% (r=+0.013) ← was 20%
            #   news 5% (r~0) ← was 10% (almost no signal)
            # Plus 2 anti-overextension penalties from data_snapshot:
            #   chg_penalty: -25 if chg≥+2% (rebound chaser), -10 if chg≥+1%
            #   hi_penalty:  -15 if dist_to_52w_high > -5% (overextended), -5 if > -10%
            # Verified 14-day backtest (n=186 records):
            #   WR=61.3% (vs old 53.9%) · avg=+0.66% (vs +0.32%) · sum=+122% (vs +145% on n=453)
            # Owner 2026-07-15: use _safe_int to handle NaN/Inf/non-numeric from LLM
            # (was causing "cannot convert float NaN to integer" and silently
            # dropping AAPL/TSLA/NVDA/MU/INTC — 169 of 200 US tickers failed 7/14).
            import math
            def _safe_int(x, default: int = 0) -> int:
                if x is None:
                    return default
                try:
                    v = float(x)
                    if math.isnan(v) or math.isinf(v):
                        return default
                    return int(round(v))
                except (ValueError, TypeError):
                    return default
            breakdown = data.get("score_breakdown", {}) or {}
            v = _safe_int(breakdown.get("value_score"))
            q = _safe_int(breakdown.get("quality_score"))
            m = _safe_int(breakdown.get("momentum_score"))
            of = _safe_int(breakdown.get("order_flow_score"))
            news = _safe_int(breakdown.get("news_score"), default=50)
            # === Phase 9 (2026-07-18): recalibrated weights + anti-overextension ===
            # Weights derived from 14-day audit Pearson correlations (see comment above)
            v_comp = min(v, 100) if v is not None else 50
            q_comp = min(q, 100) if q is not None else 50
            m_comp = min(m, 100) if m is not None else 50
            if m is not None and m > 80:
                m_comp = 30  # overextension penalty (m≥80 was anti-edge in audit)
            of_comp = min(of, 100) if of is not None else 50
            news_comp = min(news, 100) if news is not None else 50
            # Pull chg + dist_to_52w_high from snapshot for penalties
            try:
                chg_pct = float((snapshot or {}).get("change_pct") or 0)
            except (ValueError, TypeError):
                chg_pct = None
            try:
                dist_hi = float((snapshot or {}).get("dist_to_52w_high") or 0)
            except (ValueError, TypeError):
                dist_hi = None
            # Anti-rebound penalty
            if chg_pct is not None and chg_pct >= 2:
                chg_penalty = -25
            elif chg_pct is not None and chg_pct >= 1:
                chg_penalty = -10
            else:
                chg_penalty = 0
            # Anti-overextension penalty (close to 52w high)
            if dist_hi is not None and dist_hi > -5:
                hi_penalty = -15
            elif dist_hi is not None and dist_hi > -10:
                hi_penalty = -5
            else:
                hi_penalty = 0
            total = int(round(0.40 * v_comp + 0.20 * q_comp + 0.15 * m_comp
                              + 0.10 * of_comp + 0.05 * news_comp
                              + chg_penalty + hi_penalty))
            total = max(0, min(100, total))

            # Post-process: for ETP/leveraged products, strip meaningless 52-week
            # extreme values from support_zone / resistance_zone / summary.
            # The LLM often hallucinates 52w levels that are years old and
            # irrelevant for daily-reset leveraged products. See src/etp_utils.py
            # for rationale (path-dependent decay, vol drag).
            from .etp_utils import filter_etp_support_resistance
            support_zone = data.get("support_zone")
            resistance_zone = data.get("resistance_zone")
            summary_text = str(data.get("summary", ""))
            support_zone, resistance_zone, summary_text = filter_etp_support_resistance(
                code, name or "", "", support_zone, resistance_zone, summary_text
            )

            result = AnalysisResult(
                code=code,
                score=total,
                sentiment=str(data.get("sentiment", "中性")),
                trend=str(data.get("trend", "震盪")),
                operation_advice=str(data.get("operation_advice", "觀望")),
                confidence=str(data.get("confidence", "中")),
                summary=summary_text,
                # Phase 9 Step 3 (2026-07-18): enrich score_breakdown with
                # deterministic features (5d rolling, 52w, sector relative).
                # LLM 4-dim scores (v/q/m/of) are kept for reference but
                # the LR uses the deterministic features for confidence.
                score_breakdown={
                    **breakdown,
                    "chg_5d": _feat_chg_5d(code),
                    "dist_52w_low_pct": _feat_dist_low(snapshot),
                    "dist_52w_high_pct": _feat_dist_high(snapshot),
                    "pe_relative": _feat_pe_rel(code, snapshot, name),
                    "turnover_5d_ratio": _feat_to_ratio(code),
                },
                trade_direction=str(data.get("trade_direction", "both")),
                entry_zone=data.get("entry_zone"),
                stop_loss=data.get("stop_loss"),
                target_price=data.get("target_price"),
                risk_reward_ratio=data.get("risk_reward_ratio"),
                support_zone=support_zone,
                resistance_zone=resistance_zone,
                key_levels=data.get("key_levels"),
                catalysts=data.get("catalysts", []),
                risks=data.get("risks", []),
                strategy_tags=data.get("strategy_tags", []),
                reasoning=str(data.get("reasoning", "")),
                llm_model=str(actual_model) if actual_model else model,
            )
            return result
        except json.JSONDecodeError as e:
            last_error = e
            logger.warning(f"LLM JSON decode error for {code}, retrying ({attempt+1}/3): {e}")
            continue
        except Exception as e:
            logger.error(f"LLM analysis failed for {code} with {model}: {e}")
            return None
    logger.error(f"LLM returned invalid JSON for {code} after 3 attempts: {last_error}")
    return None


def render_report_md(result: AnalysisResult, snapshot: dict, language: str = "zh-Hant") -> str:
    """Build a full Markdown report from analysis result + raw snapshot."""
    is_zh = language == "zh-Hant"

    # Emoji based on operation_advice
    op = result.operation_advice
    if is_zh:
        emoji = {"買入": "🟢", "觀望": "🟡", "賣出": "🔴"}.get(op, "⚪")
        score_emoji = "🚀" if result.score >= 75 else "📈" if result.score >= 60 else "➡️" if result.score >= 40 else "📉"
    else:
        emoji = {"buy": "🟢", "hold": "🟡", "sell": "🔴"}.get(op.lower(), "⚪")
        score_emoji = "🚀" if result.score >= 75 else "📈" if result.score >= 60 else "➡️" if result.score >= 40 else "📉"

    name = snapshot.get("name_zh") or snapshot.get("name_en") or result.code
    price = snapshot.get("last_price")
    change = snapshot.get("change_pct")
    source = snapshot.get("source", "")

    md = f"""# {emoji} {result.code} {name}

**{score_emoji} 評分 {result.score}/100** · {result.sentiment} · {result.trend} · **{result.operation_advice}** · 信心 {result.confidence}
"""

    if price:
        md += f"\n**現價**: {price} HKD ({'+' if change and change >= 0 else ''}{change}%)\n"

    if is_zh:
        md += f"\n## 📋 核心結論\n\n{result.summary}\n"

        md += "\n## 🎯 操作建議\n\n"
        if result.entry_zone:
            md += f"- **入場區間**: {result.entry_zone}\n"
        if result.stop_loss:
            md += f"- **止損位**: {result.stop_loss}\n"
        if result.target_price:
            md += f"- **目標價**: {result.target_price}\n"
        if result.risk_reward_ratio:
            md += f"- **風險回報比**: {result.risk_reward_ratio}\n"
        if result.support_zone:
            md += f"- **支持區**: {result.support_zone}\n"
        if result.resistance_zone:
            md += f"- **阻力區**: {result.resistance_zone}\n"
        if result.key_levels:
            md += "\n### 關鍵價位（具體數值）\n\n"
            md += "| 指標 | 數值 |\n|---|---|\n"
            for k, v in result.key_levels.items():
                md += f"| {k} | {v} |\n"

        if result.catalysts:
            md += "\n## ✨ 利好催化\n\n"
            for c in result.catalysts:
                md += f"- {c}\n"

        if result.risks:
            md += "\n## 🚨 風險警報\n\n"
            for r in result.risks:
                md += f"- {r}\n"

        if result.strategy_tags:
            md += "\n## 🏷️ 策略標籤\n\n"
            md += "、".join(f"`{t}`" for t in result.strategy_tags) + "\n"

        if result.reasoning:
            md += f"\n## 💭 分析推理\n\n{result.reasoning}\n"

        # Raw data summary
        md += "\n## 📊 技術數據\n\n"
        md += f"| 指標 | 數值 |\n|---|---|\n"
        md += f"| MA20 / MA50 / MA100 / MA200 | {snapshot.get('ma20')} / {snapshot.get('ma50')} / {snapshot.get('ma100')} / {snapshot.get('ma200')} |\n"
        md += f"| RSI14 | {snapshot.get('rsi14')} |\n"
        # For leveraged ETPs, 52w high/low is MEANINGLESS (path-dependent decay, vol drag).
        # Skip the row entirely to avoid misleading the user. (Owner 2026-07-15)
        from .etp_utils import is_leveraged_etp
        if not is_leveraged_etp(result.code, snapshot.get("name_zh", ""), snapshot.get("name_en", "")):
            md += f"| 52週高/低 | {snapshot.get('52w_high')} / {snapshot.get('52w_low')} |\n"
        md += f"| PE (TTM) / PB | {snapshot.get('pe_ttm')} / {snapshot.get('pb')} |\n"
        md += f"| 股息率 | {snapshot.get('dividend_yield')}% |\n"
        md += f"| 年初至今 | {snapshot.get('ytd_change_pct')}% |\n"
        md += f"\n*數據來源: {source} · LLM: {result.llm_model}*\n"
    else:
        md += f"\n## 📋 Summary\n\n{result.summary}\n"

        md += "\n## 🎯 Trade Plan\n\n"
        if result.entry_zone:
            md += f"- **Entry zone**: {result.entry_zone}\n"
        if result.stop_loss:
            md += f"- **Stop loss**: {result.stop_loss}\n"
        if result.target_price:
            md += f"- **Target**: {result.target_price}\n"
        if result.risk_reward_ratio:
            md += f"- **Risk/Reward**: {result.risk_reward_ratio}\n"

        if result.catalysts:
            md += "\n## ✨ Catalysts\n\n"
            for c in result.catalysts:
                md += f"- {c}\n"

        if result.risks:
            md += "\n## 🚨 Risks\n\n"
            for r in result.risks:
                md += f"- {r}\n"

        if result.strategy_tags:
            md += "\n## 🏷️ Strategy Tags\n\n"
            md += ", ".join(f"`{t}`" for t in result.strategy_tags) + "\n"

        if result.reasoning:
            md += f"\n## 💭 Reasoning\n\n{result.reasoning}\n"

        md += "\n## 📊 Technicals\n\n"
        md += f"| Metric | Value |\n|---|---|\n"
        md += f"| MA20/50/100/200 | {snapshot.get('ma20')} / {snapshot.get('ma50')} / {snapshot.get('ma100')} / {snapshot.get('ma200')} |\n"
        md += f"| RSI14 | {snapshot.get('rsi14')} |\n"
        from .etp_utils import is_leveraged_etp
        if not is_leveraged_etp(result.code, snapshot.get("name_zh", ""), snapshot.get("name_en", "")):
            md += f"| 52w high/low | {snapshot.get('52w_high')} / {snapshot.get('52w_low')} |\n"
        md += f"| PE (TTM) / PB | {snapshot.get('pe_ttm')} / {snapshot.get('pb')} |\n"
        md += f"| Dividend yield | {snapshot.get('dividend_yield')}% |\n"
        md += f"| YTD | {snapshot.get('ytd_change_pct')}% |\n"
        md += f"\n*Source: {source} · LLM: {result.llm_model}*\n"

    return md


def render_summary_md(result: AnalysisResult, language: str = "zh-Hant") -> str:
    """Render compact summary (3-5 lines) for dashboard."""
    is_zh = language == "zh-Hant"
    op = result.operation_advice
    if is_zh:
        emoji = {"買入": "🟢", "觀望": "🟡", "賣出": "🔴"}.get(op, "⚪")
    else:
        emoji = {"buy": "🟢", "hold": "🟡", "sell": "🔴"}.get(op.lower(), "⚪")

    name = ""  # Caller can prepend
    line = f"{emoji} **{result.code}** · 評分 {result.score} · {result.operation_advice} · {result.summary}"
    return line


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = get_config()
    if not cfg.has_llm_key():
        print("No LLM API key configured. Set GEMINI_API_KEY in .env first.")
        raise SystemExit(1)

    from .data_fetcher import fetch_snapshot
    from .news_fetcher import fetch_news

    code = "0700.HK"
    snap = fetch_snapshot(code)
    if not snap:
        print(f"Failed to fetch snapshot for {code}")
        raise SystemExit(1)

    news = fetch_news(code, snap.get("name_zh"), snap.get("name_en"))
    print(f"Got snapshot + {len(news)} news")

    result = analyze(code, snap.get("name_zh", ""), snap, news)
    if result:
        print("\n=== Analysis ===")
        print(f"Score: {result.score} | Sentiment: {result.sentiment}")
        print(f"Operation: {result.operation_advice}")
        print(f"Summary: {result.summary}")
        print(f"\n=== Markdown ===")
        print(render_report_md(result, snap))
    else:
        print("Analysis failed")
