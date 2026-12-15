"""Review a frozen Saturday agenda, then issue the approved baseline on Sunday."""
import argparse
from copy import deepcopy
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path

from daily_audit import ROOT, TPE, digest, read
from handoff_io import save_weekly_anchor, validate_anchor, validate_queue


def agenda(state):
    a,q = state["anchor"],state["queue"]
    if a:
        validate_anchor(a)
    validate_queue(q,a)
    def urgent(row):
        return row["requires_regime_review"] or row["severity"]=="CRITICAL"
    rows = sorted((x for x in q["exceptions"] if x["status"]=="OPEN"),
                  key=lambda x:(not urgent(x),x["date"],x["idempotency_key"]))
    priority = {key for r in rows if urgent(r) for key in r.get("linked_house_view_ids",[])}
    watches = sorted(a["house_view_watch"] if a else [],key=lambda v:v["house_view_id"] not in priority)
    return dict(items=rows,urgent=[r["idempotency_key"] for r in rows if urgent(r)],
                house_views=watches,closed=sorted({r["pair_closure"]["pair_id"] for r in rows
                                                  if r["category"]=="PAIR_CLOSED"}))


def add_agenda(report,state):
    review = agenda(state)
    report["handoff"] = state
    report["agenda"] = review
    urgent = [i["summary"] for i in review["items"] if i["idempotency_key"] in review["urgent"]]
    if urgent:
        report["alerts"].insert(0,"強制重評總經體制與投資假說 · "+"、".join(urgent))
        report["anchor"]["review_regime_and_stock_bond_corr"] = True
    if review["closed"]:
        report["actions"].append("配對結案，依候選池遞補 · "+"、".join(review["closed"]))


def replenish(new,prior,closed,candidates):
    retired = {(p["long_ticker"],p["short_ticker"]) for p in prior["active_pairs"] if p["pair_id"] in closed}
    pool = [p for p in new["active_pairs"] if p["pair_id"] not in closed
            and (p["long_ticker"],p["short_ticker"]) not in retired]
    ranking = []
    for row in candidates:
        if set(row)!={"pair","wins","trades"}:
            raise ValueError("require the pair and its observed win/trade counts")
        wins,n = row["wins"],row["trades"]
        if type(wins) is not int or type(n) is not int or not 0<=wins<=n or n==0:
            raise ValueError("invalid candidate outcomes")
        pair = row["pair"]
        validate_anchor(dict(new,active_pairs=[pair]))
        ranking.append((Fraction(wins,n),n,pair))
    ranking.sort(key=lambda r:(-r[0],-r[1],r[2]["pair_id"]))
    slots = min(len(closed),4-len(pool))
    for rate,n,pair in ranking:
        if not slots:
            break
        if pair["pair_id"] in closed or any(p["pair_id"]==pair["pair_id"] for p in pool):
            continue
        legs = (pair["long_ticker"],pair["short_ticker"])
        if legs in retired or any((p["long_ticker"],p["short_ticker"])==legs for p in pool):
            continue
        pool.append(deepcopy(pair))
        new["post_mortem_overrides"]["notes"].append(f'遞補 {pair["pair_id"]} · 歷史 {float(rate):.1%}，樣本 {n}')
        slots -= 1
    if slots:
        new["post_mortem_overrides"]["notes"].append(f"候選資料不足，保留 {slots} 個空位")
    new["active_pairs"] = pool


def compose(approved,scores,candidates):
    if scores.get("sha256")!=digest({k:v for k,v in scores.items() if k!="sha256"}):
        raise ValueError("weekly score digest mismatch")
    new = deepcopy(validate_anchor(approved))
    friday = date.fromisoformat(scores["through"])
    if friday.weekday()!=4 or (friday+timedelta(days=3)).isoformat()!=new["valid_from"]:
        raise ValueError("review week differs from anchor week")
    state = scores["handoff"]
    review = agenda(state)
    if review!=scores["agenda"]:
        raise ValueError("inconsistent agenda")
    adj = new["post_mortem_overrides"]
    w = scores["rolling"]
    if w["complete"] and w["hit_rate"] is not None and w["hit_rate"]<.4:
        adj["exposure_cap_adj_pct"] = round((100+adj["exposure_cap_adj_pct"])*.9-100,6)
    adj["notes"].extend(scores["actions"])
    elevated = {hv for item in review["items"] if item["idempotency_key"] in review["urgent"]
                for hv in item.get("linked_house_view_ids",[])}
    for hv in new["house_view_watch"]:
        if hv["house_view_id"] in elevated and hv["current_status"]=="INTACT":
            hv["current_status"] = "WATCH"
    if review["closed"]:
        replenish(new,state["anchor"],review["closed"],candidates)
    if scores["anchor"].get("pair_stop_atr_multiple"):
        adj["pair_stop_atr_mult"] = max(1.5,adj["pair_stop_atr_mult"])
        for p in new["active_pairs"]:
            p["stop_mode"] = "ATR_1_5X"
    return validate_anchor(new)


def finalize(approved,scores,candidates,weekly_id,*,root=ROOT,now=None):
    new = compose(approved,scores,candidates)
    return save_weekly_anchor(new,weekly_id,root=root,now=now,expected=scores["handoff"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--approved",type=Path,required=True)
    parser.add_argument("--scores",type=Path,required=True)
    parser.add_argument("--candidates",type=Path)
    parser.add_argument("--weekly-id",required=True)
    parser.add_argument("--root",type=Path,default=ROOT)
    args = parser.parse_args()
    active = finalize(read(args.approved),read(args.scores),read(args.candidates) if args.candidates else [],
                      args.weekly_id,root=args.root,now=datetime.now(TPE))
    print(active["anchor_id"],"issued",digest(active))


if __name__=="__main__":
    main()
