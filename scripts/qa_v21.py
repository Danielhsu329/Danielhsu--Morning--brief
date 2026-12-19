"""Cross-check displayed v2.1 numbers against the edition and an actual ARES response.

The short *_bn names in the supplied flat QA example already denote 億元.
Only native *_twd_bn fields are billions and need the factor of ten.
"""
from decimal import Decimal as D, ROUND_HALF_UP
import re

from brief_qa import QAIssue, num, pos
from qa_inputs import BLOCK1, BLOCK2, BLOCK3, BLOCK4, metric_key, z_counts


def issue(rule, path, message, warn=False):
    return QAIssue(rule, "WARNING" if warn else "ERROR", path, message, "brief_v21")


def check_tsm_adr_premium(adr_usd, usd_twd, tw2330_close, reported_implied_twd,
                          reported_premium_pct, tol_pct=.05, tol_twd=1.5):
    path = "block01.tsm_adr"
    usd, fx, close = map(pos, (adr_usd, usd_twd, tw2330_close))
    if not all((usd, fx, close)):
        return [issue("QA-ADR-INPUT", path, "ADR、當期 USD/TWD 與台股收盤價須為正數")]
    twd = usd * fx / 5
    premium = (twd / close - 1) * 100
    findings = []
    if not pos(reported_implied_twd) or abs(num(reported_implied_twd) - twd) > num(tol_twd):
        findings.append(issue("QA-ADR-01", path + ".implied_twd", f"按當期匯率應折合 {twd:,.2f} 元"))
    if num(reported_premium_pct) is None or abs(num(reported_premium_pct) - premium) > num(tol_pct):
        findings.append(issue("QA-ADR-02", path + ".premium_pct", f"按當期匯率溢價應為 {premium:+.2f}%"))
    return findings


def check_extreme_zscore_count(subtitle_text, signals, threshold=1.5):
    path = "block01.subtitle"
    if not pos(threshold) or any(s.get("z_score") is not None and num(s["z_score"]) is None for s in signals):
        return [issue("QA-ZCNT-02", path, "門檻及 Z 值須為有效數值")]
    counts = z_counts(signals, threshold)
    claimed = re.search(r"共\s*(\d+)\s*項", subtitle_text)
    if not claimed:
        return [issue("QA-ZCNT-00", path, "缺少『共 N 項』亮燈計數", True)]
    total = sum(counts.values())
    stated = re.search(r"\|Z\|\s*(?:≥|>=)\s*(\d+(?:\.\d+)?)", subtitle_text, re.I)
    if stated and D(stated[1]) != num(threshold):
        return [issue("QA-ZCNT-02", path, "副標門檻與本週門檻不符")]
    for label, n in counts.items():
        if label not in subtitle_text:
            if label != "60D" or len(counts) > 1:
                return [issue("QA-ZCNT-01", path, f"請分列 {label} 的 {n} 項警戒")]
            continue
        group = re.search(re.escape(label) + r"(?:\s*序列)?\s*[：:]?\s*(\d+)\s*項", subtitle_text)
        if not group:
            group = re.search(r"(\d+)\s*項\s*" + re.escape(label), subtitle_text)
        if group and int(group[1]) != n:
            return [issue("QA-ZCNT-02", path, f"{label} 應為 {n} 項")]
    if int(claimed[1]) != total:
        return [issue("QA-ZCNT-02", path, f"達 |Z| ≥ {threshold}σ 的項目共 {total} 項")]
    return []


def check_stock_bond_corr_consistency(spy_tlt_corr_20d, spy_us10y_corr_20d, card_body_text):
    """Bind values to their series. Ignore unrelated signed percentages and basis points."""
    expected = [num(spy_tlt_corr_20d), num(spy_us10y_corr_20d)]
    path = "block02.stock_bond_regime"
    if any(x is None or abs(x) > 1 for x in expected):
        return [issue("QA-CORR-01", path, "20 日相關係數缺值或不在 [-1, 1]")]
    text = card_body_text.replace("−", "-")
    for match in re.finditer(r"(?<![\d.+-])[+-]?[01]\.\d+(?!\d|\s*(?:[%％σ]|bps?))", text, re.I):
        context = re.split(r"[；。\n]", text[:match.start()])[-1][-36:]
        labels = re.findall(r"TLT|股債|債價|10Y|殖利率", context, re.I)
        if not labels and "相關" not in context:
            continue
        allowed = expected
        if labels:
            allowed = [expected[int(labels[-1].upper() in ("10Y", "殖利率"))]]
        if D(match[0]) not in {v.quantize(D(".01")) for v in allowed}:
            return [issue("QA-CORR-01", path, f"內文 {match[0]} 與 SPY/TLT {expected[0]:+.2f}、SPY/10Y {expected[1]:+.2f} 不符")]
    return []


