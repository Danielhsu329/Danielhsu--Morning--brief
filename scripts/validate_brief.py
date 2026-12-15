# -*- coding: utf-8 -*-
"""
Zero-Tolerance Buy-Side Pre-Commit QA Validator (scripts/validate_brief.py).
Blocks publication (exit code 1) if any unit scaling error (e.g., 10x TWD bn/yi bug),
weight summation mismatch (!= 100% +/- 0.1%), cross-asset identity error, text-number mismatch,
or missing tactical block is detected.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class QAError(Exception):
    pass


def fail(msg: str, errors: list[str]):
    errors.append(msg)


def validate_brief(target_date: str | None = None) -> list[str]:
    errors: list[str] = []

    manifest_path = ROOT / "data" / "manifest.json"
    latest_path = ROOT / "data" / "latest.json"
    if not manifest_path.exists():
        return ["Missing data/manifest.json"]
    if not latest_path.exists():
        return ["Missing data/latest.json"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dates = manifest.get("dates", [])
    latest_date = target_date or manifest.get("latest")
    if not dates or manifest.get("latest") != dates[0]:
        fail(f"manifest.json latest ({manifest.get('latest')}) != dates[0] ({dates[0] if dates else None})", errors)
    if len(dates) != len(set(dates)):
        fail("manifest.json contains duplicate dates", errors)

    dated_path = ROOT / "data" / f"{latest_date}.json"
    if not dated_path.exists():
        return [f"Missing data/{latest_date}.json"]

    data = json.loads(dated_path.read_text(encoding="utf-8"))
    latest_data = json.loads(latest_path.read_text(encoding="utf-8"))
    if target_date is None and data != latest_data:
        fail(f"data/{latest_date}.json does not match data/latest.json", errors)

    # 1. Taiwan Institutional Flow & Physical Turnover Gate (25% Hard Rule)
    sf = data.get("taiwan_market_and_bottom_checklist", {}).get("spot_and_futures", {})
    if sf:
        twse_turn_yi = sf.get("twse_turnover_twd_yi")
        if twse_turn_yi is None and sf.get("twse_turnover_twd_bn") is not None:
            twse_turn_yi = float(sf["twse_turnover_twd_bn"]) * 10.0

        tpex_turn_yi = sf.get("tpex_turnover_twd_yi")
        if tpex_turn_yi is None and sf.get("tpex_turnover_twd_bn") is not None:
            tpex_turn_yi = float(sf["tpex_turnover_twd_bn"]) * 10.0

        if twse_turn_yi is not None:
            if not (1500.0 <= twse_turn_yi <= 15000.0):
                fail(f"TWSE turnover out of physical bounds: {twse_turn_yi:.1f} 億元", errors)

            for field_bn, label, max_share in [
                ("twse_foreign_net_twd_bn", "上市外資買賣超", 0.25),
                ("twse_inst_net_twd_bn", "上市三大法人買賣超", 0.30),
                ("twse_dealer_hedge_twd_bn", "上市自營商避險", 0.10),
                ("margin_balance_chg_twd_bn", "上市融資變動", 0.10),
            ]:
                val_bn = sf.get(field_bn)
                if val_bn is not None:
                    val_yi = float(val_bn) * 10.0
                    share = abs(val_yi) / twse_turn_yi
                    if share > max_share:
                        fail(
                            f"10x UNIT / PHYSICAL BOUND VIOLATION on {label} ({field_bn}={val_bn} -> {val_yi:.1f} 億元): "
                            f"{share*100:.1f}% of TWSE turnover ({twse_turn_yi:.1f} 億) exceeds {max_share*100:.0f}% cap!",
                            errors
                        )

        if tpex_turn_yi is not None:
            if not (250.0 <= tpex_turn_yi <= 4500.0):
                fail(f"TPEx turnover out of physical bounds: {tpex_turn_yi:.1f} 億元", errors)
            tpex_f_bn = sf.get("tpex_foreign_net_twd_bn")
            if tpex_f_bn is not None:
                tpex_f_yi = float(tpex_f_bn) * 10.0
                share = abs(tpex_f_yi) / tpex_turn_yi
                if share > 0.25:
                    fail(
                        f"10x UNIT / PHYSICAL BOUND VIOLATION on 上櫃外資 ({tpex_f_bn} -> {tpex_f_yi:.1f} 億元): "
                        f"{share*100:.1f}% of TPEx turnover ({tpex_turn_yi:.1f} 億) exceeds 25% cap!",
                        errors
                    )

        # Text-to-Number Parity Check against sf.note
        note = sf.get("note", "")
        m_f = re.search(r"外資[^；。，,]*?([+-]?\d+(?:\.\d+)?)\s*億", note)
        if m_f and sf.get("twse_foreign_net_twd_bn") is not None:
            note_abs = abs(float(m_f.group(1)))
            rendered_abs = abs(float(sf["twse_foreign_net_twd_bn"]) * 10.0)
            if abs(note_abs - rendered_abs) > 1.0:
                fail(
                    f"TEXT-NUMBER MISMATCH: sf.note states foreign net {note_abs} 億, "
                    f"but twse_foreign_net_twd_bn renders as {rendered_abs:.2f} 億!",
                    errors
                )

    # 2. Cross-Asset Mathematical Identity Gate
    assets = {a["name"]: a["close"] for a in data.get("cross_assets_and_macro", {}).get("assets", []) if a.get("close") is not None}
    y2 = assets.get("美國 2 年期公債殖利率")
    y10 = assets.get("美國 10 年期公債殖利率")
    s2s10 = assets.get("美債 2s10s 利差")
    tips10 = assets.get("10 年期 TIPS 實質利率")
    be10 = assets.get("10 年期平衡通膨率")

    if y2 is not None and y10 is not None and s2s10 is not None:
        expected_bps = (float(y10) - float(y2)) * 100.0
        if abs(expected_bps - float(s2s10)) > 1.6:
            fail(f"2s10s spread mismatch: reported {s2s10} bps vs (10Y {y10}% - 2Y {y2}%) = {expected_bps:.1f} bps", errors)

    if y10 is not None and tips10 is not None and be10 is not None:
        expected_be = float(y10) - float(tips10)
        if abs(expected_be - float(be10)) > 0.025:
            fail(f"10Y Breakeven mismatch: reported {be10}% vs (10Y {y10}% - TIPS {tips10}%) = {expected_be:.2f}%", errors)

    # 3. Allocation Weight Sum == 100% Gate (+/- 0.1%)
    scenarios = data.get("commodities_sentiment_and_scenarios", {}).get("scenarios", [])
    if scenarios:
        prob_sum = sum(float(s.get("probability_pct", 0)) for s in scenarios)
        if abs(prob_sum - 100.0) > 0.1:
            fail(f"Scenario probabilities sum to {prob_sum}%, must be 100.0%", errors)
        for s in scenarios:
            alloc = s.get("allocation", {})
            w_sum = sum(float(v) for v in alloc.values())
            if abs(w_sum - 100.0) > 0.1:
                fail(f"Scenario '{s.get('name')}' allocation weights sum to {w_sum}%, must be 100.0%", errors)

    # 4. Buy-Side v2 Tactical Schema Checks (mandatory for schema_version == "2.0")
    if data.get("schema_version") == "2.0":
        tv2 = data.get("tactical_v2")
        if not tv2:
            fail("schema_version is 2.0 but tactical_v2 object is missing", errors)
        else:
            for req_key in [
                "decision_header",
                "block1_anomalies_and_zscores",
                "block2_vol_and_cross_asset_thermometer",
                "block3_event_payoff_and_hard_triggers",
                "block4_relative_value_pairs",
            ]:
                if not tv2.get(req_key):
                    fail(f"tactical_v2 missing required section: {req_key}", errors)

            dh = tv2.get("decision_header", {})
            vp = dh.get("variant_perception", {})
            if not dh.get("action_delta") or not vp.get("consensus") or not vp.get("edge"):
                fail("decision_header must include action_delta, variant_perception.consensus, and variant_perception.edge", errors)

            b2 = tv2.get("block2_vol_and_cross_asset_thermometer", {})
            vt = b2.get("vix_term_structure", {})
            if vt.get("vix") and vt.get("vix3m") and vt.get("ratio"):
                calc_r = float(vt["vix"]) / float(vt["vix3m"])
                if abs(calc_r - float(vt["ratio"])) > 0.008:
                    fail(f"VIX/VIX3M ratio mismatch: {vt['ratio']} vs {calc_r:.3f}", errors)

            b3 = tv2.get("block3_event_payoff_and_hard_triggers", {})
            pm = b3.get("payoff_matrix", [])
            if len(pm) < 3:
                fail("block3_event_payoff_and_hard_triggers.payoff_matrix must have at least 3 event scenarios (A/B/C)", errors)
            prob_pm = [float(x["prob_pct"]) for x in pm if x.get("prob_pct") is not None]
            if prob_pm and abs(sum(prob_pm) - 100.0) > 0.1:
                fail(f"Event payoff matrix probabilities sum to {sum(prob_pm)}%, must be 100%", errors)

            ht = b3.get("hard_triggers", {})
            if not ht.get("add_risk_gates") or not ht.get("stop_hedge_gates"):
                fail("hard_triggers must contain both add_risk_gates and stop_hedge_gates", errors)

            b4 = tv2.get("block4_relative_value_pairs", [])
            if len(b4) < 1:
                fail("block4_relative_value_pairs must contain at least 1 actionable Relative Value pair", errors)

    # 5. HTML Hardcoded Partial-Weight Guard
    idx_path = ROOT / "index.html"
    if idx_path.exists():
        idx_txt = idx_path.read_text(encoding="utf-8")
        if "防禦股 40%／優質 AI 硬體 25%／現金短債 25%" in idx_txt:
            fail("index.html still contains hardcoded 90% partial allocation string!", errors)

    return errors


def main():
    target = sys.argv[1] if len(sys.argv) > 1 else None
    errs = validate_brief(target)
    if errs:
        print("==========================================")
        print(f"[QA GATE FAILED] {len(errs)} violation(s) detected:")
        for i, e in enumerate(errs, 1):
            print(f"  {i}. {e}")
        print("==========================================")
        sys.exit(1)
    print("[QA GATE PASSED] All physical bounds, cross-asset identities, 100% weight sums, and tactical v2 checks verified.")


if __name__ == "__main__":
    main()
