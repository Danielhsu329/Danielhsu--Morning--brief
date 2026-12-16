"""Publication-gate and post-mortem integration, offline only."""
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import date, datetime, timedelta
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/"scripts"), str(ROOT)]
import build_v2_html
import daily_audit as da
import pm_week
import post_mortem_engine as engine
import prepare_brief
import publish_brief
import validate_brief as validator
import backfill_tw_chips as chips
import handoff_io
import daily_handoff
from handoff_fixtures import baseline
from brief_qa import run_v2_qa_gate
from precompute_qa import precompute
from qa_inputs import BLOCK1, BLOCK2, BLOCK3, BLOCK4, inputs_for, prepare_chips
from qa_audit import read_attempts, record_attempt


def buggy():
    sample_buggy_brief = {
        "appendix_spot_prices": {"AVGO": 364.84, "ORCL": 98.60, "3017.TW": 1.674, "6669.TW": 1.0},
        "earnings_popups": [{
            "ticker": "ORCL", "sector": "CLOUD",
            "revenue_bn": 220.9, "consensus_revenue_bn": 213.2,
            "capex_bn": 31.0, "fcf_bn": -24.4,
            "key_segment_revenue_bn": 10.0, "prev_quarter_revenue_bn": 16.0,
        }],
        "pairs": [
            {
                "pair_id": "PAIR-TW-02", "long_ticker": "3017.TW", "short_ticker": "6669.TW",
                "current_ratio": 1.674, "entry_ratio": 1.674,
                "target_ratio": 1.850, "stop_ratio": 1.580, "planned_rr": 3.0,
            },
            {
                "pair_id": "PAIR-US-01", "long_ticker": "AVGO", "short_ticker": "ORCL",
                "current_ratio": 3.531, "entry_ratio": 3.280,
                "target_ratio": 3.850, "stop_ratio": 3.120, "planned_rr": 2.6,
            },
        ],
        "event_matrix": {
            "event_name": "US_Nov_PPI", "metric_scope": "",
            "display_title": "12/15 美國 11 月 PPI 情境矩陣",
            "scenarios": [
                {"id": "A", "prob": 0.20, "min_val": -99, "max_val": 0.0, "trigger_label": "MoM <= 0.0%"},
                {"id": "B", "prob": 0.80, "min_val": 0.1, "max_val": 99,  "trigger_label": "MoM >= +0.1%"},
            ],
        },
        "atm_straddles": [{
            "underlying": "SPY", "spot_price": 698.46, "strike": 697.0,
            "call_price": 5.20, "put_price": 2.94,
            "straddle_price": 8.13, "implied_move_pct": 1.16,
        }],
        "zscore_metrics": [{
            "metric_name": "TW_FOREIGN_BUY_RATIO", "sample_days": 13,
            "z_score": 1.73, "alert_active": True,
        }],
        "stock_yield_corr": {
            "pair": "SPY_VS_US10Y_YIELD", "value": 0.52, "label": "股債正相關",
        },
    }
    return sample_buggy_brief


def codes(data):
    return [i.rule_id for i in run_v2_qa_gate(data)[1]]


def chip_history(end):
    return [chips.make_row(end-timedelta(days=64-i),100000,i*10,0,i-1000) for i in range(65)]


