"""Daily JSON handoff. Supply a new plan with the current v2 edition."""
import argparse
from datetime import date, datetime
from pathlib import Path

from daily_audit import ROOT, TPE, bind_forward, brief_path, digest, read
from validate_brief import audit_attempt
from qa_inputs import capture
from qa_audit import record_attempt
from brief_qa import QAIssue, run_v2_qa_gate
from daily_handoff import policy, project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan",type=Path)
    args = parser.parse_args()
    day = date.fromisoformat(read(ROOT/"data/manifest.json")["latest"])
    if day != datetime.now(TPE).date() or day.weekday() > 4:
        raise ValueError("expected today's weekday edition")
    path = ROOT/"data"/f"{day}.json"
    record = brief_path(ROOT, day.isoformat())
    data = None
    stage = "audit_hooks"
    try:
        if record.exists():
            errors = audit_attempt(freeze=False)
            if errors:
                raise ValueError(errors)
            data,plan = read(path),read(args.plan)
            anchor = data["audit_hooks"]["weekly_anchor"]
            if data.get("handoff"):
                project(data,plan,anchor or None,data["handoff"])
            if digest(bind_forward(data,plan,anchor))!=read(record)["brief_sha256"]:
                raise ValueError("plan differs from the sealed morning forecast")
            print(f"Already sealed {record}")
            return
        quant = read(ROOT/"data/quant_latest.json")
        anchor,view = policy(ROOT,datetime.now(TPE),quant,emit=True)
        data,plan = read(path),read(args.plan)
        if "qa_inputs" not in data:
            stage = "quant_latest"
            capture(data,quant)
        stage = "audit_hooks"
        project(data,plan,anchor,view)
        data = bind_forward(data,plan,anchor)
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
