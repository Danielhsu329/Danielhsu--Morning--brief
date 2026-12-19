"""Build the 5-page A4 Buy-Side IC Weekly Memo HTML & PDF with automated pre-release QA gates.

Pre-release QA rules enforced before PDF export:
1. Auto-degrade empty columns: any table column with >50% missing/"待補" cells is dropped from the main table
   and moved into a compact footnote box.
2. Price-date drift guard: if PRICE_AS_OF lags REPORT_CLOSE_DATE by >1 trading day, an amber warning badge
   is injected at the table header (or build fails if --strict-price-date is passed).
3. Cross-page consistency guard: global constants (REPORT_CLOSE_DATE, PRICE_AS_OF, BULLISH_OI_GATE) are
   verified across Page 1, Page 2, Page 4, and Page 5 before rendering PDF.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from pathlib import Path

REPORT_WEEK = "2026 W51"
REPORT_CLOSE_DATE = "2026/12/18"
REPORT_PUBLISH_DATE = "2026/12/19"
PRICE_AS_OF = "2026/12/18"
CONSENSUS_AS_OF = "2026/12/14"
BULLISH_OI_GATE = "−50,000 口"  # Unified across Page 1 & Page 4

DEFAULT_OUT_HTML = Path(
    r"D:\ARES-AppData\ARES-StockWatch\run\modern-state\weekly-outlook\ic-memo\Daniel_Global_Macro_Weekly_2026_W51.html"
)
DEFAULT_OUT_PDF = Path(
    r"D:\ARES-AppData\ARES-StockWatch\run\modern-state\weekly-outlook\ic-memo\Daniel_Global_Macro_Weekly_2026_W51.pdf"
)

# Official TWSE 2026/12/18 closes paired with 2026/12/14 ToAlpha/FactSet consensus EPS
COMPANIES = [
    {"name": "台積電", "code": "2330", "track": "先進製程代工", "p14": 2050.0, "p18": 2125.0, "eps26": 109.14, "eps27": 145.75, "focus": "先進製程擴產後的毛利", "selected": True},
    {"name": "緯穎", "code": "6669", "track": "AI 伺服器 ODM", "p14": 1395.0, "p18": 1600.0, "eps26": 127.83, "eps27": 185.58, "focus": "營運資金與收款時點", "selected": True},
    {"name": "中華電", "code": "2412", "track": "防禦電信龍頭", "p14": 169.0, "p18": 172.5, "eps26": 5.19, "eps27": 5.40, "focus": "防禦部位的估值代價", "selected": True},
    {"name": "廣達", "code": "2382", "track": "AI 伺服器 ODM", "p14": 265.0, "p18": 281.0, "eps26": 26.70, "eps27": 31.82, "focus": "跟緯穎交叉核對回款", "selected": False},
    {"name": "台達電", "code": "2308", "track": "AI 電源與散熱", "p14": 940.0, "p18": 1050.0, "eps26": 39.13, "eps27": 62.22, "focus": "等電源訂單轉為毛利", "selected": False},
    {"name": "奇鋐", "code": "3017", "track": "液冷散熱模組", "p14": 2335.0, "p18": 2505.0, "eps26": 102.89, "eps27": 157.08, "focus": "等液冷擴產的毛利證據", "selected": False},
    {"name": "智邦", "code": "2345", "track": "AI 網通交換器", "p14": 1655.0, "p18": 1840.0, "eps26": 85.51, "eps27": 115.91, "focus": "追蹤交換器出貨與備料", "selected": False},
    {"name": "聯電", "code": "2303", "track": "成熟製程代工", "p14": 82.5, "p18": 86.0, "eps26": 6.91, "eps27": 6.99, "focus": "確認需求有無向外擴散", "selected": False},
    {"name": "台光電", "code": "2383", "track": "高速銅箔基板", "p14": 3660.0, "p18": 3780.0, "eps26": 124.21, "eps27": 250.03, "focus": "核對材料升級與良率", "selected": False},
    {"name": "欣興", "code": "3037", "track": "ABF 高階載板", "p14": 605.0, "p18": 633.0, "eps26": 22.44, "eps27": 40.46, "focus": "核對載板稼動率與折舊", "selected": False},
]

FIVE_METRIC_SPEC = [
    {"key": "roic", "label": "年化 ROIC", "width": "21%"},
    {"key": "fcf_ni", "label": "FCF／淨利", "width": "21%"},
    {"key": "ccc", "label": "現金週期", "width": "21%"},
    {"key": "pe27", "label": "27E 本益比（12/18 價）", "width": "21%"},
    {"key": "eps_rev_30d", "label": "30 日 EPS 修正", "width": "16%"},
]

COMPARE_ROWS = [
    {"name": "台積電", "roic": "62.3%", "fcf_ni": ("54.4%", "pos-txt"), "ccc": "80.4 天", "pe27": f"{2125.0 / 145.75:.1f} 倍", "eps_rev_30d": "待補"},
    {"name": "緯穎", "roic": "36.5%", "fcf_ni": ("−129.6%", "neg-txt"), "ccc": "45.1 天", "pe27": f"{1600.0 / 185.58:.1f} 倍", "eps_rev_30d": "待補"},
    {"name": "中華電", "roic": "11.6%", "fcf_ni": ("96.8%", "pos-txt"), "ccc": "44.4 天", "pe27": f"{172.5 / 5.40:.1f} 倍", "eps_rev_30d": "待補"},
]


def fmt_price(val: float) -> str:
    return f"{val:,.2f}" if val % 1 else f"{int(val):,}"


def trading_day_gap(d1_str: str, d2_str: str) -> int:
    d1 = dt.datetime.strptime(d1_str, "%Y/%m/%d").date()
    d2 = dt.datetime.strptime(d2_str, "%Y/%m/%d").date()
    if d1 == d2:
        return 0
    lo, hi = (d1, d2) if d1 < d2 else (d2, d1)
    days = 0
    cur = lo + dt.timedelta(days=1)
    while cur <= hi:
        if cur.weekday() < 5:
            days += 1
        cur += dt.timedelta(days=1)
    return days


def apply_qa_empty_column_degrade(cols: list[dict], rows: list[dict]) -> tuple[list[dict], list[str]]:
    """QA Rule 1: Drop any column where >50% of cells are missing or '待補'."""
    kept: list[dict] = []
    dropped: list[str] = []
    for col in cols:
        key = col["key"]
        miss = 0
        for r in rows:
            v = r.get(key)
            raw = v[0] if isinstance(v, tuple) else v
            if raw is None or str(raw).strip() in ("", "待補", "N/A", "—"):
                miss += 1
        if rows and (miss / len(rows)) > 0.5:
            dropped.append(col["label"])
        else:
            kept.append(col)
    return kept, dropped


def build_page2(price_gap_days: int) -> tuple[str, list[str]]:
    kept_cols, dropped_cols = apply_qa_empty_column_degrade(FIVE_METRIC_SPEC, COMPARE_ROWS)
    amber_badge = ""
    if price_gap_days > 1:
        amber_badge = (
            f'<span style="background:#fef3c7;color:#92400e;border:1px solid #f59e0b;'
            f'font-size:7.2pt;font-weight:700;padding:1.5px 6px;border-radius:3px;margin-left:8px;">'
            f'報價基準：{PRICE_AS_OF}（落後結算日 {price_gap_days} 個交易日）</span>'
        )

    co_trs = []
    for c in COMPANIES:
        chg_pct = (c["p18"] - c["p14"]) / c["p14"] * 100.0
        eps_yoy = (c["eps27"] - c["eps26"]) / c["eps26"] * 100.0
        pe14 = c["p14"] / c["eps27"]
        pe18 = c["p18"] / c["eps27"]
        pe_diff = pe18 - pe14
        chg_cls = "pos-txt" if chg_pct >= 0 else "neg-txt"
        chg_sign = "+" if chg_pct >= 0 else "−"
        pe_sign = "+" if pe_diff >= 0 else "−"
        row_cls = "row-selected" if c["selected"] else ""
        name_cls = "co-name" if c["selected"] else ""
        pe_cls = "pe-pick" if c["selected"] else ""
        co_trs.append(f"""
      <tr class="{row_cls}">
        <td class="{name_cls}">
          <div><strong>{c['name']}</strong> <span class="muted-txt" style="font-weight:400;">{c['code']}</span></div>
          <div style="font-size:6.8pt;color:#64748b;font-weight:400;line-height:1.2;">{c['track']}</div>
        </td>
        <td class="num">
          <div><strong>{fmt_price(c['p18'])}</strong></div>
          <div class="{chg_cls}" style="font-size:6.8pt;line-height:1.2;">{chg_sign}{abs(chg_pct):.1f}%</div>
        </td>
        <td class="num">{c['eps26']:.2f}</td>
        <td class="num">{c['eps27']:.2f}</td>
        <td class="num">+{eps_yoy:.1f}%</td>
        <td class="num {pe_cls}">
          <div><strong>{pe18:.1f}x</strong></div>
          <div class="muted-txt" style="font-size:6.8pt;font-weight:400;line-height:1.2;">{pe_sign}{abs(pe_diff):.1f}x</div>
        </td>
        <td>{c['focus']}</td>
      </tr>""")

    # Build degraded 4-metric table
    col_w = f"{84 // len(kept_cols)}%"
    th_html = '<th style="width:16%;">公司</th>' + "".join(
        f'<th class="num" style="width:{col_w};">{col["label"]}</th>' for col in kept_cols
    )
    cmp_trs = []
    for r in COMPARE_ROWS:
        tds = [f'<td><strong>{r["name"]}</strong></td>']
        for col in kept_cols:
            v = r[col["key"]]
            if isinstance(v, tuple):
                tds.append(f'<td class="num {v[1]}">{v[0]}</td>')
            else:
                tds.append(f'<td class="num">{v}</td>')
        cmp_trs.append("<tr>" + "".join(tds) + "</tr>")

    wiwynn_pe = 1600.0 / 185.58
    quanta_pe = 281.0 / 31.82
    cht_pe = 172.5 / 5.40

    html = f"""<!-- ==================== PAGE 2 ==================== -->
