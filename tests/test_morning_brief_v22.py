"""Morning Brief v2.2 tests: Card A tile 3 guardrail, Block 03 tiers, Block 04 anti-drift bands, validate_brief_v22."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from allocation_tier import GateSnapshot, PairSetup, evaluate_allocation_tier, evaluate_pair_setup
from foreign_intent_sbl import (DailyFlowRecord, detect_rebalance_event, evaluate_spot_sbl_tile,
                                render_tile3_html)
from validate_brief import validate_brief_v22


class TestSpotSblRebalanceGuard(unittest.TestCase):
    def test_detect_rebalance_default_and_custom_calendar(self):
        self.assertEqual(detect_rebalance_event(date(2026, 12, 18)), "富時調整日")
        self.assertEqual(detect_rebalance_event(date(2026, 5, 29)), "MSCI調整日")
        self.assertIsNone(detect_rebalance_event(date(2026, 12, 17)))
        custom = {date(2026, 5, 28): "MSCI調整日"}
        self.assertEqual(detect_rebalance_event(date(2026, 5, 28), custom), "MSCI調整日")

    def test_ftse_rebalance_blocks_false_green(self):
        records = [
            DailyFlowRecord(date(2026, 12, 11), +42.0, 4100.0, 1286.4),
            DailyFlowRecord(date(2026, 12, 14), -95.0, 4200.0, 1288.0),
            DailyFlowRecord(date(2026, 12, 15), -80.0, 4100.0, 1290.5),
            DailyFlowRecord(date(2026, 12, 16), -65.0, 4000.0, 1291.2),
            DailyFlowRecord(date(2026, 12, 17), -146.7, 4400.0, 1286.4),
            DailyFlowRecord(date(2026, 12, 18), +207.7, 6100.0, 1280.0),
        ]
        res = evaluate_spot_sbl_tile(records)
        self.assertEqual(res.rebalance_tag, "富時調整日")
        self.assertAlmostEqual(res.spot_flow_5d_pct, -0.79, places=2)
        self.assertAlmostEqual(res.spot_flow_ex_rebal_pct, -2.32, places=2)
        self.assertEqual((res.spot_score, res.sbl_score), (1, 0))
        self.assertEqual(res.css_class, "is-amber")
        self.assertEqual(res.verdict, "調整日失真")
        self.assertIn("剔除調整 -2.32%", res.meta_text)
        html = render_tile3_html(res)
        self.assertIn("富時調整日", html)
        self.assertNotIn("\ufffd", html)

    def test_genuine_recovery_green(self):
        records = [
            DailyFlowRecord(date(2026, 12, 4), +10.0, 4000.0, 1300.0),
            DailyFlowRecord(date(2026, 12, 7), +60.0, 4100.0, 1295.0),
            DailyFlowRecord(date(2026, 12, 8), +85.0, 4200.0, 1290.0),
            DailyFlowRecord(date(2026, 12, 9), +40.0, 4000.0, 1288.0),
            DailyFlowRecord(date(2026, 12, 10), +90.0, 4300.0, 1282.0),
            DailyFlowRecord(date(2026, 12, 11), +55.0, 4100.0, 1275.0),
        ]
        res = evaluate_spot_sbl_tile(records)
        self.assertIsNone(res.rebalance_tag)
        self.assertEqual((res.spot_score, res.sbl_score, res.css_class, res.verdict),
                         (0, 0, "is-green", "反手回補"))

    def test_double_sell_red(self):
        records = [
            DailyFlowRecord(date(2026, 12, 4), +10.0, 4000.0, 1200.0),
            DailyFlowRecord(date(2026, 12, 7), -120.0, 4000.0, 1210.0),
            DailyFlowRecord(date(2026, 12, 8), -150.0, 4100.0, 1225.0),
            DailyFlowRecord(date(2026, 12, 9), -180.0, 4200.0, 1238.0),
            DailyFlowRecord(date(2026, 12, 10), -210.0, 4300.0, 1245.0),
            DailyFlowRecord(date(2026, 12, 11), -190.0, 4200.0, 1255.0),
        ]
        res = evaluate_spot_sbl_tile(records)
        self.assertEqual((res.spot_score, res.sbl_score, res.css_class, res.verdict),
                         (2, 2, "is-red", "股借雙殺"))


class TestAllocationTiers(unittest.TestCase):
    def test_tier_transitions(self):
        cases = [
            (GateSnapshot(True, True, True, True, False), "HEDGE", 15, False, 0),
            (GateSnapshot(False, True, False, False, False), "ROTATE_ONLY", 25, True, 2),
            (GateSnapshot(False, True, True, False, False), "SCALE_IN", 35, True, 1),
            (GateSnapshot(True, True, True, False, True), "ROTATE_ONLY", 25, True, 0),
            (GateSnapshot(True, True, True, False, False), "FULL_ADD", 45, True, 0),
        ]
        for snap, tier, cap, rotate, missing in cases:
            with self.subTest(tier=tier, snap=snap):
                d = evaluate_allocation_tier(snap)
                self.assertEqual((d.tier, d.ai_cap_pct, d.allow_internal_rotation, d.missing_gates),
                                 (tier, cap, rotate, missing))


class TestPairAntiDrift(unittest.TestCase):
    def tier(self, us10y=False, hyg=True, flow=False, stop=False):
        return evaluate_allocation_tier(GateSnapshot(us10y, hyg, flow, stop, False))

    def rev(self, close, recent):
        return PairSetup("PAIR-TW-02", "reversion", close, 1.650, 1.680, 1.720, 0.100, recent)

    def test_reversion_anchor_does_not_drift(self):
        t = self.tier()
        r1 = evaluate_pair_setup(self.rev(1.585, [1.648, 1.620, 1.585]), t)
        r2 = evaluate_pair_setup(self.rev(1.615, [1.620, 1.585, 1.615]), t)
        for r in (r1, r2):
            self.assertEqual((r.entry_low, r.entry_high, r.anchor_entry, r.stop, r.target, r.planned_rr),
                             (1.570, 1.640, 1.605, 1.530, 1.775, 2.27))
        self.assertTrue(r1.is_in_zone and not r1.is_stabilized)
        self.assertEqual(r1.css_class, "is-amber")
        self.assertIn("等止穩", r1.action_status)
        self.assertTrue(r2.is_stabilized)
        self.assertEqual(r2.css_class, "is-green")
        self.assertIn("開放艙內換股", r2.action_status)

    def test_scale_in_executes_and_hedge_locks(self):
        setup = self.rev(1.615, [1.620, 1.585, 1.615])
        up = evaluate_pair_setup(setup, self.tier(flow=True))
        self.assertIn("達標執行", up.action_status)
        hedge = evaluate_pair_setup(setup, self.tier(stop=True))
        self.assertEqual(hedge.css_class, "is-red")
        self.assertIn("避險紅線鎖定", hedge.action_status)

    def test_below_stop(self):
        r = evaluate_pair_setup(self.rev(1.520, [1.590, 1.550, 1.520]), self.tier())
        self.assertEqual(r.css_class, "is-red")
        self.assertIn("跌破失效線", r.action_status)

    def test_trend_overheated_vs_pullback(self):
        t = self.tier()
        hot = evaluate_pair_setup(PairSetup("PAIR-US-01", "trend", 3.450, 3.300, 3.150, 3.050, 0.220,
                                            [3.320, 3.390, 3.450]), t)
        self.assertEqual(hot.css_class, "is-muted")
        self.assertIn("過熱不追", hot.action_status)
        ok = evaluate_pair_setup(PairSetup("PAIR-US-01", "trend", 3.240, 3.300, 3.150, 3.050, 0.220,
                                           [3.310, 3.260, 3.240]), t)
        self.assertEqual((ok.entry_low, ok.entry_high, ok.anchor_entry, ok.planned_rr),
                         (3.150, 3.300, 3.225, 2.22))
        self.assertEqual(ok.css_class, "is-green")


def valid_payload():
    brief = {
        "block1": {"vix_ratio": 0.941, "tsm_adr_premium_pct": 11.08},
        "block2": {"vix_ratio": 0.941, "tsm_adr_premium_pct": 11.08, "spx_rv20_pct": 22.5,
                   "sox_rv20_pct": 42.0, "has_rv20_extreme_note": False},
        "block3": {"vix_ratio": 0.941, "tier": "ROTATE_ONLY", "missing_gates": 2},
        "pairs": [{"id": "PAIR-TW-02", "close_ratio": 1.566, "entry_low": 1.532, "entry_high": 1.617,
                   "anchor_entry": 1.575, "anchor_source": "stat_band", "planned_rr": 2.23}],
    }
    html = ('<section id="sec-block2"><span class="fi-badge is-amber">● 高防禦避險（1 紅 3 綠）</span></section>'
            '<section id="sec-block4"><span class="pair-badge is-amber">進入區間・等止穩</span>'
            '<span class="pair-lock-sub">總倉位加碼鎖定（缺 2 項 Block 03 結構門檻）</span></section>')
    return brief, html


class TestValidateBriefV22(unittest.TestCase):
    def test_valid_passes(self):
        rep = validate_brief_v22(*valid_payload())
        self.assertEqual((rep.errors, rep.warnings), ([], []))

    def test_rejects_ufffd(self):
        b, h = valid_payload()
        rep = validate_brief_v22(b, h.replace("高防禦避險", "\ufffd 高防禦避險"))
        self.assertTrue(any("U+FFFD" in e for e in rep.errors))

    def test_rejects_vix_mismatch(self):
        b, h = valid_payload()
        b["block1"]["vix_ratio"] = 0.857
        self.assertTrue(any("VIX" in e for e in validate_brief_v22(b, h).errors))

    def test_rejects_adr_mismatch(self):
        b, h = valid_payload()
        b["block2"]["tsm_adr_premium_pct"] = 10.61
        self.assertTrue(any("ADR" in e for e in validate_brief_v22(b, h).errors))

    def test_rejects_close_anchor(self):
        b, h = valid_payload()
        b["pairs"][0].update(anchor_entry=1.566, anchor_source="close")
        self.assertTrue(any("PAIR-TW-02" in e and "收盤" in e for e in validate_brief_v22(b, h).errors))

    def test_rejects_anchor_outside_zone(self):
        b, h = valid_payload()
        b["pairs"][0]["anchor_entry"] = 1.700
        self.assertTrue(any("超出進場區間" in e for e in validate_brief_v22(b, h).errors))

    def test_rejects_hedge_with_green_pair(self):
        b, _ = valid_payload()
        b["block3"]["tier"] = "HEDGE"
        h = ('<span class="pair-badge is-green">開放艙內換股（AI ≤ 25%）</span>'
             '<span class="pair-lock-sub">總倉位加碼鎖定（缺 2 項 Block 03 結構門檻）</span>')
        self.assertTrue(any("HEDGE" in e for e in validate_brief_v22(b, h).errors))

    def test_rejects_missing_gate_count_mismatch(self):
        b, h = valid_payload()
        b["block3"]["missing_gates"] = 1
        self.assertTrue(any("缺" in e for e in validate_brief_v22(b, h).errors))

    def test_low_rr_warns(self):
        b, h = valid_payload()
        b["pairs"][0]["planned_rr"] = 1.8
        rep = validate_brief_v22(b, h)
        self.assertEqual(rep.errors, [])
        self.assertTrue(any("R/R" in w for w in rep.warnings))

    def test_rv20_warning_and_note_clears_it(self):
        b, h = valid_payload()
        b["block2"]["sox_rv20_pct"] = 93.63
        rep = validate_brief_v22(b, h)
        self.assertEqual(rep.errors, [])
        self.assertTrue(any("RV20" in w for w in rep.warnings))
        b["block2"]["has_rv20_extreme_note"] = True
        self.assertEqual(validate_brief_v22(b, h).warnings, [])


if __name__ == "__main__":
    unittest.main()
