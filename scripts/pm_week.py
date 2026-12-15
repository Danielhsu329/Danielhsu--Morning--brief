"""Weekly cohorts use maturity week, event week and Friday settlement respectively."""
from datetime import date, datetime, timedelta
from statistics import mean
from collections import Counter

from daily_audit import TPE
from pm_metrics import fraction, number, variant_summary
from pm_settlement import event, pair, variant
from pm_sources import ny_day


def discipline(locks, qa, snap, monday, friday):
    first, last = monday.isoformat(), friday.isoformat()
    attempts = {}
    for row in sorted(qa, key=lambda x:x["at"]):
        if first <= row["day"] <= last:
            attempts.setdefault(row["day"], []).append(row)
    passed = sum(r[0]["passed"] for r in attempts.values())
    fixed = sum(not r[0]["passed"] and any(x["passed"] for x in r[1:]) for r in attempts.values())
    failures = [a for rows in attempts.values() for a in rows if not a["passed"]]
    findings = [issue for rows in attempts.values() for row in rows for issue in row.get("issues",[])]
    errors = [i for i in findings if i["severity"] == "ERROR"]
    rules = Counter(i["rule_id"] for i in errors)
    sources = Counter(i["source"] for i in errors)
    z, red = {}, []
    until = datetime.combine(friday + timedelta(days=1), datetime.min.time(), TPE).replace(hour=6)
    history = []
    for row in snap.get("z_observations", []):
        if row["source"]:
            history.append((datetime.fromisoformat(row["at"]), row["values"]))
    for lock in locks:
        h = lock["audit_hooks"]
        if h["mode"] != "FORWARD":
            continue
        if first <= h["date"] <= last:
            for gate in h["redlines"]:
                if gate["triggered"]:
                    rec = snap.get("executions", {}).get(h["date"], {}).get(gate["id"], {})
                    actual = rec.get("executed") if rec.get("receipt") else None
                    if actual is not None and type(actual) is not bool:
                        raise ValueError("invalid execution receipt")
                    red.append(dict(day=h["date"], id=gate["id"], executed=actual))
        start = datetime.fromisoformat(lock["sealed_at"])
        end = start + timedelta(hours=48)
        if not until - timedelta(days=7) < end <= until:
            continue
        limit = h.get("weekly_anchor",{}).get("post_mortem_overrides",{}).get("zscore_alert_threshold",1.5)
        for name, initial in h["z_signals"].items():
            if abs(initial) < limit:
                continue
            stats = z.setdefault(name, dict(false=0, n=0, missing=0))
            points = sorted((ts, number(vals[name])) for ts, vals in history
                            if start < ts <= end and name in vals)
            # Require a late observation, not an inference from a missing alert.
            if not points or points[-1][0] < end - timedelta(hours=6):
                stats["missing"] += 1
                continue
            stats["n"] += 1
            reverted = next((i for i, (_, v) in enumerate(points) if abs(v) < 1), None)
            if reverted is not None and all(abs(v) < limit for _,v in points[reverted:]):
                stats["false"] += 1
    for s in z.values():
        s["rate"] = fraction(s["false"], s["n"])
    return dict(qa_days=len(attempts), first_pass=passed, first_pass_rate=fraction(passed,len(attempts)),
                repaired_days=fixed, failed_attempts=len(failures),
                warning_count=sum(i["severity"] == "WARNING" for i in findings),
                error_rules=dict(rules.most_common()), error_sources=dict(sources.most_common()),
                top_error_rule=rules.most_common(1)[0][0] if rules else None,
                top_error_source=sources.most_common(1)[0][0] if sources else None,
                violations=sum(len(r["errors"]) for r in failures), z=z, redlines=red,
                missing_receipts=sum(g["executed"] is None for g in red),
                execution_rate=fraction(sum(g["executed"] is True for g in red),
                                        sum(g["executed"] is not None for g in red)))


