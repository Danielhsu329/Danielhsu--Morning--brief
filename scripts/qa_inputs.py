"""Read-only market evidence for the v2 gate, separate from model-authored fields."""
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from daily_audit import START
from pm_metrics import positive
from backfill_tw_chips import KEYS, THRESHOLD, check_snapshot

BLOCK1 = "block1_anomalies_and_zscores"
BLOCK2 = "block2_vol_and_cross_asset_thermometer"
BLOCK3 = "block3_event_payoff_and_hard_triggers"
BLOCK4 = "block4_relative_value_pairs"


def metric_key(row):
    if row.get("source_key"):
        return KEYS.get(row["source_key"],row["source_key"])
    for text, key in (("AVGO / ORCL", "pair_us_avgo_orcl"), ("HYG / LQD", "credit_pulse_hyg_lqd"),
                      ("TSM ADR", "tsm_adr_premium"), ("外資上市現貨", "tw_spot"),
                      ("外資台指期淨未平倉單日變化","tw_oi_chg"), ("外資台指期", "tw_oi")):
        if text in row["metric"]:
            return key
    return row["metric"]


def historical(data):
    return data.get("meta", {}).get("date") == START and data.get("audit_hooks", {}).get("mode") == "BACKFILL"


def inputs_for(data):
    if historical(data):
        p = Path(__file__).resolve().parents[1] / "data/audit/qa_inputs_20261215.json"
        return json.loads(p.read_text(encoding="utf-8"))
    return data.get("qa_inputs", {})


def capture(data, quant):
    """Use the collector's dated regular-session quotes, never Block 4 as price authority."""
    meta = data["meta"]
    if datetime.fromisoformat(quant["meta"]["fetched_at"]).date().isoformat() != meta["date"]:
        raise ValueError("expected same-day quant snapshot")
    evidence = dict(date=meta["date"], source=quant["meta"]["fetched_at"], price_session="REGULAR",
                    spot_prices={}, sample_days={})
    tickers = {r[k+"_leg"].split()[0] for r in data["tactical_v2"][BLOCK4] for k in ("long","short")}
    if any(metric_key(r)=="tsm_adr_premium" for r in data["tactical_v2"][BLOCK1]["alerts"]):
        tickers.update({"TSM","2330.TW"})
    # Retain collector evidence when the daily overlay has removed a closed position.
    tickers.update(data.get("qa_inputs",{}).get("spot_prices",{}))
    for symbol in sorted(tickers | {"SPY","QQQ"}):
        quote = quant["regular_closes"].get(symbol,{})
        field = "tw_trade_date" if symbol.endswith((".TW", ".TWO")) else "us_trade_date"
        if quote.get("date") == meta[field]:
            evidence["spot_prices"][symbol] = positive(quote["close"])
    indicators = quant["indicators"]
    evidence["options"] = {}
    for sym in ("spy","qqq"):
        contract = indicators[sym+"_atm_straddle"]
        if not contract or contract.get("symbol") != sym.upper() or contract.get("error"):
            raise ValueError(f"missing option quotes {sym}")
        evidence["options"][sym] = {field:positive(contract[field]) for field in ("strike","call_mid","put_mid")}
    for key, row in indicators.items():
        if isinstance(row,dict) and "sample_days" in row:
            field = "tw_trade_date" if key.startswith("pair_tw_") else "us_trade_date"
            if row.get("date") == meta[field]:
                evidence["sample_days"][key] = row["sample_days"]
    adr = indicators.get("tsm_adr_premium") or {}
    if adr.get("date") == meta["us_trade_date"] == meta["tw_trade_date"] and adr.get("fx_source"):
        evidence["tsm_adr_premium"] = {key:adr.get(key) for key in
            ("date", "fx_source", "usdtwd", "mean_60d_pct", "zscore_60d")}
    credit = indicators.get("credit_pulse_hyg_lqd",{})
    if credit.get("date")==meta["us_trade_date"]:
        for n in (20,60):
            if credit.get(f"zscore_{n}d") is not None:
                evidence["sample_days"][f"HYG_LQD_{n}D_ZSCORE"] = min(n,credit["sample_days"])
    chips = quant["tw_chips"]
    check_snapshot(chips,meta["tw_trade_date"])
    evidence["tw_chips"] = deepcopy(chips)
    for m in chips["zscore_metrics"]:
        evidence["sample_days"][KEYS[m["metric_name"]]] = m["sample_days"]
    data["qa_inputs"] = evidence
    for row in data["tactical_v2"][BLOCK1]["alerts"]:
        if row.get("zscore") is None:
            continue
        n = evidence["sample_days"].get(metric_key(row))
        if n is not None:
            row.setdefault("sample_days",n)
    return evidence


