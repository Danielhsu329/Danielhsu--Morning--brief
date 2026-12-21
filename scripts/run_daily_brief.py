"""Stage an unsigned v2 narrative, verify it and publish only to the selected local root."""
import argparse
from contextlib import contextmanager
from datetime import date, datetime, time
import json
from pathlib import Path
import re
import shutil
from time import perf_counter
from uuid import uuid4

import backfill_tw_chips as chips
from build_v2_html import render_pages
import daily_audit as da
import daily_handoff as daily
import fetch_quant_metrics as fetch
import fetch_us_hf_metrics as us
import handoff_io as io
from precompute_qa import precompute
from qa_audit import record_attempt
from qa_inputs import BLOCK1, BLOCK2, BLOCK4, metric_key
from self_learning_bridge import render_self_learning_panel_html
from validate_brief import confidence, validate_brief

ROOT, TPE = da.ROOT, da.TPE


def append_log(path,row):
    with io.file_lock(path.with_suffix(".lock")):
        with path.open("a",encoding="utf-8",newline="\n") as f:
            f.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")


@contextmanager
def timed(receipt,name):
    receipt["failed_stage"] = name
    start = perf_counter()
    try:
        yield
    finally:
        receipt["stage_timings_sec"][name] = round(perf_counter()-start,4)
    receipt["failed_stage"] = None


def observation(root,day):
    path = root/"state/observations"/(day+".json")
    return da.read(path) if path.exists() else {"date":day}


def load_state(root,stage,now):
    day = now.date().isoformat()
    a,q = io.current(root/"state",now)
    if a:
        da.write(stage/"state/weekly_anchor.json",a)
    da.write(stage/"state/daily_exceptions.json",q)
    obs = observation(root,day)
    da.write(stage/"state/observations"/(day+".json"),obs)
    for row in obs.get("prints",[]):
        lock = da.checked_lock(da.brief_path(root,row["brief_date"]))
        da.write(da.brief_path(stage,lock["date"]),lock)
        path = Path("data")/(lock["date"]+".json")
        da.write(stage/path,da.read(root/path))
    stale = not a or not a["valid_from"]<=day<=a["valid_until"]
    closed = {r["pair_closure"]["pair_id"] for r in q["exceptions"]
              if r["category"]=="PAIR_CLOSED" and r["status"]=="OPEN" and r["date"]<=day}
    eligible = [] if stale else [p for p in a["active_pairs"] if p["pair_id"] not in closed]
    enabled = not stale and any(e["event_date"]==day and e["enable_payoff_matrix"] for e in a["event_switches"])
    limit = a["post_mortem_overrides"]["zscore_alert_threshold"] if a else 1.5
    return (a,q,obs),eligible,limit,0 if enabled else 2


def market_data(root,stage,now,eligible,threshold,dte,cached):
    directory = stage/"data"
    directory.mkdir(exist_ok=True)
    for name in ("tw_chip_history.csv","tw_chip_zscore_latest.json","self_learning_20d.json"):
        if (root/"data"/name).exists():
            shutil.copyfile(root/"data"/name,directory/name)
    if cached:
        quant = da.read(root/"data/quant_latest.json")
    else:
        symbols = {p[k] for p in eligible for k in ("long_ticker","short_ticker")}
        quant = fetch.collect(directory,now=now,min_dte=dte,extra_symbols=symbols)
    tw = da.read(directory/"tw_chip_zscore_latest.json")
    if tw!=quant["tw_chips"] or date.fromisoformat(tw["as_of_date"])>chips.cutoff(now):
        raise ValueError("Taiwan snapshot or market cutoff mismatch")
    chips.verify_history(directory/"tw_chip_history.csv",tw)
    hf = us.project(quant,now.date(),threshold,dte)
    quant["monitor_sessions"] = dict(us=hf["as_of_date"],tw=tw["as_of_date"])
    twii = quant["regular_closes"].get("^TWII")
    if twii and twii["date"]!=tw["as_of_date"]:
        raise ValueError("TWII and Taiwan chip sessions differ")
    da.write(directory/"us_hf_metrics_latest.json",hf)
    da.write(directory/"quant_latest.json",quant)
    return quant,hf


