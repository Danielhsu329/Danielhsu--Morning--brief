"""Read weekly policy, evaluate observations and project an actionable, read-only daily view."""
import argparse
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from datetime import datetime
import hashlib
import operator
import re

from daily_audit import ROOT, TPE, brief_path, checked_lock, read
from fetch_quant_metrics import credit_metrics
from handoff_io import build_idempotency_key, current, merge_queue, timestamp, transaction, upsert
from pm_metrics import grade_event_matrix, number, positive
from qa_inputs import BLOCK1, BLOCK3, BLOCK4, prepare_chips

OPS = {"GT":operator.gt,"GTE":operator.ge,"LT":operator.lt,"LTE":operator.le}
MODES = {"SPOT_NOW":"OPEN","PULLBACK_10MA":"LIMIT","BREAKOUT_20D":"BREAKOUT"}
STALE = "STALE ANCHOR（沿用上週參數，只減不加）"
GUARD = "只減不加，禁止新開多單。"


def exception(now,category,entity,summary,metric,value,*,severity="HIGH",review=False,threshold=None,
              z=None,unit=None,as_of=None,**links):
    day = as_of or now.astimezone(TPE).date().isoformat()
    if category=="VOL_CREDIT_SPIKE":
        entity = metric
    elif not re.fullmatch(r"[A-Z0-9_.-]+",entity) or "__" in entity:
        entity = "ID-"+hashlib.sha256(entity.encode()).hexdigest()[:20].upper()
    return dict(idempotency_key=build_idempotency_key(day,category,entity),date=day,created_at=timestamp(now),
                category=category,severity=severity,summary=summary[:200],
                metric_snapshot=dict(metric_name=metric,observed_value=number(value),
                                     threshold_value=threshold,z_score=z,unit=unit),
                requires_regime_review=review,status="OPEN",**links)


def house_links(anchor,name):
    return [name] if any(h["house_view_id"]==name for h in anchor["house_view_watch"]) else []


def credit_exceptions(now,anchor,metrics,threshold):
    for m in metrics:
        name = m["metric_name"]
        if name not in ("HYG_LQD_20D_ZSCORE","HYG_LQD_60D_ZSCORE") or not m["alert_active"]:
            continue
        if not m.get("as_of_date"):
            raise ValueError("credit alert requires a source trading date")
        z = number(m["z_score"])
        structural = name=="HYG_LQD_60D_ZSCORE"
        if abs(z)<threshold or m.get("sample_days",60)<(60 if structural else 20):
            continue
        label = "60D 結構性" if structural else "20D 高頻"
        linked = next((r["trigger_id"] for r in anchor["hard_triggers"] if r["metric"]==name),None)
        yield exception(now,"VOL_CREDIT_SPIKE",name,
                        f"HYG/LQD {label}信用脈衝觸警，Z={z:+.2f}σ（門檻 ±{threshold:g}σ，{m['confidence_badge']}）。",
                        name,z,as_of=m["as_of_date"],severity="CRITICAL" if structural else "HIGH",
                        review=structural,threshold=-threshold if z<0 else threshold,z=z,unit="sigma",
                        linked_trigger_id=None if structural else linked,
                        linked_house_view_ids=house_links(anchor,"HV-AI-CREDIT-SPREAD"),
                        pair_closure=None,consumed_in_weekly_id=None)


def emit_credit_exceptions(us_hf_payload,threshold_z,*,root=ROOT,now=None):
    """Write both windows under one lock, or none on invalid input."""
    now = now or datetime.now(TPE)
    with transaction(root) as folder:
        a,q = current(folder,now)
        if not a or positive(threshold_z)!=a["post_mortem_overrides"]["zscore_alert_threshold"]:
            raise ValueError("credit alert threshold differs from weekly policy")
        rows = list(credit_exceptions(now,a,us_hf_payload["zscore_metrics"],threshold_z))
        return upsert(folder,a,q,rows,now) if rows else q


def qa_failure(root,now,count):
    with transaction(root) as folder:
        a,q = current(folder,now)
        item = exception(now,"QA_GATE_FAILURE","BRIEF","晨報未通過發布檢查","error_count",count,unit="items")
        upsert(folder,a,q,[item],now)