def verify_inputs(data, quant):
    """Before the first seal, check the submitted snapshot against the independent collector."""
    if capture(deepcopy(data), quant) != data.get("qa_inputs"):
        raise ValueError("QA evidence differs from collector snapshot")


def chip_rows(snapshot,limit=THRESHOLD):
    """Stable metric names keep the 48-hour follow-up independent of the current sample count."""
    raw = snapshot["latest_raw"]
    rows = {}
    for m in snapshot["zscore_metrics"]:
        key = KEYS[m["metric_name"]]
        z, n = m["z_score"],m["sample_days"]
        if key == "tw_spot":
            name = "外資上市現貨買賣超占成交額比"
            display = f'{raw["foreign_buy_ratio_pct"]:+.2f}%'
            detail = (f'外陸資含外資自營商 {raw["foreign_net_twd_100m"]:+,.2f} 億元'
                      f' / FMTQIK 成交額 {raw["turnover_twd_100m"]:,.2f} 億元')
        elif key == "tw_oi":
            name = "外資台指期淨未平倉"
            display = f'{raw["foreign_txf_net_oi"]:+,} 口'
            detail = f'大台淨部位水位 · {n} 日平均 {m["rolling_mean"]:+,.0f} 口'
        else:
            name = "外資台指期淨未平倉單日變化"
            display = f'{raw["foreign_txf_oi_chg"]:+,} 口'
            detail = f'相鄰交易日淨部位變化 · {n} 日平均 {m["rolling_mean"]:+,.0f} 口'
        active = n>=20 and abs(z)>=limit
        signal = f'達到 |Z| ≥ {limit}σ 警戒值' if active else f'未觸發 {limit}σ 警報'
        rows[key] = dict(metric=name,category="台股期現貨籌碼",source_key=key,
                         current_display=display,context_baseline=f'{m["as_of_date"]} · {detail}',
                         zscore=z,z_window=f"{n}D",sample_days=n,confidence_badge=m["confidence_badge"],
                         alert_active=active,severity=("extreme_pos" if z>0 else "extreme_neg") if active else "watch",
                         signal=signal)
    return rows


def z_counts(signals, threshold):
    counts = {}
    for row in signals:
        z = row.get("zscore",row.get("z_score"))
        if z is None or abs(z) < threshold:
            continue
        group = row.get("series_type") or row.get("z_window") or "未分類"
        if group == "STRUCTURAL":
            group = "結構警戒"
        counts[group] = counts.get(group,0) + 1
    return counts


def prepare_chips(data, snapshot,limit=THRESHOLD):
    block = data["tactical_v2"][BLOCK1]
    others = [r for r in block["alerts"] if metric_key(r) not in KEYS.values()]
    block["alerts"] = others + list(chip_rows(snapshot,limit).values())
    counts = z_counts(block["alerts"],limit)
    detail = "、".join(f"{label} {count} 項" for label,count in counts.items())
    split = f"（{detail}）" if detail else ""
    block["summary"] = f"共 {sum(counts.values())} 項指標達到 |Z| ≥ {limit}σ{split}。外資台指期水位與單日變化分列。"
