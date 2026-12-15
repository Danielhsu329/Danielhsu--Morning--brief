# -*- coding: utf-8 -*-
"""
Fixes the 2026-12-15 10x unit scaling fields, syncs exact Cboe/TAIFEX exchange closes,
and enriches data/2026-12-15.json & data/latest.json with schema_version 2.0 (tactical_v2)
for the 3-Minute Buy-Side 4-Block Tactical Dashboard.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
d15_path = ROOT / "data" / "2026-12-15.json"
latest_path = ROOT / "data" / "latest.json"
quant_path = ROOT / "data" / "quant_latest.json"

data = json.loads(d15_path.read_text(encoding="utf-8"))
quant = json.loads(quant_path.read_text(encoding="utf-8"))["indicators"]

# 1. Fix the 10x unit scaling bug in spot_and_futures (all *_twd_bn must be 十億元 = 億元 / 10)
sf = data["taiwan_market_and_bottom_checklist"]["spot_and_futures"]
sf["twse_turnover_twd_bn"] = 615.37       # 6,153.71 億元
sf["tpex_turnover_twd_bn"] = 132.97       # 1,329.66 億元
sf["twse_inst_net_twd_bn"] = 22.00        # +219.97 億元 -> +22.00 十億元
sf["twse_foreign_net_twd_bn"] = 24.91     # +249.07 億元 -> +24.91 十億元
sf["twse_dealer_hedge_twd_bn"] = 0.51     # +5.10 億元   -> +0.51 十億元
sf["tpex_foreign_net_twd_bn"] = 4.11      # +41.14 億元  -> +4.11 十億元
sf["margin_balance_chg_twd_bn"] = -4.17   # -41.70 億元  -> -4.17 十億元
sf["total_txf_oi"] = 129559               # TAIFEX official all-market TX general-session total OI on 2026-12-14
sf["note"] = (
    "12/14 加權收 37,028.17 點 (+213.78 / +0.58%，低於季線 43,868 點達 -15.59%)，一般盤成交 6,153.71 億；"
    "上市三大法人買超 219.97 億（外資終結連 6 賣轉買超 +249.07 億、佔大盤成交比 +4.05%；投信 -30.66 億；自營商合計 +1.55 億：自行 -3.56／避險 +5.10）。"
    "上櫃跌 1.28% 收 286.98 點但成交額放量至 1,329.66 億（上櫃三大法人 +43.60 億：外資 +41.14 億、投信 +3.17 億、自營 -0.71 億）。"
    "上市融資續減 41.70 億至 4,196.54 億（維持率跌破 150% 至 149.49%）、上櫃融資減 18.10 億至 1,298.49 億。"
    "台指期日盤收 37,066 點（正價差 +37.83 點），期交所官方全市場台指期（TX）總未平倉 129,559 口，外資淨空單續補 4,721 口至 -91,932 口；"
    "選擇權 OI P/C Ratio 升至 60.67%。12/15 05:00 夜盤（官方歸屬 12/15）跌 474 點收 36,630 點；台幣收 33.040 元。"
)

# Sync exact Cboe VIX (24.61) & Cboe 10Y (^TNX 4.86%) in cross_assets_and_macro
for a in data["cross_assets_and_macro"]["assets"]:
    if a["name"] == "美國 10 年期公債殖利率":
        a["close"] = 4.86
        a["daily_chg"] = "-2.3 bps (vs 12/11 4.883%)"
        a["range_note"] = "12/14 Cboe ^TNX 官方收盤 4.859% (~4.86%)，美股下跌時殖利率同步微降（20D 股債相關性轉正至 +0.52）"
    elif a["name"] == "美債 2s10s 利差":
        a["close"] = 12
        a["daily_chg"] = "-2 bps (vs 12/11 +14 bps)"
        a["range_note"] = "12/14 10Y (4.86%) 減 2Y (4.74%) 實數計算為 +12 bps"
    elif a["name"] == "10 年期平衡通膨率":
        a["close"] = 2.10
        a["daily_chg"] = "-1 bp (vs 12/11 2.11%)"
        a["range_note"] = "10Y 名目 (4.86%) 減 10Y TIPS (2.76%) 實數計算為 2.10%，今晚 21:30 PPI 檢驗"
    elif a["name"] == "Cboe VIX 恐慌指數":
        a["close"] = 24.61
        a["daily_chg"] = "+5.85% (+1.36 vs 12/11 23.25)"
        a["range_note"] = "12/14 Cboe 官方收盤跳升至 24.61（VIX3M 25.06，VIX/VIX3M 達 0.982 逼近 1.0 逆價差警戒）"
        a["note"] = "12/14 Cboe 官方收盤 24.61"
    elif a["name"] == "費城半導體 (SOX)":
        a["range_note"] = "12/14 失守 9,000（NVDA -3.07% 收 $123.62、TSM ADR -2.35% 收 $323.20、MU -2.40% 收 $756.23，僅 AVGO +4.00% 逆勢收 $364.84）"

# 2. Build Buy-Side v2 Schema (3-Minute Decision-Forcing 4-Block Tactical Dashboard)
data["schema_version"] = "2.0"
data["tactical_v2"] = {
    "weekly_report_url": "archive/weekly/20261212.html",
    "weekly_report_label": "2026/12/12 深度基本面週報（財報現金流／DSO・DIO／FMS 模擬器）",
    "decision_header": {
        "action_code": "NO_ACTION",
        "action_delta": "NO ACTION｜維持既有防禦與期權避險部位，開盤不追空亦不接刀，靜待 21:30 美國 PPI 與明日 12/16 台指期結算觸發機械條款",
        "position_posture": "淨多頭曝險維持低檔（防禦底倉 + 核心高現金轉換 AI 硬體 ≤ 20% + 保留台指／QQQ 下檔保護）；盤中僅在觸及 Block ③ 硬性觸發線時執行倉位調整",
        "headline_30s": "美股尾盤翻黑（SOX -3.07%）拖累台指夜盤挫 474 點收 36,630；HYG/LQD 跌破 -1.86σ 發出信用趨緊警報、TSM ADR 溢價急縮至 +4.19%（-1.58σ），今晚 PPI 定價 ±1.17% 決戰利率與信用雙重分水嶺",
        "variant_perception": {
            "focus_topic": "甲骨文 (ORCL) 財報後之 AI 信用分化 & 今晚 11 月美國 PPI 通膨傳導",
            "consensus": "市場將 CME 1 月續升息機率推至 83%，SPY/QQQ 今日到期 ATM Straddle 定價單日振幅 ±1.17%／±1.57%；同時因 ORCL 盤後營收 ($220.9B) 與 OCI (+146%) 超預期上漲 3%–6%，多數賣方仍將其視為泛 AI 類股全面反彈訊號（IG OAS 僅 95 bps）。",
            "edge": "兩處關鍵定價錯誤：① 股債 20D 滾動相關性已翻正至 +0.52 且 HYG/LQD 跌破 20MA (-1.86σ)，顯示盤面主矛盾已從『單純利率殺估值』轉為『高舉債資本消耗的信用緊縮』——ORCL 單季 -$244 億 FCF（CapEx $310 億）且 RPO 季減 $260 億，實質利空買鏟雲商債信、利好高現金轉換賣鏟端（AVGO/台積電/奇鋐）；② WTI 暴跌破 $78 對批發端 PPI 的壓抑速度易被線性共識低估，若今晚 PPI 月增 ≤0%，高空單結算軋空彈性將集中於無舉債疑慮的硬體瓶頸股。"
        },
        "event_fundamental_delta": {
            "triggered": True,
            "badge": "財報事件觸發 DELTA",
            "title": "Oracle (ORCL) FY27 Q2 盤後財報（僅於事件當日彈出，慢變數詳見週報）",
            "metrics": [
                {"label": "總營收", "value": "$220.9B (+38% YoY)", "vs_est": "優於共識 $213.2B", "tone": "positive"},
                {"label": "OCI 雲端基建", "value": "$10.0B (+146% YoY)", "vs_est": "GPU 利用率達 98%", "tone": "positive"},
                {"label": "單季 CapEx / FCF", "value": "$31.0B / -$24.4B", "vs_est": "前置拉貨致巨額現金消耗", "tone": "negative"},
                {"label": "剩餘履約義務 RPO", "value": "$638B (+22% YoY)", "vs_est": "季減 -$26B (低於前季 $664B)", "tone": "negative"}
            ],
            "implication": "買方判讀：算力終端需求未熄火（支撐上游晶圓／ASIC／散熱），但二線雲商資產負債表惡化加速，嚴格維持「做多賣鏟現金牛、迴避負 FCF 舉債雲商」配對。"
        }
    },
    "block1_anomalies_and_zscores": {
        "summary": "今日共 4 項指標突破 |Z| ≥ 1.5σ 極端門檻、2 項逼近臨界警戒（台股籌碼全面改採成交佔比與 60D/區間標準化 Z-Score 過濾雜訊）",
        "alerts": [
            {
                "metric": "美股 AI 資本效率配對 (AVGO / ORCL)",
                "category": "跨股極端分化",
                "current_display": "3.531x (20D +27.54%)",
                "context_baseline": "60D 均值 2.98x｜AVGO +4.00% vs ORCL 正股 $98.60",
                "zscore": 2.63,
                "z_window": "60D",
                "severity": "extreme_pos",
                "signal": "突破 +2.6σ 極值：資金極度獎勵高 FCF 客製化晶片、懲罰負 FCF 舉債雲商；短線過熱不追高，等拉回 10MA 承接"
            },
            {
                "metric": "盤中即時信用脈衝 (HYG / LQD 比值)",
                "category": "信用領先警報",
                "current_display": "0.7317 (20D -2.22%)",
                "context_baseline": "跌破 20MA (0.7384) 達 -0.90%｜領先滯後的官方 HY OAS (348 bps)",
                "zscore": -1.86,
                "z_window": "60D",
                "severity": "extreme_neg",
                "signal": "跌破 -1.8σ 紅燈：高收益債相對投資級債持續失血，AI 基建舉債疑慮正在ETF盤中率先定價，未站回 0.7384 前禁止放大槓桿"
            },
            {
                "metric": "TSM ADR 換算溢價率 (1 ADR = 5 股 2330)",
                "category": "台美跨市套利",
                "current_display": "+4.19% (折合 NT$2,136)",
                "context_baseline": "60D 平均溢價 +12.07%｜12/14 TSM $323.20 (-2.35%) vs 2330 收 2,050 元",
                "zscore": -1.58,
                "z_window": "60D",
                "severity": "extreme_neg",
                "signal": "跌破 -1.5σ 溢價急縮：外資套利盤大幅收斂 ADR 溢價緩衝，預警今日台積電現貨早盤跟隨費半 (-3.07%) 回測 2,000–2,020 元壓力"
            },
            {
                "metric": "外資台指期淨未平倉 (-91,932 口)",
                "category": "台股期權籌碼",
                "current_display": "-91,932 口 (單日回補 +4,721)",
                "context_baseline": "近月均值 -102,524 口｜全市場 TX 總 OI 129,559 口｜明日 12/16 結算",
                "zscore": 1.73,
                "z_window": "13D 滾動",
                "severity": "extreme_pos",
                "signal": "回補達 +1.73σ（連兩日減空逾 8,000 口創 11 月初以來最輕空單）：結算前空方獲利了結提供下檔緩衝，惟絕對空單逾 9 萬口仍未翻多"
            },
            {
                "metric": "外資上市現貨買賣超佔成交額比",
                "category": "台股現貨籌碼",
                "current_display": "+4.05% (+249.1 億 / 6,154 億)",
                "context_baseline": "終結連 6 賣｜上櫃外資同步買超佔比 +3.09% (+41.1 億 / 1,330 億)",
                "zscore": 1.39,
                "z_window": "13D 滾動",
                "severity": "watch",
                "signal": "正向修復 (+1.39σ) 惟未突破 +1.5σ 強趨勢門檻；配合 12/14 開高近千點後留長上影線，顯示內資高檔解套賣壓仍重"
            },
            {
                "metric": "台指夜盤跳空 × 上市融資維持率 × 季線乖離",
                "category": "台股斷頭壓力計",
                "current_display": "夜盤 36,630 (-474 點 / -1.28%)",
                "context_baseline": "日盤正價差 +37.83 點｜上市維持率 149.49% (<150%)｜加權距季線 -15.59%",
                "zscore": -1.45,
                "z_window": "結構警戒",
                "severity": "extreme_neg",
                "signal": "維持率已破 150% 警戒且夜盤再跌 474 點，早盤 09:00–09:45 必有融資追繳斷頭賣壓測試 36,500–36,600，觀察低檔承接量能"
            }
        ]
    },
    "block2_vol_and_cross_asset_thermometer": {
        "vix_term_structure": {
            "vix": 24.61,
            "vix3m": 25.06,
            "ratio": 0.982,
            "zscore_60d": 0.66,
            "status_label": "趨平高度警戒（距 1.00 恐慌逆價差僅 0.018）",
            "tone": "amber",
            "detail": "12/14 VIX 跳升 5.85% 至 24.61，增速快於 VIX3M (25.06)，期限比值升至 0.982；一旦今晚 PPI 過熱推升比值破 1.00，將觸發量化系統性降波動賣壓。"
        },
        "implied_move": {
            "spy_straddle_pct": 1.17,
            "spy_detail": "SPY 12/15 到期 $697 ATM 跨式 $8.13（Call $5.20 + Put $2.94）→ 隱含 ±1.17%（約 ±81 點 S&P）",
            "qqq_straddle_pct": 1.57,
            "qqq_detail": "QQQ 12/15 到期 $632 ATM 跨式 $9.91（Call $5.92 + Put $3.99）→ 隱含 ±1.57%",
            "txo_note": "台指選 OI P/C Ratio 回升至 60.67%（日增 +4.92 pp），明日 12/16 月結算前夜盤已先反映 -1.28% 跌幅",
            "tone": "sky",
            "verdict": "市場對今晚 PPI 已定價 S&P ±1.17%／那指 ±1.57% 單日波動；若數據僅微幅偏離預期，追買近月期權將遭遇劇烈 IV Crush。"
        },
        "credit_pulse": {
            "hyg_lqd_ratio": 0.7317,
            "ma20": 0.7384,
            "vs_ma20_pct": -0.90,
            "chg_20d_pct": -2.22,
            "zscore_60d": -1.86,
            "hy_oas_bps": 348,
            "ig_oas_bps": 95,
            "tone": "rose",
            "verdict": "ETF 盤中信用脈衝 (HYG/LQD -1.86σ) 顯著弱於滯後的官方 OAS，確認機構正要求更高的垃圾債風險溢酬。"
        },
        "real_eyg_and_corr": {
            "sp500_close": 6984.58,
            "forward_ep_pct": 5.88,
            "tips_10y_pct": 2.76,
            "nominal_10y_pct": 4.86,
            "real_eyg_bps": 312,
            "nominal_eyg_bps": 102,
            "spy_10y_corr_20d": 0.52,
            "spy_10y_corr_60d": 0.30,
            "regime_label": "股債正相關 (+0.52)｜資本回報疑慮／避險主導",
            "tone": "amber",
            "verdict": "實質盈餘利差 +312 bps（名目僅 +102 bps）；20D 股債相關性翻正至 +0.52（美股跌、美債殖利率微降），代表當下殺盤核心在企業資本回報疑慮而非單純殖利率衝擊。"
        },
        "market_breadth": {
            "rsp_spy_ratio": 0.3014,
            "rsp_spy_20d_pct": 2.82,
            "rsp_spy_z60": 1.35,
            "sox_spy_ratio": 12.7412,
            "sox_spy_20d_pct": -5.27,
            "sox_spy_z60": -1.04,
            "tone": "sky",
            "verdict": "過去 20 日等權重 RSP 跑贏市值型 SPY +2.82% (+1.35σ)，而費半相對 SPY 回撤 -5.27% (-1.04σ)，確認機構資金自擁擠科技撤往防禦與等權價值股。"
        }
    },
    "block3_event_payoff_and_hard_triggers": {
        "event_banner": "核心二元事件：今晚 21:30 美國 11 月 PPI 生產者物價 × 明日 (12/16) 台指期 12 月合約結算（今日 10:00 另公布中國 11 月工業／零售數據 & PJM 電力拍賣截標）",
        "payoff_matrix": [
            {
                "scenario": "情境 A｜PPI 顯著降溫（MoM ≤ 0.0% 或低於預期 ≥ 0.2 pp）",
                "prob_pct": 25,
                "tone": "emerald",
                "market_reaction": "10Y 美債跌破 4.75%、DXY 回落破 105.2，SPY 漲幅突破 Straddle 上緣 (> +1.2%)，引爆外資 9.19 萬口台指空單於明日結算前被迫軋空回補",
                "execution_order": "解除 50% 指數避險空單；不追買負 FCF 雲端股，優先回補高現金轉換率核心硬體（AVGO、2330.TW 台積電、3017.TW 奇鋐）至基準上限"
            },
            {
                "scenario": "情境 B｜PPI 符合共識（MoM +0.1% ～ +0.2%）",
                "prob_pct": 50,
                "tone": "sky",
                "market_reaction": "10Y 續困 4.80%–4.90%，美股震盪收斂於 ±1.17% 隱含振幅內並觸發期權 IV Crush；台股於 36,600–37,200 箱型換手結算",
                "execution_order": "NO ACTION（維持既有防禦底倉與對沖比例）；若有近月買方避險部位可逢高獲利減碼以規避波動率壓縮，靜待 12/17 美光財報與台灣央行決策"
            },
            {
                "scenario": "情境 C｜PPI 過熱反彈（MoM ≥ +0.3% 且核心服務上揚）",
                "prob_pct": 25,
                "tone": "rose",
                "market_reaction": "1 月續升息完全鎖死，10Y 測試 5.00%+、VIX/VIX3M 衝破 1.00 逆價差、HYG/LQD 破底；台股失守 36,500 引發維持率 (<149.5%) 多殺多斷頭潮",
                "execution_order": "立即啟動強制避險條款：保留／加掛台指與 QQQ 下檔保護（Put Spread），無條件砍除單季負 FCF 或高存貨週轉壓力之次級科技股"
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
                    "rule": "重新站回 20 日均線 ≥ 0.7384",
                    "current": "0.7317 (-1.86σ)",
                    "distance": "尚差 +0.91%",
                    "met": False
                },
                {
                    "indicator": "外資台指期淨空單 & 櫃買量能",
                    "rule": "結算後新倉空單跌破 -75,000 口 且 上櫃成交 ≥ 1,200 億",
                    "current": "-91,932 口 / 1,329.7 億",
                    "distance": "量能已達標；空單尚差 16,932 口",
                    "met": False
                }
            ],
            "stop_hedge_gates": [
                {
                    "indicator": "波動率期限結構 (VIX / VIX3M)",
                    "rule": "日盤或收盤突破 ≥ 1.000（進入恐慌逆價差）",
                    "current": "0.982 (VIX 24.61)",
                    "distance": "僅距 +0.018（高度緊戒）",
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
            "long_leg": "AVGO 博通（或 AVGO + NVDA 賣鏟組）",
            "short_leg": "ORCL 甲骨文（或負 FCF 舉債擴張雲端組）",
            "current_ratio": 3.5306,
            "chg_5d_pct": 7.89,
            "chg_20d_pct": 27.54,
            "zscore_60d": 2.63,
            "sparkline_20d": quant["pair_us_avgo_orcl"]["sparkline_20d"],
            "fundamental_edge": "AVGO 上修 FY27 AI 指引至 $1,250 億且享極高自由現金流轉換率（NVDA FCF/CFO 亦高達 90.8%）；反觀 ORCL FY27 Q2 單季燒掉 -$244 億 FCF（GOOGL/META/AMZN Q3 FCF 亦全數轉負）。在高實質利率 (2.76%) 與 HYG/LQD 轉弱環境下，『資產負債表強度差』持續主導超額報酬。",
            "trade_execution": "60D Z-Score 已達 +2.63σ 極值區，切忌現價追高單一比值；執行上採「既有部位移動停利，新倉待比值回測 10 日線 (~3.28x) 分批建倉」並對沖半導體 Beta。",
            "reward_risk": "2.6x（目標比值 3.85x）",
            "hard_invalidation": "AVGO/ORCL 比值收盤跌破 20 日均線 (3.12x) 或雲端巨頭宣布削減 CapEx 轉為修復 FCF"
        },
        {
            "id": "PAIR-TW-02",
            "title": "台股 AI 營運資金品質配對：做多短收現高現金瓶頸龍頭 vs 迴避高存貨低毛利組裝",
            "long_leg": "3017.TW 奇鋐（搭配 2330.TW 台積電底倉）",
            "short_leg": "6669.TW 緯穎（或高存貨／單季負 FCF 硬體組）",
            "current_ratio": 1.6738,
            "chg_5d_pct": -6.21,
            "chg_20d_pct": -7.45,
            "zscore_60d": -0.02,
            "sparkline_20d": quant["pair_tw_3017_6669"]["sparkline_20d"],
            "fundamental_edge": "穿透 Q3 營運資金閉環：奇鋐毛利率 33.86%、DSO 僅 23 天、帳上現金 800 億、Q3 FCF +57.8 億且 11 月營收連 5 月創高；對照緯穎毛利率僅 8.87%、存貨高達 3,084 億且 Q3 FCF 為負 (-5.5 億)。上週五融資清洗錯殺使奇鋐/緯穎比值回落 -7.45% 至 60D 均值附近 (Z = -0.02σ)，位置極具均值回歸優勢。",
            "trade_execution": "趁今日早盤大盤隨夜盤 (-474 點) 回測 36,600 消化融資斷頭賣壓時，以 Dollar-Neutral 配對或核心多頭換股方式「買奇鋐（及台積電）／減碼低毛利高存貨整機廠」。",
            "reward_risk": "3.0x（目標比值重返前高 1.85x，潛在相對空間 +10.5%）",
            "hard_invalidation": "3017.TW / 6669.TW 比值收盤跌破 1.580（即前波跌停極端低點 1.632 下方 -3.2%）"
        }
    ]
}

json_str = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
d15_path.write_text(json_str, encoding="utf-8")
latest_path.write_text(json_str, encoding="utf-8")
print("UPDATED data/2026-12-15.json & data/latest.json with schema_version 2.0 and fixed 10x fields!")