def fields(obj,allowed):
    if not isinstance(obj,dict) or set(obj)-set(allowed):
        raise ValueError("unknown observation fields")


def observed_exceptions(root,now,a,q,obs):
    # Only independent observations are accepted. Never ingest a supplied realized R or score.
    items = []
    fields(obs,("date","metrics","positions","falsifications","prints"))
    closed = {i["pair_closure"]["pair_id"] for i in q["exceptions"]
              if i["category"]=="PAIR_CLOSED" and i["status"]=="OPEN" and i["date"]<obs["date"]}
    pool = {p["pair_id"]:p for p in a["active_pairs"]}
    for name,fill in obs.get("positions",{}).items():
        fields(fill,("ratio","manual_abort"))
        if name not in pool or name in closed or type(fill.get("manual_abort",False)) is not bool:
            raise ValueError("unrecognized or already closed position")
        p,x = pool[name],positive(fill["ratio"])
        if x<=p["stop_ratio"]:
            reason = "HIT_SL"
        elif x>=p["target_ratio"]:
            reason = "HIT_TP"
        elif fill.get("manual_abort"):
            reason = "MANUAL_ABORT"
        else:
            continue
        r = (x-p["entry_ratio"])/(p["entry_ratio"]-p["stop_ratio"])
        items.append(exception(now,"PAIR_CLOSED",name,f"{name} {reason} · {r:+.2f}R","exit_ratio",x,
            pair_closure=dict(pair_id=name,close_reason=reason,exit_ratio=x,realized_r=round(r,6))))
    for f in obs.get("falsifications",[]):
        fields(f,("house_view_id","metric","value","operator","threshold"))
        val,limit = number(f["value"]),number(f["threshold"])
        if OPS[f["operator"]](val,limit):
            hv = f["house_view_id"]
            items.append(exception(now,"EARNINGS_FALSIFICATION",hv+"-"+f["metric"],f'{hv} 財報證偽 · {f["metric"]}',
                                   f["metric"],val,threshold=limit,linked_house_view_ids=[hv],review=True))
    for o in obs.get("prints",[]):
        fields(o,("brief_date","actual_print","us10y_bps","spx_pct","tx_night_pts"))
        lock = checked_lock(brief_path(root,o["brief_date"]))
        event = lock["audit_hooks"]["event_matrix"]
        if (lock["audit_hooks"]["mode"]!="FORWARD" or lock["date"]>obs["date"] or
                lock["audit_hooks"]["weekly_anchor"].get("anchor_id")!=a["anchor_id"] or
                datetime.fromisoformat(event["release_at"])>now):
            raise ValueError("need this week's released, sealed event")
        result = grade_event_matrix(event["scenarios"],o["actual_print"],o.get("us10y_bps"),
                                    o.get("spx_pct"),o.get("tx_night_pts"),tick=event["tick"])
        if result["decoupling_alert"]:
            name = event["event_name"]
            links = next((e["linked_house_view_ids"] for e in a["event_switches"] if e["event_name"]==name
                         and e["event_date"]==datetime.fromisoformat(event["release_at"]).astimezone(TPE).date().isoformat()),None)
            if links is None:
                raise ValueError("event is not in the weekly switches")
            items.append(exception(now,"REGIME_DECOUPLING",name,name+" 傳導反向 · "+"/".join(result["reversed_assets"]),
                                   name,o["actual_print"],severity="CRITICAL",review=True,linked_house_view_ids=links))
    return items