def check_credit_spread_terminology(hy_oas_chg_bps, text_blocks):
    change = num(hy_oas_chg_bps)
    if change is None:
        return [issue("QA-TERM-00", "credit", "HY OAS 日變動缺值，無法核對方向", True)]
    if not change:
        return []
    opposite = "收緊|收斂|收窄|縮窄|縮小" if change > 0 else "擴大|擴寬|走闊"
    subject = r"(?:HY\s*OAS|高收(?:益)?債利差|信用利差|(?<!利率)利差)"
    gap = r"(?:[（(][^）)]{0,64}[）)]|[^。，；、\n（）()]){0,32}?"
    pattern = re.compile(subject + gap + "(?:" + opposite + ")|(?:" + opposite + r")(?:的|了|後的)?\s*" + subject, re.I)
    found = []
    for field, txt in text_blocks.items():
        for match in pattern.finditer(txt):
            if re.search(r"信用(?:環境|條件)|金融條件|未(?:見|出現)|尚未|若|假如|將來", match[0]):
                continue
            found.append(issue("QA-TERM-01", field, f"HY OAS 變動 {change:+} bp 與『{match[0]}』方向矛盾"))
            break
    return found


def check_action_and_pairs_alignment(action_delta, pairs):
    findings = []
    for p in pairs:
        path = f"block04.{p['id']}"
        note = p.get("entry_note") or ""
        if re.match(r"^\s*NO[ _]+ACTION\b", str(action_delta), re.I):
            if p.get("execution_mode") not in {"CONDITIONAL_LIMIT", "WATCHLIST_ONLY"}:
                findings.append(issue("QA-PAIR-01", path, "NO_ACTION 僅可標示條件限價或觀察"))
            for active in re.finditer(r"分批建倉|分批低接|市價進場|立即建立|直接建倉|立即建倉|直接進場|即刻建倉|立即進場|立即買進", note):
                before = re.split("[。；，]", note[:active.start()])[-1]
                if re.search(r"(?:不得|禁止|嚴禁|不宜|不會|不可)[^。；]{0,12}$", before):
                    continue
                if active[0] in ("分批建倉", "分批低接") and re.search(r"觸發後|觸發才", before):
                    continue
                findings.append(issue("QA-PAIR-02", path, "NO_ACTION 不得指示立即進場"))
                break
        long, short, ratio = (pos(p.get(k)) for k in ("long_price", "short_price", "display_ratio"))
        valid = all((long, short, ratio))
        if valid:
            if p.get("native"):
                precision = D(".0001")
                valid = (ratio.quantize(precision, rounding=ROUND_HALF_UP)
                         == (long / short).quantize(precision, rounding=ROUND_HALF_UP))
            else:
                valid = abs(ratio - long / short) <= D(".002")
        if not valid:
            findings.append(issue("QA-PAIR-03", path, "兩腿收盤價或現價比值不符"))
        entry, target, stop, rr = (pos(p.get(k)) for k in ("entry", "target", "stop", "reported_rr"))
        if (not all((entry, target, stop, rr)) or not stop < entry < target
                or abs(rr - (target - entry) / (entry - stop)) > D(".03")):
            findings.append(issue("QA-PAIR-04", path, "請按計畫進場、目標、停損驗算 R/R"))
        if p.get("market") == "TW" and not re.search(r"借券|台指期避險|相對超配|融券", note):
            findings.append(issue("QA-PAIR-05", path, "台股避險腿缺少借券或替代避險註記", True))
    return findings


FIELDS = {
    "twse_turnover_twd_yi": "twse_turnover_bn",
    "twse_foreign_net_twd_yi": "twse_foreign_net_bn",
    "tpex_turnover_twd_yi": "tpex_turnover_bn",
    "tpex_foreign_net_twd_yi": "tpex_foreign_net_bn",
    "margin_balance_chg_twd_yi": "twse_margin_chg_bn",
}


