"""Render only Python results. Optional editorial text has no access to the scorer."""
import re
from html import escape
from pathlib import Path


def esc(x):
    return escape(str(x))


def fmt(n, spec=".2f", suffix=""):
    return "—" if n is None else format(n, spec) + suffix


def pct(n):
    return fmt(n, ".1%")


def mult(n):
    return fmt(n, "+.2f", "R")


def compute_r_gauge_coords(mae_r, mfe_r, realized_r, planned_rr, min_r=-1.5, max_r=3):
    if min_r >= max_r or mae_r > mfe_r:
        raise ValueError("invalid gauge")
    def pos(r):
        return round(max(0, min(100, (r-min_r)*100/(max_r-min_r))), 2)
    return dict(bar_left=pos(mae_r), bar_width=round(pos(mfe_r)-pos(mae_r),2),
                dot_left=pos(realized_r), tp_left=pos(planned_rr))


def pair_html(p):
    title = f'<b class="pm-pair-id">{esc(p["proxy"])}</b> · {esc(p["status"])}'
    if "mark_r" not in p:
        return f'<div class="pm-pair-item">{title}</div>'
    post = p["post_stop_mfe_r"]
    wash = p["washout_flag"]
    c = compute_r_gauge_coords(p["mae_r"],p["mfe_r"],p["mark_r"],p["planned_rr"])
    color = "amber" if wash else "green" if p["mark_r"] >= 0 else "red"
    bar = "rgba(245,158,11,.6)" if wash else "rgba(56,189,248,.55)"
    note = "" if post is None else f'<div class="pm-kpi-sub pm-text-amber">停損後最高 {mult(post)}{" · 留意停損距離" if wash else ""}</div>'
    return f"""<div class="pm-pair-item">
    <div class="pm-pair-head"><span>{title}</span><b class="pm-mono pm-text-{color}">{mult(p["mark_r"])}</b></div>
    <div class="pm-gauge-wrap">
      <div class="pm-gauge-track">
        <div class="pm-gauge-excursion" style="left:{c['bar_left']}%;width:{c['bar_width']}%;background:{bar}"></div>
        <div class="pm-gauge-tick sl"></div><div class="pm-gauge-tick entry"></div>
        <div class="pm-gauge-tick tp" style="left:{c['tp_left']}%"></div>
        <div class="pm-gauge-dot pm-text-{color}" style="left:{c['dot_left']}%;background:currentColor"></div>
      </div>
      <div class="pm-gauge-labels"><span style="left:11.1%">−1R</span><span style="left:33.3%">0R</span>
        <span style="left:{min(c['tp_left'],93)}%">目標</span></div>
    </div>
    <div class="pm-pair-stats pm-mono"><span>MAE {mult(p["mae_r"])}</span><span>MFE {mult(p["mfe_r"])}</span>
    <span>計畫 {mult(p["planned_rr"])}</span><span>比值 {fmt(p["ret_pct"],"+.2f","%")}</span></div>
    <div class="pm-kpi-sub">{esc(p["entry_at"])} → {esc(p["exit_at"])} · 覆蓋 {pct(p["coverage"])}</div>{note}</div>"""


def event_html(e):
    if "rps_score" not in e:
        return f'<p>{esc(e["id"])} · {esc(e["status"])}</p>'
    tags = []
    for name, hit in e["transmission_hit"].items():
        a,b = e["expected"][name]
        css, mark = ("muted","缺值") if hit is None else ("green","✓") if hit else ("red","✕")
        tags.append(f'<span class="pm-badge {css}">{esc(name)} {fmt(e["actual"][name])} ｜ {fmt(a)} ~ {fmt(b)} {mark}</span>')
    flag = " · 脫鉤" if e["decoupling_alert"] else ""
    return f"""<div class="pm-event-box"><div class="pm-event-row">
      <b>{esc(e['id'])} · {esc(e['status'])}{flag}</b>
      <span class="pm-badge cyan">RPS {fmt(e["rps_score"],".4f")}</span></div>
      <div class="pm-kpi-sub">實測 {fmt(e['actual_print'])} → {esc(e['matched_scenario'])}（{pct(e['probability'])}）</div>
      <div class="pm-event-checks">{''.join(tags)}</div></div>"""


