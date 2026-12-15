"""Prepare numbers for a v2 draft before writing commentary. Never modifies its inputs."""
import argparse
from datetime import datetime
from copy import deepcopy
from pathlib import Path

from daily_audit import ROOT, TPE, read, write
from daily_handoff import policy, project
from qa_inputs import BLOCK2, BLOCK4, capture, prepare_chips
from brief_qa import Gate, option_row


def precompute(draft, quant, *, root=None, now=None):
    if "audit_hooks" in draft or "qa_summary" in draft:
        raise ValueError("expected unsigned draft")
    data = deepcopy(draft)
    if root is not None:
        anchor,view = policy(root,now or datetime.now(TPE),quant)
        if data["meta"]["date"]!=view["day"]:
            raise ValueError("expected today's draft")
        project(data,None,anchor,view)
    evidence = capture(data, quant)
    prepare_chips(data,evidence["tw_chips"],data.get("handoff",{}).get("z_threshold",1.5))
    tv = data["tactical_v2"]
    prices = evidence["spot_prices"]
    gate = Gate(auto_fix=True)
    for row in tv[BLOCK4]:
        gate.at(row["id"],"pairs")
        for side in ("long","short"):
            row[side+"_price"] = prices[row[side+"_leg"].split()[0]]
        gate.pair(row, prices, native=True)
        if "reward_risk_ratio" in row:
            row["reward_risk"] = f'{row["reward_risk_ratio"]:.2f}x'
    im = tv[BLOCK2].setdefault("implied_move",{})
    for sym, quote in evidence["options"].items():
        gate.at(sym,"options")
        for k, value in quote.items():
            im[sym+"_"+k] = value
        option = option_row(im,prices,sym)
        gate.straddle(option)
        if "straddle_price" in option:
            im[sym+"_straddle_usd"] = option["straddle_price"]
            im[sym+"_straddle_pct"] = option["implied_move_pct"]
    errors = [str(i) for i in gate.issues if i.severity == "ERROR"]
    if errors:
        raise ValueError(errors)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("draft",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--quant",type=Path,default=ROOT/"data/quant_latest.json")
    args = parser.parse_args()
    write(args.output,precompute(read(args.draft), read(args.quant),root=ROOT),once=True)
