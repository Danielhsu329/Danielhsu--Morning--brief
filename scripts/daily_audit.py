"""Bind to the source brief. The settlement program never accepts scores from it."""
import hashlib
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pm_metrics import check_matrix, number, positive

ROOT = Path(__file__).resolve().parents[1]
TPE = timezone(timedelta(hours=8))
START = "2026-12-15"
BLOCK3 = "block3_event_payoff_and_hard_triggers"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def write(path, obj, *, once=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = obj if isinstance(obj, str) else encode(obj)
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w",
                                    encoding="utf-8", newline="\n")
    tmp = Path(f.name)
    try:
        with f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if once:
            try:
                os.link(tmp, path)
            except FileExistsError:
                if path.read_text(encoding="utf-8") != text:
                    raise ValueError(f"immutable record conflicts with {path}")
        else:
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def brief_path(root, day):
    return root / "data/audit" / ("brief_" + date.fromisoformat(day).strftime("%Y%m%d") + ".json")


def alerts(tv,threshold=1.5):
    return {r["metric"]: number(r["zscore"]) for r in tv["block1_anomalies_and_zscores"]["alerts"]
            if r.get("zscore") is not None and abs(number(r["zscore"])) >= threshold}


def bind_forward(data, plan, anchor=None):
    """Compile authored assumptions plus Block 3/4 numbers into a single daily contract."""
    day, tv = data["meta"]["date"], data["tactical_v2"]
    if plan["date"] != day or day <= START:
        raise ValueError("need a new, same-day forecast plan")
    current = date.fromisoformat(day)
    week = (current - timedelta(days=current.weekday())).isoformat()
    typed = anchor and anchor.get("schema_version")=="2.0.0"
    if anchor and not typed and anchor["effective_week"] != week:
        raise ValueError("stale weekly anchor")
    v = dict(plan["variant"], proxy_type="ratio", entry_basis="PUBLICATION_CLOSE")
    e = plan["event_matrix"]
    if e is not None:
        e = dict(e)
        e["scenarios"] = [dict(sc, prob=number(row["prob_pct"])/100)
                          for sc,row in zip(e["scenarios"],tv[BLOCK3]["payoff_matrix"],strict=True)]
    pairs = []
    for row in tv["block4_relative_value_pairs"]:
        pair_id = row["id"]
        rule = plan["pairs"][pair_id]
        p = dict(pair_id=pair_id, trigger=rule["trigger"], long=row["long_leg"].split()[0],
                 short=row["short_leg"].split()[0], entry=row["entry_ratio"],
                 target=row["target_ratio"], stop=row["stop_ratio"])
        multiple = (anchor or {}).get("pair_stop_atr_multiple")
        if typed:
            locked = next(x for x in anchor["active_pairs"] if x["pair_id"]==pair_id)
            if locked["stop_mode"]=="ATR_1_5X":
                multiple = max(1.5,anchor["post_mortem_overrides"]["pair_stop_atr_mult"])
        if multiple:
            minimum = positive(multiple) * positive(rule["ratio_atr14"])
            if p["entry"] - p["stop"] + 1e-10 < minimum:
                raise ValueError(f"{pair_id}: regenerate Block 4 with stop <= {p['entry'] - minimum:.6f} and updated R/R")
            p["ratio_atr14"] = rule["ratio_atr14"]
        pairs.append(p)
    data["audit_hooks"] = dict(mode="FORWARD", date=day, variant=v, event_matrix=e, pairs=pairs,
                               z_signals=alerts(tv,data.get("handoff",{}).get("z_threshold",1.5)),
                               redlines=redlines(tv), weekly_anchor=anchor or {})
    verify_hooks(data)
    return data


def redlines(tv):
    gates = tv[BLOCK3]["hard_triggers"]
    rows = []
    for name, flag in (("add_risk_gates", "met"), ("stop_hedge_gates", "triggered")):
        for g in gates[name]:
            row = {"id": g["indicator"], "triggered": g[flag], "rule": g["rule"]}
            # A pending rollover is retained, never treated as a pass or a failed trade.
            if flag == "met" and g[flag] is None and type(g.get("foreign_oi_threshold")) is int:
                row.update(status="PENDING", reason=g.get("distance") or g.get("current") or "新倉條件待確認")
            rows.append(row)
    return rows