def render(r, lines=None):
    v,w,e,p,q = (r[k] for k in ("variant_summary","rolling","event_summary","pair_summary","discipline"))
    muted = '<div class="pm-quiet">本週沒有可結算樣本</div>'
    def kpi(label, val, detail, sub):
        return f'<div class="pm-kpi-card"><div class="pm-kpi-label">{label}</div><div class="pm-kpi-value">{val}</div><div class="pm-kpi-sub">{detail}<br>{sub}</div></div>'
    rolling = pct(w["hit_rate"]) if w["complete"] else "樣本未齊"
    cards = [
        kpi("01　Variant 有效命中率",pct(v["hit_rate"]),f'{v["hit"]} HIT · {v["miss"]} MISS · {v["noise"]} NOISE',
            f'4W {rolling} · 盈虧比 {fmt(v["payoff"],".2f","×")}'),
        kpi("02　事件校準 RPS",fmt(e["rps"],".4f"),f'{e["n"]} 件 · 含 {e["preliminary"]} 件初值',
            f'傳導命中 {e["hits"]} / {e["assessed"]} · {pct(e["hit_rate"])}'),
        kpi("03　Pair 週結算合計",mult(p["total_r"]),f'{p["n"]} 組 · 平均 {mult(p["mean_r"])}',
            f'等權比值週報酬 {fmt(p["equal_weight_return_pct"],"+.2f","%")}'),
        kpi("04　QA 首過率",pct(q["first_pass_rate"]),f'{q["first_pass"]} / {q["qa_days"]} 日 · 重試修復 {q["repaired_days"]} 日',
            f'攔截 {q["violations"]} 項 · 警告 {q.get("warning_count",0)} 項 · 紅線執行 {pct(q["execution_rate"])}'
            + (f'<br>最多錯誤來源 {esc(q["top_error_source"])}<br>最常違規 {esc(q["top_error_rule"])}'
               if q.get("top_error_source") else ""))]
    rows = []
    for row in r["variants"]:
        css = {"HIT":"green","MISS":"red","NOISE":"muted"}[row["status"]]
        rows.append(f"""<tr><td>{esc(row["day"][5:])} {esc(row["proxy"])} {"↑" if row["direction"]=="UP" else "↓"}</td>
         <td>{fmt(row["signed_alpha_pct"],"+.2f","%")}</td><td>{fmt(row["atr_multiple"],"+.2f","×")}</td>
         <td><span class="pm-badge {css}">{row["status"]}</span></td></tr>""")
    table = ('<div class="pm-scroll"><table class="pm-table"><thead><tr><th>發布日與代理</th><th>方向報酬</th><th>ATR</th><th>驗收</th></tr></thead><tbody>'
             + "".join(rows) + "</tbody></table></div>") if rows else muted
    warnings = "".join(f'<div class="pm-alert-banner">{esc(x)}</div>' for x in r["alerts"])
    review = r.get("agenda",{})
    agenda = ""
    if review.get("items"):
        items = "".join(f'<li>{esc(i["date"])} · {esc(i["severity"])} · {esc(i["summary"])}</li>'
                        for i in review["items"])
        views = "".join(f'<li>{esc(v["house_view_id"])} · {esc(v["theme"])} · {esc(v["current_status"])}'
                        f' · {esc(v["falsification_rule"])}</li>' for v in review["house_views"])
        agenda = f'<div class="pm-panel"><h3>本週強制議程</h3><ol>{items}</ol>'
        if views:
            agenda += f'<h3>投資假說證偽台帳</h3><ol>{views}</ol>'
        agenda += '</div>'
    actions = "".join(f'<span class="pm-badge amber">{esc(x)}</span>' for x in r["actions"]) or "維持原參數"
    if lines is not None and (len(lines) != 2 or not r["mistakes"] or any(not s.strip() or len(s)>180 for s in lines)):
        raise ValueError("editorial summary requires mistakes and exactly two short lines")
    notes = "<br>".join(map(esc,lines or r["mistakes"][:2])) or "無已確認錯題"
    extra = [f'{esc(z)} · 48h 誤報 {s["false"]}/{s["n"]} · 待資料 {s["missing"]}' for z,s in q["z"].items()]
    extra += [f'{esc(x["day"])} {esc(x["id"])} · {esc(x["status"])} {esc(x.get("reason",""))}' for x in r["pending"]]
    extra += [esc(k) + " · 來源讀取失敗" for k in r["source_errors"]]
    extra += [f'{esc(x["id"])} · 終值 RPS {fmt(x["rps_score"],".4f")}（{esc(x["mode"])}）' for x in r["revisions"]]
    extra += [f'缺少 {q["missing_receipts"]} 份執行收據 · 累積等權比值報酬 {fmt(r["cumulative_return_pct"],"+.2f","%")}']
    pilot = ""
    if r["backfill"]:
        items = "".join(pair_html(x) if x["kind"]=="pairs" else event_html(x) if x["kind"]=="events"
                        else f'<p>{esc(x["proxy"])} · {esc(x["status"])} · {x.get("elapsed","—")}/{x.get("horizon","—")} 日</p>' for x in r["backfill"])
        pilot = f'<details class="pm-ledger" open><summary>補登試算 · 不計績效，不改參數</summary>{items}</details>'
    css = Path(__file__).with_name("post_mortem.css").read_text(encoding="utf-8")
    return f"""<!-- PM_START --><style>{css}</style><section id="sec-post-mortem" class="pm-section">
    <div class="pm-header"><div><div class="pm-eyebrow">WEEKLY POST-MORTEM　/　01</div>
    <h2 class="pm-title">晨報覆盤與交易紀律</h2></div><div class="pm-meta">{esc(r['start'])} — {esc(r['through'])}
    <span class="pm-badge cyan">PYTHON · 可重播</span></div></div>{warnings}{agenda}
    <div class="pm-kpi-grid">{''.join(cards)}</div>
    <div class="pm-workspace"><div class="pm-panel"><h3 class="pm-panel-title">觀點驗收與事件傳導</h3>
    {table}{''.join(map(event_html,r["events"]))}</div>
    <div class="pm-panel"><h3 class="pm-panel-title">Pair 持倉區間與結算 <span class="pm-mark">−1.5R ～ +3R</span></h3>
    {''.join(map(pair_html,r["pairs"])) or muted}
    <div class="pm-kpi-sub">同步五分鐘取樣與日開收盤 · 模擬成交 · 未扣交易成本</div></div></div>
    <div class="pm-footer-grid"><div class="pm-feedback-box"><div class="pm-feedback-title">下週參數建議 · WEEKLY_FEEDBACK.JSON</div>
    <div class="pm-override-list">{actions}</div></div><div class="pm-feedback-box"><div class="pm-feedback-title">錯題檢討</div>{notes}</div></div>
    <div class="pm-ledger">{'<br>'.join(extra)}</div>{pilot}</section><!-- PM_END -->"""


def embed(section, base=None):
    if base is None:
        return ('<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>晨報覆盤</title><body style="background:#080e17"><main>' + section + '</main></body></html>')
    base = re.sub(r"<!-- PM_START -->.*?<!-- PM_END -->", "", base, flags=re.S)
    if not re.search(r"<main\b[^>]*>",base,re.I):
        raise ValueError("weekly HTML needs a main element")
    return re.sub(r"<main\b[^>]*>", lambda m:m[0]+section,base,count=1,flags=re.I)
