"""State shared by the daily producer and Sunday finalizer. All writes are serialized."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
import json
import os
import re

from daily_audit import ROOT, TPE, read, write

SCHEMAS = ROOT/"schemas"


def week(day):
    y, w, _ = day.isocalendar()
    return f"{y:04d}-W{w:02d}"


def timestamp(now):
    if now.tzinfo is None:
        raise ValueError("a time zone is required")
    return now.astimezone(TPE).isoformat(timespec="seconds")


@lru_cache(maxsize=2)
def validator(name):
    from jsonschema import Draft202012Validator, FormatChecker
    checker = FormatChecker()

    @checker.checks("date-time",raises=ValueError)
    def zoned(value):
        if not isinstance(value,str):
            return True
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",value):
            return False
        return datetime.fromisoformat(value.replace("Z","+00:00")).tzinfo is not None

    schema = read(SCHEMAS/(name+".schema.json"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema,format_checker=checker)


def check(data,name):
    json.dumps(data,allow_nan=False)
    error = next(validator(name).iter_errors(data),None)
    if error:
        raise ValueError(f"{name} {error.json_path}: {error.message}")


def unique(rows, key):
    values = {r[key] for r in rows}
    if len(values)!=len(rows):
        raise ValueError("duplicate "+key)
    return values


def validate_anchor(a):
    check(a,"weekly_anchor")
    start, end = (date.fromisoformat(a[k]) for k in ("valid_from","valid_until"))
    if (start.weekday()!=0 or end!=start+timedelta(days=4) or week(start)!=a["week_id"]
            or not re.fullmatch("ANC-"+a["week_id"]+r"-v[1-9]\d*",a["anchor_id"])):
        raise ValueError("anchor must identify one ISO Monday through Friday and a positive version")
    policy = a["regime_policy"]
    if sum(Decimal(str(v)) for v in policy["target_weights_pct"].values())!=100:
        raise ValueError("weights must total exactly 100%")
    unique(a["hard_triggers"],"trigger_id")
    unique(a["active_pairs"],"pair_id")
    ids = unique(a["house_view_watch"],"house_view_id")
    events = set()
    for e in a["event_switches"]:
        day = date.fromisoformat(e["event_date"])
        key = (day,e["event_name"])
        if key in events or not start<=day<=end or not e["event_name"].strip():
            raise ValueError("duplicate or out-of-week event")
        events.add(key)
        if not set(e["linked_house_view_ids"]) <= ids or (e["enable_payoff_matrix"] and not e.get("metric_scope")):
            raise ValueError("unknown House View or missing event scope")
    positions = set()
    for p in a["active_pairs"]:
        x,y = p["long_ticker"],p["short_ticker"]
        if (x==y or (x,y) in positions or not all(re.fullmatch(r"[A-Z0-9.^=-]{1,24}",s) for s in (x,y))
                or any(s.endswith((".TW",".TWO"))!=p["pair_id"].startswith("PAIR-TW-") for s in (x,y))):
            raise ValueError("invalid, repeated or cross-market pair")
        positions.add((x,y))
        stop,entry,target,rr = (Decimal(str(p[k])) for k in ("stop_ratio","entry_ratio","target_ratio","planned_rr"))
        if not stop<entry<target or abs((target-entry)/(entry-stop)-rr)>Decimal(".03"):
            raise ValueError("invalid pair levels or R/R")
    return a


def empty_queue(a,now):
    # v0 labels diagnostic records only, never a valid or fabricated trading policy.
    w = a["week_id"] if a else week(now.astimezone(TPE).date())
    return dict(schema_version="2.0.0",week_id=w,anchor_id=a["anchor_id"] if a else f"ANC-{w}-v0",
                last_updated=timestamp(now),exceptions=[])


def validate_queue(q,a):
    check(q,"daily_exceptions")
    if a:
        if (q["anchor_id"],q["week_id"])!=(a["anchor_id"],a["week_id"]):
            raise ValueError("queue belongs to another anchor")
    elif q["anchor_id"]!=f'ANC-{q["week_id"]}-v0':
        raise ValueError("missing anchor for existing queue")
    unique(q["exceptions"],"idempotency_key")
    pairs = {p["pair_id"]:p for p in a["active_pairs"]} if a else {}
    triggers = {r["trigger_id"] for r in a["hard_triggers"]} if a else set()
    views = {v["house_view_id"] for v in a["house_view_watch"]} if a else set()
    for item in q["exceptions"]:
        day = date.fromisoformat(item["date"])
        category = item["category"]
        entity = item["idempotency_key"].removeprefix(f"{day}__{category}__")
        if not re.fullmatch(r"[A-Z0-9_.-]+",entity) or "__" in entity:
            raise ValueError("exception key must bind day, category and entity")
        if (datetime.fromisoformat(item["created_at"].replace("Z","+00:00")).astimezone(TPE).date()!=day
                or item["status"]=="CONSUMED" and not item.get("consumed_in_weekly_id")
                or item["status"]!="CONSUMED" and item.get("consumed_in_weekly_id") is not None):
            raise ValueError("invalid exception timestamp or consumption status")
        if not a and category!="QA_GATE_FAILURE":
            raise ValueError("only diagnostics are valid without a weekly policy")
        if not set(item.get("linked_house_view_ids",[]))<=views:
            raise ValueError("unknown House View")
        trigger = item.get("linked_trigger_id")
        if (trigger and trigger not in triggers) or (category=="HARD_TRIGGER_BREACH" and not trigger):
            raise ValueError("unknown trigger")
        closure = item.get("pair_closure")
        if (category=="PAIR_CLOSED") != bool(closure):
            raise ValueError("pair closure fields do not match category")
        if closure:
            p = pairs.get(closure["pair_id"])
            if not p or entity!=p["pair_id"]:
                raise ValueError("unknown or misidentified pair")
            x = closure["exit_ratio"]
            r = (x-p["entry_ratio"])/(p["entry_ratio"]-p["stop_ratio"])
            if (abs(closure["realized_r"]-r)>.00500001 or item["metric_snapshot"]["observed_value"]!=x
                    or closure["close_reason"]=="HIT_SL" and x>p["stop_ratio"]
                    or closure["close_reason"]=="HIT_TP" and x<p["target_ratio"]):
                raise ValueError("closure inconsistent with locked levels or R")
    return q


@contextmanager
def transaction(root):
    folder = root/"state"
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/".handoff.lock").open("a+b") as f:
        if os.name=="nt":
            import msvcrt
            if not f.tell():
                f.write(b"0")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX)
        try:
            yield folder
        finally:
            if os.name=="nt":
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(f,fcntl.LOCK_UN)


def current(folder,now):
    if (folder/".rollover.json").exists():
        raise ValueError("weekly rollover interrupted, retry the weekly finalizer")
    anchor,queue = folder/"weekly_anchor.json",folder/"daily_exceptions.json"
    a = validate_anchor(read(anchor)) if anchor.exists() else None
    if a and not queue.exists():
        raise ValueError("missing exception queue for active anchor")
    q = read(queue) if queue.exists() else empty_queue(a,now)
    return a,validate_queue(q,a)


def snapshot(root=ROOT,now=None):
    with transaction(root) as folder:
        a,q = current(folder,now or datetime.now(TPE))
        return dict(anchor=a,queue=q)


def load_active_anchor(today=None,root=ROOT):
    ref = today or datetime.now(TPE).date()
    a = snapshot(root,datetime.combine(ref,datetime.min.time(),TPE))["anchor"]
    return a,not a or not a["valid_from"]<=ref.isoformat()<=a["valid_until"]


def _credit_key(row,index):
    """Preserve the original owner of the unqualified HYG_LQD key, including terminal rows."""
    key = row["idempotency_key"]
    base = f'{row["date"]}__VOL_CREDIT_SPIKE__HYG_LQD'
    if row["category"]!="VOL_CREDIT_SPIKE" or key not in (base,base+"_20D",base+"_60D"):
        return key
    metric = row["metric_snapshot"]["metric_name"]
    window = {"HYG_LQD_20D_ZSCORE":"20D","HYG_LQD":"60D"}.get(metric)
    if not window:
        raise ValueError("unknown HYG_LQD credit metric")
    qualified = base+"_"+window
    if key not in (base,qualified):
        raise ValueError("credit key and measurement window disagree")
    # W51 used the bare key for 20D. Older daily producers used it for 60D.
    if base in index and index[base]["metric_snapshot"]["metric_name"]==metric:
        if qualified in index:
            raise ValueError("duplicate credit window in existing queue")
        return base
    if qualified in index and index[qualified]["metric_snapshot"]["metric_name"]!=metric:
        raise ValueError("credit key belongs to another metric")
    if base in index or qualified in index or window=="60D":
        return qualified
    return key


def upsert(folder,a,q,items,now):
    index = {r["idempotency_key"]:r for r in q["exceptions"]}
    for row in items:
        if row["status"]!="OPEN" or row["date"]!=now.astimezone(TPE).date().isoformat():
            raise ValueError("daily producer may only upsert today's OPEN items")
        key = _credit_key(row,index)
        if key in index and index[key]["status"]!="OPEN":
            raise ValueError("cannot reopen a consumed or dismissed exception")
        index[key] = dict(row,idempotency_key=key)
    updated = dict(q,exceptions=list(index.values()),last_updated=timestamp(now))
    validate_queue(updated,a)
    write(folder/"daily_exceptions.json",updated)
    return updated


def upsert_daily_exception(item,root=ROOT,now=None):
    now = now or datetime.now(TPE)
    with transaction(root) as folder:
        a,q = current(folder,now)
        return upsert(folder,a,q,[item],now)


def finish(root,folder,job):
    """Resume at any file boundary. A pending journal fences out all daily readers and writers."""
    a,q = job["old"],job["consumed"]
    new = validate_anchor(job["next"])
    validate_queue(job["empty"],new)
    if q:
        validate_queue(q,a)
        write(folder/"daily_exceptions.json",q)
        dest = root/"archive/handoff"/q["week_id"]
        if not a:
            dest = dest/"uninitialized"
        for name,doc in (("weekly_anchor",a),("daily_exceptions",q)):
            if doc is None:
                continue
            path = dest/(name+".json")
            if path.exists() and read(path)!=doc:
                raise ValueError("conflicting handoff archive")
            write(path,doc)
    write(folder/"weekly_anchor.json",new)
    write(folder/"daily_exceptions.json",job["empty"])
    (folder/".rollover.json").unlink()


def save_weekly_anchor(anchor,weekly_id=None,*,root=ROOT,now=None,expected=None):
    """Weekly writer. Only a Sunday can replace the policy for the following Monday."""
    now = (now or datetime.now(TPE)).astimezone(TPE)
    new = validate_anchor(deepcopy(anchor))
    weekly_id = weekly_id or new["anchor_id"]
    if not isinstance(weekly_id,str) or not weekly_id.strip():
        raise ValueError("weekly ID required")
    with transaction(root) as folder:
        marker = folder/".rollover.json"
        if marker.exists():
            job = read(marker)
            if job["next"]!=new or job["weekly_id"]!=weekly_id:
                raise ValueError("resume the same weekly rollover before starting another")
            finish(root,folder,job)
            return new
        a,q = current(folder,now)
        if a==new:
            return new
        if (now.weekday()!=6 or new["valid_from"]!=(now.date()+timedelta(days=1)).isoformat()
                or a and a["valid_from"]>=new["valid_from"]):
            raise ValueError("weekly write restricted to Sunday for a new week")
        if expected is not None and (a!=expected["anchor"] or q["exceptions"]!=expected["queue"]["exceptions"]
                                     or q["anchor_id"]!=expected["queue"]["anchor_id"]):
            raise ValueError("handoff changed since weekly review, refresh the agenda")
        for item in q["exceptions"]:
            if item["status"]=="OPEN":
                item.update(status="CONSUMED",consumed_in_weekly_id=weekly_id)
        q["last_updated"] = timestamp(now)
        job = dict(old=a,consumed=validate_queue(q,a) if a or q["exceptions"] else None,
                   next=new,empty=validate_queue(empty_queue(new,now),new),weekly_id=weekly_id)
        write(marker,job)
        finish(root,folder,job)
    return new
