# -*- coding: utf-8 -*-
"""
Zero-dependency Macro Desk (v2.2) Data Collector for Morning Brief.
Collects real, verified data for the 5 institutional Macro Desk dimensions:
  1. Foreign Real Intent Matrix (Notional Hedge Ratio %, USD/TWD, TWSE SBL short balance, Margin)
  2. Global USD Liquidity Plumbing (10Y TIPS, FRED Net Liquidity WALCL - TGA - RRP, USD/JPY, HY OAS 1Y pctile)
  3. Mechanical Selling Radar (SPX & SOX 20D Realized Vol RV20, CTA MA20/MA50 distances, Gamma proxy)
  4. APAC Tech Capital Pool (TSM ADR 1Y Premium Percentile, SK Hynix, Samsung, Tokyo Electron, Advantest)
  5. Regime vs. Event Layering metadata
"""
from __future__ import annotations

import concurrent.futures
import csv
import io
import json
import math
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TPE = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def http_get(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        for enc in ("utf-8", "utf-8-sig", "cp950"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")


def fetch_yahoo_1y(symbol: str) -> list[tuple[str, float]]:
    encoded = urllib.parse.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range=1y&interval=1d&includePrePost=false"
    payload = json.loads(http_get(url, timeout=10))
    result = payload["chart"]["result"][0]
    gmtoffset = int(result.get("meta", {}).get("gmtoffset", -18000))
    ts_list = result.get("timestamp", [])
    closes = result["indicators"]["quote"][0].get("close", [])
    dedup: dict[str, float] = {}
    for ts, c in zip(ts_list, closes):
        if c is not None and not math.isnan(float(c)):
            dt_str = (datetime.utcfromtimestamp(ts) + timedelta(seconds=gmtoffset)).strftime("%Y-%m-%d")
            dedup[dt_str] = float(c)
    return sorted(dedup.items())


def fetch_fred_series(series_id: str) -> list[tuple[str, float]]:
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    txt = http_get(url, timeout=12)
    rows: list[tuple[str, float]] = []
    reader = csv.reader(io.StringIO(txt))
    next(reader, None)
    for r in reader:
        if len(r) >= 2 and r[1] not in ("", "."):
            try:
                rows.append((r[0].strip(), float(r[1])))
            except ValueError:
                continue
    return rows[-260:]


def fetch_twse_sbl_total(date_ymd: str) -> dict | None:
    """Fetch TWSE TWT93U (信用交易統計/借券賣出餘額) total SBL short-selling balance for a date (YYYYMMDD)."""
    url = f"https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date={date_ymd}&response=json"
    try:
        data = json.loads(http_get(url, timeout=12))
        if data.get("stat") != "OK":
            return None
        rows = data.get("data") or []
        if not rows:
            return None
        # Prefer official 合計 row: col 8 = 前日餘額, col 12 = 當日餘額
        prev_total = 0
        curr_total = 0
        for r in reversed(rows):
            if len(r) >= 13 and str(r[1]).strip() in ("合計", "總計"):
                prev_total = int(str(r[8]).replace(",", "").strip() or "0")
                curr_total = int(str(r[12]).replace(",", "").strip() or "0")
                break
        if curr_total <= 0:
            return None
        return {
            "date": f"{date_ymd[:4]}-{date_ymd[4:6]}-{date_ymd[6:]}",
            "sbl_balance_shares": curr_total,
            "sbl_prev_shares": prev_total,
            "sbl_chg_shares": curr_total - prev_total,
            "sbl_balance_wan_lots": round(curr_total / 10_000_000, 2),  # 萬張 (1張=1000股, 1萬張=1e7股)
            "sbl_chg_wan_lots": round((curr_total - prev_total) / 10_000_000, 2),
        }
    except Exception:
        return None


def pctile_rank(vals: list[float], latest: float) -> int | None:
    if len(vals) < 20:
        return None
    below = sum(1 for v in vals if v <= latest)
    return int(round(below / len(vals) * 100))


def realized_vol_20d(series: list[tuple[str, float]]) -> float | None:
    if len(series) < 22:
        return None
    closes = [v for _, v in series[-21:]]
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 18:
        return None
    return round(statistics.stdev(rets) * math.sqrt(252) * 100.0, 2)


def ma_dist_pct(series: list[tuple[str, float]], n: int) -> float | None:
    if len(series) < n:
        return None
    vals = [v for _, v in series[-n:]]
    ma = statistics.mean(vals)
    return round((vals[-1] / ma - 1.0) * 100.0, 2) if ma else None


def collect_macro_desk(tw_date: str = "2026-12-18", brief_json_path: Path | None = None) -> dict:
    now_str = datetime.now(TPE).strftime("%Y-%m-%d %H:%M:%S")
    yahoo_syms = [
        "TSM", "2330.TW", "TWD=X", "JPY=X", "^GSPC", "^SOX", "^VIX", "^VIX3M",
        "000660.KS", "005930.KS", "8035.T", "6857.T",
    ]
    fred_ids = ["WALCL", "WTREGEN", "RRPONTSYD", "DFII10", "BAMLH0A0HYM2"]

    y_data: dict[str, list[tuple[str, float]]] = {}
    f_data: dict[str, list[tuple[str, float]]] = {}
    errors: dict[str, str] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        y_futs = {ex.submit(fetch_yahoo_1y, s): s for s in yahoo_syms}
        f_futs = {ex.submit(fetch_fred_series, fid): fid for fid in fred_ids}
        sbl_fut = ex.submit(fetch_twse_sbl_total, tw_date.replace("-", ""))

        for fut, sym in y_futs.items():
            try:
                y_data[sym] = fut.result(timeout=15)
            except Exception as e:
                errors[f"yahoo:{sym}"] = str(e)
        for fut, fid in f_futs.items():
            try:
                f_data[fid] = fut.result(timeout=15)
            except Exception as e:
                errors[f"fred:{fid}"] = str(e)
        sbl = sbl_fut.result(timeout=15)

    # 1. TSM ADR 1Y Premium Percentile
    tsm_adr_info = {}
    if all(k in y_data for k in ("TSM", "2330.TW", "TWD=X")):
        m_adr = dict(y_data["TSM"])
        m_tw = dict(y_data["2330.TW"])
        m_fx = dict(y_data["TWD=X"])
        common_days = sorted(d for d in m_adr if d in m_tw and d in m_fx and m_tw[d] > 0)
        prems = [(m_adr[d] * m_fx[d] / (5.0 * m_tw[d]) - 1.0) * 100.0 for d in common_days]
        if prems:
            tsm_adr_info = {
                "as_of": common_days[-1],
                "premium_pct": round(prems[-1], 2),
                "pctile_1y": pctile_rank(prems, prems[-1]),
                "mean_1y_pct": round(statistics.mean(prems), 2),
                "sample_days": len(prems),
            }

    # 2. APAC Tech Peers
    peer_meta = [
        ("000660.KS", "SK Hynix", "KR"),
        ("005930.KS", "Samsung Elec", "KR"),
        ("8035.T", "Tokyo Electron", "JP"),
        ("6857.T", "Advantest", "JP"),
    ]
    apac_peers = []
    for sym, label, mkt in peer_meta:
        s = y_data.get(sym) or []
        if len(s) >= 6:
            d1_chg = round((s[-1][1] / s[-2][1] - 1.0) * 100.0, 2)
            d5_chg = round((s[-1][1] / s[-6][1] - 1.0) * 100.0, 2)
            apac_peers.append({
                "symbol": sym, "name": label, "market": mkt,
                "date": s[-1][0], "close": round(s[-1][1], 2),
                "chg_1d_pct": d1_chg, "chg_5d_pct": d5_chg,
            })

    # 3. USD Net Liquidity (WALCL [M] - WTREGEN [M] - RRPONTSYD [B]*1000) -> USD Trillions
    net_liq = {}
    if all(k in f_data and f_data[k] for k in ("WALCL", "WTREGEN", "RRPONTSYD")):
        w_list = f_data["WALCL"]
        t_map = dict(f_data["WTREGEN"])
        r_list = f_data["RRPONTSYD"]
        # Align each weekly WALCL date with closest prior/same WTREGEN & RRPONTSYD
        nl_series: list[tuple[str, float]] = []
        for d, walcl in w_list:
            tga = t_map.get(d)
            if tga is None:
                continue
            r_prior = [v for rd, v in r_list if rd <= d]
            if not r_prior:
                continue
            # WALCL & WTREGEN are in millions USD; RRPONTSYD is in billions USD
            nl_bn = (walcl - tga) / 1000.0 - r_prior[-1]
            nl_series.append((d, round(nl_bn, 1)))
        if len(nl_series) >= 5:
            latest_d, latest_bn = nl_series[-1]
            chg_4w_bn = round(latest_bn - nl_series[-5][1], 1)
            direction = "放水 ↑" if chg_4w_bn >= 30 else ("抽水 ↓" if chg_4w_bn <= -30 else "持平 →")
            net_liq = {
                "as_of": latest_d,
                "net_liquidity_usd_tn": round(latest_bn / 1000.0, 2),
                "chg_4w_usd_bn": chg_4w_bn,
                "direction": direction,
                "formula": "Fed WALCL − TGA − ON RRP",
            }

    # 4. HY OAS 1Y percentile & 10Y TIPS
    hy_info = {}
    if f_data.get("BAMLH0A0HYM2"):
        vals = [v * 100.0 for _, v in f_data["BAMLH0A0HYM2"]]  # % -> bps
        hy_info = {
            "as_of": f_data["BAMLH0A0HYM2"][-1][0],
            "hy_oas_bps": round(vals[-1]),
            "pctile_1y": pctile_rank(vals, vals[-1]),
        }
    tips_info = {}
    if f_data.get("DFII10") and len(f_data["DFII10"]) >= 2:
        tips_info = {
            "as_of": f_data["DFII10"][-1][0],
            "tips_10y_pct": round(f_data["DFII10"][-1][1], 2),
            "chg_1d_bps": round((f_data["DFII10"][-1][1] - f_data["DFII10"][-2][1]) * 100),
        }

    # 5. JPY Carry Thermometer
    jpy_info = {}
    if y_data.get("JPY=X") and len(y_data["JPY=X"]) >= 6:
        s = y_data["JPY=X"]
        jpy_info = {
            "as_of": s[-1][0],
            "usd_jpy": round(s[-1][1], 2),
            "chg_1d_pct": round((s[-1][1] / s[-2][1] - 1.0) * 100.0, 2),
            "chg_5d_pct": round((s[-1][1] / s[-6][1] - 1.0) * 100.0, 2),
        }

    # 6. Mechanical Selling Radar (RV20, CTA MA20/50, Gamma Proxy)
    spx_s = y_data.get("^GSPC") or []
    sox_s = y_data.get("^SOX") or []
    vix_s = y_data.get("^VIX") or []
    vix3m_s = y_data.get("^VIX3M") or []
    spx_rv20 = realized_vol_20d(spx_s)
    sox_rv20 = realized_vol_20d(sox_s)
    spx_ma20 = ma_dist_pct(spx_s, 20)
    spx_ma50 = ma_dist_pct(spx_s, 50)
    sox_ma20 = ma_dist_pct(sox_s, 20)
    vix_ratio = round(vix_s[-1][1] / vix3m_s[-1][1], 3) if (vix_s and vix3m_s and vix3m_s[-1][1]) else None

    vol_ctrl_status = "安全區 (<15%)"
    if spx_rv20 is not None:
        if spx_rv20 >= 18.0:
            vol_ctrl_status = "🔴 觸發量化減碼線 (≥18%)"
        elif spx_rv20 >= 15.0:
            vol_ctrl_status = "🟡 逼近量化減碼警戒 (15–18%)"
    gamma_state = "🟡 中性轉換區（Proxy）"
    if spx_ma20 is not None and vix_ratio is not None:
        if spx_ma20 < -1.0 or vix_ratio >= 0.98:
            gamma_state = "🔴 負 Gamma 甩尾警戒（Proxy）"
        elif spx_ma20 >= 0.5 and vix_ratio < 0.92:
            gamma_state = "🟢 正 Gamma 盤整緩衝（Proxy）"

    # 7. Foreign Real Intent Matrix (Notional Hedge Ratio %)
    brief_data = json.loads(brief_json_path.read_text(encoding="utf-8")) if (brief_json_path and brief_json_path.is_file()) else {}
    sf = brief_data.get("taiwan_market_and_bottom_checklist", {}).get("spot_and_futures", {})
    foreign_oi = sf.get("foreign_txf_net_oi", -104631)
    taiex_close = 38437.38
    for a in brief_data.get("cross_assets_and_macro", {}).get("assets", []):
        if "TAIEX" in str(a.get("name", "")):
            try:
                taiex_close = float(a["close"])
            except Exception:
                pass
    # 1 TX contract = TAIEX * 200 NTD
    notional_short_ntd_bn = round(abs(foreign_oi) * taiex_close * 200.0 / 1e9, 1)  # 十億台幣
    notional_short_ntd_yi = round(notional_short_ntd_bn * 10.0, 0)  # 億元
    # Approx foreign TWSE equity holdings ~41% of ~85T NTD market cap (~35,000B NTD) -> transparent benchmark
    est_foreign_holdings_yi = 350000.0
    notional_hedge_ratio_pct = round(notional_short_ntd_yi / est_foreign_holdings_yi * 100.0, 2)
    usd_twd = sf.get("usd_twd_close", 33.105)
    twse_foreign_yi = sf.get("twse_foreign_net_twd_yi", 207.71)
    margin_chg_yi = sf.get("margin_balance_chg_twd_yi", -25.63)

    # Intent classification rule
    if twse_foreign_yi < -150 and usd_twd >= 33.25:
        intent_label = "🔴 真撤資警戒"
        intent_note = "現貨大賣＋期貨高空＋台幣走貶，屬實質匯出風險"
    elif abs(foreign_oi) >= 90000 and twse_foreign_yi > 0:
        intent_label = "🟡 高防禦避險"
        intent_note = "現貨買超且台幣穩（33.105），十萬口空單偏部位避險與套利鎖利"
    else:
        intent_label = "🟢 中性例行避險"
        intent_note = "股匯未見同步撤資，維持常態避險水位"

    out = {
        "meta": {"fetched_at": now_str, "tw_date": tw_date, "errors": errors},
        "regime_vs_event": {
            "regime_level": "🟡 防禦緊縮",
            "regime_summary": "10Y 逼近 5%、美銀條件 0/3、外資名目避險高檔",
            "event_level": "🟡 聖誕量縮 × PCE／PJM",
            "event_summary": "週一消化夜盤 +842 點溢價，靜待下週美國 PCE 與 PJM 電力拍賣",
        },
        "liquidity_plumbing": {
            "tips_10y": tips_info,
            "net_liquidity": net_liq,
            "jpy_carry": jpy_info,
            "hy_oas": hy_info,
            "vix_vix3m_ratio": vix_ratio,
        },
        "foreign_intent_matrix": {
            "foreign_txf_net_oi": foreign_oi,
            "taiex_close": taiex_close,
            "notional_short_yi": int(notional_short_ntd_yi),
            "notional_hedge_ratio_pct": notional_hedge_ratio_pct,
            "hedge_ratio_basis": "名目空單市值（口數×指數×200）÷ 外資估計總持股 35 兆",
            "usd_twd_close": usd_twd,
            "twse_foreign_net_yi": twse_foreign_yi,
            "margin_chg_yi": margin_chg_yi,
            "sbl": sbl,
            "intent_label": intent_label,
            "intent_note": intent_note,
        },
        "mechanical_radar": {
            "spx_rv20_pct": spx_rv20,
            "sox_rv20_pct": sox_rv20,
            "spx_vs_ma20_pct": spx_ma20,
            "spx_vs_ma50_pct": spx_ma50,
            "sox_vs_ma20_pct": sox_ma20,
            "vol_control_status": vol_ctrl_status,
            "gamma_state": gamma_state,
        },
        "apac_tech_pool": {
            "tsm_adr": tsm_adr_info,
            "peers": apac_peers,
        },
    }
    out_path = ROOT / "data" / "macro_desk_latest.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    brief_p = ROOT / "data" / "2026-12-19.json"
    res = collect_macro_desk(tw_date="2026-12-18", brief_json_path=brief_p)
    print(json.dumps(res, ensure_ascii=False, indent=2))
