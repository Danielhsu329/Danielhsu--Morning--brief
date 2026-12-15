"""Only synthetic market data and temporary publication roots."""
from datetime import date, datetime, timedelta, timezone
import json
import statistics
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import backfill_tw_chips as chips
import daily_audit as da
import daily_handoff as daily
import fetch_quant_metrics as fetch
import fetch_us_hf_metrics as us
import handoff_io as io
import run_daily_brief as runner
from handoff_fixtures import baseline
from qa_inputs import BLOCK4
from test_brief_qa import fixture,chip_history
from weekly_handoff import agenda

NOW = datetime.fromisoformat("2026-12-16T08:05:00+08:00")
DAY = NOW.date()
SESSION = "2026-12-14"


def seed(root):
    draft,q,plan = fixture()
    anchor = baseline(draft,plan)
    anchor["house_view_watch"][0]["house_view_id"] = "HV-AI-CREDIT-SPREAD"
    anchor["hard_triggers"].append(dict(trigger_id="TRG-HYGLQD-Z18",metric="HYG_LQD_20D_ZSCORE",
        operator="LTE",threshold=-1.8,action_directive="credit alert",severity="WARNING"))
    io.save_weekly_anchor(anchor,root=root,now=NOW.replace(day=13))
    for sym,x in {"^TNX":4.86,"HYG":80,"LQD":100,"^VIX":20,"^VIX3M":19}.items():
        q["regular_closes"][sym] = dict(date=SESSION,close=x)
    ind = q["indicators"]
    ind["vix_term_structure"].update(vix3m=19,ratio=1.053,zscore_60d=.8)
    ind["stock_bond_corr"] = dict(date=SESSION,spy_vs_10y_yield_20d=.52,spy_vs_10y_yield_60d=.3,
                                   spy_vs_tlt_price_20d=-.41,spy_vs_tlt_price_60d=-.19)
    ind["credit_pulse_hyg_lqd"].update(ratio=.8,zscore_20d=-1.86,zscore_60d=-2.15,
                                        ma20=.81,vs_ma20_pct=-1.23,chg_20d_pct=-.5)
    for sym in ("spy","qqq"):
        ind[sym+"_atm_straddle"]["expiry"] = DAY.isoformat()
    draft["tactical_v2"][BLOCK4][0].update(current_ratio=42,reward_risk_ratio=87)
    da.write(root/"inputs/daily_narrative_20261216.json",dict(draft=draft,plan=plan))
    da.write(root/"data/manifest.json",dict(latest=SESSION,dates=[SESSION]))
    da.write(root/"data/quant_latest.json",q)
    da.write(root/"data/tw_chip_zscore_latest.json",q["tw_chips"])
    rows = chip_history(date.fromisoformat(SESSION))
    chips.save_history(root/"data/tw_chip_history.csv",{date.fromisoformat(r["date"]):r for r in rows})
    da.write(root/"index.html","previous edition")
    return q


