# -*- coding: utf-8 -*-
"""
Zero-dependency Buy-Side Quantitative Metrics Engine (v2.1) for Morning Brief.
- Fetches 6mo daily closes via Yahoo Finance v8 Chart API (incl. TLT for true equity-bond price correlation).
- Computes Forward-ATM Option Straddle by minimizing |Call_mid - Put_mid| (stripping ITM intrinsic bias)
  and enforcing exact cent addition: straddle_usd == round(call_mid + put_mid, 2).
- Reuses official TWSE and TAIFEX history for cash participation, TX net OI and daily TX changes.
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from backfill_tw_chips import cutoff, normalized_flows, refresh
from daily_audit import TPE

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


def choose_expiry(chain,day,min_dte):
    cutoff_day = day+timedelta(days=min_dte)
    valid = [stamp for stamp in chain["expirationDates"]
             if datetime.fromtimestamp(stamp,timezone.utc).date()>=cutoff_day]
    if not valid:
        raise ValueError("no eligible option expiry")
    return min(valid)


def fetch_yahoo_forward_atm_straddle(symbol: str, *, day=None, min_dte=0) -> dict | None:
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
        expiry = choose_expiry(res,day or datetime.now(TPE).date(),min_dte)
        if not res["options"] or res["options"][0]["expirationDate"]!=expiry:
            raw = opener.open(url+f"&date={expiry}",timeout=10).read().decode("utf-8")
            res = json.loads(raw)["optionChain"]["result"][0]
        opt = res["options"][0]
        if opt["expirationDate"]!=expiry:
            raise ValueError("option expiry differs from requested contract")
        exp_date = datetime.fromtimestamp(expiry,timezone.utc).date().isoformat()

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


def adr_history(series):
    """Like-for-like Yahoo observations only. Never carry a later FX fix backwards."""
    adr, tw, fx = (dict(series.get(k, [])) for k in ("TSM", "2330.TW", "TWD=X"))
    days = sorted(day for day in adr.keys() & tw.keys() & fx.keys()
                  if all(type(x) in (float, int) and math.isfinite(x) and x > 0
                         for x in (adr[day], tw[day], fx[day])))
    if not days:
        return None
    day = days[-1]
    window = [(adr[d] * fx[d] / (5 * tw[d]) - 1) * 100 for d in days[-60:]]
    return dict(date=day, tsm_adr_usd=round(adr[day], 2), tw2330_twd=round(tw[day], 2),
                usdtwd=round(fx[day], 3), fx_source="TWD=X", premium_pct=round(window[-1], 2),
                mean_60d_pct=round(statistics.mean(window), 2) if len(window) == 60 else None,
                zscore_60d=zscore(window, 60, min_n=60), sample_days=len(window))


def credit_metrics(record,threshold):
    """Both windows end at the same aligned close. Never promote a partial 60D sample."""
    rows = []
    for window in (20,60):
        z = record.get(f"zscore_{window}d")
        if z is None or record.get("sample_days",0)<window:
            continue
        rows.append(dict(metric_name=f"HYG_LQD_{window}D_ZSCORE",as_of_date=record["date"],
                         z_score=z,sample_days=window,alert_active=abs(z)>=threshold,
                         confidence_badge="LOW_CONFIDENCE" if window==20 else "STANDARD_60D"))
    return rows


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


def fetch_total_tx_oi(tw_cutoff: str) -> dict:
    """All-market TX is separate from large foreign TX positions."""
    now = datetime.strptime(tw_cutoff,"%Y-%m-%d")
    out = {"total_tx_oi_latest": None, "total_tx_oi_date": None}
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


def collect(directory, *, now=None, min_dte=0, extra_symbols=(), cache_path=None, quant_path=None):
    now_local = now or datetime.now(TPE)
    tw_cutoff = cutoff(now_local).isoformat()
    directory.mkdir(exist_ok=True,parents=True)
    chips, sessions = refresh(cutoff(now_local), directory, now=now_local)
    report = {"fetched_at": now_local.strftime("%Y-%m-%d %H:%M:%S"), "tw_cutoff": tw_cutoff, "sources_ok": [], "errors": {}}
    yahoo_tickers = [
        "^VIX", "^VIX3M", "SPY", "QQQ", "RSP", "HYG", "LQD", "TLT",
        "^SOX", "^GSPC", "^TNX", "TSM", "2330.TW", "^TWII", "TWD=X",
        "AVGO", "NVDA", "ORCL", "MSFT", "GOOGL", "META", "3017.TW", "2345.TW", "6669.TW"
    ]
    yahoo_tickers.extend(sorted(set(extra_symbols)-set(yahoo_tickers)))
    series = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        fut_y = {ex.submit(fetch_yahoo_series, sym, "6mo", "1d"): sym for sym in yahoo_tickers}
        for fut, sym in fut_y.items():
            try:
                s = fut.result(timeout=12)
                # Strip intraday Taiwan ticks after tw_cutoff so 08:30 brief uses strictly closed bars!
                if sym.endswith((".TW",".TWO")) or sym == "^TWII":
                    s = [(d, v) for d, v in s if d <= tw_cutoff]
                if s:
                    series[sym] = s
                    report["sources_ok"].append(f"yahoo:{sym}({len(s)})")
            except Exception as e:
                report["errors"][f"yahoo:{sym}"] = str(e)

    spy_straddle = fetch_yahoo_forward_atm_straddle("SPY",day=now_local.date(),min_dte=min_dte)
    qqq_straddle = fetch_yahoo_forward_atm_straddle("QQQ",day=now_local.date(),min_dte=min_dte)
    tw_flows_60d = [dict(date=r["date"],twse_turnover_yi=round(r["turnover_twd"]/1e8,2),
                         foreign_net_yi=round(r["foreign_net_twd"]/1e8,2),
                         foreign_txf_net_oi=r["foreign_txf_net_oi"],source="TWSE FMTQIK + BFI82U / TAIFEX")
                    for r in sessions]
    taifex_60d = fetch_total_tx_oi(chips["as_of_date"])
    taifex_60d["foreign_net_oi_series"] = [(r["date"],r["foreign_txf_net_oi"]) for r in sessions]
    if tw_flows_60d:
        report["sources_ok"].append(f"twse_flows({len(tw_flows_60d)}d)")
    if taifex_60d.get("foreign_net_oi_series"):
        report["sources_ok"].append(f"taifex:TXF_OI({len(taifex_60d['foreign_net_oi_series'])}d)")
    if taifex_60d.get("total_tx_oi_latest"):
        report["sources_ok"].append(f"taifex:TOTAL_TX_OI({taifex_60d['total_tx_oi_latest']})")

    (cache_path or directory/"timeseries_cache.json").write_text(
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
            "zscore_20d": zscore(vals, 20, min_n=20),
            "zscore_60d": zscore(vals, 60, min_n=60),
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
    adr = adr_history(series)
    if adr is not None:
        metrics["indicators"]["tsm_adr_premium"] = adr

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

    # 7. Freeze the exact same official window used in the independent JSON.
    metrics["tw_chips"] = chips
    metrics["indicators"]["tw_flow_normalized"] = normalized_flows(chips,taifex_60d)
    (quant_path or directory/"quant_latest.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return metrics


def main():
    metrics = collect(ROOT/"data",cache_path=CACHE_PATH,quant_path=QUANT_OUT_PATH)
    print("OK sources:", len(metrics["meta"]["sources_ok"]), "errors:", len(metrics["meta"]["errors"]))
    print(json.dumps(metrics["indicators"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
