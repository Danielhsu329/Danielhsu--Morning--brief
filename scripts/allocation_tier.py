# -*- coding: utf-8 -*-
"""Block 03 three-tier allocation state machine and Block 04 anti-drift pair entry bands (v2.2)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence


@dataclass(frozen=True)
class GateSnapshot:
    """Block 03 structural gates and stop/hedge status."""
    us10y_pass: bool            # 10Y closes <= 4.65% for 2 consecutive days
    hyg_lqd_pass: bool          # HYG/LQD >= 20MA
    foreign_flow_pass: bool     # foreign intent green / net short < 75,000 and TPEx turnover >= 120B
    hard_stop_breached: bool    # any Stop/Hedge line triggered
    foreign_red_alert: bool     # Card A flags true foreign withdrawal


@dataclass(frozen=True)
class TierDecision:
    tier: Literal["HEDGE", "ROTATE_ONLY", "SCALE_IN", "FULL_ADD"]
    ai_cap_pct: int
    allow_internal_rotation: bool
    missing_gates: int
    summary_badge: str


def evaluate_allocation_tier(g: GateSnapshot) -> TierDecision:
    passed = sum([g.us10y_pass, g.hyg_lqd_pass, g.foreign_flow_pass])
    missing = 3 - passed
    if g.hard_stop_breached:
        return TierDecision("HEDGE", 15, False, missing,
                            "觸發避險紅線｜暫停換股與加碼（現金拉高至 50%）")
    if passed == 3 and not g.foreign_red_alert:
        return TierDecision("FULL_ADD", 45, True, 0, "結構全亮（3/3）｜開放滿倉加碼（AI 上限 45%）")
    if passed == 2 and not g.foreign_red_alert:
        return TierDecision("SCALE_IN", 35, True, 1, "試單解鎖（2/3）｜允許分批加碼 1/3（AI 上限 35%）")
    return TierDecision("ROTATE_ONLY", 25, True, missing,
                        f"艙內換股開放（AI 維持 ≤ 25%）｜總倉加碼鎖定（缺 {missing} 項）")


@dataclass(frozen=True)
class PairSetup:
    pair_id: str
    mode: Literal["reversion", "trend"]
    close_ratio: float
    ma10: float
    ma20: float
    mean_60d: float
    std_60d: float
    recent_5d_ratios: Sequence[float]  # oldest -> newest, last one is today's close


@dataclass(frozen=True)
class PairPlanResult:
    entry_low: float
    entry_high: float
    anchor_entry: float
    anchor_source: str
    target: float
    stop: float
    planned_rr: float
    is_in_zone: bool
    is_stabilized: bool
    action_status: str
    css_class: str


def evaluate_pair_setup(p: PairSetup, tier: TierDecision) -> PairPlanResult:
    if p.std_60d <= 0 or len(p.recent_5d_ratios) < 3:
        raise ValueError("std_60d 須大於 0，且需提供至少 3 個交易日比值序列")
    z60 = (p.close_ratio - p.mean_60d) / p.std_60d

    if p.mode == "reversion":
        entry_low = round(p.mean_60d - 1.50 * p.std_60d, 3)
        entry_high = round(p.mean_60d - 0.80 * p.std_60d, 3)
        stop = round(p.mean_60d - 1.90 * p.std_60d, 3)
        target = round(p.mean_60d + 0.55 * p.std_60d, 3)
        prev_ratio = p.recent_5d_ratios[-2]
        min_prev = min(p.recent_5d_ratios[:-1])
        is_stabilized = (p.close_ratio >= prev_ratio) and (p.close_ratio >= min_prev)
        source = "stat_band"
    else:
        entry_low = round(min(p.ma20, p.ma10), 3)
        entry_high = round(max(p.ma20, p.ma10), 3)
        stop = round(p.ma20 * 0.967, 3)
        target = round(p.mean_60d + 2.60 * p.std_60d, 3)
        is_stabilized = (p.close_ratio >= p.ma20) and (z60 < 1.50)
        source = "ma_band"

    anchor_entry = round((entry_low + entry_high) / 2.0, 3)
    risk = max(anchor_entry - stop, 1e-6)
    planned_rr = round((target - anchor_entry) / risk, 2)
    is_in_zone = entry_low <= p.close_ratio <= entry_high

    if not tier.allow_internal_rotation:
        status, css = "避險紅線鎖定（暫停所有配對與換股）", "is-red"
    elif p.close_ratio <= stop:
        status, css = f"跌破失效線 {stop:.3f}x（暫停介入）", "is-red"
    elif p.mode == "trend" and z60 >= 1.50:
        status, css = f"過熱不追（Z={z60:+.2f}σ，等拉回 {entry_low:.3f}–{entry_high:.3f}x）", "is-muted"
    elif is_in_zone and is_stabilized:
        if tier.tier in ("SCALE_IN", "FULL_ADD"):
            status, css = f"達標執行（區間 {entry_low:.3f}–{entry_high:.3f}x 已止穩）", "is-green"
        else:
            status, css = f"開放艙內換股（AI ≤ {tier.ai_cap_pct}%，賣弱換強）", "is-green"
    elif is_in_zone:
        status, css = "進入區間・等止穩（收盤翻揚即開放 25% 額度內換股）", "is-amber"
    else:
        status, css = f"觀察中（目標區間 {entry_low:.3f}–{entry_high:.3f}x）", "is-muted"

    return PairPlanResult(entry_low, entry_high, anchor_entry, source, target, stop, planned_rr,
                          is_in_zone, is_stabilized, status, css)
