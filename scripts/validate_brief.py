# -*- coding: utf-8 -*-
"""
Zero-Tolerance Institutional Buy-Side Pre-Commit QA Validator (v2.1 — scripts/validate_brief.py).
Hard-fails (exit code 1) on ANY of:
  1. Taiwan institutional 10x unit / physical turnover cap violations (|Foreign|/Turnover <= 25%) + text-number parity.
  2. Cross-asset mathematical identity errors (2s10s, 10Y breakeven, VIX/VIX3M).
  3. Scenario / Event Payoff probability or asset weight sums != 100.0% (+/- 0.1%).
  4. Event Fundamental Accounting Sanity violations (e.g. $220.9B 10x Chinese-億/English-B typo):
     verifies segment/total revenue bounds, implied CFO margin bounds, and actual/est ratio.
  5. Relative Value Pair arithmetic drift: enforces current_ratio == long_price/short_price
     and reward_risk_ratio == (target - entry) / (entry - stop) to 0.03 precision.
  6. Forward-ATM Straddle rounding/ITM bias violations: call_mid + put_mid == straddle_usd
     and |call_mid - put_mid| <= $1.00.
  7. Macro event ambiguity (PPI/CPI payoff matrix must split Headline vs Core),
     equity-bond correlation Wall Street terminology consistency, and typo guards.
"""
import json
import re
import sys
import argparse
from datetime import datetime
from pathlib import Path
from daily_audit import START, TPE, read, seal, verify_hooks, write, brief_path, checked_lock