def check_reports_summary_sync(brief_raw, reports_card):
    findings = []
    for key, legacy in FIELDS.items():
        source = brief_raw.get(key, brief_raw.get(legacy))
        rendered = reports_card.get(key, reports_card.get(legacy))
        if source is None and rendered is None and key in reports_card:
            continue
        src, dst = num(source), num(rendered)
        path = "reports_summary." + key
        if src is None or dst is None:
            findings.append(issue("QA-SYNC-DIFF", path, "金額缺值或格式錯誤"))
            continue
        if dst.quantize(D(".01"), rounding=ROUND_HALF_UP) == src.quantize(D(".01"), rounding=ROUND_HALF_UP):
            continue
        ratio = dst / src if src else None
        ten = ratio is not None and (D(".08") <= ratio <= D(".12") or 8 <= ratio <= 12)
        findings.append(issue("QA-SYNC-10X" if ten else "QA-SYNC-DIFF", path,
                              f"晨報 {src} 億元，摘要 {dst} 億元"))
    key = "foreign_oi_threshold"
    gate = brief_raw.get(key, brief_raw.get("foreign_oi_bull_gate"))
    actual = reports_card.get(key, reports_card.get("foreign_oi_bull_gate"))
    if gate != actual or (gate is not None and (type(gate) is not int or gate >= 0 or type(actual) is not int)):
        findings.append(issue("QA-GATE-SSOT", "reports_summary." + key, f"淨部位門檻 {gate} 與摘要 {actual} 不符"))
    return findings


def _gate_text(labels, threshold, findings):
    for label in labels:
        text = label.replace("−", "-")
        values = re.findall(r"(淨空單|淨部位|淨未平倉)(?:絕對量)?\s*"
                            r"([<>≤≥]|小於|大於|低於|高於|跌破|少於|超過)\s*([+-]?[\d,]+)\s*口", text)
        if not values:
            findings.append(issue("QA-GATE-SSOT", BLOCK3, "缺少可核對的新倉淨部位門檻"))
        for field, op, token in values:
            value = int(token.replace(",", ""))
            if not ((field == "淨空單" and op in ("<", "小於", "低於", "跌破", "少於") and value == -threshold)
                    or (field != "淨空單" and op in (">", "大於", "高於", "超過") and value == threshold)):
                findings.append(issue("QA-GATE-SSOT", BLOCK3, f"門檻方向或口數不一致，帶符號淨部位應 > {threshold:,}"))


def _foreign_conditions(gate, spot, raw, findings):
    """Check a signed next-contract OI only. Aggregate OI is not a substitute."""
    rollover = spot.get("foreign_txf_rollover") or {}
    use_month = re.search(r"新倉|結算後|次月|分月|\d+\s*月(?:份)?(?:合約|外資|淨)", gate["indicator"] + gate["rule"])
    net = rollover.get("next_net_oi") if use_month else spot.get("foreign_txf_net_oi")
    available = type(net) is int and (not use_month or bool(rollover.get("next_contract")))
    if net is not None and not available:
        findings.append(issue("QA-GATE-SSOT", BLOCK3, "外資淨部位需明確合約及帶符號整數口數"))
    shown = re.findall(r"([+-]?[\d,]+)\s*口", gate.get("current", "").replace("−", "-"))
    if any(not available or int(value.replace(",", "")) != net for value in shown):
        findings.append(issue("QA-GATE-SSOT", BLOCK3, "門檻當前值須與同一合約淨部位一致"))
    conditions = [net > raw["foreign_oi_threshold"] if available else None]
    # The volume leg remains mandatory when it is part of the displayed gate.
    rule = gate.get("rule", "")
    if re.search(r"上櫃成交|櫃買量能", rule):
        volume = num(raw.get("tpex_turnover_twd_yi"))
        limit = re.search(r"(?:上櫃成交(?:額)?|櫃買量能)\s*(?:≥|>=)\s*([\d,.]+)\s*億", rule)
        conditions.append(volume >= D(limit[1].replace(",", "")) if limit and volume is not None else None)
    met = gate.get("met")
    if None in conditions:
        if "met" not in gate or met is not None or re.search(r"\d[\d,]*\s*口", gate.get("distance", "")):
            findings.append(issue("QA-GATE-SSOT", BLOCK3, "新倉或量能缺值，不得以合計部位判定或計算距離"))
    elif met is not all(conditions):
        findings.append(issue("QA-GATE-SSOT", BLOCK3, "新倉帶符號淨部位與加碼條件不符"))