def market_signals(now,anchor,quant,threshold,values):
    indicators = quant["indicators"]
    for ticker,name in (("^TNX","US10Y_YIELD_PCT"),("^TWII","TWII_CLOSE")):
        quote = quant.get("regular_closes",{}).get(ticker)
        if quote:
            values[name] = number(quote["close"])
    credit = indicators.get("credit_pulse_hyg_lqd",{})
    if credit.get("ratio") is not None:
        values["HYG_LQD"] = positive(credit["ratio"])
    metrics = credit_metrics(credit,threshold)
    for m in metrics:
        values[m["metric_name"]] = number(m["z_score"])
    yield from credit_exceptions(now,anchor,metrics,threshold)
    vix = indicators.get("vix_term_structure",{})
    if vix.get("vix") is not None:
        values["VIX"] = positive(vix["vix"])
        z = vix.get("zscore_60d")
        if z is not None and vix.get("sample_days",0)>=60 and abs(number(z))>=threshold:
            key = "VIX_VIX3M_60D_ZSCORE"
            yield exception(now,"VOL_CREDIT_SPIKE",key,f"VIX/VIX3M 60D 異常 {z:+.2f}σ",
                            key,z,as_of=vix["date"],z=z,threshold=-threshold if z<0 else threshold,unit="sigma")
    if vix.get("ratio") is not None:
        ratio = values["VIX_VIX3M_RATIO"] = positive(vix["ratio"])
        if (vix["vix"]>=vix["vix3m"] if vix.get("vix3m") and vix.get("vix") else ratio>=1):
            yield exception(now,"VOL_CREDIT_SPIKE","VIX_VIX3M_RATIO",f"VIX/VIX3M 逆價差警報 {ratio:.3f}",
                            "VIX_VIX3M_RATIO",ratio,as_of=vix["date"],threshold=1,unit="ratio",severity="CRITICAL",
                            review=True,linked_house_view_ids=house_links(anchor,"HV-US-RATES-TERM-PREM"))
    for m in quant.get("tw_chips",{}).get("zscore_metrics",[]):
        name,z = m["metric_name"],number(m["z_score"])
        values[name] = number(m["latest_value"])
        if m["sample_days"]>=20 and abs(z)>=threshold:
            yield exception(now,"VOL_CREDIT_SPIKE",name,f"台股籌碼 {name} 觸警 {z:+.2f}σ",
                            name,m["latest_value"],as_of=m["as_of_date"],z=z,threshold=threshold,unit=m["unit"],
                            severity="HIGH" if abs(z)>=2 else "INFO",
                            linked_house_view_ids=house_links(anchor,"HV-TW-AI-WORKING-CAP"))


def tracked_closures(now,anchor,queue,obs,quant):
    """A monitored ratio crossing retires an idea, never supplies a trade to settlement."""
    closed = {r["pair_closure"]["pair_id"] for r in queue["exceptions"]
              if r["category"]=="PAIR_CLOSED" and r["status"]=="OPEN" and r["date"]<=obs["date"]}
    prices = quant["regular_closes"]
    for pair in anchor["active_pairs"]:
        name = pair["pair_id"]
        if name in closed or name in obs.get("positions",{}):
            continue
        left,right = (prices[pair[k+"_ticker"]] for k in ("long","short"))
        session = quant["monitor_sessions"]["tw" if name.startswith("PAIR-TW-") else "us"]
        if left["date"]!=session or right["date"]!=session:
            raise ValueError("pair legs must use the same verified trading session")
        if session<anchor["valid_from"]:
            continue
        x = positive(left["close"])/positive(right["close"])
        reason = "HIT_SL" if x<=pair["stop_ratio"] else "HIT_TP" if x>=pair["target_ratio"] else None
        if reason:
            level = pair["stop_ratio"] if reason=="HIT_SL" else pair["target_ratio"]
            r = (x-pair["entry_ratio"])/(pair["entry_ratio"]-pair["stop_ratio"])
            yield exception(now,"PAIR_CLOSED",name,f"{name} 收盤比值 {x:.4f} 觸及 {reason}，追蹤結案，未確認成交。",
                            name.replace("-","_")+"_RATIO",x,threshold=level,unit="ratio",severity="INFO",
                            pair_closure=dict(pair_id=name,close_reason=reason,exit_ratio=x,realized_r=round(r,6)))


