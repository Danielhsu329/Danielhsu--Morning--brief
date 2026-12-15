"""Daily JSON handoff. Supply a new plan with the current v2 edition."""
import argparse
from datetime import date, datetime, timedelta
from pathlib import Path

from daily_audit import ROOT, TPE, bind_forward, brief_path, digest, read, write
from validate_brief import audit_attempt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    parser.add_argument("--runs",type=Path,default=ROOT/"post_mortem_runs")
    args = parser.parse_args()
    day = date.fromisoformat(read(ROOT/"data/manifest.json")["latest"])
    if day != datetime.now(TPE).date() or day.weekday() > 4:
        raise ValueError("expected today's weekday edition")
    path = ROOT/"data"/f"{day}.json"
    anchor = args.runs/(day-timedelta(days=day.weekday()+3)).isoformat()/"weekly_anchor.json"
    record = brief_path(ROOT, day.isoformat())
    try:
        data = bind_forward(read(path), read(args.plan), read(anchor) if anchor.exists() else None)
        if record.exists() and digest(data) != read(record)["brief_sha256"]:
            raise ValueError("daily plan already sealed")
    except (ValueError, KeyError, TypeError, OSError, IndexError) as exc:
        now = datetime.now(TPE)
        write(ROOT/"data/audit/qa"/f"{day}_{now:%H%M%S%f}.json",
              dict(day=str(day), at=now.isoformat(), passed=False, errors=[str(exc)]), once=True)
        raise
    write(path, data)
    write(ROOT/"data/latest.json",data)
    errors = audit_attempt()
    if errors:
        raise ValueError(errors)
    print(f"Sealed {record}")


if __name__ == "__main__":
    main()
