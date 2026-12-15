"""Public exchange parsers and full offline flows. Never call the network in CI."""
import calendar
from copy import deepcopy
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import statistics
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import backfill_tw_chips as chips
import daily_audit as da
import fetch_quant_metrics as fetch
import pm_week
from brief_qa import run_v2_qa_gate
from precompute_qa import precompute
from qa_inputs import BLOCK1
from test_brief_qa import fixture

NOW = datetime.fromisoformat("2026-12-15T07:00:00+08:00")
END = date(2026,12,14)
HEADER = "日期,商品名稱,身份別,多方未平倉口數,空方未平倉口數,多空未平倉口數淨額\r\n"


def cash(day):
    return dict(stat="OK",date=day,fields=["單位名稱","買進金額","賣出金額","買賣差額"],
                data=[["外資及陸資（不含外資自營商）","1,000","800","200"],
                      ["外資自營商","250","300","-50"],["合計","500","300","200"]])


def encode(obj):
    return json.dumps(obj,ensure_ascii=False).encode()


class Feed:
    def __init__(self):
        self.calls = []
        self.omit = None

    def __call__(self,url,params):
        self.calls.append((url,params))
        if url == chips.CALENDAR:
            m = datetime.strptime(params["date"],"%Y%m%d").date()
            dates = [m.replace(day=i) for i in range(1,calendar.monthrange(m.year,m.month)[1]+1)]
            return encode(dict(stat="OK",fields=["日期","成交股數","成交金額"],
                data=[[f"{d.year-1911}/{d.month}/{d.day}","321","10,000"] for d in dates if d.weekday()<5]))
        if url == chips.CASH:
            return encode(cash(params["dayDate"]))
        if url != chips.FUTURES or params["commodityId"]!="TXF":
            raise AssertionError(url)
        d,end = (datetime.strptime(params[k],"%Y/%m/%d").date() for k in ("queryStartDate","queryEndDate"))
        if not 0 <= (end-d).days < 25:
            raise AssertionError("slice exceeds 25 inclusive dates")
        lines = [HEADER]
        while d <= end:
            if d.weekday()<5 and d!=self.omit:
                lines.append(f"{d:%Y/%m/%d},臺股期貨,外資及陸資,{d.day},100,{d.day-100}\r\n")
            d += timedelta(days=1)
        return "".join(lines).encode("cp950")


class Parsers(unittest.TestCase):
    def test_twse_components_and_strict_missing(self):
        item = cash("20261214")
        self.assertEqual(chips.parse_cash(encode(item),END),(200,-50))
        self.assertRaises(ValueError,chips.parse_cash,encode(item),END-timedelta(days=1))
        for value in ("--","1,0","NaN",None,""):
            item["data"][1][-1] = value
            self.assertRaises(ValueError,chips.parse_cash,encode(item),END)
        item["data"].pop(1)
        self.assertRaises(ValueError,chips.parse_cash,encode(item),END)

    def test_exact_product_cp950_utf8_and_html(self):
        body = HEADER+"2026/12/14,臺股期貨,外資及陸資,13603,105535,-91932\n"
        body += "2026/12/14,小型臺股期貨,外資,10,20,-10\n2026/12/14,微型臺股期貨,外資,11,1,10\n"
        for encoding in ("cp950","utf-8-sig"):
            self.assertEqual(chips.parse_futures(body.encode(encoding),END,END),{END:-91932})
        for bad in ("<HTML>not CSV",body.replace("-91932","--"),body.replace("-91932","-91"),body+body.splitlines()[1]):
            self.assertRaises(ValueError,chips.parse_futures,bad.encode(),END,END)

    def test_calendar_cutoff_taipei(self):
        self.assertEqual(chips.cutoff(NOW),END)
        self.assertEqual(chips.cutoff(datetime.fromisoformat("2026-12-15T08:00+00:00")),date(2026,12,15))
        self.assertRaises(ValueError,chips.refresh,NOW.date(),ROOT/"data",Feed(),NOW)

    def test_samples_and_constant_window(self):
        for n,badge in [(19,"INSUFFICIENT_SAMPLE"),(20,"LOW_CONFIDENCE"),(59,"LOW_CONFIDENCE"),(60,"STANDARD_60D")]:
            row = chips.metric("X",[0]*(n-1)+[3],END.isoformat(),"%")
            self.assertEqual(row["confidence_badge"],badge)
            self.assertEqual(row["alert_active"],n>=20)
        self.assertEqual(chips.metric("X",[0]*65,"d","%")["z_score"],0)


