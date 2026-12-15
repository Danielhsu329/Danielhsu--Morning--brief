"""Replay W51 in temporary state. Never install test closures in the live queue."""
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import daily_audit as da
import daily_handoff as daily
import handoff_io as io
import post_mortem_engine as engine
from weekly_handoff import agenda
from qa_inputs import BLOCK1, BLOCK3, BLOCK4

FIXTURES = ROOT / "tests/fixtures/2026-W51/state"
TUE = datetime.fromisoformat("2026-12-15T07:36:00+08:00")
# Controlled test observations only. The credit rule uses a 20-day window.
METRICS = {"US10Y_YIELD_PCT": 4.8, "TWII_CLOSE": 37000,
           "TW_MARGIN_MAINT_RATIO_PCT": 150, "HYG_LQD_20D_ZSCORE": -1.86}


class HandoffW51(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.anchor = da.read(FIXTURES / "weekly_anchor.json")
        self.queue = da.read(FIXTURES / "daily_exceptions.json")
        io.save_weekly_anchor(self.anchor, root=self.root,
                              now=datetime.fromisoformat(self.anchor["generated_at"]))
        io.validate_queue(self.queue, self.anchor)
        for item in self.queue["exceptions"]:
            io.upsert_daily_exception(item, root=self.root, now=datetime.fromisoformat(item["created_at"]))

    def project(self, now=TUE, metrics=METRICS, indicators=None):
        day = now.date().isoformat()
        da.write(self.root / "state/observations" / (day + ".json"), dict(date=day, metrics=metrics))
        quant = dict(meta=dict(fetched_at=now.isoformat()), indicators=indicators or {})
        anchor, view = daily.policy(self.root, now, quant, emit=False)
        rows = [dict(id=p["pair_id"], long_leg=p["long_ticker"], short_leg=p["short_ticker"],
                     entry_ratio=p["entry_ratio"], stop_ratio=p["stop_ratio"], target_ratio=p["target_ratio"])
                for p in self.anchor["active_pairs"]]
        gates = dict(stop_hedge_gates=[], add_risk_gates=[])
        tv = {"decision_header": {"action_code": "ADD_RISK"}, BLOCK1: {"alerts": []},
              BLOCK3: dict(hard_triggers=gates, payoff_matrix=[]), BLOCK4: rows}
        plan = dict(pairs={"PAIR-US-01": {"trigger": "LIMIT"}, "PAIR-TW-02": {"trigger": "OPEN"}},
                    event_matrix=dict(event_name="US_Nov_Core_PPI_MoM", metric_scope="CORE_MOM",
                                      release_at="2026-12-15T21:30:00+08:00"))
        daily.project(dict(meta=dict(date=day), tactical_v2=tv), plan, anchor, view)
        return view, tv

    def test_01_schema_and_binding(self):
        """兩份 Schema、三筆異常與 W51 基準綁定"""
        self.assertEqual(self.anchor["anchor_id"], "ANC-2026-W51-v1")
        self.assertEqual(len(self.queue["exceptions"]), 3)
        self.assertEqual(io.snapshot(self.root, TUE), dict(anchor=self.anchor, queue=self.queue))
        with self.assertRaises(ValueError):
            io.validate_queue(dict(self.queue, anchor_id="ANC-2026-W51-v2"), self.anchor)

    def test_02_weights_and_rr(self):
        """權重 100.0% 與兩組 R/R 3.56、1.87"""
        weights = self.anchor["regime_policy"]["target_weights_pct"]
        self.assertEqual(sum(Decimal(str(v)) for v in weights.values()), Decimal("100.0"))
        ratios = {}
        for p in self.anchor["active_pairs"]:
            stop, entry, target = (Decimal(str(p[k])) for k in ("stop_ratio", "entry_ratio", "target_ratio"))
            self.assertTrue(stop < entry < target)
            rr = ((target - entry) / (entry - stop)).quantize(Decimal("0.01"))
            self.assertEqual(rr, Decimal(str(p["planned_rr"])))
            ratios[p["pair_id"]] = rr
        self.assertEqual(ratios, {"PAIR-US-01": Decimal("3.56"), "PAIR-TW-02": Decimal("1.87")})

    def test_03_stale_anchor(self):
        """有效期包含週一與週五，過期後只減不加"""
        for day, stale in [(13, True), (14, False), (15, False), (18, False), (19, True), (21, True)]:
            with self.subTest(day=day):
                self.assertEqual(io.load_active_anchor(date(2026, 12, day), self.root), (self.anchor, stale))
        view, tv = self.project(TUE.replace(day=21))
        self.assertTrue(view["stale"] and view["reduce_only"])
        self.assertEqual(tv["decision_header"]["action_code"], "HEDGE_REDUCE")
        self.assertEqual(tv[BLOCK4], [])

    def test_04_upsert(self):
        """同鍵重試更新至 -1.92σ，維持三筆且不改寫範例"""
        expected = deepcopy(self.queue)
        credit = expected["exceptions"][0]
        self.assertEqual(credit["metric_snapshot"]["observed_value"], -1.86)
        credit["metric_snapshot"].update(observed_value=-1.92, z_score=-1.92)
        credit["summary"] = credit["summary"].replace("-1.86σ", "-1.92σ")
        expected["last_updated"] = io.timestamp(TUE)
        for _ in range(2):
            io.upsert_daily_exception(credit, root=self.root, now=TUE)
            self.assertEqual(io.snapshot(self.root, TUE)["queue"], expected)
        self.assertEqual(da.read(FIXTURES / "daily_exceptions.json"), self.queue)

    def test_05_pair_overlay(self):
        """模擬停損只移除 PAIR-TW-02，原始週基準保留兩組"""
        view, tv = self.project()
        self.assertFalse(view["reduce_only"])
        self.assertEqual(view["closed"], ["PAIR-TW-02"])
        self.assertEqual([r["id"] for r in tv[BLOCK4]], ["PAIR-US-01"])
        self.assertEqual([s["indicator"] for s in view["stops"] if s["triggered"]], ["TRG-HYGLQD-Z18"])
        self.assertEqual(io.snapshot(self.root, TUE), dict(anchor=self.anchor, queue=self.queue))
        # Without the simulated closure the same policy leaves both pairs eligible.
        open_only = [i for i in self.queue["exceptions"] if i["category"] != "PAIR_CLOSED"]
        da.write(self.root / "state/daily_exceptions.json", dict(self.queue, exceptions=open_only))
        view, tv = self.project()
        self.assertEqual(view["closed"], [])
        self.assertCountEqual([r["id"] for r in tv[BLOCK4]], ["PAIR-US-01", "PAIR-TW-02"])

    def test_06_missing_credit_window(self):
        """60 日信用 Z 值不能補 20 日紅線缺值"""
        metrics = {k: v for k, v in METRICS.items() if k != "HYG_LQD_20D_ZSCORE"}
        indicators = {"credit_pulse_hyg_lqd": dict(date="2026-12-15", ratio=0.8, sample_days=60, zscore_60d=-1.86)}
        view, tv = self.project(metrics=metrics, indicators=indicators)
        self.assertFalse(view["stale"])
        self.assertTrue(view["reduce_only"])
        self.assertEqual(tv[BLOCK4], [])

    def test_07_weekly_review(self):
        """ORCL 觸發置頂紅框，模擬結案不計績效"""
        packet = dict(locks=[], qa=[], snap=dict(through="2026-12-18"), previous=[], baseline={},
                      handoff=io.snapshot(self.root, TUE))
        packet["sha256"] = engine.checksum(packet)
        dest = self.root / "review"
        report = engine.run(packet, dest)
        agenda = report["agenda"]
        self.assertEqual(agenda["urgent"], ["2026-12-15__EARNINGS_FALSIFICATION__ORCL"])
        self.assertEqual(agenda["house_views"][0]["house_view_id"], "HV-AI-CREDIT-SPREAD")
        self.assertTrue(report["anchor"]["review_regime_and_stock_bond_corr"])
        audit = da.read(ROOT / "data/2026-12-15.json")["tactical_v2"]["decision_header"][
            "event_fundamental_delta"]["accounting_audit"]
        self.assertEqual((audit["ticker"], audit["total_rev_usd_bn"]), ("ORCL", 22.09))
        orcl = agenda["items"][0]
        self.assertEqual(orcl["metric_snapshot"]["observed_value"], audit["fcf_usd_bn"])
        self.assertIn(f'單季營收 ${audit["total_rev_usd_bn"]:.2f}B', orcl["summary"])
        html = (dest / "weekly.html").read_text(encoding="utf-8")
        banner = html.split('<div class="pm-alert-banner">', 1)[1].split("</div>", 1)[0]
        self.assertIn(orcl["summary"], banner)
        self.assertLess(html.index(banner), html.index('class="pm-kpi-grid"'))
        self.assertEqual(agenda["closed"], ["PAIR-TW-02"])
        self.assertEqual(report["pair_summary"]["n"], 0)
        self.assertIsNone(report["pair_summary"]["total_r"])

    def test_08_reject_inconsistent_closure(self):
        """停損重算為 -1R，拒絕錯誤 R 並保留原檔"""
        item = deepcopy(self.queue["exceptions"][2])
        closure = item["pair_closure"]
        self.assertEqual(closure, dict(pair_id="PAIR-TW-02", close_reason="HIT_SL",
                                       exit_ratio=1.58, realized_r=-1.0))
        obs = dict(date=item["date"], positions={"PAIR-TW-02": {"ratio": 1.58}})
        rows = daily.observed_exceptions(self.root, TUE, self.anchor, io.empty_queue(self.anchor, TUE), obs)
        self.assertEqual([r["pair_closure"] for r in rows], [closure])
        closure["realized_r"] = 1.0
        with self.assertRaises(ValueError):
            io.upsert_daily_exception(item, root=self.root, now=TUE)
        self.assertEqual(io.snapshot(self.root, TUE)["queue"], self.queue)

    def emit_credit(self, z):
        da.write(self.root / "state/observations/2026-12-15.json", dict(date="2026-12-15", metrics=METRICS))
        batch = dict(meta=dict(fetched_at=TUE.isoformat()), indicators={
            "credit_pulse_hyg_lqd": dict(date="2026-12-15", ratio=0.8, sample_days=60, zscore_60d=z)})
        daily.policy(self.root, TUE, batch, emit=True)

    def test_09_credit_windows_in_either_order(self):
        """20 日與 60 日訊號不論寫入順序都各留一筆，重跑只更新同期間"""
        original, *others = self.queue["exceptions"]
        for first in ("20D", "60D"):
            with self.subTest(first=first):
                da.write(self.root / "state/daily_exceptions.json", dict(self.queue, exceptions=others))
                if first == "20D":
                    io.upsert_daily_exception(original, root=self.root, now=TUE)
                self.emit_credit(-1.61)
                if first == "60D":
                    io.upsert_daily_exception(original, root=self.root, now=TUE)
                self.emit_credit(-1.73)
                state = io.snapshot(self.root, TUE)
                spikes = [r for r in agenda(state)["items"] if r["category"] == "VOL_CREDIT_SPIKE"]
                self.assertEqual(len(spikes), 2)
                self.assertIn(original, spikes)
                longer = next(r for r in spikes if r != original)
                self.assertEqual(longer["idempotency_key"], "2026-12-15__VOL_CREDIT_SPIKE__HYG_LQD_60D_ZSCORE")
                self.assertEqual(longer["metric_snapshot"]["z_score"], -1.73)
                self.assertEqual(longer["metric_snapshot"]["observed_value"], -1.73)
                self.assertEqual(longer["metric_snapshot"]["unit"], "sigma")
                self.assertEqual(longer["severity"], "CRITICAL")
                self.assertTrue(longer["requires_regime_review"])
                self.assertIn(longer["idempotency_key"], agenda(state)["urgent"])
                self.assertNotIn(original["idempotency_key"], agenda(state)["urgent"])
                self.assertEqual(len(state["queue"]["exceptions"]), 5)  # Three fixtures, 60D and one redline
                revised = deepcopy(original)
                revised["metric_snapshot"].update(observed_value=-1.92, z_score=-1.92)
                revised["summary"] = revised["summary"].replace("-1.86σ", "-1.92σ")
                updated = io.upsert_daily_exception(revised, root=self.root, now=TUE)
                self.assertCountEqual([r for r in updated["exceptions"] if r["category"] == "VOL_CREDIT_SPIKE"],
                                      [revised, longer])

    def test_10_legacy_credit_key(self):
        """同期間重試才升級舊鍵，新增 20 日訊號不覆蓋或重開已撤銷的 60 日紀錄"""
        original = self.queue["exceptions"][0]
        legacy = daily.exception(TUE, "VOL_CREDIT_SPIKE", "HYG_LQD", "previous", "HYG_LQD", 0.8,
                                 threshold=1.5, z=-1.65, unit="ratio")
        path = self.root / "state/daily_exceptions.json"
        da.write(path, dict(self.queue, exceptions=[legacy]))
        self.emit_credit(-1.72)
        for _ in range(2):
            updated = io.upsert_daily_exception(original, root=self.root, now=TUE)
        spikes = [r for r in updated["exceptions"] if r["category"] == "VOL_CREDIT_SPIKE"]
        self.assertEqual(len(spikes), 2)
        by_key = {r["idempotency_key"]: r for r in spikes}
        key = legacy["idempotency_key"] + "_60D_ZSCORE"
        self.assertEqual(by_key[key]["metric_snapshot"]["z_score"], -1.72)
        self.assertEqual(by_key[original["idempotency_key"]]["metric_snapshot"], original["metric_snapshot"])
        by_key[key]["status"] = "DISMISSED"
        da.write(path, updated)
        with self.assertRaisesRegex(ValueError, "cannot reopen"):
            self.emit_credit(-2.0)
        self.assertEqual(da.read(path), updated)

    def test_11_mismatched_credit_key(self):
        """拒絕把 20 日指標寫到 60 日鍵，原檔保持不變"""
        credit = self.queue["exceptions"][0]
        wrong = dict(credit, idempotency_key=credit["idempotency_key"].replace("20D", "60D"))
        with self.assertRaisesRegex(ValueError, "冪等鍵碰撞阻斷"):
            io.upsert_daily_exception(wrong, root=self.root, now=TUE)
        self.assertEqual(io.snapshot(self.root, TUE)["queue"], self.queue)

    def test_12_metric_collision_rejects_entire_batch(self):
        """跨指標碰撞一律中止，整批不落盤"""
        credit = self.queue["exceptions"][0]
        structural = deepcopy(credit)
        structural.update(idempotency_key=io.build_idempotency_key("2026-12-15","VOL_CREDIT_SPIKE",
                          "HYG_LQD_60D_ZSCORE"),severity="CRITICAL",requires_regime_review=True)
        structural["metric_snapshot"].update(metric_name="HYG_LQD_60D_ZSCORE",observed_value=-2.15,z_score=-2.15)
        after = io.upsert_daily_exception(structural,root=self.root,now=TUE)
        self.assertEqual(len(after["exceptions"]),4)
        path = self.root/"state/daily_exceptions.json"
        before = path.read_bytes()
        wrong = dict(structural,idempotency_key=credit["idempotency_key"])
        with self.assertRaisesRegex(ValueError,"冪等鍵碰撞阻斷"):
            io.upsert_daily_exception(wrong,root=self.root,now=TUE)
        new = daily.exception(TUE,"QA_GATE_FAILURE","GATE","retry","errors",1)
        conflict = dict(new,metric_snapshot=dict(new["metric_snapshot"],metric_name="warnings"))
        with self.assertRaisesRegex(ValueError,"冪等鍵碰撞阻斷"):
            io.upsert(self.root/"state",self.anchor,after,[new,conflict],TUE)
        self.assertEqual(path.read_bytes(),before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
