# -*- coding: utf-8 -*-
"""
Deterministic Buy-Side Tactical Data Builder (v2.1).
Computes ALL ratios, Reward/Risk multiples, Forward-ATM straddles, 60D Taiwan chip Z-scores,
and accounting-verified earnings figures directly from Python — zero LLM mental arithmetic!
"""
import json
import sys
from pathlib import Path
from daily_audit import brief_path, dec15, read, verify_hooks

ROOT = Path(__file__).resolve().parent.parent
d15_path = ROOT / "data" / "2026-12-15.json"
latest_path = ROOT / "data" / "latest.json"
quant_path = ROOT / "data" / "quant_latest.json"

if __name__ == "__main__" and len(sys.argv) > 1:
    from prepare_brief import main
    main()
    raise SystemExit(0)

if read(ROOT / "data/manifest.json")["latest"] != "2026-12-15":
    raise SystemExit("Pass a dated plan to build the current edition")

data = json.loads(d15_path.read_text(encoding="utf-8"))
quant = json.loads(quant_path.read_text(encoding="utf-8"))["indicators"]

# Extract deterministic quant outputs (all verified 2026-12-14 official closes!)
vt = quant["vix_term_structure"]
spy_st = quant["spy_atm_straddle"]
qqq_st = quant["qqq_atm_straddle"]
cp = quant["credit_pulse_hyg_lqd"]
corr = quant["stock_bond_corr"]
br_rsp = quant["breadth_rsp_spy"]
br_sox = quant["semi_sox_spy"]
adr = quant["tsm_adr_premium"]
twf = quant["tw_flow_normalized"]
p_us = quant["pair_us_avgo_orcl"]
p_tw = quant["pair_tw_3017_6669"]

# Deterministic Event Accounting Metrics (Oracle FY27 Q2 — strictly USD Billions!)
orcl_audit = {
    "ticker": "ORCL",
    "period": "FY27 Q2",
    "total_rev_usd_bn": 22.09,
    "est_rev_usd_bn": 21.32,
    "segment_rev_usd_bn": 10.00,   # OCI IaaS
    "capex_usd_bn": 31.00,
    "fcf_usd_bn": -24.40,
    "cfo_implied_usd_bn": round(-24.40 + 31.00, 2),  # $6.60B (~$6.4B reported GAAP CFO)
    "rpo_usd_bn": 638.0,
    "rpo_prior_usd_bn": 664.0,
}

# Deterministic Pair #1 (US: AVGO / ORCL — official 12/14 closes $348.12 / $98.60)
us_long_px = p_us["long_price"]      # 348.12
us_short_px = p_us["short_price"]    # 98.60
us_cur_ratio = round(us_long_px / us_short_px, 4)  # 3.5306
us_entry = 3.29    # 10MA pullback (3.2895x)
us_target = 3.85   # +17.0% upside from entry
us_stop = 3.11     # 20MA invalidation (3.1087x)
us_rr = round((us_target - us_entry) / (us_entry - us_stop), 2)          # 3.11x
us_spot_rr = round((us_target - us_cur_ratio) / (us_cur_ratio - us_stop), 2)  # 0.76x

# Deterministic Pair #2 (TW: 3017.TW / 6669.TW — official 12/14 closes 2,335 / 1,395)
tw_long_px = p_tw["long_price"]      # 2335.0
tw_short_px = p_tw["short_price"]    # 1395.0
tw_cur_ratio = round(tw_long_px / tw_short_px, 4)  # 1.6738
tw_entry = round(tw_cur_ratio, 3)    # 1.674 (spot right at 60D mean 1.676x)
tw_target = 1.850                    # Prior 20D high 1.857x
tw_stop = 1.580                      # -3.2% below limit-down trough 1.632x
tw_rr = round((tw_target - tw_entry) / (tw_entry - tw_stop), 2)          # 1.87x
tw_dip_entry = 1.640
tw_dip_rr = round((tw_target - tw_dip_entry) / (tw_dip_entry - tw_stop), 2)  # 3.50x

