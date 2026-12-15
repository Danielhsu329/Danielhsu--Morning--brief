"""Daily JSON handoff. Supply a new plan with the current v2 edition."""
import argparse
from datetime import date, datetime, timedelta
from pathlib import Path

from daily_audit import ROOT, TPE, bind_forward, brief_path, digest, read
from validate_brief import audit_attempt
from qa_inputs import capture
from qa_audit import record_attempt
from brief_qa import QAIssue, run_v2_qa_gate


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
    data = None
    stage = "audit_hooks"
    try:
        data = read(path)
        if not record.exists() and "qa_inputs" not in data:
            stage = "quant_latest"
            capture(data,read(ROOT/"data/quant_latest.json"))
        stage = "audit_hooks"
        data = bind_forward(data, read(args.plan), read(anchor) if anchor.exists() else None)
        if record.exists() and digest(data) != read(record)["brief_sha256"]:
            raise ValueError("daily plan already sealed")
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError, ArithmeticError) as exc:
        now = datetime.now(TPE)
        issues = []
        if stage == "quant_latest":
            issues.append(QAIssue("QA_EVIDENCE","ERROR","qa_inputs",str(exc),stage))
        elif isinstance(data,dict) and "audit_hooks" in data:
            _, issues = run_v2_qa_gate(data)
        errors = [str(i) for i in issues if i.severity == "ERROR"]
        record_attempt(ROOT,now,errors or [f"AUDIT HOOK ERROR: {exc}"],issues)
        raise
    errors = audit_attempt(candidate=data)
    if errors:
        raise ValueError(errors)
    print(f"Sealed {record}")


if __name__ == "__main__":
    main()