def fixture():
    data = da.read(ROOT/"data/2026-12-15.json")
    e = inputs_for(data)
    hooks = data.pop("audit_hooks")
    tv, meta = data["tactical_v2"],data["meta"]
    meta["date"] = "2026-12-16"
    tv[BLOCK1]["alerts"] = [r for r in tv[BLOCK1]["alerts"] if r["z_window"] != "結構警戒"]
    prices, n = e["spot_prices"],e["sample_days"]
    # Build an unsigned forward candidate. The source backfill predates the v2.1 fields.
    prices.update({"TSM":323.20, "2330.TW":2050.0})
    adr = next(r for r in tv[BLOCK1]["alerts"] if "TSM ADR" in r["metric"])
    adr.update(adr_usd=323.20, tw2330_close=2050.0, implied_twd=2135.71, premium_pct=4.18,
               current_display="+4.18% (折合 NT$2,135.71)", signal="溢價 +4.18%")
    for p in tv[BLOCK4]:
        p.update(execution_mode="CONDITIONAL_LIMIT", trade_execution="門檻觸發後才評估限價，確認借券。")
    gate = tv[BLOCK3]["hard_triggers"]["add_risk_gates"][-1]
    data["taiwan_market_and_bottom_checklist"]["spot_and_futures"]["foreign_txf_rollover"] = {
        "next_contract":"2027-01", "next_net_oi":-80000}
    gate.update(foreign_oi_threshold=-75000, rule="新倉淨部位 > -75,000 口", met=False,
                current="-80,000 口",distance="未觸發")
    for row in data["taiwan_market_and_bottom_checklist"]["bottom_signals"]:
        if "外資期貨" in row["signal"]:
            row.update(target_gate="新倉淨空單 < 75,000 口")
    us, tw = meta["us_trade_date"],meta["tw_trade_date"]
    ind = {k:dict(sample_days=v,date=tw if k.startswith("pair_tw") else us) for k,v in n.items()}
    data["taiwan_market_and_bottom_checklist"]["spot_and_futures"]["usd_twd_source"] = "synthetic-fx"
    ind["tsm_adr_premium"].update(fx_source="synthetic-fx", usdtwd=33.04, zscore_60d=adr["zscore"])
    ind["vix_term_structure"]["vix"] = 20
    sessions = chip_history(date.fromisoformat(tw))
    snapshot = chips.summarize(sessions,datetime.fromisoformat("2026-12-16T08:00:00+08:00"))
    prepare_chips(data,snapshot)
    ind["tw_flow_normalized"] = chips.normalized_flows(snapshot,{})
    im = tv[BLOCK2]["implied_move"]
    for sym in ("spy","qqq"):
        ind[sym+"_atm_straddle"] = dict(symbol=sym.upper(),strike=im[sym+"_strike"],
                                        call_mid=im[sym+"_call_mid"],put_mid=im[sym+"_put_mid"])
    quant = dict(meta=dict(fetched_at="2026-12-16 08:01:00"),indicators=ind,tw_chips=snapshot,
                 regular_closes={k:dict(date=tw if k.endswith(".TW") else us,close=p) for k,p in prices.items()})
    event = hooks["event_matrix"]
    event.update(metric_scope="CORE_MOM",series="WPSFD49104",release_at="2026-12-16T21:30:00+08:00",
                 tx_session="2026-12-17",tx_contract="202701")
    for sc in event["scenarios"]:
        sc.update(spx_pct=[-1,1],tx_night_pts=[-50,50])
    plan = dict(date=meta["date"],event_matrix=event,variant=hooks["variant"],
                pairs={p["pair_id"]:{"trigger":"LIMIT"} for p in hooks["pairs"]})
    return data,quant,plan


