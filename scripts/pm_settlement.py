"""Observed market paths and event vintages; never impute a missing leg."""
from datetime import date, datetime, timedelta
from statistics import mean

from pm_metrics import grade_variant, grade_event_matrix, grade_pair_trade, positive, number
from pm_sources import monthly, ny_day


def sessions(snap, a):
    ref = "^TWII" if a.endswith((".TW", ".TWO")) else "^GSPC"
    return sorted(d for d in snap["daily"][ref] if d <= snap["through"])


def close(snap, a, b, day):
    return positive(snap["daily"][a][day]) / positive(snap["daily"][b][day])


def expected_count(snap, a, b, day):
    default = 54 if a.endswith((".TW", ".TWO")) else 78
    # Both instruments must agree on a shortened session. Missing data is not a holiday.
    return max(snap["intraday"][sym].get("counts", {}).get(day, default) for sym in (a,b))


def samples(snap, a, b, day):
    x, y = snap["intraday"][a], snap["intraday"][b]
    left, right = x["bars"][day], y["bars"][day]
    times = sorted(left.keys() & right.keys())
    tw = a.endswith((".TW", ".TWO"))
    count = expected_count(snap,a,b,day)
    if len(times) < round(.85*count) or times[0] != ("09:00" if tw else "09:30"):
        raise ValueError(f"{day}: {len(times)}/{count} synchronized bars or missing open")
    opening = positive(x["opens"][day]) / positive(y["opens"][day])
    return [("OPEN", opening)] + [(t, positive(left[t]) / positive(right[t])) for t in times] + [
        ("CLOSE", close(snap, a, b, day))]


def ratio_atr(snap, a, b, day):
    dates = [d for d in sessions(snap, a) if d <= day][-15:]
    if len(dates) < 15 or dates[-1] != day:
        raise ValueError("ATR needs 14 sessions plus previous close")
    tr = []
    for prev, cur in zip(dates, dates[1:]):
        points = [close(snap, a, b, prev)] + [p for _, p in samples(snap, a, b, cur)]
        tr.append(max(points) - min(points))
    return positive(mean(tr))


def variant(snap, h):
    v, start = h["variant"], h["date"]
    a, b, n = v["long_ticker"], v["short_ticker"], v["horizon_days"]
    ds = [d for d in sessions(snap, a) if d >= start]
    if len(ds) <= n:
        return dict(status="PENDING", elapsed=max(len(ds)-1, 0), horizon=n)
    if ds[0] != start:
        raise ValueError("publication close missing")
    entry = close(snap, a, b, start)
    end = close(snap, a, b, ds[n])
    atr = ratio_atr(snap, a, b, start)
    return dict(entry_ratio=entry, exit_ratio=end, maturity=ds[n], horizon=n,
                **grade_variant(entry, end, v["expected_dir"], 100 * atr / entry))


def pair(snap, day, p):
    a, b = p["long"], p["short"]
    dates = [d for d in sessions(snap, a) if day <= d <= snap["through"]]
    if not dates:
        raise ValueError("no trading session")
    if (date.fromisoformat(snap["through"])-date.fromisoformat(dates[-1])).days > 1:
        raise ValueError("stale session calendar")
    points = [(d + " " + t, x) for d in dates for t, x in samples(snap, a, b, d)]
    entry = p["entry"]
    if p["trigger"] == "LIMIT":
        idx = next((i for i, (_, x) in enumerate(points) if x <= entry), None)
        if idx is None:
            return {"status":"NOT_TRIGGERED"}
        if points[idx][1] <= p["stop"]:
            return {"status":"GAP_THROUGH_STOP"}
        entry = points[idx][1]
    elif p["trigger"] == "BREAKOUT":
        idx = next((i for i, (_, x) in enumerate(points) if x >= entry), None)
        if idx is None:
            return {"status":"NOT_TRIGGERED"}
        entry = points[idx][1]
        if entry >= p["target"]:
            return {"status":"GAP_THROUGH_TARGET"}
    elif p["trigger"] == "OPEN":
        idx, entry = 0, points[0][1]
        if not p["stop"] < entry < p["target"]:
            return {"status":"OPEN_OUTSIDE_PLAN"}
    else:
        idx = 0  # historical reference only; no filled order is inferred
    path = points[idx:] if p["trigger"] == "REFERENCE" else points[idx+1:]
    if not path:
        path = points[idx:]
    result = grade_pair_trade(entry, p["target"], p["stop"], [x for _, x in path], liquidate=True)
    coverage = (len(points) - 2 * len(dates)) / sum(expected_count(snap,a,b,d) for d in dates)
    return dict(coverage=coverage, entry_at=points[idx][0], exit_at=path[result["exit_idx"]][0],
                entry_ratio=entry, planned_entry=p["entry"], **result)


def market_move(snap, sym, day):
    prices = snap["daily"].get(sym, {})
    prior = [d for d in prices if d < day]
    if not prior or day not in prices:
        return None
    prev = max(prior)
    if (date.fromisoformat(day) - date.fromisoformat(prev)).days > 5:
        return None
    x, y = number(prices[day]), number(prices[prev])
    return round((x-y)*100 if sym == "^TNX" else (x/positive(y)-1)*100, 7)


def event(snap, e):
    release = datetime.fromisoformat(e["release_at"])
    d = ny_day(release).date().isoformat()
    if d > snap["through"] or release > datetime.fromisoformat(snap["as_of"]):
        return dict(status="PENDING")
    joint = e["metric_scope"] == "PPI_JOINT_20261215"
    headline = None
    if (e.get("series") == "WPSFD49104" and e["metric_scope"] == "CORE_MOM") or joint:
        x, prelim = monthly(snap["bls"]["WPSFD49104"], e["period"])
        if joint:
            headline, hp = monthly(snap["bls"]["WPSFD4"], e["period"])
            prelim = prelim or hp
    else:
        row = snap["prints"][e["event_name"]]
        if row["metric_scope"] != e["metric_scope"] or not row["source"] or row["release_at"] != e["release_at"]:
            raise ValueError("wrong series or release")
        if row["vintage"] not in ("PRELIMINARY", "FINAL"):
            raise ValueError("unknown vintage")
        x, prelim = row["value"], row["vintage"] == "PRELIMINARY"
    y = market_move(snap, "^TNX", d)
    if joint and d in snap["daily"].get("^TNX", {}):
        y = round((snap["daily"]["^TNX"][d] - e["yield_reference_pct"]) * 100, 7)
    tx_key = e.get("tx_session", "") + "/" + e.get("tx_contract", "")
    tx = snap.get("tx", {}).get(tx_key) if e.get("tx_session","") <= snap["through"] else None
    result = grade_event_matrix(e["scenarios"], x, y, market_move(snap, "^GSPC", d), tx,
                                tick=e["tick"], joint=joint, headline=headline,
                                spy_pct=market_move(snap, "SPY", d))
    return dict(status="PRELIMINARY" if prelim else "FINAL", release_day=d, **result)