class History(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.feed = Feed()
        self.csv = self.directory/"tw_chip_history.csv"
        self.latest = self.directory/"tw_chip_zscore_latest.json"

    def run_refresh(self,end=END):
        return chips.refresh(end,self.directory,get=self.feed,now=NOW)

    def test_cold_warm_and_one_hole(self):
        snap,rows = self.run_refresh()
        self.assertEqual(len(rows),65)
        self.assertEqual(snap["latest_raw"]["foreign_buy_ratio_pct"],1.5)
        self.assertEqual(snap["latest_raw"]["foreign_txf_oi_chg"],3)
        self.assertEqual([m["sample_days"] for m in snap["zscore_metrics"]],[60]*3)
        self.assertEqual(sum(u==chips.CASH for u,_ in self.feed.calls),65)
        self.feed.calls.clear()
        self.assertEqual(self.run_refresh()[0],snap)
        self.assertEqual([u for u,_ in self.feed.calls],[chips.CALENDAR])
        saved = chips.load_history(self.csv)
        day = sorted(saved)[21]
        del saved[day]
        chips.save_history(self.csv,saved)
        self.feed.calls.clear()
        self.assertEqual(self.run_refresh()[0],snap)
        self.assertEqual([u for u,_ in self.feed.calls],[chips.CALENDAR,chips.FUTURES,chips.CASH])
        self.assertEqual(self.feed.calls[-1][1]["dayDate"],day.strftime("%Y%m%d"))

    def test_no_cross_gap_oi_or_partial_publication(self):
        self.run_refresh(END-timedelta(days=1))
        before = self.latest.read_bytes()
        self.feed.omit = END
        with self.assertRaisesRegex(ValueError,"TAIFEX missing"):
            self.run_refresh()
        self.assertEqual(self.latest.read_bytes(),before)
        self.feed.omit = None
        self.assertEqual(self.run_refresh()[0]["as_of_date"],str(END))

    def test_as_of_excludes_future_cache_and_protects_latest(self):
        self.run_refresh()
        earlier = END-timedelta(days=3)
        with self.assertRaisesRegex(ValueError,"newer snapshot"):
            self.run_refresh(earlier)
        self.latest.unlink()
        old,rows = self.run_refresh(earlier)
        self.assertEqual(rows[-1]["date"],str(earlier))
        self.assertEqual(old["latest_raw"]["foreign_txf_net_oi"],-89)
        self.assertIn(END,chips.load_history(self.csv))

    def test_mocked_quant_collector(self):
        quant = self.directory/"quant.json"
        with patch.object(fetch,"ROOT",self.directory), patch.object(fetch,"QUANT_OUT_PATH",quant), \
                patch.object(fetch,"CACHE_PATH",self.directory/"cache.json"), \
                patch.object(fetch,"datetime",wraps=datetime) as clock, \
                patch.object(fetch,"fetch_yahoo_series",return_value=[]), \
                patch.object(fetch,"fetch_yahoo_forward_atm_straddle",return_value=None), \
                patch.object(fetch,"fetch_total_tx_oi",return_value={}), \
                patch.object(chips,"Official",return_value=self.feed),patch("builtins.print"):
            clock.now.return_value = NOW
            fetch.main()
        q = da.read(quant)
        self.assertEqual(q["tw_chips"],da.read(self.directory/"data"/self.latest.name))
        self.assertEqual(q["indicators"]["tw_flow_normalized"]["foreign_txf_oi_chg"],3)

    def test_csv_reconciles_published_three_scores(self):
        snapshot = da.read(ROOT/"data/tw_chip_zscore_latest.json")
        end = date.fromisoformat(snapshot["as_of_date"])
        cache = chips.load_history(ROOT/"data/tw_chip_history.csv")
        rows = [cache[d] for d in sorted(cache) if d<=end][-65:]
        self.assertEqual(len(rows),65)
        oi = [r["foreign_txf_net_oi"] for r in rows]
        ratio = [100*r["foreign_net_twd"]/r["turnover_twd"] for r in rows]
        change = [oi[i]-oi[i-1] for i in range(1,len(oi))]
        chips.check_snapshot(snapshot,str(end))
        for vals,m in zip((ratio,oi,change),snapshot["zscore_metrics"],strict=True):
            scores = statistics.NormalDist.from_samples(vals[-60:])
            self.assertEqual(round(scores.zscore(vals[-1]),2),m["z_score"])
        self.assertEqual(chips.summarize(rows,datetime.fromisoformat(snapshot["generated_at"])),snapshot)


class Integration(unittest.TestCase):
    def test_forward_qa_and_washout_followup(self):
        d,q,plan = fixture()
        known = [chips.make_row(END-timedelta(days=64-i),10000+i,150,0,-1000+i) for i in range(64)]
        known.append(chips.make_row(END,11000,150,0,-920))
        q["tw_chips"] = chips.summarize(known,NOW)
        data = da.bind_forward(precompute(d,q),plan)
        self.assertTrue(run_v2_qa_gate(data)[0])
        day = data["meta"]["date"]
        name = "外資台指期淨未平倉單日變化"
        self.assertIn(name,data["audit_hooks"]["z_signals"])
        with TemporaryDirectory() as temp,patch.object(da,"datetime",wraps=datetime) as clock:
            clock.now.return_value = datetime.fromisoformat(day+"T08:00:00+08:00")
            root = Path(temp)
            da.write(root/"data"/(day+".json"),data)
            da.seal(root,data)
            lock = da.checked_lock(da.brief_path(root,day))
            self.assertEqual(lock["zscore_metrics"],q["tw_chips"]["zscore_metrics"])
            self.assertEqual(lock["latest_raw"],q["tw_chips"]["latest_raw"])
            snap = dict(z_observations=[dict(at="2026-12-18T06:00:00+08:00",source="fixture",values={name:.1})])
            stats = pm_week.discipline([lock],[],snap,END,END+timedelta(days=4))
            self.assertEqual(stats["z"][name]["false"],1)
        for key,value in (("alert_active",False),("zscore",.01),("sample_days",13),("current_display","+0 口")):
            edited = deepcopy(data)
            edited["tactical_v2"][BLOCK1]["alerts"][-1][key] = value
            self.assertIn("TW_CHIP_DRIFT",[i.rule_id for i in run_v2_qa_gate(edited)[1]])

    def test_wrong_scope_date_or_unit(self):
        d,q,_ = fixture()
        for k,v in (("as_of_date","2026-01-01"),("turnover_scope","regular")):
            modified = deepcopy(q)
            modified["tw_chips"][k] = v
            self.assertRaises(ValueError,precompute,d,modified)
        q["tw_chips"]["latest_raw"]["foreign_net_twd_100m"] += 10
        self.assertRaises(ValueError,precompute,d,q)