class Rules(unittest.TestCase):
    def test_original_five_failures(self):
        b = buggy()
        orig = deepcopy(b)
        passed, findings = run_v2_qa_gate(b)
        self.assertFalse(passed)
        self.assertEqual(b,orig)
        self.assertEqual(len(findings),13)
        self.assertEqual(sum(i.severity=="ERROR" for i in findings),9)
        self.assertEqual(codes(b).count("PAIR_RR_MISMATCH"),2)
        self.assertTrue({"EARN_10X_CAP","EARN_CFO_MARGIN","EARN_QOQ_JUMP","PAIR_RATIO_MISMATCH",
                         "EVT_SCOPE_MISSING","STRADDLE_SUM_ERR","STRADDLE_ASYMMETRY",
                         "ZSCORE_TINY_N","TERM_CORR_LABEL"}.issubset(codes(b)))

    def test_nested_five_failures(self):
        d, q, plan = fixture()
        q["indicators"]["pair_us_avgo_orcl"]["sample_days"] = 13
        data = da.bind_forward(precompute(d,q),plan)
        t = data["tactical_v2"]
        t["decision_header"]["event_fundamental_delta"]["accounting_audit"]["total_rev_usd_bn"] = 220.9
        t[BLOCK2]["implied_move"]["spy_straddle_usd"] = 7.72
        t[BLOCK3]["payoff_matrix"][1]["scenario"] = "情境 B｜MoM 0.1 to 0.2%"
        t[BLOCK4][0].update(current_ratio=3.7, long_price=364.82, reward_risk_ratio=2.6)
        self.assertTrue({"EARN_10X_CAP","PAIR_RATIO_MISMATCH","PAIR_SPOT_MISMATCH","PAIR_RR_MISMATCH",
                         "EVT_SCOPE_UNDISPLAYED","STRADDLE_SUM_ERR","ZSCORE_TINY_N"}.issubset(codes(data)))

    def test_earnings_limits(self):
        row = dict(revenue_bn=200,market_cap_bn=640,fcf_bn=10,capex_bn=6,consensus_revenue_bn=120)
        data = dict(earnings_popups=[row])
        self.assertFalse(codes(data))
        row.update(market_cap_bn=639,fcf_bn=9.9,consensus_revenue_bn=100)
        self.assertCountEqual(codes(data),["EARN_PS_SANITY","EARN_CFO_MARGIN","EARN_CONS_GAP"])
        for invalid in (True,float("inf"),None,0,-1):
            row.update(revenue_bn=invalid)
            self.assertIn("EARN_01",codes(data))

    def test_price_tolerances(self):
        p = dict(long_ticker="A",short_ticker="B",current_ratio=.5025,entry_ratio=.5,target_ratio=.6,
                 stop_ratio=.4,planned_rr=1.05)
        d = dict(pairs=[p],appendix_spot_prices={"A":1,"B":2})
        self.assertFalse(codes(d))
        p.update(current_ratio=.50251,planned_rr=1.051)
        self.assertCountEqual(codes(d),["PAIR_RATIO_MISMATCH","PAIR_RR_MISMATCH"])
        self.assertTrue(run_v2_qa_gate(d,auto_fix=True)[0])
        self.assertEqual((p["current_ratio"],p["planned_rr"]),(.5,1.))
        d["appendix_spot_prices"].clear()
        self.assertIn("PAIR_PRICE_MISSING",codes(d))

    def test_options_half_cent_and_asymmetry(self):
        row = dict(spot_price=100,strike=100.5,call_price=6,put_price=4,straddle_price=10.005,implied_move_pct=10.05)
        d = dict(atm_straddles=[row])
        self.assertFalse(codes(d))
        row.update(strike=100.51,call_price=6.01,put_price=3.99,straddle_price=10.01,implied_move_pct=10.051)
        self.assertCountEqual(codes(d),["STRADDLE_SUM_ERR","STRADDLE_ASYMMETRY","STRADDLE_OFF_ATM","STRADDLE_MOVE_ERR"])

    def test_scope_every_label_and_order(self):
        m = buggy()["event_matrix"]
        m.update(metric_scope="CORE_MOM",display_title="Core PPI MoM")
        data = dict(event_matrix=m)
        self.assertEqual(codes(data).count("EVT_SCOPE_UNDISPLAYED"),2)
        for row in m["scenarios"]:
            row.update(trigger_label="核心 " + row["trigger_label"])
        self.assertFalse(codes(data))
        m["scenarios"][0].update(max_val=.1,prob=1.2)
        self.assertCountEqual(codes(data),["EVT_PROB_SUM","EVT_RANGE_OVERLAP"])

    def test_period_and_title(self):
        m = buggy()["event_matrix"]
        m.update(metric_scope="CORE_MOM",display_title="核心二元事件｜美國整體 PPI YoY")
        for row in m["scenarios"]:
            row.update(trigger_label="Core MoM")
        self.assertCountEqual(codes(dict(event_matrix=m)),["EVT_SCOPE_UNDISPLAYED","EVT_PERIOD_MISMATCH"])

    def test_z_windows(self):
        for n,active,expected in [(None,True,"ERROR"),(13,False,"WARNING"),(19,True,"ERROR"),
                                  (20,True,"WARNING"),(59,True,"WARNING"),(60,True,None)]:
            with self.subTest(days=n):
                ok, notes = run_v2_qa_gate(dict(zscore_metrics=[dict(sample_days=n,z_score=1.8,alert_active=active)]))
                self.assertEqual(notes[0].severity if notes else None, expected)
                self.assertEqual(ok, expected!="ERROR")

    def test_precompute_preserves_input_and_rejects_missing_close(self):
        draft,q,plan = fixture()
        draft["tactical_v2"][BLOCK4][0].update(current_ratio=8, reward_risk_ratio=99)
        draft["tactical_v2"][BLOCK2]["implied_move"]["spy_straddle_usd"] = 7.70
        data = da.bind_forward(precompute(draft,q),plan)
        self.assertFalse(codes(data))
        self.assertEqual(draft["tactical_v2"][BLOCK4][0]["current_ratio"],8)
        self.assertEqual(data["tactical_v2"][BLOCK2]["implied_move"]["spy_straddle_usd"],7.71)
        self.assertRaises(ValueError,precompute,data,q)
        q["regular_closes"]["SPY"]["date"]="2025-01-01"
        self.assertRaises(ValueError,precompute,draft,q)


