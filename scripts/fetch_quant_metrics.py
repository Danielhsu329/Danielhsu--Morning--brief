# -*- coding: utf-8 -*-
"""
Zero-dependency Buy-Side Quantitative Metrics Engine (v2.1) for Morning Brief.
- Fetches 6mo daily closes via Yahoo Finance v8 Chart API (incl. TLT for true equity-bond price correlation).
- Computes Forward-ATM Option Straddle by minimizing |Call_mid - Put_mid| (stripping ITM intrinsic bias)
  and enforcing exact cent addition: straddle_usd == round(call_mid + put_mid, 2).
- Backfills 60+ trading days of Taiwan Foreign TXF Net OI directly from TAIFEX CSV (chunked into <=28d windows)
  and 60+ trading days of TWSE daily turnover (FMTQIK) + Foreign Spot Net Buy (FinMind/TWSE).
- Computes exact Pair Ratios & 20D/60D stats from unified Yahoo official exchange closes.
"""
import concurrent.futures
import csv
import http.cookiejar
import io
import json
import math
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = ROOT / "data" / "timeseries_cache.json"
QUANT_OUT_PATH = ROOT / "data" / "quant_latest.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def http_get_text(url: str, timeout: int = 10, headers: dict | None = None) -> str:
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


def fetch_yahoo_forward_atm_straddle(symbol: str) -> dict | None:
    """Select true Forward-ATM strike by minimizing |call_mid - put_mid| near spot,
    stripping intrinsic ITM bias and guaranteeing call_mid + put_mid == straddle_usd."""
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
        exp_date = datetime.utcfromtimestamp(opt["expirationDate"]).strftime("%Y-%m-%d")

        def mid(contract: dict) -> float:
            b = float(contract.get("bid") or 0)
            a = float(contract.get("ask") or 0)
            last = float(contract.get("lastPrice") or 0)
            return round(0.5 * (b + a), 2) if (b > 0 and a > 0) else round(last, 2)

        calls_by_k = {round(float(c["strike"]), 2): mid(c) for c in opt["calls"]}
        puts_by_k = {round(float(p["strike"]), 2): mid(p) for p in opt["puts"]}
        common_strikes = [
            k for k in calls_by_k
            if k in puts_by_k and calls_by_k[k] > 0 and puts_by_k[k] > 0 and abs(k - spot) / spot <= 0.015
        ]
        if not common_strikes:
            return {"error": "No valid near-ATM strikes found"}

        # Pick true Forward-ATM strike minimizing |call_mid - put_mid| (tie-break by distance to spot)
        best_k = min(common_strikes, key=lambda k: (abs(calls_by_k[k] - puts_by_k[k]), abs(k - spot)))
        c_mid = calls_by_k[best_k]
        p_mid = puts_by_k[best_k]
        straddle = round(c_mid + p_mid, 2)
        forward_implied_spot = round(best_k + (c_mid - p_mid), 2)
        breakeven_pct = round((straddle / spot) * 100.0, 2)
        # Also record nearest spot strike for audit comparison
        nearest_k = min(common_strikes, key=lambda k: abs(k - spot))
        return {
            "symbol": symbol,
            "spot": round(spot, 2),
            "expiry": exp_date,
            "strike": best_k,
            "nearest_spot_strike": nearest_k,
            "call_mid": c_mid,
            "put_mid": p_mid,
            "intrinsic_gap_usd": round(abs(c_mid - p_mid), 2),
            "forward_implied_spot": forward_implied_spot,
            "straddle_usd": straddle,
            "implied_move_pct": breakeven_pct,
        }
    except Exception as e:
        return {"error": str(e)}


def z_window(values, window=60):
    return [v for v in values if v is not None and math.isfinite(v)][-window:]


def zscore(series_vals: list[float], window: int = 60, min_n: int = 12) -> float | None:
    sub = z_window(series_vals, window)
    if len(sub) < min_n:
        return None
    mu = statistics.mean(sub)
    sd = statistics.stdev(sub)
    if sd == 0:
        return 0.0
    return round((sub[-1] - mu) / sd, 2)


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
    return [(d, v1 / m2[d]) for d, v1 in s1 if d in m2 and m2[d] != 0]


