"""State shared by the daily producer and Sunday finalizer. All writes are serialized."""
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
import json
import os
import re

from daily_audit import ROOT, TPE, digest, read, write

SCHEMAS = ROOT/"schemas"


def build_idempotency_key(event_date: str, category: str, metric_or_entity: str) -> str:
    """Bind the source session, exception category and full metric or entity."""
    if date.fromisoformat(event_date).isoformat()!=event_date:
        raise ValueError("expected YYYY-MM-DD")
    cat = re.sub(r"[^A-Z]+", "_", category.strip().upper())
    name = re.sub(r"[^A-Z0-9.-]+", "_", metric_or_entity.strip().upper())
    if any(not re.search("[A-Z0-9]",s) for s in (cat,name)):
        raise ValueError("invalid exception category or entity")
    return f"{event_date}__{cat}__{name}"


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
        created = datetime.fromisoformat(item["created_at"].replace("Z","+00:00")).astimezone(TPE).date()
        if (day>created or (category!="VOL_CREDIT_SPIKE" and day!=created)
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
def file_lock(path, *, wait=True):
    """Use a kernel lock so a crashed process cannot strand a busy flag."""
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("a+b") as f:
        if os.name=="nt":
            import msvcrt
            if not f.tell():
                f.write(b"0")
                f.flush()
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        try:
            yield path.parent
        finally:
            if os.name=="nt":
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(f,fcntl.LOCK_UN)


def transaction(root):
    return file_lock(root/"state/.handoff.lock")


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


def _legacy_alerts(index,row):
    """Only known historical aliases are eligible for a same-window upgrade."""
    metric = row["metric_snapshot"]["metric_name"]
    prefix = row["date"]+"__VOL_CREDIT_SPIKE__"
    aliases = {
        "HYG_LQD_20D_ZSCORE": (("HYG_LQD","HYG_LQD_20D"), {"HYG_LQD_20D_ZSCORE"}),
        "HYG_LQD_60D_ZSCORE": (("HYG_LQD","HYG_LQD_60D"), {"HYG_LQD","HYG_LQD_60D_ZSCORE"}),
    }
    names,metrics = aliases.get(metric,((),set()))
    return [prefix+n for n in names if prefix+n in index
            and index[prefix+n]["metric_snapshot"]["metric_name"] in metrics]


def merge_queue(a,q,items,now):
    """Validate a complete batch in memory before replacing any file."""
    index = {r["idempotency_key"]:r for r in q["exceptions"]}
    today = now.astimezone(TPE).date().isoformat()
    for row in items:
        key = row["idempotency_key"]
        metric = row["metric_snapshot"]["metric_name"]
        if key in index:
            existing = index[key]["metric_snapshot"]["metric_name"]
            if existing!=metric:
                raise ValueError(f"冪等鍵碰撞阻斷！{key} 已由 {existing} 使用，拒絕以 {metric} 覆蓋")
            if index[key]["status"]!="OPEN":
                raise ValueError("cannot reopen a consumed or dismissed exception")
        market = row["category"]=="VOL_CREDIT_SPIKE"
        created = datetime.fromisoformat(row["created_at"].replace("Z","+00:00"))
        if (row["status"]!="OPEN" or not created.tzinfo or created.astimezone(TPE).date().isoformat()!=today
                or row["date"]>today or not market and row["date"]!=today):
            raise ValueError("daily producer requires a current OPEN observation")
        if market:
            if key!=build_idempotency_key(row["date"],row["category"],metric):
                raise ValueError("冪等鍵碰撞阻斷！VOL_CREDIT_SPIKE 必須以完整 metric_name 建鍵")
            aliases = _legacy_alerts(index,row)
            if aliases:
                if len(aliases)>1 or key in index:
                    raise ValueError("duplicate legacy credit window, review the queue")
                prior = index.pop(aliases[0])
                if prior["status"]!="OPEN":
                    raise ValueError("cannot reopen a consumed or dismissed exception")
            if metric in ("HYG_LQD_20D_ZSCORE","HYG_LQD_60D_ZSCORE"):
                structural = metric=="HYG_LQD_60D_ZSCORE"
                if (row["severity"]!=("CRITICAL" if structural else "HIGH")
                        or row["requires_regime_review"] is not structural):
                    raise ValueError("credit window and escalation disagree")
        index[key] = row
    return validate_queue(dict(q,exceptions=list(index.values()),last_updated=timestamp(now)),a)


def upsert(folder,a,q,items,now):
    updated = merge_queue(a,q,items,now)
    write(folder/"daily_exceptions.json",updated)
    return updated


def upsert_daily_exception(item,root=ROOT,now=None):
    now = now or datetime.now(TPE)
    with transaction(root) as folder:
        a,q = current(folder,now)
        return upsert(folder,a,q,[item],now)


def archive_files(root,job):
    q,a = job["consumed"],job["old"]
    if not q:
        return {}
    dest = root/"archive/handoff"/q["week_id"]
    if not a:
        dest = dest/"uninitialized"
    elif job.get("versioned"):
        dest = dest/(a["anchor_id"]+"--"+job["next"]["anchor_id"])
    docs = {"weekly_anchor":a,"daily_exceptions":q,"rollover_manifest":job.get("manifest")}
    return {dest/(name+".json"):doc for name,doc in docs.items() if doc is not None}


def publication_files(root,job):
    if not job.get("publication"):
        return {}
    pub = job["publication"]
    sunday = date.fromisoformat(job["next"]["valid_from"])-timedelta(days=1)
    dest = root/"archive/weekly"
    if digest(pub["html"])!=job["manifest"]["html_sha256"]:
        raise ValueError("weekly publication digest mismatch")
    return {dest/sunday.strftime("%Y%m%d.html"):pub["html"], dest/"latest.html":pub["html"]}


def plan_week(root,folder,new,weekly_id,now,expected,force,publication,*,strict):
    a,q = current(folder,now)
    if a==new and not strict:
        return None
    if (now.weekday()!=6 or new["valid_from"]!=(now.date()+timedelta(days=1)).isoformat()
            or a and a["valid_until"]>=new["valid_from"]):
        raise ValueError("weekly write restricted to Sunday for a new week")
    if expected is not None:
        frozen = expected["queue"]
        if a is None and not (folder/"daily_exceptions.json").exists():
            # The empty bootstrap queue is virtual. Its timestamp is the time of the read.
            frozen = dict(frozen,last_updated=q["last_updated"])
        if a!=expected["anchor"] or q!=frozen:
            raise ValueError("handoff changed since weekly review, refresh the agenda")
    if publication and not a:
        raise ValueError("weekly report requires an existing anchor")
    keys = []
    for item in q["exceptions"]:
        if item["status"]=="OPEN":
            keys.append(item["idempotency_key"])
            item.update(status="CONSUMED",consumed_in_weekly_id=weekly_id)
    q["last_updated"] = timestamp(now)
    job = dict(old=a,consumed=validate_queue(q,a) if a or q["exceptions"] else None,
               next=new,empty=validate_queue(empty_queue(new,now),new),weekly_id=weekly_id)
    if job["consumed"]:
        total = len(q["exceptions"])
        manifest = dict(rolled_over_at=timestamp(now),weekly_report_id=weekly_id,
                        archived_week_id=q["week_id"],archived_anchor_id=q["anchor_id"],
                        promoted_week_id=new["week_id"],promoted_anchor_id=new["anchor_id"],
                        total_exceptions=total,newly_consumed_count=len(keys),
                        previously_settled_count=total-len(keys),consumed_idempotency_keys=keys,
                        anchor_sha256=digest(a),exceptions_sha256=digest(q),next_sha256=digest(new))
        job["manifest"] = manifest
        if publication:
            job["publication"] = publication
            manifest.update(html_sha256=digest(publication["html"]),scores_sha256=publication["scores_sha256"])
            dated = next(iter(publication_files(root,job)))
            if dated.exists():
                raise FileExistsError(f"weekly edition already exists: {dated}")
        dest = next(iter(archive_files(root,job))).parent
        if dest.exists() and any(dest.iterdir()):
            if not force or not a:
                raise FileExistsError(f"existing handoff archive: {dest}")
            job["versioned"] = True
            version = next(iter(archive_files(root,job))).parent
            if version.exists():
                raise FileExistsError(f"existing handoff version: {version}")
    return job


def finish(root,folder,job):
    """Replay the exact journal after interruption. Never write consumed rows into live state."""
    a,q = job["old"],job["consumed"]
    if a:
        validate_anchor(a)
    new = validate_anchor(job["next"])
    validate_queue(job["empty"],new)
    if q:
        validate_queue(q,a)
    manifest = job.get("manifest")
    if manifest and (manifest["anchor_sha256"]!=digest(a) or manifest["exceptions_sha256"]!=digest(q)
                     or manifest["next_sha256"]!=digest(new)):
        raise ValueError("rollover journal digest mismatch")
    archive = archive_files(root,job)
    pages = publication_files(root,job)
    for path,doc in archive.items():
        if path.exists() and read(path)!=doc:
            raise ValueError("conflicting handoff archive")
    if pages:
        dated = next(iter(pages))
        if dated.exists() and dated.read_bytes()!=pages[dated].encode("utf-8"):
            raise ValueError("conflicting weekly publication")
    marker = folder/".rollover.json"
    for path,doc in archive.items():
        if not path.exists():
            write(path,doc)
    for path,html in pages.items():
        write(path,html)
    write(folder/"weekly_anchor.json",new)
    write(folder/"daily_exceptions.json",job["empty"])
    marker.unlink()


def commit_week(root,folder,job,*,rollback):
    # Ordinary publication failures restore the original bytes. Process death leaves a
    # durable journal instead, so readers stop until the same publication is resumed.
    marker = folder/".rollover.json"
    backups = {}
    if rollback:
        paths = [*archive_files(root,job), *publication_files(root,job),
                 folder/"weekly_anchor.json", folder/"daily_exceptions.json"]
        backups = {path:path.read_bytes() if path.exists() else None for path in paths}
    write(marker,job)
    try:
        finish(root,folder,job)
    except Exception:
        if backups:
            for path,original in reversed(backups.items()):
                if original is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes()!=original:
                    write(path,original.decode("utf-8"))
            marker.unlink()
        raise


def save_weekly_anchor(anchor,weekly_id=None,*,root=ROOT,now=None,expected=None,
                       dry_run=False,force=False,publication=None,strict=False):
    """Single writer for standalone rollover, Sunday finalization and the weekly pipeline."""
    now = (now or datetime.now(TPE)).astimezone(TPE)
    new = validate_anchor(deepcopy(anchor))
    if weekly_id is None:
        weekly_id = new["anchor_id"]
    if not isinstance(weekly_id,str) or not weekly_id.strip():
        raise ValueError("weekly ID required")
    # Read-only preview creates no state or lock file. Commit always repeats all checks under lock.
    with (nullcontext(root/"state") if dry_run else transaction(root)) as folder:
        marker = folder/".rollover.json"
        if marker.exists():
            job = read(marker)
            if dry_run or job["next"]!=new or job["weekly_id"]!=weekly_id or job.get("publication")!=publication:
                raise ValueError("resume the same weekly rollover before starting another")
            finish(root,folder,job)
            return new
        job = plan_week(root,folder,new,weekly_id,now,expected,force,publication,strict=strict)
        if dry_run:
            return job
        if job:
            commit_week(root,folder,job,rollback=strict or bool(publication))
    return new