def attach_signals(data,hf):
    tv = data["tactical_v2"]
    b2 = tv[BLOCK2]
    vix,credit = hf["vix_term_structure"],hf["credit_pulse"]
    b2["vix_term_structure"].update({k:vix[k] for k in ("vix","vix3m","ratio","zscore_60d")})
    b2["credit_pulse"].update(hyg_lqd_ratio=credit["ratio"],**{k:credit[k] for k in
                              ("ma20","vs_ma20_pct","chg_20d_pct","zscore_20d","zscore_60d")})
    corr = hf["stock_yield_corr"]
    b2["real_eyg_and_corr"].update(nominal_10y_pct=corr["us10y_yield_pct"],
        spy_10y_yield_corr_20d=corr["spy_vs_10y_yield_20d"],spy_10y_yield_corr_60d=corr["spy_vs_10y_yield_60d"],
        spy_vs_tlt_price_20d=corr["spy_vs_tlt_price_20d"],spy_vs_tlt_price_60d=corr["spy_vs_tlt_price_60d"])
    credit_names = {m["metric_name"] for m in hf["zscore_metrics"]}
    alerts = [r for r in tv[BLOCK1]["alerts"] if metric_key(r) not in credit_names | {"credit_pulse_hyg_lqd"}]
    for m in hf["zscore_metrics"]:
        n,z = m["sample_days"],m["z_score"]
        alerts.append(dict(metric=f"HYG / LQD 信用脈衝 {n}D",category="信用風險",source_key=m["metric_name"],
                           current_display=str(credit["ratio"]),context_baseline=m["as_of_date"],
                           zscore=z,z_window=f"{n}D",sample_days=n,confidence_badge=m["confidence_badge"],
                           alert_active=m["alert_active"],signal="達到警戒值" if m["alert_active"] else "低於警戒值",
                           severity=("extreme_pos" if z>0 else "extreme_neg") if m["alert_active"] else "watch"))
    tv[BLOCK1]["alerts"] = alerts


def assemble(root,stage,now,quant,hf):
    day = now.date().isoformat()
    narrative = da.read(root/"inputs"/now.strftime("daily_narrative_%Y%m%d.json"))
    if "draft" in narrative:
        draft,plan = narrative["draft"],narrative["plan"]
    else:
        draft = narrative
        plan = draft.pop("audit_hooks")
        if isinstance(plan["pairs"],list):
            plan["pairs"] = {r["pair_id"]:r for r in plan["pairs"]}
    if set(draft).intersection({"qa_inputs","audit_hooks","handoff","qa_summary"}):
        raise ValueError("need unsigned narrative, never reuse a sealed forecast")
    meta = draft["meta"]
    if (meta["date"],meta["tw_trade_date"],meta["us_trade_date"])!=(day,quant["tw_chips"]["as_of_date"],hf["as_of_date"]):
        raise ValueError("narrative and evidence dates differ")
    a,view = daily.policy(stage,now,quant)
    attach_signals(draft,hf)
    if hf["min_dte"]!=0:
        plan["event_matrix"] = None
    daily.project(draft,plan,a,view)
    if not view["reduce_only"]:
        expected = {p["pair_id"] for p in a["active_pairs"]}-set(view["closed"])
        if {r["id"] for r in draft["tactical_v2"][BLOCK4]}!=expected:
            raise ValueError("narrative omits a surviving weekly pair")
    data = precompute(draft,quant)
    for row in data["tactical_v2"][BLOCK4]:
        row["planned_rr"] = row["reward_risk_ratio"]
    da.bind_forward(data,plan,a)
    manifest_path = root/"data/manifest.json"
    prior = da.read(manifest_path) if manifest_path.exists() else {}
    dates = prior.get("dates",[])
    if dates and (prior.get("latest")!=dates[0] or len(dates)!=len(set(dates))):
        raise ValueError("malformed current manifest")
    manifest = dict(prior,latest=day,dates=[day]+[d for d in dates if d!=day])
    da.write(stage/"data/manifest.json",manifest)
    da.write(stage/"data"/(day+".json"),data)
    da.write(stage/"data/latest.json",data)
    da.write(stage/now.strftime("brief_%Y%m%d.json"),data)
    return data,prior


def gate(root,stage,now,data,receipt):
    issues = []
    try:
        errors = validate_brief(issues=issues,candidate=data,root=stage,now=now)
    except Exception as exc:
        errors = [f"QA validation aborted: {exc}"]
    typed = {str(i):i.rule_id for i in issues if i.severity=="ERROR"}
    error_rules = [typed.get(msg,"AUDIT_HOOK" if msg.startswith("AUDIT HOOK ERROR:") else "LEGACY_GATE")
                   for msg in errors]
    warning_rules = [i.rule_id for i in issues if i.severity=="WARNING"]
    receipt.update(qa_passed=not errors,qa_issue_count=len(errors)+len(warning_rules))
    append_log(root/"logs/qa_audit_log.jsonl",dict(run_id=receipt["run_id"],date=receipt["brief_date"],
        timestamp=io.timestamp(now),dry_run=receipt["dry_run"],passed=not errors,errors=errors,
        error_count=len(errors),warning_count=len(warning_rules),error_rules=error_rules,
        warning_rules=warning_rules,rule_ids=error_rules+warning_rules))
    if not receipt["dry_run"]:
        record_attempt(root,now,errors,issues)
    if errors:
        raise ValueError("QA gate: "+" | ".join(errors))
    data["qa_summary"] = confidence(issues)
    da.write(stage/now.strftime("brief_%Y%m%d.json"),data)
    da.write(stage/"data"/(receipt["brief_date"]+".json"),data)
    da.write(stage/"data/latest.json",data)


