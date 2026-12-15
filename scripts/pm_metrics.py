"""Pure calculations. Inputs use percent points, basis points and price ratios."""
import math
from decimal import Decimal
from statistics import mean


def number(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError(f"not a finite number: {x!r}")
    return x


def positive(x):
    if number(x) <= 0:
        raise ValueError("expected a positive number")
    return x


def fraction(n, d):
    return n / d if d else None


def grade_variant(entry_val, exit_val, expected_dir, atr_pct):
    if expected_dir not in ("UP", "DOWN"):
        raise ValueError("expected UP or DOWN")
    entry, close, atr = (Decimal(str(positive(x))) for x in (entry_val, exit_val, atr_pct))
    ret = (close - entry) * 100 / entry
    signed = ret if expected_dir == "UP" else -ret
    multiple = signed / atr
    status = "HIT" if multiple >= Decimal("0.5") else "MISS" if multiple <= Decimal("-0.5") else "NOISE"
    return dict(realized_ret_pct=float(ret), signed_alpha_pct=float(signed),
                atr_pct=atr_pct, atr_multiple=float(multiple), status=status)


def variant_summary(rows):
    hits = [r["signed_alpha_pct"] for r in rows if r["status"] == "HIT"]
    misses = [r["signed_alpha_pct"] for r in rows if r["status"] == "MISS"]
    n = len(hits) + len(misses)
    return dict(hit=len(hits), miss=len(misses), noise=sum(r["status"] == "NOISE" for r in rows),
                n=n, hit_rate=fraction(len(hits), n),
                avg_alpha_pct=mean(hits + misses) if n else None,
                payoff=mean(hits) / abs(mean(misses)) if hits and misses else None)


ASSETS = ("us10y_bps", "spx_pct", "tx_night_pts", "spy_pct")


def inside(x, bounds):
    lo, hi = bounds
    return (lo is None or x >= lo) and (hi is None or x <= hi)


def check_matrix(rows, tick=0.1, joint=False):
    positive(tick)
    if len(rows) < 2 or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("need ordered, distinct scenarios")
    ps = [number(r["prob"]) for r in rows]
    if min(ps) < 0 or max(ps) > 1 or abs(math.fsum(ps) - 1) > 1e-9:
        raise ValueError("invalid probabilities")
    for i, row in enumerate(rows):
        lo, hi = row["min"], row["max"]
        if not joint and i and (lo is None or rows[i-1]["max"] is None or
                                not math.isclose(lo - rows[i-1]["max"], tick, abs_tol=1e-10)):
            raise ValueError("overlap or gap in ordered scenarios")
        for x in [lo, hi]:
            if x is not None and not math.isclose(number(x) / tick, round(x / tick), abs_tol=1e-8):
                raise ValueError("boundary off grid")
        for bounds in [[lo, hi]] + [row[a] for a in ASSETS if a in row]:
            a, b = bounds
            if a is not None:
                number(a)
            if b is not None:
                number(b)
            if a is not None and b is not None and a > b:
                raise ValueError("reversed interval")


def grade_event_matrix(scenarios, actual_print, actual_10y_bps=None, actual_spx_pct=None,
                       actual_tx_pts=None, *, tick=0.1, joint=False, headline=None, spy_pct=None):
    check_matrix(scenarios, tick, joint)
    x = number(actual_print)
    if not math.isclose(x / tick, round(x / tick), abs_tol=1e-8):
        raise ValueError("print off declared grid")
    if joint:
        # Historical 15 Dec matrix has AND, AND, OR predicates. Never force a residual into B.
        y = number(headline)
        match = [i for i, ok in enumerate((x <= 0 and y <= -0.3,
                                           0.1 <= x <= 0.2 and -0.2 <= y <= -0.1,
                                           x >= 0.3 or y >= 0)) if ok]
    else:
        match = [i for i, r in enumerate(scenarios) if inside(x, (r["min"], r["max"]))]
    if len(match) != 1:
        raise ValueError("print has no unique predeclared scenario")
    k = match[0]
    sc = scenarios[k]
    ps = [r["prob"] for r in scenarios]
    score = mean((math.fsum(ps[:i+1]) - int(i >= k))**2 for i in range(len(ps)-1))
    obs = dict(zip(ASSETS, (actual_10y_bps, actual_spx_pct, actual_tx_pts, spy_pct)))
    checks, reversed_assets = {}, []
    for key, value in obs.items():
        if key not in sc or sc[key] == [None, None]:
            continue
        lo, hi = sc[key]
        checks[key] = None if value is None else inside(number(value), (lo, hi))
        if value is not None:
            limit = 5 if key == "us10y_bps" else 0
            if (lo is not None and lo > 0 and value < -limit) or (hi is not None and hi < 0 and value > limit):
                reversed_assets.append(key)
    return dict(matched_scenario=sc["id"], probability=ps[k], rps_score=score,
                actual_print=x, headline=headline, actual=obs, expected={a: sc[a] for a in checks},
                transmission_hit=checks, decoupling_alert=bool(reversed_assets),
                reversed_assets=reversed_assets)


def grade_pair_trade(entry, target, stop, daily_ratios, *, liquidate=False):
    """Ordered synchronized samples, starting immediately after a confirmed entry.
    Stop at first observed price (including gaps), limit profit capped at target.
    """
    if not positive(stop) < positive(entry) < positive(target) or not daily_ratios:
        raise ValueError("need stop < entry < target and nonempty path")
    path = [positive(x) for x in daily_ratios]
    unit = entry - stop
    idx, price = len(path) - 1, path[-1]
    status = "WEEK_CLOSE" if liquidate else "OPEN"
    for i, ratio in enumerate(path):
        if ratio <= stop or ratio >= target:
            status = "HIT_SL" if ratio <= stop else "HIT_TP"
            idx, price = i, min(ratio, target)
            break
    def r(x):
        return (x - entry) / unit
    held = [entry] + path[:idx] + [price]
    after = path[idx+1:] if status == "HIT_SL" else []
    post = r(max(after)) if after else None
    closed = status != "OPEN"
    return dict(status=status, exit_idx=idx, exit_ratio=price if closed else None,
                mark_ratio=price, ret_pct=(price - entry) / entry * 100,
                realized_r=r(price) if closed else None, mark_r=r(price),
                mfe_r=r(max(held)), mae_r=r(min(held)), planned_rr=r(target),
                post_stop_mfe_r=post, washout_flag=bool(after and
                    Decimal(str(max(after))) - Decimal(str(entry)) >
                    Decimal("1.5") * (Decimal(str(entry)) - Decimal(str(stop)))))