ROOT = Path(__file__).resolve().parent.parent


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

    raw_text = dated_path.read_text(encoding="utf-8")
    data = json.loads(raw_text)
    if latest_date >= START:
        try:
            if data["meta"]["date"] != latest_date:
                raise ValueError("date mismatch")
            verify_hooks(data)
            lock = brief_path(ROOT, latest_date)
            if lock.exists():
                checked_lock(lock)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            fail(f"AUDIT HOOK ERROR: {exc}", errors)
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

    # 4. Buy-Side v2.0 / v2.1 Deep Deterministic Audit Gates
    if str(data.get("schema_version", "")).startswith("2."):
        tv2 = data.get("tactical_v2")
        if not tv2:
            fail("schema_version is 2.x but tactical_v2 object is missing", errors)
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

            # 4a. Event Fundamental Accounting Sanity Gate (Kills 10x $220.9B typos!)
            ed = dh.get("event_fundamental_delta", {})
            if ed.get("triggered"):
                aud = ed.get("accounting_audit")
                if not aud:
                    fail("event_fundamental_delta.triggered=True requires structured accounting_audit block!", errors)
                else:
                    rev = float(aud["total_rev_usd_bn"])
                    est = float(aud["est_rev_usd_bn"])
                    seg = float(aud["segment_rev_usd_bn"])
                    capex = float(aud["capex_usd_bn"])
                    fcf = float(aud["fcf_usd_bn"])
                    cfo = fcf + capex
                    if not (0.5 <= rev / est <= 2.0):
                        fail(f"EVENT ACCOUNTING ERROR: rev ${rev}B vs est ${est}B ratio out of sane bounds (10x shift?)", errors)
                    if not (0.05 <= seg / rev <= 1.0):
                        fail(f"EVENT ACCOUNTING ERROR: flagship segment ${seg}B is {seg/rev*100:.1f}% of rev ${rev}B (must be 5%-100%)", errors)
                    cfo_margin = cfo / rev
                    if not (0.05 <= cfo_margin <= 0.85):
                        fail(f"EVENT ACCOUNTING ERROR: implied CFO (${cfo:.2f}B) / rev (${rev:.2f}B) = {cfo_margin*100:.1f}% out of sane 5%-85% band!", errors)
                    # Check no 10x inflated rev string appears anywhere in raw JSON text!
                    inflated_rev = f"${rev*10:.1f}B"
                    inflated_est = f"${est*10:.1f}B"
                    if inflated_rev in raw_text or inflated_est in raw_text:
                        fail(f"10x CHINESE-億/ENGLISH-B MIXUP DETECTED in prose: found {inflated_rev} or {inflated_est}!", errors)
                if "$6,380B" in raw_text or "$6380B" in raw_text:
                    fail("10x RPO UNIT MIXUP DETECTED: found $6,380B (should be $638B)!", errors)

            # 4b. Volatility Term Structure & Forward-ATM Straddle Exact Math Gate
            b2 = tv2.get("block2_vol_and_cross_asset_thermometer", {})
            vt = b2.get("vix_term_structure", {})
            if vt.get("vix") and vt.get("vix3m") and vt.get("ratio"):
                calc_r = float(vt["vix"]) / float(vt["vix3m"])
                if abs(calc_r - float(vt["ratio"])) > 0.008:
                    fail(f"VIX/VIX3M ratio mismatch: {vt['ratio']} vs {calc_r:.3f}", errors)

            im = b2.get("implied_move", {})
            for sym in ("spy", "qqq"):
                c_m = im.get(f"{sym}_call_mid")
                p_m = im.get(f"{sym}_put_mid")
                st = im.get(f"{sym}_straddle_usd")
                if c_m is not None and p_m is not None and st is not None:
                    if abs((float(c_m) + float(p_m)) - float(st)) > 0.011:
                        fail(f"{sym.upper()} Straddle sum mismatch: {c_m} + {p_m} != {st}", errors)
                    if abs(float(c_m) - float(p_m)) > 1.00:
                        fail(f"{sym.upper()} Straddle ITM bias too large: |Call {c_m} - Put {p_m}| > $1.00 (use Forward-ATM strike!)", errors)

            # 4c. Wall Street Stock-Bond Terminology Gate
            rc = b2.get("real_eyg_and_corr", {})
            tlt_c = rc.get("spy_vs_tlt_price_20d")
            reg_lbl = str(rc.get("regime_label", ""))
            if tlt_c is not None and float(tlt_c) < 0 and "股債正相關" in reg_lbl:
                fail(f"TERMINOLOGY INVERSION: SPY vs TLT is {tlt_c} (<0, negative equity-bond price corr), do NOT label '{reg_lbl}'!", errors)

            # 4d. PPI / CPI Headline vs Core Split Gate
            b3 = tv2.get("block3_event_payoff_and_hard_triggers", {})
            pm = b3.get("payoff_matrix", [])
            if len(pm) < 3:
                fail("payoff_matrix must have at least 3 scenarios (A/B/C)", errors)
            prob_pm = [float(x["prob_pct"]) for x in pm if x.get("prob_pct") is not None]
            if prob_pm and abs(sum(prob_pm) - 100.0) > 0.1:
                fail(f"Event payoff matrix probabilities sum to {sum(prob_pm)}%, must be 100%", errors)
            if "PPI" in str(b3.get("event_banner", "")) or "CPI" in str(b3.get("event_banner", "")):
                pm_text = " ".join(str(x.get("scenario", "")) for x in pm)
                if not (("整體" in pm_text or "Headline" in pm_text) and ("核心" in pm_text or "Core" in pm_text)):
                    fail("MACRO EVENT AMBIGUITY: PPI/CPI payoff_matrix scenarios MUST explicitly distinguish Headline (整體) vs Core (核心)!", errors)

            ht = b3.get("hard_triggers", {})
            if not ht.get("add_risk_gates") or not ht.get("stop_hedge_gates"):
                fail("hard_triggers must contain both add_risk_gates and stop_hedge_gates", errors)

            # 4e. Pair Trade Ratio & Reward/Risk Deterministic Formula Lock
            b4 = tv2.get("block4_relative_value_pairs", [])
            if len(b4) < 1:
                fail("block4_relative_value_pairs must contain at least 1 Relative Value pair", errors)
            for pair in b4:
                pid = pair.get("id", "UNKNOWN")
                for req_num in ("long_price", "short_price", "current_ratio", "entry_ratio", "target_ratio", "stop_ratio", "reward_risk_ratio"):
                    if pair.get(req_num) is None:
                        fail(f"Pair {pid} missing deterministic numeric field: {req_num}", errors)
                if all(pair.get(k) is not None for k in ("long_price", "short_price", "current_ratio")):
                    calc_ratio = float(pair["long_price"]) / float(pair["short_price"])
                    if abs(calc_ratio - float(pair["current_ratio"])) > 0.005:
                        fail(
                            f"PAIR RATIO MISMATCH on {pid}: long({pair['long_price']})/short({pair['short_price']})="
                            f"{calc_ratio:.4f} != current_ratio({pair['current_ratio']})",
                            errors
                        )
                if all(pair.get(k) is not None for k in ("entry_ratio", "target_ratio", "stop_ratio", "reward_risk_ratio")):
                    ent = float(pair["entry_ratio"])
                    tgt = float(pair["target_ratio"])
                    stp = float(pair["stop_ratio"])
                    rr = float(pair["reward_risk_ratio"])
                    if not (stp < ent < tgt):
                        fail(f"PAIR ORDER ERROR on {pid}: require stop({stp}) < entry({ent}) < target({tgt})", errors)
                    else:
                        calc_rr = (tgt - ent) / (ent - stp)
                        if abs(calc_rr - rr) > 0.03:
                            fail(
                                f"PAIR R/R MISMATCH on {pid}: ({tgt}-{ent})/({ent}-{stp})={calc_rr:.2f}x != reported {rr:.2f}x!",
                                errors
                            )
                        rr_str = str(pair.get("reward_risk", ""))
                        if f"{rr:.2f}x" not in rr_str:
                            fail(f"PAIR R/R TEXT DRIFT on {pid}: reward_risk string '{rr_str}' does not contain exact '{rr:.2f}x'", errors)

            # 4f. Typo Guard
            if "高度緊戒" in raw_text:
                fail("TYPO DETECTED: '高度緊戒' should be '高度警戒'!", errors)

    # 5. HTML Hardcoded Partial-Weight & Typo Guard
    idx_path = ROOT / "index.html"
    if idx_path.exists():
        idx_txt = idx_path.read_text(encoding="utf-8")
        if "防禦股 40%／優質 AI 硬體 25%／現金短債 25%" in idx_txt:
            fail("index.html still contains hardcoded 90% partial allocation string!", errors)
        if "高度緊戒" in idx_txt:
            fail("index.html contains typo '高度緊戒'!", errors)

    return errors