class DailyBrief(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.q = seed(self.root)
        self.anchor = self.root/"state/weekly_anchor.json"
        self.queue = self.root/"state/daily_exceptions.json"
        self.quant = self.root/"data/quant_latest.json"
        self.narrative = self.root/"inputs/daily_narrative_20261216.json"
        self.before = self.files()

    def files(self):
        return {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob("*") if p.is_file()
                and p.relative_to(self.root).parts[0] not in ("staging","logs")}

    def run_day(self,preview=False,now=NOW):
        return runner.run_daily_pipeline(now.date(),preview,True,root=self.root,now=now)

    def test_six_stages_source_dates_and_visibility(self):
        preview = self.run_day(True)
        self.assertEqual(preview["status"],"DRY_RUN_PASSED")
        self.assertEqual(preview["min_dte"],0)
        self.assertEqual(self.files(),self.before)
        published = self.run_day()
        self.assertEqual(published["status"],"PUBLISHED")
        self.assertEqual(len(published["stage_timings_sec"]),6)
        self.assertEqual(self.anchor.read_bytes(),self.before[Path("state/weekly_anchor.json")])
        state = io.snapshot(self.root,NOW)
        rows = {r["idempotency_key"]:r for r in state["queue"]["exceptions"]}
        review = agenda(state)
        for n,z in [(20,-1.86),(60,-2.15)]:
            key = f"{SESSION}__VOL_CREDIT_SPIKE__HYG_LQD_{n}D_ZSCORE"
            item = rows[key]
            self.assertEqual(item["created_at"],io.timestamp(NOW))
            self.assertEqual(item["date"],SESSION)
            self.assertEqual(item["metric_snapshot"]["observed_value"],z)
            self.assertEqual(item["metric_snapshot"]["threshold_value"],-1.5)
            self.assertEqual(item["linked_house_view_ids"],["HV-AI-CREDIT-SPREAD"])
            self.assertEqual(item["linked_trigger_id"],"TRG-HYGLQD-Z18" if n==20 else None)
            self.assertEqual(item["severity"],"HIGH" if n==20 else "CRITICAL")
            self.assertEqual(key in review["urgent"],n==60)
        self.assertIn(SESSION+"__VOL_CREDIT_SPIKE__VIX_VIX3M_RATIO",review["urgent"])
        brief = da.read(self.root/"data/briefs/brief_20261216.json")
        self.assertEqual(brief,da.read(self.root/"data/latest.json"))
        self.assertEqual(da.checked_lock(da.brief_path(self.root,str(DAY)))["brief_sha256"],da.digest(brief))
        pair = brief["tactical_v2"][BLOCK4][0]
        self.assertEqual(pair["current_ratio"],round(348.12/98.6,6))
        self.assertEqual(pair["planned_rr"],3.11)
        for path in ("archive/20261216.html","archive/daily/20261216.html","index.html"):
            html = (self.root/path).read_text(encoding="utf-8")
            self.assertIn("60D 結構性",html)
            self.assertIn("20D 高頻",html)
        self.assertEqual(len(list((self.root/"data/audit/qa").glob("*.json"))),1)
        old = self.files()
        with self.assertRaisesRegex(ValueError,"already sealed"):
            self.run_day()
        self.assertEqual(self.files(),old)

    def test_cli_offline(self):
        r = subprocess.run([sys.executable,"-X","utf8",str(ROOT/"scripts/run_daily_brief.py"),
             "--root",str(self.root),"--brief-date",str(DAY),"--skip-fetch","--dry-run"],
             capture_output=True,encoding="utf-8",cwd=self.root)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"],"DRY_RUN_PASSED")
        self.assertEqual(self.files(),self.before)

    def test_qa_rejection_before_publication(self):
        story = da.read(self.narrative)
        story["draft"]["tactical_v2"]["decision_header"]["event_fundamental_delta"]["accounting_audit"]["total_rev_usd_bn"]=220.9
        da.write(self.narrative,story)
        with self.assertRaisesRegex(ValueError,"EARN_10X_CAP"):
            self.run_day()
        self.assertEqual([r["category"] for r in da.read(self.queue)["exceptions"]],["QA_GATE_FAILURE"])
        log = json.loads((self.root/"logs/qa_audit_log.jsonl").read_text(encoding="utf-8"))
        self.assertIn("EARN_10X_CAP",log["error_rules"])
        self.assertEqual(log["error_count"],len(log["errors"]))
        self.assertEqual((self.root/"index.html").read_bytes(),self.before[Path("index.html")])
        self.assertFalse(da.brief_path(self.root,str(DAY)).exists())
        self.assertEqual(len(list((self.root/"data/audit/qa").glob("*.json"))),1)

    def test_no_event_enforces_two_days(self):
        anchor = da.read(self.anchor)
        anchor["event_switches"] = []
        da.write(self.anchor,anchor)
        with self.assertRaisesRegex(ValueError,"ineligible option"):
            self.run_day(True)
        for sym in ("spy","qqq"):
            self.q["indicators"][sym+"_atm_straddle"]["expiry"] = "2026-12-18"
        da.write(self.quant,self.q)
        info = self.run_day(True)
        self.assertEqual(info["min_dte"],2)
        data = da.read(Path(info["staging"])/"brief_20261216.json")
        self.assertIsNone(data["audit_hooks"]["event_matrix"])

    def test_tracked_stop_and_missing_quote(self):
        del self.q["regular_closes"]["3017.TW"]
        da.write(self.quant,self.q)
        with self.assertRaises((KeyError,ValueError)):
            self.run_day(True)
        self.q["regular_closes"]["3017.TW"] = dict(date=SESSION,close=1.58*1395)
        da.write(self.quant,self.q)
        info = self.run_day()
        rows = [r for r in da.read(self.queue)["exceptions"] if r["category"]=="PAIR_CLOSED"]
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["pair_closure"]["realized_r"],-1)
        self.assertEqual(info["status"],"PUBLISHED")
        data = da.read(self.root/"data/latest.json")
        self.assertEqual([p["pair_id"] for p in data["audit_hooks"]["pairs"]],["PAIR-US-01"])
        self.assertEqual(len(da.read(self.anchor)["active_pairs"]),2)

    def test_repeated_close_and_future_date(self):
        payload = us.project(self.q,DAY,1.5,0)
        for n in (0,1):
            q = daily.emit_credit_exceptions(payload,1.5,root=self.root,now=NOW+timedelta(days=n))
            self.assertEqual(len(q["exceptions"]),2)
        keys = [r["idempotency_key"] for r in q["exceptions"]]
        self.assertTrue(all(k.startswith(SESSION) for k in keys))
        before = self.queue.read_bytes()
        payload["zscore_metrics"][-1]["as_of_date"] = "2026-12-19"
        with self.assertRaises(ValueError):
            daily.emit_credit_exceptions(payload,1.5,root=self.root,now=NOW)
        self.assertEqual(self.queue.read_bytes(),before)

    def test_tw_oi_alerts_do_not_collide(self):
        metrics = self.q["tw_chips"]["zscore_metrics"]
        for m in metrics[1:]:
            m.update(z_score=2.3,alert_active=True)
        daily.policy(self.root,NOW,self.q,emit=True)
        rows = da.read(self.queue)["exceptions"]
        keys = {r["idempotency_key"] for r in rows}
        for name in ("TW_FOREIGN_TXF_NET_OI","TW_FOREIGN_TXF_OI_CHG"):
            self.assertIn(f"{SESSION}__VOL_CREDIT_SPIKE__{name}",keys)

    def test_no_partial_publish(self):
        original = da.write
        def fail(path,obj,**kw):
            if path==self.root/"index.html":
                raise OSError("simulated failure")
            original(path,obj,**kw)
        with patch.object(da,"write",side_effect=fail):
            with self.assertRaisesRegex(OSError,"simulated failure"):
                self.run_day()
        retained = {p:v for p,v in self.files().items() if not str(p.as_posix()).startswith("data/audit/qa")}
        self.assertEqual(retained,self.before)

    def test_window_sample_guard_and_option_expiry(self):
        record = self.q["indicators"]["credit_pulse_hyg_lqd"]
        record.update(sample_days=59,zscore_20d=1.82)
        metrics = fetch.credit_metrics(record,1.5)
        self.assertEqual(len(metrics),1)
        r = daily.emit_credit_exceptions(dict(zscore_metrics=metrics),1.5,root=self.root,now=NOW)
        self.assertEqual(r["exceptions"][0]["metric_snapshot"]["threshold_value"],1.5)
        start = int(datetime(2026,12,16,tzinfo=timezone.utc).timestamp())
        chain = {"expirationDates":[start,start+86400,start+2*86400]}
        self.assertEqual(fetch.choose_expiry(chain,DAY,0),start)
        self.assertEqual(fetch.choose_expiry(chain,DAY,2),start+2*86400)

    def test_reject_overlapping_run(self):
        with io.file_lock(self.root/"staging/.daily_brief.lock"):
            with self.assertRaises(OSError):
                self.run_day()
        self.assertEqual(self.files(),self.before)

    def test_stale_anchor_in_preview(self):
        future = NOW.replace(day=21)
        story = da.read(self.narrative)
        story["draft"]["meta"]["date"] = story["plan"]["date"] = "2026-12-21"
        da.write(self.root/"inputs/daily_narrative_20261221.json",story)
        self.q["meta"]["fetched_at"] = future.isoformat()
        for sym in ("spy","qqq"):
            self.q["indicators"][sym+"_atm_straddle"]["expiry"] = "2026-12-23"
        da.write(self.quant,self.q)
        result = self.run_day(True,now=future)
        self.assertTrue(result["is_stale_anchor"] and result["reduce_only"])
        staged = Path(result["staging"])
        self.assertEqual(da.read(staged/"brief_20261221.json")["audit_hooks"]["pairs"],[])
        self.assertTrue(any(r["idempotency_key"].endswith("STALE_ANCHOR")
                            for r in da.read(staged/"pending_exceptions.json")))
        self.assertEqual(self.queue.read_bytes(),self.before[Path("state/daily_exceptions.json")])

    def test_invalid_credit_date_cancels_batch(self):
        payload = us.project(self.q,DAY,1.5,0)
        payload["zscore_metrics"][1]["as_of_date"] = None
        with self.assertRaisesRegex(ValueError,"source trading date"):
            daily.emit_credit_exceptions(payload,1.5,root=self.root,now=NOW)
        self.assertEqual(self.files(),self.before)

    def test_qa_result_cannot_be_swapped_before_publish(self):
        render = runner.render
        def modified(root,stage,*args):
            render(root,stage,*args)
            da.write(stage/"data/latest.json",{"other":"edition"})
        with patch.object(runner,"render",side_effect=modified):
            with self.assertRaisesRegex(ValueError,"changed after QA"):
                self.run_day()
        self.assertEqual(self.queue.read_bytes(),self.before[Path("state/daily_exceptions.json")])
        self.assertFalse(da.brief_path(self.root,str(DAY)).exists())
        self.assertEqual((self.root/"index.html").read_bytes(),self.before[Path("index.html")])

    def test_no_lost_concurrent_change(self):
        render = runner.render
        late = daily.exception(NOW,"QA_GATE_FAILURE","CHECK","late","error_count",1)
        def modified(*args):
            render(*args)
            io.upsert_daily_exception(late,root=self.root,now=NOW)
        with patch.object(runner,"render",side_effect=modified):
            with self.assertRaisesRegex(ValueError,"changed during staging"):
                self.run_day()
        self.assertEqual(da.read(self.queue)["exceptions"],[late])
        self.assertEqual((self.root/"index.html").read_bytes(),self.before[Path("index.html")])

    def test_collector_recomputes_aligned_windows(self):
        days = [(DAY-timedelta(days=i)).isoformat() for i in range(66,1,-1)]
        quotes = {"HYG":[(d,80+i/10) for i,d in enumerate(days)],
                  "LQD":[(d,100) for d in days if d!=days[-3]]}
        def series(sym,*args):
            return quotes.get(sym,[])
        with patch.object(fetch,"refresh",return_value=(self.q["tw_chips"],[])), \
                patch.object(fetch,"fetch_total_tx_oi",return_value={}), \
                patch.object(fetch,"fetch_yahoo_series",side_effect=series), \
                patch.object(fetch,"fetch_yahoo_forward_atm_straddle",return_value=None) as straddle:
            q = fetch.collect(self.root/"collected",now=NOW,min_dte=2)
        self.assertEqual([call.kwargs["min_dte"] for call in straddle.call_args_list],[2,2])
        aligned = [v/100 for d,v in quotes["HYG"] if d!=days[-3]]
        credit = q["indicators"]["credit_pulse_hyg_lqd"]
        for n in (20,60):
            window = aligned[-n:]
            expected = round((window[-1]-statistics.mean(window))/statistics.stdev(window),2)
            self.assertEqual(credit[f"zscore_{n}d"],expected)
        self.assertNotEqual(credit["zscore_20d"],credit["zscore_60d"])

    def test_normalized_keys_never_silently_merge(self):
        self.assertEqual(io.build_idempotency_key(SESSION," vol_credit_spike "," hyg/lqd 20d zscore "),
                         SESSION+"__VOL_CREDIT_SPIKE__HYG_LQD_20D_ZSCORE")
        for value in ("2026-02-30","20261214"):
            with self.assertRaises(ValueError):
                io.build_idempotency_key(value,"VOL_CREDIT_SPIKE","X")
        first = daily.exception(NOW,"VOL_CREDIT_SPIKE","X","A","ABC/DEF",1)
        second = daily.exception(NOW,"VOL_CREDIT_SPIKE","X","B","ABC DEF",2)
        io.upsert_daily_exception(first,root=self.root,now=NOW)
        before = self.queue.read_bytes()
        with self.assertRaisesRegex(ValueError,"冪等鍵碰撞阻斷"):
            io.upsert_daily_exception(second,root=self.root,now=NOW)
        self.assertEqual(self.queue.read_bytes(),before)


if __name__=="__main__":
    unittest.main(verbosity=2)
