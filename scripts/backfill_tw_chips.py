"""Official Taiwan cash and large TX futures data, with a 65-session working window."""
import argparse
import csv
import io
import json
import re
import statistics
import time
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from daily_audit import ROOT, TPE, write

CALENDAR = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK"
CASH = "https://www.twse.com.tw/rwd/zh/fund/BFI82U"
FUTURES = "https://www.taifex.com.tw/cht/3/futContractsDateDown"
TARGET = 65
WINDOW = 60
THRESHOLD = 1.5
KEYS = {"TW_FOREIGN_BUY_RATIO":"tw_spot", "TW_FOREIGN_TXF_NET_OI":"tw_oi",
        "TW_FOREIGN_TXF_OI_CHG":"tw_oi_chg"}
COLUMNS = ["date","turnover_twd","foreign_net_twd","foreign_buy_ratio_pct","foreign_txf_net_oi",
           "foreign_ex_dealer_twd","foreign_dealer_twd"]


def cutoff(now):
    taipei = now.astimezone(TPE)
    return taipei.date() - timedelta(days=int(taipei.hour < 16))


def normalized(value):
    return "".join(unicodedata.normalize("NFKC",value).split())


def integer(raw):
    if not isinstance(raw,str):
        raise ValueError(f"invalid exchange number {raw!r}")
    s = normalized(raw)
    if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)",s):
        raise ValueError(f"invalid exchange number {raw!r}")
    return int(s.replace(",",""))


def field_map(fields):
    names = [normalized(k) for k in fields]
    if len(set(names)) != len(names):
        raise ValueError("duplicate exchange columns")
    return {name:i for i,name in enumerate(names)}


def unpack(raw):
    obj = json.loads(raw.decode("utf-8-sig"))
    if obj.get("stat") != "OK" or not obj.get("data"):
        raise ValueError(f"TWSE unavailable: {obj.get('stat')}")
    return obj,field_map(obj["fields"])


def parse_month(raw, month, end):
    obj, idx = unpack(raw)
    values = {}
    for rec in obj["data"]:
        y,m,d = map(int,rec[idx["日期"]].split("/"))
        day = date(y+1911,m,d)
        if day.replace(day=1) != month or day in values:
            raise ValueError("unexpected FMTQIK trading date")
        if day <= end:
            amount = integer(rec[idx["成交金額"]])
            if amount <= 0:
                raise ValueError("invalid FMTQIK turnover")
            values[day] = amount
    return values


def parse_cash(raw, day):
    obj,idx = unpack(raw)
    if obj["date"] != day.strftime("%Y%m%d"):
        raise ValueError("BFI82U returned another trading day")
    names = ("外資及陸資(不含外資自營商)", "外資自營商")
    values = {}
    for rec in obj["data"]:
        key = normalized(rec[idx["單位名稱"]])
        if key not in names:
            continue
        amount = integer(rec[idx["買賣差額"]])
        if key in values or amount != integer(rec[idx["買進金額"]]) - integer(rec[idx["賣出金額"]]):
            raise ValueError("duplicate or inconsistent BFI82U foreign row")
        values[key] = amount
    if len(values) != 2:
        raise ValueError("incomplete BFI82U foreign breakdown")
    return tuple(values[k] for k in names)


def parse_futures(raw, first, last):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp950")
    if text.lstrip().startswith("<") or "查無資料" in text[:200]:
        raise ValueError("TAIFEX returned no CSV data")
    reader = csv.reader(io.StringIO(text))
    idx = field_map(next(reader,[]))
    required = {"日期","商品名稱","身份別","多空未平倉口數淨額","多方未平倉口數","空方未平倉口數"}
    if not required.issubset(idx):
        raise ValueError("TAIFEX CSV columns changed")
    values = {}
    for rec in reader:
        if not rec:
            continue
        if normalized(rec[idx["商品名稱"]]) not in ("臺股期貨","台股期貨","TXF","TX"):
            continue
        if normalized(rec[idx["身份別"]]) not in ("外資","外資及陸資"):
            continue
        dt = datetime.strptime(rec[idx["日期"]].strip(),"%Y/%m/%d").date()
        net = integer(rec[idx["多空未平倉口數淨額"]])
        if not first <= dt <= last or dt in values:
            raise ValueError("unexpected or duplicate TAIFEX trading day")
        if net != integer(rec[idx["多方未平倉口數"]])-integer(rec[idx["空方未平倉口數"]]):
            raise ValueError("inconsistent net open interest")
        values[dt] = net
    return values