def audit_attempt(target=None, *, freeze=True):
    now = datetime.now(TPE)
    day = target or read(ROOT / "data/manifest.json")["latest"]
    try:
        errs = validate_brief(target)
        if not errs and freeze and day >= START:
            seal(ROOT, read(ROOT / "data" / f"{day}.json"))
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError, ArithmeticError) as exc:
        errs = [f"VALIDATION ERROR: {exc}"]
    if freeze and day > START and day == now.date().isoformat():
        write(ROOT / "data/audit/qa" / f"{day}_{now:%H%M%S%f}.json",
              dict(day=day, at=now.isoformat(), passed=not errs, errors=errs), once=True)
    return errs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?")
    parser.add_argument("--seal", action="store_true", help="record a real publication attempt")
    args = parser.parse_args()
    errs = audit_attempt(args.target, freeze=args.seal)
    if errs:
        print("==========================================")
        print(f"[QA GATE FAILED] {len(errs)} violation(s) detected:")
        for i, e in enumerate(errs, 1):
            print(f"  {i}. {e}")
        print("==========================================")
        sys.exit(1)
    print("[QA GATE PASSED] All physical bounds, accounting ratios, pair R/R locks, Forward-ATM parity, and macro split checks verified.")


if __name__ == "__main__":
    main()
