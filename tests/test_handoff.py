"""Isolated weekly/daily handoffs. Never publish an anchor into the real workspace."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import daily_audit as da
import daily_handoff as daily
import handoff_io as io
import post_mortem_engine as engine
import precompute_qa
import weekly_handoff as weekly
from handoff_fixtures import baseline
from qa_inputs import BLOCK1, BLOCK3, BLOCK4
from test_brief_qa import fixture
from test_post_mortem import fixture as packet

SUN = datetime.fromisoformat("2026-12-13T18:30:00+08:00")
WED = datetime.fromisoformat("2026-12-16T08:00:00+08:00")
NEXT = SUN+timedelta(days=7)


class Contract(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root/"state"
        self.anchor = self.state/"weekly_anchor.json"
        self.queue = self.state/"daily_exceptions.json"
        self.draft,self.quant,self.plan = fixture()
        self.a = baseline(self.draft,self.plan)
        self.b = baseline(self.draft,self.plan,date(2026,12,21))

    def install(self):
        io.save_weekly_anchor(self.a,root=self.root,now=SUN)

    def observe(self,**kwargs):
        da.write(self.state/"observations/2026-12-16.json",dict(date="2026-12-16",**kwargs))

    def produce(self):
        return daily.policy(self.root,WED,self.quant,emit=True)

    def alert(self,key="CREDIT",value=1):
        return daily.exception(WED,"VOL_CREDIT_SPIKE",key,"test",key,value)

    def upsert(self,row):
        return io.upsert_daily_exception(row,root=self.root,now=WED)

    def review(self):
        obj = packet()
        obj["handoff"] = io.snapshot(self.root,WED)
        obj["sha256"] = engine.checksum(obj)
        return engine.run(obj,self.root/"review")

    def test_schema_and_semantics(self):
        cases = [dict(self.a,free_text="no"),dict(self.a,generated_at="2026-12-13T10:00:00"),
                 dict(self.a,generated_at="2026-02-29T02:00:00+08:00"),dict(self.a,valid_until="2026-12-20"),
                 dict(self.a,week_id="2026-W55"),dict(self.a,hard_triggers=self.a["hard_triggers"]*2)]
        for block,field,v in [("regime_policy","max_equity_exposure_pct",float("nan")),
                              ("post_mortem_overrides","unknown",1),
                              ("post_mortem_overrides","zscore_alert_threshold",2.6)]:
            cases.append(dict(self.a,**{block:dict(self.a[block],**{field:v})}))
        for k,v in [("planned_rr",10),("stop_ratio",4),("short_ticker","AVGO")]:
            cases.append(dict(self.a,active_pairs=[dict(self.a["active_pairs"][0],**{k:v})]))
        bad = deepcopy(self.a)
        bad["regime_policy"]["target_weights_pct"]["defensive_equity"] = 19.99
        for a in cases+[bad]:
            self.assertRaises(ValueError,io.validate_anchor,a)
        self.assertRaises(ValueError,io.save_weekly_anchor,self.a,root=self.root,now=WED)
        self.assertFalse(self.anchor.exists())

    def test_distinct_concurrent_upserts_and_retries(self):
        self.install()
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(self.upsert,[self.alert(f"ID-{i}") for i in range(15)]))
        for n in range(3):
            self.upsert(self.alert("ID-0",n))
        items = da.read(self.queue)["exceptions"]
        self.assertEqual(len(items),15)
        self.assertEqual(next(i for i in items if i["idempotency_key"].endswith("ID-0"))["metric_snapshot"]["observed_value"],2)

    def test_queue_linkage_and_unknown_fields(self):
        self.install()
        before = self.queue.read_bytes()
        row = self.alert()
        bad = dict(row,metric_snapshot=dict(row["metric_snapshot"],custom=3))
        for item in [bad,dict(row,category="QA_GATE_FAILURE"),dict(row,status="CONSUMED"),
                     dict(row,linked_house_view_ids=["HV-Z"]),dict(row,created_at="2026-12-16 08:00:00")]:
            self.assertRaises(ValueError,self.upsert,item)
            self.assertEqual(before,self.queue.read_bytes())
        da.write(self.queue,dict(da.read(self.queue),anchor_id="ANC-2026-W51-v4"))
        self.assertRaises(ValueError,self.produce)

    def test_pair_closed_overlay_and_drift(self):
        self.install()
        old = self.anchor.read_bytes()
        self.observe(positions={"PAIR-TW-02":{"ratio":1.58}})
        for _ in range(3):
            a,view = self.produce()
        q = da.read(self.queue)
        closures = [r for r in q["exceptions"] if r["category"]=="PAIR_CLOSED"]
        self.assertEqual(len(closures),1)
        self.assertCountEqual([r["metric_snapshot"]["metric_name"] for r in q["exceptions"]
                               if r["category"]=="VOL_CREDIT_SPIKE"],["TW_FOREIGN_BUY_RATIO","TW_FOREIGN_TXF_NET_OI"])
        closed = closures[0]
        self.assertEqual(closed["pair_closure"]["realized_r"],-1)
        self.assertRaises(ValueError,self.upsert,dict(closed,pair_closure=dict(closed["pair_closure"],realized_r=2)))
        draft = precompute_qa.precompute(self.draft,self.quant,root=self.root,now=WED)
        data = da.bind_forward(daily.project(draft,self.plan,a,view),self.plan,a)
        self.assertEqual([p["pair_id"] for p in data["audit_hooks"]["pairs"]],["PAIR-US-01"])
        daily.verify_projection(self.root,data,self.quant,WED)
        data["tactical_v2"][BLOCK4].append(self.draft["tactical_v2"][BLOCK4][-1])
        self.assertRaises(ValueError,daily.verify_projection,self.root,data,self.quant,WED)
        tomorrow = WED+timedelta(days=1)
        self.quant["meta"]["fetched_at"] = "2026-12-17 07:30:00"
        self.assertEqual(daily.policy(self.root,tomorrow,self.quant)[1]["closed"],["PAIR-TW-02"])
        self.assertEqual(old,self.anchor.read_bytes())

    def test_stale_or_missing_reduces_only(self):
        for active in (False,True):
            if active:
                self.install()
            now = NEXT+timedelta(days=1) if active else WED
            before = self.anchor.read_bytes() if active else None
            self.quant["meta"]["fetched_at"] = now.strftime("%Y-%m-%d 07:00:00")
            a,view = daily.policy(self.root,now,self.quant,emit=True)
            plan = deepcopy(self.plan)
            data = daily.project(deepcopy(self.draft),plan,a,view)
            tv = data["tactical_v2"]
            self.assertIn("STALE ANCHOR",view["status"])
            self.assertEqual(tv["decision_header"]["action_code"],"HEDGE_REDUCE")
            self.assertEqual(tv[BLOCK4],[])
            self.assertIsNone(plan["event_matrix"])
            self.assertEqual(tv[BLOCK3]["hard_triggers"]["add_risk_gates"],[])
            self.assertEqual(da.read(self.queue)["exceptions"][0]["category"],"QA_GATE_FAILURE")
            self.assertEqual(self.anchor.read_bytes() if self.anchor.exists() else None,before)

    def test_compound_redline_and_threshold(self):
        self.a["hard_triggers"][0]["secondary_condition"] = dict(metric="OAS",operator="GT",threshold=300)
        self.a["post_mortem_overrides"].update(exposure_cap_adj_pct=-10,zscore_alert_threshold=2)
        self.install()
        self.quant["indicators"]["vix_term_structure"].update(vix=30,zscore_60d=1.9)
        self.observe(metrics={"OAS":300})
        a,view = self.produce()
        self.assertFalse(view["reduce_only"])
        self.assertEqual(view["max_equity_exposure_pct"],54)
        self.assertEqual(da.read(self.queue)["exceptions"],[])
        data = precompute_qa.precompute(self.draft,self.quant,root=self.root,now=WED)
        self.assertIn("2σ",data["tactical_v2"][BLOCK1]["summary"])
        self.assertFalse(data["tactical_v2"][BLOCK1]["alerts"][1]["alert_active"])
        self.observe(metrics={"OAS":301})
        self.quant["indicators"]["vix_term_structure"]["zscore_60d"] = 2.0
        self.assertTrue(self.produce()[1]["reduce_only"])
        self.assertCountEqual([i["category"] for i in da.read(self.queue)["exceptions"]],
                              ["HARD_TRIGGER_BREACH","VOL_CREDIT_SPIKE"])

    def test_disabled_event_and_pair_policy(self):
        self.a["event_switches"][0]["enable_payoff_matrix"] = False
        self.install()
        a,view = self.produce()
        daily.project(self.draft,self.plan,a,view)
        self.assertEqual(self.draft["tactical_v2"][BLOCK3]["payoff_matrix"],[])
        self.assertIsNone(self.plan["event_matrix"])
        self.draft["tactical_v2"][BLOCK4][0]["entry_ratio"] = 42
        self.assertRaises(ValueError,daily.project,self.draft,self.plan,a,view)

    def test_urgent_agenda_replay_and_replacement(self):
        self.install()
        self.observe(positions={"PAIR-TW-02":{"ratio":1.86}},falsifications=[
            dict(house_view_id="HV-B",metric="FCF",value=-5,operator="LT",threshold=0)])
        self.produce()
        report = self.review()
        self.assertEqual(report["agenda"]["house_views"][0]["house_view_id"],"HV-B")
        html = (self.root/"review/weekly.html").read_text(encoding="utf-8")
        self.assertLess(html.index("本週強制議程"),html.index('class="pm-kpi-grid"'))
        self.assertTrue((self.root/"review/weekly_feedback.json").exists())
        self.assertFalse((self.root/"review/weekly_anchor.json").exists())
        candidates = [dict(pair=dict(self.b["active_pairs"][0],pair_id="PAIR-US-0"+str(i),long_ticker="TEST"+str(i)),
                           wins=w,trades=n) for i,w,n in [(3,8,20),(4,9,10),(5,7,9)]]
        new = weekly.finalize(self.b,report,candidates,"REVIEW-51",root=self.root,now=NEXT)
        self.assertEqual(new["active_pairs"][-1]["pair_id"],"PAIR-US-04")
        self.assertEqual(da.read(self.queue)["exceptions"],[])
        archived = self.root/"archive/handoff/2026-W51"
        self.assertTrue(all(i["status"]=="CONSUMED" and i["consumed_in_weekly_id"]=="REVIEW-51"
                            for i in da.read(archived/"daily_exceptions.json")["exceptions"]))
        self.assertEqual(da.read(archived/"weekly_anchor.json"),self.a)
        again = engine.run(engine.verified(self.root/"review/inputs.json"),self.root/"replay")
        self.assertEqual(again,report)

    def test_late_exception_is_not_silently_consumed(self):
        self.install()
        report = self.review()
        self.upsert(self.alert())
        self.assertRaises(ValueError,weekly.finalize,self.b,report,[],"W51",root=self.root,now=NEXT)
        self.assertEqual(da.read(self.anchor),self.a)

    def test_crash_fences_and_resumes_without_losing_a_new_exception(self):
        self.install()
        self.upsert(self.alert())
        original = io.write
        def stop(path,obj):
            if path==self.anchor:
                raise OSError("simulated interruption")
            original(path,obj)
        with patch.object(io,"write",stop):
            self.assertRaises(OSError,io.save_weekly_anchor,self.b,root=self.root,now=NEXT)
        self.assertRaises(ValueError,self.produce)
        io.save_weekly_anchor(self.b,root=self.root,now=NEXT)
        monday = NEXT+timedelta(days=1)
        io.upsert_daily_exception(daily.exception(monday,"QA_GATE_FAILURE","TEST","test","n",1),root=self.root,now=monday)
        io.save_weekly_anchor(self.b,root=self.root,now=NEXT)
        self.assertEqual(len(da.read(self.queue)["exceptions"]),1)