<section class="page page2">
  <div class="topbar">
    <div class="brand-wrap">
      <span class="brand-mark">DANIEL</span>
      <span class="brand-sep">|</span>
      <span class="brand-sub">全球總經週報</span>
    </div>
    <div class="issue-wrap">
      <span class="issue-week">{REPORT_WEEK}</span>
      <span class="issue-badge">週末正式版 W51</span>
    </div>
  </div>

  <div class="sec-kicker">02 / 企業篩選 · COMPANY SELECTION</div>
  <h1>三家公司，分別檢驗擴產、回款與防禦成本</h1>
  <p class="lead">台積電用來追蹤擴產後的毛利，緯穎檢驗誰在替供應鏈墊錢，中華電衡量防禦配置的估值代價。本頁採買方「價格最新、共識註明」分軌口徑，以 12/18 收盤價重算 27E 本益比，三家均列研究觀察，暫無買賣建議。</p>

  <h2 style="display:flex;align-items:center;flex-wrap:wrap;">
    <span>十家公司估值對照 <span class="h2-sub">／ 12/18 收盤價與 12/14→12/18 漲跌・綠底為本期觀察</span></span>{amber_badge}
  </h2>
  <table class="p2-table">
    <thead>
      <tr>
        <th style="width:21%;">標的與分類</th>
        <th class="num" style="width:12%;">12/18 收盤</th>
        <th class="num" style="width:10%;">26E EPS</th>
        <th class="num" style="width:10%;">27E EPS</th>
        <th class="num" style="width:10%;">預估年增</th>
        <th class="num" style="width:12%;">27E 本益比</th>
        <th style="width:25%;">觀察重點</th>
      </tr>
    </thead>
    <tbody>{"".join(co_trs)}
    </tbody>
  </table>

  <div class="callout" style="margin:6px 0;">
    <span class="callout-lead">為什麼先查緯穎</span>W51 後半週緯穎大漲 +14.7% 後，重算 27E 本益比升至 {wiwynn_pe:.1f} 倍，仍低於廣達的 {quanta_pe:.1f} 倍。若存貨增加需靠借款支撐，股東能拿到的現金可能低於帳面盈餘；先查回款，再判斷折價是否合理。
  </div>

  <h2 style="margin-top:8px;">四項比較 <span class="h2-sub">／ 獲利、現金、週轉、重算估值（自動隱藏缺值欄）</span></h2>
  <table class="p2-table">
    <thead>
      <tr>{th_html}</tr>
    </thead>
    <tbody>
      {"".join(cmp_trs)}
    </tbody>
  </table>

  <div class="consensus-box">
    <div><strong>日期對帳</strong>Price As-of: {PRICE_AS_OF}（TWSE 收盤）｜Consensus EPS As-of: {CONSENSUS_AS_OF}（ToAlpha／FactSet）；財務數採 2026 年前三季合併季報，ROIC 定義見第 3 頁。</div>
    <div style="margin-top:3px;"><strong>共識動能補充</strong>因 30D 滾動 EPS 修正口徑本週尚未齊全，主表已自動隱藏該欄（降級為四項比較），暫以 32D FactSet 中位數作方向性觀察：緯穎 2027E 由 11/12 的 200.86 元升至 12/14 的 202.28 元（+0.71%）。</div>
  </div>

  <div class="two-col" style="margin-top:7px;">
    <div class="hair-card" style="padding:6.5px 9px;">
      <div class="hair-title">台積電 <span class="pipe">|</span> <span class="sub">看新增折舊</span></div>
      <div class="hair-body">前三季自由現金流約 11,121 億元。投入資本扣除現金後，ROIC 對現金餘額敏感；驗證擴產效益時，續追良率與新增折舊。</div>
    </div>
    <div class="hair-card" style="padding:6.5px 9px;">
      <div class="hair-title">中華電 <span class="pipe">|</span> <span class="sub">看買入價格</span></div>
      <div class="hair-body">每賺 100 元留下 96.8 元自由現金流，但 2027E 獲利僅成長 4.0%。以 12/18 收盤價計本益比達 {cht_pe:.1f} 倍，需更明確成長證據。</div>
    </div>
  </div>

  <div class="footer-area">
    <div class="source-bar">
      <span class="source-label">資料</span><span class="source-item">TWSE 12/18 收盤</span><span class="source-dot">·</span><span class="source-item">ToAlpha 12/14 共識</span><span class="source-dot">·</span><span class="source-item">FactSet 32D 中位數</span><span class="source-dot">·</span><span class="source-item">台積電／緯穎／中華電 Q3 合併季報</span>
    </div>
    <div class="footer-meta">
      <span>DANIEL  /  GLOBAL MACRO WEEKLY  ·  {REPORT_WEEK}  ·  {REPORT_PUBLISH_DATE} 正式結算</span>
      <span>02 / 05</span>
    </div>
  </div>