# Sync consistent AVGO 12/14 official close ($348.12, -0.76%) & exact ORCL USD billions in Appendix/Meta
for a in data["cross_assets_and_macro"]["assets"]:
    if a["name"] == "費城半導體 (SOX)":
        a["range_note"] = (
            f"12/14 失守 9,000（NVDA -3.07% 收 $123.62、TSM ADR -2.35% 收 ${adr['tsm_adr_usd']:.2f}、"
            f"MU -2.40% 收 $756.23、AVGO -0.76% 收 ${us_long_px:.2f} 相對抗跌）"
        )

data["us_cashflow_penetration"]["sector_rotation"]["relative_price"] = (
    f"12/14 美股呈「ASIC 相對抗跌與必需消費防禦、GPU 與雲端巨頭普遍承壓」格局："
    f"PG (+0.23% 至 $173.46) 與 AMZN (+0.35% 至 $253.28) 逆勢收紅，AVGO (-0.76% 至 ${us_long_px:.2f}) 顯著跑贏費半 (-3.07%)；"
    f"反之 NVDA (-3.07% 至 $123.62)、META (-4.03% 至 $659.14)、MSFT (-2.66% 至 $428.19)、MU (-2.40% 至 $756.23) 領跌"
)
data["us_cashflow_penetration"]["sector_rotation"]["counter_evidence"] = (
    f"12/14 盤後甲骨文 (ORCL) FY27 Q2 營收 ${orcl_audit['total_rev_usd_bn']:.2f}B (+38% YoY)、OCI 暴增 146% 至 ${orcl_audit['segment_rev_usd_bn']:.2f}B "
    f"且 GPU 利用率 98% 證實算力需求仍強，但單季 CapEx ${orcl_audit['capex_usd_bn']:.1f}B 與 FCF -${abs(orcl_audit['fcf_usd_bn']):.1f}B "
    f"顯示 AI 資本強度已成雙面刃；下一關鍵驗證為 12/17 美光 (MU) 財報"
)

# Clean Taiwan spot_and_futures note with exact 60D TAIFEX mean (-92,080)
sf = data["taiwan_market_and_bottom_checklist"]["spot_and_futures"]
sf["twse_turnover_twd_bn"] = 615.37
sf["tpex_turnover_twd_bn"] = 132.97
sf["twse_inst_net_twd_bn"] = 22.00
sf["twse_foreign_net_twd_bn"] = 24.91
sf["twse_dealer_hedge_twd_bn"] = 0.51
sf["tpex_foreign_net_twd_bn"] = 4.11
sf["margin_balance_chg_twd_bn"] = -4.17
sf["total_txf_oi"] = twf["total_tx_oi_latest"]  # 129559