class Official:
    """Space requests by exchange. No credentials, third-party feed or unofficial overrides."""
    def __init__(self):
        self.next_call = {}

    def __call__(self, url, params):
        post = url == FUTURES
        query = urlencode(params)
        req = Request(url if post else url+"?"+query,query.encode() if post else None,
                      {"User-Agent":"Mozilla/5.0","Accept":"application/json,text/csv,*/*"})
        for attempt in range(3):
            time.sleep(max(0,self.next_call.get(post,0)-time.monotonic()))
            self.next_call[post] = time.monotonic() + (1.2 if post else 2.6)
            try:
                with urlopen(req,timeout=20) as response:
                    return response.read()
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(5*(attempt+1))


def calendar(end, get, cache):
    """Re-query the open month. Reuse only completed months with official calendar evidence."""
    month = end.replace(day=1)
    result = {}
    for _ in range(6):
        key = month.strftime("%Y%m%d")
        closed = month < end.replace(day=1)
        path = cache/(key+".json")
        if closed and path.exists():
            raw = path.read_bytes()
        else:
            raw = get(CALENDAR,dict(date=key,response="json"))
        if month == end.replace(day=1) and "沒有符合條件的資料" in str(json.loads(raw).get("stat","")):
            if end.day > 10:
                raise ValueError("unexpected empty FMTQIK month")
        else:
            result.update(parse_month(raw,month,end))
            if closed and not path.exists():
                write(path,raw.decode("utf-8-sig"))
        if len(result) >= TARGET:
            break
        month = (month-timedelta(days=1)).replace(day=1)
    if len(result) < TARGET:
        raise ValueError("incomplete official calendar")
    return {d:result[d] for d in sorted(result)[-TARGET:]}


def fetch_oi(days, get):
    out = {}
    first, last = min(days),max(days)
    while first <= last:
        end = min(first+timedelta(days=24),last)
        if any(first <= d <= end for d in days):
            params = dict(queryStartDate=first.strftime("%Y/%m/%d"),queryEndDate=end.strftime("%Y/%m/%d"),
                          commodityId="TXF")
            out.update(parse_futures(get(FUTURES,params),first,end))
        first = end+timedelta(days=1)
    missing = sorted(set(days)-out.keys())
    if missing:
        raise ValueError(f"TAIFEX missing {len(missing)} sessions, first {missing[0]}")
    return out


def make_row(dt, turnover, foreign, dealer, net_oi):
    total = foreign+dealer
    if turnover <= 0 or abs(total) > turnover:
        raise ValueError(f"check TWD units on {dt}")
    return dict(date=dt.isoformat(),turnover_twd=turnover,foreign_net_twd=total,
                foreign_buy_ratio_pct=round(100*total/turnover,6),foreign_txf_net_oi=net_oi,
                foreign_ex_dealer_twd=foreign,foreign_dealer_twd=dealer)


def load_history(path):
    history = {}
    if not path.exists():
        return history
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows = csv.DictReader(f)
        if rows.fieldnames != COLUMNS:
            raise ValueError("unexpected history schema, use an empty data directory for a fresh backfill")
        for row in rows:
            day = date.fromisoformat(row["date"])
            calc = make_row(day,*(integer(row[k]) for k in ("turnover_twd","foreign_ex_dealer_twd",
                                                           "foreign_dealer_twd","foreign_txf_net_oi")))
            if (day in history or calc["foreign_net_twd"] != integer(row["foreign_net_twd"])
                    or calc["foreign_buy_ratio_pct"] != float(row["foreign_buy_ratio_pct"])):
                raise ValueError(f"conflicting cached data on {day}")
            history[day] = calc
    return history


def save_history(path, history):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf,fieldnames=COLUMNS,lineterminator="\n")
    writer.writeheader()
    writer.writerows(history[d] for d in sorted(history))
    write(path,buf.getvalue())