def _displayed_money(summary, raw, findings):
    # Parse the amounts actually sent to the ARES cards, including sign and grouping.
    rows = summary["tw_kpis"]
    money = {}
    for prefix, keys in (("上市成交", ("twse_turnover_twd_yi", "twse_foreign_net_twd_yi")),
                         ("上櫃成交", ("tpex_turnover_twd_yi", "tpex_foreign_net_twd_yi")),
                         ("上市融資", ("margin_balance_chg_twd_yi",))):
        values = [r["value"] for r in rows if r["label"].startswith(prefix)]
        if len(values) != 1:
            findings.append(issue("QA-SYNC-DIFF", "reports_summary.tw_kpis", f"{prefix} 卡片缺漏或重複"))
            continue
        parts = re.split("[／/]", values[0].replace(",", "").replace("−", "-"))
        if len(parts) != len(keys):
            findings.append(issue("QA-SYNC-DIFF", "reports_summary.tw_kpis", f"{prefix} 金額欄位有誤"))
            continue
        for key, token in zip(keys, parts):
            value = token.strip()
            money[key] = float(value) if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value) else None
    money["foreign_oi_threshold"] = summary.get("foreign_oi_threshold")
    findings.extend(check_reports_summary_sync(raw, money))


def _taiwan(payload, findings):
    tw = payload["taiwan_market_and_bottom_checklist"]
    spot = tw["spot_and_futures"]
    raw = {}
    for key in FIELDS:
        bn_key = key.removesuffix("yi") + "bn"
        bn, yi = num(spot.get(bn_key)), num(spot.get(key))
        if (spot.get(key) is not None and yi is None) or (spot.get(bn_key) is not None and bn is None):
            findings.append(issue("QA-SYNC-DIFF", key, "金額須為有限數值，不接受字串或布林值"))
            raw[key] = None
            continue
        if yi is not None and bn is not None and abs(yi - bn * 10) > D(".05"):
            findings.append(issue("QA-SYNC-DIFF", key, "億元與十億元兩個版本不一致"))
        raw[key] = float(yi) if yi is not None else (float(bn * 10) if bn is not None else None)
    gates = payload["tactical_v2"][BLOCK3]["hard_triggers"]["add_risk_gates"]
    related = [g for g in gates if "foreign_oi_threshold" in g or
               re.search(r"外資.*(?:新倉|淨空單|淨部位)", g.get("indicator", ""))]
    if not related:
        return raw
    gate = related[0]
    threshold = gate.get("foreign_oi_threshold")
    if len(related) != 1 or type(threshold) is not int or threshold >= 0:
        findings.append(issue("QA-GATE-SSOT", BLOCK3, "外資新倉需唯一、帶負號的淨部位門檻"))
        return raw
    raw["foreign_oi_threshold"] = threshold
    labels = [gate.get("rule", "")] + [
        row.get("target_gate", "") for row in tw.get("bottom_signals", [])
        if re.search(r"外資.*(?:期貨|淨空單|新倉)", row.get("signal", ""))
    ]
    _gate_text(labels, threshold, findings)
    _foreign_conditions(gate, spot, raw, findings)
    return raw


