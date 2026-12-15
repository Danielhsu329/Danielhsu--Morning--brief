"""Synthetic paths only. No live data, Git writes or broker calls."""
import json
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import daily_audit as da
import pm_metrics as m
import pm_render
import pm_sources
import pm_week
import pm_settlement as settle
import post_mortem_engine as engine
import validate_brief

FRI = date(2026,12,18)


def matrix():
    return [dict(id=i,prob=p,min=a,max=b,us10y_bps=y,spx_pct=s,tx_night_pts=[-50,50])
            for i,p,a,b,y,s in [
             ("A",.2,None,0,[-15,-10],[1.5,2.2]),("B",.45,.1,.2,[-3,3],[-.3,.6]),
             ("C",.25,.3,.4,[6,10],[-1.4,-.8]),("D",.10,.5,None,[15,40],[-4,-2])]]


def make_lock(day="2026-12-14"):
    h = dict(mode="FORWARD", date=day,
             variant=dict(thesis_id="DEMO-"+day, long_ticker="AAA",short_ticker="BBB",horizon_days=3,expected_dir="UP"),
             event_matrix=dict(event_name="Demo",metric_scope="CORE_MOM",tick=.1,scenarios=matrix(),
                               release_at="2026-12-15T21:30:00+08:00",period="2026-11",series="WPSFD49104",
                               tx_session="2026-12-16",tx_contract="202612"),
             pairs=[dict(pair_id="P1",long="AAA",short="BBB",trigger="LIMIT",entry=1,target=1.25,stop=.90)],
             z_signals={"HYG/LQD":-2},redlines=[{"id":"G1","triggered":True}])
    lock = dict(date=day,audit_hooks=h,sealed_at=day+"T08:30:00+08:00")
    lock["sha256"] = da.digest(lock)
    return lock


def sample():
    days = [FRI-timedelta(days=i) for i in reversed(range(38)) if (FRI-timedelta(days=i)).weekday()<5]
    days = [d.isoformat() for d in days]
    times = [f"{m//60:02}:{m%60:02}" for m in range(570,960,5)]
    daily = {sym:dict.fromkeys(days,100) for sym in ("AAA","BBB","^GSPC","SPY","^TNX")}
    daily["AAA"][days[-2]] = 105
    daily["^GSPC"]["2026-12-15"] = 99
    daily["^TNX"]["2026-12-15"] = 100.09
    intraday = {sym:dict(bars={d:dict.fromkeys(times,100) for d in days},opens=dict.fromkeys(days,100))
                for sym in ("AAA","BBB")}
    for d in days:
        intraday["AAA"]["bars"][d]["09:45"] = 102
    intraday["AAA"]["bars"][days[-5]].update({"10:00":90,"10:05":120})
    return dict(through=str(FRI),as_of="2026-12-19T06:45:00+08:00",daily=daily,intraday=intraday,
                bls={"WPSFD49104":{f"2026-{mon}":{"level":"100","preliminary":True} for mon in (10,11)}},
                tx={"2026-12-16/202612":23},
                z_observations=[dict(at="2026-12-16T08:29:00+08:00",source="test",values={"HYG/LQD":.7})])


def fixture():
    data = dict(locks=[make_lock()],snap=sample(),previous=[],baseline={"active_exposure_cap_pct":65},
                qa=[dict(at="08:00",day="2026-12-14",passed=False,errors=["unit"]),
                    dict(at="08:02",day="2026-12-14",passed=True,errors=[])])
    data["sha256"] = da.digest(data)
    return data


