"""Self-Learning Bridge between ARES 20-Day Lessons Ledger and Morning Brief.

Reads:
  1. <MorningBriefRoot>/data/self_learning_20d.json (synced daily at 14:15 by ARES evaluate_daily_lessons.py)
  2. Fallback: D:/ARES-AppData/ARES-StockWatch/run/modern-state/self-learning/lessons-20d.json

Provides:
  - load_self_learning(root)
  - format_prompt_memory(root): crisp prompt block for morning narrative drafting
  - render_self_learning_panel_html(root): collapsible dark-mode HTML card injected post-gate
"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any

ARES_LEDGER_FALLBACK = Path(r"D:\ARES-AppData\ARES-StockWatch\run\modern-state\self-learning\lessons-20d.json")


def load_self_learning(root: Path | None = None) -> dict[str, Any] | None:
    candidates: list[Path] = []
    if root is not None:
        candidates.append(Path(root) / "data" / "self_learning_20d.json")
    candidates.append(ARES_LEDGER_FALLBACK)
    for p in candidates:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
    return None


def format_prompt_memory(root: Path | None = None) -> str:
    doc = load_self_learning(root)
    if not doc:
        return ""
    s = doc.get("summary") or {}
    mb = doc.get("morningBriefCalibration") or {}
    lessons = doc.get("activeLessons") or []
    lines = [
        "【ARES × 晨報 近 20 日自我學習覆盤記憶（撰寫今日晨報前必讀）】",
        f"- 盤前大盤方向命中率：{s.get('directionHitRatePct', '—')}%（{s.get('windowDays', 0)} 日樣本）｜壓力守住 {s.get('resistanceHoldRatePct', '—')}%｜支撐守住 {s.get('supportHoldRatePct', '—')}%",
        f"- 晨報燈號校準狀態：{mb.get('biasVerdict', 'BALANCED')}（避險成功 {mb.get('savedDrawdownCount', 0)} 次／踏空急彈 {mb.get('missedRallyCount', 0)} 次）",
        f"- 校準指令：{mb.get('calibrationDirective', '')}",
    ]
    if lessons:
        lines.append("- 近 20 日生效教訓（優先避開重複犯錯）：")
        for item in lessons[:4]:
            lines.append(f"  * [{item.get('date')}] {item.get('rule')}")
    return "\n".join(lines)


def render_self_learning_panel_html(root: Path | None = None) -> str:
    doc = load_self_learning(root)
    if not doc:
        return ""
    s = doc.get("summary") or {}
    mb = doc.get("morningBriefCalibration") or {}
    lessons = doc.get("activeLessons") or []
    recs = mb.get("recentRecords") or []

    bias = str(mb.get("biasVerdict") or "BALANCED")
    badge_cls = "is-amber" if bias == "OVER_DEFENSIVE" else ("is-red" if bias == "OVER_AGGRESSIVE" else "is-green")
    bias_zh = {
        "OVER_DEFENSIVE": "⚠️ 過度防禦警訊（近 20D 踏空偏多）",
        "OVER_AGGRESSIVE": "⚠️ 過度積極警訊",
        "BALANCED": "✅ 風控均衡",
    }.get(bias, bias)

    def _fmt_pct(val: Any) -> str:
        return f"{val:+.2f}%" if isinstance(val, (int, float)) else "待結算"

    rows_html = "".join(
        "<tr>"
        f"<td style='padding:5px 8px;border-bottom:1px solid rgba(148,163,184,.12);'>{escape(str(r.get('date') or ''))}</td>"
        f"<td style='padding:5px 8px;border-bottom:1px solid rgba(148,163,184,.12);font-weight:700;'>{escape(str(r.get('actionCode') or ''))}</td>"
        f"<td style='padding:5px 8px;border-bottom:1px solid rgba(148,163,184,.12);text-align:right;'>{_fmt_pct(r.get('t1TaiexPct'))}</td>"
        f"<td style='padding:5px 8px;border-bottom:1px solid rgba(148,163,184,.12);text-align:right;'>{_fmt_pct(r.get('t5TaiexPct'))}</td>"
        f"<td style='padding:5px 8px;border-bottom:1px solid rgba(148,163,184,.12);'>{escape(str(r.get('verdict') or ''))}</td>"
        "</tr>"
        for r in reversed(recs[-6:])
    )
    lessons_html = "".join(
        f"<li style='margin:3px 0;'><b>[{escape(str(x.get('date') or ''))}]</b> {escape(str(x.get('rule') or ''))}</li>"
        for x in lessons[:4]
    )

    return (
        "<section id='aresSelfLearningPanel' class='max-w-6xl mx-auto px-4 pt-3'>"
        "<details class='fi-card'>"
        "<summary style='cursor:pointer;display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;font-size:13px;'>"
        "<span style='font-weight:800;'>🧠 ARES × 晨報 20 日自我學習覆盤與燈號校準</span>"
        f"<span class='fi-badge {badge_cls}'>{escape(bias_zh)}</span>"
        f"<span style='font-size:12px;color:#94a3b8;'>盤前方向命中 <b>{escape(str(s.get('directionHitRatePct', '—')))}%</b> ｜ 晨報避險成功 <b>{mb.get('savedDrawdownCount', 0)}</b> 次 · 踏空急彈 <b>{mb.get('missedRallyCount', 0)}</b> 次</span>"
        "<span style='margin-left:auto;font-size:11px;color:#94a3b8;'>展開檢視 ⌄</span>"
        "</summary>"
        "<div style='margin-top:12px;font-size:12px;line-height:1.65;color:#cbd5e1;'>"
        f"<div style='padding:8px 10px;border-radius:8px;background:rgba(30,41,59,.65);border:1px solid rgba(148,163,184,.2);margin-bottom:10px;'><b>📌 校準指令：</b>{escape(str(mb.get('calibrationDirective') or ''))}</div>"
        + (
            "<div style='overflow-x:auto;margin-bottom:10px;'><table style='width:100%;border-collapse:collapse;font-size:12px;'>"
            "<thead><tr style='color:#94a3b8;text-align:left;'>"
            "<th style='padding:4px 8px;'>晨報日</th><th style='padding:4px 8px;'>指令</th>"
            "<th style='padding:4px 8px;text-align:right;'>T+1 加權</th><th style='padding:4px 8px;text-align:right;'>T+5 加權</th><th style='padding:4px 8px;'>覆盤判定</th>"
            f"</tr></thead><tbody>{rows_html}</tbody></table></div>"
            if rows_html
            else ""
        )
        + (
            f"<div><b>近期生效教訓（自動淘汰過時規則）：</b><ul style='margin:4px 0 0 18px;padding:0;'>{lessons_html}</ul></div>"
            if lessons_html
            else ""
        )
        + "</div></details></section>"
    )


if __name__ == "__main__":
    print(format_prompt_memory(Path(__file__).resolve().parent.parent))