def _native(payload, findings):
    tv = payload["tactical_v2"]
    header = tv["decision_header"]
    b1, b2 = tv[BLOCK1], tv[BLOCK2]
    spot = payload["taiwan_market_and_bottom_checklist"]["spot_and_futures"]
    assets = payload["cross_assets_and_macro"]["assets"]
    fx = spot.get("usd_twd_close")
    day = payload["meta"]["date"]
    if (re.match(r"^\s*NO[ _]+ACTION\b", header.get("action_delta", ""), re.I)
            and not re.fullmatch(r"NO[ _]+ACTION", header.get("action_code", ""), re.I)):
        findings.append(issue("QA-PAIR-01", "decision_header", "開盤指令與 action_code 不一致"))
    if "audit_hooks" in payload and payload["audit_hooks"].get("date") != day:
        findings.append(issue("QA-DATE", "audit_hooks.date", "封存日期與晨報不符"))
    signals = []
    adr = None
    for row in b1["alerts"]:
        signals.append(dict(z_score=row.get("zscore"), series_type=row.get("series_type", row.get("z_window"))))
        if metric_key(row) != "tsm_adr_premium":
            continue
        adr = dict(adr_usd=row.get("adr_usd"), usd_twd=fx, tw2330_close=row.get("tw2330_close"),
                   reported_implied_twd=row.get("implied_twd"), reported_premium_pct=row.get("premium_pct"))
        if any(num(asset.get("close")) != num(fx) for asset in assets if "USD/TWD" in asset["name"]):
            findings.append(issue("QA-ADR-INPUT", "usd_twd_close", "匯率卡和 ADR 換算匯率不同"))
        if "qa_inputs" in payload:
            prices = payload["qa_inputs"]["spot_prices"]
            if any(num(row.get(k)) != num(prices.get(sym)) for k, sym in
                   (("adr_usd", "TSM"), ("tw2330_close", "2330.TW"))):
                findings.append(issue("QA-ADR-INPUT", "qa_inputs.spot_prices", "ADR 或台股收盤價與行情快照不符"))
        if row.get("zscore") is not None or row.get("mean_60d_pct") is not None:
            history = payload.get("qa_inputs", {}).get("tsm_adr_premium", {})
            if (not history.get("fx_source") or spot.get("usd_twd_source") != history["fx_source"]
                    or history.get("date") != payload["meta"]["tw_trade_date"]
                    or history.get("date") != payload["meta"]["us_trade_date"]
                    or num(history.get("usdtwd")) != num(fx)
                    or num(history.get("zscore_60d")) != num(row.get("zscore"))
                    or (row.get("mean_60d_pct") is not None
                        and num(row["mean_60d_pct"]) != num(history.get("mean_60d_pct")))):
                findings.append(issue("QA-ADR-HISTORY", BLOCK1, "ADR 均值與 Z 須有同源、同日的匯率序列"))
        shown = row.get("current_display", "").replace(",", "").replace("−", "-")
        pct = re.search(r"([+-]?\d+(?:\.\d+)?)%", shown)
        twd = re.search(r"(?:NT\$|折合台幣)\s*([\d.]+)", shown)
        if not pct or D(pct[1]) != num(row.get("premium_pct")):
            findings.append(issue("QA-ADR-02", "current_display", "ADR 卡片溢價與數值欄位不同"))
        if not twd or not pos(row.get("implied_twd")) or abs(D(twd[1]) - num(row["implied_twd"])) > D(".5"):
            findings.append(issue("QA-ADR-01", "current_display", "ADR 卡片折合台幣與數值欄位不同"))
    rc = b2["real_eyg_and_corr"]
    credit = b2["credit_pulse"]
    change = credit.get("hy_oas_chg_bps")
    for asset in assets:
        if not re.search(r"高收益債 OAS|HY\s*OAS", asset.get("name", ""), re.I):
            continue
        match = re.match(r"\s*([+-]?\d+(?:\.\d+)?)\s*bps?", str(asset.get("daily_chg")).replace("−", "-"), re.I)
        if match:
            if change is not None and num(change) != D(match[1]):
                findings.append(issue("QA-TERM-01", "credit_pulse", "HY OAS 日變動與跨資產表不一致"))
            change = float(match[1])
    blocks = {**header.get("variant_perception", {}), "headline_30s": header.get("headline_30s", ""),
              "credit_pulse": credit.get("verdict", "")}
    blocks.update({f"alert[{i}]": r.get("signal", "") for i, r in enumerate(b1["alerts"])})
    pairs = []
    for p in tv[BLOCK4]:
        market = "TW" if p["short_leg"].split()[0].endswith((".TW", ".TWO")) else "US"
        pairs.append(dict(p, native=True, display_ratio=p["current_ratio"], entry=p["entry_ratio"], target=p["target_ratio"],
                          stop=p["stop_ratio"], reported_rr=p["reward_risk_ratio"],
                          market=market, entry_note=p.get("trade_execution", "") + "。" + p.get("reward_risk", "")))
    return dict(action_delta=header["action_code"], tsm_adr=adr, block01_signals=signals,
                block01_subtitle=b1["summary"], threshold=payload.get("handoff", {}).get("z_threshold", 1.5),
                corr=dict(spy_tlt_20d=rc.get("spy_vs_tlt_price_20d"), spy_us10y_20d=rc.get("spy_10y_yield_corr_20d"),
                          body_text="。".join(rc.get(k, "") for k in ("regime_label", "verdict", "body_text"))),
                credit=dict(hy_oas_chg_bps=change, text_blocks=blocks),
                pairs=pairs, taiwan_raw=_taiwan(payload, findings))