def dec15(data):
    """Retrospective reconstruction. No invented SPX or TX ranges."""
    if data["meta"]["date"] != START:
        raise ValueError("historical builder is only for Dec 15")
    tv = data["tactical_v2"]
    move = tv["block2_vol_and_cross_asset_thermometer"]["implied_move"]["spy_straddle_pct"]
    rows = [
        dict(id="A", prob=.25, min=None, max=0, us10y_bps=[None, -11], spy_pct=[move, None]),
        dict(id="B", prob=.50, min=.1, max=.2, us10y_bps=[-6, 4], spy_pct=[-move, move]),
        dict(id="C", prob=.25, min=.3, max=None, us10y_bps=[14, None]),
    ]
    return {
        "mode": "BACKFILL", "date": START,
        "variant": dict(thesis_id="VAR-20261215", proxy_type="ratio", long_ticker="AVGO",
                        short_ticker="ORCL", expected_dir="UP", horizon_days=5,
                        entry_basis="PUBLICATION_CLOSE", reference_ratio=tv["block4_relative_value_pairs"][0]["current_ratio"]),
        "event_matrix": dict(event_name="US_2026_11_PPI", metric_scope="PPI_JOINT_20261215",
                             release_at="2026-12-15T21:30:00+08:00", period="2026-11",
                             tick=.1, scenarios=rows, yield_reference_pct=4.86,
                             predicates=["core <= 0 AND headline <= -0.3",
                                         "0.1 <= core <= 0.2 AND -0.2 <= headline <= -0.1",
                                         "core >= 0.3 OR headline >= 0"]),
        "pairs": [dict(pair_id=p["id"], long=p["long_leg"].split()[0],
                       short=p["short_leg"].split()[0], entry=p["entry_ratio"],
                       target=p["target_ratio"], stop=p["stop_ratio"],
                       trigger="LIMIT" if p["id"] == "PAIR-US-01" else "REFERENCE")
                  for p in tv["block4_relative_value_pairs"]],
        "z_signals": alerts(tv), "redlines": redlines(tv),
    }


def verify_hooks(data):
    day, h, tv = data["meta"]["date"], data["audit_hooks"], data["tactical_v2"]
    date.fromisoformat(day)
    if h["date"] != day or h["mode"] != ("BACKFILL" if day == START else "FORWARD"):
        raise ValueError("wrong audit date or cohort")
    if day == START and h != dec15(data):
        raise ValueError("historical assumptions changed")
    v = h["variant"]
    if not v["thesis_id"] or v["expected_dir"] not in ("UP", "DOWN") or v["proxy_type"] != "ratio":
        raise ValueError("invalid variant")
    if v["entry_basis"] != "PUBLICATION_CLOSE" or v["horizon_days"] not in (3, 4, 5) or type(v["horizon_days"]) is not int:
        raise ValueError("need publication close and 3–5 trading sessions")
    def tickers(a, b):
        if a == b or not all(re.fullmatch(r"[A-Z0-9.^=-]{1,24}", x) for x in (a, b)):
            raise ValueError("invalid pair symbols")
        if a.endswith((".TW", ".TWO")) != b.endswith((".TW", ".TWO")):
            raise ValueError("ratio requires a shared session")
    tickers(v["long_ticker"], v["short_ticker"])
    event = h["event_matrix"]
    rows = tv[BLOCK3]["payoff_matrix"]
    if event is not None:
        if not event["event_name"] or not event["metric_scope"]:
            raise ValueError("missing event or scope")
        release = datetime.fromisoformat(event["release_at"])
        if not release.tzinfo or release.astimezone(TPE).date().isoformat() < day:
            raise ValueError("invalid event timestamp")
        joint = event["metric_scope"] == "PPI_JOINT_20261215"
        if joint and day != START:
            raise ValueError("historical predicate not reusable")
        check_matrix(event["scenarios"], event["tick"], joint)
        for sc, prose in zip(event["scenarios"], rows, strict=True):
            if abs(sc["prob"] * 100 - number(prose["prob_pct"])) > 1e-9:
                raise ValueError("event probability differs from brief")
            if not joint and (not all(k in sc for k in ("us10y_bps", "spx_pct", "tx_night_pts"))
                              or sc["id"] != prose.get("id", prose["scenario"].split("｜")[0].split()[-1])):
                raise ValueError("bind all three assets and ordered scenario IDs")
        if not joint:
            if event.get("series") == "WPSFD49104":
                if event["metric_scope"] != "CORE_MOM" or event["tick"] != 0.1:
                    raise ValueError("WPSFD49104 requires a core MoM at 0.1pp")
                date.fromisoformat(event["period"] + "-01")
            if date.fromisoformat(event["tx_session"]) < release.astimezone(TPE).date():
                raise ValueError("night session predates release")
            if not re.fullmatch(r"\d{6}", event["tx_contract"]):
                raise ValueError("lock TX contract")
    elif rows:
        raise ValueError("event matrix is missing")
    pairs = tv["block4_relative_value_pairs"]
    if len({p["pair_id"] for p in h["pairs"]}) != len(pairs):
        raise ValueError("pair IDs not unique")
    for p, prose in zip(h["pairs"], pairs, strict=True):
        tickers(p["long"], p["short"])
        if p["trigger"] not in (("LIMIT", "REFERENCE") if day == START else ("LIMIT", "OPEN", "BREAKOUT")):
            raise ValueError("unsupported entry rule")
        if not positive(p["stop"]) < positive(p["entry"]) < positive(p["target"]):
            raise ValueError("invalid risk unit")
        if (p["pair_id"] != prose["id"] or any(p[k] != prose[k + "_ratio"] for k in ("entry", "target", "stop"))
                or any(p[k] != prose[k+"_leg"].split()[0] for k in ("long", "short"))):
            raise ValueError("pair diverged from Block 4")
    threshold = h.get("weekly_anchor",{}).get("post_mortem_overrides",{}).get("zscore_alert_threshold",1.5)
    if h["z_signals"] != alerts(tv,threshold) or h["redlines"] != redlines(tv):
        raise ValueError("discipline hooks diverged from brief")
    if any(type(r["triggered"]) is not bool
           and not (r["triggered"] is None and r.get("status") == "PENDING" and r.get("reason"))
           for r in h["redlines"]):
        raise ValueError("trigger must be boolean")


