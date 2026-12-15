"""Sunday's offline pipeline. Replay Saturday's sealed evidence, then publish locally."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from time import perf_counter
from uuid import uuid4

import handoff_io as io
import post_mortem_engine as engine
import weekly_handoff as weekly
from daily_audit import ROOT, TPE, digest, read, write
from pm_render import render
from rollover_week import planned_rr, run_rollover, validate_new_anchor_strict


def preflight(root, sunday, now):
    if sunday.weekday()!=6:
        raise ValueError("week-date must be a Sunday")
    anchor, queue = io.current(root/"state",now)
    friday = sunday-timedelta(days=2)
    if not anchor or anchor["valid_until"]!=friday.isoformat():
        raise ValueError("missing or stale anchor for the closing week")
    locks,qa = engine.receipts(root,friday)
    current = [r for r in locks if r["date"]>=anchor["valid_from"]]
    if not current:
        raise ValueError("no sealed briefs for the closing week")
    for row in current:
        hooks = row["audit_hooks"]
        if hooks["mode"]=="FORWARD" and hooks.get("weekly_anchor")!=anchor:
            raise ValueError("sealed brief belongs to another weekly policy")
    return dict(anchor=anchor,queue=queue), locks, qa, len(current)


def replay(source, stage, state, locks, qa):
    packet = engine.verified(source/"inputs.json")
    if packet["snap"]["through"]!=state["anchor"]["valid_until"] or packet.get("handoff")!=state:
        raise ValueError("Saturday freeze is out of date, refresh the weekly review")
    if packet["locks"]!=locks or packet["qa"]!=qa:
        raise ValueError("sealed briefs or QA receipts differ from the frozen inputs")
    scores = engine.run(packet,stage/"replay")
    if scores!=engine.verified(source/"scores.json"):
        raise ValueError("Saturday scores differ from deterministic replay")
    if scores["source_errors"] or any(x["status"]=="DATA_GAP" for x in scores["pending"]):
        raise ValueError("incomplete independent market data")
    write(stage/"post_mortem.json",scores,once=True)
    return scores


def build_candidate(root, sunday, scores, *, carry_forward=False):
    monday = sunday+timedelta(days=1)
    week = io.week(monday)
    inputs = root/"inputs"
    draft = inputs/f"weekly_strategy_draft_{week}.json"
    if not draft.exists():
        draft = inputs/"weekly_strategy_draft.json"
    if draft.exists():
        new = read(draft)
    elif carry_forward:
        new = deepcopy(scores["handoff"]["anchor"])
        new.update(week_id=week,anchor_id=f"ANC-{week}-v1",valid_from=monday.isoformat(),
                   valid_until=(monday+timedelta(days=4)).isoformat(),event_switches=[])
        new["generated_at"] = io.timestamp(datetime.combine(sunday,datetime.min.time(),TPE))
        new["post_mortem_overrides"].update(exposure_cap_adj_pct=0,notes=["沿用前週基準，未指定新事件。"])
    else:
        raise FileNotFoundError(f"no strategy draft for {week}, use --carry-forward only if approved")
    for pair in new["active_pairs"]:
        pair["planned_rr"] = float(planned_rr(pair))
    pool = inputs/f"pair_candidates_{week}.json"
    candidate = weekly.compose(new,scores,read(pool) if pool.exists() else [])
    for pair in candidate["active_pairs"]:
        pair["planned_rr"] = float(planned_rr(pair))
    # A noisy single series stays on the review list. Only adjust globally on pooled observations.
    z = scores["discipline"]["z"].values()
    false, n = sum(r["false"] for r in z), sum(r["n"] for r in z)
    overrides = candidate["post_mortem_overrides"]
    if n and false/n>.6 and overrides["zscore_alert_threshold"]<2:
        overrides["zscore_alert_threshold"] = 2.0
        overrides["notes"].append(f"整體 Z 值誤報 {false}/{n}，亮燈門檻調至 2σ。")
    return validate_new_anchor_strict(candidate)


class Sections(HTMLParser):
    """Check for visible content instead of counting comments, CSS or empty markup."""
    def __init__(self):
        super().__init__()
        self.visible = {}
        self.stack = []
        self.skip = 0

    def handle_starttag(self,tag,attrs):
        if tag in ("style","script"):
            self.skip += 1
        if tag=="section":
            key = dict(attrs).get("id")
            if key and key in self.visible:
                raise ValueError("duplicate weekly section")
            self.stack.append(key)
            self.visible[key] = False

    def handle_endtag(self,tag):
        if tag in ("style","script"):
            self.skip -= 1
        if tag=="section":
            self.stack.pop()

    def handle_data(self,data):
        if not self.skip and data.strip():
            if re.search(r"\b(?:None|NaN|Infinity|undefined)\b",data):
                raise ValueError("unresolved weekly value")
            for key in self.stack:
                self.visible[key] = True


def check_html(html):
    if (len(html.encode("utf-8"))<200 or any(t in html for t in ("{{","}}","{%","%}","{#","#}"))
            or not html.rstrip().lower().endswith("</html>")):
        raise ValueError("incomplete HTML or unresolved template")
    parser = Sections()
    parser.feed(html)
    parser.close()
    if parser.stack or parser.skip or not all(parser.visible.get(k) for k in
            ("sec-post-mortem","sec-fundamentals","sec-next-anchor")):
        raise ValueError("missing, unclosed or empty weekly section")


def render_weekly_report_html(sunday, scores, candidate):
    from jinja2 import Environment, FileSystemLoader, StrictUndefined
    env = Environment(loader=FileSystemLoader(ROOT/"templates"),autoescape=True,undefined=StrictUndefined)
    cap = candidate["regime_policy"]["max_equity_exposure_pct"]
    adj = candidate["post_mortem_overrides"]["exposure_cap_adj_pct"]
    html = env.get_template("weekly_report.html.j2").render(
        weekly_report_id=sunday.strftime("WEEKLY-%Y%m%d"),run_date=sunday.isoformat(),
        old_anchor=scores["handoff"]["anchor"],next_anchor=candidate,
        post_mortem=scores,open_exceptions=scores["agenda"]["items"],
        effective_cap=max(0,min(100,round(cap*(1+adj/100),6))),post_mortem_html=render(scores))
    check_html(html)
    return html


@contextmanager
def timed(receipt,name):
    receipt["failed_stage"] = name
    start = perf_counter()
    try:
        yield
    finally:
        receipt["stage_timings_sec"][name] = round(perf_counter()-start,4)
    receipt["failed_stage"] = None


def record(root,receipt):
    log = root/"logs/weekly_pipeline_history.jsonl"
    log.parent.mkdir(parents=True,exist_ok=True)
    with io.file_lock(log.with_suffix(".lock")):
        with log.open("a",encoding="utf-8",newline="\n") as f:
            f.write(json.dumps(receipt,ensure_ascii=False,allow_nan=False)+"\n")


def resume(root,sunday,receipt):
    with io.transaction(root) as folder:
        job = read(folder/".rollover.json")
        if (not job.get("publication") or job["weekly_id"]!=receipt["weekly_report_id"] or
                job["next"]["valid_from"]!=(sunday+timedelta(days=1)).isoformat()):
            raise ValueError("interrupted handoff does not match this publication")
        io.finish(root,folder,job)
        receipt.update(old_anchor_id=job["old"]["anchor_id"],next_anchor_id=job["next"]["anchor_id"],
                       published_html=str(next(iter(io.publication_files(root,job)))),
                       scores_sha256=job["manifest"]["scores_sha256"],status="RECOVERED")


def execute(root,sunday,stage,receipt,now,force,carry,source):
    preview = receipt["dry_run"]
    weekly_id = receipt["weekly_report_id"]
    if not preview and (root/"state/.rollover.json").exists():
        with timed(receipt,"6-recovery"):
            resume(root,sunday,receipt)
        return
    with timed(receipt,"1-preflight"):
        if not preview and sunday!=now.date():
            raise ValueError("only today's Sunday edition can be committed")
        state,locks,qa,count = preflight(root,sunday,now)
        old = state["anchor"]
        receipt.update(old_anchor_id=old["anchor_id"],brief_count=count)
    with timed(receipt,"2-post-mortem"):
        source = source or root/"post_mortem_runs"/old["valid_until"]
        scores = replay(source,stage,state,locks,qa)
        receipt.update(scores_sha256=scores["sha256"],inputs_sha256=scores["inputs_sha256"])
    with timed(receipt,"3-anchor"):
        candidate = build_candidate(root,sunday,scores,carry_forward=carry)
        anchor_path = stage/("weekly_anchor_"+candidate["week_id"]+".json")
        write(anchor_path,candidate,once=True)
        receipt["next_anchor_id"] = candidate["anchor_id"]
    with timed(receipt,"4-html"):
        html = render_weekly_report_html(sunday,scores,candidate)
        html_path = stage/sunday.strftime("weekly_%Y%m%d.html")
        write(html_path,html,once=True)
        receipt["html_sha256"] = digest(html)
    options = dict(root=root,now=now,force=force,expected=state,candidate=candidate,
                   publication=dict(html=html,scores_sha256=scores["sha256"]))
    with timed(receipt,"5-preview"):
        summary = run_rollover(anchor_path,weekly_id,dry_run=True,**options)
        write(stage/"rollover_preview.json",summary,once=True)
    if preview:
        receipt["status"] = "DRY_RUN_PASSED"
        return
    with timed(receipt,"6-commit"):
        if html_path.read_bytes()!=html.encode("utf-8") or engine.verified(stage/"post_mortem.json")!=scores:
            raise ValueError("staging changed after preview")
        if engine.receipts(root,sunday-timedelta(days=2))!=(locks,qa):
            raise ValueError("briefs or QA changed after preview")
        run_rollover(anchor_path,weekly_id,dry_run=False,**options)
        receipt.update(status="COMMITTED",published_html=str(root/"archive/weekly"/sunday.strftime("%Y%m%d.html")))


def run_pipeline(run_date,dry_run=False,force_rollover=False,*,root=ROOT,now=None,
                 carry_forward=False,frozen_dir=None):
    clock = (now or datetime.now(TPE)).astimezone(TPE)
    run_id = f"WPIPE-{run_date:%Y%m%d}-{clock:%H%M%S}-{uuid4().hex[:12]}"
    stage = root/"staging"/run_id
    receipt = dict(run_id=run_id,timestamp=io.timestamp(clock),weekly_report_id=run_date.strftime("WEEKLY-%Y%m%d"),
                   dry_run=dry_run,failed_stage="lock",stage_timings_sec={},status="FAILED",staging=str(stage))
    try:
        with io.file_lock(root/"staging/.weekly_pipeline.lock",wait=False):
            stage.mkdir()
            execute(root,run_date,stage,receipt,clock,force_rollover,carry_forward,frozen_dir)
    except BaseException as exc:
        receipt["error_message"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        record(root,receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--week-date",type=date.fromisoformat,default=datetime.now(TPE).date())
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--force-rollover",action="store_true",help="version a conflicting archive")
    parser.add_argument("--carry-forward",action="store_true",help="permit reuse of the previous policy without a draft")
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--frozen-dir",type=Path,help="Saturday directory with inputs.json and scores.json")
    args = parser.parse_args()
    try:
        result = run_pipeline(args.week_date,args.dry_run,args.force_rollover,root=args.root,
                              carry_forward=args.carry_forward,frozen_dir=args.frozen_dir)
    except Exception as exc:
        parser.exit(1,f"WEEKLY PIPELINE ABORTED: {exc}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