class Metrics(unittest.TestCase):
    def test_atr_boundaries(self):
        for end, direction, status in [(101,"UP","HIT"),(101,"DOWN","MISS"),(99,"UP","MISS"),(99,"DOWN","HIT"),(99.99,"DOWN","NOISE")]:
            self.assertEqual(m.grade_variant(100,end,direction,2)["status"],status)
        self.assertIsNone(m.variant_summary([{"status":"NOISE"}])["hit_rate"])

    def test_invalid_numbers(self):
        for x in (0,None,-1,float("nan"),float("inf"),True):
            self.assertRaises(ValueError,m.grade_variant,100,101,"UP",x)
        self.assertRaises(ValueError,m.grade_variant,100,101,"FLAT",2)
        self.assertRaises(ValueError,m.grade_pair_trade,1,2,1,[1.1])

    def test_calibration(self):
        b = m.grade_event_matrix(matrix(),.2,9,-1.1,2)
        self.assertAlmostEqual(b["rps_score"],(.04+.1225+.01)/3)
        self.assertFalse(b["decoupling_alert"])
        self.assertEqual(list(b["transmission_hit"].values()),[False,False,True])
        for k in (0,.1,.2,.3,.4,.5):
            self.assertIn(m.grade_event_matrix(matrix(),k)["matched_scenario"],"ABCD")

    def test_reverse(self):
        self.assertFalse(m.grade_event_matrix(matrix(),0,5,1.6)["decoupling_alert"])
        self.assertTrue(m.grade_event_matrix(matrix(),0,5.1,1.6)["decoupling_alert"])
        self.assertTrue(m.grade_event_matrix(matrix(),0,-10,-.01)["decoupling_alert"])
        self.assertIsNone(m.grade_event_matrix(matrix(),0)["transmission_hit"]["us10y_bps"])

    def test_rps_extremes(self):
        rows = matrix()
        for r in rows:
            r["prob"] = int(r["id"]=="A")
        self.assertEqual(m.grade_event_matrix(rows,0)["rps_score"],0)
        self.assertEqual(m.grade_event_matrix(rows,.5)["rps_score"],1)

    def test_matrix_rejected(self):
        for key,val in [("min",0),("min",.2),("prob",.5),("prob",-1),("spx_pct",[3,2])]:
            rows = matrix()
            rows[1][key]=val
            self.assertRaises(ValueError,m.grade_event_matrix,rows,.2)
        self.assertRaises(ValueError,m.grade_event_matrix,matrix(),.25)

    def test_path_order(self):
        p=m.grade_pair_trade(10,13,9,[12,9,11.5])
        self.assertEqual(p["mfe_r"],2)
        self.assertEqual(p["post_stop_mfe_r"],1.5)
        self.assertFalse(p["washout_flag"])
        self.assertFalse(m.grade_pair_trade(10,13,9,[12,9])["washout_flag"])
        self.assertTrue(m.grade_pair_trade(10,13,9,[9,12])["washout_flag"])
        p=m.grade_pair_trade(10,13,9,[8,14])
        self.assertEqual((p["realized_r"],p["mae_r"],p["mfe_r"]),(-2,-2,0))
        self.assertEqual(m.grade_pair_trade(10,13,9,[14,8])["status"],"HIT_TP")
        self.assertIsNone(m.grade_pair_trade(10,13,9,[11])["realized_r"])


