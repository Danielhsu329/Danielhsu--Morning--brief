"""Deterministic v2 publication checks. No network access and no inference."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re

from qa_inputs import BLOCK1, BLOCK2, BLOCK3, BLOCK4, chip_rows, historical, inputs_for, metric_key

D = Decimal


def num(x):
    if type(x) not in (float, int):
        return None
    value = D(str(x))
    return value if value.is_finite() else None


def pos(x):
    n = num(x)
    return n if n is not None and n > 0 else None


def rounded(x, places="0.01"):
    return float(x.quantize(D(places), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class QAIssue:
    rule_id: str
    severity: str
    path: str
    message: str
    source: str

    def __str__(self):
        return f"[{self.rule_id}] {self.path} · {self.message}"


class Gate:
    def __init__(self, auto_fix=False):
        self.issues = []
        self.auto_fix = auto_fix

    def issue(self, rule, message, warn=False):
        self.issues.append(QAIssue(rule, "WARNING" if warn else "ERROR", self.path, message, self.source))

    def earnings(self, row):
        rev = pos(row.get("revenue_bn"))
        if rev is None:
            self.issue("EARN_01","單季營收須為正數，單位 USD bn")
            return
        if rev > 200:
            self.issue("EARN_10X_CAP","單季營收超過 200B 內控門檻，請回查原表與單位")
        sector = row.get("sector","TECH")
        for key, low, high, rule in [
            ("consensus_revenue_bn", D(".5"),D("1.8"),"EARN_CONS_GAP"),
            ("prev_quarter_revenue_bn", D(".4"),D("2.5"),"EARN_QOQ_JUMP")]:
            if row.get(key) is not None:
                base = pos(row[key])
                if not base or not low <= rev/base <= high:
                    self.issue(rule, f"營收相對 {key} 超出 {low}～{high} 倍或缺乏有效基準")
        if row.get("capex_bn") is not None or row.get("fcf_bn") is not None:
            capex, fcf = num(row.get("capex_bn")), num(row.get("fcf_bn"))
            if capex is None or capex < 0 or fcf is None:
                self.issue("EARN_CFO_INPUT","須同時提供數值 FCF 及非負 CapEx")
            else:
                cfo = capex + fcf
                if sector in ("TECH","SOFTWARE","CLOUD") and 0 < cfo / rev < D(".08"):
                    self.issue("EARN_CFO_MARGIN","反推 CFO 利潤率低於 8%，請覆核分母量級")
                if "cfo_implied_usd_bn" in row and num(row["cfo_implied_usd_bn"]) != cfo.quantize(D(".01"),rounding=ROUND_HALF_UP):
                    self.issue("EARN_CFO_IDENTITY","申報 CFO 與 FCF 加 CapEx 不符")
        if row.get("market_cap_bn") is not None and sector in ("TECH","SOFTWARE","CLOUD","SEMI"):
            cap = pos(row["market_cap_bn"])
            if not cap or cap/(4*rev) < D(".8"):
                self.issue("EARN_PS_SANITY","市值缺乏有效基準或年化 P/S 低於 0.8")
        if row.get("key_segment_revenue_bn") is not None:
            seg = num(row["key_segment_revenue_bn"])
            if seg is None or not 0 <= seg <= rev:
                self.issue("EARN_SEG_INVALID","分部營收超出總營收範圍")
            elif seg/rev < D(".06"):
                self.issue("EARN_SEG_SHARE","核心分部占比低於 6%",True)

    def pair(self, p, prices, native=False, trigger=None):
        a, b = (p[k + "_leg"].split()[0] if native else p[k + "_ticker"] for k in ("long","short"))
        x, y = pos(prices.get(a)), pos(prices.get(b))
        cur = None
        if p.get("price_session","REGULAR") != "REGULAR":
            self.issue("PAIR_PRICE_SESSION","此版本只驗證同盤別正股收盤價，不可混用盤後價")
        if not x or not y or a == b:
            self.issue("PAIR_PRICE_MISSING", f"缺少同盤別有效收盤價或兩腿相同 {a}/{b}")
        else:
            cur = x/y
            for name, ref in (("long_price", x), ("short_price", y)):
                if (native or name in p) and num(p.get(name)) != ref:
                    self.issue("PAIR_SPOT_MISMATCH", f"{name} 與獨立收盤價 {ref} 不符")
            if self.auto_fix:
                p["current_ratio"] = rounded(cur, ".000001")
            reported = pos(p.get("current_ratio"))
            if not reported or abs(reported/cur-1) > D(".005"):
                self.issue("PAIR_RATIO_MISMATCH", f"比值與 {a}/{b} 收盤價比 {cur:.6f} 相差逾 0.5% 或缺值")

        ent, tp, sl = (pos(p.get(k + "_ratio")) for k in ("entry", "target", "stop"))
        if not all((ent, tp, sl)):
            self.issue("PAIR_MISSING_LEVELS","進場、停利、停損均須為正數")
            return
        if not sl < ent < tp:
            self.issue("PAIR_ORDER_INVALID","須符合停損 < 進場 < 停利")
            return
        rr = (tp-ent)/(ent-sl)
        key = "reward_risk_ratio" if native else "planned_rr"
        if self.auto_fix:
            p[key] = rounded(rr)
        reported = pos(p.get(key))
        tolerance = D(".03") if native else D(".05")
        if not reported or abs(rr-reported) > tolerance:
            self.issue("PAIR_RR_MISMATCH", f"計畫損益比應為 {rr:.2f}x，容許差 {tolerance}")
        if native and not self.auto_fix and reported and not re.search(r"(?<![\d.])" + re.escape(f"{reported:.2f}x"), str(p.get("reward_risk",""))):
            self.issue("PAIR_RR_TEXT", f"損益比文字須包含 {reported:.2f}x")
        if cur and abs(ent/cur-1) > D(".01") and not p.get("entry_basis") and trigger != "LIMIT":
            self.issue("PAIR_ENTRY_BASIS","進場比值偏離現價逾 1%，缺少進場依據",True)

    def straddle(self, row):
        spot, strike, c, p = (pos(row.get(k)) for k in ("spot_price","strike","call_price","put_price"))
        if not all((spot, strike, c, p)):
            self.issue("STRADDLE_INCOMPLETE","現貨、履約價、買權與賣權須為正數")
            return
        total = c+p
        move = 100*total/spot
        if self.auto_fix:
            row.update(straddle_price=rounded(total), implied_move_pct=rounded(move))
        price, pct = pos(row.get("straddle_price")), pos(row.get("implied_move_pct"))
        if not price or abs(total-price) > D(".005"):
            self.issue("STRADDLE_SUM_ERR", f"跨式價格應等於 Call + Put = {total}")
        if abs(strike/spot-1) > D(".005"):
            self.issue("STRADDLE_OFF_ATM","履約價偏離現貨逾 0.5%",True)
        if abs(c-p)/total > D(".2"):
            self.issue("STRADDLE_ASYMMETRY","買賣權價差逾總權利金 20%",True)
        if not pct or abs(pct-move) > D(".05"):
            self.issue("STRADDLE_MOVE_ERR", f"跨式隱含波動幅度應為 {move:.2f}%")

    def zscore(self, n, z, active):
        if type(n) is not int or n < 1:
            self.issue("ZSCORE_NO_N","缺少有效觀測筆數 sample_days")
        elif n < 20:
            self.issue("ZSCORE_TINY_N",f"樣本僅 {n} 日，禁止亮燈",not active)
        elif n < 60:
            self.issue("ZSCORE_BELOW_60D",f"樣本僅 {n} 日，須標示低信心",True)
        if num(z) is None:
            self.issue("ZSCORE_INVALID","Z 值須為有限數值")

    def event(self, matrix, title, labels, joint=False):
        scope = matrix.get("metric_scope")
        rows = matrix["scenarios"]
        if re.search("PPI|CPI|PCE", f"{matrix.get('event_name','')} {title}", re.I):
            words = {"HEADLINE":r"整體|\bheadline\b", "CORE":r"核心(?!二元事件)|\bcore\b",
                     "NARROW_CORE":r"窄口徑核心|ex-food/energy/trade|narrow core"}
            allowed = {"CORE_MOM","CORE_YOY","HEADLINE_MOM","HEADLINE_YOY","NARROW_CORE_MOM"}
            if joint and scope == "PPI_JOINT_20261215":
                required = [words["CORE"], words["HEADLINE"]]
            elif scope in allowed:
                required = [words[scope.rsplit("_",1)[0]]]
            else:
                required = []
                self.issue("EVT_SCOPE_MISSING","通膨事件須鎖定有效統計口徑")
            for i, text in enumerate([title, *labels]):
                if any(not re.search(pattern, text, re.I) for pattern in required):
                    loc = f"情境 {i}" if i else "標題"
                    self.issue("EVT_SCOPE_UNDISPLAYED", f"{loc} 未標示 {scope} 對應口徑")
                if scope in allowed:
                    monthly = re.search(r"MoM|月增|月減|月變動", text, re.I)
                    yearly = re.search(r"YoY|年增|年減|年變動", text, re.I)
                    if (scope.endswith("MOM") and yearly and not monthly) or (scope.endswith("YOY") and monthly and not yearly):
                        self.issue("EVT_PERIOD_MISMATCH", f"標題或情境 {i} 的年月口徑與 {scope} 衝突")
        probs = [num(s.get("prob")) for s in rows]
        if len(rows) < 2 or any(v is None or not 0 <= v <= 1 for v in probs) or abs(sum(probs)-1) > D(".000001"):
            self.issue("EVT_PROB_SUM","機率須介於 0 和 1 且合計為 1")
        prev = None
        for i, s in enumerate(rows):
            lo, hi = (s[k] if k in s else s[k+"_val"] for k in ("min","max"))
            l = D("-Infinity") if lo is None and i == 0 else num(lo)
            h = D("Infinity") if hi is None and i == len(rows)-1 else num(hi)
            if l is None or h is None or l > h:
                self.issue("EVT_RANGE_INVALID", f"情境 {i+1} 範圍無效")
            elif prev is not None and l <= prev:
                self.issue("EVT_RANGE_OVERLAP", f"情境 {i+1} 重疊或排序錯誤")
            prev = h

    def at(self, path, source):
        self.path, self.source = path, source

    def corr(self, pair, label):
        if pair == "SPY_VS_US10Y_YIELD" and "股債正相關" in label:
            self.issue("TERM_CORR_LABEL","請區分股價與殖利率相關性和股債價格相關性",True)

    def flat(self, data):
        for i, row in enumerate(data.get("earnings_popups", [])):
            self.at(f"earnings_popups[{i}]", "earnings")
            self.earnings(row)
        for i, row in enumerate(data.get("pairs", [])):
            self.at(f"pairs[{i}]", "pairs")
            self.pair(row, data.get("appendix_spot_prices", {}))
        m = data.get("event_matrix")
        if m is not None:
            self.at("event_matrix","event_matrix")
            self.event(m, m.get("display_title",""), [s.get("trigger_label","") for s in m["scenarios"]])
        for i, row in enumerate(data.get("atm_straddles", [])):
            self.at(f"atm_straddles[{i}]", "options")
            self.straddle(row)
        for i, row in enumerate(data.get("zscore_metrics", [])):
            self.at(f"zscore_metrics[{i}]", row.get("metric_name") or "zscore_metrics")
            self.zscore(row.get("sample_days"),row.get("z_score"),bool(row.get("alert_active")))
        corr = data.get("stock_yield_corr", {})
        self.at("stock_yield_corr","correlation")
        self.corr(corr.get("pair"),corr.get("label",""))

    def native(self, data):
        tv, hooks = data["tactical_v2"], data["audit_hooks"]
        self.at("qa_inputs","quant_latest")
        evidence = inputs_for(data)
        if (evidence.get("date") != data["meta"]["date"] or not evidence.get("source")
                or evidence.get("price_session") != "REGULAR"):
            self.issue("QA_INPUTS","缺少同日收盤行情與樣本數來源")
        prices = evidence.get("spot_prices",{})
        samples = evidence.get("sample_days",{})
        fund = tv["decision_header"].get("event_fundamental_delta", {})
        if fund.get("triggered"):
            self.at("decision_header.event_fundamental_delta.accounting_audit","accounting_audit")
            r = fund.get("accounting_audit") or {}
            self.earnings(dict(r, revenue_bn=r.get("total_rev_usd_bn"),
                consensus_revenue_bn=r.get("est_rev_usd_bn"), key_segment_revenue_bn=r.get("segment_rev_usd_bn"),
                capex_bn=r.get("capex_usd_bn"), fcf_bn=r.get("fcf_usd_bn"),
                market_cap_bn=r.get("market_cap_usd_bn", r.get("market_cap_bn")),
                prev_quarter_revenue_bn=r.get("prev_quarter_rev_usd_bn", r.get("prev_quarter_revenue_bn"))))
            if any(num(r.get(k)) is None for k in ("est_rev_usd_bn","segment_rev_usd_bn","capex_usd_bn","fcf_usd_bn")):
                self.issue("EARN_INCOMPLETE","缺少共識、分部或現金流數值")
            elif pos(r.get("total_rev_usd_bn")):
                rev = pos(r["total_rev_usd_bn"])
                if num(r["segment_rev_usd_bn"])/rev < D(".05"):
                    self.issue("EARN_SEG_FLOOR","核心分部占比低於既有 5% 下限")
                margin = (num(r["capex_usd_bn"])+num(r["fcf_usd_bn"]))/rev
                if not D(".05") <= margin <= D(".85") and not any(i.rule_id == "EARN_CFO_MARGIN" for i in self.issues):
                    self.issue("EARN_CFO_MARGIN","反推 CFO 利潤率超出既有 5%～85% 範圍")

        b2, b3 = tv[BLOCK2], tv[BLOCK3]
        im = b2.get("implied_move", {})
        for sym in ("spy","qqq"):
            self.at(f"{BLOCK2}.implied_move.{sym}",sym+"_atm_straddle")
            self.straddle(option_row(im, prices, sym))
            if not historical(data):
                opt = evidence.get("options",{}).get(sym,{})
                if any(not pos(opt.get(k)) or num(im.get(sym+"_"+k)) != num(opt[k])
                       for k in ("strike","call_mid","put_mid")):
                    self.issue("STRADDLE_QUOTE_MISMATCH","履約價或權利金與獨立行情快照不符")
        rc = b2.get("real_eyg_and_corr", {})
        if rc.get("spy_10y_yield_corr_20d") is not None:
            self.at(f"{BLOCK2}.real_eyg_and_corr","correlation")
            self.corr("SPY_VS_US10Y_YIELD",rc.get("regime_label",""))
        self.at(BLOCK3,"event_matrix")
        matrix = hooks.get("event_matrix")
        if matrix is not None:
            self.event(matrix,b3["event_banner"],[s["scenario"] for s in b3["payoff_matrix"]],historical(data))
        elif b3.get("payoff_matrix"):
            self.issue("EVT_SCOPE_MISSING","缺少事件機讀矩陣")

        triggers = {p["pair_id"]:p["trigger"] for p in hooks["pairs"]}
        for idx, row in enumerate(tv[BLOCK4]):
            self.at(f"{BLOCK4}[{idx}]","pairs")
            self.pair(row,prices,True,triggers.get(row["id"]))
            if row.get("zscore_60d") is not None:
                key = pair_key(row)
                self.at(self.path+".zscore_60d",key)
                self.zscore(samples.get(key),row["zscore_60d"],False)
        for section, field, key in (
                ("vix_term_structure","zscore_60d","vix_term_structure"),
                ("credit_pulse","zscore_60d","credit_pulse_hyg_lqd"),
                ("market_breadth","rsp_spy_z60","breadth_rsp_spy"),
                ("market_breadth","sox_spy_z60","semi_sox_spy")):
            z = b2.get(section,{}).get(field)
            if z is not None:
                self.at(f"{BLOCK2}.{section}.{field}",key)
                self.zscore(samples.get(key),z,False)
        threshold = data.get("handoff",{}).get("z_threshold",1.5)
        if not historical(data):
            self.at(BLOCK1,"tw_chips")
            for source, expected in chip_rows(evidence["tw_chips"],threshold).items():
                matches = [r for r in tv[BLOCK1]["alerts"] if metric_key(r)==source]
                if len(matches)!=1 or any(matches[0].get(k)!=v for k,v in expected.items() if k!="signal"):
                    self.at(BLOCK1+"."+source,source)
                    self.issue("TW_CHIP_DRIFT","籌碼指標缺漏、重複或與官方快照不一致")
        for i, row in enumerate(tv[BLOCK1]["alerts"]):
            z = row.get("zscore")
            if historical(data) and row.get("z_window") == "結構警戒" and z == -1.45:
                continue
            key = metric_key(row)
            self.at(f"{BLOCK1}.alerts[{i}]", key)
            active = row.get("alert_active") or str(row.get("severity","")).startswith("extreme")
            if z is None and not active:
                continue
            n = samples.get(key)
            supplied = row.get("sample_days",n if historical(data) else None)
            if supplied != n or type(supplied) is not type(n):
                self.issue("ZSCORE_N_MISMATCH","樣本數與行情快照不符")
            self.zscore(n, z, active or (num(z) is not None and abs(z) >= threshold))


def pair_key(row):
    a, b = (row[k+"_leg"].split()[0].lower() for k in ("long","short"))
    region = "tw" if a.endswith((".tw",".two")) else "us"
    return f"pair_{region}_{a.split('.')[0]}_{b.split('.')[0]}"


def option_row(im, prices, sym):
    return dict(spot_price=prices.get(sym.upper()), strike=im.get(sym+"_strike"),
                call_price=im.get(sym+"_call_mid"), put_price=im.get(sym+"_put_mid"),
                straddle_price=im.get(sym+"_straddle_usd"), implied_move_pct=im.get(sym+"_straddle_pct"))


def run_v2_qa_gate(brief, auto_fix=False):
    """Validation is read-only for signed or native data. Flat drafts may opt in to derivation."""
    gate = Gate(auto_fix)
    gate.at("brief","schema")
    try:
        if "tactical_v2" in brief or "schema_version" in brief or "audit_hooks" in brief:
            if auto_fix:
                raise ValueError("use precompute_qa.py on an unsigned draft")
            gate.native(brief)
        elif set(brief).intersection({"earnings_popups","pairs","event_matrix","atm_straddles","zscore_metrics","stock_yield_corr"}):
            gate.flat(brief)
        else:
            gate.issue("QA_SCHEMA","未辨識到可驗證的晨報資料")
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError, ArithmeticError) as exc:
        gate.issue("QA_SCHEMA",f"資料結構錯誤 {exc}")
    return not any(i.severity == "ERROR" for i in gate.issues), gate.issues