class Publication(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/"archive").mkdir()
        self.day = "2026-12-16"
        self.now = datetime.fromisoformat(self.day+"T08:05:00+08:00")
        self.path = self.root/"data"/(self.day+".json")
        self.audit = self.root/"data/audit"
        self.log = self.audit/"qa_audit_log.jsonl"
        self.lock = da.brief_path(self.root,self.day)
        self.fri = date(2026,12,18)
        for mod in (validator,build_v2_html,prepare_brief):
            self.enterContext(patch.object(mod,"ROOT",self.root))
        for mod in (validator,da,prepare_brief):
            self.enterContext(patch.object(mod,"datetime",wraps=datetime)).now.side_effect = lambda tz:self.now
        self.enterContext(redirect_stdout(io.StringIO()))
        draft, q, plan = fixture()
        q["indicators"]["tsm_adr_premium"]["sample_days"] = 59
        handoff_io.save_weekly_anchor(baseline(draft,plan),root=self.root,
                                      now=datetime.fromisoformat("2026-12-13T12:00:00+08:00"))
        anchor,view = daily_handoff.policy(self.root,self.now,q)
        projected = daily_handoff.project(precompute(draft,q),plan,anchor,view)
        self.data = da.bind_forward(projected,plan,anchor)
        da.write(self.root/"data/manifest.json",dict(latest=self.day,dates=[self.day]))
        da.write(self.root/"data/quant_latest.json",q)
        rows = chip_history(date.fromisoformat(draft["meta"]["tw_trade_date"]))
        chips.save_history(self.root/"data/tw_chip_history.csv",{date.fromisoformat(r["date"]):r for r in rows})
        self.save(self.data)

    def save(self, data):
        da.write(self.path,data)
        da.write(self.root/"data/latest.json",data)

    def test_retry_to_badge_to_weekly(self):
        bad = deepcopy(self.data)
        bad["tactical_v2"][BLOCK2]["implied_move"]["spy_straddle_usd"] = 7.72
        self.save(bad)
        self.assertTrue(validator.audit_attempt(freeze=False))
        self.assertFalse(self.log.exists())
        with patch.object(sys,"argv",["validate_brief.py","--seal"]), self.assertRaises(SystemExit) as stop:
            validator.main()
        self.assertEqual(stop.exception.code,1)
        self.assertFalse(self.lock.exists())
        self.assertFalse((self.root/"index.html").exists())
        self.now += timedelta(minutes=1)
        self.save(self.data)
        self.assertEqual(validator.audit_attempt(),[])
        da.checked_lock(self.lock)
        sealed = da.read(self.path)
        self.assertEqual(sealed,da.read(self.root/"data/latest.json"))
        self.assertEqual(sealed["qa_summary"]["confidence_badge"],"LOW_CONFIDENCE")
        self.now += timedelta(minutes=1)
        build_v2_html.build_html_for_date(self.day)
        for path in ["index.html","archive/20261216.html"]:
            html = (self.root/path).read_text(encoding="utf-8")
            self.assertIn(">低信心 LOW_CONFIDENCE · 1 項警告</span>",html)
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["issue_count"],2)
        self.assertIn("STRADDLE_SUM_ERR",rows[0]["rule_ids"])
        locks, attempts = engine.receipts(self.root,self.fri)
        self.assertEqual(rows,attempts)
        stats = pm_week.discipline(locks,attempts,{},self.fri-timedelta(days=4),self.fri)
        self.assertEqual((stats["qa_days"],stats["first_pass"],stats["repaired_days"]),(1,0,1))
        self.assertEqual((stats["warning_count"],stats["violations"]),(2,1))
        self.assertEqual((stats["top_error_source"],stats["top_error_rule"]),("spy_atm_straddle","STRADDLE_SUM_ERR"))

    def test_warning_first_pass_and_html_import(self):
        self.assertFalse(validator.audit_attempt())
        _, attempts = engine.receipts(self.root,self.fri)
        stats = pm_week.discipline([],attempts,{},self.fri-timedelta(days=4),self.fri)
        self.assertEqual(stats["first_pass_rate"],1)
        self.assertFalse(stats["error_rules"])
        badge = da.read(self.path)["qa_summary"]
        page = publish_brief.mark_confidence("<BODY>QA GATE PASSED ✓</BODY>",badge)
        self.assertIn('role="alert"',page)
        self.assertNotIn("GATE PASSED",page)
        self.assertRaises(ValueError,publish_brief.mark_confidence,"no body",badge)

    def test_tampered_evidence_cannot_seal(self):
        self.data["qa_inputs"]["sample_days"]["tsm_adr_premium"] = 60
        self.data["tactical_v2"][BLOCK1]["alerts"][2]["sample_days"] = 60
        self.save(self.data)
        self.assertIn("collector snapshot",str(validator.audit_attempt()))
        self.assertFalse(self.lock.exists())

    def test_plan_handoff_keeps_previous_latest_until_pass(self):
        draft,_,plan = fixture()
        plan_path = self.root/"plan.json"
        da.write(plan_path,plan)
        latest = self.root/"data/latest.json"
        da.write(latest,{"previous":"retained"})
        self.enterContext(patch.object(sys,"argv",["prepare_brief.py",str(plan_path)]))
        row = draft["tactical_v2"][BLOCK4][0]
        row["reward_risk_ratio"] = 3.15
        da.write(self.path,draft)
        self.assertRaises(ValueError,prepare_brief.main)
        self.assertEqual(da.read(latest),{"previous":"retained"})
        self.assertIn("PAIR_RR_MISMATCH",read_attempts(self.audit,self.day)[0]["rule_ids"])
        self.assertFalse(self.lock.exists())
        self.now += timedelta(minutes=1)
        row["reward_risk_ratio"] = 3.11
        da.write(self.path,draft)
        prepare_brief.main()
        self.assertEqual(da.read(latest),da.read(self.path))
        da.checked_lock(self.lock)

    def test_stale_collector(self):
        snapshot = self.root/"data/quant_latest.json"
        q = da.read(snapshot)
        q["meta"]["fetched_at"] = "2026-12-15 08:30:00"
        da.write(snapshot,q)
        self.assertIn("QA_EVIDENCE",str(validator.audit_attempt()))
        self.assertFalse(self.lock.exists())
        self.assertEqual(read_attempts(self.audit,self.day)[0]["issues"][-1]["source"],"quant_latest")

    def test_inconsistent_tw_exchange_history_blocks_seal(self):
        path = self.root/"data/tw_chip_history.csv"
        rows = chips.load_history(path)
        rows[max(rows)]["foreign_txf_net_oi"] += 10
        chips.save_history(path,rows)
        self.assertIn("official Taiwan chip history",str(validator.audit_attempt()))
        self.assertFalse(self.lock.exists())

    def test_no_anchor_publishes_only_a_restricted_brief(self):
        (self.root/"state").rename(self.root/"unused-test-state")
        draft,_,plan = fixture()
        draft["tactical_v2"]["decision_header"]["action_code"] = "ADD_RISK"
        da.write(self.path,draft)
        da.write(self.root/"plan.json",plan)
        with patch.object(sys,"argv",["prepare_brief.py",str(self.root/"plan.json")]):
            prepare_brief.main()
        build_v2_html.build_html_for_date(self.day)
        data = da.read(self.path)
        self.assertTrue(data["handoff"]["reduce_only"])
        self.assertEqual(data["audit_hooks"]["pairs"],[])
        self.assertEqual(data["tactical_v2"]["decision_header"]["action_code"],"HEDGE_REDUCE")
        self.assertIn("STALE ANCHOR", (self.root/"index.html").read_text(encoding="utf-8"))
        self.assertFalse((self.root/"state/weekly_anchor.json").exists())
        self.assertEqual(len(da.read(self.root/"state/daily_exceptions.json")["exceptions"]),1)

    def test_after_hours_decoupling_uses_sealed_forecast(self):
        self.assertEqual(validator.audit_attempt(),[])
        original = self.lock.read_bytes()
        observations = dict(date=self.day,prints=[dict(brief_date=self.day,actual_print=0,us10y_bps=8)])
        da.write(self.root/f"state/observations/{self.day}.json",observations)
        q = da.read(self.root/"data/quant_latest.json")
        self.assertRaises(ValueError,daily_handoff.policy,self.root,self.now,q,emit=True)
        daily_handoff.policy(self.root,self.now+timedelta(hours=14),q,emit=True)
        rows = da.read(self.root/"state/daily_exceptions.json")["exceptions"]
        item, = [r for r in rows if r["category"]=="REGIME_DECOUPLING"]
        self.assertEqual(item["category"],"REGIME_DECOUPLING")
        self.assertEqual(item["linked_house_view_ids"],["HV-B"])
        self.assertEqual(self.lock.read_bytes(),original)

    def test_receipt_conflict_and_log_only(self):
        row = record_attempt(self.root,self.now,["failed"])
        self.assertEqual(read_attempts(self.audit,self.day),[row])
        mirror = next((self.audit/"qa").glob("*.json"))
        da.write(mirror,dict(row,passed=True))
        self.assertRaises(ValueError,read_attempts,self.audit,self.day)
        mirror.unlink()
        self.assertEqual(read_attempts(self.audit,self.day),[row])
        self.assertEqual(read_attempts(self.audit,"2026-12-15"),[])


if __name__ == "__main__":
    unittest.main()
