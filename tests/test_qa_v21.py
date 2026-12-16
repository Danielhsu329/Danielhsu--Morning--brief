"""Offline v2.1 checks. ARES fixture captured from build_reports_summary, not rebuilt here."""
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_v2_html import render_pages
import daily_audit
from fetch_quant_metrics import adr_history
from qa_inputs import BLOCK1, BLOCK2, BLOCK3, BLOCK4
from qa_v21 import (FIELDS, check_action_and_pairs_alignment, check_credit_spread_terminology,
                    check_extreme_zscore_count, check_stock_bond_corr_consistency,
                    check_tsm_adr_premium, run_v21_extended_qa)
from validate_brief import validate_brief

DAY = "2026-12-16"
REPORT = ROOT / "tests/fixtures/2026-W51/ares_reports_summary_20261216.json"


def errors(findings):
    return [f.rule_id for f in findings if f.severity == "ERROR"]


class Edition(unittest.TestCase):
    def setUp(self):
        self.brief = daily_audit.read(ROOT / f"data/{DAY}.json")
        self.summary = daily_audit.read(REPORT)
        self.tv = self.brief["tactical_v2"]
        self.gate = self.tv[BLOCK3]["hard_triggers"]["add_risk_gates"][-1]
        self.spot = self.brief["taiwan_market_and_bottom_checklist"]["spot_and_futures"]

    def codes(self):
        return errors(run_v21_extended_qa(self.brief))

    def test_edition_and_independent_reports_capture(self):
        saved = deepcopy(self.brief)
        self.assertEqual(run_v21_extended_qa(self.brief, {"reports_summary": self.summary}), [])
        self.assertEqual(self.brief, saved)
        self.assertEqual([self.summary[k] for k in FIELDS], [6280.26, -89.77, 1280.65, 56.98, -16.08])
        self.assertEqual(self.summary["foreign_oi_threshold"], -75000)
        self.assertIn("事後勘誤", self.summary["revision_notice"])
        self.assertIn("不計入績效", self.summary["revision_notice"])
        self.summary["date"] = "2026-12-15"
        self.assertIn("QA-DATE", errors(run_v21_extended_qa(self.brief, self.summary)))

    def test_actual_summary_card_text_and_amounts_checked_independently(self):
        summary = deepcopy(self.summary)
        for key in FIELDS:
            summary[key] = round(summary[key] / 10, 2)
        summary["foreign_oi_threshold"] = -60000
        codes = errors(run_v21_extended_qa(self.brief, summary))
        self.assertEqual(codes.count("QA-SYNC-10X"), 5)
        self.assertIn("QA-GATE-SSOT", codes)
        self.summary["tw_kpis"][0]["value"] = "628.03 ／ -8.98"
        self.summary["bottom_signals"][1]["target_gate"] = "新倉淨空單 < 60,000 口"
        codes = errors(run_v21_extended_qa(self.brief, self.summary))
        self.assertIn("QA-SYNC-10X", codes)
        self.assertIn("QA-GATE-SSOT", codes)

    def test_money_precision_nonfinite_and_zero(self):
        key = "twse_turnover_twd_yi"
        for bad in (6280.25, 6281, 0, "6280.26", float("nan"), True):
            self.summary[key] = bad
            self.assertIn("QA-SYNC-DIFF", errors(run_v21_extended_qa(self.brief, self.summary)))
        for bad in ("6280.26", float("nan"), True):
            self.spot[key] = bad
            self.assertIn("QA-SYNC-DIFF", self.codes())

    def test_old_hook_and_unsigned_review_cannot_be_promoted(self):
        self.assertIn("QA-REVIEW-ONLY", str(validate_brief(DAY)))
        self.brief["audit_hooks"] = {"mode": "BACKFILL", "date": "2026-12-15"}
        self.assertIn("QA-DATE", self.codes())
        for page in render_pages(self.brief):
            self.assertIn("回溯修訂 · 未封存，不計入績效", page)
            self.assertNotIn("QA GATE PASSED", page)
            self.assertNotIn("為負 (-0.41)", page)
            self.assertIn("20D 變動", page)
            self.assertIn("60D Z", page)
        self.brief["meta"].pop("revision")
        self.assertIn(">未封存，暫不計績效</span>", render_pages(self.brief)[0])

    def test_cli_reports_scope_and_does_not_publish(self):
        def run(*args):
            return subprocess.run([sys.executable, "-B", "-X", "utf8", str(ROOT / "scripts/validate_brief.py"), *args],
                                  capture_output=True, encoding="utf-8", cwd=ROOT)
        result = run(DAY, "--check-v21-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("未核對跨頁", result.stdout)
        result = run(DAY, "--review-only", "--reports-summary", str(REPORT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("未執行完整發布檢核", result.stdout)
        self.assertNotIn("GATE PASSED", result.stdout)
        self.assertNotEqual(run(DAY, "--check-v21-only", "--seal").returncode, 0)
        self.assertNotEqual(run(DAY).returncode, 0)
        self.assertEqual(run("2026-12-15").returncode, 0)
        self.assertIn("歷史補登", run("2026-12-15", "--check-v21-only").stdout)

    def test_missing_rollover_kept_pending_and_hard_stops_unchanged(self):
        rows = daily_audit.redlines(self.tv)
        pending = next(r for r in rows if r["id"] == self.gate["indicator"])
        self.assertIsNone(pending["triggered"])
        self.assertEqual(pending["status"], "PENDING")
        self.assertTrue(pending["reason"])
        stop = self.tv[BLOCK3]["hard_triggers"]["stop_hedge_gates"][0]
        self.assertEqual(next(r for r in rows if r["id"] == stop["indicator"])["triggered"], stop["triggered"])
        self.gate["current"] = "-93,429 口（全月份）"
        self.assertIn("QA-GATE-SSOT", self.codes())
        self.gate.update(current="待確認", met=True)
        self.assertIn("QA-GATE-SSOT", self.codes())

    def test_signed_next_month_strict_boundary_and_volume_leg(self):
        for net, met in ((-74999, True), (-75000, False), (-75001, False), (75001, True)):
            self.spot["foreign_txf_rollover"]["next_net_oi"] = net
            self.gate.update(current=f"{net:+,} 口", met=met)
            self.assertEqual(self.codes(), [])
            self.gate["met"] = not met
            self.assertIn("QA-GATE-SSOT", self.codes())
        self.spot.update(tpex_turnover_twd_yi=None, tpex_turnover_twd_bn=None)
        self.gate["met"] = True
        self.assertIn("QA-GATE-SSOT", self.codes())
        self.gate["met"] = None
        self.assertEqual(self.codes(), [])

    def test_non_rollover_and_signed_wording(self):
        self.gate.update(indicator="外資期貨淨部位", rule="淨部位 > -75,000 口", current="-93,429 口", met=False)
        self.spot.pop("foreign_txf_rollover")
        self.assertEqual(self.codes(), [])
        for label in ("淨部位 < 75,000 口", "淨空單 > -75,000 口", "淨部位 ≥ -75,000 口", "淨空單回補", ""):
            self.gate["rule"] = label
            self.assertIn("QA-GATE-SSOT", self.codes())

    def test_current_ratio_is_not_planned_limit(self):
        pair = self.tv[BLOCK4][1]
        self.assertEqual((pair["current_ratio"], pair["entry_ratio"], pair["reward_risk_ratio"]), (1.6095, 1.61, 3.43))
        pair["current_ratio"] = pair["entry_ratio"]
        self.assertIn("QA-PAIR-03", self.codes())
        pair.update(reward_risk_ratio=3.60, trade_execution="立即市價進場，借券")
        self.assertTrue({"QA-PAIR-02", "QA-PAIR-04"}.issubset(self.codes()))
        pair.update(stop_ratio=pair["entry_ratio"], short_price=0)
        self.assertTrue({"QA-PAIR-03", "QA-PAIR-04"}.issubset(self.codes()))

    def test_adr_close_and_missing_history(self):
        adr = next(r for r in self.tv[BLOCK1]["alerts"] if "TSM ADR" in r["metric"])
        self.assertIsNone(adr["zscore"])
        adr["zscore"] = -1.4
        self.assertIn("QA-ADR-HISTORY", self.codes())
        adr.update(zscore=None, current_display="+4.92% (折合 NT$2,102)")
        self.assertIn("QA-ADR-02", self.codes())
        self.spot["usd_twd_close"] = 33.111
        self.assertIn("QA-ADR-INPUT", self.codes())


class Rules(unittest.TestCase):
    def test_adr_recalculation(self):
        self.assertEqual(check_tsm_adr_premium(317.41, 33.118, 2000, 2102.40, 5.12), [])
        self.assertEqual(errors(check_tsm_adr_premium(317.41, 33.118, 2000, 2102, 4.92)), ["QA-ADR-02"])
        self.assertIn("QA-ADR-01", errors(check_tsm_adr_premium(317.41, 33.118, 2000, 2112, 5.12)))
        self.assertIn("QA-ADR-INPUT", errors(check_tsm_adr_premium(317.41, 33.118, 0, 2102, 4.92)))

    def test_history_never_fills_fx_from_other_dates(self):
        series = {"TSM": [("01", 315), ("02", 317.41)], "2330.TW": [("01", 1990), ("02", 2000)],
                  "TWD=X": [("01", 33.0546), ("03", 33.111)]}
        row = adr_history(series)
        self.assertEqual((row["date"], row["sample_days"], row["tsm_adr_usd"]), ("01", 1, 315))
        self.assertIsNone(row["zscore_60d"])
        self.assertIsNone(row["mean_60d_pct"])
        self.assertIsNone(adr_history(dict(series, **{"TWD=X": [("03", 33.111)]})))

    def test_z_windows_threshold_and_structure(self):
        rows = [dict(series_type=s, z_score=z) for s,z in (("20D",1.5), ("60D",-1.87), ("STRUCTURAL",-1.65))]
        self.assertEqual(check_extreme_zscore_count("共 3 項（20D 1 項、60D 1 項、結構警戒 1 項）", rows), [])
        self.assertIn("QA-ZCNT-01", errors(check_extreme_zscore_count("共 2 項", rows)))
        self.assertEqual(check_extreme_zscore_count("共 0 項，|Z| ≥ 2σ", rows, 2), [])
        for bad in ("1.5", True, float("nan")):
            rows[0].update(z_score=bad)
            self.assertIn("QA-ZCNT-02", errors(check_extreme_zscore_count("共 2 項", rows)))

    def test_correlations_and_credit_terminology(self):
        for stale in ("SPY/TLT -0.41", "殖利率相關 0.52", "SPY/TLT +0.51", "股債相關 −0.41"):
            self.assertTrue(check_stock_bond_corr_consistency(-.42, .51, stale))
        self.assertFalse(check_stock_bond_corr_consistency(-.42, .51, "SPY/TLT -0.42，10Y +0.51，跌 -0.73%"))
        for stale in ("HY OAS (376 bps, +28 bps) 同步收緊", "信用利差收窄", "收緊的 HY OAS"):
            self.assertIn("QA-TERM-01", errors(check_credit_spread_terminology(28, {"body":stale})))
        self.assertFalse(check_credit_spread_terminology(28, {"body":"HY OAS 擴大，信用環境收緊。"}))
        self.assertTrue(check_credit_spread_terminology(-5, {"body":"高收益債利差擴大"}))

    def test_action_spelling_and_flat_pair_precision(self):
        pair = dict(id="P", long_price=2205, short_price=1370, display_ratio=1.609,
                    entry=1.61, stop=1.54, target=1.85, reported_rr=3.43,
                    execution_mode="WATCHLIST_ONLY", entry_note="立即市價進場")
        for action in ("NO ACTION", "NO_ACTION"):
            self.assertEqual(errors(check_action_and_pairs_alignment(action, [pair])), ["QA-PAIR-02"])


if __name__ == "__main__":
    unittest.main()
