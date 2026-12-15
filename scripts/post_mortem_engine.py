"""Offline replay or independent Saturday close. No publication or brokerage access."""
import argparse
from datetime import date, datetime, timedelta
from pathlib import Path

from daily_audit import ROOT, TPE, checked_lock, digest, read, write
from pm_sources import collect
from pm_render import embed, render
from pm_week import settle
from qa_audit import read_attempts
from handoff_io import snapshot
from weekly_handoff import add_agenda


def checksum(doc):
    return digest({k:v for k,v in doc.items() if k != "sha256"})


def verified(path):
    doc = read(path)
    if doc["sha256"] != checksum(doc):
        raise ValueError(f"invalid digest: {path}")
    return doc


def receipts(root, friday):
    folder = root / "data/audit"
    locks = [checked_lock(p) for p in sorted(folder.glob("brief_????????.json"))
             if p.stem[6:] <= friday.strftime("%Y%m%d")]
    if not locks:
        raise ValueError("no sealed briefs available")
    qa = read_attempts(folder, friday.isoformat())
    return locks, qa


def packet(root, out, friday, baseline, observations):
    state = snapshot(root)
    locks, qa = receipts(root, friday)
    snap = collect(locks, friday)
    if observations:
        extra = read(observations)
        if set(extra) - {"prints","executions","z_observations"}:
            raise ValueError("unrecognized independent data")
        snap.update(extra)
    # Read all indicator values from hash-checked subsequent briefs, even after lights turn off.
    for lock in locks:
        if lock["audit_hooks"]["mode"] == "FORWARD":
            tv = read(root / "data" / (lock["date"] + ".json"))["tactical_v2"]
            snap.setdefault("z_observations", []).append(dict(at=lock["sealed_at"],source=lock["sha256"],
                values={x["metric"]:x["zscore"] for x in tv["block1_anomalies_and_zscores"]["alerts"]
                        if x.get("zscore") is not None}))
    previous = []
    for i in (3, 2, 1):
        d = (friday - timedelta(days=i*7)).isoformat()
        prior = out / d / "scores.json"
        if prior.exists():
            report = verified(prior)
            if report["through"] != d:
                raise ValueError("misdated prior report")
            previous.append({k:report[k] for k in ("through","variants","last_trades","cumulative_return_pct")})
    obj = dict(locks=locks, qa=qa, snap=snap, previous=previous, baseline=baseline,handoff=state)
    obj["sha256"] = checksum(obj)
    return obj


def run(data, dest, base_html=None, lines=None):
    if data["sha256"] != checksum(data):
        raise ValueError("input digest changed")
    for lock in data["locks"]:
        if checksum(lock) != lock["sha256"]:
            raise ValueError("invalid forecast receipt")
    report = settle(**{k:data[k] for k in ("locks","qa","snap","previous","baseline")})
    if "handoff" in data:
        add_agenda(report,data["handoff"])
    report["inputs_sha256"] = data["sha256"]
    report["sha256"] = checksum(report)
    html = embed(render(report,lines),base_html)
    write(dest/"inputs.json",data,once=True)
    write(dest/"scores.json",report,once=True)
    write(dest/"mistakes.json",report["mistakes"],once=True)
    write(dest/"weekly_feedback.json",report["anchor"],once=True)
    write(dest/"weekly.html",html)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--friday", type=date.fromisoformat)
    parser.add_argument("--out",type=Path,default=ROOT/"post_mortem_runs")
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--replay",type=Path,help="frozen inputs.json, no network")
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--baseline", type=Path, help="fresh, unadjusted next-week anchor")
    parser.add_argument("--weekly-html",type=Path)
    parser.add_argument("--summary",type=Path,help="two lines generated solely from mistakes.json")
    args = parser.parse_args()
    today = datetime.now(TPE).date()
    friday = args.friday or (today - timedelta(days=(today.weekday()-4)%7))
    if args.replay:
        if args.baseline or args.observations or args.friday:
            parser.error("replay inputs cannot be substituted")
        data = verified(args.replay)
        friday = date.fromisoformat(data["snap"]["through"])
    else:
        if friday.weekday() != 4 or (today-friday).days not in (1,2,3,4,5,6):
            parser.error("fetch only the last completed Friday; use frozen inputs for history")
        saved = args.out/friday.isoformat()/"inputs.json"
        if saved.exists():
            if args.baseline or args.observations:
                parser.error("use a new output folder to record corrected observations")
            data = verified(saved)
        else:
            base = read(args.baseline) if args.baseline else {}
            if "effective_week" in base and base["effective_week"] != (friday+timedelta(days=3)).isoformat():
                parser.error("baseline is not for next week")
            data = packet(args.root,args.out,friday,base,args.observations)
    target = args.out / friday.isoformat()
    sat = friday + timedelta(days=1)
    template = args.weekly_html or args.root / "archive/weekly" / sat.strftime("%Y%m%d.html")
    if args.weekly_html and not template.is_file():
        parser.error("missing weekly edition")
    base_html = template.read_text(encoding="utf-8") if template.is_file() else None
    lines = args.summary.read_text(encoding="utf-8").splitlines() if args.summary else None
    report = run(data,target,base_html,lines)
    print(f"{target} · SHA256 {report['sha256']}")
    print("Pending",len(report["pending"]),"Feed errors",len(report["source_errors"]))
    if report["source_errors"] or any(x["status"] == "DATA_GAP" for x in report["pending"]):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