def effective_metrics(data,chips):
    limit = data.get("handoff",{}).get("z_threshold",chips["alert_threshold"])
    return [dict(m,alert_active=m["sample_days"]>=20 and abs(m["z_score"])>=limit)
            for m in chips["zscore_metrics"]]


def seal(root, data, *, now=None):
    verify_hooks(data)
    h = data["audit_hooks"]
    path = brief_path(root, h["date"])
    payload = {"date": h["date"], "audit_hooks": h, "brief_sha256": digest(data)}
    chips = data.get("qa_inputs",{}).get("tw_chips")
    if chips:
        payload.update(zscore_metrics=effective_metrics(data,chips),latest_raw=chips["latest_raw"])
    if path.exists():
        old = checked_lock(path)
        if any(old[key] != value for key, value in payload.items()):
            raise ValueError("attempt to revise sealed forecast")
        return old
    now = (now or datetime.now(TPE)).astimezone(TPE).replace(microsecond=0)
    if h["mode"] == "FORWARD":
        if now.date().isoformat() != h["date"] or now.hour >= 9:
            raise ValueError("cannot backdate a pre-open brief")
        if h["event_matrix"] and now >= datetime.fromisoformat(h["event_matrix"]["release_at"]):
            raise ValueError("event already released")
    payload["sealed_at"] = now.isoformat()
    payload["sha256"] = digest(payload)
    write(path, payload, once=True)
    return payload


def checked_lock(path):
    obj = read(path)
    if obj["sha256"] != digest({k:v for k,v in obj.items() if k != "sha256"}):
        raise ValueError(f"corrupt seal {path.name}")
    if path.name != brief_path(ROOT, obj["date"]).name or obj["date"] != obj["audit_hooks"]["date"]:
        raise ValueError("seal filename mismatch")
    source = path.parents[1] / (obj["date"] + ".json")
    data = read(source)
    verify_hooks(data)
    chips = data.get("qa_inputs",{}).get("tw_chips")
    if chips and (obj.get("zscore_metrics")!=effective_metrics(data,chips) or obj.get("latest_raw")!=chips["latest_raw"]):
        raise ValueError("changed Taiwan chip receipt")
    if obj["brief_sha256"] != digest(data) or obj["audit_hooks"] != data["audit_hooks"]:
        raise ValueError(f"changed brief {source.name}")
    return obj