def render(root,stage,now,data,events):
    from jinja2 import Environment, FileSystemLoader, StrictUndefined
    template = Environment(loader=FileSystemLoader(ROOT/"templates"),autoescape=True,
                           undefined=StrictUndefined).get_template("daily_brief.html.j2")
    ordered = sorted(events,key=lambda r:not r["requires_regime_review"])
    panel = template.render(day=data["meta"]["date"],rows=ordered,
                            urgent=sum(r["requires_regime_review"] for r in events))
    sl_panel = render_self_learning_panel_html(root)
    weekly = "latest.html" if (root/"archive/weekly/latest.html").exists() else "20261212.html"
    pages = render_pages(data,weekly=weekly)
    ymd = now.strftime("%Y%m%d")
    for name,html in zip(("index.html",f"archive/{ymd}.html"),pages,strict=True):
        html = re.sub(r"<main\b[^>]*>",lambda m:m[0]+panel+sl_panel,html,count=1)
        if (len(html)<200 or 'id="dailyExceptionSummary"' not in html or not html.rstrip().endswith("</html>")
                or re.search(r"{{|{%|%}|__[A-Z_]+__",html)):
            raise ValueError("unresolved or incomplete daily HTML")
        da.write(stage/name,html)
        if name!="index.html":
            nested = html.replace("<head>",'<head><base href="../">',1)
            da.write(stage/f"archive/daily/{ymd}.html",nested)
            da.write(stage/f"daily_{ymd}.html",nested)


def publish(root,stage,now,data,quant,initial,prior,events,*,seal_time):
    day = now.date().isoformat()
    ymd = now.strftime("%Y%m%d")
    seal = da.brief_path(stage,day)
    da.seal(stage,data,now=seal_time)
    da.checked_lock(seal)
    da.write(stage/f"data/briefs/brief_{ymd}.json",data)
    files = ["data/quant_latest.json","data/us_hf_metrics_latest.json","data/tw_chip_history.csv",
             "data/tw_chip_zscore_latest.json",f"data/{day}.json",f"data/briefs/brief_{ymd}.json",
             f"archive/{ymd}.html",f"archive/daily/{ymd}.html",f"data/audit/brief_{ymd}.json",
             "state/daily_exceptions.json","data/latest.json","data/manifest.json","index.html"]
    if (stage/"data/timeseries_cache.json").exists():
        files.insert(0,"data/timeseries_cache.json")
    with io.transaction(root) as folder:
        live = io.current(folder,now)
        if (*live,observation(root,day))!=initial:
            raise ValueError("weekly policy, queue or observations changed during staging")
        manifest = root/"data/manifest.json"
        if (da.read(manifest) if manifest.exists() else {})!=prior or prior.get("latest","")>day:
            raise ValueError("current manifest changed or newer than this edition")
        if da.brief_path(root,day).exists():
            raise ValueError("morning already sealed")
        if da.read(stage/"state/daily_exceptions.json")!=(io.merge_queue(*live,events,now) if events else live[1]):
            raise ValueError("staged exception queue changed")
        if da.read(stage/"data/quant_latest.json")!=quant:
            raise ValueError("staged evidence changed")
        expected = dict(prior,latest=day,dates=[day]+[d for d in prior.get("dates",[]) if d!=day])
        if da.read(stage/"data/manifest.json")!=expected or da.read(stage/"data/latest.json")!=data:
            raise ValueError("staged edition changed after QA")
        backups = {name:(root/name).read_bytes() if (root/name).exists() else None for name in files}
        changed = []
        try:
            for name in files:
                da.write(root/name,(stage/name).read_bytes().decode("utf-8"))
                changed.append(name)
        except Exception:
            for name in reversed(changed):
                if backups[name] is None:
                    (root/name).unlink(missing_ok=True)
                else:
                    da.write(root/name,backups[name].decode("utf-8"))
            raise