def policy(root,now,quant,*,emit=False,locked_folder=None,pending=None):
    now = now.astimezone(TPE)
    day = now.date().isoformat()
    with (transaction(root) if locked_folder is None else nullcontext(locked_folder)) as folder:
        a,q = current(folder,now)
        path = folder/"observations"/(day+".json")
        obs = read(path) if path.exists() else {"date":day}
        if obs["date"]!=day:
            raise ValueError("stale observations")
        stale = not a or not a["valid_from"]<=day<=a["valid_until"]
        rules = a["post_mortem_overrides"] if a else {}
        threshold = rules.get("zscore_alert_threshold",1.5)
        events,stops,missing = [],[],[]
        if stale:
            events.append(exception(now,"QA_GATE_FAILURE","STALE_ANCHOR","週報基準缺失或過期，請補跑週報",
                                    "valid_anchor",0,severity="CRITICAL",review=True,threshold=1))
        if a:
            events.extend(observed_exceptions(root,now,a,q,obs))
            values = {k:number(v) for k,v in obs.get("metrics",{}).items()}
            if quant.get("meta",{}).get("fetched_at","")[:10]!=day:
                raise ValueError("stale market observation batch")
            events.extend(market_signals(now,a,quant,threshold,values))
            if not stale and quant.get("monitor_sessions"):
                events.extend(tracked_closures(now,a,q,obs,quant))
            for rule in a["hard_triggers"]:
                rid = rule["trigger_id"]
                conds = [rule]+([rule["secondary_condition"]] if rule.get("secondary_condition") else [])
                absent = [r["metric"] for r in conds if r["metric"] not in values]
                hit = not absent and all(OPS[r["operator"]](values[r["metric"]],r["threshold"]) for r in conds)
                missing.extend(absent)
                desc = " 且 ".join(f'{r["metric"]} {r["operator"]} {r["threshold"]}' for r in conds)
                stops.append(dict(indicator=rid,rule=desc+" · "+rule["action_directive"],triggered=hit,
                                  current=" / ".join(str(values.get(r["metric"],"缺資料")) for r in conds),
                                  distance="缺少觀測" if absent else rule["severity"],anchor_trigger=True))
                if hit:
                    events.append(exception(now,"HARD_TRIGGER_BREACH",rid,desc,rule["metric"],values[rule["metric"]],
                                            threshold=rule["threshold"],linked_trigger_id=rid,
                                            review=rule["severity"]=="HARD_STOP",
                                            severity="CRITICAL" if rule["severity"]=="HARD_STOP" else "HIGH"))
        if missing:
            events.append(exception(now,"QA_GATE_FAILURE","MISSING_METRICS","紅線資料不足 · "+"、".join(missing),
                                    "missing_metrics",len(missing),severity="HIGH"))
        if pending is not None:
            pending.extend(events)
        if events:
            q = upsert(folder,a,q,events,now) if emit else merge_queue(a,q,events,now)
        combined = {x["idempotency_key"]:x for x in q["exceptions"] if x["status"]=="OPEN" and x["date"]<=day}
        closed = sorted({x["pair_closure"]["pair_id"] for x in combined.values() if x["category"]=="PAIR_CLOSED"})
        stop = any(x["category"]=="HARD_TRIGGER_BREACH" and x["severity"]=="CRITICAL" for x in combined.values())
        cap = a["regime_policy"]["max_equity_exposure_pct"] if a else 0
        cap = max(0,min(100,cap*(1+rules.get("exposure_cap_adj_pct",0)/100)))
        blocked = stale or bool(missing) or stop or cap==0
        view = dict(anchor_id=q["anchor_id"],day=day,stale=stale,reduce_only=blocked,closed=closed,
                    max_equity_exposure_pct=round(cap,6),z_threshold=threshold,stops=stops,
                    status=(STALE if a else "STALE ANCHOR（尚無核定基準，只減不加）") if stale else
                           ("只減不加" if blocked else "基準有效"))
        return a,view


