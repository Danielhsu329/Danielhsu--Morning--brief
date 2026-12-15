"""Read-only market evidence for the v2 gate, separate from model-authored fields."""
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from daily_audit import START
from pm_metrics import positive

BLOCK1 = "block1_anomalies_and_zscores"
BLOCK2 = "block2_vol_and_cross_asset_thermometer"
BLOCK3 = "block3_event_payoff_and_hard_triggers"
BLOCK4 = "block4_relative_value_pairs"


def metric_key(row):
    if row.get("source_key"):
        return row["source_key"]
    for text, key in (("AVGO / ORCL", "pair_us_avgo_orcl"), ("HYG / LQD", "credit_pulse_hyg_lqd"),
                      ("TSM ADR", "tsm_adr_premium"), ("外資上市現貨", "tw_spot"),
                      ("外資台指期", "tw_oi")):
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
    flows = indicators.get("tw_flow_normalized", {})
    for source, field, expected in (("tw_spot","spot_sample_days","date"), ("tw_oi","oi_sample_days","oi_latest_date")):
        if flows.get(expected) == meta["tw_trade_date"] and field in flows:
            evidence["sample_days"][source] = flows[field]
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
