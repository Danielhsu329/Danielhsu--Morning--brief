"""Project the existing collector's aligned closes into the daily US evidence file."""
import argparse
from datetime import date, datetime
from pathlib import Path

from daily_audit import ROOT, TPE, read, write
from fetch_quant_metrics import collect, credit_metrics
from pm_metrics import number, positive


def project(quant,day,alert_z,min_dte):
    if datetime.fromisoformat(quant["meta"]["fetched_at"]).date()!=day:
        raise ValueError("US collection batch is not for this brief")
    ind,prices = quant["indicators"],quant["regular_closes"]
    credit = ind["credit_pulse_hyg_lqd"]
    vix = ind["vix_term_structure"]
    session = prices["SPY"]["date"]
    if date.fromisoformat(session)>=day or any(prices[sym]["date"]!=session for sym in
            ("QQQ","HYG","LQD","^TNX","^VIX","^VIX3M")) or any(
            row["date"]!=session for row in (vix,credit,ind["stock_bond_corr"])):
        raise ValueError("US closes refer to different or unfinished sessions")
    def close(ticker):
        return positive(prices[ticker]["close"])
    ratio = positive(vix["ratio"])
    if abs(close("^VIX")/close("^VIX3M")-ratio)>.001 or abs(close("HYG")/close("LQD")-credit["ratio"])>.0001:
        raise ValueError("market ratio disagrees with dated closes")
    for k in ("vix","vix3m"):
        if abs(close("^"+k.upper())-positive(vix[k]))>.01:
            raise ValueError("volatility index mismatch")
    metrics = credit_metrics(credit,positive(alert_z))
    if len(metrics)!=2:
        raise ValueError("need both 20D and 60D HYG/LQD windows")
    for m in metrics:
        number(m["z_score"])
    options = []
    for sym in ("spy","qqq"):
        row = ind[sym+"_atm_straddle"]
        if not row or row.get("error") or row.get("symbol")!=sym.upper():
            raise ValueError(f"option chain unavailable: {sym}")
        if (date.fromisoformat(row["expiry"])-day).days<min_dte:
            raise ValueError(f"ineligible option expiry: {sym}")
        options.append(row)
    return dict(as_of_date=session,alert_z=alert_z,min_dte=min_dte,zscore_metrics=metrics,
                credit_pulse=dict(credit,hyg_close=close("HYG"),lqd_close=close("LQD"),
                                  z_score_20d=credit["zscore_20d"],z_score_60d=credit["zscore_60d"]),
                vix_term_structure=dict(vix,as_of_date=session,backwardation_alert=close("^VIX")>=close("^VIX3M")),
                stock_yield_corr=dict(ind["stock_bond_corr"],spy_close=close("SPY"),us10y_yield_pct=close("^TNX")),
                atm_straddles=options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alert-z",type=float,default=1.5)
    parser.add_argument("--min-dte",type=int,choices=(0,2),default=2)
    parser.add_argument("--output",type=Path,default=ROOT/"data/us_hf_metrics_latest.json")
    parser.add_argument("--quant",type=Path,help="derive from a previously collected quant_latest.json")
    args = parser.parse_args()
    now = datetime.now(TPE)
    quant = read(args.quant) if args.quant else collect(args.output.parent,now=now,min_dte=args.min_dte)
    day = datetime.fromisoformat(quant["meta"]["fetched_at"]).date()
    write(args.output,project(quant,day,args.alert_z,args.min_dte))


if __name__=="__main__":
    main()
