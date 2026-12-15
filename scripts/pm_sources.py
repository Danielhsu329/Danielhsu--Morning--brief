"""Independent, read-only adapters. No model, cookies, trading or publishing."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from html import unescape
from urllib.parse import quote, urlencode

from daily_audit import TPE
from fetch_quant_metrics import http_get_text
from pm_metrics import positive


def ny_day(dt):
    # Windows does not ship an IANA tzdata database. US cash sessions post-2007.
    def sunday(m, d):
        start = date(dt.year, m, d)
        return start + timedelta(days=(6 - start.weekday()) % 7)
    dst = sunday(3, 8) <= dt.date() < sunday(11, 1)
    return dt.astimezone(timezone(timedelta(hours=-4 if dst else -5)))


def chart(raw, symbol, interval, cutoff):
    data = json.loads(raw)["chart"]["result"][0]
    if data["meta"]["symbol"].upper() != symbol.upper():
        raise ValueError("symbol mismatch")
    tw = symbol.endswith((".TW", ".TWO")) or symbol == "^TWII"
    prices, opens, counts = {}, {}, {}
    periods = data["meta"].get("tradingPeriods") or []
    if isinstance(periods, dict):
        periods = periods.get("regular", [])
    for group in periods:
        for session in group:
            stamp = datetime.fromtimestamp(session["start"], timezone.utc)
            key = (stamp.astimezone(TPE) if tw else ny_day(stamp)).date().isoformat()
            count = (session["end"]-session["start"]) // 300
            if key <= cutoff and count in ((54,) if tw else (42,78)):
                counts[key] = count
    bar = data["indicators"]["quote"][0]
    for stamp, opening, close in zip(data["timestamp"], bar["open"], bar["close"], strict=True):
        dt = datetime.fromtimestamp(stamp, timezone.utc)
        dt = dt.astimezone(TPE) if tw else ny_day(dt)
        day = dt.date().isoformat()
        if day > cutoff or close is None:
            continue
        if interval == "1d":
            prices[day] = positive(close)
        else:
            minute = dt.hour * 60 + dt.minute
            first, end = (540, 810) if tw else (570, 960)
            if day in counts:
                end = first + counts[day] * 5
            if minute < first or minute >= end or dt.second or minute % 5:
                continue
            if minute == first and opening is not None:
                opens[day] = positive(opening)
            prices.setdefault(day, {})[dt.strftime("%H:%M")] = positive(close)
    if not prices:
        raise ValueError("no data")
    return prices if interval == "1d" else {"bars": prices, "opens": opens, "counts": counts}


def bls(raw, series_id):
    doc = json.loads(raw)
    series = doc["Results"]["series"][0]
    if doc["status"] != "REQUEST_SUCCEEDED" or series["seriesID"] != series_id:
        raise ValueError("BLS series mismatch")
    obs = {}
    for row in series["data"]:
        if not re.fullmatch(r"M(0[1-9]|1[0-2])", row["period"]):
            continue
        key = row["year"] + "-" + row["period"][1:]
        prelim = any(n and (n.get("code") == "P" or "prelim" in n.get("text","").lower())
                     for n in row["footnotes"])
        obs[key] = {"level": row["value"], "preliminary": prelim}
    return obs


def monthly(obs, period):
    prev = (date.fromisoformat(period + "-01") - timedelta(days=1)).isoformat()[:7]
    a, b = obs[prev], obs[period]
    change = (Decimal(b["level"]) / Decimal(a["level"]) - 1) * 100
    return float(change.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)), a["preliminary"] or b["preliminary"]


def night(raw, session, contract):
    def clean(s):
        return re.sub(r"\s+", "", unescape(re.sub(r"<[^>]*>", "", s))).replace(",", "")
    if session.replace("-", "/") not in clean(raw) or "盤後交易時段" not in raw:
        raise ValueError("wrong TAIFEX session")
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw, re.I | re.S):
        cells = [clean(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.I | re.S)]
        if len(cells) >= 7 and cells[:2] == ["TX", contract]:
            return int(cells[6].replace("▼","").replace("▲","").replace("−","-"))
    raise ValueError("missing TX contract")


def collect(locks, friday):
    """Freeze actual source observations, including gaps. Never consume forecast prices."""
    now = datetime.now(TPE)
    if now < datetime.combine(friday + timedelta(days=1), datetime.min.time(), TPE).replace(hour=6):
        raise ValueError("wait until Saturday 06:00 Taipei for completed US session")
    snap = dict(as_of=now.isoformat(), through=friday.isoformat(), daily={}, intraday={},
                bls={}, tx={}, sources={}, errors={})
    symbols, intraday, tx, series = set(), set(), set(), set()
    for lock in locks:
        hook = lock["audit_hooks"]
        v, e = hook["variant"], hook["event_matrix"]
        age = (friday - date.fromisoformat(lock["date"])).days
        if age <= 30:
            for a, b in [(v["long_ticker"], v["short_ticker"])] + [(p["long"], p["short"]) for p in hook["pairs"]]:
                intraday.update((a, b))
                symbols.add("^TWII" if a.endswith((".TW", ".TWO")) else "^GSPC")
        if e and age <= 200:
            symbols.update(("^GSPC", "^TNX", "SPY"))
            if e["metric_scope"] == "PPI_JOINT_20261215":
                series.update(("WPSFD49104", "WPSFD4"))
            elif e.get("series") == "WPSFD49104":
                series.add("WPSFD49104")
            if "tx_session" in e and age <= 7:
                tx.add((e["tx_session"], e["tx_contract"]))
    jobs = []
    for sym in sorted(symbols | intraday):
        for interval in (("1d", "5m") if sym in intraday else ("1d",)):
            params = {"interval":interval, "includePrePost":"false"}
            if interval == "5m":
                params.update(period1=int((now - timedelta(days=59)).timestamp()), period2=int(now.timestamp()))
            else:
                params["range"] = "1y"
            url = "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(sym, safe="") + "?" + urlencode(params)
            jobs.append(("daily" if interval == "1d" else "intraday", sym, url,
                         lambda raw, s=sym, i=interval: chart(raw, s, i, snap["through"])))
    for key in sorted(series):
        jobs.append(("bls", key, "https://api.bls.gov/publicAPI/v1/timeseries/data/" + key,
                     lambda raw, k=key: bls(raw, k)))
    for session, contract in sorted(tx):
        params = dict(commodity_id="TX", marketCode=1, queryDate=session.replace("-", "/"), queryType=2)
        url = "https://www.taifex.com.tw/cht/3/futDailyMarketReport?" + urlencode(params)
        jobs.append(("tx", session + "/" + contract, url,
                     lambda raw, d=session, c=contract: night(raw, d, c)))

    def load(job):
        group, key, url, parse = job
        for _ in range(2):
            try:
                return parse(http_get_text(url, timeout=12)), None
            except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
                error = f"{type(exc).__name__}: {exc}"
        return None, error

    with ThreadPoolExecutor(max_workers=4) as pool:
        for (group, key, url, _), (value, error) in zip(jobs, pool.map(load, jobs)):
            tag = group + "/" + key
            snap["sources"][tag] = url
            if error:
                snap["errors"][tag] = error
            else:
                snap[group][key] = value
    return snap