def run_v21_extended_qa(payload, reports_summary=None):
    """Accept either a tactical_v2 edition or the flat, unit-labelled QA input."""
    findings = []
    try:
        native = "tactical_v2" in payload
        data = _native(payload, findings) if native else payload
        if data["tsm_adr"] is not None:
            findings.extend(check_tsm_adr_premium(**data["tsm_adr"]))
        findings.extend(check_extreme_zscore_count(data["block01_subtitle"], data["block01_signals"],
                                                 data.get("threshold", 1.5)))
        corr = data["corr"]
        findings.extend(check_stock_bond_corr_consistency(corr["spy_tlt_20d"], corr["spy_us10y_20d"], corr["body_text"]))
        findings.extend(check_credit_spread_terminology(**data["credit"]))
        findings.extend(check_action_and_pairs_alignment(data["action_delta"], data["pairs"]))
        if native and isinstance(payload["tactical_v2"].get("macro_desk"), dict):
            md = payload["tactical_v2"]["macro_desk"]
            md_vix = num((md.get("liquidity_plumbing") or {}).get("vix_vix3m_ratio"))
            b2_vix = num(((payload["tactical_v2"].get("block2_vol_and_cross_asset_thermometer") or {})
                          .get("vix_term_structure") or {}).get("ratio"))
            if md_vix is not None and b2_vix is not None and abs(md_vix - b2_vix) > D("0.005"):
                findings.append(issue("QA-MACRO-VIX", "macro_desk.vix_vix3m_ratio",
                                      f"Block 01 膠囊 VIX 比值 ({md_vix}) 與 Block 02 ({b2_vix}) 不一致"))
            md_adr = num(((md.get("apac_tech_pool") or {}).get("tsm_adr") or {}).get("premium_pct"))
            b1_adr = num((data["tsm_adr"] or {}).get("displayed_premium_pct")) if data.get("tsm_adr") else None
            if md_adr is not None and b1_adr is not None and abs(md_adr - b1_adr) > D("0.10"):
                findings.append(issue("QA-MACRO-ADR", "macro_desk.tsm_adr.premium_pct",
                                      f"Card B TSM ADR 溢價 ({md_adr}%) 與 Block 01 ({b1_adr}%) 不一致"))
        if reports_summary is not None:
            summary = reports_summary.get("reports_summary", reports_summary)
            if native and summary.get("date") != payload["meta"]["date"]:
                findings.append(issue("QA-DATE", "reports_summary.date", "ARES 摘要與晨報日期不同"))
            raw = data["taiwan_raw"]
            findings.extend(check_reports_summary_sync(raw, summary))
            if "tw_kpis" in summary:
                _displayed_money(summary, raw, findings)
            if native and raw.get("foreign_oi_threshold") is not None:
                labels = [g["rule"] for g in summary.get("add_risk_gates", []) if "foreign_oi_threshold" in g]
                labels += [r["target_gate"] for r in summary.get("bottom_signals", [])
                           if re.search(r"外資.*(?:期貨|淨空單|新倉)", r.get("signal", ""))]
                _gate_text(labels, raw["foreign_oi_threshold"], findings)
                for g in summary.get("add_risk_gates", []):
                    if "foreign_oi_threshold" in g:
                        if g["foreign_oi_threshold"] != raw["foreign_oi_threshold"]:
                            findings.append(issue("QA-GATE-SSOT", "reports_summary", "摘要卡與晨報門檻不符"))
                        spot = payload["taiwan_market_and_bottom_checklist"]["spot_and_futures"]
                        _foreign_conditions(g, spot, raw, findings)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError, ArithmeticError) as exc:
        findings.append(issue("QA-V21-INPUT", "brief", f"不完整或無效的檢核輸入 {exc}"))
    return findings