def replay_backfill(root,stage,day,receipt):
    """The Dec 15 reconstruction has a different contract. Never promote it to a forecast."""
    with timed(receipt,"historical-qa"):
        lock = da.checked_lock(da.brief_path(root,day))
        if lock["audit_hooks"]["mode"]!="BACKFILL":
            raise ValueError("expected the original backfill receipt")
        data = da.read(root/f"data/{day}.json")
        da.write(stage/f"data/{day}.json",data)
        da.write(stage/"data/latest.json",data)
        da.write(stage/"data/manifest.json",dict(latest=day,dates=[day]))
        errors = validate_brief(day,root=stage)
        if errors:
            raise ValueError(errors)
        da.write(stage/"brief_20261215.json",data)
        page,_ = render_pages(data)
        da.write(stage/"daily_20261215.html",page)
        receipt.update(status="HISTORICAL_REPLAY_PASSED",qa_passed=True,emitted_exception_count=0,
                       mode="BACKFILL",brief_sha256=lock["brief_sha256"])
    return receipt


def run_daily_pipeline(brief_date,dry_run=False,skip_fetch=False,*,root=ROOT,now=None):
    clock = (now or datetime.now(TPE)).astimezone(TPE)
    day = brief_date.isoformat()
    run_id = f"DBRIEF-{brief_date:%Y%m%d}-{clock:%H%M%S}-{uuid4().hex[:12]}"
    stage = root/"staging"/run_id
    receipt = dict(run_id=run_id,brief_date=day,dry_run=dry_run,skip_fetch=skip_fetch,
                   timestamp=io.timestamp(clock),status="FAILED",failed_stage="lock",stage_timings_sec={},
                   staging=str(stage),qa_passed=False)
    try:
        with io.file_lock(root/"staging/.daily_brief.lock",wait=False):
            stage.mkdir()
            if day==da.START and dry_run and skip_fetch:
                return replay_backfill(root,stage,day,receipt)
            with timed(receipt,"1-anchor"):
                if brief_date.weekday()>4 or day<=da.START:
                    raise ValueError("need a weekday after the historical 2026-12-15 reconstruction")
                if dry_run and skip_fetch:
                    clock = datetime.combine(brief_date,time(8),TPE)
                elif brief_date!=clock.date():
                    raise ValueError("live collection requires today's date")
                if not dry_run and (clock.hour>=9 or da.brief_path(root,day).exists()):
                    raise ValueError("morning deadline passed or already sealed")
                initial,pairs,limit,dte = load_state(root,stage,clock)
                receipt.update(anchor_id=initial[1]["anchor_id"],min_dte=dte,
                               active_pair_ids=[p["pair_id"] for p in pairs])
            with timed(receipt,"2-collect"):
                quant,hf = market_data(root,stage,clock,pairs,limit,dte,skip_fetch)
            with timed(receipt,"3-assemble"):
                data,prior = assemble(root,stage,clock,quant,hf)
                receipt.update(is_stale_anchor=data["handoff"]["stale"],reduce_only=data["handoff"]["reduce_only"])
            with timed(receipt,"4-qa"):
                gate(root,stage,clock,data,receipt)
            with timed(receipt,"5-exceptions"):
                events = []
                daily.policy(stage,clock,quant,emit=True,pending=events)
                da.write(stage/"pending_exceptions.json",events)
                receipt["emitted_exception_count"] = len(events)
            with timed(receipt,"6-publish"):
                render(root,stage,clock,data,events)
                if not dry_run:
                    seal_time = now or datetime.now(TPE)
                    if seal_time.astimezone(TPE).date()!=brief_date or seal_time.astimezone(TPE).hour>=9:
                        raise ValueError("morning deadline passed during staging")
                    publish(root,stage,clock,data,quant,initial,prior,events,seal_time=seal_time)
                    receipt["published_html"] = str(root/"archive/daily"/clock.strftime("%Y%m%d.html"))
            receipt["status"] = "DRY_RUN_PASSED" if dry_run else "PUBLISHED"
    except BaseException as exc:
        receipt["error_message"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        append_log(root/"logs/daily_pipeline_history.jsonl",receipt)
    return receipt


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--brief-date",type=date.fromisoformat,default=datetime.now(TPE).date())
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--skip-fetch",action="store_true")
    args = parser.parse_args()
    try:
        result = run_daily_pipeline(args.brief_date,args.dry_run,args.skip_fetch,root=args.root)
    except Exception as exc:
        parser.exit(1,f"DAILY PIPELINE ABORTED: {exc}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
