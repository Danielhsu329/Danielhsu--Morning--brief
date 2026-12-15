"""One durable record per publication attempt, with a backward-compatible journal."""
from dataclasses import asdict
import json

from daily_audit import read, write
from brief_qa import QAIssue


def record_attempt(root, now, errors, issues=()):
    day = now.date().isoformat()
    attempt = f"{day}_{now:%H%M%S%f}"
    folder = root / "data/audit"
    details = list(issues)
    typed = {str(i) for i in details}
    for message in errors:
        if message not in typed:
            hooks = message.startswith("AUDIT HOOK ERROR:")
            details.append(QAIssue("AUDIT_HOOK" if hooks else "LEGACY_GATE", "ERROR","brief",
                                   message, "audit_hooks" if hooks else "validate_brief"))
    row = dict(attempt_id=attempt, day=day, at=now.isoformat(), passed=not errors, errors=errors,
               issue_count=len(details), rule_ids=[i.rule_id for i in details],
               warning_count=sum(i.severity == "WARNING" for i in details),
               issues=[asdict(i) for i in details])
    write(folder/"qa"/(attempt+".json"),row,once=True)
    with (folder/"qa_audit_log.jsonl").open("a",encoding="utf-8",newline="\n") as f:
        f.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n")
    if errors:
        from daily_handoff import qa_failure
        qa_failure(root,now,len(errors))
    return row


def read_attempts(folder, cutoff):
    index = {}
    def include(row):
        if row["day"] > cutoff:
            return
        key = row.get("attempt_id") or (row["day"],row["at"])
        if key in index and index[key] != row:
            raise ValueError(f"conflicting QA receipt {key}")
        index[key] = row

    for path in sorted((folder/"qa").glob("*.json")):
        if path.name[:10] <= cutoff:
            include(read(path))
    log = folder/"qa_audit_log.jsonl"
    if log.exists():
        with log.open(encoding="utf-8-sig") as f:
            for line in f:
                if line.strip():
                    include(json.loads(line))
    return sorted(index.values(),key=lambda row:row["at"])
