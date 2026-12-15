"""Preview or commit a validated Sunday handoff without publishing externally."""
import argparse
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from daily_audit import ROOT, TPE, read
from handoff_io import archive_files, save_weekly_anchor, validate_anchor


def planned_rr(pair):
    stop, entry, target = (Decimal(str(pair[k])) for k in ("stop_ratio","entry_ratio","target_ratio"))
    if not 0 < stop < entry < target:
        raise ValueError(f"invalid pair levels: {pair['pair_id']}")
    return ((target-entry)/(entry-stop)).quantize(Decimal("0.01"))


def validate_new_anchor_strict(anchor):
    validate_anchor(anchor)
    for p in anchor["active_pairs"]:
        if Decimal(str(p["planned_rr"]))!=planned_rr(p):
            raise ValueError(f"planned_rr differs from two-decimal ratio for {p['pair_id']}")
    return anchor


def run_rollover(new_anchor_file, weekly_report_id=None, dry_run=False, force=False, *,
                 root=ROOT, now=None, expected=None, publication=None, candidate=None):
    new = validate_new_anchor_strict(read(new_anchor_file))
    if candidate is not None and new!=candidate:
        raise ValueError("staged anchor changed")
    sunday = date.fromisoformat(new["valid_from"])-timedelta(days=1)
    if weekly_report_id is None:
        weekly_report_id = sunday.strftime("WEEKLY-%Y%m%d")
    clock = (now or datetime.now(TPE)).astimezone(TPE)
    if dry_run:
        clock = datetime.combine(sunday,clock.time(),TPE)
    elif clock.date()!=sunday:
        raise ValueError("commit requires the actual Sunday in Asia/Taipei")
    job = save_weekly_anchor(new,weekly_report_id,root=root,now=clock,expected=expected,
                             dry_run=dry_run,force=force,publication=publication,strict=True)
    if not dry_run:
        return dict(status="COMMITTED",weekly_report_id=weekly_report_id,anchor_id=new["anchor_id"])
    files = archive_files(root,job)
    return dict(status="DRY_RUN_PASSED",weekly_report_id=weekly_report_id,anchor_id=new["anchor_id"],
                valid_from=new["valid_from"],valid_until=new["valid_until"],
                pairs=[p["pair_id"] for p in new["active_pairs"]],next_queue_size=0,
                archive=str(next(iter(files)).parent) if files else None,manifest=job.get("manifest"))


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--new-anchor",type=Path,required=True)
    parser.add_argument("--weekly-id")
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--force",action="store_true",help="version a conflicting archive, never overwrite it")
    args = parser.parse_args()
    try:
        result = run_rollover(args.new_anchor,args.weekly_id,args.dry_run,args.force,root=args.root)
    except Exception as exc:
        parser.exit(1,f"ROLLOVER ABORTED: {exc}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