def metric(name, values, day, unit):
    window = values[-WINDOW:]
    n = len(window)
    if not n:
        raise ValueError("empty indicator window")
    mean = statistics.mean(window)
    sd = statistics.stdev(window) if n >= 2 else 0
    score = round((window[-1]-mean)/sd,2) if sd else 0.0
    badge = "INSUFFICIENT_SAMPLE" if n < 20 else ("LOW_CONFIDENCE" if n < WINDOW else "STANDARD_60D")
    return dict(metric_name=name,as_of_date=day,latest_value=round(window[-1],6),unit=unit,
                rolling_mean=round(mean,6),rolling_std=round(sd,6),z_score=score,sample_days=n,
                confidence_badge=badge,alert_active=n>=20 and abs(score)>=THRESHOLD)


def summarize(rows, now):
    latest = rows[-1]
    day = latest["date"]
    ratios = [100*r["foreign_net_twd"]/r["turnover_twd"] for r in rows]
    oi = [r["foreign_txf_net_oi"] for r in rows]
    changes = [b-a for a,b in zip(oi,oi[1:])]
    metrics = [metric(name,vals,day,unit) for name,vals,unit in zip(
        KEYS,(ratios,oi,changes),("%","contracts","contracts_chg"),strict=True)]
    return dict(generated_at=now.astimezone(TPE).isoformat(timespec="seconds"),as_of_date=day,
                sources=dict(turnover=CALENDAR,foreign=CASH,oi=FUTURES),
                turnover_scope="FMTQIK", foreign_scope="FOREIGN_PLUS_FOREIGN_DEALER",
                first_session=rows[0]["date"],sessions=len(rows),alert_threshold=THRESHOLD,
                latest_raw=dict(turnover_twd=latest["turnover_twd"],foreign_net_twd=latest["foreign_net_twd"],
                                foreign_ex_dealer_twd=latest["foreign_ex_dealer_twd"],
                                foreign_dealer_twd=latest["foreign_dealer_twd"],
                                turnover_twd_100m=round(latest["turnover_twd"]/1e8,2),
                                foreign_net_twd_100m=round(latest["foreign_net_twd"]/1e8,2),
                                foreign_buy_ratio_pct=round(ratios[-1],2),
                                foreign_txf_net_oi=oi[-1],foreign_txf_oi_chg=changes[-1]),
                zscore_metrics=metrics)


def refresh(end, directory, get=None, now=None):
    """Never compute across a missing session or include a later cached observation."""
    get = get or Official()
    now = now or datetime.now(TPE)
    if end > cutoff(now):
        raise ValueError("requested date not yet eligible for the 16:00 Taipei cutoff")
    history_path = directory/"tw_chip_history.csv"
    out = directory/"tw_chip_zscore_latest.json"
    history = load_history(history_path)
    target = calendar(end,get,directory/".tw_chip_cache")
    if out.exists() and json.loads(out.read_text(encoding="utf-8"))["as_of_date"] > max(target).isoformat():
        raise ValueError("cannot overwrite a newer snapshot, use --data-dir for historical replay")
    missing = [d for d,amt in target.items() if d not in history or history[d]["turnover_twd"] != amt]
    if missing:
        oi = fetch_oi(missing,get)
        for day in missing:
            raw = get(CASH,dict(type="day",dayDate=day.strftime("%Y%m%d"),response="json"))
            foreign,dealer = parse_cash(raw,day)
            history[day] = make_row(day,target[day],foreign,dealer,oi[day])
            # Resumable on rate limiting. Never advance the JSON until all sessions are present.
            save_history(history_path,history)
    rows = [history[d] for d in sorted(target)]
    result = summarize(rows,now)
    check_snapshot(result,rows[-1]["date"])
    write(out,result)
    return result,rows


