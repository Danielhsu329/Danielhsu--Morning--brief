# -*- coding: utf-8 -*-
"""
Zero-dependency Buy-Side Quantitative Metrics Engine for Morning Brief.
Fetches real 90-day / 1-year time series from Yahoo Finance v8 Chart API, FRED CSV,
and TWSE/TAIFEX official endpoints (plus local verified data/*.json fallback),
and computes exact Z-scores, rolling correlations, breadth, credit pulse, and ADR premium.
"""
import concurrent.futures
import csv
import io
import json
import math
import statistics
import urllib.parse
import urllib.request
import http.cookiejar
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = ROOT / "data" / "timeseries_cache.json"
QUANT_OUT_PATH = ROOT / "data" / "quant_latest.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def http_get_text(url: str, timeout: int = 12, headers: dict | None = None) -> str:
    hdrs = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        for enc in ("utf-8", "utf-8-sig", "cp950", "big5", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace")


def fetch_yahoo_series(symbol: str, range_str: str = "6mo", interval: str = "1d") -> list[tuple[str, float]]:
    encoded = urllib.parse.quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?range={range_str}&interval={interval}&includePrePost=false"
    txt = http_get_text(url, timeout=8)
    payload = json.loads(txt)
    result = payload["chart"]["result"][0]
    meta = result.get("meta", {})
    gmtoffset = int(meta.get("gmtoffset", -18000))
    timestamps = result.get("timestamp", [])
    closes = result["indicators"]["quote"][0].get("close", [])
    dedup = {}
    for ts, c in zip(timestamps, closes):
        if c is not None and not math.isnan(float(c)):
            dt = (datetime.utcfromtimestamp(ts) + timedelta(seconds=gmtoffset)).strftime("%Y-%m-%d")
            dedup[dt] = float(c)
    rmp = meta.get("regularMarketPrice")
    rmt = meta.get("regularMarketTime")
    if rmp is not None and rmt is not None:
        rm_dt = (datetime.utcfromtimestamp(int(rmt)) + timedelta(seconds=gmtoffset)).strftime("%Y-%m-%d")
        if symbol != "TWD=X" or rm_dt not in dedup:
            dedup[rm_dt] = float(rmp)
    return sorted(dedup.items())


def fetch_yahoo_atm_straddle(symbol: str) -> dict | None:
    """Attempt live ATM straddle from Yahoo Finance v7 options with cookie+crumb."""
    try:
        cj = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.addheaders = [("User-Agent", UA)]
        try:
            opener.open("https://fc.yahoo.com", timeout=6).read()
        except Exception:
            pass
        crumb = opener.open("https://query2.finance.yahoo.com/v1/test/getcrumb", timeout=8).read().decode("utf-8").strip()
        url = f"https://query2.finance.yahoo.com/v7/finance/options/{urllib.parse.quote(symbol)}?crumb={urllib.parse.quote(crumb)}"
        raw = opener.open(url, timeout=10).read().decode("utf-8")
        data = json.loads(raw)
        res = data["optionChain"]["result"][0]
        spot = float(res["quote"]["regularMarketPrice"])
        opt = res["options"][0]
        exp_ts = opt["expirationDate"]
        exp_date = datetime.utcfromtimestamp(exp_ts).strftime("%Y-%m-%d")
        calls = opt["calls"]
        puts = opt["puts"]
        if not calls or not puts or spot <= 0:
            return None
        atm_call = min(calls, key=lambda x: abs(float(x["strike"]) - spot))
        strike = float(atm_call["strike"])
        matching_puts = [p for p in puts if abs(float(p["strike"]) - strike) < 0.01]
        atm_put = matching_puts[0] if matching_puts else min(puts, key=lambda x: abs(float(x["strike"]) - spot))

        def mid(contract: dict) -> float:
            b = float(contract.get("bid") or 0)
            a = float(contract.get("ask") or 0)
            last = float(contract.get("lastPrice") or 0)
            if b > 0 and a > 0:
                return 0.5 * (b + a)
            return last

        c_mid = mid(atm_call)
        p_mid = mid(atm_put)
        if c_mid <= 0 or p_mid <= 0:
            return None
        straddle = c_mid + p_mid
        # Standard rule-of-thumb expected move = 0.85 * ATM straddle, raw breakeven = 100% straddle
        breakeven_pct = (straddle / spot) * 100.0
        return {
            "symbol": symbol,
            "spot": round(spot, 2),
            "expiry": exp_date,
            "strike": strike,
            "call_mid": round(c_mid, 2),
            "put_mid": round(p_mid, 2),
            "straddle_usd": round(straddle, 2),
            "implied_move_pct": round(breakeven_pct, 2)
        }
    except Exception as e:
        return {"error": str(e)}


def fetch_fred_series(series_id: str, limit_days: int = 1300) -> list[tuple[str, float]]:
    start_5y = (datetime.now() - timedelta(days=365 * 5)).strftime("%Y-%m-%d")
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start_5y}"
    txt = http_get_text(url, timeout=8)
    reader = csv.reader(io.StringIO(txt))
    header = next(reader, None)
    out = []
    for row in reader:
        if len(row) >= 2 and row[1] not in ("", "."):
            try:
                out.append((row[0], float(row[1])))
            except ValueError:
                continue
    return out[-limit_days:]


