"""Run the real Sunday workflow in temporary directories, with synthetic market paths."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import daily_audit as da
import handoff_io as io
import post_mortem_engine as engine
import run_weekly_pipeline as pipeline
from rollover_week import run_rollover
from test_post_mortem import sample

SUN = datetime.fromisoformat("2026-12-20T20:30:00+08:00")
FIX = ROOT/"tests/fixtures/2026-W51/state"


def evidence(root,anchor):
    day = "2026-12-14"
    variant = dict(thesis_id="TEST",long_ticker="AAA",short_ticker="BBB",expected_dir="UP",
                   horizon_days=3,proxy_type="ratio",entry_basis="PUBLICATION_CLOSE")
    h = dict(date=day,mode="FORWARD",variant=variant,weekly_anchor=anchor,event_matrix=None,
             pairs=[],z_signals={"HYG/LQD":-2},redlines=[])
    tv = dict(block1_anomalies_and_zscores={"alerts":[dict(metric="HYG/LQD",zscore=-2)]},
              block4_relative_value_pairs=[],
              block3_event_payoff_and_hard_triggers=dict(payoff_matrix=[],hard_triggers=dict(
                  add_risk_gates=[],stop_hedge_gates=[])))
    data = dict(meta=dict(date=day),audit_hooks=h,tactical_v2=tv)
    da.write(root/"data"/(day+".json"),data)
    lock = dict(date=day,audit_hooks=h,brief_sha256=da.digest(data),sealed_at=day+"T08:30:00+08:00")
    da.write(da.brief_path(root,day),dict(lock,sha256=da.digest(lock)))
    packet = dict(locks=[lock | {"sha256":da.digest(lock)}],snap=sample(),qa=[],previous=[],baseline={},
                  handoff=io.snapshot(root,SUN))
    packet["sha256"] = engine.checksum(packet)
    engine.run(packet,root/"post_mortem_runs/2026-12-18")


class Sunday(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root/"state"
        self.archive = self.root/"archive/handoff/2026-W51"
        self.latest = self.root/"archive/weekly/latest.html"
        self.dated = self.latest.with_name("20261220.html")
        self.old = da.read(FIX/"weekly_anchor.json")
        self.queue = da.read(FIX/"daily_exceptions.json")
        io.save_weekly_anchor(self.old,root=self.root,now=datetime.fromisoformat(self.old["generated_at"]))
        da.write(self.state/"daily_exceptions.json",self.queue)
        self.new = deepcopy(self.old)
        self.new.update(week_id="2026-W52",anchor_id="ANC-2026-W52-v1",valid_from="2026-12-21",
                        valid_until="2026-12-25",event_switches=[],generated_at=io.timestamp(SUN))
        self.new["house_view_watch"][1]["current_status"] = "INTACT"
        self.new["regime_policy"]["stance_note"] = "<script>never()</script> 週報"
        self.draft = self.root/"inputs/weekly_strategy_draft_2026-W52.json"
        da.write(self.draft,self.new)
        da.write(self.latest,"previous\r\n")
        evidence(self.root,self.old)
        self.frozen = self.root/"post_mortem_runs/2026-12-18"
        self.before = self.files()

    def files(self):
        return {p.relative_to(self.root):p.read_bytes() for folder in (self.state,self.root/"archive")
                for p in folder.rglob("*") if p.is_file()}

    def run_week(self,preview=False,**options):
        return pipeline.run_pipeline(SUN.date(),dry_run=preview,root=self.root,now=SUN,**options)

    def standalone(self,**options):
        return run_rollover(self.draft,root=self.root,now=SUN,**options)

    def log(self):
        return [json.loads(line) for line in (self.root/"logs/weekly_pipeline_history.jsonl")
                .read_text(encoding="utf-8").splitlines()]

    def test_preview_then_commit(self):
        preview = self.run_week(True)
        self.assertEqual(preview["status"],"DRY_RUN_PASSED")
        self.assertEqual(len(preview["stage_timings_sec"]),5)
        self.assertEqual(self.files(),self.before)
        staged = Path(preview["staging"])
        planned = da.read(staged/"rollover_preview.json")
        self.assertEqual(planned["manifest"]["newly_consumed_count"],3)
        result = self.run_week()
        self.assertEqual(result["status"],"COMMITTED")
        self.assertEqual(len(result["stage_timings_sec"]),6)
        self.assertEqual(result["scores_sha256"],da.read(self.frozen/"scores.json")["sha256"])
        self.assertEqual(self.dated.read_bytes(),self.latest.read_bytes())
        self.assertEqual(self.dated.read_bytes(),(staged/"weekly_20261220.html").read_bytes())
        html = self.latest.read_text(encoding="utf-8")
        self.assertIn("ORCL 單季 CapEx",html)
        self.assertIn("&lt;script&gt;",html)
        self.assertNotIn("<script>never()",html)
        self.assertEqual(html.count('id="sec-post-mortem"'),1)
        self.assertEqual(da.read(self.archive/"weekly_anchor.json"),self.old)
        self.assertEqual(da.read(self.archive/"rollover_manifest.json"),planned["manifest"])
        closed = da.read(self.archive/"daily_exceptions.json")
        self.assertEqual([i["consumed_in_weekly_id"] for i in closed["exceptions"]],["WEEKLY-20261220"]*3)
        self.assertTrue(all(i["status"]=="CONSUMED" for i in closed["exceptions"]))
        state = io.snapshot(self.root,SUN)
        self.assertEqual(state["queue"]["exceptions"],[])
        self.assertEqual(state["queue"]["anchor_id"],"ANC-2026-W52-v1")
        self.assertEqual([x["pair_id"] for x in state["anchor"]["active_pairs"]],["PAIR-US-01"])
        self.assertEqual(state["anchor"]["house_view_watch"][1]["current_status"],"WATCH")
        self.assertEqual(state["anchor"]["post_mortem_overrides"]["zscore_alert_threshold"],2.0)
        self.assertEqual(self.log(),[preview,result])
        after = self.files()
        with self.assertRaises(ValueError):
            self.run_week()
        self.assertEqual(self.files(),after)

    def test_cli_preview_and_nonzero_failure(self):
        def invoke(script,*args):
            return subprocess.run([sys.executable,"-X","utf8",str(ROOT/"scripts"/script),"--root",
                                   str(self.root),"--dry-run",*args],cwd=self.root,capture_output=True,encoding="utf-8")
        r = invoke("rollover_week.py","--new-anchor",str(self.draft))
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)["next_queue_size"],0)
        r = invoke("run_weekly_pipeline.py","--week-date","2026-12-20")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(json.loads(r.stdout)["status"],"DRY_RUN_PASSED")
        r = invoke("run_weekly_pipeline.py","--week-date","2026-12-21")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual(self.files(),self.before)

    def test_standalone_archive_and_dismissals(self):
        self.queue["exceptions"][0]["status"] = "DISMISSED"
        da.write(self.state/"daily_exceptions.json",self.queue)
        self.standalone()
        manifest = da.read(self.archive/"rollover_manifest.json")
        self.assertEqual(manifest["previously_settled_count"],1)
        self.assertEqual(len(manifest["consumed_idempotency_keys"]),2)
        self.assertEqual(da.read(self.archive/"daily_exceptions.json")["exceptions"][0],self.queue["exceptions"][0])
        self.assertFalse(self.dated.exists())
        with self.assertRaises(ValueError):
            self.standalone(force=True)

    def test_bootstrap_read_only_and_no_date_override(self):
        empty = self.root/"empty"
        run_rollover(self.draft,root=empty,dry_run=True)
        self.assertFalse(empty.exists())
        with self.assertRaises(ValueError):
            run_rollover(self.draft,root=empty,now=SUN.replace(day=19),force=True)
        run_rollover(self.draft,root=empty,now=SUN)
        self.assertEqual(io.snapshot(empty,SUN)["anchor"],self.new)
        self.assertFalse((empty/"archive").exists())

    def test_archive_conflict_and_safe_version(self):
        path = self.archive/"weekly_anchor.json"
        da.write(path,{"legacy":True})
        before = self.files()
        with self.assertRaises(FileExistsError):
            self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"5-preview")
        self.assertEqual(self.files(),before)
        self.run_week(force_rollover=True)
        self.assertEqual(da.read(path),{"legacy":True})
        self.assertEqual(len(list(self.archive.glob("*/rollover_manifest.json"))),1)

    def test_reject_malformed_or_overlapping_anchor(self):
        for field in ("weights","rr","date"):
            bad = deepcopy(self.new)
            if field=="weights":
                bad["regime_policy"]["target_weights_pct"]["defensive_equity"] -= .01
            elif field=="rr":
                bad["active_pairs"][0]["planned_rr"] = 3.57
            else:
                bad = self.old
            da.write(self.draft,bad)
            with self.assertRaises(ValueError):
                self.standalone(dry_run=True,force=True)
            self.assertEqual(self.files(),self.before)

    def test_gate_failures_no_publication(self):
        with patch.object(pipeline,"render_weekly_report_html",side_effect=ValueError("invalid template")):
            with self.assertRaises(ValueError):
                self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"4-html")
        self.draft.unlink()
        with self.assertRaises(FileNotFoundError):
            self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"3-anchor")
        self.run_week(True,carry_forward=True)
        (self.frozen/"scores.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"2-post-mortem")
        self.assertEqual(self.files(),self.before)

    def test_source_errors_and_unsealed_changes_block(self):
        packet = engine.verified(self.frozen/"inputs.json")
        packet["snap"]["errors"] = {"series":"not available"}
        packet["sha256"] = engine.checksum(packet)
        other = self.root/"incomplete"
        engine.run(packet,other)
        with self.assertRaisesRegex(ValueError,"incomplete independent"):
            self.run_week(frozen_dir=other)
        self.queue["exceptions"][0]["summary"] = "late correction"
        da.write(self.state/"daily_exceptions.json",self.queue)
        before = self.files()
        with self.assertRaisesRegex(ValueError,"Saturday freeze"):
            self.run_week()
        self.assertEqual(self.files(),before)

    def test_changed_staging_or_live_state_after_preview(self):
        original = pipeline.run_rollover
        for what in ("html","anchor","state"):
            def change(path,*args,**kw):
                result = original(path,*args,**kw)
                if kw["dry_run"]:
                    if what=="state":
                        queue = deepcopy(self.queue)
                        queue["exceptions"][1]["summary"] = "late correction"
                        da.write(self.state/"daily_exceptions.json",queue)
                    elif what=="anchor":
                        da.write(path,self.new)
                    else:
                        da.write(path.parent/"weekly_20261220.html","changed")
                return result
            with patch.object(pipeline,"run_rollover",side_effect=change):
                with self.assertRaises(ValueError):
                    self.run_week()
            self.assertEqual(self.log()[-1]["failed_stage"],"6-commit")
            self.assertFalse(self.dated.exists())
            self.assertEqual(da.read(self.state/"weekly_anchor.json"),self.old)
        self.assertEqual(da.read(self.state/"daily_exceptions.json")["exceptions"][1]["summary"],"late correction")

    def test_write_failures_rollback_every_boundary(self):
        original = io.write
        for target in [self.archive/"daily_exceptions.json",self.archive/"rollover_manifest.json",
                       self.dated,self.latest,self.state/"weekly_anchor.json",self.state/"daily_exceptions.json"]:
            def fail(path,doc):
                if path==target:
                    raise OSError("simulated write failure")
                original(path,doc)
            with self.subTest(path=target), patch.object(io,"write",side_effect=fail):
                with self.assertRaisesRegex(OSError,"simulated"):
                    self.run_week()
                self.assertEqual(self.files(),self.before)
        self.run_week()

    def test_process_death_recovery(self):
        original = io.write
        def crash(path,doc):
            if path==self.state/"daily_exceptions.json":
                raise SystemExit(91)
            original(path,doc)
        with patch.object(io,"write",side_effect=crash):
            with self.assertRaises(SystemExit):
                self.run_week()
        with self.assertRaisesRegex(ValueError,"interrupted"):
            io.snapshot(self.root,SUN)
        self.assertEqual(self.run_week()["status"],"RECOVERED")
        self.assertEqual(io.snapshot(self.root,SUN)["queue"]["exceptions"],[])
        self.assertEqual(self.dated.read_bytes(),self.latest.read_bytes())

    def test_busy_lock_and_missing_queue(self):
        with io.file_lock(self.root/"staging/.weekly_pipeline.lock"):
            with self.assertRaises(OSError):
                self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"lock")
        (self.state/"daily_exceptions.json").unlink()
        with self.assertRaisesRegex(ValueError,"missing exception"):
            self.run_week()
        self.assertEqual(self.log()[-1]["failed_stage"],"1-preflight")
        self.assertFalse(self.dated.exists())

    def test_html_integrity(self):
        for token in ("{{ note }}","{% block %}","unclosed }}","NaN","None","","<!-- only -->"):
            html = "".join(f'<section id="{s}">{token}</section>' for s in
                           ("sec-post-mortem","sec-fundamentals","sec-next-anchor"))
            with self.assertRaises(ValueError):
                pipeline.check_html(" "*200+html+"</html>")

    def test_feedback_applied_once_and_candidate_recalculated(self):
        scores = engine.verified(self.frozen/"scores.json")
        scores["rolling"].update(complete=True,hit_rate=.39)
        scores["anchor"]["pair_stop_atr_multiple"] = 1.5
        scores["sha256"] = engine.checksum(scores)
        draft = deepcopy(self.new)
        draft["active_pairs"][0]["planned_rr"] = 8
        da.write(self.draft,draft)
        replacement = dict(draft["active_pairs"][1],pair_id="PAIR-TW-03",long_ticker="TEST.TW")
        da.write(self.root/"inputs/pair_candidates_2026-W52.json",[dict(pair=replacement,wins=3,trades=4)])
        new = pipeline.build_candidate(self.root,SUN.date(),scores)
        self.assertEqual(new["regime_policy"]["max_equity_exposure_pct"],65)
        self.assertEqual(new["post_mortem_overrides"]["exposure_cap_adj_pct"],-10)
        self.assertEqual([p["planned_rr"] for p in new["active_pairs"]],[3.56,1.87])
        self.assertTrue(all(p["stop_mode"]=="ATR_1_5X" for p in new["active_pairs"]))
        self.assertEqual(new["active_pairs"][1]["pair_id"],"PAIR-TW-03")
        self.assertEqual(new,pipeline.build_candidate(self.root,SUN.date(),scores))

    def test_standalone_restores_old_state_on_error(self):
        original = io.write
        def fail(path,doc):
            if path==self.state/"daily_exceptions.json":
                raise OSError("queue error")
            original(path,doc)
        with patch.object(io,"write",side_effect=fail):
            with self.assertRaisesRegex(OSError,"queue error"):
                self.standalone()
        self.assertEqual(self.files(),self.before)

    def test_score_substitution_and_wrong_clock(self):
        with self.assertRaisesRegex(ValueError,"today"):
            pipeline.run_pipeline(SUN.date(),root=self.root,now=SUN.replace(day=19))
        path = self.frozen/"scores.json"
        fake = engine.verified(path)
        fake["rolling"].update(complete=True,hit_rate=.01)
        fake["sha256"] = engine.checksum(fake)
        da.write(path,fake)
        with self.assertRaisesRegex(ValueError,"deterministic replay"):
            self.run_week()
        self.assertEqual(self.files(),self.before)


if __name__=="__main__":
    unittest.main(verbosity=2)