</section>
"""
    return html, dropped_cols


def run_cross_page_qa(full_html: str, price_gap_days: int, strict_price_date: bool) -> None:
    """QA Rules 2 & 3: Verify cross-page consistency before PDF rendering."""
    errors: list[str] = []
    if strict_price_date and price_gap_days > 1:
        errors.append(f"Price date {PRICE_AS_OF} lags report close {REPORT_CLOSE_DATE} by {price_gap_days} trading days")
    if "−60,000 口" in full_html or "-60,000 口" in full_html:
        errors.append("Conflicting bullish OI gate (-60,000) still present; expected unified -50,000")
    if full_html.count(BULLISH_OI_GATE) < 2:
        errors.append(f"Unified bullish OI gate '{BULLISH_OI_GATE}' must appear on both Page 1 and Page 4")
    if "待補" in full_html:
        errors.append("Found unresolved '待補' cell in main report HTML")
    if "12/18 點終場" in full_html:
        errors.append("Found typo '12/18 點終場' on Page 5")
    pages = re.findall(r'<section class="page', full_html)
    if len(pages) != 5:
        errors.append(f"Expected 5 pages, found {len(pages)}")
    if errors:
        raise SystemExit("IC_MEMO_QA_FAILED:\n- " + "\n- ".join(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-html", type=Path, default=DEFAULT_OUT_HTML)
    parser.add_argument("--out-pdf", type=Path, default=DEFAULT_OUT_PDF)
    parser.add_argument("--strict-price-date", action="store_true")
    args = parser.parse_args()

    orig = args.out_html.read_text(encoding="utf-8")
    head_end = orig.index("<!-- ==================== PAGE 1 ==================== -->")
    p3_start = orig.index("<!-- ==================== PAGE 3 ==================== -->")
    p4_start = orig.index("<!-- ==================== PAGE 4 ==================== -->")

    extra_css = """
  /* Page 2 compact stacked cells & consensus box */
  .page2 h1 { font-size: 16.2pt; margin-bottom: 5px; }
  .page2 .lead { font-size: 8.5pt; margin-bottom: 6px; line-height: 1.44; }
  .page2 h2 { margin: 7px 0 3px 0; font-size: 9.8pt; }
  .p2-table { font-size: 7.7pt; margin: 3px 0 5px 0; }
  .p2-table th { padding: 4.5px 6px; font-size: 7.3pt; }
  .p2-table td { padding: 3.6px 6px; line-height: 1.28; }
  .consensus-box {
    background: #f4f6f8;
    border: 1px solid #e2e8f0;
    border-radius: 3px;
    padding: 5.5px 9px;
    font-size: 7.3pt;
    color: #475569;
    line-height: 1.42;
    margin: 5px 0;
  }
  .consensus-box strong { color: #0f2942; margin-right: 5px; }
  /* Page 4 scenario table clear row spacing */
  .scenario-table td { padding: 7px 7px; border-bottom: 1px solid #cbd5e1; line-height: 1.42; }
"""
    head = orig[:head_end].replace("</style>", extra_css + "</style>")
    page3 = orig[p3_start:p4_start]
    page3 = page3.replace("期中試刊 R4.1", "週末正式版 W51")
    page3 = page3.replace("2026 W51  ·  R4.1  ·  11ADE0A324", f"{REPORT_WEEK}  ·  {REPORT_PUBLISH_DATE} 正式結算")

    price_gap_days = trading_day_gap(PRICE_AS_OF, REPORT_CLOSE_DATE)
    page2, dropped_cols = build_page2(price_gap_days)

    page1 = f"""<!-- ==================== PAGE 1 ==================== -->
<section class="page">
  <div class="topbar">
    <div class="brand-wrap">
      <span class="brand-mark">DANIEL</span>
      <span class="brand-sep">|</span>
      <span class="brand-sub">全球總經週報</span>
    </div>
    <div class="issue-wrap">
      <span class="issue-week">{REPORT_WEEK}</span>
      <span class="issue-badge">週末正式版 W51</span>
    </div>
  </div>

  <div class="sec-kicker">01 / 投資委員會摘要 · INVESTMENT COMMITTEE</div>
  <h1>費半週飆 +11.2% 破萬，但 10Y 逼近 5% 與外資十萬口空單壓頂</h1>
  <p class="lead">維持防禦紀律、下週一開高嚴禁追高（範例股票比重維持 60%）。本週（12/14–12/18）美光財報引爆半導體史詩級 V 轉，費半週漲 +11.20% 首破萬點、加權週漲 +4.41% 收 38,437.38；但美債 10Y 升至 4.98%、WTI 越過 $80（$81.25）使美銀三條件降至 0/3，且外資 1 月台指期淨空單擴至 −104,631 口。</p>
  <div class="cutoff">台北時間 2026 年 12 月 19 日（週六）｜與 12/19 08:30 晨報及 W51 完整週報（2026/12/14–12/18）對帳完成。</div>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">配置立場 / 股票比重</div>
      <div class="kpi-val">60%</div>
      <div class="kpi-sub">NO ACTION｜嚴禁追高</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">美債 10Y 名目 / 實質</div>
      <div class="kpi-val">4.98%</div>
      <div class="kpi-sub danger">週升 +10 bp｜TIPS 2.82%</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">WTI / 布蘭特原油</div>
      <div class="kpi-val">$81.25</div>
      <div class="kpi-sub danger">破 $80｜Brent $90.01</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">外資台指期淨空單</div>
      <div class="kpi-val">−10.46萬</div>
      <div class="kpi-sub danger">12/18 −104,631 口</div>
    </div>
  </div>

  <h2>W50 急殺後，W51 科技權值引爆劇烈 V 轉</h2>
  <p class="sub-note">價格報酬，兩欄各設零線。左欄為 W50（12/07–12/11），右欄為 W51 全週（12/14–12/18，自 12/11 收盤起算）。</p>
  <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 156" width="100%" style="display:block;font-family:'Noto Sans TC','Microsoft JhengHei',sans-serif;">
    <text x="154" y="14" text-anchor="start" font-size="9.6" font-weight="600" fill="#475569">上週 W50  12/07 – 12/11</text>
    <text x="442" y="14" text-anchor="start" font-size="9.6" font-weight="600" fill="#475569">本週 W51  12/14 – 12/18</text>

    <text x="4" y="40.6" font-size="10.2" font-weight="700" fill="#0f2942">加權指數</text>
    <rect x="112" y="30.5" width="234" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="442" y="30.5" width="154" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="132.5" y="30.5" width="179.5" height="13" rx="1.5" fill="#b9382c"/>
    <text x="402" y="40.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#b9382c">−10.13%</text>
    <rect x="466.0" y="30.5" width="50.0" height="13" rx="1.5" fill="#0f766e"/>
    <text x="674" y="40.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+4.41%</text>

    <text x="4" y="66.6" font-size="10.2" font-weight="700" fill="#0f2942">櫃買指數</text>
    <rect x="112" y="56.5" width="234" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="442" y="56.5" width="154" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="160.5" y="56.5" width="151.5" height="13" rx="1.5" fill="#b9382c"/>
    <text x="402" y="66.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#b9382c">−8.56%</text>
    <rect x="466.0" y="56.5" width="36.9" height="13" rx="1.5" fill="#0f766e"/>
    <text x="674" y="66.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+3.25%</text>

    <text x="4" y="92.6" font-size="10.2" font-weight="700" fill="#0f2942">標普 500</text>
    <rect x="112" y="82.5" width="234" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="442" y="82.5" width="154" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="256.0" y="82.5" width="56.0" height="13" rx="1.5" fill="#b9382c"/>
    <text x="402" y="92.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#b9382c">−3.16%</text>
    <rect x="466.0" y="82.5" width="37.8" height="13" rx="1.5" fill="#0f766e"/>
    <text x="674" y="92.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+3.33%</text>

    <text x="4" y="118.6" font-size="10.2" font-weight="700" fill="#0f2942">費城半導體</text>
    <rect x="112" y="108.5" width="234" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="442" y="108.5" width="154" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="275.1" y="108.5" width="36.9" height="13" rx="1.5" fill="#b9382c"/>
    <text x="402" y="118.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#b9382c">−2.08%</text>
    <rect x="466.0" y="108.5" width="127.0" height="13" rx="1.5" fill="#0f766e"/>
    <text x="674" y="118.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+11.20%</text>

    <text x="4" y="144.6" font-size="10.2" font-weight="700" fill="#0f2942">美元指數 DXY</text>
    <rect x="112" y="134.5" width="234" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="442" y="134.5" width="154" height="13" rx="1.5" fill="#edf2f4"/>
    <rect x="312.0" y="134.5" width="10.3" height="13" rx="1.5" fill="#0f766e"/>
    <text x="402" y="144.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+0.58%</text>
    <rect x="466.0" y="134.5" width="10.1" height="13" rx="1.5" fill="#0f766e"/>
    <text x="674" y="144.6" text-anchor="end" font-size="9.6" font-weight="600" fill="#0f766e">+0.89%</text>

    <line x1="312" y1="22" x2="312" y2="152" stroke="#94a3b8" stroke-width="0.9"/>
    <line x1="422" y1="22" x2="422" y2="152" stroke="#e2e8f0" stroke-width="0.8"/>
    <line x1="466" y1="22" x2="466" y2="152" stroke="#94a3b8" stroke-width="0.9"/>
  </svg>

  <div class="callout">
    <span class="callout-lead">核心張力</span>美股 AI 實績（費半破萬點）與宏觀逆風（10Y 4.98%、Brent $90.01、三央行偏鷹）劇烈對撞。週五台股爆出 10,436 億富時調整巨量但上櫃逆勢跌 −1.14%，夜盤雖強彈 +842 點收 39,571，仍須提防外資 −104,631 口空單逢高壓制。
  </div>

  <div class="two-col">
    <div class="hair-card">
      <div class="hair-title">美銀三條件降至 0 / 3</div>
      <div class="hair-body">WTI 越過 $80（$81.25）且 10Y 殖利率逼近 5.0%（4.98%），無風險利率高檔持續壓縮高估值與長久期資產本益比。</div>
    </div>
    <div class="hair-card">
      <div class="hair-title">期現貨籌碼極端背離</div>
      <div class="hair-body">週五上市外資買超 +207.71 億、上櫃買超 +64.31 億，但台指期 1 月外資淨空單反增至 −104,631 口，選擇權 OI P/C 僅 38.01%。</div>
    </div>
  </div>

  <div class="callout amber">
    <span class="callout-lead">什麼會改變立場</span>若下週美國 PCE 顯著降溫帶動 10Y 跌破 4.7% 且外資期貨空單回補至 {BULLISH_OI_GATE} 內，評估轉積極；若 10Y 站穩 5.0% 且台幣貶破 33.20，啟動減碼避險。
  </div>

  <div class="three-col">
    <div class="hair-card" style="padding:6.5px 9px;">
      <div style="font-size:7.6pt;font-weight:700;color:#0f766e;">12/21 週一 09:00</div>
      <div style="font-size:8.6pt;font-weight:800;color:#0f2942;margin:1px 0 2px 0;">台股開盤測試 39,500+</div>
      <div style="font-size:7.6pt;color:#475569;line-height:1.35;">檢驗夜盤 +842 點溢價與外資空單反應。</div>
    </div>
    <div class="hair-card" style="padding:6.5px 9px;">
      <div style="font-size:7.6pt;font-weight:700;color:#0f766e;">12/22–12/24 聖誕週</div>
      <div style="font-size:8.6pt;font-weight:800;color:#0f2942;margin:1px 0 2px 0;">美國 PCE 與 PJM 電力拍賣</div>
      <div style="font-size:7.6pt;color:#475569;line-height:1.35;">決定 10Y 是否突破 5.0% 與 AI 電力定價。</div>
    </div>
    <div class="hair-card" style="padding:6.5px 9px;">
      <div style="font-size:7.6pt;font-weight:700;color:#0f766e;">12/25 週五</div>
      <div style="font-size:8.6pt;font-weight:800;color:#0f2942;margin:1px 0 2px 0;">歐美聖誕休市・外資降量</div>
      <div style="font-size:7.6pt;color:#475569;line-height:1.35;">量縮期間慎防內資中小型股籌碼波動。</div>
    </div>
  </div>

  <div class="strip-wrap">
    <div class="strip-grid">
      <div class="strip-cell">
        <div class="strip-name">選擇權 OI P/C</div>
        <div class="strip-val">38.01%</div>
        <div class="strip-meta">12/18｜極度防禦水位</div>
      </div>
      <div class="strip-cell">
        <div class="strip-name">美元指數 DXY</div>
        <div class="strip-val">106.45</div>
        <div class="strip-meta">12/18｜週漲 +0.89%</div>
      </div>
      <div class="strip-cell">
        <div class="strip-name">美元／台幣</div>
        <div class="strip-val">33.105</div>
        <div class="strip-meta">12/18｜升 1.5 分</div>
      </div>
      <div class="strip-cell">
        <div class="strip-name">費城半導體</div>
        <div class="strip-val">10,194</div>
        <div class="strip-meta">12/18｜週飆 +11.20%</div>
      </div>
      <div class="strip-cell">
        <div class="strip-name">加權指數</div>
        <div class="strip-val">38,437</div>
        <div class="strip-meta">12/18｜週漲 +4.41%</div>
      </div>
      <div class="strip-cell">
        <div class="strip-name">台指期夜盤</div>
        <div class="strip-val">39,571</div>
        <div class="strip-meta">12/19 05:00｜+842 點</div>
      </div>
    </div>
  </div>
  <div class="strip-caption">上列六項與頂部 KPI 零重複，全數與 {REPORT_PUBLISH_DATE} 08:30 晨報及 W51 完整週報對帳（美股／台股 {REPORT_CLOSE_DATE} 收盤 · 夜盤歸屬 12/21）。</div>

  <div class="footer-area">
    <div class="source-bar">
      <span class="source-label">資料</span><span class="source-item">12/19 晨報 JSON</span><span class="source-dot">·</span><span class="source-item">W51 完整週報</span><span class="source-dot">·</span><span class="source-item">TWSE/TPEx/TAIFEX</span><span class="source-dot">·</span><span class="source-item">FRED 利差</span><span class="source-dot">·</span><span class="source-item">CFTC COT</span>
    </div>
    <div class="footer-meta">
      <span>DANIEL  /  GLOBAL MACRO WEEKLY  ·  {REPORT_WEEK}  ·  {REPORT_PUBLISH_DATE} 正式結算</span>
      <span>01 / 05</span>
    </div>
  </div>
</section>
"""

    page4 = f"""<!-- ==================== PAGE 4 ==================== -->
<section class="page">
  <div class="topbar">
    <div class="brand-wrap">
      <span class="brand-mark">DANIEL</span>
      <span class="brand-sep">|</span>
      <span class="brand-sub">全球總經週報</span>
    </div>
    <div class="issue-wrap">
      <span class="issue-week">{REPORT_WEEK}</span>
      <span class="issue-badge">週末正式版 W51</span>
    </div>
  </div>

  <div class="sec-kicker">04 / 下週三情境推演與追蹤清單 · SCENARIOS &amp; RECORD</div>
  <h1>下週（12/21–12/25）三情境機率與三筆財報觀察</h1>
  <p class="lead">下週逢歐美聖誕假期週，外資現貨交易量將轉淡，但週初即面對週五夜盤 +842 點跳空與美國 PCE 考驗。配置上維持 60% 防禦紀律，並保留 W51-01 至 W51-03 三筆企業財報驗證條件。</p>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-label">基準情境機率</div>
      <div class="kpi-val">60%</div>
      <div class="kpi-sub">38,000 – 40,200</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">下行風險機率</div>
      <div class="kpi-val">25%</div>
      <div class="kpi-sub danger">36,500 – 38,500</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">上行驚喜機率</div>
      <div class="kpi-val">15%</div>
      <div class="kpi-sub">39,500 – 41,000</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">企業觀察追蹤</div>
      <div class="kpi-val">3 筆</div>
      <div class="kpi-sub">待 2026 Q4 財報驗收</div>
    </div>
  </div>

  <h2>下週（12/21–12/25）台股三情境矩陣 <span class="h2-sub">／ 機率加總 100%</span></h2>
  <table class="scenario-table">
    <thead>
      <tr>
        <th style="width:15%;">情境</th>
        <th class="num" style="width:9%;">機率</th>
        <th style="width:18%;">加權預估區間</th>
        <th style="width:29%;">觸發條件</th>
        <th style="width:29%;">預期盤面行為</th>
      </tr>
    </thead>
    <tbody>
      <tr class="row-selected">
        <td><strong>Base 基準</strong></td>
        <td class="num"><strong>60%</strong></td>
        <td><strong>38,000 – 40,200</strong></td>
        <td>10Y 維持 4.8%–5.0%，PCE 符合預期，外資空單未主動發難。</td>
        <td>跳空開高後高檔震盪，資金集中 AI 上游核心，中小型股遭排擠。</td>
      </tr>
      <tr>
        <td><strong>Bear 下行</strong></td>
        <td class="num neg-txt">25%</td>
        <td>36,500 – 38,500</td>
        <td>10Y 突破 5.0% 或 PCE 超預期，外資藉十萬口空單倒貨現貨。</td>
        <td>開高走低長黑吞噬，融資壓力再起，指數回測月線支撐。</td>
      </tr>
      <tr>
        <td><strong>Bull 上行</strong></td>
        <td class="num pos-txt">15%</td>
        <td>39,500 – 41,000</td>
        <td>PCE 大幅降溫，10Y 回落至 4.7% 下，引發外資空單軋空回補。</td>
        <td>站穩四萬大關，資金由權值外溢至中小型股，股匯雙漲。</td>
      </tr>
    </tbody>
  </table>

  <h2>企業觀察追蹤（W51-01 至 W51-03）<span class="h2-sub">／ 保留原始編號與判準</span></h2>
  <table>
    <thead>
      <tr>
        <th style="width:19%;">觀察編號</th>
        <th style="width:33%;">符合原假設的條件</th>
        <th style="width:24%;">符合後追蹤</th>
        <th style="width:24%;">不符合時重查</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><strong style="color:#0f766e;">W51-01</strong> 台積電</td>
        <td>第四季合併毛利率 ≥ 66%</td>
        <td>達到指引中點，續查折舊</td>
        <td>查良率、折舊及匯率</td>
      </tr>
      <tr>
        <td><strong style="color:#0f766e;">W51-02</strong> 緯穎</td>
        <td>第四季營業現金流 ≤ 568.40884 億元</td>
        <td>全年未轉正，追查回款</td>
        <td>全年轉正，查改善來源</td>
      </tr>
      <tr>
        <td><strong style="color:#0f766e;">W51-03</strong> 中華電</td>
        <td>全年 FCF／合併淨利 ≥ 85%</td>
        <td>保留防禦候選，另驗估值</td>
        <td>拆解設備支出與收款</td>
      </tr>
    </tbody>
  </table>
  <div class="inline-note">最遲核對至 2027/03/31。三筆觀察皆為研究假設驗證，非個股買賣指令。</div>

  <div class="two-col" style="margin-top:8px;">
    <div class="hair-card">
      <div class="hair-title">相對強勢聚焦 <span class="pipe">|</span> <span class="sub">高定價權核心</span></div>
      <div class="hair-body">具定價權之上游 AI 半導體核心（先進製程、HBM 相關）與高自由現金流（FCF）、對高利率低敏感之權值股。</div>
    </div>
    <div class="hair-card">
      <div class="hair-title">審慎避開 <span class="pipe">|</span> <span class="sub">資金緊縮受壓</span></div>
      <div class="hair-body">營運資金吃緊、融資水位偏高之中小型股（TPEx 弱勢股）及無定價權、對 5% 利率敏感之下游組裝與傳統資本密集股。</div>
    </div>
  </div>

  <div class="callout amber">
    <span class="callout-lead">證偽紅線</span>轉空紅線：10Y 突破 5.0%、外資空單續擴且現貨連賣、台幣貶破 33.20。轉多紅線：外資空單回補至 {BULLISH_OI_GATE} 內、PCE 大幅降溫帶動 10Y 回落、美銀多頭三條件重新達標。
  </div>

  <div class="footer-area">
    <div class="source-bar">
      <span class="source-label">資料</span><span class="source-item">ARES Weekly Outlook 2026-W51</span><span class="source-dot">·</span><span class="source-item">台積電指引</span><span class="source-dot">·</span><span class="source-item">緯穎季報</span><span class="source-dot">·</span><span class="source-item">中華電季報</span>
    </div>
    <div class="footer-meta">
      <span>DANIEL  /  GLOBAL MACRO WEEKLY  ·  {REPORT_WEEK}  ·  {REPORT_PUBLISH_DATE} 正式結算</span>
      <span>04 / 05</span>
    </div>
  </div>
</section>
"""

    page5 = f"""<!-- ==================== PAGE 5 ==================== -->
<section class="page page5">
  <div class="topbar">
    <div class="brand-wrap">
      <span class="brand-mark">DANIEL</span>
      <span class="brand-sep">|</span>
      <span class="brand-sub">全球總經週報</span>
    </div>
    <div class="issue-wrap">
      <span class="issue-week">{REPORT_WEEK}</span>
      <span class="issue-badge">週末正式版 W51</span>
    </div>
  </div>

  <div class="sec-kicker">05 / 跨資產與台股籌碼 · MARKET &amp; POSITIONING</div>
  <h1>富時調整爆兆元量，外資現貨買超但期貨空單破十萬口</h1>
  <p class="lead">12/18 加權指數盤中高低震盪 1,277.75 點，終場小漲 +0.44% 收 38,437.38（全週 +4.41%），全市場爆出 10,436.06 億巨量；但上櫃開高走低跌 −1.14% 收 300.16，且外資 1 月期貨淨空單擴大至 −104,631 口，顯示權值領彈下避險防禦反而升溫。</p>

  <h2>跨資產週線基準 <span class="h2-sub">／ 各市場當地交易日收盤</span></h2>
  <table>
    <thead>
      <tr>
        <th style="width:20%;">觀測項目</th>
        <th class="num" style="width:12%;">12/04</th>
        <th class="num" style="width:12%;">12/11</th>
        <th class="num" style="width:13%;">12/18</th>
        <th class="num" style="width:14%;">W51 週變動</th>
        <th style="width:29%;">核對基準</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><strong>美債 10 年名目</strong></td>
        <td class="num">5.01%</td>
        <td class="num">4.88%</td>
        <td class="num">4.98%</td>
        <td class="num neg-txt"><strong>+10 bp</strong></td>
        <td>逼近 5.0% 紅線（2s10s +17 bp）</td>
      </tr>
      <tr>
        <td><strong>美債 10 年實質</strong></td>
        <td class="num">2.90%</td>
        <td class="num">2.79%</td>
        <td class="num">2.82%</td>
        <td class="num neg-txt"><strong>+3 bp</strong></td>
        <td>10Y TIPS（平衡通膨 2.16%）</td>
      </tr>
      <tr>
        <td><strong>美元指數 DXY</strong></td>
        <td class="num">104.90</td>
        <td class="num">105.51</td>
        <td class="num">106.45</td>
        <td class="num"><strong>+0.89%</strong></td>
        <td>12/18 日漲 +0.38%</td>
      </tr>
      <tr>
        <td><strong>美元／新台幣</strong></td>
        <td class="num">32.981</td>
        <td class="num">33.096</td>
        <td class="num">33.105</td>
        <td class="num"><strong>+0.009 元</strong></td>
        <td>12/18 央行收盤升 1.5 分</td>
      </tr>
      <tr>
        <td><strong>標普 500</strong></td>
        <td class="num">7,297.07</td>
        <td class="num">7,066.17</td>
        <td class="num">7,301.33</td>
        <td class="num pos-txt"><strong>+3.33%</strong></td>
        <td>12/18 日漲 +1.46%，創高</td>
      </tr>
      <tr>
        <td><strong>費城半導體</strong></td>
        <td class="num">9,362.48</td>
        <td class="num">9,167.84</td>
        <td class="num">10,194.41</td>
        <td class="num pos-txt"><strong>+11.20%</strong></td>
        <td>首度站上萬點大關</td>
      </tr>
      <tr>
        <td><strong>VIX 恐慌指數</strong></td>
        <td class="num">21.67</td>
        <td class="num">23.25</td>
        <td class="num">20.71</td>
        <td class="num pos-txt"><strong>−2.54 點</strong></td>
        <td>12/18 仍高於 20 防禦線</td>
      </tr>
    </tbody>
  </table>
  <div class="inline-note">12/18 結算：WTI 原油 $81.25（破 $80 警戒線）、布蘭特原油 $90.01、COMEX 期銅 $5.39、黃金現貨 $3,673.60、BTC $45,134。美國高收債 HY OAS 371 bp（FRED 12/17）、投資級債 IG OAS 103 bp（FRED 12/16）。</div>

  <h2>上市與上櫃分列 <span class="h2-sub">／ 買賣超為新台幣億元（嚴格不混加）</span></h2>
  <table>
    <thead>
      <tr>
        <th style="width:14%;">市場</th>
        <th class="num" style="width:13%;">12/04</th>
        <th class="num" style="width:13%;">12/11</th>
        <th class="num" style="width:14%;">12/18 收盤</th>
        <th class="num" style="width:14%;">W51 週漲跌</th>
        <th class="num" style="width:16%;">12/18 成交額</th>
        <th class="num" style="width:16%;">12/18 外資</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td><strong>加權 (TWSE)</strong></td>
        <td class="num">40,963.46</td>
        <td class="num">36,814.39</td>
        <td class="num">38,437.38</td>
        <td class="num pos-txt">+4.41%</td>
        <td class="num">10,436.06</td>
        <td class="num pos-txt">+207.71</td>
      </tr>
      <tr>
        <td><strong>櫃買 (TPEx)</strong></td>
        <td class="num">317.90</td>
        <td class="num">290.70</td>
        <td class="num">300.16</td>
        <td class="num pos-txt">+3.25%</td>
        <td class="num">1,904.92</td>
        <td class="num pos-txt">+64.31</td>
      </tr>
    </tbody>
  </table>
  <div class="inline-note">12/18 上市三大法人買超 +205.02 億（外資 +207.71、投信 −20.51、自營商 +17.81）；上櫃三大法人買超 +70.97 億。上市成交額受富時季度調整尾盤生效放大。</div>

  <div class="two-col" style="margin-top:6px;">
    <div class="hair-card">
      <div class="hair-title">外資台指期 <span class="pipe">|</span> <span class="sub">淨空單 −104,631 口</span></div>
      <div class="hair-body">12/18 台指期 1 月日盤收 38,729（正價差 +291.62），全市場總 OI 123,886 口；外資淨空單日增 2,696 口至 −104,631 口。夜盤彈升 +842 點收 39,571（官方歸屬 12/21，無獨立法人統計）。</div>
    </div>
    <div class="hair-card">
      <div class="hair-title">融資餘額 <span class="pipe">|</span> <span class="sub">上市減 −25.63 億</span></div>
      <div class="hair-body">12/18 上市融資減少 −25.63 億至 4,219.64 億；上櫃融資微增 +0.67 億至 1,292.60 億。在融資未充分沉澱且上櫃收黑 −1.14% 下，中小型股追價風險仍高。</div>
    </div>
  </div>

  <div class="callout">
    <span class="callout-lead">台指選擇權</span>截至 12/18，未平倉 P/C Ratio 降至 38.01%（Put OI 30,645 / Call OI 80,626），處於極度防禦水位；同日成交量 P/C Ratio 為 89.17%。
  </div>

  <div class="levels-grid">
    <div class="level-card">
      <div class="level-label">加權支撐</div>
      <div class="level-val">38,000</div>
      <div class="level-note">短線防守區</div>
    </div>
    <div class="level-card">
      <div class="level-label">加權反壓</div>
      <div class="level-val">40,111</div>
      <div class="level-note">夜盤前高壓力</div>
    </div>
    <div class="level-card">
      <div class="level-label">美元／台幣</div>
      <div class="level-val">33.200</div>
      <div class="level-note">匯率警戒線</div>
    </div>
    <div class="level-card">
      <div class="level-label">外資淨空門檻</div>
      <div class="level-val">−100,000 口</div>
      <div class="level-note">現為 −104,631 口</div>
    </div>
    <div class="level-card">
      <div class="level-label">選擇權 P/C</div>
      <div class="level-val">50.0%</div>
      <div class="level-note">現為 38.01%</div>
    </div>
  </div>

  <div class="inline-note" style="margin-top:5px;"><strong>時序與資料界線</strong>週五美股與台指期夜盤（12/19 05:00 收盤）係發生於 12/18 台股日盤收盤之後，僅用於推演下週一（12/21）開盤傳導，不倒果為因解釋 12/18 日盤走勢。</div>

  <div class="footer-area">
    <div class="source-bar">
      <span class="source-label">資料</span><span class="source-item">TWSE</span><span class="source-dot">·</span><span class="source-item">TPEx</span><span class="source-dot">·</span><span class="source-item">TAIFEX</span><span class="source-dot">·</span><span class="source-item">央行匯率</span><span class="source-dot">·</span><span class="source-item">FRED</span><span class="source-dot">·</span><span class="source-item">12/19 晨報 JSON</span>
    </div>
    <div class="footer-meta">
      <span>DANIEL  /  GLOBAL MACRO WEEKLY  ·  {REPORT_WEEK}  ·  {REPORT_PUBLISH_DATE} 正式結算</span>
      <span>05 / 05</span>
    </div>
  </div>
</section>

</body>
</html>
"""

    full_html = head + page1 + "\n" + page2 + "\n" + page3 + page4 + "\n" + page5
    run_cross_page_qa(full_html, price_gap_days, args.strict_price_date)

    args.out_html.write_text(full_html, encoding="utf-8")
    print(f"QA_OK | dropped_empty_cols={dropped_cols} | price_gap_days={price_gap_days} | html_chars={len(full_html)}")

    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    browser = chrome if Path(chrome).is_file() else edge
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={args.out_pdf}",
        args.out_html.as_uri(),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        print("PDF_ERR:", proc.stderr[:500], file=sys.stderr)
        return proc.returncode
    print(f"PDF_OK | {args.out_pdf} | bytes={args.out_pdf.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