def fetch_taifex_tx_60d(tw_cutoff: str) -> dict:
    """Chunk TAIFEX futContractsDateDown into <=28-day windows (TAIFEX enforces max 30d per request!)
    to backfill 60+ official trading days of Foreign TXF Net OI, plus latest all-market TX total OI."""
    now = datetime.now()
    out = {"foreign_net_oi_series": [], "total_tx_oi_latest": None, "total_tx_oi_date": None}

    def pull_inst_chunk(s_dt: datetime, e_dt: datetime) -> list[tuple[str, int]]:
        rows_out = []
        form = urllib.parse.urlencode({
            "queryStartDate": s_dt.strftime("%Y/%m/%d"),
            "queryEndDate": e_dt.strftime("%Y/%m/%d"),
            "commodityId": "TXF",
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://www.taifex.com.tw/cht/3/futContractsDateDown",
            data=form,
            headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("cp950", errors="replace")
        for row in csv.reader(io.StringIO(raw)):
            if len(row) >= 14 and ("臺股期貨" in row[1] or "台股期貨" in row[1] or "TX" in row[1]) and "外資" in row[2]:
                dt = row[0].strip().replace("/", "-")
                # Normalize YYYY-M-D -> YYYY-MM-DD
                parts = dt.split("-")
                if len(parts) == 3:
                    dt = f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
                try:
                    net_oi = int(row[13].replace(",", "").strip())
                    rows_out.append((dt, net_oi))
                except Exception:
                    continue
        return rows_out

    # Four sequential 24-day windows (~96 calendar days = ~65 trading days) ending at tw_cutoff (avoids TAIFEX parallel throttling!)
    tw_end_dt = datetime.strptime(tw_cutoff, "%Y-%m-%d")
    windows = []
    cur_end = tw_end_dt
    for _ in range(4):
        cur_start = cur_end - timedelta(days=23)
        windows.append((cur_start, cur_end))
        cur_end = cur_start - timedelta(days=1)

    dedup_oi = {}
    for s, e in windows:
        try:
            for dt, val in pull_inst_chunk(s, e):
                dedup_oi[dt] = val
        except Exception as exc:
            out.setdefault("inst_errs", []).append(f"{s.strftime('%Y-%m-%d')}..{e.strftime('%Y-%m-%d')}: {exc}")
    out["foreign_net_oi_series"] = sorted(dedup_oi.items())

    # All-market TX total OI (last 15 calendar days)
    try:
        s15 = (now - timedelta(days=15)).strftime("%Y/%m/%d")
        form2 = urllib.parse.urlencode({
            "down_type": "1",
            "commodity_id": "TX",
            "queryStartDate": s15,
            "queryEndDate": now.strftime("%Y/%m/%d"),
        }).encode("utf-8")
        req2 = urllib.request.Request(
            "https://www.taifex.com.tw/cht/3/futDataDown",
            data=form2,
            headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req2, timeout=12) as resp:
            raw2 = resp.read().decode("cp950", errors="replace")
        by_date_oi = {}
        for row in csv.reader(io.StringIO(raw2)):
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

    return out


def fetch_twse_60d_flows() -> list[dict]:
    """Backfill 60+ trading days of TWSE market turnover (TWSE FMTQIK) and Foreign Spot Net Buy
    (FinMind TaiwanStockTotalInstitutionalInvestors), merged with local verified data/2026-*.json."""
    turnover_map = {}  # date -> 億元
    foreign_map = {}   # date -> 億元

    # 1. TWSE FMTQIK across last 4 calendar months (~80 trading days)
    now = datetime.now()
    months = []
    y, m = now.year, now.month
    for _ in range(4):
        months.append(f"{y:04d}{m:02d}01")
        m -= 1
        if m == 0:
            m = 12
            y -= 1

    def pull_fmtqik(ym01: str) -> dict[str, float]:
        res = {}
        url = f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ym01}&response=json"
        j = json.loads(http_get_text(url, timeout=10))
        for row in j.get("data", []):
            # row[0] = ROC date like "115/12/14", row[2] = 成交金額 (TWD)
            try:
                roc_parts = row[0].strip().split("/")
                dt = f"{int(roc_parts[0]) + 1911:04d}-{int(roc_parts[1]):02d}-{int(roc_parts[2]):02d}"
                amt_yi = float(row[2].replace(",", "")) / 1e8
                res[dt] = round(amt_yi, 2)
            except Exception:
                continue
        return res

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        for fut in [ex.submit(pull_fmtqik, ym) for ym in months]:
            try:
                turnover_map.update(fut.result(timeout=12))
            except Exception:
                pass

    # 2. FinMind TaiwanStockTotalInstitutionalInvestors (last 115 days -> ~75 trading days)
    try:
        start_d = (now - timedelta(days=115)).strftime("%Y-%m-%d")
        fm_url = f"https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockTotalInstitutionalInvestors&start_date={start_d}"
        fj = json.loads(http_get_text(fm_url, timeout=12))
        for row in fj.get("data", []):
            if row.get("name") == "Foreign_Investor":
                dt = row["date"]
                net_yi = (float(row["buy"]) - float(row["sell"])) / 1e8
                foreign_map[dt] = round(net_yi, 2)
    except Exception:
        pass

    merged = {}
    for dt in sorted(set(turnover_map) | set(foreign_map)):
        if dt in turnover_map and dt in foreign_map:
            merged[dt] = {
                "date": dt,
                "twse_turnover_yi": turnover_map[dt],
                "foreign_net_yi": foreign_map[dt],
                "source": "twse+finmind",
            }

    # Overlay local verified daily JSONs (always authoritative for latest trade date!)
    for p in sorted((ROOT / "data").glob("2026-*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            tw_dt = d.get("meta", {}).get("tw_trade_date")
            sf = d.get("taiwan_market_and_bottom_checklist", {}).get("spot_and_futures", {})
            if not tw_dt or not sf:
                continue
            turn_bn = sf.get("twse_turnover_twd_bn")
            f_bn = sf.get("twse_foreign_net_twd_bn")
            if turn_bn is not None and f_bn is not None:
                merged[tw_dt] = {
                    "date": tw_dt,
                    "twse_turnover_yi": round(float(turn_bn) * 10.0, 2),
                    "foreign_net_yi": round(float(f_bn) * 10.0, 2),
                    "foreign_txf_net_oi": sf.get("foreign_txf_net_oi"),
                    "source": "local_verified",
                }
        except Exception:
            continue

    return [merged[k] for k in sorted(merged)]


def main():
    # Strict pre-market cutoff: before 13:35 Taipei, Taiwan official close is previous completed trade date
    now_local = datetime.now()
    tw_cutoff = (now_local - timedelta(days=1)).strftime("%Y-%m-%d") if now_local.hour < 14 else now_local.strftime("%Y-%m-%d")
    report = {"fetched_at": now_local.strftime("%Y-%m-%d %H:%M:%S"), "tw_cutoff": tw_cutoff, "sources_ok": [], "errors": {}}
    yahoo_tickers = [
        "^VIX", "^VIX3M", "SPY", "QQQ", "RSP", "HYG", "LQD", "TLT",
        "^SOX", "^GSPC", "^TNX", "TSM", "2330.TW", "^TWII", "TWD=X",
        "AVGO", "NVDA", "ORCL", "MSFT", "GOOGL", "META", "3017.TW", "2345.TW", "6669.TW"
    ]
    series = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        fut_y = {ex.submit(fetch_yahoo_series, sym, "6mo", "1d"): sym for sym in yahoo_tickers}
        for fut, sym in fut_y.items():
            try:
                s = fut.result(timeout=12)
                # Strip intraday Taiwan ticks after tw_cutoff so 08:30 brief uses strictly closed bars!
                if sym.endswith(".TW") or sym == "^TWII":
                    s = [(d, v) for d, v in s if d <= tw_cutoff]
                if s:
                    series[sym] = s
                    report["sources_ok"].append(f"yahoo:{sym}({len(s)})")
            except Exception as e:
                report["errors"][f"yahoo:{sym}"] = str(e)

    spy_straddle = fetch_yahoo_forward_atm_straddle("SPY")
    qqq_straddle = fetch_yahoo_forward_atm_straddle("QQQ")
    tw_flows_60d = fetch_twse_60d_flows()
    taifex_60d = fetch_taifex_tx_60d(tw_cutoff)

    if tw_flows_60d:
        report["sources_ok"].append(f"twse_flows({len(tw_flows_60d)}d)")
    if taifex_60d.get("foreign_net_oi_series"):
        report["sources_ok"].append(f"taifex:TXF_OI({len(taifex_60d['foreign_net_oi_series'])}d)")
    if taifex_60d.get("total_tx_oi_latest"):
        report["sources_ok"].append(f"taifex:TOTAL_TX_OI({taifex_60d['total_tx_oi_latest']})")

    CACHE_PATH.write_text(
        json.dumps({"meta": report, "yahoo": series, "tw_flows": tw_flows_60d, "taifex_60d": taifex_60d}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    metrics = {"meta": report, "indicators": {}, "regular_closes": {
        symbol: {"date": quotes[-1][0], "close": round(quotes[-1][1], 4)}
        for symbol, quotes in series.items() if quotes
    }}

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
            "sample_days": len(z_window(vals)),
            "regime": "BACKWARDATION_PANIC" if ratio_last >= 1.0 else ("FLAT_CAUTION" if ratio_last >= 0.92 else "CONTANGO_NORMAL"),
        }

    metrics["indicators"]["spy_atm_straddle"] = spy_straddle
    metrics["indicators"]["qqq_atm_straddle"] = qqq_straddle

    # 2. Credit Pulse (HYG / LQD)
    if "HYG" in series and "LQD" in series:
        hl = align_ratio(series["HYG"], series["LQD"])
        vals = [v for _, v in hl]
        ma20 = statistics.mean(vals[-20:])
        metrics["indicators"]["credit_pulse_hyg_lqd"] = {
            "date": hl[-1][0],
            "ratio": round(vals[-1], 4),
            "ma20": round(ma20, 4),
            "above_ma20": vals[-1] >= ma20,
            "vs_ma20_pct": round(((vals[-1] / ma20) - 1) * 100.0, 2),
            "chg_5d_pct": round(((vals[-1] / vals[-6]) - 1) * 100.0, 2),
            "chg_20d_pct": round(((vals[-1] / vals[-21]) - 1) * 100.0, 2),
            "zscore_60d": zscore(vals, 60),
            "sample_days": len(z_window(vals)),
        }

    # 3. Stock-Yield AND Stock-Bond Price 20D/60D Rolling Correlations
    if "SPY" in series and "^TNX" in series:
        m_tnx = dict(series["^TNX"])
        common = [(d, p, m_tnx[d]) for d, p in series["SPY"] if d in m_tnx]
        spy_r = [(common[i][1] / common[i - 1][1]) - 1.0 for i in range(1, len(common))]
        tnx_c = [common[i][2] - common[i - 1][2] for i in range(1, len(common))]
        corr_y_20 = pearson_corr(spy_r[-20:], tnx_c[-20:])
        corr_y_60 = pearson_corr(spy_r[-60:], tnx_c[-60:])

        corr_b_20 = corr_b_60 = None
        if "TLT" in series:
            m_tlt = dict(series["TLT"])
            common_b = [(d, p, m_tlt[d]) for d, p in series["SPY"] if d in m_tlt]
            sr_b = [(common_b[i][1] / common_b[i - 1][1]) - 1.0 for i in range(1, len(common_b))]
            tr_b = [(common_b[i][2] / common_b[i - 1][2]) - 1.0 for i in range(1, len(common_b))]
            corr_b_20 = pearson_corr(sr_b[-20:], tr_b[-20:])
            corr_b_60 = pearson_corr(sr_b[-60:], tr_b[-60:])

        metrics["indicators"]["stock_bond_corr"] = {
            "date": common[-1][0],
            "spy_vs_10y_yield_20d": corr_y_20,
            "spy_vs_10y_yield_60d": corr_y_60,
            "spy_vs_tlt_price_20d": corr_b_20,
            "spy_vs_tlt_price_60d": corr_b_60,
        }

    # 4. Market Breadth (RSP/SPY & SOX/SPY)
    for name, num_sym in [("breadth_rsp_spy", "RSP"), ("semi_sox_spy", "^SOX")]:
        if num_sym in series and "SPY" in series:
            rs = align_ratio(series[num_sym], series["SPY"])
            vals = [v for _, v in rs]
            metrics["indicators"][name] = {
                "date": rs[-1][0],
                "ratio": round(vals[-1], 4),
                "chg_5d_pct": round(((vals[-1] / vals[-6]) - 1) * 100.0, 2),
                "chg_20d_pct": round(((vals[-1] / vals[-21]) - 1) * 100.0, 2),
                "zscore_60d": zscore(vals, 60),
                "sample_days": len(z_window(vals)),
            }

    # 5. TSM ADR Premium & TWII Technicals
    if "TSM" in series and "2330.TW" in series and "TWD=X" in series:
        m_2330 = dict(series["2330.TW"])
        m_fx = dict(series["TWD=X"])
        last_fx = series["TWD=X"][-1][1]
        prems = [
            (d, (((adr * m_fx.get(d, last_fx)) / 5.0) / m_2330[d] - 1.0) * 100.0)
            for d, adr in series["TSM"] if d in m_2330
        ]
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
                "sample_days": len(z_window(pvals)),
            }

    if "^TWII" in series:
        twii_vals = [v for _, v in series["^TWII"]]
        ma20 = statistics.mean(twii_vals[-20:])
        ma60 = statistics.mean(twii_vals[-60:])
        metrics["indicators"]["twii_technicals"] = {
            "date": series["^TWII"][-1][0],
            "close": round(twii_vals[-1], 2),
            "ma20": round(ma20, 2),
            "ma60_quarter_line": round(ma60, 2),
            "vs_ma60_pct": round(((twii_vals[-1] / ma60) - 1.0) * 100.0, 2),
        }

    # 6. Pair Trade Trackers (with exact long/short official closes & MAs!)
    for pname, s_long, s_short in [("pair_us_avgo_orcl", "AVGO", "ORCL"), ("pair_tw_3017_6669", "3017.TW", "6669.TW")]:
        if s_long in series and s_short in series:
            pr = align_ratio(series[s_long], series[s_short])
            vals = [v for _, v in pr]
            last_dt = pr[-1][0]
            l_px = dict(series[s_long])[last_dt]
            s_px = dict(series[s_short])[last_dt]
            metrics["indicators"][pname] = {
                "date": last_dt,
                "long_leg": s_long,
                "short_leg": s_short,
                "long_price": round(l_px, 2),
                "short_price": round(s_px, 2),
                "ratio": round(l_px / s_px, 4),
                "ma10": round(statistics.mean(vals[-10:]), 4),
                "ma20": round(statistics.mean(vals[-20:]), 4),
                "mean_60d": round(statistics.mean(vals[-60:]), 4),
                "chg_5d_pct": round(((vals[-1] / vals[-6]) - 1) * 100.0, 2),
                "chg_20d_pct": round(((vals[-1] / vals[-21]) - 1) * 100.0, 2),
                "zscore_60d": zscore(vals, 60),
                "sample_days": len(z_window(vals)),
                "sparkline_20d": [round(x, 4) for x in vals[-20:]],
            }

    # 7. Taiwan 60D Institutional Spot Flow Ratio & TAIFEX 60D Foreign Net OI
    if tw_flows_60d:
        f_ratios = [(r["foreign_net_yi"] / r["twse_turnover_yi"]) * 100.0 for r in tw_flows_60d if r.get("twse_turnover_yi") and r["date"] <= tw_cutoff]
        last_tw = [r for r in tw_flows_60d if r["date"] <= tw_cutoff][-1]
        oi_map = dict(taifex_60d.get("foreign_net_oi_series", []))
        for r in tw_flows_60d:
            if r["date"] <= tw_cutoff and r.get("foreign_txf_net_oi") is not None:
                oi_map[r["date"]] = int(r["foreign_txf_net_oi"])
        oi_sorted = sorted((d, v) for d, v in oi_map.items() if d <= tw_cutoff)
        ois = [float(v) for _, v in oi_sorted]
        oi_source = "taifex_official+local" if taifex_60d.get("foreign_net_oi_series") else "local_fallback"

        metrics["indicators"]["tw_flow_normalized"] = {
            "date": last_tw["date"],
            "spot_sample_days": len(z_window(f_ratios)),
            "spot_total_history": len(f_ratios),
            "oi_sample_days": len(z_window(ois)),
            "oi_total_history": len(ois),
            "oi_latest_date": oi_sorted[-1][0] if oi_sorted else None,
            "oi_source": oi_source,
            "foreign_net_yi": last_tw["foreign_net_yi"],
            "twse_turnover_yi": last_tw["twse_turnover_yi"],
            "foreign_turnover_share_pct": round(f_ratios[-1], 2),
            "foreign_share_mean_60d": round(statistics.mean(f_ratios[-60:]), 2),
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