def feedback(report, previous, baseline):
    a = {**baseline}
    if "review_z_thresholds" in a:
        a["review_z_thresholds"] = list(a["review_z_thresholds"])
    actions, alerts = [], []
    a["effective_week"] = (date.fromisoformat(report["through"]) + timedelta(days=3)).isoformat()
    events = [e["id"] for e in report["events"] if e.get("decoupling_alert")]
    if events:
        a["review_regime_and_stock_bond_corr"] = True
        alerts.append("傳導反向，重評總經 Regime 與股債相關性 · " + "、".join(events))
        actions.append("重評股債傳導假設")
    w = report["rolling"]
    if w["complete"] and w["hit_rate"] is not None and w["hit_rate"] < .4:
        if "active_exposure_cap_pct" in baseline:
            cap = number(baseline["active_exposure_cap_pct"])
            if not 0 <= cap <= 100:
                raise ValueError("exposure cap not in percent")
            a["active_exposure_cap_pct"] = round(cap * .9, 6)
        else:
            a["active_exposure_multiplier"] = .9
        alerts.append("近四週有效命中率低於 40%")
        actions.append("建議主動曝險上限 × 0.90")
    gaps = any(x["kind"] == "pairs" and x["mode"] == "FORWARD" for x in report["pending"])
    recent = (previous[-1]["last_trades"] if previous else []) + sorted(
        [p for p in report["pairs"] if p.get("exit_at")], key=lambda p:p["exit_at_utc"])
    if gaps:
        recent = []
    report["last_trades"] = recent[-2:]
    if (any(p.get("exit_at") for p in report["pairs"]) and len(recent) >= 2
            and all(p["status"] == "HIT_SL" and p["washout_flag"] for p in recent[-2:])):
        a["pair_stop_atr_multiple"] = 1.5
        actions.append("連續兩筆停損後反彈，停損距離放寬至至少 1.5 × 比值 ATR")
    for name, stats in report["discipline"]["z"].items():
        if stats["rate"] is not None and stats["rate"] > .6:
            a.setdefault("review_z_thresholds", []).append(name)
            actions.append(f"{name} 誤報逾 60%，檢查樣本量並評估 2σ")
    report.update(alerts=alerts, actions=actions, anchor=a)


def tally(report, previous, baseline):
    vs, es, ps = report["variants"], report["events"], report["pairs"]
    report["variant_summary"] = variant_summary(vs)
    current = date.fromisoformat(report["through"])
    weeks = {r["through"]: r for r in [*previous, report]}
    wanted = [(current - timedelta(days=7*i)).isoformat() for i in range(4)]
    cohorts = [weeks[d]["variants"] for d in wanted if d in weeks]
    report["rolling"] = dict(complete=len(cohorts)==4 and all(
        any(v["status"] in ("HIT","MISS","NOISE") for v in group) for group in cohorts),
        **variant_summary([v for group in cohorts for v in group]))
    obs = [x for e in es for x in e.get("transmission_hit", {}).values() if x is not None]
    scores = [e["rps_score"] for e in es if "rps_score" in e]
    report["event_summary"] = dict(rps=mean(scores) if scores else None, n=len(scores),
        preliminary=sum(e["status"] == "PRELIMINARY" for e in es),
        hits=sum(obs), assessed=len(obs), hit_rate=fraction(sum(obs), len(obs)))
    done = [p for p in ps if p.get("realized_r") is not None]
    report["pair_summary"] = dict(n=len(done),
        total_r=sum(p["realized_r"] for p in done) if done else None,
        mean_r=mean(p["realized_r"] for p in done) if done else None,
        equal_weight_return_pct=mean(p["ret_pct"] for p in done) if done else None)
    last = previous[-1].get("cumulative_return_pct") if previous else None
    ret = report["pair_summary"]["equal_weight_return_pct"]
    report["cumulative_return_pct"] = last if ret is None else ((1+(last or 0)/100)*(1+ret/100)-1)*100
    feedback(report, previous, baseline)
    mistakes = []
    for e in es:
        if e.get("decoupling_alert"):
            mistakes.append(e["id"] + " 傳導反向 · " + " / ".join(e["reversed_assets"]))
        elif False in e.get("transmission_hit", {}).values():
            mistakes.append(e["id"] + " 資產反應超出預估區間")
        if e.get("rps_score", 0) > .30:
            mistakes.append(e["id"] + " 情境預測誤差偏高")
    mistakes += [p["id"] + (" 停損後反彈超過 1.5R" if p["washout_flag"] else " 觸及停損")
                 for p in ps if p["status"] == "HIT_SL"]
    mistakes += [v["id"] + " 方向與預期相反" for v in vs if v["status"] == "MISS"]
    if report["discipline"]["failed_attempts"]:
        mistakes.append("晨報 QA 有攔截紀錄，請核對原始驗證錯誤")
    mistakes += [g["id"] + " 觸發後未執行" for g in report["discipline"]["redlines"] if g["executed"] is False]
    report["mistakes"] = mistakes