def project(data,plan,a,view):
    """Apply the overlay before binding and again on a copy at validation time."""
    t = data["tactical_v2"]
    data["handoff"] = view
    b3 = t[BLOCK3]
    header = t["decision_header"]
    pool = {p["pair_id"]:p for p in a["active_pairs"]} if a else {}
    eligible = set() if view["reduce_only"] else set(pool)-set(view["closed"])
    t[BLOCK4] = [row for row in t[BLOCK4] if row["id"] in eligible]
    for row in t[BLOCK4]:
        p = pool[row["id"]]
        row.update(entry_basis=p["entry_basis"],max_position_pct=min(view["max_equity_exposure_pct"],p["max_position_pct"]))
        if (row["long_leg"].split()[0]!=p["long_ticker"] or row["short_leg"].split()[0]!=p["short_ticker"]
                or any(row[k+"_ratio"]!=p[k+"_ratio"] for k in ("entry","target","stop"))):
            raise ValueError("pair levels or symbols differ from weekly policy")
        if plan is not None:
            rule = plan["pairs"][row["id"]]
            if rule["trigger"]!=MODES[p["entry_basis"]]:
                raise ValueError("entry trigger differs from weekly policy")
            if p["stop_mode"]=="ATR_1_5X":
                minimum = max(1.5,a["post_mortem_overrides"]["pair_stop_atr_mult"])*positive(rule["ratio_atr14"])
                if p["entry_ratio"]-p["stop_ratio"]+1e-10 < minimum:
                    raise ValueError("stop distance below weekly ATR minimum")
    switches = [s for s in a["event_switches"] if s["enable_payoff_matrix"]] if a and not view["stale"] else []
    if plan is not None:
        event = plan["event_matrix"]
        if not switches:
            plan["event_matrix"] = None
        elif event:
            day = datetime.fromisoformat(event["release_at"]).astimezone(TPE).date().isoformat()
            if not any((s["event_date"],s["event_name"],s["metric_scope"])==
                       (day,event["event_name"],event["metric_scope"]) for s in switches):
                raise ValueError("event not authorized by weekly policy")
        if any(s["event_date"]==view["day"] for s in switches) and (not plan["event_matrix"] or day!=view["day"]):
            raise ValueError("required event matrix missing")
    if not switches or (plan is not None and not plan["event_matrix"]):
        b3.update(event_banner="本日未啟用事件矩陣",payoff_matrix=[])
    gates = b3["hard_triggers"]
    gates["stop_hedge_gates"] = [g for g in gates["stop_hedge_gates"] if not g.get("anchor_trigger")]+view["stops"]
    if view["reduce_only"]:
        header.update(action_code="HEDGE_REDUCE",action_delta=GUARD,position_posture=GUARD)
        data["meta"].setdefault("executive_brief",{}).update(action_note=GUARD,triggers=[])
        gates["add_risk_gates"] = []
        for s in b3["payoff_matrix"]:
            s["execution_order"] = GUARD
    z_limit = view["z_threshold"]
    block = t[BLOCK1]
    if z_limit!=1.5 and "qa_inputs" in data:
        prepare_chips(data,data["qa_inputs"]["tw_chips"],z_limit)
    for row in block["alerts"]:
        z = row.get("zscore")
        if z is not None and z_limit!=1.5:
            hit = abs(number(z))>=z_limit
            row.update(alert_active=hit,severity=("extreme_pos" if z>0 else "extreme_neg") if hit else "watch")
    return data


def verify_projection(root,data,quant,now,*,locked_folder=None):
    a,view = policy(root,now,quant,emit=locked_folder is not None,locked_folder=locked_folder)
    hooks = data["audit_hooks"]
    if hooks["weekly_anchor"]!=(a or {}) or data.get("handoff")!=view:
        raise ValueError("morning handoff differs from current state")
    plan = dict(event_matrix=deepcopy(hooks["event_matrix"]),pairs={p["pair_id"]:p for p in hooks["pairs"]})
    if project(deepcopy(data),plan,a,view)!=data or plan["event_matrix"]!=hooks["event_matrix"]:
        raise ValueError("unapproved actions after applying weekly overlay")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description="Process same-day observations without reopening the morning seal.")
    parser.add_argument("--root",type=Path,default=ROOT)
    args = parser.parse_args()
    now = datetime.now(TPE)
    if now.weekday()>4:
        parser.error("daily observations are weekday-only")
    _,view = policy(args.root,now,read(args.root/"data/quant_latest.json"),emit=True)
    print(view["anchor_id"],view["status"],"closed",view["closed"])
