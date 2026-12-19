# -*- coding: utf-8 -*-
"""Write Block 03 tier decision and Block 04 anti-drift entry bands into a tactical_v2 edition.

Usage: python scripts/enrich_v22_plan.py [YYYY-MM-DD]   (updates data/<date>.json and data/latest.json)
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from pathlib import Path

from allocation_tier import GateSnapshot, PairSetup, evaluate_allocation_tier, evaluate_pair_setup

ROOT = Path(__file__).resolve().parent.parent
PAIR_MODE = {"PAIR-TW-02": "reversion", "PAIR-US-01": "trend"}
PAIR_SERIES = {"PAIR-TW-02": ("3017.TW", "6669.TW"), "PAIR-US-01": ("AVGO", "ORCL")}
SCENARIO_TEMPLATES = {
    "A_BULL": "結構綠燈過 2/3 且外資意圖非紅燈，啟動 Tier 1 試單（AI 上限 35%，分批進場 1/3）；待 3/3 全過切入 Tier 2 滿倉（AI 上限 45%），全面執行 Block 04 達標配對。",
    "B_BASE": "維持 Tier 0 艙內換股（總倉位觀望、AI 上限 25%、禁融資追高）。Stop 紅線未破前，僅依 Block 04 主膠囊於既有 25% 額度內賣弱換強或中性對沖，不拉高淨多頭。",
    "C_BEAR": "任一 Stop / Hedge 紅線觸發即轉 HEDGE 強制避險：全面鎖定 Block 04 換股與新倉，AI 上限縮減至 15%，汰弱留強、加掛 Put 保護，現金與短債拉高至 50%。",
}
TONE_TO_TEMPLATE = {"emerald": "A_BULL", "sky": "B_BASE", "rose": "C_BEAR"}
TRADE_TAIL = "總倉位加碼未達標前不拉高淨多頭；達標前僅依主膠囊狀態於既有 25% AI 額度內換股。"


def _warn_if_cache_stale(edition, cache):
    """The fixed bands need the latest closes in data/timeseries_cache.json (run fetch_quant_metrics.py first)."""
    meta = edition.get("meta", {})
    for sym, want in (("3017.TW", meta.get("tw_trade_date")), ("AVGO", meta.get("us_trade_date"))):
        have = cache[sym][-1][0] if cache.get(sym) else None
        if want and have and have < want:
            print(f"WARNING: timeseries_cache {sym} last close {have} < brief session {want}; "
                  f"run scripts/fetch_quant_metrics.py before enrich (last point is aligned to the audited ratio).")


def _series(cache, long_sym, short_sym, latest_ratio):
    short = dict(cache[short_sym])
    pts = [v / short[d] for d, v in cache[long_sym] if d in short and short[d]]
    last_dates = cache[long_sym][-1][0]
    # The cache can lag one session: anchor the final point to the audited close ratio.
    if abs(pts[-1] - latest_ratio) > 1e-4:
        pts.append(latest_ratio)
    return pts, last_dates


def enrich(edition: dict, cache: dict) -> dict:
    tv2 = edition["tactical_v2"]
    b3 = tv2["block3_event_payoff_and_hard_triggers"]
    gates = b3["hard_triggers"]["add_risk_gates"]
    stops = b3["hard_triggers"]["stop_hedge_gates"]
    fim_tiles = ((tv2.get("macro_desk") or {}).get("foreign_intent_matrix") or {}).get("intent_tiles") or []
    fx_red = len(fim_tiles) > 1 and fim_tiles[1].get("cls") == "is-red"
    spot_not_green = len(fim_tiles) > 2 and fim_tiles[2].get("cls") != "is-green"
    snap = GateSnapshot(
        us10y_pass=bool(gates[0].get("met")),
        hyg_lqd_pass=bool(gates[1].get("met")),
        foreign_flow_pass=bool(gates[2].get("met")),
        hard_stop_breached=any(g.get("triggered") for g in stops),
        foreign_red_alert=bool(fx_red and spot_not_green),
    )
    tier = evaluate_allocation_tier(snap)
    b3["tier_decision"] = {
        "tier": tier.tier, "ai_cap_pct": tier.ai_cap_pct,
        "allow_internal_rotation": tier.allow_internal_rotation,
        "missing_gates": tier.missing_gates, "summary_badge": tier.summary_badge,
        "gates": [
            {"label": "HYG/LQD 守 20MA", "passed": snap.hyg_lqd_pass},
            {"label": f"10Y 連 2 日 ≤ 4.65%（現 {gates[0].get('current')}）", "passed": snap.us10y_pass},
            {"label": "外資意圖轉綠／淨空 < 7.5 萬口", "passed": snap.foreign_flow_pass},
        ],
    }

    b3["scenario_action_templates"] = SCENARIO_TEMPLATES
    for row in b3.get("payoff_matrix", []):
        key = TONE_TO_TEMPLATE.get(row.get("tone"))
        if key:
            row["execution_order"] = SCENARIO_TEMPLATES[key]

    for pair in tv2["block4_relative_value_pairs"]:
        pid = pair["id"]
        if pid not in PAIR_MODE:
            continue
        pts, _ = _series(cache, *PAIR_SERIES[pid], pair["current_ratio"])
        w60, w20, w10 = pts[-60:], pts[-20:], pts[-10:]
        setup = PairSetup(pid, PAIR_MODE[pid], pair["current_ratio"], st.mean(w10), st.mean(w20),
                          st.mean(w60), st.stdev(w60), pts[-5:])
        res = evaluate_pair_setup(setup, tier)
        old = {k: pair.get(k) for k in ("entry_ratio", "target_ratio", "stop_ratio")}
        pair.update(
            entry_low=res.entry_low, entry_high=res.entry_high, anchor_entry=res.anchor_entry,
            anchor_source=res.anchor_source, entry_ratio=res.anchor_entry,
            target_ratio=res.target, stop_ratio=res.stop, reward_risk_ratio=res.planned_rr,
            planned_rr=res.planned_rr, is_in_zone=res.is_in_zone, is_stabilized=res.is_stabilized,
            action_status=res.action_status, status_css=res.css_class,
            lock_sub=(f"總倉位加碼鎖定（缺 {tier.missing_gates} 項 Block 03 結構門檻）"
                      if tier.tier == "ROTATE_ONLY" else ""),
            reward_risk=f"{res.planned_rr:.2f}x（固定錨點 {res.anchor_entry:.3f}x，目標 {res.target:.3f}x，停損 {res.stop:.3f}x）",
        )
        text = pair.get("trade_execution", "")
        text = re.sub(r"才評估\s*[\d.]+x\s*條件限價。",
                      f"才評估加碼；進場區間固定為 {res.entry_low:.3f}–{res.entry_high:.3f}x（錨點 {res.anchor_entry:.3f}x）。", text)
        text = text.replace("門檻未確認前不下單。", TRADE_TAIL)
        pair["trade_execution"] = text
        inval = pair.get("hard_invalidation", "")
        pair["hard_invalidation"] = re.sub(r"跌破\s*[\d.]+x", f"跌破 {res.stop:.3f}x", inval, count=1)
        print(pid, old, "->", res)
    return edition


def main():
    day = sys.argv[1] if len(sys.argv) > 1 else json.loads((ROOT / "data/manifest.json").read_text(encoding="utf-8"))["latest"]
    cache = json.loads((ROOT / "data/timeseries_cache.json").read_text(encoding="utf-8"))["yahoo"]
    for name in (f"{day}.json", "latest.json"):
        path = ROOT / "data" / name
        data = json.loads(path.read_text(encoding="utf-8"))
        _warn_if_cache_stale(data, cache)
        enrich(data, cache)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("ENRICHED", day)


if __name__ == "__main__":
    main()
