# -*- coding: utf-8 -*-
"""Card A Tile 3: 5-Day Foreign Spot Flow Ratio + 5-Day SBL Short Balance + FTSE/MSCI Rebalance Guardrail."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from typing import Mapping, Optional, Sequence


@dataclass(frozen=True)
class DailyFlowRecord:
    """每日籌碼紀錄（依日期由舊到新排序；建議至少傳入近 6 個交易日以計算 5 日借券變動）"""
    trade_date: date
    foreign_spot_net_b: float   # 上市＋上櫃外資買賣超（億元）
    market_turnover_b: float    # 上市＋上櫃總成交金額（億元）
    sbl_sell_bal_wan: float     # 全市場借券賣出餘額（萬張）


@dataclass(frozen=True)
class SpotSblTileResult:
    css_class: str              # "is-green" | "is-amber" | "is-red"
    verdict: str                # 大字結論（例如：調整日失真 / 反手回補 / 主動倒貨）
    meta_text: str              # 卡片下方佐證小字
    rebalance_tag: Optional[str]  # 例如 "富時調整日" / "MSCI調整日" / None
    spot_score: int             # 0–2 分（供總矩陣計分與 Override 判斷）
    sbl_score: int              # 0–2 分（供總矩陣計分與 Override 判斷）
    spot_flow_5d_pct: float     # 近 5 日現貨流向比 (%)
    spot_flow_ex_rebal_pct: Optional[float]  # 剔除調整日後流向比 (%)
    sbl_chg_5d_pct: float       # 近 5 日借券賣出餘額變動率 (%)


def _is_third_friday(d: date) -> bool:
    """富時（FTSE）季度調整：3、6、9、12 月第三個週五盤後生效"""
    return d.month in (3, 6, 9, 12) and d.weekday() == 4 and 15 <= d.day <= 21


def _is_last_weekday_of_month(d: date) -> bool:
    """MSCI 調整預設推算：2、5、8、11 月最後一個工作日盤後生效"""
    if d.month not in (2, 5, 8, 11) or d.weekday() >= 5:
        return False
    next_day = d + timedelta(days=1)
    while next_day.weekday() >= 5:
        next_day += timedelta(days=1)
    return next_day.month != d.month


def detect_rebalance_event(
    trade_date: date,
    custom_calendar: Optional[Mapping[date, str]] = None,
) -> Optional[str]:
    if custom_calendar and trade_date in custom_calendar:
        return custom_calendar[trade_date]
    if _is_third_friday(trade_date):
        return "富時調整日"
    if _is_last_weekday_of_month(trade_date):
        return "MSCI調整日"
    return None


def _score_spot_flow(flow_pct: float, sell_streak_3d: bool) -> int:
    if flow_pct <= -3.5 and sell_streak_3d:
        return 2
    if flow_pct <= -1.5:
        return 1
    return 0


def _score_sbl_change(sbl_chg_pct: float) -> int:
    if sbl_chg_pct >= 3.5:
        return 2
    if sbl_chg_pct >= 1.5:
        return 1
    return 0


def evaluate_spot_sbl_tile(
    records: Sequence[DailyFlowRecord],
    custom_calendar: Optional[Mapping[date, str]] = None,
) -> SpotSblTileResult:
    """計算 Card A 第 3 格（5 日現貨流向比 ＋ 5 日借券變動 ＋ 調整日護欄）"""
    if len(records) < 5:
        raise ValueError("至少需要 5 個交易日資料（建議傳入 6 日以取得 5 日前借券基準）")

    ordered = sorted(records, key=lambda r: r.trade_date)
    window_5d = ordered[-5:]
    latest = window_5d[-1]

    spot_sum_5d = sum(r.foreign_spot_net_b for r in window_5d)
    turnover_sum_5d = sum(r.market_turnover_b for r in window_5d)
    if turnover_sum_5d <= 0:
        raise ValueError("近 5 日總成交金額必須大於 0")
    spot_flow_5d_pct = (spot_sum_5d / turnover_sum_5d) * 100.0
    sell_streak_3d = all(r.foreign_spot_net_b < 0 for r in window_5d[-3:])
    raw_spot_score = _score_spot_flow(spot_flow_5d_pct, sell_streak_3d)

    sbl_base = ordered[-6].sbl_sell_bal_wan if len(ordered) >= 6 else window_5d[0].sbl_sell_bal_wan
    if sbl_base <= 0:
        raise ValueError("借券賣出餘額基準必須大於 0")
    sbl_diff_wan = latest.sbl_sell_bal_wan - sbl_base
    sbl_chg_5d_pct = (sbl_diff_wan / sbl_base) * 100.0
    sbl_score = _score_sbl_change(sbl_chg_5d_pct)

    rebal_hits = [
        (r, detect_rebalance_event(r.trade_date, custom_calendar))
        for r in window_5d
    ]
    latest_rebal = rebal_hits[-1][1]
    any_rebal_label = latest_rebal or next((lbl for _, lbl in reversed(rebal_hits) if lbl), None)

    spot_flow_ex_rebal_pct: Optional[float] = None
    effective_spot_score = raw_spot_score
    distorted_by_rebal = False

    if any_rebal_label:
        ex_rebal_days = [r for r, lbl in rebal_hits if lbl is None]
        if ex_rebal_days:
            ex_turn = sum(r.market_turnover_b for r in ex_rebal_days)
            if ex_turn > 0:
                ex_spot = sum(r.foreign_spot_net_b for r in ex_rebal_days)
                spot_flow_ex_rebal_pct = (ex_spot / ex_turn) * 100.0
                ex_sell_streak = len(ex_rebal_days) >= 3 and all(
                    r.foreign_spot_net_b < 0 for r in ex_rebal_days[-3:]
                )
                ex_score = _score_spot_flow(spot_flow_ex_rebal_pct, ex_sell_streak)
                if ex_score > raw_spot_score:
                    effective_spot_score = ex_score
                    distorted_by_rebal = True

    max_risk = max(effective_spot_score, sbl_score)
    if max_risk == 2:
        css_class = "is-red"
        if effective_spot_score == 2 and sbl_score == 2:
            verdict = "股借雙殺"
        elif sbl_score == 2:
            verdict = "借券狙擊"
        else:
            verdict = "現貨連倒"
    elif max_risk == 1:
        css_class = "is-amber"
        if distorted_by_rebal:
            verdict = "調整日失真"
        elif effective_spot_score == 1 and sbl_score == 1:
            verdict = "偏空調節"
        elif sbl_score == 1:
            verdict = "借券增溫"
        else:
            verdict = "逢高調節"
    else:
        css_class = "is-green"
        verdict = "反手回補" if (spot_sum_5d > 0 and sbl_diff_wan <= 0) else "籌碼穩定"

    meta_parts = [f"5D現貨 {spot_flow_5d_pct:+.2f}%"]
    if distorted_by_rebal and spot_flow_ex_rebal_pct is not None:
        meta_parts.append(f"剔除調整 {spot_flow_ex_rebal_pct:+.2f}%")
    meta_parts.append(f"5D借券 {sbl_chg_5d_pct:+.2f}% ({sbl_diff_wan:+.1f}萬張)")

    return SpotSblTileResult(
        css_class=css_class,
        verdict=verdict,
        meta_text=" · ".join(meta_parts),
        rebalance_tag=any_rebal_label,
        spot_score=effective_spot_score,
        sbl_score=sbl_score,
        spot_flow_5d_pct=round(spot_flow_5d_pct, 2),
        spot_flow_ex_rebal_pct=(
            round(spot_flow_ex_rebal_pct, 2) if spot_flow_ex_rebal_pct is not None else None
        ),
        sbl_chg_5d_pct=round(sbl_chg_5d_pct, 2),
    )


def render_tile3_html(res: SpotSblTileResult) -> str:
    tag_html = (
        f'<span class="fi-rebal-tag">{escape(res.rebalance_tag)}</span>'
        if res.rebalance_tag
        else ""
    )
    return f"""<div class="fi-tile {res.css_class}">
  <div class="fi-q-row">
    <span class="fi-q">現貨／借券在倒嗎？</span>
    {tag_html}
  </div>
  <strong class="fi-verdict"><i class="fi-dot"></i>{escape(res.verdict)}</strong>
  <span class="fi-meta">{escape(res.meta_text)}</span>
</div>"""
