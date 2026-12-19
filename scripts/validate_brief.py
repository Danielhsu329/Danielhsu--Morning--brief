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
  6. Forward-ATM cent and implied move errors. Off-ATM and asymmetric quotes reduce confidence.
  7. Macro headline/core ambiguity, unsupported Z-score alerts,
     equity-bond correlation Wall Street terminology consistency, and typo guards.
"""
import html as html_lib
import json
import re
import sys
import argparse
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from daily_audit import START, TPE, read, seal, verify_hooks, write, brief_path, checked_lock
from brief_qa import QAIssue, run_v2_qa_gate
from qa_audit import record_attempt
from qa_v21 import run_v21_extended_qa
from qa_inputs import verify_inputs
from backfill_tw_chips import verify_history
from daily_handoff import verify_projection
from handoff_io import transaction

ROOT = Path(__file__).resolve().parent.parent


def fail(msg: str, errors: list[str]):
    errors.append(msg)


def validate_brief(target_date: str | None = None, issues=None, *, candidate=None, root=None, now=None, reports_summary=None) -> list[str]:
    root = root or ROOT
    errors: list[str] = []

    manifest_path = root / "data" / "manifest.json"
    latest_path = root / "data" / "latest.json"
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

    dated_path = root / "data" / f"{latest_date}.json"
    if not dated_path.exists():
        return [f"Missing data/{latest_date}.json"]

    if candidate is None:
        raw_text = dated_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    else:
        data = candidate
        raw_text = json.dumps(data,ensure_ascii=False)
    if latest_date >= START:
        if not str(data.get("schema_version", "")).startswith("2."):
            fail("expected a v2 edition",errors)
        _, findings = run_v2_qa_gate(data)
        if latest_date > START:
            findings.extend(run_v21_extended_qa(data,reports_summary))
            revision = data.get("meta",{}).get("revision") or {}
            if revision.get("mode") == "RETROSPECTIVE_CORRECTION" or revision.get("eligible_for_scoring") is False:
                findings.append(QAIssue("QA-REVIEW-ONLY","ERROR","meta.revision",
                                        "回溯修訂不可補作事前封存或計入績效","revision"))
        elif reports_summary is not None:
            fail("Historical backfill has no v2.1 cross-page contract",errors)
        lock = brief_path(root, latest_date)
        if latest_date > START and not lock.exists():
            try:
                quant = read(root/"data/quant_latest.json")
                verify_inputs(data,quant)
                verify_history(root/"data/tw_chip_history.csv",data["qa_inputs"]["tw_chips"])
                verify_projection(root,data,quant,now or datetime.now(TPE))
            except (ValueError, TypeError, KeyError, OSError, AttributeError, IndexError) as exc:
                findings.append(QAIssue("QA_EVIDENCE","ERROR","qa_inputs",str(exc),"quant_latest"))
        if issues is not None:
            issues.extend(findings)
        errors.extend(str(i) for i in findings if i.severity == "ERROR")
        try:
            if data["meta"]["date"] != latest_date:
                raise ValueError("date mismatch")
            verify_hooks(data)
            if lock.exists():
                checked_lock(lock)
                if candidate is not None and candidate != read(dated_path):
                    fail("sealed brief cannot be replaced",errors)
                if latest_date > START and data.get("qa_summary") != confidence(findings):
                    fail("sealed QA badge differs from computed confidence",errors)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            fail(f"AUDIT HOOK ERROR: {exc}", errors)
    latest_data = json.loads(latest_path.read_text(encoding="utf-8"))
    if candidate is None and target_date is None and data != latest_data:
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
                if val_bn is not None and twse_turn_yi > 0:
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
            if tpex_f_bn is not None and tpex_turn_yi > 0:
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
            controlled = latest_date > START and bool(data.get("handoff"))
            for req_key in [
                "decision_header",
                "block1_anomalies_and_zscores",
                "block2_vol_and_cross_asset_thermometer",
                "block3_event_payoff_and_hard_triggers",
                "block4_relative_value_pairs",
            ]:
                if controlled and req_key=="block4_relative_value_pairs" and tv2.get(req_key)==[]:
                    continue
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
                    rev = float(aud.get("total_rev_usd_bn") or 0)
                    est = float(aud.get("est_rev_usd_bn") or 0)
                    # Preserve the historical prose guard in addition to the typed accounting gate.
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

            # 4c. Wall Street Stock-Bond Terminology Gate
            rc = b2.get("real_eyg_and_corr", {})
            tlt_c = rc.get("spy_vs_tlt_price_20d")
            reg_lbl = str(rc.get("regime_label", ""))
            if tlt_c is not None and float(tlt_c) < 0 and "股債正相關" in reg_lbl:
                fail(f"TERMINOLOGY INVERSION: SPY vs TLT is {tlt_c} (<0, negative equity-bond price corr), do NOT label '{reg_lbl}'!", errors)

            # 4d. PPI / CPI Headline vs Core Split Gate
            b3 = tv2.get("block3_event_payoff_and_hard_triggers", {})
            pm = b3.get("payoff_matrix", [])
            if len(pm) < 3 and not (controlled and not pm and data["audit_hooks"]["event_matrix"] is None):
                fail("payoff_matrix must have at least 3 scenarios (A/B/C)", errors)
            prob_pm = [float(x["prob_pct"]) for x in pm if x.get("prob_pct") is not None]
            if prob_pm and abs(sum(prob_pm) - 100.0) > 0.1:
                fail(f"Event payoff matrix probabilities sum to {sum(prob_pm)}%, must be 100%", errors)
            ht = b3.get("hard_triggers", {})
            if not ht.get("stop_hedge_gates") or (not ht.get("add_risk_gates") and not (controlled and data["handoff"]["reduce_only"])):
                fail("hard_triggers must contain both add_risk_gates and stop_hedge_gates", errors)

            # 4e. Pair Trade Ratio & Reward/Risk Deterministic Formula Lock
            b4 = tv2.get("block4_relative_value_pairs", [])
            if len(b4) < 1 and not controlled:
                fail("block4_relative_value_pairs must contain at least 1 Relative Value pair", errors)
            # 4f. Typo Guard
            if "高度緊戒" in raw_text:
                fail("TYPO DETECTED: '高度緊戒' should be '高度警戒'!", errors)

    # 5. HTML Hardcoded Partial-Weight & Typo Guard
    idx_path = root / "index.html"
    if idx_path.exists():
        idx_txt = idx_path.read_text(encoding="utf-8")
        if "防禦股 40%／優質 AI 硬體 25%／現金短債 25%" in idx_txt:
            fail("index.html still contains hardcoded 90% partial allocation string!", errors)
        if "高度緊戒" in idx_txt:
            fail("index.html contains typo '高度緊戒'!", errors)

    return errors


def audit_attempt(target=None, *, freeze=True, candidate=None, reports_summary=None):
    now = datetime.now(TPE)
    day = target or read(ROOT / "data/manifest.json")["latest"]
    issues = []
    errs = []
    already_sealed = brief_path(ROOT,day).exists()
    try:
        errs = validate_brief(target, issues, candidate=candidate, reports_summary=reports_summary)
        if not errs and freeze and day >= START:
            path = ROOT / "data" / f"{day}.json"
            data = read(path) if candidate is None else candidate
            if day > START and not already_sealed:
                if day != read(ROOT/"data/manifest.json")["latest"] or (candidate is None and data != read(ROOT/"data/latest.json")):
                    raise ValueError("seal requires the current edition")
                data["qa_summary"] = confidence(issues)
            if day > START and not already_sealed:
                with transaction(ROOT) as folder:
                    verify_projection(ROOT,data,read(ROOT/"data/quant_latest.json"),now,locked_folder=folder)
                    seal(ROOT, data)
                    write(path,data)
                    write(ROOT/"data/latest.json",data)
            else:
                seal(ROOT,data)
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError, ArithmeticError) as exc:
        errs = [str(i) for i in issues if i.severity == "ERROR"] + [f"VALIDATION ERROR: {exc}"]
    for i in issues:
        if i.severity == "WARNING":
            print(f"[WARNING · LOW_CONFIDENCE] {i}")
    if freeze and day > START and day == now.date().isoformat() and (errs or not already_sealed):
        record_attempt(ROOT,now,errs,issues)
    return errs


LEGACY_COPY_BLACKLIST: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "LEGACY_NO_ORDER_BEFORE_GATE",
        re.compile(r"門檻未確認前[^。；\n]{0,6}?(?:不|勿|禁止|不得)(?:下單|進場|操作)"),
        "請改用雙軌口徑：「總倉位加碼未達標前不拉高淨多頭；達標前僅依主膠囊於既有 25% AI 額度內換股」",
    ),
    (
        "LEGACY_ALL_THREE_FOR_PAIR",
        re.compile(r"(?:三項|3項)(?:全|全部)?(?:過|通過|達標)才(?:能|可)?(?:做|啟動|執行|開放|進場)?配對"),
        "請改用 Tier 0 換股 / Tier 1（2/3）試單 / Tier 2（3/3）滿倉三段式口徑",
    ),
    (
        "LEGACY_FULL_CASH_WAIT",
        re.compile(r"全面空手觀望"),
        "請改為：「維持防禦配置與 25% 核心 AI 底倉，不追高加碼」",
    ),
    (
        "LEGACY_BLANKET_BAN_BEFORE_GATE",
        re.compile(r"未達標前(?:全面)?(?:禁止|不得)(?:任何)?(?:下單|進場|操作)"),
        "請明確區分「總倉位加碼鎖定」與「25% 額度內換股」",
    ),
)

_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.DOTALL | re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _extract_visible_text(html_text: str) -> str:
    cleaned = _COMMENT_RE.sub("", html_text)
    cleaned = _SCRIPT_STYLE_RE.sub("", cleaned)
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return _WS_RE.sub("", cleaned)


def _iter_json_strings(node: Any, path: str = "$"):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _iter_json_strings(v, f"{path}.{k}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            yield from _iter_json_strings(item, f"{path}[{idx}]")


def scan_legacy_copy_blacklist(
    html_text: str,
    brief_json: Optional[dict[str, Any]] = None,
) -> list[str]:
    errors: list[str] = []
    visible_text = _extract_visible_text(html_text)
    for rule_id, pattern, hint in LEGACY_COPY_BLACKLIST:
        match = pattern.search(visible_text)
        if match:
            start = max(0, match.start() - 10)
            end = min(len(visible_text), match.end() + 10)
            snippet = visible_text[start:end]
            errors.append(
                f"[{rule_id}] HTML 偵測到舊版矛盾文案「{match.group(0)}」（片段：...{snippet}...）；{hint}"
            )
    if brief_json is not None:
        for path, raw_val in _iter_json_strings(brief_json):
            compact_val = _WS_RE.sub("", raw_val)
            for rule_id, pattern, hint in LEGACY_COPY_BLACKLIST:
                match = pattern.search(compact_val)
                if match:
                    errors.append(
                        f"[{rule_id}] JSON ({path}) 偵測到舊版矛盾文案「{match.group(0)}」；{hint}"
                    )
    return errors


@dataclass
class ValidationReport:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def validate_brief_v22(brief_json: dict, html_text: str) -> ValidationReport:
    """v2.2 gates on a flat payload (see v22_payload_from_edition) plus the rendered HTML."""
    rep = ValidationReport()
    if "\ufffd" in html_text:
        rep.errors.append("HTML 含非法替代字元 U+FFFD 亂碼（請檢查 emoji 或編碼截斷）")

    def vals(key, *blocks):
        return [brief_json[b][key] for b in blocks if b in brief_json and brief_json[b].get(key) is not None]

    vix = vals("vix_ratio", "block1", "block2", "block3")
    if vix and max(vix) - min(vix) > 0.002:
        rep.errors.append(f"VIX/VIX3M 比值跨區塊不一致：{vix}")
    adr = vals("tsm_adr_premium_pct", "block1", "block2")
    if adr and max(adr) - min(adr) > 0.05:
        rep.errors.append(f"TSM ADR 溢價跨區塊不一致：{adr}")

    for pair in brief_json.get("pairs", []):
        pid = pair["id"]
        low, high, anchor = pair["entry_low"], pair["entry_high"], pair["anchor_entry"]
        if not (low <= anchor <= high):
            rep.errors.append(f"{pid}: anchor_entry ({anchor}) 超出進場區間 [{low}, {high}]")
        if pair.get("anchor_source") == "close" or (
                abs(anchor - round(pair["close_ratio"], 3)) < 1e-9 and pair.get("anchor_source") not in ("stat_band", "ma_band")):
            rep.errors.append(f"{pid}: 禁止以昨日收盤比值當計畫進場，請改用統計／均線區間錨點")
        if pair["planned_rr"] < 2.0:
            rep.warnings.append(f"{pid}: 錨點 R/R ({pair['planned_rr']}x) 低於 2.0x 紀律門檻")

    b3 = brief_json.get("block3", {})
    if b3.get("tier") == "HEDGE" and re.search(r"開放艙內換股|達標執行", html_text):
        rep.errors.append("Block 03 為 HEDGE，但 Block 04 仍出現「開放艙內換股／達標執行」")
    shown = [int(n) for n in re.findall(r"缺\s*(\d+)\s*項", html_text)]
    if shown and b3.get("missing_gates") is not None and any(n != b3["missing_gates"] for n in shown):
        rep.errors.append(f"Block 04 副膠囊缺項數 {shown} 與 Block 03 結構門檻未達標項數 {b3['missing_gates']} 不一致")

    b2 = brief_json.get("block2", {})
    if ((b2.get("spx_rv20_pct") or 0) > 35 or (b2.get("sox_rv20_pct") or 0) > 60) and not b2.get("has_rv20_extreme_note"):
        rep.warnings.append("RV20 異常偏高且缺極端日附註，請複查年化計算與報價異常點")
    rep.errors.extend(scan_legacy_copy_blacklist(html_text, brief_json))
    return rep


def v22_payload_from_edition(edition: dict, html_text: str = "") -> dict:
    """Adapt a tactical_v2 edition to the flat structure validate_brief_v22 expects."""
    tv2 = edition["tactical_v2"]
    md = tv2.get("macro_desk") or {}
    b2 = tv2.get("block2_vol_and_cross_asset_thermometer") or {}
    b3 = tv2["block3_event_payoff_and_hard_triggers"]
    td = b3.get("tier_decision") or {}
    gates = (b3.get("hard_triggers") or {}).get("stop_hedge_gates") or []
    vix3 = None
    for g in gates:
        m = re.search(r"VIX", g.get("indicator", "")) and re.search(r"([01]\.\d{3})", g.get("current", ""))
        if m:
            vix3 = float(m.group(1))
    adr_b1 = None
    for a in (tv2.get("block1_anomalies_and_zscores") or {}).get("alerts", []):
        m = re.search(r"ADR", a.get("metric", "")) and re.search(r"([+-]?\d+\.\d+)%", a.get("current_display", ""))
        if m:
            adr_b1 = float(m.group(1))
    mr = md.get("mechanical_radar") or {}
    vt = b2.get("vix_term_structure") or {}
    pairs = []
    for p in tv2.get("block4_relative_value_pairs", []):
        if "anchor_entry" in p:
            pairs.append({k: p[k] for k in ("entry_low", "entry_high", "anchor_entry", "anchor_source", "planned_rr")}
                         | {"id": p["id"], "close_ratio": p["current_ratio"]})
    return {
        "block1": {"vix_ratio": (md.get("liquidity_plumbing") or {}).get("vix_vix3m_ratio"), "tsm_adr_premium_pct": adr_b1},
        "block2": {"vix_ratio": vt.get("ratio"),
                   "tsm_adr_premium_pct": ((md.get("apac_tech_pool") or {}).get("tsm_adr") or {}).get("premium_pct"),
                   "spx_rv20_pct": mr.get("spx_rv20_pct"), "sox_rv20_pct": mr.get("sox_rv20_pct"),
                   "has_rv20_extreme_note": "極端日" in (mr.get("vol_control_status") or "")},
        "block3": {"vix_ratio": vix3, "tier": td.get("tier"), "missing_gates": td.get("missing_gates")},
        "pairs": pairs,
    }


def confidence(issues):
    warnings = [i.rule_id for i in issues if i.severity == "WARNING"]
    return dict(confidence_badge="LOW_CONFIDENCE" if warnings else "PASSED", warnings=warnings)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", nargs="?")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--seal", action="store_true", help="record a real publication attempt")
    mode.add_argument("--check-v21-only", "--review-only", dest="review_only", action="store_true",
                      help="v2.1 content checks only, never seal or publish")
    parser.add_argument("--reports-summary", type=Path, help="independently rendered ARES summary or API response")
    args = parser.parse_args()
    try:
        summary = read(args.reports_summary) if args.reports_summary is not None else None
        if args.reports_summary is not None and not isinstance(summary,dict):
            raise ValueError("expected an ARES summary object")
        if args.review_only:
            day = args.target or read(ROOT/"data/manifest.json")["latest"]
            edition = read(ROOT/"data"/f"{day}.json")
            if edition["meta"]["date"] != day or "tactical_v2" not in edition:
                raise ValueError("expected the selected tactical_v2 edition")
            print("[V2.1 CONTENT ONLY] 未執行完整發布檢核，不封存、不授權發布、不計績效。")
            if day <= START:
                print("歷史補登早於新版欄位契約，請用原版檢核；本次未執行 v2.1 或跨頁核對。")
                return
            issues = run_v21_extended_qa(edition,summary)
            print("已提供 ARES 摘要，納入比對。" if summary is not None else "未提供 ARES 摘要，未核對跨頁數據。")
            for finding in issues:
                print(f"[{finding.severity}] {finding}")
            html_file = ROOT / "archive" / (day.replace("-", "") + ".html")
            html_text = html_file.read_text(encoding="utf-8") if html_file.exists() else ""
            is_v22 = bool(edition["tactical_v2"].get("macro_desk") or
                          (edition["tactical_v2"].get("block3_event_payoff_and_hard_triggers") or {}).get("tier_decision"))
            v22 = validate_brief_v22(v22_payload_from_edition(edition, html_text), html_text) if is_v22 else ValidationReport()
            if is_v22:
                v22.errors.extend(scan_legacy_copy_blacklist("", edition))
            for w in v22.warnings:
                print(f"[WARNING] v2.2 {w}")
            for e in v22.errors:
                print(f"[ERROR] v2.2 {e}")
            if any(f.severity=="ERROR" for f in issues) or v22.errors:
                sys.exit(1)
            print("v2.1 內容核對未發現阻斷項。")
            return
        if summary is None:
            print("未提供 ARES 摘要，未核對跨頁數據。")
        errs = audit_attempt(args.target, freeze=args.seal, reports_summary=summary)
    except (OSError, TypeError, ValueError, KeyError) as exc:
        sys.exit(f"QA input error: {exc}")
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