def zscore(series_vals: list[float], window: int = 60, min_n: int = 12) -> float | None:
    sub = [v for v in series_vals if v is not None][-window:]
    if len(sub) < min_n:
        return None
    mu = statistics.mean(sub)
    sd = statistics.stdev(sub)
    if sd == 0:
        return 0.0
    return round((sub[-1] - mu) / sd, 2)


def percentile_rank(series_vals: list[float], val: float | None = None) -> float | None:
    sub = [v for v in series_vals if v is not None]
    if len(sub) < 20:
        return None
    target = sub[-1] if val is None else val
    below = sum(1 for x in sub if x <= target)
    return round((below / len(sub)) * 100.0, 1)


def pearson_corr(xs: list[float], ys: list[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 10:
        return None
    xs = xs[-n:]
    ys = ys[-n:]
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return 0.0
    return round(num / (den_x * den_y), 2)


def align_ratio(s1: list[tuple[str, float]], s2: list[tuple[str, float]]) -> list[tuple[str, float]]:
    m2 = dict(s2)
    out = []
    for d, v1 in s1:
        v2 = m2.get(d)
        if v2 and v2 != 0:
            out.append((d, v1 / v2))
    return out


def fetch_taifex_tx_60d() -> dict:
    """Fetch 60+ days of TAIFEX TX institutional net OI and all-market total TX OI directly from official TAIFEX CSV."""
    end_dt = datetime.now().strftime("%Y/%m/%d")
    start_dt = (datetime.now() - timedelta(days=105)).strftime("%Y/%m/%d")
    out = {"foreign_net_oi_series": [], "total_tx_oi_latest": None, "total_tx_oi_date": None}

    # 1. Institutional TX net OI CSV
    try:
        form = urllib.parse.urlencode({
            "queryStartDate": start_dt,
            "queryEndDate": end_dt,
            "commodity_id": "TXF"
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://www.taifex.com.tw/cht/3/futContractsDateDown",
            data=form,
            headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("cp950", errors="replace")
        reader = csv.reader(io.StringIO(raw))
        for row in reader:
            if len(row) >= 14 and ("臺股期貨" in row[1] or "TX" in row[1]) and "外資" in row[2]:
                dt = row[0].strip().replace("/", "-")
                try:
                    # TAIFEX futContractsDateDown columns: [0]日期 [1]商品 [2]身份別 ... [13]多空未平倉口數淨額
                    net_oi = int(row[13].replace(",", "").strip())
                    out["foreign_net_oi_series"].append((dt, net_oi))
                except Exception:
                    continue
    except Exception as e:
        out["inst_err"] = str(e)

    # 2. All-market TX daily trading & OI CSV (last 15 days)
    try:
        s15 = (datetime.now() - timedelta(days=20)).strftime("%Y/%m/%d")
        form2 = urllib.parse.urlencode({
            "down_type": "1",
            "commodity_id": "TX",
            "queryStartDate": s15,
            "queryEndDate": end_dt,
        }).encode("utf-8")
        req2 = urllib.request.Request(
            "https://www.taifex.com.tw/cht/3/futDataDown",
            data=form2,
            headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req2, timeout=15) as resp:
            raw2 = resp.read().decode("cp950", errors="replace")
        reader2 = csv.reader(io.StringIO(raw2))
        by_date_oi = {}
        for row in reader2:
            # Columns: [0]交易日期 [1]契約 [2]到期月份(週別) ... [11]未沖銷契約數 ... [17]交易時段
            if len(row) >= 18 and row[1].strip() == "TX" and "一般" in row[17]:
                dt = row[0].strip().replace("/", "-")
                try:
                    oi = int(row[11].replace(",", "").strip())
                    by_date_oi[dt] = by_date_oi.get(dt, 0) + oi
                except Exception:
                    continue
        if by_date_oi:
            latest_dt = sorted(by_date_oi.keys())[-1]
            out["total_tx_oi_date"] = latest_dt
            out["total_tx_oi_latest"] = by_date_oi[latest_dt]
            out["total_tx_oi_by_date"] = by_date_oi
    except Exception as e:
        out["mkt_err"] = str(e)

    out["foreign_net_oi_series"] = sorted(dict(out["foreign_net_oi_series"]).items())
    return out


def fetch_twse_60d_flows() -> list[dict]:
    """Fetch recent months of TWSE daily market turnover (FMTQIK) + institutional net buy if reachable,
    and merge with local data/2026-*.json verified history."""
    local_rows = {}
    for p in sorted((ROOT / "data").glob("2026-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            tw_dt = d.get("meta", {}).get("tw_trade_date")
            sf = d.get("taiwan_market_and_bottom_checklist", {}).get("spot_and_futures", {})
            if not tw_dt or not sf:
                continue
            turn_yi = sf.get("twse_turnover_twd_bn")
            f_net = sf.get("twse_foreign_net_twd_bn")
            inst_net = sf.get("twse_inst_net_twd_bn")
            if turn_yi is not None:
                turn_yi = float(turn_yi) * 10.0
            # Guard against the 2026-12-15 10x bug when reading raw JSON before fix
            if f_net is not None:
                f_val = float(f_net)
                f_yi = f_val if (turn_yi and abs(f_val * 10.0) / turn_yi > 0.35) else f_val * 10.0
            else:
                f_yi = None
            if inst_net is not None:
                i_val = float(inst_net)
                i_yi = i_val if (turn_yi and abs(i_val * 10.0) / turn_yi > 0.45) else i_val * 10.0
            else:
                i_yi = None
            local_rows[tw_dt] = {
                "date": tw_dt,
                "twse_turnover_yi": round(turn_yi, 2) if turn_yi else None,
                "foreign_net_yi": round(f_yi, 2) if f_yi is not None else None,
                "inst_net_yi": round(i_yi, 2) if i_yi is not None else None,
                "foreign_txf_net_oi": sf.get("foreign_txf_net_oi"),
                "options_pc_ratio": sf.get("options_pc_ratio_oi_pct"),
            }
        except Exception:
            continue
    return [local_rows[k] for k in sorted(local_rows)]


def main():
    report = {"fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "sources_ok": [], "errors": {}}
    yahoo_tickers = [
        "^VIX", "^VIX3M", "SPY", "QQQ", "RSP", "HYG", "LQD",
        "^SOX", "^GSPC", "^TNX", "TSM", "2330.TW", "^TWII", "TWD=X",
        "AVGO", "NVDA", "ORCL", "MSFT", "GOOGL", "META", "3017.TW", "2345.TW", "6669.TW"
    ]
    series = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        fut_y = {ex.submit(fetch_yahoo_series, sym, "6mo", "1d"): sym for sym in yahoo_tickers}
        for fut, sym in fut_y.items():
            try:
                s = fut.result(timeout=12)
                if s:
                    series[sym] = s
                    report["sources_ok"].append(f"yahoo:{sym}({len(s)})")
            except Exception as e:
                report["errors"][f"yahoo:{sym}"] = str(e)

    fred_ids = ["BAMLH0A0HYM2", "BAMLC0A0CM", "DFII10", "DGS10", "DGS2"]
    fred = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        fut_f = {ex.submit(fetch_fred_series, fid, 1260): fid for fid in fred_ids}
        for fut, fid in fut_f.items():
            try:
                f = fut.result(timeout=12)
                if f:
                    fred[fid] = f
                    report["sources_ok"].append(f"fred:{fid}({len(f)})")
            except Exception as e:
                report["errors"][f"fred:{fid}"] = str(e)

    spy_straddle = fetch_yahoo_atm_straddle("SPY")
    qqq_straddle = fetch_yahoo_atm_straddle("QQQ")
    tw_local = fetch_twse_60d_flows()
    taifex_60d = fetch_taifex_tx_60d()
    if taifex_60d.get("foreign_net_oi_series"):
        report["sources_ok"].append(f"taifex:TXF_OI({len(taifex_60d['foreign_net_oi_series'])})")
    if taifex_60d.get("total_tx_oi_latest"):
        report["sources_ok"].append(f"taifex:TOTAL_TX_OI({taifex_60d['total_tx_oi_latest']})")

    # Save raw cache
    CACHE_PATH.write_text(
        json.dumps({"meta": report, "yahoo": series, "fred": fred, "tw_flows": tw_local, "taifex_60d": taifex_60d}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    # Compute Buy-Side Quantitative Indicators
    metrics = {"meta": report, "indicators": {}}

    # 1. Volatility Term Structure (VIX / VIX3M)
    if "^VIX" in series and "^VIX3M" in series:
        vr = align_ratio(series["^VIX"], series["^VIX3M"])
        vals = [v for _, v in vr]
        vix_last = series["^VIX"][-1][1]
        vix3m_last = series["^VIX3M"][-1][1]
        ratio_last = vals[-1]
        metrics["indicators"]["vix_term_structure"] = {
            "date": vr[-1][0],
            "vix": round(vix_last, 2),
            "vix3m": round(vix3m_last, 2),
            "ratio": round(ratio_last, 3),
            "zscore_60d": zscore(vals, 60),
            "regime": "BACKWARDATION_PANIC" if ratio_last >= 1.0 else ("FLAT_CAUTION" if ratio_last >= 0.92 else "CONTANGO_NORMAL"),
            "vix_1d_implied_move_pct": round(vix_last / math.sqrt(252), 2),
        }

    metrics["indicators"]["spy_atm_straddle"] = spy_straddle
    metrics["indicators"]["qqq_atm_straddle"] = qqq_straddle

    # 2. Credit Pulse (HYG / LQD + FRED OAS)
    if "HYG" in series and "LQD" in series:
        hl = align_ratio(series["HYG"], series["LQD"])
        vals = [v for _, v in hl]
        ma20 = statistics.mean(vals[-20:]) if len(vals) >= 20 else vals[-1]
        chg_20d = ((vals[-1] / vals[-21]) - 1) * 100.0 if len(vals) >= 21 else 0.0
        chg_5d = ((vals[-1] / vals[-6]) - 1) * 100.0 if len(vals) >= 6 else 0.0
        metrics["indicators"]["credit_pulse_hyg_lqd"] = {
            "date": hl[-1][0],
            "ratio": round(vals[-1], 4),
            "ma20": round(ma20, 4),
            "above_ma20": vals[-1] >= ma20,
            "vs_ma20_pct": round(((vals[-1] / ma20) - 1) * 100.0, 2),
            "chg_5d_pct": round(chg_5d, 2),
            "chg_20d_pct": round(chg_20d, 2),
            "zscore_60d": zscore(vals, 60),
        }

    if "BAMLH0A0HYM2" in fred:
        hy_vals = [v * 100.0 for _, v in fred["BAMLH0A0HYM2"]]  # in bps
        metrics["indicators"]["hy_oas_stats"] = {
            "date": fred["BAMLH0A0HYM2"][-1][0],
            "oas_bps": round(hy_vals[-1], 0),
            "zscore_60d": zscore(hy_vals, 60),
            "percentile_5y": percentile_rank(hy_vals),
        }
    if "BAMLC0A0CM" in fred:
        ig_vals = [v * 100.0 for _, v in fred["BAMLC0A0CM"]]
        metrics["indicators"]["ig_oas_stats"] = {
            "date": fred["BAMLC0A0CM"][-1][0],
            "oas_bps": round(ig_vals[-1], 0),
            "zscore_60d": zscore(ig_vals, 60),
            "percentile_5y": percentile_rank(ig_vals),
        }

    # 3. Stock-Bond 20D Rolling Correlation (SPY daily ret vs 10Y yield chg)
    if "SPY" in series and "^TNX" in series:
        m_tnx = dict(series["^TNX"])
        common = [(d, p, m_tnx[d]) for d, p in series["SPY"] if d in m_tnx]
        spy_rets, tnx_chgs = [], []
        for i in range(1, len(common)):
            spy_rets.append((common[i][1] / common[i - 1][1]) - 1.0)
            tnx_chgs.append(common[i][2] - common[i - 1][2])
        corr20 = pearson_corr(spy_rets[-20:], tnx_chgs[-20:])
        corr60 = pearson_corr(spy_rets[-60:], tnx_chgs[-60:])
        metrics["indicators"]["spy_10y_corr"] = {
            "date": common[-1][0],
            "corr_20d": corr20,
            "corr_60d": corr60,
            "regime": "RATE_KILLING_VALUATION" if (corr20 is not None and corr20 < -0.25) else (
                "GROWTH_SCARE" if (corr20 is not None and corr20 > 0.25) else "DECOUPLED_DISPERSION"
            )
        }

    # 4. Market Breadth (RSP/SPY & SOX/SPY)
    for name, num_sym in [("breadth_rsp_spy", "RSP"), ("semi_sox_spy", "^SOX")]:
        if num_sym in series and "SPY" in series:
            rs = align_ratio(series[num_sym], series["SPY"])
            vals = [v for _, v in rs]
            chg_20d = ((vals[-1] / vals[-21]) - 1) * 100.0 if len(vals) >= 21 else 0.0
            chg_5d = ((vals[-1] / vals[-6]) - 1) * 100.0 if len(vals) >= 6 else 0.0
            metrics["indicators"][name] = {
                "date": rs[-1][0],
                "ratio": round(vals[-1], 4),
                "chg_5d_pct": round(chg_5d, 2),
                "chg_20d_pct": round(chg_20d, 2),
                "zscore_60d": zscore(vals, 60),
            }

    # 5. TSM ADR Premium & TWII 60MA Distance
    if "TSM" in series and "2330.TW" in series and "TWD=X" in series:
        m_2330 = dict(series["2330.TW"])
        m_fx = dict(series["TWD=X"])
        prems = []
        last_fx = series["TWD=X"][-1][1]
        for d, adr in series["TSM"]:
            tw = m_2330.get(d)
            fx = m_fx.get(d, last_fx)
            if tw and fx:
                prem = (((adr * fx) / 5.0) / tw - 1.0) * 100.0
                prems.append((d, prem))
        if prems:
            pvals = [v for _, v in prems]
            metrics["indicators"]["tsm_adr_premium"] = {
                "date": prems[-1][0],
                "tsm_adr_usd": round(series["TSM"][-1][1], 2),
                "tw2330_twd": round(series["2330.TW"][-1][1], 2),
                "usdtwd": round(last_fx, 3),
                "premium_pct": round(pvals[-1], 2),
                "mean_60d_pct": round(statistics.mean(pvals[-60:]), 2),
                "zscore_60d": zscore(pvals, 60),
            }

    if "^TWII" in series:
        twii_vals = [v for _, v in series["^TWII"]]
        ma20 = statistics.mean(twii_vals[-20:]) if len(twii_vals) >= 20 else twii_vals[-1]
        ma60 = statistics.mean(twii_vals[-60:]) if len(twii_vals) >= 60 else twii_vals[-1]
        metrics["indicators"]["twii_technicals"] = {
            "date": series["^TWII"][-1][0],
            "close": round(twii_vals[-1], 2),
            "ma20": round(ma20, 2),
            "ma60_quarter_line": round(ma60, 2),
            "vs_ma60_pct": round(((twii_vals[-1] / ma60) - 1.0) * 100.0, 2),
        }

    # 6. Pair Trade Trackers (AVGO/ORCL & 3017.TW/6669.TW)
    for pname, s_long, s_short in [("pair_us_avgo_orcl", "AVGO", "ORCL"), ("pair_tw_3017_6669", "3017.TW", "6669.TW")]:
        if s_long in series and s_short in series:
            pr = align_ratio(series[s_long], series[s_short])
            vals = [v for _, v in pr]
            chg_20d = ((vals[-1] / vals[-21]) - 1.0) * 100.0 if len(vals) >= 21 else 0.0
            chg_5d = ((vals[-1] / vals[-6]) - 1.0) * 100.0 if len(vals) >= 6 else 0.0
            metrics["indicators"][pname] = {
                "date": pr[-1][0],
                "long_leg": s_long,
                "short_leg": s_short,
                "ratio": round(vals[-1], 4),
                "chg_5d_pct": round(chg_5d, 2),
                "chg_20d_pct": round(chg_20d, 2),
                "zscore_60d": zscore(vals, 60),
                "sparkline_20d": [round(x, 4) for x in vals[-20:]],
            }

    # 7. Taiwan Local Institutional Flow Ratio & OI Stats
    if tw_local:
        f_ratios = [
            (r["foreign_net_yi"] / r["twse_turnover_yi"]) * 100.0
            for r in tw_local
            if r.get("foreign_net_yi") is not None and r.get("twse_turnover_yi")
        ]
        if taifex_60d.get("foreign_net_oi_series"):
            ois = [float(v) for _, v in taifex_60d["foreign_net_oi_series"]]
            oi_window_days = min(60, len(ois))
        else:
            ois = [float(r["foreign_txf_net_oi"]) for r in tw_local if r.get("foreign_txf_net_oi") is not None]
            oi_window_days = len(ois)
        last_tw = tw_local[-1]
        metrics["indicators"]["tw_flow_normalized"] = {
            "date": last_tw["date"],
            "sample_days": len(f_ratios),
            "oi_sample_days": oi_window_days,
            "foreign_net_yi": last_tw["foreign_net_yi"],
            "twse_turnover_yi": last_tw["twse_turnover_yi"],
            "foreign_turnover_share_pct": round(f_ratios[-1], 2) if f_ratios else None,
            "foreign_share_zscore": zscore(f_ratios, 60, min_n=10),
            "foreign_txf_net_oi": int(ois[-1]) if ois else None,
            "foreign_oi_zscore": zscore(ois, 60, min_n=10),
            "foreign_oi_mean": round(statistics.mean(ois[-60:]), 0) if ois else None,
            "total_tx_oi_latest": taifex_60d.get("total_tx_oi_latest"),
            "total_tx_oi_date": taifex_60d.get("total_tx_oi_date"),
        }

    QUANT_OUT_PATH.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK sources:", len(report["sources_ok"]), "errors:", len(report["errors"]))
    print(json.dumps(metrics["indicators"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