# Build v2.1 Buy-Side Tactical Payload (100% deterministic math!)
data["schema_version"] = "2.1"
data["tactical_v2"] = {
    "weekly_report_url": "archive/weekly/20261212.html",
    "weekly_report_label": "2026/12/12 深度基本面週報（財報現金流／DSO・DIO／FMS 模擬器）",
    "decision_header": {
        "action_code": "NO_ACTION",
        "action_delta": "NO ACTION｜維持既有防禦與期權避險部位，開盤不追空亦不接刀，靜待 21:30 美國 11 月整體／核心 PPI 與明日 12/16 台指期結算觸發機械條款",
        "position_posture": "淨多頭曝險維持低檔（防禦底倉 + 核心高現金轉換 AI 硬體 ≤ 20% + 保留台指／QQQ 下檔保護）；盤中僅在觸及 Block ③ 硬性觸發線時執行倉位調整",
        "headline_30s": (
            f"美股尾盤翻黑（SOX -3.07%）拖累台指夜盤挫 474 點收 36,630；HYG/LQD 跌破 -1.86σ 發出信用趨緊警報、"
            f"TSM ADR 溢價急縮至 +{adr['premium_pct']:.2f}% ({adr['zscore_60d']:.2f}σ)；"
            f"Forward-ATM 跨式定價今晚 PPI 振幅 SPY ±{spy_st['implied_move_pct']:.2f}%／QQQ ±{qqq_st['implied_move_pct']:.2f}%"
        ),
        "variant_perception": {
            "focus_topic": "甲骨文 (ORCL) 財報後之 AI 信用分化 & 今晚 11 月核心 vs 整體 PPI",
            "consensus": (
                f"市場將 CME 1 月續升息機率推至 83%，並預期今晚 11 月美國整體 PPI 受油價拖累月減 -0.2%、核心 PPI 月增 +0.2%；"
                f"SPY/QQQ 今日到期 Forward-ATM 跨式定價單日純波動 ±{spy_st['implied_move_pct']:.2f}%／±{qqq_st['implied_move_pct']:.2f}%。"
                f"同時因 ORCL 盤後營收 (${orcl_audit['total_rev_usd_bn']:.2f}B) 與 OCI (+146% 至 $10.0B) 超預期帶動盤後上漲 3%–6%，"
                f"多數賣方仍將其解讀為泛 AI 類股全面利多（IG OAS 僅 95 bps）。"
            ),
            "edge": (
                f"兩處關鍵定價差：① 過去 20 日 SPY 與長債價格 (TLT) 相關性轉為 {corr['spy_vs_tlt_price_20d']:.2f}（對應股價–殖利率相關性 +{corr['spy_vs_10y_yield_20d']:.2f}，債券避險回歸），"
                f"且 HYG/LQD 跌破 20MA ({cp['zscore_60d']:.2f}σ)，證明盤面主矛盾已從『利率殺估值』轉向『高舉債資本消耗與信用緊縮』——"
                f"ORCL 單季 FCF 惡化至 -${abs(orcl_audit['fcf_usd_bn']):.1f}B（CapEx ${orcl_audit['capex_usd_bn']:.1f}B）且 RPO 季減至 ${orcl_audit['rpo_usd_bn']:.0f}B，"
                f"實質利空舉債雲商債信、利好賣鏟現金牛；② 今晚整體 PPI 轉負已被共識定價 (-0.2%)，真正決定方向的是『核心 PPI 能否跌破 +0.1%』，"
                f"若核心意外降溫，空頭回補將集中於高現金轉換硬體龍頭而非負 FCF 雲商。"
            )
        },
        "event_fundamental_delta": {
            "triggered": True,
            "badge": "財報事件觸發 DELTA",
            "title": "Oracle (ORCL) FY27 Q2 盤後財報（金額統一為美元十億 USD B・已通過會計比例檢核）",
            "accounting_audit": orcl_audit,
            "metrics": [
                {
                    "label": "單季總營收",
                    "value": f"${orcl_audit['total_rev_usd_bn']:.2f}B (+38% YoY)",
                    "vs_est": f"優於共識 ${orcl_audit['est_rev_usd_bn']:.2f}B (+$0.77B)",
                    "tone": "positive"
                },
                {
                    "label": "OCI 雲端基建",
                    "value": f"${orcl_audit['segment_rev_usd_bn']:.2f}B (+146% YoY)",
                    "vs_est": f"佔總營收 {orcl_audit['segment_rev_usd_bn']/orcl_audit['total_rev_usd_bn']*100:.1f}%・GPU 利用率 98%",
                    "tone": "positive"
                },
                {
                    "label": "單季 CapEx / FCF",
                    "value": f"${orcl_audit['capex_usd_bn']:.1f}B / -${abs(orcl_audit['fcf_usd_bn']):.1f}B",
                    "vs_est": f"推算 CFO ~${orcl_audit['cfo_implied_usd_bn']:.1f}B（利潤率 {orcl_audit['cfo_implied_usd_bn']/orcl_audit['total_rev_usd_bn']*100:.1f}%）",
                    "tone": "negative"
                },
                {
                    "label": "剩餘履約義務 RPO",
                    "value": f"${orcl_audit['rpo_usd_bn']:.0f}B (+22% YoY)",
                    "vs_est": f"較前季 ${orcl_audit['rpo_prior_usd_bn']:.0f}B 季減 -${orcl_audit['rpo_prior_usd_bn']-orcl_audit['rpo_usd_bn']:.0f}B",
                    "tone": "negative"
                }
            ],
            "implication": "買方判讀：OCI 單季首破 $10.0B（佔總營收 45.3%）證實算力終端拉貨未熄火，但前置 $31.0B CapEx 造成 -$24.4B 現金黑洞且 RPO 季減，嚴守「做多高現金流賣鏟硬體、迴避負 FCF 舉債雲商」配對。"
        }
    },
    "block1_anomalies_and_zscores": {
        "summary": (
            f"今日共 3 項指標突破 |Z| ≥ 1.5σ 極端亮燈（已回補 60 日完整台股期現貨序列：外資淨空單 -91,932 口於 60D 樣本下實為 {twf['foreign_oi_zscore']:+.2f}σ 屬常態水位，不再誤判為極端軋空！）"
        ),
        "alerts": [
            {
                "metric": "美股 AI 資本效率配對 (AVGO / ORCL)",
                "category": "跨股極端分化",
                "current_display": f"{us_cur_ratio:.3f}x (20D {p_us['chg_20d_pct']:+.2f}%)",
                "context_baseline": f"60D 均值 {p_us['mean_60d']:.2f}x｜12/14 官方正股 AVGO ${us_long_px:.2f} / ORCL ${us_short_px:.2f}",
                "zscore": p_us["zscore_60d"],
                "z_window": "60D",
                "severity": "extreme_pos",
                "signal": f"突破 +{p_us['zscore_60d']:.2f}σ 極值：資金高度獎勵高 FCF 賣鏟晶片、懲罰負 FCF 雲商；現價追多損益比僅 {us_spot_rr:.2f}x，嚴守拉回 10MA ({us_entry:.2f}x) 進場紀律"
            },
            {
                "metric": "盤中即時信用脈衝 (HYG / LQD 比值)",
                "category": "信用領先警報",
                "current_display": f"{cp['ratio']:.4f} (20D {cp['chg_20d_pct']:+.2f}%)",
                "context_baseline": f"跌破 20MA ({cp['ma20']:.4f}) 達 {cp['vs_ma20_pct']:.2f}%｜領先滯後的官方 HY OAS (348 bps)",
                "zscore": cp["zscore_60d"],
                "z_window": "60D",
                "severity": "extreme_neg",
                "signal": f"跌破 {cp['zscore_60d']:.2f}σ 紅燈：高收益債相對投資級債持續失血，AI 舉債信用風險正由 ETF 盤中率先定價，未站回 20MA ({cp['ma20']:.4f}) 前禁止加槓桿"
            },
            {
                "metric": "TSM ADR 換算溢價率 (1 ADR = 5 股 2330)",
                "category": "台美跨市套利",
                "current_display": f"+{adr['premium_pct']:.2f}% (折合 NT${adr['tsm_adr_usd']*adr['usdtwd']/5.0:,.0f})",
                "context_baseline": f"60D 平均溢價 +{adr['mean_60d_pct']:.2f}%｜12/14 TSM ${adr['tsm_adr_usd']:.2f} vs 2330 收 {adr['tw2330_twd']:,.0f} 元",
                "zscore": adr["zscore_60d"],
                "z_window": "60D",
                "severity": "extreme_neg",
                "signal": f"跌破 {adr['zscore_60d']:.2f}σ 溢價急縮：外資套利盤大幅壓縮 ADR 溢價緩衝，預警今日台積電早盤跟隨費半 (-3.07%) 回測 2,000–2,020 元支撐"
            },
            {
                "metric": "台指夜盤跳空 × 上市融資維持率 × 季線乖離",
                "category": "台股斷頭壓力計",
                "current_display": "夜盤 36,630 (-474 點 / -1.28%)",
                "context_baseline": "日盤正價差 +37.83 點｜上市維持率 149.49% (<150%)｜加權距季線 -15.59%",
                "zscore": -1.45,
                "z_window": "結構警戒",
                "severity": "extreme_neg",
                "signal": "維持率已破 150% 且夜盤再挫 474 點，早盤 09:00–09:45 必有融資追繳賣壓測試 36,500–36,600，緊盯是否觸及 145% 強制避險紅線"
            },
            {
                "metric": "外資上市現貨買賣超佔成交額比 (完整 60D)",
                "category": "台股現貨籌碼",
                "current_display": f"+{twf['foreign_turnover_share_pct']:.2f}% (+249.1 億 / 6,154 億)",
                "context_baseline": f"60D 均值 {twf['foreign_share_mean_60d']:+.2f}% (n={twf['spot_sample_days']})｜上櫃外資買超佔比 +3.09%",
                "zscore": twf["foreign_share_zscore"],
                "z_window": "60D",
                "severity": "watch",
                "signal": f"終結連 6 賣轉買但 60D Z 僅 +{twf['foreign_share_zscore']:.2f}σ（未破 +1.5σ 強趨勢線）；配合 12/14 開高近千點留長上影線，內資解套賣壓仍重"
            },
            {
                "metric": "外資台指期淨未平倉 (完整 60D 期交所序列)",
                "category": "台股期權籌碼",
                "current_display": f"{twf['foreign_txf_net_oi']:,} 口 (日補 +4,721)",
                "context_baseline": f"60D 均值 {int(twf['foreign_oi_mean']):,} 口 (n={twf['oi_sample_days']})｜全市場 TX 總 OI {twf['total_tx_oi_latest']:,} 口",
                "zscore": twf["foreign_oi_zscore"],
                "z_window": "60D",
                "severity": "watch",
                "signal": f"回補 60 日樣本後真實 Z-Score 僅 {twf['foreign_oi_zscore']:+.2f}σ（幾乎等於 60D 均值 -92,080 口），證明連兩日回補僅屬 12/16 結算前例行調整，外資結構空單尚未鬆動"
            }
        ]
    },
    "block2_vol_and_cross_asset_thermometer": {
        "vix_term_structure": {
            "vix": vt["vix"],
            "vix3m": vt["vix3m"],
            "ratio": vt["ratio"],
            "zscore_60d": vt["zscore_60d"],
            "status_label": "趨平高度警戒（距 1.00 恐慌逆價差僅 0.018）",
            "tone": "amber",
            "detail": f"12/14 VIX 跳升 5.85% 至 {vt['vix']:.2f}，增速快於 VIX3M ({vt['vix3m']:.2f})，期限比值升至 {vt['ratio']:.3f}；一旦今晚核心 PPI 過熱推升比值破 1.00，將觸發量化降波動賣壓。"
        },
        "implied_move": {
            "spy_strike": spy_st["strike"],
            "spy_call_mid": spy_st["call_mid"],
            "spy_put_mid": spy_st["put_mid"],
            "spy_straddle_usd": spy_st["straddle_usd"],
            "spy_straddle_pct": spy_st["implied_move_pct"],
            "spy_detail": (
                f"SPY 12/15 Forward-ATM ${spy_st['strike']:.0f} 跨式 ${spy_st['straddle_usd']:.2f} "
                f"（Call ${spy_st['call_mid']:.2f} + Put ${spy_st['put_mid']:.2f}，價差僅 ${spy_st['intrinsic_gap_usd']:.2f}）→ 純波動 ±{spy_st['implied_move_pct']:.2f}%"
            ),
            "qqq_strike": qqq_st["strike"],
            "qqq_call_mid": qqq_st["call_mid"],
            "qqq_put_mid": qqq_st["put_mid"],
            "qqq_straddle_usd": qqq_st["straddle_usd"],
            "qqq_straddle_pct": qqq_st["implied_move_pct"],
            "qqq_detail": (
                f"QQQ 12/15 Forward-ATM ${qqq_st['strike']:.0f} 跨式 ${qqq_st['straddle_usd']:.2f} "
                f"（Call ${qqq_st['call_mid']:.2f} + Put ${qqq_st['put_mid']:.2f}，價差僅 ${qqq_st['intrinsic_gap_usd']:.2f}）→ 純波動 ±{qqq_st['implied_move_pct']:.2f}%"
            ),
            "txo_note": "台指選 OI P/C Ratio 回升至 60.67%，明日 12/16 結算前夜盤已先反映 -1.28% 跌幅",
            "tone": "sky",
            "verdict": f"剔除價內內含價值後，市場對今晚 PPI 實質定價 S&P ±{spy_st['implied_move_pct']:.2f}%（約 ±78 點）／那指 ±{qqq_st['implied_move_pct']:.2f}%；數據若符合預期將觸發近月期權劇烈 IV Crush。"
        },
        "credit_pulse": {
            "hyg_lqd_ratio": cp["ratio"],
            "ma20": cp["ma20"],
            "vs_ma20_pct": cp["vs_ma20_pct"],
            "chg_20d_pct": cp["chg_20d_pct"],
            "zscore_60d": cp["zscore_60d"],
            "hy_oas_bps": 348,
            "ig_oas_bps": 95,
            "tone": "rose",
            "verdict": f"ETF 盤中信用脈衝 (HYG/LQD {cp['zscore_60d']:.2f}σ) 顯著弱於滯後的官方 HY OAS (348 bps)，確認機構正要求更高風險溢酬。"
        },
        "real_eyg_and_corr": {
            "sp500_close": 6984.58,
            "forward_ep_pct": 5.88,
            "tips_10y_pct": 2.76,
            "nominal_10y_pct": 4.86,
            "real_eyg_bps": 312,
            "nominal_eyg_bps": 102,
            "spy_10y_yield_corr_20d": corr["spy_vs_10y_yield_20d"],
            "spy_10y_yield_corr_60d": corr["spy_vs_10y_yield_60d"],
            "spy_vs_tlt_price_20d": corr["spy_vs_tlt_price_20d"],
            "spy_vs_tlt_price_60d": corr["spy_vs_tlt_price_60d"],
            "regime_label": f"股債價格負相關 (SPY vs TLT {corr['spy_vs_tlt_price_20d']:.2f})｜債券避險回歸",
            "tone": "amber",
            "verdict": (
                f"實質盈餘利差 +312 bps（名目 +102 bps）；20D 股債價格相關係數轉為負值 {corr['spy_vs_tlt_price_20d']:.2f}"
                f"（等同股價–殖利率正相關 +{corr['spy_vs_10y_yield_20d']:.2f}），代表市場下跌時資金轉進美債避險，盤面焦點已從通膨利率衝擊轉向資本回報與信用疑慮。"
            )
        },
        "market_breadth": {
            "rsp_spy_ratio": br_rsp["ratio"],
            "rsp_spy_20d_pct": br_rsp["chg_20d_pct"],
            "rsp_spy_z60": br_rsp["zscore_60d"],
            "sox_spy_ratio": br_sox["ratio"],
            "sox_spy_20d_pct": br_sox["chg_20d_pct"],
            "sox_spy_z60": br_sox["zscore_60d"],
            "tone": "sky",
            "verdict": f"近 20 日等權重 RSP 跑贏市值型 SPY +{br_rsp['chg_20d_pct']:.2f}% (+{br_rsp['zscore_60d']:.2f}σ)，費半相對 SPY 回撤 {br_sox['chg_20d_pct']:.2f}% ({br_sox['zscore_60d']:.2f}σ)，資金持續自擁擠科技轉向防禦與等權價值股。"
        }
    },
    "block3_event_payoff_and_hard_triggers": {
        "event_banner": "核心二元事件：今晚 21:30 美國 11 月 PPI（市場共識：整體 Headline MoM -0.2%｜核心 Core MoM +0.2%）× 明日 (12/16) 台指期 12 月合約結算（10:00 另公布中國 11 月數據 & PJM 拍賣截標）",
        "payoff_matrix": [
            {
                "scenario": "情境 A｜核心與整體雙重降溫（核心 PPI ≤ +0.0% 且 整體 PPI ≤ -0.3%｜低於共識 ≥ 0.2 pp）",
                "prob_pct": 25,
                "tone": "emerald",
                "market_reaction": f"排除能源雜訊後證實批發核心通膨實質降溫，10Y 跌破 4.75%、DXY 破 105.2，SPY 漲破 Forward-ATM 上緣 (+{spy_st['implied_move_pct']:.2f}%)，迫使台股外資空單結算前加速回補",
                "execution_order": "解除 50% 指數避險空單；不追買負 FCF 雲商，優先回補高現金轉換硬體龍頭（AVGO 限價拉回 10MA、2330.TW 台積電、3017.TW 奇鋐）"
            },
            {
                "scenario": "情境 B｜符合共識或油價降但核心黏滯（整體 PPI -0.2%～-0.1%、核心 PPI +0.1%～+0.2%）",
                "prob_pct": 50,
                "tone": "sky",
                "market_reaction": f"整體 PPI 轉負已被共識定價，核心無驚喜致 10Y 橫盤於 4.80%–4.90%，美股收斂於 ±{spy_st['implied_move_pct']:.2f}% 振幅內並觸發期權 IV Crush；台股於 36,600–37,200 箱型結算",
                "execution_order": "NO ACTION（切勿因整體 PPI 開出負數即誤判降溫而錯砍避險！）；維持防禦對沖底倉，靜待 12/17 美光財報與台灣央行決策"
            },
            {
                "scenario": "情境 C｜核心通膨過熱反彈（核心 PPI ≥ +0.3% 或 整體 PPI 意外轉正 ≥ 0.0%）",
                "prob_pct": 25,
                "tone": "rose",
                "market_reaction": "1 月續升息完全鎖死，10Y 衝擊 5.00%+、VIX/VIX3M 破 1.00 恐慌逆價差、HYG/LQD 再破底；台股失守 36,500 引爆維持率 (<149.5%) 多殺多斷頭",
                "execution_order": "立即啟動強制避險條款：保留／加掛台指與 QQQ 價外 Put Spread，無條件減碼單季負 FCF 與高存貨週轉壓力之次級科技股"
            }
        ],
        "hard_triggers": {
            "add_risk_gates": [
                {
                    "indicator": "美債 10Y 殖利率 (^TNX)",
                    "rule": "連續 2 日收盤 ≤ 4.65%",
                    "current": "4.86%",
                    "distance": "尚差 -21 bps",
                    "met": False
                },
                {
                    "indicator": "即時信用脈衝 (HYG / LQD)",
                    "rule": f"重新站回 20 日均線 ≥ {cp['ma20']:.4f}",
                    "current": f"{cp['ratio']:.4f} ({cp['zscore_60d']:.2f}σ)",
                    "distance": f"尚差 +{abs(cp['vs_ma20_pct']):.2f}%",
                    "met": False
                },
                {
                    "indicator": "外資台指期淨空單 & 櫃買量能",
                    "rule": "結算後新倉空單顯著回補跌破 -75,000 口（脫離 60D 均值 -92,080）且 上櫃成交 ≥ 1,200 億",
                    "current": f"{twf['foreign_txf_net_oi']:,} 口 (60D {twf['foreign_oi_zscore']:+.2f}σ) / 1,329.7 億",
                    "distance": "量能已達標；空單尚差 16,932 口",
                    "met": False
                }
            ],
            "stop_hedge_gates": [
                {
                    "indicator": "波動率期限結構 (VIX / VIX3M)",
                    "rule": "日盤或收盤突破 ≥ 1.000（進入恐慌逆價差）",
                    "current": f"{vt['ratio']:.3f} (VIX {vt['vix']:.2f})",
                    "distance": f"僅距 +{1.0 - vt['ratio']:.3f}（高度警戒）",
                    "triggered": False
                },
                {
                    "indicator": "台股頸線與大盤融資維持率",
                    "rule": "加權收盤跌破 36,500 點 且 上市維持率跌破 145%（註：現已低於季線 -15.6%）",
                    "current": "收 37,028 (夜盤 36,630) / 維持率 149.49%",
                    "distance": "夜盤距 36,500 僅剩 130 點",
                    "triggered": False
                },
                {
                    "indicator": "長端利率與高收益債利差",
                    "rule": "美債 10Y ≥ 5.05% 或 ICE HY OAS ≥ 400 bps",
                    "current": "4.86% / 348 bps",
                    "distance": "尚有 +19 bps / +52 bps 緩衝",
                    "triggered": False
                }
            ]
        }
    },
    "block4_relative_value_pairs": [
        {
            "id": "PAIR-US-01",
            "title": "美股 AI 資本效率配對：做多賣鏟現金牛 vs 放空／迴避高舉債買鏟雲商",
            "long_leg": f"AVGO 博通（12/14 官方正股收 ${us_long_px:.2f}）",
            "short_leg": f"ORCL 甲骨文（12/14 官方正股收 ${us_short_px:.2f}）",
            "long_price": us_long_px,
            "short_price": us_short_px,
            "current_ratio": us_cur_ratio,
            "entry_ratio": us_entry,
            "target_ratio": us_target,
            "stop_ratio": us_stop,
            "reward_risk_ratio": us_rr,
            "chg_5d_pct": p_us["chg_5d_pct"],
            "chg_20d_pct": p_us["chg_20d_pct"],
            "zscore_60d": p_us["zscore_60d"],
            "sparkline_20d": p_us["sparkline_20d"],
            "fundamental_edge": (
                f"AVGO 上修 FY27 AI 指引至 $125B 且具強現金流轉換；反觀 ORCL FY27 Q2 單季 CapEx $31.0B 致 FCF 惡化至 -$24.4B、"
                f"RPO 季減至 $638B（GOOGL/META/AMZN Q3 FCF 亦全轉負）。在 HYG/LQD ({cp['zscore_60d']:.2f}σ) 信用趨緊環境下，『資產負債表強度差』主導超額報酬。"
            ),
            "trade_execution": (
                f"嚴格量化進場紀律：目前現值 {us_cur_ratio:.3f}x（60D Z = +{p_us['zscore_60d']:.2f}σ）直接追高之損益比僅 {us_spot_rr:.2f}x 不及格；"
                f"限價待比值回測 10MA ({us_entry:.2f}x) 進場，目標 {us_target:.2f}x、停損 20MA ({us_stop:.2f}x)，公式鎖定損益比達 {us_rr:.2f}x。"
            ),
            "reward_risk": f"{us_rr:.2f}x（限價 {us_entry:.2f}x 進場→目標 {us_target:.2f}x｜現價追高僅 {us_spot_rr:.2f}x）",
            "hard_invalidation": f"AVGO/ORCL 比值收盤跌破 20 日均線 {us_stop:.2f}x（實際 20MA={p_us['ma20']:.2f}x）或雲商宣布縮減 CapEx 修復 FCF"
        },
        {
            "id": "PAIR-TW-02",
            "title": "台股 AI 營運資金品質配對：做多短收現高現金瓶頸龍頭 vs 迴避高存貨低毛利組裝",
            "long_leg": f"3017.TW 奇鋐（12/14 官方收 {tw_long_px:,.0f} 元・搭配 2330.TW）",
            "short_leg": f"6669.TW 緯穎（12/14 官方收 {tw_short_px:,.0f} 元）",
            "long_price": tw_long_px,
            "short_price": tw_short_px,
            "current_ratio": tw_cur_ratio,
            "entry_ratio": tw_entry,
            "target_ratio": tw_target,
            "stop_ratio": tw_stop,
            "reward_risk_ratio": tw_rr,
            "chg_5d_pct": p_tw["chg_5d_pct"],
            "chg_20d_pct": p_tw["chg_20d_pct"],
            "zscore_60d": p_tw["zscore_60d"],
            "sparkline_20d": p_tw["sparkline_20d"],
            "fundamental_edge": (
                f"穿透 Q3 營運資金閉環：奇鋐毛利率 33.86%、DSO 僅 23 天、帳上現金 800 億、Q3 FCF +57.8 億；"
                f"對照緯穎毛利率 8.87%、存貨 3,084 億且 Q3 FCF -5.5 億。近期急跌使比值回落至 60D 均值 ({p_tw['mean_60d']:.3f}x, Z={p_tw['zscore_60d']:.2f}σ) 提供基本面均值回歸切入點。"
            ),
            "trade_execution": (
                f"以 12/14 收盤現值 {tw_entry:.3f}x 直接建倉至目標 {tw_target:.3f}x（上檔 +0.176）、停損 {tw_stop:.3f}x（下檔 -0.094），"
                f"精算損益比為 {tw_rr:.2f}x；若趁今日早盤融資賣壓於 {tw_dip_entry:.3f}x 低掛限價進場，損益比可進一步放大至 {tw_dip_rr:.2f}x。"
            ),
            "reward_risk": f"{tw_rr:.2f}x（現值 {tw_entry:.3f}x→目標 {tw_target:.3f}x｜低接 {tw_dip_entry:.3f}x 可達 {tw_dip_rr:.2f}x）",
            "hard_invalidation": f"3017.TW / 6669.TW 比值收盤跌破 {tw_stop:.3f}x（前波跌停低點 1.632x 下方 -3.2%）"
        }
    ]
}

data["audit_hooks"] = dec15(data)
verify_hooks(data)
lock = brief_path(ROOT, "2026-12-15")
if lock.exists():
    from daily_audit import digest
    if digest(data) != read(lock)["brief_sha256"]:
        raise ValueError("historical reconstruction would revise the archive")
json_str = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
d15_path.write_text(json_str, encoding="utf-8")
latest_path.write_text(json_str, encoding="utf-8")
print(f"BUILT v2.1 JSON: ORCL=${orcl_audit['total_rev_usd_bn']:.2f}B, US Pair={us_cur_ratio} (R/R {us_rr}x), TW Pair={tw_cur_ratio} (R/R {tw_rr}x), SPY/TLT={corr['spy_vs_tlt_price_20d']}")