class Integration(unittest.TestCase):
    def test_forward_handoff(self):
        data=da.read(ROOT/"data/2026-12-15.json")
        data["meta"]["date"]="2026-12-16"
        h=data.pop("audit_hooks")
        e=dict(event_name="Test PPI", metric_scope="CORE_MOM", tick=.1, series="WPSFD49104",
               release_at="2026-12-16T21:30:00+08:00", period="2026-11",
               tx_session="2026-12-17", tx_contract="202701", scenarios=matrix()[:3])
        plan=dict(date="2026-12-16",variant=h["variant"],event_matrix=e,
                  pairs={p["pair_id"]:{"trigger":"LIMIT","ratio_atr14":.05} for p in h["pairs"]})
        anchor={"effective_week":"2026-12-14","pair_stop_atr_multiple":1.5}
        da.bind_forward(data,plan,anchor)
        self.assertEqual([s["prob"] for s in data["audit_hooks"]["event_matrix"]["scenarios"]],[.25,.5,.25])
        data["audit_hooks"]["pairs"][0]["stop"]=2
        self.assertRaises(ValueError,da.verify_hooks,data)
        plan["pairs"]["PAIR-US-01"]["ratio_atr14"]=.5
        self.assertRaises(ValueError,da.bind_forward,data,plan,anchor)

    def test_missing_receipt_and_48h(self):
        s=sample()
        s["z_observations"]=[]
        q=pm_week.discipline([make_lock()],[],s,FRI-timedelta(days=4),FRI)
        self.assertIsNone(q["execution_rate"])
        self.assertIsNone(q["z"]["HYG/LQD"]["rate"])
        s["executions"]={"2026-12-14":{"G1":{"executed":False,"receipt":"tested"}}}
        q=pm_week.discipline([make_lock()],[],s,FRI-timedelta(days=4),FRI)
        self.assertEqual(q["execution_rate"],0)

    def test_chart_timezone_and_cutoff(self):
        start=int(datetime.fromisoformat("2026-12-15T09:30:00-05:00").timestamp())
        raw=json.dumps({"chart":{"result":[{"meta":{"symbol":"AAA"},"timestamp":[start,start+86400],
                       "indicators":{"quote":[{"open":[99,98],"close":[100,101]}]}}]}})
        self.assertEqual(pm_sources.chart(raw,"AAA","1d","2026-12-15"),{"2026-12-15":100})
        self.assertEqual(pm_sources.chart(raw,"AAA","5m","2026-12-15")["bars"],{"2026-12-15":{"09:30":100}})

    def test_final_does_not_rewrite_release(self):
        s=sample()
        for v in s["bls"]["WPSFD49104"].values():
            v["preliminary"]=False
        s["through"]="2026-12-25"
        s["as_of"]="2026-12-26T06:30:00+08:00"
        r=pm_week.settle([make_lock()],[],s,[],{})
        self.assertEqual(len(r["revisions"]),1)
        self.assertFalse(r["events"])
        self.assertFalse(r["alerts"])

    def test_dec15_integrity(self):
        locked = da.checked_lock(da.brief_path(ROOT,da.START))
        self.assertEqual(locked["audit_hooks"]["mode"],"BACKFILL")
        self.assertEqual(validate_brief.validate_brief(da.START),[])
        self.assertEqual(locked["audit_hooks"]["pairs"][0]["entry"],3.29)
        self.assertRaises(ValueError,m.grade_event_matrix,locked["audit_hooks"]["event_matrix"]["scenarios"],
                          0,joint=True,headline=-.1)

    def test_modified_lock(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            data=da.read(ROOT/"data/2026-12-15.json")
            path=root/"data/2026-12-15.json"
            da.write(path,data)
            da.seal(root,data)
            self.assertEqual(da.seal(root,data)["date"],da.START)
            data["meta"]["date"]="2026-12-16"
            da.write(path,data)
            self.assertRaises(ValueError,da.checked_lock,da.brief_path(root,da.START))

    def test_week(self):
        with tempfile.TemporaryDirectory() as td:
            r=engine.run(fixture(),Path(td))
            self.assertEqual(r["variant_summary"]["hit_rate"],1)
            self.assertAlmostEqual(r["pair_summary"]["total_r"],-1)
            self.assertTrue(r["pairs"][0]["washout_flag"])
            self.assertEqual(r["discipline"]["first_pass_rate"],0)
            self.assertEqual(r["discipline"]["repaired_days"],1)
            self.assertEqual(r["discipline"]["missing_receipts"],1)
            self.assertEqual(r["discipline"]["z"]["HYG/LQD"]["rate"],1)
            self.assertEqual(r["event_summary"]["hits"],1)
            self.assertEqual(r["event_summary"]["preliminary"],1)
            self.assertTrue(r["anchor"]["review_regime_and_stock_bond_corr"])
            saved=engine.verified(Path(td)/"inputs.json")
            self.assertEqual(r,engine.run(saved,Path(td)))
            saved["snap"]["daily"]["AAA"]["2026-12-17"]=90
            self.assertRaises(ValueError,engine.run,saved,Path(td))

    def test_not_due_or_not_entered(self):
        hook=make_lock("2026-12-15")["audit_hooks"]
        hook["variant"]["horizon_days"]=5
        self.assertEqual(settle.variant(sample(),hook)["status"],"PENDING")
        p=hook["pairs"][0]
        p.update(entry=.8,stop=.6)
        self.assertEqual(settle.pair(sample(),hook["date"],p)["status"],"NOT_TRIGGERED")

    def test_no_forward_bars(self):
        s=sample()
        s["intraday"]["AAA"]["bars"]["2026-12-14"]={}
        self.assertRaises(ValueError,settle.variant,s,make_lock()["audit_hooks"])

    def test_half_day_needs_both_calendars(self):
        s=sample()
        day = "2026-11-27"
        for sym in ("AAA","BBB"):
            leg = s["intraday"][sym]
            leg["bars"][day] = {t:x for t,x in leg["bars"][day].items() if t < "13:00"}
        s["intraday"]["AAA"]["counts"] = {day:42}
        self.assertRaises(ValueError,settle.samples,s,"AAA","BBB",day)
        s["intraday"]["BBB"]["counts"] = {day:42}
        self.assertEqual(len(settle.samples(s,"AAA","BBB",day)),44)

    def test_first_plan_and_feedback(self):
        data=fixture()
        prev=[]
        for i in (3,2,1):
            prev.append(dict(through=str(FRI-timedelta(days=7*i)),variants=[dict(status="MISS",signed_alpha_pct=-1)],
                             last_trades=[dict(status="HIT_SL",washout_flag=True)],cumulative_return_pct=0))
        r=pm_week.settle([make_lock(),make_lock("2026-12-15")],[],sample(),prev,data["baseline"])
        self.assertEqual(len(r["pairs"]),1)
        self.assertEqual(len(r["events"]),1)
        self.assertEqual(r["anchor"]["pair_stop_atr_multiple"],1.5)
        self.assertEqual(r["anchor"]["active_exposure_cap_pct"],58.5)
        self.assertEqual(data["baseline"]["active_exposure_cap_pct"],65)

    def test_pilot_isolation(self):
        obj=make_lock()
        obj["audit_hooks"]["mode"]="BACKFILL"
        r=pm_week.settle([obj],[],sample(),[],{})
        self.assertEqual(len(r["backfill"]),3)
        self.assertEqual(r["alerts"],[])
        self.assertEqual(r["events"],[])
        self.assertEqual(r["variant_summary"]["n"],0)
        self.assertEqual(r["pair_summary"]["n"],0)

    def test_visual_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            r=engine.run(fixture(),Path(td))
            html=pm_render.render(r,["<script>","two"])
            self.assertIn("&lt;script&gt;",html)
            self.assertIn("目標",html)
            self.assertRaises(ValueError,pm_render.render,r,["one"])
            page=pm_render.embed(html,"<main>original</main>")
            self.assertEqual(page,pm_render.embed(html,page))
            c=pm_render.compute_r_gauge_coords(-4,7,-3,5)
            self.assertEqual((c["bar_width"],c["dot_left"],c["tp_left"]),(100,0,100))

    def test_monthly_release(self):
        raw=json.dumps({"status":"REQUEST_SUCCEEDED","Results":{"series":[{"seriesID":"X","data":[
            dict(year="2025",period="M12",value="100",footnotes=[{}]),
            dict(year="2026",period="M01",value="100.15",footnotes=[{"code":"P"}])]}]}})
        self.assertEqual(pm_sources.monthly(pm_sources.bls(raw,"X"),"2026-01"),(.2,True))

    def test_night(self):
        html="盤後交易時段 2026/12/16<tr>"+"".join("<td>"+s+"</td>" for s in ["TX","202612","1","2","3","4","▼-474"])+"</tr>"
        self.assertEqual(pm_sources.night(html,"2026-12-16","202612"),-474)
        self.assertRaises(ValueError,pm_sources.night,html,"2026-12-15","202612")

    def test_weekend_boundary(self):
        with patch.object(pm_sources,"datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime(2026,12,19,5,59,tzinfo=da.TPE)
            self.assertRaises(ValueError,pm_sources.collect,[],FRI)


if __name__ == "__main__":
    unittest.main()