def check_snapshot(snapshot, trading_day):
    """Reject a stale, mixed-unit, or internally inconsistent collector packet."""
    if (snapshot["as_of_date"] != trading_day or snapshot["turnover_scope"] != "FMTQIK"
            or snapshot["foreign_scope"] != "FOREIGN_PLUS_FOREIGN_DEALER"
            or snapshot["alert_threshold"] != THRESHOLD
            or snapshot["sources"] != dict(turnover=CALENDAR,foreign=CASH,oi=FUTURES)):
        raise ValueError("Taiwan chip source or trading date mismatch")
    raw = snapshot["latest_raw"]
    turnover,foreign = raw["turnover_twd"],raw["foreign_net_twd"]
    if (turnover <= 0 or foreign != raw["foreign_ex_dealer_twd"]+raw["foreign_dealer_twd"]
            or round(turnover/1e8,2)!=raw["turnover_twd_100m"] or round(foreign/1e8,2)!=raw["foreign_net_twd_100m"]
            or round(100*foreign/turnover,2)!=raw["foreign_buy_ratio_pct"]):
        raise ValueError("Taiwan cash data or TWD units mismatch")
    expected = [round(100*foreign/turnover,6),raw["foreign_txf_net_oi"],raw["foreign_txf_oi_chg"]]
    for index,(m,name,val,unit) in enumerate(zip(snapshot["zscore_metrics"],KEYS,expected,
                                                  ("%","contracts","contracts_chg"),strict=True)):
        n = m["sample_days"]
        badge = "INSUFFICIENT_SAMPLE" if n < 20 else ("LOW_CONFIDENCE" if n < WINDOW else "STANDARD_60D")
        if (m["metric_name"] != name or m["as_of_date"] != trading_day or m["latest_value"]!=val
                or m["unit"]!=unit or type(n) is not int or n!=min(WINDOW,snapshot["sessions"]-int(index==2))
                or m["confidence_badge"]!=badge or n<1
                or m["alert_active"] is not (n>=20 and abs(m["z_score"])>=THRESHOLD)):
            raise ValueError(f"invalid Taiwan chip indicator {name}")


def verify_history(path, snapshot):
    """Recompute from the independent exchange history before sealing a morning edition."""
    history = load_history(path)
    end = date.fromisoformat(snapshot["as_of_date"])
    days = [d for d in sorted(history) if d<=end][-TARGET:]
    if (len(days)!=TARGET or days[-1]!=end or
            summarize([history[d] for d in days],datetime.fromisoformat(snapshot["generated_at"]))!=snapshot):
        raise ValueError("official Taiwan chip history and indicator snapshot differ")


def normalized_flows(snapshot, market):
    """Compatibility fields for the rest of the v2 collector. Amounts here are in 億元."""
    spot, oi, change = snapshot["zscore_metrics"]
    raw = snapshot["latest_raw"]
    return dict(date=snapshot["as_of_date"],spot_sample_days=spot["sample_days"],
                spot_total_history=snapshot["sessions"],oi_total_history=snapshot["sessions"],
                oi_sample_days=oi["sample_days"],oi_latest_date=oi["as_of_date"],
                oi_chg_sample_days=change["sample_days"],oi_source="taifex_official",
                foreign_net_yi=raw["foreign_net_twd_100m"],twse_turnover_yi=raw["turnover_twd_100m"],
                foreign_turnover_share_pct=raw["foreign_buy_ratio_pct"],foreign_share_zscore=spot["z_score"],
                foreign_share_mean_60d=spot["rolling_mean"],foreign_txf_net_oi=raw["foreign_txf_net_oi"],
                foreign_oi_zscore=oi["z_score"],foreign_oi_mean=oi["rolling_mean"],
                foreign_txf_oi_chg=raw["foreign_txf_oi_chg"],foreign_oi_chg_zscore=change["z_score"],
                total_tx_oi_latest=market.get("total_tx_oi_latest"),total_tx_oi_date=market.get("total_tx_oi_date"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of",type=date.fromisoformat)
    parser.add_argument("--data-dir",type=Path,default=ROOT/"data")
    args = parser.parse_args()
    now = datetime.now(TPE)
    result,_ = refresh(args.as_of or cutoff(now),args.data_dir,now=now)
    print(result["as_of_date"],result["sessions"],"sessions")
    for row in result["zscore_metrics"]:
        print(row["metric_name"],row["sample_days"],row["z_score"],row["confidence_badge"])


if __name__ == "__main__":
    main()