def settle(locks, qa, snap, previous, baseline):
    friday = date.fromisoformat(snap["through"])
    monday = friday - timedelta(days=4)
    if friday.weekday() != 4:
        raise ValueError("through must be Friday")
    first = monday.isoformat()
    report = dict(through=friday.isoformat(), start=first, variants=[], events=[], pairs=[],
                  backfill=[], pending=[], revisions=[], source_errors=snap.get("errors", {}))
    def evaluate(fn, *args):
        try:
            return fn(snap, *args)
        except (KeyError, ValueError, ArithmeticError, IndexError) as exc:
            return dict(status="DATA_GAP", reason=str(exc))

    seen = set()
    plans = set()
    for lock in sorted(locks, key=lambda l:l["date"]):
        h, day = lock["audit_hooks"], lock["date"]
        if day > report["through"]:
            continue
        pilot = h["mode"] == "BACKFILL"
        age = (friday - date.fromisoformat(day)).days
        def record(key, item):
            item.update(day=day, kind=key, mode=h["mode"])
            if item["status"] in ("DATA_GAP", "PENDING"):
                report["pending"].append(item)
            if pilot:
                report["backfill"].append(item)
            elif item["status"] not in ("DATA_GAP","PENDING"):
                report[key].append(item)

        v = h["variant"]
        if age <= 14:
            row = evaluate(variant, h)
            if row.get("maturity", first) >= first:
                record("variants", dict(id=v["thesis_id"], proxy=v["long_ticker"]+"/"+v["short_ticker"],
                                        direction=v["expected_dir"], **row))
        e = h["event_matrix"]
        if e:
            release = ny_day(datetime.fromisoformat(e["release_at"])).date().isoformat()
            key = (e["event_name"], e["release_at"])
            if first <= release <= report["through"] and key not in seen:
                record("events", dict(id=e["event_name"], **evaluate(event, e)))
                if not pilot:
                    seen.add(key)
            elif release < first and age <= 200 and (e.get("series") == "WPSFD49104" or pilot):
                row = evaluate(event, e)
                if row["status"] == "FINAL" and key not in seen:
                    report["revisions"].append(dict(id=e["event_name"], day=day, mode=h["mode"],
                                                   actual_print=row["actual_print"], rps_score=row["rps_score"]))
                    seen.add(key)
        if day >= first:
            for p in h["pairs"]:
                if p["pair_id"] in plans and not pilot:
                    continue
                if not pilot:
                    plans.add(p["pair_id"])
                row = evaluate(pair, day, p)
                if "exit_at" in row:
                    stamp = row["exit_at"].replace("CLOSE","13:30" if p["long"].endswith((".TW",".TWO")) else "16:00")
                    local = datetime.fromisoformat(stamp).replace(tzinfo=TPE)
                    zone = TPE if p["long"].endswith((".TW",".TWO")) else ny_day(local).tzinfo
                    row["exit_at_utc"] = int(local.replace(tzinfo=zone).timestamp())
                record("pairs", dict(id=p["pair_id"], proxy=p["long"]+"/"+p["short"], **row))
    report["discipline"] = discipline(locks, qa, snap, monday, friday)
    tally(report, previous, baseline)
    return report
